"""Replay the first reading (--boot) or a long Left press with the production engine."""

import subprocess
import sys
import tempfile
from pathlib import Path

boot = sys.argv[1:2] == ["--boot"]
if boot:
    del sys.argv[1]
for source in sys.argv[1:]:
    print(source, flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(source).resolve()
        if not root.is_dir():
            root = Path(tmp)
            commit = subprocess.check_output(
                ["git", "rev-parse", "--verify", source + "^{commit}"], text=True
            ).strip()
            archive = subprocess.check_output(
                ["git", "archive", commit, "src", "tests", "include"]
            )
            subprocess.run(["tar", "-xf", "-", "-C", tmp], input=archive, check=True)
        handler = ""
        if not boot:
            main = (root / "src/main.cpp").read_text()
            handler = main.split("case BTN_LEFT_LONG:")[1].split("break;")[0]
            assert "engine_set_default_mode" in handler
        driver = Path(tmp) / "reset.cpp"
        driver.write_text(
            Path(__file__)
            .with_name("first-reading.cpp.in" if boot else "reset.cpp.in")
            .read_text()
            .replace("// LEFT_LONG", handler)
        )
        exe = Path(tmp) / "reset"
        subprocess.run(
            [
                "c++",
                "-O2",
                "-std=c++17",
                "-Itests",
                "-Itests/engine_stubs",
                "-Iinclude",
                driver,
                "src/weather_render.cpp",
                "-o",
                exe,
            ],
            cwd=root,
            check=True,
        )
        subprocess.run([exe], check=True)
