"""Automated AI Dev ~15-minute stress-test suite with auto-restore on failure.

Covers:
1. Updates & Fleet health
2. Display & screen navigation + brightness roundtrip
3. Core blood sugar, provider outages (503 -> STALE -> NO_DATA), and autonomous recovery
4. Weather display mock + restoration
5. Alarms & buzzer test + stop + input validation
6. Bluetooth identify + heap/stability check
7. Automatic USB flash restore from verified backup if anything breaks
"""

from __future__ import annotations

import secrets
import signal
import time

from . import LOCAL, BenchError, flash
from .checks import roundtrip
from .clock import locate
from .evidence import atomic, directory, report, stamp
from .monitor import new_run, preflight
from .registry import Device, verify_fleet
from .restoration import Transaction, eligible
from .scenario import Exercise, interrupted, local_address
from .synthetic import Origin

MIN_HEALTHY_HEAP_BYTES = 20000


def ensure_ai_dev(device: Device) -> None:
    if device.role == "ai-stable":
        raise BenchError(
            "Refusing to run active stress tests on AI Stable. Use AI Dev (clock-a)."
        )
    if device.role not in ("ai-dev", None) or (
        device.role is None and device.name != "clock-a"
    ):
        raise BenchError("Stress tests require the enrolled AI Dev clock.")
    if not device.dev_test_confirmed:
        raise BenchError("AI Dev clock must be confirmed before stress testing.")


def check_updates_health(
    observer, fleet_row: dict, *, expect_version: str | None = None
) -> dict:
    ota = observer.clock.get("ota/status")
    status = observer.clock.ready(observer.device)
    running_version = status["firmware_version"]
    if expect_version and running_version != expect_version:
        raise BenchError(
            f"Expected firmware v{expect_version}, found v{running_version}"
        )
    if fleet_row.get("connectivity") != "online":
        raise BenchError(
            f"Fleet connectivity is {fleet_row.get('connectivity')!r}, expected 'online'"
        )
    if fleet_row.get("rollout_capable") is False:
        raise BenchError("Clock is not reporting Fleet rollout capability")
    if expect_version and fleet_row.get("last_ota_result") not in (
        "boot_validated",
        None,
    ):
        raise BenchError(
            f"Unexpected Fleet last_ota_result: {fleet_row.get('last_ota_result')!r}"
        )
    return {
        "firmware_version": running_version,
        "running_partition": ota.get("running_partition"),
        "boot_partition": ota.get("boot_partition"),
        "fleet_connectivity": fleet_row.get("connectivity"),
        "last_ota_result": fleet_row.get("last_ota_result"),
    }


def check_display(observer, folder) -> dict:
    visual = observer.visual()
    before = visual.capture()
    if not any(before.rgb):
        raise BenchError("Initial framebuffer capture was completely blank")
    before_path = folder / "frame-display-before.png"
    before.render(before_path)

    next_code, next_resp = observer.clock.display_next(observer.device)
    locked = next_code == 409
    if not locked:
        prev_code, _ = observer.clock.display_prev(observer.device)
        if prev_code != 200:
            raise BenchError(f"Display prev navigation failed (HTTP {prev_code})")

    roundtrip(observer.clock, observer.device)

    after = visual.capture()
    if after.epoch != before.epoch:
        raise BenchError("Unexpected reboot detected during display checks")
    after_path = folder / "frame-display-after.png"
    after.render(after_path)
    return {
        "boot_epoch": before.epoch,
        "navigation_locked_low_glucose": locked,
        "next_mode": next_resp.get("mode"),
        "frames": [before_path.name, after_path.name],
    }


def check_weather(observer, folder, *, timer=time) -> dict:
    cfg_before = observer.clock.get("config")
    original_weather_enabled = bool(cfg_before.get("weather_enabled"))
    visual = observer.visual()
    epoch_before = visual.capture().epoch
    try:
        observer.clock.weather_mock(
            observer.device, temp=72.0, description="Clear", condition_id=800
        )
        timer.sleep(0.5)
        status = observer.clock.get("status")
        if status.get("state") != "WEATHER":
            raise BenchError(
                f"Expected WEATHER screen after mock, got {status.get('state')!r}"
            )
        if status.get("weather_desc") != "Clear":
            raise BenchError("Weather mock description did not match")
        frame = visual.capture()
        if frame.epoch != epoch_before:
            raise BenchError("Unexpected reboot during weather test")
        if not any(frame.rgb):
            raise BenchError("Weather screen rendered completely blank")
        frame_path = folder / "frame-weather.png"
        frame.render(frame_path)
        return {
            "temp": status.get("weather_temp"),
            "description": status.get("weather_desc"),
            "frame": frame_path.name,
        }
    finally:
        try:
            if not original_weather_enabled:
                observer.clock.set_weather_enabled(observer.device, False)
            observer.clock.display_prev(observer.device)
        except BenchError:
            pass


def check_alarms(observer, *, timer=time) -> dict:
    visual = observer.visual()
    epoch_before = visual.capture().epoch
    uptime_before = observer.clock.identity(observer.device).get("uptime_sec")
    bad_code, _ = observer.clock.alarm_test(
        observer.device, kind="invalid", seconds=1, style="chirp"
    )
    if bad_code != 400:
        raise BenchError(f"Expected HTTP 400 for invalid alarm kind, got {bad_code}")
    code, resp = observer.clock.alarm_test(
        observer.device, kind="warning", seconds=2, style="chirp"
    )
    try:
        if code != 200 or resp.get("ok") is not True:
            raise BenchError(f"Alarm drill failed to start (HTTP {code})")
        timer.sleep(0.3)
    finally:
        observer.clock.sound_stop(observer.device)
    uptime_after = observer.clock.identity(observer.device).get("uptime_sec")
    epoch_after = visual.capture().epoch
    if epoch_after != epoch_before or (
        isinstance(uptime_before, int)
        and isinstance(uptime_after, int)
        and uptime_after < uptime_before
    ):
        raise BenchError("Unexpected reboot during alarm test")
    return {"drill_started": True, "stopped_cleanly": True, "validation_400": True}


def check_bluetooth(observer, *, timer=time) -> dict:
    visual = observer.visual()
    epoch_before = visual.capture().epoch
    observer.clock.ble_identify(observer.device)
    timer.sleep(0.5)
    status = observer.clock.identity(observer.device)
    debug = observer.clock.verified_debug(observer.device, status)
    epoch_after = visual.capture().epoch
    if epoch_after != epoch_before:
        raise BenchError("Unexpected reboot during Bluetooth identify check")
    free_heap = debug.get("free_heap")
    if isinstance(free_heap, int) and free_heap < MIN_HEALTHY_HEAP_BYTES:
        raise BenchError(
            f"Low free heap after Bluetooth check ({free_heap} B < {MIN_HEALTHY_HEAP_BYTES} B)"
        )
    return {
        "identify_ok": True,
        "free_heap": free_heap,
        "min_free_heap": debug.get("min_free_heap"),
    }


def auto_restore_from_backup(
    device: Device,
    backup_dir,
    *,
    confirm_mac: str,
    wait_timeout_s: int = 45,
    timer=time,
) -> dict:
    flash.recover(device, backup_dir, write=True, confirm_mac=confirm_mac)
    deadline = timer.monotonic() + wait_timeout_s
    last_error = "Clock did not reconnect after USB restore"
    while timer.monotonic() < deadline:
        timer.sleep(3)
        try:
            clock = locate(device)
            status = clock.ready(device)
            verify_fleet(device)
            return {
                "status": "verified",
                "backup": str(backup_dir),
                "restored_firmware": status["firmware_version"],
            }
        except BenchError as error:
            last_error = str(error)
    raise BenchError(f"Auto-restore flashed but reconnect check failed: {last_error}")


def execute_stress(
    observer,
    fleet_row: dict,
    origin,
    tx: Transaction,
    folder,
    meta: dict,
    *,
    expect_version: str | None = None,
    auto_restore: bool = False,
    confirm_mac: str | None = None,
    backup_dir=None,
    timer=time,
) -> dict:
    assertions = meta["assertions"]
    details = meta.setdefault("details", {})
    atomic(folder / "run.json", meta)
    try:
        # 1. Updates & Fleet health
        assertions["updates_health"] = False
        details["updates_health"] = check_updates_health(
            observer, fleet_row, expect_version=expect_version
        )
        assertions["updates_health"] = True

        # 2. Display & brightness roundtrip
        assertions["display_checks"] = False
        details["display_checks"] = check_display(observer, folder)
        assertions["display_checks"] = True

        # 3. Core blood sugar, outages & autonomous recovery
        assertions["blood_sugar_outage_recovery"] = False
        exercise = Exercise(observer, origin, folder, meta, timer=timer)
        if (
            origin.plans["healthy"] != [{"value": 111}]
            or origin.plans["recovered"] != [{"value": 112}]
            or origin.plans["outage"] != [{"status": 503}]
        ):
            raise BenchError("Unsupported provider-outage script")
        origin.select("healthy")
        exercise.boundary("before")
        with tx.switch(origin, meta["run"]):
            exercise.exercise()
        exercise.boundary("restored")
        assertions["blood_sugar_outage_recovery"] = True

        # 4. Weather mock + restoration
        assertions["weather_check"] = False
        details["weather_check"] = check_weather(observer, folder, timer=timer)
        assertions["weather_check"] = True

        # 5. Alarms & buzzer check
        assertions["alarm_check"] = False
        details["alarm_check"] = check_alarms(observer, timer=timer)
        assertions["alarm_check"] = True

        # 6. Bluetooth identify + heap stability
        assertions["bluetooth_check"] = False
        details["bluetooth_check"] = check_bluetooth(observer, timer=timer)
        assertions["bluetooth_check"] = True

        meta["state"] = "passed"
        meta["auto_restore"] = "not_needed"
    except (Exception, KeyboardInterrupt) as error:
        meta["state"] = "failed"
        meta["failure"] = (
            str(error) if isinstance(error, BenchError) else type(error).__name__
        )
        if auto_restore:
            needs_usb_restore = tx.result == "unverified"
            if not needs_usb_restore:
                try:
                    observer.clock.ready(observer.device)
                except BenchError:
                    needs_usb_restore = True
            if needs_usb_restore:
                try:
                    restore_info = auto_restore_from_backup(
                        observer.device,
                        backup_dir or flash.latest(observer.device),
                        confirm_mac=confirm_mac or "",
                        timer=timer,
                    )
                    meta["auto_restore"] = restore_info["status"]
                    details["auto_restore"] = restore_info
                except BenchError as restore_error:
                    meta["auto_restore"] = f"failed: {restore_error}"
            else:
                meta["auto_restore"] = "lan_healthy_no_flash_needed"
        else:
            meta["auto_restore"] = "disabled"
        raise
    finally:
        origin.close()
        meta["end"] = stamp(timer.time())
        meta["restoration"] = tx.result
        assertions["configuration_restored"] = tx.result != "unverified"
        atomic(folder / "run.json", meta)
        report(folder)
    return meta


def run_stress(device: Device, args) -> int:
    ensure_ai_dev(device)
    dry_run = bool(getattr(args, "dry_run", False))
    port = getattr(args, "port", 8443)
    if type(port) is not int or not 1 <= port <= 65535:
        raise BenchError("Invalid port")
    expect_version = getattr(args, "expect_version", None)
    auto_restore = bool(getattr(args, "auto_restore_on_failure", False))
    confirm_mac = getattr(args, "confirm_mac", None)

    if dry_run:
        fleet_row = verify_fleet(device)
        clock = locate(device)
        status = clock.ready(device)
        version = status["firmware_version"]
        if expect_version and version != expect_version:
            raise BenchError(f"Expected firmware v{expect_version}, found v{version}")
        backup_dir = None
        backup_status = "missing"
        try:
            backup_dir = flash.latest(device)
            flash.verify_backup(device, backup_dir, firmware=version)
            backup_status = f"verified ({backup_dir.name})"
        except BenchError as error:
            backup_status = f"needs fresh backup ({error})"
        cfg = clock.get("config")
        eligible_ok = True
        eligible_note = "ready"
        try:
            eligible(cfg)
        except BenchError as error:
            eligible_ok = False
            eligible_note = str(error)
        print(
            f"AI Dev Stress Dry Run — {device.name} (v{version}, Fleet #{device.fleet_id}, "
            f"{fleet_row['connectivity']})"
        )
        print(f"  Backup: {backup_status}")
        print(f"  Blood sugar config eligible: {'yes' if eligible_ok else 'no'} ({eligible_note})")
        print(
            "  Planned checks (~15 min): updates_health -> display_checks -> "
            "blood_sugar_outage_recovery -> weather_check -> alarm_check -> bluetooth_check"
        )
        print(
            f"  Auto-restore on failure: {'enabled' if auto_restore else 'available with --auto-restore-on-failure'}"
        )
        print("Dry run complete. No settings changed and no clock reset.")
        return 0

    if getattr(args, "approve_installation", None) != device.installation_id:
        raise BenchError(
            "Active AI Dev stress test requires --approve-installation matching AI Dev's installation UUID"
        )
    if auto_restore and confirm_mac != device.mac:
        raise BenchError(
            "Auto-restore requires --confirm-mac matching AI Dev's enrolled eFuse MAC"
        )

    journal = LOCAL / f"{device.name}-provider.json"
    if journal.exists() or (LOCAL / f"{device.name}-restore.txt").exists():
        raise BenchError("Unresolved restoration marker. Recover before starting a new stress run.")

    fleet_row = verify_fleet(device)
    observer, cfg = preflight(device, expected_firmware=expect_version)
    tx = Transaction(observer, journal)
    eligible(cfg)
    backup_dir = flash.latest(device)
    run_id = new_run()
    folder = directory(run_id)
    peer = observer.clock.ip
    origin = Origin(local_address(peer), peer, port, "/hil/" + secrets.token_hex(16))
    folder.mkdir(parents=True)
    meta = {
        "run": run_id,
        "scenario": "ai-dev-stress",
        "device": device.name,
        "role": device.role or "ai-dev",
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
            "auto_restore_on_failure": auto_restore,
        },
        "assertions": {},
        "restoration": "pending",
        "auto_restore": "armed" if auto_restore else "disabled",
    }
    print("AI Dev Stress Run", run_id, flush=True)
    signal.signal(signal.SIGHUP, interrupted)
    signal.signal(signal.SIGTERM, interrupted)
    try:
        execute_stress(
            observer,
            fleet_row,
            origin,
            tx,
            folder,
            meta,
            expect_version=expect_version,
            auto_restore=auto_restore,
            confirm_mac=confirm_mac,
            backup_dir=backup_dir,
        )
    except (BenchError, ValueError, OSError, KeyboardInterrupt):
        raise BenchError(
            f"AI Dev stress test failed. Restoration: {meta['restoration']}. "
            f"Auto-restore: {meta.get('auto_restore')}. Inspect: hil report --run {run_id}"
        ) from None
    print(f"AI Dev stress test PASSED ({run_id}). Ready for AI Stable overnight handoff.")
    return 0
