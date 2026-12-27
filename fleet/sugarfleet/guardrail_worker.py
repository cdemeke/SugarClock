"""Background rollout health monitor with deduplicated auto-pause alerting."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import urllib.request

from . import rollouts

log = logging.getLogger(__name__)


def _post_alert_webhook(url: str, payload: dict) -> None:
    data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        resp.read(1024)


class GuardrailMonitor:
    """Periodically checks active stable rollouts for silent-after-start clocks and notifies once per pause."""

    def __init__(
        self,
        database: str,
        *,
        interval_seconds: int = 60,
        webhook_url: str = "",
        alert_handler=None,
        enabled: bool = True,
    ):
        self.database = database
        self.interval_seconds = max(5, int(interval_seconds))
        self.webhook_url = (webhook_url or "").strip()
        self.alert_handler = alert_handler
        self._notified: set[tuple[int, int]] = set()
        self._in_flight: set[tuple[int, int]] = set()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        if enabled:
            threading.Thread(
                target=self._run, name="fleet-rollout-guardrails", daemon=True
            ).start()

    def notify(self, rollout_id: int, reason: str, paused_at: int, metrics: dict | None = None) -> bool:
        key = (int(rollout_id), int(paused_at))
        with self._lock:
            if key in self._notified or key in self._in_flight:
                return False
            self._in_flight.add(key)
        payload = {
            "event": "rollout_auto_paused",
            "rollout_id": int(rollout_id),
            "pause_reason": reason,
            "auto_paused_at": int(paused_at),
            "metrics": metrics or {},
        }
        log.warning(
            "Rollout #%s auto-paused (%s) at %s", rollout_id, reason, paused_at
        )
        try:
            if self.alert_handler is not None:
                self.alert_handler(payload)
            elif self.webhook_url:
                _post_alert_webhook(self.webhook_url, payload)
        except Exception:
            log.exception("Failed to dispatch auto-pause alert for rollout #%s", rollout_id)
            with self._lock:
                self._in_flight.discard(key)
            return False
        with self._lock:
            self._in_flight.discard(key)
            self._notified.add(key)
        return True

    def tick(self, now: int | None = None) -> list[tuple[int, str]]:
        connection = sqlite3.connect(self.database, timeout=5)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 5000")
            paused = rollouts.evaluate_active_rollouts(connection, now=now)
            # Deliver alerts for both newly auto-paused rollouts and any prior
            # auto-paused rollouts whose previous alert delivery failed.
            rows = connection.execute(
                "SELECT id, pause_reason, auto_paused_at FROM rollouts "
                "WHERE kind='stable' AND paused=1 AND auto_paused_at IS NOT NULL"
            ).fetchall()
            for row in rows:
                self.notify(
                    row["id"],
                    row["pause_reason"] or "guardrail_triggered",
                    row["auto_paused_at"],
                )
            return paused
        finally:
            connection.close()

    def _run(self) -> None:
        while not self._stop.wait(self.interval_seconds):
            try:
                self.tick()
            except Exception:
                log.exception("Background rollout guardrail tick failed")

    def stop(self) -> None:
        self._stop.set()


def init_app(app):
    enabled = not app.config.get("TESTING") and bool(
        app.config.get("ROLLOUT_GUARDRAIL_ENABLED", True)
    )
    app.extensions["guardrail_monitor"] = GuardrailMonitor(
        app.config["DATABASE"],
        interval_seconds=app.config.get("ROLLOUT_GUARDRAIL_INTERVAL_SECONDS", 60),
        webhook_url=app.config.get("ROLLOUT_ALERT_WEBHOOK_URL", ""),
        alert_handler=app.config.get("ROLLOUT_ALERT_HANDLER"),
        enabled=enabled,
    )
