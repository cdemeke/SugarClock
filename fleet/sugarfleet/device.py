"""Authenticated polling API used by clocks."""

import json
import sqlite3

from flask import Blueprint, current_app, request

from .db import (
    HeartbeatBuffer,
    discard_heartbeat,
    enqueue_heartbeat,
    flush_heartbeats,
    flush_heartbeats_for_db,
    get_db,
    get_heartbeat_buffer,
)
from .enrollment import registration_rate_allowed
from . import telemetry, rollouts
from .geolocation import geolocation_from_headers, public_ip
from .security import (
    credential_hash_needs_upgrade,
    hash_device_credential,
    valid_device_credential,
    verify_device_credential,
)
from .util import (
    ApiError,
    effective_idle_checkin_seconds,
    error_response,
    json_body,
    json_text,
    now_epoch,
    valid_uuid,
)
from .validation import validate_checkin, validate_register, validate_result

bp = Blueprint("device", __name__, url_prefix="/device/v1")


def _refresh_detected_location(device, now):
    """Populate or queue best-effort coarse geolocation without retaining the source IP."""
    if not current_app.config["IP_GEOLOCATION_ENABLED"]:
        return
    provider = current_app.config["GEOLOCATION_PROVIDER"]
    if provider == "off":
        return
    checked_at = device["detected_location_checked_at"] or 0
    refresh_seconds = current_app.config["IP_GEOLOCATION_REFRESH_SECONDS"]
    if checked_at and now - checked_at < refresh_seconds:
        return
    if provider in ("auto", "cloudflare") and current_app.config["TRUST_PROXY_HEADERS"]:
        location = geolocation_from_headers(request.headers)
        if location is not None:
            connection = get_db()
            try:
                connection.execute(
                    "UPDATE devices SET detected_city=?, detected_region=?, detected_country_code=?, "
                    "detected_location_checked_at=? WHERE id=?",
                    (
                        location["city"],
                        location["region"],
                        location["country_code"],
                        now,
                        device["id"],
                    ),
                )
                connection.commit()
                telemetry.invalidate_overview_cache(connection)
            except sqlite3.Error:
                if connection.in_transaction:
                    connection.rollback()
            return
    if provider == "cloudflare":
        return
    if (
        provider == "auto"
        and not current_app.config["TRUSTED_PROXY_HOPS"]
        and not current_app.config.get("TESTING")
    ):
        return
    address = public_ip(request.remote_addr)
    if not address:
        return
    current_app.extensions["location_worker"].submit(device["id"], address, now)


def _credential():
    authorization = request.headers.get("Authorization", "")
    if not authorization.startswith("Bearer "):
        raise ApiError(
            "device_auth_required", "Bearer device credential is required", 401
        )
    credential = authorization[7:]
    if not valid_device_credential(credential):
        raise ApiError("invalid_device_credential", "device credential is invalid", 401)
    return credential


def _authenticated_device(installation_id):
    credential = _credential()
    device = (
        get_db()
        .execute("SELECT * FROM devices WHERE installation_id = ?", (installation_id,))
        .fetchone()
    )
    if device is None or not verify_device_credential(
        credential,
        device["credential_hash"],
        current_app.config["DEVICE_CREDENTIAL_PEPPER"],
    ):
        raise ApiError("invalid_device_credential", "device credential is invalid", 401)
    if credential_hash_needs_upgrade(device["credential_hash"]):
        connection = get_db()
        connection.execute(
            "UPDATE devices SET credential_hash=? WHERE id=?",
            (
                hash_device_credential(
                    credential, current_app.config["DEVICE_CREDENTIAL_PEPPER"]
                ),
                device["id"],
            ),
        )
        connection.commit()
    if device["retired_at"] is not None:
        raise ApiError("device_retired", "device enrollment is retired", 403)
    if device["blocked_at"] is not None:
        raise ApiError("device_blocked", "device is blocked", 403)
    return device


@bp.errorhandler(ApiError)
def handle_api_error(error):
    return error_response(error)


@bp.post("/register")
def register():
    value = json_body()
    validate_register(value)
    credential = _credential()
    connection = get_db()
    if connection.execute(
        "SELECT 1 FROM blocked_identities WHERE installation_id=?",
        (value["installation_id"],),
    ).fetchone():
        raise ApiError("device_blocked", "device is blocked", 403)
    existing = connection.execute(
        "SELECT * FROM devices WHERE installation_id = ?", (value["installation_id"],)
    ).fetchone()
    now = now_epoch()
    if existing:
        if not verify_device_credential(
            credential,
            existing["credential_hash"],
            current_app.config["DEVICE_CREDENTIAL_PEPPER"],
        ):
            raise ApiError(
                "installation_already_registered",
                "installation ID is already registered",
                409,
            )
        if existing["retired_at"] is not None:
            raise ApiError("device_retired", "device enrollment is retired", 403)
        credential_hash = existing["credential_hash"]
        if credential_hash_needs_upgrade(credential_hash):
            credential_hash = hash_device_credential(
                credential, current_app.config["DEVICE_CREDENTIAL_PEPPER"]
            )
        flush_heartbeats(connection, device_id=existing["id"])
        connection.execute(
            "UPDATE devices SET last_seen=?, hardware=?, firmware_version=?, timezone=?, management_protocol=?, "
            "credential_hash=? "
            "WHERE id=?",
            (
                now,
                value["hardware"],
                value["firmware_version"],
                value["timezone"],
                value["management_protocol"],
                credential_hash,
                existing["id"],
            ),
        )
        connection.commit()
        telemetry.invalidate_overview_cache(connection)
        status = "already_registered"
        response_status = 200
    else:
        if not registration_rate_allowed(request.remote_addr, now):
            raise ApiError(
                "registration_rate_limited", "too many enrollment attempts", 429
            )
        connection.execute("BEGIN IMMEDIATE")
        try:
            # Another worker may have completed this same first registration after
            # our optimistic read. Re-enter the authenticated existing-device path.
            if connection.execute(
                "SELECT 1 FROM devices WHERE installation_id=?", (value["installation_id"],)
            ).fetchone():
                connection.rollback()
                return register()
            telemetry.cleanup(connection, now)
            device_count = connection.execute("SELECT COUNT(*) FROM devices").fetchone()[0]
            if device_count >= current_app.config["ENROLLMENT_MAX_DEVICES"]:
                raise ApiError(
                    "device_capacity_reached",
                    "device enrollment capacity has been reached",
                    503,
                )
            connection.execute(
                "INSERT INTO devices "
                "(installation_id, credential_hash, hardware, management_protocol, first_seen, last_seen, "
                "firmware_version, channel, timezone, verification_state) VALUES (?, ?, ?, ?, ?, ?, ?, 'stable', ?, 'verified')",
                (
                    value["installation_id"],
                    hash_device_credential(
                        credential, current_app.config["DEVICE_CREDENTIAL_PEPPER"]
                    ),
                    value["hardware"],
                    value["management_protocol"],
                    now,
                    now,
                    value["firmware_version"],
                    value["timezone"],
                ),
            )
            connection.commit()
            telemetry.invalidate_overview_cache(connection)
        except Exception:
            connection.rollback()
            raise
        status = "registered"
        response_status = 201
    device = connection.execute(
        "SELECT * FROM devices WHERE installation_id = ?", (value["installation_id"],)
    ).fetchone()
    _refresh_detected_location(device, now)
    return {
        "status": status,
        "verification_state": device["verification_state"],
        "next_checkin_seconds": current_app.config["DEVICE_CHECKIN_SECONDS"],
        "server_time": now,
    }, response_status


def _compute_checkin_updates(row, value, now):
    has_features = "features" in value
    capabilities_json = json_text(value.get("capabilities", []))
    features_json = json_text(value["features"]) if has_features else None
    maintenance_window_json = (
        json_text(value.get("maintenance_window"))
        if value.get("maintenance_window")
        else None
    )
    health_json = json_text(value.get("health_codes", []))
    charging = int(value["charging"]) if "charging" in value else None
    previous_partition_available = int(
        bool(value.get("previous_partition_available", False))
    )
    timezone = value.get("timezone")

    updates = {
        "last_seen": now,
        "last_checkin_at": now,
    }
    if value["uptime_seconds"] != row["uptime_seconds"]:
        updates["uptime_seconds"] = value["uptime_seconds"]
    if capabilities_json != row["capabilities_json"]:
        updates["capabilities_json"] = capabilities_json

    if has_features:
        updates["features_reported_at"] = now
        if features_json != row["features_json"]:
            updates["features_json"] = features_json
    elif row["features_json"] is not None or row["features_reported_at"] is not None:
        # Older firmware must not leave a misleading current snapshot after downgrade.
        updates["features_json"] = None
        updates["features_reported_at"] = None

    candidate_fields = (
        ("firmware_version", value["firmware_version"]),
        ("running_partition", value.get("running_partition")),
        ("boot_partition", value.get("boot_partition")),
        ("previous_partition", value.get("previous_partition")),
        ("previous_partition_available", previous_partition_available),
        ("channel", value["channel"]),
        ("maintenance_window_json", maintenance_window_json),
        ("config_revision", value.get("config_revision")),
        ("config_hash", value.get("config_hash")),
        ("free_heap_bucket", value.get("free_heap_bucket")),
        ("wifi_signal_bucket", value.get("wifi_signal_bucket")),
        ("battery_percent", value.get("battery_percent")),
        ("charging", charging),
        ("health_json", health_json),
    )
    for column, new_value in candidate_fields:
        if new_value != row[column]:
            updates[column] = new_value

    if timezone is not None and timezone != row["timezone"]:
        updates["timezone"] = timezone
    return updates


_VOLATILE_CHECKIN_COLUMNS = frozenset(
    {"last_seen", "last_checkin_at", "uptime_seconds", "features_reported_at"}
)


@bp.post("/check-in")
def check_in():
    value = json_body()
    validate_checkin(value)
    telemetry.validate_telemetry(value)
    device = _authenticated_device(value["installation_id"])
    now = now_epoch()
    connection = get_db()
    has_features = "features" in value
    pre_updates = _compute_checkin_updates(device, value, now)
    first_checkin = device["last_checkin_at"] is None
    buf = get_heartbeat_buffer(connection)
    coalesce_candidate = (
        buf is not None
        and buf.enabled
        and not first_checkin
        and set(pre_updates).issubset(_VOLATILE_CHECKIN_COLUMNS)
    )

    if coalesce_candidate:
        current_device = dict(device)
        current_device.update(pre_updates)
        update_offer = rollouts.offer(connection, current_device)
        has_active_commands = connection.execute(
            "SELECT 1 FROM commands WHERE device_id=? AND status IN ('queued','delivered') LIMIT 1",
            (device["id"],),
        ).fetchone()
        if not connection.in_transaction and not has_active_commands:
            if enqueue_heartbeat(
                connection,
                device["id"],
                now,
                now,
                value["uptime_seconds"],
                now if has_features else None,
            ):
                _refresh_detected_location(current_device, now)
                next_checkin_seconds = (
                    current_app.config["DEVICE_CHECKIN_SECONDS"]
                    if update_offer is not None
                    else effective_idle_checkin_seconds(current_app.config)
                )
                return {
                    "server_time": now,
                    "next_checkin_seconds": next_checkin_seconds,
                    "update_offer": update_offer,
                    "commands": [],
                }
        # If rollouts.offer() opened an implicit transaction (e.g., setting
        # offered_at or inserting a rollout target), commit it before falling
        # through so the immediate path always flushes buffered heartbeats and
        # takes BEGIN IMMEDIATE cleanly.
        if connection.in_transaction:
            connection.commit()

    # Immediate write path: flush any buffered heartbeat for this device BEFORE
    # taking BEGIN IMMEDIATE, then re-read the locked row so overlapping check-ins
    # can never mix stale and fresh columns.
    flush_heartbeats(connection, device_id=device["id"])
    connection.execute("BEGIN IMMEDIATE")
    locked = connection.execute(
        "SELECT * FROM devices WHERE id=?", (device["id"],)
    ).fetchone()
    if not locked:
        connection.rollback()
        raise ApiError("unauthorized", "unknown clock credential", 401)
    if locked["blocked_at"] is not None:
        connection.rollback()
        raise ApiError("device_blocked", "clock is blocked", 403)
    if locked["retired_at"] is not None:
        connection.rollback()
        raise ApiError("device_retired", "device enrollment is retired", 403)

    updates = _compute_checkin_updates(locked, value, now)
    volatile_only = not (locked["last_checkin_at"] is None) and set(updates).issubset(
        _VOLATILE_CHECKIN_COLUMNS
    )
    assignments = ", ".join(f"{column}=?" for column in updates)
    connection.execute(
        f"UPDATE devices SET {assignments} WHERE id=?",
        (*updates.values(), locked["id"]),
    )

    current_device = dict(locked)
    current_device.update(updates)
    update_offer = rollouts.offer(connection, current_device)
    has_active_commands = connection.execute(
        "SELECT 1 FROM commands WHERE device_id=? AND status IN ('queued','delivered') LIMIT 1",
        (locked["id"],),
    ).fetchone()
    if has_active_commands:
        connection.execute(
            "UPDATE commands SET status='expired' WHERE device_id=? AND status IN ('queued','delivered') "
            "AND expires_at<=?",
            (locked["id"], now),
        )
        pending = connection.execute(
            "SELECT id, type, payload_json, created_at, expires_at FROM commands "
            "WHERE device_id=? AND status IN ('queued','delivered') AND expires_at>? "
            "ORDER BY created_at, id LIMIT 16",
            (locked["id"], now),
        ).fetchall()
    else:
        pending = []
    if pending:
        command_ids = [row["id"] for row in pending]
        placeholders = ",".join("?" for _ in command_ids)
        connection.execute(
            f"UPDATE commands SET status='delivered', delivered_at=COALESCE(delivered_at, ?), "
            f"attempt_count=attempt_count+1 WHERE id IN ({placeholders})",
            (now, *command_ids),
        )

    connection.commit()
    discard_heartbeat(connection, locked["id"], max_last_seen=now)
    if not volatile_only:
        telemetry.invalidate_overview_cache(connection)
    _refresh_detected_location(current_device, now)
    next_checkin_seconds = (
        current_app.config["DEVICE_CHECKIN_SECONDS"]
        if (update_offer is not None or pending)
        else effective_idle_checkin_seconds(current_app.config)
    )
    return {
        "server_time": now,
        "next_checkin_seconds": next_checkin_seconds,
        "update_offer": update_offer,
        "commands": [
            {
                "id": row["id"],
                "type": row["type"],
                "payload": json.loads(row["payload_json"]),
                "created_at": row["created_at"],
                "expires_at": row["expires_at"],
            }
            for row in pending
        ],
    }


@bp.post("/commands/<command_id>/result")
def command_result(command_id):
    value = json_body()
    validate_result(value)
    device = _authenticated_device(value["installation_id"])
    connection = get_db()
    flush_heartbeats(connection, device_id=device["id"])
    command = connection.execute(
        "SELECT * FROM commands WHERE id=? AND device_id=?", (command_id, device["id"])
    ).fetchone()
    if command is None:
        raise ApiError(
            "command_not_found", "command does not belong to this device", 404
        )
    result = {
        "reason": value.get("reason"),
        "config_revision": value.get("config_revision"),
        "firmware_version": value.get("firmware_version"),
    }
    final = {"succeeded", "failed"}
    if command["status"] in final:
        stored = json.loads(command["result_json"] or "{}")
        if command["status"] == value["status"] and stored == result:
            return {"status": "already_recorded"}
        raise ApiError(
            "command_already_final", "command already has a final result", 409
        )
    connection.execute(
        "UPDATE commands SET status=?, acknowledged_at=?, result_json=? WHERE id=?",
        (value["status"], now_epoch(), json_text(result), command_id),
    )
    connection.execute(
        "UPDATE audit_events SET result=? WHERE id=?",
        (value["status"], command["audit_event_id"]),
    )
    connection.commit()
    return {"status": "recorded"}


@bp.post("/updates/<target_id>/authorize")
def authorize_update(target_id):
    value = json_body()
    installation_id = value.get("installation_id")
    if not valid_uuid(installation_id):
        raise ApiError("invalid_installation_id", "installation_id must be a canonical UUID")
    device = _authenticated_device(installation_id)
    connection = get_db()
    flush_heartbeats(connection, device_id=device["id"])
    return rollouts.authorize(connection, device, target_id)


@bp.post("/updates/<target_id>/result")
def update_result(target_id):
    value = json_body()
    installation_id = value.get("installation_id")
    if not valid_uuid(installation_id):
        raise ApiError("invalid_installation_id", "installation_id must be a canonical UUID")
    device = _authenticated_device(installation_id)
    connection = get_db()
    flush_heartbeats(connection, device_id=device["id"])
    return rollouts.result(connection, device, target_id, value)
