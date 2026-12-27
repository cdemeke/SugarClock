"""Time a due hourly check-in with one older rollout still assigned to the last clock."""
import json
from pathlib import Path
import sqlite3
from statistics import median
import sys
import tempfile
import time
from uuid import UUID

sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
from fleet.sugarfleet import create_app, db, telemetry
from fleet.sugarfleet.security import hash_device_credential

DAY = 86400
PEPPER = "x" * 32
CREDENTIAL = "A" * 43


def seed(conn, size, previews, now):
    conn.executemany(
        """INSERT INTO devices(installation_id,credential_hash,hardware,management_protocol,
            first_seen,last_seen,firmware_version,timezone,last_checkin_at,features_json,capabilities_json)
            VALUES(?,?,'ulanzi-tc001-esp32-4mb',1,?,?,'1.0.0','UTC',?,?,'["fleet_rollout_v1"]')""",
        ((str(UUID(int=i)), hash_device_credential(CREDENTIAL, PEPPER), now - 2 * DAY,
          now - i, now - i, json.dumps(dict(schema_version=1, data_source='demo',
                                            **{key: bool(i % 2) for key in telemetry.BOOLEAN_FEATURES})))
         for i in range(1, size + 1)))
    conn.execute("""INSERT INTO releases(version,channel,manifest_url,firmware_url,firmware_sha256,
                     firmware_size,published_at,imported_at,approved_by)
                     VALUES('1.1.0','preview','test','test','x',100,'2026-01-01',?,'test')""", (now,))
    conn.executemany(
        """INSERT INTO rollouts(id,release_id,kind,percentage,created_at,administrator)
            VALUES(?,1,'candidate',100,?,'test')""",
        ((i + 1, now - (181 if i == 0 else (previews - i) * 170 // previews) * DAY)
         for i in range(previews + 1)))
    conn.execute("""INSERT INTO rollout_targets(id,rollout_id,installation_id,updated_at)
                    SELECT printf('00000000-0000-0000-%04d-%012d',r.id,d.id),r.id,d.installation_id,r.created_at
                    FROM rollouts r CROSS JOIN devices d
                    WHERE (r.id=1 AND d.id=?) OR (r.id>1 AND d.id<?)""", (size, size))
    conn.execute("""INSERT INTO rollout_cohort(rollout_id,installation_id,rank)
                    SELECT rollout_id,installation_id,row_number() OVER
                    (PARTITION BY rollout_id ORDER BY installation_id) FROM rollout_targets""")
    conn.commit()


def measure(directory, size=501, previews=180):
    now = int(time.time())
    path = str(Path(directory) / "fleet.sqlite")
    app = create_app(dict(TESTING=True, DATABASE=path, SECRET_KEY=PEPPER,
                          DEVICE_CREDENTIAL_PEPPER=PEPPER, IP_GEOLOCATION_ENABLED=False))
    with app.app_context():
        seed(db.get_db(), size, previews, now)
    client = app.test_client()
    with sqlite3.connect(path) as control:
        for label in ["pinned", "no expired candidates"]:
            if label != "pinned":
                control.execute("UPDATE rollouts SET created_at=? WHERE id=1", (now,))
            times = []
            for _ in range(10):
                control.execute("DELETE FROM daily_metrics")
                control.commit()
                start = time.perf_counter()
                response = client.post("/device/v1/check-in",
                    headers={"Authorization": "Bearer " + CREDENTIAL},
                    json=dict(installation_id=str(UUID(int=1)), firmware_version="1.0.0",
                              channel="stable", uptime_seconds=1000))
                times.append(1000 * (time.perf_counter() - start))
                assert response.status_code == 200 and response.json["commands"] == []
                assert control.execute("SELECT count(*) FROM rollouts").fetchone()[0] == previews + 1
                assert control.execute("SELECT count(*) FROM daily_metrics").fetchone()[0] == 1
            assert control.execute("SELECT count(*) FROM rollout_targets").fetchone()[0] == (size - 1) * previews + 1
            assert not control.execute("PRAGMA foreign_key_check").fetchall()
            print(label, "median ms", round(median(times[1:]), 3))


with tempfile.TemporaryDirectory() as tmp:
    measure(tmp)
