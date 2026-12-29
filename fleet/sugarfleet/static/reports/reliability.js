"use strict";

const reliabilityPanel = (() => {
  let mode = "summary",
    selected = null,
    request = 0;
  const total = (rows, key) => rows.reduce((n, row) => n + row[key], 0);

  // Compare the release being rolled out, even if a newer candidate is testing.
  function brief({ clocks, now, since }) {
    const panel = $("reliabilityBrief");
    if (!clocks.length) {
      panel.textContent = "No clocks checked in during the past seven days.";
      return;
    }
    const compare = (a, b) => a.localeCompare(b, "en", { numeric: true });
    const version =
      data.latest?.version ??
      clocks
        .map((c) => c.version)
        .sort(compare)
        .pop();
    const family = (v) => v.split(".").slice(0, 2).join(".") + ".x";
    const current = clocks.filter((c) => c.version === version);
    const older = clocks.filter((c) => compare(c.version, version) < 0);
    const peers = older.filter((c) => family(c.version) === family(version));
    const rest = older.filter((c) => family(c.version) !== family(version));
    const families = new Set(rest.map((c) => family(c.version)));
    const groups = [
      [version, current],
      ["Earlier " + family(version), peers],
      [families.size === 1 ? family(rest[0].version) : "Older releases", rest],
    ].filter(([, group]) => group.length);

    const scores = groups.map(([label, group]) => {
      const blocks = total(group, "blocks");
      return {
        label,
        count: group.length,
        score: blocks
          ? Math.round((100 * total(group, "covered")) / blocks)
          : null,
      };
    });
    if (!current.length) {
      panel.textContent =
        "No clocks on " +
        version +
        " have checked in during the past seven days.";
      return;
    }
    const [latest, baseline] = scores;
    let takeaway;
    if (latest.score === null) {
      takeaway = `Waiting for the first full half hour on ${version}.`;
    } else if (baseline?.score == null) {
      takeaway = `Clocks on ${version} reported in ${latest.score}% of half-hour periods.`;
    } else {
      const other = baseline.label.toLowerCase();
      const trend = latest.score > baseline.score ? "more" : "less";
      takeaway =
        latest.score === baseline.score
          ? `Check-ins were equally consistent on ${version} and ${other}.`
          : `Check-ins were ${trend} consistent on ${version} than on ${other}.`;
    }
    const quiet = current.filter((c) => c.ongoing).length;
    const activity = quiet
      ? `${quiet} of ${current.length} clocks on ${version} ${quiet === 1 ? "has" : "have"} been quiet for 30+ minutes.`
      : `${current.length === 1 ? "The clock" : "All " + current.length + " clocks"} on ${version} checked in within 30 minutes.`;
    const minutes = Math.floor((now - since) / 60);
    const period =
      minutes >= 1440
        ? "Last 24 hours"
        : "Last " +
          (minutes >= 60 ? Math.floor(minutes / 60) + "h " : "") +
          (minutes % 60) +
          "m";
    panel.innerHTML = `<div class="reliabilityOverview">
      <div>
        <h3>${esc(takeaway)}</h3>
        <p>${esc(activity)}</p>
        <button class="link" id="reliabilityClocks">View ${esc(version)} clocks</button>
      </div>
      <div>
        <p class="muted">Half-hour periods with a check-in · ${period}</p>
        ${scores
          .map(
            ({ label, count, score }, i) => `<div class="reliabilityBar">
          <span>${esc(label)} <small>(${count})</small></span>
          ${bar(score ?? 0, i === 0 ? "var(--blue)" : "#98a9bd")}
          <strong>${score === null ? "—" : score + "%"}</strong>
        </div>`,
          )
          .join("")}
      </div>
    </div>`;
    $("reliabilityClocks").onclick = () => {
      selected = version;
      mode = "summary";
      $("reliabilityMinutes").value = "30";
      toggleDetails(true);
      $("reliabilityToggle").focus();
    };
  }

  function toggleDetails(expanded) {
    $("reliabilityDetails").hidden = !expanded;
    $("reliabilityBrief").hidden = expanded;
    $("reliabilityToggle").setAttribute("aria-expanded", expanded);
    $("reliabilityToggle").textContent = expanded
      ? "Back to summary"
      : "View details";
    load();
  }

  function typical(clocks) {
    const values = clocks
      .map((c) => c.typical_seconds)
      .filter(Number.isFinite)
      .sort((a, b) => a - b);
    if (!values.length) return "—";
    const mid = Math.floor(values.length / 2);
    const seconds = Math.round(
      (values[mid] + values[values.length - 1 - mid]) / 2,
    );
    if (seconds < 60) return seconds + "s";
    if (seconds >= 3600) return (seconds / 3600).toFixed(1) + "h";
    return (
      Math.floor(seconds / 60) +
      "m" +
      (seconds % 60 ? " " + (seconds % 60) + "s" : "")
    );
  }

  function metrics(clocks) {
    const blocks = total(clocks, "blocks");
    const closed = clocks.some((c) => c.restarts !== null);
    const gaps = total(clocks, "long_gaps");
    const open = clocks.filter((c) => c.ongoing).length;
    return `${blocks ? share(total(clocks, "covered"), blocks) : "<td>—</td>"}
      <td>${total(clocks, "checkins").toLocaleString()}</td>
      <td>${typical(clocks)}</td>
      <td>${closed || gaps ? gaps : "—"}${open ? " <small>(" + open + " open)</small>" : ""}</td>
      <td>${closed ? total(clocks, "restarts") : "—"}</td>`;
  }

  function summary(report) {
    const { clocks, now, since, minutes } = report;
    const elapsed = Math.floor((now - since) / 60);
    const duration =
      elapsed >= 1440
        ? "Last 24 hours"
        : "Collecting · " +
          (elapsed >= 60 ? Math.floor(elapsed / 60) + "h " : "") +
          (elapsed % 60) +
          "m of 24h";
    const status = $("reliabilityStatus");
    const rows = $("reliabilityRows");
    if (!clocks.length) {
      status.textContent =
        "No eligible clocks checked in during the past seven days.";
      return;
    }
    const checkins = total(clocks, "checkins");
    status.textContent =
      duration +
      " · " +
      checkins.toLocaleString() +
      (checkins === 1 ? " check-in" : " check-ins") +
      " · " +
      (elapsed < minutes
        ? "Coverage appears after the first " + minutes + " minutes."
        : "Coverage counts " + minutes + "-minute intervals with a check-in.");
    const headers = [
      "Coverage",
      "Check-ins",
      "Typical interval",
      "Gaps ≥30m",
      "Possible restarts",
    ];
    const selectedClocks = clocks.filter((c) => c.version === selected);
    if (selectedClocks.length) {
      rows.innerHTML =
        `<div class="between"><h3>${esc(selected)} · ${plural(selectedClocks.length, "clock")}</h3><button class="link" data-back>All versions</button></div>` +
        table(
          ["Clock", "Last seen", ...headers],
          selectedClocks
            .sort((a, b) => a.last - b.last)
            .map(
              (c) =>
                `<tr><td>${clockLink(c)}</td><td>${last({ age: now - c.last })}</td>${metrics([c])}</tr>`,
            )
            .join(""),
        );
    } else {
      selected = null;
      rows.innerHTML = table(
        ["Version", "Online / clocks", ...headers],
        groupBy(clocks, (c) => c.version)
          .sort(([a], [b]) => b.localeCompare(a, "en", { numeric: true }))
          .map(
            ([
              version,
              group,
            ]) => `<tr><td><button data-build="${esc(version)}">${esc(version)}</button></td>
            <td>${group.filter((c) => now - c.last <= 600).length} / ${group.length}</td>${metrics(group)}</tr>`,
          )
          .join(""),
      );
    }
    rows.scrollTop = rows.scrollLeft = 0;
    rows.onclick = (e) => {
      const button =
        e.target.closest("button") ||
        e.target.closest("tr")?.querySelector("button");
      if (!button) return;
      const prior = selected;
      selected = button.dataset.build ?? null;
      summary(report);
      const focus =
        rows.querySelector("[data-back]") ||
        [...rows.querySelectorAll("[data-build]")].find(
          (b) => b.dataset.build === prior,
        );
      focus?.focus({ preventScroll: true });
    };
  }

  function upgrades({ pairs, pending, insufficient, blocks }) {
    const notes = [
      pairs.length
        ? "24-hour coverage for the same clocks on each version"
        : "Collecting history · Comparisons need 24 hours before and after an observed upgrade.",
    ];
    if (pending)
      notes.push(
        plural(pending, "clock") + " awaiting a full day after upgrade",
      );
    if (insufficient)
      notes.push(plural(insufficient, "clock") + " without a full baseline");
    $("reliabilityStatus").textContent = notes.join(" · ");
    if (!pairs.length) return;
    $("reliabilityRows").innerHTML = table(
      ["Upgrade", "Clocks", "Before", "After", "Change"],
      groupBy(pairs, (p) => p.previous + " → " + p.version)
        .map(([versions, group]) => {
          const possible = blocks * group.length;
          const before = (100 * total(group, "before")) / possible;
          const after = (100 * total(group, "after")) / possible;
          return `<tr><td>${esc(versions)}</td><td>${group.length}</td><td>${before.toFixed(1)}%</td><td>${after.toFixed(1)}%</td>
          <td>${delta(Number((after - before).toFixed(1)))} pp</td></tr>`;
        })
        .join(""),
    );
  }

  async function load() {
    const ticket = ++request;
    const collapsed = $("reliabilityDetails").hidden;
    $("reliabilityToggle").onclick = () => {
      selected = null;
      mode = "summary";
      $("reliabilityMinutes").value = "30";
      toggleDetails(collapsed);
    };
    const rows = $("reliabilityRows");
    const minutes = $("reliabilityMinutes");
    const buttons = $("reliabilityMode");
    minutes.onchange = load;
    for (const button of buttons.children) {
      button.setAttribute("aria-pressed", button.dataset.mode === mode);
      button.onclick = () => {
        selected = null;
        mode = button.dataset.mode;
        load();
      };
    }
    rows.onclick = null;
    rows.replaceChildren();
    const status = $(collapsed ? "reliabilityBrief" : "reliabilityStatus");
    status.textContent = "Loading check-in history…";
    try {
      const { body } = await read(
        collapsed
          ? "reliability?minutes=30&mode=summary"
          : "reliability?minutes=" + minutes.value + "&mode=" + mode,
      );
      if (ticket !== request) return;
      if (collapsed) brief(body);
      else if (mode === "summary") summary(body);
      else upgrades(body);
    } catch {
      if (ticket !== request) return;
      status.textContent = "Check-in history unavailable. Refresh to retry.";
    }
  }
  return { load };
})();
