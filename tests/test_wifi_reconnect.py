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

    def test_failed_first_attempt_does_not_delay_the_usual_retries(self):
        # 30 s after the drop, then every 25 s timeout + 30 s wait: the schedule
        # from before the immediate attempt existed.
        usual = [30000, 85000, 140000, 195000, 250000, 305000]
        for outage, reconnect_attempt in ((5000, 1), (10000, 1), (29000, 1), (60000, 2), (300000, 6)):
            with self.subTest(outage=outage):
                log = self.simulate(*BOOT_AND_FIRST_DROP, "mark", "router:0", "run:%d" % outage,
                                    "router:1", "run:60000")
                self.assertTimes(self.times(log, "attempt"), [0] + usual[:reconnect_attempt])
                self.assertTimes(self.times(log, "connected"), [usual[reconnect_attempt - 1] + 2500])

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
        brief = ["boot", "run:60000", "drop", "run:12500", "mark", "drop", "run:60000"]
        for steps in (settled, brief):
            expected = self.simulate("clock:100", *steps)
            for before_wrap in [*range(1000, 190000, 3000), 119990, 120000, 120010, 72490, 72500, 72510]:
                with self.subTest(steps=steps, before_wrap=before_wrap):
                    self.assertEqual(self.simulate("clock:%d" % (WRAP - before_wrap), *steps), expected)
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

    def test_trial_connections_keep_their_own_timing(self):
        def attempts(log):
            return [(entry[0], entry[2]) for entry in log if entry[1] == "attempt"]

        # The home router vanishes during a trial: only the trial runs, then the
        # saved network is tried once and gets the full wait after that.
        log = self.simulate(*BOOT_AND_FIRST_DROP, "mark", "trial:Missing", "run:3000", "router:0",
                            "run:100000")
        self.assertEqual([ssid for _, ssid in attempts(log)], ["Missing", "HomeNet", "HomeNet"])
        self.assertTimes([ms for ms, _ in attempts(log)], [0, 12000, 67000])

        # The same when the trial interrupts the immediate attempt.
        log = self.simulate(*BOOT_AND_FIRST_DROP, "router:0", "run:1000", "mark", "trial:Missing",
                            "run:100000")
        self.assertEqual([ssid for _, ssid in attempts(log)], ["Missing", "HomeNet", "HomeNet"])
        self.assertTimes([ms for ms, _ in attempts(log)], [0, 12000, 67000])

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
