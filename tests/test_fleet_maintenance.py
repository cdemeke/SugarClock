"""Exercise the whole admin -> check-in -> command -> telemetry loop."""

import os
import tempfile
import unittest
import uuid

from fleet.sugarfleet import create_app
from fleet.sugarfleet.db import get_db
from fleet.sugarfleet.security import hash_device_credential
from fleet.sugarfleet.util import now_epoch

PATH = "/admin/api/maintenance-window"
CHANGE = dict(start="02:00", end="05:00", revision=0)
DEFAULT = dict(
    start="03:00",
    end="04:00",
    days=list(range(7)),
    timezone="EST5EDT,M3.2.0,M11.1.0",
    automatic_install=True,
)


class WindowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app = create_app(
            dict(
                TESTING=True,
                DATABASE=os.path.join(temp.name, "fleet.db"),
                SECRET_KEY="s" * 32,
                GITHUB_ALLOWLIST=["admin"],
                SESSION_COOKIE_SECURE=False,
            )
        )
        self.c = self.app.test_client()
        self.admin = {"X-CSRF-Token": "test"}
        with self.c.session_transaction() as s:
            s["github_login"] = "admin"
            s["csrf_token"] = "test"
        self.installation = str(uuid.uuid4())
        credential = "A" * 43
        self.auth = {"Authorization": "Bearer " + credential}
        with self.app.app_context():
            db = get_db()
            db.execute(
                """INSERT INTO devices(installation_id,credential_hash,hardware,management_protocol,first_seen,last_seen,firmware_version,timezone,verification_state)
                VALUES(?,?,'ulanzi-tc001-esp32-4mb',1,?,?,'0.3.10','UTC','verified')""",
                (
                    self.installation,
                    hash_device_credential(credential, "s" * 32),
                    now_epoch(),
                    now_epoch(),
                ),
            )
            db.commit()

    def check(self, window=DEFAULT, capable=True, managed_capable=True):
        capabilities = []
        if capable:
            capabilities.append("fleet_rollout_v1")
            if managed_capable:
                capabilities.append("fleet_managed_window_v1")
        body = dict(
            installation_id=self.installation,
            firmware_version="0.3.10",
            channel="stable",
            uptime_seconds=300,
            capabilities=capabilities,
        )
        if window is not None:
            body["maintenance_window"] = window
        response = self.c.post("/device/v1/check-in", json=body, headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(response.json["update_offer"])
        return response.json["commands"]

    def save(self, **changes):
        res = self.c.post(PATH, headers=self.admin, json={**CHANGE, **changes})
        self.assertEqual(res.status_code, 200, res.text)
        return res.json

    def test_protected_validated_and_revision_checked(self):
        self.assertEqual(self.app.test_client().get(PATH).status_code, 401)
        self.assertEqual(self.c.post(PATH, json=CHANGE).status_code, 403)
        self.assertEqual(self.c.get(PATH).headers["Cache-Control"], "no-store")
        for invalid in [
            dict(start="05:00"),
            dict(end="28:00"),
            dict(automatic_install=True),
            dict(revision=False),
        ]:
            self.assertEqual(
                self.c.post(
                    PATH, headers=self.admin, json={**CHANGE, **invalid}
                ).status_code,
                400,
            )
        self.assertEqual(self.save()["revision"], 1)
        self.assertEqual(
            self.c.post(PATH, headers=self.admin, json=CHANGE).status_code, 409
        )
        self.assertEqual(self.save(revision=1)["revision"], 1)

    def test_command_keeps_timezone_and_requires_telemetry_for_confirmation(self):
        self.assertEqual(self.check(), [])
        self.assertEqual(self.save()["counts"]["waiting"], 1)
        [cmd] = self.check()
        self.assertEqual(cmd["type"], "set_maintenance_window")
        self.assertEqual(cmd["payload"], dict(DEFAULT, start="02:00", end="05:00"))
        self.assertEqual(self.check()[0]["id"], cmd["id"])
        res = self.c.post(
            "/device/v1/commands/" + cmd["id"] + "/result",
            headers=self.auth,
            json=dict(installation_id=self.installation, status="succeeded"),
        )
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(self.c.get(PATH).json["counts"]["confirmed"], 0)
        self.assertEqual(self.check(cmd["payload"]), [])
        self.assertEqual(self.c.get(PATH).json["counts"]["confirmed"], 1)
        self.save(revision=1, start="23:00", end="02:00")
        [second] = self.check(cmd["payload"])
        self.assertEqual(second["payload"]["start"], "23:00")
        self.assertEqual(self.c.get(PATH).json["counts"]["sent"], 1)
        self.assertEqual(self.check(second["payload"]), [])
        self.assertEqual(self.c.get(PATH).json["counts"]["confirmed"], 1)
        with self.app.app_context():
            self.assertEqual(
                get_db()
                .execute(
                    "SELECT count(*) FROM audit_events WHERE action='queue_command' AND administrator='admin'"
                )
                .fetchone()[0],
                2,
            )

    def test_no_stale_delivery_after_optout(self):
        self.save()
        [cmd] = self.check()
        self.assertEqual(self.check(dict(DEFAULT, automatic_install=False)), [])
        with self.app.app_context():
            self.assertEqual(
                get_db()
                .execute("SELECT status FROM commands WHERE id=?", (cmd["id"],))
                .fetchone()[0],
                "expired",
            )
        self.assertEqual(self.c.get(PATH).json["counts"]["disabled"], 1)

    def test_custom_disabled_legacy_and_missing_excluded(self):
        self.save()
        for window in (
            dict(DEFAULT, start="23:00", end="00:00"),
            dict(DEFAULT, days=[0]),
            dict(DEFAULT, automatic_install=False),
            dict(DEFAULT, start="02:00", end="05:00"),
            None,
        ):
            self.assertEqual(self.check(window), [])
        self.assertEqual(self.check(capable=False), [])
        self.assertEqual(self.c.get(PATH).json["counts"]["unsupported"], 1)
        # Firmware without fleet_managed_window_v1 must not receive automatic
        # set_maintenance_window commands (which would lock out local edits).
        self.assertEqual(self.check(capable=True, managed_capable=False), [])
        self.assertEqual(self.c.get(PATH).json["counts"]["unsupported"], 1)
        self.save(revision=1, start="01:00")
        self.assertEqual(self.check(dict(DEFAULT, start="02:00", end="05:00")), [])

    def test_pending_manual_command_takes_precedence(self):
        self.save()
        res = self.c.post(
            "/admin/api/devices/1/commands",
            headers=self.admin,
            json=dict(type="ota_pause", payload=dict(paused=True)),
        )
        self.assertEqual(res.status_code, 201)
        [cmd] = self.check()
        self.assertEqual(cmd["type"], "ota_pause")

    def test_revision_supersedes_inflight_and_pruning_keeps_managed_schedule(self):
        self.save()
        [original] = self.check()
        self.save(revision=1, start="01:00")
        [replacement] = self.check()
        self.assertNotEqual(original["id"], replacement["id"])
        self.assertEqual(replacement["payload"]["start"], "01:00")
        # The next check-in proves application even if the receipt was lost.
        self.assertEqual(self.check(replacement["payload"]), [])
        with self.app.app_context():
            db = get_db()
            db.execute("DELETE FROM commands WHERE status='expired'")
            db.commit()
        self.assertEqual(self.c.get(PATH).json["counts"]["confirmed"], 1)
        self.save(revision=2, start="03:00", end="04:00")
        [reset] = self.check(replacement["payload"])
        self.assertEqual(reset["payload"], DEFAULT)

    def test_recheck_custom_schedule_and_timezone_before_redelivery(self):
        self.save()
        [original] = self.check()
        # Timezone change expires the stale command and re-queues with the new timezone.
        [updated] = self.check(dict(DEFAULT, timezone="UTC"))
        self.assertNotEqual(updated["id"], original["id"])
        self.assertEqual(updated["payload"]["timezone"], "UTC")
        with self.app.app_context():
            record = (
                get_db()
                .execute("SELECT status FROM commands WHERE id=?", (original["id"],))
                .fetchone()
            )
            self.assertEqual(record["status"], "expired")
        # Switching to a custom schedule expires the pending command without re-queuing.
        self.assertEqual(self.check(dict(DEFAULT, timezone="UTC", start="09:00")), [])
        with self.app.app_context():
            record = (
                get_db()
                .execute("SELECT status FROM commands WHERE id=?", (updated["id"],))
                .fetchone()
            )
            self.assertEqual(record["status"], "expired")

    def test_expired_command_retries_once_conflict_or_ttl_clears(self):
        self.save()
        [original] = self.check()
        res = self.c.post(
            "/admin/api/devices/1/commands",
            headers=self.admin,
            json=dict(type="config_patch", payload=dict(changes=dict(brightness=80))),
        )
        self.assertEqual(res.status_code, 201)
        [manual] = self.check()
        self.assertEqual(manual["type"], "config_patch")
        with self.app.app_context():
            status = (
                get_db()
                .execute("SELECT status FROM commands WHERE id=?", (original["id"],))
                .fetchone()["status"]
            )
            self.assertEqual(status, "expired")
        done = self.c.post(
            "/device/v1/commands/" + manual["id"] + "/result",
            headers=self.auth,
            json=dict(installation_id=self.installation, status="succeeded"),
        )
        self.assertEqual(done.status_code, 200)
        self.assertEqual(self.c.get(PATH).json["counts"]["waiting"], 1)
        [retried] = self.check()
        self.assertEqual(retried["type"], "set_maintenance_window")
        self.assertNotEqual(retried["id"], original["id"])

    def test_command_failure_is_visible_and_not_replayed_indefinitely(self):
        self.save()
        [cmd] = self.check()
        result = self.c.post(
            "/device/v1/commands/" + cmd["id"] + "/result",
            headers=self.auth,
            json=dict(
                installation_id=self.installation,
                status="failed",
                reason="invalid_payload",
            ),
        )
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(self.check(), [])
        self.assertEqual(self.c.get(PATH).json["counts"]["failed"], 1)
