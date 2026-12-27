// Run the shipped page scripts with each revision's own offline test harness.
// From a checkout of #350, #352 or a descendant, pass "display" or "device".
const fs = require('node:fs');
const path = require('node:path');
const {createRequire} = require('node:module');
const assert = require('node:assert/strict');

const display = process.argv[2] === 'display';
assert.ok(display || process.argv[2] === 'device');
const fixture = path.resolve(display ? 'tests/test_dashboard_capabilities.cjs' : 'tests/test_device_info.cjs');
const code = fs.readFileSync(fixture, 'utf8').split(/^test\(/m)[0];
const harness = new Function('require', code + '\nreturn ' +
    (display ? '{dashboard,reading,settle}' : '{page,status,debug,ota,response,settle}'))(createRequire(fixture));

async function run(kind, endpoint) {
    const p = display ? harness.dashboard() : harness.page();
    const initial = display ? p.config : p.requests[endpoint];
    const key = display ? 'url' : 'path';
    const requests = () => p.requests.filter(r => r[key] === initial[key]);
    const payload = display ? {use_mmol:true,weather_enabled:true,has_weather_api_key:true}
        : [harness.status,harness.debug][endpoint];
    const reply = (r, value) => display ? r.reply(value) : r.resolve(harness.response(value));
    const loaded = () => display ? !p.node('capability-section').hidden : p.value(endpoint ? 'mac' : 'ip');
    if (display) p.status.reply(harness.reading);
    else {
        reply(p.requests[1-endpoint], endpoint ? harness.status : harness.debug);
        reply(p.requests[2], harness.ota);
    }
    await harness.settle();
    let now = kind === 'slow' ? 12000 : 50;
    await p.advance(now);
    if (kind === 'drop' || kind === 'switch') initial.reject(new TypeError('lost'));
    if (kind === 'body') initial.resolve({ok:true,json:async () => {throw new TypeError('lost body')}});
    if (kind === 'silentBody') reply(initial, new Promise(() => {}));
    if (kind === 'good' || kind === 'slow') reply(initial, payload);
    await harness.settle();
    let sent = false;
    for (; now < 180000 && !loaded(); now += 50) {
        const pending = requests()[1];
        if (pending && !sent) {
            sent = true;
            if (kind === 'switch') p.document.hidden = true;
            reply(pending, payload);
        }
        await p.advance(50);
        await harness.settle();
        if (kind === 'switch') p.document.hidden = false;
    }
    if (display && loaded()) assert.equal(p.node('unit-label').textContent, 'mmol/L');
    if (!display && loaded()) assert.equal(loaded(), endpoint ? payload.mac : payload.wifi_ip);
    assert.ok(requests().length <= 2);
    console.log(initial[key], kind, loaded() ? now : '>180000', 'ms', requests().length, 'GETs');
}

(async () => {
    for (const endpoint of display ? [0] : [0,1]) {
        for (const kind of ['good','slow','drop','body','silentHeaders','silentBody']) {
            await run(kind, endpoint);
        }
        if (display) await run('switch', endpoint);
    }
})();
