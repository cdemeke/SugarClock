"""Narrow LAN interface. Direct connections only, no proxy or redirect handling."""

import json
import re
import subprocess
from http.client import HTTPConnection, HTTPException

from . import HARDWARE, BenchError
from .registry import Device, check_ip


def cached_ips(mac):
    # macOS arp omits leading zeros and can list the same clock on two interfaces.
    try:
        table = subprocess.run(
            ["arp", "-an"], check=False, capture_output=True, text=True, timeout=3
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    result = []
    for ip, address in re.findall(r"\(([\d.]+)\) at ([\da-fA-F:]+) ", table.stdout):
        if ":".join(o.zfill(2) for o in address.upper().split(":")) == mac:
            result.append(ip)
    return result


class IdentityMismatch(BenchError):
    pass


class Clock:
    def __init__(self, ip: str):
        check_ip(ip)
        self.ip = ip

    def request(
        self,
        path,
        *,
        etag=None,
        brightness=None,
        provider=None,
        method=None,
        json_body=None,
    ):
        headers = {"If-None-Match": etag} if etag else {}
        body = None
        if brightness is not None:
            if (
                path != "config"
                or type(brightness) is not int
                or not 1 <= brightness <= 255
            ):
                raise BenchError("Invalid brightness patch")
            body = json.dumps({"brightness": brightness})
            headers["Content-Type"] = "application/json"
        if provider is not None:
            if path != "config" or body is not None:
                raise BenchError("Invalid provider patch")
            if provider == "restore":
                patch = {"data_source": 1, "server_url": None}
            else:
                match = re.fullmatch(
                    r"https?://([0-9.]+):([1-9][0-9]{0,4})/hil/[0-9a-f]{32}", provider
                )
                if not match or int(match[2]) > 65535:
                    raise BenchError("Invalid lab endpoint")
                check_ip(match[1])
                patch = {"data_source": 0, "server_url": provider}
            headers["Content-Type"] = "application/json"
            body = json.dumps(patch)
        if json_body is not None:
            if body is not None or not isinstance(json_body, dict):
                raise BenchError("Invalid JSON request body")
            headers["Content-Type"] = "application/json"
            body = json.dumps(json_body)
        verb = method or ("POST" if body else "GET")
        conn = HTTPConnection(self.ip, timeout=4)
        try:
            conn.request(verb, "/api/" + path, body, headers)
            response = conn.getresponse()
            data = response.read(65537)
            if len(data) > 65536:
                raise BenchError(f"Oversized /api/{path} response")
            return response.status, response.headers, data
        except (OSError, HTTPException):
            raise BenchError(f"LAN request failed at {self.ip} /api/{path}") from None
        finally:
            conn.close()

    def get(self, path, **kwargs):
        code, _, data = self.request(path, **kwargs)
        if code == 200:
            try:
                payload = json.loads(data)
                if isinstance(payload, dict):
                    return payload
            except ValueError:
                pass
        raise BenchError(f"Invalid /api/{path} response (HTTP {code})")

    def post_json(self, path, payload=None, *, expected_codes=(200,)):
        code, _, data = self.request(path, method="POST", json_body=payload)
        parsed = None
        if data:
            try:
                candidate = json.loads(data)
                if isinstance(candidate, dict):
                    parsed = candidate
            except ValueError:
                pass
        if code not in expected_codes:
            raise BenchError(f"Unexpected /api/{path} response (HTTP {code})")
        return code, parsed or {}

    def identity(self, device: Device):
        status = self.get("status")
        self.verified_debug(device, status)
        return status

    def verified_debug(self, device, status):
        if (
            status.get("installation_id") != device.installation_id
            or status.get("hardware") != HARDWARE
            or status.get("wifi_ip") != self.ip
            or not status.get("firmware_version")
        ):
            raise IdentityMismatch("LAN installation, hardware or Wi-Fi MAC mismatch")
        debug = self.get("debug")
        if debug.get("mac") != device.mac:
            raise IdentityMismatch("Wi-Fi MAC mismatch")
        return debug

    def ready(self, device: Device):
        status = self.identity(device)
        ota = self.get("ota/status")
        if (
            ota.get("state") != "idle"
            or ota.get("pending_verification") is not False
            or ota.get("request_pending") is not False
            or ota.get("current_version") != status["firmware_version"]
            or ota.get("running_partition") not in ("ota_0", "ota_1")
            or ota["running_partition"] != ota.get("boot_partition")
        ):
            raise BenchError("OTA not idle, unverified boot or unexpected partition")
        return status

    def brightness(self):
        value = self.get("config").get("brightness")
        if type(value) is not int or not 1 <= value <= 255:
            raise BenchError("Invalid configured brightness")
        return value

    def set_brightness(self, device, value):
        self.identity(device)
        if (
            self.get("config", brightness=value).get("status") != "ok"
            or self.brightness() != value
        ):
            raise BenchError("Brightness change did not verify")

    def set_weather_enabled(self, device, enabled: bool):
        if type(enabled) is not bool:
            raise BenchError("Invalid weather_enabled value")
        self.identity(device)
        _, resp = self.post_json("config", {"weather_enabled": enabled})
        if resp.get("status") != "ok" or self.get("config").get("weather_enabled") is not enabled:
            raise BenchError("Weather enabled toggle did not verify")

    def display_next(self, device):
        self.identity(device)
        return self.post_json("display/next", expected_codes=(200, 409))

    def display_prev(self, device):
        self.identity(device)
        return self.post_json("display/prev", expected_codes=(200, 409))

    def weather_mock(self, device, *, temp=72.0, description="Clear", condition_id=800):
        self.identity(device)
        _, resp = self.post_json(
            "test/weather-mock",
            {"temp": temp, "description": description, "condition_id": condition_id},
        )
        if resp.get("status") != "ok":
            raise BenchError("Weather mock did not succeed")
        return resp

    def alarm_test(self, device, *, kind="warning", seconds=2, style="chirp"):
        self.identity(device)
        query = f"test/alarm?kind={kind}&seconds={seconds}&style={style}"
        return self.post_json(query, expected_codes=(200, 400))

    def sound_stop(self, device):
        self.identity(device)
        _, resp = self.post_json("test/sound/stop")
        if resp.get("ok") is not True:
            raise BenchError("Sound stop did not succeed")
        return resp

    def ble_identify(self, device):
        self.identity(device)
        _, resp = self.post_json("identify")
        if resp.get("ok") is not True:
            raise BenchError("BLE identify did not succeed")
        return resp

    def restart(self, device):
        self.identity(device)
        _, resp = self.post_json("restart")
        if resp.get("status") != "restarting":
            raise BenchError("Controlled restart did not acknowledge")
        return resp


def locate(device: Device):
    for ip in dict.fromkeys([*cached_ips(device.mac), device.ip]):
        try:
            clock = Clock(ip)
            clock.identity(device)
            return clock
        except BenchError:
            continue
    raise BenchError("No matching LAN identity at cached or registered IP")
