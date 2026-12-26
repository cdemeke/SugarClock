/* Exercise rendering with API-shaped data, without a browser dependency. */
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class Element {
  constructor(tag, text = '') {
    this.tag = tag;
    this.text = String(text ?? '');
    this.children = [];
    this.attributes = {};
    this.style = {};
    this.listeners = {};
    this.classList = {add() {}, remove() {}};
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.text = ''; this.children = children; }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  addEventListener(event, callback) { this.listeners[event] = callback; }
  set textContent(value) { this.text = String(value); this.children = []; }
  get textContent() { return this.text + this.children.map(child => child.textContent).join(''); }
  all(tag) { return this.children.flatMap(child => [...(child.tag === tag ? [child] : []), ...child.all(tag)]); }
}
class HTMLElement extends Element {
  append(...children) {
    for (const child of children) child.parentNode = this;
    super.append(...children);
  }
  after(child) {
    const siblings = this.parentNode.children;
    child.parentNode = this.parentNode;
    siblings.splice(siblings.indexOf(this) + 1, 0, child);
  }
  remove() {
    const siblings = this.parentNode.children;
    const index = siblings.indexOf(this);
    assert.notEqual(index, -1);
    siblings.splice(index, 1);
    this.parentNode = null;
  }
}
const settle = () => new Promise(resolve => setImmediate(resolve));
const I18n = require('./i18n_harness.cjs');
const source = fs.readFileSync('fleet/sugarfleet/static/overview.js', 'utf8');
function payload(overrides = {}) {
  return {
    counts: {total: 9, online: 7, active_7d: 7, active_30d: 7, feature_reporting: 2, blocked: 0, retired: 0, legacy: 5},
    capacity: {ceiling: 10000, warning: false}, feature_denominator: 7,
    feature_counts: {weather_enabled: {enabled: 1, known: 2, unknown: 5}, auto_cycle_enabled: {enabled: 2, known: 2, unknown: 5}},
    source_counts: {dexcom: 2, unknown: 5}, version_counts: {'0.2.6': 5, '0.2.11': 2},
    location_counts: {'Washington, US': 5, Unknown: 2}, daily: [], ...overrides,
  };
}
async function boot(initial) {
  const nodes = new Map();
  const node = id => {if (!nodes.has(id)) nodes.set(id, new Element('div')); return nodes.get(id);};
  let response = initial;
  const calls = [];
  const fleet = {
    element(tag, text, className) {const el = new HTMLElement(tag, I18n.t(text)); el.className = className; return el;},
    label(value) {return value;},
    async request(...args) {calls.push(args); if (response instanceof Error) throw response; return typeof response === 'function' ? response(...args) : response;},
    async action(button, output, callback) {button.disabled = true; try {await callback();} finally {button.disabled = false;}},
  };
  vm.runInNewContext(source, {fleet, I18n, document: {getElementById: node, createElementNS: (_, tag) => new Element(tag), createTextNode: text => new Element('#text', text)}, Date, Number, Math});
  await settle();
  return {node, calls, respond(value) {response = value;}, async refresh() {await node('refresh').listeners.click();}, async cleanup() {await node('cleanup').listeners.click();}};
}

const day = offset => new Date(Date.now() - offset * 86400000).toISOString().slice(0, 10);
const byClass = (root, tag, name) => root.all(tag).filter(el => (el.attributes.class || el.className || '').split(' ').includes(name));

test('features keep unknown reports distinct and use all active clocks as the denominator', async () => {
  const app = await boot(payload());
  const rows = app.node('feature-counts').children[0].children;
  assert.deepEqual(rows.slice(0, 2).map(row => [row.children[0].textContent, row.children[1].textContent]),
    [['Auto cycle', '29% · 2'], ['Weather', '14% · 1']]);
  assert.match(app.node('feature-counts').textContent, /Share of 7 installations in this time range; 5 didn’t report configuration/);
  const fill = rows[0].all('span').find(el => el.className?.includes('bar-fill'));
  assert.ok(Math.abs(parseFloat(fill.style.width) - 200 / 7) < .001);
  assert.match(app.node('metrics').textContent, /78% of registered/);
  assert.match(app.node('capacity-summary').textContent, /0.09% used/);
});

test('features show per-row unknowns when clocks disagree on which settings they report', async () => {
  const app = await boot(payload({feature_counts: {weather_enabled: {enabled: 1, known: 2, unknown: 5}, auto_cycle_enabled: {enabled: 2, known: 7, unknown: 0}}}));
  const rows = app.node('feature-counts').children[0].children;
  assert.equal(rows[0].children[1].textContent, '29% · 2');
  assert.equal(rows[1].children[1].textContent, '14% · 1 · 5 unknown');
});

test('empty fleet renders useful states without NaN, invented activity, or an online dot', async () => {
  const app = await boot(payload({counts: {total: 0, online: 0, active_7d: 0, active_30d: 0}, feature_denominator: 0, source_counts: {}, version_counts: {}, location_counts: {}}));
  assert.match(app.node('feature-counts').textContent, /No clocks in this time range/);
  assert.match(app.node('daily-counts').textContent, /No snapshots/);
  assert.equal(app.node('daily-counts').all('svg').length, 0);
  assert.equal(byClass(app.node('metrics'), 'span', 'online-dot').length, 0);
  assert.equal(byClass(app.node('metrics'), 'span', 'delta').length, 0);
  assert.match(app.node('day-detail').textContent, /Select a day/);
  for (const id of ['metrics', 'capacity-summary', 'version-counts', 'source-counts', 'location-counts']) {
    assert.doesNotMatch(app.node(id).textContent, /NaN|Infinity|undefined/);
  }
});

test('history uses calendar days, sorts chronologically and preserves missing days', async () => {
  const app = await boot(payload({daily: [
    {day: day(0), active_30d: 7}, {day: day(31), active_30d: 999},
    {day: day(29), active_30d: 2}, {day: day(10), active_30d: 5},
  ]}));
  const history = app.node('daily-counts');
  assert.match(history.textContent, /View 3 recorded snapshots/);
  assert.match(history.textContent, /3 of 30 days recorded/);
  assert.doesNotMatch(history.textContent, /999/);
  const dots = byClass(history, 'circle', 'activity-dot').map(dot => Number(dot.attributes.cx));
  assert.equal(dots.length, 3);
  assert.equal(dots[0], 40);
  assert.equal(dots[2], 706);
  assert.ok(dots[1] > 373); // The missing dates retain their space on the time axis.
  assert.equal(byClass(history, 'path', 'activity-gap').length, 1); // Gaps are drawn as gaps, not as data.
  assert.deepEqual(history.all('tbody')[0].all('tr').map(row => row.children[0].textContent), [day(0), day(10), day(29)]);
});

test('a single zero snapshot is a real point, not an invented trend', async () => {
  const app = await boot(payload({daily: [{day: day(0), active_30d: 0}]}));
  const history = app.node('daily-counts');
  assert.equal(byClass(history, 'path', 'activity-line').length, 0);
  assert.equal(byClass(history, 'circle', 'activity-dot').length, 1);
  assert.match(history.textContent, /View 1 recorded snapshot/);
  assert.match(app.node('day-detail').textContent, /Active · 30 days0/);
});

test('selecting a day shows that snapshot and compares it with the previous recorded snapshot', async () => {
  const app = await boot(payload({daily: [
    {day: day(0), active_30d: 41, active_7d: 39, online: 16, total: 43},
    {day: day(4), active_30d: 36, active_7d: 30, online: 9, total: 40},
    {day: day(6), active_30d: 23, active_7d: 21, online: 9, total: 27},
  ]}));
  assert.match(app.node('day-detail').textContent, /Today · updates hourly/); // Latest is selected by default.
  const hits = byClass(app.node('daily-counts'), 'rect', 'activity-hit');
  assert.equal(hits.length, 30);
  hits[29 - 4].listeners.click();
  const panel = app.node('day-detail');
  const stats = panel.all('dd').map(dd => dd.textContent);
  assert.deepEqual(stats, ['36+13', '30+9', '9', '40+13']);
  assert.match(panel.textContent, /previous recorded snapshot/);
  hits[29 - 5].listeners.click();
  assert.match(app.node('day-detail').textContent, /No snapshot was recorded this day/);
  assert.equal(app.node('day-detail').all('dd').length, 0);
});

test('hovering shows a tooltip and day navigation stays within the range', async () => {
  const app = await boot(payload({daily: [{day: day(1), active_30d: 5}, {day: day(0), active_30d: 7}]}));
  const hits = byClass(app.node('daily-counts'), 'rect', 'activity-hit');
  hits[28].listeners.mouseenter();
  const tooltip = byClass(app.node('daily-counts'), 'div', 'chart-tooltip')[0];
  assert.match(tooltip.textContent, /5active/);
  hits[29].listeners.mouseenter();
  assert.match(tooltip.textContent, /7active · \+2/);
  const next = app.node('day-detail').all('button')[1];
  next.listeners.click(); // Already on the latest day.
  assert.match(app.node('day-detail').textContent, /Today/);
  app.node('day-detail').all('button')[0].listeners.click();
  assert.match(app.node('day-detail').textContent, new RegExp(day(1)));
});

test('range buttons rescale the window without dropping the stored history', async () => {
  const app = await boot(payload({daily: [{day: day(0), active_30d: 7}, {day: day(20), active_30d: 3}, {day: day(60), active_30d: 1}]}));
  assert.match(app.node('daily-counts').textContent, /2 of 30 days recorded/);
  app.node('activity-range').children[0].listeners.click();
  assert.match(app.node('daily-counts').textContent, /1 of 7 days recorded/);
  assert.equal(app.node('activity-range').children[0].attributes['aria-pressed'], 'true');
  app.node('activity-range').children[2].listeners.click();
  assert.match(app.node('daily-counts').textContent, /3 of 90 days recorded/);
});

test('metrics compare with the snapshot from a week ago only when one exists', async () => {
  const app = await boot(payload({daily: [{day: day(8), active_30d: 3, active_7d: 2, total: 6}, {day: day(0), active_30d: 7, active_7d: 7, total: 9}]}));
  const deltas = byClass(app.node('metrics'), 'span', 'delta').map(el => el.textContent);
  assert.deepEqual(deltas, ['+3 vs. 7 days ago', '+5 vs. 7 days ago', '+4 vs. 7 days ago']);
  const fresh = await boot(payload({daily: [{day: day(2), active_30d: 3, active_7d: 2, total: 6}]}));
  assert.equal(byClass(fresh.node('metrics'), 'span', 'delta').length, 0);
});

test('snapshots missing newer fields render as unknown rather than zero', async () => {
  const app = await boot(payload({daily: [{day: day(0), active_30d: 7}]}));
  assert.deepEqual(app.node('day-detail').all('dd').map(dd => dd.textContent), ['7', '—', '—', '—']);
  assert.match(app.node('daily-counts').all('tbody')[0].textContent, /7———/);
});

test('locations group by country, expand to cities, and link to exact device locations', async () => {
  const app = await boot(payload({counts: {...payload().counts, active_30d: 20}, location_counts: {'Valdepenas, ES': 12, 'Madrid, ES': 1, 'Washington, US': 5, Unknown: 2}}));
  const list = app.node('location-counts').children[0];
  const [spain, cities, usa, unknown] = list.children;
  assert.equal(spain.tag, 'button');
  assert.equal(spain.attributes['aria-expanded'], 'true'); // The largest multi-city country starts open.
  assert.match(spain.textContent, /2 cities›13 · 65%/);
  const labels = spain.children[0].children;
  assert.equal(labels.at(-2).className, 'bar-sublabel');
  assert.equal(labels.at(-1).className, 'location-toggle');
  assert.equal(labels.at(-1).attributes['aria-hidden'], 'true');
  assert.equal(byClass(spain, 'span', 'country-flag')[0].textContent, '🇪🇸');
  assert.equal(byClass(spain, 'span', 'country-flag')[0].attributes['aria-hidden'], 'true');
  assert.equal(byClass(usa, 'span', 'country-flag')[0].textContent, '🇺🇸');
  assert.equal(byClass(usa, 'span', 'location-toggle').length, 0);
  assert.equal(byClass(unknown, 'span', 'country-flag').length, 0);
  assert.deepEqual(cities.children.map(row => row.href), ['/admin/devices?location=Valdepenas%2C%20ES', '/admin/devices?location=Madrid%2C%20ES']);
  assert.equal(usa.href, '/admin/devices?location=Washington%2C%20US');
  assert.equal(unknown.tag, 'div');
  spain.listeners.click();
  assert.equal(app.node('location-counts').children[0].children.length, 3);
});

test('the automatic limit counts location links, including the country-only bucket', async () => {
  const cities = Object.fromEntries(Array.from({length: 100}, (_, i) => [`City ${i}, US`, 2]));
  const app = await boot(payload({breakdowns: {
    30: {feature_denominator: 200, location_counts: cities},
    90: {feature_denominator: 203, location_counts: {...cities, US: 3}},
  }}));
  const root = app.node('location-counts');
  const select = index => app.node('locations-range').children[index].listeners.click();
  assert.equal(root.all('a').length, 100);
  select(2);
  const [us] = root.all('button');
  assert.equal(us.type, 'button');
  assert.equal(us.attributes['aria-expanded'], 'false');
  assert.match(us.textContent, /101 locations›203 · 100%/);
  assert.equal(root.all('a').length, 0);
  select(1);
  assert.equal(root.all('a').length, 100);
  select(2);
  root.all('button')[0].listeners.click();
  const links = root.all('a');
  assert.equal(links.length, 101);
  assert.equal(links[0].href, '/admin/devices?location=US');
  assert.match(links[0].textContent, /\(other\)3/);
  assert.deepEqual(links.slice(1).map(row => row.href).sort(),
    Object.keys(cities).map(label => '/admin/devices?location=' + encodeURIComponent(label)).sort());
  select(1);
  select(2);
  assert.equal(root.all('a').length, 101);
  root.all('button')[0].listeners.click();
  select(1);
  assert.equal(root.all('a').length, 0);
});

test('refresh distinguishes automatic expansion from a manual choice in another country', async () => {
  const snapshot = n => payload({counts: {...payload().counts, active_30d: n + 2}, location_counts: {
    ...Object.fromEntries(Array.from({length: n}, (_, i) => [`City ${i}, US`, 1])),
    'Toronto, CA': 1, 'Ottawa, CA': 1,
  }});
  const initial = snapshot(3);
  initial.location_counts['Toronto, CA'] = 3;
  initial.counts.active_30d = 7;
  const app = await boot(initial);
  const root = app.node('location-counts');
  const expanded = () => root.all('button').map(row => row.attributes['aria-expanded']);
  assert.deepEqual(root.all('a').map(row => row.textContent), ['Toronto3', 'Ottawa1']);
  app.respond(snapshot(3));
  await app.refresh();
  assert.deepEqual(expanded(), ['true', 'false']);
  root.all('button')[1].listeners.click();
  assert.deepEqual(expanded(), ['true', 'true']);
  app.respond(new Error('offline'));
  await app.refresh();
  assert.match(app.node('overview-status').textContent, /offline/);
  assert.equal(root.all('a').length, 5);
  app.respond(snapshot(101));
  await app.refresh();
  assert.deepEqual(expanded(), ['false', 'true']);
  assert.deepEqual(root.all('a').map(row => row.textContent), ['Ottawa1', 'Toronto1']);
  root.all('button')[0].listeners.click();
  app.respond(snapshot(102));
  await app.refresh();
  assert.deepEqual(expanded(), ['true', 'true']);
  assert.equal(root.all('a').length, 104);
  assert.ok(root.all('a').some(row => row.href === '/admin/devices?location=City%20101%2C%20US'));
});

test('country toggles keep the button, other open cities and following rows in place', async () => {
  const location_counts = {CA: 2, 'Montréal, QC, CA': 3, 'Paris, FR': 1};
  for (let i = 0; i < 1000; i++) location_counts[`City ${i}, US`] = 1;
  const app = await boot(payload({location_counts, counts: {...payload().counts, active_30d: 1006}}));
  const root = app.node('location-counts');
  const [list] = root.children;
  assert.equal(list.children[0].attributes['aria-expanded'], 'false');
  list.children[0].listeners.click();
  const [us, cities, canada, france] = list.children;
  const original = [...cities.children];
  assert.equal(original.length, 1000);
  assert.equal(canada.type, 'button');
  assert.equal(canada.attributes['aria-expanded'], 'false');
  let focusCalls = 0;
  canada.focus = () => focusCalls++;
  for (let i = 0; i < 10; i++) {
    canada.listeners.click();
    const open = i % 2 === 0;
    assert.ok(root.children[0] === list);
    assert.equal(list.children[0], us);
    assert.equal(list.children[1], cities);
    assert.ok(original.length === cities.children.length && original.every((row, index) => row === cities.children[index]));
    assert.equal(list.children[2], canada);
    assert.equal(list.children.at(-1), france);
    assert.equal(list.children.length, open ? 5 : 4);
    assert.equal(us.attributes['aria-expanded'], 'true');
    assert.equal(canada.attributes['aria-expanded'], String(open));
    assert.equal(focusCalls, i + 1);
    if (open) {
      const [montreal, other] = list.children[3].children;
      assert.equal(montreal.href, '/admin/devices?location=Montr%C3%A9al%2C%20QC%2C%20CA');
      assert.equal(montreal.children[1].textContent, '3');
      assert.equal(byClass(montreal, 'span', 'bar-fill')[0].style.width, '0.3%');
      assert.equal(other.href, '/admin/devices?location=CA');
      assert.match(other.textContent, /\(other\)2/);
    }
  }
  assert.equal(app.calls.length, 1);
});

test('equivalent ranges keep live cities and country controls while updating the selected window', async () => {
  const counts = {'Toronto, CA': 2, CA: 1};
  for (let i = 0; i < 1000; i++) counts[`City ${i}, US`] = 1;
  const days = [7, 30, 90, 'all'];
  const snapshot = () => payload({breakdowns: Object.fromEntries(days.map(day =>
    [day, {feature_denominator: 1003, location_counts: {...counts}}]))});
  const app = await boot(snapshot());
  const root = app.node('location-counts');
  const range = app.node('locations-range');
  const [list] = root.children;
  assert.equal(list.children[0].attributes['aria-expanded'], 'false');
  list.children[0].listeners.click();
  const [us, cities, canada] = list.children;
  const original = [...cities.children];
  assert.equal(original.length, 1000);
  for (let i = 0; i < 10; i++) {
    const index = i % days.length;
    range.children[index].listeners.click();
    assert.deepEqual(range.children.map(button => button.attributes['aria-pressed']), days.map((_, j) => String(j === index)));
    const description = app.node('locations-description').textContent;
    assert.ok(description.includes(index === 3 ? 'All installations' : `last ${days[index]} days`));
    assert.ok(root.children[0] === list && list.children[0] === us && list.children[2] === canada);
    assert.ok(list.children[1] === cities && original.every((row, j) => row === cities.children[j]));
  }
  assert.equal(app.calls.length, 1);
  us.listeners.click();
  canada.listeners.click();
  range.children[3].listeners.click();
  app.respond(snapshot());
  await app.refresh();
  assert.ok(root.children[0] === list);
  assert.deepEqual(root.all('a').map(row => row.href), ['/admin/devices?location=Toronto%2C%20CA', '/admin/devices?location=CA']);
  canada.listeners.click();
  assert.equal(root.all('a').length, 0);
  us.listeners.click();
  assert.equal(root.all('a').length, 1000);
});

test('small ranges invalidate rows on denominator, count, label and language changes', async t => {
  const breakdown = (total, counts) => ({feature_denominator: total, location_counts: counts});
  const data = payload({breakdowns: {
    30: breakdown(4, {'Boston, US': 3, 'Dallas, US': 1}),
    7: breakdown(8, {'Boston, US': 3, 'Dallas, US': 1}),
    90: breakdown(8, {'Boston, US': 1, 'Dallas, US': 3}),
    all: breakdown(8, {'Austin, US': 1, 'Dallas, US': 3}),
  }});
  const app = await boot(data);
  const root = app.node('location-counts');
  const select = index => app.node('locations-range').children[index].listeners.click();
  select(0);
  assert.equal(root.all('button')[0].children[1].textContent, '4 · 50%');
  select(2);
  assert.deepEqual(root.all('a').map(row => row.textContent), ['Dallas3', 'Boston1']);
  select(3);
  assert.equal(root.all('a')[1].href, '/admin/devices?location=Austin%2C%20US');
  const [list] = root.children;
  select(3);
  assert.equal(root.children[0], list);
  t.mock.getter(I18n, 'language', () => 'fr');
  select(3);
  assert.notEqual(root.children[0], list);
});

test('tied city labels with equivalent collation preserve the selected range’s input order', async () => {
  const first = 'Café, FR', second = 'Cafe\u0301, FR';
  const app = await boot(payload({breakdowns: {
    30: {feature_denominator: 2, location_counts: {[first]: 1, [second]: 1}},
    7: {feature_denominator: 2, location_counts: {[second]: 1, [first]: 1}},
  }}));
  const links = () => app.node('location-counts').all('a').map(row => row.href);
  const before = links();
  assert.equal(before.length, 2);
  app.node('locations-range').children[0].listeners.click();
  assert.deepEqual(links(), before.reverse());
});

test('country choices survive range changes and refresh with new city data and scale', async () => {
  const app = await boot(payload({breakdowns: {
    30: {feature_denominator: 7, location_counts: {'Boston, US': 3, 'Dallas, US': 2, 'Toronto, CA': 1, CA: 1}},
    7: {feature_denominator: 2, location_counts: {'Toronto, CA': 2}},
  }}));
  const root = app.node('location-counts');
  const range = app.node('locations-range');
  const [us, canada] = root.all('button');
  canada.listeners.click();
  us.listeners.click();
  range.children[0].listeners.click();
  assert.equal(root.all('a')[0].href, '/admin/devices?location=Toronto%2C%20CA');
  assert.equal(root.all('button').length, 0);
  range.children[1].listeners.click();
  assert.deepEqual(root.all('button').map(row => row.attributes['aria-expanded']), ['false', 'true']);
  assert.equal(app.calls.length, 1);

  app.respond(payload({breakdowns: {30: {feature_denominator: 10,
    location_counts: {'Ottawa, CA': 6, 'Vancouver, CA': 2, 'Boston, US': 1, 'Dallas, US': 1}}}}));
  await app.refresh();
  const [updated, cities, second] = root.children[0].children;
  assert.equal(updated.attributes['aria-expanded'], 'true');
  assert.equal(second.attributes['aria-expanded'], 'false');
  assert.equal(updated.children[1].textContent, '8 · 80%');
  assert.equal(cities.children[0].href, '/admin/devices?location=Ottawa%2C%20CA');
  updated.listeners.click();
  assert.equal(root.all('a').length, 0);
  updated.listeners.click();
  assert.deepEqual(root.all('a').map(row => row.textContent), ['Ottawa6', 'Vancouver2']);
  assert.equal(byClass(root.all('a')[0], 'span', 'bar-fill')[0].style.width, '75%');
});

test('country-only location codes render country flag emoji, link to country location filter, and omit city sublabel', async () => {
  const app = await boot(payload({counts: {...payload().counts, active_30d: 5}, location_counts: {'FR': 5}}));
  const list = app.node('location-counts').children[0];
  const [france] = list.children;
  assert.equal(france.tag, 'a');
  assert.equal(france.href, '/admin/devices?location=FR');
  assert.equal(byClass(france, 'span', 'country-flag')[0].textContent, '🇫🇷');
  assert.equal(byClass(france, 'span', 'bar-sublabel').length, 0);
});

test('mixed country-only and city reports expand, include country-only rows, and preserve all clocks in exact location links', async () => {
  const app = await boot(payload({counts: {...payload().counts, active_30d: 8}, location_counts: {'FR': 5, 'Paris, FR': 3}}));
  const list = app.node('location-counts').children[0];
  const [france, cities] = list.children;
  assert.equal(france.tag, 'button');
  assert.equal(france.attributes['aria-expanded'], 'true');
  assert.match(france.textContent, /2 locations›8 · 100%/);
  assert.equal(cities.children.length, 2);
  const [other, paris] = cities.children;
  assert.equal(other.href, '/admin/devices?location=FR');
  assert.match(other.textContent, /France \(other\)5/);
  assert.equal(paris.href, '/admin/devices?location=Paris%2C%20FR');
  assert.match(paris.textContent, /Paris3/);
});

test('feature and location ranges filter independently, preserve selection on refresh, and use matching denominators', async () => {
  const breakdown = (total, enabled, locations) => ({feature_denominator: total,
    feature_counts: {weather_enabled: {enabled, known: total, unknown: 0}}, location_counts: locations});
  const data = payload({breakdowns: {
    7: breakdown(2, 1, {'Portland, OR, US': 2}),
    30: breakdown(4, 3, {'Portland, OR, US': 2, 'Portland, ME, US': 2}),
    90: breakdown(5, 4, {'Chicago, IL, US': 5}),
    all: breakdown(8, 6, {'San Francisco, CA, US': 6, Unknown: 2}),
  }});
  const app = await boot(data);
  const selected = id => app.node(id).children.map(button => button.attributes['aria-pressed']);
  assert.deepEqual(selected('features-range'), ['false', 'true', 'false', 'false']);
  assert.match(app.node('feature-counts').textContent, /75% · 3/);
  assert.match(app.node('location-counts').textContent, /4 · 100%/);
  const cities = byClass(app.node('location-counts'), 'div', 'city-list')[0];
  assert.deepEqual(cities.children.map(row => row.children[0].textContent), ['Portland, ME', 'Portland, OR']);
  assert.equal(cities.children[0].href, '/admin/devices?location=Portland%2C%20ME%2C%20US');

  app.node('features-range').children[0].listeners.click();
  assert.match(app.node('feature-counts').textContent, /50% · 1/);
  assert.match(app.node('features-description').textContent, /last 7 days/);
  assert.match(app.node('location-counts').textContent, /4 · 100%/);
  app.node('locations-range').children[2].listeners.click();
  assert.match(app.node('location-counts').textContent, /Chicago, IL5 · 100%/);
  assert.match(app.node('locations-description').textContent, /last 90 days/);
  assert.match(app.node('feature-counts').textContent, /50% · 1/);
  app.node('locations-range').children[3].listeners.click();
  assert.match(app.node('location-counts').textContent, /San Francisco, CA6 · 75%/);
  assert.match(app.node('locations-description').textContent, /All installations.*cleared after 90 days/);
  assert.equal(app.calls.length, 1); // Filtering reuses one consistent server snapshot.
  await app.refresh();
  assert.deepEqual(selected('features-range'), ['true', 'false', 'false', 'false']);
  assert.deepEqual(selected('locations-range'), ['false', 'false', 'false', 'true']);
  assert.match(app.node('feature-counts').textContent, /50% · 1/);
  app.node('features-range').children[3].listeners.click();
  assert.match(app.node('feature-counts').textContent, /75% · 6/);
  assert.match(app.node('features-description').textContent, /all installations.*cleared after 90 days/);
});

test('empty selected windows show an empty state and can switch back to populated data', async () => {
  const data = payload({breakdowns: {7: {feature_denominator: 0, feature_counts: {}, location_counts: {}}, 30: payload()}});
  const app = await boot(data);
  app.node('features-range').children[0].listeners.click();
  app.node('locations-range').children[0].listeners.click();
  assert.match(app.node('feature-counts').textContent, /No clocks in this time range/);
  assert.match(app.node('location-counts').textContent, /No location reports/);
  app.node('features-range').children[1].listeners.click();
  app.node('locations-range').children[1].listeners.click();
  assert.match(app.node('feature-counts').textContent, /29% · 2/);
  assert.match(app.node('location-counts').textContent, /Washington/);
});

test('failed refresh retains previous counts and allows recovery', async () => {
  const app = await boot(payload());
  const before = app.node('metrics').textContent;
  app.respond(new Error('Network unavailable'));
  await app.refresh();
  assert.equal(app.node('metrics').textContent, before);
  assert.match(app.node('overview-status').textContent, /Network unavailable/);
  assert.equal(app.node('refresh').disabled, false);
  assert.equal(app.node('overview-content').attributes['aria-busy'], 'false');
  app.respond(payload());
  await app.refresh();
  assert.equal(app.node('overview-status').textContent, '');
});

test('initial failure leaves cleanup unavailable and retry restores the dashboard', async () => {
  const app = await boot(new Error('Service unavailable'));
  assert.doesNotMatch(app.node('updated-at').textContent, /Updated/);
  assert.match(app.node('overview-status').textContent, /Use Refresh/);
  assert.equal(app.node('cleanup').disabled, true);
  app.respond(payload());
  await app.refresh();
  assert.equal(app.node('cleanup').disabled, false);
  assert.match(app.node('updated-at').textContent, /Updated/);
});

test('capacity warning survives the redesign and arbitrary location labels remain text', async () => {
  const name = '<img src=x onerror=alert(1)>';
  const app = await boot(payload({capacity: {ceiling: 10, warning: true}, location_counts: {[name]: 7}}));
  assert.match(app.node('capacity-summary').textContent, /Registration capacity is running low/);
  assert.ok(app.node('location-counts').textContent.includes(name));
  assert.equal(app.node('location-counts').all('img').length, 0);
});

function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => {resolve = yes; reject = no;});
  return {promise, resolve, reject};
}

test('refresh and cleanup are serialized and post-cleanup totals come from a fresh GET', async () => {
  const app = await boot(payload());
  const before = deferred();
  app.respond(before.promise);
  const refreshing = app.refresh();
  assert.equal(app.node('cleanup').disabled, true);
  await app.cleanup(); // Also guard queued clicks, not just the disabled UI.
  assert.equal(app.calls.filter(([url]) => url.endsWith('/cleanup')).length, 0);
  before.resolve(payload());
  await refreshing;
  assert.equal(app.node('cleanup').disabled, false);

  const deletion = deferred(), after = deferred();
  app.respond(url => url.endsWith('/cleanup') ? deletion.promise : after.promise);
  const cleaning = app.cleanup();
  const callsBeforeRefresh = app.calls.length;
  assert.equal(app.node('refresh').disabled, true);
  await app.refresh();
  await app.cleanup();
  assert.equal(app.calls.length, callsBeforeRefresh);
  deletion.resolve({removed: 2});
  await settle();
  assert.equal(app.calls.at(-1)[0], '/admin/api/overview');
  assert.equal(app.calls.at(-1)[2], 'GET');
  assert.equal(app.node('cleanup').disabled, true);
  assert.equal(app.node('refresh').disabled, true);
  after.resolve(payload({counts: {...payload().counts, total: 7}}));
  await cleaning;
  assert.match(app.node('cleanup-result').textContent, /Removed 2 abandoned registrations/);
  assert.equal(app.node('metrics').children[0].all('strong')[0].textContent, '7');
  assert.match(app.node('capacity-summary').textContent, /7 stored/);
  assert.equal(app.node('cleanup').disabled, false);
  assert.equal(app.node('refresh').disabled, false);
});

test('cleanup errors release the controls; failed post-cleanup refresh requires a successful retry', async () => {
  const app = await boot(payload());
  app.respond(new Error('Cleanup unavailable'));
  await app.cleanup();
  assert.match(app.node('cleanup-result').textContent, /Cleanup unavailable/);
  assert.equal(app.node('cleanup').disabled, false);
  assert.equal(app.node('refresh').disabled, false);

  app.respond(url => {
    if (url.endsWith('/cleanup')) return {removed: 2};
    throw new Error('Refresh unavailable');
  });
  await app.cleanup();
  assert.match(app.node('cleanup-result').textContent, /Removed 2/);
  assert.match(app.node('overview-status').textContent, /Refresh unavailable/);
  assert.equal(app.node('cleanup').disabled, true);
  assert.equal(app.node('refresh').disabled, false);
  app.respond(payload({counts: {...payload().counts, total: 7}}));
  await app.refresh();
  assert.equal(app.node('cleanup').disabled, false);
  assert.equal(app.node('metrics').children[0].all('strong')[0].textContent, '7');
});

const versionRows = app => app.node('version-counts').children[0].children[1].children;
const badgeOf = row => row.children.find(el => el.className?.startsWith('version-badge'));

test('newest reported firmware stays highlighted whether it is rare or the majority', async () => {
  for (const counts of [{'0.2.9': 5, '0.2.11': 2}, {'0.2.9': 2, '0.2.11': 5}, {'0.2.11': 7}]) {
    const app = await boot(payload({version_counts: counts}));
    for (const row of versionRows(app)) {
      const newest = row.children[1].text === '0.2.11';
      assert.equal(badgeOf(row)?.textContent === 'Newest reported', newest);
      assert.equal(row.children[0].style.backgroundColor === 'var(--series-1)', newest);
      assert.equal(row.href, `/admin/devices?q=${row.children[1].text}`);
    }
  }
});

test('firmware emphasis compares major and minor versions, and ignores unknown labels', async () => {
  const app = await boot(payload({version_counts: {'0.99.99': 1, '1.9.99': 1, '1.10.0': 1, Unknown: 4}}));
  const rows = versionRows(app);
  const newest = rows.filter(row => badgeOf(row)?.textContent === 'Newest reported');
  assert.equal(newest.length, 1);
  assert.equal(newest[0].children[1].text, '1.10.0');
  const unknown = rows.find(row => row.children[1].text === 'Unknown');
  assert.equal(badgeOf(unknown)?.textContent, 'Most common');
  assert.equal(unknown.href, undefined); // Only real versions link to the device search.
});
