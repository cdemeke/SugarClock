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
