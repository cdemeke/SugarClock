// npm install --prefix tests/browser --no-save jsdom@26.1.0
// node --test tests/browser/fleet-tokens.cjs
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {JSDOM} = require('jsdom');

const read = file => fs.readFileSync(path.join(__dirname, '../../fleet/sugarfleet', file), 'utf8');
const template = read('templates/tokens.html');
const content = template.split('{% block content %}')[1].split('{% endblock %}')[0];
const script = template.split('{% block scripts %}<script>')[1].split('</script>')[0];
const settle = () => new Promise(resolve => setImmediate(resolve));
const devices = ['Desk', null, 'Blocked', 'Retired'].map((friendly_name, i) => ({
  friendly_name, installation_id: 'abc0000' + i + '-1234-1234-1234-000000000000',
  firmware_version: '0.3.2', connectivity: i === 3 ? 'retired' : 'online', blocked_at: i === 2 ? 1 : null,
}));
const tokens = [{id: 'example', label: 'Test', owner: 'tester', active: true,
  candidate_devices: [...devices.map(d => d.installation_id.toUpperCase()), 'deadbeef-unknown']}];

function boot(t, {enabled = true, checked = false} = {}) {
  const html = content.replace(/{% if not tokens_enabled %}([\s\S]*?){% endif %}/g, enabled ? '' : '$1');
  const {window} = new JSDOM('<script src="/static/i18n.js"></script>' + html,
    {url: 'https://fleet.invalid/admin/tokens', runScripts: 'outside-only'});
  t.after(() => window.close());
  const {document} = window;
  const get = id => document.getElementById(id);
  const scope = get('scope-candidate');
  scope.checked = checked;
  const api = {devices, tokens, requests: [], posts: []};
  window.fleetCsrf = 'fixture';
  window.fetch = async (url, options) => {
    const {pathname} = new URL(url, window.location);
    if (pathname === '/static/locales/es.json') return Response.json(JSON.parse(read('static/locales/es.json')));
    api.requests.push(options.method + ' ' + url);
    if (url === '/admin/api/devices' && options.method === 'GET') return Response.json({devices: await api.devices});
    if (url === '/admin/api/tokens' && options.method === 'GET') return Response.json({tokens: await api.tokens});
    if (url === '/admin/api/tokens' && options.method === 'POST') {
      api.posts.push({csrf: options.headers['X-CSRF-Token'], body: JSON.parse(options.body)});
      if (api.failPost) return Response.json({error: {message: 'Rejected'}}, {status: 403});
      return Response.json({secret: 'fixture-only'});
    }
    throw new Error('Unexpected request ' + url);
  };
  Object.defineProperty(document, 'currentScript', {value: document.querySelector('script')});
  window.eval(read('static/i18n.js'));
  window.eval(read('static/fleet.js'));
  const list = get('candidate-devices');
  const boxes = () => [...list.querySelectorAll('input')];
  function search(query) {
    get('device-search').value = query;
    get('device-search').dispatchEvent(new window.Event('input'));
  }
  const submit = async () => { get('create-token').click(); await settle(); };
  return {window, get, scope, list, boxes, api, search, submit, start: () => window.eval(script)};
}

test('hidden picker creates no inputs, but existing tokens still resolve all names', async t => {
  const {window, start, api, get, scope, boxes, search, submit} = boot(t);
  const create = window.document.createElement.bind(window.document);
  let inputs = 0;
  window.document.createElement = (tag, ...args) => {
    if (tag === 'input') inputs++;
    return create(tag, ...args);
  };
  await start();
  assert.equal(inputs, 0);
  assert.deepEqual(api.requests, ['GET /admin/api/devices', 'GET /admin/api/tokens']);
  assert.equal(get('tokens-tbody').rows[0].cells[2].textContent,
    'Desk (ABC00000), ABC00001, Blocked (ABC00002), Retired (ABC00003), deadbeef');
  scope.click();
  const [first, second] = boxes();
  assert.deepEqual(boxes().map(box => box.value), devices.slice(0, 2).map(d => d.installation_id));
  assert.equal(second.labels[0].querySelector('span').firstChild.textContent, 'abc00001');
  first.click();
  search(' ABC00001 ');
  scope.click();
  get('token-label').value = ' ordinary ';
  await submit();
  assert.deepEqual(api.posts[0], {csrf: 'fixture', body: {label: 'ordinary', scopes: ['read', 'releases:sync']}});
  scope.click();
  assert.equal(inputs, 2);
  assert.equal(boxes()[0], first);
  assert.equal(first.checked, true);
  assert.equal(first.labels[0].hidden, true);
  assert.equal(second.labels[0].hidden, false);
  get('token-label').value = ' candidate ';
  get('token-expires').value = '7';
  api.failPost = true;
  await submit();
  assert.equal(get('token-form-result').textContent, 'Rejected');
  assert.equal(first.checked, true);
  assert.equal(get('token-label').value, ' candidate ');
  api.failPost = false;
  await submit();
  assert.deepEqual(api.posts[2], {csrf: 'fixture', body: {label: 'candidate', expires_in_days: 7,
    scopes: ['read', 'releases:sync', 'rollouts:candidate'], candidate_devices: [first.value]}});
  assert.equal(get('token-label').value, '');
  assert.equal(get('created-secret-value').textContent, 'fixture-only');
  assert.equal(first.checked, true);
  get('token-form').reset();
  await settle();
  assert.equal(get('candidate-device-section').hidden, true);
  scope.click();
  assert.equal(first.checked, false);
  assert.equal(first.labels[0].hidden, false);
});

test('search only changes visibility for rows that enter or leave the results', async t => {
  const {window, start, list, boxes, search} = boot(t, {checked: true});
  await start();
  const [desk, unnamed] = boxes().map(box => box.parentElement);
  const changes = new window.MutationObserver(() => {});
  changes.observe(list, {subtree: true, attributeFilter: ['hidden']});
  function checkSearch(query, expectedRow) {
    search(query);
    const records = changes.takeRecords();
    assert.equal(records.length, expectedRow ? 1 : 0);
    if (expectedRow) assert.equal(records[0].target, expectedRow);
  }
  checkSearch(' de ', unnamed);
  checkSearch('DESK', null);
  checkSearch('no match', desk);
  checkSearch('  ABC00001-1234 ', unnamed);
  checkSearch('   ', desk);
  assert.ok(!desk.hidden && !unnamed.hidden);
  changes.disconnect();
});

test('a deferred device replacement filters fresh rows and retains only eligible selections', async t => {
  const {window, start, api, scope, boxes, search, get, submit} = boot(t, {checked: true});
  await start();
  const [desk, unnamed] = boxes();
  desk.click();
  unnamed.click();
  const clocks = Promise.withResolvers();
  api.devices = clocks.promise;
  const loading = window.loadDevices();
  search('kitchen');
  scope.click();
  clocks.resolve([
    {...devices[0], blocked_at: 1}, devices[1], {...devices[2], blocked_at: null, friendly_name: 'Kitchen'},
  ]);
  await loading;
  assert.equal(boxes()[0], desk);
  scope.click();
  const [retained, added] = boxes();
  assert.deepEqual(boxes().map(box => box.value), [unnamed.value, devices[2].installation_id]);
  assert.ok(retained.checked && retained.parentElement.hidden);
  assert.ok(!added.checked && !added.parentElement.hidden);
  get('token-label').value = 'after refresh';
  await submit();
  assert.deepEqual(api.posts[0].body.candidate_devices, [unnamed.value]);
  search('');
  assert.equal(retained.parentElement.hidden, false);
  assert.equal(desk.parentElement.hidden, true);
  api.devices = [];
  await window.loadDevices();
  search('missing');
  assert.equal(boxes().length, 0);
  assert.equal(retained.parentElement.hidden, false);
});

test('opening before devices arrive keeps the loading message and applies the latest search', async t => {
  const {start, api, scope, get, search, submit, list, boxes} = boot(t);
  const slow = Promise.withResolvers();
  api.devices = slow.promise;
  const ready = start();
  scope.click();
  search(' desK ');
  assert.equal(list.textContent, 'Loading clocks…');
  get('token-label').value = 'pending';
  await submit();
  assert.equal(get('token-form-result').textContent, 'Select at least one test clock.');
  assert.deepEqual(api.requests, ['GET /admin/api/devices']);
  slow.resolve(devices);
  await ready;
  assert.deepEqual(boxes().map(box => box.labels[0].hidden), [false, true]);
});

test('closing during a slow device request defers work even while tokens are pending', async t => {
  const {start, api, scope, get, boxes, search} = boot(t, {checked: true});
  const clocks = Promise.withResolvers();
  const entries = Promise.withResolvers();
  api.devices = clocks.promise;
  api.tokens = entries.promise;
  const ready = start();
  assert.equal(get('candidate-device-section').hidden, false);
  search('desk');
  scope.click();
  clocks.resolve(devices);
  await settle();
  assert.deepEqual(api.requests, ['GET /admin/api/devices', 'GET /admin/api/tokens']);
  assert.equal(boxes().length, 0);
  scope.click();
  assert.deepEqual(boxes().map(box => box.labels[0].hidden), [false, true]);
  boxes()[0].click();
  entries.reject(new Error('Tokens unavailable'));
  await ready;
  assert.equal(get('token-form-result').textContent, 'Tokens unavailable');
  api.tokens = tokens;
  get('refresh-tokens').click();
  await settle();
  assert.equal(boxes()[0].checked, true);
  assert.equal(get('tokens-tbody').rows.length, 1);
});

test('dropped device request keeps the error and never claims the fleet is empty', async t => {
  const {start, api, scope, get, list} = boot(t);
  api.devices = Promise.reject(new Error('Disconnected'));
  await start();
  scope.click();
  assert.equal(get('token-form-result').textContent, 'Disconnected');
  assert.equal(list.textContent, 'Loading clocks…');
  assert.deepEqual(api.requests, ['GET /admin/api/devices']);
});

test('empty eligible set renders once in the active language, even with creation disabled', async t => {
  const {window, start, api, get, scope, list, boxes} = boot(t, {enabled: false});
  api.devices = devices.slice(2);
  await start();
  assert.equal(get('create-token').disabled, true);
  assert.equal(list.querySelector('p'), null);
  assert.equal(await window.I18n.setLanguage('es'), true);
  scope.click();
  const hint = list.querySelector('p');
  assert.equal(hint.textContent, window.I18n.t('No active clocks registered yet.'));
  assert.equal(boxes().length, 0);
  scope.click();
  scope.click();
  assert.equal(list.querySelector('p'), hint);
});
