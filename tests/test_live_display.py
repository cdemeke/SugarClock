from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('node'), 'Node required for live display client')
class LiveDisplayTests(unittest.TestCase):
    def test_rgb_render_polling_visibility_and_reconnect(self):
        script = r'''
const assert = require('node:assert/strict');
const events = new Map(), timers = new Map();
let timerId = 0, requests = 0, resolveFetch, painted, mode, requestHeaders;
global.document = {hidden:false, addEventListener:(k,v)=>events.set(k,v), removeEventListener:k=>events.delete(k)};
global.setTimeout = (fn,delay) => {timers.set(++timerId,{fn,delay});return timerId;};
global.clearTimeout = id => timers.delete(id);
global.fetch = (_url, options) => {requestHeaders=options.headers;requests++;return new Promise(resolve=>resolveFetch=resolve);};
global.MatrixDisplay = {draw:(_canvas,rgb)=>painted=rgb.slice()};
const context = {};
const canvas = {getContext:()=>context,dataset:{},setAttribute:()=>{}};
const status = {};
const settle = () => new Promise(resolve=>setImmediate(resolve));
const response = length => ({ok:true,arrayBuffer:async()=>new Uint8Array(length).fill(17).buffer,headers:{get:k=>k==='X-Display-Mode'?'TIME':'7'}});
require(process.argv[1]);
(async()=>{
 const client=startLiveDisplay({canvas,status,onMode:value=>mode=value});
 await client.refresh();assert.equal(requests,1); // No overlapping requests.
 resolveFetch(response(768));await settle();
 assert.equal(mode,'TIME');assert.equal(canvas.dataset.frameSequence,'7');
 for(let i=0;i<256;i++)assert.deepEqual([...painted.slice(i*3,i*3+3)],[17,17,17]);
 assert.equal(status.textContent,'Live from your clock');
 document.hidden=true;events.get('visibilitychange')();await client.refresh();assert.equal(requests,1);assert.equal(timers.size,0);
 document.hidden=false;events.get('visibilitychange')();assert.equal(requests,2);
 resolveFetch(response(2));await settle(); // Never draw a malformed frame.
 assert.ok(status.textContent.includes('disconnected'));
 assert.ok([...timers.values()].some(t=>t.delay===1500));
 const pending=client.refresh();resolveFetch(response(768));await pending;
 assert.equal(status.textContent,'Live from your clock');
 const originalPixels=painted;
 const conditional=client.refresh();
 assert.equal(requestHeaders['If-None-Match'],'7');
 resolveFetch({status:304,ok:false,headers:{get:()=> 'TIME'},arrayBuffer:()=>{throw Error('304 body must not be read');}});
 await conditional;assert.equal(painted,originalPixels);
 assert.equal(status.textContent,'Live from your clock');
 const fresh=client.refresh();resolveFetch({status:204,ok:true});await fresh;
 assert.ok(status.textContent.includes('Waiting'));assert.equal(painted,originalPixels);
 const draw=MatrixDisplay.draw;
 MatrixDisplay.draw=()=>{throw new Error('Drawing failed')};
 const broken=client.refresh();resolveFetch(response(768));await broken;
 assert.ok(status.textContent.includes('could not render'));
 assert.ok(!status.textContent.includes('disconnected'));
 MatrixDisplay.draw=draw;
 const recovered=client.refresh();assert.deepEqual(requestHeaders,{});
 resolveFetch(response(768));await recovered;
 assert.equal(status.textContent,'Live from your clock');
 client.stop();assert.equal(timers.size,0);assert.equal(events.size,0);
})().catch(error=>{console.error(error);process.exit(1)});
'''
        subprocess.run(['node', '-e', script, str(ROOT / 'data/www/live-display.js')], check=True)

    def test_whole_card_visibility_focus_and_late_replies(self):
        script = r'''
const assert = require('node:assert/strict');
const events = new Map(), timers = new Map(), requests = [];
const listen = (name, fn) => events.set(name, fn);
const remove = (name, fn) => { assert.equal(events.get(name), fn); events.delete(name); };
global.document = {hidden:false, activeElement:null, addEventListener:listen, removeEventListener:remove};
const card = {contains:node=>node?.button, addEventListener:listen, removeEventListener:remove};
const canvas = {closest:selector=>{assert.equal(selector,'.display-hero-card');return card;},
    dataset:{}, setAttribute:(_,value)=>canvas.label=value};
let observed, notify, pixels, mode;
global.IntersectionObserver = class {
    constructor(callback) {notify=callback;}
    observe(target) {observed=target;}
    disconnect() {observed=null;}
};
const intersect = (...ratios) => notify(ratios.map(ratio=>({isIntersecting:ratio>0,intersectionRatio:ratio})));
global.setTimeout = (fn,ms) => {timers.set(fn,ms);return fn;};
global.clearTimeout = fn => timers.delete(fn);
global.MatrixDisplay = {draw:(_,rgb)=>pixels=rgb};
global.fetch = (_,options) => new Promise((resolve,reject)=>requests.push({...options,resolve,reject}));
const settle = () => new Promise(resolve=>setImmediate(resolve));
const frame = value => ({ok:true,status:200,headers:{get:()=>String(value)},
    arrayBuffer:async()=>new Uint8Array(768).fill(value).buffer});
require(process.argv[1]);
(async()=>{
    const status = {};
    const client = startLiveDisplay({canvas,status,onMode:value=>mode=value});
    assert.equal(observed,card);
    intersect(0);await client.refresh();assert.equal(requests.length,0);
    intersect(0,0.001);requests[0].resolve(frame(1));await settle();
    assert.equal(pixels[0],1);assert.equal(mode,'1');
    intersect(1);assert.deepEqual([...timers.values()],[250]);
    client.refresh();assert.equal(requests[1].headers['If-None-Match'],'1');
    let finishBody;
    requests[1].resolve({...frame(2),arrayBuffer:()=>new Promise(resolve=>finishBody=resolve)});
    await settle();
    intersect(0);
    assert.ok(requests[1].signal.aborted);assert.equal(timers.size,0);
    await client.refresh();assert.equal(requests.length,2);
    intersect(1);
    assert.deepEqual(requests[2].headers,{});
    finishBody(await frame(2).arrayBuffer());await settle(); // Late body cannot repaint or cancel the new timeout.
    assert.deepEqual([...timers.values()],[3000]);
    requests[2].resolve({status:204});await settle();
    assert.ok(pixels.every(value=>value===0));assert.equal(canvas.dataset.frameSequence,undefined);
    assert.match(status.textContent,/Waiting/);assert.match(canvas.label,/Waiting/);assert.equal(mode,'1');
    assert.deepEqual([...timers.values()],[250]);
    client.refresh();requests[3].resolve(frame(3));await settle();
    assert.equal(pixels[0],3);assert.equal(mode,'3');

    document.activeElement={button:true};events.get('focusin')();intersect(0);await settle();
    client.refresh();assert.equal(requests.length,5);
    document.hidden=true;events.get('visibilitychange')();assert.ok(requests[4].signal.aborted);
    document.hidden=false;events.get('visibilitychange')();assert.equal(requests.length,6);
    requests[4].reject(Error('late abort'));await settle();
    assert.doesNotMatch(status.textContent,/disconnected/);
    document.activeElement=null;events.get('focusout')();await settle();
    assert.ok(requests[5].signal.aborted);assert.equal(timers.size,0);
    document.activeElement={button:true};events.get('focusin')();await settle();
    requests[5].resolve(frame(5));await settle();assert.equal(mode,'3');
    assert.equal(requests.length,7);
    const [timeout] = timers.keys();
    timeout();assert.ok(requests[6].signal.aborted);
    requests[6].reject(Error('timeout'));await settle();
    assert.match(status.textContent,/disconnected/);assert.deepEqual([...timers.values()],[1500]);
    const [retry] = timers.keys();
    retry();assert.equal(requests.length,8);
    client.stop();assert.ok(requests[7].signal.aborted);
    requests[7].resolve(frame(7));intersect(1);await client.refresh();await settle();
    assert.equal(requests.length,8);assert.equal(mode,'3');
    assert.equal(observed,null);assert.equal(events.size,0);assert.equal(timers.size,0);
})().catch(error=>{console.error(error);process.exit(1)});
'''
        subprocess.run(['node', '-e', script, str(ROOT / 'data/www/live-display.js')], check=True)
