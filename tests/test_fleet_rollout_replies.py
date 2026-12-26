"""Rollout confirmations across the Fleet MCP, HTTP and SQLite boundaries."""

import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
import uuid

from fleet.client import FleetClient, FleetClientError, MAX_RESPONSE_BYTES
from fleet.demo import build_demo
from fleet.mcp_server import (
    _handle_create_stable_rollout,
    _handle_deploy_candidate,
    _handle_finish_candidate,
    _handle_retry_rollout,
    _handle_update_rollout,
    build_stage_summary,
)
from fleet.sugarfleet.db import get_db


class RolloutReplyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        app = build_demo(Path(directory.name) / "demo.db", 8081, enable_tokens=True)
        self.http = app.test_client()
        self.client = FleetClient("http://127.0.0.1:8081", app.config["DEMO_API_TOKEN"])
        self.legacy = False
        self.responses = []

        def send(request, timeout):
            url = urlsplit(request.full_url)
            response = self.http.open(
                url.path, base_url=self.client.base_url, query_string="" if self.legacy else url.query,
                method=request.get_method(), headers=dict(request.header_items()), data=request.data,
            )
            self.assertIn(response.status_code, (200, 201), response.data[:200])
            self.responses.append(response.data)
            return io.BytesIO(response.data)

        self.client._opener.open = send
        with app.app_context():
            self.desk = get_db().execute("SELECT installation_id FROM devices WHERE id=1").fetchone()[0]
        self.app = app

    def check_reply(self, reply, *, candidate=False, retried=None):
        self.assertNotIn("targets", json.loads(self.responses[-1])["rollout"])
        full = self.client.get_rollout(reply["rollout"]["id"])["rollout"]
        targets = full.pop("targets")
        if candidate:
            full["target_installation_ids"] = [t["installation_id"] for t in targets]
        self.assertEqual(reply["rollout"], full)
        if retried is None:
            self.assertEqual(reply["stage_summary"], build_stage_summary(full))
        else:
            self.assertEqual(reply["retried"], retried)
            self.assertNotIn("stage_summary", reply)

    def test_all_write_tools_match_full_detail_and_retry_resets_only_failures(self):
        deploy = _handle_deploy_candidate(self.client, {"release_id": 2, "installation_ids": [self.desk]})
        self.check_reply(deploy, candidate=True)
        self.check_reply(_handle_finish_candidate(self.client, {"rollout_id": deploy["rollout"]["id"]}))
        created = _handle_create_stable_rollout(self.client, {"release_id": 3, "percentage": 20})
        self.check_reply(created)
        rid = created["rollout"]["id"]
        with self.app.app_context():
            db = get_db()
            ids = [r[0] for r in db.execute("SELECT id FROM rollout_targets WHERE rollout_id=?", (rid,))]
            db.executemany("UPDATE rollout_targets SET status=? WHERE id=?",
                           [("failed", ids[0]), ("rolled_back", ids[1])])
            db.commit()
        with self.assertRaisesRegex(FleetClientError, "1 failed and 1 rolled-back"):
            _handle_update_rollout(self.client, {"rollout_id": rid, "percentage": 50})
        self.assertNotIn("targets", json.loads(self.responses[-1])["rollout"])
        self.check_reply(_handle_update_rollout(self.client, {"rollout_id": rid, "paused": True}))
        retry = _handle_retry_rollout(self.client, {"rollout_id": rid}, enable_stable=True)
        self.check_reply(retry, retried=1)
        self.assertEqual(retry["rollout"]["outcomes"]["rolled_back"], 1)
        self.assertEqual(retry["rollout"]["outcomes"]["waiting_for_contact"], len(ids) - 1)

    def test_legacy_server_keeps_assignment_from_response_and_client_defaults_keep_rows(self):
        self.legacy = True
        deployed = _handle_deploy_candidate(self.client, {"release_id": 2, "installation_ids": [self.desk]})
        self.assertIn("targets", json.loads(self.responses[-1])["rollout"])
        self.assertNotIn("targets", deployed["rollout"])
        self.assertEqual(deployed["rollout"]["target_installation_ids"], [self.desk])
        self.legacy = False
        rid = deployed["rollout"]["id"]
        self.assertIn("targets", self.client.finish_candidate(rid)["rollout"])
        self.assertIn("targets", self.client.retry_rollout(1)["rollout"])
        self.assertIn("targets", self.client.update_rollout(1, paused=True)["rollout"])
        self.assertIn("targets", self.client.create_rollout(release_id=3, kind="stable")["rollout"])

    def test_candidate_assignment_never_echoes_unconfirmed_ids(self):
        args = {"release_id": 2, "installation_ids": ["assigned", "unconfirmed"]}
        for assignment in ({"targets": [{"installation_id": "assigned"}]},
                           {"target_installation_ids": ["assigned"]}):
            rollout = {"id": 2, "kind": "candidate", "target_count": 1, **assignment}
            with patch.object(self.client, "create_rollout", return_value={"rollout": rollout}):
                reply = _handle_deploy_candidate(self.client, args)
            self.assertEqual(reply["rollout"]["target_installation_ids"], ["assigned"])
            self.assertNotIn("targets", reply["rollout"])

    def test_invalid_view_rejected_before_write(self):
        response = self.http.patch(
            "/admin/api/rollouts/1?include_targets=invalid", base_url=self.client.base_url,
            headers={"Authorization": "Bearer " + self.app.config["DEMO_API_TOKEN"]},
            json={"paused": True},
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.client.get_rollout(1)["rollout"]["paused"])

    def test_large_confirmation_and_oversized_legacy_reply_commit_once_each(self):
        with self.app.app_context():
            db = get_db()
            db.executemany("""
                INSERT INTO devices(installation_id, friendly_name, credential_hash, hardware,
                    management_protocol, first_seen, last_seen, last_checkin_at, firmware_version,
                    timezone, capabilities_json)
                SELECT ?, ?, credential_hash, hardware, management_protocol, first_seen, last_seen,
                    last_checkin_at, firmware_version, timezone, capabilities_json FROM devices WHERE id=1
            """, ((str(uuid.uuid4()), "東京本社ビル第二営業部の時計のあるお部屋オフィスフロアの時計番号一〇一") for _ in range(10000)))
            db.commit()
        created = _handle_create_stable_rollout(
            self.client, {"release_id": 3, "percentage": 100, "allow_skip_canary": True}
        )
        self.assertGreaterEqual(created["rollout"]["target_count"], 10000)
        self.assertLess(len(self.responses[-1]), 2048)
        rid = created["rollout"]["id"]
        self.legacy = True
        with self.assertRaisesRegex(FleetClientError, "exceeded size limit"):
            _handle_update_rollout(self.client, {"rollout_id": rid, "paused": True})
        self.assertGreater(len(self.responses[-1]), MAX_RESPONSE_BYTES)
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT paused FROM rollouts WHERE id=?", (rid,)).fetchone()[0], 1)
        self.legacy = False
        resumed = _handle_update_rollout(self.client, {"rollout_id": rid, "paused": False})
        self.assertFalse(resumed["rollout"]["paused"])
        self.assertEqual(resumed["rollout"]["outcomes"], created["rollout"]["outcomes"])
        self.assertLess(len(self.responses[-1]), 2048)
        self.assertEqual(len(self.responses), 3)

    def test_dropped_or_timed_out_confirmation_never_replays_the_write(self):
        send = self.client._opener.open
        for paused, failure in [(True, ConnectionResetError()), (False, TimeoutError())]:
            def lost_reply(*args, **kwargs):
                send(*args, **kwargs).close()
                raise failure

            with patch.object(self.client._opener, "open", side_effect=lost_reply) as request:
                with self.assertRaises(FleetClientError):
                    _handle_update_rollout(self.client, {"rollout_id": 1, "paused": paused})
                request.assert_called_once()
            self.assertEqual(self.client.get_rollout(1)["rollout"]["paused"], paused)
