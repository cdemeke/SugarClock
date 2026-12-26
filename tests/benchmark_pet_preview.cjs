// Node 22, from the repository root. No browser or clock required.
// tmp=$(mktemp -d)
// npm install --prefix "$tmp" jsdom@26.1.0 @napi-rs/canvas@1.2.1
// git show 72a761a:data/www/index.html > "$tmp/before.html"
// NODE_PATH="$tmp/node_modules" node tests/benchmark_pet_preview.cjs "$tmp/before.html"
// Set MUTATIONS=1 to count DOM writes separately from normal timing.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM } = require('jsdom');
const { createCanvas } = require('@napi-rs/canvas');

async function boot(html) {
    const { window: w } = new JSDOM(fs.readFileSync(html, 'utf8'), {
        url: 'http://clock.local/#ambient', runScripts: 'outside-only', pretendToBeVisual: true
    });
    const d = w.document;
    const get = id => d.getElementById(id);
    const canvas = get('ambient-companion-preview');
    const ctx = createCanvas(1280, 320).getContext('2d');
    canvas.getContext = () => ctx;
    canvas.getClientRects = () => get('tab-ambient').classList.contains('active') &&
        !get('ambient-details').classList.contains('collapsed') ? [1] : [];
    Object.defineProperty(d, 'currentScript', { value: d.querySelector('script[src^="i18n.js"]') });
    const config = { ambient_enabled: true, ambient_character: 0, ambient_style: 0 };
    let tick, motion;
    w.setInterval = (fn, ms) => { if (ms === 100) tick = fn; };
    w.matchMedia = () => ({ matches: false, addEventListener: (_, fn) => { motion = fn; } });
    w.scrollTo = () => {};
    w.fetch = async url => ({ ok: true, json: async () => {
        if (url === '/api/config') return config;
        if (url.pathname?.endsWith('/es.json')) return require('../docs/js/device-locales/es.json');
        return {};
    } });
    for (const file of ['i18n.js', 'matrix-display.js', 'companions.js']) {
        w.eval(fs.readFileSync(__dirname + '/../data/www/' + file, 'utf8'));
    }
    w.eval([...d.scripts].find(s => s.textContent.includes('drawCompanionPreview')).textContent);
    await new Promise(setImmediate);
    assert.ok(canvas.getClientRects().length);
    const counts = { querySelectorAll: 0, text: 0, draw: 0 };
    for (const [obj, key] of [[d, 'querySelectorAll'], [w.I18n, 'text'], [w.PixelCompanions, 'draw']]) {
        const original = obj[key];
        obj[key] = function (...args) {
            counts[key]++;
            return original.apply(this, args);
        };
    }
    function edit(id, value, event = 'change') {
        const el = get(id);
        if (el.type === 'checkbox') el.checked = value;
        else el.value = value;
        el.dispatchEvent(new w.Event(event, { bubbles: true }));
    }
    function pose(mood) { d.querySelector('[data-companion-mood=' + mood + ']').click(); }
    const pixels = () => Buffer.from(ctx.getImageData(0, 0, 1280, 320).data.buffer);
    return { w, d, get, canvas, counts, tick, motion, config, edit, pose, pixels };
}

async function measure({ w, d, counts, pose, tick }, candidate) {
    for (const mood of ['awake', 'sleepy', 'happy']) {
        pose(mood);
        Object.assign(counts, { querySelectorAll: 0, text: 0, draw: 0 });
        let mutations = 0;
        const observer = new w.MutationObserver(records => { mutations += records.length; });
        if (process.env.MUTATIONS) observer.observe(d.body, { subtree: true, attributes: true, childList: true });
        const start = performance.now();
        for (let i = 0; i < 600; i++) {
            tick();
            await Promise.resolve(); // Include queued i18n cleanup between ticks.
        }
        const ms = performance.now() - start;
        mutations += observer.takeRecords().length;
        observer.disconnect();
        console.log(candidate ? 'after' : 'before', mood, ms.toFixed(1), 'ms', counts,
            process.env.MUTATIONS ? { mutations } : '');
        assert.equal(counts.draw, 600);
        if (candidate) assert.deepEqual([counts.querySelectorAll, counts.text, mutations], [0, 0, 0]);
    }
}

async function compare(before, after) {
    let checks = 0;
    // The former static translation tag could replace the selected pet with Pip.
    const panel = p => p.get('tab-ambient').outerHTML.replace(' data-i18n-aria-label="Pip the goldfish preview"', '');
    function check() {
        assert.ok(before.pixels().equals(after.pixels()), 'RGBA mismatch at step ' + checks);
        assert.equal(panel(after), panel(before));
        checks++;
    }
    for (let id = 0; id < 7; id++) for (let style = 0; style < 3; style++) {
        for (const mood of ['awake', 'sleepy', 'happy']) for (const range of [0, 1, 2]) {
            for (const p of [before, after]) {
                p.edit('ambient_character', id);
                p.edit('ambient_style', style);
                p.edit('companion-preview-range', 0);
                p.pose(mood);
                p.edit('companion-preview-range', range);
            }
            check();
            for (let i = 0; i < 7; i++) { before.tick(); after.tick(); }
            check();
        }
    }
    for (const p of [before, after]) {
        p.get('ambient-preview-pause').click();
        p.edit('ambient_style', 1);
        p.edit('ambient_use_glucose_colors', true);
    }
    for (const [range, key, hex] of [[2, 'high', '#1278ab'], [1, 'low', '#ff0088'], [0, 'in_range', '#aabbcc']]) {
        for (const p of [before, after]) {
            p.edit('companion-preview-range', range);
            p.edit('color_' + key, hex, 'input');
        }
        check();
    }
    console.log(checks, 'RGBA and preview DOM comparisons passed');
}

async function transitions({ w, d, get, canvas, tick, counts, motion, config, edit }) {
    const pause = get('ambient-preview-pause');
    function stopped() {
        const draws = counts.draw;
        tick();
        assert.equal(counts.draw, draws);
    }
    stopped();
    pause.click();
    motion({ matches: true });
    stopped();
    Object.assign(config, { ambient_character: 1, ambient_style: 2, thresh_low: 76, thresh_high: 192 });
    await w.loadConfig();
    assert.equal(get('thresh_low').value, '76');
    assert.equal(get('thresh_high').value, '192');
    assert.ok(await w.I18n.setLanguage('es'));
    assert.equal(get('ambient-preview-name').textContent, w.I18n.t('Boo the ghost'));
    assert.equal(get('ambient-style-hint').textContent, w.I18n.t('Your pet stays centered, with no range text or icon.'));
    assert.equal(pause.textContent, w.I18n.t('Play preview'));
    assert.equal(canvas.getAttribute('aria-label'), 'Boo the ghost preview: in range');
    stopped();
    pause.click();
    w.switchTab('glucose');
    stopped();
    w.switchTab('ambient');
    edit('ambient_enabled', false);
    stopped();
    edit('ambient_enabled', true);
    Object.defineProperty(d, 'hidden', { value: true, configurable: true });
    stopped();
    get('ambient_character').value = 3;
    get('companion-preview-range').value = 1;
    delete d.hidden;
    tick();
    assert.equal(canvas.getAttribute('aria-label'), 'Sprout the dinosaur preview: low');
    assert.equal(d.querySelector('[data-companion-mood=happy]').disabled, true);
    assert.ok(await w.I18n.setLanguage('en'));
    assert.equal(pause.textContent, 'Pause preview');
    assert.equal(canvas.getAttribute('aria-label'), 'Sprout the dinosaur preview: low');
}

(async () => {
    const before = await boot(process.argv[2]);
    const after = await boot(__dirname + '/../data/www/index.html');
    try {
        await measure(before, false);
        await measure(after, true);
        await compare(before, after);
        await transitions(after);
    } finally {
        before.w.close();
        after.w.close();
    }
})();
