"""Regression tests for foreign-key lookups during hourly Fleet maintenance."""

import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fleet.sugarfleet import create_app, db, telemetry


MIGRATION = "0010_maintenance_foreign_keys.sql"
NOW = 2_000_000_000
DAY = 86400


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.app = create_app({
            "DATABASE": str(Path(directory.name) / "fleet.db"),
            "TESTING": True,
            "SECRET_KEY": "s" * 32,
            "IP_GEOLOCATION_ENABLED": False,
        })
        context = self.app.app_context()
        context.push()
        self.addCleanup(context.pop)
        self.conn = db.get_db()

    def test_concurrent_upgrade_and_rerun_with_existing_index(self):
        conn = self.conn
        # Simulate a populated database with one of the indexes already installed.
        conn.execute("DROP INDEX commands_audit_event")
        conn.execute("DELETE FROM schema_migrations WHERE version=?", (MIGRATION,))
        self.seed_history()
        conn.commit()
        before = self.history()
        barrier = threading.Barrier(2, timeout=10)

        def upgrade():
            with self.app.app_context():
                connection = db.get_db()
                barrier.wait()
                db.migrate()
                return connection.total_changes

        with ThreadPoolExecutor(max_workers=2) as pool:
            workers = [pool.submit(upgrade) for _ in range(2)]
            self.assertEqual(sorted(worker.result() for worker in workers), [0, 1])
        changes = conn.total_changes
        db.migrate()
        self.assertEqual(conn.total_changes, changes)
        self.assertEqual(self.history(), before)
        self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(conn.execute(
            "SELECT count(*) FROM schema_migrations WHERE version=?", (MIGRATION,)
        ).fetchone()[0], 1)
        self.assert_indexed_deletes()

    def assert_indexed_deletes(self):
        for parent, child, index in (
            ("audit_events", "commands", "commands_audit_event"),
            ("devices", "audit_events", "audit_events_target_device"),
        ):
            # Inspect the implicit FK check on a parent delete, independently
            # of the index also eligible for prune_history's NOT IN subquery.
            plan = [row[3] for row in self.conn.execute(
                f"EXPLAIN QUERY PLAN DELETE FROM {parent} WHERE id=?", (1,)
            )]
            self.assertTrue(any(f"SEARCH {child} " in step and index in step for step in plan), plan)

    def history(self):
        return [
            self.conn.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
            for table in ("devices", "audit_events", "commands")
        ]

    def seed_history(self):
        self.conn.executemany(
            """INSERT INTO devices(id,installation_id,credential_hash,hardware,management_protocol,
                                   first_seen,last_seen,last_checkin_at,firmware_version,timezone)
               VALUES(?,?,'test','test',1,?,?,?,'1.0.0','UTC')""",
            [(1, "active", 1, NOW, NOW), (2, "stale", 1, 1, None),
             (3, "boundary", NOW - DAY, NOW - DAY, None)],
        )
        cutoff = NOW - 180 * DAY
        self.conn.executemany(
            """INSERT INTO audit_events(id,administrator,action,target_device_id,summary_json,created_at,result)
               VALUES(?,'test','queue_command',?,'{}',?,'queued')""",
            [(1, 1, 1), (2, 1, 1), (3, 2, NOW), (4, None, cutoff), (5, 1, 1), (6, 1, cutoff - 1)],
        )
        self.conn.executemany(
            """INSERT INTO commands(id,device_id,type,payload_json,status,created_at,expires_at,administrator,audit_event_id)
               VALUES(?,?,'ping','{}',?,?,?,'test',?)""",
            [("live", 1, "queued", 1, NOW + DAY, 1),
             ("old", 1, "failed", NOW - 90 * DAY - 1, NOW, 2),
             ("stale", 2, "queued", NOW, NOW + DAY, 3),
             ("boundary", 1, "succeeded", NOW - 90 * DAY, NOW, 5)],
        )

    def test_hourly_cleanup_preserves_references_and_cutoff_boundaries(self):
        self.seed_history()
        conn = self.conn
        telemetry.maintenance(conn, NOW)
        self.assertEqual([tuple(r) for r in conn.execute(
            "SELECT id,installation_id FROM devices ORDER BY id"
        )], [(1, "active"), (3, "boundary")])
        self.assertEqual([tuple(r) for r in conn.execute(
            "SELECT id,target_device_id FROM audit_events ORDER BY id"
        )], [(1, 1), (3, None), (4, None), (5, 1)])
        self.assertEqual([tuple(r) for r in conn.execute(
            "SELECT id,device_id,status,audit_event_id FROM commands ORDER BY id"
        )], [("boundary", 1, "succeeded", 5), ("live", 1, "queued", 1)])
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM audit_events WHERE id=1")
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("UPDATE audit_events SET target_device_id=2 WHERE id=3")
        self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
