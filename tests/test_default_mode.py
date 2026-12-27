"""Exercise reset timing and navigation in the production display engine."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class DefaultModeTests(unittest.TestCase):
    def test_reset_and_rotation(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'default-mode'
            subprocess.run([
                os.environ.get('CXX', 'c++'), '-std=c++11', '-Wall', '-Wextra',
                '-Werror', '-Wno-error=unused-variable',
                '-Itests/engine_stubs', '-Iinclude', 'tests/test_default_mode.cpp',
                'src/weather_render.cpp', '-o', str(exe),
            ], cwd=ROOT, check=True)
            subprocess.run([str(exe)], check=True)
