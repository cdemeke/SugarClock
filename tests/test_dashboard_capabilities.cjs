// Run the real page with independent, manually delivered status and config replies.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {test} = require('node:test');
const html = fs.readFileSync('data/www/display.html', 'utf8');
const page = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].pop()[1];
const keys = [...html.matchAll(/<a\b[^>]*data-capability="(\w+)"/g)].map(m => m[1]);
const settle = () => new Promise(resolve => setImmediate(resolve));
const reading = {valid:true, glucose:130, delta:18, data_age_sec:4};

function dashboard() {
    const requests = [], nodes = {};
    let now = 0, wall = 0;
    const timers = new Map();
    function advance(ms, wallMs=ms) {
        now += ms;
        wall += wallMs;
        for (const [fn,at] of timers) if (at <= now) {
            timers.delete(fn);
            fn();
        }
    }
    const cards = keys.map(capability => ({dataset:{capability}, hidden:true}));
    const weather = {textContent:'Edit weather settings'};
    const node = id => nodes[id] ||= {style:{}};
    node('capability-section').hidden = true;
    const document = {
        documentElement:{getAttribute(){}}, getElementById:node, addEventListener(){},
        querySelectorAll:q => q === '[data-capability]' ? cards : [],
        querySelector:q => q === '[data-capability="weather_enabled"] small span' ? weather : {}
    };
    const context = vm.createContext({
        document, I18n:require('./i18n_harness.cjs'), startLiveDisplay:()=>({}),
        AbortController, performance:{now:()=>now}, Date:{now:()=>wall}, setInterval(){},
        setTimeout(fn,ms){timers.set(fn,now+ms); return fn;}, clearTimeout:fn=>timers.delete(fn),
        fetch:(url, options={}) => new Promise((resolve, reject) => {
            requests.push({url, options, reject, resolve,
                reply:data => resolve({ok:true, status:200, json:async()=>data})});
        })
    });
    vm.runInContext(fs.readFileSync('data/www/glucose-format.js','utf8'),context);
    vm.runInContext(page,context);
    const config = requests.find(r => r.url === '/api/config');
    const status = requests.find(r => r.url === '/api/status');
    function checkConfig({url,options}) {
        assert.equal(url, '/api/config');
        assert.equal(options.method || 'GET', 'GET');
        assert.equal(options.headers['X-SugarClock-Config'], 'capabilities-v1');
        assert.equal(options.cache, 'no-store');
        assert.equal(options.mode, 'same-origin');
        assert.equal(options.redirect, 'error');
    }
    checkConfig(config);
    assert.equal(status.options.headers?.['X-SugarClock-Config'], undefined);
    let retried = false;
    async function drop() {
        config.reject(new TypeError('disconnected'));
        return retry();
    }
    async function retry() {
        await settle();
        assert.equal(requests.length, 3);
        checkConfig(requests[2]);
        retried = true;
        return requests[2];
    }
    function check(enabled, unit, warning=false) {
        assert.equal(requests.length, retried ? 3 : 2);
        assert.deepEqual(cards.filter(c => !c.hidden).map(c => c.dataset.capability), enabled);
        assert.equal(node('capability-section').hidden, enabled.length === 0);
        assert.equal(weather.textContent, warning ? 'API key needed' : 'Edit weather settings');
        assert.equal(node('unit-label').textContent, unit);
        assert.equal(node('glucose-value').textContent, {'--':'---','mg/dL':'130','mmol/L':'7.2'}[unit]);
    }
    return {config, status, check, drop, retry, advance, document, node, requests, timers, change:context.changeDisplay};
}

test('late compact config preserves status units and the missing weather key warning', async () => {
    const {config,status,check} = dashboard();
    status.reply({...reading,use_mmol:false});
    await settle();
    check([], 'mg/dL');
    config.reply({use_mmol:true, weather_enabled:true, has_weather_api_key:false});
    await settle();
    check(['weather_enabled'], 'mg/dL', true);
});

test('legacy full config supplies missing units in either arrival order', async () => {
    assert.equal(keys.length, 9);
    for (const retry of [false,true]) for (const configFirst of [true,false]) {
        const d = dashboard();
        const {status,check} = d;
        const config = retry ? await d.drop() : d.config;
        const full = {use_mmol:true, has_weather_api_key:true, brightness:120};
        keys.forEach(key => full[key] = key !== 'timer_enabled');
        if (configFirst) config.reply(full);
        else status.reply(reading);
        await settle();
        if (configFirst) status.reply(reading);
        else {check([], '--'); config.reply(full);}
        await settle();
        check(keys.filter(key => key !== 'timer_enabled'), 'mmol/L');
    }
});

test('empty, aborted, denied or broken config never prompts another request', async () => {
    for (const deliver of [
        r => r.reply({use_mmol:false, has_weather_api_key:false}),
        r => r.reject(new DOMException('cancelled','AbortError')),
        r => r.reply(null),
        r => r.reply({weather_enabled:'false',use_mmol:'true'}),
        r => r.resolve({ok:false, status:403}),
        r => r.resolve({ok:false, status:503}),
        r => r.resolve({ok:true, status:200, json:async()=>{throw new DOMException('cancelled','AbortError');}}),
        r => r.resolve({ok:true, status:200, json:async()=>JSON.parse('{')})
    ]) {
        const {config,status,check,advance} = dashboard();
        deliver(config);
        await settle();
        status.reply({...reading,use_mmol:true});
        await settle();
        advance(15000);
        await settle();
        check([], 'mmol/L');
    }
});

test('one prompt rejection restores cards without overriding a stale status reading or units', async () => {
    const {status,drop,advance,check,node} = dashboard();
    status.reply({...reading,use_mmol:true,color:'gray',data_age_sec:720});
    await settle();
    advance(999);
    const retry = await drop();
    advance(3500);
    retry.reply({weather_enabled:true,has_weather_api_key:false,use_mmol:false,glucose:99});
    await settle();
    check(['weather_enabled'], 'mmol/L', true);
    assert.equal(node('delta-display').textContent, '+1.0 mmol/L');
    assert.match(node('data-age').textContent, /^Stale reading/);
});

test('late status replaces fallback units and malformed config cannot supply them', async () => {
    for (const use_mmol of [true,'true',undefined]) {
        const {status,drop,check} = dashboard();
        const retry = await drop();
        retry.reply({use_mmol,weather_enabled:true,glucose:99});
        await settle();
        status.reply({...reading,use_mmol:false});
        await settle();
        check(['weather_enabled'], 'mg/dL');
    }
    const {status,drop,check} = dashboard();
    status.reply(reading);
    const retry = await drop();
    retry.reply({use_mmol:'false',weather_enabled:'true'});
    await settle();
    check([], '--');
});

test('hidden, late and slept-through fetch failures do not retry', async () => {
    for (const [hidden,ms,wall] of [[true,20,20],[false,1000,10],[false,20,60000]]) {
        const {document,config,status,advance,check} = dashboard();
        status.reply({...reading,use_mmol:false});
        await settle();
        document.hidden = hidden;
        advance(ms,wall);
        config.reject(new TypeError('disconnected'));
        await settle();
        check([], 'mg/dL');
    }
});

// Abort deliberately leaves these promises pending, like a transport that
// still delivers data after a timeout.
function holdBody(request) {
    let resolve, reject;
    request.reply(new Promise((yes,no) => {resolve=yes; reject=no;}));
    return {resolve,reject};
}

test('slow headers or body get the full opening window without a duplicate GET', async () => {
    for (const delayBody of [false,true]) {
        const {config,status,advance,check,timers} = dashboard();
        status.reply({...reading,use_mmol:false});
        const finish = delayBody ? holdBody(config).resolve : config.reply;
        await settle();
        advance(12000);
        check([], 'mg/dL');
        finish({ambient_enabled:true,use_mmol:true});
        await settle();
        assert.equal(timers.size, 0);
        check(['ambient_enabled'], 'mg/dL');
    }
});

test('an interrupted body recovers legacy units without overriding status', async () => {
    for (const [delay,use_mmol] of [[50,undefined],[3000,false]]) {
        const d = dashboard();
        d.status.reply(use_mmol===undefined ? reading : {...reading,use_mmol});
        const body = holdBody(d.config);
        await settle();
        d.advance(delay);
        body.reject(new TypeError('connection lost'));
        const retry = await d.retry();
        d.advance(50);
        retry.reply({weather_enabled:true,has_weather_api_key:false,use_mmol:true});
        await settle();
        d.check(['weather_enabled'], use_mmol===undefined?'mmol/L':'mg/dL', true);
        assert.equal(d.timers.size, 0);
    }
});

test('silent headers or body release one retry and late data cannot change cards or units', async () => {
    for (const delayBody of [false,true]) {
        const d = dashboard();
        d.status.reply(reading);
        const finish = delayBody ? holdBody(d.config).resolve : d.config.reply;
        await settle();
        d.advance(14999);
        d.check([], '--');
        d.advance(1);
        const retry = await d.retry();
        assert.equal(d.config.options.signal.aborted, true);
        assert.equal(retry.options.signal.aborted, false);
        d.advance(50);
        retry.reply({weather_enabled:true,use_mmol:true});
        await settle();
        d.check(['weather_enabled'], 'mmol/L');
        finish({timer_enabled:true,use_mmol:false});
        await settle();
        d.advance(180000);
        await settle();
        d.check(['weather_enabled'], 'mmol/L');
        assert.equal(d.timers.size, 0);
    }
});

test('hidden or slept-through openings cannot send a late retry or apply an expired body', async () => {
    for (const mode of ['hidden','slept','late body','hidden loss']) {
        const d = dashboard();
        d.status.reply(reading);
        const body = holdBody(d.config);
        await settle();
        d.document.hidden = mode.startsWith('hidden');
        if (mode==='hidden loss') body.reject(new TypeError('lost body'));
        else if (mode==='late body') {
            d.advance(0,60000);
            body.resolve({weather_enabled:true,use_mmol:true});
        } else d.advance(15000,mode==='slept'?60000:15000);
        await settle();
        d.check([], '--');
        assert.equal(d.timers.size, 0);
    }
});

test('a brief hide keeps an in-flight retry and preserves status unit precedence', async () => {
    for (const loss of ['fetch','body','stall']) for (const modern of [false,true]) {
        const d = dashboard();
        d.status.reply(modern ? {...reading,use_mmol:false} : reading);
        await settle();
        d.advance(50);
        if (loss==='fetch') d.config.reject(new TypeError('disconnected'));
        else if (loss==='body') holdBody(d.config).reject(new TypeError('lost body'));
        else d.advance(14950);
        const retry = await d.retry();
        d.advance(30);
        d.document.hidden = true;
        d.advance(50);
        retry.reply({weather_enabled:true,use_mmol:true});
        await settle();
        d.document.hidden = false;
        d.advance(10000);
        await settle();
        d.check(['weather_enabled'], modern?'mg/dL':'mmol/L');
        assert.equal(d.timers.size, 0);
    }
});

test('persistent body loss or silence stops at two GETs, even if the retry settles late', async () => {
    for (const mode of ['lost','silent','sleep']) {
        const d = dashboard();
        d.status.reply(reading);
        const body = holdBody(d.config);
        await settle();
        if (mode==='lost') body.reject(new TypeError('lost body'));
        else d.advance(15000);
        const retry = await d.retry();
        const second = holdBody(retry);
        await settle();
        if (mode==='lost') second.reject(new TypeError('lost again'));
        else {
            if (mode==='sleep') d.advance(0,60000);
            else {
                d.advance(4500);
                assert.equal(retry.options.signal.aborted, true);
            }
            second.resolve({weather_enabled:true,use_mmol:false});
        }
        await settle();
        d.advance(180000);
        await settle();
        d.check([], '--');
        assert.equal(d.timers.size, 0);
    }
});

test('the retry deadline includes the first fetch and body, even across sleep', async () => {
    for (const sleep of [false,true]) {
        const {status,drop,advance,check} = dashboard();
        status.reply(reading);
        await settle();
        advance(800);
        const retry = await drop();
        let finish;
        retry.resolve({ok:true,status:200,json:()=>new Promise(resolve=>{finish=resolve;})});
        await settle();
        if (sleep) advance(0,60000);
        else advance(3700);
        assert.equal(retry.options.signal.aborted, !sleep);
        finish({use_mmol:true,weather_enabled:true});
        await settle();
        check([], '--');
    }
});

test('a recovered config cannot clear a status error or invent a reading', async () => {
    const {status,drop,node} = dashboard();
    status.reject(new TypeError('offline'));
    const retry = await drop();
    retry.reply({...reading,use_mmol:true,weather_enabled:true});
    await settle();
    assert.equal(node('glucose-value').textContent, 'ERR');
    assert.equal(node('capability-section').hidden, false);
});

test('persistent loss stops after two GETs and never replays a navigation POST', async () => {
    const {status,drop,advance,requests,change,node} = dashboard();
    status.reply({...reading,use_mmol:false});
    const retry = await drop();
    const navigation = change('next');
    requests[3].reject(new TypeError('write failed'));
    retry.reject(new TypeError('still offline'));
    await navigation;
    await settle();
    advance(60000);
    await settle();
    assert.deepEqual(requests.map(r=>[r.options.method||'GET',r.url]), [
        ['GET','/api/status'],['GET','/api/config'],['GET','/api/config'],['POST','/api/display/next']
    ]);
    assert.equal(node('capability-section').hidden, true);
    assert.equal(node('glucose-value').textContent, '130');
});
