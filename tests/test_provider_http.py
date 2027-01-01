"""Exercise the provider adapter against the installed Arduino ESP32 decoder."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SDK = Path(os.environ.get('PLATFORMIO_CORE_DIR', Path.home() / '.platformio')) / 'packages/framework-arduinoespressif32'


def functions(path, signatures):
    source = path.read_text()
    for signature in signatures:
        start = source.index(signature)
        yield source[start:source.index('\n}', start) + 2]


class ProviderHttpTests(unittest.TestCase):
    def test_body_deadlines_and_completion(self):
        if not SDK.exists():
            self.skipTest('Install the pinned PlatformIO framework first')
        http = SDK / 'libraries/HTTPClient/src'
        stream = SDK / 'cores/esp32/Stream.cpp'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mbedtls').mkdir()
            (root / 'lwip').mkdir()
            for stub in ('HTTPClient.h', 'StreamString.h', 'mbedtls/ssl.h', 'lwip/sockets.h'):
                (root / stub).touch()
            (root / 'decoder.inc').write_text('\n'.join([
                *(line for line in (http / 'HTTPClient.h').read_text().splitlines()
                  if line.startswith(('#define HTTPC_ERROR_', '#define HTTP_TCP_BUFFER_SIZE'))),
                *functions(stream, ['int Stream::timedRead()', 'size_t Stream::readBytes(char *',
                                    'String Stream::readStringUntil(']),
                *functions(http / 'HTTPClient.cpp', [
                    'bool HTTPClient::connected()', 'void HTTPClient::disconnect(',
                    'int HTTPClient::writeToStream(', 'int HTTPClient::writeToStreamDataBlock(',
                    'int HTTPClient::returnError(', 'String HTTPClient::getString(']),
            ]))
            exe = root / 'provider-http'
            subprocess.run(['c++', '-std=c++17', '-DARDUINO_ARCH_ESP32', '-Iinclude', '-I' + tmp,
                            'tests/test_provider_http.cpp', '-o', exe], cwd=ROOT, check=True)
            subprocess.run([exe], check=True, timeout=10)
