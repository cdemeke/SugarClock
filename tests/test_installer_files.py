"""Fresh-install staging must retain everything except exact embedded copies."""
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import generate_web_assets as web
from installer_files import copy_overlays


class InstallerFilesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.data = root / "data"
        self.stage = root / "stage"
        self.stage.mkdir()
        shutil.copytree(ROOT / "data/www", self.data / "www")
        paths = patch.multiple(web, DATA_WWW_DIR=self.data / "www",
                               INCLUDE_DIR=root / "include", SRC_DIR=root / "src")
        paths.start()
        self.addCleanup(paths.stop)

    def test_fresh_image_has_no_second_web_ui(self):
        embedded = web.generate_web_assets()
        copy_overlays(self.data, self.stage, embedded)
        self.assertEqual(list(self.stage.iterdir()), [])
        self.assertEqual(embedded["www/index.html"], (self.data / "www/index.html").read_bytes())

    def test_overlays_and_custom_web_files_survive(self):
        embedded = web.generate_web_assets()
        files = {
            "config.json": b'{"wifi_ssid":"fixture"}',
            "wifi_ca.pem": b"test certificate",
            "other/index.html": embedded["www/index.html"],
            "www/style.css": b"customized after generation",
            "www/custom/status": b"\x00\xff",
            "www/.local": b"ignored by the firmware generator",
        }
        for name, content in files.items():
            path = self.data / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        copy_overlays(self.data, self.stage, embedded)
        self.assertEqual(files, {p.relative_to(self.stage).as_posix(): p.read_bytes()
                                for p in self.stage.rglob("*") if p.is_file()})

    def test_incomplete_ui_stops_generation(self):
        (self.data / "www/style.css").unlink()
        (self.data / "www/index.html").write_bytes(b"")
        with self.assertRaisesRegex(RuntimeError, "index.html.*style.css"):
            web.generate_web_assets()
        self.assertFalse((web.SRC_DIR / "web_assets.cpp").exists())
