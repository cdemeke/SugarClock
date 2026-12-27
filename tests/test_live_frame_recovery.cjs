const assert = require('node:assert/strict');
const {test} = require('node:test');
const vm = require('node:vm');
const source = require('node:fs').readFileSync(__dirname + '/../data/www/live-display.js', 'utf8');

const frame = (value = 1) => ({
    status: 200, ok: true, headers: {get: key => key === 'ETag' ? String(value) : null},
    arrayBuffer: async () => new Uint8Array(768).fill(value).buffer
});
const unchanged = {status: 304, headers: frame().headers};
const drop = () => new TypeError('network');
const bodyDrop = (error = drop()) => ({...frame(2), arrayBuffer: async () => { throw error; }});
const settle = () => new Promise(resolve => setImmediate(resolve));

function display() {
    let now = 0, id = 0, visibility;
    const timers = new Map(), reads = [], paints = [], status = {};
    const document = {hidden: false, addEventListener(_, fn) { visibility = fn; }, removeEventListener() {}};
    const context = vm.createContext({
        document, AbortController, performance: {now: () => now}, Date: {now: () => now},
        setTimeout(fn, ms) { timers.set(++id, {fn, at: now + ms}); return id; },
        clearTimeout(key) { timers.delete(key); },
        MatrixDisplay: {draw: (_, rgb) => paints.push([now, rgb[0]])},
        fetch: (url, options) => new Promise((resolve, reject) => reads.push({url, ...options, resolve, reject}))
    });
    vm.runInContext(source, context);
    const client = context.startLiveDisplay({canvas: {dataset: {}, setAttribute() {}}, status, onMode() {}});
    return {
        reads, paints, status, client, timers, matrix: context.MatrixDisplay,
        advance(ms) { now += ms; },
        hide() { document.hidden = true; visibility(); },
        async reply(result, ms = 30) {
            now += ms;
            const request = reads.at(-1);
            if (result instanceof Error) request.reject(result);
            else request.resolve(result);
            await settle();
        },
        next(delay) {
            assert.equal(timers.size, 1);
            const [[key, {fn, at}]] = timers;
            assert.equal(at - now, delay);
            timers.delete(key);
            now = at;
            fn();
        }
    };
}

test('a dropped conditional read advances one normal poll and paints fresh pixels', async () => {
    const d = display();
    await d.reply(frame());
    d.next(250);
    await d.reply(unchanged);
    d.next(250);
    await d.reply(drop());
    assert.match(d.status.textContent, /disconnected/);
    d.next(50);
    assert.equal(d.reads.at(-1).headers['If-None-Match'], '1');
    await d.client.refresh(); // Navigation during the retry cannot overlap the GET.
    assert.equal(d.reads.length, 4);
    await d.reply(frame(2));
    assert.deepEqual(d.paints, [[0, 0], [30, 1], [670, 2]]);
    assert.equal(d.status.textContent, 'Live from your clock');
    d.next(250);
});

test('cold start, waiting for data, and persistent outages keep the normal backoff', async () => {
    const d = display();
    await d.reply(drop());
    d.next(1500);
    await d.reply({status: 204});
    d.next(250);
    await d.reply(drop());
    d.next(1500);
    await d.reply(frame());
    d.next(250);
    await d.reply(drop());
    d.next(50);
    for (let i = 0; i < 40; ++i) {
        await d.reply(drop());
        d.next(1500);
    }
    await d.reply(unchanged);
    d.next(250);
    await d.reply(drop());
    d.next(1500);
    await d.reply(frame(2));
    d.next(250);
    await d.reply(drop());
    d.next(50);
});

test('even fresh paints cannot accelerate a second drop within five seconds', async () => {
    const d = display();
    for (const wait of [50, 1500, 1500, 1500, 50]) {
        await d.reply(frame());
        d.next(250);
        await d.reply(drop());
        d.next(wait);
    }
});

test('a manual refresh replaces the queued poll and a 204 clears eligibility', async () => {
    const d = display();
    await d.reply(frame());
    d.next(250);
    await d.reply(drop());
    const refresh = d.client.refresh();
    assert.equal(d.timers.size, 1); // Only the new request timeout remains.
    await d.reply(frame(2));
    await refresh;
    for (let i = 0; i < 20; ++i) {
        d.next(250);
        await d.reply({status: 204});
    }
    assert.match(d.status.textContent, /Waiting/);
    d.next(250);
    await d.reply(drop());
    d.next(1500);
});

test('a lost 200 body retries with the last painted ETag and shares the header cooldown', async () => {
    for (const [first, second] of [[bodyDrop(), drop()], [drop(), bodyDrop()]]) {
        const d = display();
        await d.reply(frame());
        d.next(250);
        await d.reply(first);
        assert.match(d.status.textContent, /disconnected/);
        assert.deepEqual(d.paints, [[0, 0], [30, 1]]);
        d.next(50);
        assert.equal(d.reads.at(-1).headers['If-None-Match'], '1');
        await d.reply(frame(2));
        assert.deepEqual(d.paints.at(-1), [390, 2]);
        d.next(250);
        await d.reply(second);
        d.next(1500);
    }
});

test('cold and repeated body losses need a fresh paint to accelerate', async () => {
    const d = display();
    await d.reply(bodyDrop());
    d.next(1500);
    await d.reply(frame());
    d.next(250);
    await d.reply(bodyDrop());
    d.next(50);
    for (let i = 0; i < 5; ++i) {
        await d.reply(bodyDrop());
        d.next(1500);
    }
    await d.reply(frame(2));
    d.next(250);
    await d.reply(bodyDrop());
    d.next(50);
});

test('the 250 ms limit and cancellation apply through the end of the body read', async () => {
    const headerTime = 30;
    for (const elapsed of [249, 250, 'hidden', 'timeout']) {
        const d = display();
        await d.reply(frame());
        d.next(250);
        let rejectBody;
        await d.reply({...frame(2), arrayBuffer: () => new Promise((_, reject) => { rejectBody = reject; })}, headerTime);
        if (elapsed === 'hidden') d.hide();
        else if (elapsed === 'timeout') d.next(3000 - headerTime);
        else d.advance(elapsed - headerTime);
        if (elapsed === 'hidden' || elapsed === 'timeout') assert.ok(d.reads.at(-1).signal.aborted);
        rejectBody(drop());
        await settle();
        if (elapsed === 'hidden') assert.equal(d.timers.size, 0);
        else d.next(elapsed === 249 ? 50 : 1500);
    }
});

test('HTTP, malformed data, processing, abort, and slow failures keep the backoff', async () => {
    for (const [result, ms] of [
        [{status: 503, ok: false}], [{...bodyDrop(), status: 206}],
        [bodyDrop(new Error('read failed'))], [bodyDrop(new DOMException('cancelled', 'AbortError'))],
        [{...frame(), arrayBuffer: () => { throw new TypeError('invalid receiver'); }}],
        [{...frame(), arrayBuffer: async () => new ArrayBuffer(767)}],
        [{...frame(), arrayBuffer: async () => Symbol('invalid pixels')}],
        [{...frame(), headers: {get() { throw new TypeError('bad metadata'); }}}],
        [new DOMException('cancelled', 'AbortError')], [drop(), 250], [drop(), 800]
    ]) {
        const d = display();
        await d.reply(frame());
        d.next(250);
        await d.reply(result, ms);
        d.next(1500);
    }
    const d = display();
    await d.reply(frame());
    d.next(250);
    d.next(3000);
    assert.ok(d.reads.at(-1).signal.aborted);
    await d.reply(drop());
    d.next(1500);
});

test('a render failure after a good frame backs off and drops the ETag', async () => {
    const d = display();
    await d.reply(frame());
    d.next(250);
    d.matrix.draw = () => { throw new TypeError('canvas unavailable'); };
    await d.reply(frame(2));
    assert.match(d.status.textContent, /could not render/);
    d.next(1500);
    assert.equal(d.reads.at(-1).headers['If-None-Match'], undefined);
});

test('hiding or stopping cancels an accelerated poll or a pending read', async () => {
    for (const pending of [true, false]) {
        for (const stop of [true, false]) {
            const d = display();
            await d.reply(frame());
            d.next(250);
            if (!pending) await d.reply(drop());
            if (stop) d.client.stop();
            else d.hide();
            if (pending) {
                assert.ok(d.reads.at(-1).signal.aborted);
                await d.reply(drop());
            }
            assert.equal(d.timers.size, 0);
            await d.client.refresh();
            assert.equal(d.reads.length, 2);
        }
    }
});
