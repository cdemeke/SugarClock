"""Compile the actual long Left dispatch, button handling and display engine for each revision."""

import subprocess
import sys
import tempfile
from pathlib import Path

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
        main = (root / "src/main.cpp").read_text()
        handler = main.split("case BTN_LEFT_LONG:")[1].split("break;")[0]
        assert "engine_set_default_mode" in handler
        driver = Path(tmp) / "reset.cpp"
        driver.write_text(
            Path(__file__)
            .with_name("reset.cpp.in")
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
