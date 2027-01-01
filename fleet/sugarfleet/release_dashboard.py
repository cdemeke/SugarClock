"""Side-effect-free Release Management Dashboard aggregator, report ingestion, and approvals."""

import datetime
import json
import math
import re
from collections import Counter

from . import rollouts
from .util import ApiError, SHA256_RE, json_text, now_epoch

VALID_REPORT_STAGES = frozenset({"build", "dev", "stable"})
VALID_REPORT_STATUSES = frozenset({"running", "passed", "failed"})
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")

# Recommended observation windows matching SugarClock's 5-step rollout schedule.
WAVE_WINDOWS_S = {
    "w10": 2 * 86400,   # 10% canary: 2 days
    "w50": 2 * 86400,   # 50% rollout: 2 days
    "w100": 3 * 86400,  # 100% full: 3 days
}
BENCH_STALE_AFTER_S = 60

ALLOWED_SUMMARY_KEYS = frozenset(
    {
        "checks_passed",
        "checks_total",
        "duration_s",
        "elapsed_s",
        "resets",
        "rollbacks",
        "verified_pct",
        "min_heap_kb",
        "wifi_drops",
        "live_source",
        "auto_restore",
        "distinct_clocks",
        "binary_matched",
        "short_test",
        "assertions",
        "notes",
    }
)

PAUSE_REASON_TEXT = {
    "boot_rollback_detected": "A clock rolled back on startup",
    "install_failure_threshold_exceeded": "Install failures crossed the safety limit",
    "silent_after_start_threshold_exceeded": "Clocks went silent right after starting the update",
}

TARGET_REASON_TEXT = {
    "boot_validation_failed": "failed startup health check",
    "rollback_triggered": "reverted to the previous version on startup",
    "download_failed": "download interrupted",
    "flash_write_failed": "install write interrupted",
    "hash_mismatch": "firmware verification failed",
    "outside_maintenance_window": "waiting for overnight window",
    "auto_updates_disabled": "automatic updates turned off",
    "low_battery": "waiting for power",
}


def _short_date(value):
    if value is None:
        return "—"
    try:
        if isinstance(value, (int, float)):
            dt = datetime.datetime.fromtimestamp(int(value), datetime.timezone.utc)
        else:
            text = str(value).replace("Z", "+00:00")
            dt = datetime.datetime.fromisoformat(text)
        return dt.strftime("%b %-d")
    except (ValueError, OSError, OverflowError):
        return str(value)[:10]


def _short_datetime(value):
    if value is None:
        return "—"
    try:
        dt = datetime.datetime.fromtimestamp(int(value), datetime.timezone.utc)
        return dt.strftime("%b %-d, %H:%M UTC")
    except (ValueError, OSError, OverflowError):
        return str(value)


def _format_duration(seconds):
    seconds = max(0, int(round(seconds)))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        mins, secs = divmod(seconds, 60)
        return f"{mins}m {secs:02d}s" if secs else f"{mins}m"
    if seconds < 86400:
        hours, rem = divmod(seconds, 3600)
        mins = rem // 60
        return f"{hours}h {mins:02d}m" if mins else f"{hours}h"
    days, rem = divmod(seconds, 86400)
    hours = rem // 3600
    mins = (rem % 3600) // 60
    if hours:
        return f"{days}d {hours}h {mins:02d}m" if mins else f"{days}d {hours}h"
    return f"{days}d"


def _format_size(size_bytes):
    if not size_bytes:
        return "—"
    return f"{size_bytes / (1024 * 1024):.2f} MB"


def _clean_text(value, limit=120):
    if not isinstance(value, str):
        raise ApiError("invalid_report", "Text field must be a string", 422)
    cleaned = " ".join(value.split()).strip()
    if not cleaned or len(cleaned) > limit:
        raise ApiError("invalid_report", f"Text must be 1-{limit} characters", 422)
    return cleaned


def _validate_non_negative_int(value, name, maximum=1_000_000):
    if isinstance(value, bool) or not isinstance(value, int) or not (0 <= value <= maximum):
        raise ApiError("invalid_report", f"{name} must be an integer between 0 and {maximum}", 422)
    return value


def _validate_finite_number(value, name, minimum=0.0, maximum=1_000_000.0):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not (minimum <= float(value) <= maximum)
    ):
        raise ApiError("invalid_report", f"{name} is out of bounds", 422)
    return round(float(value), 2)


def _sanitize_report_summary(raw):
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ApiError("invalid_report", "summary must be a JSON object", 422)
    extra = set(raw) - ALLOWED_SUMMARY_KEYS
    if extra:
        raise ApiError(
            "invalid_report",
            f"Unsupported report summary fields: {', '.join(sorted(extra))}",
            422,
        )
    out = {}
    for key in ("checks_passed", "checks_total", "duration_s", "elapsed_s", "resets", "rollbacks", "wifi_drops"):
        if key in raw and raw[key] is not None:
            out[key] = _validate_non_negative_int(raw[key], key, maximum=86400 * 14)
    if "checks_passed" in out and "checks_total" in out and out["checks_passed"] > out["checks_total"]:
        raise ApiError("invalid_report", "checks_passed cannot exceed checks_total", 422)
    if "verified_pct" in raw and raw["verified_pct"] is not None:
        out["verified_pct"] = _validate_finite_number(raw["verified_pct"], "verified_pct", 0.0, 100.0)
    if "min_heap_kb" in raw and raw["min_heap_kb"] is not None:
        out["min_heap_kb"] = _validate_finite_number(raw["min_heap_kb"], "min_heap_kb", 0.0, 1024.0)
    for key in ("distinct_clocks", "binary_matched", "short_test"):
        if key in raw and raw[key] is not None:
            if not isinstance(raw[key], bool):
                raise ApiError("invalid_report", f"{key} must be a boolean", 422)
            out[key] = raw[key]
    for key in ("live_source", "auto_restore"):
        if key in raw and raw[key] is not None:
            out[key] = _clean_text(raw[key], 48)
    if "assertions" in raw and raw["assertions"] is not None:
        items = raw["assertions"]
        if not isinstance(items, list) or len(items) > 20:
            raise ApiError("invalid_report", "assertions must be a list of at most 20 items", 422)
        cleaned_items = []
        for item in items:
            if not isinstance(item, dict):
                raise ApiError("invalid_report", "each assertion must be an object", 422)
            name = _clean_text(item.get("name"), 80)
            value = _clean_text(item.get("value", "Passed"), 48)
            tone = item.get("tone", "ok")
            if not isinstance(tone, str) or tone not in ("ok", "active", "danger", "upcoming"):
                raise ApiError("invalid_report", "invalid assertion tone", 422)
            cleaned_items.append({"name": name, "value": value, "tone": tone})
        out["assertions"] = cleaned_items
    if "notes" in raw and raw["notes"] is not None:
        notes = raw["notes"]
        if not isinstance(notes, list) or len(notes) > 8:
            raise ApiError("invalid_report", "notes must be a list of at most 8 short strings", 422)
        out["notes"] = [_clean_text(note, 180) for note in notes]
    return out


def _select_latest_reports(report_rows):
    """Choose the authoritative report per stage using server-arrival order across runs and highest (sequence, id) within a run."""
    runs = {}
    for row in report_rows:
        key = (row["stage"], row["run_id"])
        entry = runs.get(key)
        if entry is None:
            runs[key] = {
                "first_seen": (row["received_at"], row["id"]),
                "latest_row": row,
            }
        else:
            seen = (row["received_at"], row["id"])
            if seen < entry["first_seen"]:
                entry["first_seen"] = seen
            if (row["sequence"], row["id"]) > (
                entry["latest_row"]["sequence"],
                entry["latest_row"]["id"],
            ):
                entry["latest_row"] = row

    latest = {}
    for (stage, _run_id), entry in runs.items():
        rank = (entry["first_seen"], entry["latest_row"]["sequence"], entry["latest_row"]["id"])
        if stage not in latest or rank > latest[stage][0]:
            latest[stage] = (rank, entry["latest_row"])
    return {stage: pair[1] for stage, pair in latest.items()}


def _latest_reports_for_release_ids(connection, release_ids):
    if not release_ids:
        return {}
    ph = ",".join("?" for _ in release_ids)
    rows = connection.execute(
        f"SELECT * FROM release_reports WHERE release_id IN ({ph})",
        release_ids,
    ).fetchall()
    return _select_latest_reports(rows)


def evaluate_approval_eligibility(primary_release, latest_reports):
    """Single source of truth for approval eligibility shared by dashboard & approve endpoint."""
    if not primary_release["metadata_complete"]:
        return False, "release_metadata_incomplete", "Synchronize release metadata before approving"

    build_rep = latest_reports.get("build")
    if build_rep and build_rep["status"] != "passed":
        return False, "stage_not_passed", f"Build checks are {build_rep['status']}"

    dev_rep = latest_reports.get("dev")
    if not dev_rep:
        return False, "missing_dev_report", "A passing AI Dev stress test report is required before approval"
    if dev_rep["status"] != "passed":
        return False, "stage_not_passed", f"Cannot approve while AI Dev stage is {dev_rep['status']}"
    dev_summary = json.loads(dev_rep["report_json"] or "{}")
    if dev_summary.get("binary_matched") is False:
        return False, "binary_mismatch", "AI Dev binary verification did not match this release"

    stable_rep = latest_reports.get("stable")
    if not stable_rep:
        return False, "missing_stable_report", "A passing AI Stable overnight report is required before approval"
    if stable_rep["status"] != "passed":
        return False, "stage_not_passed", f"Cannot approve while AI Stable stage is {stable_rep['status']}"
    stable_summary = json.loads(stable_rep["report_json"] or "{}")
    if stable_summary.get("short_test") is True:
        return False, "short_test_ineligible", "Short test runs are not eligible for release approval"
    if stable_summary.get("binary_matched") is not True:
        return False, "binary_mismatch", "AI Stable report must confirm exact binary match with AI Dev"
    if stable_summary.get("distinct_clocks") is not True:
        return False, "distinct_clocks_required", "AI Stable report must verify two distinct physical clocks were tested"

    return True, None, None


def submit_report(connection, release_id, payload, actor, now=None):
    """Store sanitized, monotonic, idempotent bench/build report evidence for a release."""
    current = now_epoch() if now is None else int(now)
    if not isinstance(payload, dict):
        raise ApiError("invalid_report", "Report body must be a JSON object", 422)

    stage = payload.get("stage")
    if not isinstance(stage, str) or stage not in VALID_REPORT_STAGES:
        raise ApiError("invalid_report", "stage must be build, dev, or stable", 422)
    status = payload.get("status")
    if not isinstance(status, str) or status not in VALID_REPORT_STATUSES:
        raise ApiError("invalid_report", "status must be running, passed, or failed", 422)
    run_id = payload.get("run_id")
    if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
        raise ApiError("invalid_report", "run_id must be a safe identifier (1-64 chars)", 422)
    sequence = _validate_non_negative_int(payload.get("sequence", 0), "sequence", maximum=100_000)

    sha = payload.get("firmware_sha256")
    if not isinstance(sha, str) or not SHA256_RE.fullmatch(sha.lower()):
        raise ApiError("invalid_report", "firmware_sha256 must be a valid SHA-256 hex digest", 422)

    started_at = _validate_non_negative_int(
        payload.get("started_at", current), "started_at", maximum=4_102_444_800
    )
    if started_at == 0:
        raise ApiError("invalid_report", "started_at must be positive", 422)
    deadline_at = payload.get("deadline_at")
    if deadline_at is not None:
        deadline_at = _validate_non_negative_int(deadline_at, "deadline_at", maximum=4_102_444_800)
        if deadline_at < started_at:
            raise ApiError("invalid_report", "deadline_at cannot precede started_at", 422)
    finished_at = payload.get("finished_at")
    if finished_at is not None:
        finished_at = _validate_non_negative_int(finished_at, "finished_at", maximum=4_102_444_800)
        if finished_at < started_at:
            raise ApiError("invalid_report", "finished_at cannot precede started_at", 422)
    elif status in ("passed", "failed"):
        finished_at = current

    summary = _sanitize_report_summary(payload.get("summary"))
    serialized = json_text(summary)

    connection.execute("BEGIN IMMEDIATE")
    try:
        release = connection.execute(
            "SELECT * FROM releases WHERE id=?", (release_id,)
        ).fetchone()
        if not release:
            raise ApiError("release_not_found", "release not found", 404)
        if sha.lower() != release["firmware_sha256"].lower():
            raise ApiError(
                "firmware_hash_mismatch",
                "Report firmware_sha256 does not match the release binary",
                409,
            )

        related_ids = [
            r["id"]
            for r in connection.execute(
                "SELECT id FROM releases WHERE version=? AND hardware=? AND lower(firmware_sha256)=?",
                (release["version"], release["hardware"], release["firmware_sha256"].lower()),
            )
        ]
        ph = ",".join("?" for _ in related_ids)

        existing = connection.execute(
            f"SELECT * FROM release_reports WHERE release_id IN ({ph}) AND stage=? AND run_id=? AND sequence=? ORDER BY id DESC LIMIT 1",
            (*related_ids, stage, run_id, sequence),
        ).fetchone()
        if existing:
            if (
                existing["status"] == status
                and existing["firmware_sha256"].lower() == sha.lower()
                and existing["report_json"] == serialized
            ):
                connection.commit()
                return {
                    "id": existing["id"],
                    "release_id": existing["release_id"],
                    "stage": stage,
                    "run_id": run_id,
                    "sequence": sequence,
                    "status": status,
                    "duplicate": True,
                }
            raise ApiError(
                "report_sequence_conflict",
                "A different report already exists for this run_id and sequence",
                409,
            )

        # Reject out-of-order / stale sequences and post-terminal updates across ALL
        # channel rows sharing the same binary (version + hardware + firmware_sha256).
        latest_in_run = connection.execute(
            f"SELECT sequence, status FROM release_reports "
            f"WHERE release_id IN ({ph}) AND stage=? AND run_id=? ORDER BY sequence DESC, id DESC LIMIT 1",
            (*related_ids, stage, run_id),
        ).fetchone()
        if latest_in_run:
            if sequence < latest_in_run["sequence"]:
                raise ApiError(
                    "stale_report_sequence",
                    f"Sequence {sequence} is older than latest recorded sequence {latest_in_run['sequence']} for run {run_id}",
                    409,
                )
            if latest_in_run["status"] in ("passed", "failed"):
                raise ApiError(
                    "run_already_finalized",
                    f"Run {run_id} already finished with status '{latest_in_run['status']}'",
                    409,
                )

        cursor = connection.execute(
            "INSERT INTO release_reports(release_id, firmware_sha256, stage, run_id, sequence, status, "
            "started_at, deadline_at, finished_at, received_at, actor, report_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                release_id,
                sha.lower(),
                stage,
                run_id,
                sequence,
                status,
                started_at,
                deadline_at,
                finished_at,
                current,
                actor,
                serialized,
            ),
        )
        rollouts.audit(
            connection,
            actor,
            "submit_release_report",
            {
                "release_id": release_id,
                "stage": stage,
                "run_id": run_id,
                "sequence": sequence,
                "status": status,
            },
        )
        connection.commit()
        return {
            "id": cursor.lastrowid,
            "release_id": release_id,
            "stage": stage,
            "run_id": run_id,
            "sequence": sequence,
            "status": status,
            "duplicate": False,
        }
    except Exception:
        connection.rollback()
        raise


def approve_release(connection, release_id, payload, actor, now=None):
    """Atomically verify eligibility, record scorecard approval, and optionally start 10% canary."""
    current = now_epoch() if now is None else int(now)
    payload = {} if payload is None else payload
    if not isinstance(payload, dict):
        raise ApiError("invalid_approval", "Approval body must be a JSON object", 422)

    notes = payload.get("notes", "")
    if not isinstance(notes, str) or len(notes) > 240:
        raise ApiError("invalid_approval", "notes must be a short string", 422)
    notes = " ".join(notes.split()).strip()

    raw_start = payload.get("start_canary", False)
    if not isinstance(raw_start, bool):
        raise ApiError("invalid_approval", "start_canary must be a boolean", 422)
    start_canary = raw_start

    expected_sha = payload.get("firmware_sha256")
    if expected_sha is not None and not isinstance(expected_sha, str):
        raise ApiError("invalid_approval", "firmware_sha256 must be a hex string", 422)

    created_rollout_row = None
    connection.execute("BEGIN IMMEDIATE")
    try:
        release = connection.execute(
            "SELECT * FROM releases WHERE id=?", (release_id,)
        ).fetchone()
        if not release:
            raise ApiError("release_not_found", "release not found", 404)

        if expected_sha is not None and expected_sha.lower() != release["firmware_sha256"].lower():
            raise ApiError(
                "firmware_hash_mismatch",
                "Approval firmware_sha256 does not match the release binary",
                409,
            )

        related_rows = connection.execute(
            "SELECT * FROM releases WHERE version=? AND hardware=? AND lower(firmware_sha256)=?",
            (release["version"], release["hardware"], release["firmware_sha256"].lower()),
        ).fetchall()
        stable_row = next((r for r in related_rows if r["channel"] == "stable"), None)
        primary_row = stable_row or release
        related_ids = [r["id"] for r in related_rows]
        latest = _latest_reports_for_release_ids(connection, related_ids)

        eligible, err_code, err_msg = evaluate_approval_eligibility(primary_row, latest)
        if not eligible:
            raise ApiError(err_code, err_msg, 409)

        if start_canary and (not stable_row or not stable_row["metadata_complete"]):
            raise ApiError(
                "stable_manifest_required",
                "A matching verified stable signed manifest is required before starting a 10% customer canary",
                409,
            )

        connection.execute(
            "INSERT INTO release_approvals(release_id, firmware_sha256, actor, approved_at, notes) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(release_id, firmware_sha256) DO UPDATE SET actor=excluded.actor, approved_at=excluded.approved_at, notes=excluded.notes",
            (primary_row["id"], release["firmware_sha256"].lower(), actor, current, notes),
        )
        rollouts.audit(
            connection,
            actor,
            "approve_release",
            {
                "release_id": primary_row["id"],
                "version": release["version"],
                "firmware_sha256": release["firmware_sha256"].lower(),
                "start_canary": start_canary,
            },
        )

        if start_canary:
            existing_stable = connection.execute(
                "SELECT * FROM rollouts WHERE release_id=? AND kind='stable' ORDER BY id DESC LIMIT 1",
                (stable_row["id"],),
            ).fetchone()
            if existing_stable:
                created_rollout_row = existing_stable
            else:
                created_rollout_row = rollouts.create_in_tx(
                    connection,
                    {"release_id": stable_row["id"], "kind": "stable", "percentage": 10},
                    actor,
                )

        connection.commit()
    except Exception:
        connection.rollback()
        raise

    return {
        "approved": True,
        "release_id": primary_row["id"],
        "firmware_sha256": release["firmware_sha256"].lower(),
        "actor": actor,
        "approved_at": current,
        "rollout": rollouts.serialize(connection, created_rollout_row) if created_rollout_row else None,
    }


def _clock_display_name(target):
    name = (target.get("friendly_name") or "").strip()
    if name:
        return name
    install_id = target.get("installation_id") or ""
    return f"Clock {install_id[:6]}" if install_id else "Clock"


def _human_reason(reason):
    if not reason:
        return "startup check failed"
    return TARGET_REASON_TEXT.get(reason, str(reason).replace("_", " "))


def _wave_bucket(percentage):
    if percentage <= 25:
        return "w10"
    if percentage <= 75:
        return "w50"
    return "w100"


def _wave_stage_order(key):
    return {"w10": 0, "w50": 1, "w100": 2}[key]


def _load_all_wave_history(connection):
    """Pre-load rollout percentage transitions once per dashboard build for O(1) per-release lookups."""
    by_rollout = {}
    rows = connection.execute(
        "SELECT action, summary_json, created_at FROM audit_events "
        "WHERE action IN ('create_rollout', 'update_rollout') ORDER BY id ASC"
    ).fetchall()
    for row in rows:
        try:
            summary = json.loads(row["summary_json"] or "{}")
        except ValueError:
            continue
        rid = summary.get("rollout_id")
        pct = summary.get("percentage")
        if isinstance(rid, int) and isinstance(pct, int) and 1 <= pct <= 100:
            entry = by_rollout.setdefault(rid, {"buckets": set(), "transitions": []})
            bucket = _wave_bucket(pct)
            entry["buckets"].add(bucket)
            entry["transitions"].append((bucket, pct, row["created_at"]))
    return by_rollout


def _observed_wave_buckets(wave_history, rollout_id, current_percentage):
    entry = wave_history.get(rollout_id)
    buckets = set(entry["buckets"]) if entry else set()
    transitions = list(entry["transitions"]) if entry else []
    buckets.add(_wave_bucket(current_percentage))
    return buckets, transitions


def _active_firmware_counts(connection, current):
    """Check each clock once per dashboard request, regardless of release count."""
    cutoff = current - 30 * 86400
    devices = connection.execute(
        "SELECT retired_at, blocked_at, capabilities_json, hardware, firmware_version "
        "FROM devices WHERE last_checkin_at >= ? AND last_checkin_at != 0",
        (cutoff,),
    )
    return Counter(
        (device["hardware"], device["firmware_version"])
        for device in devices
        if rollouts.compatible(device)
    )


def _eligible_count_for_release(firmware_counts, release_row):
    """Apply the stable rollout version bounds to each distinct firmware group."""
    rel_ver = rollouts.version(release_row["version"])
    min_ver = rollouts.version(release_row["minimum_ota_version"])
    return sum(
        count
        for (hardware, firmware), count in firmware_counts.items()
        if hardware == release_row["hardware"]
        and min_ver <= rollouts.version(firmware) < rel_ver
    )


def _build_wave_clocks(targets, slot_count=5):
    """Map real rollout targets into representative visual clock slots, surfacing failures first."""
    priority = {
        "rolled_back": 0,
        "failed": 1,
        "installing": 2,
        "boot_validated": 3,
        "deferred": 4,
        "targeted": 5,
    }
    ordered = sorted(
        targets,
        key=lambda t: (
            priority.get(t.get("status"), 6),
            -(t.get("updated_at") or 0),
        ),
    )
    visual = []
    for target in ordered[:slot_count]:
        st = target.get("status")
        if st in ("rolled_back", "failed"):
            visual.append("failed")
        elif st == "installing":
            visual.append("installing")
        elif st == "boot_validated":
            visual.append("run")
        else:
            visual.append("waiting")
    while len(visual) < slot_count:
        visual.append("waiting")
    return visual


def _build_rollback_summary(rollout_dict):
    targets = rollout_dict.get("targets") or []
    rolled = [t for t in targets if t.get("status") == "rolled_back"]
    failed = [t for t in targets if t.get("status") == "failed"]
    silent = [t for t in targets if t.get("silent_after_start")]
    if rolled:
        first = rolled[0]
        who = _clock_display_name(first)
        why = _human_reason(first.get("reason"))
        extra = f" (+{len(rolled) - 1} more)" if len(rolled) > 1 else ""
        return f"{who} rolled back{extra} ({why})."
    if failed:
        first = failed[0]
        who = _clock_display_name(first)
        why = _human_reason(first.get("reason"))
        extra = f" (+{len(failed) - 1} more)" if len(failed) > 1 else ""
        return f"{who} failed to install{extra} ({why})."
    if silent:
        names = ", ".join(_clock_display_name(t) for t in silent[:2])
        return f"{names} went silent right after starting the update."
    reason = rollout_dict.get("pause_reason")
    if reason:
        return PAUSE_REASON_TEXT.get(reason, reason.replace("_", " ")) + "."
    return None


def _build_target_rows(targets, cohort_count, now, *, limit=7):
    """Build crisp 2-column clock list rows without raw UUIDs or click-through clutter."""
    priority = {
        "rolled_back": 0,
        "failed": 1,
        "installing": 2,
        "boot_validated": 3,
        "deferred": 4,
        "targeted": 5,
    }
    ordered = sorted(
        targets,
        key=lambda t: (priority.get(t.get("status"), 6), -(t.get("updated_at") or 0)),
    )
    rows = []
    shown = ordered[:limit]
    for target in shown:
        name = _clock_display_name(target)
        st = target.get("status")
        retries = target.get("auto_retry_count") or 0
        if st == "boot_validated":
            age = _format_duration(max(0, now - (target.get("updated_at") or now)))
            val = f"{age} · {retries} retry" if retries == 1 else (f"{age} · {retries} retries" if retries > 1 else age)
            rows.append({"name": name, "value": val, "tone": "ok"})
        elif st == "installing":
            if target.get("silent_after_start"):
                rows.append({"name": name, "value": "Silent after start", "tone": "danger"})
            else:
                rows.append({"name": name, "value": "Installing", "tone": "active"})
        elif st == "rolled_back":
            rows.append({"name": name, "value": f"Rolled back · {_human_reason(target.get('reason'))}", "tone": "danger"})
        elif st == "failed":
            rows.append({"name": name, "value": f"Failed · {_human_reason(target.get('reason'))}", "tone": "danger"})
        elif st == "deferred":
            rows.append({"name": name, "value": _human_reason(target.get("reason")), "tone": "upcoming"})
        else:
            rows.append({"name": name, "value": "Waiting for check-in", "tone": "upcoming"})
    hidden = len(ordered) - len(shown)
    if hidden > 0:
        rows.append({"name": f"{hidden} more in this wave", "value": "Included", "tone": "upcoming"})
    outside = max(0, cohort_count - len(targets))
    if outside > 0:
        rows.append({"name": f"{outside} outside this wave", "value": "Not targeted", "tone": "upcoming"})
    return rows


def build_dashboard(connection, now=None):
    """Build the complete, side-effect-free Release Management Dashboard payload."""
    current = now_epoch() if now is None else int(now)

    release_rows = connection.execute(
        "SELECT * FROM releases ORDER BY published_at DESC, id DESC"
    ).fetchall()
    rollout_rows = connection.execute(
        "SELECT * FROM rollouts ORDER BY id DESC LIMIT 200"
    ).fetchall()
    serialized_rollouts = rollouts.serialize_many(connection, rollout_rows)
    rollouts_by_release = {}
    for item in serialized_rollouts:
        rollouts_by_release.setdefault(item["release_id"], []).append(item)

    approvals_rows = connection.execute("SELECT * FROM release_approvals").fetchall()
    approvals_by_key = {
        (row["release_id"], row["firmware_sha256"].lower()): row
        for row in approvals_rows
    }

    report_rows = connection.execute("SELECT * FROM release_reports").fetchall()
    reports_by_release = {}
    for row in report_rows:
        reports_by_release.setdefault(row["release_id"], []).append(row)

    firmware_counts = _active_firmware_counts(connection, current) if release_rows else {}
    wave_history = _load_all_wave_history(connection)

    # Group preview & stable rows ONLY when version, hardware, and firmware_sha256 match.
    groups = []
    group_map = {}
    for row in release_rows:
        key = (row["version"], row["hardware"], row["firmware_sha256"].lower())
        if key not in group_map:
            entry = {
                "key": key,
                "version": row["version"],
                "hardware": row["hardware"],
                "sha256": row["firmware_sha256"].lower(),
                "rows": [],
            }
            group_map[key] = entry
            groups.append(entry)
        group_map[key]["rows"].append(row)

    # Sort newest semantic version first (fallback to published_at / id).
    groups.sort(
        key=lambda g: (
            rollouts.version(g["version"]),
            max(r["published_at"] or "" for r in g["rows"]),
            max(r["id"] for r in g["rows"]),
        ),
        reverse=True,
    )

    version_counts = {}
    for g in groups:
        version_counts[g["version"]] = version_counts.get(g["version"], 0) + 1

    built_releases = []

    for group in groups:
        rows = group["rows"]
        stable_row = next((r for r in rows if r["channel"] == "stable"), None)
        preview_row = next((r for r in rows if r["channel"] == "preview"), None)
        primary = stable_row or preview_row or rows[0]
        row_ids = [r["id"] for r in rows]
        unique_key = f"r{primary['id']}-{group['sha256'][:8]}"
        display_id = (
            f"v{group['version']} ({primary['channel']} · {group['sha256'][:6]})"
            if version_counts[group["version"]] > 1
            else f"v{group['version']}"
        )

        # Collect linked rollouts & authoritative bench reports across matching binary rows.
        group_rollouts = []
        for rid in row_ids:
            group_rollouts.extend(rollouts_by_release.get(rid, []))
        group_rollouts.sort(key=lambda r: r["id"], reverse=True)
        stable_rollout = next((r for r in group_rollouts if r["kind"] == "stable"), None)
        candidate_rollout = next((r for r in group_rollouts if r["kind"] == "candidate"), None)

        group_report_rows = []
        for rid in row_ids:
            group_report_rows.extend(reports_by_release.get(rid, []))
        latest_reports = _select_latest_reports(group_report_rows)

        approval_row = None
        for rid in row_ids:
            hit = approvals_by_key.get((rid, group["sha256"]))
            if hit and (approval_row is None or hit["approved_at"] > approval_row["approved_at"]):
                approval_row = hit

        # Summary & release notes from GitHub sync or build report.
        summary_text = next((r["summary_text"] for r in rows if r["summary_text"]), None)
        commit_sha = next((r["commit_sha"] for r in rows if r["commit_sha"]), None)
        github_tag = next((r["github_tag"] for r in rows if r["github_tag"]), None)
        notes = [line.strip() for line in (summary_text or "").splitlines() if line.strip()]
        build_rep = latest_reports.get("build")
        build_summary = json.loads(build_rep["report_json"]) if build_rep else {}
        if not notes and build_summary.get("notes"):
            notes = list(build_summary["notes"])
        short_change = notes[0] if notes else f"Signed {primary['channel']} firmware build"
        if len(short_change) > 96:
            short_change = short_change[:93].rstrip() + "…"

        # --- Stage 1: Build ---
        build_state = "ok"
        build_status = "Passed"
        if build_rep and build_rep["status"] == "failed":
            build_state = "danger"
            build_status = "Failed"
        elif build_rep and build_rep["status"] == "running":
            build_state = "active"
            build_status = "Running"
        elif not primary["metadata_complete"]:
            build_state = "upcoming"
            build_status = "Sync needed"

        build_tests = (
            f"{build_summary['checks_passed']} / {build_summary['checks_total']}"
            if "checks_passed" in build_summary and "checks_total" in build_summary
            else ("Passed" if build_state == "ok" else build_status)
        )
        build_rows = [
            {"name": "Signed manifest", "value": "Verified" if primary["metadata_complete"] else "Sync required", "tone": "ok" if primary["metadata_complete"] else "active"},
            {"name": "Firmware binary", "value": _format_size(primary["firmware_size"]), "tone": "ok"},
            {"name": "SHA-256", "value": f"{group['sha256'][:8]}…{group['sha256'][-4:]}", "tone": "ok"},
            {"name": "Commit", "value": commit_sha[:7] if commit_sha else (github_tag or "—"), "tone": "ok" if commit_sha else "upcoming"},
        ]
        if build_summary.get("assertions"):
            build_rows = build_summary["assertions"]
        stage_build = {
            "state": build_state,
            "label": "Passed" if build_state == "ok" else build_status,
            "status": build_status,
            "kpis": [
                {"label": "Checks", "value": build_tests},
                {"label": "Size", "value": _format_size(primary["firmware_size"])},
                {"label": "Signed", "value": "Yes" if primary["metadata_complete"] else "Pending"},
                {"label": "Channel", "value": "Stable" if stable_row else "Preview"},
            ],
            "rows": build_rows,
            "notes": notes,
        }

        # --- Stage 2: AI Dev ---
        dev_rep = latest_reports.get("dev")
        dev_summary = json.loads(dev_rep["report_json"]) if dev_rep else {}
        if dev_rep:
            d_st = dev_rep["status"]
            dev_state = "ok" if d_st == "passed" else ("active" if d_st == "running" else "danger")
            if dev_state == "ok" and dev_summary.get("binary_matched") is False:
                dev_state = "danger"
            passed_n = dev_summary.get("checks_passed")
            total_n = dev_summary.get("checks_total")
            dev_label = (
                "Hash mismatch"
                if dev_summary.get("binary_matched") is False
                else (
                    f"{passed_n} of {total_n}"
                    if passed_n is not None and total_n is not None
                    else ("Passed" if dev_state == "ok" else ("Testing" if dev_state == "active" else "Failed"))
                )
            )
            dur = _format_duration(dev_summary.get("duration_s") or max(0, (dev_rep["finished_at"] or current) - dev_rep["started_at"]))
            dev_rows = dev_summary.get("assertions") or [
                {"name": "Stress suite", "value": dev_status_text(d_st), "tone": dev_state},
                {"name": "Auto-restore", "value": dev_summary.get("auto_restore", "Not needed"), "tone": "ok" if dev_state == "ok" else "active"},
            ]
            stage_dev = {
                "state": dev_state,
                "label": dev_label,
                "status": "Hash mismatch" if dev_summary.get("binary_matched") is False else dev_status_text(d_st),
                "kpis": [
                    {"label": "Checks", "value": f"{passed_n} / {total_n}" if passed_n is not None and total_n is not None else dev_status_text(d_st)},
                    {"label": "Duration", "value": dur},
                    {"label": "Restarts", "value": str(dev_summary.get("resets", 0))},
                    {"label": "Rollbacks", "value": str(dev_summary.get("rollbacks", 0))},
                ],
                "rows": dev_rows,
                "heartbeat_at": dev_rep["received_at"] if dev_state == "active" else None,
            }
        elif candidate_rollout:
            outcomes = candidate_rollout["outcomes"]
            ok_c = outcomes.get("boot_validated", 0)
            tot_c = candidate_rollout["target_count"]
            bad_c = outcomes.get("failed", 0) + outcomes.get("rolled_back", 0)
            dev_state = "danger" if bad_c else ("ok" if ok_c >= tot_c and tot_c > 0 else "active")
            stage_dev = {
                "state": dev_state,
                "label": f"{ok_c}/{tot_c} validated",
                "status": "Failed" if bad_c else ("Passed" if dev_state == "ok" else "Testing"),
                "kpis": [
                    {"label": "Validated", "value": f"{ok_c} / {tot_c}"},
                    {"label": "Installing", "value": str(outcomes.get("installing", 0))},
                    {"label": "Failed", "value": str(outcomes.get("failed", 0))},
                    {"label": "Rollbacks", "value": str(outcomes.get("rolled_back", 0))},
                ],
                "rows": _build_target_rows(candidate_rollout["targets"], tot_c, current),
            }
        elif stable_rollout:
            stage_dev = {
                "state": "skipped",
                "label": "No report",
                "status": "No bench report",
                "sub": "Bench report was not uploaded before this release was promoted.",
                "kpis": [
                    {"label": "Checks", "value": "—"},
                    {"label": "Duration", "value": "—"},
                    {"label": "Restarts", "value": "—"},
                    {"label": "Evidence", "value": "Not uploaded"},
                ],
                "rows": [{"name": "Bench report sync", "value": "Not uploaded", "tone": "upcoming"}],
            }
        else:
            stage_dev = {
                "state": "upcoming",
                "label": "Waiting",
                "status": "Upcoming",
                "kpis": [
                    {"label": "Checks", "value": "0 / 8"},
                    {"label": "Duration", "value": "~15m"},
                    {"label": "Restarts", "value": "—"},
                    {"label": "Auto-restore", "value": "Armed"},
                ],
                "rows": [{"name": "Waiting for AI Dev stress test", "value": "Not started", "tone": "upcoming"}],
            }

        # --- Stage 3: AI Stable ---
        stable_rep = latest_reports.get("stable")
        stable_summary = json.loads(stable_rep["report_json"]) if stable_rep else {}
        stable_metrics = None
        bench_heartbeat = None
        if stable_rep:
            s_st = stable_rep["status"]
            stable_state = "ok" if s_st == "passed" else ("active" if s_st == "running" else "danger")
            invalid_reasons = []
            if stable_summary.get("short_test") is True:
                invalid_reasons.append("Short test (not eligible)")
            if stable_summary.get("binary_matched") is False:
                invalid_reasons.append("Binary hash mismatch")
            if stable_summary.get("distinct_clocks") is False:
                invalid_reasons.append("Distinct clocks not verified")
            if stable_state == "ok" and invalid_reasons:
                stable_state = "danger"

            elapsed_s = stable_summary.get("elapsed_s") or stable_summary.get("duration_s") or max(0, (stable_rep["finished_at"] or current) - stable_rep["started_at"])
            remaining_s = max(0, (stable_rep["deadline_at"] or 0) - current) if stable_rep["deadline_at"] else 0
            verified_pct = stable_summary.get("verified_pct")
            min_heap_kb = stable_summary.get("min_heap_kb")
            resets = stable_summary.get("resets", 0)
            stable_metrics = {
                "verified_pct": verified_pct,
                "min_heap_kb": min_heap_kb,
                "resets": resets,
            }
            if stable_state == "active":
                age_s = max(0, current - stable_rep["received_at"])
                bench_heartbeat = {
                    "received_at": stable_rep["received_at"],
                    "age_s": age_s,
                    "delayed": age_s >= BENCH_STALE_AFTER_S,
                }
            s_label = (
                "Not eligible"
                if invalid_reasons
                else (
                    f"{_format_duration(remaining_s)}"
                    if stable_state == "active" and remaining_s > 0
                    else (_format_duration(elapsed_s) if stable_state == "ok" else dev_status_text(s_st))
                )
            )
            bin_matched = stable_summary.get("binary_matched")
            distinct_ok = stable_summary.get("distinct_clocks")
            s_rows = stable_summary.get("assertions") or [
                {"name": "Live readings", "value": stable_summary.get("live_source", "Live"), "tone": "ok" if stable_state != "danger" else "danger"},
                {"name": "Home Wi-Fi", "value": f"{stable_summary.get('wifi_drops', 0)} drops", "tone": "ok" if stable_summary.get("wifi_drops", 0) == 0 else "active"},
                {"name": "Memory", "value": "Healthy" if (min_heap_kb is None or min_heap_kb >= 24) else "Low", "tone": "ok" if (min_heap_kb is None or min_heap_kb >= 24) else "danger"},
                {"name": "Same build as AI Dev", "value": "Matched" if bin_matched is True else ("Mismatch" if bin_matched is False else "Unverified"), "tone": "ok" if bin_matched is True else ("danger" if bin_matched is False else "upcoming")},
                {"name": "Distinct physical clocks", "value": "Verified" if distinct_ok is True else ("Failed" if distinct_ok is False else "Unverified"), "tone": "ok" if distinct_ok is True else ("danger" if distinct_ok is False else "upcoming")},
            ]
            stage_stable = {
                "state": stable_state,
                "label": s_label,
                "status": invalid_reasons[0] if invalid_reasons else dev_status_text(s_st),
                "sub": "; ".join(invalid_reasons) if invalid_reasons else None,
                "deadline_at": stable_rep["deadline_at"],
                "remaining_s": remaining_s if stable_state == "active" else 0,
                "kpis": [
                    {"label": "Done" if stable_state == "active" else "Duration", "value": _format_duration(elapsed_s)},
                    {"label": "Live readings", "value": f"{verified_pct:.1f}%" if verified_pct is not None else "—", "metric": "verified_pct"},
                    {"label": "Restarts", "value": str(resets), "metric": "resets"},
                    {"label": "Lowest memory", "value": f"{round(min_heap_kb)} KB" if min_heap_kb is not None else "—", "metric": "min_heap_kb"},
                ],
                "rows": s_rows,
            }
        elif stable_rollout:
            stage_stable = {
                "state": "skipped",
                "label": "No report",
                "status": "No bench report",
                "sub": "Overnight report was not uploaded before this release was promoted.",
                "kpis": [
                    {"label": "Duration", "value": "—"},
                    {"label": "Live readings", "value": "—"},
                    {"label": "Restarts", "value": "—"},
                    {"label": "Lowest memory", "value": "—"},
                ],
                "rows": [{"name": "Overnight report sync", "value": "Not uploaded", "tone": "upcoming"}],
            }
        else:
            stage_stable = {
                "state": "upcoming",
                "label": "12–24h",
                "status": "Upcoming",
                "kpis": [
                    {"label": "Duration", "value": "12–24h"},
                    {"label": "Live readings", "value": "Required"},
                    {"label": "Restarts", "value": "—"},
                    {"label": "Lowest memory", "value": "—"},
                ],
                "rows": [{"name": "Waiting for AI Dev to pass", "value": "Not started", "tone": "upcoming"}],
            }

        # --- Exact release-specific eligible fleet count (reusing rollouts.create predicate) ---
        release_eligible_count = _eligible_count_for_release(firmware_counts, primary)

        # --- Stage 4: Approval (shared eligibility function!) ---
        eligible_for_approval, _elig_code, elig_msg = evaluate_approval_eligibility(primary, latest_reports)
        explicitly_approved = approval_row is not None
        approved = explicitly_approved or stable_rollout is not None
        ready_to_approve = eligible_for_approval and not approved

        if explicitly_approved:
            actor_name = approval_row["actor"].split(":")[0]
            when_text = _short_datetime(approval_row["approved_at"])
            stage_approval = {
                "state": "ok",
                "label": "Approved",
                "status": "Approved",
                "kpis": [
                    {"label": "Approved by", "value": actor_name},
                    {"label": "Clocks tested", "value": "2" if (dev_rep and stable_rep) else "—"},
                    {"label": "Checks", "value": "3 / 3"},
                    {"label": "Plan", "value": "3 waves"},
                ],
                "rows": [
                    {"name": "Build", "value": "Passed", "tone": "ok"},
                    {"name": "AI Dev", "value": stage_dev["status"], "tone": stage_dev["state"]},
                    {"name": "AI Stable", "value": stage_stable["status"], "tone": stage_stable["state"]},
                    {"name": "Approved", "value": when_text, "tone": "ok"},
                ],
            }
        elif stable_rollout is not None:
            actor_name = stable_rollout["administrator"].split(":")[0]
            when_text = _short_datetime(stable_rollout["created_at"])
            stage_approval = {
                "state": "skipped",
                "label": "Direct rollout",
                "status": "Rolled out without scorecard",
                "sub": "Stable rollout was started directly without recording a dashboard scorecard approval.",
                "kpis": [
                    {"label": "Started by", "value": actor_name},
                    {"label": "Scorecard", "value": "Not recorded"},
                    {"label": "Bench reports", "value": f"{int(bool(dev_rep)) + int(bool(stable_rep))} / 2"},
                    {"label": "Plan", "value": "3 waves"},
                ],
                "rows": [
                    {"name": "Build", "value": stage_build["status"], "tone": stage_build["state"]},
                    {"name": "AI Dev", "value": stage_dev["status"], "tone": stage_dev["state"]},
                    {"name": "AI Stable", "value": stage_stable["status"], "tone": stage_stable["state"]},
                    {"name": "Rollout started", "value": when_text, "tone": "upcoming"},
                ],
            }
        elif ready_to_approve:
            first_wave_est = max(1, math.ceil(release_eligible_count * 0.10)) if release_eligible_count else 0
            stage_approval = {
                "state": "active",
                "label": "Ready",
                "status": "Ready to approve",
                "kpis": [
                    {"label": "Checks", "value": "3 / 3"},
                    {"label": "Clocks tested", "value": "2"},
                    {"label": "First wave", "value": f"{first_wave_est} clocks"},
                    {"label": "Watch time", "value": "2 days"},
                ],
                "rows": [
                    {"name": "Build", "value": "Passed", "tone": "ok"},
                    {"name": "AI Dev", "value": "Passed", "tone": "ok"},
                    {"name": "AI Stable", "value": "Passed", "tone": "ok"},
                    {"name": "Your approval", "value": "Waiting", "tone": "active"},
                ],
            }
        else:
            passed_count = sum(1 for st in (stage_build, stage_dev, stage_stable) if st["state"] == "ok")
            stage_approval = {
                "state": "upcoming",
                "label": "Waiting",
                "status": "Upcoming",
                "sub": elig_msg if (dev_rep or stable_rep) else None,
                "kpis": [
                    {"label": "Checks", "value": f"{passed_count} / 3"},
                    {"label": "Clocks tested", "value": "2"},
                    {"label": "First wave", "value": "10%"},
                    {"label": "Plan", "value": "3 waves"},
                ],
                "rows": [
                    {"name": "Build", "value": stage_build["status"], "tone": stage_build["state"]},
                    {"name": "AI Dev", "value": stage_dev["status"], "tone": stage_dev["state"]},
                    {"name": "AI Stable", "value": stage_stable["status"], "tone": stage_stable["state"]},
                    {"name": "Your approval", "value": "Waiting", "tone": "upcoming"},
                ],
            }

        # --- Stages 5a (10%), 5b (50%), 5c (100%) ---
        cohort_total = stable_rollout["cohort_count"] if stable_rollout else release_eligible_count
        est_10 = max(1, math.ceil(cohort_total * 0.10)) if cohort_total else 0
        est_50 = max(est_10, math.ceil(cohort_total * 0.50)) if cohort_total else 0
        est_100 = cohort_total

        clocks_visual = ["waiting"] * 5
        wave_stages = {}
        alert_info = None
        shipped_complete = False

        if stable_rollout:
            pct = stable_rollout["percentage"]
            cur_wave = _wave_bucket(pct)
            cur_idx = _wave_stage_order(cur_wave)
            outcomes = stable_rollout["outcomes"]
            targets = stable_rollout["targets"]
            targeted = stable_rollout["target_count"]
            validated = outcomes.get("boot_validated", 0)
            installing = outcomes.get("installing", 0)
            retries = outcomes.get("auto_retried", 0)
            rollbacks_n = outcomes.get("rolled_back", 0)
            failed_n = outcomes.get("failed", 0)
            deferred_n = outcomes.get("deferred", 0)
            waiting_n = outcomes.get("waiting_for_contact", 0)
            paused = bool(stable_rollout["paused"])
            auto_paused = bool(stable_rollout.get("auto_paused_at") or stable_rollout.get("pause_reason"))
            stage_started = stable_rollout.get("stage_changed_at") or stable_rollout["created_at"]
            window_s = WAVE_WINDOWS_S[cur_wave]
            elapsed_wave_s = max(0, current - stage_started)
            remaining_wave_s = max(0, window_s - elapsed_wave_s)

            # S7: Require EXACTLY 100% for Shipped status!
            shipped_complete = (
                pct == 100
                and not paused
                and rollbacks_n == 0
                and failed_n == 0
                and (elapsed_wave_s >= window_s or (targeted > 0 and validated >= targeted))
            )

            observed_buckets, transitions = _observed_wave_buckets(wave_history, stable_rollout["id"], pct)

            clocks_visual = _build_wave_clocks(targets, slot_count=5)
            if shipped_complete:
                clocks_visual = ["done" if c == "run" else c for c in clocks_visual]

            rollback_msg = _build_rollback_summary(stable_rollout) if (auto_paused or rollbacks_n or failed_n) else None
            if auto_paused:
                alert_info = {
                    "title": "Auto-paused",
                    "message": rollback_msg or "Rollout paused automatically by safety guardrails.",
                }
            elif paused:
                alert_info = {
                    "title": "Rollout paused",
                    "message": "New installations are on hold until you resume.",
                }

            healthy_sub = None
            if not auto_paused and retries > 0 and rollbacks_n == 0 and failed_n == 0:
                healthy_sub = (
                    f"Healthy · {retries} clock hit a one-off snag, auto-retried once, and kept going."
                    if retries == 1
                    else f"Healthy · {retries} clocks used automatic retry with zero rollbacks."
                )

            wave_defs = [
                ("w10", est_10, est_10, "2 days", "Approval"),
                ("w50", est_50, max(0, est_50 - est_10), "2 days", "10% review"),
                ("w100", est_100, max(0, est_100 - est_50), "3 days", "50% review"),
            ]
            for wkey, est_total, est_add, soak_label, after_label in wave_defs:
                widx = _wave_stage_order(wkey)
                if widx < cur_idx:
                    # S8: Never fabricate perfect counts/zero retries for earlier waves!
                    if wkey in observed_buckets:
                        matching_ts = [ts for b, _p, ts in transitions if b == wkey]
                        wave_stages[wkey] = {
                            "state": "advanced",
                            "label": "Expanded",
                            "status": "Expanded",
                            "sub": "Rollout expanded past this wave; live per-clock counts are shown on the active wave.",
                            "kpis": [
                                {"label": "Status", "value": "Expanded"},
                                {"label": "Started", "value": _short_date(matching_ts[0]) if matching_ts else "—"},
                                {"label": "Current wave", "value": f"{pct}%"},
                                {"label": "Cohort", "value": str(cohort_total)},
                            ],
                            "rows": [
                                {"name": "Expanded to later wave", "value": f"{pct}% active", "tone": "ok"},
                            ],
                        }
                    else:
                        wave_stages[wkey] = {
                            "state": "skipped",
                            "label": "Skipped",
                            "status": "Skipped",
                            "sub": f"Rollout moved directly to {pct}% without stopping at this wave.",
                            "kpis": [],
                            "rows": [
                                {"name": "Skipped wave", "value": f"Jumped to {pct}%", "tone": "upcoming"},
                            ],
                        }
                elif widx == cur_idx:
                    if auto_paused:
                        wstate = "danger"
                        wstatus = "Auto-paused"
                        wlabel = f"{rollbacks_n} rolled back" if rollbacks_n else (f"{failed_n} failed" if failed_n else "Auto-paused")
                    elif shipped_complete:
                        wstate = "ok"
                        wstatus = "Shipped"
                        wlabel = f"{validated} of {targeted}"
                    else:
                        wstate = "active"
                        wstatus = "Paused" if paused else "Testing"
                        wlabel = (
                            f"{pct}% · {validated}/{targeted}"
                            if pct not in (10, 50, 100)
                            else (f"{validated}/{targeted} validated" if targeted else f"{pct}% active")
                        )

                    kpis = [
                        {"label": "Validated", "value": f"{validated} / {targeted}"},
                        {"label": "Installing", "value": str(installing)},
                        {"label": "Retries", "value": str(retries)},
                        {"label": "Rollbacks", "value": str(rollbacks_n)},
                    ]
                    if shipped_complete and (deferred_n + waiting_n) > 0:
                        kpis[1] = {"label": "Offline / deferred", "value": str(deferred_n + waiting_n)}

                    wave_stages[wkey] = {
                        "state": wstate,
                        "label": wlabel,
                        "status": wstatus,
                        "percentage": pct,
                        "sub": rollback_msg if auto_paused else healthy_sub,
                        "remaining_s": remaining_wave_s if wstate == "active" else 0,
                        "kpis": kpis,
                        "rows": _build_target_rows(targets, cohort_total, current),
                    }
                else:
                    if auto_paused:
                        wave_stages[wkey] = {
                            "state": "upcoming",
                            "label": f"{est_total} clocks",
                            "status": "Not started",
                            "kpis": [
                                {"label": "Clocks", "value": str(est_total)},
                                {"label": "Added", "value": f"+{est_add}"},
                                {"label": "Updated", "value": "0"},
                                {"label": "Status", "value": "Blocked"},
                            ],
                            "rows": [
                                {"name": "Blocked by safety pause", "value": "Protected", "tone": "upcoming"},
                            ],
                        }
                    else:
                        wave_stages[wkey] = {
                            "state": "upcoming",
                            "label": f"{est_total} clocks",
                            "status": "Upcoming",
                            "kpis": [
                                {"label": "Clocks", "value": str(est_total)},
                                {"label": "Added", "value": f"+{est_add}"},
                                {"label": "Watch time", "value": soak_label},
                                {"label": "Updated", "value": "0"},
                            ],
                            "rows": [
                                {"name": "Starts after", "value": after_label, "tone": "upcoming"},
                                {"name": "Needs approval", "value": "Yes", "tone": "upcoming"},
                            ],
                        }
        else:
            wave_stages["w10"] = {
                "state": "upcoming",
                "label": f"{est_10} clocks",
                "status": "Upcoming",
                "kpis": [
                    {"label": "Clocks", "value": str(est_10)},
                    {"label": "Added", "value": f"+{est_10}"},
                    {"label": "Watch time", "value": "2 days"},
                    {"label": "Updated", "value": "0"},
                ],
                "rows": [
                    {"name": "Starts after", "value": "Approval", "tone": "upcoming"},
                    {"name": "Needs approval", "value": "Yes", "tone": "upcoming"},
                ],
            }
            wave_stages["w50"] = {
                "state": "upcoming",
                "label": f"{est_50} clocks",
                "status": "Upcoming",
                "kpis": [
                    {"label": "Clocks", "value": str(est_50)},
                    {"label": "Added", "value": f"+{max(0, est_50 - est_10)}"},
                    {"label": "Watch time", "value": "2 days"},
                    {"label": "Updated", "value": "0"},
                ],
                "rows": [
                    {"name": "Starts after", "value": "10% review", "tone": "upcoming"},
                    {"name": "Needs approval", "value": "Yes", "tone": "upcoming"},
                ],
            }
            wave_stages["w100"] = {
                "state": "upcoming",
                "label": f"{est_100} clocks",
                "status": "Upcoming",
                "kpis": [
                    {"label": "Clocks", "value": str(est_100)},
                    {"label": "Added", "value": f"+{max(0, est_100 - est_50)}"},
                    {"label": "Watch time", "value": "3 days"},
                    {"label": "Updated", "value": "0"},
                ],
                "rows": [
                    {"name": "Starts after", "value": "50% review", "tone": "upcoming"},
                    {"name": "Needs approval", "value": "Yes", "tone": "upcoming"},
                ],
            }

        # Overall status, tone, readout, and default selected stage.
        if stable_rollout:
            pct = stable_rollout["percentage"]
            cur_wave = _wave_bucket(pct)
            paused = bool(stable_rollout["paused"])
            auto_paused = bool(stable_rollout.get("auto_paused_at") or stable_rollout.get("pause_reason"))
            outcomes = stable_rollout["outcomes"]
            targeted = stable_rollout["target_count"]
            validated = outcomes.get("boot_validated", 0)
            rem_s = wave_stages[cur_wave].get("remaining_s", 0)
            if auto_paused:
                tone = "danger"
                status_label = f"Stopped at {pct}%"
                result_summary = (
                    f"{outcomes.get('rolled_back', 0)} clock rolled back"
                    if outcomes.get("rolled_back")
                    else "Auto-paused"
                )
                readout = {"label": "Rollout stopped", "value": f"{pct}% paused"}
                default_stage = cur_wave
            elif shipped_complete:
                tone = "ok"
                status_label = "Shipped"
                result_summary = f"{validated} of {targeted} validated"
                readout = {"label": "Shipped", "value": _short_date(stable_rollout["created_at"])}
                default_stage = "w100"
            else:
                tone = "active"
                status_label = f"{pct}% canary" if pct <= 25 else f"{pct}% rollout"
                result_summary = f"{validated} of {targeted} validated"
                next_label = "50% review in" if pct < 50 else ("100% review in" if pct < 100 else "Final review in")
                readout = (
                    {"label": "Ready to expand" if pct < 100 else "Monitoring complete", "value": f"{pct}% soak done"}
                    if rem_s == 0
                    else {"label": next_label, "value": _format_duration(rem_s)}
                )
                default_stage = cur_wave
        elif ready_to_approve:
            tone = "active"
            status_label = "Ready to approve"
            result_summary = "3 checks passed"
            readout = {"label": "Checks passed", "value": "3 / 3"}
            default_stage = "approval"
        elif stage_stable["state"] == "active":
            tone = "active"
            status_label = "AI Stable"
            rem_s = stage_stable.get("remaining_s", 0)
            result_summary = f"{_format_duration(rem_s)} left" if rem_s else "Testing live"
            readout = {"label": "Ready for review in", "value": _format_duration(rem_s) if rem_s else "Running"}
            default_stage = "stable"
        elif stage_stable["state"] == "danger":
            tone = "danger"
            status_label = "Failed AI Stable"
            result_summary = stage_stable["status"]
            readout = {"label": "AI Stable", "value": "Failed"}
            default_stage = "stable"
        elif stage_dev["state"] == "active":
            tone = "active"
            status_label = "AI Dev"
            result_summary = "Stress test running"
            readout = {"label": "AI Dev", "value": "Running"}
            default_stage = "dev"
        elif stage_dev["state"] == "danger":
            tone = "danger"
            status_label = "Failed AI Dev"
            result_summary = stage_dev["status"]
            readout = {"label": "AI Dev", "value": "Failed"}
            default_stage = "dev"
        elif approved and stable_row:
            tone = "active"
            status_label = "Approved"
            result_summary = "Ready for 10% canary"
            readout = {"label": "Approved", "value": "Start 10%"}
            default_stage = "approval"
        else:
            tone = "upcoming"
            status_label = "Preview" if not stable_row else "Not started"
            result_summary = "Ready for testing" if primary["metadata_complete"] else "Sync required"
            readout = {"label": "Published", "value": _short_date(primary["published_at"])}
            default_stage = "build"

        built_releases.append(
            {
                "key": unique_key,
                "id": display_id,
                "release_id": primary["id"],
                "stable_release_id": stable_row["id"] if stable_row else None,
                "preview_release_id": preview_row["id"] if preview_row else None,
                "version": group["version"],
                "channel": primary["channel"],
                "hardware": group["hardware"],
                "firmware_sha256": group["sha256"],
                "built": _short_date(primary["published_at"]),
                "published_at": primary["published_at"],
                "commit": commit_sha[:7] if commit_sha else None,
                "change": short_change,
                "note": short_change,
                "tone": tone,
                "status": status_label,
                "result": result_summary,
                "open": default_stage,
                "readout": readout,
                "alert": alert_info,
                "bench_heartbeat": bench_heartbeat,
                "ready_to_approve": ready_to_approve,
                "approved": approved,
                "can_start_canary": bool(eligible_for_approval and stable_row and stable_row["metadata_complete"] and not stable_rollout),
                "active_rollout_id": stable_rollout["id"] if stable_rollout and not stable_rollout["ended_at"] else None,
                "active_percentage": stable_rollout["percentage"] if stable_rollout else None,
                "paused": bool(stable_rollout["paused"]) if stable_rollout else False,
                "pausable": bool(stable_rollout and not stable_rollout["ended_at"] and not shipped_complete),
                "expandable": bool(stable_rollout and not stable_rollout["ended_at"] and not stable_rollout["paused"] and stable_rollout["percentage"] < 100),
                "cohort_count": cohort_total,
                "est_counts": {"w10": est_10, "w50": est_50, "w100": est_100},
                "clocks": clocks_visual,
                "stable_metrics": stable_metrics,
                "shipped": shipped_complete,
                "stages": {
                    "build": stage_build,
                    "dev": stage_dev,
                    "stable": stage_stable,
                    "approval": stage_approval,
                    "w10": wave_stages["w10"],
                    "w50": wave_stages["w50"],
                    "w100": wave_stages["w100"],
                },
            }
        )

    # Attach version-to-version AI Stable health comparison against the nearest prior shipped build with metrics.
    for idx, rel in enumerate(built_releases):
        if not rel["stable_metrics"]:
            continue
        prior = next(
            (
                cand
                for cand in built_releases[idx + 1 :]
                if cand["shipped"] and cand["stable_metrics"]
            ),
            None,
        )
        if not prior:
            continue
        deltas = {}
        cur_m = rel["stable_metrics"]
        prev_m = prior["stable_metrics"]
        if cur_m.get("verified_pct") is not None and prev_m.get("verified_pct") is not None:
            diff = round(cur_m["verified_pct"] - prev_m["verified_pct"], 1)
            deltas["verified_pct"] = _delta_obj(diff, "%", higher_is_better=True)
        if cur_m.get("min_heap_kb") is not None and prev_m.get("min_heap_kb") is not None:
            diff = round(cur_m["min_heap_kb"] - prev_m["min_heap_kb"])
            deltas["min_heap_kb"] = _delta_obj(diff, " KB", higher_is_better=True)
        if cur_m.get("resets") is not None and prev_m.get("resets") is not None:
            diff = int(cur_m["resets"] - prev_m["resets"])
            deltas["resets"] = _delta_obj(diff, "", higher_is_better=False)
        if deltas:
            rel["comparison"] = {"baseline_id": prior["id"], "deltas": deltas}

    for rel in built_releases:
        rel.pop("stable_metrics", None)
        rel.pop("shipped", None)

    return {
        "generated_at": current,
        "releases": built_releases,
    }


def _delta_obj(diff, unit, *, higher_is_better):
    if diff == 0:
        return {"text": "same", "direction": "same"}
    improved = diff > 0 if higher_is_better else diff < 0
    sign = "+" if diff > 0 else "−"
    return {
        "text": f"{sign}{abs(diff)}{unit}",
        "direction": "up" if improved else "down",
    }


def dev_status_text(status):
    return {"running": "Testing", "passed": "Passed", "failed": "Failed"}.get(status, status)
