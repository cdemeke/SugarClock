"""When Libre and custom sources are polled, and what that does to alarms."""
import os
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def cut(source, start, end):
    assert source.count(start) == 1, start
    begin = source.index(start)
    return source[begin:source.index(end, begin)]


def build(folder, program, *flags):
    http = (ROOT / 'src/http_client.cpp').read_text()
    engine = (ROOT / 'src/glucose_engine.cpp').read_text()
    slices = {
        'http_client.h': (ROOT / 'include/http_client.h').read_text(),
        'http_client_state.inc': cut(http, 'static GlucoseReading current_reading;', 'static void record_reading(') +
                                 cut(http, 'static void record_reading(', '\n}\n') + '\n}\n',
        'http_client_polling.inc': cut(http + '\n// end', 'static bool libre_fetch_glucose()', '\n// end'),
        'alarm_due.inc': cut(engine, '#define NO_DATA_ALARM_MS', 'static uint16_t shown_sweep_hz') +
                         cut(engine, 'static AlarmKind glucose_alarm_due()', 'static AlarmKind select_alarm()'),
    }
    for name, text in slices.items():
        # The ESP32's long is 32 bits, so millis() arithmetic wraps there.
        for wide, narrow in (('unsigned long', 'uint32_t'), ('ULONG_MAX', 'UINT32_MAX'), ('millis()', 'uint32_t(millis())')):
            text = text.replace(wide, narrow)
        (folder / name).write_text(text)
    exe = str(folder / 'reading-timer')
    subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++17', '-O2', '-Wall', '-Wextra', *flags,
                    '-Itests/engine_stubs', '-I' + str(folder), '-Iinclude', str(program),
                    'src/trend_mapping.cpp', '-o', exe], cwd=ROOT, check=True)
    return exe


class ReadingTimerTests(unittest.TestCase):
    def test_polling_and_alarms(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([build(pathlib.Path(tmp), 'tests/test_reading_timer.cpp')], check=True)


if __name__ == '__main__':
    unittest.main()
