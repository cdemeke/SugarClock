// Local DOM costs only. Never load resources or contact a server.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const {JSDOM} = require('jsdom');

const [root, n, groups, filter] = process.argv.slice(2);
const html = fs.readFileSync(0, 'utf8');
const scripts = ['i18n.js', 'fleet.js'].map(file =>
  fs.readFileSync(path.join(root, 'fleet/sugarfleet/static', file), 'utf8'));
const url = new URL('https://example.org/admin/devices');
const selected = filter === 'q' ? '2.1.4' : 'City 0, MA, US';
url.searchParams.set(filter || 'location', selected);
const start = performance.now();
const {window} = new JSDOM(html, {
  url: url.href,
  runScripts: 'outside-only',
});
const doc = window.document;
const parsed = performance.now();
Object.defineProperty(doc, 'currentScript', {value: doc.querySelector('script[src$="i18n.js"]')});
for (const script of scripts) window.eval(script);
for (const script of doc.scripts) if (!script.src) window.eval(script.text);
const ready = performance.now();

assert.equal(doc.querySelector('#device-search').value, selected);
const shown = [...doc.querySelectorAll('[data-search]')].filter(row => !row.hidden);
assert.deepEqual(shown.map(row => row.querySelector('a').textContent),
  Array.from({length: Math.ceil(n / groups)}, (_, j) => 'Clock ' + (j * groups)));
assert(shown.every(row => row.querySelector('[data-time]').textContent));
console.log({matches: shown.length, parseMs: Math.round(parsed - start), scriptMs: Math.round(ready - parsed)});
window.close();
