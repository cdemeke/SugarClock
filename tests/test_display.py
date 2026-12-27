import pathlib
import subprocess
import tempfile
import unittest
ROOT = pathlib.Path(__file__).resolve().parents[1]
class DisplayFrameTests(unittest.TestCase):
    def test_engine_transfer_counts(self):
        # Reuse the engine's fake peripherals up to its display mocks. Link
        # the real display instead and let clock seconds follow simulated time.
        fixture = (ROOT / 'tests/test_low_glucose.cpp').read_text()
        fixture = fixture[:fixture.index('void display_set_brightness(')]
        fixture = fixture.replace('int time_get_second() { return 0; }',
                                  'int time_get_second() { return now_ms / 1000 % 60; }')
        with tempfile.TemporaryDirectory() as tmp:
            (pathlib.Path(tmp) / 'engine_fixture.inc').write_text(fixture)
            exe = str(pathlib.Path(tmp) / 'transfers')
            subprocess.run(['c++', '-std=c++17', '-O2', '-I' + tmp, '-Itests',
                            '-Itests/engine_stubs', '-Itests/display_stubs', '-Iinclude',
                            'tests/test_display_transfers.cpp', 'src/weather_render.cpp',
                            'src/glucose_render.cpp', 'src/display.cpp', 'src/alarm_pattern.cpp',
                            '-o', exe],
                           cwd=ROOT, check=True)
            # Baseline 72a761a sent 1,200 frames in each simulated minute.
            # Each row is (transfers, changes in RGB or brightness, first change in ms).
            for mode, expected in {
                'glucose': (105, 0, 0),
                'time': (242, 60, 800),
                'drop': (192, 48, 10100),
                'low': (112, 1, 10050),
                'lost-low': (112, 1, 10100),
                'lost-low-twice': (112, 1, 10150),
                'lost-low-thrice': (112, 1, 10200),
                'lost-reading': (112, 1, 10200),  # In range, with no low lock.
                'lost-reading-four': (112, 1, 10250),
                'lost-low-four': (112, 1, 10250),
                'lost-reading-five': (112, 1, 10300),
                'lost-low-five': (112, 1, 10300),
                'lost-reading-six': (112, 1, 10350),
                'lost-low-six': (112, 1, 10350),
                'lost-low-seven': (112, 1, 10700),  # Original refresh deadline.
                'changing': (1200, 1199, 100),
            }.items():
                with self.subTest(mode=mode):
                    result = subprocess.check_output([exe, mode], cwd=ROOT)
                    self.assertEqual(tuple(map(int, result.split())), expected)
            subprocess.run([exe, 'stalled-startup'], cwd=ROOT, check=True)
            subprocess.run([exe, 'message-replacement'], cwd=ROOT, check=True)
            subprocess.run([exe, 'short-clock'], cwd=ROOT, check=True)
            subprocess.run([exe, 'panel-reset'], cwd=ROOT, check=True)
            subprocess.run([exe, 'glucose-reset'], cwd=ROOT, check=True)
            subprocess.run([exe, 'night-snooze'], cwd=ROOT, check=True)
            subprocess.run([exe, 'lost-flash'], cwd=ROOT, check=True)
            subprocess.run([exe, 'reading-during-flash'], cwd=ROOT, check=True)

    def test_actual_display_frame_submission(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = str(pathlib.Path(tmp) / 'display')
            subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            '-Itests/display_stubs', '-Iinclude', 'tests/test_display.cpp',
                            'src/display.cpp', '-o', exe], cwd=ROOT, check=True)
            subprocess.run([exe], cwd=ROOT, check=True)

    def test_actual_ble_renderer_priority_and_stability(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = (ROOT / 'src/ble_manager.cpp').read_text()
            renderer = 'void ble_render() {' + source.split('void ble_render() {', 1)[1]
            (pathlib.Path(tmp) / 'ble_render.inc').write_text(renderer)
            exe = str(pathlib.Path(tmp) / 'ble-display')
            subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            '-Itests/display_stubs', '-Iinclude', '-I' + tmp,
                            'tests/test_ble_display.cpp', 'src/display.cpp', '-o', exe],
                           cwd=ROOT, check=True)
            subprocess.run([exe], cwd=ROOT, check=True)
