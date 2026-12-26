import assert from "node:assert/strict";
import test from "node:test";

test("studio skips unchanged control writes while the simulation keeps ticking", async (t) => {
  let now = 0,
    frame;
  t.mock.method(performance, "now", () => now);
  t.mock.method(Date, "now", () => 1_800_000_000_000 + now);
  // Count reflected attribute and label writes, leaving clock state assignments live.
  const writes = [];
  const elements = new Map();
  function element(id) {
    if (!elements.has(id)) {
      const el = Object.assign(new EventTarget(), {
        dataset: {},
        classList: { toggle() {} },
        insertAdjacentHTML() {},
        replaceChildren() {},
        append() {},
        toggleAttribute(name, force) {
          if (Boolean(this[name]) !== force) this[name] = force;
        },
      });
      for (const key of [
        "hidden",
        "disabled",
        "checked",
        "value",
        "textContent",
      ]) {
        let value = key === "value" || key === "textContent" ? "" : false;
        Object.defineProperty(el, key, {
          get: () => value,
          set(next) {
            writes.push(`${id}.${key}`);
            value = next;
          },
        });
      }
      elements.set(id, el);
    }
    return elements.get(id);
  }
  const panels = ["glucose pet", "pet", "stopwatch"].map((panel) => {
    const el = element("panel-" + panel);
    el.dataset.panel = panel;
    return el;
  });
  globalThis.document = Object.assign(new EventTarget(), {
    body: element("body"),
    getElementById: element,
    createElement: () => ({ append() {} }),
    querySelectorAll: (selector) => (selector === "[data-panel]" ? panels : []),
  });
  globalThis.HTMLElement = class {};
  globalThis.customElements = { define() {} };
  globalThis.requestAnimationFrame = (callback) => {
    frame = callback;
  };
  await import("../tools/clock-simulator/studio.js");

  function advance(ms) {
    now += ms;
    writes.length = 0;
    frame();
    return writes;
  }
  function select(mode) {
    element("mode").value = mode;
    element("mode").dispatchEvent(new Event("change"));
    advance(0);
  }
  function button(target, name, kind) {
    target.dispatchEvent(
      new CustomEvent("clock-button", { detail: { name, kind } }),
    );
  }
  const device = element("main-device");
  const initial = device.state;
  assert.deepEqual(
    panels.map((p) => p.hidden),
    [false, true, true],
  );
  assert.equal(element("compare").disabled, true);
  assert.deepEqual(advance(500), []);
  assert.ok(device.state.event.remainingMs < initial.event.remainingMs);
  assert.deepEqual(advance(500), ["event-info.textContent"]);

  select("pet");
  assert.equal(element("compare").disabled, false);
  assert.deepEqual(
    panels.map((p) => p.hidden),
    [false, false, true],
  );
  element("compare").checked = true;
  advance(40);
  assert.equal(device.hidden, true);
  assert.equal(element("comparison-grid").hidden, false);
  assert.deepEqual(advance(40), []);
  button(element("comparison-grid"), "middle", "double");
  advance(10);
  assert.equal(device.hidden, false);
  assert.equal(element("appearance").disabled, false);
  assert.equal(device.state.mode, "ip");
  assert.equal(element("mode").value, "pet");
  advance(6000);
  assert.equal(device.hidden, true);
  assert.equal(element("appearance").disabled, true);

  select("stopwatch");
  assert.equal(device.hidden, false);
  button(device, "right", "short");
  assert.deepEqual(advance(20), ["stopwatch-info.textContent"]);
  assert.equal(element("stopwatch-info").textContent, "0.02 seconds · Running");
  assert.deepEqual(advance(1), []);
});
