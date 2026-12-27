"""Replay Fleet MCP device reads against synthetic accounts and local Flask.

Run with Fleet dependencies from the repository root. Pass one or more git
revisions, or --fixture to use the current directory's Fleet sources.
Add --filters to measure channel, connectivity and mixed filters.
"""
import io
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
from uuid import UUID


class LocalTransport:
    def __init__(self, app):
        self.http = app.test_client()
        self.sizes = []

    def open(self, request, timeout=None):
        url = urlsplit(request.full_url)
        assert url.hostname == "example.org"
        reply = self.http.open(url.path, method=request.get_method(), query_string=url.query,
                               headers=dict(request.header_items()), data=request.data)
        assert reply.status_code == 200, reply.status_code
        self.sizes.append(len(reply.data))
        return io.BytesIO(reply.data)


def ident(index):
    return str(UUID(int=index + 0xabcdef)).upper()


def measure(n, directory, snapshots, filtered):
    from fleet.client import FleetClient, FleetClientError, MAX_RESPONSE_BYTES
    from fleet.mcp_server import _handle_get_device, _handle_list_devices
    from fleet.sugarfleet import create_app, db, tokens

    app = create_app(dict(TESTING=True, SECRET_KEY="a" * 48, IP_GEOLOCATION_ENABLED=False,
                          DATABASE=str(Path(directory) / f"{n}.sqlite"), ADMIN_TOKENS_ENABLED=True,
                          GITHUB_ALLOWLIST="test"))
    with app.app_context():
        conn = db.get_db()
        _, token = tokens.create_token(conn, owner="test", label="Test", scopes=["read"])
        conn.executemany("""
            INSERT INTO devices(installation_id, credential_hash, friendly_name, hardware,
                management_protocol, first_seen, last_seen, last_checkin_at, firmware_version,
                channel, timezone, capabilities_json, detected_city, detected_region, detected_country_code)
            VALUES (?, 'synthetic', ?, 'ulanzi-tc001-esp32-4mb', 1, 1700000000, ?, ?, '1.2.3',
                'stable', 'America/New_York', '["fleet_rollout_v1"]', 'Boston', 'MA', 'US')
        """, ((ident(i), f"Desk {i:05}", 1700000000+i, 1700000000+i) for i in range(n)))
        if filtered:
            from fleet.sugarfleet import admin, util
            # Fix observation time in this fixture process. Include ties in last_seen.
            util.now_epoch = admin.now_epoch = lambda: 1800000000
            conn.execute("""
                UPDATE devices SET last_seen = 1800000000 - id / 30
                    - CASE WHEN id % 5 = 1 THEN 40000 ELSE 0 END,
                    channel = CASE WHEN id % 10 = 0 THEN 'preview' ELSE 'stable' END
            """)
        conn.commit()

    client = FleetClient("https://example.org", token)
    client._opener = transport = LocalTransport(app)
    cases = (
        ("lookup", _handle_get_device, {"installation_id": ident(0).lower()}),
        ("recent", _handle_list_devices, {"limit": 50}),
        ("search", _handle_list_devices, {"query": "desk 0000", "limit": 5}),
    )
    if filtered:
        cases = (
            ("stable", _handle_list_devices, {"channel": "stable", "limit": 50}),
            ("online", _handle_list_devices, {"state": "online", "limit": 50}),
            ("offline", _handle_list_devices, {"state": "offline", "limit": 50}),
            ("mixed", _handle_list_devices, {"state": "online", "channel": "stable",
                                             "query": "desk 0", "limit": 5}),
        )
    for name, handler, args in cases:
        times = []
        for _ in range(8):
            transport.sizes.clear()
            start = time.perf_counter()
            try:
                result = handler(client, args)
            except FleetClientError as exc:
                if "exceeded size limit" not in str(exc) or max(transport.sizes) <= MAX_RESPONSE_BYTES:
                    raise
                result = None
            times.append(1000 * (time.perf_counter() - start))
            if result is None:
                assert n == 10000
                continue
            if name == "lookup":
                assert result["device"]["installation_id"] == ident(0)
            elif filtered:
                expected = [i for i in range(1, n + 1)
                            if ("channel" not in args or i % 10 != 0)
                            and ("state" not in args or (args["state"] == "offline") == (i % 5 == 1))]
                expected.sort(key=lambda i: i % 5 == 1)
                assert result["total_matching"] == len(expected)
                assert [row["id"] for row in result["devices"]] == expected[:args["limit"]]
            else:
                total = 10 if name == "search" else n
                assert result["total_matching"] == total
                ids = [row["id"] for row in result["devices"]]
                assert ids == list(range(total, 0, -1))[:args["limit"]]
            del result["observed_at"]
            snapshot = snapshots / f"{n}-{name}.json"
            if snapshot.exists():
                assert json.loads(snapshot.read_text()) == result
            else:
                snapshot.write_text(json.dumps(result))
        status = "response limit exceeded" if result is None else "ok"
        print(f"{n:6,} {name} {statistics.median(times[1:]):8.3f} ms "
              f"{sum(transport.sizes):10,} bytes  {status}", flush=True)


def main():
    filtered = "--filters" in sys.argv[1:]
    if filtered:
        sys.argv.remove("--filters")
    with tempfile.TemporaryDirectory() as directory:
        if sys.argv[1:2] == ["--fixture"]:
            sys.path.insert(0, str(Path.cwd()))
            snapshots = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(directory)
            for count in (20, 1000, 5000, 10000):
                measure(count, directory, snapshots, filtered)
        elif len(sys.argv) > 1:
            for revision in sys.argv[1:]:
                print(revision, flush=True)
                with tempfile.TemporaryDirectory() as checkout:
                    archive = subprocess.check_output(["git", "archive", revision, "fleet"])
                    subprocess.run(["tar", "-xf", "-"], input=archive, cwd=checkout, check=True)
                    command = [sys.executable, str(Path(__file__).resolve()), "--fixture", directory]
                    if filtered:
                        command.append("--filters")
                    subprocess.run(command, cwd=checkout, check=True)
        else:
            raise SystemExit("Provide one or more git revisions, or --fixture")


if __name__ == "__main__":
    main()
