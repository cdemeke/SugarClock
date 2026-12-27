"""Upgrade a copy of a seeded Fleet database and compare real Flask API responses."""

import os
import random
import sqlite3
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from threading import Barrier
from uuid import UUID


def open_app(src, dbfile):
    for name in tuple(sys.modules):
        if name == "fleet" or name.startswith("fleet."):
            del sys.modules[name]
    sys.path.insert(0, str(Path(src).resolve()))
    from fleet.sugarfleet import create_app, db

    app = create_app(
        {
            "TESTING": True,
            "DATABASE": str(dbfile),
            "SECRET_KEY": "x" * 32,
            "GITHUB_ALLOWLIST": "test",
            "IP_GEOLOCATION_ENABLED": False,
        }
    )
    client = app.test_client()
    with client.session_transaction() as s:
        s.update(github_login="test", csrf_token="fixture")
    return app, client, db


def create(c, n, h):
    rng = random.Random(49)
    ids = [str(UUID(int=rng.getrandbits(128))) for j in range(n)]
    c.executemany(
        """INSERT INTO devices(installation_id,credential_hash,hardware,management_protocol,first_seen,last_seen,timezone,friendly_name,firmware_version) VALUES(?,'fixture','ulanzi-tc001-esp32-4mb',1,1,1800000000,'UTC',?,'1.4.3')""",
        ((key, "Clock " + str(i)) for i, key in enumerate(ids)),
    )
    for i in range(1, h + 1):
        c.execute(
            "INSERT INTO releases(version,channel,manifest_url,firmware_url,firmware_sha256,firmware_size,published_at,imported_at,approved_by) VALUES(?,'stable',?,?,?,1536,'2026',1,'admin')",
            (f"1.0.{i}", f"m{i}", f"f{i}", str(i)),
        )
        c.execute(
            "INSERT INTO rollouts(release_id,kind,percentage,created_at,administrator) VALUES(?,'stable',100,?,'test')",
            (i, i),
        )
        rng.shuffle(ids)
        c.executemany(
            "INSERT INTO rollout_cohort VALUES(?,?,?)",
            ((i, key, k) for k, key in enumerate(ids)),
        )
        c.execute(
            """INSERT INTO rollout_targets(id, rollout_id, installation_id, status, offered_at, updated_at)
          SELECT ? || '-' || rank,?,installation_id,CASE WHEN rank%100<4 THEN 'failed' WHEN rank%100<8 THEN 'deferred' WHEN rank%100<16 THEN 'targeted' ELSE 'boot_validated' END,
          CASE WHEN rank%100<11 THEN NULL WHEN rank%100<14 THEN 0 ELSE 100 END, 200 FROM rollout_cohort WHERE rollout_id=? ORDER BY rank""",
            (i, i, i),
        )
    c.commit()


def retry_upgrade(db, path, targets):
    """Interrupt CREATE INDEX on a second copy, then race four migration workers."""
    from flask import Flask

    fixture = Flask(__name__)
    fixture.config["DATABASE"] = path
    db.init_app(fixture)
    index = "SELECT count(*) FROM sqlite_master WHERE name='rollout_targets_outcome'"
    applied = "SELECT count(*) FROM schema_migrations WHERE version LIKE '0012_%'"
    with fixture.app_context():
        conn = db.get_db()
        assert conn.execute(index).fetchone()[0] == 0
        conn.set_progress_handler(lambda: 1, 10000)
        try:
            db.migrate()
        except sqlite3.OperationalError as err:
            assert "interrupt" in str(err), err
        else:
            raise AssertionError("Expected an interrupted migration")
        finally:
            conn.set_progress_handler(None, 0)
        assert not conn.in_transaction
        assert conn.execute(index).fetchone()[0] == 0
        assert conn.execute(applied).fetchone()[0] == 0
        assert (
            conn.execute("SELECT count(*) FROM rollout_targets").fetchone()[0]
            == targets
        )

    start = Barrier(4)

    def worker(_):
        with fixture.app_context():
            start.wait(timeout=10)
            begin = time.perf_counter()
            db.migrate()
            conn = db.get_db()
            assert conn.execute(applied).fetchone()[0] == 1
            assert conn.execute(index).fetchone()[0] == 1
            return round(1000 * (time.perf_counter() - begin), 1)

    with ThreadPoolExecutor(max_workers=4) as pool:
        print(
            "concurrent migration after interruption, ms",
            sorted(pool.map(worker, range(4))),
        )
    with fixture.app_context():
        conn = db.get_db()
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert (
            conn.execute("SELECT count(*) FROM rollout_targets").fetchone()[0]
            == targets
        )


def run(a, b, n, h):
    with tempfile.TemporaryDirectory() as d:
        orig, oc, db = open_app(a, d + "/original")
        with orig.app_context():
            conn = db.get_db()
            stat4 = conn.execute(
                "SELECT sqlite_compileoption_used('ENABLE_STAT4')"
            ).fetchone()[0]
            print("SQLite", sqlite3.sqlite_version, "STAT4", bool(stat4), flush=True)
            create(conn, n, h)
            copy = sqlite3.connect(d + "/copy")
            conn.backup(copy)
            copy.close()
            if n * h >= 30000:
                copy = sqlite3.connect(d + "/interrupt")
                conn.backup(copy)
                copy.close()
        new, nc, db2 = open_app(b, d + "/copy")
        if n * h >= 30000:
            retry_upgrade(db2, d + "/interrupt", n * h)
        with new.app_context():
            c = db2.get_db()
            assert not c.execute("pragma foreign_key_check").fetchall()
            assert c.execute("pragma integrity_check").fetchone()[0] == "ok"
        print(
            n,
            h,
            "bytes",
            *[os.path.getsize(d + "/" + k) for k in ("original", "copy")],
            flush=True,
        )
        for analyze in [False, True]:
            if analyze:
                for app, mod in [(orig, db), (new, db2)]:
                    with app.app_context():
                        c = mod.get_db()
                        c.execute("ANALYZE")
                        c.commit()
            for query in [
                "include_targets=0",
                "view_limit=10&include_targets=0",
                "view_limit=1&target_status=failed",
                "view_limit=1",
            ]:
                times = [[], []]
                expected = None
                for i in range(8):
                    for j in [i % 2, 1 - i % 2]:
                        start = time.perf_counter()
                        result = [oc, nc][j].get("/admin/api/rollouts?" + query)
                        elapsed = 1000 * (time.perf_counter() - start)
                        assert result.status_code == 200
                        if expected is None:
                            expected = result.data
                        assert result.data == expected, (
                            analyze,
                            query,
                            len(result.data),
                            len(expected),
                        )
                        if i:
                            times[j].append(elapsed)
                print(
                    "analyzed",
                    analyze,
                    query,
                    len(expected),
                    *[round(median(x), 3) for x in times],
                    flush=True,
                )


def source(ref, root):
    if Path(ref).is_dir():
        return Path(ref).resolve()
    root.mkdir()
    commit = subprocess.check_output(
        ["git", "rev-parse", "--verify", ref + "^{commit}"], text=True
    ).strip()
    archive = subprocess.check_output(["git", "archive", commit, "fleet"])
    subprocess.run(["tar", "-xf", "-", "-C", str(root)], input=archive, check=True)
    return root


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit(
            "Pass two revisions or directories, then one or more sizes such as 1000x30"
        )
    with tempfile.TemporaryDirectory() as tmp:
        a, b = [source(ref, Path(tmp) / str(i)) for i, ref in enumerate(sys.argv[1:3])]
        for arg in sys.argv[3:]:
            run(a, b, *map(int, arg.split("x")))
