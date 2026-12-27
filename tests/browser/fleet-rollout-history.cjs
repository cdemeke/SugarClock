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

const desk = {id: 7, installation_id: 'clock-aa', friendly_name: '<Desk>', rollout_capable: true};
async function boot(t, rollouts = [summary], devices = [desk], releases = []) {
  const {window} = new JSDOM('<script src="/static/i18n.js"></script>' + content,
    {url: 'https://fleet.invalid/admin/releases', runScripts: 'outside-only'});
  t.after(() => window.close());
  const {document} = window;
  const history = document.querySelector('#rollouts');
  const api = {calls: [], choices: [], devices, releases, rollouts, detail: latest};
  window.fleetCsrf = 'test';
  window.fetch = async (url, {method, body, headers}) => {
    const {pathname} = new URL(url, window.location);
    if (pathname === '/static/locales/es.json') return Response.json(JSON.parse(read('static/locales/es.json')));
    if (pathname === '/admin/api/devices' || pathname === '/admin/api/releases') {
      api.choices.push([method, pathname]);
      if (pathname === '/admin/api/devices') return Response.json({devices: await api.devices});
      return Response.json({releases: await api.releases});
    }
    if (pathname === '/admin/api/releases/sync') return Response.json({imported: 1, unchanged: 0, errors: []});
    api.calls.push([method, url, body, headers['X-CSRF-Token']]);
    if (method !== 'GET') return Response.json(await api.write || {});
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
  const malformed = results(501);
  malformed.targets[500] = null;
  for (const invalid of [null, summary, {...latest, targets: []}, {...latest, id: 3}, malformed]) {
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
  assert.equal(api.calls.length, 8);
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

// Control only the page's yields. jsdom still dispatches real disclosure toggles.
function stepBatches(window) {
  const queue = [];
  window.setTimeout = callback => queue.push(callback);
  return async function step() {
    assert.equal(queue.length, 1, 'only one batch should be scheduled');
    queue.shift()();
    await settle();
    return queue.length;
  };
}

test('legacy full lists avoid a second read even for very large histories', async t => {
  const targets = Array.from({length: 2000}, (_, i) => ({installation_id: String(i), status: 'targeted'}));
  const large = {...summary, targets, target_count: targets.length, outcomes: {targeted: targets.length}};
  const {api, history, detail, window} = await boot(t, Array.from({length: 30}, (_, i) => ({...large, id: 30-i})));
  const step = stepBatches(window);
  assert.equal(history.querySelectorAll('details').length, 30);
  assert.equal(history.querySelector('table'), null);
  await toggle(detail);
  assert.equal(history.querySelectorAll('tbody tr').length, 50);
  assert.equal(detail.querySelector('[role=status]').textContent, 'Loading clocks…');
  for (let i = 0; i < 8; i++) await step();
  assert.equal(history.querySelectorAll('tbody tr').length, 2000);
  assert.equal(detail.querySelector('[role=status]'), null);
  assert.equal(api.calls.length, 1);
});

function results(count) {
  const targets = Array.from({length: count}, (_, i) => ({
    installation_id: String(i).padStart(8, '0') + '-clock', device_id: i + 1, friendly_name: '<Clock ' + i + '>',
    status: i % 2 ? 'boot_validated' : 'failed', reason: i % 2 ? null : 'download_failed',
  }));
  return {...summary, targets, target_count: count, cohort_count: count,
    outcomes: {failed: Math.ceil(count / 2), boot_validated: Math.floor(count / 2)}};
}

test('large results pause and resume in order without overlapping batches or repeat requests', async t => {
  const {api, detail, window} = await boot(t);
  const step = stepBatches(window);
  const pending = Promise.withResolvers();
  api.detail = pending.promise;
  await toggle(detail);
  await toggle(detail);
  const large = results(5000);
  pending.resolve(large);
  await settle();
  assert.equal(detail.querySelector('table'), null);
  await toggle(detail);
  const body = detail.querySelector('tbody');
  const first = body.firstChild;
  assert.equal(body.childElementCount, 50);
  await toggle(detail);
  assert.equal(await step(), 0);
  assert.equal(body.childElementCount, 50);
  await toggle(detail);
  assert.equal(body.childElementCount, 300);
  await toggle(detail);
  await toggle(detail);
  for (let count = 300; count < 5000; count += 250) {
    await step();
    assert.equal(body.childElementCount, Math.min(count + 250, 5000));
  }
  assert.equal(detail.querySelector('[role=status]'), null);
  assert.equal(detail.querySelectorAll('table').length, 1);
  assert.equal(body.firstChild, first);
  body.querySelectorAll('tr').forEach((row, i) => {
    const target = large.targets[i];
    const link = row.querySelector('a');
    assert.equal(link.getAttribute('href'), '/admin/devices/' + target.device_id);
    assert.equal(link.textContent, target.friendly_name);
    assert.equal(row.querySelector('small').textContent, target.installation_id.slice(0, 8));
    assert.equal(row.cells[1].textContent, i % 2 ? 'boot validated' : 'failed');
    assert.equal(row.cells[2].textContent, i % 2 ? '—' : 'download failed');
  });
  assert.equal(api.calls.length, 2);
});

test('a slow picker enriches both sides of a batch boundary and refresh stops the old writer', async t => {
  const picker = Promise.withResolvers();
  const {api, detail, window, history} = await boot(t, [summary], picker.promise);
  const step = stepBatches(window);
  api.detail = results(501);
  for (const index of [0, 50]) api.detail.targets[index] = latest.targets[1];
  await toggle(detail);
  const body = detail.querySelector('tbody');
  const legacy = body.querySelector('a');
  assert.equal(legacy.textContent, 'clock-aa');
  picker.resolve([desk]);
  await settle();
  assert.equal(legacy.textContent, '<Desk>');
  assert.equal(await step(), 1);
  assert.equal(body.rows[50].querySelector('a').textContent, '<Desk>');
  await window.loadRollouts();
  assert.equal(await step(), 0);
  assert.equal(body.childElementCount, 300);
  assert.equal(history.querySelector('table'), null);
});

test('a late row error clears partial results and retry renders a small list without yielding', async t => {
  const {api, detail, window} = await boot(t);
  const step = stepBatches(window);
  api.detail = results(251);
  const label = window.fleet.label;
  window.fleet.label = value => {
    if (value === 'bad_status') throw Error('Failed to format status');
    return label(value);
  };
  api.detail.targets[250].status = 'bad_status';
  await toggle(detail);
  assert.equal(detail.querySelector('tbody').childElementCount, 50);
  assert.equal(await step(), 0);
  assert.equal(detail.querySelector('table'), null);
  assert.match(detail.querySelector('[role=status]').textContent, /Failed to format status/);
  assert.equal(detail.querySelector('button').hidden, false);
  api.detail = results(250);
  detail.querySelector('button').click();
  await settle();
  assert.equal(detail.querySelector('tbody').childElementCount, 250);
  assert.equal(detail.querySelector('[role=status]'), null);
  assert.equal(api.calls.length, 3);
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

test('pause and refresh finish before a slow picker, which never replaces the new card', async t => {
  const picker = Promise.withResolvers();
  const {window, api, history, action} = await boot(t, [summary], picker.promise);
  const {document} = window;
  const candidates = document.querySelector('#candidate-clocks');
  assert.deepEqual(api.choices, [['GET', '/admin/api/releases'], ['GET', '/admin/api/devices']]);
  assert.deepEqual(api.calls, [['GET', list, undefined, undefined]]);
  assert.ok(candidates.classList.contains('reserve-space'));
  assert.equal(candidates.querySelector('input'), null);
  const pause = action('Pause');
  assert.equal(pause.disabled, false);
  const write = Promise.withResolvers();
  api.write = write.promise;
  pause.click();
  pause.click();
  document.querySelector('#refresh').click();
  await settle();
  assert.equal(action('Pause').disabled, true);
  action('Pause').click();
  api.rollouts = [{...summary, paused: true}];
  write.resolve({});
  await settle();
  assert.deepEqual(api.calls.slice(1), [
    ['PATCH', single + '?include_targets=0', '{"paused":true}', 'test'],
    ['GET', list, undefined, undefined], ['GET', list, undefined, undefined],
  ]);
  const resume = action('Resume');
  assert.equal(resume.disabled, false);
  const input = history.querySelector('input');
  input.value = 83;
  input.focus();
  picker.resolve([desk]);
  await settle();
  assert.equal(action('Resume'), resume);
  assert.equal(document.activeElement, input);
  assert.equal(input.value, '83');
  assert.equal(candidates.querySelector('input').value, desk.installation_id);
  assert.equal(api.calls.length, 4);
  assert.equal(api.choices.length, 2);
});

test('opened results use joined identities, enrich legacy rows in place and keep deleted clocks unlinked', async t => {
  const picker = Promise.withResolvers();
  const {api, detail, history, window} = await boot(t, [summary], picker.promise);
  api.detail = {...latest, target_count: 3, targets: [
    {...latest.targets[0], friendly_name: 'Office'}, latest.targets[1],
    {installation_id: 'deleted-id', device_id: null, friendly_name: null, status: 'failed'}]};
  await toggle(detail);
  const [office, legacy, deleted] = detail.querySelectorAll('tbody a');
  assert.equal(office.textContent, 'Office');
  assert.equal(office.getAttribute('href'), '/admin/devices/8');
  assert.equal(legacy.textContent, 'clock-aa');
  assert.equal(legacy.hasAttribute('href'), false);
  office.focus();
  picker.resolve([desk, {...desk, installation_id: 'deleted-id'}, {...desk, installation_id: 'clock-bb'}]);
  await settle();
  assert.equal(window.document.activeElement, office);
  assert.equal(office.textContent, 'Office');
  assert.equal(history.querySelector('details[open]'), detail);
  assert.equal(detail.querySelectorAll('tbody a')[1], legacy);
  assert.equal(legacy.textContent, '<Desk>');
  assert.equal(legacy.getAttribute('href'), '/admin/devices/7');
  assert.equal(legacy.nextElementSibling.textContent, 'clock-aa');
  assert.equal(deleted.hasAttribute('href'), false);
  assert.equal(deleted.textContent, 'deleted-');
  assert.equal(api.calls.length, 2);
});

test('a dropped picker or release list leaves history usable, and a later sync recovers independently', async t => {
  for (const failed of ['devices', 'releases']) {
    const drop = Promise.withResolvers();
    const {api, window, action} = await boot(t, [summary],
      failed === 'devices' ? drop.promise : [desk], failed === 'releases' ? drop.promise : []);
    drop.reject(new Error('Offline'));
    await settle();
    const {document} = window;
    const result = document.querySelector('#deployment-result');
    assert.equal(result.textContent, 'Offline');
    api.rollouts = [{...summary, paused: true}];
    action('Pause').click();
    await settle();
    const resume = action('Resume');
    assert.equal(resume.disabled, false);
    api.devices = [desk];
    api.releases = [];
    document.querySelector('#sync').click();
    await settle();
    assert.equal(result.textContent, '');
    assert.equal(document.querySelector('#candidate-clocks input').value, desk.installation_id);
    assert.equal(action('Resume'), resume);
    assert.equal(api.calls.length, 3);
  }
});

test('a newer sync owns the first inventory even when startup settles late', async t => {
  for (const staleFailure of [false, true]) {
    const first = Promise.withResolvers();
    const {api, window, detail} = await boot(t, [latest], first.promise);
    const {document} = window;
    api.devices = [desk];
    document.querySelector('#sync').click();
    await settle();
    if (staleFailure) first.reject(new Error('Late failure'));
    else first.resolve([]);
    await settle();
    assert.equal(document.querySelector('#deployment-result').textContent, '');
    assert.equal(document.querySelector('#candidate-clocks input').value, desk.installation_id);
    api.devices = [{...desk, friendly_name: 'New name'}];
    document.querySelector('#sync').click();
    await settle();
    await toggle(detail);
    assert.equal(detail.querySelectorAll('tbody a')[1].textContent, '<Desk>');
    assert.equal(api.calls.length, 1);
  }
});

test('a rejected action stays visible and retryable on a refreshed card', async t => {
  const {window, api, action, history} = await boot(t);
  const write = Promise.withResolvers();
  api.write = write.promise;
  action('Pause').click();
  await window.loadRollouts();
  assert.equal(action('Pause').disabled, true);
  write.reject(new Error('Rejected'));
  await settle();
  assert.equal(action('Pause').disabled, false);
  assert.equal(history.querySelector('.form-result').textContent, 'Rejected');
  assert.equal(window.document.querySelector('#refresh').disabled, false);
  assert.equal(api.calls.length, 3);
});

test('manual refresh cannot supersede the read confirming a write', async t => {
  const {window, api, action} = await boot(t);
  const confirming = Promise.withResolvers();
  api.rollouts = confirming.promise;
  action('Pause').click();
  await settle();
  const refresh = window.document.querySelector('#refresh');
  refresh.click();
  assert.equal(api.calls.length, 3);
  confirming.resolve([{...summary, paused: true}]);
  await settle();
  assert.equal(refresh.disabled, false);
  assert.equal(action('Resume').disabled, false);
});

test('failed history leaves the loaded picker intact through a retry', async t => {
  const first = Promise.withResolvers();
  const {window, history, api, action} = await boot(t, first.promise);
  const {document} = window;
  const checkbox = document.querySelector('#candidate-clocks input');
  checkbox.click();
  first.reject(new Error('History offline'));
  await settle();
  assert.equal(history.textContent, 'History offline');
  api.rollouts = [summary];
  document.querySelector('#refresh').click();
  await settle();
  assert.equal(action('Pause').disabled, false);
  assert.equal(document.querySelector('#candidate-clocks input:checked'), checkbox);
  assert.equal(document.querySelector('#candidate-clocks').classList.contains('reserve-space'), false);
  assert.equal(api.choices.length, 2);
  assert.equal(api.calls.length, 2);
});
