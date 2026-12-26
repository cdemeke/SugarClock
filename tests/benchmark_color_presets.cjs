// Node 22, from the repo root. Repeat with node --jitless for interpreter-only JS.
// tmp=$(mktemp -d)
// npm install --prefix "$tmp" jsdom@26.1.0 @napi-rs/canvas@1.2.1
// git show 72a761a9:data/www/index.html > "$tmp/before.html"
// NODE_PATH="$tmp/node_modules" node tests/benchmark_color_presets.cjs "$tmp/before.html"
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM } = require('jsdom');
const { createCanvas } = require('@napi-rs/canvas');

const root = __dirname + '/../data/www/';
const pages = [process.argv[2], root + 'index.html'].map(path => fs.readFileSync(path, 'utf8'));
const scripts = ['i18n.js', 'matrix-display.js', 'companions.js'].map(file => fs.readFileSync(root + file, 'utf8'));
const routes = ['', '#connection', '#time', '#weather'];
const defaults = { weather_enabled: true, poll_interval: 60, ambient_character: 0, ambient_style: 0 };

async function boot(version, hash, config = defaults) {
    const { window: w } = new JSDOM(pages[version], {
        url: 'http://clock.local/' + hash, runScripts: 'outside-only', pretendToBeVisual: true
    });
    const d = w.document;
    const get = id => d.getElementById(id);
    const ctx = createCanvas(1280, 320).getContext('2d');
    get('ambient-companion-preview').getContext = () => ctx;
    Object.defineProperty(d, 'currentScript', { value: d.querySelector('script[src="i18n.js"]') });
    w.setInterval = w.scrollTo = () => {};
    w.matchMedia = () => ({ matches: false, addEventListener() {} });
    let saved;
    w.fetch = async (url, options) => {
        if (options?.method === 'POST' && url === '/api/config') saved = JSON.parse(options.body);
        return { ok: true, json: async () => {
            if (url === '/api/config') return config;
            if (url.pathname?.endsWith('/es.json')) return require('../docs/js/device-locales/es.json');
            return {};
        } };
    };
    for (const js of scripts) w.eval(js);
    const source = [...d.scripts].find(s => s.textContent.includes('drawCompanionPreview')).textContent;
    let created = 0;
    const create = d.createElement.bind(d);
    d.createElement = (...args) => { created++; return create(...args); };
    const start = performance.now();
    w.eval(source);
    const sync = performance.now() - start;
    await new Promise(setImmediate);
    const count = () => d.querySelectorAll('.color-swatch').length;
    assert.equal(d.querySelector('.tab-panel.active').id, 'tab-' + (hash.slice(1) || 'glucose'));
    function save() {
        saved = undefined;
        get('config-form').dispatchEvent(new w.Event('submit', { cancelable: true }));
        assert.ok(saved);
        return saved;
    }
    return { w, d, get, count, save, stats: { sync, created, buttons: count() } };
}

function elapsed(action) {
    const start = performance.now();
    action();
    return performance.now() - start;
}

async function sample(version, hash) {
    const { w, get, count, stats } = await boot(version, hash);
    try {
        const directPicker = hash === '#time' || hash === '#weather';
        assert.equal(count(), version ? Number(directPicker) * 12 : 96);
        if (directPicker) assert.equal(get('tab-' + hash.slice(1)).querySelectorAll('.color-swatch').length, 12);
        if (!hash) {
            const toggle = get('customize_range_colors');
            assert.equal(toggle.getAttribute('aria-expanded'), 'false');
            assert.equal(get('range-color-controls').hidden, true);
            toggle.focus();
            stats.expand = elapsed(() => toggle.click());
            assert.equal(w.document.activeElement, toggle);
            assert.equal(count(), version ? 72 : 96);
            toggle.click();
            stats.reopen = elapsed(() => toggle.click());
            stats.time = elapsed(() => w.switchTab('time'));
            stats.weather = elapsed(() => w.switchTab('weather'));
            assert.equal(count(), 96);
        }
        return stats;
    } finally {
        await new Promise(setImmediate); // Let mode reads finish before closing the DOM.
        w.close();
    }
}

async function measure() {
    const rounds = Number(process.env.ROUNDS || 12);
    const samples = routes.map(() => [[], []]);
    // Discard two warmup pairs per route and alternate which version runs first.
    for (let n = -2; n < rounds; n++) {
        for (const [i, hash] of routes.entries()) {
            for (const version of n % 2 ? [1, 0] : [0, 1]) {
                const result = await sample(version, hash);
                if (n >= 0) samples[i][version].push(result);
            }
        }
    }
    for (const [i, hash] of routes.entries()) {
        for (const [version, runs] of samples[i].entries()) {
            const median = key => {
                const vals = runs.map(row => row[key]).sort((a, b) => a - b);
                return ((vals[Math.floor((rounds - 1) / 2)] + vals[Math.floor(rounds / 2)]) / 2).toFixed(2);
            };
            console.log(hash || 'glucose', version ? 'after' : 'before',
                Object.fromEntries(Object.keys(runs[0]).map(key => [key, median(key)])));
        }
    }
}

async function exercise(version, hash) {
    const custom = { ...defaults, weather_enabled: false, color_low: '#123456', color_clock: '#112233', color_weather: '#445566' };
    const { w, d, get, save, count } = await boot(version, hash, custom);
    const results = [];
    try {
        const toggle = get('customize_range_colors');
        assert.equal(toggle.getAttribute('aria-expanded'), 'true');
        if (version) assert.equal(count(), hash ? 0 : 72);
        const restored = save();
        for (const key of ['color_low', 'color_clock', 'color_weather']) assert.equal(restored[key], custom[key]);
        results.push(restored);
        assert.ok(await w.I18n.setLanguage('es'));
        for (const tab of ['display', 'ambient', 'integrations', 'danger', 'glucose', 'time', 'weather']) {
            w.history.replaceState(null, '', '#' + tab);
            w.dispatchEvent(new w.HashChangeEvent('hashchange'));
            assert.equal(d.querySelector('.tab-panel.active').id, 'tab-' + tab);
            if (tab === 'weather') get('weather_enabled').click();
            results.push(get('tab-' + tab).innerHTML);
            for (const row of get('tab-' + tab).querySelectorAll('.color-row')) {
                const input = row.querySelector('input');
                const buttons = row.querySelectorAll('.color-swatch');
                assert.equal(buttons.length, 12);
                let inputs = 0;
                row.addEventListener('input', () => inputs++);
                for (const button of buttons) {
                    assert.ok(button instanceof w.HTMLButtonElement);
                    assert.equal(button.type, 'button');
                    assert.equal(button.tabIndex, 0);
                    button.focus();
                    button.click();
                    assert.equal(d.activeElement, button);
                    assert.equal(row.querySelector('.color-hex').textContent, input.value);
                    assert.equal(button.title, button.nextElementSibling.textContent);
                    results.push(input.value);
                }
                assert.equal(inputs, 12);
                input.value = '#abcdef';
                input.dispatchEvent(new w.Event('input', { bubbles: true }));
                assert.equal(row.querySelector('.color-hex').textContent, input.value);
            }
        }
        const buttons = [...d.querySelectorAll('.color-swatch')];
        assert.equal(buttons.length, 96);
        assert.ok(buttons.some(button => button.title !== button.dataset.i18nTitle));
        assert.ok(await w.I18n.setLanguage('en'));
        w.switchTab('unknown');
        assert.ok(get('tab-glucose').classList.contains('active'));
        toggle.click();
        assert.equal(save().color_low, '#fbbc04');
        toggle.click();
        assert.equal(save().color_low, '#abcdef');
        for (const tab of ['time', 'weather', 'glucose']) w.switchTab(tab);
        const revisited = d.querySelectorAll('.color-swatch');
        assert.equal(revisited.length, 96);
        buttons.forEach((button, i) => {
            assert.equal(button, revisited[i]);
            assert.equal(button.title, button.dataset.i18nTitle);
            assert.equal(button.title, button.nextElementSibling.textContent);
        });
        results.push(save());
        return results;
    } finally {
        await new Promise(setImmediate); // Finish any mode reads and saves before closing the DOM.
        w.close();
    }
}

(async () => {
    await measure();
    for (const hash of ['', '#connection']) {
        assert.deepEqual(await exercise(1, hash), await exercise(0, hash));
    }
    console.log('Restoration, routes, translations, focus, swatch clicks and save payloads match.');
})();
