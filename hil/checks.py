"""Bench checks never persist raw serial, config, status or debug bodies."""

import time
from datetime import UTC, datetime

from . import LOCAL, BenchError
from .framebuffer import Framebuffer
from .usb import open_port, port_for


def uptime(clock, device):
    value = clock.identity(device).get("uptime_sec")
    if type(value) is not int or value < 0:
        raise BenchError("Invalid clock uptime")
    return value


def observe(clock, device, visual):
    epoch = visual.capture().epoch
    before = uptime(clock, device)
    received = 0
    with open_port(device) as port:
        start = time.monotonic()
        while time.monotonic() - start < 3:
            received += len(port.read(512))
        during = uptime(clock, device)
    time.sleep(1.25)
    after = uptime(clock, device)
    frame = visual.capture()
    print(f"Serial {received} bytes, uptime {before} → {during} → {after} s")
    if not before < during < after or epoch != frame.epoch:
        raise BenchError("Serial continuity failed. Uptime or boot epoch changed unexpectedly.")
    return frame


def doctor(clock, device):
    clock.brightness()
    print("GET status, debug, config and ota/status OK")
    print(f"Live Fleet #{device.fleet_id} matches the local Dev Test allowlist (GET only)")
    if device.local_only:
        print("Local AI Dev Test only. Fleet deployment allowlist unverified.")
    visual = Framebuffer(clock, device)
    try:
        port_for(device)
    except BenchError as error:
        serial_error = error
        visual.capture()
        frame = visual.capture()
    else:
        serial_error = None
        frame = observe(clock, device, visual)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    path = LOCAL / "frames" / f"{device.name}-fleet-{device.fleet_id}-{stamp}.png"
    frame.render(path)
    print(f"Framebuffer {frame.etag} {path}", flush=True)
    if serial_error:
        raise BenchError(f"Serial check blocked. {serial_error}")


def roundtrip(clock, device):
    original = clock.brightness()
    temporary = original + 1 if original < 255 else 254
    marker = LOCAL / f"{device.name}-restore.txt"
    if marker.exists():
        raise BenchError(f"Resolve the prior restoration first. See {marker}")
    marker.write_text(f"{device.installation_id} original brightness {original}\n")
    try:
        clock.set_brightness(device, temporary)
    finally:
        # A timed-out POST could still have taken effect. Read back even on error.
        for attempt in range(3):
            try:
                clock.identity(device)
                if clock.brightness() != original:
                    clock.set_brightness(device, original)
                marker.unlink()
                break
            except BenchError:
                if attempt == 2:
                    raise BenchError(
                        f"RESTORE UNVERIFIED. Original brightness {original}, see {marker}"
                    )
                time.sleep(1)
    print(f"Verified /api/config brightness {original} → {temporary} → {original}")
