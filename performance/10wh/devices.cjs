// Run from the tracking checkout with jsdom and the Fleet Python requirements.
// Keep the route and synthetic data fixed. Vary only the two device templates.
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const { JSDOM } = require('jsdom');

const render = `
import sys, tempfile, uuid
from jinja2 import ChoiceLoader, DictLoader
from fleet.sugarfleet import create_app, db

with tempfile.TemporaryDirectory() as folder:
    app = create_app(dict(TESTING=True, DATABASE=folder + '/db', SECRET_KEY='x' * 32,
                          GITHUB_ALLOWLIST='test', IP_GEOLOCATION_ENABLED=False))
    app.jinja_loader = ChoiceLoader([DictLoader({'devices.html': sys.stdin.read()}), app.jinja_loader])
    with app.app_context():
        conn = db.get_db()
        conn.executemany("""INSERT INTO devices
            (installation_id, credential_hash, hardware, management_protocol, first_seen, last_seen, timezone,
             friendly_name, firmware_version, detected_city, detected_country_code)
            VALUES (?, 'fixture', 'test', 1, 1, ?, 'UTC', ?, ?, ?, 'US')""",
            ((str(uuid.UUID(int=i)), i, f'Clock {i}', f'1.4.{i%7}', f'City {i%47}')
             for i in range(1, 1 + int(sys.argv[1]))))
        conn.commit()
    client = app.test_client()
    with client.session_transaction() as session:
        session.update(github_login='test', csrf_token='fixture')
    response = client.get('/admin/devices')
    assert response.status_code == 200
    sys.stdout.buffer.write(response.data)
`;

const queries = ['C', 'Cl', 'Clo', 'Clock', 'Clock 9', 'Clock 99', 'Clock 999',
                 'xyz', 'xy', 'x', '', '1.4.3', 'City 3', ''];

function measure(revision, count) {
  const input = execFileSync('git', ['show', revision + ':fleet/sugarfleet/templates/devices.html']);
  const html = execFileSync('python3', ['-c', render, String(count)], {
    input, maxBuffer: 16 * 1024 * 1024, encoding: 'utf8',
  });
  const {window} = new JSDOM(html, {url: 'https://fleet.invalid/admin/devices', runScripts: 'outside-only'});
  try {
    const doc = window.document;
    const search = doc.getElementById('device-search');
    const rows = Array.from(doc.querySelectorAll('[data-search]'));
    assert.equal(rows.length, count);
    const script = Array.from(doc.scripts).find(s => s.text.includes('filterDevices'));
    window.eval(script.text);
    const observer = new window.MutationObserver(() => {});
    observer.observe(doc.body, {subtree: true, attributes: true, attributeFilter: ['hidden']});
    const times = [];
    let changes = 0;
    for (let round = 0; round < 4; round++) {
      for (const query of queries) {
        search.value = query;
        const start = performance.now();
        search.dispatchEvent(new window.Event('input'));
        const elapsed = performance.now() - start;
        const writes = observer.takeRecords().length;
        if (round === 0) {
          for (const row of rows) assert.equal(row.hidden, !row.dataset.search.includes(query.toLowerCase()));
        } else {
          times.push(elapsed);
          changes += writes;
        }
      }
    }
    times.sort((a, b) => a - b);
    console.log({revision, count, changes, inputs: times.length,
      medianMs: times[Math.floor(times.length / 2)].toFixed(2),
      p95Ms: times[Math.ceil(times.length * 0.95) - 1].toFixed(2),
      totalMs: times.reduce((a, b) => a + b, 0).toFixed(2)});
  } finally {
    window.close();
  }
}

for (const count of [4, 1000, 10000]) {
  for (const revision of ['72a761a9', '6b079e2d']) measure(revision, count);
}
