// Run the page scripts with real fetch, an isolated loopback peer and a minimal DOM.
// A stalled first POST may already have been applied. Only the harness sends a
// different command, after the page has given control back to its user.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const vm = require('node:vm');
const {execFileSync} = require('node:child_process');
const {setTimeout: wait} = require('node:timers/promises');

function scripts(source, page) {
    const read = name => {
        const file = 'data/www/' + name;
        if (fs.existsSync(source)) return fs.readFileSync(path.join(source, file), 'utf8');
        return execFileSync('git', ['show', source + ':' + file], {encoding: 'utf8'});
    };
    const inline = [...read(page + '.html').matchAll(/<script>([\s\S]*?)<\/script>/g)].pop()[1];
    return [read('glucose-format.js'), inline];
}

async function measure(page, code, fault, windowMs) {
    const nav = page === 'display';
    const posts = [], timers = new Set(), nodes = {}, buttons = [{}, {}];
    const node = () => ({
        value: 'First', textContent: '', style: {}, dataset: {}, querySelector: node,
        focus() {}, addEventListener() {}, setAttribute() {}, getAttribute() {}
    });
    const document = {
        hidden: false, documentElement: node(), body: {classList: {toggle() {}}},
        getElementById: id => nodes[id] ??= node(), querySelector: node,
        querySelectorAll: q => q === '.display-nav-btn' ? buttons : [], addEventListener() {}
    };
    const server = http.createServer(async (req, res) => {
        if (req.method !== 'POST') {
            res.end('{"glucose_display_locked":false,"valid":false}');
            return;
        }
        let body = '';
        for await (const chunk of req) body += chunk;
        posts.push(nav ? req.url : JSON.parse(body).text);
        if (posts.length === 1) {
            if (fault === 'headers') return;
            if (fault === 'drop') return req.socket.destroy();
            if (fault === 'body') {
                res.writeHead(nav ? 200 : 403, {'content-type': 'application/json'});
                res.write('{');
                return;
            }
        }
        await wait(100);
        res.end('{"mode":"TIME","locked":false}');
    });
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    const origin = 'http://127.0.0.1:' + server.address().port;
    const track = timer => { timers.add(timer); return timer; };
    const context = vm.createContext({
        document, AbortController, performance, Date,
        I18n: {text(n, v) { n.textContent = v; }, message: s => s, t: s => s},
        startLiveDisplay: () => ({refresh() {}}),
        setTimeout: (fn, ms) => track(setTimeout(fn, ms)),
        setInterval: (fn, ms) => track(setInterval(fn, ms)), clearTimeout, clearInterval,
        fetch: (url, options) => fetch(origin + url, options)
    });
    try {
        for (const script of code) vm.runInContext(script, context);
        await wait(300);
        const button = nav ? buttons[0] : nodes['send-btn'];
        const start = performance.now();
        const elapsed = () => Math.round(performance.now() - start);
        const invoke = direction => nav ? context.changeDisplay(direction) : context.sendMsg();
        const send = invoke('next');
        const result = await Promise.race([
            send.then(() => true),
            new Promise(resolve => track(setTimeout(() => resolve(false), windowMs)))
        ]);
        const available = elapsed();
        assert.deepEqual(posts, [nav ? '/api/display/next' : 'First']);
        if (!result) {
            console.log(page, fault, 'unsettled after', available, 'ms, disabled', button.disabled);
            return;
        }
        assert.equal(button.disabled, false);
        if (!nav) nodes.msg.value = 'Second';
        await invoke('prev');
        assert.deepEqual(posts, nav ? ['/api/display/next', '/api/display/prev'] : ['First', 'Second']);
        assert.equal(button.disabled, false);
        console.log(page, fault, 'available', available, 'ms, next acknowledged', elapsed(), 'ms');
    } finally {
        server.close();
        server.closeAllConnections();
        await wait(50);
        timers.forEach(clearTimeout);
    }
}

const [, , page, ...sources] = process.argv;
assert.ok(['display', 'notify'].includes(page) && sources.length, 'Pass display or notify and revisions or directories');
(async () => {
    for (const source of sources) {
        console.log(source);
        const code = scripts(source, page);
        await Promise.all(['ok', 'drop', 'headers', 'body'].map(fault =>
            measure(page, code, fault, Number(process.env.WINDOW_MS ?? 120000))));
    }
})();
