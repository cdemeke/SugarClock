"""Time the authenticated Fleet device list by location or firmware version. Uses synthetic data only."""
import gzip
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile
from time import perf_counter
import uuid


def measure(root, count, groups, by_version):
    from fleet.sugarfleet import create_app, db

    with tempfile.TemporaryDirectory() as tmp:
        app = create_app(dict(TESTING=True, SECRET_KEY='fixture' * 8, GITHUB_ALLOWLIST='demo',
                              IP_GEOLOCATION_ENABLED=False,
                              DATABASE=str(Path(tmp) / 'devices.sqlite')))
        with app.app_context():
            conn = db.get_db()
            conn.executemany("""
                INSERT INTO devices (installation_id,credential_hash,friendly_name,hardware,management_protocol,
                    first_seen,last_seen,last_checkin_at,firmware_version,timezone,capabilities_json,features_json,
                    detected_city, detected_region, detected_country_code)
                VALUES (?, 'dummy', ?, 'ulanzi-tc001-esp32-4mb', 1, 1600000000, ?, ?, ?, 'America/New_York',
                    '["fleet_rollout_v1"]', '{"schema_version":1,"data_source":"demo"}', ?, 'Massachusetts', 'US')
            """, ((str(uuid.uuid5(uuid.NAMESPACE_URL, f'https://example.org/{i}')), f'Clock {i}',
                   1700000000 - i, 1700000000 - i,
                   '2.1.5' if by_version and i % groups else '2.1.4', f'City {i % groups}') for i in range(count)))
            conn.commit()
        client = app.test_client()
        with client.session_transaction() as session:
            session['github_login'] = 'demo'
            session['csrf_token'] = 'fixture'
        query = {'q': '2.1.4'} if by_version else {'location': 'City 0, MA, US'}
        times = []
        for _ in range(8):
            start = perf_counter()
            page = client.get('/admin/devices', query_string=query)
            html = page.data
            times.append((perf_counter() - start) * 1000)
            assert page.status_code == 200
        print(json.dumps(dict(count=count, groups=groups, ms=round(median(times[1:]), 2),
                              rows=html.count(b'data-search='), size=len(html), gzip=len(gzip.compress(html, 6)))), flush=True)
        if groups != 1:
            subprocess.run(['node', str(Path(__file__).with_suffix('.cjs')), str(root), str(count), str(groups),
                            next(iter(query))],
                           input=html, check=True)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        revision = sys.argv[1] if len(sys.argv) > 1 else '3d90bd39'
        archive = subprocess.check_output(['git', 'archive', revision, 'fleet'])
        subprocess.run(['tar', '-xf', '-'], input=archive, cwd=root, check=True)
        sys.path.insert(0, tmp)
        for n, groups in [(20, 5), (1000, 100), (10000, 1000), (10000, 1)]:
            measure(root, n, groups, '--version' in sys.argv[2:])
