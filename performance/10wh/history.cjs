// Run from the tracking branch. The input is a local Git revision, never a live fleet.
const { execFileSync } = require('node:child_process');
const assert = require('node:assert/strict');
const { JSDOM } = require('jsdom');
const revision = process.argv[2] || '4d45bdb9fa0807476c35ce6bf805d1ee963fcc44';
const read = (path) =>
  execFileSync('git', ['show', revision + ':fleet/sugarfleet/' + path], {
    encoding: 'utf8',
  });
const { window: w } = new JSDOM(read('templates/overview.html'), {
  runScripts: 'outside-only',
  url: 'https://fleet.invalid/',
});
const d = w.document;
const script = d.createElement('script');
script.src = '/static/i18n.js';
Object.defineProperty(d, 'currentScript', {
  value: script,
  configurable: true,
});
w.eval(read('static/i18n.js'));
delete d.currentScript;
w.eval(read('static/fleet.js'));
const now = Date.UTC(2026, 0, 1, 12);
w.Date.now = () => now;
const day = (i) => new Date(now - i * 86400000).toISOString().slice(0, 10);
w.fleet.request = async () => ({
  counts: {
    total: 1000,
    online: 400,
    active_7d: 500,
    active_30d: 800,
    feature_reporting: 0,
  },
  capacity: { ceiling: 10000, warning: false },
  feature_counts: {},
  location_counts: {},
  version_counts: {},
  source_counts: {},
  daily: Array.from({ length: 90 }, (_, i) => ({
    day: day(i),
    total: 1000 + i,
    active_30d: 800 + i,
    active_7d: 500 + i,
    online: 400 + i,
  })),
});
let count = 0;
for (const k of ['createElement', 'createElementNS']) {
  const fn = d[k].bind(d);
  d[k] = (...args) => {
    count++;
    return fn(...args);
  };
}
w.eval(read('static/overview.js'));
setImmediate(async () => {
  try {
    for (const [index, n] of [7, 30, 90].entries()) {
      d.querySelectorAll('#activity-range button')[index].click();
      const times = [],
        elements = [];
      for (let i = 0; i < 40; i++) {
        await new Promise((resolve) => setImmediate(resolve));
        const svg = d.querySelector('.activity-svg');
        const event = new w.KeyboardEvent('keydown', {
          key: i % 2 ? 'ArrowRight' : 'ArrowLeft',
          cancelable: true,
        });
        count = 0;
        const start = performance.now();
        svg.dispatchEvent(event);
        const elapsed = performance.now() - start;
        assert(
          d
            .querySelector('.day-title')
            .textContent.includes(i % 2 ? 'Today' : day(1)),
        );
        if (i >= 5) {
          times.push(elapsed);
          elements.push(count);
        }
      }
      console.log(
        revision.slice(0, 8),
        n,
        'days',
        times.sort((a, b) => a - b)[17],
        'ms median,',
        Math.min(...elements),
        Math.max(...elements),
        'elements per key',
      );
    }
  } finally {
    w.close();
  }
});
