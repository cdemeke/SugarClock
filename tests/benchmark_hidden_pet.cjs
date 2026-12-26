// Offline regression check and optional before/after benchmark. Node 22, from repo root.
// tmp=$(mktemp -d)
// npm install --prefix "$tmp" jsdom@26.1.0 @napi-rs/canvas@1.2.1
// git show 72a761a:data/www/index.html > "$tmp/before.html"
// NODE_PATH="$tmp/node_modules" node tests/benchmark_hidden_pet.cjs "$tmp/before.html"
// Repeat with node --jitless to exercise interpreter-only JS.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM } = require('jsdom');
const { createCanvas } = require('@napi-rs/canvas');
const root = __dirname + '/../data/www/';
const current = root + 'index.html';

async function boot(file, tab, reduced) {
    const w = new JSDOM(fs.readFileSync(file, 'utf8'), {
        url: 'http://clock.local/#' + tab, runScripts: 'outside-only', pretendToBeVisual: true
    }).window;
    const d = w.document;
    const get = id => d.getElementById(id);
    const config = { ambient_enabled: true, ambient_character: 4, ambient_style: 0,
        ambient_use_glucose_colors: true, color_in_range: '#aabbcc' };
    w.fetch = async url => ({ ok: true, json: async () => {
        if (url === '/api/config') return config;
        if (url.pathname?.endsWith('/es.json')) return require('../docs/js/device-locales/es.json');
        return {};
    } });
    w.scrollTo = () => {};
    let motion, tick, ctx;
    w.matchMedia = () => ({ matches: reduced, addEventListener: (_, fn) => { motion = fn; } });
    w.setInterval = (fn, ms) => {
        if (ms !== 100) return;
        assert.equal(tick, undefined, 'duplicate animation interval');
        tick = fn;
        return 1;
    };
    w.clearInterval = id => { if (id === 1) tick = undefined; };
    const counts = { draws: 0, layouts: 0 };
    const canvas = get('ambient-companion-preview');
    canvas.getClientRects = () => {
        counts.layouts++;
        return get('tab-ambient').classList.contains('active') &&
            !get('ambient-details').classList.contains('collapsed') ? [1] : [];
    };
    canvas.getContext = () => {
        counts.draws++;
        return ctx ??= createCanvas(canvas.width, canvas.height).getContext('2d');
    };
    for (const script of d.scripts) {
        Object.defineProperty(d, 'currentScript', { value: script, configurable: true });
        w.eval(script.src ? fs.readFileSync(root + script.getAttribute('src'), 'utf8') : script.textContent);
    }
    await new Promise(setImmediate);
    assert.equal(get('ambient_character').value, '4');
    function drag() {
        const input = get('color_in_range');
        assert.equal(get('range-color-controls').hidden, false);
        const start = performance.now();
        for (let i = 1; i <= 95; i++) {
            input.value = '#' + (0x120000 + i * 512).toString(16);
            input.dispatchEvent(new w.Event('input', { bubbles: true }));
        }
        const elapsed = performance.now() - start;
        assert.equal(get('hex_in_range').textContent, input.value);
        return elapsed;
    }
    const pixels = () => Buffer.from(ctx.getImageData(0, 0, canvas.width, canvas.height).data.buffer);
    return { w, d, get, config, counts, canvas, drag, pixels, motion, get tick() { return tick; } };
}

async function compare(reduced) {
    const after = await boot(current, 'glucose', reduced);
    const pages = [after];
    try {
        if (process.argv[2]) pages.unshift(await boot(process.argv[2], 'glucose', reduced));
        assert.equal(after.tick, undefined);
        const samples = pages.map(() => []);
        for (const page of pages) for (let i = 0; i < 600; i++) page.tick?.();
        for (let i = 0; i < 9; i++) {
            for (let j = 0; j < pages.length; j++) {
                const index = (i + j) % pages.length;
                samples[index].push(pages[index].drag());
                await new Promise(setImmediate);
            }
        }
        assert.deepEqual(after.counts, { draws: 0, layouts: 0 });
        for (const [i, page] of pages.entries()) {
            const median = samples[i].sort((a, b) => a - b)[4];
            const hidden = { ...page.counts };
            const start = performance.now();
            page.w.switchTab('ambient');
            console.log({ reduced, version: page === after ? 'after' : 'before', hidden,
                dragMs: median, openMs: performance.now() - start });
        }
        assert.equal(after.counts.draws, 1);
        assert.equal(Boolean(after.tick), !reduced);
        if (pages.length === 2) {
            assert.ok(after.pixels().equals(pages[0].pixels()));
            assert.equal(after.get('tab-ambient').outerHTML, pages[0].get('tab-ambient').outerHTML);
        }
    } finally {
        pages.forEach(page => page.w.close());
    }
}

async function transitions() {
    const page = await boot(current, 'ambient', true);
    const { w, d, get, canvas, counts, config } = page;
    const pause = get('ambient-preview-pause');
    try {
        assert.equal(counts.draws, 1);
        assert.equal(page.tick, undefined);
        pause.click();
        const tick = page.tick;
        tick();
        assert.equal(counts.draws, 3);
        w.switchTab('glucose');
        assert.equal(page.tick, undefined);
        const stopped = { ...counts };
        tick(); // A queued callback after leaving must not even read layout.
        config.ambient_character = 1;
        config.ambient_style = 2;
        await w.loadConfig();
        assert.ok(await w.I18n.setLanguage('es'));
        page.motion({ matches: true });
        assert.deepEqual(counts, stopped);
        w.history.replaceState(null, '', '#ambient');
        w.dispatchEvent(new w.HashChangeEvent('hashchange'));
        assert.equal(counts.draws, stopped.draws + 1);
        assert.equal(page.tick, undefined);
        assert.equal(get('ambient-preview-name').textContent, w.I18n.t('Boo the ghost'));
        assert.equal(pause.textContent, w.I18n.t('Play preview'));
        assert.ok(await w.I18n.setLanguage('en'));
        assert.equal(canvas.getAttribute('aria-label'), 'Boo the ghost preview: in range');
        pause.click();
        get('ambient_enabled').click();
        assert.equal(page.tick, undefined);
        get('ambient_enabled').click();
        assert.ok(page.tick);
        Object.defineProperty(d, 'hidden', { value: true, configurable: true });
        d.dispatchEvent(new w.Event('visibilitychange'));
        assert.equal(page.tick, undefined);
        const hidden = counts.draws;
        get('companion-preview-range').value = '1';
        get('companion-preview-range').dispatchEvent(new w.Event('change'));
        assert.equal(counts.draws, hidden);
        delete d.hidden;
        d.dispatchEvent(new w.Event('visibilitychange'));
        assert.equal(counts.draws, hidden + 1);
        assert.equal(canvas.getAttribute('aria-label'), 'Boo the ghost preview: low');
        pause.click();
        w.switchTab('glucose');
        page.drag();
        const paused = counts.draws;
        w.switchTab('ambient');
        assert.equal(counts.draws, paused + 1);
        assert.equal(page.tick, undefined);
        assert.equal(pause.getAttribute('aria-pressed'), 'true');
    } finally {
        w.close();
    }
}

(async () => {
    await transitions();
    for (const reduced of [true, false]) await compare(reduced);
})();
