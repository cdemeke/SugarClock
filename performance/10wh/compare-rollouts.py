"""Measure the Fleet history and detail GETs against a temporary local database.

Run from the repo root with Fleet's dependencies and the #314 commit available.
No HTTP requests leave the process.
"""
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile
from time import perf_counter
from uuid import UUID


def populate(db, clocks, deployments):
    ids = [str(UUID(int=i+1)) for i in range(clocks)]
    db.executemany("""
        INSERT INTO devices(installation_id,credential_hash,friendly_name,hardware,
                            management_protocol,first_seen,last_seen,last_checkin_at,
                            firmware_version,channel,timezone,capabilities_json)
        VALUES (?, 'unused', ?, 'ulanzi-tc001-esp32-4mb', 1, 1700000000, 1700000000,
                1700000000, '1.2.3', 'stable', 'America/New_York', '["fleet_rollout_v1"]')
    """, ((key, f'Desk {i}') for i, key in enumerate(ids)))
    for i in range(1, deployments + 1):
        db.execute("""
            INSERT INTO releases(version,channel,manifest_url,firmware_url,firmware_sha256,
                                 firmware_size,published_at,imported_at,approved_by)
            VALUES (?,'stable',?,?,'hash',1,'2026',1,'admin')
        """, (f'1.2.{i}', f'manifest{i}', f'bin{i}'))
        db.execute("""
            INSERT INTO rollouts(release_id,kind,percentage,created_at,administrator)
            VALUES (?,'stable',100,100,'admin')
        """, (i,))
        db.executemany("INSERT INTO rollout_cohort VALUES(?,?,?)",
                       ((i, key, j) for j, key in enumerate(ids)))
        db.executemany("""
            INSERT INTO rollout_targets(id,rollout_id,installation_id,status,reason,
                                        offered_at,authorized_at,updated_at)
            VALUES (?,?,?,?,?,101,102,103)
        """, ((str(UUID(int=100000*i+j)), i, key,
               'failed' if j == 8 else 'boot_validated', 'timeout' if j == 8 else None)
              for j, key in enumerate(ids)))
    db.commit()


def measure(directory, clocks, deployments):
    from fleet.sugarfleet import create_app, db, tokens

    app = create_app(dict(TESTING=True, SECRET_KEY='a' * 48, IP_GEOLOCATION_ENABLED=False,
                          DATABASE=str(Path(directory) / f'{clocks}.db'),
                          ADMIN_TOKENS_ENABLED=True, GITHUB_ALLOWLIST="test"))
    with app.app_context():
        connection = db.get_db()
        _, token = tokens.create_token(connection, owner="test", label="Test", scopes=["read"])
        populate(connection, clocks, deployments)
    client = app.test_client()

    def fetch(suffix):
        times = []
        for _ in range(6):
            start = perf_counter()
            response = client.get('/admin/api/rollouts' + suffix,
                                  headers={'Authorization': 'Bearer ' + token})
            assert response.status_code == 200, response.status_code
            size = len(response.data)
            times.append(1000 * (perf_counter() - start))
        print(clocks, deployments, suffix or 'full', f'{median(times[1:]):.3f} ms', size, 'bytes')
        return response.json

    full = fetch('')['rollouts']
    assert len(full) == deployments and all(len(row['targets']) == clocks for row in full)
    cards = fetch('?include_targets=0')['rollouts']
    assert cards == [{k: v for k, v in row.items() if k != 'targets'} for row in full]
    assert fetch('/' + str(deployments))['rollout'] == full[0]


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as directory:
        archive = subprocess.check_output(['git', 'archive', '709223bc', 'fleet'])
        subprocess.run(['tar', '-xf', '-'], input=archive, cwd=directory, check=True)
        sys.path.insert(0, directory)
        for clocks, deployments in [(20, 5), (500, 20), (2000, 30)]:
            measure(directory, clocks, deployments)
