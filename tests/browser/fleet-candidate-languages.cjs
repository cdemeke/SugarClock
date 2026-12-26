// npm ci --prefix tests/browser && node --test tests/browser/fleet-candidate-languages.cjs
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {JSDOM} = require('jsdom');

const read = file => fs.readFileSync(path.join(__dirname, '../../fleet/sugarfleet', file), 'utf8');
const settle = () => new Promise(resolve => setImmediate(resolve));

async function boot(t, page) {
  const template = read('templates/' + page + '.html');
  const content = template.split('{% block content %}')[1].split('{% endblock %}')[0]
    .replace(/{% if not tokens_enabled %}[\s\S]*?{% endif %}/g, '');
  const script = template.split('{% block scripts %}<script>')[1].split('</script>')[0];
  const {window} = new JSDOM('<script src="/static/i18n.js"></script><div data-language-picker></div>' + content,
    {url: 'https://fleet.invalid/admin/' + page, runScripts: 'outside-only'});
  t.after(() => window.close());
  const {document} = window;
  const get = id => document.getElementById(id);
  if (page === 'tokens') get('scope-candidate').checked = true;
  let resolveDevices;
  const pending = new Promise(resolve => { resolveDevices = resolve; });
  window.fetch = async url => {
    const {pathname} = new URL(url, window.location);
    if (pathname === '/static/locales/es.json') return Response.json(JSON.parse(read('static/locales/es.json')));
    if (pathname === '/admin/api/devices') return Response.json({devices: await pending});
    if (pathname === '/admin/api/releases') return Response.json({releases: []});
    if (pathname === '/admin/api/rollouts') return Response.json({rollouts: []});
    if (pathname === '/admin/api/tokens') return Response.json({tokens: [], enabled: true});
    throw new Error('Unexpected request ' + url);
  };
  Object.defineProperty(document, 'currentScript', {value: document.querySelector('script')});
  window.eval(read('static/i18n.js'));
  window.eval(read('static/fleet.js'));
  window.eval(script);
  await settle();
  const list = get('candidate-clocks') || get('candidate-devices');
  const search = get('candidate-search') || get('device-search');
  return {document, list, search, window, resolveDevices};
}

for (const page of ['releases', 'tokens']) {
  test(page + ' translates loading and empty messages', async t => {
    const {window, document, list, resolveDevices} = await boot(t, page);
    const {I18n} = window;
    const loading = document.getElementById('device-status') || list;
    assert.equal(loading.textContent, 'Loading clocks…');
    assert.ok(await I18n.setLanguage('es'));
    assert.equal(loading.textContent, I18n.t('Loading clocks…'));
    resolveDevices([]);
    await settle();
    const empty = page === 'tokens' ? 'No active clocks registered yet.'
      : 'No eligible test clocks yet. Connect a clock running fleet-aware firmware.';
    assert.equal(list.textContent, I18n.t(empty));
    assert.ok(await I18n.setLanguage('en'));
    assert.equal(list.textContent, empty);
  });

  test(page + ' skips only large lists and preserves filtered selections and bindings', async t => {
    const {window, document, list, search, resolveDevices} = await boot(t, page);
    const {I18n} = window;
    resolveDevices(Array.from({length: 100}, (_, id) => ({
      installation_id: 'clock-' + id, friendly_name: id ? 'Kitchen' : 'Devices',
      blocked_at: null, connectivity: 'online', rollout_capable: true, firmware_version: '0.3.2',
    })));
    await settle();
    assert.equal(list.childElementCount, 100);
    const authored = '[data-i18n], [data-i18n-title], [data-i18n-placeholder], [data-i18n-alt], ' +
      '[data-i18n-aria-label], .language-picker, [data-language-picker], [data-language-status]';
    assert.equal(list.querySelector(authored), null);
    const row = list.firstElementChild;
    const box = row.querySelector('input');
    box.click();
    search.focus();
    search.value = 'Kitchen';
    search.dispatchEvent(new window.Event('input'));
    // This probe would change if the selector pass entered the list.
    row.dataset.i18nTitle = 'Devices';
    row.title = 'Untouched';
    const bound = document.createElement('span');
    row.append(bound);
    I18n.text(bound, 'Devices');
    assert.ok(await I18n.setLanguage('es'));
    assert.equal(row.title, 'Untouched');
    assert.equal(bound.textContent, I18n.t('Devices'));
    assert.notEqual(bound.textContent, 'Devices');
    assert.equal(row.querySelector('span').firstChild.textContent, 'Devices');
    assert.equal(document.querySelector('.language-trigger-code').textContent, 'ES');
    assert.equal(search.placeholder, I18n.t('Nickname or installation ID'));
    assert.equal(document.activeElement, search);
    assert.equal(search.value, 'Kitchen');
    assert.equal(row.hidden, true);
    assert.equal(list.lastElementChild.hidden, false);
    assert.equal(list.querySelector('input:checked'), box);
    if (page === 'releases') {
      assert.equal(document.getElementById('selected-count').textContent,
        I18n.t(I18n.message('{0} clocks selected', [1])));
    }
    assert.equal(await I18n.setLanguage('fr'), false);
    assert.equal(document.querySelector('[data-language-status]').textContent,
      I18n.t('Could not load this language. Please try again.'));
    assert.equal(document.querySelector('.language-trigger').getAttribute('aria-busy'), 'false');

    // Returning below the threshold must restore ordinary selector discovery.
    list.lastElementChild.remove();
    let walks = 0;
    const create = document.createTreeWalker.bind(document);
    document.createTreeWalker = (...args) => { walks++; return create(...args); };
    assert.ok(await I18n.setLanguage('en'));
    assert.equal(walks, 0);
    assert.equal(row.title, 'Devices');
    assert.equal(bound.textContent, 'Devices');
  });
}
