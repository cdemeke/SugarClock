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


if __name__ == "__main__":
    unittest.main()
