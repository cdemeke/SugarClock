"""Exercise the setup screen and its real marquee before the portal shuts down."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class SetupAddressTests(unittest.TestCase):
    def test_complete_station_address_before_shutdown(self):
        # Reuse the engine peripherals, substituting the production scroll logic
        # for the no-op display mock. Record the draw origin on the 32x8 panel.
        fixture = (ROOT / 'tests/test_low_glucose.cpp').read_text().split('int main()')[0]
        fixture = fixture.replace('return "192.0.2.1";', 'return station_ip;')
        fixture = fixture.replace('return WIFI_TRIAL_IDLE;', 'return trial;')
        display = (ROOT / 'src/display.cpp').read_text()
        width = display[display.index('int display_text_width('):display.index('void display_draw_text_scrolled(')]
        marquee = display[display.index('static char scroll_text['):display.index('int display_draw_glucose(')]
        start = fixture.index('void display_scroll_reset()')
        # Leave the following mock and any surrounding test guards intact.
        end = fixture.index('\n', fixture.index('bool display_scroll_text(', start)) + 1
        fixture = fixture[:start] + width + marquee + fixture[end:]
        wifi = (ROOT / 'src/wifi_manager.cpp').read_text()
        grace = re.search(r'#define WIFI_AP_SHUTDOWN_GRACE_MS (\d+)', wifi).group(1)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'setup.cpp'
            exe = Path(tmp) / 'setup'
            src.write_text('#include "wifi_manager.h"\nstatic const char* station_ip;\n'
                           'static WifiTrialState trial;\n' + fixture + r"""
static size_t visible;
void display_draw_text_scrolled(const char* text, int, uint16_t, int offset) {
    if (trial != WIFI_TRIAL_CONNECTED) return;
    const char* ip = strstr(text, station_ip);
    assert(ip && frame_level == 255 && brightness > 0);
    // Require the whole five-column glyph, excluding the trailing spacer.
    const int advance = display_text_width("0");
    while (ip[visible]) {
        int x = MATRIX_WIDTH - offset + (int(ip - text) + int(visible)) * advance;
        if (x < 0 || x + advance - 1 > MATRIX_WIDTH) break;
        ++visible;
    }
}

static void check_address(int interval, int phase) {
    connected = false;
    trial = WIFI_TRIAL_ASSOCIATING;
    tick(interval);
    assert(engine_get_state() == STATE_SETUP_AP);
    connected = true;
    trial = WIFI_TRIAL_CONNECTED;
    visible = 0;
    // Success occurred phase ms after the last frame. Count only frames
    // strictly before teardown, even if the outgoing screen later fades.
    for (int t = interval - phase; t < WIFI_AP_SHUTDOWN_GRACE_MS; t += interval) {
        tick(interval);
        if (visible == strlen(station_ip)) return;
    }
    assert(visible == strlen(station_ip));
}

int main() {
    cfg.brightness = 40;
    ap_mode = true;
    connected = false;
    trial = WIFI_TRIAL_ASSOCIATING;
    engine_init();
    tick(6000);
    settle();
    for (const char* ip : {"10.0.0.1", "192.168.1.20", "192.168.100.200"}) {
        station_ip = ip;
        for (int interval : {RENDER_INTERVAL_MS, 60, 75, 100, 200, 350}) {
            for (int phase = 0; phase < interval; ++phase) check_address(interval, phase);
        }
    }
}
""")
            subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++17', '-Itests',
                            '-Itests/engine_stubs', '-Iinclude', '-DWIFI_AP_SHUTDOWN_GRACE_MS=' + grace,
                            str(src), 'src/weather_render.cpp', '-o', str(exe)], cwd=ROOT, check=True)
            subprocess.run([str(exe)], check=True)
