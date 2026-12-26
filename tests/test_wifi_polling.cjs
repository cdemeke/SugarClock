const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const vm = require('node:vm');

const page = fs.readFileSync(path.join(__dirname, '../data/www/index.html'), 'utf8');
const script = page.split('<script>').find(s => s.includes("let activeTab = 'glucose'")).split('</script>')[0];
const ignore = () => {};
const reply = data => ({ ok: true, json: async () => data });
const dropped = () => { throw Error('Radio unavailable'); };
const stalled = ({ signal }) => new Promise((_, reject) => {
  signal.addEventListener('abort', () => reject(signal.reason));
});

function boot(handlers = {}, hidden = false) {
  const elements = {}, events = {}, calls = [], timers = new Map();
  let now = 0, id = 0;
  function schedule(fn, ms, repeat = false) {
    timers.set(++id, { fn, at: now + ms, repeat, ms });
    return id;
  }
  async function advance(ms) {
    const end = now + ms;
    while (true) {
      await new Promise(setImmediate); // Drain fetch, body and rendering promises.
      const [key, timer] = [...timers].sort((a, b) => a[1].at - b[1].at)[0] || [];
      if (!timer || timer.at > end) break;
      now = timer.at;
      if (timer.repeat) timer.at += timer.ms;
      else timers.delete(key);
      timer.fn();
    }
    now = end;
  }
  const element = () => ({
    classList: { add: ignore, remove: ignore, toggle: ignore, contains: () => false },
    dataset: {}, style: {}, hidden: true, value: '0', closest: ignore, getClientRects: () => [],
    addEventListener: ignore, setAttribute: ignore, getAttribute: ignore, querySelector: element,
    querySelectorAll: () => [], replaceChildren: ignore, appendChild: ignore,
  });
  const document = {
    hidden, documentElement: element(), body: element(), createElement: element,
    getElementById: id => elements[id] ??= element(), querySelectorAll: () => [], querySelector: element,
    addEventListener: (name, fn) => { events[name] = fn; },
  };
  const location = { hash: '#connection' };
  const context = vm.createContext({
    document, location, history: { replaceState: ignore }, AbortController,
    window: { location, matchMedia: () => ({ matches: true, addEventListener: ignore }),
      addEventListener: ignore, scrollTo: ignore },
    I18n: { text: (el, text) => { el.textContent = text; }, message: t => t, t: t => t },
    PixelCompanions: { names: ['a'], draw: ignore },
    setTimeout: schedule, setInterval: (fn, ms) => schedule(fn, ms, true),
    clearTimeout: key => timers.delete(key), clearInterval: key => timers.delete(key),
    fetch: async (url, options) => {
      if (!url.startsWith('/api/wifi/')) return new Promise(ignore);
      const endpoint = url.slice('/api/wifi/'.length);
      calls.push({ endpoint, ...options });
      return handlers[endpoint] ? handlers[endpoint](options) : reply({});
    },
  });
  vm.runInContext(script, context);
  return {
    advance, elements, context, calls,
    count: endpoint => calls.filter(call => call.endpoint === endpoint).length,
    hide(value) { document.hidden = value; events.visibilitychange(); },
  };
}

test('deep link starts once, pauses dropped retries and resumes on return and visibility', async () => {
  const { context, hide, count, advance } = boot({ scan: dropped, status: dropped }, true);
  const counts = () => [count('scan'), count('status')];
  await advance(60000);
  assert.deepEqual(counts(), [0, 0]);
  hide(false);
  context.switchTab('connection');
  await advance(50);
  assert.deepEqual(counts(), [1, 1]);
  await advance(2000);
  assert.deepEqual(counts(), [2, 2]);
  context.switchTab('glucose');
  await advance(60000);
  assert.deepEqual(counts(), [2, 2]);
  context.switchTab('connection');
  await advance(50);
  hide(true);
  await advance(60000);
  assert.deepEqual(counts(), [3, 3]);
  hide(false);
  await advance(50);
  assert.deepEqual(counts(), [4, 4]);
});

test('a stalled body and scan time out before retrying and recover without overlap', async () => {
  const handlers = { status: options => ({ ok: true, json: () => stalled(options) }), scan: stalled };
  const { calls, count, advance, elements } = boot(handlers);
  await advance(4500);
  assert.equal(calls.length, 2);
  handlers.status = () => reply({ trial: 'connected' });
  handlers.scan = () => reply({ scanning: false });
  await advance(3000);
  assert.ok(calls.slice(0, 2).every(call => call.signal.aborted));
  assert.equal(count('status'), 2);
  assert.equal(count('scan'), 2);
  assert.equal(elements['wifi-progress'].className, 'wifi-progress success');
  assert.equal(elements['wifi-refresh-btn'].disabled, false);
});

test('late responses from before hide cannot restart scans or overwrite fresh status', async () => {
  let finishScan, finishStatus;
  const handlers = {
    scan: () => new Promise(resolve => { finishScan = resolve; }),
    status: () => new Promise(resolve => { finishStatus = resolve; }),
  };
  const { hide, count, advance, elements } = boot(handlers);
  hide(true);
  handlers.scan = () => reply({ scanning: false });
  handlers.status = () => reply({ trial: 'connected' });
  hide(false);
  await advance(0);
  finishScan(reply({ scanning: true }));
  finishStatus(reply({ trial: 'failed_auth' }));
  await advance(1500);
  assert.equal(count('scan'), 2);
  assert.equal(elements['wifi-refresh-btn'].disabled, false);
  assert.equal(elements['wifi-progress'].className, 'wifi-progress success');
  await advance(500);
  assert.equal(count('status'), 3);
});

test('manual refresh supersedes a stale scan, polls the cache and stops on completion', async () => {
  let finish, scans = 0;
  const { context, calls, count, advance, elements } = boot({
    scan: () => ++scans === 1 ? new Promise(resolve => { finish = resolve; }) : reply({ scanning: scans === 2 }),
    'scan/refresh': dropped,
  });
  await context.refreshScan();
  assert.equal(calls.find(c => c.endpoint === 'scan/refresh').method, 'POST');
  await advance(1600);
  assert.equal(elements['wifi-refresh-btn'].disabled, true);
  await advance(1000);
  finish(reply({ scanning: true }));
  await advance(6000);
  assert.equal(count('scan/refresh'), 1);
  assert.equal(count('scan'), 3);
  assert.equal(elements['wifi-refresh-btn'].disabled, false);
});

test('joining survives a late idle reply, a queued trial and navigation until terminal', async () => {
  let oldStatus, accept;
  const trials = ['failed_auth', 'associating', 'authenticating', 'connected'];
  const { context, elements, count, advance, hide } = boot({
    status: () => !oldStatus ? new Promise(resolve => { oldStatus = resolve; }) : reply({ trial: trials.shift() }),
    connect: () => new Promise(resolve => { accept = resolve; }),
  });
  const join = context.joinNetwork();
  context.switchTab('glucose');
  await advance(3000);
  assert.equal(count('status'), 1, 'no status while the join POST is pending');
  accept(reply({ status: 'started' }));
  await join;
  await advance(2000);
  oldStatus(reply({ trial: 'idle' })); // Simulate a transport that ignores cancellation.
  await advance(2000);
  assert.equal(elements['wifi-join-btn'].disabled, true);
  assert.match(elements['wifi-progress'].textContent, /Authenticating/);
  hide(true);
  await advance(60000);
  assert.equal(count('status'), 4);
  hide(false);
  await advance(60000);
  assert.equal(elements['wifi-progress'].className, 'wifi-progress success');
  assert.equal(elements['wifi-join-btn'].disabled, false);
  assert.equal(count('status'), 5);
  assert.equal(count('scan'), 1);
});

test('a lost join POST and failed status fetch still reach the trial result off-tab', async () => {
  let attempt = 0;
  const { context, elements, count, advance } = boot({
    connect: stalled,
    status: () => ++attempt === 2 ? dropped() : reply({ trial: attempt === 1 ? 'idle' : 'failed_auth' }),
  });
  await advance(0);
  context.joinNetwork();
  context.switchTab('glucose');
  await advance(60000);
  assert.equal(count('connect'), 1);
  assert.equal(count('status'), 3);
  assert.equal(elements['wifi-progress'].className, 'wifi-progress error');
  assert.equal(elements['wifi-join-btn'].disabled, false);
  context.switchTab('connection');
  await advance(0);
  assert.equal(count('status'), 4, 're-entering after the last trial poll restarts status');
});

test('queued joins survive repeated previous results off-tab and across visibility changes', async () => {
  let queued = false;
  const { context, elements, count, advance, hide } = boot({
    connect: () => { queued = true; return reply({ status: 'started' }); },
    status: () => reply(queued
      ? { trial_queued: true, trial: 'failed_auth', detail: 'Old failure' }
      : { trial_queued: false, trial: 'connected', detail: 'Joined' }),
  });
  await advance(0);
  await context.joinNetwork();
  context.switchTab('glucose');
  await advance(6000);
  assert.equal(elements['wifi-join-btn'].disabled, true);
  assert.equal(elements['wifi-progress'].className, 'wifi-progress active');
  hide(true);
  await advance(10000);
  hide(false);
  await advance(0);
  assert.equal(elements['wifi-join-btn'].disabled, true);
  queued = false; // A fast join can complete entirely between two polls.
  await advance(2000);
  assert.equal(elements['wifi-progress'].textContent, 'Joined');
  assert.equal(elements['wifi-join-btn'].disabled, false);
  const finished = count('status');
  await advance(6000);
  assert.equal(count('status'), finished);
  assert.equal(count('connect'), 1);
});
