"use strict";

const reliabilityPanel = (() => {
  let mode = "summary",
    selected = null,
    request = 0;
  const total = (rows, key) => rows.reduce((n, row) => n + row[key], 0);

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
    $("reliabilityStatus").textContent = "Loading check-in history…";
    try {
      const { body } = await read(
        "reliability?minutes=" + minutes.value + "&mode=" + mode,
      );
      if (ticket !== request) return;
      if (mode === "summary") summary(body);
      else upgrades(body);
    } catch {
      if (ticket !== request) return;
      $("reliabilityStatus").textContent =
        "Check-in history unavailable. Refresh to retry.";
    }
  }
  return { load };
})();
