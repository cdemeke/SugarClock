"""Exercise the production Fleet POST with scripted socket reads and no network."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class FleetResponseTests(unittest.TestCase):
    def test_response_framing_and_idle_deadline(self):
        source = (ROOT / "src/fleet_manager.cpp").read_text()
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "fleet_post.inc").write_text(
                source[source.index("static bool begin_request("):source.index("static bool post_result(")])
            exe = Path(tmp) / "fleet-response"
            subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "-I" + tmp, "tests/test_fleet_response.cpp", "-o", exe],
                           cwd=ROOT, check=True)
            subprocess.run([exe], check=True, timeout=10)

    def test_redelivery_retries_result_without_redisplaying_notification(self):
        library = ROOT / ".pio/libdeps/esp32dev/ArduinoJson/src"
        if not library.exists():
            self.skipTest("Install pinned firmware dependencies for command tests")
        source = (ROOT / "src/fleet_manager.cpp").read_text()
        start = source.index("static bool handle_command(")
        end = source.index('    if (strcmp(type, "set_channel")', start)
        with tempfile.TemporaryDirectory() as tmp:
            harness = Path(tmp) / "notification.cpp"
            harness.write_text("""
#include <ArduinoJson.h>
#include <cassert>
#include <cstring>
#include <ctime>

unsigned displayed = 0, receipts = 0;
void notify_push(const char*, int, bool) { ++displayed; }
bool post_result(const char*, const char* status, const char* = nullptr) {
    assert(strcmp(status, "succeeded") == 0);
    return ++receipts > 1;  // first result never reached the server
}
""" + source[start:end] + """
    return false;
}
int main() {
    JsonDocument command;
    command["type"] = "notify";
    command["payload"]["message"] = "Test";
    command["id"] = "11111111-1111-4111-8111-111111111111";
    assert(!handle_command(command.as<JsonObjectConst>()));
    assert(displayed == 1 && receipts == 1);
    assert(handle_command(command.as<JsonObjectConst>()));
    assert(displayed == 1 && receipts == 2);
    command["id"] = "22222222-2222-4222-8222-222222222222";
    assert(handle_command(command.as<JsonObjectConst>()));
    assert(displayed == 2 && receipts == 3);
}
""")
            exe = Path(tmp) / "notification"
            subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "-I" + str(library), harness, "-o", exe], check=True)
            subprocess.run([exe], check=True, timeout=10)
