"""Automated AI Dev ~15-minute stress-test suite with auto-restore on failure.

Covers:
1. Updates & Fleet health
2. Display & screen navigation + brightness roundtrip
3. Core blood sugar, provider outages (503 -> STALE -> NO_DATA), and autonomous recovery
4. Weather display mock + controlled restart to clear forced state & verify original config/display
5. Alarms & buzzer test + stop + input validation
6. Bluetooth identify + over-the-air BLE advertising scan + heap/stability check
7. Automatic USB flash restore from verified rollback backup if anything breaks or stays dirty
"""

from __future__ import annotations

import secrets
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import LOCAL, BenchError, flash
from .checks import roundtrip
from .clock import locate
from .evidence import atomic, directory, report, stamp
from .monitor import new_run, preflight
from .registry import Device, is_ai_dev, verify_fleet
from .restoration import Transaction, eligible, fingerprint
from .scenario import Exercise, interrupted, local_address
from .synthetic import Origin

MIN_HEALTHY_HEAP_BYTES = 20000
BLE_SERVICE_UUID = "ca7c0001-63a2-4b7c-9a5b-763e4e0c1000"

_MACOS_BLE_SCAN_SWIFT = """
import CoreBluetooth
import Foundation

let targetService = CBUUID(string: CommandLine.arguments[1])
let expectedName = CommandLine.arguments[2]
let timeoutSec = Double(CommandLine.arguments[3]) ?? 8.0

final class Scanner: NSObject, CBCentralManagerDelegate {
    var manager: CBCentralManager!
    var found = false
    func start() {
        manager = CBCentralManager(delegate: self, queue: nil)
        DispatchQueue.main.asyncAfter(deadline: .now() + timeoutSec) {
            if !self.found {
                print("NOT_FOUND")
                exit(2)
            }
        }
        RunLoop.main.run()
    }
    func centralManagerDidUpdateState(_ central: CBCentralManager) {
        if central.state == .poweredOn {
            central.scanForPeripherals(withServices: [targetService], options: nil)
        } else if central.state == .unauthorized || central.state == .unsupported || central.state == .poweredOff {
            print("BLE_UNAVAILABLE:\\(central.state.rawValue)")
            exit(3)
        }
    }
    func centralManager(_ central: CBCentralManager, didDiscover peripheral: CBPeripheral,
                        advertisementData: [String: Any], rssi RSSI: NSNumber) {
        let name = (advertisementData[CBAdvertisementDataLocalNameKey] as? String) ?? peripheral.name ?? ""
        if name == expectedName {
            found = true
            print("FOUND:\\(name):\\(RSSI)")
            exit(0)
        }
    }
}

Scanner().start()
"""


def expected_ble_name(device: Device) -> str:
    # Matches include/ble_discovery.h: "SugarClock-%.6s" using ESP.getEfuseMac().
    return f"SugarClock-{device.efuse_id[:6]}"


def scan_ble_advertising(device: Device, *, timeout_s: int = 8) -> dict:
    """Verify over-the-air BLE advertising for this exact enrolled SugarClock."""
    if sys.platform != "darwin" or not shutil.which("swift"):
        raise BenchError(
            "Over-the-air BLE scanner unavailable on this host (pass --skip-ble-scan for non-release testing)"
        )
    target_name = expected_ble_name(device)
    try:
        proc = subprocess.run(
            [
                "swift",
                "-e",
                _MACOS_BLE_SCAN_SWIFT,
                BLE_SERVICE_UUID,
                target_name,
                str(timeout_s),
            ],
            capture_output=True,
            text=True,
            timeout=timeout_s + 10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise BenchError(f"BLE advertising scan failed to run ({type(error).__name__})") from None
    out = (proc.stdout or "").strip()
    if proc.returncode == 0 and out.startswith("FOUND:"):
        parts = out.split(":", 2)
        return {
            "advertising_observed": True,
            "advertised_name": parts[1] if len(parts) > 1 else target_name,
            "expected_name": target_name,
            "rssi": parts[2] if len(parts) > 2 else None,
        }
    if proc.returncode == 3 or out.startswith("BLE_UNAVAILABLE"):
        raise BenchError(
            "macOS Bluetooth radio is powered off or unauthorized for BLE scanning"
        )
    raise BenchError(
        f"Enrolled clock '{target_name}' ({BLE_SERVICE_UUID}) was not observed advertising within {timeout_s}s"
    )


def ensure_ai_dev(device: Device) -> None:
    if device.role == "ai-stable":
        raise BenchError(
            "Refusing to run active stress tests on AI Stable. Use AI Dev (clock-a)."
        )
    if not is_ai_dev(device):
        raise BenchError("Stress tests require the enrolled AI Dev clock.")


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


def check_weather(
    observer,
    folder,
    *,
    original_fingerprint: str,
    state_tracker: dict | None = None,
    wait_timeout_s: int = 45,
    timer=time,
) -> dict:
    """Exercise weather mock, verify WEATHER display, and always clear forced state via controlled restart."""
    visual = observer.visual()
    epoch_before = visual.capture().epoch
    mock_sent = False
    check_error = None
    status = {}
    frame_path = folder / "frame-weather.png"
    try:
        observer.clock.weather_mock(
            observer.device, temp=72.0, description="Clear", condition_id=800
        )
        mock_sent = True
        if state_tracker is not None:
            state_tracker["weather_forced"] = True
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
        frame.render(frame_path)
    except Exception as error:
        check_error = error
    finally:
        if mock_sent:
            # /api/test/weather-mock sets engine_force_state(STATE_WEATHER_DISPLAY)
            # in RAM and mutates RAM cfg.weather_enabled=true. Always perform a
            # controlled restart and verify boot epoch change + baseline config.
            cleanup_error = None
            try:
                observer.clock.restart(observer.device)
                deadline = timer.monotonic() + wait_timeout_s
                last_error = "Clock did not reconnect after controlled weather reset"
                reconnected = False
                while timer.monotonic() < deadline:
                    timer.sleep(3)
                    try:
                        observer.clock = locate(observer.device)
                        observer.clock.ready(observer.device)
                        post_cfg = observer.clock.get("config")
                        post_epoch = observer.visual().capture().epoch
                        if post_epoch == epoch_before:
                            raise BenchError(
                                "Boot epoch did not change after controlled weather reset"
                            )
                        if fingerprint(post_cfg) != original_fingerprint:
                            raise BenchError(
                                "Configuration did not match baseline after weather reset"
                            )
                        reconnected = True
                        break
                    except BenchError as error:
                        last_error = str(error)
                if not reconnected:
                    raise BenchError(f"Weather cleanup failed: {last_error}")
                if state_tracker is not None:
                    state_tracker["weather_forced"] = False
            except Exception as err:
                cleanup_error = err
            if check_error is not None:
                raise check_error
            if cleanup_error is not None:
                raise cleanup_error

    return {
        "temp": status.get("weather_temp"),
        "description": status.get("weather_desc"),
        "frame": frame_path.name,
        "controlled_reset_verified": True,
    }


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


def check_bluetooth(
    observer,
    *,
    skip_ble_scan: bool = False,
    ble_scanner=None,
    timer=time,
) -> dict:
    visual = observer.visual()
    epoch_before = visual.capture().epoch
    observer.clock.ble_identify(observer.device)
    timer.sleep(0.5)
    scan_result = {"advertising_observed": None, "ble_scan_skipped": skip_ble_scan}
    if not skip_ble_scan:
        scanner = ble_scanner or scan_ble_advertising
        scan_result = {**scanner(observer.device), "ble_scan_skipped": False}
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
        **scan_result,
        "free_heap": free_heap,
        "min_free_heap": debug.get("min_free_heap"),
    }


def _reconcile_markers(device: Device) -> list[str]:
    removed = []
    for name in (f"{device.name}-provider.json", f"{device.name}-restore.txt"):
        marker = LOCAL / name
        if marker.exists():
            marker.unlink()
            removed.append(name)
    return removed


def _mutations_clean(
    observer, original_fingerprint: str, *, state_tracker: dict | None = None
) -> bool:
    if state_tracker and state_tracker.get("weather_forced"):
        return False
    for name in (
        f"{observer.device.name}-provider.json",
        f"{observer.device.name}-restore.txt",
    ):
        if (LOCAL / name).exists():
            return False
    try:
        observer.clock.ready(observer.device)
        current_cfg = observer.clock.get("config")
        return fingerprint(current_cfg) == original_fingerprint
    except BenchError:
        return False


def auto_restore_from_backup(
    device: Device,
    backup_dir: Path,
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
            cleared = _reconcile_markers(device)
            return {
                "status": "verified",
                "backup": str(backup_dir),
                "restored_firmware": status["firmware_version"],
                "reconciled_markers": cleared,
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
    backup_dir: Path | None = None,
    skip_ble_scan: bool = False,
    ble_scanner=None,
    timer=time,
) -> dict:
    assertions = meta["assertions"]
    details = meta.setdefault("details", {})
    original_fingerprint = fingerprint(observer.clock.get("config"))
    state_tracker = {"weather_forced": False}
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

        # 4. Alarms & buzzer check (before weather controlled reset)
        assertions["alarm_check"] = False
        details["alarm_check"] = check_alarms(observer, timer=timer)
        assertions["alarm_check"] = True

        # 5. Bluetooth identify + over-the-air BLE advertising check
        assertions["bluetooth_check"] = False
        details["bluetooth_check"] = check_bluetooth(
            observer,
            skip_ble_scan=skip_ble_scan,
            ble_scanner=ble_scanner,
            timer=timer,
        )
        assertions["bluetooth_check"] = True

        # 6. Weather mock + controlled restart to clear forced state & verify baseline
        assertions["weather_check"] = False
        details["weather_check"] = check_weather(
            observer,
            folder,
            original_fingerprint=original_fingerprint,
            state_tracker=state_tracker,
            timer=timer,
        )
        assertions["weather_check"] = True

        # Final verification across every mutation & marker.
        if not _mutations_clean(
            observer, original_fingerprint, state_tracker=state_tracker
        ):
            raise BenchError("Post-stress configuration or restoration marker verification failed")

        meta["state"] = "passed"
        meta["auto_restore"] = "not_needed"
    except (Exception, KeyboardInterrupt) as error:
        meta["state"] = "failed"
        meta["failure"] = (
            str(error) if isinstance(error, BenchError) else type(error).__name__
        )
        clean = tx.result != "unverified" and _mutations_clean(
            observer, original_fingerprint, state_tracker=state_tracker
        )
        if auto_restore:
            if not clean:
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
        restored_ok = (
            tx.result != "unverified"
            and _mutations_clean(
                observer, original_fingerprint, state_tracker=state_tracker
            )
        ) or meta.get("auto_restore") == "verified"
        assertions["configuration_restored"] = restored_ok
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
    candidate_sha256 = getattr(args, "candidate_sha256", None)
    auto_restore = bool(getattr(args, "auto_restore_on_failure", False))
    confirm_mac = getattr(args, "confirm_mac", None)
    rollback_backup = getattr(args, "rollback_backup", None)
    backup_first = bool(getattr(args, "backup_first", False))
    skip_ble_scan = bool(getattr(args, "skip_ble_scan", False))

    if dry_run:
        fleet_row = verify_fleet(device)
        clock = locate(device)
        status = clock.ready(device)
        version = status["firmware_version"]
        if expect_version and version != expect_version:
            raise BenchError(f"Expected firmware v{expect_version}, found v{version}")
        backup_status = "missing"
        try:
            bdir = rollback_backup or flash.latest(device)
            flash.verify_backup(device, bdir, firmware=None if rollback_backup else version)
            backup_status = f"verified ({bdir.name})"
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
            "blood_sugar_outage_recovery -> alarm_check -> bluetooth_check -> weather_check"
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
    if backup_first:
        pre_clock = locate(device)
        pre_status = pre_clock.ready(device)
        post_upgrade_backup = flash.backup(device, pre_status)
        print(f"Post-upgrade snapshot saved: {post_upgrade_backup}", flush=True)
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            time.sleep(3)
            try:
                locate(device).ready(device)
                break
            except BenchError:
                continue

    observer, cfg = preflight(device, expected_firmware=expect_version)
    tx = Transaction(observer, journal)
    eligible(cfg)
    current_backup_dir = flash.latest(device)
    current_backup_image = flash.verify_backup(
        device, current_backup_dir, firmware=observer.firmware
    )
    active_slot = observer.clock.get("ota/status").get("running_partition")
    verified_app_sha = flash.app_sha256_from_backup(current_backup_image, active_slot)
    if candidate_sha256 and candidate_sha256.strip().lower() != verified_app_sha:
        raise BenchError(
            f"Installed AI Dev binary SHA-256 ({verified_app_sha}) does not match "
            f"--candidate-sha256 ({candidate_sha256})"
        )
    candidate_sha256 = verified_app_sha

    if rollback_backup:
        if rollback_backup.resolve().parent != (flash.BACKUPS / device.name).resolve():
            raise BenchError("Choose a rollback backup directory inside this clock's backup root")
        flash.verify_backup(device, rollback_backup)
        restore_source = rollback_backup
    else:
        restore_source = current_backup_dir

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
        "candidate_sha256": candidate_sha256,
        "rollback_backup": str(restore_source),
        "start": stamp(time.time()),
        "state": "running",
        "parameters": {
            **observer.cfg,
            "source": 0,
            "port": port,
            "fault": 503,
            "failure_target": 10,
            "auto_restore_on_failure": auto_restore,
            "ble_scan_enabled": not skip_ble_scan,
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
            backup_dir=restore_source,
            skip_ble_scan=skip_ble_scan,
        )
    except (BenchError, ValueError, OSError, KeyboardInterrupt):
        raise BenchError(
            f"AI Dev stress test failed. Restoration: {meta['restoration']}. "
            f"Auto-restore: {meta.get('auto_restore')}. Inspect: hil report --run {run_id}"
        ) from None
    print(f"AI Dev stress test PASSED ({run_id}). Ready for AI Stable overnight handoff.")
    return 0
