// Rebuild with node scripts/build_clock_tour.mjs after changing the clock artwork.
// Only fixed examples go into the public SVG. Keep the simulator outside docs/.
import { renderFrame } from "../tools/clock-simulator/pixel-renderer.js";
import { writeFileSync } from "node:fs";

const sequence = (count, draw) => Array.from({ length: count }, (_, i) => draw(i));
const eightThirty = new Date(2025, 0, 1, 8, 30, 0, 500).getTime();
const screens = [
  {
    id: "glucose",
    frames: [
      renderFrame({ mode: "glucose", glucose: { status: "range", value: 112, trend: "flat" } }, 0).map(
        (pixel) => pixel && "#84ff73",
      ),
    ],
  },
  {
    id: "weather",
    frames: sequence(11, (i) =>
      renderFrame(
        {
          mode: "weather",
          weather: { conditionId: 801, temperature: 72, animationStartedAt: 0 },
        },
        (11 + i) * 380,
      ),
    ),
  },
  {
    id: "mochi",
    frames: sequence(2, (i) =>
      renderFrame(
        {
          mode: "pet",
          glucose: { status: "range" },
          pet: { kind: "axolotl", greetingUntil: 4000 },
        },
        i * 220,
      ),
    ),
  },
  {
    id: "clock",
    frames: sequence(2, (i) => renderFrame({ mode: "time" }, eightThirty + i * 500)),
  },
];

// A path per color keeps each 32 × 8 frame small, with a gap between LEDs.
function pixels(frame, id) {
  const colors = new Map();
  frame.forEach((color, i) => {
    if (!color) return;
    const square = `M${(i % 32) * 10 + 0.5} ${Math.floor(i / 32) * 10 + 0.5}h9v9h-9Z`;
    colors.set(color, (colors.get(color) || "") + square);
  });
  return `<g id="${id}">${Array.from(colors, ([color, path]) => `<path fill="${color}" d="${path}"/>`).join("")}</g>`;
}

// Each frame is a named SVG fragment. The browser only needs one local asset.
const artwork = screens.flatMap(({ id, frames }) =>
  frames.map((frame, index) => pixels(frame, id + "-" + index)),
);
const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 80"><defs>
${artwork.join("\n")}
</defs></svg>\n`;
writeFileSync(new URL("../docs/images/clock-tour.svg", import.meta.url), svg);
