"""Replay registered simulator visits with synthetic replies and real local checkpoints."""

import importlib.util
import os
from pathlib import Path
from statistics import median
import sys
import tempfile
import threading
import time
from unittest.mock import patch


def trial(root, workers, path):
    spec = importlib.util.spec_from_file_location("simulator", Path(root) / "fleet/simulator.py")
    sim = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sim)
    count = 64
    clocks = [dict(sim.new_clock(i), registered=True) for i in range(count)]
    ids = [clock["installation_id"] for clock in clocks]
    sim.save_state(path, clocks)
    lock = threading.Lock()
    active = peak = calls = 0

    def answer(url, endpoint, credential, payload):
        nonlocal active, peak, calls
        assert endpoint == "/device/v1/check-in"
        with lock:
            calls += 1
            active += 1
            peak = max(active, peak)
        time.sleep(0.050)
        with lock:
            active -= 1
        return dict(commands=[], next_checkin_seconds=300)

    args = ["simulator", "--once", "--count", str(count), "--state", path]
    if workers:
        args += ["--workers", str(workers)]
    with patch.object(sim, "api", answer), patch.object(sys, "argv", args), \
            patch.object(sim, "write_snapshot", wraps=sim.write_snapshot) as save:
        start = time.perf_counter()
        sim.main()
        elapsed = 1000 * (time.perf_counter() - start)
        assert save.call_count == count + 1
    data = sim.load_state(path, 0)
    assert [clock["installation_id"] for clock in data] == ids
    assert all(c["registered"] and c["failures"] == 0 and "next_checkin_at" in c for c in data)
    assert os.stat(path).st_mode & 0o777 == 0o600
    assert calls == count and peak == (workers or 1)
    return elapsed


if __name__ == "__main__":
    before, after = sys.argv[1:]
    with tempfile.TemporaryDirectory() as directory:
        for tree, jobs in [(before, None), (after, 16)]:
            timings = [trial(tree, jobs, directory + "/state.json") for _ in range(3)]
            print(tree, jobs or 1, "workers, median ms", round(median(timings), 1))
