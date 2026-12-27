import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class WifiCertificateTests(unittest.TestCase):
    def test_certificate_storage_and_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = pathlib.Path(directory)
            # The fixture supplies the driver and tracks the pointer passed to EAP.
            for header in ("WiFi.h", "Arduino.h", "IPAddress.h", "esp_wifi.h", "esp_wpa2.h"):
                (tmp / header).touch()
            exe = tmp / "wifi-ca"
            subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Iinclude", "-Isrc",
                            "-I" + directory, "tests/test_wifi_ca.cpp", "-o", exe],
                           cwd=ROOT, check=True)
            # Each process starts with a cold certificate buffer.
            for scenario in ("reload", "boot", "trial", "restore", "portal",
                             "boot-deadline", "drop-deadline", "fragmented", "early-miss",
                             "saved-change", "personal", "borrowed", "rollback", "save-failed",
                             "portal-oom", "portal-switch", "personal-ready", "personal-scan-failed",
                             "restore-ready"):
                with self.subTest(scenario=scenario):
                    subprocess.run([exe, scenario], check=True)
