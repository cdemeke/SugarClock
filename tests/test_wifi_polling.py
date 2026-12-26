import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class WifiPollingTests(unittest.TestCase):
    def test_startup_and_trial_driver_reads(self):
        main = (ROOT / "src/main.cpp").read_text()
        wifi = (ROOT / "src/wifi_manager.cpp").read_text()
        start = main.index("// Start web server once")
        startup = main[start:main.index("// 2. HTTP polling", start)]
        state = wifi[wifi.index("#define WIFI_CONNECT_TIMEOUT_MS"):wifi.index("// Scan cache")]
        address = wifi[wifi.index("static void set_ip_from_sta()"):wifi.index("static bool auth_mode_is_enterprise")]
        start = wifi.index("static void trial_loop()")
        trial = wifi[start:wifi.index("\n}", start) + 2]
        with tempfile.TemporaryDirectory() as tmp:
            (pathlib.Path(tmp) / "wifi_polling.inc").write_text(
                "void poll_server() {\n" + startup + "}\n" + state + address + trial)
            exe = str(pathlib.Path(tmp) / "wifi_polling")
            subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "-Wno-unused-variable", "-Iinclude", "-I" + tmp,
                            "tests/test_wifi_polling.cpp", "-o", exe], cwd=ROOT, check=True)
            subprocess.run([exe], check=True)
