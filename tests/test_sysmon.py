"""Exercise first System Monitor data and expiry on the production render loop."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class SystemMonitorTests(unittest.TestCase):
    def test_admission_navigation_and_expiry(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'sysmon'
            subprocess.run([
                os.environ.get('CXX', 'c++'), '-std=c++11', '-pthread', '-Wall', '-Wextra',
                '-Werror', '-Wno-error=unused-variable',
                '-Itests/engine_stubs', '-Iinclude', 'tests/test_sysmon.cpp',
                'src/sysmon_engine.cpp', 'src/weather_render.cpp', '-o', str(exe),
            ], cwd=ROOT, check=True)
            subprocess.run([str(exe)], check=True)
