"""Weeks of uptime against the production sources, with the ESP32's 32-bit long."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def esp32(text):
    """Give host code the ESP32's 32-bit unsigned long, so millis() really wraps."""
    text = re.sub(r'\bunsigned long\b', 'uint32_t', text).replace('ULONG_MAX', 'UINT32_MAX')
    return re.sub(r'\b(\d+)UL\b', r'\1U', text)


def between(path, start, end=None):
    source = (ROOT / path).read_text()
    assert source.count(start) == 1, (path, start)
    begin = source.index(start)
    return esp32(source[begin:source.index(end, begin) if end else None])


class LongUptimeTests(unittest.TestCase):
    def build_and_run(self, tmp, main, *sources):
        exe = Path(tmp) / 'long-uptime'
        subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++17', '-O2', '-w', '-include', 'stdint.h',
                        '-I', str(Path(tmp)), '-I', str(Path(tmp) / 'stubs'), '-I', str(Path(tmp) / 'include'),
                        str(main), *map(str, sources), '-o', str(exe)], check=True)
        subprocess.run([str(exe)], check=True)

    def tree(self, tmp):
        """32-bit copies of the headers and stubs."""
        for source, target in (('include', 'include'), ('tests/engine_stubs', 'stubs')):
            for path in (ROOT / source).rglob('*.h'):
                copy = Path(tmp) / target / path.relative_to(ROOT / source)
                copy.parent.mkdir(parents=True, exist_ok=True)
                copy.write_text(esp32(path.read_text()))

    def test_readings_checkins_and_alarms_across_long_outages(self):
        http = 'src/http_client.cpp'
        with tempfile.TemporaryDirectory() as tmp:
            self.tree(tmp)
            for name, text in {
                'http_state.inc': between(http, 'static GlucoseReading current_reading;', '// Record a glucose') +
                                  between(http, 'static void record_reading(', '\n}\n') + '\n}\n',
                'http_loop.inc': between(http, 'static void demo_generate() {'),
                'alarm_due.inc': between('src/glucose_engine.cpp', 'static bool alert_snooze_active()',
                                         'static AlarmKind select_alarm()'),
                'fleet_loop.inc': between('src/fleet_manager.cpp', 'void fleet_loop()',
                                          'const char* fleet_installation_id('),
            }.items():
                (Path(tmp) / name).write_text(text)
            self.build_and_run(tmp, ROOT / 'tests/test_long_uptime.cpp', ROOT / 'src/fleet_policy.cpp')

    def test_boot_screen_does_not_return_when_millis_wraps(self):
        # The real engine, with the peripherals faked by test_low_glucose.cpp.
        with tempfile.TemporaryDirectory() as tmp:
            self.tree(tmp)
            for directory, name in (('src', 'glucose_engine.cpp'), ('tests', 'test_low_glucose.cpp')):
                (Path(tmp) / directory).mkdir()
                (Path(tmp) / directory / name).write_text(esp32((ROOT / directory / name).read_text()))
            main = Path(tmp) / 'boot.cpp'
            main.write_text(r'''
#include <cassert>
#include <cstdint>
#include <initializer_list>
#define main engine_regression_main
#include "tests/test_low_glucose.cpp"
#undef main
static_assert(sizeof(now_ms) == 4, "millis() must wrap as on the ESP32");
int main() {
    cfg.stale_timeout_min = 20; cfg.thresh_low = 70; cfg.thresh_urgent_low = 55;
    reading.valid = true; reading.glucose = 120; reading.force_mode = -1;
    for (uint32_t boot : {0U, 750U, 0xfffffc00U}) {
        now_ms = boot;
        engine_init();
        for (int i = 0; i < 59; ++i) { tick(); assert(engine_get_state() == STATE_BOOT); }
        for (int i = 0; i < 60; ++i) tick();
        assert(engine_get_state() == STATE_GLUCOSE_DISPLAY);
        now_ms = boot - 5000;  // 49.7 days later, just before the same millis() value returns
        for (int i = 0; i < 200; ++i) { tick(); assert(engine_get_state() == STATE_GLUCOSE_DISPLAY); }
    }
}
''')
            self.build_and_run(tmp, main, ROOT / 'src/weather_render.cpp')


if __name__ == '__main__':
    unittest.main()
