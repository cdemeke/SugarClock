const assert = require('node:assert/strict');
const fs = require('node:fs');
const { test } = require('node:test');
const vm = require('node:vm');

const page = fs.readFileSync(__dirname + '/../data/www/index.html', 'utf8');
const statusUrl = '/api/status?view=settings';
const controls = page.slice(page.indexOf('// Display prev/next controls'), page.indexOf('// Mock weather animation trigger'));
const reply = (data, ok = true) => ({ ok, json: async () => data });
const flush = () => new Promise(setImmediate);
const stall = signal => new Promise((_, reject) => {
  signal.addEventListener('abort', () => reject(signal.reason));
});

function boot(status, { tab = 'display', hidden = false, legacy = false } = {}) {
  const calls = [], nodes = {}, weather = [], timers = new Map();
  let now = 0, tick, interval;
  const ctx = vm.createContext({
    activeTab: tab, weatherHasData: true, AbortController: legacy ? undefined : AbortController,
    document: { hidden, getElementById: id => nodes[id] ??= { addEventListener() {} } },
    I18n: { text: (node, text) => { node.textContent = text; } },
    showToast: msg => { ctx.toast = msg; },
    updateWeatherKeyState: () => weather.push(ctx.weatherHasData),
    setInterval(fn, ms) { tick = fn; interval = ms; },
    setTimeout(fn, ms) { timers.set(fn, now + ms); return fn; },
    clearTimeout(fn) { timers.delete(fn); },
    fetch(url, options = {}) {
      calls.push({ url, ...options });
      return url === statusUrl ? status(options.signal) : ctx.navigation;
    },
  });
  vm.runInContext(controls, ctx);
  assert.equal(interval, 3000);
  async function advance(ms) {
    await flush();
    const end = now + ms;
    while (now < end) {
      now = Math.min(end, now + interval - now % interval, ...timers.values());
      for (const [fn, at] of timers) {
        if (at === now) { timers.delete(fn); fn(); }
      }
      if (now % interval === 0) tick();
      await flush();
    }
  }
  return { ctx, calls, nodes, weather, timers, advance };
}

test('initial read is forced, then only visible Display and Weather poll', async () => {
  const { ctx, calls, weather, advance, timers } = boot(() => reply({ state: 'TIME', weather_temp: 0 }),
    { tab: 'glucose', hidden: true });
  await advance(60000);
  assert.equal(calls.length, 1);
  assert.deepEqual(weather, [true]);
  ctx.document.hidden = false;
  await advance(3000);
  assert.equal(calls.length, 1);
  for (const tab of ['display', 'weather']) {
    ctx.activeTab = tab;
    const before = calls.length;
    await advance(60000);
    assert.equal(weather.length, before + 20);
    ctx.document.hidden = true;
    await advance(60000);
    assert.equal(calls.length, before + 20);
    ctx.document.hidden = false;
  }
  assert.equal(timers.size, 0);
});

test('switching tabs accepts compact and older full status in one read each', async () => {
  const responses = [
    { state: 'GLUCOSE', locked: true, weather: false },
    { state: 'AMBIENT_CREATURE', locked: false, weather: true },
    { state: 'GLUCOSE', glucose_display_locked: true, weather_temp: 0 },
    { state: 'TIME', glucose_display_locked: false },
  ];
  const { ctx, calls, nodes, weather, advance } = boot(() => reply(responses.shift()));
  for (const [i, mode] of ['Blood sugar (locked)', 'Pixel Companion', 'Blood sugar (locked)', 'TIME'].entries()) {
    if (i) {
      ctx.activeTab = i % 2 ? 'weather' : 'display';
      await ctx.updateCurrentMode();
    }
    await advance(100);
    assert.equal(calls.length, i + 1);
    assert.equal(calls[i].url, statusUrl);
    assert.equal(nodes['current-mode'].textContent, mode);
    for (const button of ['prev', 'next']) assert.equal(nodes['display-' + button + '-btn'].disabled, i % 2 === 0);
  }
  assert.deepEqual(weather, [false, true, true, false]);
});

test('a slow initial read covers tab entry and the first tick without queuing another read', async () => {
  let finish;
  const { ctx, calls, advance, nodes, timers } = boot(() => new Promise(resolve => { finish = resolve; }));
  ctx.updateCurrentMode();
  await advance(4000);
  assert.equal(calls.length, 1);
  finish(reply({ state: 'TIME', locked: false, weather: true }));
  await advance(1999);
  assert.equal(nodes['current-mode'].textContent, 'TIME');
  assert.equal(timers.size, 0);
  assert.equal(calls.length, 1);
  await advance(1);
  assert.equal(calls.length, 2);
});

for (const body of [false, true]) {
  test('stalled ' + (body ? 'body' : 'fetch') + ' aborts before retry and recovers', async () => {
    let online = false;
    const { ctx, calls, advance, weather } = boot(signal => {
      if (online) return reply({ state: 'TIME' });
      return body ? { ok: true, json: () => stall(signal) } : stall(signal);
    });
    await advance(4999);
    ctx.updateCurrentMode(true);
    assert.equal(calls.length, 1);
    assert.equal(calls[0].signal.aborted, false);
    await advance(1);
    assert.equal(calls[0].signal.aborted, true);
    await advance(54999);
    assert.equal(calls.length, 10);
    assert(calls.every(c => c.signal.aborted));
    assert.deepEqual(weather, []);
    online = true;
    await advance(1);
    assert.deepEqual(weather, [false]);
  });
}

test('failed reads keep the lock and weather until a valid response', async () => {
  const responses = [
    reply({ state: 'GLUCOSE', locked: true, weather: false }),
    () => Promise.reject(Error('dropped')),
    reply({ state: 'TIME' }, false),
    { ok: true, json: async () => { throw SyntaxError(); } },
    reply({}),
    reply({ state: 'TIME', locked: false }),
    reply({ state: 'TIME', locked: 'false', weather: true }),
    reply({ state: 'TIME', weather: true }),
    reply({ state: 'TIME', glucose_display_locked: false, weather_temp: 1 }),
  ];
  const { nodes, weather, advance, timers } = boot(() => {
    const next = responses.shift();
    return typeof next === 'function' ? next() : next;
  });
  await advance(21000);
  assert.equal(nodes['display-prev-btn'].disabled, true);
  assert.deepEqual(weather, [false]);
  await advance(3000);
  assert.equal(nodes['display-prev-btn'].disabled, false);
  assert.deepEqual(weather, [false, true]);
  assert.equal(timers.size, 0);
});

test('slow status cannot undo navigation or a lock response, even without abort support', async () => {
  for (const legacy of [false, true]) {
    let finish;
    const { ctx, nodes, calls, weather, advance } = boot(() => new Promise(resolve => { finish = resolve; }), { legacy });
    for (const direction of ['next', 'prev']) {
      await advance(legacy ? 60000 : 3000);
      assert.equal(calls.filter(c => c.url === statusUrl).length, weather.length + 1);
      const locked = direction === 'prev';
      ctx.navigation = reply({ mode: 'TIME', locked, error: 'Locked' }, !locked);
      await ctx.displayControl(direction);
      assert.equal(calls.at(-1).url, '/api/display/' + direction);
      assert.equal(calls.at(-1).method, 'POST');
      finish(reply({ state: 'STALE', locked: !locked, weather: false }));
      await flush();
      assert.equal(nodes['current-mode'].textContent, locked ? 'Blood sugar (locked)' : 'TIME');
      assert.equal(nodes['display-next-btn'].disabled, locked);
      if (locked) assert.equal(ctx.toast, 'Locked');
      if (!locked) await advance(3000);
    }
    assert.deepEqual(weather, [false, false]);
  }
});
