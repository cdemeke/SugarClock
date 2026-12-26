from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class OtaDisplayTests(unittest.TestCase):
    def test_foreground_loop(self):
        source = (ROOT / "src/ota_manager.cpp").read_text()
        with tempfile.TemporaryDirectory() as tmp:
            # Compile the real renderer, loop and public getter with host stubs.
            start = source.index("static void render_update_status(")
            end = source.index("\n}", source.index("void ota_get_status(", start)) + 2
            (Path(tmp) / "ota_loop.inc").write_text(source[start:end])
            binary = Path(tmp) / "ota-display"
            subprocess.run([
                "c++", "-std=c++11", "-Wall", "-Wextra", "-Werror",
                "-Iinclude", "-I", tmp, "tests/test_ota_display.cpp", "-o", binary,
            ], cwd=ROOT, check=True)
            subprocess.run([binary], check=True)
