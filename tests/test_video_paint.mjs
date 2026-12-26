import assert from "node:assert/strict";
import test from "node:test";
import { Simulation } from "../tools/clock-simulator/simulation.mjs";
import { renderFrame } from "../tools/clock-simulator/pixel-renderer.js";

// Record canvas operations without requiring a browser or native canvas package.
globalThis.HTMLElement = class {
  attachShadow() {
    const canvas = new EventTarget();
    const attributes = new Map();
    const ctx = {
      paints: 0,
      fullPaints: 0,
      gradients: 0,
      rects: [],
      globalAlpha: 1,
      globalCompositeOperation: "source-over",
      getTransform: () => ({ isIdentity: true }),
      save() {
        this.paints++;
        this.savedStyle = this.fillStyle;
        this.savedAlpha = this.globalAlpha;
      },
      restore() {
        this.fillStyle = this.savedStyle;
        this.globalAlpha = this.savedAlpha;
      },
      createRadialGradient() {
        this.gradients++;
        return { addColorStop() {} };
      },
      fillRect(x, y, width, height) {
        if (width === canvas.width && height === canvas.height) this.fullPaints++;
        this.rects.push([x, y, width, height, this.fillStyle, this.globalAlpha]);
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
  assert.equal(clock.ctx.fullPaints, 16);
  sim.preset("high");
  clock.state = sim.snapshot();
  now += 230;
  clock.state = sim.snapshot();
  assert.equal(clock.ctx.paints, 19);
  assert.equal(clock.ctx.fullPaints, 18);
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
  assert.equal(clock.ctx.fullPaints, 2);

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
  assert.equal(clock.ctx.fullPaints, 5);
});

test("repaint only changed LEDs, erasing old colors at full opacity", () => {
  const clock = new VirtualSugarClock();
  const { ctx } = clock;
  const frame = Array(256).fill(null);
  frame[0] = frame[1] = frame[31] = "#ff0000";
  clock.paint(frame, 0.5);
  ctx.rects.length = 0;
  ctx.gradients = 0;

  frame[0] = "#00ff00";
  frame[31] = null;
  frame[255] = "#0000ff";
  clock.paint(frame, 0.5);
  clock.paint(frame.slice(), 0.5);
  assert.equal(ctx.fullPaints, 1);
  assert.equal(ctx.paints, 2);
  assert.equal(ctx.gradients, 2);
  assert.deepEqual(ctx.rects, [
    [0, 0, 40, 40, "#07090a", 1],
    [1240, 0, 40, 40, "#07090a", 1],
    [1240, 280, 40, 40, "#07090a", 1],
    [1242, 2, 36, 36, "#0b0e10", 0.5],
  ]);
});

test("fall back to full paints for fractional cells and nonlocal effects", () => {
  const clock = new VirtualSugarClock();
  const { ctx, canvas } = clock;
  const dark = Array(256).fill(null);
  const lit = dark.slice();
  lit[32] = "#ffffff";
  clock.paint(dark, 1);
  canvas.height = 321;
  clock.paint(dark, 1);
  canvas.width = 1284;
  clock.paint(dark, 1);
  clock.paint(lit, 1);
  clock.paint(lit, 1);
  assert.equal(ctx.fullPaints, 4);

  canvas.width = 1280;
  canvas.height = 320;
  clock.paint(lit, 1);
  ctx.shadowOffsetX = 45;
  clock.paint(dark, 1);
  ctx.shadowOffsetX = 0;
  clock.paint(dark, 1);
  ctx.filter = "blur(6px)";
  clock.paint(lit, 1);
  ctx.filter = "none";
  clock.paint(lit, 1);
  assert.equal(ctx.fullPaints, 9);
});

test("rain repaints changed LEDs and static weather stops painting", (t) => {
  let now = 0;
  t.mock.method(Date, "now", () => now);
  const sim = new Simulation(() => now);
  sim.selectMode("weather");
  sim.update("weather", { condition: "rain" });
  const clock = new VirtualSugarClock();
  let previous;
  for (let i = 0; i < 600; i++) {
    now = Math.floor((i * 1000) / 30);
    const state = sim.snapshot();
    const frame = renderFrame(state, now);
    const before = clock.ctx.gradients;
    clock.state = state;
    // During the initial fade all LEDs change intensity.
    const changed = frame.filter(
      (color, j) => color && (i < 8 || color !== previous[j]),
    );
    assert.equal(clock.ctx.gradients - before, changed.length, `frame ${i}`);
    previous = frame;
  }
  assert.equal(clock.ctx.fullPaints, 8); // Initial fade through 230 ms.
  assert(clock.ctx.paints > clock.ctx.fullPaints);

  sim.update("weather", { condition: "sunny" });
  clock.state = sim.snapshot();
  const { paints } = clock.ctx;
  now += 1000;
  clock.state = sim.snapshot();
  assert.equal(clock.ctx.paints, paints);
  assert.match(clock.canvas.getAttribute("aria-label"), /sunny/);
});
