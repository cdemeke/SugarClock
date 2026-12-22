"use strict";
const $ = (id) => document.getElementById(id);
const esc = (value) =>
  String(value).replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const pct = (n, d) => (d ? Math.round((n / d) * 100) : 0);
const plural = (n, word) => n + " " + word + (n === 1 ? "" : "s");
const date = (d) =>
  new Date(d * 86400000).toLocaleDateString("en-US", {
    timeZone: "UTC",
    month: "short",
    day: "numeric",
  });
const clockId = (f) => "SC-" + String(f.id).padStart(3, "0");
const clockLink = (f) => `<a href="/admin/devices/${f.id}">${clockId(f)}</a>`;
const seriesColors = [
  "#109576",
  "#dfa038",
  "#8798af",
  "#cbd4e0",
  "#acb1bd",
  "#ac4646",
  "#747d8e",
];
const outcomes = {
  boot_validated: "Boot validated",
  installing: "Installing",
  deferred: "Deferred",
  targeted: "Pending",
  failed: "Failed",
  rolled_back: "Rolled back",
};
const online = (f) => f.state === 0;
const regions = new Intl.DisplayNames(["en"], { type: "region" });
const countryName = (c) => (c === "unknown" ? "Unknown" : regions.of(c));
const flag = (c) =>
  c === "unknown"
    ? ""
    : String.fromCodePoint(...Array.from(c, (x) => x.charCodeAt(0) + 127397));
const flagIcon = (c) =>
  `<span class="flag" aria-hidden="true">${flag(c)}</span>`;
let data,
  view = "overview",
  range = 30,
  showAll = false;
const signed = (n) => (n > 0 ? "+" + n : n < 0 ? "−" + Math.abs(n) : "0");
const delta = (n) =>
  `<span class="${n > 0 ? "positive" : n < 0 ? "negative" : ""}">${signed(n)}</span>`;
const dot = (color) => `<i class="dot" style="background:${color}"></i>`;
const bar = (p, color = "var(--blue)") =>
  `<div class="track"><i style="width:${p}%;background:${color}"></i></div>`;
const table = (head, body) =>
  `<table><thead><tr>${head.map((l) => `<th>${l}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table>`;
const icons = {
  registered: "M4 5h16v12H4z M8 20h8 M12 9v4l2 1",
  online:
    "M2 8a16 16 0 0 1 20 0 M5.5 12a10 10 0 0 1 13 0 M9 16a5 5 0 0 1 6 0 M12 20h.01",
  week: "M2 12h5l3-9 4 18 3-9h5",
  month: "M3 5h18v16H3z M7 3v4 M17 3v4 M3 10h18 M8 15h3",
  clock: "M21 12a9 9 0 1 1-9-9c3 0 6 1.5 8 4 M20 3v5h-5 M12 7v5l3 2",
};
const icon = (k) =>
  `<svg class="icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${icons[k]}"/></svg>`;
const metrics = {
  registered: "Registered",
  online: "Online now",
  week: "Active · 7 days",
  month: "Active · 30 days",
};
function groupBy(list, key) {
  const groups = new Map();
  for (const f of list) {
    const k = key(f);
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(f);
  }
  return [...groups].sort((a, b) => b[1].length - a[1].length);
}
function share(n, total) {
  const ratio = total ? (100 * n) / total : 0;
  return `<td class="share"><div class="flex">${bar(ratio)}<span>${ratio < 0.5 && ratio > 0 ? "&lt;1" : Math.round(ratio)}%</span></div></td>`;
}
function summary() {
  const { counts, days, utcDay, inventory, states } = data;
  $("metrics").innerHTML = Object.entries(metrics)
    .map(([k, label]) => {
      const old = days.get(utcDay - 7)?.[k];
      const note =
        k === "online"
          ? counts.registered
            ? pct(counts.online, counts.registered) + "% of registered"
            : "No registrations"
          : Number.isFinite(old)
            ? delta(counts[k] - old) + " vs. last week"
            : "";
      const v = [...days]
        .filter(([d, s]) => d > utcDay - 30 && Number.isFinite(s[k]))
        .sort((a, b) => a[0] - b[0]);
      const lo = Math.min(...v.map(([, s]) => s[k])),
        hi = Math.max(...v.map(([, s]) => s[k]));
      const points = v
        .map(
          ([d, s], i) =>
            `${i && d === v[i - 1][0] + 1 ? "L" : "M"}${(29 + d - utcDay) * 3} ${27 - (24 * (s[k] - lo)) / (hi - lo || 1)}`,
        )
        .join(" ");
      return `<button class="kpi" data-metric="${k}"><span class="flex">${icon(k)}${label}</span><span class="between"><strong>${counts[k]}</strong><svg class="spark" viewBox="0 0 90 30" aria-hidden="true"><path d="${points}" fill="none" stroke="${k === "online" ? "#109576" : "#5487e7"}" stroke-width="1.8"/></svg></span><small>${note}</small></button>`;
    })
    .join("");
  const labels = [
    "Last 10 min",
    "Over 10 min to 24 hr",
    "Over 1 to 30 days",
    "Over 30 days",
    "No check-in",
    "",
    "",
  ];
  const groups = states.map(
    (_, i) => inventory.filter((f) => f.state === i).length,
  );
  $("health").innerHTML =
    `<div class="head"><h2>Connection status</h2><button class="link" data-metric="registered">All clocks</button></div>
 <div class="split">${groups.map((n, i) => (n ? `<i style="flex:${n};background:${seriesColors[i]}"></i>` : "")).join("")}</div>
 ${groups.map((n, i) => (i >= 4 && !n ? "" : `<button class="line" data-state="${i}"><span class="flex">${dot(seriesColors[i])}${states[i]}</span><span class="muted">${labels[i]}</span><b>${n}</b><span class="muted">${pct(n, inventory.length)}%</span></button>`)).join("")}`;
}
function historyChart() {
  const { utcDay, days } = data,
    key = $("metric").value,
    svg = $("chart"),
    tip = $("tip");
  const w = svg.clientWidth || 620,
    l = 52,
    r = w - 22,
    first = utcDay - range + 1;
  const values = Array.from(
    { length: range },
    (_, i) => days.get(first + i)?.[key],
  );
  const valid = values.filter(Number.isFinite),
    step = Math.max(
      1,
      Math.ceil((Math.max(...valid) - Math.min(...valid)) / 4),
    );
  const base = Math.floor(Math.min(...valid) / step) * step;
  const x = (i) => l + ((r - l) * i) / (range - 1),
    y = (v) => 154 - ((v - base) * 28) / step;
  const start = values.findIndex(Number.isFinite),
    change = values.at(-1) - values[start];
  $("change").innerHTML =
    valid.length < 2
      ? "No earlier snapshots"
      : `<b>${values[start]} to ${values.at(-1)}</b> · ${delta(change)} since ${date(first + start)}`;
  svg.setAttribute("viewBox", `0 0 ${w} 187`);
  svg.setAttribute("aria-valuemin", 0);
  svg.setAttribute("aria-valuemax", range - 1);
  let grid = "";
  for (let i = 0; i <= 5; i++) {
    const n = base + i * step,
      t = y(n);
    grid += `<path d="M${l} ${t}H${r}" stroke="#e8edf4"/><text x="${l - 8}" y="${t + 4}" text-anchor="end">${n}</text>`;
  }
  const ticks = w < 410 ? 2 : w < 540 ? 4 : 5;
  for (let i = 0; i <= ticks; i++) {
    const d = Math.round(((range - 1) * i) / ticks);
    grid += `<text x="${x(d)}" y="180" text-anchor="middle">${date(first + d)}</text>`;
  }
  const points = values
    .map((v, i) =>
      Number.isFinite(v)
        ? `${Number.isFinite(values[i - 1]) ? "L" : "M"}${x(i)} ${y(v)}`
        : "",
    )
    .join(" ");
  svg.innerHTML =
    grid +
    `<path d="${points}" fill="none" stroke="var(--blue)" stroke-linejoin="round" stroke-width="2.5"/>` +
    values
      .map((v, i) =>
        Number.isFinite(v) &&
        (!Number.isFinite(values[i + 1]) || !Number.isFinite(values[i - 1]))
          ? `<circle cx="${x(i)}" cy="${y(v)}" r="4" fill="var(--blue)"/>`
          : "",
      )
      .join("") +
    '<path id="cursor" stroke="#72839a" stroke-dasharray="3 3"/>';
  let selected = range - 1;
  function inspect(i, show = true) {
    selected = Math.max(0, Math.min(range - 1, i));
    const d = first + selected,
      s = days.get(d);
    svg.setAttribute("aria-valuenow", selected);
    svg.setAttribute(
      "aria-valuetext",
      date(d) + ", " + (s?.[key] ?? "No snapshot"),
    );
    tip.hidden = !show;
    $("cursor").setAttribute("d", show ? `M${x(selected)} 10V154` : "");
    if (!show) return;
    tip.innerHTML =
      "<b>" +
      date(d) +
      "</b>" +
      (s
        ? Object.entries(metrics)
            .map(
              ([k, label]) =>
                `<div class="between">${k === "online" ? "Online" : label}<b>${Number.isFinite(s[k]) ? s[k] : "—"}</b></div>`,
            )
            .join("")
        : "<p>No snapshot</p>");
    tip.style.left =
      Math.max(
        0,
        x(selected) > w / 2
          ? x(selected) - 185
          : Math.min(w - 180, x(selected) + 10),
      ) + "px";
  }
  inspect(range - 1, false);
  svg.onpointermove = svg.onclick = (e) =>
    inspect(
      Math.round(
        ((e.clientX - svg.getBoundingClientRect().left - l) * (range - 1)) /
          (r - l),
      ),
    );
  svg.onpointerleave = svg.onblur = () => inspect(selected, false);
  svg.onkeydown = (e) => {
    const next = {
      ArrowLeft: selected - 1,
      ArrowRight: selected + 1,
      Home: 0,
      End: range - 1,
    }[e.key];
    if (Number.isInteger(next)) {
      e.preventDefault();
      inspect(next);
    }
  };
}
function breakdown(label, groups, total, kind) {
  return table(
    [label, "Clocks", "Share", "Online"],
    groups
      .map(([k, g]) => {
        const name =
          kind === "country" ? flagIcon(k) + esc(countryName(k)) : esc(k);
        const badge =
          kind === "version" && data.latest?.version === k
            ? '<span class="tag blue">Rollout</span>'
            : "";
        const connected = g.filter(online).length;
        return `<tr><td><button data-${kind}="${esc(k)}">${name}</button>${badge}</td><td><b>${g.length}</b></td>${share(g.length, total)}<td>${connected}${kind === "version" ? `<small class="rate"> (${pct(connected, g.length)}%)</small>` : ""}</td></tr>`;
      })
      .join(""),
  );
}
function versions() {
  const list = data.active(30),
    r = data.latest;
  $("versions").innerHTML =
    `<div class="head"><h2>Firmware versions</h2><button class="link" id="viewFirmware">View firmware</button></div>
 <p class="sub">${list.length} active in 30 days</p>
 ${breakdown(
   "Version",
   groupBy(list, (f) => f.version),
   list.length,
   "version",
 )}
 ${r ? `<div class="foot between"><span>${esc(r.version)} rollout${r.paused ? " · Paused" : ""}</span><b>${r.outcomes.boot_validated} of ${r.target_count} targets validated</b></div>` : ""}`;
}
const mapScale = [
  [0, "0", "#dce3ed"],
  [4, "1–4", "#a5c9fb"],
  [9, "5–9", "#6ca5ef"],
  [24, "10–24", "#3678d8"],
  [Infinity, "25+", "#1647a1"],
];
$("mapKey").innerHTML =
  "Clocks" +
  mapScale
    .map(
      ([, label, color]) =>
        `<span><i style="background:${color}"></i>${label}</span>`,
    )
    .join("");
for (const type of ["pointerover", "focusin", "pointerout", "focusout"]) {
  $("locations").addEventListener(type, (e) => {
    const target = e.target.closest("tr, path[data-country]");
    if (!target || target.contains(e.relatedTarget)) return;
    const code =
      target.dataset.country || target.querySelector("button")?.dataset.country;
    highlightCountry(type.endsWith("out") ? null : code);
  });
}
$("map").onkeydown = (e) => {
  const code = e.target.dataset.country;
  if (code && (e.key === "Enter" || e.key === " ")) {
    e.preventDefault();
    listCountry(code);
  }
};
function highlightCountry(code) {
  $("locations")
    .querySelectorAll(".highlight")
    .forEach((el) => el.classList.remove("highlight"));
  $("mapNote").hidden = !code;
  $("mapKey").hidden = !!code;
  if (!code) return;
  $("map")
    .querySelector(`[data-country="${code}"]`)
    ?.classList.add("highlight");
  const button = $("countryList").querySelector(`[data-country="${code}"]`);
  if (!button) return;
  const row = button.closest("tr");
  row.classList.add("highlight");
  $("mapNote").textContent =
    button.textContent +
    " · " +
    plural(+row.cells[1].textContent, "clock") +
    " · " +
    row.cells[3].textContent +
    " online";
}
const inWindow = (value) =>
  value
    ? data.active(value === "all" ? Infinity : Number(value))
    : data.inventory;
function countries() {
  const L = inWindow($("locationRange").value);
  const groups = groupBy(L, (f) => f.cc),
    byCode = new Map(groups);
  const n = groups.length - Number(byCode.has("unknown"));
  $("countryCount").textContent =
    `${L.length} clocks · ${n} ${n === 1 ? "country" : "countries"} · Approximate locations`;
  $("countryList").innerHTML = breakdown(
    "Country",
    groups,
    L.length,
    "country",
  );
  for (const path of $("map").children) {
    const code = path.dataset.iso,
      g = byCode.get(code);
    path.setAttribute(
      "fill",
      mapScale.find(([limit]) => (g?.length || 0) <= limit)[2],
    );
    if (!g) {
      for (const name of ["data-country", "tabindex", "role", "aria-label"])
        path.removeAttribute(name);
      continue;
    }
    path.dataset.country = code;
    path.setAttribute("tabindex", 0);
    path.setAttribute("role", "button");
    path.setAttribute(
      "aria-label",
      countryName(code) +
        ", " +
        plural(g.length, "clock") +
        ", " +
        g.filter(online).length +
        " online",
    );
  }
  highlightCountry(null);
}
const featureNames = {
  auto_cycle_enabled: "Auto cycle",
  companion_enabled: "Companion",
  notifications_enabled: "Notifications",
  sysmon_enabled: "System monitor",
  time_display_enabled: "Time display",
  weather_enabled: "Weather",
  auto_brightness: "Auto brightness",
  countdown_enabled: "Countdown",
  night_mode_enabled: "Night mode",
  stopwatch_enabled: "Stopwatch",
  timer_enabled: "Timer",
};
function featureStats() {
  const L = inWindow($("featureRange").value);
  const features = Object.entries(featureNames)
    .map(([key, name]) => ({
      name,
      enabled: L.filter((f) => f.features?.[key] === true).length,
      unknown: L.filter((f) => typeof f.features?.[key] !== "boolean").length,
    }))
    .sort((a, b) => b.enabled - a.enabled);
  $("features").innerHTML =
    `<p class="sub">Share of ${L.length} active clocks. ${L.filter((f) => !f.features).length} without settings.</p>` +
    table(
      ["Feature", "On", "Unknown", "Share"],
      features
        .slice(0, showAll ? features.length : 6)
        .map(
          (f) =>
            `<tr><td>${f.name}</td><td>${f.enabled}</td><td>${f.unknown}</td>${L.length ? share(f.enabled, L.length) : "<td>—</td>"}</tr>`,
        )
        .join(""),
    );
  $("expand").textContent = showAll
    ? "Show fewer"
    : "Show all " + features.length + " features";
  $("expand").setAttribute("aria-expanded", showAll);
}
function usage() {
  const L = data.active(30),
    cap = data.capacity;
  $("sources").innerHTML =
    '<h2>Data sources</h2><p class="sub">Clocks active in 30 days</p>' +
    breakdown(
      "Source",
      groupBy(L, (f) => f.source),
      L.length,
      "source",
    );
  $("capacity").innerHTML = cap?.ceiling
    ? `<div class="between"><h3>Registration capacity</h3><small>${Number(cap.records)} of ${Number(cap.ceiling)} used</small></div>${bar((100 * cap.records) / cap.ceiling, cap.warning ? "#b44f18" : "var(--blue)")}`
    : "";
  featureStats();
  // Current check-ins cannot reconstruct retention at a past anniversary.
  $("retention").innerHTML =
    '<h2>Active by registration age</h2><p class="sub">Checked in during the last 7 days, grouped by time since registration.</p>' +
    table(
      ["Registered", "Active", "Total", "Share"],
      [
        [0, 7, "Under 1 week"],
        [7, 14, "1–2 weeks"],
        [14, 28, "2–4 weeks"],
        [28, 56, "4–8 weeks"],
        [56, Infinity, "8+ weeks"],
      ]
        .map(([from, to, label]) => {
          const cohort = data.inventory.filter(
            (f) =>
              f.first &&
              data.now - f.first >= from * 86400 &&
              data.now - f.first < to * 86400,
          );
          const active = cohort.filter(
            (f) => f.state < 4 && f.age <= 7 * 86400,
          ).length;
          return `<tr><td>${label}</td><td>${active}</td><td>${cohort.length}</td>${cohort.length ? share(active, cohort.length) : "<td>—</td>"}</tr>`;
        })
        .join(""),
    );
}
const eventTime = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
  hour: "numeric",
  minute: "2-digit",
  timeZone: "UTC",
});
let eventLimit = 5;
function activity() {
  const events = data.events;
  const end = Math.min(events.length, eventLimit);
  $("events").innerHTML =
    events
      .slice(0, end)
      .map(({ at, f, text }) => {
        const when = new Date(at * 1000);
        return `<li><span class="event-action">${f ? clockLink(f) : "Removed clock"} ${esc(text)}</span><span class="place">${f ? flagIcon(f.cc) + esc(f.place) : ""}</span><time datetime="${when.toISOString()}">${eventTime.format(when)}</time></li>`;
      })
      .join("") || '<li class="empty">No activity recorded</li>';
  $("activityControls").hidden = events.length <= 5;
  $("moreEvents").hidden = end === events.length;
  $("lessEvents").hidden = end <= 5;
  $("activityCount").textContent = `${end} of ${events.length} events`;
}
$("moreEvents").onclick = () => {
  const n = eventLimit;
  eventLimit += 10;
  activity();
  $("events").children[n]?.querySelector("a")?.focus({ preventScroll: true });
};
$("lessEvents").onclick = () => {
  eventLimit = 5;
  activity();
  $("moreEvents").focus({ preventScroll: true });
  $("recent").scrollIntoView({ block: "nearest" });
};
function firmware() {
  const r = data.latest;
  const palette = [
    "#265fd2",
    "#639ee7",
    "#dfa038",
    "#aebbcf",
    "#cc5146",
    "#993642",
  ];
  $("roll").innerHTML = r
    ? `<div class="head"><h2>Stable rollout · ${esc(r.version)}${r.paused ? " · Paused" : ""}</h2><a href="/admin/releases">Releases</a></div>
 <p class="sub">${Number(r.percentage)}% target · Stage since ${date(Math.floor(r.stage_changed_at / 86400))} UTC</p>
 <h3>${r.outcomes.boot_validated} of ${r.target_count} targeted clocks confirmed a successful boot</h3>
 <div class="split">${Object.keys(outcomes)
   .map((key, i) =>
     r.outcomes[key]
       ? `<i style="flex:${Number(r.outcomes[key])};background:${palette[i]}"></i>`
       : "",
   )
   .join("")}</div>
 <div class="legend">${Object.entries(outcomes)
   .map(
     ([key, label], i) =>
       `<button class="flex" data-roll="${key}">${dot(palette[i])}${label} <b>${r.outcomes[key]}</b></button>`,
   )
   .join("")}</div>
 <p class="sub">${r.outcomes.waiting_for_contact} of ${r.outcomes.targeted} pending clocks awaiting contact.</p>`
    : "<h2>No current stable rollout</h2>";
  $("adoption").innerHTML =
    '<h2>Stable rollout history</h2><p class="sub">Successful boot confirmations among targeted clocks. Includes past rollouts.</p>' +
    table(
      ["Version", "Started", "Validated", "Share"],
      data.stable
        .map(
          (s) =>
            `<tr><td>${esc(s.version)}</td><td>${date(Math.floor(s.created_at / 86400))}</td><td>${s.outcomes.boot_validated} / ${s.target_count}</td>${s.target_count ? share(s.outcomes.boot_validated, s.target_count) : "<td>—</td>"}</tr>`,
        )
        .join(""),
    );
  $("quality").innerHTML =
    '<h2>Connectivity by version</h2><p class="sub">Last check-in for clocks active in 30 days</p>' +
    table(
      ["Version", "Online", "Delayed", "Quiet", "Online %"],
      groupBy(data.active(30), (f) => f.version)
        .map(
          ([k, g]) =>
            `<tr><td><button data-version="${esc(k)}">${esc(k)}</button></td>${[0, 1, 2].map((i) => `<td>${g.filter((f) => f.state === i).length}</td>`).join("")}<td><b>${pct(g.filter(online).length, g.length)}%</b></td></tr>`,
        )
        .join(""),
    ) +
    '<p class="sub">Online within 10 minutes. Delayed up to 24 hours. Quiet for longer than a day.</p>';
}
function last(f) {
  if (!Number.isFinite(f.age)) return "Never";
  if (f.age < 60) return "Just now";
  if (f.age < 3600) return Math.floor(f.age / 60) + " min ago";
  if (f.age < 86400) return Math.floor(f.age / 3600) + " hr ago";
  return plural(Math.floor(f.age / 86400), "day") + " ago";
}
const filterFields = [
  "connection",
  "country",
  "version",
  "windowDays",
  "query",
];
const pageSize = 25;
let pageNo = 1,
  sourceFilter = "",
  rolloutFilter = "";
function setOptions(id, label, entries) {
  $(id).replaceChildren(
    new Option(label, ""),
    ...entries.map(([key, text]) => new Option(text, key)),
  );
}
function populateFilters() {
  setOptions(
    "connection",
    "All statuses",
    data.states.map((label, i) => [i, label]),
  );
  const codes = [...new Set(data.inventory.map((f) => f.cc))];
  setOptions(
    "country",
    "All countries",
    codes
      .sort((a, b) => countryName(a).localeCompare(countryName(b)))
      .map((c) => [c, flag(c) + " " + countryName(c)]),
  );
  const versions = [...new Set(data.inventory.map((f) => f.version))];
  setOptions(
    "version",
    "All versions",
    versions
      .sort((a, b) => b.localeCompare(a, "en", { numeric: true }))
      .map((v) => [v, v]),
  );
}
function currentFilters() {
  const params = new URLSearchParams();
  for (const field of filterFields)
    if ($(field).value) params.set(field, $(field).value);
  if (sourceFilter) params.set("source", sourceFilter);
  if (rolloutFilter) params.set("roll", rolloutFilter);
  if (pageNo > 1) params.set("page", pageNo);
  return params;
}
function routeURL(page, params) {
  return "#" + page + (params.size ? "?" + params : "");
}
function saveRoute() {
  const params = view === "clocks" ? currentFilters() : new URLSearchParams();
  const hash = routeURL(view, params);
  if (location.hash !== hash) history.replaceState(null, "", hash);
}
function navigate(target, filters = {}) {
  saveRoute();
  const url = routeURL(target, new URLSearchParams(filters));
  if (url !== location.hash) history.pushState(null, "", url);
  openRoute();
  window.scrollTo(0, 0);
  $("title").focus({ preventScroll: true });
}
const pages = {
  overview: ["home", "overviewPanel", "Fleet overview"],
  clocks: ["devices", "registry", "Registered clocks"],
  firmware: ["firmwareLink", "fwPanel", "Firmware"],
};
function openRoute() {
  const [target, params] = location.hash.slice(1).split("?");
  const p = new URLSearchParams(params);
  view = Object.hasOwn(pages, target) ? target : "overview";
  if (!data) return;
  for (const [key, [id, panel, title]] of Object.entries(pages)) {
    $(panel).hidden = key !== view;
    if (key === view) {
      $(id).setAttribute("aria-current", "page");
      $("title").textContent = title;
      document.title = title + " · SugarClock Fleet";
    } else $(id).removeAttribute("aria-current");
  }
  if (view === "clocks") {
    for (const field of filterFields) {
      $(field).value = p.get(field) || "";
      if ($(field).selectedIndex === -1) $(field).selectedIndex = 0;
    }
    sourceFilter = data.inventory.some((f) => f.source === p.get("source"))
      ? p.get("source")
      : "";
    rolloutFilter = Object.hasOwn(outcomes, p.get("roll")) ? p.get("roll") : "";
    pageNo = Math.max(1, parseInt(p.get("page"), 10) || 1);
  }
  render();
}
window.addEventListener("popstate", openRoute);
for (const [viewName, [id]] of Object.entries(pages)) {
  $(id).onclick = (e) => {
    if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    navigate(viewName);
  };
}
function renderRegistry() {
  const q = $("query").value.trim().toLowerCase();
  const status = $("connection").value,
    country = $("country").value,
    version = $("version").value;
  const invited = new Set(
    data.latest?.targets
      .filter((t) => t.status === rolloutFilter)
      .map((t) => t.device_id),
  );
  const rows = inWindow($("windowDays").value)
    .filter((f) => {
      if (status && f.state !== Number(status)) return false;
      if (country && f.cc !== country) return false;
      if (version && f.version !== version) return false;
      if (sourceFilter && f.source !== sourceFilter) return false;
      if (rolloutFilter && !invited.has(f.id)) return false;
      return (
        !q ||
        [
          clockId(f),
          f.name,
          f.place,
          f.cc,
          countryName(f.cc),
          f.version,
          data.states[f.state],
          f.source,
        ]
          .join(" ")
          .toLowerCase()
          .includes(q)
      );
    })
    .sort((a, b) => a.age - b.age || a.id - b.id);
  const total = rows.length,
    pages = Math.ceil(total / pageSize);
  pageNo = Math.min(pageNo, Math.max(1, pages));
  const start = (pageNo - 1) * pageSize;
  const subset = rows.slice(start, start + pageSize);
  const description = [
    sourceFilter,
    rolloutFilter &&
      (data.latest
        ? data.latest.version + " rollout · " + outcomes[rolloutFilter]
        : "No active rollout"),
  ].filter(Boolean);
  $("resultCount").textContent = [
    ...description,
    total
      ? `${start + 1}–${start + subset.length} of ${plural(total, "clock")}`
      : "0 clocks",
  ].join(" · ");
  $("clear").hidden =
    !sourceFilter &&
    !rolloutFilter &&
    !filterFields.some((field) => $(field).value);
  $("details").innerHTML = total
    ? `<table><thead><tr><th>Clock</th><th>Status</th><th>Location</th><th>Firmware</th><th class="sourceCol">Data source</th><th>Last seen</th></tr></thead>
<tbody>${subset
        .map(
          (f) => `<tr>
 <td>${clockLink(f)} ${esc(f.name)}</td>
 <td><span class="state">${dot(seriesColors[f.state])}${data.states[f.state]}</span></td>
 <td>${flagIcon(f.cc)}${esc(f.place)}</td>
 <td>${esc(f.version)}</td><td class="sourceCol">${esc(f.source)}</td>
 <td>${last(f)}</td></tr>`,
        )
        .join("")}</tbody></table>`
    : '<p class="empty">No matching clocks</p>';
  $("pageNumber").textContent = `Page ${pageNo} of ${pages}`;
  $("pager").hidden = pages < 2;
  $("previous").disabled = pageNo === 1;
  $("next").disabled = pageNo >= pages;
}
function updateList(number = 1) {
  pageNo = number;
  renderRegistry();
  saveRoute();
}
for (const field of filterFields) {
  $(field)[field === "query" ? "oninput" : "onchange"] = () => updateList();
}
$("clear").onclick = () => {
  for (const field of filterFields) $(field).value = "";
  sourceFilter = rolloutFilter = "";
  updateList();
  $("query").focus();
};
for (const [id, step] of [
  ["previous", -1],
  ["next", 1],
]) {
  $(id).onclick = () => {
    updateList(pageNo + step);
    window.scrollTo(0, 0);
  };
}
function listCountry(country) {
  const days = $("locationRange").value;
  navigate("clocks", {
    country,
    windowDays: days,
  });
}
document.addEventListener("click", (e) => {
  const el =
    e.target.closest("button,[data-country]") ||
    e.target.closest("tr")?.querySelector("button");
  if (!el) return;
  const d = el.dataset;
  if (el.id === "viewFirmware") navigate("firmware");
  else if (d.metric) {
    const metrics = {
      registered: {},
      online: { connection: 0 },
      week: { windowDays: 7 },
      month: { windowDays: 30 },
    };
    navigate("clocks", metrics[d.metric]);
  } else if (d.state !== undefined) navigate("clocks", { connection: d.state });
  else if (d.country) listCountry(d.country);
  else if (d.version !== undefined)
    navigate("clocks", { version: d.version, windowDays: 30 });
  else if (d.source) navigate("clocks", { source: d.source, windowDays: 30 });
  else if (d.roll !== undefined) navigate("clocks", { roll: d.roll });
});
function render() {
  if (view === "clocks") return renderRegistry();
  if (view === "firmware") return firmware();
  for (const button of $("range").children)
    button.setAttribute("aria-pressed", Number(button.dataset.range) === range);
  summary();
  historyChart();
  countries();
  versions();
  usage();
  activity();
}
$("range").innerHTML = [7, 30, 90]
  .map((n) => `<button data-range="${n}">${n}D</button>`)
  .join("");
$("range").onclick = (e) => {
  if (!e.target.dataset.range) return;
  range = Number(e.target.dataset.range);
  for (const b of $("range").children)
    b.setAttribute("aria-pressed", b === e.target);
  historyChart();
};
$("metric").onchange = historyChart;
for (const id of ["locationRange", "featureRange"])
  $(id).innerHTML =
    '<option value="7">7 days</option><option value="30" selected>30 days</option><option value="90">90 days</option><option value="all">All time</option>';
$("locationRange").onchange = countries;
$("featureRange").onchange = featureStats;
$("expand").onclick = () => {
  showAll = !showAll;
  featureStats();
};
window.addEventListener("resize", () => {
  if (data && view === "overview") historyChart();
});

async function read(name) {
  const response = await fetch("/admin/api/" + name, {
    cache: "no-store",
    credentials: "same-origin",
    redirect: "error",
    signal: AbortSignal.timeout(25000),
  });
  if (!response.ok) throw new Error(String(response.status));
  return {
    body: await response.json(),
    timestamp: Date.parse(response.headers.get("Date")),
  };
}
async function refresh() {
  const main = document.querySelector("main"),
    header = document.querySelector("header");
  $("refresh").disabled = $("retry").disabled = true;
  try {
    const [overview, devices, rollouts] = await Promise.all([
      read("overview"),
      read("devices"),
      read("rollouts"),
    ]);
    const now = Math.floor((devices.timestamp || Date.now()) / 1000);
    data = buildReport(
      overview.body,
      devices.body.devices,
      rollouts.body.rollouts,
      now,
    );
    $("asOf").textContent =
      "Updated " + new Date(now * 1000).toLocaleTimeString();
    populateFilters();
    main.hidden = header.hidden = false;
    $("message").hidden = true;
    openRoute();
  } catch (error) {
    const auth = error.message === "401" || error.message === "403";
    data = null;
    main.hidden = header.hidden = true;
    $("message").hidden = $("retry").hidden = false;
    $("login").hidden = !auth;
    $("loading").textContent = auth
      ? "Sign in with your Fleet administrator account, then return here and retry."
      : "Could not load Fleet reports. Check the connection and retry.";
  } finally {
    $("refresh").disabled = $("retry").disabled = false;
  }
}
$("refresh").onclick = $("retry").onclick = refresh;
window.addEventListener("pageshow", (e) => {
  if (e.persisted) location.reload();
});
refresh();
