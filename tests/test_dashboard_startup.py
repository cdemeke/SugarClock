from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]

# Run the dashboard's own status, config, navigation and visibility handlers.
HARNESS = r"""
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
let now = 0, sleep = 0;
const timers = new Map(), events = {}, nodes = {}, buttons = [{}, {}], reads = [], posts = [];
const node = () => ({style: {}, getAttribute() {}});
const document = {hidden: false, documentElement: node(), querySelector: node,
    getElementById: id => nodes[id] ||= node(),
    querySelectorAll: selector => selector === '.display-nav-btn' ? buttons : [],
    addEventListener: (event, fn) => events[event] = fn};
function schedule(fn, delay, repeat = 0) {
    timers.set(fn, {at: now + delay, repeat});
    return fn;
}
const settle = () => new Promise(resolve => setImmediate(resolve));
async function until(end) {
    await settle();
    for (;;) {
        const next = [...timers].sort((a,b) => a[1].at - b[1].at)[0];
        if (!next || next[1].at > end) break;
        const [fn, timer] = next;
        now = timer.at;
        if (timer.repeat) timer.at += timer.repeat;
        else timers.delete(fn);
        fn();
        await settle();
    }
    now = end;
}
const config = {};
const context = vm.createContext({document, I18n: require('./tests/i18n_harness.cjs'),
    startLiveDisplay: () => ({refresh() {}}), AbortController,
    Date: {now: () => now + sleep}, performance: {now: () => now},
    setTimeout: schedule, setInterval: (fn, delay) => schedule(fn, delay, delay),
    clearTimeout: fn => timers.delete(fn),
    fetch: (url, options = {}) => new Promise((resolve, reject) => {
        const req = {at: now, signal: options.signal, resolve, reject, reply: (body, ok = true) => resolve({ok, json: async () => body})};
        if (url === '/api/status') reads.push(req);
        else if (url === '/api/config') Object.assign(config, req);
        else if (options.method === 'POST') posts.push(req);
        options.signal?.addEventListener('abort', () => reject(options.signal.reason));
    })});
function load() {
    vm.runInContext(fs.readFileSync('data/www/glucose-format.js', 'utf8'), context);
    const html = fs.readFileSync('data/www/display.html', 'utf8');
    vm.runInContext([...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].pop()[1], context);
}
const value = () => nodes['glucose-value'].textContent;
const times = () => reads.map(r => r.at);
const reading = {valid: true, glucose: 109, data_age_sec: 8, use_mmol: false};
const drop = request => request.reject(new TypeError('fetch failed'));
const hide = hidden => { document.hidden = hidden; events.visibilitychange(); };
"""


@unittest.skipUnless(shutil.which('node'), 'Node required for dashboard startup')
class DashboardStartupTests(unittest.TestCase):
    def run_page(self, body, before=''):
        script = (HARNESS + '(async () => {' + before + 'load();' + body +
                  '})().catch(e => {console.error(e); process.exit(1);});')
        result = subprocess.run(['node', '-e', script], cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_first_drop_recovers_once_and_preserves_poll_schedule(self):
        self.run_page("""
            await until(30); drop(reads[0]); config.reply({use_mmol: true});
            await until(279); assert.deepEqual(times(), [0]);
            await until(310); assert.deepEqual(times(), [0, 280]);
            reads[1].reply(reading); await settle();
            assert.equal(value(), '109'); assert.equal(nodes['unit-label'].textContent, 'mg/dL');
            await until(5000); drop(reads[2]); await until(10000);
            assert.deepEqual(times(), [0, 280, 5000, 10000]);
        """)

    def test_continuous_loss_never_rearms_retry(self):
        self.run_page("""
            for (const at of [30, 310, 5030, 10030, 15030, 20030]) {
                await until(at); drop(reads.at(-1));
            }
            await until(24000);
            assert.deepEqual(times(), [0, 280, 5000, 10000, 15000, 20000]);
            assert.equal(value(), 'ERR');
        """)

    def test_only_fast_network_rejection_qualifies(self):
        for failure in [
            'reads[0].reply({}, false)', 'reads[0].reply(null)', 'reads[0].reply({valid:false})',
            'reads[0].resolve({ok:true, json:async () => {throw new TypeError("bad body")}})',
            'reads[0].reject(new DOMException("aborted", "AbortError"))',
            'await until(3500); drop(reads[0])',
            'await until(800); drop(reads[0])',
            'reads[0].resolve({ok:true, json:async () => JSON.parse("{")})',
            'drop(reads[0]); await settle(); sleep += 60000',
            'drop(reads[0]); await settle(); hide(true)',
        ]:
            with self.subTest(failure=failure):
                self.run_page(failure + '; await until(4999); assert.deepEqual(times(), [0]);')
        self.run_page('drop(reads[0]); await until(4999); assert.deepEqual(times(), [0]);',
                      before='document.hidden = true;')

    def test_visible_refresh_or_navigation_supersedes_queued_retry(self):
        self.run_page("""
            drop(reads[0]); await until(50); hide(true); hide(false);
            await until(500); assert.deepEqual(times(), [0, 50]);
        """)
        self.run_page("""
            drop(reads[0]); await until(100); context.changeDisplay('next');
            await until(300); posts[0].reply({mode:'TIME', locked:false});
            await until(900); assert.deepEqual(times(), [0, 500]); assert.equal(posts.length, 1);
        """)

    def test_late_retry_cannot_unlock_navigation_or_overwrite_a_new_poll(self):
        self.run_page("""
            drop(reads[0]); await until(300); context.changeDisplay('prev');
            posts[0].reply({locked:true, error:'Locked'}, false); await settle();
            reads[1].reply({...reading, glucose_display_locked:false}); await settle();
            assert(buttons.every(button => button.disabled));
            assert.equal(nodes['display-control-status'].textContent, 'Locked');
        """)
        for late in ['finish({...reading, glucose:99})', 'fail(new TypeError("body lost"))']:
            with self.subTest(late=late):
                self.run_page("""
                    drop(reads[0]); await until(300);
                    let finish, fail;
                    reads[1].resolve({ok:true, json: () => new Promise((a,b) => {
                        finish=a; fail=b;
                        reads[1].signal?.addEventListener('abort', () => fail(reads[1].signal.reason));
                    })});
                    await until(5000); reads[2].reply(reading); await settle();
                """ + late + '; await settle(); assert.equal(value(), "109");')

    def test_older_firmware_waits_for_units_after_retry(self):
        self.run_page("""
            drop(reads[0]); await until(300);
            reads[1].reply({valid:true, glucose:130}); await settle();
            assert.equal(value(), '---');
            config.reply({use_mmol:true}); await settle();
            assert.equal(value(), '7.2'); assert.equal(nodes['unit-label'].textContent, 'mmol/L');
        """)

    def test_slow_success_and_later_failure_keep_normal_cadence(self):
        self.run_page("""
            await until(4400); reads[0].reply(reading); await settle(); assert.equal(value(), '109');
            await until(5000); drop(reads[1]); await until(10000);
            assert.deepEqual(times(), [0, 5000, 10000]);
        """)
