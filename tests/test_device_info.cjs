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

function page() {
    const nodes = {}, requests = [], timers = new Map();
    const node = id => nodes[id] ??= {style:{}, appendChild(){}, addEventListener(){}};
    const document = {
        hidden:false, getElementById:node, querySelector:node, createElement:() => ({}),
        documentElement:{getAttribute(){}}, addEventListener(name, fn){this[name] = fn;},
    };
    function fetch(path, options = {}) {
        return new Promise((resolve, reject) => requests.push({path, method:options.method || 'GET', resolve, reject}));
    }
    vm.runInNewContext(script, {document, I18n, fetch, AbortController, performance,
        setTimeout(fn, ms){timers.set(fn, ms); return fn;}, clearTimeout(fn){timers.delete(fn);}});
    assert.deepEqual(requests.map(r => [r.method, r.path]), [
        ['GET','/api/status'], ['GET','/api/debug'], ['GET','/api/ota/status'],
    ]);
    return {requests, node, document, timers, value:id => node(id).textContent};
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
    assert.deepEqual([...timers.values()], [15000]);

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
            r => r.resolve({...response({...status, ...debug}), ok:false}),
            r => r.resolve({ok:true, json:async () => JSON.parse('{')}),
            r => r.resolve(response(null)),
            r => r.resolve(response([])),
        ]) {
            const {requests, value} = page();
            fail(requests[failed]);
            await settle();
            requests[1 - failed].resolve(response(failed === 0 ? debug : status));
            await settle();
            assert.equal(value('installation-id'), failed === 0 ? undefined : status.installation_id);
            assert.equal(value('mac'), failed === 1 ? undefined : debug.mac);
            assert.equal(requests.length, 3);
        }
    }
});
