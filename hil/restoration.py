"""Two-field transaction for a confirmed blank generic provider on stock v0.3.10."""

import hashlib
import json
import os
import time
from contextlib import contextmanager

from . import BenchError, flash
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


class Transaction:
    def __init__(self, observer, path):
        self.observer = observer
        self.clock = observer.clock
        self.device = observer.device
        self.path = path
        self.result = "unchanged"

    def read(self):
        port_for(self.device)
        if self.clock.ready(self.device)["firmware_version"] != "0.3.10":
            raise BenchError("Unexpected firmware")
        return self.clock.get("config")

    def restore(self):
        journal = load(self.path)
        if (
            journal.get("identity") != flash.binding(self.device)
            or journal.get("firmware") != "0.3.10"
            or journal.get("original") != {"data_source": 1, "server_url": None}
        ):
            raise BenchError("Wrong restoration journal")
        self.result = "unverified"
        for attempt in range(4):
            try:
                current = self.read()
                if fingerprint(current) == journal["before"]:
                    eligible(current)
                    self.result = "verified"
                    self.path.unlink()
                    sync_parent(self.path)
                    return
                if (
                    attempt == 3
                    or current.get("has_auth_token") is not False
                    or fingerprint({**current, "configuration_saved": True})
                    != journal["temporary"]
                ):
                    break
                # Null clears an empty-before secret. An empty string is ignored.
                self.clock.get("config", provider="restore")
            except (BenchError, OSError):
                pass
            time.sleep(1)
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
        self.result = "unverified"
        atomic(
            self.path,
            {
                "identity": flash.binding(self.device),
                "firmware": "0.3.10",
                "run": run,
                "original": {"data_source": 1, "server_url": None},
                "before": before,
                "temporary": temporary,
            },
        )
        sync_parent(self.path)
        try:
            if fingerprint(self.read()) != before:
                raise BenchError("Concurrent configuration change")
            if (
                self.clock.get("config", provider=origin.url).get("status") != "ok"
                or fingerprint(self.read()) != temporary
            ):
                raise BenchError("Provider switch did not verify")
            yield
        finally:
            self.restore()
