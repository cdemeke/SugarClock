"""Two-field transaction for a confirmed blank generic provider on stock v0.3.10."""

import hashlib
import json
import os
import signal
import time
from contextlib import contextmanager

from . import BenchError, flash
from .clock import locate
from .evidence import atomic, load
from .observations import settings
from .usb import port_for


def eligible(c):
    # config_patch also normalizes invalid default modes, so reject those.
    cfg = settings(c)
    if (
        c.get("configuration_saved") is not True
        or c.get("has_server_url") is not False
        or c.get("has_auth_token") is not False
        or cfg["source"] != 1
        or not cfg["enabled"]
        or c.get("has_dexcom_password") is not True
        or not c.get("dexcom_username")
        or c.get("use_mmol") is not False
        or None in cfg.values()
        or c.get("default_mode") not in (0, 1, 2, 3)
        or (c["default_mode"] == 1 and not c.get("time_display_enabled"))
        or (c["default_mode"] == 3 and not c.get("ambient_enabled"))
        or not (c.get("thresh_low", 111) < 111 and 112 < c.get("thresh_high", 112))
        or (
            c.get("alert_enabled")
            and not (c.get("alert_low", 111) < 111 and 112 < c.get("alert_high", 112))
        )
    ):
        raise BenchError(
            "Unsafe or unsupported original configuration. No provider switch."
        )


def fingerprint(c):
    # Never serialize the raw config to disk. Include secret presence flags.
    return hashlib.sha256(
        json.dumps(c, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def sync_parent(path):
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def protect_restore():
    # CLI runs on the main thread. A second interrupt must not interrupt rollback.
    previous = {}
    try:
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            previous[sig] = signal.signal(sig, signal.SIG_IGN)
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


class Transaction:
    def __init__(self, observer, path):
        self.observer = observer
        self.device = observer.device
        self.path = path
        self.result = "unchanged"

    def _firmware(self):
        fw = getattr(self.observer, "firmware", None)
        if fw:
            return fw
        return self.observer.clock.ready(self.device).get("firmware_version")

    def read(self, *, restoring=False):
        if not restoring:
            port_for(self.device)
        expected = getattr(self.observer, "firmware", None)
        actual = self.observer.clock.ready(self.device)["firmware_version"]
        if expected and actual != expected:
            raise BenchError("Unexpected firmware")
        return self.observer.clock.get("config")

    @protect_restore()
    def restore(self):
        try:
            journal = load(self.path)
        except (OSError, ValueError):
            raise BenchError("Missing or invalid restoration journal") from None
        expected = getattr(self.observer, "firmware", None)
        if (
            journal.get("identity") != flash.binding(self.device)
            or not journal.get("firmware")
            or (expected and journal.get("firmware") != expected)
            or journal.get("original") != {"data_source": 1, "server_url": None}
        ):
            raise BenchError("Wrong restoration journal")
        self.result = "unverified"
        # Back off across AP roaming and busy OTA. Limit POSTs separately
        # from read retries so an ambiguous acknowledgement never floods NVS.
        posts = 0
        for delay in (0, 1, 2, 4, 8, 15, *([30] * 10)):
            if delay:
                time.sleep(delay)
            try:
                current = self.read(restoring=True)
                if fingerprint(current) == journal["before"]:
                    eligible(current)
                    self.result = "verified"
                    self.path.unlink()
                    sync_parent(self.path)
                    return
                if (
                    posts >= 3
                    or current.get("has_auth_token") is not False
                    or fingerprint({**current, "configuration_saved": True})
                    != journal["temporary"]
                ):
                    break
                # Null clears an empty-before secret. An empty string is ignored.
                posts += 1
                self.observer.clock.get("config", provider="restore")
            except (BenchError, OSError):
                # DHCP may have moved the clock. locate verifies LAN identity,
                # then the next attempt rechecks OTA, version and fingerprint.
                try:
                    self.observer.clock = locate(self.device)
                except BenchError:
                    continue
        raise BenchError(
            "RESTORE UNVERIFIED. Preserve journal and run scenario recover."
        )

    @contextmanager
    def switch(self, origin, run):
        if self.path.exists():
            raise BenchError("Pending restoration. Use scenario recover.")
        original = self.read()
        eligible(original)
        if settings(original) != self.observer.cfg:
            raise BenchError("Settings changed during preflight")
        before = fingerprint(original)
        temporary = fingerprint({**original, "data_source": 0, "has_server_url": True})
        if fingerprint(self.read()) != before:
            raise BenchError("Concurrent configuration change")
        self.result = "unverified"
        atomic(
            self.path,
            {
                "identity": flash.binding(self.device),
                "firmware": self._firmware(),
                "run": run,
                "original": {"data_source": 1, "server_url": None},
                "before": before,
                "temporary": temporary,
            },
        )
        sync_parent(self.path)
        try:
            if (
                self.observer.clock.get("config", provider=origin.url).get("status")
                != "ok"
                or fingerprint(self.read()) != temporary
            ):
                raise BenchError("Provider switch did not verify")
            yield
        finally:
            self.restore()
