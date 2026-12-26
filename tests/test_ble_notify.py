"""Pushed Bluetooth replies: the whole real firmware manager, and NimBLE's own subscription check."""
import importlib.util
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LIBRARIES = ROOT / ".pio/libdeps/esp32dev"
spec = importlib.util.spec_from_file_location("patch_nimble", ROOT / "scripts/patch_nimble.py")
patch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patch)


def function(source, name):
    start = source.index("\n" + name + "(")
    start = source.rindex("\n", 0, start) + 1  # The return type is on the line above.
    return source[start:source.index("\n}\n", start) + 3]


class BLENotificationTests(unittest.TestCase):
    def test_actual_firmware_pushes_only_to_the_authorized_session(self):
        json = LIBRARIES / "ArduinoJson/src"
        if not json.exists():
            self.skipTest("Run pio pkg install or pio run first for pinned ArduinoJson headers")
        with tempfile.TemporaryDirectory() as tmp:
            executable = str(Path(tmp) / "ble-notify")
            # No -Werror: this is the whole firmware file, and newer GCC versions
            # warn about existing lines unrelated to this test.
            subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-fsanitize=address,undefined",
                            '-DSUGARCLOCK_VERSION="test"', "-Itests/ble_stubs", "-Iinclude", "-I" + str(json),
                            "tests/test_ble_notify.cpp", "src/config_patch.cpp", "src/libre_patient.cpp",
                            "-o", executable], cwd=ROOT, check=True)
            subprocess.run([executable], cwd=ROOT, check=True)

    def test_firmware_never_broadcasts_or_lets_the_stack_send_the_value(self):
        source = (ROOT / "src/ble_manager.cpp").read_text()
        # A null value or missing handle makes NimBLE send to every subscriber,
        # or queue the value for bonded phones that are not connected.
        self.assertEqual(re.findall(r"(?:->|\.)notify\([^;]*;", source),
                         ["->notify(packet,len+scble::Header,handle)) return;"])
        self.assertNotRegex(source, r"indicate\(|ble_gatts_chr_updated")

    def test_actual_nimble_requires_authentication_to_subscribe(self):
        host = LIBRARIES / "NimBLE-Arduino/src/nimble/nimble/host/src"
        if not host.exists():
            self.skipTest("Run pio pkg install -e esp32dev for the pinned NimBLE sources")
        patched = patch.gatts_patched_source((host / "ble_gatts.c").read_bytes())
        original = patched
        for before, after in patch.GATTS_EDITS:
            original = original.replace(after, before, 1)
        self.assertEqual(patch.gatts_patched_source(original), patched)
        permissions = function((host / "ble_att_svr.c").read_text(), "ble_att_svr_check_perms")
        for name, source, expected in (("original", original, 12), ("patched", patched, 0)):
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                text = source.decode()
                Path(tmp, "nimble.inc").write_text("\n".join(function(text, each) for each in (
                    "ble_gatts_chr_clt_cfg_allowed", "ble_gatts_att_flags_from_chr_flags",
                    "ble_gatts_register_clt_cfg_dsc", "ble_gatts_register_chr")) + permissions)
                executable = str(Path(tmp) / name)
                subprocess.run(["cc", "-std=c99", "-Wall", "-Wextra", "-Werror", "-I" + tmp,
                                str(ROOT / "tests/test_ble_notify.c"), "-o", executable], check=True)
                self.assertEqual(subprocess.run([executable]).returncode, expected)

    def test_actual_nimble_saves_each_subscription_once_and_refuses_a_full_store(self):
        host = LIBRARIES / "NimBLE-Arduino/src/nimble/nimble/host"
        if not host.exists():
            self.skipTest("Run pio pkg install -e esp32dev for the pinned NimBLE sources")
        sources = (("src/ble_store.c", ("ble_store_write",)),
                   ("store/config/src/ble_store_config.c", ("ble_store_config_find_cccd", "ble_store_config_read_cccd",
                                                            "ble_store_config_write_cccd")),
                   ("src/ble_gatts.c", ("ble_gatts_clt_cfg_access_locked", "ble_gatts_clt_cfg_access",
                                        "ble_gatts_bonding_restored")))
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "store.inc").write_text("\n".join(
                function((host / path).read_text(), name) for path, names in sources for name in names))
            executable = str(Path(tmp) / "store")
            # NimBLE's own code has unused parameters, so -Wextra stays off.
            subprocess.run(["cc", "-std=c99", "-Wall", "-Werror", "-I" + tmp,
                            str(ROOT / "tests/test_ble_subscription_store.c"), "-o", executable], check=True)
            subprocess.run([executable], check=True)


if __name__ == "__main__":
    unittest.main()
