// Run with Node 22 and the repository browser-test dependencies in NODE_PATH.
// Measure the production refresh handler and mocked JSON responses, excluding layout.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const {setImmediate: settle} = require('node:timers/promises');

function picker(source) {
    const read = file => fs.existsSync(source)
        ? fs.readFileSync(path.join(source, file), 'utf8')
        : execFileSync('git', ['show', source + ':' + file], {encoding:'utf8'});
    // Reuse the actual #234 mock API, including token and device responses.
    const fixture = read('tests/browser/fleet-tokens.cjs').split("test('hidden picker")[0];
    const factory = new Function('require', 'load',
        fixture.replace(/^const read = .*;$/m, 'const read = load;') +
        '\nreturn boot({after(){}}, {checked:true})');
    return factory(require, file => read('fleet/sugarfleet/' + file));
}

async function measure(sources, n) {
    const pages = sources.map(picker);
    let list = Array.from({length:n}, (_, i) => ({
        installation_id:String(i).padStart(8,'0') + '-1234-1234-1234-000000000000',
        friendly_name:'Shelf ' + i, blocked_at:null, connectivity:'online', firmware_version:'0.3.2'
    }));
    const selected = list[0].installation_id;
    for (const page of pages) {
        page.api.devices = list;
        await page.start();
        page.boxes()[0].checked = true;
        page.search('shelf 1');
    }
    try {
        for (const scenario of ['reorder', 'rename', 'connectivity']) {
            const times = [[], []];
            const k = Math.ceil(n / 100);
            for (let i = 0; i < 9; i++) {
                list = list.slice(-k).concat(list.slice(0, -k));
                if (scenario === 'rename') {
                    for (let j=0; j<k; j++) list[j].friendly_name = 'New <' + i + '> ' + j;
                }
                if (scenario === 'connectivity') {
                    for (const item of list) item.connectivity = i % 2 ? 'online' : 'offline';
                }
                for (const side of [i%2, 1-i%2]) {
                    const p = pages[side];
                    p.api.devices = list;
                    const before = p.api.requests.length;
                    const start = performance.now();
                    p.get('refresh-tokens').click();
                    await settle();
                    if (i >= 2) times[side].push(performance.now() - start);
                    assert.equal(p.api.requests.length, before + 2);
                    assert.equal(p.get('create-token').disabled, false);
                    assert.equal(p.list.firstElementChild.firstElementChild.value, list[0].installation_id);
                }
            }
            const snapshots = pages.map(p => p.boxes().map(box =>
                [box.value, box.checked, box.parentNode.hidden, box.parentNode.textContent]));
            assert.deepEqual(snapshots[0], snapshots[1]);
            assert.deepEqual(snapshots[1].map(s => s[0]), list.map(item => item.installation_id));
            assert.deepEqual(snapshots[1].filter(s => s[1]).map(s => s[0]), [selected]);
            const ms = times.map(samples => samples.sort((a,b) => a-b)[3]);
            console.log(n, scenario, ...ms.map(t => t.toFixed(2)), (ms[0]/ms[1]).toFixed(2) + 'x');
        }
    } finally {
        for (const page of pages) page.window.close();
    }
}

(async () => {
    const [base, revision, ...sizes] = process.argv.slice(2);
    assert.ok(base && revision && sizes.length, 'Pass two revisions or directories and one or more sizes');
    for (const size of sizes) await measure([base, revision], Number(size));
})();
