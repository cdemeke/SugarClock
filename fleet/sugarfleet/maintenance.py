"""Apply the fleet default only against fresh, matching check-in telemetry."""

import json

from . import rollouts
from .commands import enqueue
from .util import ApiError, now_epoch
from .validation import validate_maintenance_window

FACTORY = ("03:00", "04:00")
DAYS = list(range(7))
MANAGED_WINDOW_CAPABILITY = "fleet_managed_window_v1"


def supported(device):
    if not rollouts.compatible(device) or device["verification_state"] != "verified":
        return False
    return MANAGED_WINDOW_CAPABILITY in json.loads(device["capabilities_json"] or "[]")


def policy(db):
    row = db.execute("SELECT * FROM maintenance_default WHERE id=1").fetchone()
    return dict(row) if row else dict(revision=0, start=FACTORY[0], end=FACTORY[1])


def save(db, value, actor):
    if set(value) != {"start", "end", "revision"} or type(value["revision"]) is not int:
        raise ApiError("invalid_window", "Provide start, end and current revision")
    start, end = value["start"], value["end"]
    validate_maintenance_window(
        dict(start=start, end=end, timezone="UTC", days=DAYS, automatic_install=True)
    )
    if start == end or not start.isascii() or not end.isascii():
        raise ApiError("invalid_window", "Choose distinct local start and end times")
    with db:
        db.execute("BEGIN IMMEDIATE")
        old = policy(db)
        if old["revision"] != value["revision"]:
            raise ApiError(
                "window_changed", "Schedule changed. Refresh before editing.", 409
            )
        if (start, end) == (old["start"], old["end"]):
            return
        db.execute(
            "INSERT OR REPLACE INTO maintenance_default(id,revision,start,end,administrator,changed_at) VALUES(1,?,?,?,?,?)",
            (old["revision"] + 1, start, end, actor, now_epoch()),
        )
        rollouts.audit(
            db,
            actor,
            "change_maintenance_default",
            {
                "revision": old["revision"] + 1,
                "previous": [old["start"], old["end"]],
                "window": [start, end],
            },
        )


def classify(device, window, managed, rule):
    if not window or not supported(device):
        return "unsupported"
    if window.get("automatic_install") is not True:
        return "disabled"
    if sorted(window["days"]) != DAYS:
        return "custom"
    current = window["start"], window["end"]
    desired = rule["start"], rule["end"]
    eligible = {FACTORY}
    if managed:
        eligible.add((managed["start"], managed["end"]))
        eligible.add((managed["previous_start"], managed["previous_end"]))
    if current not in eligible:
        return "custom"
    if current == desired:
        return "confirmed"
    if managed and managed["revision"] == rule["revision"]:
        if managed["status"] in ("queued", "delivered"):
            return "sent"
        if managed["status"] == "failed":
            return "failed"
        if managed["status"] == "expired" and current == (
            managed["previous_start"],
            managed["previous_end"],
        ):
            return "waiting"
        return "unconfirmed"
    return "waiting"


JOIN = """ LEFT JOIN managed_windows m ON m.device_id=d.id
           LEFT JOIN commands c ON c.id=m.command_id """


def overview(db):
    rule = policy(db)
    counts = dict.fromkeys(
        (
            "confirmed",
            "waiting",
            "sent",
            "unconfirmed",
            "failed",
            "disabled",
            "custom",
            "unsupported",
        ),
        0,
    )
    for row in db.execute(
        "SELECT d.*,m.device_id,m.revision,m.previous_start,m.previous_end,m.start,m.end,c.status FROM devices d"
        + JOIN
        + "WHERE d.retired_at IS NULL AND d.blocked_at IS NULL"
    ):
        window = json.loads(row["maintenance_window_json"] or "null")
        state = classify(row, window, row if row["device_id"] else None, rule)
        counts[state] += 1
    return {k: rule[k] for k in ("start", "end", "revision")} | {"counts": counts}


def reconcile(db, device, window, now):
    """Run inside the authenticated check-in transaction, before delivery."""
    rule = policy(db)
    if not rule["revision"]:
        return
    managed = db.execute(
        "SELECT m.*,c.status,c.payload_json,c.audit_event_id FROM managed_windows m "
        "LEFT JOIN commands c ON c.id=m.command_id WHERE m.device_id=?",
        (device["id"],),
    ).fetchone()
    state = classify(device, window, managed, rule)
    # A manual preference command takes precedence. Never resend an obsolete
    # automatic command after a local opt-out or a timezone/schedule change.
    conflict = db.execute(
        "SELECT 1 FROM commands WHERE device_id=? AND status IN ('queued','delivered') "
        "AND type IN ('set_maintenance_window','ota_pause','config_patch') AND id!=? LIMIT 1",
        (device["id"], (managed and managed["command_id"]) or ""),
    ).fetchone()
    if managed and managed["status"] in ("queued", "delivered"):
        if (
            state == "sent"
            and not conflict
            and json.loads(managed["payload_json"])["timezone"] == window["timezone"]
        ):
            return
        db.execute(
            "UPDATE commands SET status='expired' WHERE id=?", (managed["command_id"],)
        )
        db.execute(
            "UPDATE audit_events SET result='expired' WHERE id=?",
            (managed["audit_event_id"],),
        )
        if (
            state == "sent"
            and not conflict
            and window
            and (window["start"], window["end"])
            == (managed["previous_start"], managed["previous_end"])
        ):
            state = "waiting"
    if state != "waiting" or conflict:
        return
    payload = dict(
        timezone=window["timezone"],
        days=window["days"],
        start=rule["start"],
        end=rule["end"],
        automatic_install=True,
    )
    command = enqueue(
        db,
        device["id"],
        "set_maintenance_window",
        payload,
        rule["administrator"],
        now,
        now + 86400,
    )
    db.execute(
        "INSERT OR REPLACE INTO managed_windows(device_id,revision,command_id,previous_start,previous_end,start,end) VALUES(?,?,?,?,?,?,?)",
        (
            device["id"],
            rule["revision"],
            command["id"],
            window["start"],
            window["end"],
            rule["start"],
            rule["end"],
        ),
    )
