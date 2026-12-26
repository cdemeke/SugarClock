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
// Render both states with the real route, without starting a server.
const [empty, populated] = JSON.parse(execFileSync('python3', ['-c', `
import json, tempfile
from fleet.sugarfleet import create_app, db

with tempfile.TemporaryDirectory() as directory:
    app = create_app(dict(TESTING=True, DATABASE=directory+'/db', SECRET_KEY='x'*32,
                          GITHUB_ALLOWLIST='test', IP_GEOLOCATION_ENABLED=False))
    client = app.test_client()
    with client.session_transaction() as session:
        session.update(github_login='test', csrf_token='fixture')
    def render():
        response = client.get('/admin/devices')
        assert response.status_code == 200
        return response.text
    empty = render()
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
    print(json.dumps([empty, render()]))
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
  Object.defineProperty(document, 'currentScript', {value: document.querySelector('script[src$="i18n.js"]')});
  window.eval(read('i18n.js'));
  window.eval(read('fleet.js'));
  for (const script of document.querySelectorAll('script:not([src])')) window.eval(script.text);
  const visible = () => [...body.querySelectorAll('tr:not([hidden]) a')].map(a => a.textContent);
  function search(value) {
    input.value = value;
    input.dispatchEvent(new window.Event('input', {bubbles: true}));
    return visible();
  }
  return {window, body, input, visible, search};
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
  const {window, input, visible, search} = boot(t, {q: ' 1.4.3 '});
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
});

test('location wins over q and is exact only before the first edit', t => {
  const {input, visible, search} = boot(t, {location: ' BOSTON, us ', q: '東京'});
  assert.equal(input.value, ' BOSTON, us ');
  assert.deepEqual(visible(), [all[0]]);
  assert.deepEqual(search(input.value), all.slice(0, 2));
  assert.deepEqual(search(''), all);
  assert.deepEqual(boot(t, {location: 'Unknown'}).visible(), [all[2]]);
});

test('the empty fleet message stays visible through filtering', t => {
  const {body, search} = boot(t, {location: 'Boston, US'}, empty);
  assert.ok(body.querySelector('tr:not([hidden]) .empty'));
  search('desk');
  assert.ok(body.querySelector('tr:not([hidden]) .empty'));
});
