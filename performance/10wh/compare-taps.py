"""Reproduce the 55 ms tap regression at #278 with no physical clock.

Run from the repo root with the two commits available locally. Each trial
uses the same button debounce and LED transfer time on the two loops.
"""
from pathlib import Path
import subprocess
import tempfile


def measure(root):
    archive = subprocess.check_output(
        ["git", "archive", "3f11420b", "include", "src", "tests"])
    subprocess.run(["tar", "-xf", "-"], input=archive, cwd=root, check=True)
    original = subprocess.check_output(["git", "show", "72a761a9:src/main.cpp"], text=True)
    loop = (root / "src/main.cpp").read_text()
    fixture = (root / "tests/test_loop_pacing.cpp").read_text().split("// Ten virtual seconds.")[0]
    fixture = fixture.replace("int digitalRead(int pin) {", "uint64_t down, up;\nint digitalRead(int pin) {")
    fixture = fixture.replace("replay_start_us + 100125", "down").replace("replay_start_us + 175125", "up")
    assert "us >= down" in fixture and "us < up" in fixture
    (root / "tests/main_loop.inc").write_text(
        loop[loop.index("// Performance tracking"):loop.index("void setup()")] +
        loop[loop.index("void loop()"):] +
        original[original.index("void loop()"):].replace("void loop()", "void unpaced()"))
    (root / "tests/taps.cpp").write_text(fixture + DRIVER)
    subprocess.run(["c++", "-std=c++17", "-O2", "-Itests/engine_stubs", "-Itests", "-Iinclude",
                    "tests/taps.cpp", "src/weather_render.cpp", "-o", "taps"], check=True, cwd=root)
    subprocess.run(["./taps"], check=True, cwd=root)


DRIVER = r"""
static bool tap(int phase, unsigned offset, unsigned duration) {
    configured = connected = true;
    ap_mode = false;
    us = replay_start_us;
    now_ms = last_diag_ms = last_render_ms = us / 1000;
    watchdog_resets = pin_reads = saves = 0;
    buttons_init();
    down = us + offset;
    up = down + duration;
    // Let the release debounce and the double-click window finish.
    while (us < up + 450000) {
        if (phase < 0) {
            now_ms = uint32_t(us / 1000);
            previous_render = last_render_ms;
            waits = 0;
            unpaced();
            assert(!waits);
        } else if (pass()) {
            us += 1000 - (us - phase) % 1000;
        }
    }
    assert(saves <= 1);
    return saves == 1;
}

int main() {
    cfg.thresh_urgent_low = 70;
    cfg.stale_timeout_min = 20;
    reading.valid = true;
    reading.glucose = 115;
    reading.force_mode = -1;
    engine_init();
    service_us = 75;
    for (unsigned led : {7680, 0}) {
        frame_us = led;
        for (unsigned duration : {55000, 58000}) {
            unsigned lost = 0, gained = 0, neither = 0, first = 0;
            for (unsigned i = 0; i < 500; ++i) {
                const unsigned offset = 50010 + 100 * i;
                const bool before = tap(-1, offset, duration);
                if (!i) assert(before);
                for (int phase = 0; phase < 1000; ++phase) {
                    const bool after = tap(phase, offset, duration);
                    if (!i) first += after;
                    lost += before && !after;
                    gained += !before && after;
                    neither += !before && !after;
                }
            }
            printf("LED %u us, tap %u us, first offset %u/1000, lost %u, gained %u, missed by both %u\n",
                   led, duration, first, lost, gained, neither);
        }
    }
}
"""


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        measure(Path(directory))
