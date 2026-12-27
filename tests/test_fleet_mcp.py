"""Unit and end-to-end tests for the local SugarClock Fleet MCP server."""

import io
import json
import os
from http.client import IncompleteRead
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import call, patch
from urllib.error import HTTPError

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
from fleet.mcp_server import FleetMCPServer, _handle_list_devices, build_stage_summary, main as mcp_main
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

    def test_interrupted_device_page_does_not_retry_full_inventory(self):
        client = FleetClient("https://example.org", "scfleet_0123456789ab_" + "A" * 43)
        for args in ({}, {"query": "desk"}, {"state": "online", "query": "desk"}):
            for failure in (TimeoutError(), ConnectionResetError(), IncompleteRead(b'{"devices":')):
                with self.subTest(args=args, failure=failure), patch.object(client._opener, "open") as opener:
                    opener.return_value.__enter__.return_value.read.side_effect = failure
                    with self.assertRaisesRegex(FleetClientError, "request failed"):
                        _handle_list_devices(client, args)
                    opener.assert_called_once()

    def test_interrupted_404_does_not_trigger_legacy_get(self):
        client = FleetClient("https://example.org", "scfleet_0123456789ab_" + "A" * 43)
        error = HTTPError("https://example.org", 404, "Not Found", {}, io.BytesIO())
        with patch.object(error, "read", side_effect=TimeoutError()), patch.object(
            client._opener, "open", side_effect=error
        ) as opener:
            with self.assertRaises(FleetClientError):
                _handle_list_devices(client, {"channel": "stable"})
            opener.assert_called_once()

    def test_mixed_search_keeps_filters_in_post_body(self):
        client = FleetClient("https://example.org", "scfleet_0123456789ab_" + "A" * 43)
        args = {"state": " online ", "channel": "stable", "query": " private-desk ", "limit": 1}
        row = {"id": 9, "connectivity": "online", "channel": "stable", "friendly_name": "Private-desk"}
        reply = json.dumps({"devices": [row], "total_matching": 10000}).encode()
        with patch.object(client._opener, "open", return_value=io.BytesIO(reply)) as opener:
            result = _handle_list_devices(client, args)
        self.assertEqual((result["total_matching"], result["returned"]), (10000, 1))
        opener.assert_called_once()
        request = opener.call_args.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.full_url, "https://example.org/admin/api/devices/filtered")
        self.assertNotIn("private-desk", str(request.header_items()))
        self.assertEqual(json.loads(request.data), {**args, "state": "online", "query": "private-desk"})

    def test_device_search_only_sends_query_in_json_body(self):
        client = FleetClient("https://example.org", "scfleet_0123456789ab_" + "A" * 43)
        query = "private-desk"
        with patch.object(client._opener, "open", return_value=io.BytesIO(
            b'{"devices":[{"id":9}],"total_matching":10000}'
        )) as opener:
            result = _handle_list_devices(client, {"query": query, "limit": 1})
        self.assertEqual((result["total_matching"], result["returned"]), (10000, 1))
        opener.assert_called_once()
        request = opener.call_args.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.full_url, "https://example.org/admin/api/devices/search")
        self.assertNotIn(query, str(request.header_items()))
        self.assertEqual(json.loads(request.data), {"query": query, "limit": 1})


class FleetListDevicesTests(unittest.TestCase):
    def setUp(self):
        self.client = FleetClient("https://example.org", "scfleet_0123456789ab_" + "A" * 43)
        request = patch.object(self.client, "request")
        self.request = request.start()
        self.addCleanup(request.stop)

    def test_default_page_and_legacy_server(self):
        devices = [{"id": i} for i in range(51)]
        self.request.return_value = {"devices": devices[:50], "total_matching": 10000}
        result = _handle_list_devices(self.client, {})
        self.request.assert_called_once_with("GET", "/admin/api/devices", params={"recent_limit": "50"})
        self.assertEqual((result["total_matching"], result["returned"]), (10000, 50))

        self.request.return_value = {"devices": devices}
        result = _handle_list_devices(self.client, {"limit": 1})
        self.request.assert_called_with("GET", "/admin/api/devices", params={"recent_limit": "1"})
        self.assertEqual((result["total_matching"], result["returned"]), (51, 1))
        self.assertEqual([row["id"] for row in result["devices"]], [0])

    def test_missing_filtered_route_applies_filters_before_limit(self):
        inventory = {
            "devices": [{"id": 1}, {"id": 2, "friendly_name": "Desk"}, {"id": 3, "friendly_name": "desk"}]
        }
        for filters, total, first_id in (
            ({"query": "DESK", "state": "online"}, 2, 2),
            ({"query": "DESK", "channel": "stable"}, 2, 2),
            ({"state": "online"}, 3, 1),
            ({"channel": "preview"}, 3, 1),
        ):
            with self.subTest(filters=filters):
                self.request.reset_mock()
                rows = [{**row, "connectivity": "online", "channel": filters.get("channel", "stable")}
                        for row in inventory["devices"]]
                self.request.side_effect = [FleetClientError("HTTP 404", status_code=404), {"devices": rows}]
                result = _handle_list_devices(self.client, {**filters, "limit": 1})
                params = {"state": filters.get("state", ""), "channel": filters.get("channel", "")}
                self.assertEqual(self.request.call_args_list, [
                    call("POST", "/admin/api/devices/filtered",
                         body={**params, "query": filters.get("query", ""), "limit": 1}),
                    call("GET", "/admin/api/devices", params=params),
                ])
                self.assertEqual(result["total_matching"], total)
                self.assertEqual([row["id"] for row in result["devices"]], [first_id])

    def test_missing_search_route_uses_unlimited_get_before_local_matching(self):
        self.request.side_effect = [
            FleetClientError("HTTP 404", status_code=404),
            {"devices": [{"id": 1}, {"id": 2, "friendly_name": "Étage"}, {"id": 3, "friendly_name": "étage"}]},
        ]
        result = _handle_list_devices(self.client, {"query": " ÉTAGE ", "limit": 1})
        self.assertEqual(self.request.call_args_list, [
            call("POST", "/admin/api/devices/search", body={"query": "ÉTAGE", "limit": 1}),
            call("GET", "/admin/api/devices", params={"state": "", "channel": ""}),
        ])
        self.assertEqual(result["total_matching"], 2)
        self.assertEqual([row["id"] for row in result["devices"]], [2])

    def test_bad_legacy_inventory_is_not_an_empty_result(self):
        for inventory in (None, {}, {"devices": [{}]}, {"devices": [{"id": 1, "connectivity": "online", "friendly_name": 123}]}):
            self.request.reset_mock()
            self.request.side_effect = [FleetClientError("HTTP 404", status_code=404), inventory]
            with self.subTest(inventory=inventory), self.assertRaises(FleetClientError):
                _handle_list_devices(self.client, {"state": "online", "query": "desk"})
            self.assertEqual(self.request.call_count, 2)

    def test_search_errors_never_retry_inventory_or_report_partial_results(self):
        for status, code in ((302, None), (401, None), (403, None), (404, "device_not_found"),
                             (413, None), (429, None), (500, None)):
            self.request.reset_mock()
            self.request.side_effect = FleetClientError("error", status_code=status, code=code)
            with self.subTest(status=status), self.assertRaises(FleetClientError):
                _handle_list_devices(self.client, {"query": "desk"})
            self.request.assert_called_once()
        self.request.side_effect = None
        for page in (None, {"devices": []}, {"devices": [], "total_matching": 1}):
            self.request.reset_mock()
            self.request.return_value = page
            with self.subTest(page=page), self.assertRaises(FleetClientError):
                _handle_list_devices(self.client, {"query": "desk"})
            self.request.assert_called_once()

    def test_filtered_errors_and_invalid_pages_do_not_retry(self):
        args = {"state": "online", "channel": "stable", "limit": 2}
        row = {"id": 1, "connectivity": "online", "channel": "stable"}
        for status, code in ((400, None), (401, None), (403, None), (404, "coded"),
                             (413, None), (429, None), (503, None)):
            self.request.reset_mock()
            self.request.side_effect = FleetClientError("error", status_code=status, code=code)
            with self.subTest(status=status), self.assertRaises(FleetClientError):
                _handle_list_devices(self.client, args)
            self.request.assert_called_once()
        self.request.side_effect = None
        for rows, count in (
            ([], True), ([], -1), ([row], 2), ([row, row], 2), ([None], 1), ([{}], 1),
            ([{**row, "id": True}], 1), ([{**row, "channel": "preview"}], 1),
            ([{**row, "connectivity": "delayed"}], 1),
        ):
            self.request.reset_mock()
            self.request.return_value = {"devices": rows, "total_matching": count}
            with self.subTest(rows=rows, count=count), self.assertRaises(FleetClientError):
                _handle_list_devices(self.client, args)
            self.request.assert_called_once()

    def test_invalid_filters_do_not_request_inventory(self):
        for args in ({"state": True}, {"channel": []}, {"state": "online", "query": 1}):
            with self.subTest(args=args), self.assertRaises(FleetClientError):
                _handle_list_devices(self.client, args)
        self.request.assert_not_called()

    def test_invalid_limits_do_not_request_inventory(self):
        for limit in (True, "50", 0, -1, 201):
            with self.subTest(limit=limit), self.assertRaises(FleetClientError):
                _handle_list_devices(self.client, {"limit": limit})
        self.request.assert_not_called()


class FleetMCPServerEndToEndTests(unittest.TestCase):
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

        args = {"query": "0.3.", "channel": "stable", "state": "online", "limit": 2}
        with patch("fleet.client.MAX_RESPONSE_BYTES", 4096):
            is_error, page = self._call(mcp, "fleet_list_devices", args)
        self.assertFalse(is_error, page)
        self.assertEqual(page["total_matching"], 9)
        self.assertEqual([row["id"] for row in page["devices"]], [1, 9])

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


if __name__ == "__main__":
    unittest.main()
