import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class WifiAddressTests(unittest.TestCase):
    def test_connected_address_polling(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = str(pathlib.Path(tmp) / "wifi-address")
            subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra",
                            "-Itests/wifi_stubs", "-Iinclude", "-Isrc",
                            "tests/test_wifi_address.cpp", "-o", exe], cwd=ROOT, check=True)
            subprocess.run([exe], check=True)
