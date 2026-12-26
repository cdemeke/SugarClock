"""Run from the checkout with PYTHONPATH=. python scripts/benchmark_candidate_rollouts.py

Uses a temporary SQLite database and Flask's in-process test client. After one
warm-up, report the median of nine POSTs. Measure the BEGIN IMMEDIATE to COMMIT
trace interval and tracemalloc peak in two separate direct create() calls.
The interval excludes commit I/O and is a proxy for writer lock duration.
"""

import json
import sqlite3
import statistics
import sys
import tempfile
import time
import tracemalloc
import uuid

from fleet.sugarfleet import create_app, db, rollouts, telemetry


def identity(i):
    return str(uuid.UUID(int=i + 1))


def setup(path, count):
    app = create_app(
        dict(
            SECRET_KEY="x" * 32,
            DATABASE=path,
            TESTING=True,
            GITHUB_ALLOWLIST="test",
            IP_GEOLOCATION_ENABLED=False,
        )
    )
    now = int(time.time())
    capabilities = json.dumps([rollouts.CAPABILITY])
    features = [
        json.dumps({
            "schema_version": 1,
            "data_source": "demo",
            **dict.fromkeys(telemetry.BOOLEAN_FEATURES, enabled),
        })
        for enabled in (False, True)
    ]
    with app.app_context():
        connection = db.get_db()
        connection.executemany(
            """INSERT INTO devices(installation_id,credential_hash,hardware,management_protocol,
               first_seen,last_seen,firmware_version,timezone,last_checkin_at,capabilities_json,
               features_json,features_reported_at)
               VALUES(?,'x',?,1,?,?,'1.8.0','Etc/UTC',?,?,?,?)""",
            (
                (identity(i), rollouts.HARDWARE, now - 1000, now, now,
                 capabilities, features[i % 2], now)
                for i in range(count)
            ),
        )
        connection.execute(
            """INSERT INTO releases(version,channel,manifest_url,firmware_url,firmware_sha256,
               firmware_size,published_at,imported_at,approved_by)
               VALUES('1.9.0','preview','test','test','x',100,'2026-01-01',?,'test')""",
            (now,),
        )
        connection.commit()
    return app


def run(count, selected):
    with tempfile.TemporaryDirectory() as directory:
        app = setup(directory + "/fleet.db", count)
        data = dict(
            kind="candidate",
            release_id=1,
            installation_ids=[identity(count - 1 - i) for i in range(selected)],
        )
        client = app.test_client()
        with client.session_transaction() as session:
            session.update(github_login="test", csrf_token="csrf")

        def post():
            response = client.post(
                "/admin/api/rollouts", json=data, headers={"X-CSRF-Token": "csrf"}
            )
            assert response.status_code == 201, response.data[:200]
            return response

        warmup = post()
        assert warmup.json["rollout"]["target_count"] == selected
        times = []
        for _ in range(9):
            start = time.perf_counter_ns()
            post()
            times.append((time.perf_counter_ns() - start) / 1e6)

        with app.app_context():
            connection = db.get_db()
            traces = {}

            def trace(query):
                if query in ("BEGIN IMMEDIATE", "COMMIT"):
                    traces[query] = time.perf_counter_ns()

            connection.set_trace_callback(trace)
            rollouts.create(connection, data, "test")
            connection.set_trace_callback(None)
            lock_ms = (traces["COMMIT"] - traces["BEGIN IMMEDIATE"]) / 1e6
            tracemalloc.start()
            rollouts.create(connection, data, "test")
            peak = tracemalloc.get_traced_memory()[1]
            tracemalloc.stop()
        print(
            f"{count:7} {selected:7} {statistics.median(times):10.3f} "
            f"{lock_ms:10.3f} {peak / 2**20:10.3f}",
            flush=True,
        )


if __name__ == "__main__":
    print("Python", sys.version.split()[0], "SQLite", sqlite3.sqlite_version)
    print(" clocks targets    POST ms    lock ms   peak MiB")
    for case in ((10, 1), (1000, 1), (10000, 1), (10000, 5), (10000, 100)):
        run(*case)
