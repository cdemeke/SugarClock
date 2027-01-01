#!/usr/bin/env python3
"""Disposable local dashboard with synthetic clocks. No production credentials/data.

Run: python -m fleet.demo
Open http://127.0.0.1:8081/admin/overview. All changes disappear on exit.
"""
import argparse
import datetime
import json
from pathlib import Path
import secrets
import tempfile
import time
import uuid

from flask import abort, request, session
from fleet.sugarfleet import create_app
from fleet.sugarfleet.db import get_db
from fleet.sugarfleet import release_dashboard, rollouts, tokens
from fleet.sugarfleet.security import hash_device_credential


def build_demo(database, port, *, enable_tokens=False):
    secret = secrets.token_hex(32)
    app = create_app({'TESTING': True, 'DATABASE': str(database), 'SECRET_KEY': secret,
                      'DEVICE_CREDENTIAL_PEPPER': secret, 'GITHUB_ALLOWLIST': 'local-demo',
                      'SESSION_COOKIE_SECURE': False, 'IP_GEOLOCATION_ENABLED': False,
                      'TRUSTED_PROXY_HOPS': 0, 'GITHUB_CLIENT_ID': '', 'GITHUB_CLIENT_SECRET': '',
                      'GITHUB_API_TOKEN': '', 'ADMIN_TOKENS_ENABLED': bool(enable_tokens)})

    @app.before_request
    def local_session():
        if request.remote_addr not in {'127.0.0.1', '::1'} or request.host not in {f'127.0.0.1:{port}', f'localhost:{port}'}:
            abort(403)
        if request.path.startswith('/device/') or request.path.startswith('/auth/'):
            abort(403)
        if request.path.endswith('/releases/sync') or request.path.endswith('/releases/import'):
            abort(403, 'Synthetic demo does not import real releases')
        if 'Authorization' not in request.headers:
            session['github_login'] = 'local-demo'
            session.setdefault('csrf_token', secrets.token_urlsafe(32))

    now = int(time.time())
    with app.app_context():
        connection = get_db()
        for index in range(24):
            identity = str(uuid.uuid4())
            nickname = ['My desk', 'Kitchen clock', 'Test bench'][index] if index < 3 else ''
            age = [30, 150, 260, 900, 5000, 86400, 14*86400, 40*86400][index % 8]
            features = {'schema_version': 1, 'data_source': ['dexcom', 'libre', 'custom'][index % 3],
                        'weather_enabled': index % 3 != 0, 'companion_enabled': index % 4 != 0,
                        'companion_character': index % 7, 'timer_enabled': index % 2 == 0,
                        'stopwatch_enabled': False, 'auto_cycle_enabled': True, 'countdown_enabled': False}
            connection.execute("INSERT INTO devices(installation_id,credential_hash,hardware,management_protocol,first_seen,last_seen,last_checkin_at,firmware_version,channel,timezone,verification_state,friendly_name,capabilities_json,features_json,features_reported_at,detected_city,detected_country_code) VALUES(?,?,?,1,?,?,?,'0.3.0','stable','UTC','verified',?,?,?,?,?,?)",
                (identity, hash_device_credential(secrets.token_urlsafe(32), secret), 'ulanzi-tc001-esp32-4mb',
                 now-60*86400, now-age, now-age, nickname, json.dumps(['fleet_rollout_v1', 'fleet_managed_window_v1'] if index < 20 else []),
                 json.dumps(features) if index < 20 else None, now-age if index < 20 else None,
                 ['Boston','London','Toronto'][index%3], ['US','GB','CA'][index%3]))
        # Synthetic adoption and history make the overview useful for visual review.
        connection.execute("UPDATE devices SET firmware_version='0.3.1' WHERE id BETWEEN 17 AND 20")
        connection.execute("UPDATE devices SET firmware_version='0.3.2' WHERE id > 20")
        # Matches the counts shape maintenance() records; two skipped days show snapshot gaps.
        for offset in range(30):
            if offset in (12, 13):
                continue
            captured = now - offset * 86400
            day = datetime.datetime.fromtimestamp(captured, datetime.timezone.utc).date().isoformat()
            active = max(3, 21 - offset // 2)
            connection.execute("INSERT INTO daily_metrics VALUES(?,?,?)",
                (day, captured, json.dumps({'total': min(24, active + 3), 'active_30d': active,
                    'active_7d': max(2, active - 3), 'online': max(1, active // 2 - offset % 3)})))
        demo_releases = [
            ('0.4.0', 'stable', '1' * 64, 'a4f91c2', 'Fixes overnight Wi-Fi reconnect and smooths bedtime brightness fade.'),
            ('0.5.0', 'preview', '2' * 64, 'b8d13fe', 'Refreshes readings immediately after Wi-Fi reconnects.'),
            ('0.5.0', 'stable', '2' * 64, 'b8d13fe', 'Refreshes readings immediately after Wi-Fi reconnects.'),
            ('0.3.2', 'stable', '3' * 64, '7d44e11', 'Adds LibreLinkUp regional fallback and reduces low-brightness flicker.'),
        ]
        for version, channel, sha, commit_sha, summary in demo_releases:
            connection.execute(
                "INSERT INTO releases(version,channel,manifest_url,firmware_url,firmware_sha256,firmware_size,"
                "published_at,imported_at,approved_by,metadata_complete,commit_sha,summary_text) "
                "VALUES(?,?,?,?,?,1420000,?,?,?,1,?,?)",
                (version, channel, f'https://example.invalid/releases/v{version}-{channel}/ota-manifest.json',
                 f'https://example.invalid/releases/v{version}-{channel}/firmware.bin', sha,
                 '2026-09-12T00:00:00Z', now, 'synthetic-demo', commit_sha, summary),
            )
        connection.commit()
        rollouts.create(connection, {'release_id': 1, 'kind': 'stable', 'percentage': 10}, 'local-demo')
        # Add realistic synthetic bench evidence for the visual Releases dashboard.
        release_dashboard.submit_report(connection, 1, {
            'stage': 'dev', 'status': 'passed', 'run_id': 'demo-dev-040', 'sequence': 1,
            'firmware_sha256': '1' * 64, 'started_at': now - 72000, 'finished_at': now - 71140,
            'summary': {'checks_passed': 8, 'checks_total': 8, 'duration_s': 860, 'resets': 0, 'rollbacks': 0, 'binary_matched': True},
        }, 'local-demo', now=now - 71140)
        release_dashboard.submit_report(connection, 1, {
            'stage': 'stable', 'status': 'passed', 'run_id': 'demo-stable-040', 'sequence': 1,
            'firmware_sha256': '1' * 64, 'started_at': now - 70000, 'finished_at': now - 5200,
            'summary': {'duration_s': 64800, 'verified_pct': 99.8, 'min_heap_kb': 41, 'resets': 0, 'wifi_drops': 0, 'binary_matched': True, 'distinct_clocks': True},
        }, 'local-demo', now=now - 5200)
        release_dashboard.submit_report(connection, 3, {
            'stage': 'dev', 'status': 'passed', 'run_id': 'demo-dev-050', 'sequence': 1,
            'firmware_sha256': '2' * 64, 'started_at': now - 36000, 'finished_at': now - 35100,
            'summary': {'checks_passed': 8, 'checks_total': 8, 'duration_s': 900, 'resets': 0, 'rollbacks': 0, 'binary_matched': True},
        }, 'local-demo', now=now - 35100)
        release_dashboard.submit_report(connection, 3, {
            'stage': 'stable', 'status': 'passed', 'run_id': 'demo-stable-050', 'sequence': 1,
            'firmware_sha256': '2' * 64, 'started_at': now - 34000, 'finished_at': now - 1200,
            'summary': {'duration_s': 64800, 'verified_pct': 99.9, 'min_heap_kb': 42, 'resets': 0, 'wifi_drops': 0, 'binary_matched': True, 'distinct_clocks': True},
        }, 'local-demo', now=now - 1200)
        if enable_tokens:
            desk = connection.execute("SELECT installation_id FROM devices WHERE id=1").fetchone()
            _record, plaintext = tokens.create_token(
                connection,
                owner='local-demo',
                label='local-demo-mcp',
                scopes=['read', 'rollouts:candidate', 'rollouts:stable'],
                candidate_devices=[desk['installation_id']],
            )
            app.config['DEMO_API_TOKEN'] = plaintext
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8081)
    parser.add_argument('--demo-token-file', help='Enable synthetic API tokens and write a disposable bearer token (mode 0600) to this path')
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error('port must be 1024–65535')
    with tempfile.TemporaryDirectory(prefix='sugarfleet-demo-') as directory:
        app = build_demo(Path(directory) / 'demo.db', args.port, enable_tokens=bool(args.demo_token_file))
        if args.demo_token_file:
            token_path = Path(args.demo_token_file)
            token_path.parent.mkdir(parents=True, exist_ok=True)
            token_path.write_text(app.config['DEMO_API_TOKEN'] + '\n', encoding='utf-8')
            token_path.chmod(0o600)
            print(f'Disposable demo API token written to {token_path} (mode 0600).', flush=True)
        print('Synthetic local demo. Releases cannot reach real devices. Database is removed on exit.', flush=True)
        app.run(host='127.0.0.1', port=args.port, debug=False)


if __name__ == '__main__':
    main()
