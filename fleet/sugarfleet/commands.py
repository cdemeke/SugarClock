"""Audited device command queue shared by administrator actions and check-ins."""

import uuid

from .util import json_text
from .validation import validate_command


def enqueue(connection, device_id, command_type, payload, actor, now, expires_at):
    validate_command(command_type, payload)
    command_id = str(uuid.uuid4())
    summary = {
        "command_id": command_id,
        "type": command_type,
        "override_window": bool(payload.get("override_window")),
    }
    audit = connection.execute(
        "INSERT INTO audit_events (administrator, action, target_device_id, summary_json, created_at, result) "
        "VALUES (?, 'queue_command', ?, ?, ?, 'queued')",
        (actor, device_id, json_text(summary), now),
    )
    connection.execute(
        "INSERT INTO commands (id, device_id, type, payload_json, created_at, expires_at, administrator, audit_event_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            command_id,
            device_id,
            command_type,
            json_text(payload),
            now,
            expires_at,
            actor,
            audit.lastrowid,
        ),
    )
    return {"id": command_id, "status": "queued", "expires_at": expires_at}
