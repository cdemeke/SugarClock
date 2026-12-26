"""Isolate the effect of the two deadline adjustments after Wi-Fi returns."""

from pathlib import Path
import subprocess
import sys
import tempfile


def replay(root):
    sys.path.insert(0, str(root / "tests"))
    from test_long_uptime import LongUptimeTests

    class Recovery(LongUptimeTests):
        def build_and_run(self, tmp, main, *sources):
            # Retain the PR's 32-bit host setup, replacing its assertions about
            # prompt recovery with a measured delay from link restoration.
            setup, marker, _ = main.read_text().partition("    held_deadline_decides_the_same();")
            if not marker:
                raise ValueError("Expected the #300 long-uptime test driver")
            driver = Path(tmp) / "replay.cpp"
            driver.write_text(setup + r"""
    for (double days : {24.8, 25., 30., 40., 49.8, 60.}) {
        start();
        online = false;
        run(uint64_t(days * DAY), 10000);
        const unsigned before_reads = readings, before_checks = checkins;
        online = true;
        int read = -1, check = -1;
        for (int sec = 0; sec <= 26 * 86400; ++sec) {
            run(1000);
            if (read < 0 && readings > before_reads) read = sec;
            if (check < 0 && checkins > before_checks) check = sec;
            if (read >= 0 && check >= 0) break;
        }
        assert(read >= 0 && check >= 0);
        printf("%.1f days offline, read %d s, check-in %d s\n", days, read, check);
    }
}
""")
            print("With deadline adjustments", flush=True)
            super().build_and_run(tmp, driver, *sources)
            for filename in ("fleet_loop.inc", "http_loop.inc"):
                path = Path(tmp) / filename
                source = path.read_text()
                call = "scnet::hold_overdue("
                if source.count(call) != 1:
                    raise ValueError(f"Expected one deadline adjustment in {filename}")
                path.write_text("".join(line for line in source.splitlines(True) if call not in line))
            print("Without deadline adjustments", flush=True)
            super().build_and_run(tmp, driver, *sources)

    Recovery().test_readings_checkins_and_alarms_across_long_outages()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 performance/10wh/compare-uptime.py REVISION")
    with tempfile.TemporaryDirectory() as tmp:
        archive = subprocess.check_output(["git", "archive", sys.argv[1], "src", "include", "tests"])
        subprocess.run(["tar", "-xf", "-"], input=archive, cwd=tmp, check=True)
        replay(Path(tmp))
