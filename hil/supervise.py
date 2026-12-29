"""Run a fixed source snapshot in the current Mac login session."""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import LOCAL, BenchError
from .monitor import new_run, preflight, reserve


def launch(device, args, *, scenario_name="baseline"):
    if sys.platform != "darwin":
        raise BenchError("Supervised monitoring requires macOS")
    if args.resume or not (
        10 <= args.interval <= 600 and args.interval <= args.duration <= 172800
    ):
        raise BenchError("Start a new run with 10s–10m sampling, up to 48h")
    observer, _ = preflight(device)
    run = new_run()
    root = Path(__file__).resolve().parents[1]
    runtime = LOCAL / "jobs" / run
    runtime.mkdir(parents=True)
    for pattern in (
        "hil/*.py",
        "fleet/__init__.py",
        "fleet/client.py",
        "scripts/prepare_ble_migration.py",
    ):
        for src in root.glob(pattern):
            dest = runtime / src.relative_to(root)
            dest.parent.mkdir(exist_ok=True)
            shutil.copyfile(src, dest)
    reserve(device, args, run, observer, scenario_name=scenario_name)
    child = subprocess.Popen(
        [
            sys.executable,
            "-P",
            "-m",
            "hil.supervise",
            device.name,
            run,
            str(args.duration),
            str(args.interval),
        ],
        cwd=runtime,
        env={**os.environ, "PYTHONPATH": str(runtime), "HIL_HOME": str(LOCAL)},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    print(
        "Submitted",
        run,
        "supervisor",
        child.pid,
        "Check hil monitor status for the first heartbeat.",
    )
    return run


def supervise(device, run, duration, interval):
    # A detached parent owns the idle sleep assertion and retries abnormal exits.
    # Give the submitting CLI time to release its exclusive device lock.
    from .evidence import atomic

    time.sleep(1)
    command = [
        sys.executable,
        "-P",
        "-m",
        "hil",
        "monitor",
        "--device",
        device,
        "--duration",
        duration + "s",
        "--interval",
        interval + "s",
        "--resume",
        run,
    ]
    deadline = time.time() + int(duration) + 120
    while time.time() < deadline:
        result = subprocess.run(["/usr/bin/caffeinate", "-i", *command], check=False)
        if result.returncode == 0:
            return
        atomic(
            Path.cwd() / "failure.json",
            {"at": int(time.time()), "exit": result.returncode},
        )
        time.sleep(30)


if __name__ == "__main__":
    supervise(*sys.argv[1:])
