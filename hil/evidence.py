"""Private run directories. Derive both scorecards from the same bounded log."""

import html
import json
import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from . import LOCAL, BenchError

RUNS = LOCAL / "runs"


def stamp(t):
    return datetime.fromtimestamp(t, UTC).isoformat(timespec="seconds")


def directory(run):
    if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}", run):
        raise BenchError("Invalid run ID")
    return RUNS / run


def atomic(path, value):
    data = value if isinstance(value, str) else json.dumps(value, indent=2) + "\n"
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def load(path):
    return json.loads(path.read_text())


def samples(folder):
    path = folder / "samples.jsonl"
    if path.exists():
        with path.open() as f:
            for line in f:
                if line.endswith("\n"):
                    yield json.loads(line)


def append(folder, row):
    with (folder / "samples.jsonl").open("a") as f:
        f.write(json.dumps(row, separators=(",", ":")) + "\n")


def summarize(meta, rows):
    events = []
    frames = []
    memory = {}
    for key in ("free_heap", "largest_block", "min_heap"):
        values = [r[key] for r in rows if r.get(key) is not None]
        if values:
            memory[key] = {
                "first": values[0],
                "minimum": min(values),
                "last": values[-1],
                "change": values[-1] - values[0],
            }
    for r in rows:
        events.extend(dict(utc=stamp(r["at"]), **e) for e in r["events"])
        if r.get("frame"):
            frames.append({"utc": stamp(r["at"]), "path": r["frame"]})
    resets = sum(e["event"] == "reset" for e in events)
    assertions = dict(meta.get("assertions", {}))
    assertions["no_observed_reset"] = (
        not resets if any(r.get("uptime_s") is not None for r in rows) else None
    )
    if meta["scenario"] in ("baseline", "ai-stable-soak"):
        for key in (
            "display",
            "lan",
            "provider",
            "stale",
            "invalid",
            "fleet",
            "fleet_probe",
            "monitor_gap",
            "monitor_restart",
        ):
            assertions["no_" + key + "_incident"] = (
                not any(e["event"] == key for e in events) if rows else None
            )
        for name, field in (
            ("stale", "stale"),
            ("provider", "failures"),
            ("invalid", "valid"),
            ("display", "screen"),
            ("fleet", "fleet_age_s"),
        ):
            if not any(r.get(field) is not None for r in rows):
                assertions["no_" + name + "_incident"] = None
    return {
        **meta,
        "assertions": assertions,
        "samples": len(rows),
        "resets": resets,
        "memory_bytes": memory,
        "timeline": events,
        "frames": frames,
        "latest": rows[-1] if rows else None,
    }


def render(report):
    def esc(x):
        return html.escape(str(x) if x is not None else "Unavailable")

    def table(keys, rows):
        return (
            "<table><tr>"
            + "".join(f"<th>{esc(k)}</th>" for k in keys)
            + "</tr>"
            + "".join(
                "<tr>" + "".join(f"<td>{esc(x)}</td>" for x in row) + "</tr>"
                for row in rows
            )
            + "</table>"
        )

    def details(data):
        pairs = []
        for k, v in data.items():
            if k == "events":
                continue
            if k in ("at", "deadline", "heartbeat"):
                v = stamp(v)
            if isinstance(v, dict):
                pairs.extend(v.items())
            else:
                pairs.append((k, v))
        return table(("Metric", "Value"), ((k.replace("_", " "), v) for k, v in pairs))

    links = "".join(
        f'<a href="{esc(f["path"])}">{esc(f["utc"])}</a> '
        for f in report["frames"]
        if re.fullmatch(r"frame-\d+\.png", f["path"])
    )
    ordinary = sum(e["event"] == "screen_change" for e in report["timeline"])
    important = [e for e in report["timeline"] if e["event"] != "screen_change"]
    badges = {"Samples": report["samples"], "Observed resets": report["resets"]}
    if report["scenario"] == "provider-outage":
        badges.update(
            {
                "Fresh data (s)": report.get("fresh_recovery_s"),
                "Fresh frame (s)": report.get("display_recovery_s"),
            }
        )
    else:
        badges["Low heap (B)"] = (
            report["memory_bytes"].get("free_heap", {}).get("minimum")
        )
        badges["Frames"] = len(report["frames"])
    cards = "".join(
        f"<div>{esc(k)}<strong>{esc(v)}</strong></div>" for k, v in badges.items()
    )
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SugarClock reliability report</title>
<style>body{{max-width:880px;margin:auto;padding:24px;font:16px system-ui;color:#143346;background:#f5f8fa}}
header{{background:#12354b;color:white;padding:22px;border-radius:14px}}h1{{margin:6px 0}}
table{{width:100%;background:white;border-collapse:collapse}}th,td{{padding:9px;text-align:left;border-bottom:1px solid #dbe5ec;overflow-wrap:anywhere}}
section{{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:12px;margin-top:20px}}
section div{{background:white;border-radius:10px;padding:16px;color:#346176}}
strong{{display:block;font-size:26px;color:#08695f}}td{{font-variant-numeric:tabular-nums}}
th{{color:#08695f}}h2{{margin:28px 0 10px}}a{{color:#006a83}}</style>
<header>SUGARCLOCK / {esc(report["scenario"])}<h1>Reliability report</h1>
{esc(report["run"])} · {esc(report["state"])} · {esc(report.get("firmware"))}</header>
<section>{cards}</section>
<h2>Assertions</h2>{table(("Check", "Result"), ((k.replace("_", " ").capitalize(), "Unavailable" if v is None else "Pass" if v else "Fail") for k, v in report["assertions"].items()))}
<h2>Run</h2>{details({k: v for k, v in report.items() if k not in ("run", "state", "samples", "resets", "timeline", "frames", "memory_bytes", "latest", "assertions")})}
<h2>Memory in bytes</h2>{table(("Metric", "First", "Minimum", "Last", "Change"), ((k, *v.values()) for k, v in report["memory_bytes"].items()))}
<h2>Events</h2><p>{ordinary} screen transitions recorded in JSON.</p>{table(("UTC", "Event", "State", "Duration (s)"), ((e["utc"], e["event"], e.get("value", ""), e.get("seconds", "")) for e in important))}
<h2>Display evidence</h2>{links or "No frames attached"}
<h2>Latest observation</h2>{details(report["latest"] or {})}</html>"""


def report(folder):
    result = summarize(load(folder / "run.json"), list(samples(folder)))
    atomic(folder / "report.json", result)
    atomic(folder / "report.html", render(result))
    return folder / "report.html"
