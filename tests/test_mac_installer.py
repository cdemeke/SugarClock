import json
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP = ROOT / 'onboarding/TC001Setup/TC001Setup'

# Stands in for esptool: never opens a port, records each call and keeps the flashed filesystem.
FAKE_ESPTOOL = '''#!/bin/sh
echo "$@" >> "$FAKE_DIR/calls"
for last in "$@"; do :; done
case " $* " in
  *" read_flash "*) cp "$FAKE_DIR/clock.bin" "$last" ;;
  *" write_flash "*) cp "$last" "$FAKE_DIR/flashed.bin" ;;
esac
'''


def overlay_function():
    source = (ROOT / 'src/config_manager.cpp').read_text()
    start = source.index('static void config_check_littlefs_overlay()')
    return source[start:source.index('\nvoid config_init()', start)]


class InstallerConfigTests(unittest.TestCase):
    def test_first_boot_applies_every_field_the_installer_writes(self):
        # Nothing sends these settings again after flashing, so first boot must read all of them.
        source = (APP / 'Models/SetupState.swift').read_text()
        source = source[source.index('func buildConfigDictionary()'):]
        keys = set(re.findall(r'config\["(\w+)"\]', source)) | set(re.findall(r'^\s+"(\w+)":', source, re.M))
        self.assertIn('wifi_ssid', keys)
        self.assertIn('timezone', keys)
        self.assertEqual(set(), keys - set(re.findall(r'doc\["(\w+)"\]', overlay_function())))


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swiftc'), 'the Mac installer needs macOS and Swift')
class InstallFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        base = pathlib.Path(cls.tmp.name)
        sources = [ROOT / 'tests/test_mac_installer.swift']
        for path in sorted(APP.rglob('*.swift')):
            if path.name in ('TC001SetupApp.swift', 'ContentView.swift'):
                continue
            text = path.read_text().split('\n#Preview')[0] + '\n'
            text = text.replace('fm.temporaryDirectory', 'URL(fileURLWithPath: NSTemporaryDirectory())')
            if path.name == 'FlashView.swift':
                # Same install code, with its inputs passed in instead of coming from a window.
                for old, new in (('@EnvironmentObject var state: SetupState', '@ObservedObject var state: SetupState'),
                                 ('@State private var preserveSettings = true', '@Binding var preserveSettings: Bool'),
                                 ('private func startInstall()', 'func startInstall()')):
                    assert text.count(old) == 1, old
                    text = text.replace(old, new)
            sources.append(base / path.name)
            sources[-1].write_text(text)
        cls.app = base / 'app'
        (cls.app / 'Tools').mkdir(parents=True)
        shutil.copytree(APP / 'Resources/Firmware', cls.app / 'Firmware')
        cls.mklittlefs = cls.app / 'Tools/mklittlefs'
        shutil.copy(APP / 'Resources/Tools/mklittlefs', cls.mklittlefs)
        (cls.app / 'Tools/esptool').write_text(FAKE_ESPTOOL)
        subprocess.run(['swiftc', '-swift-version', '5', '-suppress-warnings', '-parse-as-library',
                        *map(str, sources), '-o', str(cls.app / 'installer')], check=True)
        runs = [('wifi', 'dexcom'), ('wifi', 'libre'), ('wifi', 'nightscout'), ('wifi', 'custom'),
                ('on-device', 'dexcom'), ('preserve', 'dexcom')]
        with ThreadPoolExecutor(len(runs)) as pool:
            cls.results = dict(zip(runs, pool.map(lambda run: cls.install(*run), runs)))

    @classmethod
    def files_in(cls, image, size, where):
        subprocess.run([str(cls.mklittlefs), '-u', str(where), '-s', str(size), '-b', '4096', '-p', '256', str(image)],
                       check=True, capture_output=True)
        return {path.name: path.read_bytes() for path in where.iterdir()}

    @classmethod
    def install(cls, mode, source):
        home = pathlib.Path(tempfile.mkdtemp(dir=cls.tmp.name))
        (home / 'tmp').mkdir()
        if mode == 'preserve':
            tree = home / 'tree'
            tree.mkdir()
            (tree / 'ca.pem').write_text('synthetic certificate')
            subprocess.run([str(cls.mklittlefs), '-c', str(tree), '-s', '458752', '-b', '4096', '-p', '256',
                            str(home / 'old.bin')], check=True, capture_output=True)
            clock = bytearray(b'\xff' * 0x400000)
            entry = lambda kind, sub, offset, size: struct.pack('<HBBII16sI', 0x50AA, kind, sub, offset, size, b'', 0)
            clock[0x8000:0x8040] = entry(1, 2, 0x9000, 0x5000) + entry(1, 0x82, 0x390000, 0x70000)
            clock[0x390000:0x400000] = (home / 'old.bin').read_bytes()
            (home / 'clock.bin').write_bytes(clock)
        env = dict(os.environ, HOME=str(home), CFFIXED_USER_HOME=str(home), ZDOTDIR=str(home), FAKE_DIR=str(home))
        done = subprocess.run([str(cls.app / 'installer'), mode, source], env=env, capture_output=True, timeout=60)
        assert done.returncode == 0, done.stderr.decode()
        result = json.loads(done.stdout)
        result['calls'] = (home / 'calls').read_text().splitlines()
        result['files'] = cls.files_in(home / 'flashed.bin', 458752, home / 'unpacked')
        return result

    def test_every_install_finishes_as_soon_as_the_clock_is_written(self):
        for run, result in self.results.items():
            with self.subTest(run=run):
                self.assertEqual('', result['error'])
                self.assertTrue(result['finished'], result['log'])
                self.assertLess(result['seconds_after_write'], 5)

    def test_progress_only_reaches_100_percent_at_the_end(self):
        for run, result in self.results.items():
            with self.subTest(run=run):
                self.assertEqual(['Ready to install', 'Saving your settings', 'Preparing device files',
                                  'Installing to device', 'Done'], result['stages'])
                self.assertEqual(sorted(result['progress']), result['progress'])
                self.assertEqual(1, result['progress'].count(1))

    def test_flashed_filesystem_carries_every_setting(self):
        for run, result in self.results.items():
            if run[0] == 'preserve':
                continue
            with self.subTest(run=run):
                self.assertEqual(['config.json'], list(result['files']))
                self.assertEqual(result['config'], json.loads(result['files']['config.json']))
                self.assertEqual('' if run[0] == 'on-device' else 'Synthetic Network', result['config']['wifi_ssid'])

    def test_preserving_settings_backs_up_first_and_ignores_entered_settings(self):
        result = self.results['preserve', 'dexcom']
        self.assertEqual(['read_flash', 'write_flash'],
                         [re.search(r'\w+_flash\b', call)[0] for call in result['calls']])
        self.assertEqual({'ca.pem': b'synthetic certificate'}, result['files'])

    def test_log_matches_the_chosen_setup(self):
        for run, expected in ((('wifi', 'dexcom'), 'will join your WiFi network'),
                              (('on-device', 'dexcom'), 'SugarClock-Setup network'),
                              (('preserve', 'dexcom'), 'Saved settings preserved')):
            with self.subTest(run=run):
                self.assertEqual(1, self.results[run]['log'].count(expected))


if __name__ == '__main__':
    unittest.main()
