"use strict";

const windowManager = (() => {
  const get = (id) => document.getElementById(id);
  const editor = get("windowEditor");
  const start = get("windowStart");
  const end = get("windowEnd");
  const save = get("saveWindow");
  const edit = get("editWindow");
  const cancel = get("cancelWindow");
  const notice = get("windowNotice");
  const endpoint = "/admin/api/maintenance-window";
  const options = {
    cache: "no-store",
    credentials: "same-origin",
    redirect: "error",
  };
  let snapshot,
    saving = false,
    request = 0;

  function localTime(time) {
    const [hour, minute] = time.split(":");
    return (
      (Number(hour) % 12 || 12) +
      ":" +
      minute +
      (Number(hour) < 12 ? " AM" : " PM")
    );
  }
  function rangeText(a, b) {
    return localTime(a) + " – " + localTime(b) + (a > b ? " (next day)" : "");
  }
  function eligible(c) {
    return c.confirmed + c.sent + c.waiting + c.unconfirmed + c.failed;
  }
  function display(result, message = "") {
    snapshot = result;
    const c = result.counts;
    const total = eligible(c);
    get("windowTime").textContent = rangeText(result.start, result.end);
    get("windowCount").textContent =
      c.confirmed + " of " + total + " confirmed";
    get("windowProgress").style.width =
      (total ? (100 * c.confirmed) / total : 0) + "%";
    get("windowPending").textContent =
      c.waiting +
      " awaiting check-in · " +
      (c.sent + c.unconfirmed) +
      " awaiting confirmation";
    get("windowExcluded").textContent =
      "Excluded · " +
      c.disabled +
      " updates off · " +
      c.custom +
      " custom schedules · " +
      c.unsupported +
      " unsupported or unknown";
    get("windowIssues").hidden = !c.failed;
    get("windowIssues").textContent = c.failed + " failed schedule changes";
    get("windowData").hidden = false;
    notice.textContent = message;
    notice.hidden = !message;
    edit.disabled = !result.csrf;
  }
  async function load() {
    if (editor.open || saving) return;
    const seq = ++request;
    edit.disabled = true;
    try {
      const response = await fetch(endpoint, {
        ...options,
        signal: AbortSignal.timeout(15000),
      });
      if (!response.ok) throw new Error();
      const result = await response.json();
      if (seq === request) display(result);
    } catch {
      if (seq !== request) return;
      get("windowData").hidden = true;
      notice.hidden = false;
      notice.textContent =
        "Schedule unavailable. Sign in as an administrator and refresh.";
    }
  }
  function preview() {
    const a = start.value,
      b = end.value;
    const valid =
      a && b && start.validity.valid && end.validity.valid && a !== b;
    save.disabled =
      saving || !valid || (a === snapshot.start && b === snapshot.end);
    get("windowPreview").textContent = valid
      ? rangeText(a, b) + " · " + eligible(snapshot.counts) + " eligible clocks"
      : "Choose different start and end times.";
  }
  edit.onclick = () => {
    start.value = snapshot.start;
    end.value = snapshot.end;
    preview();
    editor.showModal();
  };
  start.oninput = end.oninput = preview;
  cancel.onclick = () => editor.close();
  editor.oncancel = (event) => {
    if (saving) event.preventDefault();
  };
  save.onclick = async () => {
    if (saving || save.disabled) return;
    saving =
      cancel.disabled =
      save.disabled =
      start.disabled =
      end.disabled =
        true;
    save.textContent = "Saving…";
    try {
      const response = await fetch(endpoint, {
        ...options,
        method: "POST",
        signal: AbortSignal.timeout(15000),
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": snapshot.csrf,
        },
        body: JSON.stringify({
          start: start.value,
          end: end.value,
          revision: snapshot.revision,
        }),
      });
      if (!response.ok) throw new Error(String(response.status));
      display(
        await response.json(),
        "Saved. Clocks pick up the schedule at check-in.",
      );
      editor.close();
    } catch (error) {
      editor.close();
      edit.disabled = true;
      notice.hidden = false;
      notice.textContent =
        error.message === "409"
          ? "The schedule changed while you were editing. Refresh before trying again."
          : "Could not confirm the change. Refresh to check the saved schedule.";
    } finally {
      saving = cancel.disabled = start.disabled = end.disabled = false;
      save.textContent = "Save fleet default";
    }
  };
  return { load };
})();
