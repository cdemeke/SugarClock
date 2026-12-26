// npm ci --prefix tests/browser && node --test tests/browser/fleet-rollout-results.cjs
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {once} = require('node:events');
const {JSDOM} = require('jsdom');

const read = file => fs.readFileSync(path.join(__dirname, '../../fleet/sugarfleet', file), 'utf8');
const template = read('templates/releases.html');
const content = template.split('{% block content %}')[1].split('{% endblock %}')[0];
const script = template.split('{% block scripts %}<script>')[1].split('</script>')[0];
const settle = () => new Promise(resolve => setImmediate(resolve));
const installation = '12345678-1234-1234-1234-000000000000';
const rollout = {
  id: 4, version: '0.4.0', kind: 'stable', percentage: 50, target_count: 3, cohort_count: 3,
  outcomes: {failed: 1, boot_validated: 2},
  targets: [
    {installation_id: installation, status: 'failed', reason: 'download_failed'},
    {installation_id: 'abcdef12-0000', device_id: 8, status: 'boot_validated'},
    {installation_id: '00000001-0000', status: 'boot_validated'},
  ],
};

async function boot(t) {
  const {window} = new JSDOM('<script src="/static/i18n.js"></script>' + content,
    {url: 'https://fleet.invalid/admin/releases', runScripts: 'outside-only'});
  t.after(() => window.close());
  const {document} = window;
  const api = {
    devices: [{installation_id: installation, id: 7, friendly_name: '<Desk>'}],
    rollouts: [rollout, {...rollout, id: 5, targets: [], target_count: 0, outcomes: {}}],
    calls: [],
  };
  window.fleetCsrf = 'test';
  window.fetch = async (url, {method, headers, body}) => {
    const {pathname} = new URL(url, window.location);
    if (pathname === '/static/locales/es.json') return Response.json(JSON.parse(read('static/locales/es.json')));
    api.calls.push([method, pathname, body, headers['X-CSRF-Token']]);
    if (pathname === '/admin/api/releases') return Response.json({releases: []});
    if (pathname === '/admin/api/devices') return Response.json({devices: api.devices});
    if (pathname === '/admin/api/releases/sync') return Response.json({imported: 0, unchanged: 0, errors: []});
    if (pathname === '/admin/api/rollouts') return Response.json({rollouts: await api.rollouts});
    if (pathname === '/admin/api/rollouts/4') return Response.json({});
    throw Error('Unexpected request ' + url);
  };
  Object.defineProperty(document, 'currentScript', {value: document.querySelector('script')});
  window.eval(read('static/i18n.js'));
  window.eval(read('static/fleet.js'));
  window.eval(script);
  await settle();
  return {api, window, history: document.querySelector('#rollouts'),
    async click(selector) { document.querySelector(selector).click(); await settle(); }};
}

async function toggle(detail, times = 1) {
  const changed = once(detail, 'toggle');
  for (let i = 0; i < times; i++) detail.querySelector('summary').click();
  await changed;
}

test('only the first open builds rows, using the card’s device snapshot and current language', async t => {
  const {api, window, history, click} = await boot(t);
  const [first, second] = history.querySelectorAll('details');
  assert.equal(history.querySelector('table'), null);
  assert.doesNotMatch(history.textContent, /download failed/);
  assert.equal(api.calls.length, 3);
  await toggle(first, 2);
  assert.equal(first.open, false);
  assert.equal(first.querySelector('table'), null);

  api.devices = [{installation_id: installation, id: 9, friendly_name: 'New name'}];
  await click('#sync');
  await window.I18n.setLanguage('es');
  const calls = api.calls.length;
  await toggle(first);
  assert.equal(first.querySelector('summary').textContent, 'Resultados del reloj');
  assert.deepEqual([...first.querySelectorAll('th')].map(th => th.textContent), ['Reloj', 'Estado', 'Razón']);
  const table = first.querySelector('table');
  const rows = table.tBodies[0].rows;
  assert.equal(rows.length, 3);
  assert.equal(rows[0].querySelector('a').textContent, '<Desk>');
  assert.equal(rows[0].querySelector('small').textContent, '12345678');
  assert.equal(rows[0].querySelector('a').getAttribute('href'), '/admin/devices/7');
  assert.equal(rows[0].cells[2].textContent, 'download failed');
  assert.equal(rows[1].cells[0].textContent, 'abcdef12');
  assert.equal(rows[1].querySelector('a').getAttribute('href'), '/admin/devices/8');
  assert.equal(rows[1].cells[1].textContent, 'boot validated');
  assert.equal(rows[1].cells[2].textContent, '—');
  assert.equal(rows[2].querySelector('a').hasAttribute('href'), false);
  assert.equal(second.querySelector('table'), null);
  await toggle(first);
  await window.I18n.setLanguage('en');
  await toggle(first);
  assert.equal(first.querySelectorAll('table').length, 1);
  assert.equal(first.querySelector('table'), table);
  assert.equal(table.querySelector('th').textContent, 'Clock');
  await toggle(second);
  assert.equal(second.querySelector('tbody').rows.length, 0);
  assert.equal(api.calls.length, calls);

  await click('#refresh');
  assert.equal(history.querySelector('details[open], table'), null);
  await toggle(history.querySelector('details'));
  assert.equal(history.querySelector('a').textContent, 'New name');
  assert.equal(history.querySelector('a').getAttribute('href'), '/admin/devices/9');
});

test('actions work before opening, delayed and dropped refreshes retain existing behavior', async t => {
  const {api, history, click} = await boot(t);
  const first = history.querySelector('details');
  let finish;
  api.rollouts = new Promise(resolve => { finish = resolve; });
  const pause = [...history.querySelectorAll('button')].find(button => button.textContent === 'Pause');
  pause.click();
  await settle();
  assert.deepEqual(api.calls.slice(3), [
    ['PATCH', '/admin/api/rollouts/4', '{"paused":true}', 'test'],
    ['GET', '/admin/api/rollouts', undefined, undefined],
  ]);
  assert.equal(pause.disabled, true);
  await toggle(first);
  assert.equal(first.querySelectorAll('tbody tr').length, 3);
  finish([{...rollout, paused: true, targets: [{...rollout.targets[0], device_id: 99}]}]);
  await settle();
  assert.equal(first.isConnected, false);
  assert.equal(history.querySelector('details[open], table'), null);
  assert.match(history.textContent, /Resume/);
  await toggle(history.querySelector('details'));
  assert.equal(history.querySelector('a').getAttribute('href'), '/admin/devices/99');

  api.rollouts = Promise.reject(new Error('Connection lost'));
  await click('#refresh');
  assert.equal(history.textContent, 'Connection lost');
  api.rollouts = [];
  await click('#refresh');
  assert.match(history.textContent, /No deployments yet/);
});

test('a toggle queued before refresh cannot build rows on the discarded card', async t => {
  const {window, history} = await boot(t);
  const old = history.querySelector('details');
  const pending = toggle(old);
  await window.loadRollouts();
  await pending;
  assert.equal(old.isConnected, false);
  assert.equal(old.querySelector('table'), null);
  assert.equal(history.querySelector('details[open], table'), null);
  await toggle(history.querySelector('details'), 3);
  assert.equal(history.querySelectorAll('tbody tr').length, 3);
});
