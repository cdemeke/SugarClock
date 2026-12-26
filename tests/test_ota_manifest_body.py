"""Offline regression for the production manifest path and IDF's chunk decoder."""
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

from scripts import build_tls


ROOT = Path(__file__).resolve().parents[1]


class ManifestBodyTests(unittest.TestCase):
    def test_manifest_body(self):
        cache = ROOT / ".pio/tls-source" / build_tls.MBEDTLS_COMMIT
        if not (cache / "esp-idf.tar.gz").exists():
            self.skipTest("Build the firmware first to cache the pinned IDF source")
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            with tarfile.open(build_tls.checked_archive(cache, "esp-idf")) as archive:
                prefix = f"esp-idf-{build_tls.IDF_COMMIT}/components/nghttp/port/"
                for file in ["http_parser.c", "include/http_parser.h"]:
                    (tmp / Path(file).name).write_bytes(build_tls.member_bytes(archive, prefix + file))

            source = (ROOT / "src/ota_manager.cpp").read_text()
            reader = source.index("class ManifestHttpClient")
            download = source.index("static bool download_manifest_from_url(")
            (tmp / "manifest.inc").write_text(
                source[reader:source.index("static void set_state(", reader)]
                + source[download:source.index("\n}", download) + 2])
            subprocess.run(["cc", "-std=c99", "-c", "http_parser.c"], cwd=tmp, check=True)
            subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "-I.", "-I" + str(ROOT / "include"), str(ROOT / "tests/test_ota_manifest_body.cpp"),
                            "http_parser.o", "-o", "manifest"], cwd=tmp, check=True)
            subprocess.run([tmp / "manifest"], timeout=10, check=True)
