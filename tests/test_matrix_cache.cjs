const assert = require('node:assert/strict');
require('../data/www/matrix-display.js');
require('../data/www/companions.js');

function context() {
    const stack = [];
    return {
        fills: 0, gradients: 0, lost: false,
        isContextLost() { return this.lost; },
        save() { stack.push(this.fillStyle); },
        restore() { this.fillStyle = stack.pop(); },
        translate() {},
        fillRect() { this.fills++; },
        createRadialGradient() {
            this.gradients++;
            return {addColorStop() {}};
        },
    };
}
function canvas() {
    return {width: 1280, height: 320, ctx: context(), getContext() { return this.ctx; }};
}
const a = canvas(), b = canvas();
const rgb = new Uint8Array(768);
function check(target, fills, gradients) {
    const ctx = target.ctx;
    ctx.fills = ctx.gradients = 0;
    assert.equal(MatrixDisplay.draw(target, rgb), true);
    assert.equal(ctx.fills, fills);
    assert.equal(ctx.gradients, gradients);
}

check(a, 257, 0);
check(a, 0, 0);
rgb[0] = 1;
check(a, 1, 1);
rgb[767] = 255;
check(b, 257, 2);
check(a, 1, 1);
rgb[1] = 73;
rgb[767] = 0;
check(a, 2, 1);
check(b, 2, 1);
check(b, 0, 0);

// A partially completed draw must be retried even when the next frame
// happens to match the last successful one.
const original = rgb.slice();
rgb.fill(123);
const draw = a.ctx.fillRect;
a.ctx.fills = 0;
a.ctx.fillRect = function () {
    if (++this.fills === 2) throw Error('paint failed');
};
assert.throws(() => MatrixDisplay.draw(a, rgb), /paint failed/);
assert.equal(a.ctx.fillStyle, '#07090a');
a.ctx.fillRect = draw;
rgb.set(original);
check(a, 257, 1);
check(b, 0, 0);

a.height = 8;
check(a, 257, 1);
const saved = a.ctx;
a.ctx = null;
assert.equal(MatrixDisplay.draw(a, rgb), false);
a.ctx = saved;
check(a, 257, 1);
a.ctx = context();
a.ctx.fillStyle = '#07090a';
check(a, 257, 1);
a.ctx.lost = true;
assert.equal(MatrixDisplay.draw(a, rgb), false);
a.ctx.lost = false;
check(a, 257, 1);
a.ctx.fillRect = function () { this.lost = true; };
rgb[2] = 5;
assert.equal(MatrixDisplay.draw(a, rgb), false);
a.ctx.fillRect = draw;
a.ctx.lost = false;
check(a, 257, 1);
a.ctx.isContextLost = undefined;
check(a, 257, 1);
check(a, 257, 1);

const legacy = {WeakMap: undefined};
const source = require('node:fs').readFileSync(require.resolve('../data/www/matrix-display.js'), 'utf8');
require('node:vm').runInNewContext(source, legacy);
const uncached = canvas();
legacy.MatrixDisplay.draw(uncached, rgb);
legacy.MatrixDisplay.draw(uncached, rgb);
assert.equal(uncached.ctx.fills, 514);

// Count required tiles independently, including the first paint.
const preview = canvas();
const render = MatrixDisplay.draw;
let previous, expected = 1;
MatrixDisplay.draw = (target, frame) => {
    for (let i = 0; i < frame.length; i += 3) {
        if (!previous || frame[i] !== previous[i] || frame[i+1] !== previous[i+1] ||
            frame[i+2] !== previous[i+2]) expected++;
    }
    previous = frame.slice();
    return render(target, frame);
};
for (let tick = 0; tick < 600; tick++) PixelCompanions.draw(preview, 0, tick * 100, 'awake');
assert.equal(preview.ctx.fills, expected);
