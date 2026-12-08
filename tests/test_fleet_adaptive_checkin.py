"""Unit tests for adaptive Fleet check-in cadence and aligned connectivity windows."""

import json
import os
import tempfile
import unittest
import uuid

from fleet.sugarfleet import create_app, rollouts
from fleet.sugarfleet.db import close_thread_connections, get_db
from fleet.sugarfleet.security import hash_device_credential
from fleet.sugarfleet.util import (
    connectivity_state,
    delayed_window_seconds,
    now_epoch,
    online_window_seconds,
)

CREDENTIAL = "CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC"
SECRET = "s" * 32


class FleetAdaptiveCheckinTests(unittest.TestCase):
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
                "DEVICE_CHECKIN_SECONDS": 300,
                "DEVICE_IDLE_CHECKIN_SECONDS": 1800,
            }
        )
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["github_login"] = "admin"
            session["csrf_token"] = "csrf-adaptive"
        self.admin_headers = {"X-CSRF-Token": "csrf-adaptive"}
        self.device_headers = {"Authorization": "Bearer " + CREDENTIAL}

    def tearDown(self):
        close_thread_connections()
        self.temp.cleanup()

    def _insert_device(self, *, last_seen=None, firmware="1.0.0"):
        installation_id = str(uuid.uuid4())
        now = now_epoch()
        seen = now if last_seen is None else last_seen
        with self.app.app_context():
            conn = get_db()
            cursor = conn.execute(
                "INSERT INTO devices(installation_id,credential_hash,hardware,management_protocol,"
                "first_seen,last_seen,last_checkin_at,firmware_version,channel,timezone,verification_state,capabilities_json) "
                "VALUES(?,?,?,1,?,?,?,?,'stable','UTC','verified',?)",
                (
                    installation_id,
                    hash_device_credential(CREDENTIAL, SECRET),
                    "ulanzi-tc001-esp32-4mb",
                    seen,
                    seen,
                    seen,
                    firmware,
                    json.dumps(["fleet_rollout_v1"]),
                ),
            )
            conn.commit()
            return cursor.lastrowid, installation_id

    def _checkin_payload(self, installation_id, firmware="1.0.0"):
        return {
            "installation_id": installation_id,
            "firmware_version": firmware,
            "channel": "stable",
            "uptime_seconds": 1200,
            "capabilities": ["fleet_rollout_v1"],
            "health_codes": [],
        }

    def test_idle_checkin_uses_idle_cadence_and_drops_to_active_on_command_or_offer(self):
        device_id, installation_id = self._insert_device()

        # Idle device receives 1800s cadence.
        res = self.client.post(
            "/device/v1/check-in",
            json=self._checkin_payload(installation_id),
            headers=self.device_headers,
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["next_checkin_seconds"], 1800)

        # Queued command drops cadence back to active 300s.
        now = now_epoch()
        cmd_res = self.client.post(
            f"/admin/api/devices/{device_id}/commands",
            json={"type": "ota_check", "payload": {}},
            headers=self.admin_headers,
        )
        self.assertEqual(cmd_res.status_code, 201)
        res = self.client.post(
            "/device/v1/check-in",
            json=self._checkin_payload(installation_id),
            headers=self.device_headers,
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.get_json()["commands"]), 1)
        self.assertEqual(res.get_json()["next_checkin_seconds"], 300)

        # Mark command acknowledged so device is idle again, then create an active rollout.
        with self.app.app_context():
            conn = get_db()
            conn.execute("UPDATE commands SET status='succeeded' WHERE device_id=?", (device_id,))
            rel = conn.execute(
                "INSERT INTO releases(version,channel,manifest_url,firmware_url,firmware_sha256,"
                "firmware_size,published_at,imported_at,approved_by,metadata_complete) "
                "VALUES('1.1.0','stable','https://example.com/1.1.0.json','https://example.com/1.1.0.bin',"
                "?,1000,'2026-09-12T00:00:00Z',1,'admin',1)",
                ("a" * 64,),
            )
            conn.commit()
            rollouts.create(
                conn,
                {
                    "release_id": rel.lastrowid,
                    "kind": "stable",
                    "percent": 100,
                },
                "admin",
            )
            conn.commit()
        res = self.client.post(
            "/device/v1/check-in",
            json=self._checkin_payload(installation_id),
            headers=self.device_headers,
        )
        self.assertEqual(res.status_code, 200)
        self.assertIsNotNone(res.get_json()["update_offer"])
        self.assertEqual(res.get_json()["next_checkin_seconds"], 300)

    def test_connectivity_thresholds_align_with_idle_cadence(self):
        self.assertEqual(online_window_seconds(300), 600)
        self.assertEqual(delayed_window_seconds(300), 1800)
        self.assertEqual(online_window_seconds(1800), 3600)
        self.assertEqual(delayed_window_seconds(1800), 7200)

        now = now_epoch()
        # 25 minutes ago: offline/delayed under 300s, but still ONLINE under 1800s!
        self.assertEqual(
            connectivity_state(now - 25 * 60, now=now, expected_checkin_seconds=1800),
            "online",
        )
        # 80 minutes ago: DELAYED under 1800s (between 60m and 120m).
        self.assertEqual(
            connectivity_state(now - 80 * 60, now=now, expected_checkin_seconds=1800),
            "delayed",
        )
        # 150 minutes ago: OFFLINE under 1800s (> 120m).
        self.assertEqual(
            connectivity_state(now - 150 * 60, now=now, expected_checkin_seconds=1800),
            "offline",
        )

        # Verify /admin/api/devices state filter & /admin/api/overview online count align!
        _, id_online = self._insert_device(last_seen=now - 25 * 60)
        _, id_delayed = self._insert_device(last_seen=now - 80 * 60)
        _, id_offline = self._insert_device(last_seen=now - 150 * 60)

        online_res = self.client.get("/admin/api/devices?state=online")
        self.assertEqual(online_res.status_code, 200)
        online_ids = [d["installation_id"] for d in online_res.get_json()["devices"]]
        self.assertEqual(online_ids, [id_online])
        self.assertEqual(online_res.get_json()["devices"][0]["connectivity"], "online")

        delayed_res = self.client.get("/admin/api/devices?state=delayed")
        self.assertEqual(
            [d["installation_id"] for d in delayed_res.get_json()["devices"]],
            [id_delayed],
        )

        offline_res = self.client.get("/admin/api/devices?state=offline")
        self.assertEqual(
            [d["installation_id"] for d in offline_res.get_json()["devices"]],
            [id_offline],
        )

        overview_res = self.client.get("/admin/api/overview")
        self.assertEqual(overview_res.status_code, 200)
        self.assertEqual(overview_res.get_json()["counts"]["online"], 1)

    def test_config_validation_rejects_invalid_checkin_intervals(self):
        with self.assertRaises(ValueError):
            create_app(
                {
                    "TESTING": True,
                    "DATABASE": self.db_path,
                    "SECRET_KEY": SECRET,
                    "DEVICE_CHECKIN_SECONDS": 30,
                }
            )
        with self.assertRaises(ValueError):
            create_app(
                {
                    "TESTING": True,
                    "DATABASE": self.db_path,
                    "SECRET_KEY": SECRET,
                    "DEVICE_IDLE_CHECKIN_SECONDS": -10,
                }
            )
        with self.assertRaises(ValueError):
            create_app(
                {
                    "TESTING": True,
                    "DATABASE": self.db_path,
                    "SECRET_KEY": SECRET,
                    "DEVICE_IDLE_CHECKIN_SECONDS": 86400,
                }
            )

    def test_coalesced_fast_path_also_returns_idle_checkin_seconds(self):
        coalesced_db = os.path.join(self.temp.name, "coalesced_adaptive.db")
        app = create_app(
            {
                "TESTING": True,
                "DATABASE": coalesced_db,
                "SECRET_KEY": SECRET,
                "DEVICE_CREDENTIAL_PEPPER": SECRET,
                "DEVICE_CHECKIN_SECONDS": 300,
                "DEVICE_IDLE_CHECKIN_SECONDS": 1800,
                "HEARTBEAT_COALESCE_SECONDS": 60.0,
            }
        )
        try:
            installation_id = str(uuid.uuid4())
            now = now_epoch()
            with app.app_context():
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
                        "1.0.0",
                        json.dumps(["fleet_rollout_v1"]),
                    ),
                )
                conn.commit()
            client = app.test_client()
            # First check-in populates state, second hits coalesced fast path!
            payload = self._checkin_payload(installation_id)
            r1 = client.post("/device/v1/check-in", json=payload, headers=self.device_headers)
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r1.get_json()["next_checkin_seconds"], 1800)

            r2 = client.post(
                "/device/v1/check-in",
                json=dict(payload, uptime_seconds=1500),
                headers=self.device_headers,
            )
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r2.get_json()["next_checkin_seconds"], 1800)
            self.assertEqual(app.extensions["heartbeat_buffer"].pending_count, 1)
        finally:
            app.extensions["heartbeat_buffer"].stop(timeout=2.0)


if __name__ == "__main__":
    unittest.main()
