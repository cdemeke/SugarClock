"""Time complete local simulator passes with synthetic replies and real atomic saves."""

import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import stat
import statistics
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch


def benchmark(revision, folder):
    source = subprocess.check_output(["git", "show", revision + ":fleet/simulator.py"])
    script = folder / "simulator.py"
    script.write_bytes(source)
    simulator = runpy.run_path(str(script))
    replace = os.replace

    def save(src, dest):
        nonlocal saves, written
        saves += 1
        written += os.stat(src).st_size
        replace(src, dest)

    def reply(url, path, credential, payload):
        return {"commands": [], "next_checkin_seconds": 300}

    main = simulator["main"]
    for count in (3, 100, 1000):
        state = folder / f"clocks-{count}.json"
        args = [str(script), "--once", "--count", str(count), "--state", str(state)]
        durations = []
        for _ in range(3):
            saves = written = 0
            with patch.object(sys, "argv", args), patch.object(os, "replace", save), \
                    patch.dict(main.__globals__, api=reply), contextlib.redirect_stdout(io.StringIO()):
                start = time.perf_counter()
                main()
                durations.append((time.perf_counter() - start) * 1000)
            clocks = json.loads(state.read_text())["clocks"]
            assert len(clocks) == count and saves == count + 1
            assert all(c["registered"] and not c["failures"] for c in clocks)
            assert stat.S_IMODE(state.stat().st_mode) == 0o600
        print(revision[:8], count, "clocks", round(statistics.median(durations), 2),
              "ms median", saves, "saves", written, "bytes on final pass", flush=True)


if __name__ == "__main__":
    for commit in sys.argv[1:] or ["72a761a9357b6cd59a65ee1af6df4e55e3f84a02",
                                  "ce06ad5925eb90ca92cad00efbeeb8e0f4cb9ace"]:
        with tempfile.TemporaryDirectory() as directory:
            benchmark(commit, Path(directory))
