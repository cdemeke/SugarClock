"""Regression coverage for cumulative Fleet overview counts."""

import json
import tempfile
import unittest
from pathlib import Path

from fleet.demo import build_demo
from fleet.sugarfleet.db import get_db
from fleet.sugarfleet.telemetry import overview


class OverviewCountsTests(unittest.TestCase):
    def test_repeated_and_partial_snapshots_across_windows(self):
        now = 2_000_000_000
        day = 86400
        enabled = json.dumps({"schema_version": 1, "weather_enabled": True,
                              "data_source": "libre", "companion_character": 0})
        disabled = json.dumps({"schema_version": 1, "weather_enabled": False,
                               "data_source": "demo"})
        with tempfile.TemporaryDirectory() as directory:
            app = build_demo(Path(directory) / "demo.db", 8081)
            with app.app_context():
                db = get_db()
                db.execute("UPDATE devices SET last_checkin_at=NULL")
                # Oldest first to ensure row order cannot affect window membership.
                for device_id, (age, snapshot) in enumerate([
                    (90 * day + 1, None),
                    (30 * day + 1, enabled),
                    (7 * day + 1, disabled),
                    (7 * day + 1, disabled),
                    (7 * day, enabled),
                    (0, enabled),
                ], start=1):
                    db.execute(
                        "UPDATE devices SET last_checkin_at=?,features_json=?,"
                        "firmware_version=?,detected_city=?,detected_country_code='GB' WHERE id=?",
                        (now - age, snapshot, f"v{device_id}", f"City{device_id}", device_id),
                    )
                data = overview(db, now)

        for key, total, on, off, missing in [
            ("7", 2, 2, 0, 0), ("30", 4, 2, 2, 0),
            ("90", 5, 3, 2, 0), ("all", 6, 3, 2, 1),
        ]:
            with self.subTest(window=key):
                window = data["breakdowns"][key]
                self.assertEqual(window["feature_denominator"], total)
                self.assertEqual(window["feature_counts"]["weather_enabled"],
                                 {"enabled": on, "known": on + off, "unknown": missing})
                self.assertEqual(window["feature_counts"]["timer_enabled"],
                                 {"enabled": 0, "known": 0, "unknown": total})
                sources = {"libre": on}
                characters = {"0": on}
                if off:
                    sources["demo"] = off
                    characters["unknown"] = off + missing
                if missing:
                    sources["unknown"] = missing
                self.assertEqual(window["source_counts"], sources)
                self.assertEqual(window["category_counts"],
                                 {"data_source": sources, "companion_character": characters})
                ids = range(7 - total, 7)
                self.assertEqual(window["version_counts"], {f"v{i}": 1 for i in ids})
                self.assertEqual(window["location_counts"], {f"City{i}, GB": 1 for i in ids})
        for field, expected in data["breakdowns"]["30"].items():
            self.assertEqual(data[field], expected)
