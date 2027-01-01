"""Reporting windows, silences and matched upgrades on the same hardware."""

import sqlite3
import unittest

from fleet.sugarfleet.reliability import (
    DAY,
    MILLIS_WRAP,
    comparisons,
    possible_restart,
    snapshot,
)

NOW = 100 * DAY
OLD = "0.3.9"
NEW = "0.3.12"


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE schema_migrations(version, applied_at);
            CREATE TABLE devices(id PRIMARY KEY, firmware_version, first_seen,
                                 last_checkin_at, retired_at, blocked_at);
            CREATE TABLE firmware_checkins(device_id, observed_at, version,
                uptime_seconds, PRIMARY KEY(device_id, observed_at));
        """)
        self.db.execute(
            "INSERT INTO schema_migrations VALUES ('0010_firmware_checkins.sql',?)",
            (NOW - 10 * DAY,),
        )

    def clock(self, clock_id, points, *, last=None, blocked=None, retired=None):
        self.db.execute(
            "INSERT INTO devices VALUES (?,?,?,?,?,?)",
            (
                clock_id,
                points[-1][1] if points else OLD,
                NOW - 12 * DAY,
                last if last else points[-1][0],
                retired,
                blocked,
            ),
        )
        self.db.executemany(
            "INSERT INTO firmware_checkins VALUES (?,?,?,?)",
            [(clock_id, *point) for point in points],
        )

    def test_coverage_includes_quiet_clocks_and_only_complete_intervals(self):
        self.db.execute("UPDATE schema_migrations SET applied_at=?", (NOW - 3800,))
        self.clock(
            1,
            [
                (NOW - 3600, OLD, 10),
                (NOW - 1800, OLD, 1810),
                (NOW - 1750, OLD, 20),
                (NOW - 1700, OLD, 70),
            ],
        )
        self.clock(2, [], last=NOW - 2 * DAY)
        self.clock(3, [], last=NOW - 8 * DAY)
        self.clock(4, [], last=NOW - 100, blocked=NOW)
        self.clock(5, [], last=NOW - 100, retired=NOW)
        report = snapshot(self.db, 30, NOW)
        a, b = sorted(report["clocks"], key=lambda c: c["id"])
        self.assertEqual((a["blocks"], a["covered"]), (2, 2))
        self.assertEqual(
            (a["long_gaps"], a["restarts"], a["typical_seconds"]), (1, 1, 50)
        )
        self.assertEqual(
            (b["id"], b["blocks"], b["covered"], b["long_gaps"]), (2, 2, 0, 1)
        )
        self.assertTrue(b["ongoing"])
        self.assertIsNone(b["restarts"])
        self.assertIsNone(b["typical_seconds"])

    def test_version_switch_resets_window_and_excludes_upgrade_reboot(self):
        self.clock(
            1, [(NOW - 5000, OLD, 9000), (NOW - 900, NEW, 15), (NOW - 800, NEW, 115)]
        )
        self.clock(2, [(NOW - DAY - 90, OLD, 500), (NOW - 100, NEW, 10)])
        recent, boundary = sorted(
            snapshot(self.db, 10, NOW)["clocks"], key=lambda c: c["id"]
        )
        self.assertEqual(
            (recent["blocks"], recent["checkins"], recent["restarts"]), (1, 2, 0)
        )
        self.assertEqual((boundary["blocks"], boundary["long_gaps"]), (0, 0))

    def test_long_gap_that_ends_inside_the_window_counts_once(self):
        self.clock(1, [(NOW - DAY - 90, OLD, 50), (NOW - 60, OLD, DAY + 80)])
        row = snapshot(self.db, 30, NOW)["clocks"][0]
        self.assertEqual((row["long_gaps"], row["covered"], row["blocks"]), (1, 1, 48))

    def test_uptime_wrap_is_not_a_restart(self):
        self.assertFalse(possible_restart(MILLIS_WRAP - 60, 60, 120))
        self.assertTrue(possible_restart(10, 45, 240))
        self.assertFalse(possible_restart(500, 680, 180))

    def test_matched_upgrades_include_zero_followup_and_exclude_initial_ping(self):
        at = NOW - DAY
        baseline = [(at - DAY, OLD, 100), (at - 5, OLD, DAY + 95)]
        self.clock(1, baseline + [(at, NEW, 4)])
        self.clock(
            2,
            baseline + [(at, NEW, 4), (at + 1800, NEW, 1804), (at + DAY, NEW, DAY + 4)],
        )
        self.clock(3, baseline + [(at + 120, NEW, 4)])
        self.clock(4, [(at - 5, OLD, 100), (at, NEW, 4)])
        self.clock(5, [(at - DAY, NEW, 100), (at, OLD, 4)])
        self.clock(6, baseline + [(at, NEW, 4)], retired=NOW)
        result = comparisons(self.db, 30, NOW)
        self.assertEqual(
            (result["pending"], result["insufficient"], result["blocks"]), (1, 1, 48)
        )
        self.assertEqual(
            sorted((r["id"], r["before"], r["after"]) for r in result["pairs"]),
            [(1, 2, 0), (2, 2, 2)],
        )

    def test_upgrade_followed_by_rollback_is_still_reported(self):
        at = NOW - 2 * DAY
        points = [
            (at - DAY, OLD, 100),
            (at - 5, OLD, DAY + 95),
            (at, NEW, 4),
            (at + 1800, NEW, 1804),
            (at + DAY + 60, OLD, 10),
        ]
        self.clock(1, points)
        result = comparisons(self.db, 30, NOW)
        self.assertEqual(
            [(r["id"], r["previous"], r["version"], r["before"], r["after"]) for r in result["pairs"]],
            [(1, OLD, NEW, 2, 1)],
        )
