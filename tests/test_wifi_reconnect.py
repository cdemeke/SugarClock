import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]

# The core's own one-off retry hides the first drop since boot, so most tests
# spend it first and measure the second drop.
BOOT = ["boot", "run:60000"]
BOOT_AND_FIRST_DROP = BOOT + ["drop", "run:60000"]
WRAP = 2 ** 32

# Attempts after losing a router that is not on the air. NORMAL is the schedule
# from before the extra ones existed: 30 s after the drop, then every 25 s
# timeout + 30 s wait. LOOKS come every 15 s between them until the setup portal
# opens at 120 s.
NORMAL = [0, 30000, 85000, 140000, 195000, 250000, 305000]
LOOKS = [15000, 45000, 60000, 75000, 100000, 115000]


class WifiReconnectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.exe = str(pathlib.Path(cls.tmp.name) / "wifi-reconnect")
        subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror", "-Wno-error=format-truncation",
                        "-Itests/wifi_stubs", "-Iinclude", "-Isrc",
                        "tests/test_wifi_reconnect.cpp", "-o", cls.exe], cwd=ROOT, check=True)

    def simulate(self, *steps):
        """Run the steps and return the (ms, event, detail) log after the last mark."""
        out = subprocess.run([self.exe, *steps], check=True, stdout=subprocess.PIPE,
                             universal_newlines=True).stdout
        log = [(int(line.split()[0]), *(line.split() + [""])[1:3]) for line in out.splitlines()]
        marks = [i for i, entry in enumerate(log) if entry[1] == "mark"]
        return log[marks[-1] + 1:] if marks else log

    def times(self, log, event):
        return [entry[0] for entry in log if entry[1] == event]

    def assertTimes(self, actual, expected):
        self.assertEqual(len(actual), len(expected), (actual, expected))
        for got, want in zip(actual, expected):
            self.assertAlmostEqual(got, want, delta=1000, msg=(actual, expected))

    def test_reconnects_at_once_when_the_router_is_already_back(self):
        for drops in (0, 1, 2, 5):
            with self.subTest(earlier_drops=drops):
                log = self.simulate(*BOOT, *["drop", "run:60000"] * drops, "mark", "drop", "run:60000")
                self.assertTimes(self.times(log, "attempt"), [0])
                self.assertTimes(self.times(log, "connected"), [2500])

    def test_missing_router_is_looked_for_between_the_normal_retries(self):
        schedule = sorted(NORMAL + LOOKS)
        for outage, joined_by in ((5000, 15000), (15000, 15000), (29000, 30000), (60000, 60000),
                                  (81000, 85000), (114000, 115000), (118000, 140000), (300000, 305000)):
            with self.subTest(outage=outage):
                log = self.simulate(*BOOT_AND_FIRST_DROP, "mark", "router:0", "run:%d" % outage,
                                    "router:1", "run:60000")
                self.assertTimes(self.times(log, "attempt"), [ms for ms in schedule if ms <= joined_by])
                self.assertTimes(self.times(log, "connected"), [joined_by + 2500])

    def test_missing_router_after_a_power_cut(self):
        for outage in (10000, 30000, 60000, 110000):
            with self.subTest(outage=outage):
                log = self.simulate("router:0", "mark", "boot", "run:%d" % outage, "router:1", "run:60000")
                self.assertLess(self.times(log, "connected")[0], outage + 18000)
        log = self.simulate("router:0", "mark", "boot", "run:300000")
        self.assertTimes(self.times(log, "portal_up"), [120000])

    def test_only_a_missing_router_is_retried_early(self):
        # -1 joins but never gets an address. The rest are refusals by a router
        # that is on the air, including the ones a busy or steering mesh sends.
        for fault in (-1, 1, 2, 4, 5, 12, 15, 17, 23, 200, 202, 203, 204, 205):
            with self.subTest(fault=fault):
                log = self.simulate(*BOOT_AND_FIRST_DROP, "fault:%d" % fault, "mark", "drop", "run:300000")
                self.assertTimes(self.times(log, "attempt"), NORMAL[:-1])
                log = self.simulate("fault:%d" % fault, "mark", "boot", "run:110000")
                self.assertTimes(self.times(log, "attempt"), [1300, 56300])
        # The router comes back but refuses: the early retries stop at once.
        for outage in range(1000, 118000, 3000):
            with self.subTest(outage=outage):
                log = self.simulate(*BOOT_AND_FIRST_DROP, "router:0", "run:%d" % outage, "fault:202",
                                    "router:1", "mark", "run:300000")
                attempts = self.times(log, "attempt")
                self.assertGreaterEqual(min(b - a for a, b in zip(attempts, attempts[1:])), 25000)
                self.assertLessEqual(len(attempts), 6)

    def test_core_retry_that_found_the_router_is_not_cut_short(self):
        # After a power cut the core retries the first failure by itself. That
        # retry finds the router, and a slow join must be left to finish.
        log = self.simulate("router:0", "join:20000", "mark", "boot", "run:3000", "router:1", "run:30000")
        self.assertTimes(self.times(log, "attempt"), [1300])
        self.assertTimes(self.times(log, "connected"), [23800])

    def test_attempts_do_not_grow_once_the_portal_is_open(self):
        log = self.simulate(*BOOT_AND_FIRST_DROP, "mark", "router:0", "run:%d" % (6 * 3600000))
        attempts = self.times(log, "attempt")
        self.assertEqual(len([ms for ms in attempts if ms < 120000]), 9)
        after = [ms for ms in attempts if ms >= 120000]
        self.assertTimes(after[:1], [140000])
        self.assertGreaterEqual(min(b - a for a, b in zip(after, after[1:])), 55000)
        self.assertEqual(self.times(log, "portal_down"), [])

    def test_setup_portal_still_opens_after_two_minutes(self):
        log = self.simulate(*BOOT_AND_FIRST_DROP, "mark", "router:0", "run:300000")
        self.assertTimes(self.times(log, "portal_up")[:1], [120000])

    def test_flapping_link_is_not_retried_in_a_tight_loop(self):
        for up in (10, 5000, 29000):
            with self.subTest(up=up):
                log = self.simulate(*BOOT_AND_FIRST_DROP, "mark", "flap:%d" % up)
                attempts = self.times(log, "attempt")
                self.assertGreater(len(attempts), 50)
                self.assertGreaterEqual(min(b - a for a, b in zip(attempts, attempts[1:])), 30000 + up)
        log = self.simulate(*BOOT_AND_FIRST_DROP, "mark", "flap:31000")
        attempts = self.times(log, "attempt")
        self.assertGreaterEqual(min(b - a for a, b in zip(attempts, attempts[1:])), 30000)

    def test_millis_wraparound_changes_nothing(self):
        # Boot late enough that the 32-bit counter wraps at each point around the
        # connection, the drop (about 120 s after boot) and the retries.
        settled = ["boot", "run:60000", "drop", "run:60000", "mark", "router:0", "run:10000",
                   "router:1", "run:60000"]
        missing = ["boot", "run:60000", "drop", "run:60000", "mark", "router:0", "run:200000"]
        brief = ["boot", "run:60000", "drop", "run:12500", "mark", "drop", "run:60000"]
        for steps, last in ((settled, 190000), (missing, 320000), (brief, 190000)):
            expected = self.simulate("clock:100", *steps)
            for before_wrap in [*range(1000, last, 3000), 119990, 120000, 120010, 72490, 72500, 72510]:
                with self.subTest(steps=steps, before_wrap=before_wrap):
                    log = self.simulate("clock:%d" % (WRAP - before_wrap), *steps)
                    self.assertEqual([entry[1:] for entry in log], [entry[1:] for entry in expected])
                    # A drop at exactly millis() == 0 counts from the next 10 ms step
                    self.assertLessEqual(max(abs(a[0] - b[0]) for a, b in zip(log, expected)), 10)
        self.assertTimes(self.times(expected, "attempt"), [30000])

    def test_drop_soon_after_boot_is_not_mistaken_for_a_settled_link(self):
        log = self.simulate("clock:0", "boot", "run:5000", "drop", "run:5000", "mark", "drop", "run:60000")
        self.assertTimes(self.times(log, "attempt"), [30000])

    def test_no_reconnect_while_a_phone_is_on_the_setup_portal(self):
        # The clock joins, then drops again during the 10 s the portal stays up,
        # with a phone still on it: nothing until the usual wait is over.
        log = self.simulate(*BOOT_AND_FIRST_DROP, "router:0", "run:130000", "router:1", "run:15000",
                            "phone:1", "mark", "drop", "run:60000")
        self.assertTimes(self.times(log, "portal_down"), [7500])
        self.assertTimes(self.times(log, "attempt"), [30000])

        # A phone that joins mid-outage stops the retries until it leaves.
        log = self.simulate(*BOOT_AND_FIRST_DROP, "router:0", "run:125000", "phone:1", "mark",
                            "run:300000", "phone:0", "run:1000")
        self.assertTimes(self.times(log, "attempt"), [300000])

    def test_phone_on_the_setup_portal_is_never_disturbed(self):
        # The router stays away and a phone uses the portal for five minutes. No
        # join may start or carry on, however the retries line up with the portal
        # opening, and the clock tries again as soon as the phone leaves.
        # A look can still be running as the portal opens, all the more if finding
        # nothing takes the driver longer than usual.
        for slow in (2500, 6000, 12000):
            waiting = 0
            for start in (BOOT_AND_FIRST_DROP + ["router:0", "mark"], ["router:0", "mark", "boot", "run:2000"]):
                for lead in range(1000, 16000, 1000):
                    for arrives in (100, 1000, 5000, 15000, 30000, 70000):
                        with self.subTest(slow=slow, start=start, lead=lead, arrives=arrives):
                            # A failed trial after <lead> ms moves the retries, not the portal
                            shift = ["slow:%d" % slow, "run:%d" % lead, "trial:Missing", "run:%d" % (120100 - lead)]
                            log = self.simulate(*start, *shift, "run:%d" % arrives, "phone:1", "mark",
                                                "run:300000", "phone:0", "run:1000")
                            self.assertEqual(self.times(log, "phone_kicked"), [])
                            self.assertEqual(self.times(log, "portal_down"), [])
                            self.assertTimes(self.times(log, "attempt"), [300000])
                            # A normal attempt under way ends in the first pass after the phone joins
                            self.assertIn(self.times(log, "join_stopped"), ([], [10]))
                            waiting += len(self.times(log, "join_stopped"))
            self.assertGreater(waiting, 0)

    def test_slow_look_ends_as_the_portal_opens(self):
        for slow in (6000, 12000):
            with self.subTest(slow=slow):
                log = self.simulate(*BOOT_AND_FIRST_DROP, "slow:%d" % slow, "mark", "router:0", "run:300000")
                opened = self.times(log, "portal_up")
                self.assertTimes(opened, [120000])
                # A 12 s look at 75 s also makes way for the normal attempt at 85 s
                self.assertTimes(self.times(log, "join_stopped"), [85000] * (slow == 12000) + opened)
                self.assertTimes([ms for ms in self.times(log, "attempt") if ms > 119000], NORMAL[3:-1])

    def test_slow_look_never_delays_a_normal_attempt(self):
        # A look has 1 s left before the normal attempt at 55 s after this boot, or
        # 10 s before the one at 85 s after a drop. The times match #153's.
        for clock in ([], ["clock:%d" % (WRAP - 50000)]):
            log = self.simulate(*clock, "router:0", "slow:12000", "mark", "boot", "run:240000")
            begins = self.times(log, "attempt")
            for normal in (1400, 56400, 111400, 166400, 221500):
                self.assertTrue(any(abs(ms - normal) <= 150 for ms in begins), (normal, begins))
        for clock in ([], ["clock:%d" % (WRAP - 120000 - 80000)]):
            # A look still joining makes way too, and the normal attempt joins.
            log = self.simulate(*clock, *BOOT_AND_FIRST_DROP, "mark", "router:0", "run:74000", "router:1",
                                "join:12000", "run:40000")
            self.assertTimes(self.times(log, "attempt")[-2:], [75000, 85000])
            self.assertTimes(self.times(log, "connected"), [97000])
            # One that has joined and waits for an address does not.
            log = self.simulate(*clock, *BOOT_AND_FIRST_DROP, "mark", "router:0", "run:74000", "router:1",
                                "fault:-1", "run:20000")
            self.assertEqual(self.times(log, "join_stopped"), [])

    def test_late_result_of_the_attempt_before_does_not_end_a_new_one(self):
        # The driver reports from another task, so "not found" can arrive just
        # after the next attempt has started. That attempt finds the router and
        # joins slowly; dropping it would start another.
        look = ["run:14000", "router:1", "join:14000", "run:1100"]
        normal = ["run:29000", "router:1", "join:20000", "run:1100"]
        for steps, begins, ends in ((look, [0, 15000], 29000), (normal, [0, 15000, 30000], 50000)):
            # The last case reports while the attempt is being set up
            for late in (["run:0", "late"], ["run:100", "late"], ["run:300", "late"], None):
                with self.subTest(begins=begins, late=late):
                    steps_late = steps + late if late else steps[:-1] + ["late_start"] + steps[-1:]
                    log = self.simulate(*BOOT_AND_FIRST_DROP, "mark", "router:0", *steps_late, "run:60000")
                    self.assertTimes(self.times(log, "attempt"), begins)
                    self.assertTimes(self.times(log, "connected"), [ends])

    def test_looks_wait_while_a_phone_uses_or_searches_for_bluetooth(self):
        for user in ("bluetooth", "pairing"):
            with self.subTest(user=user):
                log = self.simulate(*BOOT_AND_FIRST_DROP, user + ":1", "mark", "router:0", "run:300000")
                self.assertTimes(self.times(log, "attempt"), NORMAL[:-1])
                # They stop when it starts and carry on 15 s after it ends.
                log = self.simulate(*BOOT_AND_FIRST_DROP, "mark", "router:0", "run:42000", user + ":1",
                                    "run:21000", user + ":0", "run:17000")
                self.assertTimes(self.times(log, "attempt"), [0, 15000, 30000, 78000])

    def test_only_a_look_gives_way_to_a_phone(self):
        for user in ("bluetooth", "pairing"):
            with self.subTest(user=user):
                # A look at 15 s or 45 s ends at once, so the phone can scan, and the
                # normal attempts still come at 30 s and 85 s.
                for at, tried in ((15500, [0, 15000, 30000, 85000]),
                                  (45500, [0, 15000, 30000, 45000, 85000])):
                    log = self.simulate(*BOOT_AND_FIRST_DROP, "mark", "router:0", "run:%d" % at,
                                        user + ":1", "run:20", "scan", "run:2000", "networks", "run:71000")
                    self.assertTimes(self.times(log, "join_stopped")[:1], [at])
                    self.assertEqual([entry[1:] for entry in log if entry[1].startswith(("scan", "networks"))],
                                     [("scan", ""), ("networks", "1")])
                    self.assertTimes(self.times(log, "attempt")[:len(tried)], tried)
                # So does a look during which the attempt before reported late, while a
                # normal attempt still carries on.
                for at, ended in ((15100, [16100]), (30100, [])):
                    log = self.simulate(*BOOT_AND_FIRST_DROP, "mark", "router:0", "run:%d" % at, "late",
                                        "run:1000", user + ":1", "run:5000")
                    self.assertTimes(self.times(log, "join_stopped"), ended)
                # Looks carry on 15 s after the phone leaves, also after one was ended.
                log = self.simulate(*BOOT_AND_FIRST_DROP, "mark", "router:0", "run:60500", user + ":1",
                                    "run:1500", user + ":0", "run:25000")
                self.assertTimes(self.times(log, "attempt"), [0, 15000, 30000, 45000, 60000, 77000, 85000])
                # A look that has joined and waits for an address is left alone.
                log = self.simulate(*BOOT_AND_FIRST_DROP, "mark", "router:0", "run:14000", "router:1",
                                    "fault:-1", "run:4000", user + ":1", "run:7000")
                self.assertEqual(self.times(log, "join_stopped"), [])
                # So is one the router refused: it is on the air, so no more looks.
                log = self.simulate(*BOOT_AND_FIRST_DROP, "mark", "router:0", "run:14000", "router:1",
                                    "fault:202", "run:4000", user + ":1", "run:3000", user + ":0", "run:17500")
                self.assertEqual(self.times(log, "join_stopped"), [])
                self.assertTimes(self.times(log, "attempt"), [0, 15000])
                # So are a normal attempt, the immediate one after a drop, and the core's own.
                log = self.simulate(*BOOT_AND_FIRST_DROP, "mark", "router:0", "run:30500", user + ":1", "run:9000")
                self.assertEqual(self.times(log, "join_stopped"), [])
                log = self.simulate(*BOOT_AND_FIRST_DROP, user + ":1", "mark", "drop", "run:9000")
                self.assertEqual(self.times(log, "join_stopped"), [])
                self.assertTimes(self.times(log, "connected"), [2500])
                log = self.simulate("router:0", "mark", "boot", "run:4500", user + ":1", "run:9000")
                self.assertEqual(self.times(log, "join_stopped"), [])

    def test_look_that_cannot_start_does_not_move_the_normal_retries(self):
        # Every attempt after the immediate one gives up. A normal one then waits
        # its 30 s again. A look must not: neither restart that wait nor, during
        # a normal attempt's 25 s timeout, bring the next one forward.
        for wraps_at in (None, 16000, 40000, 50000):
            clock = [] if wraps_at is None else ["clock:%d" % (WRAP - 120000 - wraps_at)]
            with self.subTest(wraps_at=wraps_at):
                log = self.simulate(*clock, *BOOT_AND_FIRST_DROP, "mark", "router:0", "drop",
                                    "run:5000", "give_up:1", "run:100000")
                self.assertTimes(self.times(log, "attempt"), [0, 15000, 30000, 60000, 90000])
                log = self.simulate(*clock, *BOOT_AND_FIRST_DROP, "mark", "router:0", "drop",
                                    "run:35000", "give_up:1", "run:15000", "give_up:0", "run:60000")
                self.assertTimes(self.times(log, "attempt"), [0, 15000, 30000, 45000, 85000, 100000])

    def test_looks_stop_when_the_portal_is_due_even_if_it_stays_closed(self):
        # Otherwise looks could go on for good and keep #122's portal shut.
        for clock in ([], ["clock:%d" % (WRAP - 120000 - 110000)]):
            log = self.simulate(*clock, *BOOT_AND_FIRST_DROP, "hold_portal:1", "mark", "router:0", "drop", "run:300000")
            self.assertTimes(self.times(log, "attempt"), sorted(NORMAL[:-1] + LOOKS))

    def test_phone_can_reconnect_after_its_bluetooth_link_drops(self):
        # Phones reconnect by themselves, so a look must not start the moment one
        # goes away, also when that happens again and again.
        for away in (1000, 5000, 12000):
            with self.subTest(away=away):
                blink = ["bluetooth:0", "run:%d" % away, "bluetooth:1", "run:2000"]
                log = self.simulate(*BOOT_AND_FIRST_DROP, "bluetooth:1", "mark", "router:0", "run:33000",
                                    *blink * 3, "run:60000")
                self.assertTimes([ms for ms in self.times(log, "attempt") if ms < 100000], [0, 30000, 85000])

    def test_scans_during_an_outage_finish_with_a_list(self):
        for at in range(38000, 45000, 500):                 # up to the look at 45 s
            with self.subTest(at=at):
                log = self.simulate(*BOOT_AND_FIRST_DROP, "mark", "router:0", "run:%d" % at, "scan",
                                    "run:2000", "networks", "run:20000")
                self.assertEqual([entry[1:] for entry in log if entry[1].startswith(("scan", "networks"))],
                                 [("scan", ""), ("networks", "1")])
                self.assertGreater(len([ms for ms in self.times(log, "attempt") if ms >= 45000]), 0)

    def test_trial_connections_keep_their_own_timing(self):
        def attempts(log):
            return [(entry[0], entry[2]) for entry in log if entry[1] == "attempt"]

        # The home router vanishes during a trial: only the trial runs until it
        # ends, then the saved network is looked for between its normal retries.
        looked_for = [0, 12000, 27000, 42000, 57000, 67000, 82000, 97000]
        log = self.simulate(*BOOT_AND_FIRST_DROP, "mark", "trial:Missing", "run:3000", "router:0",
                            "run:100000")
        self.assertEqual([ssid for _, ssid in attempts(log)], ["Missing"] + ["HomeNet"] * 7)
        self.assertTimes([ms for ms, _ in attempts(log)], looked_for)

        # The same when the trial interrupts the immediate attempt.
        log = self.simulate(*BOOT_AND_FIRST_DROP, "router:0", "run:1000", "mark", "trial:Missing",
                            "run:100000")
        self.assertEqual([ssid for _, ssid in attempts(log)], ["Missing"] + ["HomeNet"] * 7)
        self.assertTimes([ms for ms, _ in attempts(log)], looked_for)

        # A network joined by trial counts as settled only once it has been up.
        for up, wait in ((5000, 30000), (60000, 0)):
            log = self.simulate(*BOOT_AND_FIRST_DROP, "trial:NewNet", "run:%d" % (2500 + up), "mark",
                                "drop", "run:60000")
            self.assertEqual([ssid for _, ssid in attempts(log)], ["NewNet"])
            self.assertTimes([ms for ms, _ in attempts(log)], [wait])

    def test_scan_in_progress_is_left_to_finish(self):
        log = self.simulate(*BOOT_AND_FIRST_DROP, "mark", "scan", "drop", "run:60000")
        self.assertTimes(self.times(log, "attempt"), [30000])

    def test_nothing_to_reconnect_without_saved_wifi(self):
        log = self.simulate(*BOOT_AND_FIRST_DROP, "forget", "mark", "drop", "run:300000")
        self.assertEqual(self.times(log, "attempt"), [])
        self.assertTimes(self.times(log, "portal_up"), [0])


if __name__ == "__main__":
    unittest.main()
