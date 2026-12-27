// node --expose-gc compare-result-rows.cjs BEFORE AFTER [CLOCKS]
// Install the offline DOM test dependencies in AFTER/tests/browser first.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const [before, after, size = '5000'] = process.argv.slice(2);
const {JSDOM} = require(path.resolve(after, 'tests/browser/node_modules/jsdom'));
const n = Number(size);
assert(Number.isSafeInteger(n) && n > 0);
const summary = {id: 1, kind: 'stable', percentage: 100, cohort_count: n, target_count: n,
  outcomes: {failed: 1, boot_validated: n - 1}};
const stamp = 1730000000;
const targets = Array.from({length: n}, (_, i) => ({
  id: String(i + 1).padStart(36, '0'), installation_id: String(i + n).padStart(36, '0'),
  rollout_id: 1, device_id: i + 1, friendly_name: 'Clock ' + i,
  status: i ? 'boot_validated' : 'failed', reason: i ? null : 'fetch_failed',
  offered_at: stamp, authorized_at: stamp, updated_at: stamp, last_checkin_at: stamp
}));
const payload = JSON.stringify({rollout: {...summary, targets}});

async function measure(root) {
  const read = f => fs.readFileSync(path.join(root, 'fleet/sugarfleet', f), 'utf8');
  const template = read('templates/releases.html');
  const code = template.slice(template.indexOf('let deviceByInstall='), template.indexOf('const pendingActions='));
  const {window: w} = new JSDOM('<script src="/static/i18n.js"></script>',
    {url: 'https://fleet.invalid/admin/releases', runScripts: 'outside-only'});
  try {
    const doc = w.document;
    Object.defineProperty(doc, 'currentScript', {value: doc.querySelector('script')});
    w.fetch = async url => {
      assert.equal(url, '/admin/api/rollouts/1');
      return new Response(payload, {headers: {'Content-Type': 'application/json'}});
    };
    w.eval(read('static/i18n.js'));
    w.eval(read('static/fleet.js'));
    w.eval(code + ';window.results = clockResults');
    const panel = w.results(summary, new Map(), () => {});
    doc.body.append(panel);
    let first;
    const complete = new Promise((resolve, reject) => {
      const timeout = w.setTimeout(() => reject(Error('Rows did not finish')), 15000);
      const observer = new w.MutationObserver(() => {
        const count = panel.querySelector('tbody')?.childElementCount || 0;
        if (count >= Math.min(50, n)) first ??= performance.now();
        if (count === n) {
          resolve(performance.now());
          w.clearTimeout(timeout);
          observer.disconnect();
        }
      });
      observer.observe(panel, {childList: true, subtree: true});
    });
    const start = performance.now();
    panel.open = true;
    panel.dispatchEvent(new w.Event('toggle'));
    const end = await complete;
    const links = panel.querySelectorAll('tbody a');
    assert.equal(links.length, n);
    links.forEach((link, i) => {
      assert.equal(link.textContent, targets[i].friendly_name);
      assert.equal(link.pathname, '/admin/devices/' + (i + 1));
    });
    return [first - start, end - start];
  } finally {
    w.close();
  }
}

(async () => {
  const samples = [[], []];
  for (let i = 0; i <= 7; i++) {
    for (const side of [i % 2, 1 - i % 2]) {
      global.gc?.();
      const pair = await measure([before, after][side]);
      if (i) samples[side].push(pair);
    }
  }
  const median = xs => xs.sort((a, b) => a - b)[3].toFixed(2);
  console.log(n, 'clocks,', payload.length, 'bytes, median ms to first 50 and all rows');
  for (const rows of samples) console.log(...[0, 1].map(i => median(rows.map(pair => pair[i]))));
})();
