"""Compare alarm end times on identical simulated outages using #281's test driver."""

from pathlib import Path
import subprocess
import sys
import tempfile


def measure(revision):
    with tempfile.TemporaryDirectory() as directory:
        archive = subprocess.check_output(
            ["git", "archive", revision, "src", "include", "tests"]
        )
        subprocess.run(["tar", "-xf", "-"], input=archive, cwd=directory, check=True)
        program = Path(__file__).resolve().with_name("alarm-outages.cpp")
        # The test driver compiles extracts of the actual scheduler and alarm code.
        subprocess.run([sys.executable, "-I", "-c", """
import pathlib, subprocess, sys
sys.path.insert(0, 'tests')
from test_reading_timer import build
exe = build(pathlib.Path.cwd(), sys.argv[1], '-Itests')
subprocess.run([exe], check=True)
""", str(program)], cwd=directory, check=True)


if __name__ == "__main__":
    measure(sys.argv[1] if len(sys.argv) > 1 else "f3a8c594")
