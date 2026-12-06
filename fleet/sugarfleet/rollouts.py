"""Deployment authorization is independent of publishing signed release metadata."""

import hashlib
import json
import math
import os
import re
import threading
import time
import uuid

from .db import connection_db_path, flush_heartbeats, resolve_db_path
from .util import ApiError, json_text, now_epoch

CAPABILITY = "fleet_rollout_v1"
HARDWARE = "ulanzi-tc001-esp32-4mb"
TERMINAL = {"boot_validated", "failed", "rolled_back"}
CACHE_TTL_SECONDS = 5.0

_cache_lock = threading.Lock()
_rollout_cache = {}
_rollout_cache_gen = {}
_rollout_cache_global_gen = 0


def invalidate_cache(connection_or_path=None):
    global _rollout_cache_global_gen
    with _cache_lock:
        if connection_or_path is None:
            _rollout_cache.clear()
            _rollout_cache_global_gen += 1
        elif isinstance(connection_or_path, (str, os.PathLike)):
            path = resolve_db_path(connection_or_path)
            _rollout_cache.pop(path, None)
            _rollout_cache_gen[path] = _rollout_cache_gen.get(path, 0) + 1
        else:
            path = connection_db_path(connection_or_path)
            if path is None:
                _rollout_cache.clear()
                _rollout_cache_global_gen += 1
            else:
                _rollout_cache.pop(path, None)
                _rollout_cache_gen[path] = _rollout_cache_gen.get(path, 0) + 1
    from . import telemetry

    telemetry.invalidate_overview_cache(connection_or_path)


def _fetch_rollout_state(connection):
    latest_stable_row = connection.execute(
        "SELECT * FROM rollouts WHERE kind='stable' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    latest_stable = dict(latest_stable_row) if latest_stable_row else None
    previous_stable = None
    if latest_stable and latest_stable["previous_stable_id"] is not None:
        previous_row = connection.execute(
            "SELECT * FROM rollouts WHERE id=?", (latest_stable["previous_stable_id"],)
        ).fetchone()
        previous_stable = dict(previous_row) if previous_row else None

    if latest_stable is not None:
        has_superseding_candidate = (
            connection.execute(
                "SELECT 1 FROM rollouts WHERE kind='candidate' AND ended_at IS NULL AND id>? LIMIT 1",
                (latest_stable["id"],),
            ).fetchone()
            is not None
        )
    else:
        has_superseding_candidate = (
            connection.execute(
                "SELECT 1 FROM rollouts WHERE kind='candidate' AND ended_at IS NULL LIMIT 1"
            ).fetchone()
            is not None
        )

    releases = {}
    release_ids = sorted(
        {
            row["release_id"]
            for row in (latest_stable, previous_stable)
            if row is not None
        }
    )
    if release_ids:
        placeholders = ",".join("?" for _ in release_ids)
        for release_row in connection.execute(
            f"SELECT * FROM releases WHERE id IN ({placeholders})", release_ids
        ):
            releases[release_row["id"]] = dict(release_row)

    return {
        "latest_stable": latest_stable,
        "previous_stable": previous_stable,
        "has_superseding_candidate": has_superseding_candidate,
        "releases": releases,
    }


def _load_rollout_state(connection, *, use_cache=True):
    if not use_cache:
        return _fetch_rollout_state(connection)
    db_path = connection_db_path(connection)
    if not db_path or db_path == ":memory:":
        return _fetch_rollout_state(connection)
    now_mono = time.monotonic()
    with _cache_lock:
        entry = _rollout_cache.get(db_path)
        if entry is not None and entry[0] > now_mono:
            return entry[1]
        gen = (_rollout_cache_global_gen, _rollout_cache_gen.get(db_path, 0))
    state = _fetch_rollout_state(connection)
    with _cache_lock:
        if (_rollout_cache_global_gen, _rollout_cache_gen.get(db_path, 0)) == gen:
            _rollout_cache[db_path] = (time.monotonic() + CACHE_TTL_SECONDS, state)
    return state


def _get_release(connection, release_id, state=None):
    if state is not None:
        with _cache_lock:
            cached = state["releases"].get(release_id)
        if cached is not None:
            return cached
    row = connection.execute(
        "SELECT * FROM releases WHERE id=?", (release_id,)
    ).fetchone()
    if row is None:
        return None
    release = dict(row)
    if state is not None:
        with _cache_lock:
            state["releases"][release_id] = release
    return release


def capable(device):
    return CAPABILITY in json.loads(device["capabilities_json"])


def version(value):
    return tuple(int(p) for p in value.split("."))


def compatible(device):
    return (
        device["retired_at"] is None
        and device["blocked_at"] is None
        and capable(device)
        and device["hardware"] == HARDWARE
    )


_OUTCOME_KEYS = (
    "targeted",
    "waiting_for_contact",
    "deferred",
    "installing",
    "boot_validated",
    "failed",
    "rolled_back",
)


def _empty_outcomes():
    return {k: 0 for k in _OUTCOME_KEYS}


def _serialize_one(
    row,
    release,
    cohort_count,
    targets=None,
    *,
    include_targets=True,
    target_count=None,
    outcomes=None,
):
    value = dict(row)
    value["stage_changed_at"] = value.get("stage_changed_at") or value["created_at"]
    value["release"] = dict(release)
    value["version"] = release["version"]
    value["release_version"] = release["version"]
    value["paused"] = bool(row["paused"])
    value["cohort_count"] = cohort_count
    if outcomes is None:
        outcomes = _empty_outcomes()
        for target in targets or ():
            outcomes[target["status"]] += 1
            if target["status"] == "targeted" and not target["offered_at"]:
                outcomes["waiting_for_contact"] += 1
    value["target_count"] = (
        len(targets or ()) if target_count is None else int(target_count)
    )
    value["outcomes"] = outcomes
    if include_targets:
        value["targets"] = [dict(t) for t in (targets or ())]
    value["rounding"] = "ceil(percentage × frozen cohort / 100)"
    return value


def _outcome_summaries(connection, rollout_ids):
    counts = {rid: 0 for rid in rollout_ids}
    outcomes = {rid: _empty_outcomes() for rid in rollout_ids}
    id_ph = ",".join("?" for _ in rollout_ids)
    for row in connection.execute(
        f"SELECT rollout_id, status, COUNT(*) AS cnt, "
        f"SUM(CASE WHEN status='targeted' AND (offered_at IS NULL OR offered_at=0) THEN 1 ELSE 0 END) AS waiting_cnt "
        f"FROM rollout_targets WHERE rollout_id IN ({id_ph}) GROUP BY rollout_id, status",
        rollout_ids,
    ):
        rid = row["rollout_id"]
        cnt = int(row["cnt"])
        counts[rid] += cnt
        outcomes[rid][row["status"]] = cnt
        if row["status"] == "targeted":
            outcomes[rid]["waiting_for_contact"] = int(row["waiting_cnt"] or 0)
    return counts, outcomes


def serialize(connection, row, *, include_targets=True):
    release = connection.execute(
        "SELECT * FROM releases WHERE id=?", (row["release_id"],)
    ).fetchone()
    cohort_count = connection.execute(
        "SELECT COUNT(*) FROM rollout_cohort WHERE rollout_id=?", (row["id"],)
    ).fetchone()[0]
    if not include_targets:
        target_counts, outcomes = _outcome_summaries(connection, [row["id"]])
        return _serialize_one(
            row,
            release,
            cohort_count,
            include_targets=False,
            target_count=target_counts[row["id"]],
            outcomes=outcomes[row["id"]],
        )
    targets = connection.execute(
        "SELECT t.*,d.id AS device_id,d.last_checkin_at,d.friendly_name FROM rollout_targets t LEFT JOIN devices d USING(installation_id) WHERE rollout_id=? ORDER BY t.updated_at DESC",
        (row["id"],),
    ).fetchall()
    return _serialize_one(row, release, cohort_count, targets, include_targets=True)


def serialize_many(connection, rows, *, include_targets=True):
    rows = list(rows)
    if not rows:
        return []
    rollout_ids = [row["id"] for row in rows]
    release_ids = sorted({row["release_id"] for row in rows})
    r_ph = ",".join("?" for _ in release_ids)
    releases = {
        r["id"]: r
        for r in connection.execute(
            f"SELECT * FROM releases WHERE id IN ({r_ph})", release_ids
        )
    }
    id_ph = ",".join("?" for _ in rollout_ids)
    cohort_counts = {
        r["rollout_id"]: r["cnt"]
        for r in connection.execute(
            f"SELECT rollout_id, COUNT(*) AS cnt FROM rollout_cohort WHERE rollout_id IN ({id_ph}) GROUP BY rollout_id",
            rollout_ids,
        )
    }
    if not include_targets:
        target_counts, outcomes = _outcome_summaries(connection, rollout_ids)
        return [
            _serialize_one(
                row,
                releases[row["release_id"]],
                cohort_counts.get(row["id"], 0),
                include_targets=False,
                target_count=target_counts[row["id"]],
                outcomes=outcomes[row["id"]],
            )
            for row in rows
        ]
    targets_by_rollout = {rid: [] for rid in rollout_ids}
    for t in connection.execute(
        f"SELECT t.*,d.id AS device_id,d.last_checkin_at,d.friendly_name FROM rollout_targets t "
        f"LEFT JOIN devices d USING(installation_id) WHERE t.rollout_id IN ({id_ph}) ORDER BY t.updated_at DESC",
        rollout_ids,
    ):
        targets_by_rollout[t["rollout_id"]].append(t)
    return [
        _serialize_one(
            row,
            releases[row["release_id"]],
            cohort_counts.get(row["id"], 0),
            targets_by_rollout[row["id"]],
            include_targets=True,
        )
        for row in rows
    ]


def for_device(connection, installation_id):
    return [
        dict(row)
        for row in connection.execute(
            "SELECT r.version, ro.kind, t.status, t.reason, t.updated_at "
            "FROM rollout_targets t "
            "JOIN rollouts ro ON ro.id = t.rollout_id "
            "JOIN releases r ON r.id = ro.release_id "
            "WHERE t.installation_id = ? ORDER BY ro.id DESC LIMIT 50",
            (installation_id,),
        )
    ]


def add_target(connection, rollout_id, installation_id, now):
    connection.execute(
        "INSERT OR IGNORE INTO rollout_targets(id,rollout_id,installation_id,updated_at) VALUES(?,?,?,?)",
        (str(uuid.uuid4()), rollout_id, installation_id, now),
    )


def expand(connection, row):
    cohort = connection.execute(
        "SELECT installation_id FROM rollout_cohort WHERE rollout_id=? ORDER BY rank",
        (row["id"],),
    ).fetchall()
    now = now_epoch()
    selected = cohort[: math.ceil(len(cohort) * row["percentage"] / 100)]
    if selected:
        connection.executemany(
            "INSERT OR IGNORE INTO rollout_targets(id,rollout_id,installation_id,updated_at) VALUES(?,?,?,?)",
            [(str(uuid.uuid4()), row["id"], item["installation_id"], now) for item in selected],
        )


def create(connection, value, administrator):
    release_id = value.get("release_id")
    kind = value.get("kind")
    if type(release_id) is not int or kind not in {"candidate", "stable"}:
        raise ApiError(
            "invalid_rollout", "release_id and candidate/stable kind required"
        )
    release = connection.execute(
        "SELECT * FROM releases WHERE id=?", (release_id,)
    ).fetchone()
    if not release:
        raise ApiError("release_not_found", "signed imported release required", 404)
    if not release["metadata_complete"]:
        raise ApiError(
            "release_sync_required",
            "Synchronize this existing signed release to load its compatibility metadata",
            422,
        )
    percentage = value.get("percentage", 100)
    if type(percentage) is not int or not 1 <= percentage <= 100:
        raise ApiError("invalid_percentage", "percentage must be 1-100")
    if kind == "stable" and release["channel"] != "stable":
        raise ApiError(
            "stable_manifest_required",
            "Stable rollout requires a signed stable-channel manifest",
            422,
        )
    flush_heartbeats(connection)
    connection.execute("BEGIN IMMEDIATE")
    try:
        previous = connection.execute(
            "SELECT ro.*,r.version FROM rollouts ro JOIN releases r ON r.id=ro.release_id WHERE kind='stable' ORDER BY ro.id DESC LIMIT 1"
        ).fetchone()
        if kind == "stable" and previous:
            if version(release["version"]) <= version(previous["version"]):
                raise ApiError(
                    "newer_release_required",
                    "Corrective releases must have a strictly higher version",
                    409,
                )
        fallback = previous
        while fallback and (fallback["percentage"] != 100 or fallback["paused"]):
            fallback = connection.execute(
                "SELECT * FROM rollouts WHERE id=?", (fallback["previous_stable_id"],)
            ).fetchone()
        now = now_epoch()
        eligible = [
            d
            for d in connection.execute("SELECT * FROM devices")
            if compatible(d)
            and d["hardware"] == release["hardware"]
            and version(d["firmware_version"]) >= version(release["minimum_ota_version"])
        ]
        if kind == "candidate":
            ids = value.get("installation_ids")
            if (
                not isinstance(ids, list)
                or not ids
                or len(ids) > 10000
                or any(not isinstance(i, str) for i in ids)
                or len(set(ids)) != len(ids)
            ):
                raise ApiError("invalid_targets", "select unique installation IDs")
            by_id = {d["installation_id"]: d for d in eligible}
            if any(i not in by_id for i in ids):
                raise ApiError(
                    "ineligible_target",
                    "Each candidate target must be a compatible, active fleet-aware installation",
                    422,
                )
            selected = [by_id[i] for i in ids]
            if any(
                version(release["version"]) <= version(d["firmware_version"])
                for d in selected
            ):
                raise ApiError(
                    "newer_release_required",
                    "Candidate must be newer than every selected clock",
                    409,
                )
            percentage = 100
        else:
            selected = [
                d
                for d in eligible
                if d["last_checkin_at"]
                and d["last_checkin_at"] >= now - 30 * 86400
                and version(release["version"]) > version(d["firmware_version"])
            ]
        cursor = connection.execute(
            "INSERT INTO rollouts(release_id,kind,percentage,previous_stable_id,created_at,stage_changed_at,administrator) VALUES(?,?,?,?,?,?,?)",
            (
                release_id,
                kind,
                percentage,
                fallback["id"] if kind == "stable" and fallback else None,
                now,
                now,
                administrator,
            ),
        )
        rollout_id = cursor.lastrowid
        selected.sort(
            key=lambda d: hashlib.sha256(
                f"{rollout_id}:{d['installation_id']}".encode()
            ).digest()
        )
        connection.executemany(
            "INSERT INTO rollout_cohort VALUES(?,?,?)",
            [(rollout_id, d["installation_id"], rank) for rank, d in enumerate(selected)],
        )
        row = connection.execute(
            "SELECT * FROM rollouts WHERE id=?", (rollout_id,)
        ).fetchone()
        expand(connection, row)
        audit(
            connection,
            administrator,
            "create_rollout",
            {"rollout_id": rollout_id, "kind": kind, "percentage": percentage},
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    invalidate_cache(connection)
    return serialize(connection, row)


def audit(connection, administrator, action, summary, target_device_id=None):
    connection.execute(
        "INSERT INTO audit_events(administrator,action,target_device_id,summary_json,created_at,result) VALUES(?,?,?,?,?, 'succeeded')",
        (administrator, action, target_device_id, json_text(summary), now_epoch()),
    )


def modify(connection, rollout_id, value, administrator):
    if not value or set(value) - {"percentage", "paused"}:
        raise ApiError("invalid_rollout_patch", "Only percentage and paused may change")
    connection.execute("BEGIN IMMEDIATE")
    try:
        row = connection.execute(
            "SELECT * FROM rollouts WHERE id=?", (rollout_id,)
        ).fetchone()
        if not row:
            raise ApiError("rollout_not_found", "rollout not found", 404)
        if row["ended_at"] is not None:
            raise ApiError(
                "candidate_finished", "Create a new candidate selection to test again", 409
            )
        percent = value.get("percentage", row["percentage"])
        paused = value.get("paused", bool(row["paused"]))
        if (
            type(percent) is not int
            or not row["percentage"] <= percent <= 100
            or type(paused) is not bool
        ):
            raise ApiError(
                "invalid_rollout_patch",
                "Percentage may only increase, and paused must be boolean",
            )
        if row["kind"] == "candidate" and percent != 100:
            raise ApiError("invalid_percentage", "Candidates use explicit targets")
        stage_changed_at = (
            now_epoch()
            if percent != row["percentage"]
            else (row["stage_changed_at"] or row["created_at"])
        )
        connection.execute(
            "UPDATE rollouts SET percentage=?,paused=?,stage_changed_at=? WHERE id=?",
            (percent, int(paused), stage_changed_at, rollout_id),
        )
        row = connection.execute(
            "SELECT * FROM rollouts WHERE id=?", (rollout_id,)
        ).fetchone()
        expand(connection, row)
        audit(
            connection, administrator, "update_rollout", {"rollout_id": rollout_id, **value}
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    invalidate_cache(connection)
    return serialize(connection, row)


def _selected_target_with_state(connection, device, state):
    # A newer stable rollout supersedes older candidate assignments; otherwise an
    # explicit candidate assignment overrides the stable track for that clock.
    latest_stable = state["latest_stable"]
    candidate = None
    if state["has_superseding_candidate"]:
        candidate = connection.execute(
            "SELECT ro.* FROM rollouts ro JOIN rollout_targets t ON t.rollout_id=ro.id WHERE ro.kind='candidate' AND t.installation_id=? ORDER BY ro.id DESC LIMIT 1",
            (device["installation_id"],),
        ).fetchone()
        # Ending the newest assignment must not reactivate an older candidate.
        if candidate and candidate["ended_at"] is not None:
            candidate = None
    row = (
        candidate
        if candidate and (not latest_stable or candidate["id"] > latest_stable["id"])
        else latest_stable
    )
    if row is None:
        return None
    target = connection.execute(
        "SELECT * FROM rollout_targets WHERE rollout_id=? AND installation_id=?",
        (row["id"], device["installation_id"]),
    ).fetchone()
    if not target and row["kind"] == "stable":
        if row["percentage"] != 100:
            if latest_stable and row["id"] == latest_stable["id"]:
                row = state["previous_stable"]
            else:
                row = connection.execute(
                    "SELECT * FROM rollouts WHERE id=?", (row["previous_stable_id"],)
                ).fetchone()
        if row is None or row["paused"]:
            return None
        release = _get_release(connection, row["release_id"], state)
        if (
            version(release["version"]) <= version(device["firmware_version"])
            or version(device["firmware_version"])
            < version(release["minimum_ota_version"])
            or device["hardware"] != release["hardware"]
        ):
            return None
        add_target(connection, row["id"], device["installation_id"], now_epoch())
        target = connection.execute(
            "SELECT * FROM rollout_targets WHERE rollout_id=? AND installation_id=?",
            (row["id"], device["installation_id"]),
        ).fetchone()
    return (row, target) if target else None


def selected_target(connection, device, *, use_cache=True):
    if not compatible(device):
        return None
    state = _load_rollout_state(connection, use_cache=use_cache)
    return _selected_target_with_state(connection, device, state)


def offer(connection, device, *, use_cache=True):
    if not compatible(device):
        return None
    state = _load_rollout_state(connection, use_cache=use_cache)
    selection = _selected_target_with_state(connection, device, state)
    if not selection:
        return None
    row, target = selection
    if row["paused"] or target["status"] in TERMINAL:
        return None
    release = _get_release(connection, row["release_id"], state)
    if (
        version(release["version"]) <= version(device["firmware_version"])
        or version(device["firmware_version"]) < version(release["minimum_ota_version"])
        or device["hardware"] != release["hardware"]
    ):
        return None
    if target["offered_at"] is None:
        connection.execute(
            "UPDATE rollout_targets SET offered_at=COALESCE(offered_at,?) WHERE id=? AND offered_at IS NULL",
            (now_epoch(), target["id"]),
        )
    return {
        "target_id": target["id"],
        "rollout_id": row["id"],
        "manifest_url": release["manifest_url"],
        "version": release["version"],
        "channel": release["channel"],
        "sha256": release["firmware_sha256"],
    }


def authorize(connection, device, target_id):
    # Serialize pause and authorization: pause prevents any subsequent starts.
    connection.execute("BEGIN IMMEDIATE")
    try:
        device = connection.execute(
            "SELECT * FROM devices WHERE id=?", (device["id"],)
        ).fetchone()
        value = offer(connection, device, use_cache=False)
        if not value or value["target_id"] != target_id:
            raise ApiError(
                "update_not_authorized",
                "Update paused, superseded, completed or ineligible",
                409,
            )
        now = now_epoch()
        connection.execute(
            "UPDATE rollout_targets SET authorized_at=?,updated_at=?,status='installing' WHERE id=?",
            (now, now, target_id),
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return {
        "authorized": True,
        "expires_at": now + 60,
        "manifest_url": value["manifest_url"],
        "update_offer": value,
    }


def result(connection, device, target_id, value):
    status = value.get("status")
    reason = value.get("reason", value.get("code"))
    if status not in {"deferred", "installing", *TERMINAL} or (
        reason is not None
        and (not isinstance(reason, str) or not re.fullmatch("[a-z0-9_]{1,64}", reason))
    ):
        raise ApiError("invalid_update_result", "Invalid outcome or sanitized reason")
    target = connection.execute(
        "SELECT t.*,r.version FROM rollout_targets t JOIN rollouts ro ON ro.id=t.rollout_id JOIN releases r ON r.id=ro.release_id WHERE t.id=? AND t.installation_id=?",
        (target_id, device["installation_id"]),
    ).fetchone()
    if not target:
        raise ApiError(
            "update_not_found", "Update does not belong to this installation", 404
        )
    if (
        status in {"installing", "boot_validated", "rolled_back"}
        and not target["authorized_at"]
    ):
        raise ApiError(
            "update_not_authorized", "No installation authorization recorded", 409
        )
    if (
        status == "boot_validated"
        and value.get("firmware_version") != target["version"]
    ):
        raise ApiError(
            "invalid_boot_version", "Validated version must match targeted release"
        )
    if target["status"] in TERMINAL:
        if status == target["status"]:
            return {"status": "already_recorded"}
        raise ApiError("update_already_final", "Outcome is already final", 409)
    connection.execute(
        "UPDATE rollout_targets SET status=?,reason=?,updated_at=? WHERE id=?",
        (status, reason, now_epoch(), target_id),
    )
    connection.execute(
        "UPDATE devices SET last_ota_result=?,last_rollback_result=CASE WHEN ?='rolled_back' THEN ? ELSE last_rollback_result END WHERE id=?",
        (status, status, reason or status, device["id"]),
    )
    connection.commit()
    from . import telemetry

    telemetry.invalidate_overview_cache(connection)
    return {"status": "recorded"}


def retry_failed(connection, rollout_id, administrator):
    """A manual retry creates a fresh attempt identity; delayed old results cannot win."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        row = connection.execute(
            "SELECT * FROM rollouts WHERE id=?", (rollout_id,)
        ).fetchone()
        if not row:
            raise ApiError("rollout_not_found", "rollout not found", 404)
        if row["ended_at"] is not None:
            raise ApiError(
                "candidate_finished", "Create a new candidate selection to test again", 409
            )
        targets = connection.execute(
            "SELECT id FROM rollout_targets WHERE rollout_id=? AND status='failed'",
            (rollout_id,),
        ).fetchall()
        now = now_epoch()
        if targets:
            connection.executemany(
                "UPDATE rollout_targets SET id=?,status='targeted',reason=NULL,offered_at=NULL,authorized_at=NULL,updated_at=? WHERE id=?",
                [(str(uuid.uuid4()), now, target["id"]) for target in targets],
            )
        audit(
            connection,
            administrator,
            "retry_failed_rollout",
            {"rollout_id": rollout_id, "retried": len(targets)},
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    invalidate_cache(connection)
    return {"retried": len(targets), "rollout": serialize(connection, row)}


def finish_candidate(connection, rollout_id, administrator):
    """Return selected test installations to stable without forcing a downgrade."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        row = connection.execute(
            "SELECT * FROM rollouts WHERE id=?", (rollout_id,)
        ).fetchone()
        if not row:
            raise ApiError("rollout_not_found", "rollout not found", 404)
        if row["kind"] != "candidate":
            raise ApiError(
                "candidate_required", "Only a candidate selection can be finished", 422
            )
        if row["ended_at"] is None:
            connection.execute(
                "UPDATE rollouts SET ended_at=? WHERE id=?", (now_epoch(), rollout_id)
            )
            audit(connection, administrator, "finish_candidate", {"rollout_id": rollout_id})
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    invalidate_cache(connection)
    row = connection.execute(
        "SELECT * FROM rollouts WHERE id=?", (rollout_id,)
    ).fetchone()
    return {"rollout": serialize(connection, row)}
