"""Compare a Fleet read endpoint with a trusted local baseline module.

Run from the repo root after installing fleet/requirements.txt, e.g.
git show beb7fde4:fleet/sugarfleet/telemetry.py > /tmp/old.py
python -m fleet.benchmark_dashboards overview /tmp/old.py
For releases, use release_dashboard.py and the 'releases' argument.
"""
import argparse
import importlib.util
import json
from pathlib import Path
from statistics import median
import tempfile
from time import perf_counter_ns, time
from unittest.mock import patch

from fleet.demo import build_demo
from fleet.sugarfleet import release_dashboard, telemetry
from fleet.sugarfleet.db import get_db


def populate(db, total, now):
    # Keep the demo's devices, rollouts, approval evidence and history.
    rows = []
    for i in range(24, total):
        age = (30, 150, 900, 5000, 86400, 3*86400, 14*86400, 40*86400)[i % 8]
        features = dict(schema_version=1, companion_character=i % 7,
                        data_source=('dexcom', 'libre', 'custom')[i % 3])
        for j, name in enumerate(sorted(telemetry.BOOLEAN_FEATURES)):
            if i % 5 or j < 4:
                features[name] = bool((i >> (j % 8)) & 1)
        legacy = i % 11 == 0
        rows.append((f'synthetic-{i}', f'hash-{i}', 'ulanzi-tc001-esp32-4mb',
                     now-60*86400, now-age, now-age, f'0.3.{i % 12}',
                     '[]' if legacy else '["fleet_rollout_v1"]',
                     None if legacy else json.dumps(features), f'City {i % 37}'))
    db.executemany("""
        INSERT INTO devices(installation_id,credential_hash,hardware,management_protocol,
          first_seen,last_seen,last_checkin_at,firmware_version,channel,timezone,
          verification_state,capabilities_json,features_json,detected_city,detected_country_code)
        VALUES(?,?,?,1,?,?,?,?,'stable','UTC','verified',?,?,?,'US')
    """, rows)
    db.commit()


def run(args):
    spec = importlib.util.spec_from_file_location('fleet.sugarfleet.baseline', args.baseline)
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    module, name, route = (
        (telemetry, 'overview', 'overview') if args.endpoint == 'overview'
        else (release_dashboard, 'build_dashboard', 'releases/dashboard')
    )
    versions = [getattr(old, name), getattr(module, name)]
    now = int(time())
    with tempfile.TemporaryDirectory() as directory, patch('time.time', return_value=now):
        app = build_demo(Path(directory) / 'demo.db', 8081)
        with app.app_context():
            populate(get_db(), args.devices, now)
        client = app.test_client()
        samples = [[], []]
        for i in range(args.rounds + 2):
            responses = []
            for side in (i % 2, 1 - i % 2):
                with patch.object(module, name, versions[side]):
                    start = perf_counter_ns()
                    response = client.get('/admin/api/' + route, base_url='http://127.0.0.1:8081')
                    data = response.data
                    elapsed = (perf_counter_ns() - start) / 1e6
                if response.status_code != 200:
                    raise RuntimeError(response.status_code)
                responses.append(data)
                if i >= 2:
                    samples[side].append(elapsed)
            if responses[0] != responses[1]:
                raise ValueError(f'Response mismatch at pair {i}')
        before, after = map(median, samples)
        print(json.dumps(dict(endpoint=args.endpoint, devices=args.devices,
                              before_ms=before, after_ms=after,
                              reduction_pct=100 * (1 - after / before),
                              paired_ms=list(zip(*samples))), indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('endpoint', choices=['overview', 'releases'])
    parser.add_argument('baseline', type=Path)
    parser.add_argument('--devices', type=int, default=1000)
    parser.add_argument('--rounds', type=int, default=24)
    args = parser.parse_args()
    if args.devices < 24 or args.rounds < 1:
        parser.error('Use at least 24 devices and one measured pair')
    run(args)
