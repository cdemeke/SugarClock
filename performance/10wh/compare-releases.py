"""Measure the release list through the MCP handler, HTTP client and local Flask app.

Run with Fleet dependencies installed from the repository root. Optionally supply
two Git revisions. No network, existing database or live credentials are used.
"""

from datetime import datetime, timezone
import io
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit


class LocalTransport:
    def __init__(self, app):
        self.http = app.test_client()
        self.size = 0

    def open(self, request, timeout=None):
        url = urlsplit(request.full_url)
        assert url.hostname == "example.org" and request.get_method() == "GET"
        reply = self.http.get(url.path, query_string=url.query, headers=dict(request.header_items()))
        assert reply.status_code == 200, reply.status_code
        self.size = len(reply.data)
        return io.BytesIO(reply.data)


def release(i):
    version = f"1.2.{i}"
    url = f"https://github.com/cdemeke/SugarClock/releases/download/v{version}"
    # Pairs of tied timestamps exercise the secondary sort.
    published = datetime.fromtimestamp(1798360600 - (i // 2) * 60, timezone.utc)
    return (version, "stable" if i % 3 else "preview", url + "/manifest.json",
            url + "/sugarclock-esp32dev.bin", "a" * 64, published.isoformat(), 1798360600)


def measure(n, directory):
    from fleet.client import FleetClient, FleetClientError, MAX_RESPONSE_BYTES
    from fleet.mcp_server import _handle_list_releases
    from fleet.sugarfleet import create_app, db, tokens

    app = create_app(dict(TESTING=True, SECRET_KEY="a" * 48, IP_GEOLOCATION_SYNCHRONOUS=True,
                          DATABASE=str(Path(directory) / f"test-{n}.sqlite"), ADMIN_TOKENS_ENABLED=True,
                          GITHUB_ALLOWLIST="test"))
    with app.app_context():
        conn = db.get_db()
        _, token = tokens.create_token(conn, owner="test", label="Test", scopes=["read"])
        conn.executemany("""
            INSERT INTO releases(version, channel, manifest_url, firmware_url, firmware_sha256,
                                 firmware_size, published_at, imported_at, approved_by)
            VALUES (?, ?, ?, ?, ?, 1700000, ?, ?, 'test')
        """, map(release, range(n)))
        conn.commit()
    client = FleetClient("https://example.org", token)
    client._opener = transport = LocalTransport(app)
    expected = [f"1.2.{i}" for i in range(n) if i % 3]
    times = []
    for _ in range(9):
        start = time.perf_counter()
        try:
            result = _handle_list_releases(client, {"channel": "stable", "limit": 30})
        except FleetClientError as exc:
            if "exceeded size limit" not in str(exc) or transport.size <= MAX_RESPONSE_BYTES:
                raise
            print(f"{n:6,} releases  {transport.size:10,} B  response limit exceeded")
            return
        times.append(1000 * (time.perf_counter() - start))
        assert result["total_matching"] == len(expected)
        assert [row["version"] for row in result["releases"]] == expected[:30]
    print(f"{n:6,} releases  {transport.size:10,} B  {statistics.median(times[2:]):7.3f} ms")


if __name__ == "__main__":
    if sys.argv[1:] == ["--fixture"]:
        sys.path.insert(0, str(Path.cwd()))
        with tempfile.TemporaryDirectory() as directory:
            for count in (34, 300, 1000, 10000):
                measure(count, directory)
    else:
        for revision in sys.argv[1:] or ["72a761a9", "7684af85"]:
            print(revision, flush=True)
            with tempfile.TemporaryDirectory() as directory:
                archive = subprocess.check_output(["git", "archive", revision, "fleet"])
                subprocess.run(["tar", "-xf", "-"], input=archive, cwd=directory, check=True)
                subprocess.run([sys.executable, str(Path(__file__).resolve()), "--fixture"],
                               cwd=directory, check=True)
