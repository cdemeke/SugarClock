const { test } = require("node:test");
const assert = require("node:assert/strict");
const buildReport = require("../fleet/sugarfleet/static/reports/data.js");

const now = Date.UTC(2026, 11, 22, 12) / 1000;
const day = 86400;
const device = (age, id) => ({
  id,
  last_checkin_at: now - age,
  first_seen: now - 45 * day,
});

test("match Fleet check-in cutoffs and include every registration exactly once", () => {
  const samples = [
    0,
    600,
    601,
    day,
    day + 1,
    7 * day,
    7 * day + 1,
    30 * day,
    30 * day + 1,
  ].map(device);
  samples.push(
    { id: 10, last_seen: now },
    { ...device(0, 11), retired_at: now },
    { ...device(0, 12), retired_at: now, blocked_at: now },
  );
  const report = buildReport({}, samples, [], now);
  assert.deepEqual(report.counts, {
    registered: 12,
    online: 2,
    week: 6,
    month: 8,
  });
  assert.deepEqual(
    report.inventory.map((f) => f.state),
    [0, 0, 1, 1, 2, 2, 2, 2, 3, 4, 6, 5],
  );
  assert.equal(report.active(Infinity).length, 9);
});

test("preserve gaps and replace the stale snapshot for today with live counts", () => {
  const daily = [
    { day: "2026-12-20", total: 22 },
    { day: "2026-12-22", total: 42 },
  ];
  const report = buildReport({ daily }, [], [], now);
  assert.equal(report.days.get(report.utcDay - 2).registered, 22);
  assert.equal(report.days.get(report.utcDay - 2).month, undefined);
  assert.equal(report.days.has(report.utcDay - 1), false);
  assert.equal(report.days.get(report.utcDay).registered, 0);
});

test("unknown fields stay unknown and location codes are normalized", () => {
  const report = buildReport(
    {},
    [
      {
        ...device(1, 1),
        detected_location: { country_code: "be" },
        features: { data_source: "libre" },
      },
      { ...device(1, 2), detected_location: null, features: null },
    ],
    [],
    now,
  );
  assert.deepEqual(
    report.inventory.map((f) => [f.cc, f.source]),
    [
      ["BE", "Libre"],
      ["unknown", "Unknown"],
    ],
  );
});

test("keep stable and candidate outcomes distinct without inferring successful updates", () => {
  const stable = {
    id: 1,
    kind: "stable",
    version: "1.2.3",
    targets: [
      { device_id: 1, status: "targeted", updated_at: now },
      { device_id: 2, status: "deferred", updated_at: now - 50 },
    ],
  };
  const candidate = {
    id: 2,
    kind: "candidate",
    version: "1.2.4",
    targets: [{ device_id: 1, status: "boot_validated", updated_at: now - 10 }],
  };
  const report = buildReport(
    {},
    [device(1, 1)],
    [candidate, stable, { ...stable, id: 3, targets: [], ended_at: now }],
    now,
  );
  assert.equal(report.latest.id, 1);
  assert.deepEqual(
    report.events.map((e) => e.text),
    [
      "Confirmed boot on 1.2.4 (candidate)",
      "Deferred update to 1.2.3",
      "First registered",
    ],
  );
  assert.equal(report.events[1].f, undefined);
});
