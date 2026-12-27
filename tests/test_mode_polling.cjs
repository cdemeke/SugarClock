const assert = require('node:assert/strict');
const fs = require('node:fs');
const { test } = require('node:test');
const vm = require('node:vm');

const page = fs.readFileSync(__dirname + '/../data/www/index.html', 'utf8');
const controls = page.slice(page.indexOf('// Display prev/next controls'), page.indexOf('// Mock weather animation trigger'));
const reply = (data, ok = true) => ({ ok, json: async () => data });
const flush = () => new Promise(setImmediate);
const stall = signal => new Promise((_, reject) => {
  signal.addEventListener('abort', () => reject(signal.reason));
});

function boot(status, { tab = 'display', hidden = false, legacy = false } = {}) {
  const calls = [], nodes = {}, weather = [], timers = new Map();
  let now = 0, tick, interval, visibilityChanged;
  const ctx = vm.createContext({
    Date: { now: () => now },
    activeTab: tab, weatherHasData: true, AbortController: legacy ? undefined : AbortController,
    document: {
      hidden, getElementById: id => nodes[id] ??= { addEventListener() {} },
      addEventListener(event, fn) {
        assert.equal(event, 'visibilitychange');
        visibilityChanged = fn;
      },
    },
    I18n: { text: (node, text) => { node.textContent = text; } },
    showToast: msg => { ctx.toast = msg; },
    updateWeatherKeyState: () => weather.push(ctx.weatherHasData),
    setInterval(fn, ms) { assert.equal(tick, undefined); tick = fn; interval = ms; },
    setTimeout(fn, ms) { timers.set(fn, now + ms); return fn; },
    clearTimeout(fn) { timers.delete(fn); },
    fetch(url, options = {}) {
      calls.push({ url, ...options });
      return url === '/api/status' ? status(options.signal) : ctx.navigation;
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
  function hide(value) {
    ctx.document.hidden = value;
    visibilityChanged();
  }
  return { ctx, calls, nodes, weather, timers, advance, hide };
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

test('a slow initial read covers tab entry and the first tick without queuing another read', async () => {
  let finish;
  const { ctx, calls, advance, nodes, timers } = boot(() => new Promise(resolve => { finish = resolve; }));
  ctx.updateCurrentMode();
  await advance(4000);
  assert.equal(calls.length, 1);
  finish(reply({ state: 'TIME' }));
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
    reply({ state: 'GLUCOSE', glucose_display_locked: true }),
    () => Promise.reject(Error('dropped')),
    reply({ state: 'TIME' }, false),
    { ok: true, json: async () => { throw SyntaxError(); } },
    reply({}),
    reply({ state: 'TIME', glucose_display_locked: false, weather_temp: 1 }),
  ];
  const { nodes, weather, advance, timers } = boot(() => {
    const next = responses.shift();
    return typeof next === 'function' ? next() : next;
  });
  await advance(12000);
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
      assert.equal(calls.filter(c => c.url === '/api/status').length, weather.length + 1);
      const locked = direction === 'prev';
      ctx.navigation = reply({ mode: 'TIME', locked, error: 'Locked' }, !locked);
      await ctx.displayControl(direction);
      assert.equal(calls.at(-1).url, '/api/display/' + direction);
      assert.equal(calls.at(-1).method, 'POST');
      finish(reply({ state: 'STALE', glucose_display_locked: !locked }));
      await flush();
      assert.equal(nodes['current-mode'].textContent, locked ? 'Blood sugar (locked)' : 'TIME');
      assert.equal(nodes['display-next-btn'].disabled, locked);
      if (locked) assert.equal(ctx.toast, 'Locked');
      if (!locked) await advance(3000);
    }
    assert.deepEqual(weather, [false, false]);
  }
});

const lockedStatus = { state: 'GLUCOSE', glucose_display_locked: true, weather_temp: 0 };

test('only visible Display and Weather resume immediately, including the lock and weather warning', async () => {
  for (const tab of ['display', 'weather', 'glucose', 'time', 'connection', 'ambient', 'integrations', 'danger']) {
    let state = { state: 'TIME' };
    const { calls, nodes, weather, advance, hide } = boot(() => reply(state), { tab });
    await advance(100);
    hide(true);
    state = lockedStatus;
    await advance(60000);
    assert.equal(calls.length, 1);
    hide(false);
    await flush();
    const applies = tab === 'display' || tab === 'weather';
    assert.equal(calls.length, applies ? 2 : 1, tab);
    assert.equal(nodes['current-mode'].textContent, applies ? 'Blood sugar (locked)' : 'TIME');
    for (const direction of ['prev', 'next']) assert.equal(nodes['display-' + direction + '-btn'].disabled, applies);
    assert.deepEqual(weather, applies ? [false, true] : [false]);
  }
});

test('a dropped resume read still retries on the original three-second tick', async () => {
  let reads = 0;
  const { hide, advance, nodes, calls } = boot(() => {
    if (++reads === 2) return Promise.reject(Error('drop'));
    return reply(reads === 1 ? { state: 'TIME' } : lockedStatus);
  });
  await advance(100);
  hide(true);
  await advance(11800);
  hide(false);
  await advance(99);
  assert.equal(calls.length, 2);
  assert.equal(nodes['current-mode'].textContent, 'TIME');
  await advance(1);
  assert.equal(calls.length, 3);
  assert.equal(nodes['display-next-btn'].disabled, true);
});

test('pre-hide headers or body cannot publish stale data or release a slow replacement', async () => {
  for (const legacy of [false, true]) {
    for (const body of [false, true]) {
      let completeOld, completeNew;
      const old = new Promise(resolve => { completeOld = resolve; });
      const fresh = new Promise(resolve => { completeNew = resolve; });
      let first = true;
      const { hide, advance, calls, nodes, weather, ctx } = boot(() => {
        if (!first) return fresh;
        first = false;
        return body ? { ok: true, json: () => old } : old;
      }, { legacy });
      await advance(100);
      hide(true);
      if (!legacy) assert(calls[0].signal.aborted);
      hide(false);
      assert.equal(calls.length, 2);
      const stale = { state: 'WEATHER' };
      completeOld(body ? stale : reply(stale));
      await advance(3000);
      ctx.updateCurrentMode();
      assert.equal(calls.length, 2);
      assert.deepEqual(weather, []);
      completeNew(reply(lockedStatus));
      await flush();
      assert.equal(nodes['display-prev-btn'].disabled, true);
      assert.deepEqual(weather, [true]);
    }
  }
});

test('a hidden startup read cannot overwrite a fresh lock even when abort is ignored', async () => {
  let finish;
  const { hide, advance, nodes, weather } = boot(() => finish ? reply(lockedStatus)
    : new Promise(resolve => { finish = resolve; }), { hidden: true });
  await advance(50);
  hide(false);
  await flush();
  assert.equal(nodes['display-next-btn'].disabled, true);
  finish(reply({ state: 'TIME' }));
  await flush();
  assert.equal(nodes['current-mode'].textContent, 'Blood sugar (locked)');
  assert.deepEqual(weather, [true]);
});

test('rapid returns coalesce, and hiding or leaving the tab cancels delayed work', async () => {
  for (const end of ['visible', 'hidden', 'other', 'tab entry']) {
    const { hide, advance, calls, ctx } = boot(() => reply({ state: 'TIME' }));
    await advance(100);
    for (let i = 0; i < 100; i++) {
      hide(true);
      hide(false);
      await advance(5);
    }
    assert.equal(calls.length, 2);
    if (end === 'hidden') hide(true);
    if (end === 'other') ctx.activeTab = 'glucose';
    if (end === 'tab entry') await ctx.updateCurrentMode();
    await advance(500);
    assert.equal(calls.length, end === 'visible' || end === 'tab entry' ? 3 : 2);
  }
});

test('repeated resumes with abort-resistant stalls cannot accumulate unlimited reads', async () => {
  const { hide, advance, calls, timers } = boot(() => new Promise(() => {}));
  for (let i = 0; i < 60; i++) {
    hide(true);
    hide(false);
    await advance(1000);
  }
  assert.equal(calls.length, 2);
  assert(calls.every(call => call.signal.aborted));
  assert.equal(timers.size, 0);
});

test('navigation wins over resumed status and an older, aborted body', async () => {
  for (const locked of [false, true]) {
    const bodies = [];
    const { ctx, nodes, weather, hide, advance } = boot(() => ({
      ok: true, json: () => new Promise(resolve => bodies.push(resolve)),
    }));
    await advance(100);
    hide(true);
    hide(false);
    await flush();
    ctx.navigation = reply({ mode: 'TIME', locked, error: 'Locked' }, !locked);
    await ctx.displayControl(locked ? 'prev' : 'next');
    bodies[1]({ state: 'WEATHER', glucose_display_locked: !locked, weather_temp: 0 });
    await flush();
    bodies[0]({ state: 'STALE', glucose_display_locked: !locked });
    await flush();
    assert.equal(nodes['current-mode'].textContent, locked ? 'Blood sugar (locked)' : 'TIME');
    assert.equal(nodes['display-next-btn'].disabled, locked);
    assert.deepEqual(weather, [true]);
  }
});

test('30 resume phases show the new lock in one round trip and retain the polling cadence', async () => {
  for (const [lag, expectedReads] of [[30, 61], [100, 60], [150, 59]]) {
    let current;
    const { hide, advance, calls, nodes, ctx } = boot(() => {
      if (!current) return reply({ state: 'TIME' });
      const snapshot = current;
      return new Promise(resolve => ctx.setTimeout(() => resolve(reply(snapshot)), lag));
    });
    let now = 0;
    async function until(time) {
      await advance(time - now);
      now = time;
    }
    await until(200);
    for (let i = 0; i < 30; i++) {
      hide(true);
      const locked = i % 2 === 0;
      current = locked ? lockedStatus : { state: 'TIME' };
      const cycle = (i + 1) * 9000;
      const resume = cycle + 50 + i * 100;
      await until(resume);
      hide(false);
      await until(resume + lag - 1);
      assert.equal(nodes['display-next-btn'].disabled, !locked);
      await until(resume + lag);
      assert.equal(nodes['current-mode'].textContent, locked ? 'Blood sugar (locked)' : 'TIME');
      assert.equal(nodes['display-next-btn'].disabled, locked);
      assert.equal(nodes['display-prev-btn'].disabled, locked);
      await until(cycle + 3150);
    }
    assert.equal(calls.length, expectedReads);
  }
});

const drop = () => Promise.reject(new TypeError('network'));

test('one early fetch or body loss shows the lock in two round trips, healthy in one', async () => {
  for (const loss of ['fetch', 'body', 'none']) {
    for (const latency of [30, 50, 300]) {
      let reads = 0;
      // The forced startup read starts before switchTab processes #display.
      const { ctx, calls, nodes, advance, weather } = boot(async () => {
        await Promise.resolve();
        await new Promise(resolve => ctx.setTimeout(resolve, latency));
        if (++reads === 1 && loss === 'fetch') return drop();
        if (reads === 1 && loss === 'body') return { ok: true, json: drop };
        return reply(lockedStatus);
      }, { tab: 'glucose' });
      ctx.activeTab = 'display';
      ctx.updateCurrentMode();
      const expected = loss === 'none' ? 1 : 2;
      await advance(expected * latency - 1);
      assert.equal(nodes['current-mode']?.textContent, undefined);
      await advance(1);
      assert.equal(nodes['current-mode'].textContent, 'Blood sugar (locked)');
      assert.equal(nodes['display-next-btn'].disabled, true);
      assert.equal(nodes['display-prev-btn'].disabled, true);
      assert.deepEqual(weather, [true]);
      assert.equal(calls.length, expected);
      await advance(3000 - expected * latency);
      assert.equal(calls.length, expected + 1);
    }
  }
});

test('persistent loss adds just one GET until a valid status restores recovery', async () => {
  let online = false;
  const { calls, advance, timers, weather } = boot(() => online ? reply(lockedStatus) : drop(), { tab: 'weather' });
  await advance(59999);
  assert.equal(calls.length, 21); // startup, one retry and 19 regular polls
  assert.equal(timers.size, 0);
  online = true;
  await advance(1);
  assert.deepEqual(weather, [true]);
  online = false;
  await advance(3000);
  assert.equal(calls.length, 24);
});

test('late losses, hidden starts, other tabs and navigation responses suppress recovery', async () => {
  for (const reason of ['late', 'hidden', 'tab', 'prev', 'next']) {
    let reject;
    const { ctx, calls, advance } = boot(() => new Promise((_, fail) => { reject = fail; }),
      { hidden: reason === 'hidden' });
    await advance(reason === 'late' ? 501 : 30);
    if (reason === 'tab') ctx.activeTab = 'glucose';
    if (reason === 'prev' || reason === 'next') {
      ctx.navigation = reply({ mode: 'TIME' });
      await ctx.displayControl(reason);
    }
    reject(new TypeError('network'));
    await advance(1000);
    assert.equal(calls.filter(c => !c.method).length, 1, reason);
  }
});

test('a retry shares the original deadline and cannot overlap a poll or tab entry', async () => {
  let first = true;
  const { ctx, calls, advance } = boot(signal => {
    if (!first) return stall(signal);
    first = false;
    return Promise.resolve().then(() => new Promise((_, reject) =>
      ctx.setTimeout(() => reject(new TypeError('network')), 300)));
  });
  await advance(4999);
  ctx.updateCurrentMode();
  assert.equal(calls.length, 2);
  assert.equal(calls[1].signal.aborted, false);
  await advance(1);
  assert.equal(calls[1].signal.aborted, true);
  await advance(1000);
  assert.equal(calls.length, 3);
});

test('rapid navigation and hide/resume supersede an old retry body even without abort', async () => {
  for (const end of ['prev', 'next', 'resume']) {
    let finish, reads = 0;
    const { ctx, calls, hide, nodes, advance } = boot(() => {
      if (++reads === 1) return drop();
      if (reads === 2) return { ok: true, json: () => new Promise(resolve => { finish = resolve; }) };
      return reply(lockedStatus);
    }, { legacy: true });
    await advance(100);
    assert.equal(calls.length, 2);
    const locked = end !== 'next';
    if (end === 'resume') {
      hide(true);
      hide(false);
      await flush();
    } else {
      ctx.navigation = reply({ mode: 'WEATHER' });
      await ctx.displayControl(end === 'prev' ? 'next' : 'prev');
      ctx.navigation = reply({ mode: 'TIME', locked, error: 'Locked' }, !locked);
      await ctx.displayControl(end);
    }
    finish({ state: 'STALE', glucose_display_locked: !locked });
    await flush();
    assert.equal(nodes['current-mode'].textContent, locked ? 'Blood sugar (locked)' : 'TIME');
    assert.equal(nodes['display-next-btn'].disabled, locked);
    assert.equal(nodes['display-prev-btn'].disabled, locked);
  }
});

test('HTTP errors, invalid JSON, missing state and rendering errors never trigger a second GET', async () => {
  for (const response of [
    { ok: false, json: drop },
    { ok: true, json: async () => { throw new SyntaxError('bad JSON'); } },
    reply(null),
    reply({}),
    reply(lockedStatus),
  ]) {
    const { ctx, calls, advance } = boot(() => response);
    ctx.I18n.text = () => { throw new TypeError('rendering'); };
    await advance(2999);
    assert.equal(calls.length, 1);
  }
});
