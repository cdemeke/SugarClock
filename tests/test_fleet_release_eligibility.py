"""Release estimates reuse compatible clocks within one dashboard request."""

import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fleet.demo import build_demo
from fleet.sugarfleet import release_dashboard, rollouts
from fleet.sugarfleet.db import get_db


class ReleaseEligibilityTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        app = build_demo(Path(directory.name) / "fleet.db", 8081)
        context = app.app_context()
        context.push()
        self.addCleanup(context.pop)
        self.db = get_db()
        self.now = int(time.time())

    def counts(self):
        dashboard = release_dashboard.build_dashboard(self.db, now=self.now)
        return {r["version"]: r["cohort_count"] for r in dashboard["releases"]}

    def test_compatibility_checked_once_and_estimates_refresh(self):
        self.db.execute("UPDATE devices SET last_checkin_at=?", (self.now,))
        with patch.object(rollouts, "compatible", wraps=rollouts.compatible) as compatible:
            counts = self.counts()
        device_count = self.db.execute("SELECT COUNT(*) FROM devices").fetchone()[0]
        self.assertEqual(compatible.call_count, device_count)
        self.assertGreater(counts["0.5.0"], 0)
        self.db.execute("UPDATE devices SET blocked_at=?", (self.now,))
        refreshed = self.counts()
        self.assertEqual(refreshed["0.5.0"], 0)
        # Already-started rollouts retain their frozen cohort.
        self.assertGreater(counts["0.4.0"], 0)
        self.assertEqual(refreshed["0.4.0"], counts["0.4.0"])

    def test_exact_cutoff_and_release_specific_version_ranges(self):
        cutoff = self.now - 30 * 86400
        self.db.execute("UPDATE releases SET minimum_ota_version='0.3.1' WHERE version='0.5.0'")
        self.db.execute("UPDATE devices SET last_checkin_at=NULL, firmware_version='0.3.1'")
        self.db.execute("UPDATE devices SET last_checkin_at=? WHERE id <= 12", (cutoff,))
        self.db.execute("UPDATE devices SET last_checkin_at=? WHERE id=3", (cutoff - 1,))
        self.db.execute("UPDATE devices SET firmware_version='0.3.0' WHERE id=4")
        self.db.execute("UPDATE devices SET firmware_version='0.3.10' WHERE id IN (5, 12)")
        self.db.execute("UPDATE devices SET firmware_version='0.5.0' WHERE id=6")
        self.db.execute("UPDATE devices SET firmware_version='0.6.0' WHERE id=7")
        self.db.execute("UPDATE devices SET retired_at=? WHERE id=8", (self.now,))
        self.db.execute("UPDATE devices SET blocked_at=? WHERE id=9", (self.now,))
        self.db.execute("UPDATE devices SET capabilities_json='[]' WHERE id=10")
        self.db.execute("UPDATE devices SET hardware='other' WHERE id=11")
        counts = self.counts()
        self.assertEqual(counts["0.5.0"], 4)  # Clocks 1, 2, 5 and 12.
        self.assertEqual(counts["0.3.2"], 3)  # Clocks 1, 2 and 4.
        self.now += 1
        self.assertEqual(self.counts()["0.5.0"], 0)
