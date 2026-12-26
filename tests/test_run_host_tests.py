"""Exercise the host runner through its CLI with isolated fixture modules."""

from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest


RUNNER = Path(__file__).resolve().parents[1] / "scripts/run_host_tests.py"


class HostRunnerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)

    def module(self, name, source):
        path = self.directory / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(textwrap.dedent(source), encoding="utf-8")

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(RUNNER), "--start-dir", str(self.directory), *args],
            capture_output=True, text=True, timeout=20,
        )

    def test_parallel_processes_overlap_and_filter_by_pattern(self):
        self.module("test_ignored.py", "raise AssertionError('wrong pattern')")
        self.module("package/__init__.py", "")
        # Each worker must see the other process before either one exits.
        for name in ("check_a.py", "package/check_b.py"):
            self.module(name, f"""
                import os, time, unittest
                from pathlib import Path

                class Parallel(unittest.TestCase):
                    def test_overlap(self):
                        root = Path({str(self.directory)!r})
                        (root / str(os.getpid())).touch()
                        deadline = time.monotonic() + 5
                        while len(list(root.glob("[0-9]*"))) < 2:
                            self.assertLess(time.monotonic(), deadline, "no second worker")
                            time.sleep(0.01)
            """)
        result = self.run_cli("--pattern", "check_*.py", "--jobs", "2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("2 passed, 0 skipped, 0 failed", result.stdout)
        self.assertNotIn("test_ignored", result.stdout)
        self.assertIn("wall time", result.stdout)
        slowest = result.stdout.split("Slowest modules:")[1]
        for name in ("check_a.py", "check_b.py"):
            self.assertIn(name, slowest)

    def test_verbose_includes_success_output_and_fixture_skips(self):
        self.module("test_mixed.py", """
            import unittest

            class Mixed(unittest.TestCase):
                def test_pass(self):
                    print("successful output")
                @unittest.skip("not installed")
                def test_skip(self):
                    pass

            class Skipped(unittest.TestCase):
                @classmethod
                def setUpClass(cls):
                    raise unittest.SkipTest("missing fixture")
                def test_never_runs(self):
                    self.fail()
        """)
        result = self.run_cli("-v")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("successful output", result.stdout)
        self.assertIn("missing fixture", result.stderr)
        self.assertIn("1 passed, 2 skipped, 0 failed", result.stdout)

    def test_failure_includes_both_streams_and_continues(self):
        self.module("test_a.py", """
            import sys, unittest

            class Broken(unittest.TestCase):
                def test_broken(self):
                    print("stdout marker")
                    print("stderr marker failures=99", file=sys.stderr)
                    self.fail("assertion marker")
        """)
        self.module("test_b.py", "raise RuntimeError('import marker')")
        self.module("test_c.py", "raise SystemExit(7)")
        result = self.run_cli("-j", "1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stdout marker", result.stdout)
        for message in ("stderr marker", "assertion marker", "import marker"):
            self.assertIn(message, result.stderr)
        self.assertIn("3 failed", result.stdout)

    def test_failfast_stops_within_module_and_before_next_module(self):
        self.module("test_a.py", """
            import unittest

            class FailFast(unittest.TestCase):
                def test_a(self):
                    self.fail("first failure")
                def test_b(self):
                    self.fail("second failure")
        """)
        self.module("test_b.py", "raise RuntimeError('unexpected import')")
        result = self.run_cli("-j", "1", "--failfast")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("first failure", result.stderr)
        self.assertNotIn("second failure", result.stderr)
        self.assertNotIn("unexpected import", result.stderr)
        self.assertIn("1/2 modules", result.stdout)

    def test_rejects_invalid_jobs_and_empty_discovery(self):
        for args in (("-j", "0"), ("--jobs", "-2"), ("--pattern", "missing*.py")):
            with self.subTest(args=args):
                self.assertEqual(self.run_cli(*args).returncode, 2)
