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
                "devices_installation_id_lower",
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
            self.assertEqual(conn1.execute("PRAGMA synchronous").fetchone()[0], 2)  # FULL by default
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

        # Resetting the pool opens a fresh connection; opt-in NORMAL synchronous works.
        reset_db_pool()
        with mock.patch.dict(os.environ, {"FLEET_SQLITE_SYNCHRONOUS": "NORMAL"}):
            with other_app.app_context():
                conn_c = get_db()
                self.assertIsNot(conn_c, conn_b)
                self.assertEqual(conn_c.execute("PRAGMA synchronous").fetchone()[0], 1)
        reset_db_pool()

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
        with mock.patch("fleet.sugarfleet.device.now_epoch", return_value=1_700_000_000):
            first = self.client.post(
                "/device/v1/check-in", json=payload, headers=self.device_headers
            )
        self.assertEqual(first.status_code, 200)
        self.assertIsNotNone(first.json["update_offer"])

        # Trace SQL on second unchanged check-in (only uptime_seconds advances).
        statements = []
        with self.app.app_context():
            conn = get_db()
            conn.set_trace_callback(statements.append)
        try:
            payload_next = dict(payload, uptime_seconds=160)
            with mock.patch("fleet.sugarfleet.device.now_epoch", return_value=1_700_000_300):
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
        # Diff happens under BEGIN IMMEDIATE and never re-reads devices AFTER UPDATE.
        update_idx = next(i for i, s in enumerate(statements) if s.startswith("UPDATE devices SET "))
        self.assertTrue(any(s == "BEGIN IMMEDIATE" for s in statements[:update_idx]))
        self.assertFalse(
            any("SELECT * FROM devices WHERE id=" in s for s in statements[update_idx:])
        )
        # Steady-state device UPDATE advances features_reported_at without rewriting heavy JSON blobs.
        device_updates = [s for s in statements if s.startswith("UPDATE devices SET ")]
        self.assertEqual(len(device_updates), 1)
        self.assertIn("features_reported_at=1700000300", device_updates[0])
        self.assertNotIn("features_json", device_updates[0])
        self.assertNotIn("capabilities_json", device_updates[0])
        self.assertNotIn("health_json", device_updates[0])
        self.assertNotIn("maintenance_window_json", device_updates[0])
        with self.app.app_context():
            reported_at = get_db().execute(
                "SELECT features_reported_at FROM devices WHERE installation_id=?",
                (installation_id,),
            ).fetchone()["features_reported_at"]
            self.assertEqual(reported_at, 1_700_000_300)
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

    def test_overlapping_checkins_do_not_mix_stale_and_new_fields(self):
        installation_id = self._insert_device(capable=True, firmware="1.0.0")
        from fleet.sugarfleet import device as device_mod

        orig_auth = device_mod._authenticated_device
        # Simulate another concurrent check-in committing channel='preview' & firmware='1.1.0'
        # right after Request B authenticated against the older row ('stable' / '1.0.0').
        def auth_then_interleave(inst_id):
            stale_row = orig_auth(inst_id)
            with self.app.app_context():
                other_conn = get_db()
                other_conn.execute(
                    "UPDATE devices SET channel='preview', firmware_version='1.1.0' WHERE id=?",
                    (stale_row["id"],),
                )
                other_conn.commit()
            return stale_row

        with mock.patch.object(
            device_mod, "_authenticated_device", side_effect=auth_then_interleave
        ):
            res = self.client.post(
                "/device/v1/check-in",
                json={
                    "installation_id": installation_id,
                    "firmware_version": "1.0.0",
                    "channel": "stable",
                    "timezone": "America/New_York",
                    "uptime_seconds": 500,
                    "capabilities": ["fleet_rollout_v1"],
                    "health_codes": [],
                },
                headers=self.device_headers,
            )
        self.assertEqual(res.status_code, 200)
        with self.app.app_context():
            row = get_db().execute(
                "SELECT channel, firmware_version, timezone FROM devices WHERE installation_id=?",
                (installation_id,),
            ).fetchone()
            # Request B must write its own coherent report ('stable', '1.0.0', 'America/New_York')
            # rather than skipping channel/firmware and leaving a mixed row!
            self.assertEqual(row["channel"], "stable")
            self.assertEqual(row["firmware_version"], "1.0.0")
            self.assertEqual(row["timezone"], "America/New_York")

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
