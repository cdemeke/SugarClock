"""Regression tests for changing a rollout with an already populated cohort."""

import json
import sqlite3
import unittest
from unittest.mock import patch

from flask import Flask

from fleet.sugarfleet import db, rollouts


class ModifyRolloutTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.config["DATABASE"] = ":memory:"
        db.init_app(app)
        context = app.app_context()
        context.push()
        self.addCleanup(context.pop)
        db.migrate()
        self.conn = db.get_db()
        # A rollout from before migration 0008 has targets but no stage timestamp.
        self.conn.executescript("""
            INSERT INTO releases(version, channel, manifest_url, firmware_url,
                firmware_sha256, firmware_size, published_at, imported_at, approved_by)
            VALUES ('1.2.0', 'stable', 'manifest', 'bin', 'hash', 1, '2026', 1, 'admin');
            INSERT INTO rollouts(release_id, kind, percentage, created_at, administrator)
            VALUES (1, 'stable', 1, 100, 'admin');
            INSERT INTO rollout_cohort(rollout_id, installation_id, rank)
            VALUES (1, 'c', 0), (1, 'b', 1), (1, 'a', 2);
            INSERT INTO rollout_targets(id, rollout_id, installation_id, status,
                reason, offered_at, authorized_at, updated_at)
            VALUES ('attempt', 1, 'c', 'failed', 'timeout', 101, 102, 103);
        """)

    def current(self):
        row = self.conn.execute("SELECT * FROM rollouts WHERE id=1").fetchone()
        return rollouts.serialize(self.conn, row)

    def test_pause_resume_and_no_ops_skip_expansion_but_still_audit(self):
        expected = self.current()
        changes = [
            {"paused": True},
            {"paused": True},
            {"percentage": 1},
            {"percentage": 1, "paused": False},
        ]
        with patch.object(rollouts, "expand", wraps=rollouts.expand) as expand:
            for change in changes:
                result = rollouts.modify(self.conn, 1, change, "operator")
                expected.update(change)
                self.assertEqual(result, expected)
                self.assertFalse(self.conn.in_transaction)
            expand.assert_not_called()
        stage = self.conn.execute("SELECT stage_changed_at FROM rollouts").fetchone()[0]
        self.assertEqual(stage, 100)
        events = self.conn.execute(
            "SELECT administrator, summary_json FROM audit_events "
            "WHERE action='update_rollout' AND result='succeeded' ORDER BY id"
        )
        self.assertEqual(
            [(admin, json.loads(summary)) for admin, summary in events],
            [("operator", {"rollout_id": 1, **change}) for change in changes],
        )

    def test_increase_while_pausing_preserves_attempt_and_advances_stage(self):
        original = self.current()["targets"][0]
        with patch.object(rollouts, "now_epoch", return_value=200):
            result = rollouts.modify(
                self.conn, 1, {"percentage": 50, "paused": True}, "admin"
            )
        self.assertTrue(result["paused"])
        self.assertEqual(result["stage_changed_at"], 200)
        self.assertEqual(result["percentage"], 50)
        self.assertEqual(result["target_count"], 2)
        self.assertIn(original, result["targets"])
        self.assertEqual({t["installation_id"] for t in result["targets"]}, {"c", "b"})
        self.assertEqual(result["outcomes"]["failed"], 1)
        self.assertEqual(result["outcomes"]["waiting_for_contact"], 1)
        resumed = rollouts.modify(self.conn, 1, {"paused": False}, "admin")
        self.assertEqual(resumed, {**result, "paused": False})

    def test_increases_attempt_only_missing_targets_in_rank_order(self):
        # Even an ignored duplicate fires a BEFORE INSERT trigger.
        self.conn.executescript("""
            CREATE TEMP TABLE attempts (installation_id TEXT);
            CREATE TEMP TRIGGER record_attempt BEFORE INSERT ON rollout_targets
            BEGIN INSERT INTO attempts VALUES (NEW.installation_id); END;
            INSERT INTO rollout_cohort VALUES (1, 'e', 3), (1, 'd', 4);
        """)
        original = self.current()["targets"][0]
        for percentage, expected in [(20, []), (41, ["b", "a"]), (100, ["b", "a", "e", "d"])]:
            with self.subTest(percentage=percentage):
                result = rollouts.modify(self.conn, 1, {"percentage": percentage}, "admin")
                attempts = self.conn.execute("SELECT installation_id FROM attempts ORDER BY rowid")
                self.assertEqual([row[0] for row in attempts], expected)
                self.assertIn(original, result["targets"])
                self.assertEqual(result["target_count"], 1 + len(expected))

    def test_increase_repairs_missing_prefix_even_with_unrelated_targets(self):
        self.conn.executescript("""
            UPDATE rollouts SET percentage=33;
            UPDATE rollout_targets SET installation_id='outside';
            INSERT INTO rollouts(release_id, kind, percentage, created_at, administrator)
            VALUES (1, 'candidate', 100, 100, 'admin');
            INSERT INTO rollout_targets(id, rollout_id, installation_id, updated_at)
            VALUES ('other', 2, 'c', 100);
        """)
        original = self.current()["targets"][0]
        result = rollouts.modify(self.conn, 1, {"percentage": 34}, "admin")
        self.assertIn(original, result["targets"])
        self.assertEqual({t["installation_id"] for t in result["targets"]}, {"outside", "c", "b"})

    def test_partial_cutoff_counts_rows_not_rank_values(self):
        # The schema permits holes, negative ranks and ties.
        self.conn.executescript("""
            UPDATE rollout_cohort SET rank=-1 WHERE installation_id='c';
            UPDATE rollout_cohort SET rank=8 WHERE installation_id IN ('a', 'b');
            INSERT INTO rollout_cohort VALUES (1, 'd', 20);
        """)
        ordered = self.conn.execute(
            "SELECT installation_id FROM rollout_cohort WHERE rollout_id=1 ORDER BY rank"
        ).fetchall()
        for percentage, count in [(50, 2), (51, 3), (100, 4)]:
            result = rollouts.modify(self.conn, 1, {"percentage": percentage}, "admin")
            self.assertEqual(
                {t["installation_id"] for t in result["targets"]},
                {row[0] for row in ordered[:count]},
            )

    def test_audit_failure_rolls_back_pause_and_expansion(self):
        before = self.current()
        self.conn.execute("""
            CREATE TEMP TRIGGER reject_audit BEFORE INSERT ON audit_events
            BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END
        """)
        for change in ({"paused": True}, {"percentage": 100, "paused": True}):
            with self.subTest(change=change):
                with self.assertRaisesRegex(sqlite3.IntegrityError, "audit unavailable"):
                    rollouts.modify(self.conn, 1, change, "admin")
                self.assertFalse(self.conn.in_transaction)
                self.assertEqual(self.current(), before)
                stage = self.conn.execute("SELECT stage_changed_at FROM rollouts").fetchone()[0]
                self.assertIsNone(stage)
                self.assertIsNone(self.conn.execute("SELECT * FROM audit_events").fetchone())
