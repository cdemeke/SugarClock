"""Run from the checkout with python -m hil or hil/bin/hil."""

import argparse
import fcntl
import os
import sys
from pathlib import Path

from . import LOCAL, BenchError, flash
from .checks import doctor, roundtrip
from .clock import locate
from .registry import devices, verify_fleet
from .usb import adapters, port_for


def inventory(registry):
    for port, session in adapters():
        if not any(
            d.usb_location == port.location and d.usb_session == session for d in registry.values()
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
            sub.add_argument("--backup", type=Path, help="snapshot directory (default latest)")
            sub.add_argument(
                "--write", action="store_true", help="replace full flash including NVS"
            )
            sub.add_argument("--confirm-mac")
    args = parser.parse_args()
    os.umask(0o077)
    LOCAL.mkdir(exist_ok=True, mode=0o700)
    if LOCAL.is_symlink() or LOCAL.stat().st_uid != os.getuid() or LOCAL.stat().st_mode & 0o077:
        raise BenchError("Use a private .hil-local directory owned by you with mode 0700")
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
            raise BenchError(f"Another hil command is running for {device.name}") from None
        if args.command == "recover":
            if args.write:
                verify_fleet(device)
                port_for(device)
            flash.recover(device, args.backup or flash.latest(device), args.write, args.confirm_mac)
            return
        verify_fleet(device)
        if args.command != "doctor":
            port_for(device)
        clock = locate(device)
        status = clock.ready(device)
        if args.command == "backup":
            print("Verified backup", flash.backup(device, status))
            print("Keep a private copy outside this worktree before removing it. Avoid cloud sync.")
        elif args.command == "doctor":
            doctor(clock, device)
        elif args.command == "config-roundtrip":
            flash.verify_backup(device, flash.latest(device), firmware=status["firmware_version"])
            roundtrip(clock, device)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BenchError as error:
        sys.exit(f"hil: {error}")
    except OSError as error:
        sys.exit(f"hil: local I/O failed ({type(error).__name__})")
