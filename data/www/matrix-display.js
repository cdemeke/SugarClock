// TC001 geometry and diffuser treatment adapted from PR #50's demo.
// Accept the device's RGB frame unchanged; presentation never invents readings.
(function (scope) {
    const pitch = 40, fill = pitch * 0.9, inset = (pitch - fill) / 2;
    const diffuserStops = [[0,1],[0.65,1],[0.9,0.93],[1,0.82]];
    const background = '#07090a';
    const frames = typeof WeakMap === 'function' ? new WeakMap() : null;

    function drawTile(ctx, i, r, g, b) {
        ctx.save();
        try {
            ctx.translate((i % 32) * pitch + inset, Math.floor(i / 32) * pitch + inset);
            if (r === 0 && g === 0 && b === 0) {
                ctx.fillStyle = '#0b0e10';
            } else {
                const gradient = ctx.createRadialGradient(fill / 2, fill / 2, 0, fill / 2, fill / 2, fill * 0.7);
                for (const [stop, factor] of diffuserStops) {
                    gradient.addColorStop(stop, `rgb(${Math.round(r * factor)},${Math.round(g * factor)},${Math.round(b * factor)})`);
                }
                ctx.fillStyle = gradient;
            }
            ctx.fillRect(0, 0, fill, fill);
        } finally {
            ctx.restore();
        }
    }

    function draw(canvas, rgb) {
        if (rgb.length !== 32 * 8 * 3) throw new Error('Invalid matrix frame');
        let state = frames && frames.get(canvas);
        const valid = state && state.valid;
        if (state) state.valid = false; // A failed or partial paint must never become the next baseline.
        const resized = canvas.width !== 1280 || canvas.height !== 320;
        if (resized) {
            canvas.width = 1280;
            canvas.height = 320;
        }
        const ctx = canvas.getContext('2d');
        if (!ctx) return false;
        const canCheckLoss = typeof ctx.isContextLost === 'function';
        if (canCheckLoss && ctx.isContextLost()) return false;

        // Each tile restores the background style. A reset (even a same-size
        // resize or loss/restoration between draws) resets that style too.
        const previous = valid && canCheckLoss && !resized && state.ctx === ctx &&
            ctx.fillStyle === background ? state.rgb : null;
        if (!previous) {
            ctx.fillStyle = background;
            ctx.fillRect(0, 0, 1280, 320);
        }
        for (let i = 0; i < 256; i++) {
            const p = i * 3, r = rgb[p], g = rgb[p + 1], b = rgb[p + 2];
            if (previous && previous[p] === r && previous[p + 1] === g && previous[p + 2] === b) continue;
            drawTile(ctx, i, r, g, b);
        }
        if (canCheckLoss && ctx.isContextLost()) return false;
        // Old contexts without loss detection keep the original full redraw.
        if (frames && canCheckLoss) {
            if (!state) {
                state = {rgb: new Uint8Array(768)};
                frames.set(canvas, state);
            }
            state.ctx = ctx;
            state.rgb.set(rgb);
            state.valid = true;
        }
        return true;
    }
    scope.MatrixDisplay = {draw};
})(globalThis);
