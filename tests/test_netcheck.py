import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class NetcheckTests(unittest.TestCase):
    def test_ntp_socket_loopback(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = str(pathlib.Path(tmp) / "ntp_socket")
            subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "-Iinclude", "tests/test_ntp_socket.cpp", "-o", exe],
                           cwd=ROOT, check=True)
            subprocess.run([exe], check=True, timeout=10)

    def test_production_reachability_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            (pathlib.Path(tmp) / "ntp_socket.h").touch()
            # The host harness supplies these transports before including all of net_check.cpp.
            (pathlib.Path(tmp) / "lwip/priv").mkdir(parents=True)
            for header in ("WiFi.h", "WiFiUdp.h", "WiFiClientSecure.h", "esp_heap_caps.h",
                           "lwip/dns.h", "lwip/tcpip.h", "lwip/priv/tcp_priv.h"):
                (pathlib.Path(tmp) / header).touch()
            wifi = (ROOT / "src/wifi_manager.cpp").read_text()
            (pathlib.Path(tmp) / "wifi_event.inc").write_text(
                wifi[wifi.index("static void on_wifi_event("):wifi.index("// Configure the 802.1X")])
            exe = str(pathlib.Path(tmp) / "netcheck")
            subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "-DARDUINO_ARCH_ESP32", "-I" + tmp, "-Itests/engine_stubs",
                            "-Iinclude", "tests/test_netcheck.cpp", "-o", exe],
                           cwd=ROOT, check=True)
            subprocess.run([exe], check=True)

    def test_glucose_request_due_before_probe(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = (ROOT / "src/http_client.cpp").read_text()
            (pathlib.Path(tmp) / "http_due.inc").write_text(
                source[source.index("bool http_fetch_due_within("):source.index("// Delta tracking")])
            start = source.index("if(!force && (", source.index("void http_loop("))
            (pathlib.Path(tmp) / "http_start.inc").write_text(
                source[start:source.index("return;", start)] + "return false;\n")
            exe = str(pathlib.Path(tmp) / "fetch-due")
            subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "-Iinclude", "-I" + tmp, "tests/test_fetch_due.cpp", "-o", exe],
                           cwd=ROOT, check=True)
            subprocess.run([exe], check=True)
