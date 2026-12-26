import assert from "node:assert/strict";
import test from "node:test";
import { Simulation } from "../tools/clock-simulator/simulation.mjs";

// Count full canvas passes without requiring a browser or native canvas package.
globalThis.HTMLElement = class {
  attachShadow() {
    const canvas = new EventTarget();
    const attributes = new Map();
    const ctx = {
      paints: 0,
      save() {
        this.savedStyle = this.fillStyle;
      },
      restore() {
        this.fillStyle = this.savedStyle;
      },
      createRadialGradient() {
        return { addColorStop() {} };
      },
      fillRect(x, y, width, height) {
        if (width === canvas.width && height === canvas.height) this.paints++;
      },
      beginPath() {},
      roundRect() {},
      fill() {},
    };
    Object.assign(canvas, {
      width: 1280,
      height: 320,
      getContext: () => ctx,
      getAttribute: (key) => attributes.get(key),
      setAttribute: (key, value) => attributes.set(key, value),
    });
    this.shadowRoot = {
      querySelector: () => canvas,
      querySelectorAll: () => [],
    };
    return this.shadowRoot;
  }
};
globalThis.customElements = { define() {} };
const { VirtualSugarClock } = await import(
  "../tools/clock-simulator/virtual-sugar-clock.js"
);

test("skip unchanged paints, keeping fades and labels live", (t) => {
  let now = 0;
  t.mock.method(Date, "now", () => now);
  const sim = new Simulation(() => now);
  const clock = new VirtualSugarClock();
  for (let i = 0; i < 600; i++) {
    now = Math.floor((i * 1000) / 60);
    clock.state = sim.snapshot();
  }
  assert.equal(clock.ctx.paints, 15);
  sim.update("glucose", { age: 8 });
  clock.state = sim.snapshot();
  assert.equal(clock.ctx.paints, 15);
  assert.match(clock.canvas.getAttribute("aria-label"), /8 minutes old/);

  sim.button("middle");
  clock.state = sim.snapshot();
  assert.equal(clock.ctx.paints, 16);
  sim.update("glucose", { trend: "up" });
  clock.state = sim.snapshot();
  assert.equal(clock.ctx.paints, 17);
  sim.preset("high");
  clock.state = sim.snapshot();
  now += 230;
  clock.state = sim.snapshot();
  assert.equal(clock.ctx.paints, 19);
});

test("observe animated pixels, canvas resets and context restoration", (t) => {
  let now = 0;
  t.mock.method(Date, "now", () => now);
  const sim = new Simulation(() => now);
  sim.selectMode("time");
  const clock = new VirtualSugarClock();
  clock.state = sim.snapshot();
  for (const ms of [230, 499, 500, 501]) {
    now = ms;
    clock.draw();
  }
  assert.equal(clock.ctx.paints, 3);

  clock.ctx.fillStyle = "#000000"; // Default after reset, including width = width.
  clock.draw();
  assert.equal(clock.ctx.paints, 4);
  clock.canvas.width = 640;
  clock.draw();
  assert.equal(clock.ctx.paints, 5);
  clock.canvas.dispatchEvent(new Event("contextrestored"));
  assert.equal(clock.ctx.paints, 6);
  clock.draw();
  assert.equal(clock.ctx.paints, 6);
});
