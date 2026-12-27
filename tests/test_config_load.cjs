// Node 22, from the repo root: npm ci --prefix tests/browser
// NODE_PATH="$PWD/tests/browser/node_modules" node --test tests/test_config_load.cjs
// Run without --test and pass a checkout path to print the 60 s replay for that tree.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const { JSDOM } = require('jsdom');

const root = path.resolve(process.argv[2] || path.join(__dirname, '..'), 'data/www');
const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');
const saved = { wifi_ssid: 'Saved', weather_city: 'Oslo', brightness: 151, poll_interval: 300, sysmon_label: 'Bench' };
const drop = { lost: true };
const latencies = [20, 50, 100, 300, 800];

// Run the shipped scripts, including the submit and brightness handlers.
// Leave unrelated periodic polling off and drive fetch and timers in virtual ms.
async function replay(steps, { ms = 50, at = 60, act, hidden = false, legacy = false, tab = 'glucose' } = {}) {
    const w = new JSDOM(html, { url: 'http://clock.local/#' + tab,
        pretendToBeVisual: !hidden, runScripts: 'outside-only' }).window;
    const d = w.document;
    if (legacy) w.AbortController = undefined;
    const get = id => d.getElementById(id);
    const timers = new Map(), reads = [], writes = [];
    let now = 0, next = 0, loaded = null, aborted = 0;
    w.performance.now = w.Date.now = () => now;
    w.setTimeout = (fn, delay = 0) => {
        timers.set(++next, { fn, time: now + delay });
        return next;
    };
    w.clearTimeout = id => timers.delete(id);
    w.setInterval = w.requestAnimationFrame = w.scrollTo = () => {};
    w.matchMedia = () => ({ matches: true, addEventListener() {} });
    w.HTMLCanvasElement.prototype.getContext = () => null;
    w.fetch = async (url, { method = 'GET', signal } = {}) => {
        if (method !== 'GET') {
            writes.push([method, url]);
            throw new w.TypeError('write failed');
        }
        if (url !== '/api/config') return { ok: true, headers: new Headers(), json: async () => ({}) };
        const step = steps[reads.length] || {};
        reads.push(now);
        // Optionally ignore cancellation to exercise late response protection.
        async function wait(delay) {
            await new Promise((resolve, reject) => {
                const id = w.setTimeout(resolve, delay);
                if (signal && !step.ignoreAbort) signal.addEventListener('abort', () => {
                    if (timers.delete(id)) {
                        aborted++;
                        reject(new w.DOMException('Aborted', 'AbortError'));
                    }
                }, { once: true });
            });
        }
        await wait(step.delay ?? ms);
        if (step.lost) throw new w.TypeError('transport');
        if (step.abort) throw new w.DOMException('Aborted', 'AbortError');
        return { ok: !step.httpError, json: async () => {
            if (step.bodyDelay) await wait(step.bodyDelay);
            if (step.bodyError) throw new w.TypeError('body interrupted');
            if (step.invalid) return JSON.parse('{');
            return 'data' in step ? step.data : saved;
        } };
    };
    try {
        for (const script of d.scripts) {
            Object.defineProperty(d, 'currentScript', { value: script, configurable: true });
            w.eval(script.src ? fs.readFileSync(path.join(root, script.getAttribute('src')), 'utf8') : script.textContent);
        }
        if (act) w.setTimeout(() => act(w, get), at);
        for (let i = 0; ; i++) {
            await new Promise(setImmediate);
            if (loaded === null && get('sysmon_label').value === saved.sysmon_label) loaded = now;
            const [id, timer] = [...timers].sort((a, b) => a[1].time - b[1].time)[0] || [];
            if (!timer || timer.time > 60000) break;
            assert.ok(i < 2000);
            timers.delete(id);
            now = timer.time;
            timer.fn();
        }
        return { loaded, reads, writes, aborted, ssid: get('wifi_ssid').value, city: get('weather_city').value,
            brightness: get('brightness').value, toast: get('toast').textContent };
    } finally {
        w.close();
    }
}

test('healthy and dropped opening GET across five latencies', async () => {
    for (const ms of latencies) {
        for (const steps of [[], [drop], [drop, drop]]) {
            const result = await replay(steps, { ms });
            if (process.argv[2]) {
                console.log(JSON.stringify({ ms, losses: steps.length, ...result }));
                continue;
            }
            const failed = steps.length === 2;
            assert.deepEqual(result.reads, steps.length ? [0, ms + 150] : [0]);
            assert.deepEqual(result.writes, []);
            assert.equal(result.loaded, failed ? null : steps.length ? 2 * ms + 150 : ms);
            assert.equal(result.ssid, failed ? '' : 'Saved');
            assert.equal(result.city, failed ? '' : 'Oslo');
            assert.equal(result.brightness, failed ? '40' : '151');
            assert.equal(result.toast, failed ? 'Failed to load config' : '');
        }
    }
});

if (!process.argv[2]) {
    test('no race with a slow read, no retries for late loss, abort, HTTP or body errors', async () => {
        assert.equal((await replay([], { legacy: true })).loaded, 50);
        assert.deepEqual((await replay([drop], { legacy: true })).reads, [0]);
        const slow = await replay([{ delay: 12000 }], { act: w => w.loadConfig() });
        assert.deepEqual(slow.reads, [0]);
        assert.equal(slow.loaded, 12000);
        for (const step of [{ ...drop, delay: 1001 }, { abort: true }, { httpError: true }, { invalid: true }, { bodyError: true }]) {
            const r = await replay([step]);
            assert.deepEqual(r.reads, [0]);
            assert.equal(r.loaded, null);
            assert.equal(r.toast, 'Failed to load config');
        }
    });

    test('retry includes a body deadline, never applies stale or invalid data, and works alongside Wi-Fi scans', async () => {
        assert.equal((await replay([drop], { tab: 'connection' })).loaded, 250);
        for (const step of [{ delay: 5000 }, { bodyDelay: 5000 }, { bodyDelay: 5000, ignoreAbort: true },
            { invalid: true }, { data: { wifi_ssid: 'invalid' } }, { httpError: true }]) {
            const r = await replay([drop, step], { at: 210, act: w => w.loadConfig() });
            assert.deepEqual(r.reads, [0, 200]);
            assert.equal(r.ssid, '');
            assert.equal(r.toast, 'Failed to load config');
            if (!step.ignoreAbort && (step.delay || step.bodyDelay)) assert.equal(r.aborted, 1);
        }
    });

    test('stop before dispatch and after headers on edits, button actions, submit or hiding', async () => {
        assert.deepEqual((await replay([drop], { hidden: true })).reads, [0]);
        const interrupted = await replay([drop, { bodyDelay: 500 }], {
            at: 275, act: (w, get) => get('weather_city').dispatchEvent(new w.Event('change'))
        });
        assert.equal(interrupted.aborted, 1);
        assert.equal(interrupted.loaded, null);
        for (const at of [10, 60, 275]) {
            for (const [act, expected] of [
                [(w, get) => { get('weather_city').value = 'Typed'; get('weather_city').dispatchEvent(new w.Event('input')); }, { city: 'Typed' }],
                [(w, get) => { get('weather_city').value = 'Restored'; }, { city: 'Restored' }],
                [(w, get) => { get('auto_brightness').checked = true; }],
                [(w, get) => { get('data_source').value = '1'; }],
                [(w, get) => get('auto_brightness').dispatchEvent(new w.Event('change'))],
                [(w, get) => get('brightness-increase').click(), { brightness: '41' }],
                [(w, get) => get('alarm-stop-btn').click(), { writes: [['POST', '/api/test/sound/stop']] }],
                [(w, get) => get('config-form').dispatchEvent(new w.Event('submit', { cancelable: true })),
                    { writes: [['POST', '/api/config']], toast: 'Network error' }],
                [w => { Object.defineProperty(w.document, 'hidden', { value: true }); w.document.dispatchEvent(new w.Event('visibilitychange')); }]
            ]) {
                const r = await replay([drop, { bodyDelay: 100, ignoreAbort: true }], { at, act });
                assert.deepEqual(r.reads, at < 200 ? [0] : [0, 200]);
                assert.equal(r.loaded, null);
                assert.equal(r.ssid, '');
                assert.deepEqual(r.writes, expected?.writes || []);
                for (const [key, value] of Object.entries(expected || {})) assert.deepEqual(r[key], value);
            }
        }
    });
}
