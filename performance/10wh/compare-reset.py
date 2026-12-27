"""Replay first data, scrolling text or a long Left press with the production engine."""

import subprocess
import sys
import tempfile
from pathlib import Path

boot = sys.argv[1:2] == ["--boot"]
message = sys.argv[1:2] == ["--message"]
if boot or message:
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
        driver = Path(tmp) / "reset.cpp"
        if message:
            # Revisions differ in whether their text stub is replaceable by a macro.
            fixture = (root / "tests/test_low_glucose.cpp").read_text()
            start = fixture.index("void display_draw_text(")
            end = fixture.index("}", start) + 1
            driver.write_text(
                "#define main glucose_test_main\n" + fixture[:start]
                + "static int textX;\n"
                + "void display_draw_text(const char*, int x, int, uint16_t) { textX=x; }"
                + fixture[end:] + "\n#undef main\n"
                + Path(__file__).with_name("message.cpp.in").read_text()
            )
        else:
            template = "first-reading.cpp.in" if boot else "reset.cpp.in"
            code = Path(__file__).with_name(template).read_text()
            if not boot:
                main = (root / "src/main.cpp").read_text()
                handler = main.split("case BTN_LEFT_LONG:")[1].split("break;")[0]
                assert "engine_set_default_mode" in handler
                code = code.replace("// LEFT_LONG", handler)
            driver.write_text(code)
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
