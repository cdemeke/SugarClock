import { glucoseColumns } from "./glucose-columns.js";
import { renderCompanionFrame } from "./companion-renderer.js";
import { renderWeather, WEATHER_CONDITIONS } from "./weather-renderer.js";
/** Virtual 32×8 LED renderer. Weather and companions follow the production renderers. */
export const MATRIX_WIDTH = 32;
export const MATRIX_HEIGHT = 8;
const C = {
  white: "#d1fff1",
  green: "#94e6a1",
  red: "#f06460",
  blue: "#74bfdc",
  gold: "#ffd47c",
  purple: "#c997ff",
};
// Classic 5×7 column bitmaps: same fixed six-pixel advance as Adafruit GFX.
const FONT = {
  0: [62, 81, 73, 69, 62],
  1: [0, 66, 127, 64, 0],
  2: [66, 97, 81, 73, 70],
  3: [33, 65, 69, 75, 49],
  4: [24, 20, 18, 127, 16],
  5: [39, 69, 69, 69, 57],
  6: [60, 74, 73, 73, 48],
  7: [1, 113, 9, 5, 3],
  8: [54, 73, 73, 73, 54],
  9: [6, 73, 73, 41, 30],
  A: [126, 17, 17, 17, 126],
  B: [127, 73, 73, 73, 54],
  C: [62, 65, 65, 65, 34],
  D: [127, 65, 65, 34, 28],
  E: [127, 73, 73, 73, 65],
  F: [127, 9, 9, 9, 1],
  G: [62, 65, 73, 73, 122],
  H: [127, 8, 8, 8, 127],
  I: [0, 65, 127, 65, 0],
  J: [32, 64, 65, 63, 1],
  K: [127, 8, 20, 34, 65],
  L: [127, 64, 64, 64, 64],
  M: [127, 2, 12, 2, 127],
  N: [127, 4, 8, 16, 127],
  O: [62, 65, 65, 65, 62],
  P: [127, 9, 9, 9, 6],
  Q: [62, 65, 81, 33, 94],
  R: [127, 9, 25, 41, 70],
  S: [70, 73, 73, 73, 49],
  T: [1, 1, 127, 1, 1],
  U: [63, 64, 64, 64, 63],
  V: [31, 32, 64, 32, 31],
  W: [63, 64, 56, 64, 63],
  X: [99, 20, 8, 20, 99],
  Y: [7, 8, 112, 8, 7],
  Z: [97, 81, 73, 69, 67],
  ":": [0, 54, 54, 0, 0],
  ".": [0, 96, 96, 0, 0],
  "-": [8, 8, 8, 8, 8],
  " ": [0, 0, 0, 0, 0],
  "°": [6, 9, 9, 6, 0],
  "!": [0, 0, 95, 0, 0],
};
const directions = {
  "double-up": "RisingFast", up: "Rising", "up-right": "FortyFiveUp", flat: "Flat",
  "down-right": "FortyFiveDown", down: "Falling", "double-down": "FallingFast",
};
function readingText(g) {
  const format = (n) => g.mmol ? (n / 18).toFixed(1) : String(n);
  const roundedValue = Math.round(clampNumber(g.value, 112));
  const value = format(roundedValue);
  const roundedDelta = Number.isFinite(g.delta) ? Math.round(g.delta) : NaN;
  const delta =
    roundedValue >= 1 && roundedValue <= 999 &&
    Number.isFinite(roundedDelta) && Math.abs(roundedDelta) <= 999 &&
    g.showDelta !== false
      ? (roundedDelta >= 0 ? "+" : "") + format(roundedDelta) : "";
  return { value, delta };
}
const clampNumber = (value, fallback = 0) =>
  Number.isFinite(Number(value)) ? Number(value) : fallback;
export function formatDuration(ms, roundUp = false) {
  const seconds = Math.max(
    0,
    (roundUp ? Math.ceil : Math.floor)(clampNumber(ms) / 1000),
  );
  return `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}
function clockText(state, now) {
  const date = new Date(now);
  const hours = state.clock?.hour24
    ? date.getHours()
    : date.getHours() % 12 || 12;
  return `${String(hours)}:${String(date.getMinutes()).padStart(2, "0")}`;
}
function eventText(event) {
  const ms = Math.max(0, clampNumber(event?.remainingMs));
  if (ms >= 86400000) return `${Math.ceil(ms / 86400000)}D`;
  if (ms >= 3600000)
    return `${Math.floor(ms / 3600000)}H ${Math.floor((ms % 3600000) / 60000)}M`;
  return formatDuration(ms, true);
}

/** Returns a fresh row-major array of exactly 256 CSS colors/null (unlit). */
export function renderFrame(state, now = Date.now()) {
  const frame = Array(256).fill(null);
  const put = (x, y, color) => {
    if (x >= 0 && x < 32 && y >= 0 && y < 8) frame[y * 32 + x] = color;
  };
  const text = (value, x, y, color) => {
    [...String(value).toUpperCase()].forEach((char, index) =>
      (FONT[char] || FONT[" "]).forEach((bits, cx) => {
        for (let cy = 0; cy < 7; cy++)
          if (bits & (1 << cy)) put(x + index * 6 + cx, y + cy, color);
      }),
    );
  };
  const center = (value, color = C.white) =>
    text(
      value,
      Math.floor((32 - (String(value).length * 6 - 1)) / 2),
      0,
      color,
    );
  const scroll = (value, color = C.white, startedAt = state.modeStartedAt) => {
    const width = String(value).length * 6 - 1;
    if (width <= 32) return center(value, color);
    const elapsed = Math.max(
      0,
      now - clampNumber(startedAt, now - (now % 10000)),
    );
    // Hold the leading text for readability, then scroll continuously with a small gap.
    const shift = Math.floor(Math.max(0, elapsed - 700) / 90) % (width + 12);
    text(value, -shift, 0, color);
    text(value, width + 12 - shift, 0, color);
  };
  const glucose = () => {
    const g = state.glucose || {};
    const color = g.age > 7 ? "#390e3b" : g.value < 70 || g.value > 250
      ? "#ea4335" : g.status === "range" ? "#34a853" : "#fbbc04";
    if (g.valid === false) return center("---", "#646464");
    const { value, delta } = readingText(g);
    const tight = value.replace(".", "").length === 3 && delta.replace(".", "").length === 4;
    const columns = [];
    const append = (str, font) => {
      for (const c of str) {
        if (c === "." && font !== "large") {
          if (columns.length > 0) columns[columns.length - 1] = font === "small" ? 64 : 128;
        } else if (glucoseColumns[font + c]) {
          columns.push(...glucoseColumns[font + c], 0);
        }
      }
    };
    append(value, !delta ? "large" : tight ? "narrow" : "tall");
    if (!delta) columns.push(0);
    const arrow = glucoseColumns[(tight ? "tight" : "") + directions[g.trend]];
    columns.push(...(arrow || (delta ? [] : [0, 0, 0, 0, 0])));
    if (delta) {
      columns.push(0);
      append(delta, "small");
      columns.pop();
    }
    const x = Math.floor((32 - columns.length) / 2);
    columns.forEach((bits, dx) => {
      for (let y = 0; y < 8; ++y) if (bits & (1 << y)) put(x + dx, y, color);
    });
  };
  if (state.providerLabel && state.mode !== "ip") {
    center(state.glucose?.provider === "libre" ? "LIBRE" : "DEX", C.blue);
    return frame;
  }
  switch (state.mode) {
    case "glucose":
      glucose();
      break;
    case "time": {
      const value = clockText(state, now);
      text(
        Math.floor(now / 500) % 2 ? value : value.replace(":", " "),
        Math.floor((32 - value.length * 6) / 2),
        0,
        "#ffffff",
      );
      break;
    }
    case "weather": {
      const w = state.weather || {};
      const fahrenheit = w.temperature ?? 72;
      const temperature =
        w.unit === "C" ? ((fahrenheit - 32) * 5) / 9 : fahrenheit;
      const startedAt = w.animationStartedAt ?? state.modeStartedAt ?? now;
      return renderWeather(
        temperature,
        w.unit !== "C",
        w.conditionId ?? WEATHER_CONDITIONS[w.condition || "sunny"] ?? 711,
        Math.max(0, now - startedAt),
      );
    }
    case "pet": {
      if (state.glucose?.status !== "range") {
        glucose();
        break;
      }
      return renderCompanionFrame(state, now);
    }
    case "pomodoro": {
      const p = state.pomodoro || {};
      const duration = p.phase === "break" ? p.breakDurationMs : p.durationMs;
      const color = p.phase === "break" ? C.green : C.gold;
      if (p.running && duration - p.remainingMs < 900)
        center(p.phase === "break" ? "BREAK" : "WORK", color);
      else scroll(formatDuration(p.remainingMs, true), color);
      break;
    }
    case "stopwatch":
      scroll(formatDuration(state.stopwatch?.elapsedMs), C.blue);
      break;
    case "event": {
      const event = state.event || {};
      const elapsed = Math.max(0, now - clampNumber(state.modeStartedAt, 0));
      const namePhase =
        Math.floor(elapsed / 4500) % 3 === 0 && event.remainingMs > 15000;
      scroll(namePhase ? event.name || "EVENT" : eventText(event), C.purple);
      break;
    }
    case "ip":
      scroll(
        state.ip || "192.168.1.42",
        C.white,
        state.ipStartedAt ?? state.modeStartedAt,
      );
      break;
    default:
      center("SUGAR", C.green);
  }
  return frame;
}

export function describeFrame(state, now = Date.now()) {
  const g = state.glucose || {};
  const { value, delta } = readingText(g);
  const glucose = `${g.provider === "libre" ? "FreeStyle Libre" : "Dexcom"} glucose ${value} ${g.mmol ? "mmol/L" : "mg/dL"}${delta ? ", change " + delta : ""}, ${g.status === "range" ? "in range" : g.status}, trend ${g.trend}${g.age ? `, reading ${g.age} minutes old` : ""}`;
  if (state.providerLabel && state.mode !== "ip")
    return `${g.provider === "libre" ? "FreeStyle Libre" : "Dexcom"} connected`;
  switch (state.mode) {
    case "glucose":
      return glucose;
    case "time":
      return `Time ${clockText(state, now)}, ${state.clock?.hour24 ? "24" : "12"} hour clock`;
    case "weather":
      return `${state.weather?.condition}, ${Math.round(state.weather?.unit === "C" ? ((state.weather.temperature - 32) * 5) / 9 : state.weather?.temperature)} degrees ${state.weather?.unit === "C" ? "Celsius" : "Fahrenheit"}`;
    case "pet":
      return g.status !== "range"
        ? `Pet hidden: ${glucose}`
        : `${state.pet?.kind} ${state.pet?.nap ? "napping" : "pet, glucose OK"}`;
    case "pomodoro":
      return `${state.pomodoro?.phase === "break" ? "Break" : "Work"} timer ${formatDuration(state.pomodoro?.remainingMs, true)} remaining`;
    case "stopwatch":
      return `Stopwatch ${formatDuration(state.stopwatch?.elapsedMs)}`;
    case "event":
      return `${state.event?.name || "Event"}: ${eventText(state.event)} remaining`;
    case "ip":
      return `IP address ${state.ip}`;
    default:
      return "SugarClock display";
  }
}
