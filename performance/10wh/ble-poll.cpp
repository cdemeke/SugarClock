#include <cassert>
#include <cstdint>
#include "ble_memory_policy.h"
struct Logger {
 template<typename... T> void printf(const char*,T...) {}
 void println(const char*) {}
} Serial;
#if SUGARCLOCK_BLE_COEXIST_TEST
struct { unsigned getFreeHeap() { return 100000; } } ESP;
constexpr int MALLOC_CAP_8BIT=1;
unsigned heap_caps_get_largest_free_block(int) {return 50000;}
#endif
uint32_t now=20000;
uint32_t millis() {return now;}
bool connected=true,enabled=true,networkLease=false,secure=true,suspended=false;
bool queued=false,working=false,responsePending=false;
void* mutex=nullptr;
void (*hook)()=nullptr;
struct Guard {Guard() {if(hook) hook();}};
#include "ble_protocol.h"
scble::Receiver receiver;
uint32_t lastActivity=1000,connectedAt=1000,networkWaitingSince=0,networkReleasedAt=0;
unsigned suspensions=0;
bool ble_is_connected() {return connected;}
void ble_suspend_for_ota() {++suspensions;enabled=false;connected=false;suspended=true;}
#include "lease.inc"

bool disconnect_requested=false;
void disconnect(){disconnect_requested=true;}
void check_idle_disconnect(){
    uint32_t now=millis();
#include "idle.inc"
}

// The clock is online, configured and due for a scheduled fetch.
// Stop at worker submission so no radio or provider timing enters the sample.
#include <cstdio>
#include <algorithm>
#include <atomic>
#include <vector>
using std::max;
bool fetch_running=false,http_paused=false;
std::atomic<bool> fetch_complete{false},configuration_changed{false},force_requested{false};
unsigned fetch_generation=0,polling_source=0,demo_last_update_ms=0;
uint32_t last_poll_ms=0,fetch_wifi_generation=0,dexcom_fallback_seconds=0;
struct AppConfig{bool glucose_enabled=true;int poll_interval_sec=60,data_source=0;};
AppConfig config_snapshot(){return {};}
struct {bool ready(uint32_t){return false;}void complete(uint32_t,int,int,bool,int){}} dexcom_schedule;
bool wifi_is_connected(){return true;}
bool config_has_server(){return true;}
uint32_t wifi_connection_generation(){return 0;}
void http_init(){}
void publish_result(){}
void demo_generate(){}
int last_response_code=0,failure_count=0;
int pdPASS=1,fetch_worker=0;
unsigned started=0;
int xTaskCreate(int,const char*,int,void*,int,void*){started++;return pdPASS;}
#include "poll.inc"

static const uint32_t initial=123456u;
void fragment(uint32_t offset=0) {
    uint8_t packet[20]={};
    scble::header(packet,0,1,offset,120);
    memset(packet+8,1,12);
    assert(receiver.accept(packet,20,now)==(offset==108?scble::Result::Complete:scble::Result::More));
    lastActivity=now;
}
void init(uint32_t start) {
    connected=enabled=secure=true;queued=working=responsePending=networkLease=suspended=false;
    mutex=&connected;networkWaitingSince=0;
    now=start;connectedAt=now-1000;
    started=0;fetch_running=false;
    receiver.reset();fragment();
}
enum Scenario { Partial, Reply, Idle, Disconnected, Pairing, Working, Queued, PartialAndReply };

uint32_t replay(uint32_t phase, uint32_t start=initial, Scenario kind=Partial,
                uint32_t disconnect_at=UINT32_MAX) {
    disconnect_requested=false;
    init(start);
    if(kind==Reply) {receiver.reset();responsePending=true;}
    if(kind==Idle) receiver.reset();
    if(kind==Disconnected) {receiver.reset();connected=false;}
    if(kind==Pairing) {receiver.reset();secure=false;}
    if(kind==Working) {receiver.reset();working=true;}
    if(kind==Queued) {for(int i=1;i<=9;i++)fragment(i*12);queued=true;}
    if(kind==PartialAndReply) {receiver.reset();responsePending=true;fragment();}
    now+=phase;last_poll_ms=now-60000;
    for(uint32_t elapsed=0;elapsed<70000;elapsed+=10,now+=10){
        // Simulate a prompt disconnect callback one tick after idle request (>60000 ms).
        if(connected && (disconnect_requested || now-start>=disconnect_at)) {connected=false;receiver.reset();}
        check_idle_disconnect();
        http_loop();
        if(started) {assert(started==1 && fetch_running);return elapsed;}
    }
    assert(false && "poll was never submitted");
    return UINT32_MAX;
}
int main(){
    for(unsigned phase:{0,5000,9000,10000,10010,15000,20000,30000,50000,59000}) {
       auto x=replay(phase);
       printf("%u: %u; ",phase,x);
       assert(x==replay(phase,0xffffee00u));
    }
    puts("");
    unsigned sum=0;
    std::vector<uint32_t> waits;
    for(unsigned phase=0;phase<60000;phase+=100){
       unsigned x=replay(phase);
       assert(x==replay(phase,0xffffee00u));
       sum+=x;waits.push_back(x);
    }
    std::sort(waits.begin(),waits.end());
    printf("n=%zu, mean=%.2f, median=%.1f, p95=%u, zero=%td\n",
           waits.size(),sum/600.,(waits[299]+waits[300])/2.,waits[569],
           std::count(waits.begin(),waits.end(),0));
    for(uint32_t cutoff:{5100,6000,10000,15000,15100,20000,30000,45100}){
        unsigned sum=0;
        for(unsigned phase=0;phase<60000;phase+=100){
            const unsigned wait=replay(phase,initial,Partial,cutoff);
            if(cutoff<=10000) assert(wait==(phase>=cutoff?0:cutoff-phase));
            sum+=wait;
        }
        printf("cutoff=%u, mean=%.2f\n",cutoff,sum/600.);
    }
    assert(replay(0,initial,Reply)==45000); // pending reply
    assert(replay(0,initial,Idle)==9000); // idle connected
    assert(replay(0,initial,Disconnected)==0); // disconnected
    assert(replay(0,initial,Pairing)==44020); // pairing
    for(auto scenario:{Working,Queued,PartialAndReply}) assert(replay(0,initial,scenario)==45000);
    init(initial);
    for(int i=1;i<=9;i++){now+=10000u;fragment(i*12);}
    assert(receiver.used==120);
    init(initial);
    now+=10001;
    uint8_t p[20]={};scble::header(p,0,1,12,120);
    assert(receiver.accept(p,20,now)==scble::Result::Invalid);
    // A fragment accepted after acquisition samples 'now' but before taking mutex
    // must still block the lease. Simulate a one-tick later timestamp.
    init(initial);now+=9999;hook=[](){now++;fragment(12);hook=nullptr;};
    assert(!ble_acquire_network());
    for(unsigned i=2;i<=5;i++){now+=9000;fragment(i*12);assert(!ble_acquire_network());}
    now+=9000;fragment(72);assert(ble_acquire_network());
}
