"""Measure fully lit messages using the firmware renderer and its host peripherals."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def replay(revision, temp):
    root = Path(revision).resolve()
    if not root.is_dir():
        commit = subprocess.check_output(["git", "rev-parse", "--verify", revision + "^{commit}"], text=True).strip()
        archive = subprocess.check_output(["git", "archive", commit, "src", "include", "tests"])
        subprocess.run(["tar", "-xf", "-", "-C", temp], input=archive, check=True)
        root = temp
    # Use the same fake clock, buttons, sensors and display on either side of
    # the queue API change. Replace only the notification and text stubs.
    prefix = (root / "tests/test_low_glucose.cpp").read_text().split("static void tick(")[0]
    prefix = re.sub(r"^[^\n]*(?:notify_has_active|notify_is_urgent|notify_get_text|notify_current|"
                    r"notify_push|display_draw_text)\([^\n]*?\) \{.*?\}[ \t]*$", "", prefix, flags=re.M | re.S)
    driver = temp / "driver.cpp"
    driver.write_text(prefix + '\n#include "../src/notify_engine.cpp"\n' +
                      Path(__file__).with_name("notifications.cpp").read_text())
    exe = temp / "replay"
    subprocess.run(["c++", "-O2", "-std=c++17", "-Itests", "-Itests/engine_stubs", "-Iinclude",
                    str(driver), "src/weather_render.cpp", "-o", str(exe)], cwd=root, check=True)
    subprocess.run([str(exe)], check=True)


for version in sys.argv[1:] or ["72a761a9", "a0cac83a"]:
    print(version, flush=True)
    with tempfile.TemporaryDirectory() as directory:
        replay(version, Path(directory))
