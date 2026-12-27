"""Local stdio MCP server for managing SugarClock Fleet releases and rollouts.

Run as an MCP server (stdio):
    python3 -m fleet.mcp_server --url https://fleet.sugarclock.com --profile prod

Store a scoped bearer token locally (macOS Keychain, or 0600 file on Linux/Windows):
    python3 -m fleet.mcp_server login --profile prod

Verify local credentials and connectivity:
    python3 -m fleet.mcp_server check --profile prod
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import datetime
import getpass
import json
import math
import os
import sys
from typing import Any, Callable, TextIO

from .client import (
    DEFAULT_BASE_URL,
    DEFAULT_PROFILE,
    FleetClient,
    FleetClientError,
    load_token,
    save_token,
    validate_base_url,
    validate_profile,
)

SERVER_NAME = "sugarclock-fleet"
SERVER_VERSION = "1.0.0"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2025-03-26"
MAX_CANARY_PERCENTAGE = 25
GRADUAL_STABLE_STAGES = (10, 50, 100)
CANARY_SOAK_DAYS = 2
EXPANDED_SOAK_DAYS = 2
FULL_MONITOR_DAYS = 3


def _epoch_to_iso_date(epoch: int) -> str:
    return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).date().isoformat()


def _stage_target_count(cohort_count: int, percentage: int) -> int:
    """Match Fleet's exact ceil(percentage * frozen cohort / 100) formula."""
    if cohort_count <= 0 or percentage <= 0:
        return 0
    return math.ceil(cohort_count * percentage / 100)


def build_stage_summary(
    rollout: dict[str, Any],
    *,
    now_epoch: int | None = None,
    stage_started_at: int | None = None,
) -> dict[str, Any]:
    """Compute human-clear gradual rollout stage, device counts, soak schedule, health gate, and next action."""
    kind = rollout.get("kind")
    rollout_id = rollout.get("id")
    version = rollout.get("version") or rollout.get("release_version") or ""
    percentage = int(rollout.get("percentage") or 0)
    paused = bool(rollout.get("paused"))
    ended = rollout.get("ended_at") is not None
    target_count = int(rollout.get("target_count") or 0)
    cohort_count = int(rollout.get("cohort_count") or 0)
    outcomes = rollout.get("outcomes") or {}
    boot_validated = int(outcomes.get("boot_validated") or 0)
    pending = int(outcomes.get("targeted") or 0)
    installing = int(outcomes.get("installing") or 0)
    deferred = int(outcomes.get("deferred") or 0)
    failed = int(outcomes.get("failed") or 0)
    rolled_back = int(outcomes.get("rolled_back") or 0)
    auto_retried = int(outcomes.get("auto_retried") or 0)
    silent_after_start = int(outcomes.get("silent_after_start") or 0)
    pause_reason = rollout.get("pause_reason")
    auto_paused_at = rollout.get("auto_paused_at")
    auto_pause_alert = bool(rollout.get("auto_pause_alert") or (paused and auto_paused_at))
    in_progress = pending + installing
    current = (
        int(datetime.datetime.now(datetime.timezone.utc).timestamp())
        if now_epoch is None
        else int(now_epoch)
    )
    created_at = int(rollout.get("created_at") or current)
    persisted_stage_start = int(
        stage_started_at
        if stage_started_at is not None
        else (rollout.get("stage_changed_at") or created_at)
    )

    recommended_wait_days: int | None = None
    next_step_at: int | None = None
    next_step_date: str | None = None
    days_remaining: int | None = None
    soak_complete: bool | None = None
    stage_device_counts: dict[str, int] | None = None
    next_stage_target_count: int | None = None
    next_stage_additional_devices: int | None = None

    if kind == "candidate":
        stage = "candidate"
        stage_number = 1
        stage_label = f"Stage 1/4 · Candidate Test Clock ({target_count} clock{'s' if target_count != 1 else ''})"
        next_pct = None
        recommended_wait_days = 0
        if ended:
            gate = "finished"
            next_action = "Candidate assignment ended; test clock(s) returned to the stable track."
        elif paused:
            gate = "paused"
            next_action = "Candidate rollout is paused. Resume to continue testing or finish-candidate to return to stable."
        elif failed > 0 or rolled_back > 0:
            gate = "blocked_by_failure"
            next_action = (
                f"Do not promote v{version} — {failed} failed and {rolled_back} rolled back on test clock(s). "
                "Inspect per-clock errors via fleet_list_rollouts(include_targets=true)."
            )
        elif target_count > 0 and boot_validated >= target_count:
            gate = "ready_to_promote"
            next_action = (
                f"Test clock boot validation passed ({boot_validated}/{target_count}). "
                "No multi-day wait required: confirm on physical hardware, promote this exact candidate via release.yml, "
                "sync releases, then start Stage 2/4 (Stable Canary at 10%)."
            )
        else:
            gate = "waiting_for_validation"
            next_action = (
                f"Wait for test clock(s) to install v{version} and report boot_validated "
                f"({boot_validated}/{target_count} validated so far; typically 5–10 minutes on check-in or immediate manual install)."
            )
        ladder = [
            f"Candidate ({target_count} dev clock{'s' if target_count != 1 else ''})",
            f"10% Stable Canary ({CANARY_SOAK_DAYS}d soak)",
            f"50% Expanded Stable ({EXPANDED_SOAK_DAYS}d soak)",
            f"100% Full Stable ({FULL_MONITOR_DAYS}d monitor)",
        ]
    else:
        count_10 = _stage_target_count(cohort_count, 10)
        count_50 = _stage_target_count(cohort_count, 50)
        count_100 = _stage_target_count(cohort_count, 100)
        stage_device_counts = {"10%": count_10, "50%": count_50, "100%": count_100}
        ladder = [
            "Candidate (dev clock)",
            f"10% Stable Canary ({count_10} clocks, {CANARY_SOAK_DAYS}d soak)",
            f"50% Expanded Stable ({count_50} clocks, {EXPANDED_SOAK_DAYS}d soak)",
            f"100% Full Stable ({count_100} clocks, {FULL_MONITOR_DAYS}d monitor)",
        ]

        if percentage <= MAX_CANARY_PERCENTAGE:
            stage = "stable_canary"
            stage_number = 2
            stage_label = f"Stage 2/4 · Stable Canary ({percentage}% — {target_count} of {cohort_count} clocks)"
            next_pct = 50
            recommended_wait_days = CANARY_SOAK_DAYS
            next_step_at = persisted_stage_start + CANARY_SOAK_DAYS * 86400
        elif percentage < 100:
            stage = "stable_expanded"
            stage_number = 3
            stage_label = f"Stage 3/4 · Expanded Stable ({percentage}% — {target_count} of {cohort_count} clocks)"
            next_pct = 100
            recommended_wait_days = EXPANDED_SOAK_DAYS
            next_step_at = persisted_stage_start + EXPANDED_SOAK_DAYS * 86400
        else:
            stage = "stable_full"
            stage_number = 4
            stage_label = f"Stage 4/4 · Full Stable (100% — {target_count} clocks)"
            next_pct = None
            recommended_wait_days = FULL_MONITOR_DAYS
            next_step_at = persisted_stage_start + FULL_MONITOR_DAYS * 86400

        if next_pct is not None:
            next_stage_target_count = _stage_target_count(cohort_count, next_pct)
            next_stage_additional_devices = max(0, next_stage_target_count - target_count)
            next_target_desc = (
                f"{next_pct}% ({next_stage_target_count} clocks; +{next_stage_additional_devices} more)"
            )
        else:
            next_target_desc = ""

        next_step_date = _epoch_to_iso_date(next_step_at)
        remaining_seconds = next_step_at - current
        days_remaining = 0 if remaining_seconds <= 0 else (remaining_seconds + 86399) // 86400
        soak_complete = days_remaining == 0
        deferred_note = f", {deferred} deferred" if deferred > 0 else ""

        if paused:
            gate = "paused"
            if auto_pause_alert:
                reason_text = {
                    "boot_rollback_detected": "a clock crashed on startup and reverted to the previous version",
                    "install_failure_threshold_exceeded": "2+ clocks (or >5% of the wave) failed to install",
                    "silent_after_start_threshold_exceeded": "3+ clocks (or >10% of the wave) went silent after starting the update",
                }.get(pause_reason or "", pause_reason or "a safety threshold was reached")
                next_action = (
                    f"ALERT: Rollout #{rollout_id} (v{version}) was automatically paused at {percentage}% "
                    f"({target_count} clocks) because {reason_text}. "
                    "Inspect affected clocks via fleet_list_rollouts(include_targets=true) before taking action."
                )
            else:
                next_action = (
                    f"Rollout #{rollout_id} (v{version}) is paused at {percentage}% ({target_count} clocks). "
                    "Investigate any issues before resuming or expanding."
                )
        elif failed > 0 or rolled_back > 0 or silent_after_start >= 3 or (
            silent_after_start > 0 and target_count > 0 and (silent_after_start / target_count) > 0.10
        ):
            gate = "blocked_by_failure"
            silent_note = (
                f" and {silent_after_start} silent after install start"
                if silent_after_start > 0
                else ""
            )
            next_action = (
                f"Hold at {percentage}% ({target_count} clocks) — {failed} failed, {rolled_back} rolled back"
                f"{silent_note}. Inspect per-clock errors via fleet_list_rollouts(include_targets=true) "
                "before expanding or retrying."
            )
        elif percentage >= 100:
            if target_count > 0 and boot_validated == 0:
                gate = "waiting_for_validation"
                next_action = (
                    f"Full 100% rollout active for v{version}, but 0/{target_count} targeted clocks have reported "
                    f"boot_validated yet ({in_progress} pending/installing{deferred_note}). Wait for boot validations "
                    "or inspect deferrals/connectivity."
                )
            elif in_progress > 0 or not soak_complete:
                gate = "complete_at_100"
                if days_remaining > 0:
                    next_action = (
                        f"Full 100% rollout active for v{version} ({boot_validated}/{target_count} boot-validated, "
                        f"{in_progress} pending/installing{deferred_note}). Monitor for {days_remaining} more day(s) "
                        f"(check back on {next_step_date})."
                    )
                else:
                    next_action = (
                        f"Full 100% rollout active for v{version} ({boot_validated}/{target_count} boot-validated, "
                        f"{in_progress} still pending/installing{deferred_note}). Continue monitoring until remaining "
                        "clocks validate or inspect offline/deferred targets."
                    )
            elif deferred > 0:
                gate = "review_deferrals"
                next_action = (
                    f"Full 100% rollout monitoring window reached ({next_step_date}): {boot_validated}/{target_count} "
                    f"boot-validated, {deferred} deferred, 0 failures/rollbacks. Inspect deferral reasons via "
                    "fleet_list_rollouts(include_targets=true, target_status='deferred') to confirm deferrals are expected "
                    "(e.g. automatic updates disabled)."
                )
            else:
                gate = "complete_at_100"
                next_action = (
                    f"Full 100% rollout healthy for v{version} ({boot_validated}/{target_count} boot-validated, "
                    f"0 deferred, 0 failures/rollbacks; {FULL_MONITOR_DAYS}-day monitoring window complete as of {next_step_date})."
                )
        elif target_count == 0 or boot_validated == 0 or in_progress > 0:
            gate = "waiting_for_validation"
            if days_remaining > 0:
                next_action = (
                    f"Hold at {percentage}% ({target_count} clocks) — {boot_validated}/{target_count} boot-validated, "
                    f"{in_progress} still pending/installing{deferred_note}. Wait {days_remaining} day(s) (until {next_step_date}) "
                    f"for targeted clocks to finish validating before expanding rollout #{rollout_id} to {next_target_desc}."
                )
            else:
                next_action = (
                    f"Hold at {percentage}% ({target_count} clocks) — target date ({next_step_date}) passed, with "
                    f"{boot_validated}/{target_count} boot-validated and {in_progress} still pending/installing{deferred_note}. "
                    f"Wait for remaining targets or inspect offline/pending clocks via fleet_list_rollouts(include_targets=true) "
                    f"before expanding rollout #{rollout_id} to {next_target_desc}."
                )
        elif not soak_complete:
            gate = "soaking"
            next_action = (
                f"{boot_validated}/{target_count} targeted clocks boot-validated{deferred_note} with 0 failures/rollbacks. "
                f"Wait {days_remaining} more day(s) (until {next_step_date}) to finish the {recommended_wait_days}-day soak window, "
                f"then expand rollout #{rollout_id} from {percentage}% ({target_count} clocks) to {next_target_desc}."
            )
        elif deferred > 0:
            gate = "review_deferrals"
            next_action = (
                f"Soak window complete (target date {next_step_date}): {boot_validated}/{target_count} targeted clocks "
                f"boot-validated, {deferred} deferred, 0 failures/rollbacks. Inspect deferral reasons via "
                f"fleet_list_rollouts(include_targets=true, target_status='deferred') before expanding rollout #{rollout_id} "
                f"from {percentage}% ({target_count} clocks) to {next_target_desc}."
            )
        else:
            gate = "ready_to_expand"
            next_action = (
                f"Soak window complete (target date {next_step_date}) with all {boot_validated}/{target_count} targeted clocks "
                f"boot-validated and 0 failures/rollbacks. Ready to expand rollout #{rollout_id} "
                f"from {percentage}% ({target_count} clocks) to {next_target_desc}."
            )

    gate_stage_name = {
        "candidate": "Dev Candidate",
        "stable_canary": "Canary",
        "stable_expanded": f"Expanded ({percentage}%)",
        "stable_full": "Full Rollout (100%)",
    }[stage]
    full_healthy = (
        stage == "stable_full"
        and (days_remaining or 0) == 0
        and in_progress == 0
        and deferred == 0
        and (target_count == 0 or boot_validated == target_count)
    )
    gate_label_map = {
        "finished": "✅ Finished Dev Candidate",
        "paused": f"⏸️ Paused on {gate_stage_name}",
        "blocked_by_failure": f"🔴 Blocked on {gate_stage_name}",
        "ready_to_promote": "🟢 Ready to promote Dev Candidate",
        "ready_to_expand": f"🟢 Ready to expand {gate_stage_name}",
        "review_deferrals": f"⚠️ Review Deferrals on {gate_stage_name}",
        "soaking": f"⏳ Soaking {gate_stage_name}",
        "waiting_for_validation": f"⏳ Waiting on {gate_stage_name}",
        "complete_at_100": (
            "✅ Full Rollout (100%) Healthy"
            if full_healthy
            else "⏳ Monitoring Full Rollout (100%)"
        ),
    }

    return {
        "stage": stage,
        "stage_number": stage_number,
        "total_stages": 4,
        "stage_label": stage_label,
        "recommended_ladder": ladder,
        "stage_device_counts": stage_device_counts,
        "percentage": percentage,
        "targeted": target_count,
        "cohort_count": cohort_count,
        "boot_validated": boot_validated,
        "failed": failed,
        "rolled_back": rolled_back,
        "auto_retried": auto_retried,
        "silent_after_start": silent_after_start,
        "pause_reason": pause_reason,
        "auto_paused_at": auto_paused_at,
        "alert_required": auto_pause_alert or gate == "blocked_by_failure",
        "gate": gate,
        "gate_label": (
            f"🚨 Auto-Paused on {gate_stage_name}"
            if auto_pause_alert
            else gate_label_map[gate]
        ),
        "recommended_wait_days": recommended_wait_days,
        "days_remaining": days_remaining,
        "soak_complete": soak_complete,
        "recommended_next_step_date": next_step_date,
        "next_stage_percentage": next_pct,
        "next_stage_target_count": next_stage_target_count,
        "next_stage_additional_devices": next_stage_additional_devices,
        "next_action": next_action,
    }


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _require_int(args: dict[str, Any], key: str, *, minimum: int | None = None, maximum: int | None = None) -> int:
    value = args.get(key)
    if type(value) is not int:
        raise FleetClientError(f"'{key}' must be an integer")
    if minimum is not None and value < minimum:
        raise FleetClientError(f"'{key}' must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise FleetClientError(f"'{key}' must be <= {maximum}")
    return value


def _optional_int(args: dict[str, Any], key: str, *, default: int | None = None, minimum: int | None = None, maximum: int | None = None) -> int | None:
    if key not in args or args[key] is None:
        return default
    return _require_int(args, key, minimum=minimum, maximum=maximum)


def _optional_str(args: dict[str, Any], key: str) -> str | None:
    value = args.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise FleetClientError(f"'{key}' must be a string")
    cleaned = value.strip()
    return cleaned or None


def _optional_bool(args: dict[str, Any], key: str, *, default: bool | None = None) -> bool | None:
    if key not in args or args[key] is None:
        return default
    value = args[key]
    if type(value) is not bool:
        raise FleetClientError(f"'{key}' must be a boolean")
    return value


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    input_schema: dict[str, Any]
    annotations: dict[str, Any]
    handler: Callable[[FleetClient, dict[str, Any]], dict[str, Any]]

    def to_mcp_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
            "annotations": self.annotations,
        }


def _summarize_device(device: dict[str, Any]) -> dict[str, Any]:
    detected = device.get("detected_location")
    return {
        "id": device.get("id"),
        "installation_id": device.get("installation_id"),
        "friendly_name": device.get("friendly_name"),
        "connectivity": device.get("connectivity"),
        "firmware_version": device.get("firmware_version"),
        "channel": device.get("channel"),
        "hardware": device.get("hardware"),
        "rollout_capable": device.get("rollout_capable"),
        "last_checkin_at": device.get("last_checkin_at"),
        "last_seen": device.get("last_seen"),
        "last_ota_result": device.get("last_ota_result"),
        "last_rollback_result": device.get("last_rollback_result"),
        "detected_location": detected.get("summary") if isinstance(detected, dict) else None,
    }


def _handle_overview(client: FleetClient, _args: dict[str, Any]) -> dict[str, Any]:
    data = client.overview()
    return {"observed_at": _utc_now_iso(), "overview": data}


def _handle_list_devices(client: FleetClient, args: dict[str, Any]) -> dict[str, Any]:
    state = _optional_str(args, "state")
    channel = _optional_str(args, "channel")
    query = _optional_str(args, "query")
    limit = _optional_int(args, "limit", default=50, minimum=1, maximum=200)
    data = client.list_devices(state=state, channel=channel)
    devices = data.get("devices", [])
    if query:
        needle = query.lower()
        devices = [
            item
            for item in devices
            if needle in (item.get("friendly_name") or "").lower()
            or needle in (item.get("installation_id") or "").lower()
            or needle in (item.get("firmware_version") or "").lower()
        ]
    return {
        "observed_at": _utc_now_iso(),
        "total_matching": len(devices),
        "returned": min(len(devices), limit),
        "devices": [_summarize_device(item) for item in devices[:limit]],
    }


def _handle_get_device(client: FleetClient, args: dict[str, Any]) -> dict[str, Any]:
    device_id = _optional_int(args, "device_id", minimum=1)
    installation_id = _optional_str(args, "installation_id")
    if device_id is None and installation_id is None:
        raise FleetClientError("Provide either 'device_id' or 'installation_id'")
    if device_id is None and installation_id is not None:
        needle = installation_id.lower()
        matches = [
            item
            for item in client.list_devices().get("devices", [])
            if (item.get("installation_id") or "").lower() == needle
        ]
        if not matches:
            raise FleetClientError(f"No device found with installation_id '{installation_id}'", status_code=404)
        device_id = matches[0]["id"]
    detail = client.get_device(device_id)
    return {"observed_at": _utc_now_iso(), **detail}


def _handle_list_releases(client: FleetClient, args: dict[str, Any]) -> dict[str, Any]:
    channel = _optional_str(args, "channel")
    if channel is not None and channel not in {"preview", "stable"}:
        raise FleetClientError("'channel' must be 'preview' or 'stable'")
    limit = _optional_int(args, "limit", default=30, minimum=1, maximum=100)
    releases = client.list_releases().get("releases", [])
    if channel:
        releases = [item for item in releases if item.get("channel") == channel]
    return {
        "observed_at": _utc_now_iso(),
        "total_matching": len(releases),
        "releases": releases[:limit],
    }


def _handle_list_rollouts(client: FleetClient, args: dict[str, Any]) -> dict[str, Any]:
    kind = _optional_str(args, "kind")
    if kind is not None and kind not in {"candidate", "stable"}:
        raise FleetClientError("'kind' must be 'candidate' or 'stable'")
    limit = _optional_int(args, "limit", default=10, minimum=1, maximum=100)
    include_targets = bool(_optional_bool(args, "include_targets", default=False))
    target_status = _optional_str(args, "target_status")
    rollouts = client.list_rollouts().get("rollouts", [])
    if kind:
        rollouts = [item for item in rollouts if item.get("kind") == kind]
    result = []
    for item in rollouts[:limit]:
        entry = {k: v for k, v in item.items() if k != "targets"}
        entry["stage_summary"] = build_stage_summary(item)
        if include_targets:
            targets = item.get("targets", [])
            if target_status:
                targets = [t for t in targets if t.get("status") == target_status]
            entry["targets"] = targets
        result.append(entry)
    return {
        "observed_at": _utc_now_iso(),
        "total_matching": len(rollouts),
        "rollouts": result,
    }


def _handle_sync_releases(client: FleetClient, _args: dict[str, Any]) -> dict[str, Any]:
    data = client.sync_releases()
    return {"observed_at": _utc_now_iso(), **data}


def _handle_deploy_candidate(client: FleetClient, args: dict[str, Any]) -> dict[str, Any]:
    release_id = _require_int(args, "release_id", minimum=1)
    installation_ids = args.get("installation_ids")
    if (
        not isinstance(installation_ids, list)
        or not installation_ids
        or any(not isinstance(item, str) or not item.strip() for item in installation_ids)
    ):
        raise FleetClientError("'installation_ids' must be a non-empty list of installation UUID strings")
    cleaned = [item.strip() for item in installation_ids]
    data = client.create_rollout(
        release_id=release_id,
        kind="candidate",
        installation_ids=cleaned,
    )
    summary = build_stage_summary(data["rollout"]) if isinstance(data.get("rollout"), dict) else None
    return {"observed_at": _utc_now_iso(), **data, **({"stage_summary": summary} if summary else {})}


def _handle_finish_candidate(client: FleetClient, args: dict[str, Any]) -> dict[str, Any]:
    rollout_id = _require_int(args, "rollout_id", minimum=1)
    data = client.finish_candidate(rollout_id)
    summary = build_stage_summary(data["rollout"]) if isinstance(data.get("rollout"), dict) else None
    return {"observed_at": _utc_now_iso(), **data, **({"stage_summary": summary} if summary else {})}


def _handle_retry_rollout(
    client: FleetClient, args: dict[str, Any], *, enable_stable: bool = False
) -> dict[str, Any]:
    rollout_id = _require_int(args, "rollout_id", minimum=1)
    data = client.retry_rollout(rollout_id, candidate_only=not enable_stable)
    return {"observed_at": _utc_now_iso(), **data}


def _handle_create_stable_rollout(client: FleetClient, args: dict[str, Any]) -> dict[str, Any]:
    release_id = _require_int(args, "release_id", minimum=1)
    percentage = _require_int(args, "percentage", minimum=1, maximum=100)
    allow_skip_canary = bool(_optional_bool(args, "allow_skip_canary", default=False))
    if percentage > MAX_CANARY_PERCENTAGE and not allow_skip_canary:
        raise FleetClientError(
            f"Gradual rollout guardrail: new stable rollouts must start at <= {MAX_CANARY_PERCENTAGE}% "
            "(recommended: 10%). Pass allow_skip_canary=true only if the user explicitly authorized skipping the canary stage.",
            code="canary_required",
        )
    data = client.create_rollout(
        release_id=release_id,
        kind="stable",
        percentage=percentage,
    )
    summary = build_stage_summary(data["rollout"]) if isinstance(data.get("rollout"), dict) else None
    return {"observed_at": _utc_now_iso(), **data, **({"stage_summary": summary} if summary else {})}


def _handle_update_rollout(client: FleetClient, args: dict[str, Any]) -> dict[str, Any]:
    rollout_id = _require_int(args, "rollout_id", minimum=1)
    percentage = _optional_int(args, "percentage", minimum=1, maximum=100)
    paused = _optional_bool(args, "paused")
    allow_expand_with_failures = bool(_optional_bool(args, "allow_expand_with_failures", default=False))
    if percentage is None and paused is None:
        raise FleetClientError("Provide 'percentage' and/or 'paused'")
    if percentage is not None and not allow_expand_with_failures:
        existing = client.get_rollout(rollout_id).get("rollout")
        if not isinstance(existing, dict):
            raise FleetClientError(
                f"Cannot expand rollout #{rollout_id}: unable to read current rollout health.",
                code="rollout_health_unavailable",
            )
        if percentage > int(existing.get("percentage") or 0):
            outcomes = existing.get("outcomes") or {}
            failed = int(outcomes.get("failed") or 0)
            rolled_back = int(outcomes.get("rolled_back") or 0)
            silent_after_start = int(outcomes.get("silent_after_start") or 0)
            target_count = int(existing.get("target_count") or 0)
            silent_tripped = silent_after_start >= 3 or (
                silent_after_start > 0
                and target_count > 0
                and (silent_after_start / target_count) > 0.10
            )
            if failed > 0 or rolled_back > 0 or silent_tripped or (
                existing.get("auto_pause_alert") and paused is not False
            ):
                raise FleetClientError(
                    f"Gradual rollout guardrail: rollout #{rollout_id} currently has {failed} failed, "
                    f"{rolled_back} rolled-back, and {silent_after_start} silent-after-start clock(s). "
                    "Inspect targets via fleet_list_rollouts(include_targets=true) "
                    "first, or pass allow_expand_with_failures=true only with explicit user approval.",
                    code="expansion_blocked_by_failures",
                )
    data = client.update_rollout(rollout_id, percentage=percentage, paused=paused)
    summary = build_stage_summary(data["rollout"]) if isinstance(data.get("rollout"), dict) else None
    return {"observed_at": _utc_now_iso(), **data, **({"stage_summary": summary} if summary else {})}


READ_TOOLS: tuple[ToolDefinition, ...] = (
    ToolDefinition(
        name="fleet_overview",
        description="Read live SugarClock Fleet overview metrics: registered/online/7d/30d clock counts, firmware version breakdown, enabled features, and approximate locations.",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        handler=_handle_overview,
    ),
    ToolDefinition(
        name="fleet_list_devices",
        description="List SugarClock devices with optional filters by connectivity state, channel, or search query (nickname, installation UUID, or firmware version).",
        input_schema={
            "type": "object",
            "properties": {
                "state": {"type": "string", "description": "Filter by connectivity state (e.g. online, delayed, offline, dormant, retired, blocked)."},
                "channel": {"type": "string", "description": "Filter by update channel (stable or preview)."},
                "query": {"type": "string", "description": "Case-insensitive substring filter across nickname, installation_id, and firmware_version."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "description": "Maximum number of devices to return (default 50)."},
            },
            "additionalProperties": False,
        },
        annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        handler=_handle_list_devices,
    ),
    ToolDefinition(
        name="fleet_get_device",
        description="Get full telemetry and release history for one SugarClock by numeric device_id or installation_id UUID (includes maintenance_window.automatic_install, partitions, health_codes, last_ota_result, and rollout history).",
        input_schema={
            "type": "object",
            "properties": {
                "device_id": {"type": "integer", "minimum": 1, "description": "Numeric Fleet device ID."},
                "installation_id": {"type": "string", "description": "Permanent installation UUID."},
            },
            "additionalProperties": False,
        },
        annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        handler=_handle_get_device,
    ),
    ToolDefinition(
        name="fleet_list_releases",
        description="List signed SugarClock firmware releases imported into Fleet Manager (version, channel, SHA-256, size, minimum_ota_version, metadata_complete).",
        input_schema={
            "type": "object",
            "properties": {
                "channel": {"type": "string", "enum": ["preview", "stable"], "description": "Optional release channel filter."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Maximum number of releases to return (default 30)."},
            },
            "additionalProperties": False,
        },
        annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        handler=_handle_list_releases,
    ),
    ToolDefinition(
        name="fleet_list_rollouts",
        description="List active and historical Fleet rollouts with live outcome counts (targeted, waiting_for_contact, deferred, installing, boot_validated, failed, rolled_back). Set include_targets=true to inspect per-clock deferral/failure reasons.",
        input_schema={
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["candidate", "stable"], "description": "Filter by rollout kind."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Maximum number of rollouts to return (default 10)."},
                "include_targets": {"type": "boolean", "description": "Include per-clock target rows (default false)."},
                "target_status": {"type": "string", "description": "When include_targets=true, filter targets to one status (e.g. deferred, failed, rolled_back, targeted, boot_validated)."},
            },
            "additionalProperties": False,
        },
        annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        handler=_handle_list_rollouts,
    ),
)

CANDIDATE_TOOLS: tuple[ToolDefinition, ...] = (
    ToolDefinition(
        name="fleet_sync_releases",
        description="Synchronize signed OTA manifests from GitHub Releases into Fleet Manager. Requires releases:sync token scope. Publishing/syncing never starts a rollout.",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
        handler=_handle_sync_releases,
    ),
    ToolDefinition(
        name="fleet_deploy_candidate",
        description="Create a candidate deployment targeting specific allowlisted test clock installation UUIDs. Requires rollouts:candidate scope and server-side allowlist membership for every target clock.",
        input_schema={
            "type": "object",
            "properties": {
                "release_id": {"type": "integer", "minimum": 1, "description": "Signed imported release ID from fleet_list_releases."},
                "installation_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "description": "Permanent installation UUIDs of allowlisted test clocks.",
                },
            },
            "required": ["release_id", "installation_ids"],
            "additionalProperties": False,
        },
        annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
        handler=_handle_deploy_candidate,
    ),
    ToolDefinition(
        name="fleet_finish_candidate",
        description="End a candidate deployment and return its test clock(s) to the stable track without downgrading installed firmware. Requires rollouts:candidate scope.",
        input_schema={
            "type": "object",
            "properties": {
                "rollout_id": {"type": "integer", "minimum": 1, "description": "Candidate rollout ID to finish."},
            },
            "required": ["rollout_id"],
            "additionalProperties": False,
        },
        annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        handler=_handle_finish_candidate,
    ),
    ToolDefinition(
        name="fleet_retry_rollout",
        description="Explicitly retry failed targets on an existing rollout. Boot rollbacks and succeeded installs are never reset.",
        input_schema={
            "type": "object",
            "properties": {
                "rollout_id": {"type": "integer", "minimum": 1, "description": "Rollout ID whose failed targets should be retried."},
            },
            "required": ["rollout_id"],
            "additionalProperties": False,
        },
        annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
        handler=_handle_retry_rollout,
    ),
)

STABLE_TOOLS: tuple[ToolDefinition, ...] = (
    ToolDefinition(
        name="fleet_create_stable_rollout",
        description="Start a gradual fleet-wide stable rollout for a signed stable-channel release (defaults to canary <=25%, recommended 10%, then expand 10% -> 50% -> 100%). High impact; requires --enable-stable and rollouts:stable token scope.",
        input_schema={
            "type": "object",
            "properties": {
                "release_id": {"type": "integer", "minimum": 1, "description": "Signed stable-channel release ID from fleet_list_releases."},
                "percentage": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Initial rollout percentage (must be 1-25 for canary unless allow_skip_canary=true; recommended: 10)."},
                "allow_skip_canary": {"type": "boolean", "description": "Set true only if the user explicitly authorized starting above 25%."},
            },
            "required": ["release_id", "percentage"],
            "additionalProperties": False,
        },
        annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
        handler=_handle_create_stable_rollout,
    ),
    ToolDefinition(
        name="fleet_update_rollout",
        description="Expand an existing rollout's percentage along the gradual ladder (e.g. 10% -> 50% -> 100%) or pause/resume delivery. Blocks expansion if failed or rolled-back clocks exist unless explicitly overridden. Requires --enable-stable and matching rollout write token scope.",
        input_schema={
            "type": "object",
            "properties": {
                "rollout_id": {"type": "integer", "minimum": 1, "description": "Rollout ID to modify."},
                "percentage": {"type": "integer", "minimum": 1, "maximum": 100, "description": "New higher rollout percentage (stable rollouts only)."},
                "paused": {"type": "boolean", "description": "Set true to pause new authorizations or false to resume."},
                "allow_expand_with_failures": {"type": "boolean", "description": "Set true only if the user explicitly authorized expanding despite failed/rolled-back clocks."},
            },
            "required": ["rollout_id"],
            "additionalProperties": False,
        },
        annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
        handler=_handle_update_rollout,
    ),
)


class FleetMCPServer:
    """Minimal, zero-dependency JSON-RPC 2.0 MCP server over stdio."""

    def __init__(
        self,
        client_factory: Callable[[], FleetClient],
        *,
        read_only: bool = False,
        enable_stable: bool = False,
    ):
        self._client_factory = client_factory
        self._client: FleetClient | None = None
        tools: list[ToolDefinition] = list(READ_TOOLS)
        if not read_only:
            for tool in CANDIDATE_TOOLS:
                if tool.name == "fleet_retry_rollout":
                    tools.append(
                        ToolDefinition(
                            name=tool.name,
                            description=tool.description,
                            input_schema=tool.input_schema,
                            annotations=tool.annotations,
                            handler=lambda client, args, _allow=enable_stable: _handle_retry_rollout(
                                client, args, enable_stable=_allow
                            ),
                        )
                    )
                else:
                    tools.append(tool)
            if enable_stable:
                tools.extend(STABLE_TOOLS)
        self._tools: dict[str, ToolDefinition] = {tool.name: tool for tool in tools}

    @property
    def tool_names(self) -> list[str]:
        return list(self._tools)

    def _get_client(self) -> FleetClient:
        if self._client is None:
            self._client = self._client_factory()
        return self._client

    def handle_message(self, message: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(message, dict):
            return self._error(None, -32600, "Invalid JSON-RPC request")
        method = message.get("method")
        msg_id = message.get("id")
        params = message.get("params") or {}
        if not isinstance(method, str):
            return self._error(msg_id, -32600, "Request missing method")

        # Notifications have no id and expect no reply.
        if msg_id is None:
            return None

        if method == "initialize":
            requested = params.get("protocolVersion") if isinstance(params, dict) else None
            version = (
                requested
                if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS
                else DEFAULT_PROTOCOL_VERSION
            )
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "protocolVersion": version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"tools": [tool.to_mcp_dict() for tool in self._tools.values()]},
            }

        if method == "tools/call":
            if not isinstance(params, dict):
                return self._error(msg_id, -32602, "Invalid params")
            name = params.get("name")
            arguments = params.get("arguments")
            if arguments is None:
                arguments = {}
            if not isinstance(name, str) or not isinstance(arguments, dict):
                return self._error(msg_id, -32602, "Tool name and object arguments are required")
            tool = self._tools.get(name)
            if tool is None:
                return self._error(msg_id, -32602, f"Unknown tool: {name}")
            try:
                client = self._get_client()
                result = tool.handler(client, arguments)
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(result, indent=2)}],
                        "isError": False,
                    },
                }
            except FleetClientError as error:
                payload: dict[str, Any] = {"error": str(error)}
                if error.status_code is not None:
                    payload["status_code"] = error.status_code
                if error.code is not None:
                    payload["code"] = error.code
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                        "isError": True,
                    },
                }

        return self._error(msg_id, -32601, f"Method not found: {method}")

    @staticmethod
    def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}

    def serve(self, stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
        reader = stdin or sys.stdin
        writer = stdout or sys.stdout
        for raw_line in reader:
            line = raw_line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                response = self._error(None, -32700, "Parse error")
            else:
                response = self.handle_message(message)
            if response is not None:
                writer.write(json.dumps(response, separators=(",", ":")) + "\n")
                writer.flush()


def _cmd_login(args: argparse.Namespace) -> int:
    profile = validate_profile(args.profile)
    base_url = validate_base_url(args.url)
    token = getpass.getpass(f"Paste SugarClock Fleet API token for profile '{profile}': ").strip()
    if not token:
        print("Aborted: no token entered.", file=sys.stderr)
        return 1
    location = save_token(token, profile=profile, token_file=args.token_file)
    print(f"Saved token for profile '{profile}' to {location}.")
    if not args.no_verify:
        client = FleetClient(base_url, token)
        overview = client.overview()
        counts = overview.get("counts", {})
        print(
            f"Verified connection to {base_url} "
            f"(total={counts.get('total')}, online={counts.get('online')})."
        )
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    profile = validate_profile(args.profile)
    base_url = validate_base_url(args.url)
    token = load_token(profile=profile, token_file=args.token_file)
    client = FleetClient(base_url, token)
    overview = client.overview()
    counts = overview.get("counts", {})
    print(
        f"OK: connected to {base_url} using profile '{profile}' "
        f"(total={counts.get('total')}, online={counts.get('online')})."
    )
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m fleet.mcp_server",
        description="Local stdio MCP server and credential helper for SugarClock Fleet.",
    )
    parser.add_argument(
        "--url",
        default=os.environ.get("FLEET_BASE_URL", DEFAULT_BASE_URL),
        help=f"Fleet Manager base URL (default: {DEFAULT_BASE_URL})",
    )
    parser.add_argument(
        "--profile",
        default=os.environ.get("FLEET_MCP_PROFILE", DEFAULT_PROFILE),
        help=f"Local credential profile name (default: {DEFAULT_PROFILE})",
    )
    parser.add_argument(
        "--token-file",
        default=os.environ.get("FLEET_API_TOKEN_FILE"),
        help="Optional mode-0600 file containing the bearer token (overrides Keychain)",
    )
    parser.add_argument(
        "--read-only",
        action="store_true",
        default=os.environ.get("FLEET_MCP_READ_ONLY", "") == "1",
        help="Expose only read-only Fleet inspection tools",
    )
    parser.add_argument(
        "--enable-stable",
        action="store_true",
        default=os.environ.get("FLEET_MCP_ENABLE_STABLE", "") == "1",
        help="Also expose fleet-wide stable rollout tools (still requires rollouts:stable token scope)",
    )

    sub = parser.add_subparsers(dest="command")
    login_p = sub.add_parser("login", help="Save a Fleet API token into macOS Keychain (or 0600 file)")
    login_p.add_argument("--url", default=os.environ.get("FLEET_BASE_URL", DEFAULT_BASE_URL))
    login_p.add_argument("--profile", default=os.environ.get("FLEET_MCP_PROFILE", DEFAULT_PROFILE))
    login_p.add_argument("--token-file", default=os.environ.get("FLEET_API_TOKEN_FILE"))
    login_p.add_argument("--no-verify", action="store_true", help="Skip live connectivity check after saving")

    check_p = sub.add_parser("check", help="Verify stored credentials against Fleet Manager")
    check_p.add_argument("--url", default=os.environ.get("FLEET_BASE_URL", DEFAULT_BASE_URL))
    check_p.add_argument("--profile", default=os.environ.get("FLEET_MCP_PROFILE", DEFAULT_PROFILE))
    check_p.add_argument("--token-file", default=os.environ.get("FLEET_API_TOKEN_FILE"))
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "login":
            return _cmd_login(args)
        if args.command == "check":
            return _cmd_check(args)
        base_url = validate_base_url(args.url)
        profile = validate_profile(args.profile)
        token_file = args.token_file

        def factory() -> FleetClient:
            token = load_token(profile=profile, token_file=token_file)
            return FleetClient(base_url, token)

        server = FleetMCPServer(
            factory,
            read_only=bool(args.read_only),
            enable_stable=bool(args.enable_stable),
        )
        server.serve()
        return 0
    except FleetClientError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
