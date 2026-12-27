// Run from the repository root with Node. Pass "device" or "display" and Git
// revisions, or use --fixture for a combined checkout. All responses are local.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const {resolve} = require('node:path');
const I18n = require(resolve('tests/i18n_harness.cjs'));
const settle = () => new Promise(done => setImmediate(done));
const [page, ...revisions] = process.argv.slice(2);
assert(['device', 'display'].includes(page) && revisions.length, 'Pass device|display and revisions');
const fields = page === 'device'
    ? [['/api/debug', 'mac'], ['/api/status', 'installation-id']]
    : [['/api/config', 'weather']];

function scripts(revision) {
    const read = name => revision === '--fixture' ? fs.readFileSync('data/www/' + name, 'utf8')
        : execFileSync('git', ['show', revision + ':data/www/' + name], {encoding:'utf8'});
    const inline = [...read(page + '.html').matchAll(/<script>([\s\S]*?)<\/script>/g)].pop()[1];
    return [page === 'display' ? read('glucose-format.js') : '', inline].map(s => new vm.Script(s));
}

async function trial(code, path, key, rtt, losses) {
    let now = 0, first, calls = 0, active = 0;
    const timers = new Map(), nodes = {};
    const node = id => nodes[id] ??= {style:{}, dataset:{}, setAttribute(){}, getAttribute(){},
        appendChild(){}, addEventListener(){}};
    const card = node('weather');
    card.dataset.capability = 'weather_enabled';
    card.hidden = true;
    const document = {hidden:false, documentElement:node('root'), querySelector:node,
        createElement:node, getElementById:node, addEventListener(){},
        querySelectorAll:q => q === '[data-capability]' ? [card] : []};
    function later(fn, ms, every = 0) {
        const id = {};
        timers.set(id, {fn, at:now + ms, every});
        return id;
    }
    const status = {wifi_ip:'192.168.0.3', installation_id:'SC-test', firmware_version:'1.2.3',
        valid:true, glucose:131, data_age_sec:2, use_mmol:false};
    const replies = {
        '/api/status':status, '/api/debug':{mac:'12:34:56:78:90:AB'},
        '/api/config':{weather_enabled:true, use_mmol:false},
        '/api/ota/status':{state:'idle', current_version:'1.2.3', auto_update_hour:4}
    };
    function fetch(url, options = {}) {
        assert.equal(options.method || 'GET', 'GET');
        assert(Object.hasOwn(replies, url));
        const hit = url === path;
        if (hit) {
            assert.equal(++active, 1, 'overlapping reads');
            calls++;
        }
        const drop = hit && calls <= losses;
        return new Promise((accept, reject) => later(() => {
            if (hit) active--;
            if (drop) reject(new TypeError('offline'));
            else accept({ok:true, status:200, json:async () => replies[url]});
        }, rtt));
    }
    const ctx = vm.createContext({
        document, I18n, AbortController, TypeError, fetch, performance:{now:() => now},
        Date:{now:() => now}, setTimeout:later, setInterval:(fn, ms) => later(fn, ms, ms),
        clearTimeout:t => timers.delete(t), startLiveDisplay:() => ({refresh(){}})
    });
    for (const script of code) script.runInContext(ctx);
    await settle();
    function rendered() {
        if (key === 'weather') return !card.hidden && !node('capability-section').hidden;
        return node(key).textContent === (key === 'mac' ? replies[path].mac : status.installation_id);
    }
    // Drain a full simulated minute, even if the first result arrives immediately.
    while (timers.size) {
        const [id, timer] = [...timers].sort((a,b) => a[1].at - b[1].at)[0];
        if (timer.at > 60000) break;
        now = timer.at;
        if (timer.every) timer.at += timer.every;
        else timers.delete(id);
        timer.fn();
        await settle();
        if (first === undefined && rendered()) first = now;
    }
    assert(calls >= 1 && calls <= 2);
    if (losses === 0) {
        assert.equal(first, rtt);
        assert.equal(calls, 1);
    }
    if (losses >= 2) assert.equal(first, undefined);
    return [first ?? '>60000', calls];
}

(async () => {
    console.log('Revision, field, RTT, [first shown at ms, GET count] for 0, 1 and persistent losses');
    for (const rev of revisions) {
        const code = scripts(rev);
        for (const [path,key] of fields) {
            for (const ms of [20,50,100,300,800]) {
                const results = [];
                for (const losses of [0,1,Infinity]) results.push(await trial(code,path,key,ms,losses));
                console.log(rev, key, ms, JSON.stringify(results));
            }
        }
    }
})().catch(e => { console.error(e); process.exitCode = 1; });
