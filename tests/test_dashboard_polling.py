from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]

# Runs the pages' own inline scripts against a fake clock, network and DOM.
HARNESS = r'''
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
let now=0,wallSkew=0,monoSkew=0,id=0;const timers=new Map(),events={},requests=[],nodes={};
const settle=async()=>{for(let i=0;i<5;i++)await new Promise(resolve=>setImmediate(resolve));};
async function advance(ms){
    const end=now+ms;
    for(;;){
        const due=[...timers].filter(([,t])=>t.at<=end).sort((a,b)=>a[1].at-b[1].at)[0];
        if(!due)break;
        const [key,timer]=due;now=timer.at;
        if(timer.every)timer.at+=timer.every;else timers.delete(key);
        timer.fn();await settle();
    }
    now=end;await settle();
}
const node=()=>({textContent:'',style:{},dataset:{},hidden:false,setAttribute(){},getAttribute(){},querySelector:()=>node()});
const document={hidden:false,documentElement:node(),body:{classList:{toggle(){}}},
    getElementById:key=>nodes[key]||=node(),querySelector:()=>node(),querySelectorAll:()=>[],
    addEventListener:(name,fn)=>events[name]=fn};
const pending=url=>requests.filter(r=>r.url===url&&!r.done);
const context=vm.createContext({console,document,localStorage:{getItem(){},setItem(){},removeItem(){}},AbortController,
    I18n:require('./tests/i18n_harness.cjs'),
    startLiveDisplay:()=>({refresh(){}}),
    performance:{now:()=>now+monoSkew},Date:{now:()=>now+wallSkew},
    setTimeout:(fn,ms)=>{timers.set(++id,{fn,at:now+ms});return id;},clearTimeout:key=>timers.delete(key),
    setInterval:(fn,ms)=>{timers.set(++id,{fn,at:now+ms,every:ms});return id;},
    fetch:(url,options={})=>new Promise((resolve,reject)=>{
        const request={url,options,at:now,done:false,
            respond(response){request.done=true;resolve(response);},
            reply(body){request.done=true;resolve({ok:true,json:async()=>body});},
            fail(){request.done=true;reject(new Error('network'));}};
        requests.push(request);
        options.signal?.addEventListener('abort',()=>request.fail());
    })});
vm.runInContext(fs.readFileSync('data/www/glucose-format.js','utf8'),context);
function load(page){
    const inline=[...fs.readFileSync('data/www/'+page,'utf8').matchAll(/<script>([\s\S]*?)<\/script>/g)].pop()[1];
    vm.runInContext(inline,context);
}
const status=age=>({valid:true,glucose:118,delta:3,trend:'Flat',color:'green',use_mmol:false,data_age_sec:age,
    wifi_connected:true,wifi_rssi:-50,uptime_sec:60});
const value=()=>nodes['glucose-value'].textContent,age=()=>nodes['data-age'].textContent;
const answer=async(url,body)=>{pending(url)[0].reply(body);await settle();};
'''


@unittest.skipUnless(shutil.which('node'), 'Node required for dashboard polling')
class DashboardPollingTests(unittest.TestCase):
    def run_page(self, page, body):
        script = f"{HARNESS}(async()=>{{load({page!r});await settle();{body}}})()" \
                 ".catch(error=>{console.error(error);process.exit(1);});"
        result = subprocess.run(['node', '-e', script], cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_outage_keeps_one_request_and_reports_the_reading_unavailable(self):
        self.run_page('display.html', r'''
            await answer('/api/status',status(90));
            assert.equal(age(),'Updated 1m 30s ago');
            await advance(4000);assert.equal(age(),'Updated 1m 34s ago'); // Never frozen between polls.
            let peak=0;
            for(let second=5;second<=15;second++){
                await advance(1000);peak=Math.max(peak,pending('/api/status').length);
                assert.equal(value(),'118');assert.equal(age(),`Updated 1m ${30+second}s ago`);
            }
            await advance(1000);
            assert.equal(value(),'ERR');assert.equal(age(),'Reading unavailable');
            for(let i=0;i<100;i++){await advance(1000);peak=Math.max(peak,pending('/api/status').length);assert.equal(value(),'ERR');}
            assert.equal(peak,1);
            while(!pending('/api/status').length)await advance(500);
            await answer('/api/status',status(210));
            assert.equal(value(),'118');assert.equal(age(),'Updated 3m 31s ago'); // Asked 1s ago.
        ''')

    def test_slow_replies_and_one_failed_poll_do_not_blank_a_fresh_reading(self):
        self.run_page('display.html', r'''
            await answer('/api/status',status(10));
            await advance(5000);await advance(4400); // One lost packet: a slow reply, not an outage.
            await answer('/api/status',status(15));
            assert.equal(value(),'118');assert.equal(age(),'Updated 19s ago'); // 15s plus the 4s it took to arrive.
            await advance(600);assert.equal(pending('/api/status').length,1);
            pending('/api/status')[0].fail();await settle();
            assert.equal(value(),'118');assert.equal(age(),'Updated 20s ago'); // Age counts from the request.
            await advance(5000);await answer('/api/status',status(25));
            assert.equal(age(),'Updated 25s ago');
        ''')

    def test_first_load_without_a_clock_is_unavailable_not_blank(self):
        self.run_page('display.html', r'''
            await advance(4500);
            assert.equal(value(),'ERR');assert.equal(age(),'Reading unavailable');
        ''')

    def test_refresh_after_a_display_change_is_not_dropped(self):
        self.run_page('display.html', r'''
            await answer('/api/status',status(10));await advance(5000);
            assert.equal(pending('/api/status').length,1);
            context.changeDisplay('next');await answer('/api/display/next',{mode:'TIME'});
            await advance(200);
            assert.equal(pending('/api/status').length,1); // Queued, not stacked.
            await answer('/api/status',status(15));
            assert.equal(pending('/api/status').length,1); // Asked again after the change.
            await answer('/api/status',status(16));
            assert.equal(pending('/api/status').length,0); // Only once.
        ''')

    def test_hidden_tab_returns_with_a_true_age_or_none(self):
        self.run_page('display.html', r'''
            const show=async hidden=>{document.hidden=hidden;events.visibilitychange();await settle();};
            await answer('/api/status',status(60));
            await show(true);const before=requests.length;await advance(8000);
            assert.equal(requests.length,before); // Hidden tabs leave the clock alone.
            await show(false);
            assert.equal(value(),'118');assert.equal(age(),'Updated 1m 8s ago');
            await answer('/api/status',status(68));
            await show(true);await advance(600000);await show(false);
            assert.equal(value(),'---');assert.equal(age(),'Waiting for reading…');
            await answer('/api/status',status(30));assert.equal(value(),'118');
            // A sleeping device can pause one time source; a corrected wall clock can go back.
            monoSkew-=600000;wallSkew=0;now+=600000;for(const t of timers.values())t.at+=600000;
            await advance(1000);assert.equal(value(),'ERR');
            while(!pending('/api/status').length)await advance(500);
            await answer('/api/status',status(40));wallSkew=-3600000;
            await advance(3000);assert.equal(age(),'Updated 43s ago');
        ''')

    def test_reply_delivered_after_a_sleep_is_asked_for_again(self):
        self.run_page('display.html', r'''
            const sleep=ms=>{now+=ms;for(const t of timers.values())t.at+=ms;}; // Timers don't run while asleep.
            await answer('/api/status',status(60));await advance(5000);
            document.hidden=true;events.visibilitychange();sleep(600000);
            document.hidden=false;events.visibilitychange();await settle();
            assert.equal(value(),'---');
            await answer('/api/status',status(65)); // Sent before the sleep.
            assert.equal(value(),'---');assert.equal(age(),'Waiting for reading…');
            assert.equal(pending('/api/status').length,1);
            await answer('/api/status',status(20));
            assert.equal(value(),'118');assert.equal(age(),'Updated 20s ago');
            assert.equal(pending('/api/status').length,0);
        ''')

    def test_diagnostics_outage_keeps_one_request_and_recovers(self):
        self.run_page('debug.html', r'''
            await answer('/api/debug',{failure_count:1});
            let peak=0;for(let i=0;i<120;i++){await advance(500);peak=Math.max(peak,pending('/api/debug').length);}
            assert.equal(peak,1);
            while(!pending('/api/debug').length)await advance(500);
            await answer('/api/debug',{failure_count:2});
            assert.equal(nodes['fail-count'].textContent,'2');
        ''')

    def test_diagnostics_return_replaces_stalled_get_even_if_abort_is_ignored(self):
        self.run_page('debug.html', r'''
            await answer('/api/debug',{failure_count:1});
            await advance(1520);
            const old=requests[1];old.fail=()=>{};
            document.hidden=true;events.visibilitychange();await advance(5);
            document.hidden=false;events.visibilitychange();
            assert.ok(old.options.signal.aborted);
            assert.deepEqual(requests.map(r=>r.at),[0,1500,1525]);
            old.reply({failure_count:9});await settle();
            assert.equal(nodes['fail-count'].textContent,'1');
            await advance(1475); // The stale completion must not release the new read.
            assert.equal(requests.length,3);
            await answer('/api/debug',{failure_count:2});
            assert.equal(nodes['fail-count'].textContent,'2');
        ''')

    def test_diagnostics_hidden_and_late_json_never_replace_fresh_values(self):
        self.run_page('debug.html', r'''
            await answer('/api/debug',{failure_count:1});await advance(1500);
            let finish;
            requests[1].respond({ok:true,json:()=>new Promise(resolve=>finish=resolve)});
            await settle();
            document.hidden=true;events.visibilitychange();await advance(2000);
            assert.equal(requests.length,2);
            document.hidden=false;events.visibilitychange();
            await answer('/api/debug',{failure_count:2});
            finish({failure_count:9});await settle();
            assert.equal(nodes['fail-count'].textContent,'2');
            await advance(1000);
            document.hidden=true;events.visibilitychange();
            await answer('/api/debug',{failure_count:10});
            assert.equal(nodes['fail-count'].textContent,'2');
        ''')

    def test_diagnostics_fast_returns_do_not_burst_or_shift_the_interval(self):
        self.run_page('debug.html', r'''
            await advance(25);
            for(let i=0;i<45;i++){
                document.hidden=true;events.visibilitychange();
                document.hidden=false;events.visibilitychange();
                if(pending('/api/debug').length)await answer('/api/debug',{failure_count:i});
                await advance(100);
            }
            assert.deepEqual(requests.map(r=>r.at),[0,25,1500,3000,4500]);
        ''')

    def test_diagnostics_timeout_frees_the_slot_without_abort_controller(self):
        self.run_page('debug.html', r'''
            await answer('/api/debug',{failure_count:1});
            context.AbortController=undefined;
            await advance(5999);
            assert.deepEqual(requests.map(r=>r.at),[0,1500]);
            await advance(1501);
            assert.equal(requests.length,3);
            requests[2].reply({failure_count:2});await settle();
            requests[1].reply({failure_count:9});await settle();
            assert.equal(nodes['fail-count'].textContent,'2');
        ''')
