"""Local Dev Test allowlist and live Fleet checks. No Fleet write operations."""

import json
import re
import subprocess
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from uuid import UUID

from fleet.client import DEFAULT_BASE_URL, FleetClient, FleetClientError, load_token

from . import HARDWARE, LOCAL, BenchError


VALID_ROLES = ("ai-dev", "ai-stable")


@dataclass(frozen=True)
class Device:
    name: str
    usb_location: str | None
    usb_session: int | None
    mac: str
    ip: str
    fleet_id: int
    installation_id: str
    dev_test_confirmed: bool
    local_only: bool = False
    role: str | None = None

    def __post_init__(self):
        try:
            canonical_id = str(UUID(self.installation_id))
        except (TypeError, ValueError, AttributeError):
            raise BenchError("Invalid Fleet installation UUID") from None
        paired = self.usb_location is not None or self.usb_session is not None
        if paired and (
            type(self.usb_session) is not int
            or self.usb_session <= 0
            or not re.fullmatch(r"\d+-\d+(?:\.\d+)*", self.usb_location or "")
        ):
            raise BenchError("Incomplete USB pairing")
        if (
            self.dev_test_confirmed is not True
            or type(self.local_only) is not bool
            or (self.local_only and not paired)
            or (self.role is not None and self.role not in VALID_ROLES)
            or not re.fullmatch(r"clock-[a-z]+", self.name)
            or not re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", self.mac)
            or canonical_id != self.installation_id
            or type(self.fleet_id) is not int
            or self.fleet_id < 1
        ):
            raise BenchError("Invalid or unconfirmed Dev Test registry entry")
        check_ip(self.ip)

    @property
    def efuse_id(self):
        # ESP.getEfuseMac() prints a little-endian integer in X-Device-Id.
        return bytes.fromhex(self.mac.replace(":", ""))[::-1].hex().upper()

    @property
    def role_label(self):
        if self.role == "ai-dev":
            return "AI Dev"
        if self.role == "ai-stable":
            return "AI Stable"
        return "local AI Dev Test" if self.local_only else "Dev Test"


def check_ip(ip: str):
    try:
        address = IPv4Address(ip)
    except ValueError:
        raise BenchError("Invalid LAN IPv4 address") from None
    if not isinstance(ip, str) or not any(
        address in IPv4Network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    ):
        raise BenchError("Expected a private LAN IPv4 address")


def devices(path: Path = LOCAL / "devices.json") -> dict[str, Device]:
    if not path.exists():
        return {}
    try:
        entries = json.loads(path.read_text())
        if not isinstance(entries, list):
            raise TypeError
        clocks = [Device(**entry) for entry in entries]
    except (TypeError, ValueError, AttributeError):
        raise BenchError("Invalid devices.json, see hil/README.md") from None
    for field in (
        "name",
        "mac",
        "usb_location",
        "usb_session",
        "ip",
        "fleet_id",
        "installation_id",
        "role",
    ):
        values = [getattr(d, field) for d in clocks if getattr(d, field) is not None]
        if len(set(values)) != len(values):
            raise BenchError(f"Duplicate registry field {field}")
    return {d.name: d for d in clocks}


def is_ai_dev(device: Device) -> bool:
    if device.dev_test_confirmed is not True or device.role == "ai-stable":
        return False
    return device.role == "ai-dev" or (device.role is None and device.name == "clock-a")


def resolve_device(registry: dict[str, Device], selector: str) -> Device:
    if selector in registry:
        return registry[selector]
    if selector in VALID_ROLES:
        matches = [d for d in registry.values() if d.role == selector]
        if len(matches) == 1:
            return matches[0]
    raise BenchError(f"Device or role '{selector}' not enrolled")


def verify_fleet(device: Device):
    try:
        client = FleetClient(DEFAULT_BASE_URL, load_token(), timeout=8)
        row = client.request("GET", f"/admin/api/devices/{device.fleet_id}")["device"]
    except subprocess.TimeoutExpired:
        raise BenchError("Fleet token lookup timed out. Check macOS Keychain access.") from None
    except (FleetClientError, KeyError, TypeError, ValueError):
        raise BenchError("Fleet device lookup failed. Check Fleet read access.") from None
    # Nicknames are mutable display metadata. An explicitly enrolled local
    # bench clock can be unnamed, but never inherit another device's name.
    if device.local_only:
        names = ("",)
    elif device.role == "ai-stable":
        names = (
            "AI Stable",
            "AI Stable Test",
            "Dev Test",
            f"Dev Test {device.name[6:].upper()}",
        )
    else:
        names = (
            "Dev Test",
            "AI Dev",
            "AI Dev Test",
            f"Dev Test {device.name[6:].upper()}",
        )
    if (
        not isinstance(row, dict)
        or row.get("id") != device.fleet_id
        or row.get("installation_id") != device.installation_id
        or row.get("hardware") != HARDWARE
        or row.get("verification_state") != "verified"
        or row.get("blocked_at", True) is not None
        or row.get("retired_at", True) is not None
        or row.get("friendly_name") not in names
    ):
        raise BenchError("Fleet record does not match an active verified Dev Test clock")
    return row
