import contextlib
import gzip
import hashlib
import io
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import generate_web_assets as generator

WEB = ROOT / 'data/www'
LOCAL_REF = re.compile(r'\b(?:src|href)="/?([\w-]+\.(?:css|js|png))(?:\?v=(\w+))?"')


def embedded(source):
    """Decode generated C++ into {path: (stored bytes, etag, decoded bytes)}."""
    arrays = {name: bytes(int(value, 16) for value in re.findall(r'0x([0-9a-f]{2})', body))
              for name, body in re.findall(r'uint8_t (\w+)\[\] PROGMEM = \{(.*?)\};', source, re.DOTALL)}
    result = {}
    for path, name, size, etag, encoding in re.findall(
            r'\{ "([^"]+)", (\w+), (\d+), "[^"]+", "(\w+)", ("gzip"|nullptr) \}', source):
        stored = arrays[name]
        assert len(stored) == int(size), path
        result[path] = (stored, etag, gzip.decompress(stored) if encoding == '"gzip"' else stored)
    return result


def generate(files):
    """Run the real generator over a throwaway site and return its C++ source."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        (tmp / 'www').mkdir()
        for name, content in files.items():
            (tmp / 'www' / name).write_bytes(content)
        with mock.patch.multiple(generator, DATA_WWW_DIR=str(tmp / 'www'), INCLUDE_DIR=str(tmp / 'include'),
                                 SRC_DIR=str(tmp / 'src')), contextlib.redirect_stdout(io.StringIO()):
            generator.generate_web_assets()
        for name, content in files.items():
            assert (tmp / 'www' / name).read_bytes() == content, 'generator changed its input'
        return (tmp / 'src/web_assets.cpp').read_text()


class FingerprintTests(unittest.TestCase):
    def test_every_embedded_page_links_the_exact_bytes_beside_it(self):
        assets = embedded((ROOT / 'src/web_assets.cpp').read_text())
        for path, (stored, etag, _) in assets.items():
            self.assertEqual(hashlib.sha256(stored).hexdigest()[:16], etag, path)
        for page in WEB.glob('*.html'):
            with self.subTest(page=page.name):
                source = page.read_text()
                built = assets['/' + page.name][2].decode()
                links = LOCAL_REF.findall(built)
                self.assertTrue(links)
                self.assertEqual([(name, assets['/' + name][1]) for name, _ in links], links)
                # Nothing but the fingerprints differs from the checked-in page.
                self.assertNotIn('?v=', source)
                self.assertEqual(source, re.sub(r'\?v=\w{16}(?=")', '', built))

    def test_changed_asset_changes_its_address_and_only_its_own(self):
        page = b'<link href="a.css"><script src="/b.js"></script>'
        first = generate({'index.html': page, 'a.css': b'a{}', 'b.js': b'1'})
        self.assertEqual(first, generate({'index.html': page, 'a.css': b'a{}', 'b.js': b'1'}))
        second = generate({'index.html': page, 'a.css': b'a{color:red}', 'b.js': b'1'})
        before, after = (dict(LOCAL_REF.findall(embedded(s)['/'][2].decode())) for s in (first, second))
        self.assertNotEqual(before['a.css'], after['a.css'])
        self.assertEqual(before['b.js'], after['b.js'])
        self.assertNotEqual(embedded(first)['/'][1], embedded(second)['/'][1])

    def test_other_references_are_left_alone(self):
        page = (b"<link href='a.css'><img srcset=\"a.png 2x\"><a href=\"/index.html\">"
                b'<script src="https://example.com/a.js"></script><script src="missing.js"></script>'
                b'<script src="a.js?x=1"></script><img src="data:image/png;base64,a.png">'
                b'<style>b{background:url("a.png")}</style><link rel="icon" href="a.ico">')
        files = {'index.html': page, 'a.css': b'a', 'a.png': b'a', 'a.js': b'a', 'a.ico': b'a'}
        self.assertEqual(page, embedded(generate(files))['/'][2])


class AssetRouteTests(unittest.TestCase):
    def test_only_the_current_fingerprint_is_cached_permanently(self):
        source = (ROOT / 'src/web_server.cpp').read_text()
        start = source.index('    for (size_t i = 0; i < get_web_assets_count(); ++i) {')
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            (tmp / 'asset_routes.inc').write_text(source[start:source.index('    // API routes', start)])
            (tmp / 'pgmspace.h').write_text('#define PROGMEM\n')
            subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-Iinclude', f'-I{tmp}',
                            'tests/test_web_asset_cache.cpp', 'src/web_assets.cpp', '-o', str(tmp / 'test')],
                           cwd=ROOT, check=True)
            subprocess.run([str(tmp / 'test')], check=True)


if __name__ == '__main__':
    unittest.main()
