"""Exercise the production HTTP loop and Libre session with a virtual boot clock."""

from pathlib import Path
import subprocess
import sys
import tempfile


DRIVER = r"""
#include "libre_session.h"
#include <cstdio>

struct Provider : LibreTransport {
    unsigned reads = 0;
    LibreAuthResult login() override {
        assert(time_is_network_synced());
        return LIBRE_AUTH_OK;
    }
    LibreReadResult read_latest(LibreRawReading& out) override {
        assert(time_is_network_synced());
        ++reads;
        out = {110, 3, "9/10/2026 6:40:00 PM"};
        return LIBRE_READ_OK;
    }
};

int main() {
    for (int seconds : {15, 60, 300}) {
        for (unsigned trustedAt : {2000U, 3000U, 85000U, UINT32_MAX}) {
            config.data_source = 3;
            config.poll_interval_sec = seconds;
            last_poll_ms = 0;
            fetch_complete = fetch_running = lease = false;
            glucoseTasks = 0;
            Provider provider;
            LibreSession session;
            // Wi-Fi becomes available 2 s into boot. The RTC alone cannot
            // authorize a fetch. Give each scheduled worker an immediate turn.
            for (now = 2000; now <= 310000; now += 10) {
                networkTime = now >= trustedAt;
                http_loop();
                if (!fetch_running) continue;
                const auto epoch = libre_parse_timestamp("9/10/2026 6:40:00 PM");
                const auto result = session.fetch(provider, now, networkTime, networkTime ? epoch : 0);
                fetch_running = false;
                fetch_complete = true;
                ble_release_network();
                if (provider.reads) {
                    assert(result.status == LIBRE_FETCH_OK && provider.reads == 1);
                    break;
                }
                assert(result.status == LIBRE_FETCH_CLOCK_UNSYNCED);
            }
            assert((trustedAt != UINT32_MAX) == bool(provider.reads));
            std::printf("poll=%ds trusted_ms=%d first_read_ms=%d workers=%u\n",
                        seconds, int(trustedAt), provider.reads ? int(now) : -1, glucoseTasks);
        }
    }
}
"""


def run(revision):
    print(revision, flush=True)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        if revision == "working":
            root = Path.cwd()
        else:
            archive = subprocess.check_output([
                "git", "archive", revision, "include", "src/libre_session.cpp",
                "src/http_client.cpp", "tests/test_network_loops.cpp",
            ])
            subprocess.run(["tar", "-xf", "-", "-C", root], input=archive, check=True)
        stubs = (root / "tests/test_network_loops.cpp").read_text().split('#include "http_loop.inc"')[0]
        if "bool time_is_network_synced()" not in stubs:
            stubs += "bool networkTime; bool time_is_network_synced() {return networkTime;}\n"
        source = (root / "src/http_client.cpp").read_text()
        loop = source[source.index("void http_loop()"):source.index("GlucoseReading http_get_reading()")]
        test = Path(directory) / "boot.cpp"
        test.write_text(stubs + loop + DRIVER)
        binary = test.with_suffix("")
        subprocess.run(["c++", "-O2", "-std=c++17", "-I", root / "include", test,
                        root / "src/libre_session.cpp", "-o", binary], check=True)
        subprocess.run([binary], check=True)


if __name__ == "__main__":
    for rev in sys.argv[1:] or ["72a761a9", "6574cee8"]:
        run(rev)
