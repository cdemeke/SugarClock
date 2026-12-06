import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class NetcheckTests(unittest.TestCase):
    def test_production_reachability_recovery(self):
        source = (ROOT / "src/net_check.cpp").read_text()
        blocks = [source[source.index("enum Step {"):source.index("// Pull the bare hostname")],
                  source[source.index("static void build_summary()"):source.index("static bool probe_dns()")],
                  source[source.index("void netcheck_init()"):]]
        with tempfile.TemporaryDirectory() as tmp:
            (pathlib.Path(tmp) / "netcheck.inc").write_text("\n".join(blocks))
            wifi = (ROOT / "src/wifi_manager.cpp").read_text()
            (pathlib.Path(tmp) / "wifi_event.inc").write_text(
                wifi[wifi.index("static void on_wifi_event("):wifi.index("// Configure the 802.1X")])
            exe = str(pathlib.Path(tmp) / "netcheck")
            subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "-Iinclude", "-I" + tmp, "tests/test_netcheck.cpp", "-o", exe],
                           cwd=ROOT, check=True)
            subprocess.run([exe], check=True)

    def test_resolve_data_host_skips_when_glucose_disabled(self):
        source = (ROOT / "src/net_check.cpp").read_text()
        resolve_fn = source[source.index("// Pull the bare hostname"):source.index("static void build_summary()")]
        harness = """
#include <cassert>
#include <cstring>
#include <initializer_list>
struct AppConfig {
    bool glucose_enabled = false;
    int data_source = 1;
    bool dexcom_us = true;
    char server_url[128] = "https://user:pass@cgm.example.org:8443/api/v1";
} cfg;
AppConfig& config_get() { return cfg; }
static char data_host[96] = "";
static void libre_api_host(char* out, size_t size) {
    strncpy(out, "api-us.libreview.io", size - 1);
    out[size - 1] = '\\0';
}
""" + resolve_fn + """
int main() {
    // When glucose is disabled, every provider resolves to empty host (no TLS probe).
    cfg.glucose_enabled = false;
    for (int src : {0, 1, 2, 3}) {
        cfg.data_source = src;
        strcpy(data_host, "stale.example");
        resolve_data_host();
        assert(data_host[0] == '\\0');
    }
    // When glucose is enabled, real providers resolve their expected host.
    cfg.glucose_enabled = true;
    cfg.data_source = 1; cfg.dexcom_us = true;
    resolve_data_host();
    assert(strcmp(data_host, "share2.dexcom.com") == 0);
    cfg.dexcom_us = false;
    resolve_data_host();
    assert(strcmp(data_host, "shareous1.dexcom.com") == 0);
    cfg.data_source = 3;
    resolve_data_host();
    assert(strcmp(data_host, "api-us.libreview.io") == 0);
    cfg.data_source = 0;
    resolve_data_host();
    assert(strcmp(data_host, "cgm.example.org") == 0);
    cfg.data_source = 2;
    resolve_data_host();
    assert(data_host[0] == '\\0');
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            src_path = pathlib.Path(tmp) / "test_resolve.cpp"
            src_path.write_text(harness)
            exe = str(pathlib.Path(tmp) / "test-resolve")
            subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            str(src_path), "-o", exe], cwd=ROOT, check=True)
            subprocess.run([exe], check=True)
