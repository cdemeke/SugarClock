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
  const names = Object.fromEntries(devices.map(d => [d.installation_id, d.friendly_name]));
  const api = {devices, tokens, enabled, names, requests: [], posts: []};
  window.fleetCsrf = 'fixture';
  window.fetch = async (url, options) => {
    const {pathname} = new URL(url, window.location);
    if (pathname === '/static/locales/es.json') return Response.json(JSON.parse(read('static/locales/es.json')));
    api.requests.push(options.method + ' ' + url);
    if (url === '/admin/api/devices' && options.method === 'GET') {
      if (api.deviceDenied) return Response.json({error: {message: 'Forbidden'}}, {status: 403});
      return Response.json({devices: await api.devices});
    }
    if (url === '/admin/api/tokens' && options.method === 'GET') {
      if (api.sessionLost) return Response.json({error: {message: 'Login required'}}, {status: 401});
      return Response.json({enabled: api.enabled, candidate_names: api.names, tokens: await api.tokens});
    }
    if (url === '/admin/api/tokens/example/revoke' && options.method === 'POST') {
      api.tokens = [];
      return Response.json({});
    }
    if (url === '/admin/api/tokens' && options.method === 'POST') {
      api.posts.push({csrf: options.headers['X-CSRF-Token'], body: JSON.parse(options.body)});
      if (api.failPost) return Response.json({error: {message: 'Rejected'}}, {status: api.failPost});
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
  assert.deepEqual(api.requests, ['GET /admin/api/tokens']);
  assert.equal(get('tokens-tbody').rows[0].cells[2].textContent,
    'Desk (ABC00000), ABC00001, Blocked (ABC00002), Retired (ABC00003), deadbeef');
  scope.click();
  await settle();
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
  api.failPost = 400;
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

test('refresh moves only the checked-in row and updates selected clocks in place', async t => {
  const {window, start, api, get, list, boxes, search, submit} = boot(t, {checked: true});
  const clocks = Array.from({length: 100}, (_, i) => ({
    ...devices[0], installation_id: 'clock-' + i, friendly_name: 'Desk ' + i,
  }));
  api.devices = clocks;
  await start();
  const original = boxes();
  original[0].click();
  original[99].click();
  search('desk 0');
  const initial = api.requests.slice();
  const changes = [];
  const observer = new window.MutationObserver(records => changes.push(...records));
  observer.observe(list, {childList: true, attributes: true, characterData: true, subtree: true});
  get('refresh-tokens').click();
  await settle();
  assert.deepEqual(api.requests, [...initial, ...initial]);
  // Refresh hides the list while loading, but leaves every row untouched.
  assert.ok(changes.every(change => change.target === list && change.attributeName === 'hidden'));

  api.devices = [
    {...clocks[99], friendly_name: '<b>Desk 0</b>', firmware_version: '2<&>', connectivity: 'offline'},
    {...clocks[0], friendly_name: null}, ...clocks.slice(1, 99),
  ];
  get('refresh-tokens').click();
  await settle();
  observer.disconnect();
  assert.deepEqual(api.requests, [...initial, ...initial, ...initial]);
  const moved = changes.filter(change => change.target === list && change.addedNodes.length);
  assert.equal(moved.length, 1);
  assert.equal(moved[0].addedNodes[0], original[99].parentElement);
  const refreshed = boxes();
  assert.equal(refreshed.length, original.length);
  assert.equal(refreshed[0], original[99]);
  refreshed.slice(1).forEach((box, i) => assert.equal(box, original[i]));
  const [first, second] = refreshed.map(box => box.parentElement);
  assert.equal(first.hidden, false);
  assert.equal(first.textContent, '<b>Desk 0</b>clock-99 · v2<&> · offline');
  assert.equal(first.querySelector('b'), null);
  assert.equal(second.hidden, true);
  assert.equal(second.querySelector('span').firstChild.textContent, 'clock-0');
  get('token-label').value = 'refreshed';
  await submit();
  assert.deepEqual(api.posts[0].body, {label: 'refreshed', scopes: ['read', 'releases:sync', 'rollouts:candidate'],
    candidate_devices: ['clock-99', 'clock-0']});
  get('tokens-tbody').querySelector('button').click();
  await settle();
  assert.deepEqual(api.requests.slice(initial.length * 3), ['POST /admin/api/tokens', 'GET /admin/api/tokens',
    'POST /admin/api/tokens/example/revoke', 'GET /admin/api/tokens']);
  assert.equal(get('tokens-tbody').textContent.trim(), 'No API tokens created yet.');
  assert.equal(boxes()[1], original[0]);
  assert.ok(original[0].checked && second.hidden);
});

test('a late refresh failure cannot restore dropped choices or invalidate a successful refresh', async t => {
  const {start, api, get, list, boxes, submit} = boot(t, {checked: true});
  await start();
  boxes().forEach(box => box.click());
  const slow = Promise.withResolvers();
  const slowTokens = Promise.withResolvers();
  api.devices = slow.promise;
  api.tokens = slowTokens.promise;
  get('refresh-tokens').click();
  api.tokens = tokens;
  api.devices = [{...devices[0], connectivity: 'retired'}]; // Second clock is missing.
  get('refresh-tokens').click();
  await settle();
  assert.equal(boxes().length, 0);
  assert.equal(list.querySelectorAll('p').length, 1);
  api.devices = devices;
  get('refresh-tokens').click();
  await settle();
  slow.reject(new Error('Disconnected'));
  slowTokens.reject(new Error('Stale token request'));
  await settle();
  assert.equal(list.querySelector('p'), null);
  assert.equal(get('device-status').textContent, '');
  assert.equal(get('token-form-result').textContent, '');
  assert.equal(get('create-token').disabled, false);
  assert.deepEqual(boxes().map(box => box.checked), [false, false]);
  get('token-label').value = 'returned';
  await submit();
  assert.equal(api.posts.length, 0);
  assert.equal(get('token-form-result').textContent, 'Select at least one test clock.');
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
  assert.equal(get('device-status').textContent, 'Loading clocks…');
  assert.equal(list.hidden, true);
  get('token-label').value = 'pending';
  await submit();
  assert.equal(get('create-token').disabled, true);
  assert.deepEqual(api.requests, ['GET /admin/api/tokens', 'GET /admin/api/devices']);
  assert.equal(api.posts.length, 0);
  await ready;
  slow.resolve(devices);
  await settle();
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

test('dropped or malformed inventory blocks submission until a successful retry', async t => {
  const {window, start, api, scope, get, list, boxes, submit} = boot(t);
  await start();
  api.devices = Promise.reject(new Error('Disconnected'));
  scope.click();
  await settle();
  assert.equal(get('device-status').textContent, 'Disconnected');
  assert.equal(list.hidden, true);
  assert.equal(get('create-token').disabled, true);
  assert.equal(get('retry-devices').hidden, false);
  api.devices = null;
  get('retry-devices').click();
  await settle();
  assert.equal(get('create-token').disabled, true);
  api.devices = devices;
  get('retry-devices').click();
  await settle();
  assert.equal(get('device-status').textContent, '');
  assert.equal(get('retry-devices').hidden, true);
  boxes()[0].click();
  get('token-label').value = 'candidate';
  api.devices = Promise.reject(new Error('Dropped refresh'));
  await window.loadDevices();
  get('token-form').dispatchEvent(new window.Event('submit', {cancelable: true}));
  assert.equal(api.posts.length, 0);
  scope.click();
  await submit();
  assert.deepEqual(api.posts[0].body, {label: 'candidate', scopes: ['read', 'releases:sync']});
});

test('empty eligible set renders once in the active language, even with creation disabled', async t => {
  const {window, start, api, get, scope, list, boxes} = boot(t, {enabled: false});
  api.devices = devices.slice(2);
  await start();
  assert.equal(get('create-token').disabled, true);
  assert.equal(list.querySelector('p'), null);
  assert.equal(await window.I18n.setLanguage('es'), true);
  scope.click();
  await settle();
  const hint = list.querySelector('p');
  assert.equal(hint.textContent, window.I18n.t('No active clocks registered yet.'));
  assert.equal(boxes().length, 0);
  scope.click();
  scope.click();
  assert.equal(list.querySelector('p'), hint);
});

test('scope changes share one request and never submit stale checks during a refresh', async t => {
  const {window, get, start, api, scope, boxes, submit} = boot(t, {checked: true});
  await start();
  boxes()[0].click();
  get('token-label').value = 'pending';
  const slow = Promise.withResolvers();
  api.devices = slow.promise;
  const pending = window.loadDevices();
  scope.click();
  assert.equal(get('create-token').disabled, false);
  scope.click();
  assert.equal(get('create-token').disabled, true);
  get('token-form').dispatchEvent(new window.Event('submit', {cancelable: true}));
  assert.equal(api.posts.length, 0);
  scope.click();
  await submit();
  assert.equal(api.posts[0].body.candidate_devices, undefined);
  scope.click();
  assert.equal(get('create-token').disabled, true);
  assert.equal(api.requests.filter(r => r.endsWith('/devices')).length, 2);
  slow.resolve(devices.slice(1));
  await pending;
  assert.equal(boxes().length, 1);
  assert.equal(boxes()[0].checked, false);
  get('token-label').value = 'all';
  await submit();
  assert.equal(get('token-form-result').textContent, 'Select at least one test clock.');
  const scopes = [...get('token-scopes').querySelectorAll('input')];
  for (const box of scopes) if (box.checked) box.click();
  await submit();
  assert.equal(get('token-form-result').textContent, 'Select at least one scope.');
  for (const box of scopes) box.click();
  boxes()[0].click();
  await submit();
  assert.deepEqual(api.posts[1].body, {label: 'all', scopes: scopes.map(box => box.value),
    candidate_devices: [devices[1].installation_id]});
});

test('manual refresh supersedes slow inventory and token results, including withdrawn permission', async t => {
  const {get, start, api, scope, boxes, submit} = boot(t, {checked: true});
  const stale = Promise.withResolvers();
  const oldTokens = Promise.withResolvers();
  api.devices = stale.promise;
  api.tokens = oldTokens.promise;
  const ready = start();
  api.enabled = false;
  api.tokens = [];
  api.devices = devices.slice(1);
  get('refresh-tokens').click();
  await settle();
  stale.resolve(devices);
  oldTokens.resolve(tokens);
  await ready;
  assert.equal(get('tokens-tbody').textContent.trim(), 'No API tokens created yet.');
  assert.deepEqual(boxes().map(box => box.value), [devices[1].installation_id]);
  boxes()[0].click();
  get('token-label').value = 'disabled';
  await submit();
  scope.click();
  await submit();
  assert.equal(get('create-token').disabled, true);
  assert.equal(api.posts.length, 0);
});

test('denied access invalidates cached checks and pending replies in both directions', async t => {
  const {get, start, api, boxes, submit} = boot(t, {checked: true});
  await start();
  boxes()[0].click();
  const clocks = Promise.withResolvers();
  api.devices = clocks.promise;
  api.sessionLost = true;
  get('refresh-tokens').click();
  await settle();
  clocks.resolve(devices);
  await settle();
  assert.equal(get('tokens-tbody').rows.length, 0);
  assert.equal(boxes().length, 0);
  assert.equal(get('create-token').disabled, true);
  api.sessionLost = false;
  api.deviceDenied = true;
  const entries = Promise.withResolvers();
  api.tokens = entries.promise;
  get('refresh-tokens').click();
  await settle();
  entries.resolve(tokens);
  await settle();
  assert.equal(get('tokens-tbody').rows.length, 0);
  assert.equal(get('create-token').disabled, true);
  api.deviceDenied = false;
  api.tokens = tokens;
  get('retry-devices').click();
  await settle();
  assert.equal(boxes()[0].checked, false);
  assert.equal(get('token-form-result').textContent, '');
  boxes()[0].click();
  api.failPost = 403;
  get('token-label').value = 'withdrawn';
  await submit();
  assert.equal(boxes().length, 0);
  assert.equal(get('create-token').disabled, true);
});

test('older server resolves names with one shared inventory, only for referenced IDs', async t => {
  const {get, api, scope, start, boxes} = boot(t);
  delete api.names;
  api.tokens = [{...tokens[0], candidate_devices: []}];
  await start();
  assert.deepEqual(api.requests, ['GET /admin/api/tokens']);
  api.tokens = tokens;
  const clocks = Promise.withResolvers();
  api.devices = clocks.promise;
  get('refresh-tokens').click();
  await settle();
  scope.click();
  clocks.resolve([...devices, {...devices[0], installation_id: devices[0].installation_id.toUpperCase(),
    friendly_name: 'Last <&>', blocked_at: 1}]);
  await settle();
  assert.equal(boxes().length, 2);
  assert.equal(get('tokens-tbody').rows[0].cells[2].textContent,
    'Last <&> (ABC00000), ABC00001, Blocked (ABC00002), Retired (ABC00003), deadbeef');
  assert.equal(api.requests.filter(r => r.endsWith('/devices')).length, 1);
});

test('new nicknames, revoke and empty lists need no inventory while the picker is closed', async t => {
  const {get, api, start} = boot(t);
  await start();
  api.names = {[devices[0].installation_id]: '<b>Changed</b>'};
  get('refresh-tokens').click();
  await settle();
  assert.match(get('tokens-tbody').textContent, /<b>Changed<\/b>/);
  assert.equal(get('tokens-tbody').querySelector('b'), null);
  get('tokens-tbody').querySelector('button').click();
  await settle();
  assert.equal(get('tokens-tbody').textContent.trim(), 'No API tokens created yet.');
  assert.deepEqual(api.requests, ['GET /admin/api/tokens', 'GET /admin/api/tokens',
    'POST /admin/api/tokens/example/revoke', 'GET /admin/api/tokens']);
});
