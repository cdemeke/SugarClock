// Run the production Device page with controllable response headers and bodies.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const I18n = require('./i18n_harness.cjs');

const html = fs.readFileSync('data/www/device.html', 'utf8');
const script = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)]
    .find(match => match[1].includes('function loadOta('))[1];
const status = {wifi_ip:'192.168.1.3', installation_id:'SC-test', firmware_version:'1.2.3'};
const debug = {mac:'AA:BB:CC:DD:EE:FF', wifi_rssi:-61, free_heap:2048, fs_used:512,
    fs_total:4096, battery_voltage:4.1, battery_percent:0, uptime_sec:90120};
const ota = {current_version:'1.2.3', state:'idle', auto_update_hour:4};
const response = body => ({ok:true, json:async () => body});
const settle = () => new Promise(resolve => setImmediate(resolve));

function page(hidden = false) {
    let now = 0;
    const nodes = {}, requests = [], timers = new Map();
    const node = id => nodes[id] ??= {style:{}, appendChild(){}, addEventListener(){}};
    const document = {
        hidden, getElementById:node, querySelector:node, createElement:() => ({}),
        documentElement:{getAttribute(){}}, addEventListener(name, fn){this[name] = fn;},
    };
    function fetch(path, options = {}) {
        return new Promise((resolve, reject) => requests.push({path, method:options.method || 'GET', signal:options.signal, cache:options.cache, resolve, reject}));
    }
    vm.runInNewContext(script, {document, I18n, fetch, AbortController, performance:{now:()=>now},
        setTimeout(fn, ms){timers.set(fn, now+ms); return fn;}, clearTimeout(fn){timers.delete(fn);}});
    assert.deepEqual(requests.map(r => [r.method, r.path]), hidden ? [] : [
        ['GET','/api/status'], ['GET','/api/debug'], ['GET','/api/ota/status'],
    ]);
    async function advance(ms) {
        const end = now + ms;
        await settle();
        while (timers.size) {
            const [fn, due] = [...timers].sort((a,b)=>a[1]-b[1])[0];
            if (due > end) break;
            timers.delete(fn);
            now = due;
            fn();
            await settle();
        }
        now = end;
    }
    function hide(value) {
        document.hidden = value;
        document.visibilitychange();
    }
    return {requests, node, document, timers, advance, hide, value:id => node(id).textContent};
}

test('status renders before debug headers, and late diagnostics fill in every value', async () => {
    const {requests, value} = page();
    requests[0].resolve(response(status));
    await settle();
    assert.equal(value('ip'), status.wifi_ip);
    assert.equal(value('installation-id'), status.installation_id);
    assert.equal(value('fw-version'), 'v1.2.3');
    assert.equal(value('mac'), undefined);

    requests[1].resolve(response(debug));
    await settle();
    const expected = {mac:debug.mac, rssi:'-61 dBm', 'free-heap':'2.0 KB', 'fs-used':'512 B',
        'fs-total':'4.0 KB', 'bat-v':'4.10V', 'bat-pct':'0%', uptime:'1d 1h 2m'};
    for (const [id, text] of Object.entries(expected)) assert.equal(value(id), text, id);
    assert.equal(value('ip'), status.wifi_ip);
    assert.equal(requests.length, 3);
});

test('debug and OTA refresh independently while a legacy status body is pending', async () => {
    const {requests, value, document, timers, node} = page();
    let finish;
    const body = new Promise(resolve => {finish = resolve;});
    requests[0].resolve(response(body));
    requests[1].resolve(response(debug));
    requests[2].resolve(response(ota));
    await settle();
    assert.equal(value('mac'), debug.mac);
    assert.equal(value('bat-pct'), '0%');
    assert.equal(value('ip'), undefined);
    assert.equal(value('ota-current'), 'v1.2.3');
    assert.deepEqual([...timers.values()], [15000, 15000]); // Status deadline and idle OTA poll.

    document.hidden = true;
    document.visibilitychange();
    document.hidden = false;
    document.visibilitychange();
    assert.deepEqual(requests.slice(3).map(r => [r.method, r.path]), [['GET','/api/ota/status']]);
    requests[3].resolve(response({...ota, state:'checking'}));
    finish({wifi_ip:status.wifi_ip});
    await settle();
    assert.equal(value('ip'), status.wifi_ip);
    assert.equal(value('installation-id'), 'Unavailable');
    assert.equal(value('fw-version'), 'v1.2.3');
    assert.equal(node('ota-install-btn').disabled, true);
    assert.deepEqual([...timers.values()], [2000]);
});

test('a failed read leaves its fields untouched without suppressing the other group', async () => {
    for (const failed of [0, 1]) {
        for (const fail of [
            r => r.reject(Error('offline')),
            r => r.reject(new DOMException('aborted', 'AbortError')),
            r => r.resolve({ok:true, json:async () => {throw new DOMException('aborted', 'AbortError');}}),
            r => r.resolve({...response({...status, ...debug}), ok:false}),
            r => r.resolve({ok:true, json:async () => JSON.parse('{')}),
            r => r.resolve(response(null)),
            r => r.resolve(response([])),
            r => r.resolve(response({wifi_ip:{toString:null},mac:{toString:null}})),
        ]) {
            const {requests, value, advance} = page();
            fail(requests[failed]);
            await settle();
            requests[1 - failed].resolve(response(failed === 0 ? debug : status));
            await advance(180000);
            assert.equal(value('installation-id'), failed === 0 ? undefined : status.installation_id);
            assert.equal(value('mac'), failed === 1 ? undefined : debug.mac);
            assert.equal(requests.length, 3);
        }
    }
});

for (const stage of ['headers', 'body']) {
    test(`a transport loss during ${stage} retries only the affected GET after 250 ms`, async () => {
        for (const missed of [0, 1]) {
            const {requests, value, advance} = page();
            await advance(50);
            if (stage === 'headers') requests[missed].reject(new TypeError('offline'));
            else requests[missed].resolve({ok:true, json:async () => {throw new TypeError('truncated');}});
            requests[1-missed].resolve(response(missed ? status : debug));
            requests[2].resolve(response({...ota, current_version:'2.0'}));
            await advance(249);
            assert.equal(requests.length, 3);
            assert.equal(value('installation-id'), missed ? status.installation_id : undefined);
            assert.equal(value('mac'), missed ? undefined : debug.mac);
            await advance(1);
            assert.deepEqual(requests.slice(3).map(r=>[r.method,r.path]), [['GET', requests[missed].path]]);
            assert.equal(requests[3].cache, 'no-store');
            await advance(50);
            requests[3].resolve(response(missed ? debug : status));
            await settle();
            assert.equal(value('installation-id'), status.installation_id);
            assert.equal(value('mac'), debug.mac);
            assert.equal(value('fw-version'), 'v2.0');
        }
    });

    test(`a stall during ${stage} gets one recovery and a late original cannot replace it`, async () => {
        for (const missed of [0, 1]) {
            const {requests, value, advance} = page();
            const first = requests[missed];
            let finish = data => first.resolve(response(data));
            await advance(50);
            if (stage === 'body') first.resolve(response(new Promise(resolve => {finish = resolve;})));
            requests[1-missed].resolve(response(missed ? status : debug));
            requests[2].resolve(response({...ota, current_version:'2.0'}));
            await advance(14949);
            assert.equal(requests.length, 3);
            assert.equal(first.signal.aborted, false);
            assert.equal(value('ip'), missed ? status.wifi_ip : undefined);
            assert.equal(value('mac'), missed ? undefined : debug.mac);
            await advance(1);
            assert.equal(first.signal.aborted, true);
            await advance(250);
            assert.deepEqual(requests.slice(3).map(r=>[r.method,r.path]), [
                ['GET','/api/ota/status'], ['GET',first.path],
            ]);
            await advance(50);
            requests[4].resolve(response(missed ? debug : status));
            await settle();
            assert.equal(value(missed ? 'mac' : 'ip'), missed ? debug.mac : status.wifi_ip);
            finish({wifi_ip:'stale', mac:'stale', firmware_version:'old'});
            await advance(180000);
            assert.equal(value('ip'), status.wifi_ip);
            assert.equal(value('mac'), debug.mac);
            assert.equal(value('fw-version'), 'v2.0');
            assert.equal(requests.length, 5);
        }
    });
}

test('valid 12-second headers and bodies render without a second GET', async () => {
    const {requests, advance, value, timers} = page();
    let finish;
    requests[1].resolve(response(new Promise(resolve=>{finish=resolve;})));
    await advance(12000);
    finish(debug);
    requests[0].resolve(response(status));
    await settle();
    assert.equal(value('mac'), debug.mac);
    assert.equal(value('ip'), status.wifi_ip);
    assert.equal(timers.size, 0);
    await advance(180000);
    assert.equal(requests.length, 3);
});

test('a hide retires recovery but leaves a valid original usable past the deadline', async () => {
    const {requests, advance, value, hide} = page();
    hide(true);
    hide(false);
    await advance(16000);
    requests[0].resolve(response(status));
    requests[1].reject(new TypeError());
    await advance(180000);
    assert.equal(value('ip'), status.wifi_ip);
    assert.equal(requests.filter(r=>r.path!=='/api/ota/status').length, 2);
});

test('two stalls followed by another stall and a broken body exhaust both budgets', async () => {
    const {requests, advance, value, timers} = page();
    requests[1].resolve(response(new Promise(()=>{})));
    await advance(15250);
    assert.deepEqual(requests.slice(3).map(r=>[r.method,r.path]), [['GET','/api/status'], ['GET','/api/debug']]);
    requests[4].resolve({ok:true, json:async () => {throw new TypeError('truncated');}});
    await advance(10000);
    assert.equal(requests[3].signal.aborted, true);
    requests[3].resolve(response(status));
    await advance(180000);
    assert.equal(value('ip'), undefined);
    assert.equal(value('mac'), undefined);
    assert.equal(requests.length, 5);
    assert.equal(timers.size, 0);
});

test('two fast failures get one retry each even if the clock stays offline', async () => {
    const {requests, value, advance} = page();
    await advance(499);
    requests[0].reject(new TypeError());
    requests[1].reject(new TypeError());
    await advance(250);
    assert.deepEqual(requests.slice(3).map(r=>[r.method,r.path]), [['GET','/api/status'], ['GET','/api/debug']]);
    requests[3].reject(new TypeError());
    requests[4].reject(new TypeError());
    await advance(60000);
    assert.equal(requests.filter(r=>r.path!=='/api/ota/status').length, 4);
    assert.equal(value('installation-id'), undefined);
    assert.equal(value('mac'), undefined);
});

test('a transport loss after 500 ms still gets its own recovery', async () => {
    const {requests, value, advance} = page();
    requests[0].reject(new TypeError());
    await advance(500);
    requests[1].reject(new TypeError());
    requests[3].resolve(response({wifi_ip:status.wifi_ip}));
    await advance(250);
    assert.equal(requests.length, 5);
    assert.equal(requests[4].path, '/api/debug');
    requests[4].resolve(response(debug));
    await settle();
    assert.equal(value('ip'), status.wifi_ip);
    assert.equal(value('installation-id'), 'Unavailable');
    assert.equal(value('mac'), debug.mac);
});

test('recovered legacy responses still use the missing field fallbacks', async () => {
    const {requests, value, advance} = page();
    requests[0].reject(new TypeError());
    requests[1].reject(new TypeError());
    requests[2].resolve(response(ota));
    await advance(250);
    requests[3].resolve(response({wifi_ip:status.wifi_ip}));
    requests[4].resolve(response({mac:debug.mac}));
    await advance(1000);
    assert.equal(value('ip'), status.wifi_ip);
    assert.equal(value('installation-id'), 'Unavailable');
    assert.equal(value('fw-version'), 'v1.2.3');
    assert.equal(value('mac'), debug.mac);
    assert.equal(value('bat-v'), '--');
    assert.equal(value('bat-pct'), '--');
    assert.equal(requests.length, 5);
});

test('an initially hidden page reads details only on its first visible opening', async () => {
    const {requests, hide, advance} = page(true);
    await advance(60000);
    assert.equal(requests.length, 0);
    hide(false);
    hide(true);
    hide(false);
    assert.deepEqual(requests.filter(r=>r.path!=='/api/ota/status').map(r=>r.path), ['/api/status','/api/debug']);
});

test('hiding before rejection or during the delay retires the retry even after return', async () => {
    for (const before of [true, false]) {
        const {requests, hide, advance} = page();
        if (!before) requests[1].reject(new TypeError());
        await advance(20);
        hide(true);
        hide(false);
        if (before) requests[1].reject(new TypeError());
        await advance(1000);
        assert.equal(requests.filter(r=>r.path==='/api/debug').length, 1);
    }
});

test('late retry bodies cannot render after hiding or timing out', async () => {
    for (const hidden of [true, false]) {
        const {requests, hide, advance, value} = page();
        requests[1].reject(new TypeError());
        await advance(250);
        let finish;
        requests[3].resolve(response(new Promise(resolve=>{finish=resolve;})));
        await settle();
        if (hidden) {
            hide(true);
            hide(false);
        } else {
            await advance(10000);
        }
        assert.equal(requests[3].signal.aborted, true);
        finish(debug);
        await settle();
        assert.equal(value('mac'), undefined);
        assert.equal(requests.filter(r=>r.path==='/api/debug').length, 2);
    }
});
