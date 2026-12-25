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

const { releaseProgress } = buildReport;
const canary = {
  id: 6,
  version: "1.2.3",
  release: { firmware_sha256: "a".repeat(64) },
  kind: "stable",
  percentage: 10,
  cohort_count: 121,
  target_count: 13,
  created_at: now - 10 * day,
  stage_changed_at: now - 2 * day,
  outcomes: { boot_validated: 13 },
  targets: [],
};

test("match the latest earlier test by version and binary, not version alone", () => {
  const testClock = {
    ...canary,
    kind: "candidate",
    id: 2,
    targets: [{ installation_id: "clock" }],
  };
  const sameVersion = {
    ...testClock,
    id: 5,
    release: { firmware_sha256: "b".repeat(64) },
  };
  const newer = { ...testClock, id: 7 };
  const ordered = buildReport(
    {},
    [],
    [testClock, canary, newer, sameVersion, { ...testClock, id: 3 }],
    now,
  ).rollouts;
  assert.equal(releaseProgress(canary, ordered, now).test.id, 3);
  assert.equal(
    releaseProgress(canary, [newer, sameVersion], now).test,
    undefined,
  );
  assert.equal(
    releaseProgress(
      { ...canary, release: {} },
      [{ ...testClock, release: {} }],
      now,
    ).test,
    undefined,
  );
  assert.equal(
    releaseProgress(testClock, [testClock], now).status,
    "Check test hardware",
  );
  assert.equal(
    releaseProgress(testClock, [sameVersion], now).status,
    "Historical",
  );
  assert.equal(
    releaseProgress(
      testClock,
      [{ ...newer, targets: [{ installation_id: "other" }] }],
      now,
    ).historical,
    false,
  );
  assert.equal(releaseProgress(testClock, [canary], now).historical, true);
});

test("measure the wait from stage change and round projected cohorts up", () => {
  const check = (percentage, seconds) =>
    releaseProgress(
      { ...canary, percentage, stage_changed_at: now - seconds },
      [],
      now,
    );
  const p = check(10, 2 * day - 1);
  assert.equal(p.status, "Observing");
  assert.equal(p.reviewAt, now + 1);
  assert.equal(p.targetAt(50), 61);
  assert.equal(p.next, 50);
  assert.equal(check(25, 2 * day).status, "Ready for 50%");
  assert.equal(check(50, 2 * day - 1).status, "Observing");
  assert.equal(check(50, 2 * day).status, "Ready for 100%");
  assert.equal(check(100, 3 * day - 1).status, "Monitoring");
  assert.equal(check(100, 3 * day).status, "Monitoring complete");
  assert.equal(check(100, 3 * day).next, null);
});

test("never recommend expansion with outstanding results or stale assignments", () => {
  const check = (overrides, rollouts = []) =>
    releaseProgress({ ...canary, ...overrides }, rollouts, now);
  const pending = check({
    outcomes: {
      boot_validated: 3,
      targeted: 3,
      waiting_for_contact: 2,
      deferred: 7,
    },
  });
  assert.equal(pending.status, "Hold at 10%");
  assert.equal(pending.note, "2 awaiting contact · 1 offered · 7 deferred");
  assert.equal(
    check({ outcomes: { deferred: 1, boot_validated: 12 } }).status,
    "Review deferrals",
  );
  for (const key of ["failed", "rolled_back"])
    assert.equal(
      check({ outcomes: { [key]: 1, boot_validated: 12 } }).status,
      "Blocked",
    );
  assert.equal(check({ paused: true }).status, "Paused");
  assert.equal(check({ ended_at: now }).status, "Ended");
  assert.equal(
    check({ target_count: 0, outcomes: { boot_validated: 0 } }).status,
    "No targets",
  );
  assert.equal(check({}, [{ ...canary, id: 7 }]).status, "Historical");
  assert.equal(
    check({ created_at: null, stage_changed_at: null }).status,
    "Review timing",
  );
});

test("maintenance controls preview time changes, save only on request and reject stale edits", async () => {
  const fs = require("node:fs");
  const vm = require("node:vm");
  const path = require("node:path");
  const dir = path.resolve(__dirname, "../fleet/sugarfleet/static/reports");
  const elements = new Map();
  for (const [, id] of fs
    .readFileSync(path.join(dir, "index.html"), "utf8")
    .matchAll(/ id="([^"]+)"/g)) {
    elements.set(id, {
      validity: { valid: true },
      style: {},
      showModal() {
        this.open = true;
      },
      close() {
        this.open = false;
      },
    });
  }
  const get = (id) => elements.get(id);
  const result = {
    start: "03:00",
    end: "04:00",
    revision: 0,
    csrf: "session-token",
    counts: {
      waiting: 0,
      sent: 0,
      unconfirmed: 0,
      confirmed: 12,
      custom: 2,
      failed: 0,
      unsupported: 1,
      disabled: 3,
    },
  };
  const writes = [];
  const manager = vm.runInNewContext(
    fs.readFileSync(path.join(dir, "maintenance.js"), "utf8") +
      "\nwindowManager",
    {
      document: { getElementById: get },
      AbortSignal,
      fetch: async (url, options) => {
        assert.equal(url, "/admin/api/maintenance-window");
        assert.equal(options.credentials, "same-origin");
        if (options.method === "POST") {
          assert.equal(options.headers["X-CSRF-Token"], result.csrf);
          const body = JSON.parse(options.body);
          writes.push(body);
          if (writes.length > 1) return { ok: false, status: 409 };
          Object.assign(result, body, { revision: 1 });
        }
        return { ok: true, json: async () => ({ ...result }) };
      },
    },
  );
  await manager.load();
  assert.equal(get("windowCount").textContent, "12 of 12 confirmed");
  get("editWindow").onclick();
  assert(get("saveWindow").disabled);
  get("windowStart").value = "04:00";
  get("windowStart").oninput();
  assert(get("saveWindow").disabled);
  get("cancelWindow").onclick();
  assert.equal(writes.length, 0);
  get("editWindow").onclick();
  get("windowStart").value = "23:00";
  get("windowStart").oninput();
  assert.match(get("windowPreview").textContent, /next day/);
  await get("saveWindow").onclick();
  assert.deepEqual(writes, [{ start: "23:00", end: "04:00", revision: 0 }]);
  assert.equal(get("windowEditor").open, false);
  get("editWindow").onclick();
  get("windowEnd").value = "05:00";
  get("windowEnd").oninput();
  await get("saveWindow").onclick();
  assert(get("editWindow").disabled);
  assert.match(get("windowNotice").textContent, /Refresh/);
});

test("reliability weights coverage by full intervals and typical times by clock", async () => {
  const fs = require("node:fs");
  const vm = require("node:vm");
  const source = fs.readFileSync(
    require.resolve("../fleet/sugarfleet/static/reports/reliability.js"),
    "utf8",
  );
  const rows = {
    replaceChildren() {
      this.innerHTML = "";
    },
  };
  const buttons = ["summary", "upgrades"].map((mode) => ({
    dataset: { mode },
    setAttribute() {},
  }));
  const controls = {
    reliabilityBrief: {},
    reliabilityClocks: {},
    reliabilityDetails: { hidden: true },
    reliabilityToggle: { setAttribute() {} },
    reliabilityRows: rows,
    reliabilityMode: { children: buttons },
    reliabilityStatus: {},
    reliabilityMinutes: { value: "30" },
  };
  const clock = {
    version: "0.3.12",
    last: now,
    ongoing: false,
    long_gaps: 0,
    restarts: 0,
    blocks: 48,
  };
  const summary = {
    now,
    since: now - day,
    minutes: 30,
    clocks: [
      { ...clock, checkins: 200, covered: 48, typical_seconds: 300 },
      { ...clock, checkins: 30, covered: 24, typical_seconds: 600 },
      {
        ...clock,
        checkins: 0,
        covered: 0,
        typical_seconds: null,
        restarts: null,
        last: now - day,
        ongoing: true,
        long_gaps: 1,
      },
    ],
  };
  const upgrades = {
    blocks: 48,
    pending: 1,
    insufficient: 2,
    pairs: [
      { previous: "0.3.9", version: "0.3.12", before: 48, after: 0 },
      { previous: "0.3.9", version: "0.3.12", before: 24, after: 48 },
    ],
  };
  let read = async () => ({ body: summary });
  const panel = vm.runInNewContext(source + "\nreliabilityPanel", {
    $: (id) => controls[id],
    data: { latest: { version: "0.3.12" } },
    bar: () => "",
    read: (path) => read(path),
    esc: String,
    plural: (n, w) => n + " " + w + "s",
    delta: String,
    share: (n, d) => (100 * n) / d + "%",
    table: (_, body) => body,
    groupBy: (list, key) => [[key(list[0]), list]],
  });
  const sample = {
    ...summary,
    clocks: [
      ...summary.clocks,
      { ...clock, version: "0.3.13", covered: 48 },
      { ...clock, version: "0.3.9", covered: 12 },
      { ...clock, version: "0.3.10", covered: 0, blocks: 2 },
      { ...clock, version: "0.2.15", covered: 42 },
    ],
  };
  read = async () => ({ body: sample });
  await panel.load();
  const brief = controls.reliabilityBrief;
  assert.match(
    brief.innerHTML,
    /more consistent on 0.3.12 than on earlier 0.3.x/,
  );
  assert.match(brief.innerHTML, /1 of 3 clocks on 0.3.12 has been quiet/);
  assert.match(
    brief.innerHTML,
    /50%[\s\S]*Earlier 0.3.x[\s\S]*24%[\s\S]*0.2.x[\s\S]*88%/,
  );
  assert.doesNotMatch(brief.innerHTML, /0.3.13/);
  assert.equal(rows.innerHTML, "");
  read = async () => ({
    body: { ...summary, clocks: [{ ...clock, blocks: 0, covered: 0 }] },
  });
  await panel.load();
  assert.match(brief.innerHTML, /Waiting for the first full half hour/);
  assert.doesNotMatch(brief.innerHTML, /0%/);
  read = async () => ({ body: summary });
  controls.reliabilityToggle.onclick();
  await new Promise((done) => setImmediate(done));
  assert(brief.hidden);
  assert(!controls.reliabilityDetails.hidden);
  assert.match(rows.innerHTML, /2 \/ 3/);
  assert.match(rows.innerHTML, /50%/);
  assert.match(rows.innerHTML, /7m 30s/);
  assert.match(rows.innerHTML, /1 open/);
  let resolve;
  read = () =>
    new Promise((done) => {
      resolve = done;
    });
  const stale = panel.load();
  read = async () => ({ body: upgrades });
  buttons[1].onclick();
  await new Promise((done) => setImmediate(done));
  resolve({ body: summary });
  await stale;
  assert.match(rows.innerHTML, /75\.0%.*50\.0%/);
  assert.match(rows.innerHTML, /-25 pp/);
  assert.match(controls.reliabilityStatus.textContent, /awaiting a full day/);
});
