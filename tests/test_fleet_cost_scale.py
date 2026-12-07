"""Unit and integration tests for Fleet heartbeat coalescing, pagination/filtering, and overview caching."""

import json
import os
import tempfile
import threading
import time
import unittest
import uuid
from unittest import mock

from werkzeug.serving import make_server

from fleet.client import FleetClient
from fleet.mcp_server import FleetMCPServer
from fleet.sugarfleet import create_app, rollouts, telemetry, tokens
from fleet.sugarfleet.db import (
    close_thread_connections,
    flush_heartbeats,
    flush_heartbeats_for_db,
    get_db,
)
from fleet.sugarfleet.security import hash_device_credential
from fleet.sugarfleet.util import now_epoch

CREDENTIAL = "CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC"
SECRET = "s" * 32


class FleetCostScaleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp.name, "fleet.db")
        self.apps = []
        self.app = self._make_app(self.db_path)
        self.client = self.app.test_client()
        self._login_admin(self.client)
        self.admin_headers = {"X-CSRF-Token": "csrf-scale"}
        self.device_headers = {"Authorization": "Bearer " + CREDENTIAL}

    def _make_app(self, db_path, **extra):
        cfg = {
            "TESTING": True,
            "DATABASE": db_path,
            "SECRET_KEY": SECRET,
            "DEVICE_CREDENTIAL_PEPPER": SECRET,
            "GITHUB_ALLOWLIST": ["admin"],
            "SESSION_COOKIE_SECURE": False,
        }
        cfg.update(extra)
        app = create_app(cfg)
        self.apps.append(app)
        return app

    def _login_admin(self, client):
        with client.session_transaction() as session:
            session["github_login"] = "admin"
            session["csrf_token"] = "csrf-scale"

    def tearDown(self):
        for app in self.apps:
            buf = app.extensions.get("heartbeat_buffer")
            if buf is not None:
                buf.stop(timeout=2.0)
            worker = app.extensions.get("maintenance_worker")
            if worker is not None:
                worker.stop(timeout=2.0)
        telemetry.invalidate_overview_cache()
        close_thread_connections()
        self.temp.cleanup()

    def _insert_device(
        self,
        app=None,
        *,
        capable=True,
        firmware="1.0.0",
        channel="stable",
        friendly_name="",
        location_label="",
        detected_city="",
        detected_region="",
        detected_country_code="",
        last_seen=None,
        last_checkin_at=None,
        first_seen=None,
        retired_at=None,
        blocked_at=None,
        uptime_seconds=100,
        features=None,
    ):
        target_app = app or self.app
        installation_id = str(uuid.uuid4())
        now = now_epoch()
        ls = now if last_seen is None else last_seen
        lca = ls if last_checkin_at is None else last_checkin_at
        fs = ls if first_seen is None else first_seen
        with target_app.app_context():
            conn = get_db()
            cursor = conn.execute(
                "INSERT INTO devices(installation_id,credential_hash,hardware,management_protocol,"
                "first_seen,last_seen,last_checkin_at,firmware_version,channel,timezone,verification_state,"
                "friendly_name,location_label,detected_city,detected_region,detected_country_code,"
                "retired_at,blocked_at,uptime_seconds,capabilities_json,features_json,features_reported_at) "
                "VALUES(?,?,?,1,?,?,?,?,?,'UTC','verified',?,?,?,?,?,?,?,?,?,?,?)",
                (
                    installation_id,
                    hash_device_credential(CREDENTIAL, SECRET),
                    "ulanzi-tc001-esp32-4mb",
                    fs,
                    ls,
                    lca,
                    firmware,
                    channel,
                    friendly_name,
                    location_label,
                    detected_city,
                    detected_region,
                    detected_country_code,
                    retired_at,
                    blocked_at,
                    uptime_seconds,
                    json.dumps(["fleet_rollout_v1"] if capable else []),
                    json.dumps(features, separators=(",", ":"), sort_keys=True)
                    if features is not None
                    else None,
                    lca if features is not None else None,
                ),
            )
            conn.commit()
            return cursor.lastrowid, installation_id

    def _insert_release(self, app=None, *, version="1.1.0", channel="stable"):
        target_app = app or self.app
        with target_app.app_context():
            conn = get_db()
            cursor = conn.execute(
                "INSERT INTO releases(version,channel,manifest_url,firmware_url,firmware_sha256,"
                "firmware_size,published_at,imported_at,approved_by,metadata_complete) "
                "VALUES(?,?,?,?,?,1,'2026-09-12T00:00:00Z',1,'admin',1)",
                (
                    version,
                    channel,
                    f"https://example.com/releases/{version}/{channel}.json",
                    f"https://example.com/{version}.bin",
                    "a" * 64,
                ),
            )
            conn.commit()
            return cursor.lastrowid

    def test_default_config_values_for_testing_vs_production(self):
        self.assertEqual(self.app.config["HEARTBEAT_COALESCE_SECONDS"], 0.0)
        self.assertEqual(self.app.config["OVERVIEW_CACHE_SECONDS"], 0.0)
        self.assertFalse(self.app.extensions["heartbeat_buffer"].enabled)

        prod_db = os.path.join(self.temp.name, "prod.db")
        prod_app = self._make_app(
            prod_db,
            TESTING=False,
            MAINTENANCE_WORKER_ENABLED=False,
        )
        self.assertEqual(prod_app.config["HEARTBEAT_COALESCE_SECONDS"], 5.0)
        self.assertEqual(prod_app.config["HEARTBEAT_COALESCE_MAX_BATCH"], 500)
        self.assertEqual(prod_app.config["OVERVIEW_CACHE_SECONDS"], 30.0)
        self.assertTrue(prod_app.extensions["heartbeat_buffer"].enabled)
        self.assertTrue(prod_app.extensions["heartbeat_buffer"].running)

    def test_heartbeat_coalescing_buffers_and_flushes_in_single_batched_transaction(self):
        db_path = os.path.join(self.temp.name, "coalesce.db")
        app = self._make_app(
            db_path,
            HEARTBEAT_COALESCE_SECONDS=60.0,
            HEARTBEAT_COALESCE_MAX_BATCH=500,
        )
        client = app.test_client()
        d1, id1 = self._insert_device(app, uptime_seconds=100)
        d2, id2 = self._insert_device(app, uptime_seconds=200)

        # Trace SQL during steady-state check-ins: expect ZERO UPDATEs and ZERO COMMITs.
        statements = []
        with app.app_context():
            conn = get_db()
            conn.set_trace_callback(statements.append)
        try:
            for inst_id, up in ((id1, 160), (id1, 220), (id2, 260)):
                resp = client.post(
                    "/device/v1/check-in",
                    json={
                        "installation_id": inst_id,
                        "firmware_version": "1.0.0",
                        "channel": "stable",
                        "uptime_seconds": up,
                        "capabilities": ["fleet_rollout_v1"],
                        "health_codes": [],
                    },
                    headers=self.device_headers,
                )
                self.assertEqual(resp.status_code, 200)
        finally:
            with app.app_context():
                get_db().set_trace_callback(None)

        joined = "\n".join(statements)
        self.assertNotIn("UPDATE devices", joined)
        self.assertNotIn("COMMIT", joined)

        buf = app.extensions["heartbeat_buffer"]
        self.assertEqual(buf.pending_count, 2)
        self.assertEqual(buf.coalesced_count, 1)
        self.assertEqual(buf.flushes, 0)

        # DB still has pre-heartbeat uptime until flushed.
        with app.app_context():
            rows = {
                r["id"]: r["uptime_seconds"]
                for r in get_db().execute("SELECT id, uptime_seconds FROM devices")
            }
            self.assertEqual(rows, {d1: 100, d2: 200})

        # Now flush explicitly and verify ONE single batched transaction writes both devices.
        flush_sql = []
        with app.app_context():
            conn = get_db()
            conn.set_trace_callback(flush_sql.append)
            try:
                flushed = flush_heartbeats(conn)
            finally:
                conn.set_trace_callback(None)
        self.assertEqual(flushed, 2)
        self.assertEqual(buf.pending_count, 0)
        self.assertEqual(buf.flushes, 1)
        self.assertEqual(buf.flushed_rows, 2)
        self.assertEqual(sum(1 for s in flush_sql if s == "BEGIN IMMEDIATE"), 1)
        self.assertEqual(sum(1 for s in flush_sql if s == "COMMIT"), 1)

        with app.app_context():
            rows = {
                r["id"]: r["uptime_seconds"]
                for r in get_db().execute("SELECT id, uptime_seconds FROM devices")
            }
            self.assertEqual(rows, {d1: 220, d2: 260})

    def test_heartbeat_max_batch_timer_and_stop_flush(self):
        # 1. Max-batch threshold triggers immediate batched flush.
        batch_db = os.path.join(self.temp.name, "batch.db")
        app = self._make_app(
            batch_db,
            HEARTBEAT_COALESCE_SECONDS=60.0,
            HEARTBEAT_COALESCE_MAX_BATCH=3,
        )
        client = app.test_client()
        devices = [self._insert_device(app, uptime_seconds=10) for _ in range(3)]
        buf = app.extensions["heartbeat_buffer"]

        for idx, (_did, inst_id) in enumerate(devices[:2], start=1):
            resp = client.post(
                "/device/v1/check-in",
                json={
                    "installation_id": inst_id,
                    "firmware_version": "1.0.0",
                    "channel": "stable",
                    "uptime_seconds": 100 + idx,
                    "capabilities": ["fleet_rollout_v1"],
                },
                headers=self.device_headers,
            )
            self.assertEqual(resp.status_code, 200)
        self.assertEqual(buf.pending_count, 2)
        self.assertEqual(buf.flushes, 0)

        # 3rd unique device reaches max_batch=3 and flushes all 3 in one transaction.
        resp = client.post(
            "/device/v1/check-in",
            json={
                "installation_id": devices[2][1],
                "firmware_version": "1.0.0",
                "channel": "stable",
                "uptime_seconds": 103,
                "capabilities": ["fleet_rollout_v1"],
            },
            headers=self.device_headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(buf.pending_count, 0)
        self.assertEqual(buf.flushes, 1)
        self.assertEqual(buf.flushed_rows, 3)

        # 2. Background timer flushes automatically.
        timer_db = os.path.join(self.temp.name, "timer.db")
        timer_app = self._make_app(
            timer_db,
            HEARTBEAT_COALESCE_SECONDS=0.08,
            HEARTBEAT_COALESCE_MAX_BATCH=500,
        )
        timer_client = timer_app.test_client()
        tdid, tinst = self._insert_device(timer_app, uptime_seconds=10)
        timer_client.post(
            "/device/v1/check-in",
            json={
                "installation_id": tinst,
                "firmware_version": "1.0.0",
                "channel": "stable",
                "uptime_seconds": 777,
                "capabilities": ["fleet_rollout_v1"],
            },
            headers=self.device_headers,
        )
        tbuf = timer_app.extensions["heartbeat_buffer"]
        deadline = time.monotonic() + 2.0
        while tbuf.flushes < 1 and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertGreaterEqual(tbuf.flushes, 1)
        self.assertIsNone(tbuf.last_error)
        with timer_app.app_context():
            val = get_db().execute(
                "SELECT uptime_seconds FROM devices WHERE id=?", (tdid,)
            ).fetchone()[0]
            self.assertEqual(val, 777)

        # 3. Stop() flushes cleanly before shutdown.
        stop_db = os.path.join(self.temp.name, "stop.db")
        stop_app = self._make_app(stop_db, HEARTBEAT_COALESCE_SECONDS=60.0)
        stop_client = stop_app.test_client()
        sdid, sinst = self._insert_device(stop_app, uptime_seconds=10)
        stop_client.post(
            "/device/v1/check-in",
            json={
                "installation_id": sinst,
                "firmware_version": "1.0.0",
                "channel": "stable",
                "uptime_seconds": 888,
                "capabilities": ["fleet_rollout_v1"],
            },
            headers=self.device_headers,
        )
        self.assertEqual(stop_app.extensions["heartbeat_buffer"].pending_count, 1)
        flushed = stop_app.extensions["heartbeat_buffer"].stop(timeout=2.0)
        self.assertEqual(flushed, 1)
        with stop_app.app_context():
            val = get_db().execute(
                "SELECT uptime_seconds FROM devices WHERE id=?", (sdid,)
            ).fetchone()[0]
            self.assertEqual(val, 888)

    def test_read_your_writes_on_admin_reads_state_change_rollout_and_maintenance(self):
        db_path = os.path.join(self.temp.name, "ryw.db")
        app = self._make_app(
            db_path,
            HEARTBEAT_COALESCE_SECONDS=60.0,
            OVERVIEW_CACHE_SECONDS=0.0,
        )
        client = app.test_client()
        self._login_admin(client)
        now = now_epoch()

        # Device 1: check admin detail & list reads flush buffered uptime immediately.
        d1, id1 = self._insert_device(app, uptime_seconds=50)
        resp = client.post(
            "/device/v1/check-in",
            json={
                "installation_id": id1,
                "firmware_version": "1.0.0",
                "channel": "stable",
                "uptime_seconds": 999,
                "capabilities": ["fleet_rollout_v1"],
            },
            headers=self.device_headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(app.extensions["heartbeat_buffer"].pending_count, 1)
        detail = client.get(f"/admin/api/devices/{d1}").json["device"]
        self.assertEqual(detail["uptime_seconds"], 999)
        self.assertEqual(app.extensions["heartbeat_buffer"].pending_count, 0)

        # Device 2: non-fast-path state change (firmware bump + reboot back to original uptime=50)
        # must NOT leave stale buffered uptime=555 in DB.
        d2, id2 = self._insert_device(app, uptime_seconds=50)
        client.post(
            "/device/v1/check-in",
            json={
                "installation_id": id2,
                "firmware_version": "1.0.0",
                "channel": "stable",
                "uptime_seconds": 555,
                "capabilities": ["fleet_rollout_v1"],
            },
            headers=self.device_headers,
        )
        self.assertEqual(app.extensions["heartbeat_buffer"].pending_count, 1)
        client.post(
            "/device/v1/check-in",
            json={
                "installation_id": id2,
                "firmware_version": "1.0.1",
                "channel": "stable",
                "uptime_seconds": 50,
                "capabilities": ["fleet_rollout_v1"],
            },
            headers=self.device_headers,
        )
        self.assertEqual(app.extensions["heartbeat_buffer"].pending_count, 0)
        with app.app_context():
            row = get_db().execute(
                "SELECT firmware_version, uptime_seconds FROM devices WHERE id=?", (d2,)
            ).fetchone()
            self.assertEqual(row["firmware_version"], "1.0.1")
            self.assertEqual(row["uptime_seconds"], 50)

        # Device 3: dormant (45d ago) sends buffered check-in -> immediately creating stable rollout
        # MUST flush heartbeats first so device 3 is included in the 30d active cohort!
        d3, id3 = self._insert_device(
            app,
            last_seen=now - 45 * 86400,
            last_checkin_at=now - 45 * 86400,
            uptime_seconds=10,
        )
        client.post(
            "/device/v1/check-in",
            json={
                "installation_id": id3,
                "firmware_version": "1.0.0",
                "channel": "stable",
                "uptime_seconds": 42,
                "capabilities": ["fleet_rollout_v1"],
            },
            headers=self.device_headers,
        )
        self.assertEqual(app.extensions["heartbeat_buffer"].pending_count, 1)
        rel_id = self._insert_release(app, version="1.2.0", channel="stable")
        created = client.post(
            "/admin/api/rollouts",
            json={"release_id": rel_id, "kind": "stable", "percentage": 100},
            headers=self.admin_headers,
        )
        self.assertEqual(created.status_code, 201)
        target_ids = {t["installation_id"] for t in created.json["rollout"]["targets"]}
        self.assertIn(id3, target_ids)

        # Device 4: 95d old with features sends buffered check-in -> telemetry.maintenance()
        # MUST flush first so its features_json is NOT wiped by 90d retention pruning!
        feat = {"schema_version": 1, "data_source": "dexcom", "weather_enabled": True}
        d4, id4 = self._insert_device(
            app,
            last_seen=now - 95 * 86400,
            last_checkin_at=now - 95 * 86400,
            uptime_seconds=10,
            features=feat,
            firmware="1.2.0",
        )
        client.post(
            "/device/v1/check-in",
            json={
                "installation_id": id4,
                "firmware_version": "1.2.0",
                "channel": "stable",
                "uptime_seconds": 75,
                "capabilities": ["fleet_rollout_v1"],
                "features": feat,
            },
            headers=self.device_headers,
        )
        self.assertEqual(app.extensions["heartbeat_buffer"].pending_count, 1)
        with app.app_context():
            conn = get_db()
            telemetry.maintenance(conn, now)
            conn.commit()
            row4 = conn.execute(
                "SELECT features_json, uptime_seconds FROM devices WHERE id=?", (d4,)
            ).fetchone()
            self.assertIsNotNone(row4["features_json"])
            self.assertEqual(row4["uptime_seconds"], 75)

        # Device 5: buffered check-in -> /admin/api/devices & /admin/api/overview flush immediately.
        d5, id5 = self._insert_device(
            app,
            last_seen=now - 45 * 86400,
            last_checkin_at=now - 45 * 86400,
            firmware="1.2.0",
            uptime_seconds=5,
        )
        client.post(
            "/device/v1/check-in",
            json={
                "installation_id": id5,
                "firmware_version": "1.2.0",
                "channel": "stable",
                "uptime_seconds": 333,
                "capabilities": ["fleet_rollout_v1"],
            },
            headers=self.device_headers,
        )
        self.assertEqual(app.extensions["heartbeat_buffer"].pending_count, 1)
        listed = client.get(f"/admin/api/devices?installation_id={id5}").json["devices"]
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["connectivity"], "online")
        self.assertEqual(app.extensions["heartbeat_buffer"].pending_count, 0)

        # Also verify command_result flushes buffered heartbeat for that device.
        with app.app_context():
            conn = get_db()
            audit_id = conn.execute(
                "INSERT INTO audit_events(administrator,action,target_device_id,summary_json,created_at,result) "
                "VALUES('admin','queue_command',?,'{}',?,'queued')",
                (d1, now),
            ).lastrowid
            cmd_id = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO commands(id,device_id,type,payload_json,created_at,expires_at,administrator,audit_event_id) "
                "VALUES(?,?,'ota_check','{}',?,?,'admin',?)",
                (cmd_id, d1, now, now + 3600, audit_id),
            )
            conn.commit()
        # Buffer a heartbeat on d5 (no active commands), and also verify /admin/devices HTML flushes.
        client.post(
            "/device/v1/check-in",
            json={
                "installation_id": id5,
                "firmware_version": "1.2.0",
                "channel": "stable",
                "uptime_seconds": 555,
                "capabilities": ["fleet_rollout_v1"],
            },
            headers=self.device_headers,
        )
        self.assertEqual(app.extensions["heartbeat_buffer"].pending_count, 1)
        page = client.get("/admin/devices")
        self.assertEqual(page.status_code, 200)
        self.assertEqual(app.extensions["heartbeat_buffer"].pending_count, 0)
        with app.app_context():
            self.assertEqual(
                get_db()
                .execute("SELECT uptime_seconds FROM devices WHERE id=?", (d5,))
                .fetchone()[0],
                555,
            )

        # Also check flush_heartbeats_for_db helper directly.
        client.post(
            "/device/v1/check-in",
            json={
                "installation_id": id5,
                "firmware_version": "1.2.0",
                "channel": "stable",
                "uptime_seconds": 444,
                "capabilities": ["fleet_rollout_v1"],
            },
            headers=self.device_headers,
        )
        self.assertEqual(flush_heartbeats_for_db(db_path), 1)
        with app.app_context():
            self.assertEqual(
                get_db()
                .execute("SELECT uptime_seconds FROM devices WHERE id=?", (d5,))
                .fetchone()[0],
                444,
            )

        # Verify command_result flushes a pending buffered heartbeat for d1.
        with app.app_context():
            buf = app.extensions["heartbeat_buffer"]
            buf.enqueue(d1, now + 5, now + 5, 1234)
        self.assertEqual(app.extensions["heartbeat_buffer"].pending_count, 1)
        cmd_res = client.post(
            f"/device/v1/commands/{cmd_id}/result",
            json={"installation_id": id1, "status": "succeeded"},
            headers=self.device_headers,
        )
        self.assertEqual(cmd_res.status_code, 200)
        self.assertEqual(app.extensions["heartbeat_buffer"].pending_count, 0)
        with app.app_context():
            self.assertEqual(
                get_db()
                .execute("SELECT uptime_seconds FROM devices WHERE id=?", (d1,))
                .fetchone()[0],
                1234,
            )

    def test_rollouts_include_targets_zero_and_limit_and_mcp_wire_params(self):
        # Create 4 devices and 2 rollouts with mixed outcomes.
        devs = [self._insert_device(firmware="1.0.0") for _ in range(4)]
        r1 = self._insert_release(version="1.1.0", channel="stable")
        r2 = self._insert_release(version="1.2.0", channel="stable")

        c1 = self.client.post(
            "/admin/api/rollouts",
            json={"release_id": r1, "kind": "stable", "percentage": 100},
            headers=self.admin_headers,
        ).json["rollout"]
        c2 = self.client.post(
            "/admin/api/rollouts",
            json={"release_id": r2, "kind": "stable", "percentage": 100},
            headers=self.admin_headers,
        ).json["rollout"]

        # Set diverse statuses on c2 targets:
        # 1 waiting_for_contact (targeted + offered_at=NULL), 1 targeted with offered_at set,
        # 1 deferred, 1 boot_validated.
        with self.app.app_context():
            conn = get_db()
            t_rows = conn.execute(
                "SELECT id FROM rollout_targets WHERE rollout_id=? ORDER BY installation_id",
                (c2["id"],),
            ).fetchall()
            conn.execute(
                "UPDATE rollout_targets SET offered_at=NULL, status='targeted' WHERE id=?",
                (t_rows[0]["id"],),
            )
            conn.execute(
                "UPDATE rollout_targets SET offered_at=1000, status='targeted' WHERE id=?",
                (t_rows[1]["id"],),
            )
            conn.execute(
                "UPDATE rollout_targets SET offered_at=1000, status='deferred', reason='auto_update_disabled' WHERE id=?",
                (t_rows[2]["id"],),
            )
            conn.execute(
                "UPDATE rollout_targets SET offered_at=1000, authorized_at=1001, status='boot_validated' WHERE id=?",
                (t_rows[3]["id"],),
            )
            conn.commit()

        full = self.client.get("/admin/api/rollouts").json["rollouts"]
        slim = self.client.get("/admin/api/rollouts?include_targets=0").json["rollouts"]
        self.assertEqual(len(full), 2)
        self.assertEqual(len(slim), 2)
        for full_item, slim_item in zip(full, slim):
            self.assertIn("targets", full_item)
            self.assertNotIn("targets", slim_item)
            expected_without_targets = {
                k: v for k, v in full_item.items() if k != "targets"
            }
            self.assertEqual(slim_item, expected_without_targets)

        self.assertEqual(slim[0]["target_count"], 4)
        self.assertEqual(slim[0]["outcomes"]["targeted"], 2)
        self.assertEqual(slim[0]["outcomes"]["waiting_for_contact"], 1)
        self.assertEqual(slim[0]["outcomes"]["deferred"], 1)
        self.assertEqual(slim[0]["outcomes"]["boot_validated"], 1)

        # ?limit=1 returns only newest rollout.
        limited = self.client.get("/admin/api/rollouts?include_targets=0&limit=1").json[
            "rollouts"
        ]
        self.assertEqual(len(limited), 1)
        self.assertEqual(limited[0]["id"], c2["id"])

        # Single rollout endpoint also supports ?include_targets=0.
        single_slim = self.client.get(
            f"/admin/api/rollouts/{c2['id']}?include_targets=0"
        ).json["rollout"]
        self.assertNotIn("targets", single_slim)
        self.assertEqual(single_slim["outcomes"], full[0]["outcomes"])

        # releases.html uses ?include_targets=0 and lazy detail fetch.
        page = self.client.get("/admin/releases")
        self.assertEqual(page.status_code, 200)
        self.assertIn("/admin/api/rollouts?include_targets=0", page.text)
        self.assertIn("/admin/api/rollouts/${rollout.id}", page.text)

        # Verify MCP fleet_list_rollouts sends include_targets=0 over the wire when include_targets=False.
        recorded_requests = []
        mcp_app = self._make_app(self.db_path, ADMIN_TOKENS_ENABLED=True)
        with mcp_app.app_context():
            _, secret_token = tokens.create_token(
                get_db(), owner="admin", label="scale-test", scopes=["read"]
            )

        @mcp_app.before_request
        def _record():
            from flask import request as flask_request

            if flask_request.path.startswith("/admin/api/"):
                recorded_requests.append(
                    (flask_request.path, dict(flask_request.args))
                )

        server = make_server("127.0.0.1", 0, mcp_app, threaded=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base_url = f"http://127.0.0.1:{server.server_port}"
            mcp = FleetMCPServer(lambda: FleetClient(base_url, secret_token), read_only=True)

            # Default include_targets=False -> MUST send include_targets=0.
            resp = mcp.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "fleet_list_rollouts", "arguments": {}},
                }
            )
            self.assertFalse(resp["result"]["isError"])
            payload = json.loads(resp["result"]["content"][0]["text"])
            self.assertEqual(len(payload["rollouts"]), 2)
            self.assertNotIn("targets", payload["rollouts"][0])
            self.assertEqual(
                recorded_requests[-1],
                ("/admin/api/rollouts", {"include_targets": "0"}),
            )

            # Explicit include_targets=True -> fetches targets.
            resp2 = mcp.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "fleet_list_rollouts",
                        "arguments": {"include_targets": True},
                    },
                }
            )
            self.assertFalse(resp2["result"]["isError"])
            payload2 = json.loads(resp2["result"]["content"][0]["text"])
            self.assertEqual(len(payload2["rollouts"][0]["targets"]), 4)
            self.assertEqual(recorded_requests[-1], ("/admin/api/rollouts", {}))

            # Verify MCP fleet_get_device(installation_id=...) uses ?installation_id=<uuid>
            # instead of full-fleet download!
            target_id = devs[0][1]
            recorded_requests.clear()
            resp3 = mcp.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "fleet_get_device",
                        "arguments": {"installation_id": target_id},
                    },
                }
            )
            self.assertFalse(resp3["result"]["isError"])
            payload3 = json.loads(resp3["result"]["content"][0]["text"])
            self.assertEqual(payload3["device"]["installation_id"], target_id)
            self.assertEqual(
                recorded_requests[0],
                ("/admin/api/devices", {"installation_id": target_id}),
            )
            self.assertEqual(
                recorded_requests[1],
                (f"/admin/api/devices/{devs[0][0]}", {}),
            )

            # Verify MCP fleet_list_devices passes q and limit over the wire.
            recorded_requests.clear()
            resp4 = mcp.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "fleet_list_devices",
                        "arguments": {"query": target_id[:8], "limit": 5},
                    },
                }
            )
            self.assertFalse(resp4["result"]["isError"])
            payload4 = json.loads(resp4["result"]["content"][0]["text"])
            self.assertEqual(payload4["total_matching"], 1)
            self.assertEqual(
                recorded_requests[-1],
                ("/admin/api/devices", {"q": target_id[:8], "limit": "5"}),
            )
        finally:
            server.shutdown()
            server.server_close()

    def test_devices_endpoint_filtering_pagination_and_indexed_lookup(self):
        now = now_epoch()
        d1, id1 = self._insert_device(
            friendly_name="Kitchen Clock",
            firmware="1.0.0",
            channel="stable",
            location_label="Home Kitchen",
            detected_city="Boston",
            detected_country_code="US",
            last_seen=now - 10,
        )
        d2, id2 = self._insert_device(
            friendly_name="Office Desk",
            firmware="1.1.0",
            channel="preview",
            detected_city="London",
            detected_country_code="GB",
            last_seen=now - 900,  # delayed
        )
        d3, id3 = self._insert_device(
            friendly_name="Lab Bench",
            firmware="1.2.0",
            channel="stable",
            detected_city="Portland",
            detected_region="Oregon",
            detected_country_code="US",
            last_seen=now - 5000,  # offline
        )
        d4, id4 = self._insert_device(
            friendly_name="Garage",
            firmware="0.9.0",
            channel="stable",
            last_seen=now - 40 * 86400,  # dormant
        )
        d5, id5 = self._insert_device(
            friendly_name="Retired Unit",
            firmware="1.0.0",
            channel="stable",
            last_seen=now - 5,
            retired_at=now - 5,
        )
        d6, id6 = self._insert_device(
            friendly_name="Blocked Unit",
            firmware="1.0.0",
            channel="stable",
            last_seen=now - 5,
            blocked_at=now - 5,
        )

        # Indexed lookup by installation_id (exact and uppercase).
        by_id = self.client.get(f"/admin/api/devices?installation_id={id2}").json
        self.assertEqual(by_id["total"], 1)
        self.assertEqual([d["id"] for d in by_id["devices"]], [d2])
        by_upper = self.client.get(
            f"/admin/api/devices?installation_id={id2.upper()}"
        ).json
        self.assertEqual([d["id"] for d in by_upper["devices"]], [d2])

        with self.app.app_context():
            plan = " ".join(
                row[3]
                for row in get_db()
                .execute(
                    "EXPLAIN QUERY PLAN SELECT * FROM devices WHERE installation_id = ?",
                    (id2,),
                )
                .fetchall()
            )
            self.assertIn("USING INDEX", plan)

        # Case-insensitive search across nickname, installation_id, firmware, location_label, detected_location.
        self.assertEqual(
            [d["id"] for d in self.client.get("/admin/api/devices?q=kitchen").json["devices"]],
            [d1],
        )
        self.assertEqual(
            [d["id"] for d in self.client.get(f"/admin/api/devices?q={id3[:8]}").json["devices"]],
            [d3],
        )
        self.assertEqual(
            [d["id"] for d in self.client.get("/admin/api/devices?q=1.2.0").json["devices"]],
            [d3],
        )
        self.assertEqual(
            [d["id"] for d in self.client.get("/admin/api/devices?q=portland, or").json["devices"]],
            [d3],
        )
        self.assertEqual(
            [d["id"] for d in self.client.get("/admin/api/devices?q=home kitchen").json["devices"]],
            [d1],
        )

        # State filters match connectivity accurately.
        for state, expected_id in (
            ("online", d1),
            ("delayed", d2),
            ("offline", d3),
            ("dormant", d4),
            ("retired", d5),
            ("blocked", d6),
        ):
            res = self.client.get(f"/admin/api/devices?state={state}").json
            self.assertEqual([d["id"] for d in res["devices"]], [expected_id], state)

        # Pagination: limit + offset + clamping + validation.
        page1 = self.client.get("/admin/api/devices?limit=2&offset=0").json
        page2 = self.client.get("/admin/api/devices?limit=2&offset=2").json
        self.assertEqual(page1["total"], 6)
        self.assertEqual(page1["limit"], 2)
        self.assertEqual(page1["offset"], 0)
        self.assertEqual(len(page1["devices"]), 2)
        self.assertEqual(page2["total"], 6)
        self.assertEqual(page2["offset"], 2)
        self.assertEqual(len(page2["devices"]), 2)
        self.assertTrue(
            {d["id"] for d in page1["devices"]}.isdisjoint(
                {d["id"] for d in page2["devices"]}
            )
        )

        clamped_hi = self.client.get("/admin/api/devices?limit=99999").json
        self.assertEqual(clamped_hi["limit"], 10000)
        clamped_lo = self.client.get("/admin/api/devices?limit=0").json
        self.assertEqual(clamped_lo["limit"], 1)
        self.assertEqual(len(clamped_lo["devices"]), 1)

        self.assertEqual(self.client.get("/admin/api/devices?limit=abc").status_code, 400)
        self.assertEqual(self.client.get("/admin/api/devices?offset=-1").status_code, 400)

    def test_overview_cache_ttl_and_invalidation_on_mutations(self):
        db_path = os.path.join(self.temp.name, "overview_cache.db")
        app = self._make_app(db_path, OVERVIEW_CACHE_SECONDS=30.0)
        client = app.test_client()
        self._login_admin(client)
        d1, _id1 = self._insert_device(app, firmware="1.0.0")

        # 1. First request computes overview; second request serves from cache with 0 recomputes.
        with mock.patch.object(
            telemetry, "overview", wraps=telemetry.overview
        ) as spy_overview:
            first = client.get("/admin/api/overview")
            self.assertEqual(first.status_code, 200)
            second = client.get("/admin/api/overview")
            self.assertEqual(second.status_code, 200)
            self.assertEqual(first.json, second.json)
            self.assertEqual(spy_overview.call_count, 1)

            # 2. Device registration invalidates cache.
            reg_id = str(uuid.uuid4())
            reg = client.post(
                "/device/v1/register",
                json={
                    "installation_id": reg_id,
                    "hardware": "ulanzi-tc001-esp32-4mb",
                    "firmware_version": "1.0.0",
                    "timezone": "UTC",
                    "management_protocol": 1,
                },
                headers=self.device_headers,
            )
            self.assertEqual(reg.status_code, 201)
            after_reg = client.get("/admin/api/overview").json
            self.assertEqual(after_reg["counts"]["total"], 2)
            self.assertEqual(spy_overview.call_count, 2)

            # 3. Blocking a device invalidates cache.
            block = client.post(
                f"/admin/api/devices/{d1}/state",
                json={"state": "blocked"},
                headers=self.admin_headers,
            )
            self.assertEqual(block.status_code, 200)
            after_block = client.get("/admin/api/overview").json
            self.assertEqual(after_block["counts"]["blocked"], 1)
            self.assertEqual(spy_overview.call_count, 3)

            # 4. Rollout mutation invalidates cache.
            client.post(
                f"/admin/api/devices/{d1}/state",
                json={"state": "active"},
                headers=self.admin_headers,
            )
            client.get("/admin/api/overview")
            count_before_rollout = spy_overview.call_count
            rel_id = self._insert_release(app, version="1.3.0", channel="stable")
            created = client.post(
                "/admin/api/rollouts",
                json={"release_id": rel_id, "kind": "stable", "percentage": 100},
                headers=self.admin_headers,
            )
            self.assertEqual(created.status_code, 201)
            client.get("/admin/api/overview")
            self.assertEqual(spy_overview.call_count, count_before_rollout + 1)

            # 5. Release sync invalidates cache.
            count_before_sync = spy_overview.call_count
            with mock.patch("fleet.sugarfleet.admin.synchronize", return_value={"imported": 0, "unchanged": 0, "errors": []}):
                sync = client.post("/admin/api/releases/sync", headers=self.admin_headers)
                self.assertEqual(sync.status_code, 200)
            client.get("/admin/api/overview")
            self.assertEqual(spy_overview.call_count, count_before_sync + 1)

            # 6. Cleanup (delete) invalidates cache.
            count_before_cleanup = spy_overview.call_count
            cleanup = client.post("/admin/api/cleanup", headers=self.admin_headers)
            self.assertEqual(cleanup.status_code, 200)
            client.get("/admin/api/overview")
            self.assertEqual(spy_overview.call_count, count_before_cleanup + 1)

            # 7. Explicit cache clear invalidates cache.
            count_before_clear = spy_overview.call_count
            telemetry.invalidate_overview_cache(db_path)
            client.get("/admin/api/overview")
            self.assertEqual(spy_overview.call_count, count_before_clear + 1)

        # 8. TTL expiration recomputes automatically.
        short_db = os.path.join(self.temp.name, "overview_short.db")
        short_app = self._make_app(short_db, OVERVIEW_CACHE_SECONDS=0.05)
        short_client = short_app.test_client()
        self._login_admin(short_client)
        self._insert_device(short_app, firmware="1.0.0")
        with mock.patch.object(
            telemetry, "overview", wraps=telemetry.overview
        ) as spy_short:
            short_client.get("/admin/api/overview")
            short_client.get("/admin/api/overview")
            self.assertEqual(spy_short.call_count, 1)
            time.sleep(0.08)
            short_client.get("/admin/api/overview")
            self.assertEqual(spy_short.call_count, 2)

    def test_in_transaction_flush_rollback_preserves_buffered_heartbeats(self):
        db_path = os.path.join(self.temp.name, "rollback_safe.db")
        app = self._make_app(db_path, HEARTBEAT_COALESCE_SECONDS=60.0)
        dev_id, _ = self._insert_device(app, firmware="1.0.0")
        with app.app_context():
            conn = get_db()
            conn.execute(
                "UPDATE devices SET features_json=? WHERE id=?",
                ('{"schema_version":1}', dev_id),
            )
            conn.commit()
        buf = app.extensions["heartbeat_buffer"]
        now = now_epoch()
        buf.enqueue(dev_id, now + 120, now + 120, 7777, now + 120)
        self.assertEqual(buf.pending_count, 1)

        # Flush inside a caller's open transaction that subsequently rolls back.
        with app.app_context():
            conn = get_db()
            conn.execute("BEGIN IMMEDIATE")
            flushed = buf.flush(connection=conn)
            self.assertEqual(flushed, 1)
            conn.rollback()
            # Rolled-back write is not yet in DB, AND buffer still retains it!
            row = conn.execute(
                "SELECT uptime_seconds FROM devices WHERE id=?", (dev_id,)
            ).fetchone()
            self.assertNotEqual(row["uptime_seconds"], 7777)
            self.assertEqual(buf.pending_count, 1)

            # Next managed flush commits it cleanly.
            self.assertEqual(buf.flush(connection=conn), 1)
            self.assertEqual(buf.pending_count, 0)
            row = conn.execute(
                "SELECT uptime_seconds, features_reported_at FROM devices WHERE id=?",
                (dev_id,),
            ).fetchone()
            self.assertEqual(row["uptime_seconds"], 7777)
            self.assertEqual(row["features_reported_at"], now + 120)

            # If features_json was cleared (e.g. legacy downgrade), a stale flush
            # must never re-populate a dangling features_reported_at.
            conn.execute(
                "UPDATE devices SET features_json=NULL, features_reported_at=NULL WHERE id=?",
                (dev_id,),
            )
            conn.commit()
            buf.enqueue(dev_id, now + 180, now + 180, 7837, now + 180)
            self.assertEqual(buf.flush(connection=conn), 1)
            row = conn.execute(
                "SELECT features_json, features_reported_at FROM devices WHERE id=?",
                (dev_id,),
            ).fetchone()
            self.assertIsNone(row["features_json"])
            self.assertIsNone(row["features_reported_at"])

    def test_out_of_order_enqueue_keeps_newer_uptime_paired_with_timestamp(self):
        db_path = os.path.join(self.temp.name, "ooo_uptime.db")
        app = self._make_app(db_path, HEARTBEAT_COALESCE_SECONDS=60.0)
        dev_id, _ = self._insert_device(app, firmware="1.0.0")
        buf = app.extensions["heartbeat_buffer"]
        now = now_epoch()

        # Newer heartbeat arrives first, then stale older heartbeat arrives out of order.
        buf.enqueue(dev_id, now + 300, now + 300, 9000)
        buf.enqueue(dev_id, now + 100, now + 100, 1000)
        # An immediate write with an older timestamp must NOT discard the newer buffered heartbeat.
        self.assertFalse(buf.discard(dev_id, max_last_seen=now + 200))
        self.assertEqual(buf.pending_count, 1)
        self.assertEqual(buf.flush(), 1)
        with app.app_context():
            row = get_db().execute(
                "SELECT last_seen, uptime_seconds FROM devices WHERE id=?",
                (dev_id,),
            ).fetchone()
            self.assertEqual(row["last_seen"], now + 300)
            self.assertEqual(row["uptime_seconds"], 9000)

    def test_devices_endpoint_installation_id_lookup_is_case_insensitive(self):
        upper_uuid = str(uuid.uuid4()).upper()
        mixed_uuid = upper_uuid[:8].lower() + upper_uuid[8:]
        with self.app.app_context():
            conn = get_db()
            now = now_epoch()
            conn.execute(
                "INSERT INTO devices(installation_id,credential_hash,hardware,management_protocol,"
                "first_seen,last_seen,last_checkin_at,firmware_version,channel,timezone,verification_state,capabilities_json) "
                "VALUES(?,?,?,1,?,?,?,?,'stable','UTC','verified','[]')",
                (
                    upper_uuid,
                    hash_device_credential(CREDENTIAL, SECRET),
                    "ulanzi-tc001-esp32-4mb",
                    now,
                    now,
                    now,
                    "1.0.0",
                ),
            )
            conn.commit()
        for query_id in (upper_uuid, upper_uuid.lower(), mixed_uuid):
            res = self.client.get(f"/admin/api/devices?installation_id={query_id}")
            self.assertEqual(res.status_code, 200)
            devices = res.get_json()["devices"]
            self.assertEqual(len(devices), 1)
            self.assertEqual(devices[0]["installation_id"], upper_uuid)


if __name__ == "__main__":
    unittest.main()
