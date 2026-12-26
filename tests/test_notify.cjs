const assert = require('node:assert/strict');
const fs = require('node:fs');
const { test } = require('node:test');
const vm = require('node:vm');

const html = fs.readFileSync('data/www/notify.html', 'utf8');
const script = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)]
    .find(match => match[1].includes('function sendMsg'))[1];
const click = html.match(/id="send-btn"[^>]*onclick="([^"]+)"/)[1];
const settle = () => new Promise(resolve => setImmediate(resolve));

function page() {
    const posts = [], timers = new Set();
    const msg = { value: '', focus() {}, addEventListener(name, fn) { this[name] = fn; } };
    const button = { disabled: false }, feedback = {};
    const elements = { msg, 'send-btn': button, feedback };
    const context = vm.createContext({
        document: { getElementById: id => elements[id] },
        I18n: { text(element, text) { element.textContent = text; } },
        fetch(url, options) {
            return new Promise((resolve, reject) => {
                posts.push({ url, method: options.method, body: JSON.parse(options.body), resolve, reject });
            });
        },
        setTimeout(fn) { timers.add(fn); return fn; },
        clearTimeout(fn) { timers.delete(fn); },
    });
    vm.runInContext(script, context);
    return {
        msg, button, feedback, posts, timers,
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
        assert.equal(feedback.textContent, failure);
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
