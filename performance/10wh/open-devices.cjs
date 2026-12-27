// Run with node --expose-gc. The Flask test client uses a fresh local database.
// Both source trees must be trusted. Only the Fleet app is extracted.
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {JSDOM} = require('jsdom');

const render = `
import gzip, random, statistics, sys, tempfile, time, uuid
from fleet.sugarfleet import create_app, db

n = int(sys.argv[1])
with tempfile.TemporaryDirectory() as folder:
    app = create_app(dict(TESTING=True, DATABASE=folder+'/db', SECRET_KEY='x'*32,
                          GITHUB_ALLOWLIST='test', IP_GEOLOCATION_ENABLED=False))
    client = app.test_client()
    rng = random.Random(32)
    with client.session_transaction() as session:
        session.update(github_login='test', csrf_token='fixture')
    with app.app_context():
        c = db.get_db()
        c.executemany("""INSERT INTO devices
            (installation_id, credential_hash, hardware, management_protocol, first_seen,
             last_seen, timezone, friendly_name, firmware_version, detected_city,
             detected_country_code, capabilities_json)
            VALUES (?, 'fixture', 'ulanzi-tc001-esp32-4mb', 1, 1, ?, 'UTC', ?, '1.4.3', ?,
                    'US', '["fleet_rollout_v1"]')""",
            ((str(uuid.UUID(int=rng.getrandbits(128))), 1800000000-i//3, f"Clock {i} & Desk",
              ["Boston","Irvine","Bellevue"][i%3]) for i in range(n)))
        c.commit()
    times = []
    for _ in range(6):
        start = time.perf_counter_ns()
        response = client.get(sys.argv[2])
        assert response.status_code == 200
        times.append((time.perf_counter_ns()-start)/1e6)
    print(n, 'bytes', len(response.data), 'gzip', len(gzip.compress(response.data)),
          'server ms', round(statistics.median(times[1:]), 2), file=sys.stderr)
    sys.stdout.buffer.write(response.data)
`;

function measure(cwd, route, count) {
  const html = execFileSync('python3', ['-c', render, String(count), route], {
    cwd, maxBuffer: 16 * 1024 * 1024, encoding: 'utf8', stdio: ['ignore', 'pipe', 'inherit']
  });
  const scripts = ['i18n.js', 'fleet.js'].map(name =>
    fs.readFileSync(path.join(cwd, 'fleet/sugarfleet/static', name), 'utf8'));
  const total = [], edit = [];
  for (let trial = 0; trial < 3; trial++) {
    global.gc();
    const start = performance.now();
    const {window} = new JSDOM(html, {url: 'https://fleet.invalid' + route, runScripts: 'outside-only'});
    const {document} = window;
    try {
      let requests = 0;
      window.XMLHttpRequest = class { constructor() { requests++; } open() {} send() {} };
      Object.defineProperty(document, 'currentScript', {value: document.querySelector('script[src$="i18n.js"]')});
      for (const script of scripts) window.eval(script);
      for (const script of document.querySelectorAll('script:not([src])')) window.eval(script.text);
      const input = document.querySelector('#device-search');
      const beforeEdit = performance.now();
      input.value = 'Clock ' + (count - 1) + ' & Desk';
      input.dispatchEvent(new window.Event('input', {bubbles: true}));
      const links = document.querySelectorAll('tbody tr:not([hidden]) a');
      const end = performance.now();
      assert.equal(requests, 0);
      assert.equal(links.length, 1);
      assert.equal(links[0].getAttribute('href'), '/admin/devices/' + count);
      total.push(end - start);
      edit.push(end - beforeEdit);
    } finally {
      window.close();
    }
  }
  const median = values => values.sort((a, b) => a - b)[1].toFixed(1);
  console.log(count, 'startup through match ms', median(total), 'edit ms', median(edit));
}

const [base = 'fed051c9', head = 'a582f97d'] = process.argv.slice(2);
for (const [source, route] of [[base, '/admin/devices'], [head, '/admin/devices?recent=1']]) {
  console.log(source, route);
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'open-devices-'));
  try {
    let cwd = temp;
    if (fs.existsSync(source) && fs.statSync(source).isDirectory()) {
      cwd = path.resolve(source);
    } else {
      const commit = execFileSync('git', ['rev-parse', '--verify', source + '^{commit}'], {encoding: 'utf8'}).trim();
      const input = execFileSync('git', ['archive', commit, 'fleet'], {maxBuffer: 32 * 1024 * 1024});
      execFileSync('tar', ['-xf', '-', '-C', temp], {input});
    }
    for (const count of [100, 1000, 5000, 10000]) measure(cwd, route, count);
  } finally {
    fs.rmSync(temp, {recursive: true, force: true});
  }
}
