"""Time a visible reading after 45 tab-return offsets per simulated network condition.

Run from the repository root with Node and the #239 and #313 commits available.
"""
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile


def replay(revision, script):
    print(revision, flush=True)
    with tempfile.TemporaryDirectory() as checkout:
        files = ['data/www', 'web/i18n', 'tests/i18n_harness.cjs', 'tests/test_dashboard_polling.py']
        archive = subprocess.check_output(['git', 'archive', revision, *files])
        subprocess.run(['tar', '-xf', '-'], input=archive, cwd=checkout, check=True)
        harness = runpy.run_path(str(Path(checkout) / files[-1]))['HARNESS']
        script = script.replace('/* harness */', harness)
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


LOSS_SCRIPT = r"""
async function one(phase, rtt, losses) {
  /* harness */
  const api = '/api/status';
  load('display.html');
  await answer(api, status(1));
  await advance(100);
  document.hidden = true;
  events.visibilitychange();
  await advance(59900 + phase);
  assert.equal(pending(api).length, 0);

  const start = now;
  let first, count = 0;
  document.hidden = false;
  events.visibilitychange();
  // Keep periodic polls on their original five-second grid. Time out after
  // two missed replies plus one more heartbeat and its response.
  const end = start + 12500;
  while (now < end) {
    assert.ok(pending(api).length <= 1);
    for (const req of pending(api)) {
      if (req.sent) continue;
      req.sent = true;
      const drop = ++count <= losses;
      context.setTimeout(() => {
        if (drop) req.fail(new TypeError('network'));
        else req.reply({...status(3), glucose: 123});
      }, rtt);
    }
    const next = Math.min(end, ...Array.from(timers.values(), t => t.at));
    await advance(next - now);
    if (first === undefined && value() === '123') first = now - start;
  }
  assert.ok(Number.isFinite(first));
  if (!losses) assert.equal(first, rtt);
  return {first, count};
}

(async () => {
  for (const rtt of [20, 50, 100, 300]) {
    for (const losses of [0, 1, 2]) {
      const waits = [];
      let reads = 0;
      for (let phase = 0; phase < 5000; phase += 100) {
        const {first, count} = await one(phase, rtt, losses);
        waits.push(first);
        reads += count;
      }
      waits.sort((a, b) => a - b);
      console.log({rtt, losses, p50: (waits[24] + waits[25]) / 2, p95: waits[47], reads});
    }
  }
})().catch(e => {console.error(e); process.exit(1)});
"""


if __name__ == '__main__':
    losses = sys.argv[1:2] == ['--losses']
    revisions = sys.argv[2:] if losses else sys.argv[1:]
    if losses and not revisions:
        raise SystemExit('Pass one or more dashboard revisions after --losses')
    for revision in revisions or ['46d90459', 'e74245e3']:
        replay(revision, LOSS_SCRIPT if losses else SCRIPT)
