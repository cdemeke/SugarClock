"""Exercise the production portal lifecycle and DNS loop with a fake Wi-Fi driver."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PortalDnsTests(unittest.TestCase):
    def test_polling(self):
        source = (ROOT / "src/captive_portal.cpp").read_text()
        dns = source[source.index("static DNSServer"):source.index("void captive_portal_register_routes")]
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "portal_dns.inc").write_text(dns)
            exe = Path(tmp) / "portal"
            subprocess.run([
                "c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                "-Itests/engine_stubs", "-I" + tmp, "tests/test_portal_dns.cpp", "-o", exe,
            ], cwd=ROOT, check=True)
            subprocess.run([exe], check=True)


if __name__ == "__main__":
    unittest.main()
