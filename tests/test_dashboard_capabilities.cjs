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
        AbortController, performance, setInterval(){}, setTimeout(){}, clearTimeout(){},
        fetch:(url, options={}) => new Promise((resolve, reject) => {
            requests.push({url, options, reject, resolve,
                reply:data => resolve({ok:true, status:200, json:async()=>data})});
        })
    });
    vm.runInContext(fs.readFileSync('data/www/glucose-format.js','utf8'),context);
    vm.runInContext(page,context);
    const config = requests.find(r => r.url === '/api/config');
    const status = requests.find(r => r.url === '/api/status');
    assert.equal(config.options.headers['X-SugarClock-Config'], 'capabilities-v1');
    assert.equal(config.options.cache, 'no-store');
    assert.equal(config.options.mode, 'same-origin');
    assert.equal(config.options.redirect, 'error');
    assert.equal(status.options.headers?.['X-SugarClock-Config'], undefined);
    function check(enabled, unit, warning=false) {
        assert.deepEqual(requests.map(r => r.url).sort(), ['/api/config','/api/status']);
        assert.deepEqual(cards.filter(c => !c.hidden).map(c => c.dataset.capability), enabled);
        assert.equal(node('capability-section').hidden, enabled.length === 0);
        assert.equal(weather.textContent, warning ? 'API key needed' : 'Edit weather settings');
        assert.equal(node('unit-label').textContent, unit);
        assert.equal(node('glucose-value').textContent, {'--':'---','mg/dL':'130','mmol/L':'7.2'}[unit]);
    }
    return {config, status, check};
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
    for (const configFirst of [true,false]) {
        const {config,status,check} = dashboard();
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

test('empty, dropped, denied or broken config never prompts another request', async () => {
    for (const deliver of [
        r => r.reply({use_mmol:false, has_weather_api_key:false}),
        r => r.reject(new TypeError('dropped')),
        r => r.resolve({ok:false, status:403}),
        r => r.resolve({ok:true, status:200, json:async()=>JSON.parse('{')})
    ]) {
        const {config,status,check} = dashboard();
        deliver(config);
        await settle();
        status.reply({...reading,use_mmol:true});
        await settle();
        check([], 'mmol/L');
    }
});
