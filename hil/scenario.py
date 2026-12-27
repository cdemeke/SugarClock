"""Bounded provider-outage exercise. All device writes live inside Transaction."""

import secrets
import signal
import socket
import time
from datetime import datetime

from . import LOCAL, BenchError, flash
from .evidence import append, atomic, directory, load, report, samples, stamp
from .monitor import new_run, preflight
from .observations import Timeline
from .restoration import Transaction, eligible
from .synthetic import Origin


def synthetic_digits(frame, value):
    # Default 5x7 digit columns, y=0, six-pixel advance. Check the blank cells too.
    glyphs = {"1": (0, 0x42, 0x7F, 0x40, 0), "2": (0x72, 0x49, 0x49, 0x49, 0x46)}
    if value not in (111, 112):
        return False
    columns = [col for digit in str(value) for col in (*glyphs[digit], 0)]
    for x, mask in enumerate(columns, 4):
        for y in range(8):
            i = 3 * (y * 32 + x)
            if any(frame.rgb[i : i + 3]) != bool(mask & (1 << y)):
                return False
    return True


def authorized(device, confirm, action):
    if device.role == "ai-stable":
        raise BenchError("Refusing to run synthetic scenarios on AI Stable.")
    if confirm != device.installation_id:
        raise BenchError(
            "Requires explicit approval and the AI Dev installation ID"
        )
    # Recovery still owns the device lock and needs an approved, bound
    # journal. Allow any enrolled AI Dev clock to recover its own journal.
    if action == "recover":
        if device.role == "ai-dev" or (device.name == "clock-a" and device.local_only):
            return
        raise BenchError("Recovery requires an enrolled AI Dev clock")
    if device.name != "clock-a" or not device.local_only:
        raise BenchError(
            "Requires explicit approval and the local-only clock-a installation ID"
        )
    pointer = LOCAL / "monitor.json"
    if pointer.exists():
        folder = directory(load(pointer)["run"])
        baseline = load(folder / "run.json")
        if baseline["state"] == "running":
            raise BenchError("Baseline still running")
    else:
        baseline = {}
    if (
        baseline.get("state") != "complete"
        or baseline.get("identity") != flash.binding(device)
        or baseline.get("scenario") != "baseline"
        or not baseline.get("firmware")
        or baseline.get("count", 0) * baseline.get("interval_s", 0) < 86400 - 600
        or baseline["deadline"] - datetime.fromisoformat(baseline["start"]).timestamp()
        < 86400
        or time.time() < baseline["deadline"]
    ):
        raise BenchError("Complete a 24-hour baseline on this installation first")
    observed = sum(
        row.get("lan") == "ok"
        and row.get("uptime_s") is not None
        and row.get("failures") is not None
        for row in samples(folder)
    )
    if observed * baseline["interval_s"] < 86400 - 600:
        raise BenchError("Insufficient verified telemetry for the baseline")


def local_address(peer):
    # UDP connect selects the route without sending a datagram.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect((peer, 443))
        return sock.getsockname()[0]


class Exercise:
    def __init__(self, observer, origin, folder, meta, timer=time):
        self.observer, self.origin, self.folder, self.meta, self.timer = (
            observer,
            origin,
            folder,
            meta,
            timer,
        )
        observer.poll_fleet = False
        self.poll = observer.cfg["poll_s"]
        self.timeline = Timeline(5)
        self.frames = 0
        self.checks = meta["assertions"]

    def capture(self, row):
        frame = self.observer.visual().capture()
        row["boot"] = frame.epoch
        if self.frames < 80:
            path = self.folder / f"frame-{self.frames}.png"
            frame.render(path)
            self.frames += 1
            row["frame"] = path.name
        return frame

    def log(self, row):
        previous = self.timeline.previous
        crossing = previous and (
            previous["phase"] == "before" or row["phase"] == "restored"
        )
        row["events"] = self.timeline.observe(row, configuration_wait=crossing)
        append(self.folder, row)
        if any(e["event"] in ("reset", "monitor_gap") for e in row["events"]):
            raise BenchError("Reset or monitoring gap during scenario")
        if (
            row["lan"] != "ok"
            or row["uptime_s"] is None
            or row["ota"] != "idle"
            or row.get("request_pending")
            or row.get("pending_verification")
        ):
            raise BenchError("Lost verified LAN, uptime or idle OTA state")

    def boundary(self, phase):
        row = self.observer.sample(int(self.timer.time()))
        row["phase"] = phase
        if row["lan"] == "ok":
            self.capture(row)
        self.log(row)

    def phase(self, name, limit, expected=None):
        self.checks[name] = False
        start = self.timer.monotonic()
        fresh = False
        last_failure = -1
        saw_stale = False
        while self.timer.monotonic() - start < limit:
            row = self.observer.sample(int(self.timer.time()), expected)
            row["phase"] = name
            elapsed = self.timer.monotonic() - start
            row["elapsed_s"] = round(elapsed, 3)
            done = False
            if row["lan"] == "ok":
                failures = row["failures"]
                if expected is None:
                    if (
                        failures is not None
                        and 5 <= failures < 10
                        and row["http"] == 503
                    ):
                        # Other user modes retain their screen with stale coloring.
                        stale_modes = ("STALE", "NET_LIMITED")
                        if row.get("mode") not in ("GLUCOSE", "AMBIENT_CREATURE"):
                            stale_modes += ("GLUCOSE",)
                        if row["screen"] in stale_modes and row["stale"] is True:
                            saw_stale = True
                    if failures != last_failure:
                        last_failure = failures
                        if failures in (1, 5):
                            self.capture(row)
                    if (
                        failures is not None
                        and saw_stale
                        and failures >= 10
                        and row["http"] == 503
                        and self.origin.requests >= 10
                        and row["screen"] in ("NO_DATA", "NET_LIMITED")
                    ):
                        frame = self.capture(row)
                        done = any(frame.rgb) and not synthetic_digits(frame, 111)
                elif (
                    self.origin.requests
                    and row.get("synthetic_match")
                    and row["valid"]
                    and failures == 0
                    and row["http"] == 200
                    and row["stale"] is False
                    and row["age_s"] <= min(self.poll, 30)
                ):
                    if not fresh and name == "recovered":
                        self.meta["fresh_recovery_s"] = round(elapsed, 3)
                    fresh = True
                    if row["screen"] == "GLUCOSE":
                        frame = self.capture(row)
                        done = synthetic_digits(frame, expected)
                        if done and name == "recovered":
                            self.meta["display_recovery_s"] = round(
                                self.timer.monotonic() - start, 3
                            )
            self.log(row)
            if done and self.timer.monotonic() - start <= limit:
                self.checks[name] = True
                return
            self.timer.sleep(5)
        raise BenchError(f"Timed out verifying {name}")

    def exercise(self):
        # The generic worker starts at max(15, poll) and times out at 10s.
        # Allow two extra turns for radio arbitration and sampling.
        self.phase("healthy", 2 * self.poll + 30, 111)
        self.origin.select("outage")
        self.phase("outage", 12 * self.poll + 30)
        self.origin.select("recovered")
        self.meta["provider_restored"] = stamp(self.timer.time())
        self.phase("recovered", 2 * self.poll + 30, 112)


def execute(observer, origin, tx, folder, meta, timer=time):
    run = Exercise(observer, origin, folder, meta, timer)
    atomic(folder / "run.json", meta)
    try:
        if (
            origin.plans["healthy"] != [{"value": 111}]
            or origin.plans["recovered"] != [{"value": 112}]
            or origin.plans["outage"] != [{"status": 503}]
        ):
            raise BenchError("Unsupported provider-outage script")
        origin.select("healthy")
        run.boundary("before")
        with tx.switch(origin, meta["run"]):
            run.exercise()
        run.boundary("restored")
        meta["state"] = "passed"
    except (Exception, KeyboardInterrupt) as error:
        meta["state"] = "failed"
        meta["failure"] = (
            str(error) if isinstance(error, BenchError) else type(error).__name__
        )
        raise
    finally:
        origin.close()
        meta["end"] = stamp(timer.time())
        meta["restoration"] = tx.result
        meta["assertions"]["configuration_restored"] = tx.result != "unverified"
        atomic(folder / "run.json", meta)
        report(folder)


def interrupted(*_):
    raise KeyboardInterrupt


def scenario(device, args):
    authorized(device, args.approve_installation, args.action)
    journal = LOCAL / f"{device.name}-provider.json"
    if args.action == "run" and (
        journal.exists() or (LOCAL / f"{device.name}-restore.txt").exists()
    ):
        raise BenchError("Unresolved restoration marker")
    if args.action == "recover":
        try:
            pending = load(journal)
            folder = directory(pending["run"])
            meta = load(folder / "run.json")
        except (OSError, ValueError, KeyError, TypeError):
            raise BenchError(
                "Missing or invalid provider journal or run metadata"
            ) from None
        if (
            not isinstance(meta, dict)
            or pending.get("identity") != flash.binding(device)
            or not pending.get("firmware")
            or meta.get("run") != pending["run"]
            or meta.get("identity") != flash.binding(device)
            or meta.get("firmware") != pending["firmware"]
            or meta.get("state") not in ("running", "failed")
            or meta.get("scenario") not in ("provider-outage", "ai-dev-stress")
            or not isinstance(meta.get("assertions"), dict)
        ):
            raise BenchError("Invalid scenario binding")
        observer, _ = preflight(
            device, restoring=True, expected_firmware=pending["firmware"]
        )
        Transaction(observer, journal).restore()
        meta.update(state="interrupted", restoration="verified", end=stamp(time.time()))
        meta["assertions"]["configuration_restored"] = True
        atomic(folder / "run.json", meta)
        print(report(folder))
        return
    port = getattr(args, "port", 443)
    if type(port) is not int or not 1 <= port <= 65535:
        raise BenchError("Invalid port")
    observer, cfg = preflight(device)
    tx = Transaction(observer, journal)
    eligible(cfg)
    run = new_run()
    folder = directory(run)
    peer = observer.clock.ip
    origin = Origin(local_address(peer), peer, port, "/hil/" + secrets.token_hex(16))
    folder.mkdir(parents=True)
    meta = {
        "run": run,
        "scenario": "provider-outage",
        "identity": flash.binding(device),
        "firmware": observer.firmware,
        "start": stamp(time.time()),
        "state": "running",
        "parameters": {
            **observer.cfg,
            "source": 0,
            "port": port,
            "fault": 503,
            "failure_target": 10,
        },
        "assertions": {},
        "restoration": "pending",
    }
    print("Scenario", run, flush=True)
    signal.signal(signal.SIGHUP, interrupted)
    signal.signal(signal.SIGTERM, interrupted)
    try:
        execute(observer, origin, tx, folder, meta)
    except (BenchError, ValueError, OSError, KeyboardInterrupt):
        raise BenchError(
            f"Scenario failed. Restoration {meta['restoration']}. Inspect hil report --run {run}"
        ) from None
    print("Verified autonomous recovery and configuration restoration")
