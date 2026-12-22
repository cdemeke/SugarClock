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
from .registry import devices, verify_fleet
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
                f"({fleet['connectivity']}, {fleet['channel']}, "
                f"{'local AI Dev Test' if device.local_only else 'Dev Test'})"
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
    sub.add_argument("--device", default="clock-a")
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
    if args.command == "monitor" and args.action:
        return control(args.action)
    registry = devices()
    if args.command == "inventory":
        return inventory(registry)
    if args.device not in registry:
        raise BenchError("Device not enrolled")
    device = registry[args.device]
    with (LOCAL / f"{device.name}.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BenchError(
                f"Another hil command is running for {device.name}"
            ) from None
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

                return launch(device, args)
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
