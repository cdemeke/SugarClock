"""Check that a weather setting takes effect soon, using the production sources."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def part(name, start, end):
    source = (ROOT / 'src' / name).read_text()
    begin = source.index(start)
    return source[begin:source.index(end, begin)]


def extracts():
    changes = (ROOT / 'src/config_patch.cpp').read_text()
    settings = (ROOT / 'src/settings_apply.cpp').read_text()
    return {
        'weather_loop.inc': part('weather_client.cpp', 'static WeatherSnapshot published;',
                                 'void weather_set_pre_fetch_callback('),
        'config_changes.inc': changes[changes.index('bool config_source_changed('):],
        'settings_apply.inc': settings[settings.index('bool settings_apply('):],
        'ble_network.inc': part('ble_manager.cpp', 'bool ble_acquire_network()', 'void ble_loop()'),
        'glucose_loop.inc': part('http_client.cpp', 'bool http_dexcom_due_within(', '\n}') + '\n}\n' +
                            part('http_client.cpp', 'void http_loop()', 'GlucoseReading http_get_reading()') +
                            part('http_client.cpp', 'bool http_request_due_within(', '\n}') + '\n}\n',
        'weather_readers.inc':
            part('glucose_engine.cpp', 'static void draw_weather_content(', 'bool engine_low_glucose_lock_active()') +
            part('ambient_fish.cpp', 'static bool weather_is_fresh()', 'static GlucoseEffect '),
        'weather_status.inc': part('web_server.cpp', '    thresholds["urgent_high"]', '    // Timer status').split('\n', 1)[1],
    }


def build(tmp, source='tests/test_weather_refresh.cpp', loop=lambda text: text):
    for name, text in extracts().items():
        (Path(tmp) / name).write_text(loop(text) if name == 'weather_loop.inc' else text)
    exe = str(Path(tmp) / 'weather-refresh')
    subprocess.run(['c++', '-std=c++17', '-O1', '-Wall', '-Wextra', '-Werror',
                    '-DSUGARCLOCK_BLE_COEXIST_TEST=0', '-Iinclude', '-I' + tmp, source, '-o', exe],
                   cwd=ROOT, check=True)
    return exe


class WeatherRefreshTests(unittest.TestCase):
    def test_weather_settings_take_effect_soon(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([build(tmp)], check=True)

    def test_refresh_survives_an_early_return_before_the_minimum_interval(self):
        # The loop may skip its work for five minutes after a request unless a web
        # test is queued. A changed setting must still get through that check.
        early = '    if(!refresh_due && last_poll_ms!=0 && millis()-last_poll_ms<5UL*60UL*1000UL && !force_requested) return;\n'
        pause = '    if (weather_paused) return;\n'

        def add_early_return(text):
            if early in text:
                return text
            self.assertEqual(text.count(pause), 1)
            return text.replace(pause, early + pause)
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([build(tmp, loop=add_early_return)], check=True)

    def test_every_way_of_saving_goes_through_settings_apply(self):
        for name, start, end in (
                ('web_server.cpp', 'static void handle_post_config(', 'static String frame_etag'),
                ('ble_manager.cpp', '!strcmp(op,"settings.patch")', '!strcmp(op,"wifi.scan")'),
                ('fleet_manager.cpp', 'static bool apply_config_patch(', '\n}')):
            with self.subTest(name):
                self.assertIn('settings_apply(', part(name, start, end))
