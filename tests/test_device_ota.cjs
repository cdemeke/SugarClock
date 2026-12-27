// Run the Device page in virtual time. No browser, clock or Fleet connection.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const I18n = require('./i18n_harness.cjs');
const html = fs.readFileSync('data/www/device.html', 'utf8');
const script = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].find(match=>match[1].includes('function loadOta('))[1];
const idle = {state:'idle', current_version:'1', auto_update_enabled:true, auto_update_hour:2};
const pending = {...idle, request_pending:true};
const done = {...idle, request_pending:false, state:'update_available', available_version:'2'};
const response = body => ({ok:true, json:async()=>body});
const settle = () => new Promise(resolve => setImmediate(resolve));
function deferred() {
    let resolve, reject;
    const promise = new Promise((yes,no) => {resolve=yes; reject=no;});
    return {promise, resolve, reject};
}

function page(status, post = async()=>response({status:'queued'})) {
    const timers = new Map(), nodes = {}, gets = [], posts = [];
    let now = 0, id = 0, active = 0, peak = 0;
    function later(fn, ms) {
        timers.set(++id, {fn, due:now+ms});
        return id;
    }
    async function advance(ms) {
        const end = now + ms;
        await settle();
        while (true) {
            const entry = [...timers].sort((a,b)=>a[1].due-b[1].due)[0];
            if (!entry || entry[1].due > end) break;
            timers.delete(entry[0]);
            now = entry[1].due;
            entry[1].fn();
            await settle();
        }
        now = end;
    }
    const node = id => nodes[id] ??= {style:{}, appendChild(){}, addEventListener(k,fn){this[k]=fn;}};
    const document = {hidden:false, getElementById:node, querySelector:node, documentElement:{getAttribute(){}},
        createElement:()=>({}), addEventListener(k,fn){this[k]=fn;}};
    async function fetch(url, options={}) {
        if (options.method==='POST') {
            posts.push({url, body:options.body && JSON.parse(options.body)});
            return post(url,options.signal);
        }
        if (url!=='/api/ota/status') return response({});
        gets.push(now);
        peak = Math.max(peak, ++active);
        try {
            return await status({now, later, signal:options.signal, count:gets.length});
        } finally { active--; }
    }
    vm.runInNewContext(script, {document, I18n, fetch, AbortController, confirm:()=>true,
        performance:{now:()=>now}, setTimeout:later, clearTimeout:id=>timers.delete(id)});
    return {node, gets, posts, advance, peak:()=>peak, hide(value){
        document.hidden=value;
        document.visibilitychange();
    }};
}

test('visible result from check acknowledgment, including the first GET and one POST', async()=>{
    for (const [duration, visible, reads] of [[800,1040,3],[3000,4040,5],[10000,15040,7],[60000,60100,10],[Infinity,60100,10]]) {
        // Boot read is separate. Sample the clock halfway through each 20 ms status RTT.
        const ui = page(({now,later,count})=>count===1 ? response(idle) :
            new Promise(resolve=>later(()=>resolve(response(now+10<duration ? pending : done)),20)));
        await settle();
        ui.node('ota-check-btn').click();
        ui.node('ota-install-btn').click();
        await ui.advance(20);
        assert.equal(ui.node('ota-state').textContent, 'Update request queued');
        assert.equal(ui.node('ota-install-btn').disabled, true);
        ui.node('ota-check-btn').click();
        await ui.advance(visible-21);
        assert.equal(ui.node('ota-available').textContent,'None');
        await ui.advance(1);
        assert.equal(ui.node('ota-available').textContent, duration===Infinity ? 'None' : 'v2');
        assert.equal(ui.node('ota-install-btn').disabled, duration===Infinity);
        assert.equal(ui.gets.length-1, reads);
        assert.deepEqual(ui.posts.map(p=>p.url), ['/api/ota/check']);
        assert.equal(ui.peak(),1);
    }
});

test('only strict pending and idle get short reads, busy states retain two seconds', async()=>{
    for (const request_pending of [undefined,false,'true',1,null]) {
        const ui = page(()=>response({...idle,request_pending}));
        await ui.advance(15000);
        assert.deepEqual(ui.gets,[0,15000]);
        assert.equal(ui.node('ota-check-btn').disabled,false);
    }
    for (const state of ['checking','downloading','verifying','pending_reboot']) {
        const ui = page(()=>response({...pending,state}));
        await ui.advance(4000);
        assert.deepEqual(ui.gets,[0,2000,4000]);
        assert.equal(ui.node('ota-check-btn').disabled,true);
    }
    const ui = page(()=>response({...pending,state:'deferred'}));
    await ui.advance(15000);
    assert.deepEqual(ui.gets,[0,15000]);
});

test('slow responses skip slots without parallel reads or restarting the budget', async()=>{
    const ui = page(({later})=>new Promise(resolve=>later(()=>resolve(response(pending)),1800)));
    await ui.advance(35000);
    assert.deepEqual(ui.gets,[0,2300,5800,9800,16800,33600]);
    assert.equal(ui.peak(),1);
});

test('one fast connection loss on opening or during an acknowledged check recovers promptly', async()=>{
    // A 50 ms round trip, sampling an 800 ms check midway through each GET.
    for (const [lost,visible,reads] of [
        [1,350,[0,300]], [2,900,[0,0,300,850]], [3,900,[0,0,550,850]], [4,1400,[0,0,550,1050,1350]],
    ]) {
        const ui = page(({now,later,count})=>{
            if(lost!==1 && count===1)return response(idle);
            return new Promise((resolve,reject)=>later(()=>{
                if(count===lost)reject(new TypeError('connection lost'));
                else resolve(response(lost===1 || now+25>=800 ? done : pending));
            },50));
        });
        await settle();
        if(lost!==1)ui.node('ota-check-btn').click();
        await ui.advance(visible-1);
        assert.notEqual(ui.node('ota-available').textContent,'v2');
        await ui.advance(1);
        assert.equal(ui.node('ota-available').textContent,'v2');
        await ui.advance(15000);
        assert.deepEqual(ui.gets,[...reads,visible+15000]);
        assert.deepEqual(ui.posts.map(p=>p.url),lost===1 ? [] : ['/api/ota/check']);
        assert.equal(ui.peak(),1);
    }
});

test('persistent loss backs off and a successful pending reply cannot renew a spent retry', async()=>{
    for (const recoverOnce of [false,true]) {
        const ui = page(({count})=>{
            if(count===1)return response(idle);
            if(count===2 || (recoverOnce && count===4))return response(pending);
            throw new TypeError('offline');
        });
        await settle();
        ui.node('ota-check-btn').click();
        await ui.advance(47000);
        assert.deepEqual(ui.gets,recoverOnce ? [0,0,500,750,1000,16000,31000,46000] :
            [0,0,500,750,15750,30750,45750]);
        assert.equal(ui.posts.length,1);
        assert.equal(ui.peak(),1);
    }
});

test('slow failures, aborts, HTTP and broken bodies keep normal backoff', async()=>{
    for (const [fail,delay] of [
        [({later})=>new Promise((_,reject)=>later(()=>reject(new TypeError('slow')),500)),500],
        [({signal})=>new Promise((_,reject)=>signal.addEventListener('abort',()=>reject(new TypeError('timeout')))),10000],
        [()=>({ok:false}),0],
        [()=>({ok:true,json:async()=>JSON.parse('{')}),0],
        [()=>({ok:true,json:async()=>{throw new TypeError('truncated stream');}}),0],
        [()=>response({}),0],
    ]) {
        const ui = page(args=>args.count===1 ? response(idle) : args.count===2 ? fail(args) : response(done));
        await settle();
        ui.node('ota-check-btn').click();
        await ui.advance(delay+15000);
        assert.deepEqual(ui.gets,[0,0,delay+15000]);
        assert.equal(ui.node('ota-available').textContent,'v2');
        assert.equal(ui.posts.length,1);
    }
});

test('only opening and acknowledged checks qualify, never ordinary polls, installs or failed writes', async()=>{
    for (const [action,button,expected] of [
        ['poll',null,[0,15000,30000]],
        ['pending on open',null,[0,500,15500,30500]],
        ['install','ota-install-btn',[0,0,15000,30000]],
        ['failed check','ota-check-btn',[0,0,15000,30000]],
        ['expired check','ota-check-btn',[0,0,500,1000,2000,4000,8000,15000,30000]],
    ]) {
        const ui = page(({count})=>{
            if(count===1)return response(action==='pending on open' ? pending : idle);
            if(action==='expired check' && count<=7)return response(pending);
            throw new TypeError('offline');
        },async()=>{
            if(action==='failed check')throw new TypeError('lost acknowledgment');
            return response({status:'queued'});
        });
        await settle();
        if(button)ui.node(button).click();
        await ui.advance(31000);
        assert.deepEqual(ui.gets,expected,action);
        assert.equal(ui.posts.length,button ? 1 : 0);
    }
});

test('the recovery GET respects an edit made during backoff', async()=>{
    const ui = page(({count})=>{
        if(count===1)throw new TypeError('offline');
        return response(done);
    });
    await ui.advance(100);
    const hour = ui.node('ota-hour');
    hour.value='7';
    hour.change();
    await ui.advance(150);
    assert.deepEqual(ui.gets,[0,250]);
    assert.equal(ui.node('ota-available').textContent,'v2');
    assert.equal(hour.value,'7');
    assert.deepEqual(ui.posts.map(p=>p.url),['/api/ota/settings']);
});

test('hiding cancels a scheduled recovery and ignores a late failure after resume', async()=>{
    const old = deferred();
    const ui = page(({count})=>{
        if(count===1)throw new TypeError('offline');
        return count===2 ? old.promise : response(done);
    });
    await ui.advance(100);
    ui.hide(true);
    await ui.advance(1000);
    ui.hide(false);
    ui.hide(true);
    ui.hide(false);
    old.reject(new TypeError('late'));
    await ui.advance(15000);
    assert.deepEqual(ui.gets,[0,1100,1100,16100]);
    assert.equal(ui.node('ota-available').textContent,'v2');
    assert.equal(ui.posts.length,0);
});

test('after a long absence only the first fast loss on return gets a recovery read', async()=>{
    for (const [rtt,lost,visible] of [[50,0,50],[50,1,350],[300,1,850],[800,1,16600],[50,3,30450]]) {
        const ui = page(({count,later})=>count===1 ? response(pending) :
            new Promise((resolve,reject)=>later(()=>{
                if(count<=lost+1)reject(new TypeError('connection lost'));
                else resolve(response(done));
            },rtt)));
        await settle();
        ui.hide(true);
        await ui.advance(60000);
        ui.hide(false);
        await ui.advance(visible-1);
        assert.equal(ui.node('ota-available').textContent,'None');
        await ui.advance(1);
        assert.equal(ui.node('ota-available').textContent,'v2');
        await ui.advance(15000);
        assert.equal(ui.gets.length,lost+3);
        assert.equal(ui.gets.at(-1),60000+visible+15000);
        assert.equal(ui.posts.length,0);
        assert.equal(ui.peak(),1);
    }
});

test('short hides never accumulate retry time or revive a canceled recovery', async()=>{
    const ui = page(({count})=>{
        if(count===1)return response(idle);
        throw new TypeError('offline');
    });
    await settle();
    const expected = [0];
    let now = 0;
    for (const [hidden,wait,retried] of [
        [14999,300,false],[100,300,false],[15000,300,true],
        [15000,100,false], // Hide again before the scheduled recovery.
        [100,300,false],[100,300,false],[100,300,false],
    ]) {
        ui.hide(true);
        await ui.advance(hidden);
        now+=hidden;
        ui.hide(false);
        expected.push(now);
        await ui.advance(wait);
        if(retried)expected.push(now+250);
        assert.deepEqual(ui.gets,expected);
        now+=wait;
    }
    await ui.advance(15000);
    assert.deepEqual(ui.gets,[...expected,expected.at(-1)+15000]);
    assert.equal(ui.posts.length,0);
});

test('offline, HTTP errors and hung status reads back off and recover without writes', async()=>{
    const ui = page(({count,signal})=>{
        if (count===1) return response(pending);
        if (count===2) throw Error('offline');
        if (count===3) return {...response(done),ok:false};
        if (count===4) return new Promise((_,reject)=>signal.addEventListener('abort',()=>reject(Error('timeout'))));
        return response({...idle,request_pending:false,request_failed:true});
    });
    await ui.advance(55000);
    assert.equal(ui.node('ota-state').textContent,'Update request queued');
    await ui.advance(500);
    assert.deepEqual(ui.gets,[0,500,15500,30500,55500]);
    assert.equal(ui.node('ota-error').textContent,'Request failed');
    assert.equal(ui.node('ota-check-btn').disabled,false);
    assert.equal(ui.posts.length,0);
    assert.equal(ui.peak(),1);
});

test('hidden pages pause, resume once and discard late response bodies', async()=>{
    const late = deferred();
    const ui = page(({count})=>count===2 ? {ok:true,json:()=>late.promise} : response(count===1 ? pending : done));
    await ui.advance(500);
    ui.hide(true);
    await ui.advance(60000);
    assert.deepEqual(ui.gets,[0,500]);
    ui.hide(false);
    await settle();
    late.resolve(pending);
    await ui.advance(15000);
    assert.deepEqual(ui.gets,[0,500,60500,75500]);
    assert.equal(ui.node('ota-available').textContent,'v2');
    ui.hide(true);
    await ui.advance(30000);
    assert.equal(ui.gets.length,4);
});

test('old status cannot undo a manual action, even when its body arrives last', async()=>{
    const late = deferred(), ack = deferred();
    const ui = page(({count})=>count===1 ? {ok:true,json:()=>late.promise} : response(done), ()=>ack.promise);
    await settle();
    ui.node('ota-install-btn').click();
    ui.hide(true);
    ui.hide(false);
    ui.node('ota-check-btn').click();
    assert.deepEqual(ui.gets,[0]);
    ack.resolve(response({status:'queued'}));
    await settle();
    late.resolve(pending);
    await ui.advance(15000);
    assert.equal(ui.node('ota-state').textContent,'update available');
    assert.deepEqual(ui.gets,[0,0,15000]);
    assert.deepEqual(ui.posts.map(p=>p.url),['/api/ota/install']);
});

test('reads across schedule edits cannot overwrite choices or trigger another save', async()=>{
    const old = deferred(), firstSave = deferred(), secondSave = deferred();
    const ui = page(({count})=>count===2 ? old.promise : response(pending),
        ()=>ui.posts.length===1 ? firstSave.promise : secondSave.promise);
    await ui.advance(500);
    const auto = ui.node('ota-auto'), hour = ui.node('ota-hour');
    auto.checked=false;
    auto.change();
    hour.value='4';
    hour.change();
    hour.value='6';
    hour.change();
    old.resolve(response(pending));
    await ui.advance(500);
    assert.equal(ui.posts.length,1);
    firstSave.resolve(response({}));
    await ui.advance(1000);
    assert.equal(hour.value,'6');
    secondSave.resolve(response({}));
    await ui.advance(13000);
    assert.equal(auto.checked,false);
    assert.equal(hour.value,'6');
    assert.deepEqual(ui.posts, [2,6].map(h=>({url:'/api/ota/settings',body:{auto_update_enabled:false,auto_update_hour:h}})));
    await ui.advance(15000);
    assert.equal(hour.value,'2'); // Normal synchronization resumes after the grace period.
});

test('a lost POST acknowledgment resumes status reads without repeating the action', async()=>{
    const ui = page(()=>response(idle), (_,signal)=>new Promise((_,reject)=>{
        signal.addEventListener('abort',()=>reject(Error('timeout')));
    }));
    await settle();
    ui.node('ota-check-btn').click();
    await ui.advance(30000);
    assert.deepEqual(ui.gets,[0,15000,30000]);
    assert.equal(ui.posts.length,1);
    assert.equal(ui.node('ota-check-btn').disabled,false);
});

test('when no status GET ever replies, abort each before backing off', async()=>{
    const ui = page(({signal,count})=>count===1 ? response(idle) :
        new Promise((_,reject)=>signal.addEventListener('abort',()=>reject(Error('timeout')))));
    await settle();
    ui.node('ota-check-btn').click();
    await ui.advance(60100);
    assert.deepEqual(ui.gets.slice(1),[0,25000,50000]);
    assert.equal(ui.peak(),1);
    assert.equal(ui.posts.length,1);
    assert.equal(ui.node('ota-available').textContent,'None');
});

test('showing a page does not restart the short reads until pending clears', async()=>{
    const ui = page(({count})=>response(count===3 ? done : pending));
    await settle();
    ui.hide(true);
    await ui.advance(60000);
    ui.hide(false);
    await ui.advance(15000);
    assert.deepEqual(ui.gets,[0,60000,75000]);
    ui.node('ota-check-btn').click();
    await ui.advance(500);
    assert.deepEqual(ui.gets,[0,60000,75000,75000,75500]);
    assert.equal(ui.posts.length,1);
});

test('changing back during a failed save does not replay it', async()=>{
    const save = deferred();
    const ui = page(()=>response(pending),()=>save.promise);
    await settle();
    const hour = ui.node('ota-hour');
    for (const value of ['6','8','6']) {
        hour.value=value;
        hour.change();
    }
    save.reject(Error('offline'));
    await ui.advance(500);
    assert.equal(ui.posts.length,1);
    assert.equal(ui.node('toast').textContent,'Failed to save update schedule');
    assert.equal(hour.value,'2');
});
