"""Exercise first Weather navigation and System Monitor expiry on the production render loop."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class WeatherNavigationTests(unittest.TestCase):
    def test_admission_navigation_and_expiry(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'weather-navigation'
            subprocess.run([
                os.environ.get('CXX', 'c++'), '-std=c++11', '-pthread', '-Wall', '-Wextra',
                '-Werror', '-Wno-error=unused-variable',
                '-Itests/engine_stubs', '-Iinclude', 'tests/test_weather_navigation.cpp',
                'src/sysmon_engine.cpp', 'src/weather_render.cpp', '-o', str(exe),
            ], cwd=ROOT, check=True)
            subprocess.run([str(exe)], check=True)
