"""Run the production display engine: chosen screens cut in, automatic ones fade."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ManualNavigationTests(unittest.TestCase):
    def test_chosen_screens_appear_at_once_and_automatic_changes_fade(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'manual-navigation'
            subprocess.run([
                os.environ.get('CXX', 'c++'), '-std=c++11', '-Wall', '-Wextra',
                '-Werror', '-Wno-error=unused-variable',
                '-I', str(ROOT / 'tests/engine_stubs'), '-I', str(ROOT / 'include'),
                str(ROOT / 'tests/test_manual_navigation.cpp'),
                str(ROOT / 'src/weather_render.cpp'), '-o', str(exe),
            ], check=True)
            subprocess.run([str(exe)], check=True)


if __name__ == '__main__':
    unittest.main()
