// Run from the repo root with jsdom 26.1. No browser, server or real clock is needed.
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const { JSDOM } = require('jsdom');
const settle = () => new Promise(resolve => setImmediate(resolve));

async function measure(revision, siblings) {
  const read = path => execFileSync('git', ['show', revision + ':fleet/sugarfleet/' + path], {encoding: 'utf8'});
  const content = read('templates/overview.html').split('{% block content %}')[1].split('{% endblock %}')[0];
  const {window} = new JSDOM('<script src="/static/i18n.js"></script>' + content,
    {url: 'https://fleet.invalid/admin/overview', runScripts: 'outside-only'});
  try {
    const doc = window.document;
    const locations = {};
    for (let i = 0; i < siblings; i++) locations['City ' + i + ', US'] = 1;
    for (let i = 0; i < 5; i++) locations['Town ' + i + ', CA'] = 1;
    const total = siblings + 5;
    // Avoid Node's native Response constructor, which requires WebAssembly under --jitless.
    window.fetch = async url => {
      assert.equal(String(url).split('/').pop(), 'overview');
      return {ok: true, headers: {get: () => 'application/json'}, json: async () => ({
        counts: {total, active_30d: total, online: total, active_7d: total, feature_reporting: total},
        location_counts: locations, version_counts: {'0.3.2': total}, source_counts: {demo: total},
        feature_counts: {}, daily: [], capacity: {records: total, ceiling: 10000},
      })};
    };
    Object.defineProperty(doc, 'currentScript', {value: doc.querySelector('script')});
    for (const file of ['i18n', 'fleet', 'overview']) window.eval(read('static/' + file + '.js'));
    await settle();
    assert.equal(doc.getElementById('overview-status').textContent, '');
    const list = doc.getElementById('location-counts');
    const canada = () => list.querySelectorAll('button')[1];
    const create = doc.createElement.bind(doc);
    let elements = 0, elapsed = 0;
    doc.createElement = (...args) => { elements++; return create(...args); };
    for (let i = 0; i < 14; i++) {
      const button = canada();
      if (i === 4) elements = 0;
      const start = performance.now();
      button.click();
      await settle();
      if (i >= 4) elapsed += performance.now() - start;
      // Main replaces the clicked button on every edit. Check the current one.
      assert.equal(doc.activeElement, canada());
      assert.equal(doc.activeElement.getAttribute('aria-expanded'), String(i % 2 === 0));
      assert.equal(list.querySelectorAll('.city-row').length, siblings + (i % 2 ? 0 : 5));
    }
    console.log({revision, siblings, toggles: 10, elements, totalMs: elapsed.toFixed(2)});
  } finally {
    window.close();
  }
}

(async () => {
  for (const size of [10, 1000]) {
    for (const revision of ['72a761a9', 'e068a658']) await measure(revision, size);
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
