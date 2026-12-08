"""Private administrator UI and JSON API."""

import json
import uuid

from flask import (
    Blueprint,
    current_app,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from .auth import (
    admin_required,
    csrf_required,
    current_admin_actor,
    current_admin_token,
    is_bearer_auth,
    scope_required,
    session_only,
)
from .db import flush_heartbeats, get_db
from . import telemetry, rollouts, tokens
from .geolocation import location_label as format_detected_location
from .geolocation import location_summary
from .releases import import_manifest, synchronize
from .util import (
    ApiError,
    connectivity_state,
    delayed_window_seconds,
    effective_idle_checkin_seconds,
    error_response,
    json_body,
    json_text,
    now_epoch,
    online_window_seconds,
)
from .validation import validate_command, validate_expiration

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.errorhandler(ApiError)
def handle_api_error(error):
    return error_response(error)


def _parse_bool_arg(name, *, default=True):
    raw = request.args.get(name)
    if raw is None or raw.strip() == "":
        return default
    lowered = raw.strip().lower()
    if lowered in {"1", "true", "yes", "on"}:
        return True
    if lowered in {"0", "false", "no", "off"}:
        return False
    raise ApiError("invalid_parameter", f"{name} must be 0 or 1")


def _parse_int_arg(name, *, default=None, minimum=None, maximum=None, clamp=False):
    raw = request.args.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError as error:
        raise ApiError("invalid_parameter", f"{name} must be an integer") from error
    if clamp:
        if minimum is not None and value < minimum:
            value = minimum
        if maximum is not None and value > maximum:
            value = maximum
        return value
    if minimum is not None and value < minimum:
        raise ApiError("invalid_parameter", f"{name} must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise ApiError("invalid_parameter", f"{name} must be <= {maximum}")
    return value


def _device_matches_query(device, needle):
    if needle in (device.get("friendly_name") or "").lower():
        return True
    if needle in (device.get("installation_id") or "").lower():
        return True
    if needle in (device.get("firmware_version") or "").lower():
        return True
    if needle in (device.get("location_label") or "").lower():
        return True
    detected = device.get("detected_location")
    if detected:
        for field in ("label", "summary", "city", "region", "country_code"):
            if needle in (detected.get(field) or "").lower():
                return True
    return False


def _device_json(row, *, detail=False, now=None):
    detected_label = format_detected_location(
        row["detected_city"], row["detected_region"], row["detected_country_code"]
    )
    detected_summary = location_summary(
        row["detected_city"], row["detected_region"], row["detected_country_code"]
    )
    value = {
        "id": row["id"],
        "installation_id": row["installation_id"],
        "friendly_name": row["friendly_name"],
        "location_label": row["location_label"],
        "detected_location": (
            {
                "label": detected_label,
                "city": row["detected_city"],
                "region": row["detected_region"],
                "country_code": row["detected_country_code"],
                "summary": detected_summary,
                "checked_at": row["detected_location_checked_at"],
            }
            if detected_label
            else None
        ),
        "verification_state": row["verification_state"],
        "connectivity": (
            "blocked"
            if row["blocked_at"]
            else connectivity_state(
                row["last_seen"],
                row["retired_at"],
                now=now,
                expected_checkin_seconds=effective_idle_checkin_seconds(
                    current_app.config
                ),
            )
        ),
        "blocked_at": row["blocked_at"],
        "retired_at": row["retired_at"],
        "last_checkin_at": row["last_checkin_at"],
        "rollout_capable": rollouts.capable(row),
        "features": json.loads(row["features_json"] or "null"),
        "features_reported_at": row["features_reported_at"],
        "hardware": row["hardware"],
        "first_seen": row["first_seen"],
        "last_seen": row["last_seen"],
        "firmware_version": row["firmware_version"],
        "channel": row["channel"],
        "timezone": row["timezone"],
        "last_ota_result": row["last_ota_result"],
        "last_rollback_result": row["last_rollback_result"],
    }
    if detail:
        value.update(
            {
                "running_partition": row["running_partition"],
                "boot_partition": row["boot_partition"],
                "previous_partition": row["previous_partition"],
                "previous_partition_available": bool(
                    row["previous_partition_available"]
                ),
                "maintenance_window": json.loads(
                    row["maintenance_window_json"] or "null"
                ),
                "config_revision": row["config_revision"],
                "config_hash": row["config_hash"],
                "uptime_seconds": row["uptime_seconds"],
                "free_heap_bucket": row["free_heap_bucket"],
                "wifi_signal_bucket": row["wifi_signal_bucket"],
                "battery_percent": row["battery_percent"],
                "charging": (
                    bool(row["charging"]) if row["charging"] is not None else None
                ),
                "health_codes": json.loads(row["health_json"]),
            }
        )
    return value


def _command_json(row):
    return {
        "id": row["id"],
        "type": row["type"],
        "payload": json.loads(row["payload_json"]),
        "status": row["status"],
        "created_at": row["created_at"],
        "expires_at": row["expires_at"],
        "delivered_at": row["delivered_at"],
        "acknowledged_at": row["acknowledged_at"],
        "attempt_count": row["attempt_count"],
        "result": json.loads(row["result_json"] or "null"),
        "administrator": row["administrator"],
    }


@bp.get("")
@bp.get("/")
@admin_required
def index():
    return redirect(url_for("admin.overview_page"))


@bp.get("/devices")
@admin_required
def device_list_page():
    connection = get_db()
    flush_heartbeats(connection)
    devices = [
        _device_json(row)
        for row in connection.execute("SELECT * FROM devices ORDER BY last_seen DESC")
    ]
    return render_template("devices.html", devices=devices)


@bp.get("/devices/<int:device_id>")
@admin_required
def device_detail_page(device_id):
    connection = get_db()
    flush_heartbeats(connection, device_id=device_id)
    device = connection.execute(
        "SELECT * FROM devices WHERE id=?", (device_id,)
    ).fetchone()
    if not device:
        return render_template("not_found.html"), 404
    commands = connection.execute(
        "SELECT * FROM commands WHERE device_id=? ORDER BY created_at DESC LIMIT 30",
        (device_id,),
    ).fetchall()
    return render_template(
        "device_detail.html",
        device=_device_json(device, detail=True),
        commands=[_command_json(row) for row in commands],
        release_history=rollouts.for_device(connection, device["installation_id"]),
    )


@bp.get("/releases")
@admin_required
def releases_page():
    releases = (
        get_db()
        .execute("SELECT * FROM releases ORDER BY published_at DESC, channel")
        .fetchall()
    )
    return render_template("releases.html", releases=releases)


@bp.get("/api/devices")
@admin_required
@scope_required("read")
def api_devices():
    connection = get_db()
    flush_heartbeats(connection)
    state = (request.args.get("state") or "").strip() or None
    channel = (request.args.get("channel") or "").strip() or None
    installation_id = (request.args.get("installation_id") or "").strip() or None
    query = (request.args.get("q") or "").strip() or None
    limit = _parse_int_arg("limit", default=None, minimum=1, maximum=10000, clamp=True)
    offset = _parse_int_arg("offset", default=None, minimum=0)
    paginated = limit is not None or offset is not None

    now = now_epoch()
    where = []
    params = []
    if installation_id:
        where.append("lower(installation_id) = ?")
        params.append(installation_id.lower())
    if channel:
        where.append("channel = ?")
        params.append(channel)
    if state:
        expected_checkin = effective_idle_checkin_seconds(current_app.config)
        online_window = online_window_seconds(expected_checkin)
        delayed_window = delayed_window_seconds(expected_checkin)
        if state == "blocked":
            where.append("blocked_at IS NOT NULL")
        elif state == "retired":
            where.append("blocked_at IS NULL AND retired_at IS NOT NULL")
        elif state == "online":
            where.append(
                "blocked_at IS NULL AND retired_at IS NULL AND last_seen > ?"
            )
            params.append(now - online_window)
        elif state == "delayed":
            where.append(
                "blocked_at IS NULL AND retired_at IS NULL AND last_seen <= ? AND last_seen > ?"
            )
            params.extend((now - online_window, now - delayed_window))
        elif state == "offline":
            where.append(
                "blocked_at IS NULL AND retired_at IS NULL AND last_seen <= ? AND last_seen > ?"
            )
            params.extend((now - delayed_window, now - 30 * 86400))
        elif state == "dormant":
            where.append(
                "blocked_at IS NULL AND retired_at IS NULL AND last_seen <= ?"
            )
            params.append(now - 30 * 86400)
        else:
            where.append("1 = 0")

    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    if query is None:
        if paginated:
            total = connection.execute(
                f"SELECT COUNT(*) FROM devices{where_sql}", params
            ).fetchone()[0]
            effective_offset = offset or 0
            sql_limit = limit if limit is not None else -1
            rows = connection.execute(
                f"SELECT * FROM devices{where_sql} ORDER BY last_seen DESC LIMIT ? OFFSET ?",
                (*params, sql_limit, effective_offset),
            ).fetchall()
            devices = [_device_json(row, now=now) for row in rows]
            result = {
                "devices": devices,
                "total": total,
                "offset": effective_offset,
            }
            if limit is not None:
                result["limit"] = limit
            return result
        rows = connection.execute(
            f"SELECT * FROM devices{where_sql} ORDER BY last_seen DESC", params
        ).fetchall()
        devices = [_device_json(row, now=now) for row in rows]
        return {"devices": devices, "total": len(devices)}

    needle = query.lower()
    matched = []
    for row in connection.execute(
        f"SELECT * FROM devices{where_sql} ORDER BY last_seen DESC", params
    ):
        item = _device_json(row, now=now)
        if _device_matches_query(item, needle):
            matched.append(item)
    total = len(matched)
    if paginated:
        effective_offset = offset or 0
        sliced = (
            matched[effective_offset : effective_offset + limit]
            if limit is not None
            else matched[effective_offset:]
        )
        result = {
            "devices": sliced,
            "total": total,
            "offset": effective_offset,
        }
        if limit is not None:
            result["limit"] = limit
        return result
    return {"devices": matched, "total": total}


@bp.get("/api/devices/<int:device_id>")
@admin_required
@scope_required("read")
def api_device(device_id):
    connection = get_db()
    flush_heartbeats(connection, device_id=device_id)
    row = connection.execute(
        "SELECT * FROM devices WHERE id=?", (device_id,)
    ).fetchone()
    if not row:
        raise ApiError("device_not_found", "device not found", 404)
    commands = connection.execute(
        "SELECT * FROM commands WHERE device_id=? ORDER BY created_at DESC LIMIT 100",
        (device_id,),
    ).fetchall()
    return {
        "device": _device_json(row, detail=True),
        "commands": [_command_json(item) for item in commands],
        "release_history": rollouts.for_device(connection, row["installation_id"]),
    }


@bp.patch("/api/devices/<int:device_id>")
@admin_required
@session_only
@csrf_required
def update_device(device_id):
    value = json_body()
    allowed = {"friendly_name", "location_label"}
    if not value or not set(value).issubset(allowed):
        raise ApiError(
            "invalid_device_patch",
            "only friendly_name and location_label may be updated directly",
        )

    normalized = {}
    limits = {"friendly_name": 80, "location_label": 120}
    for field, raw in value.items():
        if not isinstance(raw, str) or len(raw.strip()) > limits[field]:
            raise ApiError(
                "invalid_" + field,
                f"{field} must be a string of at most {limits[field]} characters",
            )
        normalized[field] = raw.strip()

    connection = get_db()
    flush_heartbeats(connection, device_id=device_id)
    device = connection.execute(
        "SELECT * FROM devices WHERE id=?", (device_id,)
    ).fetchone()
    if not device:
        raise ApiError("device_not_found", "device not found", 404)
    now = now_epoch()
    assignments = ", ".join(f"{field}=?" for field in normalized)
    connection.execute(
        f"UPDATE devices SET {assignments} WHERE id=?",
        (*normalized.values(), device_id),
    )
    changes = {
        field: {"before": device[field], "after": new_value}
        for field, new_value in normalized.items()
        if device[field] != new_value
    }
    connection.execute(
        "INSERT INTO audit_events (administrator, action, target_device_id, summary_json, created_at, result) "
        "VALUES (?, 'update_device_identity', ?, ?, ?, 'succeeded')",
        (
            current_admin_actor(),
            device_id,
            json_text({"changes": changes}),
            now,
        ),
    )
    connection.commit()
    telemetry.invalidate_overview_cache(connection)
    updated = connection.execute(
        "SELECT * FROM devices WHERE id=?", (device_id,)
    ).fetchone()
    return {"status": "updated", "device": _device_json(updated, detail=True)}


@bp.post("/api/devices/<int:device_id>/commands")
@admin_required
@session_only
@csrf_required
def queue_command(device_id):
    value = json_body()
    command_type = value.get("type")
    payload = value.get("payload", {})
    validate_command(command_type, payload)
    if command_type in {"ota_install", "ota_rollback_previous", "set_channel"}:
        raise ApiError(
            "use_rollouts",
            "Use release targeting; unmanaged installs and manual rollback are disabled",
            422,
        )
    now = now_epoch()
    expires_at = validate_expiration(value.get("expires_at"), now)
    connection = get_db()
    flush_heartbeats(connection, device_id=device_id)
    device = connection.execute(
        "SELECT * FROM devices WHERE id=?", (device_id,)
    ).fetchone()
    if (
        not device
        or device["retired_at"] is not None
        or device["blocked_at"] is not None
    ):
        raise ApiError("device_not_found", "active device not found", 404)
    command_id = str(uuid.uuid4())
    summary = {
        "command_id": command_id,
        "type": command_type,
        "override_window": bool(payload.get("override_window")),
    }
    actor = current_admin_actor()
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
    connection.commit()
    return {
        "command": {"id": command_id, "status": "queued", "expires_at": expires_at}
    }, 201


@bp.get("/api/releases")
@admin_required
@scope_required("read")
def api_releases():
    rows = (
        get_db()
        .execute("SELECT * FROM releases ORDER BY published_at DESC, channel")
        .fetchall()
    )
    return {
        "releases": [
            {
                "id": row["id"],
                "version": row["version"],
                "channel": row["channel"],
                "manifest_url": row["manifest_url"],
                "firmware_url": row["firmware_url"],
                "firmware_sha256": row["firmware_sha256"],
                "firmware_size": row["firmware_size"],
                "published_at": row["published_at"],
                "known_good": bool(row["known_good"]),
                "hardware": row["hardware"],
                "minimum_ota_version": row["minimum_ota_version"],
                "metadata_complete": bool(row["metadata_complete"]),
            }
            for row in rows
        ]
    }


@bp.post("/api/releases/import")
@admin_required
@session_only
@csrf_required
def api_import_release():
    value = json_body()
    if not isinstance(value.get("manifest"), dict) or not isinstance(
        value.get("manifest_url"), str
    ):
        raise ApiError("invalid_import", "manifest and manifest_url are required")
    connection = get_db()
    release_id, created = import_manifest(
        connection,
        value["manifest"],
        value["manifest_url"],
        current_admin_actor(),
        current_app.config["OTA_PUBLIC_KEYS_DIR"],
    )
    connection.commit()
    rollouts.invalidate_cache(connection)
    telemetry.invalidate_overview_cache(connection)
    return {
        "release_id": release_id,
        "status": "imported" if created else "unchanged",
    }, (201 if created else 200)


@bp.post("/api/releases/sync")
@admin_required
@scope_required("releases:sync")
@csrf_required
def api_sync_releases():
    force = False
    if request.get_data(cache=True):
        payload = json_body()
        raw_force = payload.get("force", False)
        if not isinstance(raw_force, bool):
            raise ApiError("invalid_force", "force must be a boolean")
        force = raw_force
    connection = get_db()
    try:
        result = synchronize(
            connection,
            current_app.config["GITHUB_REPOSITORY"],
            current_admin_actor(),
            current_app.config["OTA_PUBLIC_KEYS_DIR"],
            current_app.config.get("GITHUB_API_TOKEN"),
            force=force,
        )
    except OSError as error:
        raise ApiError(
            "github_unavailable", "GitHub release synchronization failed", 502
        ) from error
    telemetry.invalidate_overview_cache(connection)
    return result


@bp.get("/overview")
@admin_required
def overview_page():
    return render_template("overview.html")


@bp.get("/api/overview")
@admin_required
@scope_required("read")
def api_overview():
    connection = get_db()
    ttl = float(current_app.config.get("OVERVIEW_CACHE_SECONDS", 0.0))
    if ttl > 0:
        cached = telemetry.get_cached_overview(connection)
        if cached is not None:
            return cached
    flush_heartbeats(connection)
    now = now_epoch()
    if telemetry.maintenance_needed(connection, now):
        connection.execute("BEGIN IMMEDIATE")
        try:
            ran = bool(telemetry.maintenance(connection, now))
            connection.commit()
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise
        if ran:
            rollouts.invalidate_cache(connection)
    expected_gen = (
        telemetry.overview_cache_generation(connection) if ttl > 0 else None
    )
    data = telemetry.overview(connection, now)
    if ttl > 0:
        telemetry.set_cached_overview(connection, data, ttl, expected_gen=expected_gen)
    return data


def _require_create_rollout_permission(value):
    if not is_bearer_auth():
        return
    token = current_admin_token()
    kind = value.get("kind")
    if kind == "candidate":
        if "rollouts:candidate" not in token.scopes:
            raise ApiError(
                "insufficient_scope",
                "Token lacks required scope: rollouts:candidate",
                403,
            )
        ids = value.get("installation_ids")
        if isinstance(ids, list) and ids and all(isinstance(item, str) for item in ids):
            if any(item.lower() not in token.candidate_devices for item in ids):
                raise ApiError(
                    "candidate_device_not_allowed",
                    "Token is not authorized to target one or more selected installations",
                    403,
                )
    elif kind == "stable":
        if "rollouts:stable" not in token.scopes:
            raise ApiError(
                "insufficient_scope",
                "Token lacks required scope: rollouts:stable",
                403,
            )
    elif (
        "rollouts:candidate" not in token.scopes
        and "rollouts:stable" not in token.scopes
    ):
        raise ApiError(
            "insufficient_scope",
            "Token lacks rollout write scope",
            403,
        )


def _require_existing_rollout_permission(connection, rollout_id, *, candidate_only=False):
    if not is_bearer_auth():
        return
    token = current_admin_token()
    if candidate_only:
        if "rollouts:candidate" not in token.scopes:
            raise ApiError(
                "insufficient_scope",
                "Token lacks required scope: rollouts:candidate",
                403,
            )
    elif (
        "rollouts:candidate" not in token.scopes
        and "rollouts:stable" not in token.scopes
    ):
        raise ApiError(
            "insufficient_scope",
            "Token lacks rollout write scope",
            403,
        )
    row = connection.execute(
        "SELECT id, kind FROM rollouts WHERE id=?", (rollout_id,)
    ).fetchone()
    if not row:
        return
    if row["kind"] == "candidate":
        if "rollouts:candidate" not in token.scopes:
            raise ApiError(
                "insufficient_scope",
                "Token lacks required scope: rollouts:candidate",
                403,
            )
        target_ids = {
            item["installation_id"].lower()
            for item in connection.execute(
                "SELECT installation_id FROM rollout_targets WHERE rollout_id=? "
                "UNION SELECT installation_id FROM rollout_cohort WHERE rollout_id=?",
                (rollout_id, rollout_id),
            ).fetchall()
        }
        if not target_ids or not target_ids.issubset(token.candidate_devices):
            raise ApiError(
                "candidate_device_not_allowed",
                "Token is not authorized to manage one or more installations in this candidate rollout",
                403,
            )
    else:
        if candidate_only or "rollouts:stable" not in token.scopes:
            raise ApiError(
                "insufficient_scope",
                "Token lacks required scope: rollouts:stable",
                403,
            )


@bp.get("/api/rollouts")
@admin_required
@scope_required("read")
def api_rollouts():
    connection = get_db()
    include_targets = _parse_bool_arg("include_targets", default=True)
    limit = _parse_int_arg("limit", default=100, minimum=1, maximum=500, clamp=True)
    if include_targets:
        flush_heartbeats(connection)
    rows = connection.execute(
        "SELECT * FROM rollouts ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    return {
        "rollouts": rollouts.serialize_many(
            connection, rows, include_targets=include_targets
        )
    }


@bp.get("/api/rollouts/<int:rollout_id>")
@admin_required
@scope_required("read")
def api_rollout(rollout_id):
    connection = get_db()
    include_targets = _parse_bool_arg("include_targets", default=True)
    if include_targets:
        flush_heartbeats(connection)
    row = connection.execute(
        "SELECT * FROM rollouts WHERE id=?", (rollout_id,)
    ).fetchone()
    if not row:
        raise ApiError("rollout_not_found", "rollout not found", 404)
    return {
        "rollout": rollouts.serialize(
            connection, row, include_targets=include_targets
        )
    }


@bp.post("/api/rollouts")
@admin_required
@csrf_required
def create_rollout():
    value = json_body()
    _require_create_rollout_permission(value)
    return {
        "rollout": rollouts.create(get_db(), value, current_admin_actor())
    }, 201


@bp.patch("/api/rollouts/<int:rollout_id>")
@admin_required
@csrf_required
def update_rollout(rollout_id):
    connection = get_db()
    _require_existing_rollout_permission(connection, rollout_id)
    return {
        "rollout": rollouts.modify(
            connection, rollout_id, json_body(), current_admin_actor()
        )
    }


@bp.post("/api/devices/<int:device_id>/state")
@admin_required
@session_only
@csrf_required
def set_device_state(device_id):
    state = json_body().get("state")
    if state not in {"active", "retired", "blocked"}:
        raise ApiError("invalid_state", "state must be active, retired or blocked")
    connection = get_db()
    flush_heartbeats(connection, device_id=device_id)
    row = connection.execute(
        "SELECT * FROM devices WHERE id=?", (device_id,)
    ).fetchone()
    if not row:
        raise ApiError("device_not_found", "device not found", 404)
    now = now_epoch()
    connection.execute(
        "UPDATE devices SET blocked_at=?,retired_at=? WHERE id=?",
        (
            now if state == "blocked" else None,
            now if state == "retired" else None,
            device_id,
        ),
    )
    if state == "blocked":
        connection.execute(
            "INSERT OR REPLACE INTO blocked_identities VALUES(?,?)",
            (row["installation_id"], now),
        )
    else:
        connection.execute(
            "DELETE FROM blocked_identities WHERE installation_id=?",
            (row["installation_id"],),
        )
    if state != "active":
        connection.execute(
            "UPDATE commands SET status='expired' WHERE device_id=? AND status NOT IN ('succeeded','failed','expired')",
            (device_id,),
        )
    rollouts.audit(
        connection,
        current_admin_actor(),
        "set_device_state",
        {"installation_id": row["installation_id"], "state": state},
    )
    connection.commit()
    telemetry.invalidate_overview_cache(connection)
    return {"status": state}


@bp.post("/api/cleanup")
@admin_required
@session_only
@csrf_required
def cleanup_devices():
    connection = get_db()
    flush_heartbeats(connection)
    count = telemetry.cleanup(connection, now_epoch())
    rollouts.audit(
        connection,
        current_admin_actor(),
        "cleanup_registration_only",
        {"deleted": count},
    )
    connection.commit()
    telemetry.invalidate_overview_cache(connection)
    return {"deleted": count}


@bp.post("/api/rollouts/<int:rollout_id>/retry")
@admin_required
@csrf_required
def retry_rollout(rollout_id):
    value = json_body() if request.get_data() else {}
    candidate_only = bool(value.get("candidate_only"))
    if "candidate_only" in value and type(value["candidate_only"]) is not bool:
        raise ApiError("invalid_retry", "candidate_only must be boolean")
    connection = get_db()
    if candidate_only:
        row = connection.execute(
            "SELECT id, kind FROM rollouts WHERE id=?", (rollout_id,)
        ).fetchone()
        if row and row["kind"] != "candidate":
            raise ApiError(
                "stable_tools_disabled",
                "Candidate-only retry cannot target a stable rollout",
                403,
            )
    _require_existing_rollout_permission(
        connection, rollout_id, candidate_only=candidate_only
    )
    return rollouts.retry_failed(connection, rollout_id, current_admin_actor())


@bp.post("/api/rollouts/<int:rollout_id>/finish-candidate")
@admin_required
@csrf_required
def finish_candidate_rollout(rollout_id):
    connection = get_db()
    _require_existing_rollout_permission(connection, rollout_id, candidate_only=True)
    return rollouts.finish_candidate(connection, rollout_id, current_admin_actor())


@bp.get("/tokens")
@admin_required
@session_only
def tokens_page():
    return render_template(
        "tokens.html",
        tokens_enabled=bool(current_app.config.get("ADMIN_TOKENS_ENABLED")),
        valid_scopes=tokens.VALID_SCOPES,
    )


@bp.get("/api/tokens")
@admin_required
@session_only
def api_list_tokens():
    return {
        "enabled": bool(current_app.config.get("ADMIN_TOKENS_ENABLED")),
        "tokens": tokens.list_tokens(get_db()),
    }


@bp.post("/api/tokens")
@admin_required
@session_only
@csrf_required
def api_create_token():
    if not current_app.config.get("ADMIN_TOKENS_ENABLED"):
        raise ApiError(
            "admin_tokens_disabled",
            "API tokens are disabled; set FLEET_ADMIN_TOKENS_ENABLED=1 to enable",
            403,
        )
    value = json_body()
    record, plaintext = tokens.create_token(
        get_db(),
        owner=current_admin_actor(),
        label=value.get("label"),
        scopes=value.get("scopes"),
        candidate_devices=value.get("candidate_devices"),
        expires_in_days=value.get("expires_in_days"),
    )
    return {"token": record, "secret": plaintext}, 201


@bp.post("/api/tokens/<token_id>/revoke")
@admin_required
@session_only
@csrf_required
def api_revoke_token(token_id):
    record = tokens.revoke_token(get_db(), token_id, current_admin_actor())
    return {"token": record}
