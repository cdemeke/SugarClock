"""Unit and end-to-end tests for the local SugarClock Fleet MCP server."""

import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest

from werkzeug.serving import make_server

from fleet.client import (
    FleetClient,
    FleetClientError,
    load_token,
    save_token,
    validate_base_url,
    validate_token_format,
)
from fleet.demo import build_demo
from fleet.mcp_server import FleetMCPServer, build_stage_summary, main as mcp_main
from fleet.sugarfleet.db import get_db


class FleetClientSecurityTests(unittest.TestCase):
    def test_base_url_validation_enforces_https_except_loopback(self):
        self.assertEqual(validate_base_url("https://fleet.sugarclock.com/"), "https://fleet.sugarclock.com")
        self.assertEqual(validate_base_url("http://127.0.0.1:8081/"), "http://127.0.0.1:8081")
        self.assertEqual(validate_base_url("http://localhost:8081"), "http://localhost:8081")
        for bad in (
            "http://fleet.sugarclock.com",
            "https://user:pass@fleet.sugarclock.com",
            "https://fleet.sugarclock.com?foo=bar",
            "ftp://fleet.sugarclock.com",
            "",
        ):
            with self.assertRaises(FleetClientError, msg=bad):
                validate_base_url(bad)

    def test_token_file_permissions_and_format_validation(self):
        valid = "scfleet_0123456789ab_" + "A" * 43
        self.assertEqual(validate_token_format(valid), valid)
        with self.assertRaises(FleetClientError):
            validate_token_format("not-a-valid-token")

        with tempfile.TemporaryDirectory() as directory:
            shared_dir = Path(directory) / "shared"
            shared_dir.mkdir(mode=0o755)
            if os.name == "posix":
                shared_dir.chmod(0o755)
            token_path = shared_dir / "prod.token"
            save_token(valid, profile="prod", token_file=token_path)
            self.assertEqual(load_token(profile="prod", token_file=token_path), valid)
            if os.name == "posix":
                # Existing user-selected parent directory permissions must stay unchanged.
                self.assertEqual(shared_dir.stat().st_mode & 0o777, 0o755)
                self.assertEqual(token_path.stat().st_mode & 0o777, 0o600)
                token_path.chmod(0o644)
                with self.assertRaises(FleetClientError):
                    load_token(profile="prod", token_file=token_path)

    def test_client_scrubs_token_from_errors(self):
        valid = "scfleet_0123456789ab_" + "Z" * 43
        client = FleetClient("http://127.0.0.1:9", valid, timeout=0.2)
        self.assertEqual(client._scrub(f"Bearer {valid} leaked"), "Bearer [REDACTED] leaked")
        with self.assertRaises(FleetClientError) as ctx:
            client.request("GET", "/not-an-api")
        self.assertNotIn(valid, str(ctx.exception))


class FleetMCPServerCase(unittest.TestCase):
    """Real Fleet server on an ephemeral port with synthetic clocks."""

    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.app = build_demo(Path(cls.directory.name) / "demo.db", 0, enable_tokens=True)
        cls.server = make_server("127.0.0.1", 0, cls.app, threaded=True)
        cls.port = cls.server.server_port
        # Update the demo host guard to match the ephemeral port.
        cls.app.before_request_funcs[None].clear()

        @cls.app.before_request
        def ephemeral_local_guard():
            from flask import abort, request, session
            if request.remote_addr not in {"127.0.0.1", "::1"} or request.host != f"127.0.0.1:{cls.port}":
                abort(403)
            if request.path.startswith("/device/") or request.path.startswith("/auth/"):
                abort(403)
            if "Authorization" not in request.headers:
                session["github_login"] = "local-demo"

        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.token = cls.app.config["DEMO_API_TOKEN"]
        with cls.app.app_context():
            conn = get_db()
            cls.desk_uuid = conn.execute("SELECT installation_id FROM devices WHERE id=1").fetchone()[0]
            cls.kitchen_uuid = conn.execute("SELECT installation_id FROM devices WHERE id=2").fetchone()[0]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.directory.cleanup()

    def _make_mcp(self, *, read_only=False, enable_stable=False):
        return FleetMCPServer(
            lambda: FleetClient(self.base_url, self.token),
            read_only=read_only,
            enable_stable=enable_stable,
        )

    def _call(self, mcp, name, arguments=None):
        resp = mcp.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments or {}}}
        )
        result = resp["result"]
        payload = json.loads(result["content"][0]["text"])
        return result["isError"], payload


class FleetMCPServerEndToEndTests(FleetMCPServerCase):
    def test_tool_exposure_modes(self):
        read_only = self._make_mcp(read_only=True)
        self.assertEqual(
            read_only.tool_names,
            [
                "fleet_overview",
                "fleet_list_devices",
                "fleet_get_device",
                "fleet_list_releases",
                "fleet_list_rollouts",
            ],
        )

        default_mcp = self._make_mcp()
        self.assertIn("fleet_deploy_candidate", default_mcp.tool_names)
        self.assertIn("fleet_sync_releases", default_mcp.tool_names)
        self.assertNotIn("fleet_create_stable_rollout", default_mcp.tool_names)
        self.assertNotIn("fleet_update_rollout", default_mcp.tool_names)

        stable_mcp = self._make_mcp(enable_stable=True)
        self.assertIn("fleet_create_stable_rollout", stable_mcp.tool_names)
        self.assertIn("fleet_update_rollout", stable_mcp.tool_names)

    def test_stdio_jsonrpc_handshake_and_errors(self):
        mcp = self._make_mcp(read_only=True)
        stdin = io.StringIO(
            "\n".join(
                [
                    json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}),
                    json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                    json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
                    json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
                    json.dumps({"jsonrpc": "2.0", "id": 4, "method": "unknown/method"}),
                    "{not valid json",
                ]
            )
            + "\n"
        )
        stdout = io.StringIO()
        mcp.serve(stdin=stdin, stdout=stdout)
        lines = [json.loads(line) for line in stdout.getvalue().strip().splitlines()]
        self.assertEqual(len(lines), 5)  # notification produced no response
        self.assertEqual(lines[0]["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(lines[1]["result"], {})
        self.assertEqual(len(lines[2]["result"]["tools"]), 5)
        self.assertEqual(lines[3]["error"]["code"], -32601)
        self.assertEqual(lines[4]["error"]["code"], -32700)

    def test_end_to_end_read_candidate_and_stable_flows(self):
        mcp = self._make_mcp(enable_stable=True)

        is_err, overview = self._call(mcp, "fleet_overview")
        self.assertFalse(is_err, overview)
        self.assertIn("overview", overview)
        self.assertIn("observed_at", overview)

        is_err, devices = self._call(mcp, "fleet_list_devices", {"query": "My desk"})
        self.assertFalse(is_err, devices)
        self.assertEqual(devices["total_matching"], 1)
        self.assertEqual(devices["devices"][0]["installation_id"], self.desk_uuid)

        is_err, detail = self._call(mcp, "fleet_get_device", {"installation_id": self.desk_uuid})
        self.assertFalse(is_err, detail)
        self.assertEqual(detail["device"]["friendly_name"], "My desk")
        self.assertIn("release_history", detail)

        is_err, releases = self._call(mcp, "fleet_list_releases", {"channel": "preview"})
        self.assertFalse(is_err, releases)
        self.assertEqual(len(releases["releases"]), 1)
        preview_id = releases["releases"][0]["id"]

        # Candidate deploy to non-allowlisted clock is blocked server-side.
        is_err, denied = self._call(
            mcp,
            "fleet_deploy_candidate",
            {"release_id": preview_id, "installation_ids": [self.kitchen_uuid]},
        )
        self.assertTrue(is_err)
        self.assertEqual(denied["code"], "candidate_device_not_allowed")

        # Candidate deploy to allowlisted dev clock succeeds, then finish-candidate succeeds.
        is_err, deployed = self._call(
            mcp,
            "fleet_deploy_candidate",
            {"release_id": preview_id, "installation_ids": [self.desk_uuid]},
        )
        self.assertFalse(is_err, deployed)
        cand_id = deployed["rollout"]["id"]
        self.assertEqual(deployed["rollout"]["administrator"], "local-demo:token:local-demo-mcp")

        is_err, finished = self._call(mcp, "fleet_finish_candidate", {"rollout_id": cand_id})
        self.assertFalse(is_err, finished)

        # List rollouts and expand the initial demo stable rollout (id=1) from 10% to 50%.
        is_err, rollouts_data = self._call(mcp, "fleet_list_rollouts", {"kind": "stable", "include_targets": True})
        self.assertFalse(is_err, rollouts_data)
        self.assertGreaterEqual(len(rollouts_data["rollouts"]), 1)
        stable_id = rollouts_data["rollouts"][0]["id"]

        is_err, expanded = self._call(mcp, "fleet_update_rollout", {"rollout_id": stable_id, "percentage": 50})
        self.assertFalse(is_err, expanded)
        self.assertEqual(expanded["rollout"]["percentage"], 50)
        self.assertEqual(expanded["stage_summary"]["stage"], "stable_expanded")
        self.assertEqual(expanded["stage_summary"]["next_stage_percentage"], 100)

    def test_gradual_rollout_guardrails_and_stage_summaries(self):
        mcp = self._make_mcp(enable_stable=True)
        _, releases = self._call(mcp, "fleet_list_releases", {"channel": "stable"})
        stable_050 = next(r["id"] for r in releases["releases"] if r["version"] == "0.5.0")

        # Starting a new stable rollout above 25% is blocked unless allow_skip_canary=true.
        is_err, blocked = self._call(
            mcp,
            "fleet_create_stable_rollout",
            {"release_id": stable_050, "percentage": 100},
        )
        self.assertTrue(is_err)
        self.assertEqual(blocked["code"], "canary_required")

        # Starting at 10% canary succeeds and reports Stage 2/4 with next_stage_percentage=50.
        is_err, canary = self._call(
            mcp,
            "fleet_create_stable_rollout",
            {"release_id": stable_050, "percentage": 10},
        )
        self.assertFalse(is_err, canary)
        self.assertEqual(canary["stage_summary"]["stage"], "stable_canary")
        self.assertEqual(canary["stage_summary"]["stage_number"], 2)
        self.assertEqual(canary["stage_summary"]["next_stage_percentage"], 50)
        self.assertEqual(canary["stage_summary"]["gate"], "waiting_for_validation")

        # Mark one target failed directly in SQLite and confirm MCP blocks expansion.
        rid = canary["rollout"]["id"]
        with self.app.app_context():
            conn = get_db()
            conn.execute(
                "UPDATE rollout_targets SET status='failed', reason='manifest_error' "
                "WHERE id=(SELECT id FROM rollout_targets WHERE rollout_id=? LIMIT 1)",
                (rid,),
            )
            conn.commit()

        is_err, blocked_exp = self._call(
            mcp, "fleet_update_rollout", {"rollout_id": rid, "percentage": 50}
        )
        self.assertTrue(is_err)
        self.assertEqual(blocked_exp["code"], "expansion_blocked_by_failures")

        # Default MCP (enable_stable=False) must reject retrying a stable rollout
        # even if the token has rollouts:stable, while allowing candidate retries.
        default_mcp = self._make_mcp(enable_stable=False)
        is_err, denied_retry = self._call(default_mcp, "fleet_retry_rollout", {"rollout_id": rid})
        self.assertTrue(is_err)
        self.assertEqual(denied_retry["code"], "stable_tools_disabled")

        # Pausing is always allowed even when failures exist.
        is_err, paused = self._call(mcp, "fleet_update_rollout", {"rollout_id": rid, "paused": True})
        self.assertFalse(is_err, paused)
        self.assertEqual(paused["stage_summary"]["gate"], "paused")

        # Verify persisted stage_changed_at is used consistently on subsequent reads
        # even if expansion happened many days after created_at.
        with self.app.app_context():
            conn = get_db()
            ten_days_ago = 1_796_169_600 - 10 * 86400
            conn.execute(
                "UPDATE rollouts SET created_at=?, stage_changed_at=? WHERE id=?",
                (ten_days_ago, ten_days_ago, rid),
            )
            conn.execute("UPDATE rollout_targets SET status='boot_validated', reason=NULL WHERE rollout_id=?", (rid,))
            conn.commit()
        is_err, expanded_day10 = self._call(
            mcp, "fleet_update_rollout", {"rollout_id": rid, "percentage": 50, "paused": False}
        )
        self.assertFalse(is_err, expanded_day10)
        new_stage_ts = expanded_day10["rollout"]["stage_changed_at"]
        self.assertGreater(new_stage_ts, ten_days_ago)
        # Subsequent status read must report the exact same soak target date as the update reply.
        is_err, listed = self._call(mcp, "fleet_list_rollouts", {"kind": "stable"})
        self.assertFalse(is_err, listed)
        read_back = next(r for r in listed["rollouts"] if r["id"] == rid)
        self.assertEqual(
            read_back["stage_summary"]["recommended_next_step_date"],
            expanded_day10["stage_summary"]["recommended_next_step_date"],
        )
        self.assertEqual(read_back["stage_summary"]["days_remaining"], 2)

        # Verify stage_summary soak schedule & health gate accuracy across edge cases.
        start_ts = 1_796_169_600  # 2026-12-02T00:00:00Z
        # Partial validation (1/15 validated, 14 still pending) MUST stay waiting_for_validation
        # even after the soak target date passes.
        partial_canary = build_stage_summary(
            {
                "id": 9,
                "kind": "stable",
                "version": "0.5.0",
                "percentage": 10,
                "paused": False,
                "ended_at": None,
                "created_at": start_ts,
                "stage_changed_at": start_ts,
                "target_count": 15,
                "cohort_count": 149,
                "outcomes": {"targeted": 14, "installing": 0, "deferred": 0, "boot_validated": 1, "failed": 0, "rolled_back": 0},
            },
            now_epoch=start_ts + 5 * 86400,
        )
        self.assertEqual(partial_canary["gate"], "waiting_for_validation")
        self.assertEqual(partial_canary["gate_label"], "⏳ Waiting on Canary")

        # 100% rollout with 0 boot validations MUST NOT report healthy after monitoring window.
        unvalidated_full = build_stage_summary(
            {
                "id": 10,
                "kind": "stable",
                "version": "0.5.0",
                "percentage": 100,
                "paused": False,
                "ended_at": None,
                "created_at": start_ts,
                "stage_changed_at": start_ts,
                "target_count": 20,
                "cohort_count": 20,
                "outcomes": {"targeted": 20, "installing": 0, "deferred": 0, "boot_validated": 0, "failed": 0, "rolled_back": 0},
            },
            now_epoch=start_ts + 10 * 86400,
        )
        self.assertEqual(unvalidated_full["gate"], "waiting_for_validation")
        self.assertNotIn("Healthy", unvalidated_full["gate_label"])

        # 100% rollout with deferred clocks asks for deferral review instead of claiming healthy.
        deferred_full = build_stage_summary(
            {
                "id": 11,
                "kind": "stable",
                "version": "0.5.0",
                "percentage": 100,
                "paused": False,
                "ended_at": None,
                "created_at": start_ts,
                "stage_changed_at": start_ts,
                "target_count": 20,
                "cohort_count": 20,
                "outcomes": {"targeted": 0, "installing": 0, "deferred": 3, "boot_validated": 17, "failed": 0, "rolled_back": 0},
            },
            now_epoch=start_ts + 3 * 86400,
        )
        self.assertEqual(deferred_full["gate"], "review_deferrals")
        self.assertEqual(deferred_full["gate_label"], "⚠️ Review Deferrals on Full Rollout (100%)")

        # Canary with 1/15 validated and 14 deferred asks for deferral review, not ready_to_expand.
        deferred_canary = build_stage_summary(
            {
                "id": 12,
                "kind": "stable",
                "version": "0.5.0",
                "percentage": 10,
                "paused": False,
                "ended_at": None,
                "created_at": start_ts,
                "stage_changed_at": start_ts,
                "target_count": 15,
                "cohort_count": 149,
                "outcomes": {"targeted": 0, "installing": 0, "deferred": 14, "boot_validated": 1, "failed": 0, "rolled_back": 0},
            },
            now_epoch=start_ts + 2 * 86400,
        )
        self.assertEqual(deferred_canary["gate"], "review_deferrals")
        self.assertEqual(deferred_canary["gate_label"], "⚠️ Review Deferrals on Canary")

        # 100% rollout with all 20/20 validated, 0 deferred, and soak complete reports healthy.
        healthy_full = build_stage_summary(
            {
                "id": 13,
                "kind": "stable",
                "version": "0.5.0",
                "percentage": 100,
                "paused": False,
                "ended_at": None,
                "created_at": start_ts,
                "stage_changed_at": start_ts,
                "target_count": 20,
                "cohort_count": 20,
                "outcomes": {"targeted": 0, "installing": 0, "deferred": 0, "boot_validated": 20, "failed": 0, "rolled_back": 0},
            },
            now_epoch=start_ts + 3 * 86400,
        )
        self.assertEqual(healthy_full["gate"], "complete_at_100")
        self.assertEqual(healthy_full["gate_label"], "✅ Full Rollout (100%) Healthy")

        # A candidate-only token (NO 'read' scope) can still deploy, retry, and finish candidates via default MCP.
        from fleet.sugarfleet import tokens as fleet_tokens
        with self.app.app_context():
            _rec, cand_only_secret = fleet_tokens.create_token(
                get_db(),
                owner="local-demo",
                label="cand-only-no-read",
                scopes=["rollouts:candidate"],
                candidate_devices=[self.desk_uuid],
            )
        cand_only_mcp = FleetMCPServer(
            lambda: FleetClient(self.base_url, cand_only_secret),
            enable_stable=False,
        )
        is_err, cand_dep = self._call(
            cand_only_mcp,
            "fleet_deploy_candidate",
            {"release_id": 2, "installation_ids": [self.desk_uuid]},
        )
        self.assertFalse(is_err, cand_dep)
        cand_rid = cand_dep["rollout"]["id"]
        is_err, cand_retried = self._call(cand_only_mcp, "fleet_retry_rollout", {"rollout_id": cand_rid})
        self.assertFalse(is_err, cand_retried)
        is_err, cand_fin = self._call(cand_only_mcp, "fleet_finish_candidate", {"rollout_id": cand_rid})
        self.assertFalse(is_err, cand_fin)
        # Candidate-only token still cannot retry a stable rollout.
        is_err, cand_stable_retry = self._call(cand_only_mcp, "fleet_retry_rollout", {"rollout_id": rid})
        self.assertTrue(is_err)
        self.assertEqual(cand_stable_retry["code"], "stable_tools_disabled")

        soaking_canary = build_stage_summary(
            {
                "id": 9,
                "kind": "stable",
                "version": "0.5.0",
                "percentage": 10,
                "paused": False,
                "ended_at": None,
                "created_at": start_ts,
                "target_count": 2,
                "cohort_count": 20,
                "outcomes": {"boot_validated": 2, "failed": 0, "rolled_back": 0},
            },
            now_epoch=start_ts + 86400,  # 1 day elapsed of 2-day canary soak
        )
        self.assertEqual(soaking_canary["gate"], "soaking")
        self.assertEqual(soaking_canary["gate_label"], "⏳ Soaking Canary")
        self.assertEqual(soaking_canary["recommended_wait_days"], 2)
        self.assertEqual(soaking_canary["days_remaining"], 1)
        self.assertFalse(soaking_canary["soak_complete"])
        self.assertEqual(soaking_canary["recommended_next_step_date"], "2026-12-04")
        self.assertEqual(soaking_canary["stage_device_counts"], {"10%": 2, "50%": 10, "100%": 20})
        self.assertEqual(soaking_canary["next_stage_target_count"], 10)
        self.assertEqual(soaking_canary["next_stage_additional_devices"], 8)
        self.assertIn("2026-12-04", soaking_canary["next_action"])
        self.assertIn("10 clocks; +8 more", soaking_canary["next_action"])

        ready_canary = build_stage_summary(
            {
                "id": 9,
                "kind": "stable",
                "version": "0.5.0",
                "percentage": 10,
                "paused": False,
                "ended_at": None,
                "created_at": start_ts,
                "target_count": 2,
                "cohort_count": 20,
                "outcomes": {"boot_validated": 2, "failed": 0, "rolled_back": 0},
            },
            now_epoch=start_ts + 2 * 86400,  # 2 days elapsed -> soak complete
        )
        self.assertEqual(ready_canary["gate"], "ready_to_expand")
        self.assertEqual(ready_canary["days_remaining"], 0)
        self.assertTrue(ready_canary["soak_complete"])
        self.assertEqual(ready_canary["next_stage_percentage"], 50)
        self.assertIn("50%", ready_canary["next_action"])
        self.assertIn("2026-12-04", ready_canary["next_action"])

        ready_cand = build_stage_summary(
            {
                "id": 8,
                "kind": "candidate",
                "version": "0.5.0",
                "percentage": 100,
                "paused": False,
                "ended_at": None,
                "created_at": start_ts,
                "target_count": 1,
                "cohort_count": 1,
                "outcomes": {"boot_validated": 1, "failed": 0, "rolled_back": 0},
            },
            now_epoch=start_ts + 600,
        )
        self.assertEqual(ready_cand["gate"], "ready_to_promote")
        self.assertEqual(ready_cand["recommended_wait_days"], 0)
        self.assertIn("Stage 2/4", ready_cand["next_action"])

    def test_cli_check_reports_live_counts(self):
        with tempfile.TemporaryDirectory() as directory:
            token_path = Path(directory) / "demo.token"
            save_token(self.token, profile="demo", token_file=token_path)
            buf = io.StringIO()
            from contextlib import redirect_stdout
            with redirect_stdout(buf):
                rc = mcp_main(["check", "--url", self.base_url, "--token-file", str(token_path)])
            self.assertEqual(rc, 0)
            self.assertIn("total=24", buf.getvalue())
            self.assertIn("online=9", buf.getvalue())


class FleetMCPWriteReplyTests(FleetMCPServerCase):
    def _stdio_call(self, mcp, name, arguments):
        stdin = io.StringIO(
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}})
            + "\n"
        )
        stdout = io.StringIO()
        mcp.serve(stdin=stdin, stdout=stdout)
        result = json.loads(stdout.getvalue())["result"]
        return result["isError"], json.loads(result["content"][0]["text"])

    def _assert_compact(self, reply, *, targets):
        self.assertNotIn("targets", reply["rollout"])
        self.assertEqual(reply["rollout"]["target_count"], targets)
        outcomes = dict(reply["rollout"]["outcomes"])
        outcomes.pop("waiting_for_contact")  # subset of targeted
        self.assertEqual(sum(outcomes.values()), targets)

    def test_write_replies_omit_target_rows_but_keep_counts(self):
        mcp = self._make_mcp(enable_stable=True)
        _, releases = self._call(mcp, "fleet_list_releases")
        preview = next(r["id"] for r in releases["releases"] if r["channel"] == "preview")
        stable = next(r["id"] for r in releases["releases"] if r["version"] == "0.5.0" and r["channel"] == "stable")

        is_err, deployed = self._stdio_call(
            mcp, "fleet_deploy_candidate", {"release_id": preview, "installation_ids": [self.desk_uuid]}
        )
        self.assertFalse(is_err, deployed)
        self._assert_compact(deployed, targets=1)
        self.assertEqual(deployed["rollout"]["target_installation_ids"], [self.desk_uuid])
        self.assertEqual(deployed["stage_summary"]["targeted"], 1)

        is_err, finished = self._stdio_call(mcp, "fleet_finish_candidate", {"rollout_id": deployed["rollout"]["id"]})
        self.assertFalse(is_err, finished)
        self._assert_compact(finished, targets=1)
        self.assertIsNotNone(finished["rollout"]["ended_at"])
        self.assertEqual(finished["stage_summary"]["gate"], "finished")

        is_err, created = self._stdio_call(mcp, "fleet_create_stable_rollout", {"release_id": stable, "percentage": 10})
        self.assertFalse(is_err, created)
        rollout_id = created["rollout"]["id"]
        canary_count = created["stage_summary"]["targeted"]
        self.assertGreater(canary_count, 0)
        self._assert_compact(created, targets=canary_count)

        is_err, expanded = self._stdio_call(mcp, "fleet_update_rollout", {"rollout_id": rollout_id, "percentage": 100})
        self.assertFalse(is_err, expanded)
        total = expanded["rollout"]["cohort_count"]
        self.assertGreater(total, canary_count)
        self._assert_compact(expanded, targets=total)
        self.assertEqual(expanded["stage_summary"]["targeted"], total)

        with self.app.app_context():
            conn = get_db()
            conn.execute(
                "UPDATE rollout_targets SET status='failed', reason='manifest_error' "
                "WHERE id=(SELECT id FROM rollout_targets WHERE rollout_id=? LIMIT 1)",
                (rollout_id,),
            )
            conn.commit()
        is_err, paused = self._stdio_call(mcp, "fleet_update_rollout", {"rollout_id": rollout_id, "paused": True})
        self.assertFalse(is_err, paused)
        self._assert_compact(paused, targets=total)
        self.assertEqual(paused["rollout"]["outcomes"]["failed"], 1)
        self.assertEqual(paused["stage_summary"]["failed"], 1)

        is_err, retried = self._stdio_call(mcp, "fleet_retry_rollout", {"rollout_id": rollout_id})
        self.assertFalse(is_err, retried)
        self.assertEqual(retried["retried"], 1)
        self._assert_compact(retried, targets=total)
        self.assertEqual(retried["rollout"]["outcomes"]["failed"], 0)

        # The rows left out above stay available where the tool descriptions point.
        is_err, listed = self._call(mcp, "fleet_list_rollouts", {"include_targets": True})
        self.assertFalse(is_err, listed)
        rows = next(r["targets"] for r in listed["rollouts"] if r["id"] == rollout_id)
        self.assertEqual(len(rows), total)

    def test_deploy_reply_reports_the_servers_assignment_not_the_request(self):
        class DroppingClient:
            def create_rollout(self, **_kwargs):
                return {
                    "rollout": {
                        "id": 7,
                        "kind": "candidate",
                        "target_count": 1,
                        "targets": [{"installation_id": "clock-a", "status": "targeted"}],
                    }
                }

        mcp = FleetMCPServer(DroppingClient)
        is_err, reply = self._stdio_call(
            mcp, "fleet_deploy_candidate", {"release_id": 1, "installation_ids": ["clock-a", "clock-b"]}
        )
        self.assertFalse(is_err, reply)
        self.assertEqual(reply["rollout"]["target_installation_ids"], ["clock-a"])


if __name__ == "__main__":
    unittest.main()
