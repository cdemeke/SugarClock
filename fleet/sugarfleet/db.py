"""SQLite connection pooling, PRAGMA tuning, and ordered migration support."""

import atexit
from collections import OrderedDict
import os
from pathlib import Path
import sqlite3
import threading

from flask import current_app, g

MAX_POOLED_CONNECTIONS_PER_THREAD = 8

_thread_state = threading.local()
_pool_lock = threading.Lock()
_pool_generation = 0
_connection_paths = {}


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
    close_thread_connections(db_path)
    with _pool_lock:
        _pool_generation += 1
    from . import rollouts

    rollouts.invalidate_cache(db_path)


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
    from . import rollouts

    rollouts.invalidate_cache(resolved)


def init_app(app):
    app.teardown_appcontext(close_db)


atexit.register(close_thread_connections)
