"""Compare subprocess overhead using #157's installer and simulated USB on macOS."""

from pathlib import Path
import subprocess
import sys
import tempfile

DRIVER = """
import statistics
from test_mac_installer import InstallFlowTests as Flow

try:
    Flow.setUpClass()
    for mode in ("preserve", "wifi"):
        runs = [Flow.install(mode, "dexcom") for _ in range(5)]
        assert all(run["finished"] and not run["error"] for run in runs)
        samples = [run["elapsed_ms"] for run in runs]
        print(mode, round(statistics.median(samples), 2), "ms median", flush=True)
finally:
    Flow.doClassCleanups()
"""


def measure(revision):
    print(revision, flush=True)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        archive = subprocess.check_output([
            "git", "archive", "2ac43a69", "onboarding/TC001Setup", "src/config_manager.cpp",
            "tests/test_mac_installer.py", "tests/test_mac_installer.swift",
        ])
        subprocess.run(["tar", "-xf", "-", "-C", root], input=archive, check=True)
        runner = "onboarding/TC001Setup/TC001Setup/Helpers/ProcessRunner.swift"
        (root / runner).write_bytes(subprocess.check_output(["git", "show", revision + ":" + runner]))
        test = root / "tests/test_mac_installer.swift"
        # Increase observation resolution only in the test driver.
        swift = test.read_text().replace("nanoseconds: 20_000_000", "nanoseconds: 500_000")
        test.write_text(swift.replace('"finished": state.flashStage',
                                      '"elapsed_ms": Date().timeIntervalSince(started) * 1000, "finished": state.flashStage'))
        subprocess.run([sys.executable, "-c", DRIVER], cwd=root / "tests", check=True)


if __name__ == "__main__":
    for commit in sys.argv[1:] or ["72a761a9", "1670dac0"]:
        measure(commit)
