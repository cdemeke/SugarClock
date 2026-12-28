"""Tests for the visual Release Management Dashboard backend, report ingestion, and approvals."""

import json
import re
import secrets
import tempfile
import time
import unittest
import uuid
from pathlib import Path

from fleet.demo import build_demo
from fleet.sugarfleet import release_dashboard, rollouts, tokens
from fleet.sugarfleet.db import get_db


class ReleaseDashboardTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.app = build_demo(
            Path(self.directory.name) / "demo.db", 8081, enable_tokens=True
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.directory.cleanup()

    def _get(self, path, **kwargs):
        return self.client.get(path, base_url="http://127.0.0.1:8081", **kwargs)

    def _post(self, path, payload, **kwargs):
        return self.client.post(
            path, json=payload, base_url="http://127.0.0.1:8081", **kwargs
        )

    def _csrf(self):
        page = self._get("/admin/releases")
        self.assertEqual(page.status_code, 200)
        return json.loads(re.search(r"window\.fleetCsrf = (.*?);", page.text).group(1))

    def test_dashboard_groups_matching_preview_and_stable_and_stays_side_effect_free(self):
        resp = self._get("/admin/api/releases/dashboard")
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.get_json()
        versions = [r["version"] for r in data["releases"]]
        # 0.5.0 preview and 0.5.0 stable share sha256 '2'*64 so they collapse into one card.
        self.assertEqual(versions.count("0.5.0"), 1)
        rel_050 = next(r for r in data["releases"] if r["version"] == "0.5.0")
        self.assertTrue(rel_050["ready_to_approve"])
        self.assertTrue(rel_050["can_start_canary"])
        self.assertEqual(rel_050["open"], "approval")

        # Change 0.5.0 preview to a different binary hash -> MUST split into 2 separate cards!
        with self.app.app_context():
            conn = get_db()
            conn.execute(
                "UPDATE releases SET firmware_sha256=? WHERE version='0.5.0' AND channel='preview'",
                ("9" * 64,),
            )
            # Mark a rollout target rolled_back without pausing the rollout -> GET dashboard must NOT mutate paused!
            conn.execute(
                "UPDATE rollout_targets SET status='rolled_back', reason='boot_validation_failed' WHERE rollout_id=1 AND rowid=(SELECT MIN(rowid) FROM rollout_targets WHERE rollout_id=1)"
            )
            conn.commit()

        resp2 = self._get("/admin/api/releases/dashboard")
        self.assertEqual(resp2.status_code, 200)
        data2 = resp2.get_json()
        self.assertEqual([r["version"] for r in data2["releases"]].count("0.5.0"), 2)
        with self.app.app_context():
            paused = get_db().execute("SELECT paused FROM rollouts WHERE id=1").fetchone()[0]
            self.assertEqual(paused, 0)

    def test_report_ingestion_validation_idempotency_and_scope(self):
        with self.app.app_context():
            conn = get_db()
            _rec, report_token = tokens.create_token(
                conn,
                owner="local-demo",
                label="mac-bench-reporter",
                scopes=["read", "releases:report"],
                candidate_devices=[],
            )
            conn.commit()
        headers = {"Authorization": f"Bearer {report_token}"}

        # Reject unknown / private fields (e.g. raw MAC or glucose logs).
        bad = self._post(
            "/admin/api/releases/3/reports",
            {
                "stage": "stable",
                "status": "running",
                "run_id": "run-1",
                "sequence": 1,
                "firmware_sha256": "2" * 64,
                "summary": {"mac": "AA:BB:CC:DD:EE:FF", "resets": 0},
            },
            headers=headers,
        )
        self.assertEqual(bad.status_code, 422)

        # Reject binary hash mismatch.
        mismatch = self._post(
            "/admin/api/releases/3/reports",
            {
                "stage": "stable",
                "status": "running",
                "run_id": "run-1",
                "sequence": 1,
                "firmware_sha256": "f" * 64,
                "summary": {"resets": 0},
            },
            headers=headers,
        )
        self.assertEqual(mismatch.status_code, 409)

        # Valid report accepted with 201; identical retry is idempotent 200; conflicting sequence is 409.
        now = int(time.time())
        good_payload = {
            "stage": "stable",
            "status": "running",
            "run_id": "run-live-1",
            "sequence": 2,
            "firmware_sha256": "2" * 64,
            "started_at": now - 3600,
            "deadline_at": now + 39600,
            "summary": {"elapsed_s": 3600, "verified_pct": 99.9, "min_heap_kb": 43, "resets": 0},
        }
        r1 = self._post("/admin/api/releases/3/reports", good_payload, headers=headers)
        self.assertEqual(r1.status_code, 201, r1.text)
        r2 = self._post("/admin/api/releases/3/reports", good_payload, headers=headers)
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertTrue(r2.get_json()["duplicate"])

        conflict_payload = {**good_payload, "status": "passed"}
        r3 = self._post("/admin/api/releases/3/reports", conflict_payload, headers=headers)
        self.assertEqual(r3.status_code, 409)

        # Report-only bearer token MUST NOT be allowed to approve or start stable rollouts!
        deny_approve = self._post(
            "/admin/api/releases/3/approve",
            {"firmware_sha256": "2" * 64, "start_canary": True},
            headers=headers,
        )
        self.assertEqual(deny_approve.status_code, 403)
        deny_rollout = self._post(
            "/admin/api/rollouts",
            {"release_id": 3, "kind": "stable", "percentage": 10},
            headers=headers,
        )
        self.assertEqual(deny_rollout.status_code, 403)

    def test_approve_blocks_short_test_and_starts_canary_on_pass(self):
        csrf = self._csrf()
        now = int(time.time())

        # Insert a preview-only release with a short_test report -> approval must be rejected!
        with self.app.app_context():
            conn = get_db()
            cur = conn.execute(
                "INSERT INTO releases(version,channel,manifest_url,firmware_url,firmware_sha256,"
                "firmware_size,published_at,imported_at,approved_by,metadata_complete) "
                "VALUES('0.6.0','preview','https://example.invalid/060.json','https://example.invalid/060.bin',?,1000000,'2026-09-14T00:00:00Z',?,'demo',1)",
                ("6" * 64, now),
            )
            short_id = cur.lastrowid
            conn.commit()
            release_dashboard.submit_report(
                conn,
                short_id,
                {
                    "stage": "dev",
                    "status": "passed",
                    "run_id": "dev-short-1",
                    "sequence": 1,
                    "firmware_sha256": "6" * 64,
                    "started_at": now - 600,
                    "summary": {"checks_passed": 8, "checks_total": 8, "binary_matched": True},
                },
                "local-demo",
                now=now - 500,
            )
            release_dashboard.submit_report(
                conn,
                short_id,
                {
                    "stage": "stable",
                    "status": "passed",
                    "run_id": "short-1",
                    "sequence": 1,
                    "firmware_sha256": "6" * 64,
                    "started_at": now - 120,
                    "summary": {"duration_s": 60, "short_test": True},
                },
                "local-demo",
                now=now,
            )

        denied = self._post(
            f"/admin/api/releases/{short_id}/approve",
            {"firmware_sha256": "6" * 64, "start_canary": False},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(denied.status_code, 409)
        self.assertEqual(denied.get_json()["error"]["code"], "short_test_ineligible")

        # Approve passing 0.5.0 (release_id=3) and start 10% canary atomically!
        ok = self._post(
            "/admin/api/releases/3/approve",
            {"firmware_sha256": "2" * 64, "start_canary": True},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(ok.status_code, 200, ok.text)
        body = ok.get_json()
        self.assertTrue(body["approved"])
        self.assertEqual(body["rollout"]["percentage"], 10)
        self.assertEqual(body["rollout"]["kind"], "stable")

    def test_version_comparison_heartbeat_and_rollback_cause(self):
        now = int(time.time())
        with self.app.app_context():
            conn = get_db()
            # Make 0.3.2 (release_id=4) a completed shipped release with AI Stable metrics.
            release_dashboard.submit_report(
                conn,
                4,
                {
                    "stage": "stable",
                    "status": "passed",
                    "run_id": "ship-032",
                    "sequence": 1,
                    "firmware_sha256": "3" * 64,
                    "started_at": now - 500_000,
                    "finished_at": now - 413_600,
                    "summary": {"duration_s": 86400, "verified_pct": 99.7, "min_heap_kb": 40, "resets": 0},
                },
                "local-demo",
                now=now - 413_600,
            )
            r_ship = conn.execute(
                "INSERT INTO rollouts(release_id,kind,percentage,paused,created_at,stage_changed_at,administrator) "
                "VALUES(4,'stable',100,0,?,?, 'local-demo')",
                (now - 400_000, now - 400_000),
            ).lastrowid
            conn.commit()
            # Simulate an active bench heartbeat (90s stale -> delayed=True) on 0.5.0 (release_id=3).
            release_dashboard.submit_report(
                conn,
                3,
                {
                    "stage": "stable",
                    "status": "running",
                    "run_id": "soak-050-live",
                    "sequence": 1,
                    "firmware_sha256": "2" * 64,
                    "started_at": now - 10_000,
                    "deadline_at": now + 40_000,
                    "summary": {"elapsed_s": 10_000, "verified_pct": 99.9, "min_heap_kb": 42, "resets": 0},
                },
                "local-demo",
                now=now - 90,
            )
            # Simulate an auto-paused rollback on 0.4.0 (rollout_id=1) naming a friendly clock.
            first_target = conn.execute(
                "SELECT installation_id FROM rollout_targets WHERE rollout_id=1 LIMIT 1"
            ).fetchone()[0]
            conn.execute(
                "UPDATE devices SET friendly_name='Living room' WHERE installation_id=?",
                (first_target,),
            )
            conn.execute(
                "UPDATE rollout_targets SET status='rolled_back', reason='boot_validation_failed' "
                "WHERE rollout_id=1 AND installation_id=?",
                (first_target,),
            )
            conn.execute(
                "UPDATE rollouts SET paused=1, pause_reason='boot_rollback_detected', auto_paused_at=? WHERE id=1",
                (now,),
            )
            conn.commit()
            dash = release_dashboard.build_dashboard(conn, now=now)

        rel_040 = next(r for r in dash["releases"] if r["version"] == "0.4.0")
        self.assertEqual(rel_040["tone"], "danger")
        self.assertIn("Living room", rel_040["alert"]["message"])
        self.assertIn("failed startup health check", rel_040["alert"]["message"])
        self.assertEqual(rel_040["clocks"][0], "failed")
        self.assertEqual(rel_040["comparison"]["baseline_id"], "v0.3.2")
        self.assertEqual(rel_040["comparison"]["deltas"]["min_heap_kb"]["text"], "+1 KB")
        self.assertEqual(rel_040["comparison"]["deltas"]["verified_pct"]["text"], "+0.1%")
        self.assertEqual(rel_040["comparison"]["deltas"]["resets"]["text"], "same")

        rel_050 = next(r for r in dash["releases"] if r["version"] == "0.5.0")
        self.assertTrue(rel_050["bench_heartbeat"]["delayed"])
        self.assertGreaterEqual(rel_050["bench_heartbeat"]["age_s"], 90)

    def test_round1_review_regressions_approval_sequence_percentage_and_types(self):
        csrf = self._csrf()
        now = int(time.time())

        # S13: Non-string stage/status must return 422, never unhandled TypeError!
        bad_stage = self._post(
            "/admin/api/releases/3/reports",
            {"stage": ["dev"], "status": "passed", "run_id": "r1", "sequence": 1, "firmware_sha256": "2" * 64},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(bad_stage.status_code, 422)
        bad_status = self._post(
            "/admin/api/releases/3/reports",
            {"stage": "dev", "status": {"ok": True}, "run_id": "r1", "sequence": 1, "firmware_sha256": "2" * 64},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(bad_status.status_code, 422)

        # S5: String "false" for start_canary must be rejected with 422 (never bool("false") == True)!
        bad_bool = self._post(
            "/admin/api/releases/3/approve",
            {"firmware_sha256": "2" * 64, "start_canary": "false"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(bad_bool.status_code, 422)

        # S1: Approval MUST fail when dev or stable reports are missing (release_id=4 has zero reports).
        missing_reports = self._post(
            "/admin/api/releases/4/approve",
            {"firmware_sha256": "3" * 64, "start_canary": False},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(missing_reports.status_code, 409)
        self.assertEqual(missing_reports.get_json()["error"]["code"], "missing_dev_report")

        # S2: binary_matched=False or distinct_clocks=False MUST block approval AND ready_to_approve!
        with self.app.app_context():
            conn = get_db()
            cur = conn.execute(
                "INSERT INTO releases(version,channel,manifest_url,firmware_url,firmware_sha256,"
                "firmware_size,published_at,imported_at,approved_by,metadata_complete) "
                "VALUES('0.7.0','stable','https://example.invalid/070.json','https://example.invalid/070.bin',?,1000000,'2026-09-15T00:00:00Z',?,'demo',1)",
                ("7" * 64, now),
            )
            rel7 = cur.lastrowid
            conn.commit()
            release_dashboard.submit_report(conn, rel7, {
                "stage": "dev", "status": "passed", "run_id": "d7", "sequence": 1,
                "firmware_sha256": "7" * 64, "started_at": now - 500,
                "summary": {"checks_passed": 8, "checks_total": 8, "binary_matched": True},
            }, "local-demo", now=now - 400)
            release_dashboard.submit_report(conn, rel7, {
                "stage": "stable", "status": "passed", "run_id": "s7", "sequence": 2,
                "firmware_sha256": "7" * 64, "started_at": now - 300,
                "summary": {"duration_s": 50000, "binary_matched": False, "distinct_clocks": False},
            }, "local-demo", now=now - 100)
            dash = release_dashboard.build_dashboard(conn, now=now)
        r7 = next(r for r in dash["releases"] if r["version"] == "0.7.0")
        self.assertFalse(r7["ready_to_approve"])
        deny_r7 = self._post(
            f"/admin/api/releases/{rel7}/approve",
            {"firmware_sha256": "7" * 64, "start_canary": False},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(deny_r7.status_code, 409)

        # S4: Delayed lower sequence (1) after terminal sequence (2) MUST be rejected with 409!
        stale_seq = self._post(
            f"/admin/api/releases/{rel7}/reports",
            {
                "stage": "stable", "status": "passed", "run_id": "s7", "sequence": 1,
                "firmware_sha256": "7" * 64, "started_at": now - 300,
                "summary": {"duration_s": 50000, "binary_matched": True, "distinct_clocks": True},
            },
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(stale_seq.status_code, 409)
        self.assertEqual(stale_seq.get_json()["error"]["code"], "stale_report_sequence")

        # S3: Older version canary creation failure MUST roll back the approval atomically!
        with self.app.app_context():
            conn = get_db()
            release_dashboard.submit_report(conn, 4, {
                "stage": "dev", "status": "passed", "run_id": "d4", "sequence": 1,
                "firmware_sha256": "3" * 64, "started_at": now - 500,
                "summary": {"checks_passed": 8, "checks_total": 8, "binary_matched": True},
            }, "local-demo", now=now - 400)
            release_dashboard.submit_report(conn, 4, {
                "stage": "stable", "status": "passed", "run_id": "s4", "sequence": 1,
                "firmware_sha256": "3" * 64, "started_at": now - 300,
                "summary": {"duration_s": 50000, "binary_matched": True, "distinct_clocks": True},
            }, "local-demo", now=now - 100)
        older_canary = self._post(
            "/admin/api/releases/4/approve",
            {"firmware_sha256": "3" * 64, "start_canary": True},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(older_canary.status_code, 409)
        with self.app.app_context():
            appr_count = get_db().execute("SELECT COUNT(*) FROM release_approvals WHERE release_id=4").fetchone()[0]
            self.assertEqual(appr_count, 0)

        # S6, S7, S8: Unique binary keys, 80% NOT Shipped (still pausable & expandable), and skipped waves NOT fabricated!
        with self.app.app_context():
            conn = get_db()
            conn.execute("UPDATE releases SET firmware_sha256=? WHERE id=2", ("9" * 64,))
            conn.execute("UPDATE rollouts SET percentage=80, stage_changed_at=? WHERE id=1", (now - 400_000,))
            conn.execute("UPDATE rollout_targets SET status='boot_validated' WHERE rollout_id=1")
            conn.commit()
            dash2 = release_dashboard.build_dashboard(conn, now=now)
        r050_cards = [r for r in dash2["releases"] if r["version"] == "0.5.0"]
        self.assertEqual(len(r050_cards), 2)
        self.assertNotEqual(r050_cards[0]["key"], r050_cards[1]["key"])
        self.assertNotEqual(r050_cards[0]["id"], r050_cards[1]["id"])
        r040 = next(r for r in dash2["releases"] if r["version"] == "0.4.0")
        self.assertNotEqual(r040["status"], "Shipped")
        self.assertTrue(r040["pausable"])
        self.assertTrue(r040["expandable"])
        # Rollout started at 10% and jumped to 80% -> w50 was skipped (not fabricated as passed!).
        self.assertEqual(r040["stages"]["w50"]["state"], "skipped")
        self.assertEqual(r040["stages"]["w10"]["state"], "advanced")

    def test_round2_cross_channel_run_guard_reapproval_and_real_wave_progression(self):
        csrf = self._csrf()
        now = int(time.time())

        # S4: A terminal failed run on preview (release_id=2) MUST block overriding the same run_id via stable (release_id=3)!
        with self.app.app_context():
            conn = get_db()
            release_dashboard.submit_report(conn, 2, {
                "stage": "stable", "status": "failed", "run_id": "cross-channel-run", "sequence": 2,
                "firmware_sha256": "2" * 64, "started_at": now - 200,
                "summary": {"duration_s": 50000, "binary_matched": True, "distinct_clocks": True},
            }, "local-demo", now=now - 100)
        override_attempt = self._post(
            "/admin/api/releases/3/reports",
            {
                "stage": "stable", "status": "passed", "run_id": "cross-channel-run", "sequence": 3,
                "firmware_sha256": "2" * 64, "started_at": now - 200,
                "summary": {"duration_s": 50000, "binary_matched": True, "distinct_clocks": True},
            },
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(override_attempt.status_code, 409)
        self.assertEqual(override_attempt.get_json()["error"]["code"], "run_already_finalized")

        # S2: Even if a release was previously approved, a newer failed report MUST flip can_start_canary to False!
        with self.app.app_context():
            conn = get_db()
            conn.execute(
                "INSERT INTO release_approvals(release_id, firmware_sha256, actor, approved_at, notes) VALUES (3, ?, 'local-demo', ?, '')",
                ("2" * 64, now - 500),
            )
            conn.commit()
            dash = release_dashboard.build_dashboard(conn, now=now)
        rel_050 = next(r for r in dash["releases"] if r["version"] == "0.5.0")
        self.assertFalse(rel_050["can_start_canary"])

        # S8: Real sequential 10% -> 50% -> 100% progression via rollouts.modify() marks BOTH w10 & w50 as 'advanced' (NOT 'skipped')!
        with self.app.app_context():
            conn = get_db()
            rollouts.modify(conn, 1, {"percentage": 50}, "local-demo")
            rollouts.modify(conn, 1, {"percentage": 100}, "local-demo")
            dash_prog = release_dashboard.build_dashboard(conn, now=now)
        rel_040 = next(r for r in dash_prog["releases"] if r["version"] == "0.4.0")
        self.assertEqual(rel_040["stages"]["w10"]["state"], "advanced")
        self.assertEqual(rel_040["stages"]["w50"]["state"], "advanced")

    def test_council_run_ordering_and_unapproved_direct_rollout_states(self):
        now = int(time.time())
        with self.app.app_context():
            conn = get_db()
            # Run ordering: even if a newer failed run reports an earlier client started_at (clock skew),
            # server-arrival order must keep the newer failed run authoritative and block approval!
            release_dashboard.submit_report(conn, 3, {
                "stage": "stable", "status": "running", "run_id": "skewed-run", "sequence": 1,
                "firmware_sha256": "2" * 64, "started_at": now - 10,
                "summary": {"elapsed_s": 60, "binary_matched": True, "distinct_clocks": True},
            }, "local-demo", now=now - 5)
            release_dashboard.submit_report(conn, 3, {
                "stage": "stable", "status": "failed", "run_id": "skewed-run", "sequence": 2,
                "firmware_sha256": "2" * 64, "started_at": now - 90000,
                "summary": {"elapsed_s": 120, "binary_matched": True, "distinct_clocks": True},
            }, "local-demo", now=now)
            dash = release_dashboard.build_dashboard(conn, now=now)

        rel_050 = next(r for r in dash["releases"] if r["version"] == "0.5.0")
        self.assertEqual(rel_050["stages"]["stable"]["state"], "danger")
        self.assertFalse(rel_050["ready_to_approve"])

        # Direct rollout with no bench reports & no approval row must NOT display green 'ok' on dev/stable/approval!
        with self.app.app_context():
            conn = get_db()
            conn.execute("DELETE FROM release_reports WHERE release_id=1")
            conn.commit()
            dash2 = release_dashboard.build_dashboard(conn, now=now)
        rel_040 = next(r for r in dash2["releases"] if r["version"] == "0.4.0")
        self.assertEqual(rel_040["stages"]["dev"]["state"], "skipped")
        self.assertEqual(rel_040["stages"]["stable"]["state"], "skipped")
        self.assertEqual(rel_040["stages"]["approval"]["state"], "skipped")


if __name__ == "__main__":
    unittest.main()
