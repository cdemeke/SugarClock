import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class WifiRecoveryTests(unittest.TestCase):
    def test_wifi_recovery_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = str(pathlib.Path(tmp) / "wifi-recovery")
            subprocess.run(
                ["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                 "-Iinclude", "tests/test_wifi_recovery.cpp", "-o", exe],
                cwd=ROOT,
                check=True,
            )
            subprocess.run([exe], cwd=ROOT, check=True)

    def test_wifi_manager_wires_sleep_policy_stack_reset_and_guarded_reboot(self):
        wifi = (ROOT / "src/wifi_manager.cpp").read_text()
        ble = (ROOT / "src/ble_manager.cpp").read_text()

        # Wi-Fi manager applies sleep policy safely (checking BT controller status & esp_wifi_set_ps).
        self.assertIn("bool wifi_sync_sleep(bool ble_active)", wifi)
        self.assertIn("esp_bt_controller_get_status()", wifi)
        self.assertIn("esp_wifi_set_ps(target)", wifi)
        self.assertGreaterEqual(wifi.count("wifi_sync_sleep(ble_is_active())"), 6)

        # Clean stack reset tears down SoftAP and cycles WIFI_OFF -> non-blocking wait -> WIFI_STA.
        self.assertIn("case WifiRecoveryAction::StackReset:", wifi)
        self.assertIn("WiFi.disconnect(true);", wifi)
        self.assertIn("WiFi.mode(WIFI_OFF);", wifi)
        self.assertIn("WIFI_STACK_RESET_WAIT_MS", wifi)

        # Recovery reboot uses RTC backoff, single policy decision, and resets anchor while blocked.
        self.assertIn("RTC_NOINIT_ATTR static uint32_t rtc_recovery_reboots;", wifi)
        self.assertIn("if (wifi_recovery_reboot_blocked(rec))", wifi)
        self.assertIn("recovery_reboot_since_ms = now;", wifi)
        self.assertIn("if (wifi_recovery_decide(rec) == WifiRecoveryAction::Reboot)", wifi)
        self.assertIn("ESP.restart();", wifi)

        # BLE verifies Wi-Fi modem sleep before NimBLEDevice::init() and guards disable on BT idle.
        start_fn = ble[ble.index("bool ble_start()"):ble.index("void ble_init()")]
        self.assertLess(start_fn.index("if(!wifi_sync_sleep(true))"), start_fn.index("NimBLEDevice::init(name)"))
        stop_fn = ble[ble.index("bool ble_stop(bool toSuspended)"):ble.index("bool ble_start()")]
        self.assertLess(stop_fn.index("NimBLEDevice::deinit(true)"), stop_fn.index("syncSleepIfBtIdle();"))


if __name__ == "__main__":
    unittest.main()
