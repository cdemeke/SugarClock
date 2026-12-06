"""Unit tests for Fleet SQLite pooling, hot-path indexing, write-amplification reduction, and background maintenance."""

import json
import os
import tempfile
import time
import unittest
import uuid
from unittest import mock

from fleet.sugarfleet import create_app, rollouts, telemetry
from fleet.sugarfleet.db import (
    close_thread_connections,
    get_db,
    reset_db_pool,
)
from fleet.sugarfleet.security import hash_device_credential
from fleet.sugarfleet.util import now_epoch

CREDENTIAL = "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB"
SECRET = "t" * 32


class FleetCostHotpathTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp.name, "fleet.db")
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": self.db_path,
                "SECRET_KEY": SECRET,
                "DEVICE_CREDENTIAL_PEPPER": SECRET,
                "GITHUB_ALLOWLIST": ["admin"],
                "SESSION_COOKIE_SECURE": False,
            }
        )
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["github_login"] = "admin"
            session["csrf_token"] = "csrf-hotpath"
        self.admin_headers = {"X-CSRF-Token": "csrf-hotpath"}
        self.device_headers = {"Authorization": "Bearer " + CREDENTIAL}

    def tearDown(self):
        worker = self.app.extensions.get("maintenance_worker")
        if worker is not None:
            worker.stop(timeout=2.0)
        close_thread_connections()
        self.temp.cleanup()

    def _insert_device(self, *, capable=True, firmware="1.0.0"):
        installation_id = str(uuid.uuid4())
        now = now_epoch()
        with self.app.app_context():
            conn = get_db()
            conn.execute(
                "INSERT INTO devices(installation_id,credential_hash,hardware,management_protocol,"
                "first_seen,last_seen,last_checkin_at,firmware_version,channel,timezone,verification_state,capabilities_json) "
                "VALUES(?,?,?,1,?,?,?,?,'stable','UTC','verified',?)",
                (
                    installation_id,
                    hash_device_credential(CREDENTIAL, SECRET),
                    "ulanzi-tc001-esp32-4mb",
                    now,
                    now,
                    now,
                    firmware,
                    json.dumps(["fleet_rollout_v1"] if capable else []),
                ),
            )
            conn.commit()
        return installation_id

    def _insert_release(self, version="1.1.0", channel="stable"):
        with self.app.app_context():
            conn = get_db()
            cursor = conn.execute(
                "INSERT INTO releases(version,channel,manifest_url,firmware_url,firmware_sha256,"
                "firmware_size,published_at,imported_at,approved_by,metadata_complete) "
                "VALUES(?,?,?,?,?,1,'2026-09-12T00:00:00Z',1,'admin',1)",
                (
                    version,
                    channel,
                    f"https://example.com/releases/{version}/{channel}.json",
                    f"https://example.com/{version}.bin",
                    "a" * 64,
                ),
            )
            conn.commit()
            return cursor.lastrowid

    def test_migration_0009_indexes_and_query_plans(self):
        with self.app.app_context():
            conn = get_db()
            indexes = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index'"
                ).fetchall()
            }
            for expected in (
                "rollouts_kind_id",
                "devices_last_seen",
                "commands_created_at",
                "audit_events_created_at",
            ):
                self.assertIn(expected, indexes)

            rollout_plan = " ".join(
                row[3]
                for row in conn.execute(
                    "EXPLAIN QUERY PLAN SELECT * FROM rollouts WHERE kind='stable' ORDER BY id DESC LIMIT 1"
                ).fetchall()
            )
            self.assertIn("rollouts_kind_id", rollout_plan)

            device_plan = " ".join(
                row[3]
                for row in conn.execute(
                    "EXPLAIN QUERY PLAN SELECT * FROM devices ORDER BY last_seen DESC"
                ).fetchall()
            )
            self.assertIn("devices_last_seen", device_plan)

    def test_pragmas_and_thread_local_connection_pool(self):
        with self.app.app_context():
            conn1 = get_db()
            self.assertEqual(conn1.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
            self.assertEqual(conn1.execute("PRAGMA synchronous").fetchone()[0], 1)  # NORMAL
            self.assertEqual(conn1.execute("PRAGMA temp_store").fetchone()[0], 2)  # MEMORY
            self.assertEqual(conn1.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(conn1.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
            self.assertEqual(conn1.execute("PRAGMA cache_size").fetchone()[0], -16000)
            # Start an uncommitted write and verify close_db rolls it back without closing pool.
            conn1.execute(
                "INSERT INTO blocked_identities(installation_id, blocked_at) VALUES (?, ?)",
                (str(uuid.uuid4()), now_epoch()),
            )
            self.assertTrue(conn1.in_transaction)

        with self.app.app_context():
            conn2 = get_db()
            self.assertIs(conn1, conn2)
            self.assertFalse(conn2.in_transaction)
            self.assertEqual(
                conn2.execute("SELECT COUNT(*) FROM blocked_identities").fetchone()[0], 0
            )

        # Switching app.config["DATABASE"] returns a separate pooled connection cleanly.
        other_db = os.path.join(self.temp.name, "other.db")
        other_app = create_app(
            {
                "TESTING": True,
                "DATABASE": other_db,
                "SECRET_KEY": SECRET,
                "DEVICE_CREDENTIAL_PEPPER": SECRET,
            }
        )
        with self.app.app_context():
            conn_a = get_db()
            self.app.config["DATABASE"] = other_db
            conn_b = get_db()
            self.assertIsNot(conn_a, conn_b)
            self.app.config["DATABASE"] = self.db_path
            self.assertIs(get_db(), conn_a)

        # Resetting the pool opens a fresh connection.
        reset_db_pool()
        with other_app.app_context():
            conn_c = get_db()
            self.assertIsNot(conn_c, conn_b)

    def test_unchanged_checkin_skips_redundant_writes_and_handles_downgrade(self):
        installation_id = self._insert_device(capable=True, firmware="1.0.0")
        release_id = self._insert_release(version="1.1.0", channel="stable")
        created = self.client.post(
            "/admin/api/rollouts",
            json={"release_id": release_id, "kind": "stable", "percentage": 100},
            headers=self.admin_headers,
        )
        self.assertEqual(created.status_code, 201)

        payload = {
            "installation_id": installation_id,
            "firmware_version": "1.0.0",
            "channel": "stable",
            "uptime_seconds": 100,
            "capabilities": ["fleet_rollout_v1"],
            "features": {
                "schema_version": 1,
                "data_source": "dexcom",
                "weather_enabled": True,
            },
            "health_codes": [],
        }

        # First check-in populates features and sets offered_at.
        first = self.client.post("/device/v1/check-in", json=payload, headers=self.device_headers)
        self.assertEqual(first.status_code, 200)
        self.assertIsNotNone(first.json["update_offer"])

        # Trace SQL on second unchanged check-in (only uptime_seconds advances).
        statements = []
        with self.app.app_context():
            conn = get_db()
            conn.set_trace_callback(statements.append)
        try:
            payload_next = dict(payload, uptime_seconds=160)
            second = self.client.post(
                "/device/v1/check-in", json=payload_next, headers=self.device_headers
            )
            self.assertEqual(second.status_code, 200)
            self.assertIsNotNone(second.json["update_offer"])
        finally:
            with self.app.app_context():
                get_db().set_trace_callback(None)

        joined = "\n".join(statements)
        # No redundant offered_at UPDATE on rollout_targets.
        self.assertNotIn("UPDATE rollout_targets SET offered_at", joined)
        # No redundant command expiry UPDATE when device has no queued/delivered commands.
        self.assertNotIn("UPDATE commands SET status='expired'", joined)
        # No redundant SELECT * FROM devices WHERE id=? after UPDATE.
        self.assertNotIn("SELECT * FROM devices WHERE id=", joined)
        # Steady-state device UPDATE does not rewrite heavy unchanged JSON columns.
        device_updates = [s for s in statements if s.startswith("UPDATE devices SET ")]
        self.assertEqual(len(device_updates), 1)
        self.assertNotIn("features_json", device_updates[0])
        self.assertNotIn("capabilities_json", device_updates[0])
        self.assertNotIn("health_json", device_updates[0])
        self.assertNotIn("maintenance_window_json", device_updates[0])
        # Rollout state was served from in-process cache (no rollouts/releases SELECTs).
        self.assertNotIn("FROM rollouts", joined)
        self.assertNotIn("FROM releases", joined)

        # Legacy firmware downgrade (omitting features) must still clear features_json.
        downgrade = {
            "installation_id": installation_id,
            "firmware_version": "0.9.0",
            "channel": "stable",
            "uptime_seconds": 10,
            "capabilities": [],
        }
        res = self.client.post("/device/v1/check-in", json=downgrade, headers=self.device_headers)
        self.assertEqual(res.status_code, 200)
        with self.app.app_context():
            row = get_db().execute(
                "SELECT features_json, features_reported_at, capabilities_json FROM devices WHERE installation_id=?",
                (installation_id,),
            ).fetchone()
            self.assertIsNone(row["features_json"])
            self.assertIsNone(row["features_reported_at"])
            self.assertEqual(row["capabilities_json"], "[]")

    def test_rollout_cache_invalidates_on_pause_and_authorize_is_unbuffered(self):
        installation_id = self._insert_device(capable=True, firmware="1.0.0")
        release_id = self._insert_release(version="1.1.0", channel="stable")
        created = self.client.post(
            "/admin/api/rollouts",
            json={"release_id": release_id, "kind": "stable", "percentage": 100},
            headers=self.admin_headers,
        ).json["rollout"]

        payload = {
            "installation_id": installation_id,
            "firmware_version": "1.0.0",
            "channel": "stable",
            "uptime_seconds": 30,
            "capabilities": ["fleet_rollout_v1"],
        }
        offer = self.client.post(
            "/device/v1/check-in", json=payload, headers=self.device_headers
        ).json["update_offer"]
        self.assertIsNotNone(offer)

        # Pausing immediately invalidates cache so the very next check-in gets None.
        self.assertEqual(
            self.client.patch(
                f"/admin/api/rollouts/{created['id']}",
                json={"paused": True},
                headers=self.admin_headers,
            ).status_code,
            200,
        )
        self.assertIsNone(
            self.client.post(
                "/device/v1/check-in", json=payload, headers=self.device_headers
            ).json["update_offer"]
        )
        self.assertEqual(
            self.client.post(
                f"/device/v1/updates/{offer['target_id']}/authorize",
                json={"installation_id": installation_id},
                headers=self.device_headers,
            ).status_code,
            409,
        )

    def test_maintenance_does_not_block_checkin_and_background_worker_runs(self):
        installation_id = self._insert_device(capable=True, firmware="1.0.0")
        payload = {
            "installation_id": installation_id,
            "firmware_version": "1.0.0",
            "channel": "stable",
            "uptime_seconds": 30,
            "capabilities": ["fleet_rollout_v1"],
        }
        with mock.patch(
            "fleet.sugarfleet.telemetry.maintenance",
            side_effect=AssertionError("maintenance must not run inside check_in"),
        ):
            response = self.client.post(
                "/device/v1/check-in", json=payload, headers=self.device_headers
            )
            self.assertEqual(response.status_code, 200)

        # No daily_metrics row was written by check_in itself.
        with self.app.app_context():
            count = get_db().execute("SELECT COUNT(*) FROM daily_metrics").fetchone()[0]
            self.assertEqual(count, 0)

        # Background daemon worker populates daily_metrics cleanly when enabled.
        worker = telemetry.MaintenanceWorker(
            self.db_path,
            interval_seconds=60,
            initial_delay_seconds=0.0,
            start=True,
        )
        try:
            deadline = time.monotonic() + 3.0
            while worker.runs < 1 and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertGreaterEqual(worker.runs, 1)
            self.assertIsNone(worker.last_error)
        finally:
            worker.stop(timeout=2.0)

        with self.app.app_context():
            count = get_db().execute("SELECT COUNT(*) FROM daily_metrics").fetchone()[0]
            self.assertEqual(count, 1)


if __name__ == "__main__":
    unittest.main()
