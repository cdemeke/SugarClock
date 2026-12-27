"""Exercise the production notification queue with simulated time and writers."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class NotificationTests(unittest.TestCase):
    def test_order_expiry_and_snapshots(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'notifications'
            subprocess.run([
                os.environ.get('CXX', 'c++'), '-std=c++11', '-Wall', '-Wextra',
                '-Werror', '-pthread', '-Itests/engine_stubs', '-Iinclude',
                'tests/test_notify_engine.cpp', 'src/notify_engine.cpp', '-o', exe,
            ], cwd=ROOT, check=True)
            subprocess.run([exe], check=True, timeout=30)
