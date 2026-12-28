"use strict";

// Derive the live totals and every drill-down from the same inventory response.
// Fleet counts last_checkin_at (not last_seen) and excludes retired/blocked clocks.
function buildReport(overview, devices, rollouts, now) {
  const DAY = 86400;
  const states = [
    "Online",
    "Delayed",
    "Quiet",
    "Inactive",
    "Never reported",
    "Blocked",
    "Retired",
  ];
  const sourceNames = {
    dexcom: "Dexcom",
    libre: "Libre",
    custom: "Custom",
    demo: "Demo",
  };
  const inventory = devices.map((d) => {
    const age = d.last_checkin_at
      ? Math.max(0, now - d.last_checkin_at)
      : Infinity;
    const state =
      d.blocked_at != null
        ? 5
        : d.retired_at != null
          ? 6
          : !Number.isFinite(age)
            ? 4
            : age <= 600
              ? 0
              : age <= DAY
                ? 1
                : age <= 30 * DAY
                  ? 2
                  : 3;
    const loc = d.detected_location;
    const cc = String(loc?.country_code || "").toUpperCase();
    const source = d.features?.data_source;
    return {
      id: Number(d.id),
      name: d.friendly_name || "",
      version: d.firmware_version || "Unknown",
      cc: /^[A-Z]{2}$/.test(cc) ? cc : "unknown",
      place: loc?.summary || loc?.label || cc || "Unknown",
      source: Object.hasOwn(sourceNames, source)
        ? sourceNames[source]
        : "Unknown",
      features: d.features,
      first: d.first_seen,
      age,
      state,
    };
  });
  const active = (days) =>
    inventory.filter((f) => f.state < 4 && f.age <= days * DAY);
  const counts = {
    registered: inventory.length,
    online: inventory.filter((f) => f.state === 0).length,
    week: active(7).length,
    month: active(30).length,
  };
  const utcDay = Math.floor(now / DAY);
  const days = new Map();
  for (const d of overview.daily || []) {
    const key = Date.parse(d.day + "T00:00:00Z") / 86400000;
    if (Number.isInteger(key) && key < utcDay)
      days.set(key, {
        registered: d.total,
        online: d.online,
        week: d.active_7d,
        month: d.active_30d,
      });
  }
  days.set(utcDay, counts);
  const stable = rollouts
    .filter((r) => r.kind === "stable")
    .sort((a, b) => b.id - a.id);
  const latest = stable.find((r) => !r.ended_at);
  const events = [];
  const byId = new Map(inventory.map((f) => [f.id, f]));
  for (const f of inventory)
    if (f.first) events.push({ at: f.first, f, text: "First registered" });
  // Targets contain only the last known outcome. Never infer an update from
  // the version string or treat an offer as a successful boot.
  const actions = {
    boot_validated: "Confirmed boot on",
    failed: "Update failed for",
    rolled_back: "Rolled back from",
    deferred: "Deferred update to",
    installing: "Started installing",
  };
  for (const r of rollouts)
    for (const t of r.targets) {
      if (!t.updated_at || !Object.hasOwn(actions, t.status)) continue;
      events.push({
        at: t.updated_at,
        f: byId.get(t.device_id),
        text:
          actions[t.status] +
          " " +
          r.version +
          (r.kind === "candidate" ? " (candidate)" : ""),
      });
    }
  events.sort((a, b) => b.at - a.at);
  return {
    now,
    utcDay,
    days,
    counts,
    inventory,
    active,
    states,
    events,
    stable,
    latest,
    rollouts: [...rollouts].sort((a, b) => b.id - a.id),
    capacity: overview.capacity,
  };
}
if (typeof module !== "undefined") module.exports = buildReport;

// The API exposes the current percentage and stage start, not a history of
// percentages. Earlier steps are milestones, never inferred successful soaks.
function releaseProgress(r, rollouts, now) {
  const candidate = r.kind === "candidate";
  const stage = candidate
    ? 0
    : r.percentage <= 25
      ? 1
      : r.percentage < 100
        ? 2
        : 3;
  const start = r.stage_changed_at || r.created_at;
  const reviewAt =
    candidate || !start ? null : start + (stage === 3 ? 3 : 2) * 86400;
  const next = stage === 1 ? 50 : stage === 2 ? 100 : null;
  const targetAt = (pct) => Math.ceil((r.cohort_count * pct) / 100);
  const hash = r.release?.firmware_sha256;
  const test = candidate
    ? r
    : rollouts.find(
        (x) =>
          x.kind === "candidate" &&
          x.id < r.id &&
          x.version === r.version &&
          hash &&
          x.release?.firmware_sha256 === hash,
      );
  const newerStable = rollouts.some((x) => x.kind === "stable" && x.id > r.id);
  // Later test assignments supersede older ones per installation, including
  // assignments that subsequently ended. Never recommend a stale promotion.
  const replaced =
    candidate &&
    rollouts.some(
      (x) =>
        x.kind === "candidate" &&
        x.id > r.id &&
        x.targets.some((t) =>
          r.targets.some(
            (prior) => prior.installation_id === t.installation_id,
          ),
        ),
    );
  const o = r.outcomes;
  const validated = r.target_count > 0 && o.boot_validated === r.target_count;
  const ready = reviewAt !== null && now >= reviewAt;
  let status,
    note,
    tone = "";
  if (r.ended_at || newerStable || replaced) {
    status = r.ended_at ? "Ended" : "Historical";
    note = r.ended_at
      ? "This assignment has ended."
      : "A newer deployment exists. These are the recorded results for this deployment.";
  } else if (r.paused) {
    status = "Paused";
    note =
      "New installs are paused. Clocks already installing can still finish.";
  } else if (o.failed || o.rolled_back) {
    status = "Blocked";
    tone = "danger";
    note = "Inspect failed updates and rollbacks before proceeding.";
  } else if (!r.target_count) {
    status = "No targets";
    note = "No clocks were assigned to this rollout.";
  } else if (candidate) {
    status = validated ? "Check test hardware" : "Awaiting validation";
    note = validated
      ? "Boot validated. Confirm the physical clock before promoting this exact build."
      : "Wait for every test clock to confirm a successful boot.";
  } else if (ready && o.deferred && !o.targeted && !o.installing) {
    status = "Review deferrals";
    note = "Check why clocks deferred before proceeding.";
  } else if (!validated) {
    status = stage === 3 ? "Monitoring" : "Hold at " + r.percentage + "%";
    note =
      [
        o.waiting_for_contact && o.waiting_for_contact + " awaiting contact",
        o.targeted - o.waiting_for_contact > 0 &&
          o.targeted - o.waiting_for_contact + " offered",
        o.installing && o.installing + " installing",
        o.deferred && o.deferred + " deferred",
      ]
        .filter(Boolean)
        .join(" · ") || "Awaiting successful boot confirmations";
  } else if (!reviewAt) {
    status = "Review timing";
    note = "The start of this stage is unavailable.";
  } else if (!ready) {
    status = stage === 3 ? "Monitoring" : "Observing";
    note = "All targets validated. Allow the observation period to finish.";
  } else {
    status = stage === 3 ? "Monitoring complete" : "Ready for " + next + "%";
    tone = "success";
    note =
      stage === 3
        ? "All targets confirmed a successful boot."
        : "All targets validated and the observation period has elapsed. Expansion is manual.";
  }
  return {
    stage,
    start,
    reviewAt,
    next,
    targetAt,
    test,
    status,
    note,
    tone,
    historical: Boolean(r.ended_at || newerStable || replaced),
  };
}
if (typeof module !== "undefined")
  module.exports.releaseProgress = releaseProgress;
