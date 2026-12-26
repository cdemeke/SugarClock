const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('docs/js/installer.js', 'utf8');
const AGENTS = {
  iphone: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Mobile/15E148 Safari/604.1',
  android: 'Mozilla/5.0 (Linux; Android 16) Chrome/148.0 Mobile Safari/537.36',
  ipad: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Version/18.0 Safari/605.1.15',
  desktop: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/148.0 Safari/537.36',
};

function element(tag = 'div') {
  return {
    tag, hidden: true, dataset: {}, attributes: {}, children: [], textContent: '', listeners: {},
    addEventListener(name, callback) { this.listeners[name] = callback; },
    setAttribute(name, value) { this.attributes[name] = value; },
    replaceChildren(...children) { this.children = children; },
    appendChild() {}, focus() {}, select() { this.selected = true; }, remove() {},
  };
}

function boot({ agent = 'iphone', serial = false, touch = 0, language = 'en', share, clipboard } = {}) {
  const events = [], copied = [], ids = {};
  const install = element(), copy = element('button'), shareButton = element('button'), status = element('p');
  install.querySelector = () => status;
  const document = {
    head: element(), createElement: element,
    getElementById: id => (id === 'install' ? install : (ids[id] ||= element())),
    querySelector: selector => ({ '.copy-setup-link': copy, '.share-setup-link': shareButton })[selector],
    querySelectorAll: () => [],
    dispatchEvent: event => events.push([event.type, JSON.parse(JSON.stringify(event.detail))]),
  };
  const navigator = {
    userAgent: AGENTS[agent], maxTouchPoints: touch,
    clipboard: clipboard === undefined ? { writeText: async value => { copied.push(value); } } : clipboard,
  };
  if (serial) navigator.serial = {};
  if (share) navigator.share = share;
  const I18n = {
    language, t: value => value,
    text(target, value) { target.textContent = value; target.children = []; },
  };
  vm.runInNewContext(source, {
    document, navigator, I18n, window: { location: { hash: '' } },
    CustomEvent: class { constructor(type, init) { this.type = type; this.detail = init.detail; } },
    setTimeout: () => 1, clearTimeout() {}, requestAnimationFrame() {},
  });
  return {
    events, copied, ids, install, copy, share: shareButton, status,
    clickCopy: () => copy.listeners.click(),
    clickShare: () => shareButton.listeners.click(),
    outcomes: () => events.map(([type, detail]) => {
      assert.equal(type, 'sugarclock:handoff');
      assert.deepEqual(Object.keys(detail).sort(), ['method', 'outcome', 'route']);
      return [detail.method, detail.outcome, detail.route].join(' ');
    }),
    link: () => status.children.find(child => child.tag === 'input'),
  };
}

const failure = name => Object.assign(new Error('private detail'), { name });
const shared = [];
const workingShare = async data => { shared.push(JSON.parse(JSON.stringify(data))); };

test('routes phones and tablets to the handoff, even where Web Serial exists', () => {
  for (const [options, route, sharing, installer] of [
    [{ agent: 'iphone' }, 'mobile', true, false],
    [{ agent: 'android', serial: true }, 'mobile', true, false],
    [{ agent: 'ipad', touch: 5 }, 'mobile', true, false],
    [{ agent: 'ipad' }, 'unsupported_desktop', false, false],
    [{ agent: 'desktop' }, 'unsupported_desktop', false, false],
    [{ agent: 'desktop', serial: true }, 'web_serial', false, true],
  ]) {
    const page = boot({ ...options, share: workingShare });
    assert.equal(page.install.dataset.installRoute, route, JSON.stringify(options));
    assert.equal(page.copy.hidden, false);
    assert.equal(!page.share.hidden, sharing, route);
    assert.equal(!page.ids['web-flash-card'].hidden, installer, route);
    assert.equal(!page.ids['mobile-install-card'].hidden, route === 'mobile');
    assert.deepEqual(page.events, []);
  }
  assert.equal(boot().share.hidden, true, 'no share button without the Share API');
});

test('copies a localized link and marks only the ones made on a phone', async () => {
  for (const [options, expected] of [
    [{}, 'https://sugarclock.com/?from=setup-share#install'],
    [{ language: 'de' }, 'https://sugarclock.com/de/?from=setup-share#install'],
    [{ language: 'hi' }, 'https://sugarclock.com/?from=setup-share#install'],
    [{ agent: 'desktop', serial: true }, 'https://sugarclock.com/#install'],
    [{ agent: 'desktop', language: 'zh' }, 'https://sugarclock.com/zh/#install'],
  ]) {
    const page = boot(options);
    await page.clickCopy();
    assert.deepEqual(page.copied, [expected]);
    assert.equal(page.status.textContent, 'Setup link copied.');
    assert.equal(page.events.length, 1);
    assert.match(page.outcomes()[0], /^copy success /);
  }
});

test('reports nothing until the clipboard has answered', async () => {
  let finish;
  const page = boot({ clipboard: { writeText: () => new Promise(resolve => { finish = resolve; }) } });
  const click = page.clickCopy();
  assert.deepEqual(page.events, []);
  finish();
  await click;
  assert.deepEqual(page.outcomes(), ['copy success mobile']);
});

test('shows a selectable link when the clipboard is missing or refuses', async () => {
  for (const clipboard of [null, { writeText: async () => { throw failure('NotAllowedError'); } }]) {
    const page = boot({ clipboard, language: 'es' });
    await page.clickCopy();
    assert.deepEqual(page.outcomes(), ['copy fallback mobile']);
    assert.equal(page.link().value, 'https://sugarclock.com/es/?from=setup-share#install');
    assert.equal(page.link().selected, true);
    assert.match(page.status.children[0].textContent, /Select and copy this link/);
  }
});

test('reports an error when the fallback link cannot be shown either', async () => {
  const page = boot({ clipboard: null });
  page.status.replaceChildren = () => { throw new Error('no DOM'); };
  await page.clickCopy();
  assert.deepEqual(page.outcomes(), ['copy error mobile']);
});

test('shares the marked link in the page language and confirms it', async () => {
  shared.length = 0;
  const page = boot({ share: workingShare, language: 'fr' });
  await page.clickShare();
  assert.equal(shared[0].url, 'https://sugarclock.com/fr/?from=setup-share#install');
  assert.match(shared[0].text, /computer with a USB-C data cable/);
  assert.equal(page.status.textContent, 'Setup link shared. Open it on your computer.');
  assert.deepEqual(page.outcomes(), ['share success mobile']);
});

test('treats a dismissed share sheet as cancelled, not as a failure', async () => {
  const page = boot({ share: async () => { throw failure('AbortError'); } });
  await page.clickShare();
  assert.deepEqual(page.outcomes(), ['share cancelled mobile']);
  assert.equal(page.status.textContent, 'Sharing cancelled. You can still copy the link.');
  assert.equal(page.link(), undefined);
});

test('falls back to the link when sharing fails, without leaking the error', async () => {
  const page = boot({ share: async () => { throw failure('NotAllowedError'); } });
  await page.clickShare();
  assert.deepEqual(page.outcomes(), ['share fallback mobile']);
  assert.equal(page.link().value, 'https://sugarclock.com/?from=setup-share#install');
  assert.ok(!JSON.stringify(page.events).includes('private detail'));
});

test('counts repeated taps on an open share sheet once, then allows another', async () => {
  let finish, calls = 0;
  const page = boot({ share: () => { calls++; return new Promise(resolve => { finish = resolve; }); } });
  const first = page.clickShare();
  await page.clickShare();
  assert.equal(calls, 1);
  finish();
  await first;
  const second = page.clickShare();
  finish();
  await second;
  assert.equal(calls, 2);
  assert.equal(page.events.length, 2);
});

const landing = ['', 'de/', 'es/', 'fr/', 'ar/', 'pt/', 'ru/', 'zh/'].map(folder => `docs/${folder}index.html`);
const guides = ['dexcom-blood-sugar-clock', 'freestyle-libre-display', 'sugarpixel-alternative'].map(name => `docs/${name}.html`);

test('landing pages state the requirement early and no longer count a click as a copy', () => {
  for (const file of landing) {
    const page = fs.readFileSync(file, 'utf8');
    assert.ok(!page.includes('setup_link_copied'), file);
    assert.match(page, /<button class="btn share-setup-link" hidden type="button">/, file);
    assert.ok(page.indexOf('class="requirement"') > 0 && page.indexOf('class="requirement"') < page.indexOf('id="process"'), file);
    assert.match(page, /sugarpixel-alternative\.html"\s+data-track-event="compare_link_clicked"\s+data-track-location="compatibility"/, file);
  }
});

test('guides link to each other, track their install buttons, and use no arrow glyphs', () => {
  for (const file of guides) {
    const page = fs.readFileSync(file, 'utf8');
    assert.match(page, /<a class="btn" href="\.\/#install" data-track-event="install_cta_clicked" data-track-location="(guide_intro|compare_checklist)">/, file);
    for (const link of page.match(/<a [^>]*href="\.\/#install"[^>]*>/g)) assert.ok(link.includes('data-track-event="install_cta_clicked"'), link);
    for (const [, anchor] of page.matchAll(/href="#([\w-]+)"/g)) assert.ok(page.includes(`id="${anchor}"`), `${file} #${anchor}`);
    for (const [, target] of page.matchAll(/href="([\w-]+\.html)"/g)) assert.ok(fs.existsSync(`docs/${target}`), target);
    for (const [, json] of page.matchAll(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/g)) JSON.parse(json);
    // Menu paths in body text may use arrows; link labels may not.
    for (const link of page.match(/<a [\s\S]*?<\/a>/g)) assert.ok(!/[→←›»]/.test(link), link);
  }
});
