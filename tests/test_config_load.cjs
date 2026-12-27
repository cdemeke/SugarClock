// Node 22, from the repo root: npm ci --prefix tests/browser
// NODE_PATH="$PWD/tests/browser/node_modules" node --test tests/test_config_load.cjs
// Run without --test and pass a checkout path to print the 180 s replay for that tree.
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
    let now = 0, next = 0, loaded = null, failedAt = null, aborted = 0;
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
        const status = step.status ?? 200;
        return { ok: status >= 200 && status < 300, status, json: async () => {
            if (step.bodyDelay) await wait(step.bodyDelay);
            if (step.bodyAbort) throw new w.DOMException('Aborted', 'AbortError');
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
            if (failedAt === null && get('toast').textContent === 'Failed to load config') failedAt = now;
            const [id, timer] = [...timers].sort((a, b) => a[1].time - b[1].time)[0] || [];
            if (!timer || timer.time > 180000) break;
            assert.ok(i < 2000);
            timers.delete(id);
            now = timer.time;
            timer.fn();
        }
        return { loaded, failedAt, reads, writes, aborted, ssid: get('wifi_ssid').value, city: get('weather_city').value,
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

const stall = { delay: 180001 };
const bodyStall = { bodyDelay: 180001 };
const brokenBody = { bodyError: true };
function typeCity(w, get) {
    get('weather_city').value = 'Typed';
    get('weather_city').dispatchEvent(new w.Event('input'));
}

function hideBriefly(w) {
    let hidden = true;
    Object.defineProperty(w.document, 'hidden', { get: () => hidden });
    w.document.dispatchEvent(new w.Event('visibilitychange'));
    w.setTimeout(() => {
        hidden = false;
        w.document.dispatchEvent(new w.Event('visibilitychange'));
    }, 400);
}

const submit = (w, get) => get('config-form').dispatchEvent(new w.Event('submit', { cancelable: true }));
const stopSound = (w, get) => get('alarm-stop-btn').click();
const pausePreview = (w, get) => get('ambient-preview-pause').click();
const slowOpening = { delay: 300, bodyDelay: 350 };

if (process.argv[2]) {
    test('opening read replay at 50 ms per GET', async () => {
        for (const steps of [[brokenBody], [stall], [bodyStall], [brokenBody, brokenBody],
            [stall, stall], [bodyStall, bodyStall], [{ delay: 12000 }], [{ bodyDelay: 11950 }]]) {
            console.log(JSON.stringify({ steps, ...await replay(steps) }));
        }
        for (const at of [20, 120, 500]) {
            console.log(JSON.stringify({ hiddenAt: at, ...await replay([slowOpening], { at, act: hideBriefly }) }));
        }
        for (const at of [120, 13000, 17000]) {
            const result = await replay([{ bodyDelay: 44950 }], { at, act: typeCity });
            console.log(JSON.stringify({ editedAt: at, ...result }));
        }
    });
} else {
    test('one recovery for interrupted or silent reads, including persistent failure', async () => {
        for (const [first, retryAt, failureAt, aborts] of [
            [brokenBody, 200, 250, 0],
            [{ ...brokenBody, bodyDelay: 4000 }, 4200, 7200, 1],
            [stall, 15150, 18150, 2],
            [bodyStall, 15150, 18150, 2]
        ]) {
            for (const persistent of [false, true]) {
                const r = await replay([first, persistent ? first : {}]);
                assert.deepEqual(r.reads, [0, retryAt]);
                assert.deepEqual(r.writes, []);
                assert.equal(r.loaded, persistent ? null : retryAt + 50);
                assert.equal(r.ssid, persistent ? '' : 'Saved');
                assert.equal(r.brightness, persistent ? '40' : '151');
                assert.equal(r.aborted, persistent ? aborts : Number(first === stall || first === bodyStall));
                assert.equal(r.failedAt, persistent ? failureAt : null);
            }
        }
    });

    test('a 45-second response cannot replace edits before or after recovery', async () => {
        for (const at of [120, 13000, 17000]) {
            const r = await replay([{ bodyDelay: 44950 }], { at, act: typeCity });
            assert.deepEqual(r.reads, at < 15000 ? [0] : [0, 15150]);
            assert.equal(r.aborted, 1);
            assert.equal(r.city, 'Typed');
            assert.equal(r.loaded, at < 15000 ? null : 15200);
        }
    });

    test('ignored aborts never start a parallel read or accept late data', async () => {
        for (const delay of [15001, 45000, 180001]) {
            for (const step of [{ delay }, { bodyDelay: delay - 50 }]) {
                const r = await replay([{ ...step, ignoreAbort: true }]);
                assert.deepEqual(r.reads, [0]);
                assert.equal(r.loaded, null);
                assert.equal(r.ssid, '');
                assert.equal(r.failedAt, Math.min(delay, 15150));
            }
        }
        const late = await replay([bodyStall, { bodyDelay: 45000, ignoreAbort: true }], { at: 20000, act: typeCity });
        assert.deepEqual(late.reads, [0, 15150]);
        assert.equal(late.failedAt, 18150);
        assert.equal(late.loaded, null);
        assert.equal(late.city, 'Typed');
    });

    test('legacy and initially hidden pages keep one attempt', async () => {
        for (const options of [{ legacy: true }, { hidden: true }]) {
            assert.equal((await replay([], options)).loaded, 50);
            for (const step of [drop, brokenBody, stall, bodyStall]) {
                const r = await replay([step], options);
                assert.deepEqual(r.reads, [0]);
                assert.equal(r.loaded, null);
            }
            const edit = await replay([{ bodyDelay: 45000 }], { ...options, act: typeCity });
            assert.equal(edit.city, 'Typed');
            assert.equal(edit.loaded, null);
        }
    });

    test('healthy slow reads finish once, late header loss, abort, HTTP errors and malformed JSON are final', async () => {
        for (const step of [{ delay: 12000 }, { bodyDelay: 11950 }]) {
            const slow = await replay([step], { act: w => w.loadConfig() });
            assert.deepEqual(slow.reads, [0]);
            assert.equal(slow.loaded, 12000);
            assert.equal(slow.aborted, 0);
        }
        for (const step of [{ ...drop, delay: 1001 }, { abort: true }, { bodyAbort: true },
            { status: 500 }, { status: 409, bodyError: true }, { status: 206, bodyError: true }, { invalid: true }]) {
            const r = await replay([step]);
            assert.deepEqual(r.reads, [0]);
            assert.equal(r.loaded, null);
            assert.equal(r.toast, 'Failed to load config');
        }
    });

    test('retry includes a body deadline, never applies stale or invalid data, and works alongside Wi-Fi scans', async () => {
        assert.equal((await replay([drop], { tab: 'connection' })).loaded, 250);
        for (const step of [{ delay: 5000 }, { bodyDelay: 5000 }, { bodyDelay: 5000, ignoreAbort: true },
            { invalid: true }, { data: { wifi_ssid: 'invalid' } }, { status: 409 }]) {
            const r = await replay([drop, step], { at: 210, act: w => w.loadConfig() });
            assert.deepEqual(r.reads, [0, 200]);
            assert.equal(r.ssid, '');
            assert.equal(r.toast, 'Failed to load config');
            if (!step.ignoreAbort && (step.delay || step.bodyDelay)) assert.equal(r.aborted, 1);
        }
    });

    test('hiding or a non-edit action keeps an untouched first GET but vetoes recovery', async () => {
        for (const act of [hideBriefly, pausePreview, stopSound, submit]) {
            const writes = act === stopSound ? [['POST', '/api/test/sound/stop']] : [];
            for (const at of [20, 120, 500]) {
                const r = await replay([slowOpening], { at, act });
                assert.deepEqual(r.reads, [0]);
                assert.deepEqual(r.writes, writes);
                assert.equal(r.aborted, 0);
                assert.equal(r.loaded, 650);
                assert.equal(r.brightness, '151');
                assert.equal(r.ssid, 'Saved');
            }
            for (const [steps, at, reads] of [
                [[{ ...slowOpening, bodyError: true }], 20, [0]],
                [[drop], 60, [0]],
                [[bodyStall], 500, [0]],
                [[drop, { bodyDelay: 750, ignoreAbort: true }], 275, [0, 200]]
            ]) {
                const r = await replay(steps, { at, act });
                assert.deepEqual(r.reads, reads);
                assert.deepEqual(r.writes, writes);
                assert.equal(r.loaded, null);
            }
        }
        for (const edit of [typeCity, (w, get) => { get('weather_city').value = 'Typed'; }]) {
            const r = await replay([{ ...slowOpening, ignoreAbort: true }], { act(w, get) {
                hideBriefly(w);
                w.setTimeout(() => edit(w, get), 450);
            } });
            assert.equal(r.city, 'Typed');
            assert.equal(r.loaded, null);
        }
    });

    test('save cannot write defaults before population or after failure, and a failed save is never retried', async () => {
        for (const steps of [[slowOpening], [drop, drop], [{ invalid: true }], [{ data: {} }]]) {
            const r = await replay(steps, { at: 400, act: submit });
            assert.deepEqual(r.writes, []);
        }
        const edited = await replay([{ ...slowOpening, ignoreAbort: true }], { act(w, get) {
            typeCity(w, get);
            w.setTimeout(() => submit(w, get), 1000);
        } });
        assert.equal(edited.city, 'Typed');
        assert.deepEqual(edited.writes, []);
        assert.equal(edited.toast, 'Failed to load config');
        for (const steps of [[], [drop]]) {
            const r = await replay(steps, { at: 400, act: submit });
            assert.deepEqual(r.writes, [['POST', '/api/config']]);
            assert.equal(r.toast, 'Network error');
        }
    });

    test('stop before dispatch and after headers on edits, reset or pagehide', async () => {
        assert.deepEqual((await replay([drop], { hidden: true })).reads, [0]);
        const interrupted = await replay([drop, { bodyDelay: 500 }], {
            at: 275, act: (w, get) => get('weather_city').dispatchEvent(new w.Event('change'))
        });
        assert.equal(interrupted.aborted, 1);
        assert.equal(interrupted.loaded, null);
        // Exercise the first body, backoff and retry, even when cancellation is ignored.
        for (const [steps, at, reads] of [
            [[drop], 10, [0]], [[drop], 60, [0]], [[drop, { bodyDelay: 100, ignoreAbort: true }], 275, [0, 200]],
            [[{ bodyDelay: 12000, ignoreAbort: true }], 10000, [0]],
            [[bodyStall], 15050, [0]], [[bodyStall, { bodyDelay: 2000, ignoreAbort: true }], 17000, [0, 15150]]
        ]) {
            for (const [act, expected] of [
                [typeCity, { city: 'Typed' }],
                [(w, get) => { get('weather_city').value = 'Restored'; }, { city: 'Restored' }],
                [(w, get) => { get('auto_brightness').checked = true; }],
                [(w, get) => { get('data_source').value = '1'; }],
                [(w, get) => get('auto_brightness').dispatchEvent(new w.Event('change'))],
                [(w, get) => get('brightness-increase').click(), { brightness: '41' }],
                [(w, get) => get('wifi-join-btn').click()],
                [w => w.dispatchEvent(new w.Event('pagehide'))],
                [(w, get) => get('config-form').reset()]
            ]) {
                const r = await replay(steps, { at, act });
                assert.deepEqual(r.reads, reads);
                assert.equal(r.loaded, null);
                assert.equal(r.ssid, '');
                assert.deepEqual(r.writes, expected?.writes || []);
                for (const [key, value] of Object.entries(expected || {})) assert.deepEqual(r[key], value);
            }
        }
    });
}
