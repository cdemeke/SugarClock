import pathlib
import re
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]

HARNESS = r'''
#include <cassert>
struct { void println(const char*) {} } Serial;
static bool portal_up = false, connected = false, trial_active = false;
enum WifiTrialState { WIFI_TRIAL_IDLE, WIFI_TRIAL_FAILED_AUTH };
static WifiTrialState trial_state = WIFI_TRIAL_IDLE;
static bool stack_reset_pending = false, clean_sta_attempt_active = false;
static unsigned long portal_shutdown_at_ms = 0, manual_portal_opened_ms = 0, now_ms = 1000;
static int starts = 0;
static unsigned long millis() { return now_ms; }
static void portal_start() { portal_up = true; ++starts; }
bool wifi_is_connected() { return connected; }
#include "open_portal.inc"
int main() {
    connected = true;
    assert(!wifi_open_setup_portal() && !portal_up);   // working WiFi: nothing to recover
    connected = false;
    stack_reset_pending = true;
    clean_sta_attempt_active = true;
    portal_shutdown_at_ms = 5000;
    trial_state = WIFI_TRIAL_FAILED_AUTH;
    assert(wifi_open_setup_portal() && portal_up && starts == 1);
    assert(!stack_reset_pending && !clean_sta_attempt_active && portal_shutdown_at_ms == 0 && trial_state == WIFI_TRIAL_IDLE && manual_portal_opened_ms == 1000);
    now_ms = 2000;
    portal_shutdown_at_ms = 9000;
    assert(wifi_open_setup_portal() && starts == 1 && portal_shutdown_at_ms == 0 && manual_portal_opened_ms == 2000); // refreshes idle timer
    return 0;
}
'''


class SetupPortalGateTests(unittest.TestCase):
    def test_saved_wifi_never_opens_the_portal_by_itself(self):
        source = (ROOT / 'src/wifi_manager.cpp').read_text()
        loop = source[source.index('void wifi_loop()'):source.index('// ---------------------------------------------------------------------------\n// Accessors')]
        after_unconfigured = loop[loop.rindex('if (!config_has_wifi())'):]
        after_unconfigured = after_unconfigured[after_unconfigured.index('return;\n    }') :]
        self.assertNotIn('portal_start()', after_unconfigured)
        self.assertNotIn('WIFI_SETUP_AP_AFTER_MS', source)

    def test_button_hold_opens_the_portal_only_while_offline(self):
        source = (ROOT / 'src/wifi_manager.cpp').read_text()
        body = source[source.index('bool wifi_open_setup_portal()'):source.index('// ---------------------------------------------------------------------------\n// Init')]
        with tempfile.TemporaryDirectory() as tmp:
            (pathlib.Path(tmp) / 'open_portal.inc').write_text(body)
            (pathlib.Path(tmp) / 'test.cpp').write_text(HARNESS)
            exe = str(pathlib.Path(tmp) / 'test')
            subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I' + tmp,
                            str(pathlib.Path(tmp) / 'test.cpp'), '-o', exe], check=True)
            subprocess.run([exe], check=True)

    def test_recovery_gesture_opens_the_portal(self):
        main = (ROOT / 'src/main.cpp').read_text()
        branch = main[main.index('if (evt == BTN_PAIRING) {'):main.index('} else if ((evt == BTN_MIDDLE_SHORT')]
        self.assertIn('wifi_open_setup_portal();', branch)

    def test_no_wifi_screen_shows_recovery_hint(self):
        engine = (ROOT / 'src/glucose_engine.cpp').read_text()
        block = engine[engine.index('case STATE_NO_WIFI:'):engine.index('case STATE_SETUP_AP:')]
        self.assertIn('Hold middle 3s for setup', block)


if __name__ == '__main__':
    unittest.main()
