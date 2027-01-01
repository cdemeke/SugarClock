const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('docs/js/analytics.js', 'utf8');
function boot({ token = 'phc_test', hostname = 'sugarclock.com', pathname = '/', enabledHosts = ['sugarclock.com'], readyState = 'loading', querySelectorAll = () => [] } = {}) {
  const events = [], listeners = {}, scripts = [], observed = [];
  let options, observerCallback;
  const document = {
    readyState, head: { appendChild: s => scripts.push(s) },
    createElement: () => ({}), addEventListener: (e, cb) => listeners[e] = cb,
    querySelectorAll,
  };
  const window = {
    SUGARCLOCK_ANALYTICS: { token, enabledHosts, assetHost: 'https://us-assets.i.posthog.com', apiHost: 'https://us.i.posthog.com' },
    location: { hostname, pathname }, isSecureContext: true,
    posthog: { init: (token, opts) => { options = opts; opts.loaded({ capture: (e,p) => events.push([e,p]) }); } },
    IntersectionObserver: true,
  };
  vm.runInNewContext(source, { window, document, location: window.location, navigator: { serial: {} }, URL,
    IntersectionObserver: function(cb) { observerCallback = cb; this.observe = e => observed.push(e); this.unobserve = () => {}; },
  });
  return { events, listeners, scripts, document, observed, intersect: entries => observerCallback(entries), load: () => scripts[0].onload(), options: () => options };
}
test('disabled without token or on preview hosts', () => {
  assert.equal(boot({token: ''}).scripts.length, 0);
  assert.equal(boot({hostname: 'localhost'}).scripts.length, 0);
});
test('separates guide pageviews from home and uses a bounded label for unknown paths', () => {
  for (const [pathname, expected] of [
    ['/', 'home'], ['/index.html', 'home'],
    ['/de/', 'home_de'], ['/de/index.html', 'home_de'],
    ['/es/', 'home_es'], ['/fr/', 'home_fr'], ['/ar/', 'home_ar'],
    ['/pt/', 'home_pt'], ['/ru/', 'home_ru'], ['/zh/', 'home_zh'],
    ['/faq.html', 'faq'], ['/app.html', 'app'], ['/ios-beta.html', 'ios_beta'],
    ['/demo/', 'other'], ['/demo/index.html', 'other'],
    ['/guides.html', 'guides'], ['/sugarpixel-alternative.html', 'compare'],
    ['/dexcom-blood-sugar-clock.html', 'guide_dexcom'],
    ['/freestyle-libre-display.html', 'guide_libre'], ['/nightscout-clock.html', 'guide_nightscout'],
    ['/private-sentinel', 'other'],
  ]) {
    const b = boot({pathname}); b.load();
    assert.equal(b.events.length, 1);
    assert.equal(b.events[0][0], '$pageview');
    assert.equal(b.events[0][1].page, expected, pathname);
    assert.ok(!JSON.stringify(b.events).includes('private-sentinel'));
  }
});
test('queues early clicks and emits one native pageview with explicit capture configuration', () => {
  const b = boot();
  b.listeners.click({target: {closest: () => ({getAttribute: k => ({'data-track-event': 'install_cta_clicked','data-track-location': 'hero'})[k]})}});
  assert.equal(b.events.length, 0);
  b.load();
  assert.deepEqual(b.events.map(e => e[0]), ['$pageview', 'install_cta_clicked']);
  assert.equal(b.events[1][1].location, 'hero');
  assert.equal(b.options().autocapture, false);
  assert.equal(b.options().disable_session_recording, true);
  assert.equal(b.options().person_profiles, 'never');
  assert.equal(b.options().save_campaign_params, false);
});
test('strips query strings and fragments from SDK URL properties', () => {
  const b = boot(); b.load();
  const event = b.options().before_send({ properties: {$current_url: 'https://sugarclock.com/?secret=value#private', $referrer: 'invalid'} });
  assert.equal(event.properties.$current_url, 'https://sugarclock.com/');
  assert.equal(event.properties.$referrer, undefined);
});
test('blocked SDK does not break clicks or page setup', () => {
  const b = boot(); b.scripts[0].onerror();
  assert.doesNotThrow(() => b.listeners.click({target: {}}));
  assert.doesNotThrow(() => b.listeners.DOMContentLoaded());
  assert.equal(b.events.length, 0);
});
test('FAQ opening is captured but closing is not', () => {
  const b = boot(); let click, active = false;
  b.document.querySelectorAll = selector => selector === '.faq-question' ? [{
    addEventListener: (e, cb) => click = cb,
    closest: () => ({classList: {contains: () => active}}),
    getAttribute: () => 'hardware',
  }] : [];
  b.listeners.DOMContentLoaded(); b.load(); click(); active = true; click();
  assert.equal(b.events.filter(e => e[0] === 'faq_answer_opened').length, 1);
});
test('all FAQ questions have unique nonempty static IDs and all marketing pages load config first', () => {
  const faq = fs.readFileSync('docs/faq.html', 'utf8');
  const ids = [...faq.matchAll(/data-question-id="([^"]*)"/g)].map(m => m[1]);
  const buttons = [...faq.matchAll(/<button\b[^>]*class="[^"]*\bfaq-question\b[^"]*"[^>]*>/g)];
  assert.ok(buttons.length > 0);
  assert.equal(ids.length, buttons.length);
  buttons.forEach(([button]) => assert.match(button, /data-question-id="[^"]+"/));
  assert.ok(ids.every(Boolean));
  assert.equal(new Set(ids).size, ids.length);
  for (const page of ['index', 'faq', 'app', 'ios-beta', 'guides', 'sugarpixel-alternative', 'dexcom-blood-sugar-clock', 'freestyle-libre-display', 'nightscout-clock']) {
    const html = fs.readFileSync(`docs/${page}.html`, 'utf8');
    assert.ok(html.indexOf('js/analytics-config.js') < html.indexOf('js/analytics.js'));
    assert.match(html, /<script defer src="js\/analytics-config.js"/);
    assert.match(html, /<script defer src="js\/analytics.js"/);
    assert.doesNotMatch(html, /href="(?:\.\.\/|\.\/)?index\.html(?:#|")/);
  }
  for (const locale of ['de', 'es', 'fr', 'ar', 'pt', 'ru', 'zh']) {
    const html = fs.readFileSync(`docs/${locale}/index.html`, 'utf8');
    assert.ok(html.indexOf('../js/analytics-config.js') < html.indexOf('../js/analytics.js'));
    assert.match(html, /<script defer src="\.\.\/js\/analytics-config.js"/);
    assert.match(html, /<script defer src="\.\.\/js\/analytics.js"/);
    assert.doesNotMatch(html, /href="(?:\.\.\/|\.\/)?index\.html(?:#|")/);
  }
});
test('public pages omit the retired install notice and use the local Amazon PNG', () => {
  const png = fs.readFileSync('docs/images/amazon.png');
  assert.equal(png.subarray(0, 8).toString('hex'), '89504e470d0a1a0a');
  for (const file of fs.readdirSync('docs', {recursive: true}).filter(path => path.endsWith('.html'))) {
    const html = fs.readFileSync('docs/' + file, 'utf8');
    assert.doesNotMatch(html, /installation[- ]reporting|reporting-card|always-on reporting|reporting (?:and|&amp;) automatic update/i, file);
    if (!/^(?:[a-z]{2}\/)?index\.html$/.test(file)) continue;
    const amazon = html.match(/<a\b[^>]*data-track-vendor="amazon"[^>]*>([\s\S]*?)<\/a>/)?.[1];
    assert.ok(amazon, file);
    const src = amazon.match(/<img\b[^>]*src="([^"]+)"/)?.[1];
    assert.equal(src, (file === 'index.html' ? '' : '../') + 'images/amazon.png', file);
    assert.match(amazon, /alt=""/, file);
    assert.match(amazon, /data-i18n="Amazon\.com"/, file);
    assert.match(html, /data-track-vendor="ulanzi"/, file);
  }
});
test('the clock simulator stays local and the public video remains available', () => {
  assert.equal(fs.existsSync('docs/demo'), false);
  const studio = fs.readFileSync('tools/clock-simulator/index.html', 'utf8');
  assert.doesNotMatch(studio, /analytics(?:-config)?\.js/);
  assert.doesNotMatch(fs.readFileSync('docs/sitemap.xml', 'utf8'), /sugarclock\.com\/demo\//);
  for (const file of fs.readdirSync('docs', {recursive: true}).filter(path => path.endsWith('.html'))) {
    const html = fs.readFileSync('docs/' + file, 'utf8');
    assert.doesNotMatch(html, /(?:href|src)="(?:[^"]*\/)?demo(?:[/"?#])|demo_link_clicked|clock-simulator/, file);
    if (file === 'index.html' || /^[a-z]{2}\/index\.html$/.test(file)) {
      assert.match(html, /id="video"/, file);
      assert.match(html, /data-video-id="[^"]+"/, file);
      assert.match(html, /data-track-event="demo_video_requested"/, file);
    }
  }
});
test('missing enabledHosts disables analytics without throwing', () => {
  assert.equal(boot({enabledHosts: null}).scripts.length, 0);
});
test('sanitizes initial and session URLs across SDK property maps', () => {
  const b = boot(); b.load();
  const dirty = 'https://sugarclock.com/faq.html?private=sentinel#secret';
  const maps = Array.from({length: 5}, () => ({
    $session_entry_url: dirty, $initial_current_url: dirty,
    $session_entry_referrer: dirty, $referrer: 'invalid', section: 'install',
  }));
  const event = {properties: maps[0], $set: maps[1], $set_once: maps[2]};
  event.properties.$set = maps[3]; event.properties.$set_once = maps[4];
  b.options().before_send(event);
  maps.forEach(props => {
    assert.equal(props.$session_entry_url, 'https://sugarclock.com/faq.html');
    assert.equal(props.$initial_current_url, 'https://sugarclock.com/faq.html');
    assert.equal(props.$session_entry_referrer, 'https://sugarclock.com/faq.html');
    assert.equal(props.$referrer, undefined);
    assert.equal(props.section, 'install');
  });
  assert.ok(!JSON.stringify(event).includes('sentinel'));
});
test('video event uses the same video ID as playback', () => {
  const b = boot(); b.load();
  b.listeners.click({target: {closest: () => ({getAttribute: k => ({
    'data-track-event': 'demo_video_requested', 'data-video-id': 'single-source',
  })[k]})}});
  assert.equal(b.events[1][1].video_id, 'single-source');
});

test('wires immediately when deferred scripts run after parsing', () => {
  let faqClick;
  const section = {id: 'install'};
  const button = {
    addEventListener: (event, callback) => { faqClick = callback; },
    closest: () => ({classList: {contains: () => false}}),
    getAttribute: () => 'hardware',
  };
  const b = boot({
    readyState: 'interactive',
    querySelectorAll: selector => selector === '.faq-question' ? [button] : [section],
  });
  assert.equal(b.listeners.DOMContentLoaded, undefined);
  assert.equal(typeof faqClick, 'function');
  assert.deepEqual(b.observed, [section]);
  b.load();
  assert.deepEqual(b.events.map(e => e[0]), ['$pageview']);
  faqClick();
  b.intersect([{isIntersecting: true, target: section}]);
  assert.deepEqual(b.events.map(e => e[0]), ['$pageview', 'faq_answer_opened', 'section_viewed']);
  assert.equal(b.events[1][1].question_id, 'hardware');
  assert.equal(b.events[2][1].section, 'install');
});
test('video event omits a missing playback ID', () => {
  const b = boot(); b.load();
  b.listeners.click({target: {closest: selector => selector === '[data-track-event]' ? ({getAttribute: key =>
    key === 'data-track-event' ? 'demo_video_requested' : null
  }) : null}});
  assert.equal(b.events[1][0], 'demo_video_requested');
  assert.equal(Object.hasOwn(b.events[1][1], 'video_id'), false);
});

test('captures bounded install_route on install section view and bounded language_selected clicks', () => {
  const section = {id: 'install', getAttribute: k => k === 'data-install-route' ? 'mobile' : null};
  const invalidSection = {id: 'install', getAttribute: k => k === 'data-install-route' ? 'arbitrary-ua' : null};
  const b = boot({
    readyState: 'interactive',
    querySelectorAll: selector => selector.includes('#install') ? [section] : [],
  });
  b.load();
  b.intersect([{isIntersecting: true, target: section}, {isIntersecting: true, target: invalidSection}]);
  assert.equal(b.events[1][0], 'section_viewed');
  assert.equal(b.events[1][1].install_route, 'mobile');
  assert.equal(Object.hasOwn(b.events[2][1], 'install_route'), false);

  b.listeners.click({target: {closest: selector => selector === '[data-language-option]' ? {getAttribute: () => 'es'} : null}});
  b.listeners.click({target: {closest: selector => selector === '[data-language-option]' ? {getAttribute: () => 'bad-locale'} : null}});
  const langEvents = b.events.filter(e => e[0] === 'language_selected');
  assert.equal(langEvents.length, 1);
  assert.equal(langEvents[0][1].locale, 'es');
});

test('defers SDK script injection until after window load or first interaction without losing pageview', () => {
  const events = [], scripts = [], winListeners = {};
  let idleCb;
  const document = {
    readyState: 'interactive', head: { appendChild: s => scripts.push(s) },
    createElement: () => ({}), addEventListener: () => {}, querySelectorAll: () => [],
  };
  const window = {
    SUGARCLOCK_ANALYTICS: { token: 'phc_test', enabledHosts: ['sugarclock.com'], assetHost: 'https://us-assets.i.posthog.com', apiHost: 'https://us.i.posthog.com' },
    location: { hostname: 'sugarclock.com', pathname: '/' }, isSecureContext: true,
    addEventListener: (ev, cb) => { winListeners[ev] = cb; },
    requestIdleCallback: cb => { idleCb = cb; },
    posthog: { init: (token, opts) => opts.loaded({ capture: (e, p) => events.push([e, p]) }) },
  };
  vm.runInNewContext(source, { window, document, location: window.location, navigator: { serial: {} }, URL });
  assert.equal(scripts.length, 0);
  winListeners.load();
  assert.equal(scripts.length, 0);
  idleCb();
  assert.equal(scripts.length, 1);
  scripts[0].onload();
  assert.equal(events.length, 1);
  assert.equal(events[0][0], '$pageview');
});

test('preserves queued pageview and early click across navigation before SDK loads', () => {
  const store = new Map();
  const sessionStorage = {
    getItem: k => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: k => store.delete(k),
  };
  function mountPage(pathname) {
    const events = [], scripts = [], docListeners = {}, winListeners = {};
    const document = {
      readyState: 'interactive', head: { appendChild: s => scripts.push(s) },
      createElement: () => ({}), addEventListener: (e, cb) => { docListeners[e] = cb; }, querySelectorAll: () => [],
    };
    const window = {
      SUGARCLOCK_ANALYTICS: { token: 'phc_test', enabledHosts: ['sugarclock.com'], assetHost: 'https://us-assets.i.posthog.com', apiHost: 'https://us.i.posthog.com' },
      location: { hostname: 'sugarclock.com', pathname }, isSecureContext: true, sessionStorage,
      addEventListener: (ev, cb) => { winListeners[ev] = cb; },
      posthog: { init: (token, opts) => opts.loaded({ capture: (e, p) => events.push([e, p]) }) },
    };
    vm.runInNewContext(source, { window, document, location: window.location, navigator: { serial: {} }, URL });
    return { events, scripts, docListeners, winListeners };
  }
  const home = mountPage('/');
  home.docListeners.click({
    target: { closest: sel => sel === '[data-track-event]' ? ({ getAttribute: k => ({ 'data-track-event': 'faq_link_clicked', 'data-track-location': 'navigation' })[k] }) : null },
  });
  home.winListeners.pagehide();
  assert.equal(home.events.length, 0);
  assert.ok(store.size > 0);

  const faq = mountPage('/faq.html');
  faq.winListeners.load();
  faq.scripts[0].onload();
  assert.deepEqual(faq.events.map(([name, props]) => [name, props.page]), [
    ['$pageview', 'home'],
    ['faq_link_clicked', 'home'],
    ['$pageview', 'faq'],
  ]);
  assert.equal(faq.events[1][1].location, 'navigation');
  assert.equal(store.has('sugarclock.analytics.queue'), false);
});

// A page with a controllable referrer, URL, visibility, clock and SDK.
function visit({ pathname = '/', search = '', hash = '', referrer = '', userAgent = '', touchPoints = 0,
  serial = true, store = new Map(), visibility = 'visible', loadSdk = true, clock = { now: 1000 } } = {}) {
  const events = [], sent = [], scripts = [], listeners = {}, winListeners = {}, removed = [], timers = new Map();
  let options, nextTimer = 1;
  const sessionStorage = {
    getItem: k => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: k => store.delete(k),
  };
  const document = {
    referrer, visibilityState: visibility, readyState: 'interactive', head: { appendChild: s => scripts.push(s) },
    createElement: () => ({}), addEventListener: (e, cb) => { listeners[e] = cb; }, querySelectorAll: () => [],
  };
  const sdk = {
    capture: (e, p, o) => { events.push([e, p]); sent.push(o); },
    unregister: key => removed.push(key),
    unregister_for_session: key => removed.push('session:' + key),
  };
  const window = {
    SUGARCLOCK_ANALYTICS: { token: 'phc_test', enabledHosts: ['sugarclock.com', 'www.sugarclock.com'], assetHost: 'https://us-assets.i.posthog.com', apiHost: 'https://us.i.posthog.com' },
    location: { hostname: 'sugarclock.com', pathname, search, hash }, isSecureContext: true, sessionStorage,
    addEventListener: (e, cb) => { winListeners[e] = cb; },
    setTimeout: (cb, ms) => { const id = nextTimer++; timers.set(id, { cb, ms }); return id; },
    clearTimeout: id => timers.delete(id),
    posthog: { init: (token, opts) => { options = opts; opts.loaded(sdk); } },
  };
  const navigator = { userAgent, maxTouchPoints: touchPoints };
  if (serial) navigator.serial = {};
  vm.runInNewContext(source, { window, document, location: window.location, navigator, URL, URLSearchParams, Date: class extends Date {
    static now() { return clock.now; }
  } });
  const load = () => { winListeners.load(); [...timers].filter(([, t]) => t.ms === 0).forEach(([id, t]) => { timers.delete(id); t.cb(); }); scripts[0].onload(); };
  if (loadSdk) load();
  return {
    events, sent, removed, listeners, winListeners, store, load, clock, options: () => options,
    pendingTicks: () => [...timers.values()].filter(t => t.ms === 1000).length,
    wait(seconds) {
      for (let i = 0; i < seconds; i++) {
        const due = [...timers].filter(([, t]) => t.ms === 1000);
        due.forEach(([id, t]) => { timers.delete(id); t.cb(); });
      }
    },
    setVisibility(state) { document.visibilityState = state; listeners.visibilitychange(); },
    handoff: detail => listeners['sugarclock:handoff']({ detail }),
    named: name => events.filter(e => e[0] === name).map(e => e[1]),
  };
}

test('classifies the entry source into fixed labels without keeping the referrer', () => {
  for (const [referrer, expected] of [
    ['', 'direct'],
    ['https://www.google.com/', 'google'], ['https://google.co.uk/search?q=sentinel', 'google'],
    ['android-app://com.google.android.googlequicksearchbox/', 'google'],
    ['https://www.bing.com/', 'bing'], ['https://duckduckgo.com/', 'duckduckgo'],
    ['https://uk.search.yahoo.com/', 'yahoo'], ['https://r.search.yahoo.com/', 'yahoo'], ['https://old.reddit.com/r/sentinel', 'reddit'],
    ['https://l.facebook.com/', 'facebook'], ['https://t.co/sentinel', 'x'],
    ['https://m.youtube.com/', 'youtube'], ['https://news.ycombinator.com/', 'hacker_news'],
    ['https://github.com/sentinel', 'github'],
    ['https://mail.google.com/', 'other'], ['https://google.com.sentinel.example/', 'other'],
    ['https://notreddit.com/', 'other'], ['https://sentinel.example/private?q=1', 'other'],
    ['not a url sentinel', 'unknown'],
  ]) {
    const page = visit({ referrer });
    assert.equal(page.events[0][1].entry_source, expected, referrer);
    assert.doesNotMatch(JSON.stringify([page.events, [...page.store]]), /sentinel/, referrer);
  }
});

test('internal navigation keeps the source and a new external entry replaces it', () => {
  const store = new Map();
  visit({ store, referrer: 'https://www.reddit.com/' });
  const faq = visit({ store, pathname: '/faq.html', referrer: 'https://sugarclock.com/' });
  assert.equal(faq.events[0][1].entry_source, 'reddit');
  const guide = visit({ store, referrer: 'https://www.sugarclock.com/faq.html' });
  assert.equal(guide.events[0][1].entry_source, 'reddit');
  assert.equal(visit({ store, referrer: 'https://www.bing.com/' }).events[0][1].entry_source, 'bing');
  assert.equal(visit({ referrer: 'https://sugarclock.com/' }).events[0][1].entry_source, 'unknown');
  store.set('sugarclock.analytics.entry', 'sentinel');
  assert.equal(visit({ store, referrer: 'https://sugarclock.com/' }).events[0][1].entry_source, 'unknown');
});

test('events queued before the SDK loads keep their own time and entry source', () => {
  const store = new Map(), clock = { now: 5000 };
  const home = visit({ store, clock, loadSdk: false, referrer: 'https://www.google.com/' });
  home.winListeners.pagehide();
  clock.now = 9000;
  const faq = visit({ store, clock, loadSdk: false, pathname: '/faq.html', referrer: 'https://sugarclock.com/' });
  clock.now = 12000;
  faq.load();
  assert.deepEqual(faq.events.map(e => [e[0], e[1].page, e[1].entry_source]), [
    ['$pageview', 'home', 'google'], ['$pageview', 'faq', 'google'],
  ]);
  assert.deepEqual(faq.sent.map(o => o.timestamp.getTime()), [5000, 9000]);
  assert.deepEqual(faq.events.map(e => e[1].$pathname), ['/', '/faq.html']);
  assert.equal(faq.events[0][1].$current_url, 'https://sugarclock.com/');
  faq.handoff({ method: 'copy', outcome: 'success', route: 'mobile' });
  assert.equal(faq.sent[2], undefined);
});

test('counts visible time at three fixed milestones only', () => {
  const page = visit();
  page.wait(9);
  assert.equal(page.named('page_engaged').length, 0);
  page.wait(1);
  assert.deepEqual(page.named('page_engaged').map(p => p.engaged_seconds), [10]);
  page.wait(600);
  assert.deepEqual(page.named('page_engaged').map(p => p.engaged_seconds), [10, 30, 60]);
  assert.equal(page.pendingTicks(), 0);
});

test('hidden time does not count as engagement', () => {
  const page = visit({ visibility: 'hidden' });
  assert.equal(page.pendingTicks(), 0);
  page.wait(60);
  page.setVisibility('visible');
  page.setVisibility('visible');
  assert.equal(page.pendingTicks(), 1);
  page.wait(6);
  page.setVisibility('hidden');
  assert.equal(page.pendingTicks(), 0);
  page.wait(60);
  assert.equal(page.named('page_engaged').length, 0);
  page.setVisibility('visible');
  page.wait(4);
  assert.deepEqual(page.named('page_engaged').map(p => p.engaged_seconds), [10]);
});

test('records setup handoff only for allowlisted values', () => {
  const page = visit();
  const valid = { method: 'share', outcome: 'cancelled', route: 'mobile' };
  page.handoff({ ...valid, url: 'sentinel', text: 'sentinel' });
  for (const detail of [
    undefined, null, {}, 'sentinel',
    { ...valid, method: 'sentinel' }, { ...valid, outcome: 'sentinel' }, { ...valid, route: 'sentinel' },
    { ...valid, method: 'toString' }, { method: 'copy', outcome: 'success' },
  ]) page.handoff(detail);
  const tracked = page.named('setup_handoff');
  assert.equal(tracked.length, 1);
  assert.deepEqual([tracked[0].method, tracked[0].outcome, tracked[0].route], ['share', 'cancelled', 'mobile']);
  assert.doesNotMatch(JSON.stringify(page.events), /sentinel/);
});

test('marks only a shared setup link opened on a computer', () => {
  const link = { search: '?from=setup-share', hash: '#install' };
  const marker = options => visit({ ...link, ...options }).events[0][1].handoff_source;
  assert.equal(marker({}), 'setup_share');
  assert.equal(marker({ pathname: '/de/' }), 'setup_share');
  assert.equal(marker({ serial: true, userAgent: 'Android Mobile' }), undefined);
  assert.equal(marker({ serial: false, userAgent: 'Mozilla/5.0 (Macintosh) Safari' }), 'setup_share');
  assert.equal(marker({ search: '?x=sentinel&from=setup-share' }), 'setup_share');
  assert.equal(marker({ serial: false, userAgent: 'Mozilla/5.0 (iPhone)' }), undefined);
  assert.equal(marker({ serial: false, userAgent: 'Mozilla/5.0 (Macintosh)', touchPoints: 5 }), undefined);
  assert.equal(marker({ hash: '' }), undefined);
  assert.equal(marker({ search: '?from=setup-share-sentinel' }), undefined);
  assert.equal(marker({ search: '?next=?from=setup-share' }), undefined);
  assert.equal(marker({ search: '?from=sentinel' }), undefined);
  assert.equal(marker({ pathname: '/faq.html' }), undefined);
});

test('removes campaign, search and referrer data from payloads and SDK storage', () => {
  const page = visit();
  assert.deepEqual([...new Set(page.removed)], ['$client_session_props', 'session:ph_keyword', 'session:$search_engine']);
  const count = page.removed.length;
  page.handoff({ method: 'copy', outcome: 'success', route: 'web_serial' });
  assert.equal(page.removed.length, count + 3);
  const event = { properties: {
    utm_source: 'sentinel', $session_entry_utm_campaign: 'sentinel', $initial_gclid: 'sentinel', fbclid: 'sentinel',
    gad_source: 'sentinel', gad_campaignid: 'sentinel', $session_entry_gad_campaignid: 'sentinel',
    ph_keyword: 'sentinel', $referring_domain: 'sentinel.example', $session_entry_referring_domain: 'sentinel.example',
    $referrer: 'https://sentinel.example/private', $session_entry_referrer: 'https://sentinel.example/',
    entry_source: 'other', section: 'install', utm_source_platform: 'sentinel',
  } };
  page.options().before_send(event);
  assert.deepEqual(Object.keys(event.properties), ['entry_source', 'section']);
});

test('keeps only normalized sources for PostHog traffic reports, including delayed events', () => {
  const page = visit();
  for (const [source, domain] of [['google', 'google.com'], ['reddit', 'reddit.com'],
    ['direct', '$direct'], ['unknown', undefined], ['other', undefined], ['__proto__', undefined]]) {
    const properties = { entry_source: source, $referring_domain: 'private.example',
      $session_entry_referring_domain: 'private.example', $set_once: { $initial_referring_domain: 'private.example' } };
    page.options().before_send({ properties });
    assert.equal(properties.$referring_domain, domain);
    assert.equal(properties.$session_entry_referring_domain, domain);
    assert.doesNotMatch(JSON.stringify(properties), /private/);
  }
});

test('Google Play links emit one bounded download click each, including localized pages', () => {
  const play = 'https://play.google.com/store/apps/details?id=com.sugarclock.companion';
  const homes = ['index', ...['de', 'es', 'fr', 'ar', 'pt', 'ru', 'zh'].map(locale => locale + '/index')];
  const guides = ['dexcom-blood-sugar-clock', 'freestyle-libre-display', 'nightscout-clock'];
  for (const [page, locations] of [
    ...homes.map(page => [page, ['home_features']]),
    ...guides.map(page => [page, ['guide_intro']]),
    ['sugarpixel-alternative', ['comparison']],
    ['app', ['app_hero', 'app_bottom']],
  ]) {
    const html = fs.readFileSync('docs/' + page + '.html', 'utf8');
    const b = boot({ pathname: '/' + page + '.html' });
    for (const [tag] of html.matchAll(/<a\b[^>]*>/g)) {
      const attrs = Object.fromEntries([...tag.matchAll(/([\w-]+)="([^"]*)"/g)].map(m => [m[1], m[2]]));
      const isStore = attrs.href === play;
      assert.equal(attrs['data-track-event'] === 'app_download_clicked', isStore, page + ': ' + tag);
      if (!isStore) continue;
      assert.equal(attrs.target, '_blank', page);
      assert.ok(attrs.rel?.split(/\s+/).includes('noopener'), page);
      const link = { getAttribute: key => attrs[key] };
      b.listeners.click({ target: { closest: selector => selector === '[data-track-event]' ? link : null } });
    }
    b.load();
    assert.deepEqual(b.events.slice(1).map(([name, props]) => [name, props.platform, props.location]),
      locations.map(location => ['app_download_clicked', 'android', location]), page);
    assert.ok(!JSON.stringify(b.events).includes('play.google.com'));
  }
});

test('app download ignores missing or unknown labels and never copies unrelated attributes', () => {
  const b = boot();
  b.load();
  function click(platform, location) {
    const attrs = {
      'data-track-event': 'app_download_clicked', 'data-track-platform': platform,
      'data-track-location': location, 'data-track-vendor': 'sentinel', 'data-track-target': 'sentinel',
      'data-track-method': 'sentinel', href: 'https://example.org/sentinel',
    };
    b.listeners.click({ target: { closest: () => ({ getAttribute: key => attrs[key] }) } });
  }
  for (const invalid of [undefined, '', 'constructor', 'sentinel', 'android/other']) {
    click(invalid, 'app_hero');
    click('android', invalid);
  }
  click('ios', 'app_hero');
  assert.equal(b.events.length, 1);
  click('android', 'app_hero');
  assert.equal(b.events.length, 2);
  assert.deepEqual({ ...b.events[1][1] }, { ...b.events[0][1], platform: 'android', location: 'app_hero' });
});
