"""Replay the production Arduino loop with a deterministic scheduler."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class LoopPacingTests(unittest.TestCase):
    def test_scheduler(self):
        source = (ROOT / "src/main.cpp").read_text()
        globals_ = source[source.index("// Performance tracking"):source.index("void setup()")]
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "main_loop.inc").write_text(globals_ + source[source.index("void loop()"):])
            exe = Path(tmp) / "loop"
            subprocess.run([
                os.environ.get("CXX", "c++"), "-std=c++17", "-O2",
                "-Itests/engine_stubs", "-Iinclude", "-I" + tmp,
                "tests/test_loop_pacing.cpp", "src/weather_render.cpp", "-o", exe,
            ], cwd=ROOT, check=True)
            subprocess.run([exe], check=True)


if __name__ == "__main__":
    unittest.main()
