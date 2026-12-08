"""SQLite connection pooling, PRAGMA tuning, and ordered migration support."""

import atexit
from collections import OrderedDict
import os
from pathlib import Path
import sqlite3
import threading
import weakref

from flask import current_app, g

MAX_POOLED_CONNECTIONS_PER_THREAD = 8

_thread_state = threading.local()
_pool_lock = threading.Lock()
_pool_generation = 0
_connection_paths = {}
_heartbeat_buffers_lock = threading.Lock()
_heartbeat_buffers = {}


def resolve_db_path(database):
    raw = os.fspath(database)
    if raw == ":memory:" or raw.startswith("file:"):
        return raw
    return os.path.abspath(raw)


def _sqlite_synchronous_mode():
    mode = os.environ.get("FLEET_SQLITE_SYNCHRONOUS", "FULL").strip().upper()
    if mode not in {"FULL", "NORMAL"}:
        raise ValueError("FLEET_SQLITE_SYNCHRONOUS must be FULL or NORMAL")
    return mode


def configure_connection(connection, *, enable_wal=False):
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    if enable_wal:
        connection.execute("PRAGMA journal_mode = WAL")
    connection.execute(f"PRAGMA synchronous = {_sqlite_synchronous_mode()}")
    connection.execute("PRAGMA temp_store = MEMORY")
    connection.execute("PRAGMA cache_size = -16000")
    try:
        connection.execute("PRAGMA mmap_size = 134217728")
    except sqlite3.Error:
        pass
    return connection


def open_connection(database, *, enable_wal=False):
    connection = sqlite3.connect(database, timeout=5)
    try:
        configure_connection(connection, enable_wal=enable_wal)
    except Exception:
        connection.close()
        raise
    return connection


def _is_alive(connection):
    try:
        _ = connection.in_transaction
        return True
    except sqlite3.Error:
        return False


def _close_quietly(connection):
    with _pool_lock:
        _connection_paths.pop(id(connection), None)
    try:
        connection.close()
    except sqlite3.Error:
        pass


class _ThreadPool:
    """Per-thread connection pool that closes handles cleanly when a thread exits."""

    __slots__ = ("connections", "generation")

    def __init__(self, generation):
        self.connections = OrderedDict()
        self.generation = generation

    def close_all(self):
        for conn in list(self.connections.values()):
            _close_quietly(conn)
        self.connections.clear()

    def __del__(self):
        self.close_all()


def _get_thread_pool():
    holder = getattr(_thread_state, "holder", None)
    if holder is None:
        holder = _ThreadPool(_pool_generation)
        _thread_state.holder = holder
        return holder.connections
    if holder.generation != _pool_generation:
        holder.close_all()
        holder.generation = _pool_generation
    return holder.connections


def _prune_missing_files(pool):
    for path in list(pool):
        if path == ":memory:" or path.startswith("file:"):
            continue
        if not os.path.exists(path):
            _close_quietly(pool.pop(path))


def get_pooled_connection(database):
    resolved = resolve_db_path(database)
    if resolved == ":memory:":
        return open_connection(resolved)
    pool = _get_thread_pool()
    connection = pool.get(resolved)
    if connection is not None:
        if _is_alive(connection):
            pool.move_to_end(resolved)
            return connection
        pool.pop(resolved, None)
        _close_quietly(connection)
    while len(pool) >= MAX_POOLED_CONNECTIONS_PER_THREAD:
        _, oldest = pool.popitem(last=False)
        _close_quietly(oldest)
    connection = open_connection(resolved)
    pool[resolved] = connection
    with _pool_lock:
        _connection_paths[id(connection)] = resolved
    return connection


def connection_db_path(connection):
    with _pool_lock:
        known = _connection_paths.get(id(connection))
    if known is not None:
        return known
    try:
        row = connection.execute("PRAGMA database_list").fetchone()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    file_path = row[2]
    if not file_path:
        return None
    return resolve_db_path(file_path)


def close_thread_connections(db_path=None):
    holder = getattr(_thread_state, "holder", None)
    if holder is None or not holder.connections:
        return
    if db_path is None:
        holder.close_all()
        return
    resolved = resolve_db_path(db_path)
    conn = holder.connections.pop(resolved, None)
    if conn is not None:
        _close_quietly(conn)


def reset_db_pool(db_path=None):
    global _pool_generation
    if db_path is None:
        flush_all_heartbeats()
    else:
        flush_heartbeats_for_db(db_path)
    close_thread_connections(db_path)
    with _pool_lock:
        _pool_generation += 1
    from . import rollouts, telemetry

    rollouts.invalidate_cache(db_path)
    telemetry.invalidate_overview_cache(db_path)


def get_db():
    database = current_app.config["DATABASE"]
    resolved = resolve_db_path(database)
    existing = g.get("db")
    if existing is not None:
        if g.get("db_path") == resolved and _is_alive(existing):
            return existing
        close_db()
    if resolved == ":memory:":
        connection = open_connection(resolved)
        g.db = connection
        g.db_path = resolved
        g.db_pooled = False
    else:
        connection = get_pooled_connection(resolved)
        g.db = connection
        g.db_path = resolved
        g.db_pooled = True
    return g.db


def close_db(_error=None):
    connection = g.pop("db", None)
    db_path = g.pop("db_path", None)
    pooled = g.pop("db_pooled", False)
    if connection is None:
        return
    if not pooled:
        _close_quietly(connection)
        return
    try:
        if connection.in_transaction:
            connection.rollback()
    except sqlite3.Error:
        holder = getattr(_thread_state, "holder", None)
        if (
            holder is not None
            and db_path is not None
            and holder.connections.get(db_path) is connection
        ):
            holder.connections.pop(db_path, None)
        _close_quietly(connection)


def migrate():
    resolved = resolve_db_path(current_app.config["DATABASE"])
    pool = _get_thread_pool()
    _prune_missing_files(pool)
    if resolved != ":memory:":
        # Ensure startup opens a fresh handle if a database file was replaced at the same path.
        close_thread_connections(resolved)
        if g.get("db_path") == resolved:
            g.pop("db", None)
            g.pop("db_path", None)
            g.pop("db_pooled", None)
    connection = get_db()
    # Set WAL once on startup instead of on every HTTP request.
    connection.execute("PRAGMA journal_mode = WAL")
    try:
        # Acquire the write lock before reading migration state. Concurrent
        # workers then re-read after the first process commits instead of both
        # attempting the same schema change.
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(version TEXT PRIMARY KEY, applied_at INTEGER NOT NULL)"
        )
        applied = {
            row[0] for row in connection.execute("SELECT version FROM schema_migrations")
        }
        migrations = Path(__file__).with_name("migrations")
        for path in sorted(migrations.glob("*.sql")):
            if path.name in applied:
                continue
            script = path.read_text(encoding="utf-8")
            statement = ""
            for line in script.splitlines(keepends=True):
                statement += line
                if sqlite3.complete_statement(statement):
                    if statement.strip():
                        connection.execute(statement)
                    statement = ""
            if statement.strip():
                raise sqlite3.OperationalError(
                    f"incomplete migration statement in {path.name}"
                )
            connection.execute(
                "INSERT INTO schema_migrations(version, applied_at) VALUES (?, unixepoch())",
                (path.name,),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    connection.execute("PRAGMA optimize")
    from . import rollouts, telemetry

    rollouts.invalidate_cache(resolved)
    telemetry.invalidate_overview_cache(resolved)


class HeartbeatBuffer:
    """Thread-safe, DB-path-keyed write-coalescing buffer for steady-state heartbeats."""

    _FLUSH_SQL = (
        "UPDATE devices SET "
        "last_seen = MAX(last_seen, ?), "
        "last_checkin_at = CASE WHEN last_checkin_at IS NULL THEN ? ELSE MAX(last_checkin_at, ?) END, "
        "uptime_seconds = CASE WHEN ? >= last_seen THEN ? ELSE uptime_seconds END, "
        "features_reported_at = CASE WHEN features_json IS NULL OR ? IS NULL THEN features_reported_at "
        "WHEN features_reported_at IS NULL THEN ? ELSE MAX(features_reported_at, ?) END "
        "WHERE id = ?"
    )

    def __init__(
        self,
        database,
        *,
        flush_interval=5.0,
        max_batch=500,
        start=True,
    ):
        self.db_path = resolve_db_path(database)
        self.flush_interval = max(0.0, float(flush_interval))
        self.max_batch = max(1, int(max_batch))
        self.enabled = self.flush_interval > 0.0 and self.db_path != ":memory:"
        self._pending_lock = threading.Lock()
        self._flush_lock = threading.Lock()
        self._pending = {}
        self._versions = {}
        self._inflight_ids = set()
        self._stop_event = threading.Event()
        self._thread_lock = threading.Lock()
        self._thread = None
        self.flushes = 0
        self.flushed_rows = 0
        self.coalesced_count = 0
        self.last_error = None
        if start and self.enabled:
            self.start()

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    @property
    def pending_count(self):
        with self._pending_lock:
            return len(self._pending)

    def start(self):
        if not self.enabled:
            return
        with self._thread_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._loop, name="fleet-heartbeat-flush", daemon=True
            )
            self._thread.start()

    def stop(self, timeout=5.0):
        self._stop_event.set()
        thread = self._thread
        if (
            thread is not None
            and thread.is_alive()
            and thread is not threading.current_thread()
        ):
            thread.join(timeout=timeout)
        try:
            return self.flush()
        except Exception as error:
            self.last_error = str(error)
            return 0

    def enqueue(
        self,
        device_id,
        last_seen,
        last_checkin_at,
        uptime_seconds,
        features_reported_at=None,
        *,
        connection=None,
    ):
        if not self.enabled:
            return False
        with self._pending_lock:
            existing = self._pending.get(device_id)
            if existing is not None:
                self.coalesced_count += 1
                ex_ls, ex_lca, ex_up, ex_fra = existing
                if ex_ls > last_seen:
                    # Keep the newer heartbeat's timestamp AND paired uptime.
                    last_seen = ex_ls
                    last_checkin_at = max(ex_lca, last_checkin_at)
                    uptime_seconds = ex_up
                elif ex_ls == last_seen:
                    last_checkin_at = max(ex_lca, last_checkin_at)
                    if ex_up is not None and (
                        uptime_seconds is None or ex_up > uptime_seconds
                    ):
                        uptime_seconds = ex_up
                else:
                    last_checkin_at = max(ex_lca, last_checkin_at)
                if ex_fra is not None:
                    features_reported_at = (
                        max(ex_fra, features_reported_at)
                        if features_reported_at is not None
                        else ex_fra
                    )
            self._pending[device_id] = (
                last_seen,
                last_checkin_at,
                uptime_seconds,
                features_reported_at,
            )
            self._versions[device_id] = self._versions.get(device_id, 0) + 1
            should_flush = len(self._pending) >= self.max_batch
        if should_flush:
            self.flush(connection=connection, min_batch=self.max_batch)
        return True

    def discard(self, device_id, *, max_last_seen=None):
        """Remove a buffered heartbeat superseded by a committed immediate write.

        When ``max_last_seen`` is given, any newer buffered heartbeat for
        ``device_id`` is preserved so overlapping fast-path check-ins are
        never dropped.
        """
        with self._pending_lock:
            entry = self._pending.get(device_id)
            if entry is not None and (
                max_last_seen is None or entry[0] <= max_last_seen
            ):
                self._pending.pop(device_id, None)
                removed = True
            else:
                removed = False
            if removed or (
                max_last_seen is None and device_id in self._inflight_ids
            ):
                self._versions[device_id] = self._versions.get(device_id, 0) + 1
            return removed

    def _drain_locked(self, *, device_id=None, min_batch=1):
        if device_id is not None:
            entry = self._pending.pop(device_id, None)
            if entry is None:
                return {}
            return {device_id: (entry, self._versions.get(device_id, 0))}
        if len(self._pending) < min_batch:
            return {}
        batch = {
            did: (entry, self._versions.get(did, 0))
            for did, entry in self._pending.items()
        }
        self._pending.clear()
        return batch

    def _restore_locked(self, batch):
        for did, (entry, ver) in batch.items():
            if did not in self._pending and self._versions.get(did, 0) == ver:
                self._pending[did] = entry

    def _prune_versions_locked(self, batch):
        for did, (_entry, ver) in batch.items():
            if did not in self._pending and self._versions.get(did) == ver:
                self._versions.pop(did, None)

    def _execute_flush(self, connection, *, device_id=None, min_batch=1, managed_tx=True):
        if not managed_tx:
            # Caller already holds an open transaction. Apply the idempotent SQL
            # without popping from _pending so a caller rollback can never lose
            # already-accepted heartbeats; the next managed flush will drain them.
            with self._pending_lock:
                if device_id is not None:
                    entry = self._pending.get(device_id)
                    snapshot = {device_id: entry} if entry is not None else {}
                elif len(self._pending) < min_batch:
                    snapshot = {}
                else:
                    snapshot = dict(self._pending)
            if not snapshot:
                return 0
            params = [
                (ls, lca, lca, ls, up, fra, fra, fra, did)
                for did, (ls, lca, up, fra) in snapshot.items()
            ]
            connection.executemany(self._FLUSH_SQL, params)
            return len(snapshot)

        with self._flush_lock:
            with self._pending_lock:
                if device_id is not None:
                    if device_id not in self._pending:
                        return 0
                elif len(self._pending) < min_batch:
                    return 0

            batch = {}
            connection.execute("BEGIN IMMEDIATE")
            try:
                with self._pending_lock:
                    batch = self._drain_locked(device_id=device_id, min_batch=min_batch)
                    self._inflight_ids = set(batch.keys())
                if not batch:
                    connection.rollback()
                    return 0
                params = [
                    (ls, lca, lca, ls, up, fra, fra, fra, did)
                    for did, ((ls, lca, up, fra), _ver) in batch.items()
                ]
                connection.executemany(self._FLUSH_SQL, params)
                connection.commit()
            except Exception as error:
                if connection.in_transaction:
                    connection.rollback()
                with self._pending_lock:
                    self._inflight_ids.clear()
                    self._restore_locked(batch)
                    self.last_error = str(error)
                raise
            with self._pending_lock:
                self._inflight_ids.clear()
                self._prune_versions_locked(batch)
                self.flushes += 1
                self.flushed_rows += len(batch)
                self.last_error = None
            return len(batch)

    def flush(self, connection=None, *, device_id=None, min_batch=1):
        with self._pending_lock:
            if device_id is not None:
                if (
                    device_id not in self._pending
                    and device_id not in self._inflight_ids
                ):
                    return 0
            elif len(self._pending) < min_batch and not self._inflight_ids:
                return 0
        if connection is not None:
            return self._execute_flush(
                connection,
                device_id=device_id,
                min_batch=min_batch,
                managed_tx=not connection.in_transaction,
            )
        if self.db_path == ":memory:" or not os.path.exists(self.db_path):
            with self._pending_lock:
                if device_id is not None:
                    self._pending.pop(device_id, None)
                    self._versions.pop(device_id, None)
                else:
                    self._pending.clear()
                    self._versions.clear()
            return 0
        conn = open_connection(self.db_path)
        try:
            return self._execute_flush(
                conn, device_id=device_id, min_batch=min_batch, managed_tx=True
            )
        finally:
            conn.close()

    def _loop(self):
        try:
            while not self._stop_event.wait(self.flush_interval):
                try:
                    if not os.path.exists(self.db_path):
                        continue
                    conn = get_pooled_connection(self.db_path)
                    self.flush(connection=conn)
                except Exception as error:
                    self.last_error = str(error)
        finally:
            close_thread_connections(self.db_path)


def get_heartbeat_buffer(connection_or_path):
    if connection_or_path is None:
        return None
    if isinstance(connection_or_path, (str, os.PathLike)):
        path = resolve_db_path(connection_or_path)
    else:
        path = connection_db_path(connection_or_path)
    if not path or path == ":memory:":
        return None
    with _heartbeat_buffers_lock:
        return _heartbeat_buffers.get(path)


def enqueue_heartbeat(
    connection,
    device_id,
    last_seen,
    last_checkin_at,
    uptime_seconds,
    features_reported_at=None,
):
    buf = get_heartbeat_buffer(connection)
    if buf is None or not buf.enabled:
        return False
    return buf.enqueue(
        device_id,
        last_seen,
        last_checkin_at,
        uptime_seconds,
        features_reported_at,
        connection=connection,
    )


def discard_heartbeat(connection_or_path, device_id, *, max_last_seen=None):
    buf = get_heartbeat_buffer(connection_or_path)
    if buf is None:
        return False
    return buf.discard(device_id, max_last_seen=max_last_seen)


def flush_heartbeats(connection, *, device_id=None):
    buf = get_heartbeat_buffer(connection)
    if buf is None:
        return 0
    return buf.flush(connection=connection, device_id=device_id)


def flush_heartbeats_for_db(db_path, *, device_id=None):
    buf = get_heartbeat_buffer(db_path)
    if buf is None:
        return 0
    return buf.flush(device_id=device_id)


def flush_all_heartbeats(*, stop=False):
    with _heartbeat_buffers_lock:
        buffers = list(_heartbeat_buffers.values())
    total = 0
    for buf in buffers:
        if stop:
            total += buf.stop(timeout=2.0)
        else:
            total += buf.flush()
    return total


def _stop_weak_heartbeat_buffer(buffer_ref):
    buf = buffer_ref()
    if buf is not None:
        buf.stop(timeout=2.0)


def init_heartbeat_buffer(app):
    db_path = resolve_db_path(app.config["DATABASE"])
    interval = float(app.config.get("HEARTBEAT_COALESCE_SECONDS", 0.0))
    max_batch = int(app.config.get("HEARTBEAT_COALESCE_MAX_BATCH", 500))
    with _heartbeat_buffers_lock:
        previous = _heartbeat_buffers.pop(db_path, None)
    if previous is not None:
        previous.stop(timeout=2.0)
    buf = HeartbeatBuffer(
        db_path,
        flush_interval=interval,
        max_batch=max_batch,
        start=interval > 0.0,
    )
    app.extensions["heartbeat_buffer"] = buf
    if buf.enabled:
        with _heartbeat_buffers_lock:
            _heartbeat_buffers[db_path] = buf
        atexit.register(_stop_weak_heartbeat_buffer, weakref.ref(buf))
    return buf


def init_app(app):
    app.teardown_appcontext(close_db)


def _atexit_flush_heartbeats():
    flush_all_heartbeats(stop=True)


atexit.register(close_thread_connections)
atexit.register(_atexit_flush_heartbeats)
