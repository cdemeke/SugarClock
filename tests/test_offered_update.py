"""The clock must show the update Fleet offers without treating it as permission to install."""
import json
import pathlib
import subprocess
import tempfile
import unittest

from fleet.sugarfleet.util import json_text
from tests import test_fleet_rollouts

ROOT = pathlib.Path(__file__).resolve().parents[1]


def between(source, start, end):
    begin = source.index(start)
    return source[begin:source.index(end, begin)]


class OfferedUpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        library = ROOT / ".pio/libdeps/esp32dev/ArduinoJson/src"
        if not library.exists():
            raise unittest.SkipTest("Install pinned firmware dependencies first")
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        tmp = pathlib.Path(cls.temp.name)
        ota = (ROOT / "src/ota_manager.cpp").read_text()
        (tmp / "offered_ota.inc").write_text(
            between(ota, "const char* ota_state_name(", "static bool state_is_busy(")
            + between(ota, "static int queued_worker_mode", "OtaRequestResult ota_request_check()")
            + between(ota, "void ota_init()", "static void validate_pending_image()")
            + ota[ota.index("void ota_get_status("):])
        fleet = (ROOT / "src/fleet_manager.cpp").read_text()
        offer = between(fleet, "static bool handle_command(", "bool fleet_authorize_update(")
        (tmp / "offered_fleet.inc").write_text(
            offer[offer.index("\n}\n") + 3:]
            + between(fleet, "static bool check_in(", "static void fleet_worker("))
        ble = between((ROOT / "src/ble_manager.cpp").read_text(), "void status(JsonObject o)", "void execute(")
        (tmp / "offered_ble.inc").write_text(
            "static void ota_section(JsonObject o) {\n" + ble[ble.index('o["pairing_open"]=windowOpen();') + 30:])
        cls.exe = str(tmp / "offered-update")
        subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror", "-Wno-unused-function",
                        "-Wno-unused-variable", "-Wno-unused-but-set-variable",
                        # GCC cannot see that the check-in's existing "HH:MM" text always fits.
                        # Older Clang does not know that flag, and would fail on it.
                        "-Wno-format-truncation", "-Wno-unknown-warning-option", "-Iinclude", "-I" + str(tmp),
                        "-I" + str(library), "tests/test_offered_update.cpp", "src/fleet_policy.cpp",
                        "src/semver.cpp", "-o", cls.exe], cwd=ROOT, check=True)

    def clock(self, *steps):
        result = subprocess.run([self.exe], input="\n".join(steps) + "\n", text=True, capture_output=True, check=True)
        return result.stdout.splitlines()

    @staticmethod
    def visit(reply, code=200, auto=1, window=0, manual=0):
        return f"{auto} {window} {manual} {code} {reply if isinstance(reply, str) else json_text(reply)}"

    @staticmethod
    def offer(version, target="1" * 36):
        return {"commands": [], "update_offer": {"target_id": target, "version": version, "channel": "stable"}}

    def test_real_fleet_offer_is_shown_until_it_is_withdrawn(self):
        service = test_fleet_rollouts.RolloutTests("test_frozen_cohort_expansion_and_legacy_exclusion")
        service.setUp()
        self.addCleanup(service.tearDown)
        clock = service.clock()

        def reply():
            return service.check(clock).json

        def pause(rollout, paused):
            changed = service.client.patch(f"/admin/api/rollouts/{rollout}", json={"paused": paused}, headers=service.admin)
            self.assertEqual(changed.status_code, 200)

        nothing = reply()
        first = service.create(service.release("1.1.0"), percentage=100).json["rollout"]["id"]
        offered = reply()
        pause(first, True)
        paused = reply()
        pause(first, False)
        resumed = reply()
        service.create(service.release("1.2.0"), percentage=100)
        replaced = reply()
        self.assertEqual(self.clock(
            self.visit(nothing),
            self.visit(offered),
            self.visit(offered, auto=0),
            self.visit(paused),
            self.visit(resumed),
            self.visit(replaced),
        ), [
            "|idle|0|",
            "1.1.0|idle|0|deferred:outside_maintenance_window",
            "1.1.0|idle|0|deferred:auto_update_disabled",
            "|idle|0|",
            "1.1.0|idle|0|deferred:outside_maintenance_window",
            "1.2.0|idle|0|deferred:outside_maintenance_window",
        ])

    def test_install_permission_is_unchanged(self):
        offer = self.offer("1.1.0")
        self.assertEqual(self.clock(
            self.visit(offer, manual=1),
            self.visit(offer, auto=0, manual=1),
            self.visit(offer, window=1),
            self.visit(offer, auto=0, window=1),
        ), ["1.1.0|idle|1|", "1.1.0|idle|1|", "1.1.0|idle|1|", "1.1.0|idle|0|deferred:auto_update_disabled"])

    def test_failed_check_in_keeps_the_offer_and_a_restart_forgets_it(self):
        failures = [("", -1), ("", 500), ("{}", 200), ('{"commands":[', 200), ("{}", 401)]
        self.assertEqual(self.clock(self.visit(self.offer("1.1.0")),
                                    *[self.visit(reply, code) for reply, code in failures], "restart"),
                         ["1.1.0|idle|0|deferred:outside_maintenance_window"] + ["1.1.0|idle|0|"] * len(failures) + ["|idle|0|"])

    def test_only_a_plain_newer_version_is_shown(self):
        odd = ["1.0.0", "0.9.9", "", "1.1", "v1.1.0", "1.1.0-rc1", "1.1.0 ", '1.1.0"}', "<b>1.1.0</b>", "1.1.0\n",
               "1.1.\u0660", "9" * 23, "1.1.0" + "0" * 40, "100000.0.0", None, 110, {"a": 1}]
        steps = []
        for version in odd:
            steps += [self.visit(self.offer("1.1.0")), self.visit(self.offer(version))]
        steps.append(self.visit(self.offer("1.1.0", target="short")))
        steps.append(self.visit(self.offer("99999.99999.99999")))
        shown = [line.split("|")[0] for line in self.clock(*steps)]
        self.assertEqual(shown, ["1.1.0", ""] * len(odd) + ["", "99999.99999.99999"])

    def test_bluetooth_never_reports_a_finished_check_without_its_offer(self):
        offered = self.visit(self.offer("1.1.0"))
        for moment in range(3):
            with self.subTest(finished_before_read=moment):
                status = self.clock(offered, f"ble {moment}")[-1]
                self.assertIn(status, {"settled|1.1.0", "pending|1.1.0", "pending|"})


if __name__ == "__main__":
    unittest.main()
