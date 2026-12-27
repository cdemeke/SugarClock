"""Measure first weather visibility using the production engine and a simulated clock.

Run at the repository root with the #228 commit and its successor available.
Use --fixture inside a combined checkout to measure the sources on disk.
"""
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile


DRIVER = r"""
#define main engine_tests
#include "test_low_glucose.cpp"
#undef main
#include <cstdio>
#include <cstdlib>

int main(int argc, char** argv) {
    if (argc != 4) return 2;
    cfg = {};
    cfg.glucose_enabled = cfg.time_display_enabled = cfg.weather_enabled = true;
    cfg.auto_cycle_enabled = true;
    cfg.auto_cycle_sec = 10;
    cfg.default_mode = atoi(argv[1]);
    cfg.brightness = 40;
    cfg.thresh_low = 80;
    cfg.thresh_urgent_low = 65;
    cfg.thresh_urgent_high = 250;
    cfg.stale_timeout_min = 20;
    cfg.poll_interval_sec = 60;
    reading.valid = true;
    reading.glucose = 120;
    reading.force_mode = -1;
    now_ms = atoi(argv[2]);
    const unsigned long arrival = now_ms + atoi(argv[3]);
    engine_init();
    for (int i = 0; i < 1450; ++i) {
        now_ms += 50;
        if (now_ms == arrival) publish_weather_reading();
        engine_loop();
        if (engine_get_state() == STATE_WEATHER_DISPLAY && frame_level == 255) {
            printf("%lu\n", now_ms - arrival);
            return 0;
        }
    }
    return 1;
}
"""


def replay(root, tmp):
    driver = tmp / 'driver.cpp'
    driver.write_text(DRIVER)
    exe = tmp / 'boot'
    subprocess.run(['c++', '-std=c++17', '-O2', '-Itests', '-Itests/engine_stubs', '-Iinclude',
                    str(driver), 'src/weather_render.cpp', '-o', str(exe)], check=True, cwd=root)
    # Glucose, trend and time precede weather. Starting at time skips the first two.
    for mode, turn in [(0, 30050), (1, 10050)]:
        waits, late, missed = [], [], 0
        for boot in range(500, 3501, 250):
            for lead in range(0, 10000, 100):
                # Each process starts with fresh engine state and callback registrations.
                wait = int(subprocess.check_output([str(exe), str(mode), str(boot), str(turn - lead)]))
                waits.append(wait)
                # Allow both 600 ms fades before counting a miss.
                missed += wait > lead + 1200
                if lead < 2500:
                    late.append(wait)
        print(f'mode {mode}, missed {missed}/{len(waits)}, median {median(waits):g} ms, '
              f'p95 {sorted(waits)[len(waits) * 95 // 100 - 1]} ms, '
              f'last 2.5 s median {median(late):g} ms ({len(late)} cases)')


if __name__ == '__main__':
    if len(sys.argv) < 2:
        raise SystemExit('Provide Git revisions or --fixture')
    for revision in sys.argv[1:]:
        print(revision, flush=True)
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            if revision == '--fixture':
                replay(Path.cwd(), tmp)
            else:
                archive = subprocess.check_output(['git', 'archive', revision, 'src', 'include',
                                                   'tests/test_low_glucose.cpp', 'tests/engine_stubs'])
                subprocess.run(['tar', '-xf', '-'], input=archive, cwd=tmp, check=True)
                replay(tmp, tmp)
