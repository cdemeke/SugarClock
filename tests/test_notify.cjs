const assert = require('node:assert/strict');
const fs = require('node:fs');
const { test } = require('node:test');
const vm = require('node:vm');

const html = fs.readFileSync('data/www/notify.html', 'utf8');
const script = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)]
    .find(match => match[1].includes('function sendMsg'))[1];
const click = html.match(/id="send-btn"[^>]*onclick="([^"]+)"/)[1];
const settle = () => new Promise(resolve => setImmediate(resolve));

const unconfirmed = 'Delivery unknown. Check the clock before resending.';

function page({ abortSupported = true } = {}) {
    let now = 0;
    const posts = [], timers = new Map();
    const msg = { value: '', focus() {}, addEventListener(name, fn) { this[name] = fn; } };
    const button = { disabled: false }, feedback = {};
    const elements = { msg, 'send-btn': button, feedback };
    const context = vm.createContext({
        AbortController: abortSupported ? AbortController : undefined,
        document: { getElementById: id => elements[id] },
        I18n: require('./i18n_harness.cjs'),
        fetch(url, options) {
            return new Promise((resolve, reject) => {
                const { method, signal, body } = options;
                posts.push({ url, method, signal, body: JSON.parse(body), resolve, reject });
            });
        },
        setTimeout(fn, delay) { timers.set(fn, now + delay); return fn; },
        clearTimeout(fn) { timers.delete(fn); },
    });
    vm.runInContext(script, context);
    return {
        msg, button, feedback, posts, timers,
        async advance(ms) {
            now += ms;
            for (const [fn, deadline] of timers) {
                if (deadline > now) continue;
                timers.delete(fn);
                fn();
                await settle();
            }
        },
        enter: (repeat = false) => msg.keydown({ key: 'Enter', repeat }),
        // Invoke the handler even when disabled to verify the shared guard.
        send: () => vm.runInContext(click, context),
    };
}

test('a fast send trims the message and clears an unchanged draft', async () => {
    const { msg, button, feedback, posts, send } = page();
    msg.value = '  ';
    send();
    assert.equal(posts.length, 0);
    msg.value = '  Hello  ';
    const done = send();
    assert.equal(posts.length, 1);
    assert.equal(posts[0].url, '/api/notify');
    assert.equal(posts[0].method, 'POST');
    assert.deepEqual(posts[0].body, { text: 'Hello' });
    posts[0].resolve({ ok: true });
    await done;
    assert.equal(msg.value, '');
    assert.equal(feedback.textContent, 'Sent!');
    assert.equal(button.disabled, false);
});

test('a slow send ignores duplicate events and preserves the next draft', async () => {
    const { msg, button, posts, timers, enter, send } = page();
    msg.value = 'First';
    enter();
    assert.equal(button.disabled, true);
    for (let i = 1; i < 50; i++) enter(true);
    msg.value = 'Next';
    enter();
    send();
    assert.equal(posts.length, 1);
    assert.deepEqual(posts[0].body, { text: 'First' });
    posts[0].resolve({ ok: true });
    await settle();
    enter(true);
    assert.equal(posts.length, 1);
    assert.equal(msg.value, 'Next');
    assert.equal(timers.size, 1);
    enter();
    assert.equal(posts.length, 2);
    assert.deepEqual(posts[1].body, { text: 'Next' });
    posts[1].resolve({ ok: true });
    await settle();
    assert.equal(timers.size, 1);
});

for (const failure of ['Network error', 'Notifications disabled']) {
    test(failure + ' allows a deliberate retry without replaying held Enter', async () => {
        const { msg, button, feedback, posts, enter } = page();
        msg.value = 'Hello';
        enter();
        if (failure === 'Network error') posts[0].reject(new Error('connection dropped'));
        else posts[0].resolve({ ok: false, json: async () => ({ error: failure }) });
        await settle();
        assert.equal(button.disabled, false);
        assert.equal(feedback.textContent, failure === 'Network error' ? unconfirmed : failure);
        assert.equal(msg.value, 'Hello');
        enter(true);
        assert.equal(posts.length, 1);
        enter();
        assert.equal(posts.length, 2);
        assert.deepEqual(posts[1].body, { text: 'Hello' });
        posts[1].resolve({ ok: true });
        await settle();
        assert.equal(feedback.textContent, 'Sent!');
        assert.equal(msg.value, '');
    });
}

for (const stall of ['headers', 'error body']) {
    test('one deadline covers stalled ' + stall + ' even if abort is ignored', async () => {
        const { msg, button, feedback, posts, timers, enter, send, advance } = page();
        msg.value = 'First';
        enter();
        await advance(9000);
        let finishLate;
        if (stall === 'error body') {
            posts[0].resolve({ ok: false, json: () => new Promise(resolve => {
                finishLate = () => resolve({ error: 'Notifications disabled' });
            }) });
            await settle();
            assert.equal(typeof finishLate, 'function');
        } else {
            finishLate = () => posts[0].resolve({ ok: true });
        }
        await advance(999);
        assert.equal(button.disabled, true);
        enter();
        send();
        if (stall === 'error body') msg.value = 'Next';
        await advance(1);
        assert.equal(button.disabled, false);
        assert.equal(button.textContent, 'Send');
        assert.equal(posts[0].signal.aborted, true);
        assert.equal(msg.value, stall === 'headers' ? 'First' : 'Next');
        assert.equal(feedback.textContent, unconfirmed);
        assert.ok(require('../web/i18n/sources.json').device.includes(feedback.textContent));
        assert.equal(timers.size, 0);
        enter(true);
        assert.equal(posts.length, 1);

        msg.value = 'Next';
        enter();
        assert.deepEqual(posts.map(post => post.body.text), ['First', 'Next']);
        assert.equal(timers.size, 1);
        // A late success must not even clear a retyped copy of the original draft.
        msg.value = 'First';
        finishLate();
        await settle();
        assert.equal(msg.value, 'First');
        assert.equal(button.disabled, true);
        assert.equal(button.textContent, 'Sending...');
        assert.equal(feedback.textContent, '');
        assert.equal(posts[1].signal.aborted, false);
        posts[1].resolve({ ok: true });
        await settle();
        assert.equal(feedback.textContent, 'Sent!');
        assert.equal(msg.value, 'First');
        await advance(3000);
        assert.equal(timers.size, 0);
    });
}

test('without AbortController a late disconnect cannot replace the next result', async () => {
    const { msg, feedback, posts, send, advance } = page({ abortSupported: false });
    msg.value = 'First';
    send();
    await advance(10000);
    assert.equal(feedback.textContent, unconfirmed);
    msg.value = 'Next';
    const next = send();
    posts[1].resolve({ ok: true });
    await next;
    posts[0].reject(new Error('connection dropped'));
    await settle();
    assert.equal(feedback.textContent, 'Sent!');
});

for (const ok of [true, false]) {
    test('a slow ' + (ok ? 'success' : 'rejection') + ' wins before the deadline', async () => {
        const { msg, button, feedback, posts, timers, enter, advance } = page();
        msg.value = 'Hello';
        enter();
        await advance(9999);
        posts[0].resolve({ ok, json: async () => ({ error: 'Notifications disabled' }) });
        await settle();
        await advance(1);
        assert.equal(button.disabled, false);
        assert.equal(posts[0].signal.aborted, false);
        assert.equal(feedback.textContent, ok ? 'Sent!' : 'Notifications disabled');
        assert.equal(msg.value, ok ? '' : 'Hello');
        assert.equal(timers.size, 1);
        await advance(3000);
        assert.equal(timers.size, 0);
    });
}
