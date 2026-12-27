"""Automated handoff to AI Stable (12-24h real-life check) and single pass/fail scorecard."""

from __future__ import annotations

import html
import json
import re
import time
from datetime import UTC, datetime
from types import SimpleNamespace

from . import LOCAL, BenchError, flash
from .clock import locate
from .evidence import atomic, directory, load, report, samples, stamp
from .monitor import control, preflight
from .registry import Device, verify_fleet
from .supervise import launch

RELEASES = LOCAL / "releases"
MIN_SOAK_SECONDS = 12 * 3600
MAX_SOAK_SECONDS = 24 * 3600
MIN_HEAP_FLOOR_BYTES = 20000
MIN_VERIFIED_SAMPLE_RATIO = 0.95
# Live real-world CGM providers only (1 = Dexcom Share, 3 = LibreLinkUp).
# Rejects 0 (custom/synthetic URL) and 2 (demo mode).
LIVE_DATA_SOURCES = frozenset({1, 3})

DEV_REQUIRED_ASSERTIONS = (
    ("updates_health", "Updates & Fleet health"),
    ("display_checks", "Display & screen checks"),
    ("blood_sugar_outage_recovery", "Blood sugar, outages & recovery"),
    ("weather_check", "Weather display"),
    ("alarm_check", "Alarms & buzzer"),
    ("bluetooth_check", "Bluetooth check"),
    ("configuration_restored", "Settings cleanly restored"),
    ("no_observed_reset", "No unexpected restarts"),
)


def release_path(release_id: str):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", release_id):
        raise BenchError("Invalid release ID")
    return RELEASES / f"{release_id}.json"


def ensure_ai_stable(device: Device) -> None:
    if device.role == "ai-dev":
        raise BenchError(
            "Refusing to run the overnight real-life test on AI Dev. Use AI Stable (clock-b)."
        )
    if device.role not in ("ai-stable", None) or (
        device.role is None and device.name != "clock-b"
    ):
        raise BenchError("Overnight soak requires the enrolled AI Stable clock.")
    if not device.dev_test_confirmed:
        raise BenchError("AI Stable clock must be confirmed before overnight testing.")


def _load_report(run_id: str) -> dict:
    folder = directory(run_id)
    if not folder.is_dir():
        raise BenchError(f"Unknown run ID: {run_id}")
    report_file = folder / "report.json"
    if not report_file.exists():
        report(folder)
    return load(report_file)


def _valid_identity(identity) -> bool:
    return (
        isinstance(identity, dict)
        and bool(identity.get("mac"))
        and bool(identity.get("installation_id"))
        and isinstance(identity.get("fleet_id"), int)
    )


def _valid_sha256(value) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-fA-F]{64}", value))


def _expected_ble_name_from_identity(identity: dict | None) -> str | None:
    if not _valid_identity(identity):
        return None
    mac = identity["mac"]
    try:
        efuse_id = bytes.fromhex(mac.replace(":", ""))[::-1].hex().upper()
    except ValueError:
        return None
    return f"SugarClock-{efuse_id[:6]}"


def evaluate_dev_run(
    run_id: str,
    *,
    expected_firmware: str | None = None,
    expected_sha256: str | None = None,
) -> dict:
    data = _load_report(run_id)
    scenario_name = data.get("scenario")
    if scenario_name != "ai-dev-stress":
        raise BenchError(
            f"Run {run_id} is '{scenario_name}', not a release AI Dev stress run ('ai-dev-stress')"
        )
    assertions = data.get("assertions") or {}
    details = data.get("details") or {}
    checks = []
    failed_reasons = []

    if data.get("role") != "ai-dev":
        failed_reasons.append(
            f"Run was recorded for role '{data.get('role')}', expected 'ai-dev'"
        )
    if not _valid_identity(data.get("identity")):
        failed_reasons.append("AI Dev run is missing verified clock identity metadata")

    if expected_firmware and data.get("firmware") != expected_firmware:
        failed_reasons.append(
            f"AI Dev tested v{data.get('firmware')}, expected v{expected_firmware}"
        )
    run_sha = data.get("candidate_sha256")
    if not _valid_sha256(run_sha):
        failed_reasons.append("AI Dev run is missing a verified candidate binary SHA-256")
    elif expected_sha256 and run_sha.lower() != expected_sha256.lower():
        failed_reasons.append(
            "AI Dev tested a different build hash than the candidate under release"
        )

    ble_detail = details.get("bluetooth_check") or {}
    expected_ble = _expected_ble_name_from_identity(data.get("identity"))
    if (
        ble_detail.get("advertising_observed") is not True
        or not expected_ble
        or ble_detail.get("advertised_name") != expected_ble
    ):
        failed_reasons.append(
            f"Over-the-air Bluetooth advertising was not verified for {expected_ble or 'AI Dev'}"
        )

    for key, label in DEV_REQUIRED_ASSERTIONS:
        ok = assertions.get(key) is True
        checks.append({"key": key, "label": label, "passed": ok})
        if not ok:
            failed_reasons.append(f"{label} did not pass")

    if data.get("state") != "passed":
        failed_reasons.append(f"AI Dev run finished in state '{data.get('state')}'")
    if (data.get("resets") or 0) > 0:
        failed_reasons.append(f"Observed {data['resets']} unexpected restart(s)")

    passed = len(failed_reasons) == 0
    return {
        "run": run_id,
        "firmware": data.get("firmware"),
        "candidate_sha256": run_sha,
        "identity": data.get("identity"),
        "role": data.get("role"),
        "state": data.get("state"),
        "status": "pass" if passed else "fail",
        "passed": passed,
        "resets": data.get("resets", 0),
        "fresh_recovery_s": data.get("fresh_recovery_s"),
        "display_recovery_s": data.get("display_recovery_s"),
        "auto_restore": data.get("auto_restore"),
        "checks": checks,
        "reasons": failed_reasons,
    }


def evaluate_stable_soak(
    run_id: str,
    *,
    expected_firmware: str | None = None,
    expected_sha256: str | None = None,
    min_duration_s: int = MIN_SOAK_SECONDS,
    min_heap_floor: int = MIN_HEAP_FLOOR_BYTES,
) -> dict:
    if min_duration_s < MIN_SOAK_SECONDS:
        raise BenchError("Release approval requires at least a 12-hour AI Stable soak")
    folder = directory(run_id)
    if not folder.is_dir():
        raise BenchError(f"Unknown run ID: {run_id}")
    report(folder)
    data = load(folder / "report.json")
    rows = list(samples(folder))
    scenario_name = data.get("scenario")
    if scenario_name != "ai-stable-soak":
        raise BenchError(
            f"Run {run_id} is '{scenario_name}', not an AI Stable overnight run ('ai-stable-soak')"
        )

    state = data.get("state")
    interval_s = data.get("interval_s") or 30
    start_ts = (
        datetime.fromisoformat(data["start"]).timestamp()
        if data.get("start")
        else 0
    )
    deadline_ts = data.get("deadline") or 0
    planned_s = max(0, int(deadline_ts - start_ts))

    # Positive evidence required: LAN ok, uptime advancing, Wi-Fi connected, and live reading valid.
    verified_samples = sum(
        row.get("lan") == "ok"
        and row.get("uptime_s") is not None
        and row.get("wifi") is True
        and row.get("valid") is True
        for row in rows
    )
    total_samples = len(rows)
    verified_ratio = (verified_samples / total_samples) if total_samples else 0.0
    observed_s = verified_samples * interval_s

    mem = data.get("memory_bytes") or {}
    min_heap = (mem.get("min_heap") or {}).get("minimum")
    if min_heap is None:
        min_heap = (mem.get("free_heap") or {}).get("minimum")
    resets = data.get("resets", 0)
    assertions = data.get("assertions") or {}
    params = data.get("parameters") or {}
    source = params.get("source")
    enabled = params.get("enabled")
    run_sha = data.get("candidate_sha256")
    failed_config_probes = [
        row for row in rows if row.get("config_probe") == "failed"
    ]
    valid_config_rows = [
        row
        for row in rows
        if row.get("config_probe") == "ok"
        and row.get("source") in LIVE_DATA_SOURCES
        and row.get("glucose_enabled") is True
    ]
    bad_config_rows = [
        row
        for row in rows
        if (
            "source" in row
            or "glucose_enabled" in row
            or row.get("config_probe") == "ok"
        )
        and (
            row.get("source") not in LIVE_DATA_SOURCES
            or row.get("glucose_enabled") is not True
        )
    ]
    # Require continuous live-provider config coverage across the entire planned soak
    # (no failed probes, no non-live source, and max gap <= 10 min from start_ts through deadline_ts).
    config_coverage_ok = False
    if (
        rows
        and valid_config_rows
        and not failed_config_probes
        and not bad_config_rows
    ):
        max_cfg_gap_s = 600
        probe_times = sorted(
            r["at"] for r in valid_config_rows if isinstance(r.get("at"), (int, float))
        )
        first_at = rows[0].get("at")
        last_at = rows[-1].get("at")
        window_start = min(start_ts, first_at) if isinstance(first_at, (int, float)) else start_ts
        window_end = max(deadline_ts, last_at) if isinstance(last_at, (int, float)) else deadline_ts
        if (
            probe_times
            and start_ts > 0
            and deadline_ts > start_ts
            and probe_times[0] >= start_ts - 60
            and (probe_times[0] - window_start) <= max_cfg_gap_s
            and (window_end - probe_times[-1]) <= max_cfg_gap_s
            and all(
                b - a <= max_cfg_gap_s for a, b in zip(probe_times, probe_times[1:])
            )
        ):
            config_coverage_ok = True
    live_config_ok = config_coverage_ok

    if state == "running":
        now = time.time()
        elapsed_h = round(max(0.0, now - start_ts) / 3600, 1)
        remaining_h = round(max(0.0, deadline_ts - now) / 3600, 1)
        return {
            "run": run_id,
            "firmware": data.get("firmware"),
            "candidate_sha256": run_sha,
            "identity": data.get("identity"),
            "role": data.get("role"),
            "state": state,
            "status": "in_progress",
            "passed": False,
            "elapsed_hours": elapsed_h,
            "remaining_hours": remaining_h,
            "planned_hours": round(planned_s / 3600, 1),
            "samples": total_samples,
            "verified_ratio": round(verified_ratio, 3),
            "resets": resets,
            "min_heap": min_heap,
            "reasons": [
                f"Overnight test is still running ({elapsed_h}h done, ~{remaining_h}h left)"
            ],
        }

    reasons = []
    if data.get("role") != "ai-stable":
        reasons.append(
            f"Overnight run was recorded for role '{data.get('role')}', expected 'ai-stable'"
        )
    if not _valid_identity(data.get("identity")):
        reasons.append("AI Stable run is missing verified clock identity metadata")
    if data.get("short_test") is True or planned_s < MIN_SOAK_SECONDS:
        reasons.append(
            "Short test run is not eligible for release approval (12-24h real overnight soak required)"
        )
    if expected_firmware and data.get("firmware") != expected_firmware:
        reasons.append(
            f"AI Stable ran v{data.get('firmware')}, expected v{expected_firmware}"
        )
    if not _valid_sha256(run_sha):
        reasons.append("AI Stable run is missing a verified candidate binary SHA-256")
    elif expected_sha256 and run_sha.lower() != expected_sha256.lower():
        reasons.append(
            "AI Stable ran a different build hash than the candidate under release"
        )
    if state != "complete":
        reasons.append(f"Overnight run ended early (state: {state})")
    if source not in LIVE_DATA_SOURCES or enabled is not True or not live_config_ok:
        reasons.append(
            "AI Stable must stay on a real live CGM provider throughout the soak (Dexcom or Libre, not synthetic or demo mode)"
        )
    if observed_s < min_duration_s - 600:
        reasons.append(
            f"Only {round(observed_s / 3600, 1)}h of verified live observations (need at least {round(min_duration_s / 3600, 1)}h)"
        )
    if total_samples == 0 or verified_ratio < MIN_VERIFIED_SAMPLE_RATIO:
        reasons.append(
            f"Too many missed or invalid live samples ({round(verified_ratio * 100, 1)}% verified; need >= 95%)"
        )
    if resets > 0:
        reasons.append(f"Observed {resets} unexpected restart(s) overnight")
    if min_heap is None:
        reasons.append("Memory telemetry missing from overnight observations")
    elif min_heap < min_heap_floor:
        reasons.append(
            f"Memory dropped too low ({min_heap} bytes; minimum safe floor is {min_heap_floor})"
        )
    for key, label in (
        ("no_display_incident", "Display showed an error/stale screen"),
        ("no_lan_incident", "Clock dropped off Wi-Fi"),
        ("no_provider_incident", "Blood sugar provider errors occurred"),
        ("no_invalid_incident", "Live blood sugar readings became invalid"),
        ("no_stale_incident", "Live blood sugar readings went stale"),
        ("no_fleet_incident", "Fleet check-ins fell behind"),
        ("no_fleet_probe_incident", "Fleet health checks became unavailable"),
        ("no_monitor_gap_incident", "Monitoring gap interrupted the overnight log"),
    ):
        val = assertions.get(key)
        if val is False:
            reasons.append(label)
        elif val is None:
            reasons.append(f"Missing critical overnight telemetry ({key})")

    passed = len(reasons) == 0
    return {
        "run": run_id,
        "firmware": data.get("firmware"),
        "candidate_sha256": run_sha,
        "identity": data.get("identity"),
        "role": data.get("role"),
        "state": state,
        "status": "pass" if passed else "fail",
        "passed": passed,
        "observed_hours": round(observed_s / 3600, 1),
        "planned_hours": round(planned_s / 3600, 1),
        "samples": total_samples,
        "verified_ratio": round(verified_ratio, 3),
        "resets": resets,
        "min_heap": min_heap,
        "reasons": reasons,
    }


def _distinct_clocks(dev_id: dict | None, stable_id: dict | None) -> bool:
    if not (_valid_identity(dev_id) and _valid_identity(stable_id)):
        return False
    return (
        dev_id["mac"] != stable_id["mac"]
        and dev_id["installation_id"] != stable_id["installation_id"]
        and dev_id["fleet_id"] != stable_id["fleet_id"]
    )


def build_scorecard(
    *,
    version: str,
    software_checks: str = "pending",
    dev_run_id: str | None = None,
    stable_run_id: str | None = None,
    candidate_sha256: str | None = None,
    min_soak_s: int = MIN_SOAK_SECONDS,
) -> dict:
    if software_checks not in ("pass", "fail", "pending"):
        raise BenchError("software_checks must be pass, fail, or pending")

    dev_eval = (
        evaluate_dev_run(
            dev_run_id,
            expected_firmware=version,
            expected_sha256=candidate_sha256,
        )
        if dev_run_id
        else {"status": "pending", "passed": False, "reasons": ["Not run yet"]}
    )
    effective_sha = candidate_sha256 or dev_eval.get("candidate_sha256")
    stable_eval = (
        evaluate_stable_soak(
            stable_run_id,
            expected_firmware=version,
            expected_sha256=effective_sha,
            min_duration_s=min_soak_s,
        )
        if stable_run_id
        else {"status": "pending", "passed": False, "reasons": ["Not started yet"]}
    )

    cross_errors = []
    if dev_run_id and stable_run_id:
        if not _distinct_clocks(dev_eval.get("identity"), stable_eval.get("identity")):
            cross_errors.append(
                "AI Dev and AI Stable runs must come from two distinct physical clocks"
            )
        dev_sha = dev_eval.get("candidate_sha256")
        stable_sha = stable_eval.get("candidate_sha256")
        if (
            not _valid_sha256(dev_sha)
            or not _valid_sha256(stable_sha)
            or dev_sha.lower() != stable_sha.lower()
        ):
            cross_errors.append(
                "AI Dev and AI Stable must independently verify the same candidate binary SHA-256"
            )

    if cross_errors:
        stable_eval = {
            **stable_eval,
            "status": "fail",
            "passed": False,
            "reasons": [*stable_eval.get("reasons", []), *cross_errors],
        }

    statuses = (software_checks, dev_eval["status"], stable_eval["status"])
    if "fail" in statuses:
        verdict = "FAIL"
        recommendation = "Hold this release — fix the failed check(s) before any customer gets it."
    elif all(s == "pass" for s in statuses):
        verdict = "PASS"
        recommendation = (
            "Ready for your approval to start the gradual customer rollout "
            "(10% for 2 days -> 50% for 2 days -> 100% for 3 days)."
        )
    else:
        verdict = "IN PROGRESS"
        recommendation = "Wait for all 3 pre-release stages to finish before approving customer rollout."

    return {
        "version": version,
        "candidate_sha256": effective_sha,
        "generated_at": stamp(time.time()),
        "verdict": verdict,
        "recommendation": recommendation,
        "stages": {
            "software_checks": {"status": software_checks},
            "ai_dev_stress": dev_eval,
            "ai_stable_overnight": stable_eval,
        },
    }


def _badge(status: str) -> str:
    return {
        "pass": "PASS",
        "fail": "FAIL",
        "in_progress": "IN PROGRESS",
        "pending": "PENDING",
    }.get(status, status.upper())


def render_scorecard_markdown(card: dict) -> str:
    sw = card["stages"]["software_checks"]
    dev = card["stages"]["ai_dev_stress"]
    st = card["stages"]["ai_stable_overnight"]

    if dev["status"] == "pass":
        rec_s = dev.get("display_recovery_s") or dev.get("fresh_recovery_s")
        rec_note = f", recovered in {rec_s}s" if rec_s is not None else ""
        dev_summary = f"All checks passed (0 restarts{rec_note}, settings restored)"
    else:
        dev_summary = "; ".join(dev.get("reasons") or ["Not run yet"])

    if st["status"] == "pass":
        st_summary = (
            f"{st['observed_hours']}h real Wi-Fi & live readings "
            f"(0 restarts, {round(st['verified_ratio'] * 100, 1)}% check-ins verified)"
        )
    elif st["status"] == "in_progress":
        st_summary = (
            f"Running ({st['elapsed_hours']}h done, ~{st['remaining_hours']}h left, "
            f"{st['resets']} restarts)"
        )
    else:
        st_summary = "; ".join(st.get("reasons") or ["Not started yet"])

    sw_summary = {
        "pass": "Automatic build and software checks passed",
        "fail": "Build or software checks failed",
        "pending": "Waiting on verified build and software checks",
    }[sw["status"]]

    lines = [
        f"## SugarClock v{card['version']} Release Scorecard — **{card['verdict']}**",
        "",
        "| Stage | Result | Summary |",
        "| --- | --- | --- |",
        f"| 1. Build & Software Checks | **{_badge(sw['status'])}** | {sw_summary} |",
        f"| 2. AI Dev Fast Stress Test (~15 min) | **{_badge(dev['status'])}** | {dev_summary} |",
        f"| 3. AI Stable Overnight Real-Life Test | **{_badge(st['status'])}** | {st_summary} |",
        "",
        f"**Next step:** {card['recommendation']}",
    ]
    return "\n".join(lines)


def render_scorecard_html(card: dict) -> str:
    def esc(x):
        return html.escape(str(x))

    verdict = card["verdict"]
    color = "#08695f" if verdict == "PASS" else "#b42318" if verdict == "FAIL" else "#b54708"
    sw = card["stages"]["software_checks"]
    dev = card["stages"]["ai_dev_stress"]
    st = card["stages"]["ai_stable_overnight"]

    rows = [
        (
            "1. Build & Software Checks",
            _badge(sw["status"]),
            "Automatic build and software checks passed" if sw["status"] == "pass" else sw["status"],
        ),
        (
            "2. AI Dev Fast Stress Test (~15 min)",
            _badge(dev["status"]),
            "All checks passed, 0 restarts, settings restored"
            if dev["status"] == "pass"
            else "; ".join(dev.get("reasons") or ["Pending"]),
        ),
        (
            "3. AI Stable Overnight Real-Life Test (12-24h)",
            _badge(st["status"]),
            f"{st.get('observed_hours')}h on real Wi-Fi and live readings, 0 restarts"
            if st["status"] == "pass"
            else "; ".join(st.get("reasons") or ["Pending"]),
        ),
    ]
    table_html = "".join(
        f"<tr><td>{esc(a)}</td><td><strong>{esc(b)}</strong></td><td>{esc(c)}</td></tr>"
        for a, b, c in rows
    )
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SugarClock v{esc(card['version'])} Release Scorecard</title>
<style>body{{max-width:820px;margin:auto;padding:24px;font:16px system-ui;color:#143346;background:#f5f8fa}}
header{{background:{color};color:white;padding:22px;border-radius:14px}}h1{{margin:6px 0}}
table{{width:100%;background:white;border-collapse:collapse;margin-top:20px;border-radius:10px;overflow:hidden}}
th,td{{padding:12px;text-align:left;border-bottom:1px solid #dbe5ec}}th{{color:#08695f}}
.next{{margin-top:20px;padding:16px;background:white;border-radius:10px;border-left:5px solid {color}}}</style>
<header>SUGARCLOCK RELEASE GATE<h1>v{esc(card['version'])} — {esc(verdict)}</h1>
Generated {esc(card['generated_at'])}</header>
<table><tr><th>Stage</th><th>Result</th><th>Summary</th></tr>{table_html}</table>
<div class="next"><strong>Next step:</strong> {esc(card['recommendation'])}</div></html>"""


def start_soak(device: Device, args) -> int:
    ensure_ai_stable(device)
    duration_s = args.duration
    allow_short = bool(getattr(args, "allow_short", False))
    if not allow_short and not (MIN_SOAK_SECONDS <= duration_s <= MAX_SOAK_SECONDS):
        raise BenchError(
            "AI Stable overnight soak must be between 12h and 24h (pass --allow-short only for non-release testing)"
        )
    dry_run = bool(getattr(args, "dry_run", False))
    dev_run_id = getattr(args, "after_dev_run", None)
    release_id = getattr(args, "release", None)
    candidate_sha256 = getattr(args, "candidate_sha256", None)

    if not dry_run and not dev_run_id:
        raise BenchError(
            "AI Stable overnight soak requires --after-dev-run pointing to a passing AI Dev stress run"
        )

    fleet_row = verify_fleet(device)
    clock = locate(device)
    status = clock.ready(device)
    version = status["firmware_version"]
    cfg = clock.get("config")

    if cfg.get("data_source") not in LIVE_DATA_SOURCES:
        raise BenchError(
            "AI Stable must use a real live CGM provider (Dexcom or Libre); synthetic and demo modes are disallowed."
        )
    if not cfg.get("glucose_enabled"):
        raise BenchError("AI Stable must have live blood sugar readings enabled.")
    if not dry_run and status.get("valid") is not True:
        raise BenchError("AI Stable must have a valid live blood sugar reading before starting overnight soak.")

    dev_eval = None
    if dev_run_id:
        dev_eval = evaluate_dev_run(
            dev_run_id,
            expected_firmware=None if dry_run else version,
            expected_sha256=candidate_sha256,
        )
        if not dev_eval["passed"]:
            raise BenchError(
                f"Cannot hand off to AI Stable: AI Dev run {dev_run_id} failed "
                f"({'; '.join(dev_eval['reasons'])})"
            )
        if not _distinct_clocks(dev_eval.get("identity"), flash.binding(device)):
            raise BenchError(
                "AI Dev stress run and AI Stable soak must run on two distinct physical clocks"
            )

    if dry_run:
        backup_status = "verified"
        try:
            bdir = flash.latest(device)
            flash.verify_backup(device, bdir, firmware=version)
            backup_status = f"verified ({bdir.name})"
        except BenchError as error:
            backup_status = f"needs fresh backup ({error})"
        print(
            f"AI Stable Overnight Dry Run — {device.name} (v{version}, Fleet #{device.fleet_id}, "
            f"{fleet_row['connectivity']})"
        )
        print(f"  Duration planned: {round(duration_s / 3600, 1)}h (interval {args.interval}s)")
        print(f"  Live blood sugar active: {'yes' if status.get('valid') else 'waiting for reading'}")
        print(f"  Backup: {backup_status}")
        if dev_eval:
            print(f"  AI Dev handoff gate ({dev_run_id}): PASSED")
        print("Dry run complete. No overnight monitor launched and no clock state changed.")
        return 0

    if getattr(args, "backup_first", False):
        fresh = flash.backup(device, status)
        print(f"Post-install AI Stable snapshot saved: {fresh}", flush=True)
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            time.sleep(3)
            try:
                locate(device).ready(device)
                break
            except BenchError:
                continue

    observer, _ = preflight(device, expected_firmware=version)
    active_slot = observer.clock.get("ota/status").get("running_partition")
    verified_stable_sha = flash.verify_current_app_backup(
        device,
        flash.latest(device),
        firmware=version,
        active_slot=active_slot,
    )
    if candidate_sha256 and candidate_sha256.strip().lower() != verified_stable_sha:
        raise BenchError(
            f"Installed AI Stable binary SHA-256 ({verified_stable_sha}) does not match "
            f"--candidate-sha256 ({candidate_sha256})"
        )
    if dev_eval and dev_eval.get("candidate_sha256", "").lower() != verified_stable_sha:
        raise BenchError(
            "AI Stable's installed binary SHA-256 does not match the build tested on AI Dev"
        )
    candidate_sha256 = verified_stable_sha

    soak_args = SimpleNamespace(
        duration=duration_s,
        interval=args.interval,
        resume=None,
    )
    run_id = launch(device, soak_args, scenario_name="ai-stable-soak")
    # Tag metadata with candidate hash and short-test ineligibility flag.
    run_meta_path = directory(run_id) / "run.json"
    run_meta = load(run_meta_path)
    run_meta["candidate_sha256"] = candidate_sha256
    run_meta["short_test"] = bool(allow_short or duration_s < MIN_SOAK_SECONDS)
    atomic(run_meta_path, run_meta)

    RELEASES.mkdir(parents=True, mode=0o700, exist_ok=True)
    rel_id = release_id or f"v{version}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
    record = {
        "release": rel_id,
        "version": version,
        "candidate_sha256": candidate_sha256,
        "software_checks": getattr(args, "software_checks", None) or "pending",
        "dev_run": dev_run_id,
        "stable_run": run_id,
        "stable_device": device.name,
        "duration_s": duration_s,
        "short_test": bool(allow_short or duration_s < MIN_SOAK_SECONDS),
        "started_at": stamp(time.time()),
    }
    atomic(release_path(rel_id), record)
    print(f"Release gate saved: {rel_id} (check progress with: hil scorecard --release {rel_id})")
    return 0


def soak_command(device: Device | None, args) -> int:
    if args.soak_action == "start":
        return start_soak(device, args)
    if args.soak_action in ("status", "stop"):
        device_name = device.name if device else None
        control(
            args.soak_action,
            device_name=device_name,
            scenario_filter="ai-stable-soak",
        )
        return 0
    raise BenchError(f"Unsupported soak action: {args.soak_action}")


def scorecard_command(args) -> int:
    version = getattr(args, "version", None)
    cli_sw = getattr(args, "software_checks", None)
    dev_run = getattr(args, "dev_run", None)
    stable_run = getattr(args, "stable_run", None)
    candidate_sha256 = getattr(args, "candidate_sha256", None)
    rel_id = getattr(args, "release", None)

    saved_sw = None
    if rel_id:
        path = release_path(rel_id)
        if not path.exists():
            raise BenchError(f"Unknown release record: {rel_id}")
        rec = load(path)
        version = version or rec.get("version")
        saved_sw = rec.get("software_checks")
        dev_run = dev_run or rec.get("dev_run")
        stable_run = stable_run or rec.get("stable_run")
        candidate_sha256 = candidate_sha256 or rec.get("candidate_sha256")

    # Never silently override an explicit failure, and default to pending when unset.
    if cli_sw == "fail" or saved_sw == "fail":
        software_checks = "fail"
    elif cli_sw is not None:
        software_checks = cli_sw
    elif saved_sw is not None:
        software_checks = saved_sw
    else:
        software_checks = "pending"

    if not version:
        if dev_run:
            version = _load_report(dev_run).get("firmware")
        elif stable_run:
            version = _load_report(stable_run).get("firmware")
    if not version:
        raise BenchError("Provide --release or --version")

    card = build_scorecard(
        version=version,
        software_checks=software_checks,
        dev_run_id=dev_run,
        stable_run_id=stable_run,
        candidate_sha256=candidate_sha256,
        min_soak_s=MIN_SOAK_SECONDS,
    )
    RELEASES.mkdir(parents=True, mode=0o700, exist_ok=True)
    stem = rel_id or f"v{version}"
    html_path = RELEASES / f"{stem}-scorecard.html"
    json_path = RELEASES / f"{stem}-scorecard.json"
    atomic(json_path, card)
    atomic(html_path, render_scorecard_html(card))

    fmt = getattr(args, "format", "markdown")
    if fmt == "json":
        print(json.dumps(card, indent=2))
    elif fmt == "html":
        print(html_path)
    else:
        print(render_scorecard_markdown(card))
        print(f"\nHTML scorecard: {html_path}")
    return 0 if card["verdict"] == "PASS" else 2 if card["verdict"] == "IN PROGRESS" else 1
