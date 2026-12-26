// From the tracking checkout, use Node 22, --expose-gc and jsdom 26.1.
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const {once} = require('node:events');
const {JSDOM} = require('jsdom');

function fixture(clocks, count) {
  const devices = Array.from({length: clocks}, (_, index) => ({
    id: index + 1, installation_id: String(index + 1).padStart(8, '0') + '-1234-1234-1234-000000000000',
    friendly_name: 'Clock ' + (index + 1), hardware: 'esp', rollout_capable: true,
    connectivity: 'online', firmware_version: '0.3.2',
  }));
  const targets = devices.map(({id, installation_id}) =>
    ({installation_id, device_id: id, status: 'boot_validated', reason: null}));
  const rollouts = Array.from({length: count}, (_, index) => ({
    id: index + 1, kind: 'stable', created_at: 1784000000, version: '0.4.' + index,
    percentage: 100, cohort_count: clocks, target_count: clocks,
    outcomes: {boot_validated: clocks}, targets,
  }));
  return {
    '/admin/api/devices': JSON.stringify({devices}),
    '/admin/api/rollouts': JSON.stringify({rollouts}),
    '/admin/api/releases': JSON.stringify({releases: [{id: 1, channel: 'stable', version: '0.5.0', hardware: 'esp'}]}),
  };
}

async function measure(revision, clocks, count) {
  const read = file => execFileSync('git', ['show', revision + ':fleet/sugarfleet/' + file], {encoding: 'utf8'});
  const page = read('templates/releases.html');
  const content = page.split('{% block content %}')[1].split('{% endblock %}')[0];
  const script = page.split('{% block scripts %}<script>')[1].split('</script>')[0];
  const {window} = new JSDOM('<script src="/static/i18n.js"></script>' + content,
    {url: 'https://fleet.invalid/admin/releases', runScripts: 'outside-only'});
  try {
    const doc = window.document;
    const replies = fixture(clocks, count);
    let requests = 0;
    window.fetch = async (url, options) => {
      assert.equal(options.method, 'GET');
      assert.ok(Object.hasOwn(replies, url), url);
      requests++;
      return {ok: true, headers: {get: () => 'application/json'}, json: async () => JSON.parse(replies[url])};
    };
    Object.defineProperty(doc, 'currentScript', {value: doc.querySelector('script')});
    window.eval(read('static/i18n.js'));
    window.eval(read('static/fleet.js'));
    window.eval(script);
    await new Promise(resolve => setImmediate(resolve));
    const history = doc.querySelector('#rollouts');
    assert.equal(history.querySelectorAll('details').length, count);
    const hidden = history.querySelectorAll('details:not([open]) tbody tr').length;
    const refresh = [];
    for (let i = 0; i < 5; i++) {
      global.gc?.();
      const start = performance.now();
      await window.loadRollouts();
      refresh.push(performance.now() - start);
      assert.equal(history.querySelectorAll('details').length, count);
    }
    const detail = history.querySelector('details');
    const shown = once(detail, 'toggle');
    const start = performance.now();
    detail.querySelector('summary').click();
    await shown;
    const firstOpen = performance.now() - start;
    assert.equal(requests, 8);
    const links = [...detail.querySelectorAll('tbody a')];
    assert.equal(links.length, clocks);
    links.forEach((link, i) => {
      assert.equal(link.textContent, 'Clock ' + (i + 1));
      assert.equal(link.pathname, '/admin/devices/' + (i + 1));
    });
    console.log({revision, clocks, count, hidden, refreshMs: refresh.sort((a,b) => a-b)[2], firstOpenMs: firstOpen});
    return detail.innerHTML;
  } finally {
    window.close();
  }
}

(async () => {
  for (const [clocks, count] of [[10, 5], [100, 50], [500, 20]]) {
    const original = await measure('72a761a9', clocks, count);
    const updated = await measure('c27a6a28', clocks, count);
    assert.equal(updated, original);
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
