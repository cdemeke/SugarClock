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
  assert.equal(store.size, 0);
});
