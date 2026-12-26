// Run the dashboard and frame client together. A cancelled transport can still
// deliver its headers, body, or error, so abort deliberately leaves fetch pending.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {test} = require('node:test');
const source = file => fs.readFileSync(__dirname + '/../data/www/' + file, 'utf8');
const page = [...source('display.html').matchAll(/<script>([\s\S]*?)<\/script>/g)].pop()[1];
const settle = () => new Promise(resolve => setImmediate(resolve));
const body = value => new Uint8Array(768).fill(value).buffer;
const frame = (seq, mode, status = 200) => ({
    ok: status === 200, status, arrayBuffer: async () => body(seq),
    headers: new Headers({'X-Display-Sequence': String(seq), 'X-Display-Mode': mode, ETag: 'frame-' + seq})
});

function dashboard() {
    let now = 0, id = 0;
    const timers = new Map(), listeners = [], frames = [], posts = [], statuses = [], paints = [];
    const buttons = [{}, {}], nodes = {};
    const node = () => ({dataset:{}, style:{}, setAttribute(){}, getAttribute(){}});
    const document = {
        hidden:false, documentElement:node(), getElementById:key => nodes[key] ||= node(),
        querySelector:node, querySelectorAll:q => q === '.display-nav-btn' ? buttons : [],
        addEventListener(name, callback) { if (name === 'visibilitychange') listeners.push(callback); }
    };
    const context = vm.createContext({
        document, AbortController, performance:{now:() => now}, I18n:require('./i18n_harness.cjs'),
        MatrixDisplay:{draw:(_, rgb) => paints.push(rgb[0])},
        setInterval(){}, setTimeout(fn, ms) {timers.set(++id, {fn, at:now + ms}); return id;},
        clearTimeout:key => timers.delete(key),
        fetch:(url, options = {}) => new Promise((resolve, reject) => {
            const request = {...options, url, resolve, reject,
                json:(data, ok = true) => resolve({ok, json:async () => data})};
            if (url === '/api/display/frame') frames.push(request);
            else if (url === '/api/status') statuses.push(request);
            else if (url === '/api/config') request.json({});
            else posts.push(request);
        })
    });
    vm.runInContext(source('glucose-format.js'), context);
    vm.runInContext(source('live-display.js'), context);
    vm.runInContext(page, context);
    return {
        frames, posts, statuses, paints, nodes, buttons, change:context.changeDisplay,
        title:() => nodes['display-state'].textContent,
        sequence:() => nodes['live-display'].dataset.frameSequence,
        hide(hidden) {document.hidden = hidden; listeners.forEach(fn => fn());},
        async advance(ms) {
            await settle();
            const end = now + ms;
            for (;;) {
                const next = [...timers].sort((a,b) => a[1].at - b[1].at)[0];
                if (!next || next[1].at > end) break;
                timers.delete(next[0]);
                now = next[1].at;
                next[1].fn();
                await settle();
            }
            now = end;
        }
    };
}

for (const late of ['304', '204', 'body', 'error']) {
    test('successful navigation retires a pending ' + late, async () => {
        const d = dashboard();
        d.frames[0].resolve(frame(1, 'TIME'));
        await d.advance(250);
        const old = d.frames[1];
        let finish;
        if (late === 'body') {
            old.resolve({...frame(2, 'TIME'), arrayBuffer:() => new Promise(resolve => finish = resolve)});
            await settle();
        }
        d.change('next');
        d.statuses[0].json({glucose_display_locked:false});
        await settle();
        assert.ok(d.buttons.every(b => b.disabled));
        d.change('prev');
        assert.deepEqual(d.posts.map(p => [p.method, p.url]), [['POST', '/api/display/next']]);
        assert.ok(!old.signal.aborted);
        d.posts[0].json({mode:'WEATHER', locked:false});
        await d.advance(199);
        assert.ok(old.signal.aborted);
        assert.ok(d.buttons.every(b => !b.disabled));
        assert.equal(d.frames.length, 2);
        assert.equal(d.sequence(), '1');
        await d.advance(1);
        const fresh = d.frames[2];
        assert.equal(fresh.headers['If-None-Match'], 'frame-1');
        if (late === '304') old.resolve(frame(1, 'TIME', 304));
        if (late === '204') old.resolve({status:204});
        if (late === 'error') old.reject(Error('late abort'));
        if (late === 'body') finish(body(2));
        await d.advance(1600);
        assert.equal(d.title(), 'Weather');
        assert.equal(d.nodes['live-frame-status'].textContent, 'Live from your clock');
        assert.equal(d.frames.length, 3);
        assert.ok(!fresh.signal.aborted);
        fresh.resolve(frame(3, 'WEATHER'));
        await d.advance(250);
        assert.deepEqual(d.paints, [0, 1, 3]);
        assert.equal(d.sequence(), '3');
        assert.equal(d.frames[3].headers['If-None-Match'], 'frame-3');
        d.frames[3].resolve(frame(3, 'NOTIFY', 304));
        await settle();
        assert.equal(d.title(), 'Notification'); // A current 304 can legitimately change mode.
        assert.deepEqual(d.paints, [0, 1, 3]);
    });
}

test('a late body cannot overwrite newer pixels or restart polling after a drop', async () => {
    const d = dashboard();
    let finish;
    d.frames[0].resolve({...frame(4, 'TIME'), arrayBuffer:() => new Promise(resolve => finish = resolve)});
    await settle();
    d.change('prev');
    d.posts[0].json({mode:'WEATHER'});
    await d.advance(200);
    d.frames[1].resolve(frame(5, 'WEATHER'));
    await d.advance(250);
    finish(body(4));
    await d.advance(3000);
    assert.ok(d.frames[2].signal.aborted); // Only the current timeout survived.
    d.frames[2].reject(Error('timeout'));
    await d.advance(1499);
    assert.equal(d.frames.length, 3);
    await d.advance(1);
    assert.equal(d.frames.length, 4);
    assert.equal(d.frames[3].headers['If-None-Match'], 'frame-5');
    assert.equal(d.sequence(), '5');
    assert.equal(d.title(), 'Weather');
    assert.deepEqual(d.paints, [0, 5]);
    assert.equal(d.posts.length, 1);
});

test('a rejected or lost command leaves the original request usable', async () => {
    for (const locked of [false, true]) {
        const d = dashboard();
        d.change('prev');
        if (locked) d.posts[0].json({locked, error:'Locked'}, false);
        else d.posts[0].reject(Error('offline'));
        await d.advance(200);
        assert.equal(d.frames.length, 1);
        assert.ok(!d.frames[0].signal.aborted);
        d.frames[0].resolve(frame(1, 'TIME'));
        await d.advance(250);
        assert.equal(d.title(), 'Clock');
        assert.deepEqual(d.paints, [0, 1]);
        assert.equal(d.frames.length, 2);
        assert.equal(d.posts.length, 1);
        assert.ok(d.buttons.every(b => b.disabled === locked));
    }
});

test('hiding during the navigation delay defers refresh until visible', async () => {
    const d = dashboard();
    d.change('next');
    d.posts[0].json({mode:'WEATHER'});
    await d.advance(100);
    d.hide(true);
    await d.advance(5000);
    assert.equal(d.frames.length, 1);
    assert.equal(d.statuses.length, 1);
    d.hide(false);
    assert.equal(d.frames.length, 2);
    d.frames[0].resolve(frame(1, 'TIME'));
    d.frames[1].resolve(frame(2, 'WEATHER'));
    await settle();
    assert.equal(d.sequence(), '2');
    assert.equal(d.title(), 'Weather');
});

test('the next poll still runs if due before the 200 ms refresh', async () => {
    const d = dashboard();
    d.frames[0].resolve(frame(1, 'TIME'));
    await d.advance(200);
    d.change('next');
    d.posts[0].json({mode:'TIMER'});
    await d.advance(50);
    assert.equal(d.frames.length, 2);
    await d.advance(150);
    assert.equal(d.frames.length, 2); // No concurrent GET on a slow link.
    assert.ok(!d.frames[1].signal.aborted);
    d.frames[1].resolve(frame(1, 'TIMER', 304));
    await d.advance(250);
    assert.equal(d.sequence(), '1'); // Mode changed before the pixels were published.
    assert.deepEqual(d.paints, [0, 1]);
    d.frames[2].resolve(frame(2, 'TIMER'));
    await settle();
    assert.equal(d.sequence(), '2');
    assert.deepEqual(d.paints, [0, 1, 2]);
});
