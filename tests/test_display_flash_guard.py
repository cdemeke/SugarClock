import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class DisplayFlashGuardTests(unittest.TestCase):
    def test_display_serializes_fastled_show_with_flash_guard(self):
        header = (ROOT / 'include/display.h').read_text()
        display = (ROOT / 'src/display.cpp').read_text()

        self.assertIn('void display_flash_lock();', header)
        self.assertIn('void display_flash_unlock();', header)
        self.assertIn('struct DisplayFlashGuard', header)

        self.assertIn('xSemaphoreCreateRecursiveMutexStatic(&display_hw_mutex_storage)', display)
        self.assertRegex(
            display,
            r'xSemaphoreTakeRecursive\(display_hw_mutex,\s*portMAX_DELAY\);[\s\S]*?'
            r'FastLED\.show\(output_brightness\);[\s\S]*?'
            r'xSemaphoreGiveRecursive\(display_hw_mutex\);',
        )

    def test_config_and_ble_flash_writes_hold_display_flash_guard(self):
        config_src = (ROOT / 'src/config_manager.cpp').read_text()
        ble_src = (ROOT / 'src/ble_manager.cpp').read_text()

        self.assertIn('#include "display.h"', config_src)
        for fn in ('bool config_save()', 'void config_bond_reset_finished()', 'void config_reset()',
                   'bool config_ca_write(', 'bool config_ca_delete()'):
            idx = config_src.find(fn)
            self.assertNotEqual(idx, -1, f'Missing {fn} in src/config_manager.cpp')
            snippet = config_src[idx:idx + 220]
            self.assertIn('DisplayFlashGuard', snippet, f'{fn} must acquire DisplayFlashGuard')
            # Preserve lock ordering: ConfigGuard before DisplayFlashGuard.
            self.assertLess(snippet.index('ConfigGuard'), snippet.index('DisplayFlashGuard'),
                            f'{fn} must acquire ConfigGuard before DisplayFlashGuard')

        bond_idx = ble_src.find('void recordBondUse(')
        self.assertNotEqual(bond_idx, -1)
        self.assertIn('DisplayFlashGuard', ble_src[bond_idx:bond_idx + 280])

    def test_download_retry_check_releases_the_display_before_locking_config(self):
        fleet_src = (ROOT / 'src/fleet_manager.cpp').read_text()
        body = fleet_src.split('static bool download_retry_waiting(', 1)[1].split('\n}\n', 1)[0]
        flash, config = body.split('\n    }\n', 1)
        self.assertLess(flash.index('DisplayFlashGuard'), flash.index('prefs.begin('))
        self.assertNotIn('ConfigGuard guard', flash)
        self.assertIn('ConfigGuard guard', config)
        self.assertNotIn('prefs.', config)

    def test_i2s_dma_buffer_count_increased_above_two(self):
        ini = (ROOT / 'platformio.ini').read_text()
        match = re.search(r'-DFASTLED_ESP32_I2S_NUM_DMA_BUFFERS=(\d+)', ini)
        self.assertIsNotNone(match, 'platformio.ini should configure FASTLED_ESP32_I2S_NUM_DMA_BUFFERS')
        self.assertGreaterEqual(int(match.group(1)), 4)

    def test_no_data_keeps_loading_during_fade_out(self):
        engine = (ROOT / 'src/glucose_engine.cpp').read_text()
        idx = engine.find('case STATE_NO_DATA:')
        self.assertNotEqual(idx, -1)
        snippet = engine[idx:idx + 700]
        self.assertIn('TRANSITION_FADE_OUT', snippet)
        self.assertIn('display_scroll_text("Loading..."', snippet)


if __name__ == '__main__':
    unittest.main()
