"""Run the production Dexcom request sequence with a scripted ESP32 transport."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class DexcomTlsReuseTests(unittest.TestCase):
    def test_fetch_lifetime_and_recovery(self):
        source = (ROOT / 'src/http_client.cpp').read_text()
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'dexcom.inc').write_text(
                source[source.index('#define DEXCOM_APP_ID'):source.index('static GlucoseReading')] +
                source[source.index('static char dexcom_session_id'):source.index('// Demo mode:')] +
                source[source.index('class DexcomResponse'):source.index('static bool dexcom_fetch_glucose()')])
            exe = str(Path(tmp) / 'dexcom')
            subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            '-I' + tmp, 'tests/test_dexcom_tls_reuse.cpp', '-o', exe],
                           cwd=ROOT, check=True)
            subprocess.run([exe], check=True)
