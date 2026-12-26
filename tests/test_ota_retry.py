"""Dropped firmware downloads: the production updater, Fleet client and service.

Each `boot` runs tests/test_ota_retry.cpp, which compiles the real firmware
sources, and answers its requests with the real Fleet application.
"""

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from fleet.sugarfleet import create_app
from fleet.sugarfleet.db import get_db
from fleet.sugarfleet.security import hash_device_credential

ROOT = pathlib.Path(__file__).resolve().parents[1]
ARDUINO_JSON = ROOT / ".pio/libdeps/esp32dev/ArduinoJson/src"
SDK_HEADERS = """Arduino.h HTTPClient.h Preferences.h WiFiClient.h WiFiClientSecure.h
esp_app_format.h esp_heap_caps.h esp_ota_ops.h esp_partition.h esp_system.h mbedtls/base64.h
mbedtls/md.h mbedtls/net_sockets.h mbedtls/pk.h mbedtls/sha256.h mbedtls/ssl.h""".split()
SOURCES = """ota_manager fleet_manager fleet_policy ota_policy ota_manifest
ota_boot_validation semver""".split()
CLOCK = "0d9189e2-117a-42b8-95c1-8fc88f23a8a4"
CREDENTIAL = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY"
HOUR = 3600
DAY = 86400
WINDOW = 20800 * DAY + 3 * HOUR  # The default nightly window opens at 3 AM.
DROPS = ["closed", "stalled", "refused", "http_408", "http_429", "http_503"]


class OtaRetryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not ARDUINO_JSON.exists():
            raise unittest.SkipTest("Install pinned firmware dependencies first")
        build = tempfile.TemporaryDirectory()
        cls.addClassCleanup(build.cleanup)
        tmp = pathlib.Path(build.name)
        (tmp / "mbedtls").mkdir()
        for header in SDK_HEADERS:
            (tmp / header).write_text('#include "ota_host.h"\n')
        cls.clock = str(tmp / "clock")
        subprocess.run([
            "c++", "-std=c++17", "-O1", "-DSUGARCLOCK_VERSION=host_version",
            "-I", str(tmp), "-Iinclude", "-Itests", "-I", str(ARDUINO_JSON),
            "tests/test_ota_retry.cpp", *[f"src/{name}.cpp" for name in SOURCES], "-o", cls.clock,
        ], cwd=ROOT, check=True)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.now = WINDOW - HOUR
        for name, module in list(sys.modules.items()):
            if name.startswith("fleet.sugarfleet") and hasattr(module, "now_epoch"):
                patch = mock.patch.object(module, "now_epoch", lambda: self.now)
                patch.start()
                self.addCleanup(patch.stop)
        self.app = create_app({
            "TESTING": True, "DATABASE": os.path.join(temp.name, "fleet.db"), "SECRET_KEY": "s" * 32,
            "GITHUB_ALLOWLIST": ["admin"], "SESSION_COOKIE_SECURE": False,
        })
        self.service = self.app.test_client()
        with self.service.session_transaction() as session:
            session["github_login"] = "admin"
            session["csrf_token"] = "token"
        self.nvs = pathlib.Path(temp.name, "nvs")
        self.identity = f"sugarfleet/id\n{CLOCK}\nsugarfleet/credential\n{CREDENTIAL}\nsugarfleet/registered\n1\n"
        # An all-day window, so only the retry rules decide when attempts start.
        self.nvs.write_text(self.identity + "sugarfleet/window_start\n0\nsugarfleet/window_end\n0\n")
        self.rollout = None
        self.offline = lambda now: False

    def query(self, sql, *args):
        with self.app.app_context():
            rows = get_db().execute(sql, args).fetchall()
            get_db().commit()
        return rows

    def publish(self, digest):
        self.query(
            "INSERT INTO devices(installation_id,credential_hash,hardware,management_protocol,first_seen,"
            "last_seen,last_checkin_at,firmware_version,timezone,capabilities_json) "
            "VALUES(?,?,'ulanzi-tc001-esp32-4mb',1,?,?,?,'0.4.2','UTC','[\"fleet_rollout_v1\"]')",
            CLOCK, hash_device_credential(CREDENTIAL, "s" * 32), self.now, self.now, self.now)
        self.query(
            "INSERT INTO releases(version,channel,manifest_url,firmware_url,firmware_sha256,firmware_size,"
            "published_at,imported_at,approved_by) VALUES('0.5.0','stable','https://example.com/m.json',"
            "'https://example.com/fw.bin',?,40000,'2026-12-26T00:00:00Z',1,'admin')", digest)
        response = self.admin("/admin/api/rollouts", {"release_id": 1, "kind": "stable", "percentage": 100})
        self.rollout = response["rollout"]["id"] if "rollout" in response else response["id"]

    def admin(self, path, value, method="POST"):
        response = self.service.open(path, method=method, json=value, headers={"X-CSRF-Token": "token"})
        self.assertIn(response.status_code, (200, 201), response.data)
        return response.get_json()

    def boot(self, faults="", start=WINDOW, seconds=HOUR, version="0.4.2", automatic=True, action="", during=None):
        """Power the clock on and return its log; NVS carries over to the next boot."""
        process = subprocess.Popen(
            [self.clock, str(self.nvs), str(start), str(seconds), version, str(int(automatic)), action, faults],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        log = []
        with process:
            for line in process.stdout:
                kind, _, rest = line.rstrip("\n").partition(" ")
                if kind == "SHA":
                    if self.rollout is None:
                        self.publish(rest)
                    continue
                if kind != "POST":
                    log.append((kind, rest))
                    if during:
                        during(kind, rest)
                    continue
                now, path, body = rest.split(" ", 2)
                self.now = int(now)
                if self.offline(self.now):
                    code, reply = -1, ""
                else:
                    response = self.service.post(path, data=body, content_type="application/json",
                                                 headers={"Authorization": "Bearer " + CREDENTIAL})
                    code, reply = response.status_code, json.dumps(response.get_json())
                    if path.endswith("/result"):
                        value = json.loads(body)
                        log.append(("RESULT", value["status"] + "/" + value.get("reason", "")))
                    if path.endswith("/authorize"):
                        log.append(("AUTHORIZE", str(code)))
                process.stdin.write(f"{code}\n{reply}\n")
                process.stdin.flush()
        self.assertEqual(process.returncode, 0, log)
        return log

    def times(self, log, kind="DOWNLOAD"):
        return [int(value) for name, value in log if name == kind]

    def target(self):
        return tuple(self.query("SELECT status,reason FROM rollout_targets")[0])

    def test_each_transport_failure_recovers_without_an_administrator(self):
        for fault in DROPS:
            with self.subTest(fault=fault):
                self.doCleanups()
                self.setUp()
                log = self.boot(fault)
                self.assertIn(("RESULT", "deferred/download_interrupted"), log)
                self.assertEqual(log[-1], ("RESTART", ""))
                first, second = self.times(log)
                # At least two CGM readings can arrive between the attempts.
                self.assertGreaterEqual(second - first, 15 * 60)
                self.assertEqual(log.count(("AUTHORIZE", "200")), 2)
                self.assertEqual(log.count(("BOOTABLE", "")), 1)
                self.boot(start=self.now + 60, seconds=600, version="0.5.0")
                self.assertEqual(self.target()[0], "boot_validated")

    def test_permanent_failures_stay_final(self):
        authorized = ["wrong_size", "corrupt", "begin_failed", "write_failed", "bad_image",
                      "wrong_image_version", "boot_failed", "untrusted", "http_404", "http_403"]
        for fault in authorized + ["bad_signature", "wrong_version", "wrong_channel", "wrong_digest"]:
            with self.subTest(fault=fault):
                self.doCleanups()
                self.setUp()
                log = self.boot(fault)
                self.assertEqual(self.target(), ("failed", "update_failed"))
                self.assertEqual(len(self.times(log, "ATTEMPT")), 1)
                self.assertEqual(log.count(("AUTHORIZE", "200")), int(fault in authorized))
                self.assertNotIn(("BOOTABLE", ""), log)

    def test_rollback_after_a_retried_download_stays_final(self):
        self.boot("closed")
        # The new image never validated, so the bootloader brought back the old one.
        log = self.boot(start=self.now + 60, seconds=DAY)
        self.assertEqual(self.target(), ("rolled_back", "rollback_detected"))
        self.assertEqual(self.times(log), [])

    def test_a_connection_that_always_drops_stops_after_five_downloads(self):
        log = self.boot(",".join(["closed"] * 9), seconds=DAY)
        starts = self.times(log)
        self.assertEqual(len(starts), 5)
        waits = [later - earlier for earlier, later in zip(starts, starts[1:])]
        for wait, minimum in zip(waits, (15, 30, 60, 120)):
            self.assertGreaterEqual(wait, minimum * 60)
            self.assertLess(wait, minimum * 60 + 700)
        self.assertEqual(self.target(), ("failed", "update_failed"))
        self.assertNotIn(("BOOTABLE", ""), log)
        # An administrator retry is a new target with a fresh allowance.
        self.admin(f"/admin/api/rollouts/{self.rollout}/retry", {})
        self.assertEqual(self.boot("closed", start=self.now + 60, seconds=2 * HOUR)[-1], ("RESTART", ""))

    def test_restarts_cannot_reset_the_limit_or_the_wait(self):
        downloads, start = [], WINDOW
        for _ in range(60):
            log = self.boot(",".join(["closed"] * 9), start=start, seconds=900)
            downloads += self.times(log)
            start += 960
        self.assertEqual(len(downloads), 5)
        self.assertGreaterEqual(downloads[1] - downloads[0], 15 * 60)
        self.assertEqual(self.target()[0], "failed")

    def test_retries_stay_inside_the_nightly_window(self):
        self.nvs.write_text(self.identity)
        log = self.boot(",".join(["closed"] * 9), seconds=5 * DAY)
        starts = self.times(log)
        self.assertEqual(len(starts), 5)
        self.assertTrue(all(start % DAY // HOUR == 3 for start in starts), starts)
        self.assertEqual(self.target()[0], "failed")

    def test_turning_automatic_updates_off_stops_retries(self):
        self.assertEqual(len(self.times(self.boot("closed", seconds=600))), 1)
        self.assertEqual(self.target(), ("deferred", "download_interrupted"))
        log = self.boot(start=WINDOW + 700, seconds=2 * DAY, automatic=False)
        self.assertEqual(self.times(log, "ATTEMPT"), [])

    def test_pausing_the_rollout_stops_retries(self):
        def pause(kind, _):
            if kind == "DOWNLOAD":
                self.admin(f"/admin/api/rollouts/{self.rollout}", {"paused": True}, "PATCH")
        log = self.boot("closed", seconds=2 * DAY, during=pause)
        self.assertEqual(len(self.times(log)), 1)
        self.admin(f"/admin/api/rollouts/{self.rollout}", {"paused": False}, "PATCH")
        self.assertEqual(self.boot(start=WINDOW + 2 * DAY)[-1], ("RESTART", ""))

    def test_a_dropped_manual_install_never_becomes_automatic(self):
        noon = WINDOW + 9 * HOUR
        log = self.boot("closed", start=noon, seconds=2 * DAY, automatic=False, action="install")
        self.assertEqual(len(self.times(log, "ATTEMPT")), 1)
        self.assertEqual(self.target()[0], "deferred")
        # A check is not permission to install, but another button press is.
        log = self.boot(start=noon + 2 * DAY, seconds=600, automatic=False, action="check")
        self.assertEqual(self.times(log, "ATTEMPT"), [])
        log = self.boot(start=noon + 3 * DAY, seconds=600, automatic=False, action="install")
        self.assertEqual(log[-1], ("RESTART", ""))

    def test_a_new_button_press_skips_the_wait(self):
        noon = WINDOW + 9 * HOUR
        self.boot("closed", start=noon, seconds=300, action="install")
        log = self.boot(start=noon + 310, seconds=300, action="install")
        self.assertEqual(log[-1], ("RESTART", ""))

    def test_power_loss_during_a_download_is_still_final(self):
        for faults in ("power", "closed,power"):
            with self.subTest(faults=faults):
                self.doCleanups()
                self.setUp()
                log = self.boot(faults)
                self.assertEqual(log[-1], ("POWER", ""))
                self.assertNotIn(("BOOTABLE", ""), log)
                log = self.boot(start=self.now + 60, seconds=DAY)
                self.assertEqual(self.times(log), [])
                self.assertEqual(self.target(), ("failed", "interrupted"))

    def test_an_unreachable_service_delays_but_keeps_the_retry(self):
        self.offline = lambda now: WINDOW + 100 < now < WINDOW + 6 * HOUR
        log = self.boot("closed", seconds=2 * DAY)
        self.assertIn(("RESULT", "deferred/download_interrupted"), log)
        self.assertEqual(log[-1], ("RESTART", ""))
        self.assertGreaterEqual(self.times(log)[1], WINDOW + 6 * HOUR)

    def test_a_manifest_failure_before_the_retry_does_not_use_an_attempt(self):
        log = self.boot("closed,manifest_lost,closed,closed,closed,closed", seconds=DAY)
        self.assertEqual(len(self.times(log, "ATTEMPT")), 6)
        self.assertEqual(len(self.times(log)), 5)

    def test_waiting_for_a_retry_never_looks_finished(self):
        log = self.boot("closed", seconds=900)
        states = [value for kind, value in log if kind == "STATE"]
        self.assertEqual(states[-1], "deferred|download_interrupted|")
        # After a restart the reason survives as the last error.
        states = [value for kind, value in self.boot(start=WINDOW + 960, seconds=60) if kind == "STATE"]
        self.assertEqual(states[-1], "idle||firmware_short_read")


if __name__ == "__main__":
    unittest.main()
