"""USB loader operations. Only recover(..., write=True) and flash_app(..., write=True) write to flash."""

import hashlib
import io
import json
import sys
import tempfile
import time
from argparse import Namespace
from datetime import UTC, datetime
from pathlib import Path

import esptool
import serial

from scripts.prepare_ble_migration import FLASH_SIZE, partitions

from . import LOCAL, BenchError
from .usb import open_port

BACKUPS = LOCAL / "backups"
NVS = 0x9000
NVS_SIZE = 0x5000


def digest(data):
    return hashlib.sha256(data).hexdigest()


def _cleanup(action, *, completed, writing):
    # Never mask an identity/transfer failure or retry a verified operation.
    try:
        action()
    except (OSError, esptool.FatalError):
        if completed and writing:
            raise BenchError(
                "Transfer verified but USB reset or close failed. Check boot."
            ) from None
        print("Warning: USB cleanup failed. Check the clock's boot state.", file=sys.stderr)


def with_loader(device, operation, *, writing=False):
    # An interrupted write remains a hazard throughout the fallback attempt,
    # even when that attempt stops before reaching the write operation.
    partial = False
    detail = ""
    for baud in (460800, 115200):
        completed = False
        print(f"Entering USB loader at {device.usb_location}, transfer baud {baud}", flush=True)
        try:
            port = open_port(device)
            try:
                port.timeout = 3
                rom = esptool.ESP32ROM(port, baud=115200)
                try:
                    esp = None
                    for strap_attempt in range(4):
                        rom.connect(attempts=3)
                        mac = bytes(rom.read_mac()).hex(":").upper()
                        if mac != device.mac:
                            raise BenchError(
                                f"USB eFuse MAC mismatch ({mac}). Check the physical socket."
                            )
                        print(f"USB eFuse verified {mac}", flush=True)
                        esp = rom.run_stub()
                        flash_size = esptool.detect_flash_size(esp)
                        if flash_size == "4MB":
                            if baud != 115200:
                                esp.change_baud(baud)
                            break
                        if flash_size is not None or strap_attempt == 3:
                            raise BenchError("Unexpected flash capacity, expected 4 MiB")
                        print(
                            "Flash unreadable after reset (1.8V strapping glitch), retrying loader…",
                            flush=True,
                        )
                        port.baudrate = 115200
                    esp.flash_set_parameters(FLASH_SIZE)
                    # Never let esptool reconnect and write by path without rechecking MAC.
                    esp.WRITE_FLASH_ATTEMPTS = 1
                    partial = writing
                    result = operation(esp)
                    partial = False
                    completed = True
                    return result
                finally:
                    # Do not intentionally boot an unverified or incomplete restore.
                    if not partial:
                        _cleanup(rom.hard_reset, completed=completed, writing=writing)
            finally:
                _cleanup(port.close, completed=completed, writing=writing)
        except (serial.SerialException, esptool.FatalError) as error:
            if baud == 115200:
                if partial:
                    break
                raise BenchError(f"Loader failed at both speeds ({type(error).__name__})") from None
            print(f"Transfer failed ({type(error).__name__}), retrying at 115200", flush=True)
        except (Exception, KeyboardInterrupt) as error:
            if not partial:
                raise
            # Preserve safety failures without exposing raw transport data.
            if isinstance(error, BenchError):
                detail = f"{error} "
            break
    raise BenchError(
        f"{detail}Flash may be partially written. Keep USB connected, confirm the same clock "
        "and retry recover --write with the same verified backup."
    )


def read_images(esp):
    print("Reading 4 MiB flash and independent NVS snapshot…", flush=True)
    image = esp.read_flash(0, FLASH_SIZE)
    nvs = esp.read_flash(NVS, NVS_SIZE)
    if esp.flash_md5sum(0, FLASH_SIZE) != hashlib.md5(image).hexdigest():
        raise BenchError("Device flash digest mismatch")
    check_images(image, nvs)
    return image, nvs


def check_images(image, nvs):
    try:
        table = partitions(image)  # validates length and the actual on-device NVS layout
    except ValueError:
        raise BenchError("Unsupported flash image or NVS partition table") from None
    if image[0x1000] != 0xE9 or not any(
        p["kind"] == 0 and image[p["offset"]] == 0xE9 for p in table
    ):
        raise BenchError("Missing ESP32 bootloader or application image header")
    if nvs != image[NVS : NVS + NVS_SIZE]:
        raise BenchError("NVS does not match full image")


def binding(device):
    return {
        "mac": device.mac,
        "installation_id": device.installation_id,
        "fleet_id": device.fleet_id,
    }


def verify_backup(device, directory: Path, *, firmware=None):
    try:
        manifest = json.loads((directory / "manifest.json").read_text())
        image = (directory / "flash.bin").read_bytes()
        nvs = (directory / "nvs.bin").read_bytes()
        if manifest["identity"] != binding(device) or manifest["sha256"] != {
            "flash.bin": digest(image),
            "nvs.bin": digest(nvs),
        }:
            raise BenchError("Backup identity or SHA-256 mismatch")
        if firmware is not None and manifest.get("firmware") != firmware:
            raise BenchError("Firmware changed since the backup. Run hil backup again.")
    except (OSError, ValueError, TypeError, KeyError):
        raise BenchError("Missing or malformed backup") from None
    check_images(image, nvs)
    return image


def backup(device, status):
    image, nvs = with_loader(device, read_images)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    directory = BACKUPS / device.name / stamp
    directory.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    manifest = {
        "identity": binding(device),
        "usb_location": device.usb_location,
        "firmware": status["firmware_version"],
        "created_utc": stamp,
        "sha256": {"flash.bin": digest(image), "nvs.bin": digest(nvs)},
    }
    # Publish the entire snapshot atomically, only after verifying it on disk.
    with tempfile.TemporaryDirectory(dir=directory.parent) as temp:
        staged = Path(temp) / stamp
        staged.mkdir(mode=0o700)
        (staged / "flash.bin").write_bytes(image)
        (staged / "nvs.bin").write_bytes(nvs)
        (staged / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        verify_backup(device, staged)
        staged.rename(directory)
    return directory


def latest(device):
    candidates = sorted((BACKUPS / device.name).glob("*/manifest.json"))
    if not candidates:
        raise BenchError("No backup. Run hil backup first.")
    return candidates[-1].parent


def write_region(esp, offset: int, data: bytes, name: str = "firmware.bin"):
    source = io.BytesIO(data)
    source.name = name
    args = Namespace(
        addr_filename=[(offset, source)],
        compress=True,
        no_stub=False,
        force=False,
        encrypt=False,
        encrypt_files=None,
        erase_all=False,
        flash_mode="keep",
        flash_freq="keep",
        flash_size="keep",
    )
    esptool.write_flash(esp, args)
    if esp.flash_md5sum(offset, len(data)) != hashlib.md5(data).hexdigest():
        raise BenchError("USB flash write did not verify")


def write_image(esp, image):
    write_region(esp, 0, image, name="flash.bin")


def app_slot_from_backup(backup_image: bytes, slot_name: str) -> tuple[int, int]:
    try:
        table = partitions(backup_image)
    except ValueError:
        raise BenchError("Unsupported partition table in verified backup") from None
    matches = [p for p in table if p["kind"] == 0 and p["label"] == slot_name]
    if len(matches) != 1:
        raise BenchError(f"Expected one '{slot_name}' app partition in backup table")
    return matches[0]["offset"], matches[0]["size"]


def validate_app_binary(firmware_path: Path, max_size: int, *, expected_sha256: str | None = None) -> bytes:
    try:
        data = firmware_path.read_bytes()
    except OSError:
        raise BenchError(f"Cannot read firmware binary: {firmware_path}") from None
    if len(data) < 0x1000 or data[0] != 0xE9:
        raise BenchError("Not a valid ESP32 application binary (missing 0xE9 header)")
    if len(data) > max_size:
        raise BenchError(
            f"Firmware binary ({len(data)} bytes) exceeds app slot capacity ({max_size} bytes)"
        )
    actual_sha = digest(data)
    if expected_sha256 and actual_sha.lower() != expected_sha256.strip().lower():
        raise BenchError(
            f"Firmware SHA-256 mismatch (got {actual_sha}, expected {expected_sha256})"
        )
    return data


def flash_app(
    device,
    firmware_path: Path,
    *,
    slot_name: str,
    backup_dir: Path,
    current_firmware: str,
    write: bool = False,
    confirm_mac: str | None = None,
    expected_sha256: str | None = None,
    expect_version: str | None = None,
    auto_restore: bool = False,
    wait_timeout_s: int = 45,
    timer=time,
):
    if slot_name not in ("ota_0", "ota_1"):
        raise BenchError(f"Unsupported active app slot: {slot_name!r}")
    backup_image = verify_backup(device, backup_dir, firmware=current_firmware)
    offset, slot_size = app_slot_from_backup(backup_image, slot_name)
    app_bytes = validate_app_binary(
        firmware_path, slot_size, expected_sha256=expected_sha256
    )
    app_sha = digest(app_bytes)
    print(
        f"Verified USB app image {firmware_path} ({len(app_bytes)} B, SHA-256 {app_sha}) "
        f"-> {device.name} {slot_name} @ 0x{offset:x} (preserves NVS, Wi-Fi & credentials)"
    )
    if not write:
        print("Dry run. No USB access. Pass --write --confirm-mac <MAC> to flash over USB.")
        return {
            "dry_run": True,
            "slot": slot_name,
            "offset": offset,
            "size": len(app_bytes),
            "sha256": app_sha,
        }
    if confirm_mac != device.mac:
        raise BenchError("USB flash requires --confirm-mac matching the enrolled eFuse MAC")

    with_loader(
        device,
        lambda esp: write_region(esp, offset, app_bytes, name=firmware_path.name),
        writing=True,
    )
    print(
        f"App image verified on {slot_name} (0x{offset:x}). Waiting for {device.name} to reboot and reconnect…"
    )

    from .clock import locate

    deadline = timer.monotonic() + wait_timeout_s
    last_error = "Clock did not reconnect on Wi-Fi after USB flash"
    while timer.monotonic() < deadline:
        timer.sleep(3)
        try:
            clock = locate(device)
            status = clock.ready(device)
            new_version = status["firmware_version"]
            if expect_version and new_version != expect_version:
                raise BenchError(
                    f"Clock booted v{new_version}, expected v{expect_version}"
                )
            print(
                f"USB flash verified: {device.name} is online on v{new_version} "
                f"({status.get('running_partition') or slot_name}, NVS preserved)."
            )
            return {
                "dry_run": False,
                "slot": slot_name,
                "offset": offset,
                "size": len(app_bytes),
                "sha256": app_sha,
                "booted_version": new_version,
            }
        except BenchError as error:
            last_error = str(error)

    if auto_restore:
        print(
            f"Boot verification failed ({last_error}). Auto-restoring full backup over USB…",
            file=sys.stderr,
        )
        recover(device, backup_dir, write=True, confirm_mac=confirm_mac)
        raise BenchError(
            f"USB flash failed boot verification ({last_error}); full backup restored."
        )
    raise BenchError(
        f"USB flash wrote cleanly but post-boot verification failed ({last_error}). "
        f"Restore with: hil recover --device {device.name} --write --confirm-mac {device.mac}"
    )


def recover(device, directory, write=False, confirm_mac=None):
    if directory.resolve().parent != (BACKUPS / device.name).resolve():
        raise BenchError("Choose a backup directory for this clock")
    image = verify_backup(device, directory)
    print(f"Verified full restore source {directory} SHA-256 {digest(image)}")
    if not write:
        print("Dry run. No USB access. A full restore also replaces NVS and LittleFS.")
        return
    if confirm_mac != device.mac:
        raise BenchError("Full restore requires --confirm-mac matching the enrolled eFuse MAC")
    with_loader(device, lambda esp: write_image(esp, image), writing=True)
    print("Full image verified on flash. Run doctor after the clock reconnects.")
