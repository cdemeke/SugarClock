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
    querySelectorAll: () => [], options: [],
    replaceChildren() { this.options = []; this.selectedIndex = 0; },
    appendChild(option) { this.options.push(option); },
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
      if (handlers[endpoint]) return handlers[endpoint](options);
      return reply(endpoint === 'scan' ? { scanning: false, networks: [] } : {});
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
  handlers.scan = () => reply({ scanning: false, networks: [] });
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
  handlers.scan = () => reply({ scanning: false, networks: [] });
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
    scan: () => ++scans === 1 ? new Promise(resolve => { finish = resolve; }) : reply({ scanning: scans === 2, networks: [] }),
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

const scanHeader = 'X-SugarClock-Scan';
const scanReply = (data, revision) => ({
  ...reply(data), headers: { get: name => name === scanHeader ? revision : null },
});
const revisions = calls => calls.filter(c => c.endpoint === 'scan').map(c => c.headers?.[scanHeader]);

test('three unchanged polls leave 24 networks and the selected enterprise option intact', async () => {
  const networks = Array.from({ length: 24 }, (_, i) => ({ ssid: 'AP' + i, rssi: -50, enterprise: i === 6 }));
  const responses = [
    scanReply({ scanning: false, networks }, 'first'),
    ...Array(3).fill(reply({ scanning: true })),
    scanReply({ scanning: false, networks: [...networks].reverse() }, 'second'),
  ];
  const { context, elements, calls, count, advance } = boot({ scan: () => responses.shift() });
  await advance(0);
  const picker = elements.wifi_network_picker;
  const options = picker.options;
  assert.equal(options.length, 25);
  picker.selectedIndex = 7;
  context.selectDiscoveredNetwork();
  await context.refreshScan();
  await advance(3000);
  assert.equal(picker.options, options);
  assert.equal(picker.selectedIndex, 7);
  assert.equal(elements['wifi-refresh-btn'].disabled, true);
  await advance(6000);
  assert.equal(picker.options[1].value, 'AP23');
  assert.equal(elements.wifi_ssid.value, 'AP6');
  assert.equal(elements.wifi_security.value, '1');
  assert.equal(elements['wifi-refresh-btn'].disabled, false);
  assert.deepEqual(revisions(calls), [undefined, 'first', 'first', 'first', 'first']);
  assert.equal(count('scan/refresh'), 1);
});

test('return and reconnect accept a different client’s new list during another scan', async () => {
  let finish;
  const handlers = { scan: () => scanReply({ scanning: true, networks: [{ ssid: 'old' }] }, 'a') };
  const { hide, elements, calls, advance } = boot(handlers);
  await advance(0);
  handlers.scan = () => new Promise(resolve => { finish = resolve; });
  await advance(1000);
  hide(true);
  await advance(5000);
  handlers.scan = dropped;
  hide(false);
  await advance(0);
  handlers.scan = () => scanReply({ scanning: true, networks: [{ ssid: 'new' }] }, 'b');
  await advance(1500);
  finish(scanReply({ scanning: false, networks: [] }, 'stale'));
  handlers.scan = () => reply({ scanning: true });
  await advance(1000);
  assert.equal(elements.wifi_network_picker.options[1].value, 'new');
  handlers.scan = () => scanReply({ scanning: false, networks: [], error: 'failed' }, 'b');
  await advance(5000);
  assert.equal(elements.wifi_network_picker.disabled, true);
  assert.equal(elements['wifi-refresh-btn'].disabled, false);
  assert.deepEqual(revisions(calls), [undefined, 'a', 'a', 'a', 'b', 'b']);
});

test('legacy lists work and missing initial or final results retry without a revision', async () => {
  const responses = [
    reply({ scanning: true }),
    reply({ scanning: true, networks: [{ ssid: 'legacy' }] }),
    scanReply({ scanning: true, networks: [] }, 'empty'),
    reply({ scanning: false }),
    scanReply({ scanning: false, networks: [{ ssid: 'recovered' }] }, 'next'),
  ];
  const { elements, calls, advance } = boot({ scan: () => responses.shift() });
  await advance(1500);
  assert.equal(elements.wifi_network_picker.options[1].value, 'legacy');
  await advance(2000);
  assert.equal(elements.wifi_network_picker.disabled, true);
  await advance(5000);
  assert.equal(elements.wifi_network_picker.options[1].value, 'recovered');
  assert.deepEqual(revisions(calls), [undefined, undefined, undefined, 'empty', undefined]);
});
