// Run with npm ci --prefix tests/browser && node --test tests/browser/fleet-releases.cjs
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {JSDOM} = require('jsdom');

const read = file => fs.readFileSync(path.join(__dirname, '../../fleet/sugarfleet', file), 'utf8');
const template = read('templates/releases.html');
const content = template.split('{% block content %}')[1].split('{% endblock %}')[0];
const script = template.split('{% block scripts %}<script>')[1].split('</script>')[0];
const settle = () => new Promise(resolve => setImmediate(resolve));
const releases = [
  {id: 1, channel: 'stable', version: '0.4.0', hardware: 'esp'},
  {id: 2, channel: 'stable', version: '0.3.8', hardware: 'esp', minimum_ota_version: '0.3.2'},
  {id: 3, channel: 'beta', version: '0.5.0', hardware: 'esp'},
  {id: 4, channel: 'stable', version: '0.6.0', metadata_complete: false},
];
function clock(n, fields = {}) {
  return {id: n, installation_id: String(n).padStart(8, '0') + '-1234-1234-1234-000000000000',
    friendly_name: 'Clock ' + n, hardware: 'esp', rollout_capable: true,
    connectivity: 'online', firmware_version: '0.3.2', ...fields};
}

// Exercise the template's actual initialization, events, localization and request encoding.
async function boot(t, devices) {
  const {window} = new JSDOM('<script src="/static/i18n.js"></script>' + content,
    {url: 'https://fleet.invalid/admin/releases', runScripts: 'outside-only'});
  t.after(() => window.close());
  const {document} = window;
  const get = id => document.getElementById(id);
  const api = {devices, releases, posts: []};
  window.fleetCsrf = 'test-csrf';
  window.fetch = async (url, options) => {
    const {pathname} = new URL(url, window.location);
    if (pathname === '/static/locales/es.json') return Response.json(JSON.parse(read('static/locales/es.json')));
    if (pathname === '/admin/api/releases') return Response.json({releases: api.releases});
    if (pathname === '/admin/api/devices') return Response.json({devices: await api.devices});
    if (pathname === '/admin/api/releases/sync') return Response.json({imported: 0, unchanged: 1, errors: []});
    if (pathname === '/admin/api/rollouts') {
      if (options.method === 'POST') {
        api.posts.push({csrf: options.headers['X-CSRF-Token'], body: JSON.parse(options.body)});
        if (api.failPost) return Response.json({error: {message: 'Rejected'}}, {status: 409});
      }
      return Response.json({rollouts: []});
    }
    throw new Error('Unexpected request ' + url);
  };
  Object.defineProperty(document, 'currentScript', {value: document.querySelector('script')});
  window.eval(read('static/i18n.js'));
  window.eval(read('static/fleet.js'));
  window.eval(script);
  await settle();
  function change(id, value) {
    const input = get(id);
    input.value = value;
    input.dispatchEvent(new window.Event(input.type === 'search' ? 'input' : 'change', {bubbles: true}));
  }
  const list = get('candidate-clocks');
  const boxes = () => [...list.querySelectorAll('input')];
  const checked = () => boxes().filter(input => input.checked).map(input => input.value);
  const click = async id => { get(id).click(); await settle(); };
  return {window, api, get, list, change, boxes, checked,
    sync: () => click('sync'), submit: () => click('start-deployment')};
}

test('search typed before load applies on arrival and only changed matches write hidden', async t => {
  let finish;
  const loading = new Promise(resolve => { finish = resolve; });
  const {window, change, list, boxes, checked} = await boot(t, loading);
  const errors = [];
  window.addEventListener('error', event => errors.push(event.message));
  change('candidate-search', '  KITCHEN  ');
  assert.deepEqual(errors, []);
  finish([clock(1, {friendly_name: 'Kitchen'}), clock(2, {friendly_name: ''}),
    clock(3, {blocked_at: 1}), clock(4, {connectivity: 'retired'})]);
  await settle();
  const [kitchen, unnamed] = list.children;
  assert.deepEqual([...list.children].map(row => row.hidden), [false, true]);
  boxes()[0].click();

  const observer = new window.MutationObserver(() => {});
  observer.observe(list, {subtree: true, attributeFilter: ['hidden']});
  change('candidate-search', 'kit');
  assert.equal(observer.takeRecords().length, 0);
  change('candidate-search', 'missing');
  const writes = observer.takeRecords();
  assert.equal(writes.length, 1);
  assert.equal(writes[0].target, kitchen);
  change('candidate-search', ' 00000002-1234 ');
  assert.equal(kitchen.hidden, true);
  assert.equal(unnamed.hidden, false);
  assert.equal(observer.takeRecords().length, 1);
  change('candidate-search', '');
  assert.deepEqual([...list.children].map(row => row.hidden), [false, false]);
  assert.deepEqual(checked(), [clock(1).installation_id]);
  observer.disconnect();
});

test('unchanged rows survive release changes, search, synchronization and both deployment modes', async t => {
  const {window, api, get, list, change, boxes, checked, sync, submit} = await boot(t, [clock(3), clock(1), clock(2)]);
  const [first, second, third] = boxes();
  first.click(); second.click(); third.click(); second.click();
  change('candidate-search', '  cLoCk 2 ');
  assert.deepEqual([...list.children].map(row => row.hidden), [true, true, false]);
  assert.equal(get('selected-count').textContent, '2 clocks selected');
  const mutations = [];
  const observer = new window.MutationObserver(records => mutations.push(...records));
  observer.observe(list, {childList: true, subtree: true, attributes: true});
  change('release-id', '1');
  third.focus();
  await sync();
  assert.equal(window.document.activeElement, third);
  assert.equal(boxes()[0], first);
  assert.equal(get('release-id').querySelector('[value="4"]').disabled, true);
  await submit();
  assert.deepEqual(api.posts, [{csrf: 'test-csrf', body: {release_id: 1, kind: 'candidate',
    installation_ids: [clock(3).installation_id, clock(2).installation_id]}}]);
  get('deployment-kind').focus();
  change('deployment-kind', 'stable');
  assert.equal(window.document.activeElement, get('deployment-kind'));
  assert.equal(get('candidate-options').hidden, true);
  assert.equal(get('stable-options').hidden, false);
  assert.equal(get('release-id').querySelector('[value="3"]'), null);
  change('release-id', '2');
  get('initial-percentage').value = '27';
  await submit();
  assert.deepEqual(api.posts[1], {csrf: 'test-csrf', body: {release_id: 2, kind: 'stable', percentage: 27}});
  change('deployment-kind', 'candidate');
  mutations.push(...observer.takeRecords());
  observer.disconnect();
  assert.equal(mutations.length, 0);
  assert.equal(boxes()[2], third);
  assert.deepEqual(checked(), [first.value, third.value]);
  assert.deepEqual([...list.children].map(row => row.hidden), [true, true, false]);
  assert.equal(await window.I18n.setLanguage('es'), true);
  const count = window.I18n.t(window.I18n.message('{0} clocks selected', [2]));
  assert.notEqual(count, '2 clocks selected');
  assert.equal(get('selected-count').textContent, count);
  assert.equal(first.labels[0].querySelector('span').firstChild.textContent, 'Clock 3');
});

test('count reads live checks, including hidden rows, without querying the list on each click', async t => {
  const {api, change, get, list, boxes, sync, submit} = await boot(t, [clock(1), clock(2), clock(3)]);
  change('release-id', '1');
  change('candidate-search', 'Clock 2');
  const [first, second, third] = boxes();
  const query = t.mock.method(list, 'querySelectorAll');
  first.checked = true;
  second.click();
  assert.equal(get('selected-count').textContent, '2 clocks selected');
  first.checked = false;
  second.click();
  assert.equal(get('selected-count').textContent, '0 clocks selected');
  assert.equal(query.mock.callCount(), 0);
  query.mock.restore();

  third.checked = true;
  await sync();
  assert.equal(boxes()[2], third);
  assert.equal(get('selected-count').textContent, '1 clocks selected');
  first.checked = true;
  await submit();
  assert.deepEqual(api.posts[0].body.installation_ids, [first.value, third.value]);
});

test('intermediate exclusions never resurrect selections, even when the final rows match', async t => {
  const devices = [clock(1), clock(2, {firmware_version: '0.3.8'}), clock(3, {firmware_version: '0.3.1'}),
    clock(4), clock(5), clock(6), clock(7), clock(8)];
  const {api, change, list, boxes, checked, sync, submit, get} = await boot(t, devices);
  change('release-id', '3');
  const original = list.firstChild;
  boxes().forEach(box => box.click());
  change('deployment-kind', 'stable');
  assert.equal(get('release-id').value, '');
  change('release-id', '2');
  change('release-id', '1');
  api.devices = [devices[0], devices[1], devices[2], clock(4, {blocked_at: 1}),
    clock(5, {connectivity: 'retired'}), clock(6, {rollout_capable: false}), clock(7, {hardware: 'other'})];
  await sync();
  assert.equal(list.firstChild, original);
  api.devices = devices;
  await sync();
  change('deployment-kind', 'candidate');
  assert.equal(list.firstChild, original);
  assert.deepEqual(checked(), [clock(1).installation_id]);
  assert.equal(get('selected-count').textContent, '1 clocks selected');
  boxes()[0].click();
  change('release-id', '2');
  change('release-id', '1');
  await submit();
  assert.match(get('deployment-result').textContent, /Select at least one/);
  assert.deepEqual(api.posts, []);
});

test('changed data refreshes labels, search, eligibility, order, empty state and candidate POST', async t => {
  const {api, change, get, list, boxes, checked, sync, submit} = await boot(t, [clock(1), clock(2), clock(3)]);
  change('release-id', '1');
  boxes().forEach(box => box.click());
  change('candidate-search', '<NEW>');
  api.devices = [clock(3, {friendly_name: '<New>', firmware_version: '0.3.3', connectivity: 'offline'}),
    clock(2, {friendly_name: ''}), clock(1, {blocked_at: 3}), clock(4)];
  await sync();
  assert.deepEqual([...list.children].map(row => row.hidden), [false, true, true]);
  assert.equal(list.firstChild.textContent, '<New>00000003 · v0.3.3 · offline');
  assert.equal(list.querySelector('new'), null);
  assert.deepEqual(checked(), [clock(3).installation_id, clock(2).installation_id]);
  assert.equal(get('selected-count').textContent, '2 clocks selected');
  change('candidate-search', clock(2).installation_id);
  assert.deepEqual([...list.children].map(row => row.hidden), [true, false, true]);
  api.failPost = true;
  await submit();
  assert.equal(get('deployment-result').textContent, 'Rejected');
  assert.equal(get('start-deployment').disabled, false);
  assert.deepEqual(api.posts[0].body.installation_ids, checked());
  api.devices = [];
  await sync();
  assert.match(list.textContent, /No eligible/);
  assert.equal(get('selected-count').textContent, '0 clocks selected');
  api.devices = [clock(2)];
  await sync();
  assert.deepEqual(checked(), []);
});

test('stale startup responses and failed refreshes cannot overwrite a newer device snapshot', async t => {
  let finish;
  const slow = new Promise(resolve => { finish = resolve; });
  const {api, change, boxes, checked, sync, get} = await boot(t, slow);
  change('deployment-kind', 'stable');
  api.devices = [clock(2)];
  await sync();
  assert.equal(boxes().length, 0);
  change('deployment-kind', 'candidate');
  boxes()[0].click();
  finish([clock(1)]);
  await settle();
  assert.deepEqual(checked(), [clock(2).installation_id]);
  api.devices = Promise.reject(new Error('Offline'));
  api.releases = [];
  await sync();
  assert.equal(get('sync-result').textContent, 'Offline');
  assert.equal(get('sync').disabled, false);
  assert.equal(get('release-id').options.length, releases.length + 1);
  assert.deepEqual(checked(), [clock(2).installation_id]);
  assert.equal(get('selected-count').textContent, '1 clocks selected');
});

test('candidate release changes drop excluded IDs and retain eligible checks across same-size updates', async t => {
  const {api, change, boxes, checked, list, sync} = await boot(t, [clock(1), clock(2, {firmware_version: '0.3.8'})]);
  change('release-id', '1');
  boxes().forEach(box => box.click());
  change('release-id', '2');
  assert.deepEqual(checked(), [clock(1).installation_id]);
  change('release-id', '1');
  assert.deepEqual(checked(), [clock(1).installation_id]);
  change('candidate-search', 'renamed');
  api.devices = [clock(1, {friendly_name: 'Renamed'}), clock(2, {firmware_version: '0.3.8'})];
  await sync();
  assert.equal(list.firstChild.hidden, false);
  assert.match(list.firstChild.textContent, /^Renamed/);
  api.devices.reverse();
  await sync();
  assert.deepEqual(boxes().map(box => box.value), [clock(2).installation_id, clock(1).installation_id]);
  assert.deepEqual(checked(), [clock(1).installation_id]);
  assert.deepEqual([...list.children].map(row => row.hidden), [true, false]);
  change('candidate-search', clock(2).installation_id);
  assert.deepEqual([...list.children].map(row => row.hidden), [false, true]);
  change('release-id', '2');
  assert.deepEqual([...list.children].map(row => row.hidden), [true]);
  assert.deepEqual(checked(), [clock(1).installation_id]);
});

test('late startup failure does not report an error over a successful sync', async t => {
  let fail;
  const slow = new Promise((resolve, reject) => { fail = reject; });
  const {api, boxes, get, sync} = await boot(t, slow);
  api.devices = [clock(1)];
  await sync();
  fail(new Error('Stale failure'));
  await settle();
  assert.equal(get('deployment-result').textContent, '');
  assert.equal(boxes()[0].value, clock(1).installation_id);
});
