#!/usr/bin/env python3
"""Run host unittest modules in isolated Python processes, from the repo root."""

import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from fnmatch import fnmatchcase
import os
from pathlib import Path
import re
import subprocess
import sys
from time import perf_counter


def discover(directory, pattern):
    # Follow unittest discovery into packages without importing tests in the parent.
    for path in sorted(directory.iterdir()):
        if path.is_dir() and (path / "__init__.py").is_file():
            yield from discover(path, pattern)
        elif (path.suffix == ".py" and path.name != "__init__.py"
              and path.is_file() and fnmatchcase(path.name, pattern)):
            yield path


def run_module(path, args):
    module = ".".join(path.relative_to(args.start_dir).with_suffix("").parts)
    # Keep the project's working directory for C++ includes and Node fixtures.
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(args.start_dir), env.get("PYTHONPATH"))))
    env["NO_COLOR"] = "1"
    command = [sys.executable, "-m", "unittest", "-v", module]
    if args.failfast:
        command.append("--failfast")
    start = perf_counter()
    result = subprocess.run(command, env=env, capture_output=True, text=True, errors="replace")
    return path, perf_counter() - start, result


def run_modules(paths, args):
    # Only submit work for available slots. Failfast drains already-running
    # modules, so their subprocesses finish cleanup and report any other failures.
    remaining = iter(paths)
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        pending = set()
        stopped = False
        while True:
            while not stopped and len(pending) < args.jobs:
                path = next(remaining, None)
                if path is None:
                    break
                pending.add(pool.submit(run_module, path, args))
            if not pending:
                return
            done, pending = wait(pending, return_when=FIRST_COMPLETED)
            for future in done:
                path, elapsed, result = future.result()
                if args.failfast and result.returncode:
                    stopped = True
                yield path, elapsed, result


def counts(result):
    # Count verbose successes directly. "Ran N tests" excludes setUpClass
    # skips and can include several failed subtests under a single test.
    successes = len(re.findall(r"^(?:.* \.\.\. )?(?:ok|expected failure)$", result.stderr, re.M))
    summaries = re.findall(r"^Ran \d+ tests? in .+\n\n(?:OK|FAILED)(?: \((.+)\))?$", result.stderr, re.M)
    fields = dict(re.findall(r"(?:^|, )([a-z ]+)=(\d+)", summaries[-1])) if summaries else {}
    skips = int(fields.get("skipped", 0))
    failures = sum(int(fields.get(key, 0)) for key in ("errors", "failures", "unexpected successes"))
    # Import errors and crashed processes may have no unittest summary.
    return successes, skips, max(1, failures) if result.returncode else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-s", "--start-dir", type=Path, default=Path("tests"))
    parser.add_argument("-p", "--pattern", default="test_*.py")
    cpus = getattr(os, "process_cpu_count", os.cpu_count)() or 1
    parser.add_argument("-j", "--jobs", type=int, default=cpus,
                        help="maximum concurrent modules (default: available CPUs)")
    parser.add_argument("-v", "--verbose", action="store_true", help="show successful module output too")
    parser.add_argument("-f", "--failfast", action="store_true",
                        help="stop on the first failure within each module and stop scheduling new modules")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    if not args.start_dir.is_dir():
        parser.error(f"not a directory: {args.start_dir}")
    start = perf_counter()
    paths = list(discover(args.start_dir, args.pattern))
    if not paths:
        parser.error(f"no modules matching {args.pattern} in {args.start_dir}")

    timings = []
    passed = skipped = failed = 0
    for path, elapsed, result in run_modules(paths, args):
        timings.append((elapsed, path))
        successes, skips, failures = counts(result)
        passed += successes
        skipped += skips
        failed += failures
        state = "FAIL" if result.returncode else ("SKIP" if skips and not successes else "PASS")
        print(f"{state} {elapsed:6.2f}s  {path}", flush=True)
        if args.verbose or result.returncode:
            print(result.stdout, end="", flush=True)
            print(result.stderr, end="", file=sys.stderr, flush=True)

    print("\nSlowest modules:")
    for elapsed, path in sorted(timings, reverse=True)[:5]:
        print(f"  {elapsed:6.2f}s  {path}")
    print(f"{len(timings)}/{len(paths)} modules in {perf_counter() - start:.2f}s wall time. "
          f"{passed} passed, {skipped} skipped, {failed} failed")
    return int(failed != 0)


if __name__ == "__main__":
    sys.exit(main())
