"""Exercise the production clock with simulated millis, SNTP, and DS1307."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class TimeEngineTests(unittest.TestCase):
    def test_nonblocking_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'time-engine'
            subprocess.run([
                os.environ.get('CXX', 'c++'), '-std=c++17', '-Wall', '-Wextra',
                '-Werror', '-pthread', '-Itests/engine_stubs', '-Iinclude',
                'tests/test_time_engine.cpp', '-o', exe,
            ], cwd=ROOT, check=True)
            for scenario in ('dropped', 'seeded', 'wrap', 'deadline',
                             'late', 'reconnect', 'spring', 'fall', 'jumps', 'concurrent'):
                with self.subTest(scenario=scenario):
                    subprocess.run([exe, scenario], check=True, timeout=5)
