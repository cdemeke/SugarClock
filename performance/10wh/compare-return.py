"""Time a visible reading after 45 tab-return offsets per simulated network condition.

Run from the repository root with Node and the #239 and #313 commits available.
"""
from pathlib import Path
import runpy
import subprocess
import tempfile


def replay(revision):
    print(revision, flush=True)
    with tempfile.TemporaryDirectory() as checkout:
        files = ['data/www', 'web/i18n', 'tests/i18n_harness.cjs', 'tests/test_dashboard_polling.py']
        archive = subprocess.check_output(['git', 'archive', revision, *files])
        subprocess.run(['tar', '-xf', '-'], input=archive, cwd=checkout, check=True)
        harness = runpy.run_path(str(Path(checkout) / files[-1]))['HARNESS']
        script = SCRIPT.replace('/* harness */', harness)
        subprocess.run(['node'], input=script, text=True, check=True, cwd=checkout)


SCRIPT = r"""
async function one(phase, rtt, old, sleep, body) {
  /* harness */
  const reads = () => requests.filter(req => req.url === '/api/status');
  const buttons = [{}, {}];
  document.querySelectorAll = q => q === '.display-nav-btn' ? buttons : [];
  function hide(hidden) {
    document.hidden = hidden;
    events.visibilitychange();
  }

  const fetch = context.fetch;
  let first, late, text = '';
  Object.defineProperty(document.getElementById('glucose-value'), 'textContent', {
    get: () => text,
    set(v) {
      text = v;
      if (v === '3.5' && first === undefined) first = now;
    }
  });
  context.fetch = (url, options = {}) => {
    const promise = fetch(url, options);
    const req = requests.at(-1);
    if (url === '/api/status') {
      const index = reads().length;
      const data = index <= 2 ? status(10) :
        {...status(1), glucose: 63, use_mmol: true, glucose_display_locked: true};
      if (index !== 2 || old !== Infinity) {
        context.setTimeout(() => req.reply(data), index === 2 ? old : rtt);
      } else if (body) {
        req.respond({ok: true, status: 200, json: () => new Promise(resolve => late = resolve)});
      }
    } else req.reply({use_mmol: false});
    return promise;
  };

  load('display.html');
  await advance(5020);
  hide(true);
  await advance(phase - 20);
  // Simulate a background tab whose timers did not run during sleep.
  if (sleep) {
    now += sleep;
    for (const timer of timers.values()) timer.at += sleep;
  }
  const start = now;
  hide(false);
  await settle();
  if (sleep) assert.equal(value(), '---');
  await advance(4900 - phase);
  if (body) {
    late(status(10));
    await settle();
  }
  assert.equal(value(), '3.5');
  assert.ok(buttons.every(b => b.disabled));
  assert.equal(reads().length, 3);
  assert.ok(Number.isFinite(first) && first >= start);
  return first - start;
}

(async () => {
  for (const [rtt, old, sleep, body] of [
    [50, Infinity, 0, false], [150, Infinity, 600000, true], [50, 3000, 0, false],
    [50, 50, 0, false], [300, 300, 0, false]
  ]) {
    const values = [];
    for (let phase = 25; phase < 4500; phase += 100) {
      values.push(await one(phase, rtt, old, sleep, body));
    }
    values.sort((a, b) => a - b);
    console.log({rtt, old, sleep, body, p50: values[22], p95: values[42], max: values[44]});
  }
})().catch(e => {console.error(e); process.exit(1)});
"""


if __name__ == '__main__':
    for revision in ['46d90459', 'e74245e3']:
        replay(revision)
