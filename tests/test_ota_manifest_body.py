"""Offline regression for the production manifest path and chunk framing."""
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ManifestBodyTests(unittest.TestCase):
    def test_manifest_body(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            source = (ROOT / "src/ota_manager.cpp").read_text()
            reader = source.index("class ManifestHttpClient")
            download = source.index("static bool download_manifest_from_url(")
            (tmp / "manifest.inc").write_text(
                source[reader:source.index("static void set_state(", reader)]
                + source[download:source.index("\n}", download) + 2])
            subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "-I.", "-I" + str(ROOT / "include"), str(ROOT / "tests/test_ota_manifest_body.cpp"),
                            "-o", "manifest"], cwd=tmp, check=True)
            subprocess.run([tmp / "manifest"], timeout=10, check=True)
