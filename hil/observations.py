"""GET-only telemetry. Only typed, explicitly selected fields leave this module."""

import time
from typing import Protocol

from . import BenchError
from .clock import IdentityMismatch, locate
from .framebuffer import Framebuffer
from .registry import verify_fleet

SCREENS = [
    "BOOT",
    "GLUCOSE",
    "TIME",
    "WEATHER",
    "TIMER",
    "STOPWATCH",
    "SYSMON",
    "COUNTDOWN",
    "TREND",
    "MESSAGE",
    "NOTIFY",
    "STALE",
    "NO_DATA",
    "NO_WIFI",
    "NO_CFG",
    "SETUP_AP",
    "NET_LIMITED",
    "DATE",
    "CONNECTION_INFO",
    "AMBIENT_CREATURE",
    "UNKNOWN",
]
OTA = [
    "idle",
    "checking",
    "update_available",
    "deferred",
    "downloading",
    "verifying",
    "pending_reboot",
    "error",
    "unknown",
]
ALERTS = {"STALE", "NO_DATA", "NET_LIMITED", "NO_WIFI", "SETUP_AP", "NO_CFG"}


def number(value, low=0, high=2**32 - 1):
    return value if type(value) is int and low <= value <= high else None


def choice(value, allowed):
    return value if isinstance(value, str) and value in allowed else None


def flag(value):
    return value if type(value) is bool else None


def settings(config):
    return {
        "poll_s": number(config.get("poll_interval"), 15, 3600),
        "stale_min": number(config.get("stale_timeout_min"), 5, 60),
        "source": number(config.get("data_source"), 0, 3),
        "enabled": flag(config.get("glucose_enabled")),
    }


def metrics(status, debug, ota, wifi, cfg):
    age = number(status.get("data_age_sec"))
    valid = flag(status.get("valid"))
    failures = number(debug.get("failure_count"))
    code = number(debug.get("last_http_code"), -1000, 599)
    stale = None
    if valid and None not in (age, failures, *cfg.values()) and cfg["enabled"]:
        stale = cfg["source"] != 2 and (
            failures >= 5
            or age >= cfg["stale_min"] * 60
            or age > max(420, 360 + cfg["poll_s"])
        )
    probes = wifi.get("checks")
    if not isinstance(probes, dict):
        probes = {}
    return dict(
        uptime_s=number(status.get("uptime_sec")),
        wifi=flag(status.get("wifi_connected")),
        rssi=number(status.get("wifi_rssi"), -127, 0),
        free_heap=number(debug.get("free_heap")),
        min_heap=number(debug.get("min_free_heap")),
        largest_block=number(debug.get("largest_free_block")),
        age_s=age,
        valid=valid,
        stale=stale,
        failures=failures,
        http=code,
        ever_received=flag(debug.get("ever_received")),
        screen=choice(status.get("state"), SCREENS),
        mode=choice(debug.get("user_mode"), SCREENS),
        ota=choice(ota.get("state"), OTA),
        pending_verification=flag(ota.get("pending_verification")),
        request_pending=flag(ota.get("request_pending")),
        ap=flag(wifi.get("ap_active")),
        **{
            k: choice(probes.get(k), ("unknown", "ok", "fail"))
            for k in ("dns", "data", "ntp")
        },
    )


class Visual(Protocol):
    def capture(self): ...


class Observer:
    def __init__(self, device, clock, firmware, cfg):
        self.device, self.clock, self.firmware, self.cfg = device, clock, firmware, cfg
        self.poll_fleet = True
        self.poll_config = False
        self.fleet_at = self.config_at = self.seen = self.connectivity = None
        self.rediscover = False

    def visual(self) -> Visual:
        return Framebuffer(self.clock, self.device)

    def sample(self, now, expected=None):
        row = dict(
            at=now,
            lan="unreachable",
            latency_ms=None,
            firmware=None,
            boot=None,
            fleet_age_s=None,
            fleet="unavailable",
            fleet_probe_s=None,
            **metrics({}, {}, {}, {}, self.cfg),
        )
        if self.poll_fleet and (self.fleet_at is None or now - self.fleet_at >= 120):
            self.fleet_at = now
            try:
                fleet = verify_fleet(self.device)
                self.seen = number(fleet.get("last_seen"))
                self.connectivity = choice(
                    fleet.get("connectivity"),
                    ("online", "delayed", "offline", "dormant"),
                )
            except (BenchError, OSError, ValueError):
                self.seen = None
        if not self.poll_fleet:
            row["fleet"] = "not_sampled"
        elif self.fleet_at is not None:
            row["fleet_probe_s"] = now - self.fleet_at
        if self.poll_fleet and self.seen is not None and self.seen <= now + 10:
            age = row["fleet_age_s"] = max(0, now - self.seen)
            # Keep the last confirmed classification between Fleet reads.
            row["fleet"] = self.connectivity or (
                "online" if age < 600 else "delayed" if age < 1800 else "offline"
            )
        try:
            if self.rediscover:
                self.clock = locate(self.device)
            start = time.monotonic()
            status = self.clock.get("status")
            row["latency_ms"] = round(1000 * (time.monotonic() - start))
            row["lan"] = "incomplete"
            debug = self.clock.verified_debug(self.device, status)
            if status["firmware_version"] != self.firmware:
                row["lan"] = "firmware_changed"
                return row
        except IdentityMismatch:
            row["lan"] = "identity_mismatch"
            self.rediscover = True
            return row
        except (BenchError, RecursionError):
            self.rediscover = True
            return row
        self.rediscover = False
        if expected is not None:
            row["synthetic_match"] = (
                status.get("glucose") == expected and debug.get("raw_force_mode") == 1
            )

        def optional(path):
            try:
                return self.clock.get(path)
            except (BenchError, RecursionError):
                return {}

        row.update(
            lan="ok",
            firmware=self.firmware,
            **metrics(
                status, debug, optional("ota/status"), optional("wifi/status"), self.cfg
            ),
        )
        if self.poll_config and (self.config_at is None or now - self.config_at >= 120):
            self.config_at = now
            live_cfg = optional("config")
            if live_cfg:
                parsed = settings(live_cfg)
                if parsed["source"] is not None and parsed["enabled"] is not None:
                    row["config_probe"] = "ok"
                    row["source"] = parsed["source"]
                    row["glucose_enabled"] = parsed["enabled"]
                else:
                    row["config_probe"] = "failed"
            else:
                row["config_probe"] = "failed"
        return row


def conditions(row):
    # Unknown observations never close an incident.
    result = {"lan": row["lan"] != "ok"}
    if row["fleet"] != "not_sampled":
        result["fleet_probe"] = row["fleet"] == "unavailable"
    if result.get("fleet_probe") is False:
        result["fleet"] = row["fleet"] != "online"
    if row["lan"] == "ok":
        if row["failures"] is not None:
            result["provider"] = row["failures"] > 0
        if row["valid"] is not None:
            result["invalid"] = not row["valid"]
        if row["stale"] is not None:
            result["stale"] = row["stale"]
            result["stale_http_200"] = (
                row["stale"] and row["http"] == 200 and not row["failures"]
            )
        if row["screen"]:
            result["display"] = row["screen"] in ALERTS
        if row["wifi"] is not None:
            result["wifi"] = not row["wifi"]
    return result


class Timeline:
    def __init__(self, interval):
        self.interval = interval
        self.open = {}
        self.previous = self.last_up = self.boot = None
        self.retry_frame_at = 0

    def observe(self, row, *, configuration_wait=False):
        now = row["at"]
        events = []
        if self.previous and now - self.previous["at"] > self.interval * 2 + 5:
            events.append(
                {
                    "event": "configuration_wait"
                    if configuration_wait
                    else "monitor_gap",
                    "seconds": now - self.previous["at"],
                }
            )
        up = row["uptime_s"]
        if up is not None:
            if self.last_up:
                before, t = self.last_up
                if up < before or up - before < now - t - 10:
                    events.append({"event": "reset"})
                    self.boot = None
            self.last_up = (up, now)
        if row["boot"]:
            if self.boot and row["boot"] != self.boot:
                events.append({"event": "reset"})
            self.boot = row["boot"]
        for name, failed in conditions(row).items():
            if failed and name not in self.open:
                self.open[name] = now
                events.append({"event": name})
            elif not failed and name in self.open:
                events.append(
                    {"event": name + "_recovered", "seconds": now - self.open.pop(name)}
                )
        if self.previous:
            for key in ("screen", "ota", "fleet", "lan"):
                if row[key] != self.previous[key] and row[key] is not None:
                    events.append({"event": key + "_change", "value": row[key]})
        self.previous = row
        return events
