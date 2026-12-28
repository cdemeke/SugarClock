import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runInNewContext } from "node:vm";

const home = readFileSync("docs/js/home.js", "utf8");
const sprite = readFileSync("docs/images/clock-tour.svg", "utf8");

// Drive the same click handlers and animation timer as the public page, without
// loading a video, requiring a browser or connecting to a physical clock.
function tour(reducedMotion = false) {
  const elements = new Map();
  function select(selector) {
    if (!elements.has(selector)) {
      elements.set(selector, {
        dataset: {},
        querySelector: select,
        querySelectorAll: () => [],
        addEventListener(name, handler) {
          this[name] = handler;
        },
        getAttribute(name) {
          return this[name];
        },
        setAttribute(name, value) {
          this[name] = value;
        },
        toggleAttribute(name, value) {
          this[name] = value;
        },
      });
    }
    return elements.get(selector);
  }
  let timer;
  const frames = select("use");
  frames.href = "../images/clock-tour.svg#glucose-0";
  runInNewContext(home, {
    document: select("document"),
    window: { matchMedia: () => ({ matches: reducedMotion, addEventListener() {} }) },
    I18n: {
      t: (value) => value,
      text: (el, text) => {
        el.textContent = text;
      },
    },
    setTimeout(callback) {
      timer = callback;
    },
    clearTimeout() {
      timer = undefined;
    },
  });
  return {
    frame() {
      assert.ok(frames.href.startsWith("../images/clock-tour.svg#"));
      const id = frames.href.split("#")[1];
      assert.ok(sprite.includes('id="' + id + '"'), "Missing artwork for " + id);
      return id;
    },
    click: (name) => select("[data-" + name + "]").click(),
    playing: () => Boolean(timer),
    advance: () => timer(),
    caption: () => select("[data-caption]").textContent,
  };
}

test("the public clock loops through four screens with matching LED artwork", () => {
  const preview = tour();
  const screens = [];
  const seen = new Set();
  for (let tick = 0; tick < 100; tick++) {
    const frame = preview.frame();
    const screen = frame.split("-")[0];
    if (screens.at(-1) !== screen) screens.push(screen);
    if (tick && frame === "glucose-0") break;
    seen.add(frame);
    preview.advance();
  }
  assert.deepEqual(screens, ["glucose", "weather", "mochi", "clock", "glucose"]);
  assert.equal(seen.size, 16);
  assert.equal(preview.caption(), "Blood sugar at a glance");
});

test("reduced motion starts paused and both directions wrap without resuming", () => {
  const preview = tour(true);
  assert.equal(preview.playing(), false);
  preview.click("previous");
  assert.equal(preview.frame(), "clock-0");
  assert.equal(preview.caption(), "See time and date");
  preview.click("next");
  assert.equal(preview.frame(), "glucose-0");
  assert.equal(preview.playing(), false);
  preview.click("play");
  preview.advance();
  assert.equal(preview.frame(), "weather-0");
  preview.click("play");
  assert.equal(preview.playing(), false);
});
