"""Passive sampling with restartable, wall-clock-bounded runs."""

import fcntl
import re
import secrets
import signal
import time
from datetime import UTC, datetime
from threading import Event

from . import LOCAL, BenchError, flash
from .clock import locate
from .evidence import RUNS, append, atomic, directory, load, report, samples, stamp
from .observations import ALERTS, Observer, Timeline, settings
from .registry import verify_fleet
from .usb import port_for


def duration(s):
    m = re.fullmatch(r"([1-9][0-9]{0,5})([smh])", s)
    if not m:
        raise ValueError("Expected a duration like 24h or 30s")
    return int(m[1]) * {"s": 1, "m": 60, "h": 3600}[m[2]]


def new_run():
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + secrets.token_hex(4)


class FirmwareChanged(BenchError):
    pass


def preflight(device, *, restoring=False, expected_firmware=None):
    if not restoring:
        port_for(device)
    fleet = None if restoring else verify_fleet(device)
    clock = locate(device)
    status = clock.ready(device)
    version = status["firmware_version"]
    if not version or (expected_firmware is not None and version != expected_firmware) or (
        not restoring and fleet.get("firmware_version") != version
    ):
        raise FirmwareChanged(
            f"Firmware mismatch between LAN (v{version}) and Fleet"
            + (f" (expected v{expected_firmware})" if expected_firmware else "")
        )
    flash.verify_backup(device, flash.latest(device), firmware=version)
    config = clock.get("config")
    return Observer(device, clock, version, settings(config)), config


def pointer_path(device_name=None):
    if device_name is not None:
        if not re.fullmatch(r"clock-[a-z]+", device_name):
            raise BenchError("Invalid monitor device")
        return LOCAL / f"monitor-{device_name}.json"
    return LOCAL / "monitor.json"


def control(action, device_name=None, scenario_filter=None):
    path = pointer_path(device_name)
    if not path.exists():
        if device_name is not None:
            global_path = LOCAL / "monitor.json"
            if global_path.exists():
                candidate_folder = directory(load(global_path)["run"])
                candidate_meta = load(candidate_folder / "run.json")
                if candidate_meta.get("device") == device_name:
                    path = global_path
        if not path.exists():
            raise BenchError(
                f"No monitor has run for {device_name}"
                if device_name
                else "No monitor has run here"
            )
    folder = directory(load(path)["run"])
    meta = load(folder / "run.json")
    if device_name is not None and meta.get("device") != device_name:
        raise BenchError(
            f"Monitor pointer belongs to {meta.get('device')}, not {device_name}"
        )
    if scenario_filter is not None and meta.get("scenario") != scenario_filter:
        raise BenchError(
            f"Monitor run is '{meta.get('scenario')}', not '{scenario_filter}'"
        )
    age = int(time.time()) - meta["heartbeat"]
    if action == "stop" and meta["state"] == "running":
        (folder / "stop").touch()
        print("Stop requested")
        # A dead worker cannot consume the marker. Finalize only if the
        # device lock is free, including the short gap before worker startup.
        if not re.fullmatch("clock-[a-z]+", meta["device"]):
            raise BenchError("Invalid monitor device")
        with (LOCAL / f"{meta['device']}.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                pass
            else:
                meta = load(folder / "run.json")
                if meta["state"] == "running":
                    meta.update(state="stopped", end=stamp(time.time()))
                    atomic(folder / "run.json", meta)
                    report(folder)
    print(
        meta["run"],
        meta["state"],
        "heartbeat age",
        age,
        "s",
        "samples",
        meta["count"],
        "deadline",
        stamp(meta["deadline"]),
    )
    if meta["state"] == "running" and age > 2 * meta["interval_s"] + 30:
        print("Interrupted or unresponsive. Check supervisor and resume this run.")
    return meta


def record(observer, folder, row, timeline, count, *, restart=False, visual=None):
    prior = timeline.previous
    events = timeline.observe(row)
    if restart:
        events.append({"event": "monitor_restart"})
    meaningful = any(
        e["event"] != "screen_change"
        or e.get("value") in ALERTS
        or (prior and prior["screen"] in ALERTS)
        for e in events
    )
    if (
        row["lan"] == "ok"
        and count < 120
        and (
            not prior
            or meaningful
            or (not timeline.boot and row["at"] >= timeline.retry_frame_at)
        )
    ):
        try:
            frame = (visual or observer.visual()).capture()
            row["boot"] = frame.epoch
            if timeline.boot and frame.epoch != timeline.boot:
                events.append({"event": "reset"})
            timeline.boot = frame.epoch
            path = folder / f"frame-{count}.png"
            frame.render(path)
            row["frame"] = path.name
            count += 1
        except (BenchError, OSError):
            timeline.retry_frame_at = row["at"] + 300
            events.append({"event": "frame_unavailable"})
    row["events"] = events
    append(folder, row)
    return count


def repair_tail(folder):
    path = folder / "samples.jsonl"
    if path.exists():
        with path.open("rb+") as f:
            data = f.read()
            if not data.endswith(b"\n"):
                f.truncate(data.rfind(b"\n") + 1)


def reserve(device, args, run, observer, *, scenario_name="baseline"):
    folder = directory(run)
    pointer = LOCAL / "monitor.json"
    scoped_pointer = LOCAL / f"monitor-{device.name}.json"
    for candidate in (scoped_pointer, pointer):
        if candidate.exists():
            prior = load(directory(load(candidate)["run"]) / "run.json")
            if prior["state"] == "running" and prior.get("device") == device.name:
                raise BenchError("A monitor is pending. Resume or stop it first.")
    now = int(time.time())
    meta = {
        "run": run,
        "scenario": scenario_name,
        "identity": flash.binding(device),
        "device": device.name,
        "role": device.role,
        "firmware": observer.firmware,
        "parameters": observer.cfg,
        "interval_s": args.interval,
        "start": stamp(now),
        "deadline": now + args.duration,
        "state": "running",
        "heartbeat": now,
        "count": 0,
        "restoration": "unchanged",
    }
    RUNS.mkdir(exist_ok=True)
    folder.mkdir()
    atomic(folder / "run.json", meta)
    atomic(scoped_pointer, {"run": run})
    atomic(pointer, {"run": run})
    return meta


def monitor(device, args):
    run = args.resume or new_run()
    folder = directory(run)
    now = int(time.time())
    if args.resume:
        if not folder.is_dir():
            raise BenchError("Cannot resume an unknown run")
        meta = load(folder / "run.json")
        if meta["scenario"] not in ("baseline", "ai-stable-soak") or meta["device"] != device.name:
            raise BenchError("Monitor identity mismatch")
        if meta["state"] == "running" and meta["identity"] != flash.binding(device):
            meta.update(state="identity_mismatch", end=stamp(now))
            atomic(folder / "run.json", meta)
        if meta["state"] != "running":
            report(folder)
            return
        if (folder / "stop").exists() or now >= meta["deadline"]:
            meta.update(
                state="stopped" if (folder / "stop").exists() else "interrupted",
                end=stamp(now),
            )
            atomic(folder / "run.json", meta)
            report(folder)
            return
        try:
            observer, _ = preflight(device, expected_firmware=meta.get("firmware"))
        except FirmwareChanged:
            meta["state"] = "firmware_changed"
        else:
            if meta["parameters"] != observer.cfg:
                meta["state"] = "settings_changed"
        if meta["state"] != "running":
            meta["end"] = stamp(time.time())
            atomic(folder / "run.json", meta)
            report(folder)
            return
    else:
        if not (
            10 <= args.interval <= 600 and args.interval <= args.duration <= 172800
        ):
            raise BenchError("Use 10s–10m sampling and a duration up to 48h")
        observer, _ = preflight(device)
        meta = reserve(device, args, run, observer)
    repair_tail(folder)
    if meta["scenario"] == "ai-stable-soak":
        observer.poll_config = True
    interval = meta["interval_s"]
    timeline = Timeline(interval)
    frames = total = 0
    for item in samples(folder):
        timeline.observe(item)
        total += 1
        frames += int("frame" in item)
    restart = bool(args.resume and total)
    print("Baseline", run, "until", stamp(meta["deadline"]), flush=True)
    stop = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    next_sample = time.monotonic()
    meta["count"] = total
    while not stop.is_set() and not (folder / "stop").exists():
        now = int(time.time())
        if now >= meta["deadline"] or total >= 17280:
            meta["state"] = "complete" if now >= meta["deadline"] else "capacity"
            break
        if time.monotonic() < next_sample:
            stop.wait(min(1, next_sample - time.monotonic()))
            continue
        next_sample = time.monotonic() + interval
        row = observer.sample(now)
        frames = record(observer, folder, row, timeline, frames, restart=restart)
        restart = False
        total += 1
        meta.update(heartbeat=int(time.time()), count=total)
        if row["lan"] in ("identity_mismatch", "firmware_changed"):
            meta["state"] = row["lan"]
        elif meta["scenario"] == "ai-stable-soak" and "source" in row:
            if row["source"] not in (1, 3) or row.get("glucose_enabled") is not True:
                meta["state"] = "settings_changed"
        atomic(folder / "run.json", meta)
        if total == 1 or total % 30 == 0:
            report(folder)
        if meta["state"] != "running":
            break
    if meta["state"] == "running":
        meta["state"] = "stopped"
    meta.update(end=stamp(time.time()), heartbeat=int(time.time()))
    atomic(folder / "run.json", meta)
    report(folder)
