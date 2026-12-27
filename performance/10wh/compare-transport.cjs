// Run from each source tree. Only the production scripts and their fake timers run.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');

function harness(test, names) {
  const dir = path.resolve('tests');
  const source = fs.readFileSync(path.join(dir, 'test_' + test + '.cjs'), 'utf8');
  const end = source.indexOf("\ntest('");
  assert(end > 0, 'Missing standalone test harness');
  return Function('require', '__dirname', source.slice(0, end) + '\nreturn {' + names + '}')(require, dir);
}

async function frameRead(latency, loss) {
  const {display, frame, drop} = harness('live_frame_recovery', 'display, frame, drop');
  const d = display();
  const start = loss === 'cold' ? 0 : latency + 250;
  if (start) {
    await d.reply(frame(), latency);
    d.next(250);
  }
  if (loss !== 'healthy') {
    await d.reply(loss === 'header' ? drop() : {
      ...frame(2), arrayBuffer: async () => { throw drop(); }
    }, latency);
    const [timer] = d.timers.values();
    d.next(timer.at - start - latency);
  }
  await d.reply(frame(2), latency);
  assert.equal(d.paints.at(-1)[1], 2);
  return [d.paints.at(-1)[0] - start, d.reads.length];
}

async function modeRead(latency, loss) {
  const {boot, reply} = harness('mode_polling', 'boot, reply');
  let count = 0;
  const {ctx, nodes, advance, calls} = boot(async () => {
    const fail = count++ === 0;
    await Promise.resolve(); // Let the initial synchronous boot return the timer API.
    await new Promise(resolve => ctx.setTimeout(resolve, latency));
    if (fail && loss === 'header') throw new TypeError('network');
    if (fail && loss === 'body') {
      return {ok: true, json: async () => { throw new TypeError('network'); }};
    }
    return reply({state: 'GLUCOSE', locked: true, weather: true});
  });
  let at = 0;
  while (!nodes['current-mode']?.textContent && at < 8000) {
    await advance(10);
    at += 10;
  }
  assert.equal(nodes['display-next-btn'].disabled, true);
  return [at, calls.length];
}

(async () => {
  console.log('read,latency_ms,loss,ready_ms,total_GETs_including_warmup');
  for (const [name, read] of [['frame', frameRead], ['mode', modeRead]]) {
    for (const latency of [30, 50, 300, 600]) {
      for (const loss of ['healthy', 'header', 'body', 'cold']) {
        if (name === 'mode' && loss === 'cold') continue;
        console.log([name, latency, loss, ...await read(latency, loss)].join(','));
      }
    }
  }
})();
