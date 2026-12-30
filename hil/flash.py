"""USB loader operations. Only recover(..., write=True) and flash_app(..., write=True) write to flash."""

import hashlib
import io
import json
import math
import os
import struct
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


def with_loader(device, operation, *, writing=False, validate=None):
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
                    for strap_attempt in range(6):
                        if strap_attempt > 0:
                            rom.hard_reset()
                            time.sleep(0.5)
                        rom.connect(attempts=3)
                        mac = bytes(rom.read_mac()).hex(":").upper()
                        if mac != device.mac:
                            raise BenchError(
                                f"USB eFuse MAC mismatch ({mac}). Check the physical socket."
                            )
                        print(f"USB eFuse verified {mac}", flush=True)
                        if hasattr(rom, "flash_spi_attach"):
                            rom.flash_spi_attach(0)
                        esp = rom.run_stub()
                        flash_size = None
                        for settle in range(3):
                            if settle > 0:
                                time.sleep(0.2)
                            if isinstance(getattr(esp, "cache", None), dict):
                                esp.cache["flash_id"] = None
                            flash_size = esptool.detect_flash_size(esp)
                            if flash_size is not None:
                                break
                            if settle == 0 and hasattr(esp, "read_spiflash_sfdp"):
                                # Standard esptool 4.x XMC SPI flash wake sequence when
                                # SFDP reports an XMC chip in deep power-down after reset.
                                try:
                                    if (
                                        esp.read_spiflash_sfdp(0, 32) == 0x50444653
                                        and esp.read_spiflash_sfdp(0x10, 8) == 0x20
                                    ):
                                        print("Waking XMC SPI flash…", flush=True)
                                        for cmd in (0xB9, 0x79, 0xFF):
                                            esp.run_spiflash_command(cmd)
                                        time.sleep(0.002)
                                        esp.run_spiflash_command(0xAB)
                                        time.sleep(0.00002)
                                except (OSError, esptool.FatalError):
                                    pass
                        if flash_size == "4MB":
                            if baud != 115200:
                                esp.change_baud(baud)
                            break
                        if flash_size is not None or strap_attempt == 5:
                            raise BenchError("Unexpected flash capacity, expected 4 MiB")
                        fid = None
                        try:
                            if hasattr(esp, "flash_id"):
                                fid = hex(esp.flash_id())
                        except Exception:
                            pass
                        print(
                            f"Flash unreadable after reset (flash_id={fid}), retrying loader…",
                            flush=True,
                        )
                        port.baudrate = 115200
                    esp.flash_set_parameters(FLASH_SIZE)
                    # Never let esptool reconnect and write by path without rechecking MAC.
                    esp.WRITE_FLASH_ATTEMPTS = 1
                    # Run any read-only pre-write validation before marking write active,
                    # so a rejected layout cleanly hard-resets the untouched clock.
                    if validate is not None:
                        validate(esp)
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
    slot = status.get("running_partition")
    manifest = {
        "identity": binding(device),
        "usb_location": device.usb_location,
        "firmware": status["firmware_version"],
        "running_partition": slot,
        "created_utc": stamp,
        "sha256": {"flash.bin": digest(image), "nvs.bin": digest(nvs)},
    }
    if slot in EXPECTED_APP_SLOTS:
        try:
            manifest["app_sha256"] = app_sha256_from_backup(image, slot)
        except BenchError:
            pass
    # Publish the entire snapshot atomically, only after verifying it on disk.
    with tempfile.TemporaryDirectory(dir=directory.parent) as temp:
        staged = Path(temp) / stamp
        staged.mkdir(mode=0o700)
        (staged / "flash.bin").write_bytes(image)
        (staged / "nvs.bin").write_bytes(nvs)
        (staged / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        verify_backup(device, staged)
        staged.rename(directory)
    # Clear any pending pre-backup flash marker since this snapshot now reflects live flash.
    (LOCAL / f"{device.name}-flashed.json").unlink(missing_ok=True)
    return directory


def verify_current_app_backup(device, backup_dir: Path, *, firmware: str, active_slot: str) -> str:
    """Verify backup is not stale relative to recent flashes/slot switches and return installed app SHA-256."""
    image = verify_backup(device, backup_dir, firmware=firmware)
    manifest = json.loads((backup_dir / "manifest.json").read_text())
    recorded_slot = manifest.get("running_partition")
    if recorded_slot is not None and recorded_slot != active_slot:
        raise BenchError(
            f"Backup was captured on {recorded_slot}, but clock is running {active_slot}. Run hil backup again."
        )
    flash_marker = LOCAL / f"{device.name}-flashed.json"
    if flash_marker.exists():
        try:
            marker = json.loads(flash_marker.read_text())
            created = datetime.strptime(
                manifest["created_utc"], "%Y%m%dT%H%M%S.%fZ"
            ).replace(tzinfo=UTC).timestamp()
            flashed_at = marker.get("flashed_at")
            if (
                isinstance(flashed_at, bool)
                or not isinstance(flashed_at, (int, float))
                or not math.isfinite(flashed_at)
                or flashed_at <= 0
                or flashed_at >= created
            ):
                raise BenchError(
                    "Clock was flashed after the latest backup (even under the same version). "
                    "Take a fresh post-install backup first (--backup-first or hil backup)."
                )
        except (OSError, ValueError, KeyError, TypeError):
            raise BenchError("Invalid post-flash marker; take a fresh backup first.") from None
    return app_sha256_from_backup(image, active_slot)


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


PART_TABLE_OFFSET = 0x8000
PART_TABLE_SIZE = 0x1000
EXPECTED_APP_SLOTS = {
    "ota_0": (16, 0x10000, 0x1C0000),
    "ota_1": (17, 0x1D0000, 0x1C0000),
}
ESP_APP_DESC_MAGIC = 0xABCD5432


def app_slot_from_backup(backup_image: bytes, slot_name: str) -> tuple[int, int]:
    if slot_name not in EXPECTED_APP_SLOTS:
        raise BenchError(f"Unsupported active app slot: {slot_name!r}")
    expected_subtype, expected_offset, expected_size = EXPECTED_APP_SLOTS[slot_name]
    try:
        table = partitions(backup_image)
    except ValueError:
        raise BenchError("Unsupported partition table in verified backup") from None
    matches = [
        p
        for p in table
        if p["kind"] == 0 and p["subtype"] == expected_subtype and p["label"] == slot_name
    ]
    if len(matches) != 1:
        raise BenchError(f"Expected one '{slot_name}' app partition in backup table")
    slot = matches[0]
    offset, size = slot["offset"], slot["size"]
    if (
        offset % 0x1000 != 0
        or size % 0x1000 != 0
        or offset != expected_offset
        or size != expected_size
        or offset < 0x10000
        or offset + size > FLASH_SIZE
    ):
        raise BenchError(
            f"Unexpected '{slot_name}' layout (0x{offset:x}, size 0x{size:x}); refusing to write"
        )
    slot_end = offset + size
    # Verify non-overlap with protected system regions (bootloader/table/NVS/otadata) and all other partitions.
    if offset < NVS + NVS_SIZE or offset < 0x10000:
        raise BenchError(f"App slot '{slot_name}' overlaps protected system flash")
    for other in table:
        if other is slot:
            continue
        other_start, other_end = other["offset"], other["offset"] + other["size"]
        if not (slot_end <= other_start or offset >= other_end):
            raise BenchError(
                f"App slot '{slot_name}' overlaps partition '{other['label']}'"
            )
    return offset, size


def _parse_esp32_app_length(data: bytes, max_size: int) -> int:
    if len(data) < 0x120 or data[0] != 0xE9:
        raise BenchError("Not a valid ESP32 application binary (missing 0xE9 header)")
    segment_count = data[1]
    hash_appended = data[23]
    if not 1 <= segment_count <= 16 or hash_appended not in (0, 1):
        raise BenchError("Invalid ESP32 application image header")
    # Every ESP32 application image places esp_app_desc_t at offset 0x20
    # (24-byte image header + 8-byte first segment header). Bootloaders do not.
    if struct.unpack_from("<I", data, 0x20)[0] != ESP_APP_DESC_MAGIC:
        raise BenchError(
            "Binary is not an ESP32 application image (missing esp_app_desc magic; refusing bootloader/data binary)"
        )
    pos = 24
    checksum = 0xEF
    limit = min(len(data), max_size)
    for _ in range(segment_count):
        if pos + 8 > limit:
            raise BenchError("Truncated ESP32 application segment header")
        _, seg_len = struct.unpack_from("<II", data, pos)
        pos += 8
        if seg_len == 0 or pos + seg_len > limit:
            raise BenchError("Invalid or truncated ESP32 application segment")
        for b in data[pos : pos + seg_len]:
            checksum ^= b
        pos += seg_len
    padded_end = ((pos + 16) // 16) * 16
    total_end = padded_end + (32 if hash_appended else 0)
    if total_end > limit or data[padded_end - 1] != checksum:
        raise BenchError("ESP32 application image checksum mismatch")
    if hash_appended:
        if hashlib.sha256(data[:padded_end]).digest() != data[padded_end:total_end]:
            raise BenchError("ESP32 application embedded SHA-256 verification failed")
    return total_end


def validate_app_binary(
    firmware_path: Path, max_size: int, *, expected_sha256: str | None = None
) -> bytes:
    try:
        data = firmware_path.read_bytes()
    except OSError:
        raise BenchError(f"Cannot read firmware binary: {firmware_path}") from None
    if len(data) > max_size:
        raise BenchError(
            f"Firmware binary ({len(data)} bytes) exceeds app slot capacity ({max_size} bytes)"
        )
    total_end = _parse_esp32_app_length(data, max_size)
    if len(data) != total_end:
        raise BenchError("Unexpected trailing bytes in ESP32 application image")
    actual_sha = digest(data)
    if expected_sha256 and actual_sha.lower() != expected_sha256.strip().lower():
        raise BenchError(
            f"Firmware SHA-256 mismatch (got {actual_sha}, expected {expected_sha256})"
        )
    return data


def app_sha256_from_backup(backup_image: bytes, slot_name: str) -> str:
    """Independently compute the exact SHA-256 of the installed ESP32 app image in a verified backup."""
    offset, slot_size = app_slot_from_backup(backup_image, slot_name)
    slot_data = backup_image[offset : offset + slot_size]
    total_end = _parse_esp32_app_length(slot_data, slot_size)
    return digest(slot_data[:total_end])


def _record_flash_invalidation(device, *, slot: str, sha256: str | None = None) -> None:
    """Atomically persist a post-flash invalidation marker before any flash write; fail closed on I/O errors."""
    try:
        LOCAL.mkdir(parents=True, mode=0o700, exist_ok=True)
        marker_path = LOCAL / f"{device.name}-flashed.json"
        payload = json.dumps(
            {
                "identity": binding(device),
                "slot": slot,
                "sha256": sha256,
                "flashed_at": time.time(),
            },
            indent=2,
        ) + "\n"
        with tempfile.NamedTemporaryFile(mode="w", dir=LOCAL, delete=False) as tmp:
            try:
                tmp.write(payload)
                tmp.flush()
                os.fsync(tmp.fileno())
                os.chmod(tmp.name, 0o600)
                os.replace(tmp.name, marker_path)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
    except OSError as error:
        raise BenchError(
            f"Unable to persist pre-write flash invalidation marker ({type(error).__name__})"
        ) from None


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

    expected_table_bytes = backup_image[PART_TABLE_OFFSET : PART_TABLE_OFFSET + PART_TABLE_SIZE]

    def _validate_live_table(esp):
        live_table = esp.read_flash(PART_TABLE_OFFSET, PART_TABLE_SIZE)
        if live_table != expected_table_bytes:
            raise BenchError(
                "Live partition table does not match verified backup; refusing to write"
            )

    # Persist invalidation marker BEFORE writing flash (and fail closed on I/O error)
    # so even an interrupted write or reset failure invalidates older same-version backups.
    _record_flash_invalidation(device, slot=slot_name, sha256=app_sha)
    with_loader(
        device,
        lambda esp: write_region(esp, offset, app_bytes, name=firmware_path.name),
        writing=True,
        validate=_validate_live_table,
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
            ota = clock.get("ota/status")
            running_slot = ota.get("running_partition")
            boot_slot = ota.get("boot_partition")
            if running_slot != slot_name or boot_slot != slot_name:
                raise BenchError(
                    f"Clock booted from {running_slot}/{boot_slot}, expected written slot {slot_name}"
                )
            new_version = status["firmware_version"]
            if expect_version and new_version != expect_version:
                raise BenchError(
                    f"Clock booted v{new_version}, expected v{expect_version}"
                )
            print(
                f"USB flash verified: {device.name} is online on v{new_version} "
                f"({running_slot}, NVS preserved)."
            )
            return {
                "dry_run": False,
                "slot": slot_name,
                "offset": offset,
                "size": len(app_bytes),
                "sha256": app_sha,
                "booted_version": new_version,
                "running_partition": running_slot,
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
    _record_flash_invalidation(device, slot="full_flash", sha256=digest(image))
    with_loader(device, lambda esp: write_image(esp, image), writing=True)
    print("Full image verified on flash. Run doctor after the clock reconnects.")
