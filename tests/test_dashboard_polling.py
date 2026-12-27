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
            reply(body){request.done=true;resolve({ok:true,status:200,json:async()=>body});},
            fail(error=new Error('network')){request.done=true;reject(error);}};
        requests.push(request);
        options.signal?.addEventListener('abort',()=>request.fail());
    })});
vm.runInContext(fs.readFileSync('data/www/glucose-format.js','utf8'),context);
function load(page){
    const inline=[...fs.readFileSync('data/www/'+page,'utf8').matchAll(/<script>([\s\S]*?)<\/script>/g)].pop()[1];
    vm.runInContext(inline,context);
}
const status=age=>({valid:true,glucose_display_locked:false,glucose:118,delta:3,trend:'Flat',color:'green',use_mmol:false,data_age_sec:age,
    wifi_connected:true,wifi_rssi:-50,uptime_sec:60});
const value=()=>nodes['glucose-value'].textContent,age=()=>nodes['data-age'].textContent;
const answer=async(url,body)=>{pending(url)[0].reply(body);await settle();};
'''


@unittest.skipUnless(shutil.which('node'), 'Node required for dashboard polling')
class DashboardPollingTests(unittest.TestCase):
    def run_page(self, page, body, before=''):
        script = f"{HARNESS}(async()=>{{{before}load({page!r});await settle();{body}}})()" \
                 ".catch(error=>{console.error(error);process.exit(1);});"
        result = subprocess.run(['node', '-e', script], cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def run_live(self, body):
        self.run_page('display.html', body, before=r"""
            const buttons=[{},{}], card=node();
            document.querySelectorAll=q=>q==='.display-nav-btn'?buttons:[];
            document.querySelector=q=>q==='.display-hero-card'?card:node();
            const listeners=[];
            document.addEventListener=(name,fn)=>{if(name==='visibilitychange')listeners.push(fn);};
            document.removeEventListener=(name,fn)=>listeners.splice(listeners.indexOf(fn),1);
            context.addEventListener=(name,fn)=>events[name]=fn;
            const hide=hidden=>{document.hidden=hidden;listeners.forEach(fn=>fn());};
            context.MatrixDisplay={draw(){}};
            vm.runInContext(fs.readFileSync('data/www/live-display.js','utf8'),context);
            const frame='/api/display/frame', api='/api/status';
            const reads=()=>requests.filter(r=>r.url===api);
            const send=async(token,code=304,tag='1',length=768,mode='TIME')=>{
                const headers=new Headers({'X-Display-Mode':mode,ETag:tag,'X-Display-Sequence':tag});
                if(token!==null)headers.set('X-R',token);
                const req=pending(frame)[0];
                req.respond({status:code,ok:code===200,headers,arrayBuffer:async()=>new Uint8Array(length).buffer});
                await settle();
                return req.options.headers;
            };
            const startRevision=async()=>{
                await answer(api,status(10));await send('00000001',200);
                await advance(250);await send('00000002');
                return pending(api)[0];
            };
            const drop=async request=>{request.fail(new TypeError('network'));await settle();};
        """)

    def test_public_reading_latency_across_heartbeat_phases(self):
        # Run both production scripts. The framebuffer never contains the new number.
        script = 'async function replay(phase,rtt,pixels,enabled){' + HARNESS + r"""
            context.MatrixDisplay={draw(){}};
            vm.runInContext(fs.readFileSync('data/www/live-display.js','utf8'),context);
            const buttons=[{},{}];
            document.querySelectorAll=q=>q==='.display-nav-btn'?buttons:[];
            let first, count=0;
            const fetch=context.fetch;
            context.fetch=(url,options={})=>{
                const promise=fetch(url,options), request=requests.at(-1);
                const changed=now+rtt/2>=phase;
                if(url==='/api/status')count++;
                context.setTimeout(()=>{
                    if(url==='/api/status'){
                        request.reply({...status(8),glucose:changed?63:109,glucose_display_locked:changed});
                    }else if(url==='/api/display/frame'){
                        const tag=pixels&&now-rtt/2>=Math.ceil(phase/250)*250?'2':'1';
                        const same=options.headers['If-None-Match']===tag;
                        const headers=new Headers({ETag:tag,'X-Display-Mode':'GLUCOSE'});
                        if(enabled&&options.headers['X-R']==='1')headers.set('X-R',changed?'00000002':'00000001');
                        request.respond({ok:!same,status:same?304:200,headers,
                            arrayBuffer:async()=>new Uint8Array(768).fill(Number(tag)).buffer});
                    }else request.reply({use_mmol:false});
                },rtt);
                return promise;
            };
            const label=document.getElementById('glucose-value');
            let text='';
            Object.defineProperty(label,'textContent',{get:()=>text,set:v=>{
                text=v;if(v==='63'&&first===undefined)first=now;
            }});
            load('display.html');await advance(6000);
            assert.ok(first>=phase);assert.ok(buttons.every(b=>b.disabled));
            assert.equal(value(),'63');assert.equal(nodes['unit-label'].textContent,'mg/dL');
            assert.ok(enabled?count<=3:count===2);
            return first-phase;
        }
        (async()=>{
            for(const [rtt,baseline,hinted] of [[20,2520,160],[50,2550,200],[100,2600,300],[300,2600,700]]){
                for(const pixels of [false,true])for(const enabled of [false,true]){
                    const waits=[];
                    for(let phase=100;phase<5000;phase+=200)waits.push(await replay(phase,rtt,pixels,enabled));
                    assert.equal(waits.sort((a,b)=>a-b)[12],enabled?hinted:baseline);
                }
            }
        })().catch(e=>{console.error(e);process.exit(1);});
        """
        subprocess.run(['node', '-e', script], cwd=ROOT, check=True)

    def test_only_an_accepted_revision_change_reads_public_status(self):
        for code in (200, 304):
            with self.subTest(code=code):
                self.run_live(r"""
                    await answer(api,status(60));
                    assert.equal((await send('ffffffff',200))['X-R'],'1');
                    await advance(250);
                    await send('ffffffff',200,'2',768,'DATE'); // Pixels and mode only.
                    await advance(250);
                    await send('ffffffff',304,'2',768,'GLUCOSE');
                    assert.equal(reads().length,1);
                    await advance(250);
                    const headers=await send('00000000',CODE,'2',768,'GLUCOSE');
                    assert.equal(headers['If-None-Match'],'2');assert.equal(headers['X-R'],'1');
                    assert.equal(reads().length,2);assert.equal(value(),'118');
                    for(const {url,options} of requests){
                        assert.ok([api,frame,'/api/config'].includes(url));
                        if(url==='/api/config')continue;
                        assert.equal(options.mode,'same-origin');assert.equal(options.redirect,'error');
                        assert.equal(options.cache,'no-store');
                        if(url===api)assert.equal(options.headers,undefined);
                    }
                    await answer(api,{...status(5),glucose:63,use_mmol:true,delta:-18,glucose_display_locked:true});
                    await answer('/api/config',{use_mmol:false});
                    assert.equal(value(),'3.5');assert.equal(nodes['unit-label'].textContent,'mmol/L');
                    assert.equal(nodes['delta-display'].textContent,'-1.0 mmol/L');
                    assert.ok(buttons.every(b=>b.disabled));assert.equal(age(),'Updated 5s ago');
                    await advance(4250);assert.equal(reads().at(-1).at,5000);
                """.replace('CODE',str(code)))

    def test_revision_retries_one_early_drop_with_the_original_deadline_and_age(self):
        self.run_live(r"""
            const first=await startRevision();
            await advance(999);await drop(first);
            assert.deepEqual(reads().map(r=>r.at),[0,250,1249]);
            assert.equal(pending(api).length,1);assert.equal(value(),'118');
            assert.deepEqual(pending(api)[0].options,first.options);
            await advance(21);
            await answer(api,{...status(5),glucose:63,use_mmol:true,glucose_display_locked:true});
            await answer('/api/config',{use_mmol:false});
            assert.equal(value(),'3.5');assert.equal(age(),'Updated 6s ago');
            assert.equal(nodes['unit-label'].textContent,'mmol/L');
            assert.ok(buttons.every(b=>b.disabled));
            await advance(3730);assert.equal(reads().at(-1).at,5000);
        """)
        self.run_live(r"""
            const first=await startRevision();
            await advance(50);await drop(first);
            let finish;
            pending(api)[0].respond({ok:true,status:200,json:()=>new Promise(resolve=>finish=resolve)});
            await settle();await advance(4450);
            assert.ok(reads()[2].options.signal.aborted);
            await advance(250);await answer(api,{...status(1),glucose:63,use_mmol:true,glucose_display_locked:true});
            finish(status(10));await settle();
            assert.equal(value(),'3.5');assert.ok(buttons.every(b=>b.disabled));
            assert.deepEqual(reads().map(r=>r.at),[0,250,300,5000]);
        """)

    def test_repeated_drops_are_bounded_and_do_not_refresh_the_reading_age(self):
        self.run_live(r"""
            await answer(api,status(10));await send('00000001',200);
            for(let i=1;i<=64;i++){
                await advance(250);
                if(pending(api).length)await drop(pending(api)[0]); // Heartbeat.
                await send(i.toString(16).padStart(8,'0'),304);
                if(pending(api).length){
                    await drop(pending(api)[0]);
                    await drop(pending(api)[0]);
                }
                assert.equal(pending(api).length,0);
            }
            assert.deepEqual(reads().map(r=>r.at),[0,500,500,5000,5500,5500,10000,10500,10500,15000,15500,15500]);
            assert.equal(value(),'ERR');assert.equal(age(),'Reading unavailable');
        """)

    def test_late_retry_cannot_rearm_after_sleep_or_tab_replacement(self):
        self.run_live(r"""
            await drop(await startRevision());
            wallSkew+=60000;
            await answer(api,{...status(1),glucose:180});
            assert.equal(value(),'ERR');assert.equal(reads().length,3);
        """)
        self.run_live(r"""
            await drop(await startRevision());
            const retry=pending(api)[0];retry.fail=()=>{};
            hide(true);hide(false);await settle();
            assert.ok(retry.options.signal.aborted);
            reads()[3].reply({...status(1),glucose:63,use_mmol:true,glucose_display_locked:true});
            await settle();
            retry.reply(status(1));await settle();
            assert.equal(value(),'3.5');assert.ok(buttons.every(b=>b.disabled));
            assert.equal(reads().length,4);
        """)

    def test_revision_rejects_other_errors_and_obsolete_work(self):
        for failure in [
            "first.respond({ok:false,status:503})", "first.respond({ok:true,status:204})",
            "first.reply({...status(1),use_mmol:'no'})",
            "first.respond({ok:true,status:200,json:async()=>{throw new TypeError('body')}})",
            "first.respond({ok:true,status:200,json:async()=>JSON.parse('{')})",
            "first.fail()", "first.fail(new DOMException('abort','AbortError'))",
            "await advance(1000);await drop(first)", "wallSkew+=1000;await drop(first)",
            "monoSkew+=1000;await drop(first)", "hide(true);await drop(first)",
            "events.pagehide();await drop(first)", "vm.runInContext('liveDisplay.stop()',context);await drop(first)",
            "card.getBoundingClientRect=()=>({height:10,bottom:-1});card.contains=()=>false;await drop(first)",
            "await advance(250);await send('00000003');await drop(first)",
            "context.changeDisplay('next');await drop(first)",
        ]:
            with self.subTest(failure=failure):
                self.run_live("const first=await startRevision();" + failure + r""";
                    await settle();await advance(3500);
                    assert.equal(reads().length,2);assert.equal(value(),'118');
                """)

    def test_heartbeat_and_navigation_take_precedence_over_retry(self):
        self.run_live(r"""
            await answer(api,status(1));await send('00000001',200);
            for(let i=1;i<19;i++){await advance(250);await send('00000001');}
            await advance(250);await send('00000002');await advance(250);
            await drop(pending(api)[0]);await drop(pending(api)[0]);
            assert.deepEqual(reads().map(r=>r.at),[0,4750,5000]);
        """)
        self.run_live(r"""
            await drop(await startRevision());
            context.changeDisplay('next');
            pending('/api/display/next')[0].respond({ok:false,status:409,json:async()=>({locked:true,error:'Locked'})});
            await settle();await answer(api,{...status(1),glucose:180,use_mmol:true});
            assert.ok(buttons.every(b=>b.disabled));assert.equal(value(),'118');
            assert.equal(reads().length,3);
        """)

    def test_legacy_firmware_costs_one_probe_and_no_extra_polls(self):
        self.run_live(r"""
            await answer(api,{valid:true,glucose:130});assert.equal(value(),'---');
            await answer('/api/config',{use_mmol:true});assert.equal(value(),'7.2');
            assert.equal((await send(null,200))['X-R'],'1');
            for(let i=1;i<=40;i++){
                await advance(250);
                assert.equal((await send(null,200,String(i)))['X-R'],undefined);
                if(pending(api).length)await answer(api,status(10));
            }
            assert.deepEqual(reads().map(r=>r.at),[0,5000,10000]);
        """)

    def test_animation_and_mode_changes_keep_the_same_request_schedule(self):
        self.run_live(r"""
            await answer(api,status(0));await send('00000001',200);
            for(let i=1;i<=40;i++){
                await advance(250);
                await send('00000001',200,String(i+1),768,i%2?'DATE':'TIME');
                if(pending(api).length)await answer(api,{...status(i),glucose_display_locked:i===20});
            }
            assert.deepEqual(reads().map(r=>r.at),[0,5000,10000]);
            assert.equal(requests.filter(r=>r.url===frame).length,41);
        """)

    def test_invalid_frames_and_offscreen_changes_do_not_trigger_status(self):
        self.run_live(r"""
            await answer(api,status(10));
            await send('00000000',200);
            for(const token of ['abc','0000000G','ABCDEF01','00000001, 12345678']){
                await advance(250);await send(token);
            }
            await advance(250);await send('00000000');
            await advance(250);await send('00000001',204);
            await advance(250);await send('00000001',304,'mismatch');
            await advance(250);await send('00000001',200,'2',767);
            await advance(1500);wallSkew+=60000;
            await send('00000001');wallSkew=0; // Timers paused during sleep.
            card.getBoundingClientRect=()=>({height:100,bottom:-1});card.contains=()=>false;
            await advance(1500);await send('00000001');
            assert.deepEqual(reads().map(r=>r.at),[0,5000]);
        """)

    def test_superseded_body_coalesces_and_cannot_unlock_or_replace_units(self):
        self.run_live(r"""
            await answer(api,{...status(10),glucose_display_locked:true});
            await send('00000001',200);await advance(5000);
            let finish;
            pending(api)[0].respond({ok:true,status:200,json:()=>new Promise(resolve=>finish=resolve)});
            await settle();
            await send('00000002');await advance(250);await send('00000003');
            assert.equal(reads().length,2);
            finish({...status(1),glucose:180,use_mmol:true,glucose_display_locked:false});await settle();
            assert.equal(value(),'118');assert.ok(buttons.every(b=>b.disabled));
            assert.equal(reads().length,3);
            await answer(api,{...status(5),glucose:94,glucose_display_locked:false});
            assert.equal(value(),'94');assert.ok(buttons.every(b=>!b.disabled));
            for(let i=4;i<=20;i++){
                wallSkew+=1000;await advance(250);await send(i.toString(16).padStart(8,'0'));
            }
            assert.equal(reads().length,3); // A jumping wall clock cannot defeat the cooldown.
        """)

    def test_timeout_releases_slot_and_late_body_cannot_overwrite_recovery(self):
        self.run_live(r"""
            await answer(api,status(10));await send('00000001',200);
            await advance(250);await send('00000002');
            let finish;
            const old=pending(api)[0];
            old.respond({ok:true,status:200,json:()=>new Promise(resolve=>finish=resolve)});
            await settle();await advance(4750);assert.ok(old.options.signal.aborted);
            await answer(api,{...status(20),glucose:99});
            finish({...status(1),glucose:65,use_mmol:true});await settle();
            assert.equal(value(),'99');assert.equal(age(),'Updated 20s ago');
            await advance(5000);await answer(api,{...status(1),glucose:77,use_mmol:'yes'});
            assert.equal(value(),'99');assert.equal(age(),'Updated 25s ago');
            await advance(5000);await answer(api,{valid:true,glucose:106,companion:{v:1}});
            assert.equal(value(),'99');assert.equal(age(),'Updated 30s ago');
            await advance(6000);assert.equal(value(),'ERR');
        """)

    def test_lost_hint_does_not_consume_a_heartbeat_or_start_a_retry_loop(self):
        self.run_live(r"""
            await answer(api,status(1));await send('00000001',200);
            for(let i=1;i<19;i++){await advance(250);await send('00000001');}
            await advance(250);await send('00000002');
            await advance(250);assert.equal(reads().length,2);
            await advance(4250);assert.ok(reads()[1].options.signal.aborted);
            assert.deepEqual(reads().map(r=>r.at),[0,4750,9250]);
            pending(api)[0].fail();await settle();
            assert.equal(value(),'118');await advance(750);
            assert.equal(reads().at(-1).at,10000);await answer(api,status(2));
            assert.equal(age(),'Updated 2s ago');
        """)

    def test_clock_jumps_cannot_rearm_immediate_retries(self):
        self.run_live(r"""
            for(let i=0;i<2;i++){
                wallSkew+=60000;
                await answer(api,status(2));
            }
            assert.equal(reads().length,2);assert.equal(value(),'ERR');
            await advance(5000);await answer(api,status(3));assert.equal(value(),'118');
        """)

    def test_hidden_and_navigation_supersede_revision_work(self):
        self.run_live(r"""
            await send('00000001',200);await advance(250);await send('00000002');
            hide(true);await answer(api,status(1));await advance(10000);
            assert.equal(reads().length,1);
            hide(false);await answer(api,status(1));await send('00000003',200);
            assert.equal(reads().length,2);
            await advance(250);await send('00000004');
            context.changeDisplay('next');
            pending('/api/display/next')[0].respond({ok:false,status:409,json:async()=>({locked:true,error:'Locked'})});
            await settle();await answer(api,{...status(1),glucose_display_locked:false,glucose:180});
            assert.ok(buttons.every(b=>b.disabled));assert.equal(value(),'118');
            assert.equal(reads().length,3);
        """)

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

    def test_only_a_long_return_retries_and_keeps_its_original_age_and_deadline(self):
        self.run_live(r"""
            await answer(api,status(1));
            hide(true);await advance(4999);hide(false);
            await drop(pending(api)[0]);
            assert.deepEqual(reads().map(r=>r.at),[0,4999]);
            hide(true);await advance(5000);hide(false);
            assert.equal(value(),'118');assert.equal(age(),'Updated 10s ago');
            // The heartbeat arrives while the return is in flight. It wins over a retry.
            await advance(1);await drop(pending(api)[0]);await drop(pending(api)[0]);
            assert.deepEqual(reads().map(r=>r.at),[0,4999,9999,10000]);
            hide(true);await advance(5000);hide(false);
            const first=pending(api)[0];
            await advance(50);await drop(first);
            assert.equal(pending(api)[0].options.signal,first.options.signal);
            await advance(4450);assert.ok(first.options.signal.aborted);
            assert.equal(value(),'ERR');
            await advance(500);await drop(pending(api)[0]);
            assert.deepEqual(reads().map(r=>r.at),[0,4999,9999,10000,15000,15050,20000]);
        """)

    def test_long_return_retries_once_and_preserves_heartbeat_and_revision_budget(self):
        self.run_live(r"""
            await answer(api,status(10));await send('00000001',200);
            hide(true);await advance(60000);assert.equal(reads().length,1);
            hide(false);await settle();assert.equal(value(),'---');
            await advance(50);await drop(pending(api)[0]);
            assert.equal(value(),'---');assert.equal(age(),'Waiting for reading…');
            await advance(50);await answer(api,{...status(3),glucose:63,use_mmol:true,glucose_display_locked:true});
            assert.equal(value(),'3.5');assert.ok(buttons.every(b=>b.disabled));
            await send('00000002',200);await advance(250);await send('00000003');
            await drop(pending(api)[0]);await drop(pending(api)[0]);
            assert.equal(value(),'3.5');assert.ok(buttons.every(b=>b.disabled));
            await advance(4650);await drop(pending(api)[0]);
            assert.deepEqual(reads().map(r=>r.at),[0,60000,60050,60350,60350,65000]);
        """)

    def test_sleeping_return_replaces_pre_hide_get_and_rate_limits_by_monotonic_time(self):
        self.run_live(r"""
            await answer(api,status(1));await advance(5000);
            const old=pending(api)[0];old.fail=()=>{};
            hide(true);wallSkew+=60000;hide(false);await settle();
            assert.ok(old.options.signal.aborted);
            await drop(reads()[2]);await drop(reads()[3]);
            old.reply(status(1));await settle();assert.equal(value(),'ERR');
            // An apparent long sleep during the replacement cooldown queues a return.
            hide(true);wallSkew+=60000;hide(false);await advance(4500);
            await drop(pending(api)[0]);
            assert.deepEqual(reads().map(r=>r.at),[0,5000,5000,5000,9500]);
            hide(true);await advance(5000);hide(false);await advance(50);
            await drop(pending(api)[0]);await drop(pending(api)[0]);
            assert.deepEqual(reads().map(r=>r.at),[0,5000,5000,5000,9500,14500,14550]);
        """)

    def test_long_return_does_not_retry_obsolete_or_non_transport_failures(self):
        for failure in [
            "first.respond({ok:false,status:503})", "first.reply({valid:true,glucose:0})",
            "first.respond({ok:true,status:200,json:async()=>{throw new TypeError('body')}})",
            "first.fail(new DOMException('abort','AbortError'))", "await advance(1000);await drop(first)",
            "hide(true);await drop(first)", "events.pagehide();await drop(first)",
            "wallSkew+=60000;await drop(first)", "context.changeDisplay('next');await drop(first)",
            "vm.runInContext('liveDisplay.stop()',context);await drop(first)",
        ]:
            with self.subTest(failure=failure):
                self.run_live(r"""
                    await answer(api,status(1));hide(true);await advance(60000);hide(false);
                    const first=pending(api)[0];
                """ + failure + r""";
                    await settle();await advance(3500);
                    assert.equal(reads().length,2);assert.notEqual(value(),'118');
                """)

    def test_return_retry_cannot_overwrite_navigation_lock_or_newer_reading(self):
        self.run_live(r"""
            await answer(api,status(1));hide(true);await advance(60000);hide(false);
            await drop(pending(api)[0]);
            let finish;
            pending(api)[0].respond({ok:true,status:200,json:()=>new Promise(resolve=>finish=resolve)});
            await settle();context.changeDisplay('next');
            pending('/api/display/next')[0].respond({ok:false,status:409,json:async()=>({locked:true,error:'Locked'})});
            await settle();hide(true);hide(false);await settle();
            await answer(api,{...status(1),glucose:63,use_mmol:true,glucose_display_locked:true});
            finish({...status(1),glucose:180});await settle();
            assert.equal(value(),'3.5');assert.ok(buttons.every(b=>b.disabled));
            assert.equal(reads().length,4);
        """)

    def test_resume_replaces_stalled_get_even_if_abort_is_ignored(self):
        self.run_live(r"""
            await answer(api,status(10));await advance(5000);
            const old=reads()[1];
            old.fail=()=>{}; // Transport ignores the signal until it delivers headers.
            await advance(20);hide(true);await advance(5);hide(false);await settle();
            assert.ok(old.options.signal.aborted);
            assert.deepEqual(reads().map(r=>r.at),[0,5000,5025]);
            await advance(50);
            reads()[2].reply({...status(1),glucose:63,use_mmol:true,glucose_display_locked:true});
            await settle();
            assert.equal(value(),'3.5');assert.ok(buttons.every(b=>b.disabled));
            old.reply(status(10));await settle();
            assert.equal(value(),'3.5');assert.equal(nodes['unit-label'].textContent,'mmol/L');
            assert.ok(buttons.every(b=>b.disabled));
            await advance(4925);assert.deepEqual(reads().map(r=>r.at),[0,5000,5025,10000]);
        """)

    def test_resume_replaces_sleeping_body_before_it_settles(self):
        self.run_page('display.html', r'''
            const sleep=ms=>{now+=ms;for(const t of timers.values())t.at+=ms;}; // Timers don't run while asleep.
            await answer('/api/status',status(60));await advance(5000);
            let late;
            const old=pending('/api/status')[0];
            old.respond({ok:true,status:200,json:()=>new Promise(resolve=>late=resolve)});
            await settle();
            document.hidden=true;events.visibilitychange();sleep(600000);
            document.hidden=false;events.visibilitychange();await settle();
            assert.equal(value(),'---');
            assert.ok(old.options.signal.aborted);
            assert.equal(pending('/api/status').length,1);
            late(status(65));await settle();
            assert.equal(value(),'---');assert.equal(age(),'Waiting for reading…');
            assert.equal(pending('/api/status').length,1);
            await answer('/api/status',status(20));
            assert.equal(value(),'118');assert.equal(age(),'Updated 20s ago');
            assert.equal(pending('/api/status').length,0);
        ''')

    def test_rapid_returns_coalesce_behind_one_replacement(self):
        self.run_live(r"""
            await answer(api,status(0));await advance(5010);
            for(let i=0;i<44;i++){
                hide(true);hide(false);await advance(100);
                assert.equal(pending(api).length,1);
            }
            assert.deepEqual(reads().map(r=>r.at),[0,5000,5010]);
            assert.ok(reads()[1].options.signal.aborted);
            await advance(100); // One queued return when the cooldown expires.
            assert.ok(reads()[2].options.signal.aborted);
            assert.deepEqual(reads().map(r=>r.at),[0,5000,5010,9510]);
            pending(api)[0].fail();await settle();
            await advance(490);
            assert.deepEqual(reads().map(r=>r.at),[0,5000,5010,9510,10000]);
        """)

    def test_fast_replacement_does_not_trigger_a_burst_or_publish_after_another_hide(self):
        self.run_live(r"""
            await answer(api,{...status(1),glucose_display_locked:true});await advance(5010);
            const old=reads()[1];old.fail=()=>{};
            hide(true);hide(false);await advance(10);
            hide(true);hide(false);await advance(40);
            reads()[2].reply(status(2));await settle();
            for(let i=0;i<43;i++){hide(true);hide(false);await advance(100);}
            assert.ok(buttons.every(b=>b.disabled));
            assert.deepEqual(reads().map(r=>r.at),[0,5000,5010]);
            await advance(150);
            assert.deepEqual(reads().map(r=>r.at),[0,5000,5010,9510]);
            old.reply(status(3));await settle();
            assert.ok(buttons.every(b=>b.disabled));
            await answer(api,{...status(1),glucose:99});
            assert.equal(value(),'99');assert.ok(buttons.every(b=>!b.disabled));
            await advance(490);await answer(api,status(2));await advance(4500);
            assert.deepEqual(reads().map(r=>r.at),[0,5000,5010,9510,10000]);
        """)

    def test_pending_heartbeat_is_replaced_only_after_resume_cooldown(self):
        self.run_live(r"""
            await answer(api,status(1));await advance(8000);
            hide(true);hide(false);await answer(api,status(2));
            await advance(2000); // Regular heartbeat during the cooldown.
            hide(true);hide(false);await advance(2499);
            assert.deepEqual(reads().map(r=>r.at),[0,5000,8000,10000]);
            await advance(1);assert.ok(reads()[3].options.signal.aborted);
            assert.deepEqual(reads().map(r=>r.at),[0,5000,8000,10000,12500]);
            await answer(api,status(3));await advance(2500);
            assert.equal(reads().at(-1).at,15000);
        """)

    def test_navigation_lock_supersedes_resume_and_its_cancelled_body(self):
        self.run_live(r"""
            await answer(api,status(10));await advance(5000);
            let late;
            pending(api)[0].respond({ok:true,status:200,json:()=>new Promise(resolve=>late=resolve)});
            await settle();hide(true);hide(false);
            context.changeDisplay('next');
            pending('/api/display/next')[0].respond({ok:false,status:409,json:async()=>({locked:true,error:'Locked'})});
            await settle();await answer(api,status(1));
            late(status(2));await settle();
            assert.equal(value(),'118');assert.ok(buttons.every(b=>b.disabled));
            assert.equal(nodes['display-control-status'].textContent,'Locked');
            assert.equal(reads().length,3);
        """)

    def test_diagnostics_outage_keeps_one_request_and_recovers(self):
        self.run_page('debug.html', r'''
            await answer('/api/debug',{failure_count:1});
            let peak=0;for(let i=0;i<120;i++){await advance(500);peak=Math.max(peak,pending('/api/debug').length);}
            assert.equal(peak,1);
            while(!pending('/api/debug').length)await advance(500);
            await answer('/api/debug',{failure_count:2});
            assert.equal(nodes['fail-count'].textContent,'2');
        ''')
