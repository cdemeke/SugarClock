"""Exercise the production Fleet POST with scripted socket reads and no network."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class FleetResponseTests(unittest.TestCase):
    def test_response_framing_and_idle_deadline(self):
        source = (ROOT / "src/fleet_manager.cpp").read_text()
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "fleet_post.inc").write_text(
                source[source.index("static bool begin_request("):source.index("static bool post_result(")])
            exe = Path(tmp) / "fleet-response"
            subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "-I" + tmp, "tests/test_fleet_response.cpp", "-o", exe],
                           cwd=ROOT, check=True)
            subprocess.run([exe], check=True, timeout=10)
