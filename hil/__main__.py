"""Run from the checkout with python -m hil or hil/bin/hil."""

import argparse
import fcntl
import os
import sys
from pathlib import Path

from . import LOCAL, BenchError, flash
from .checks import doctor, roundtrip
from .clock import locate
from .evidence import directory, report
from .monitor import control, duration, monitor
from .registry import devices, resolve_device, verify_fleet
from .usb import adapters, port_for


def inventory(registry):
    for port, session in adapters():
        if not any(
            d.usb_location == port.location and d.usb_session == session
            for d in registry.values()
        ):
            print(f"Unpaired CH340 USB {port.location} session {session} {port.device}")
    failed = False
    for device in registry.values():
        try:
            fleet = verify_fleet(device)
            clock = locate(device)
            status = clock.identity(device)
            try:
                port = f"{device.usb_location} {port_for(device)}"
            except BenchError:
                port = "unpaired"
            print(
                f"{device.name} USB {port} "
                f"MAC {device.mac} LAN {clock.ip} v{status['firmware_version']} "
                f"Fleet #{device.fleet_id} {device.installation_id} "
                f"({fleet['connectivity']}, {fleet['channel']}, {device.role_label})"
            )
        except BenchError as error:
            print(f"{device.name} unavailable: {error}", file=sys.stderr)
            failed = True
    if not registry:
        print("No enrolled devices. See hil/README.md.")
    return int(failed)


def main():
    parser = argparse.ArgumentParser(prog="hil")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("inventory", help="match enrolled devices without opening USB")
    for name, help_text in {
        "doctor": "check APIs, Fleet, framebuffer and passive serial continuity",
        "backup": "reboot into the ESP32 loader and verify flash and NVS reads",
        "config-roundtrip": "change and restore one brightness step after backup",
        "recover": "verify a backup locally, optionally restore it over USB",
    }.items():
        sub = commands.add_parser(name, help=help_text)
        sub.add_argument("--device", required=True)
        if name == "recover":
            sub.add_argument(
                "--backup", type=Path, help="snapshot directory (default latest)"
            )
            sub.add_argument(
                "--write", action="store_true", help="replace full flash including NVS"
            )
            sub.add_argument("--confirm-mac")
    sub = commands.add_parser("monitor")
    sub.add_argument("action", nargs="?", choices=("status", "stop"))
    sub.add_argument("--device", default=None)
    sub.add_argument("--duration", type=duration, default="24h")
    sub.add_argument("--interval", type=duration, default="30s")
    sub.add_argument("--supervise", action="store_true")
    sub.add_argument("--resume", help="start or resume a specific run ID")
    commands.add_parser("report").add_argument("--run", required=True)
    sub = commands.add_parser("serve")
    sub.add_argument("--scenario", required=True)
    sub.add_argument("--port", type=int, default=8443)
    sub = commands.add_parser("scenario")
    sub.add_argument("action", choices=("run", "recover"))
    sub.add_argument("--device", required=True)
    sub.add_argument(
        "--scenario", choices=("provider-outage",), default="provider-outage"
    )
    sub.add_argument("--port", type=int, default=443)
    sub.add_argument(
        "--approve-installation",
        help="only after explicit owner approval for settings saves and exclusive access",
    )
    sub = commands.add_parser(
        "flash",
        help="flash an app binary directly over USB (preserves NVS, Wi-Fi, and settings)",
    )
    sub.add_argument("--device", default="ai-dev")
    sub.add_argument(
        "--firmware",
        type=Path,
        default=Path(".pio/build/esp32dev/firmware.bin"),
        help="ESP32 application binary to flash (default .pio/build/esp32dev/firmware.bin)",
    )
    sub.add_argument("--sha256", help="optional expected SHA-256 of the firmware binary")
    sub.add_argument("--expect-version", help="verify the clock boots this exact version")
    sub.add_argument(
        "--backup-first",
        action="store_true",
        help="take a fresh verified backup before flashing if the latest backup is older",
    )
    sub.add_argument(
        "--write",
        action="store_true",
        help="actually write the app slot over USB (default is a safe dry run)",
    )
    sub.add_argument(
        "--confirm-mac",
        help="required with --write (matches enrolled eFuse MAC)",
    )
    sub.add_argument(
        "--auto-restore-on-failure",
        action="store_true",
        help="automatically restore the full verified backup over USB if boot check fails",
    )
    sub = commands.add_parser(
        "stress",
        help="run the ~15-minute AI Dev stress suite (blood sugar, outages, weather, alarms, BLE, display)",
    )
    sub.add_argument("--device", default="ai-dev")
    sub.add_argument("--port", type=int, default=8443)
    sub.add_argument("--expect-version", help="require this firmware version on AI Dev")
    sub.add_argument(
        "--candidate-sha256",
        help="optional SHA-256 of the candidate firmware binary being tested",
    )
    sub.add_argument(
        "--approve-installation",
        help="required for active stress tests on AI Dev",
    )
    sub.add_argument(
        "--backup-first",
        action="store_true",
        help="take a fresh post-upgrade snapshot of AI Dev before starting stress checks",
    )
    sub.add_argument(
        "--rollback-backup",
        type=Path,
        help="verified pre-upgrade backup directory to restore if auto-restore triggers",
    )
    sub.add_argument(
        "--auto-restore-on-failure",
        action="store_true",
        help="automatically restore AI Dev from verified backup over USB if it breaks",
    )
    sub.add_argument(
        "--confirm-mac",
        help="required with --auto-restore-on-failure (matches enrolled eFuse MAC)",
    )
    sub.add_argument(
        "--skip-ble-scan",
        action="store_true",
        help="skip over-the-air BLE advertising scan when running without a BLE radio",
    )
    sub.add_argument(
        "--dry-run",
        action="store_true",
        help="read-only preflight check without modifying clock state",
    )
    sub = commands.add_parser(
        "soak",
        help="hand off to AI Stable for the 12-24h overnight real-life test (no fake data)",
    )
    sub.add_argument("soak_action", choices=("start", "status", "stop"))
    sub.add_argument("--device", default="ai-stable")
    sub.add_argument("--duration", type=duration, default="12h")
    sub.add_argument("--interval", type=duration, default="30s")
    sub.add_argument("--after-dev-run", help="verify this AI Dev stress run passed before starting")
    sub.add_argument("--release", help="release gate ID for scorecard tracking")
    sub.add_argument(
        "--candidate-sha256",
        help="optional SHA-256 of the candidate firmware binary being tested",
    )
    sub.add_argument(
        "--software-checks",
        choices=("pass", "fail", "pending"),
        default="pending",
    )
    sub.add_argument("--allow-short", action="store_true", help="allow <12h non-release test run")
    sub.add_argument(
        "--backup-first",
        action="store_true",
        help="take a fresh post-install backup of AI Stable before verifying binary hash and starting soak",
    )
    sub.add_argument(
        "--dry-run",
        action="store_true",
        help="read-only handoff check without launching a monitor",
    )
    sub = commands.add_parser(
        "scorecard",
        help="generate the single plain-English pass/fail approval scorecard",
    )
    sub.add_argument("--release", help="release gate ID saved by hil soak start")
    sub.add_argument("--version", help="firmware version")
    sub.add_argument("--dev-run", help="AI Dev stress run ID")
    sub.add_argument("--stable-run", help="AI Stable overnight soak run ID")
    sub.add_argument("--candidate-sha256", help="optional expected candidate binary SHA-256")
    sub.add_argument(
        "--software-checks",
        choices=("pass", "fail", "pending"),
        default=None,
    )
    sub.add_argument(
        "--format",
        choices=("markdown", "json", "html"),
        default="markdown",
    )
    args = parser.parse_args()
    os.umask(0o077)
    if not LOCAL.is_absolute():
        raise BenchError("Use an absolute HIL_HOME")
    LOCAL.mkdir(exist_ok=True, mode=0o700)
    if (
        LOCAL.is_symlink()
        or LOCAL.stat().st_uid != os.getuid()
        or LOCAL.stat().st_mode & 0o077
    ):
        raise BenchError(
            "Use a private .hil-local directory owned by you with mode 0700"
        )
    if args.command == "serve":
        from .synthetic import serve

        return serve(args)
    if args.command == "report":
        print(report(directory(args.run)))
        return
    if args.command == "scorecard":
        from .release_gate import scorecard_command

        return scorecard_command(args)
    registry = devices()
    if args.command == "monitor" and args.action:
        target_name = None
        if args.device is not None:
            target_name = resolve_device(registry, args.device).name
        control(args.action, device_name=target_name)
        return 0
    if args.command == "inventory":
        return inventory(registry)
    if args.command == "soak" and args.soak_action in ("status", "stop"):
        from .release_gate import soak_command

        target = resolve_device(registry, args.device) if args.device else None
        return soak_command(target, args)
    device = resolve_device(registry, args.device or "clock-a")
    with (LOCAL / f"{device.name}.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BenchError(
                f"Another hil command is running for {device.name}"
            ) from None
        if args.command == "stress":
            from .stress import run_stress

            return run_stress(device, args)
        if args.command == "soak":
            from .release_gate import soak_command

            return soak_command(device, args)
        if args.command == "scenario":
            from .scenario import scenario

            return scenario(device, args)
        if (LOCAL / f"{device.name}-provider.json").exists() and (
            args.command != "recover" or args.write
        ):
            raise BenchError("Unresolved provider journal. Use scenario recover.")
        if args.command == "monitor":
            if args.supervise:
                from .supervise import launch

                launch(device, args)
                return 0
            return monitor(device, args)
        if args.command == "recover":
            if args.write:
                verify_fleet(device)
                port_for(device)
            flash.recover(
                device,
                args.backup or flash.latest(device),
                args.write,
                args.confirm_mac,
            )
            return
        verify_fleet(device)
        if args.command != "doctor":
            port_for(device)
        clock = locate(device)
        status = clock.ready(device)
        if args.command == "backup":
            print("Verified backup", flash.backup(device, status))
            print(
                "Keep a private copy outside this worktree before removing it. Avoid cloud sync."
            )
        elif args.command == "flash":
            import time

            ota = clock.get("ota/status")
            slot_name = ota.get("running_partition")
            if args.backup_first and args.write:
                # Always capture a fresh pre-flash snapshot when --backup-first is requested
                # so auto-restore never rolls back over newer Wi-Fi/BLE/settings.
                backup_dir = flash.backup(device, status)
                deadline = time.monotonic() + 45
                reconnected = False
                while time.monotonic() < deadline:
                    time.sleep(3)
                    try:
                        clock = locate(device)
                        status = clock.ready(device)
                        slot_name = clock.get("ota/status").get("running_partition")
                        reconnected = True
                        break
                    except BenchError:
                        continue
                if not reconnected:
                    raise BenchError("Clock did not reconnect after pre-flash backup")
            else:
                backup_dir = flash.latest(device)
                flash.verify_backup(
                    device, backup_dir, firmware=status["firmware_version"]
                )
            flash.flash_app(
                device,
                args.firmware,
                slot_name=slot_name,
                backup_dir=backup_dir,
                current_firmware=status["firmware_version"],
                write=args.write,
                confirm_mac=args.confirm_mac,
                expected_sha256=args.sha256,
                expect_version=args.expect_version,
                auto_restore=args.auto_restore_on_failure,
            )
        elif args.command == "doctor":
            doctor(clock, device)
        elif args.command == "config-roundtrip":
            flash.verify_backup(
                device, flash.latest(device), firmware=status["firmware_version"]
            )
            roundtrip(clock, device)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BenchError as error:
        sys.exit(f"hil: {error}")
    except OSError as error:
        sys.exit(f"hil: local I/O failed ({type(error).__name__})")
