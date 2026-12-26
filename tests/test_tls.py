import concurrent.futures
import hashlib
import importlib.util
import io
import os
import pathlib
import platform
import socket
import ssl
import subprocess
import tarfile
import tempfile
import threading
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_tls", ROOT / "scripts/build_tls.py")
tls = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tls)


class TLSSourceIntegrityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = pathlib.Path(temp.name)

    def test_cache_precedence(self):
        local = tls.local_cache_dir(self.root)
        local.mkdir(parents=True)
        (local / "mbedtls.tar.gz").touch()
        core = self.root / "core"
        with mock.patch.dict(os.environ, {"HOME": str(self.root)}, clear=True):
            self.assertEqual(tls.resolve_cache_dir(self.root),
                             self.root / ".platformio/.cache/sugarclock-tls" / tls.MBEDTLS_COMMIT)
            os.environ["PLATFORMIO_CORE_DIR"] = str(core)
            self.assertEqual(tls.resolve_cache_dir(self.root),
                             core / ".cache/sugarclock-tls" / tls.MBEDTLS_COMMIT)
            (local / "esp-idf.tar.gz").touch()
            self.assertEqual(tls.resolve_cache_dir(self.root), local)
            os.environ["SUGARCLOCK_TLS_CACHE_DIR"] = str(self.root / "override")
            self.assertEqual(tls.resolve_cache_dir(self.root),
                             self.root / "override" / tls.MBEDTLS_COMMIT)

    def test_unwritable_shared_cache_uses_local(self):
        with mock.patch.dict(os.environ, {"PLATFORMIO_CORE_DIR": str(self.root)}, clear=True), \
                mock.patch.object(tempfile, "NamedTemporaryFile", side_effect=PermissionError):
            self.assertEqual(tls.resolve_cache_dir(self.root), tls.local_cache_dir(self.root))

    def test_rejects_corrupted_cached_source(self):
        (self.root / "mbedtls.tar.gz").write_bytes(b"changed source")
        with self.assertRaisesRegex(RuntimeError, "cache checksum mismatch"):
            tls.checked_archive(self.root, "mbedtls")

    def test_corrupted_download_is_never_published(self):
        with mock.patch.object(tls.urllib.request, "urlopen", return_value=io.BytesIO(b"bad")):
            with self.assertRaisesRegex(RuntimeError, "download checksum mismatch"):
                tls.checked_archive(self.root, "mbedtls")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_concurrent_publication(self):
        content = b"verified"
        pin = ("commit", hashlib.sha256(content).hexdigest())
        archive = self.root / "mbedtls.tar.gz"
        source = self.root / "ssl.c"
        barrier = threading.Barrier(2, timeout=5)
        replace = os.replace

        def publish(temp, path):
            self.assertEqual(pathlib.Path(temp).parent, self.root)
            self.assertEqual(pathlib.Path(temp).read_bytes(), content)
            self.assertFalse(path.exists())
            barrier.wait()
            replace(temp, path)

        def build(_):
            tls.checked_archive(self.root, "mbedtls")
            tls.write_if_changed(source, content)

        with mock.patch.dict(tls.ARCHIVES, {"mbedtls": pin}), \
                mock.patch.object(tls.urllib.request, "urlopen", side_effect=lambda *a, **kw: io.BytesIO(content)), \
                mock.patch.object(os, "replace", side_effect=publish), \
                concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(build, range(2)))
        self.assertEqual(set(self.root.iterdir()), {archive, source})
        self.assertEqual(archive.read_bytes(), content)
        self.assertEqual(source.read_bytes(), content)


FLAGS = ("-O1", "-std=c99", "-Wno-deprecated-declarations", "-Iinclude",
         "-DMBEDTLS_SSL_IN_CONTENT_LEN=16384", "-DMBEDTLS_SSL_OUT_CONTENT_LEN=4096")


def host_cache_dir(fallback):
    # Never run a binary from the checkout or a configurable archive mirror.
    base = pathlib.Path.home() / ".cache"
    cache = base / "sugarclock-tls-host"
    try:
        for directory in (base, cache):
            directory.mkdir(mode=0o700, exist_ok=True)
            info = directory.lstat()
            if directory.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o022:
                return fallback
        if not os.access(cache, os.W_OK):
            return fallback
    except OSError:
        return fallback
    return cache


def compile_client(archive_path, client_source, directory):
    prefix = "mbedtls-" + tls.MBEDTLS_COMMIT + "/"
    with tarfile.open(archive_path) as archive:
        for member in archive.getmembers():
            if not member.name.startswith(prefix) or not member.isfile():
                continue
            relative = pathlib.PurePosixPath(member.name[len(prefix):])
            if not relative.parts or ".." in relative.parts or relative.parts[0] not in ("include", "library"):
                continue
            path = directory / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(tls.member_bytes(archive, member.name))
    test = directory / "test_tls_transport.c"
    test.write_bytes(client_source)
    files = sorted((directory / "library").glob("*.c")) + [test]

    def compile_file(path):
        obj = path.name + ".o"
        subprocess.run(["cc", *FLAGS, "-c", str(path), "-o", obj], cwd=directory,
                       check=True, capture_output=True)
        return obj

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(os.cpu_count() or 4, 16)) as pool:
        objects = list(pool.map(compile_file, files))
    subprocess.run(["cc", *objects, "-o", "client"], cwd=directory, check=True, capture_output=True)


def cached_client(archive, cache):
    source = (ROOT / "tests/test_tls_transport.c").read_bytes()
    version = subprocess.check_output(["cc", "--version"], stderr=subprocess.STDOUT)
    inputs = (tls.MBEDTLS_COMMIT, tls.ARCHIVES["mbedtls"][1], hashlib.sha256(source).hexdigest(),
              version, platform.machine(), FLAGS)
    client = cache / hashlib.sha256(repr(inputs).encode()).hexdigest()
    if not client.is_symlink() and client.is_file() and os.access(client, os.X_OK):
        return client
    with tempfile.TemporaryDirectory(dir=cache) as directory:
        build = pathlib.Path(directory)
        compile_client(archive, source, build)
        os.replace(build / "client", client)
    return client


class HostCacheTests(unittest.TestCase):
    def test_untrusted_host_cache_falls_back_to_private_temp(self):
        with tempfile.TemporaryDirectory() as temp:
            home = pathlib.Path(temp)
            fallback = home / "private"
            with mock.patch.object(pathlib.Path, "home", return_value=home):
                cache = host_cache_dir(fallback)
                self.assertEqual(cache, home / ".cache/sugarclock-tls-host")
                cache.chmod(0o777)
                self.assertEqual(host_cache_dir(fallback), fallback)

    def test_reuse_and_invalidation(self):
        def compile_stub(archive, source, build):
            (build / "client").write_bytes(source)
            (build / "client").chmod(0o700)

        with tempfile.TemporaryDirectory() as temp, \
                mock.patch(__name__ + ".compile_client", side_effect=compile_stub) as compile_mock, \
                mock.patch.object(subprocess, "check_output", return_value=b"cc1") as version:
            cache = pathlib.Path(temp)
            first = cached_client(None, cache)
            self.assertEqual(first, cached_client(None, cache))
            compile_mock.assert_called_once()
            version.return_value = b"cc2"
            second = cached_client(None, cache)
            with mock.patch(__name__ + ".FLAGS", FLAGS + ("-g",)):
                third = cached_client(None, cache)
            with mock.patch.object(pathlib.Path, "read_bytes", return_value=b"new source"):
                fourth = cached_client(None, cache)
            with mock.patch.object(tls, "MBEDTLS_COMMIT", "new pin"):
                fifth = cached_client(None, cache)
            self.assertEqual(len({first, second, third, fourth, fifth}), 5)
            self.assertEqual(fourth.read_bytes(), b"new source")


class TLSTransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for cache in (tls.resolve_cache_dir(ROOT), tls.local_cache_dir(ROOT)):
            if (cache / "mbedtls.tar.gz").is_file():
                break
        else:
            raise unittest.SkipTest("Run pio run first to cache the pinned TLS sources")
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.directory = pathlib.Path(cls.temp.name)
        archive = tls.checked_archive(cache, "mbedtls")
        cls.client = cached_client(archive, host_cache_dir(cls.directory))
        cls.cert = cls.directory / "cert.pem"
        cls.key = cls.directory / "key.pem"
        conf = cls.directory / "cert.conf"
        conf.write_text("[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n"
                        "[dn]\nCN=localhost\n[ext]\nsubjectAltName=DNS:localhost\n"
                        "basicConstraints=critical,CA:TRUE\n")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-config", str(conf), "-keyout", str(cls.key), "-out", str(cls.cert)],
                       check=True, capture_output=True)

    def exchange(self, hostname):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(10)
        errors = []
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = context.maximum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(self.cert, self.key)
        def serve():
            try:
                with listener:
                    raw, _ = listener.accept()
                    raw.settimeout(10)
                    with context.wrap_socket(raw, server_side=True) as conn:
                        request = bytearray()
                        while len(request) < 20000:
                            chunk = conn.recv(20000 - len(request))
                            if not chunk:
                                raise AssertionError("Truncated outgoing data")
                            request.extend(chunk)
                        if request != bytes(i % 251 for i in range(20000)):
                            raise AssertionError("Outgoing payload changed")
                        conn.sendall(bytes((i * 7) % 251 for i in range(32768)))
            except Exception as error:
                errors.append(error)
        port = listener.getsockname()[1]
        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        result = subprocess.run([str(self.client), str(port), str(self.cert), hostname],
                                capture_output=True, text=True, timeout=12)
        worker.join(12)
        self.assertFalse(worker.is_alive(), "TLS test server did not finish")
        return result, errors

    def test_verified_encryption_and_large_bidirectional_payloads(self):
        result, errors = self.exchange("localhost")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(errors, [])
        self.assertIn("certificate verified", result.stdout)

    def test_wrong_server_identity_is_rejected(self):
        result, _ = self.exchange("wrong-host.invalid")
        self.assertEqual(result.returncode, 3, result.stderr)


if __name__ == "__main__":
    unittest.main()
