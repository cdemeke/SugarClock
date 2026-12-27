// With fleet/requirements.txt installed, run:
// npm install --prefix tests/browser --no-save jsdom@26.1.0
// node --test tests/browser/fleet-devices.cjs
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const {JSDOM} = require('jsdom');

const root = path.resolve(__dirname, '../..');
const read = file => fs.readFileSync(path.join(root, 'fleet/sugarfleet/static', file), 'utf8');
// Render the full and filtered pages with the real route, without starting a server.
const [empty, populated, boston, unknown, missing, version, changed, recent, full] = JSON.parse(execFileSync('python3', ['-c', `
import json, tempfile
from fleet.sugarfleet import create_app, db

with tempfile.TemporaryDirectory() as directory:
    app = create_app(dict(TESTING=True, DATABASE=directory+'/db', SECRET_KEY='x'*32,
                          GITHUB_ALLOWLIST='test', IP_GEOLOCATION_ENABLED=False))
    client = app.test_client()
    with client.session_transaction() as session:
        session.update(github_login='test', csrf_token='fixture')
    def render(**params):
        response = client.get('/admin/devices', query_string=params)
        assert response.status_code == 200
        return response.text
    empty = render()
    assert render(q='1.4.2') == empty
    with app.app_context():
        conn = db.get_db()
        conn.executemany("""INSERT INTO devices
            (installation_id, credential_hash, hardware, management_protocol, first_seen, last_seen,
             timezone, friendly_name, firmware_version, detected_city, detected_country_code)
            VALUES (?, 'fixture', 'test', 1, 1, ?, 'UTC', ?, ?, ?, ?)""", [
            ('abc00001', 3, 'Café & Desk', '1.4.2', 'Boston', 'US'),
            ('abc00002', 2, 'Desk upstairs', '1.4.3', 'East Boston', 'US'),
            ('abc00003', 1, '東京', '1.4.3', '', '')])
        conn.commit()
    pages = [empty, render(), render(location=' BOSTON, us ', q='東京'),
             render(location='Unknown'), render(location='missing'), render(q='1.4.2')]
    with app.app_context():
        conn = db.get_db()
        conn.execute("""INSERT INTO devices
            (installation_id, credential_hash, hardware, management_protocol, first_seen,
             last_seen, timezone, firmware_version, friendly_name) VALUES ('abc00004', 'fixture', 'test',
             1, 1, 4, 'UTC', '1.4.3', '<img src=x onerror=alert(1)>')""")
        conn.commit()
    pages.append(render())
    with app.app_context():
        conn = db.get_db()
        conn.executemany("""INSERT INTO devices
            (installation_id, credential_hash, hardware, management_protocol, first_seen,
             last_seen, timezone, firmware_version, friendly_name) VALUES
             (?, 'private-hash', 'test', 1, 1, 5, 'UTC', '1.4.3', ?)""",
             [(f'fixture-{i}', f'Clock {i}') for i in range(150)])
        conn.execute("UPDATE devices SET detected_region='Massachusetts', blocked_at=1, "
                     "last_ota_result='deferred', capabilities_json=? WHERE id=1", (json.dumps(['fleet_rollout_v1']),))
        conn.execute("UPDATE devices SET retired_at=1, friendly_name='' WHERE id=2")
        conn.execute("UPDATE devices SET friendly_name='</script><img src=x>' WHERE id=4")
        conn.commit()
    print(json.dumps([*pages, render(recent=1), render()]))
`], {cwd: root, encoding: 'utf8'}));

function boot(t, params = {}, html = populated) {
  const {window} = new JSDOM(html, {
    url: 'https://fleet.invalid/admin/devices?' + new URLSearchParams(params), runScripts: 'outside-only'
  });
  const errors = [];
  window.addEventListener('error', event => errors.push(event.message));
  t.after(() => {
    window.close();
    assert.deepEqual(errors, []);
  });
  const {document} = window;
  const input = document.getElementById('device-search');
  const body = document.getElementById('devices-table').tBodies[0];
  window.fetch = async url => {
    assert.equal(url.pathname, '/static/locales/es.json');
    return {ok: true, json: async () => JSON.parse(read('locales/es.json'))};
  };
  const requests = [];
  window.XMLHttpRequest = class {
    open(method, url) {
      assert.equal(method, 'GET');
      assert.equal(url.href, 'https://fleet.invalid/admin/devices');
      this.responseURL = url.href;
    }
    send() {
      assert.equal(this.responseType, 'document');
      assert.ok(this.timeout > 0);
      requests.push(this);
    }
    finish(html, status = 200) {
      this.status = status;
      this.response = html ? new window.DOMParser().parseFromString(html, 'text/html') : null;
      return this.onloadend();
    }
  };
  Object.defineProperty(document, 'currentScript', {value: document.querySelector('script[src$="i18n.js"]')});
  window.eval(read('i18n.js'));
  window.eval(read('fleet.js'));
  for (const script of document.querySelectorAll('script:not([src])')) window.eval(script.text);
  const visible = () => [...document.querySelectorAll('tbody tr:not([hidden]) a')].map(a => a.textContent);
  function search(value) {
    input.value = value;
    input.dispatchEvent(new window.Event('input', {bubbles: true}));
    return visible();
  }
  return {window, body, input, visible, search, requests};
}

const all = ['Café & Desk', 'Desk upstairs', '東京'];

test('typing changes only affected rows, including on backspace and clear', t => {
  const {window, body, visible, search} = boot(t);
  const observer = new window.MutationObserver(() => {});
  observer.observe(body, {subtree: true, attributeFilter: ['hidden']});
  assert.deepEqual(visible(), all);
  for (const [query, expected, writes] of [
    [' dEsK ', all.slice(0, 2), 1],
    ['Desk u', [all[1]], 1],
    ['Desk up', [all[1]], 0],
    ['Desk', all.slice(0, 2), 1],
    ['missing', [], 2],
    ['still missing', [], 0],
    ['   ', all, 3],
    ['', all, 0],
  ]) {
    assert.deepEqual(search(query), expected, query);
    assert.equal(observer.takeRecords().length, writes, query);
  }
});

test('free text q and edits survive localization', async t => {
  const {window, input, visible, search, requests} = boot(t, {location: '', q: ' 1.4.3 '});
  assert.equal(input.value, ' 1.4.3 ');
  assert.deepEqual(visible(), all.slice(1));
  const original = input.placeholder;
  await new Promise(resolve => window.addEventListener('load', resolve, {once: true}));
  assert.equal(await window.I18n.setLanguage('es'), true);
  assert.notEqual(input.placeholder, original);
  assert.deepEqual(visible(), all.slice(1));
  assert.deepEqual(search('CAFÉ &'), [all[0]]);
  assert.deepEqual(search('東京'), [all[2]]);
  assert.deepEqual(search('ABC00002'), [all[1]]);
  assert.deepEqual(search(''), all);
  assert.equal(requests.length, 0);
});

test('version links keep local matches on disconnect and apply the latest edit after retry', async t => {
  const {window, input, visible, search, requests} = boot(t, {q: '1.4.2'}, version);
  assert.equal(input.value, '1.4.2');
  assert.deepEqual(visible(), [all[0]]);
  assert.equal(requests.length, 0);
  assert.deepEqual(search('Desk'), [all[0]]);
  await requests[0].finish(null, 0);
  assert.deepEqual(visible(), [all[0]]);
  const retry = window.document.getElementById('retry-clocks');
  assert.equal(retry.hidden, false);
  retry.click();
  search('');
  search('1.4.3');
  assert.equal(requests.length, 2);
  await requests[1].finish(populated);
  assert.deepEqual(visible(), all.slice(1));
  assert.deepEqual(search(''), all);
  assert.equal(requests.length, 2);
});

test('location wins over q and is exact only before the first edit', async t => {
  const {input, visible, search, requests} = boot(t, {location: ' BOSTON, us ', q: '東京'}, boston);
  assert.equal(input.value, ' BOSTON, us ');
  assert.deepEqual(visible(), [all[0]]);
  assert.equal(requests.length, 0);
  search(input.value);
  await requests[0].finish(populated);
  assert.deepEqual(visible(), all.slice(0, 2));
  assert.deepEqual(search(''), all);
  assert.equal(requests.length, 1);

  const unavailable = boot(t, {location: 'Unknown'}, unknown);
  assert.deepEqual(unavailable.visible(), [all[2]]);
  unavailable.search('Unknown');
  await unavailable.requests[0].finish(populated);
  assert.deepEqual(unavailable.visible(), []);
  assert.deepEqual(unavailable.search('1.4.3'), all.slice(1));
});

test('edits while loading use one request and apply the latest value to fresh rows', async t => {
  const {window, input, visible, search, requests} = boot(t, {location: 'missing'}, missing);
  const {document} = window;
  assert.deepEqual(visible(), []);
  assert.equal(document.querySelector('.empty'), null);
  input.focus();
  search('desk');
  search('');
  search('ABC00004');
  assert.equal(requests.length, 1);
  assert.equal(document.getElementById('loading-clocks').hidden, false);
  await requests[0].finish(changed);
  assert.deepEqual(visible(), ['<img src=x onerror=alert(1)>']);
  assert.equal(document.querySelector('tbody img'), null);
  assert.equal(document.getElementById('device-count').textContent, '4');
  assert.equal(document.activeElement, input);
  assert.equal(document.getElementById('loading-clocks').hidden, true);
  assert.ok(document.querySelector('tbody [data-time]').textContent);
  assert.deepEqual(search('CAFÉ'), [all[0]]);
  assert.equal(requests.length, 1);
});

test('failed, redirected and truncated loads preserve local results and allow retry', async t => {
  const {window, search, visible, requests} = boot(t, {location: 'Boston, US'}, boston);
  const retry = window.document.getElementById('retry-clocks');
  search('desk');
  for (const [html, status, redirected] of [
    [null, 0], [populated, 503], [populated, 200, true], [populated.split('</table>')[0], 200]
  ]) {
    const request = requests.at(-1);
    if (redirected) request.responseURL = 'https://fleet.invalid/auth/login';
    await request.finish(html, status);
    assert.deepEqual(visible(), [all[0]]);
    assert.equal(retry.hidden, false);
    retry.click();
    assert.equal(retry.hidden, true);
  }
  await requests.at(-1).finish(populated);
  assert.deepEqual(visible(), all.slice(0, 2));
  assert.equal(requests.length, 5);
});

test('the empty fleet message stays visible through filtering', t => {
  const {body, search, requests} = boot(t, {location: 'Boston, US'}, empty);
  assert.ok(body.querySelector('tr:not([hidden]) .empty'));
  search('desk');
  assert.equal(requests.length, 0);
  assert.ok(body.querySelector('tr:not([hidden]) .empty'));
});

test('recent navigation keeps all clocks searchable locally and restores the history input', async t => {
  const {window, input, search, requests, visible} = boot(t, {recent: 1}, recent);
  const {document} = window;
  const more = document.getElementById('all-clocks');
  assert.equal(input.disabled, false);
  assert.equal(document.getElementById('device-count').textContent, '154');
  assert.equal(visible().length, 50);
  assert.equal(search('CLOCK').length, 50);
  assert.equal(document.getElementById('matching-clocks').textContent, '150');
  assert.deepEqual(search('Boston, MA,'), [all[0]]);
  assert.equal(more.hidden, true);
  assert.deepEqual(search(' abc00002 '), ['abc00002']);
  assert.deepEqual(search('Unknown'), []);
  assert.deepEqual(search('/script'), ['</script><img src=x>']);
  assert.equal(document.querySelector('img'), null);
  input.value = '東京';
  window.dispatchEvent(new window.Event('pageshow'));
  await new Promise(resolve => window.setTimeout(resolve, 0));
  assert.deepEqual(visible(), ['東京']);
  assert.equal(await window.I18n.setLanguage('es'), true);
  assert.equal(more.textContent, 'Mostrar todos');
  assert.deepEqual(visible(), ['東京']);
  assert.equal(search('').length, 50);
  assert.equal(more.hidden, false);
  assert.equal(requests.length, 0);
});

test('show all keeps edits made during expansion and matches the ordinary table', async t => {
  const {window, input, search, requests, visible} = boot(t, {recent: 1}, recent);
  const {document} = window;
  const loading = document.getElementById('expanding-clocks');
  const finished = new Promise(resolve => {
    new window.MutationObserver(() => { if (loading.hidden) resolve(); }).observe(loading, {attributes: true});
  });
  search('Clock');
  document.getElementById('all-clocks').click();
  assert.equal(loading.hidden, false);
  assert.equal(document.activeElement, input);
  search('Café');
  await finished;
  assert.deepEqual(visible(), [all[0]]);
  assert.equal(search('').length, 154);
  assert.equal(document.querySelector('tbody').id, 'i18n-skip');
  const rows = doc => [...doc.querySelectorAll('tbody tr')].map(row => [
    row.dataset.search, row.dataset.location, row.querySelector('a').href,
    row.querySelector('.pill').className, ...[...row.cells].map(cell => cell.textContent),
  ]);
  assert.deepEqual(rows(document), rows(boot(t, {}, full).window.document));
  assert.equal(await window.I18n.setLanguage('es'), true);
  assert.deepEqual(search('ABC00003'), ['東京']);
  assert.equal(requests.length, 0);
});

test('an interrupted index leaves a native link to every clock, with partial search disabled', t => {
  const {window} = new JSDOM(recent.slice(0, recent.indexOf('fixture-100')));
  t.after(() => window.close());
  const {document} = window;
  assert.equal(document.querySelectorAll('tbody a').length, 50);
  assert.equal(document.querySelector('#device-search').disabled, true);
  assert.equal(document.querySelector('#all-clocks').getAttribute('href'), '/admin/devices');
});
