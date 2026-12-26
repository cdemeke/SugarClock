const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const page = fs.readFileSync('data/www/index.html', 'utf8');
const handlers = page.slice(page.indexOf('// Test Weather API'), page.indexOf('// Display prev/next controls'));
const queued = { queued: true, after_generation: 6 };
const ready = { generation: 7, pending: false, ok: true, glucose: 114, trend: 'Flat',
  temp: 20, humidity: 45, description: 'sunny' };
const pending = { generation: 7, pending: true };
const drop = { error: new TypeError('Network error') };
const stall = { headers: 90000 };
const stalledBody = { body: 90000 };

// Drive both real click handlers with virtual timers. Count a GET as active until
// the body settles so racing a timeout against an uncancelled read fails the test.
async function click(kind, { post = {}, results = [], config, cancellation = 'working', latency = 50 } = {}) {
  let now = 0, sequence = 0, active = 0, peak = 0, gets = 0, posts = 0, configs = 0, updates = 0;
  const timers = new Map();
  function setTimeout(fn, ms) {
    timers.set(++sequence, { fn, at: now + ms });
    return sequence;
  }
  const clearTimeout = id => timers.delete(id);
  function delay(ms, signal) {
    return new Promise((resolve, reject) => {
      const id = setTimeout(resolve, ms);
      if (signal && cancellation === 'working') {
        signal.addEventListener('abort', () => {
          clearTimeout(id);
          reject(new DOMException('Aborted', 'AbortError'));
        }, { once: true });
      }
    });
  }

  const elements = {};
  function element(id) {
    return elements[id] ||= { value: id === 'data_source' && config ? '3' : '',
      addEventListener(event, fn) { this.click = fn; } };
  }
  const button = element('test-' + kind + '-btn');
  const result = element('test-' + kind + '-result');
  const requests = [];
  async function fetch(url, { method = 'GET', signal } = {}) {
    requests.push([method, url]);
    let step, data, status = 200;
    if (method === 'POST') {
      posts++;
      step = post;
      data = queued;
      status = 202;
    } else if (url === '/api/config') {
      configs++;
      step = config;
      data = {};
    } else {
      step = results[gets++] || {};
      data = ready;
      peak = Math.max(peak, ++active);
    }
    const isResult = url.endsWith('/result');
    const finish = () => { if (isResult) active--; };
    status = step.status ?? status;
    const ok = status >= 200 && status < 300;
    try {
      await delay(step.headers ?? latency, signal);
      if (step.error) throw step.error;
    } catch (e) {
      finish();
      throw e;
    }
    if (!ok && isResult) finish();
    return { status, ok, async json() {
      try {
        await delay(step.body || 0, signal);
        if (step.bodyError) throw step.bodyError;
        return 'data' in step ? step.data : data;
      } finally {
        if (ok) finish();
      }
    } };
  }

  vm.runInNewContext(handlers, {
    document: { getElementById: element }, I18n: { text: (el, text) => el.text = text, message: s => s },
    fetch, Date: { now: () => now }, setTimeout, clearTimeout, librePeopleEmail: '',
    AbortController: cancellation === 'missing' ? undefined : AbortController,
    updateLibrePeople() { updates++; },
  });
  let done = false;
  button.click().then(() => done = true);
  while (!done) {
    await new Promise(setImmediate); // Drain promise continuations before advancing time.
    assert.ok(peak <= 1);
    if (done) break;
    assert.equal(button.disabled, true);
    assert.ok(timers.size && now < 100000);
    const [id, { fn, at }] = [...timers].sort((a, b) => a[1].at - b[1].at)[0];
    timers.delete(id);
    now = at;
    fn();
  }
  const url = '/api/test/' + kind;
  assert.equal(posts, 1);
  assert.equal(configs, config ? 1 : 0);
  assert.deepEqual(requests, [['POST', url], ...Array(gets).fill(['GET', url + '/result']),
    ...(config ? [['GET', '/api/config']] : [])]);
  assert.equal(button.disabled, false);
  if (cancellation === 'working') assert.equal(timers.size, 0);
  return { elapsed: now, gets, outcome: result.className, text: result.text, updates };
}

for (const kind of ['glucose', 'weather']) {
  test(kind + ' preserves healthy, slow and stale/pending polls', async () => {
    for (const latency of [50, 4500, 8000]) {
      const run = await click(kind, { latency });
      assert.equal(run.outcome, 'test-result test-success');
      assert.equal(run.elapsed, 1000 + 2 * latency);
      assert.equal(run.gets, 1);
    }
    const run = await click(kind, { results: [drop, { data: { ...ready, generation: 6 } }, { data: pending }] });
    assert.equal(run.gets, 4);
    assert.equal(run.outcome, 'test-result test-success');
  });

  test(kind + ' retries only a transport failure, once per click', async () => {
    for (const step of [stall, stalledBody, drop, { bodyError: drop.error },
      { error: new DOMException('Timed out', 'TimeoutError') }, { error: new DOMException('Lost', 'NetworkError') }]) {
      const run = await click(kind, { results: [step] });
      assert.equal(run.outcome, 'test-result test-success');
      assert.equal(run.elapsed, step.headers || step.body ? 7100 : 2150);
      assert.equal(run.gets, 2);
    }
    for (const results of [[drop, drop], [drop, { data: pending }, drop]]) {
      const run = await click(kind, { results });
      assert.equal(run.outcome, 'test-result test-error');
      assert.equal(run.gets, results.length);
    }
  });

  test(kind + ' rejects malformed replies, HTTP errors and provider failures without retry', async () => {
    for (const step of [{ bodyError: new SyntaxError() }, { error: new Error() }, { data: null }, { data: {} },
      { data: { generation: 7, pending: false } }, { status: 404 }, { status: 503 }]) {
      const run = await click(kind, { results: [step] });
      assert.equal(run.outcome, 'test-result test-error');
      assert.equal(run.gets, 1);
    }
    const failed = { ...ready, ok: false, error: 'Could not start glucose request' };
    const run = await click(kind, { results: [{ data: failed }] });
    assert.equal(run.text, failed.error);
    assert.equal(run.gets, 1);
  });

  test(kind + ' bounds repeated stalls, the final sleep and uncancellable reads', async () => {
    for (const results of [[stall, stalledBody], [stalledBody, stall], Array(60).fill({ data: pending })]) {
      const run = await click(kind, { results });
      assert.equal(run.elapsed, 60050);
      assert.equal(run.gets, results.length === 2 ? 2 : 57);
      assert.match(run.text, /test timed out/);
    }
    for (const cancellation of ['missing', 'ignored']) {
      assert.equal((await click(kind, { cancellation, results: [drop] })).outcome, 'test-result test-success');
      const run = await click(kind, { cancellation, results: [stalledBody] });
      assert.equal(run.elapsed, 60050);
      assert.equal(run.gets, 1);
      assert.match(run.text, /test timed out/);
    }
  });

  test(kind + ' never repeats an ambiguous POST or polls after a failed POST', async () => {
    for (const post of [drop, stall, stalledBody, { data: {} }, { data: { queued: true } },
      { status: 200, data: {} }, { status: 409, data: { error: 'Network busy' } }]) {
      const run = await click(kind, { post });
      assert.equal(run.gets, 0);
      assert.equal(run.outcome, 'test-result test-error');
      if (post.headers || post.body) assert.equal(run.elapsed, 30000);
      if (post.status === 409) assert.equal(run.text, 'Network busy');
    }
  });
}

test('Libre refresh is bounded and cannot replace a valid result', async () => {
  assert.equal((await click('glucose', { config: {} })).updates, 1);
  for (const config of [stall, stalledBody, drop, { status: 500 }, { bodyError: new SyntaxError() }]) {
    const run = await click('glucose', { config });
    assert.equal(run.outcome, 'test-result test-success');
    assert.equal(run.updates, 0);
    assert.ok(run.elapsed <= 6100);
  }
});
