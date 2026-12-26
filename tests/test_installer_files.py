"""Fresh-install staging must retain everything except exact embedded copies."""
import gc
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import generate_web_assets as web
from installer_files import stage_filesystem


class InstallerFilesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.data = root / "data"
        shutil.copytree(ROOT / "data/www", self.data / "www")
        paths = patch.multiple(web, DATA_WWW_DIR=self.data / "www",
                               INCLUDE_DIR=root / "include", SRC_DIR=root / "src")
        paths.start()
        self.addCleanup(paths.stop)

    def stage(self, embedded):
        env = Mock(spec=["subst", "Replace"])
        env.subst.return_value = str(self.data)
        # Run the hook's exit cleanup at test teardown instead of process exit.
        with patch("installer_files.atexit.register", self.addCleanup):
            stage_filesystem(env, embedded)
        env.subst.assert_called_once_with("$PROJECT_DATA_DIR")
        env.Replace.assert_called_once()
        staged = Path(env.Replace.call_args.kwargs["PROJECT_DATA_DIR"])
        self.assertNotEqual(staged.resolve(), self.data.resolve())
        # SCons consumes the directory after the hook's local variables are gone.
        gc.collect()
        self.assertTrue(staged.is_dir())
        return staged

    def test_fresh_image_has_no_second_web_ui(self):
        embedded = web.generate_web_assets()
        staged = self.stage(embedded)
        self.assertEqual(list(staged.iterdir()), [])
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
        staged = self.stage(embedded)
        self.assertEqual(files, {p.relative_to(staged).as_posix(): p.read_bytes()
                                 for p in staged.rglob("*") if p.is_file()})
        for name, content in files.items():
            self.assertEqual((self.data / name).read_bytes(), content)

    def test_incomplete_ui_stops_generation(self):
        (self.data / "www/style.css").unlink()
        (self.data / "www/index.html").write_bytes(b"")
        with self.assertRaisesRegex(RuntimeError, "index.html.*style.css"):
            web.generate_web_assets()
        self.assertFalse((web.SRC_DIR / "web_assets.cpp").exists())
