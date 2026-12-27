// npm ci --prefix tests/browser && node --test tests/browser/fleet-rollout-history.cjs
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {once} = require('node:events');
const fs = require('node:fs');
const path = require('node:path');
const {JSDOM} = require('jsdom');

const read = file => fs.readFileSync(path.join(__dirname, '../../fleet/sugarfleet', file), 'utf8');
const template = read('templates/releases.html');
const content = template.split('{% block content %}')[1].split('{% endblock %}')[0];
const script = template.split('{% block scripts %}<script>')[1].split('</script>')[0];
const settle = () => new Promise(resolve => setImmediate(resolve));
const list = '/admin/api/rollouts?include_targets=0';
const single = '/admin/api/rollouts/4';
const summary = {id: 4, kind: 'stable', percentage: 50, version: '1.0.4',
  target_count: 1, cohort_count: 2, outcomes: {boot_validated: 1, failed: 0}};
const latest = {...summary, percentage: 75, paused: true, target_count: 2, outcomes: {failed: 1, boot_validated: 1},
  targets: [{installation_id: 'clock-bb', device_id: 8, status: 'failed', reason: 'download_failed'},
    {installation_id: 'clock-aa', status: 'boot_validated'}]};

async function boot(t, rollouts = [summary]) {
  const {window} = new JSDOM('<script src="/static/i18n.js"></script>' + content,
    {url: 'https://fleet.invalid/admin/releases', runScripts: 'outside-only'});
  t.after(() => window.close());
  const {document} = window;
  const history = document.querySelector('#rollouts');
  const api = {calls: [], rollouts, detail: latest};
  window.fleetCsrf = 'test';
  window.fetch = async (url, {method, body, headers}) => {
    const {pathname} = new URL(url, window.location);
    if (pathname === '/static/locales/es.json') return Response.json(JSON.parse(read('static/locales/es.json')));
    if (pathname === '/admin/api/devices') return Response.json({devices: [
      {id: 7, installation_id: 'clock-aa', friendly_name: '<Desk>'}]});
    if (pathname === '/admin/api/releases') return Response.json({releases: []});
    api.calls.push([method, url, body, headers['X-CSRF-Token']]);
    if (method !== 'GET') return Response.json({});
    if (url === list) return Response.json({rollouts: await api.rollouts});
    if (url === single) return Response.json({rollout: await api.detail});
    throw Error('Unexpected request ' + url);
  };
  Object.defineProperty(document, 'currentScript', {value: document.querySelector('script')});
  window.eval(read('static/i18n.js'));
  window.eval(read('static/fleet.js'));
  window.eval(script);
  await settle();
  const detail = history.querySelector('details');
  const action = name => [...history.querySelectorAll('.rollout-controls button')].find(b => b.textContent === name);
  return {api, history, detail, window, action};
}

async function toggle(detail) {
  const changed = once(detail, 'toggle');
  detail.querySelector('summary').click();
  await changed;
  await settle();
}

test('a slow first open updates counts and actions together, preserving focus, edits and server order', async t => {
  const {api, history, detail, window, action} = await boot(t, [summary, {...summary, id: 3}]);
  assert.deepEqual(api.calls, [['GET', list, undefined, undefined]]);
  assert.equal(history.querySelector('table'), null);
  const input = history.querySelector('input');
  input.value = 83;
  const pending = Promise.withResolvers();
  api.detail = pending.promise;
  await toggle(detail);
  await toggle(detail);
  await toggle(detail);
  assert.equal(action('Retry failed clocks'), undefined);
  await window.I18n.setLanguage('es');
  assert.equal(detail.querySelector('[role=status]').textContent, 'Cargando relojes…');
  input.focus();
  pending.resolve(latest);
  await settle();
  assert.equal(window.document.activeElement, input);
  assert.equal(input.value, '83');
  assert.equal(input.min, '76');
  assert.equal(detail.querySelector('th').textContent, 'Reloj');
  assert.ok(action('Reintentar relojes fallidos'));
  await window.I18n.setLanguage('en');
  assert.equal(history.querySelector('.pill').textContent, 'Paused');
  assert.match(history.querySelector('.counts').textContent, /1 failed/);
  assert.match(history.querySelector('.heading').textContent, /2 targeted/);
  assert.ok(action('Retry failed clocks'));
  const rows = history.querySelectorAll('tbody tr');
  assert.equal(rows.length, 2);
  assert.equal(rows[0].cells[2].textContent, 'download failed');
  assert.equal(rows[0].querySelector('a').getAttribute('href'), '/admin/devices/8');
  assert.equal(rows[1].querySelector('a').textContent, '<Desk>');
  assert.equal(rows[1].querySelector('a').getAttribute('href'), '/admin/devices/7');
  await toggle(detail);
  await toggle(detail);
  assert.equal(detail.querySelector('tr:first-child td').parentNode, rows[0]);
  assert.deepEqual(api.calls.slice(1), [['GET', single, undefined, undefined]]);
  action('Resume').click();
  await settle();
  assert.deepEqual(api.calls.slice(2), [
    ['PATCH', single + '?include_targets=0', '{"paused":false}', 'test'], ['GET', list, undefined, undefined]]);
});

test('a response while closed is reused on reopen, including a real zero-target rollout', async t => {
  const {api, history, detail} = await boot(t, [{...summary, kind: 'candidate'}]);
  const pending = Promise.withResolvers();
  api.detail = pending.promise;
  await toggle(detail);
  await toggle(detail);
  pending.resolve({...summary, kind: 'candidate', ended_at: 123, targets: [], target_count: 0, outcomes: {}});
  await settle();
  assert.equal(history.querySelector('table'), null);
  await toggle(detail);
  assert.equal(history.querySelector('tbody').rows.length, 0);
  assert.equal(history.querySelector('.rollout-controls button'), null);
  assert.equal(history.querySelector('.pill').textContent, 'Returned to stable');
  assert.equal(api.calls.length, 2);
});

test('a dropped, incomplete or mismatched response is retryable and never shows an empty table', async t => {
  const {api, detail, window} = await boot(t);
  const pending = Promise.withResolvers();
  api.detail = pending.promise;
  await toggle(detail);
  pending.reject(new Error('Connection lost'));
  await settle();
  assert.match(detail.querySelector('[role=status]').textContent, /Connection lost/);
  for (const invalid of [null, summary, {...latest, targets: []}, {...latest, id: 3}]) {
    api.detail = invalid;
    detail.querySelector('button').click();
    await settle();
    assert.equal(detail.querySelector('table'), null);
    assert.match(detail.querySelector('[role=status]').textContent, /Unexpected response/);
  }
  api.detail = latest;
  detail.querySelector('button').click();
  await settle();
  assert.equal(window.document.activeElement, detail.querySelector('summary'));
  assert.equal(detail.querySelector('tbody').rows.length, 2);
  assert.equal(api.calls.length, 7);
});

test('refresh discards stale details, older lists and their failures', async t => {
  const {api, history, detail, window} = await boot(t);
  const pending = Promise.withResolvers();
  api.detail = pending.promise;
  await toggle(detail);
  const older = Promise.withResolvers();
  api.rollouts = older.promise;
  const oldLoad = window.loadRollouts();
  const failed = Promise.withResolvers();
  api.rollouts = failed.promise;
  const failedLoad = window.loadRollouts();
  api.rollouts = [summary];
  await window.loadRollouts();
  const current = history.querySelector('details');
  assert.notEqual(current, detail);
  older.resolve([]);
  failed.reject(new Error('Offline'));
  pending.resolve(latest);
  await Promise.all([oldLoad, failedLoad]);
  await settle();
  assert.equal(history.querySelector('details'), current);
  assert.equal(detail.querySelector('table'), null);
  assert.equal(history.querySelector('table'), null);
  assert.equal(history.querySelector('.pill').textContent, '50% rollout');
  api.detail = latest;
  await toggle(current);
  assert.equal(history.querySelector('tbody').rows.length, 2);
});

test('legacy full lists avoid a second read even for very large histories', async t => {
  const targets = Array.from({length: 2000}, (_, i) => ({installation_id: String(i), status: 'targeted'}));
  const large = {...summary, targets, target_count: targets.length, outcomes: {targeted: targets.length}};
  const {api, history, detail} = await boot(t, Array.from({length: 30}, (_, i) => ({...large, id: 30-i})));
  assert.equal(history.querySelectorAll('details').length, 30);
  assert.equal(history.querySelector('table'), null);
  await toggle(detail);
  assert.equal(history.querySelectorAll('tbody tr').length, 2000);
  assert.equal(api.calls.length, 1);
});

test('detail does not re-enable a pending action, and a later refresh replaces the open card', async t => {
  const {api, history, detail, action} = await boot(t, [{...summary, outcomes: {failed: 1}}]);
  const pending = Promise.withResolvers();
  const refreshing = Promise.withResolvers();
  api.detail = pending.promise;
  api.rollouts = refreshing.promise;
  await toggle(detail);
  const pause = action('Pause');
  pause.click();
  await settle();
  pending.resolve({...latest, percentage: 100, paused: false, outcomes: {boot_validated: 2},
    targets: latest.targets.map(target => ({...target, status: 'boot_validated', reason: null}))});
  await settle();
  assert.equal(action('Pause'), pause);
  assert.equal(pause.disabled, true);
  assert.equal(action('Retry failed clocks'), undefined);
  assert.equal(action('Expand rollout'), undefined);
  assert.equal(history.querySelector('input'), null);
  refreshing.resolve([{...summary, paused: true}]);
  await settle();
  assert.equal(detail.isConnected, false);
  assert.ok(action('Resume'));
  assert.equal(history.querySelector('details[open], table'), null);
});

test('each control submits only the intended write and refreshes summaries', async t => {
  for (const [kind, name, method, suffix, body] of [
    ['stable', 'Expand rollout', 'PATCH', '', {percentage: 100}],
    ['stable', 'Retry failed clocks', 'POST', '/retry', {}],
    ['candidate', 'Return test clocks to stable', 'POST', '/finish-candidate', {}],
  ]) {
    const {api, action} = await boot(t, [{...summary, kind, outcomes: {failed: 1}}]);
    action(name).click();
    await settle();
    assert.deepEqual(api.calls.slice(1), [
      [method, single + suffix + '?include_targets=0', JSON.stringify(body), 'test'],
      ['GET', list, undefined, undefined],
    ]);
  }
});
