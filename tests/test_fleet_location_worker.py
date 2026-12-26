import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from fleet.sugarfleet.location_worker import LocationWorker


def location(city):
    return {"city": city, "region": "New York", "country_code": "US"}


@mock.patch("fleet.sugarfleet.location_worker.lookup_approximate_location")
class LocationWorkerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = os.path.join(directory.name, "fleet.db")
        self.db = sqlite3.connect(path)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE devices (
                id INTEGER PRIMARY KEY, detected_city TEXT DEFAULT 'Old',
                detected_region TEXT, detected_country_code TEXT,
                detected_location_checked_at INTEGER
            );
            INSERT INTO devices (id) VALUES (1), (2), (3), (4), (5), (6);
        """)
        # Drive the real queue one batch at a time without racing the daemon.
        with mock.patch("threading.Thread.start"):
            self.worker = LocationWorker(path, queue_size=4)

    def rows(self):
        return self.db.execute(
            "SELECT detected_city, detected_location_checked_at FROM devices ORDER BY id"
        ).fetchall()

    def test_only_adjacent_matches_already_waiting_share_a_lookup(self, lookup):
        worker = self.worker
        for i, address in enumerate(("a", "a", "b", "a"), 1):
            self.assertTrue(worker.submit(i, address, 100 + i))

        accepted = []

        def provider(address):
            if not accepted:
                accepted.append(worker.submit(2, address, 200))  # Already pending.
                accepted.append(worker.submit(5, address, 105))  # One free slot.
                accepted.append(worker.submit(6, address, 106))
            return location(f"{address}{lookup.call_count}")

        lookup.side_effect = provider
        worker._process_batch()
        self.assertEqual(accepted, [False, True, False])
        self.assertEqual(worker.pending, {5})
        self.assertEqual(worker.jobs.unfinished_tasks, 1)
        worker._process_batch()
        self.assertEqual(lookup.call_args_list, [
            mock.call("a"), mock.call("b"), mock.call("a"), mock.call("a")
        ])
        self.assertEqual(self.rows(), [
            ("a1", 101), ("a1", 102), ("b2", 103),
            ("a3", 104), ("a4", 105), ("Old", None),
        ])
        self.assertFalse(worker.pending)
        self.assertEqual(worker.jobs.unfinished_tasks, 0)

    def test_provider_failures_retry_until_the_circuit_opens(self, lookup):
        lookup.side_effect = [None, TimeoutError(), None, location("Unexpected")]
        for i in range(1, 5):
            self.assertTrue(self.worker.submit(i, "a", i))
        self.worker._process_batch()
        self.assertEqual(lookup.call_count, 3)
        self.assertEqual(self.rows()[:4], [("Old", i) for i in range(1, 5)])
        self.assertFalse(self.worker.submit(5, "a", 5))
        self.assertFalse(self.worker.pending)

    def test_failed_write_does_not_skip_or_supply_the_next_lookup(self, lookup):
        self.db.executescript("""
            CREATE TRIGGER fail_second BEFORE UPDATE ON devices WHEN OLD.id = 2
            BEGIN SELECT RAISE(FAIL, 'test write failure'); END;
        """)
        lookup.side_effect = [location("First"), location("Fresh")]
        for i in range(1, 4):
            self.assertTrue(self.worker.submit(i, "a", i))
        self.worker._process_batch()
        self.assertEqual(self.rows()[:3], [("First", 1), ("Old", None), ("Fresh", 3)])
        self.assertFalse(self.worker.pending)
        self.assertEqual(self.worker.jobs.unfinished_tasks, 0)
