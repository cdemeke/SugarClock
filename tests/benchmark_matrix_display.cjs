// From the repository root, with Node 22:
// tmp=$(mktemp -d)
// npm install --prefix "$tmp" @napi-rs/canvas@1.2.1
// git show 72a761a9357b6cd59a65ee1af6df4e55e3f84a02:data/www/matrix-display.js > "$tmp/before.cjs"
// NODE_PATH="$tmp/node_modules" node tests/benchmark_matrix_display.cjs "$tmp/before.cjs"
const assert = require('node:assert/strict');
const {createCanvas} = require('@napi-rs/canvas');
require(require('node:path').resolve(process.argv[2]));
const before = globalThis.MatrixDisplay;
require('../data/www/matrix-display.js');
const after = globalThis.MatrixDisplay;
require('../data/www/companions.js');

function surface() {
    const canvas = createCanvas(1280, 320);
    const ctx = canvas.getContext('2d');
    const counts = {fillRect: 0, createRadialGradient: 0};
    for (const name of Object.keys(counts)) {
        const original = ctx[name];
        ctx[name] = function (...args) {
            counts[name]++;
            return original.apply(this, args);
        };
    }
    return {canvas, ctx, counts, pixels: () => ctx.getImageData(0, 0, 1280, 320).data};
}

// Compare entire RGBA buffers, including the gutters. Reuse the input buffer,
// interleave two canvases, and skip delivery of intermediate frames.
const rgb = new Uint8Array(768);
const pairs = [[surface(), surface()], [surface(), surface()]];
let comparisons = 0;
function compare([reference, candidate], frame) {
    before.draw(reference.canvas, frame);
    assert.equal(after.draw(candidate.canvas, frame), true);
    assert.ok(Buffer.from(candidate.pixels().buffer).equals(Buffer.from(reference.pixels().buffer)),
        'RGBA mismatch at frame ' + comparisons);
    comparisons++;
}
for (let i = 0; i < 80; i++) {
    if (i % 10 === 0) rgb.fill(i % 20 ? 255 : 0);
    else for (let j = i; j < rgb.length; j += 47) rgb[j] = (i * 31 + j) % 256;
    if (i % 7 === 3) continue;
    const pair = pairs[i % 2];
    compare(pair, rgb);
    compare(pair, rgb.slice());
}
const candidate = pairs[0][1];
candidate.canvas.width = candidate.canvas.width;
compare(pairs[0], rgb);
candidate.canvas.height = 8;
compare(pairs[0], rgb);
candidate.ctx.reset();
compare(pairs[0], rgb);
const fill = candidate.ctx.fillRect;
candidate.ctx.fillRect = function (...args) {
    fill.apply(this, args);
    throw Error('interrupted');
};
assert.throws(() => after.draw(candidate.canvas, new Uint8Array(768).fill(57)), /interrupted/);
candidate.ctx.fillRect = fill;
compare(pairs[0], rgb);
candidate.ctx.isContextLost = undefined;
compare(pairs[0], rgb);
compare(pairs[0], rgb);

// Check real companion frames separately from timing.
globalThis.MatrixDisplay = {draw: (_, frame) => compare(pairs[1], frame)};
for (let id = 0; id < 7; id++) {
    for (const mood of ['awake', 'happy', 'sleepy']) {
        for (let range = 0; range < 3; range++) {
            PixelCompanions.draw(null, id, 1500, mood, range, range);
        }
    }
}
console.log(comparisons, 'full RGBA comparisons passed');

function measure(renderer, id, mood, range) {
    globalThis.MatrixDisplay = renderer;
    const times = [];
    let counts;
    for (let run = 0; run < 6; run++) {
        const s = surface(); // Include the initial background and all 256 tiles.
        const start = performance.now();
        for (let tick = 0; tick < 600; tick++) {
            PixelCompanions.draw(s.canvas, id, tick * 100, mood, 0, range);
        }
        s.ctx.getImageData(0, 0, 1, 1);
        times.push(performance.now() - start);
        counts = s.counts;
    }
    times.sort((a, b) => a - b);
    return {...counts, medianMs: Number(((times[2] + times[3]) / 2).toFixed(2))};
}
for (const [id, mood, range] of [[0, 'awake', 0], [2, 'awake', 1], [3, 'happy', 0], [4, 'sleepy', 0]]) {
    console.log({id, mood, range, before: measure(before, id, mood, range), after: measure(after, id, mood, range)});
}
