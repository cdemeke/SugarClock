"""Run python -m scripts.benchmark_fleet_maintenance from the repo root.

Exercise the Flask check-in handler against disposable SQLite databases only.
Each trial starts with the same synthetic history. The competing writer starts
after the check-in owns the write lock, just as hourly maintenance begins.
"""

import sqlite3
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from unittest.mock import patch
from uuid import UUID

from fleet.sugarfleet import create_app, db, telemetry
from fleet.sugarfleet.security import hash_device_credential


INSTALLATION = str(UUID(int=1))
CREDENTIAL = "A" * 43
PEPPER = "x" * 32
DAY = 86400


def elapsed_ms(start):
    return (time.perf_counter() - start) * 1000


def insert_pairs(conn, now, start, count):
    ids = range(start, start + count)
    conn.executemany(
        """INSERT INTO audit_events(id,administrator,action,target_device_id,summary_json,created_at,result)
           VALUES(?,'test','queue_command',1,'{}',?,'queued')""",
        ((i, now) for i in ids),
    )
    conn.executemany(
        """INSERT INTO commands(id,device_id,type,payload_json,status,created_at,expires_at,administrator,audit_event_id)
           VALUES(?,1,'ping','{}','succeeded',?,?,'test',?)""",
        ((str(UUID(int=i)), now, now + 100, i) for i in ids),
    )


def seed(conn, now, expired, retained):
    # Undo only this migration in the empty, temporary database.
    conn.execute("DROP INDEX commands_audit_event")
    conn.execute("DROP INDEX audit_events_target_device")
    conn.execute("DELETE FROM schema_migrations WHERE version='0010_maintenance_foreign_keys.sql'")
    conn.executemany(
        """INSERT INTO devices(installation_id,credential_hash,hardware,management_protocol,
                               first_seen,last_seen,firmware_version,timezone)
           VALUES(?,?,'ulanzi-tc001-esp32-4mb',1,?,?,'1.0.0','UTC')""",
        ((str(UUID(int=i)), hash_device_credential(CREDENTIAL, PEPPER), now - 2 * DAY, now)
         for i in range(1, expired + 2)),
    )
    insert_pairs(conn, now, 1, retained)
    conn.executemany(
        """INSERT INTO audit_events(administrator,action,target_device_id,summary_json,created_at,result)
           VALUES('test','queue_command',1,'{}',?,'queued')""",
        ((now - 181 * DAY,) for _ in range(expired)),
    )
    conn.commit()


def competing_writer(app, ready, start):
    with app.app_context():
        conn = db.get_db()
        ready.set()
        if not start.wait(10):
            raise RuntimeError("check-in never entered maintenance")
        before = time.perf_counter()
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                raise
            return elapsed_ms(before), 1
        conn.rollback()
        return elapsed_ms(before), 0


def trial(path, expired, retained, indexed):
    if path.exists():
        raise FileExistsError(path)
    app = create_app(dict(TESTING=True, SECRET_KEY=PEPPER, DATABASE=str(path),
                          DEVICE_CREDENTIAL_PEPPER=PEPPER, IP_GEOLOCATION_ENABLED=False))
    client = app.test_client()
    result = {}

    def check_in():
        before = time.perf_counter()
        response = client.post(
            "/device/v1/check-in", headers={"Authorization": "Bearer " + CREDENTIAL},
            json=dict(installation_id=INSTALLATION, firmware_version="1.0.0",
                      channel="stable", uptime_seconds=1000),
        )
        assert response.status_code == 200 and response.json["commands"] == []
        return elapsed_ms(before)

    ready, start = threading.Event(), threading.Event()
    maintenance = telemetry.maintenance

    def timed_maintenance(conn, now):
        assert conn.in_transaction
        before = time.perf_counter()
        start.set()
        maintenance(conn, now)
        result["maintenance_ms"] = elapsed_ms(before)

    with app.app_context():
        conn = db.get_db()
        now = int(time.time())
        seed(conn, now, expired, retained)
        if indexed:
            before = time.perf_counter()
            db.migrate()
            result["migration_ms"] = elapsed_ms(before)
        result["db_KiB"] = (conn.execute("PRAGMA page_count").fetchone()[0]
                            * conn.execute("PRAGMA page_size").fetchone()[0] / 1024)

    # Let Flask open and close its usual request-scoped connection.
    with ThreadPoolExecutor(max_workers=1) as pool:
        writer = pool.submit(competing_writer, app, ready, start)
        if not ready.wait(10):
            raise RuntimeError("competing writer did not start")
        with patch.object(telemetry, "maintenance", timed_maintenance):
            result["due_ms"] = check_in()
        result["wait_ms"], result["busy"] = writer.result()

    result["fresh_ms"] = median(check_in() for _ in range(9))
    with app.app_context():
        conn = db.get_db()
        assert conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0] == retained
        assert conn.execute("SELECT COUNT(*) FROM commands").fetchone()[0] == retained
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
        writes = []
        for i in range(9):
            before = time.perf_counter()
            insert_pairs(conn, now, retained + expired + i * 1000 + 1, 1000)
            conn.commit()
            writes.append(elapsed_ms(before))
        result["insert_1k_pairs_ms"] = median(writes)
    return result


if __name__ == "__main__":
    print("SQLite", sqlite3.sqlite_version, "medians of 3 trials, busy is a count")
    for expired, retained in [(1, 100), (100, 10000), (2500, 50000)]:
        results = {False: [], True: []}
        for _ in range(3):
            for indexed in results:
                with tempfile.TemporaryDirectory() as directory:
                    results[indexed].append(trial(Path(directory) / "fleet.db", expired, retained, indexed))
        for indexed, runs in results.items():
            print(expired, retained, "indexed" if indexed else "baseline", {
                key: round((sum if key == "busy" else median)(r[key] for r in runs), 3)
                for key in runs[0]
            }, flush=True)
