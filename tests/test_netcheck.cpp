#include "net_check.h"
#include "http_client.h"
#include "config_manager.h"
#include <atomic>
#include <algorithm>
#include <cassert>
#include <cstdio>
#include <cstring>
#include <functional>
#include <string>

uint32_t now=10000;
unsigned long generation=0;
unsigned long millis() {return now;}
void delay(unsigned long) = delete;
bool eventDuringPass=false;
unsigned long http_fetch_generation() {
 // netcheck_loop() reads this after its own check for events.
 if(eventDuringPass) {eventDuringPass=false;netcheck_configuration_changed();}
 return generation;
}
int responseCode=0;
int http_get_last_response_code() {return responseCode;}
std::atomic<uint32_t> connection_generation{0};
uint32_t wifi_connection_generation() {return connection_generation.load();}
uint32_t responseWifiGeneration=0;
HttpReachabilityResult http_get_reachability_result() {return {responseCode,responseWifiGeneration};}
AppConfig cfg{};
AppConfig& config_get() {return cfg;}
void libre_api_host(char*,size_t) {assert(false);}
bool connected=true;
bool wifi_is_connected() {return connected;}
bool dnsOk=true,dataOk=false,leaseAvailable=true;
unsigned probes=0,leases=0,releases=0;
// One TLS worker or lwIP lookup at a time, run only when a test says so. A blocking
// call on the main loop, a second probe, or an unbalanced lease fails immediately.
std::function<void()> worker;
bool inWorker=false,taskFails=false,glucoseDue=false;
unsigned tasks=0,taskAttempts=0;
uint32_t taskStack=0,dueWindow=0;
bool ble_acquire_network() {
 assert(!inWorker);
 if(!leaseAvailable || leases!=releases) return false;
 ++leases;return true;
}
void ble_release_network() {assert(leases==releases+1);++releases;}
uint32_t glucoseDueIn=0;
bool http_fetch_due_within(uint32_t ms) {dueWindow=std::max(dueWindow,ms);return glucoseDue && glucoseDueIn<=ms;}
constexpr int pdPASS=1;
int xTaskCreate(void (*task)(void*),const char*,uint32_t stack,void*,int,void*) {
 assert(!worker && !inWorker);
 ++taskAttempts;taskStack=stack;
 if(taskFails) return 0;
 ++tasks;worker=[task]{task(nullptr);};return pdPASS;
}
void vTaskDelete(void*) {assert(inWorker);}
unsigned uxTaskGetStackHighWaterMark(void*) {return 0;}
struct {
 // Documented readings as a glucose request starts, less 6 KB that only code can use.
 unsigned free=83000,block=51188;
} heap;
#define MALLOC_CAP_8BIT 4
size_t heap_caps_get_free_size(uint32_t caps) {assert(caps==MALLOC_CAP_8BIT);return heap.free;}
size_t heap_caps_get_minimum_free_size(uint32_t caps) {assert(caps==MALLOC_CAP_8BIT);return heap.free;}
size_t heap_caps_get_largest_free_block(uint32_t caps) {assert(caps==MALLOC_CAP_8BIT);return heap.block;}
#define IRAM_ATTR
void (*allocationFailed)(size_t,uint32_t,const char*)=nullptr;
int heap_caps_register_failed_alloc_callback(void (*hook)(size_t,uint32_t,const char*)) {allocationFailed=hook;return 0;}
void finish_worker() {
 assert(worker);
 auto run=worker;worker=nullptr;inWorker=true;run();inWorker=false;
}

enum class Failure { None, Lookup, Begin, Packet, Write, Send };
struct {
    Failure failure = Failure::None;
    unsigned lookups = 0, opens = 0, sends = 0, polls = 0, stops = 0;
    int replySize = 48;
    bool open = false, unread = false;
    bool invalidateOnReceive = false;
} udp;

// WiFi.hostByName() and getaddrinfo() are deliberately missing: both block their caller.
struct IPAddress { uint32_t value; explicit IPAddress(uint32_t address): value(address) {} };
std::string lookedUp, connectedTo;
unsigned long probeLimitMs = 0;
uint32_t providerAddress = 0x04030201, connectedAddress = 0;
using err_t = int;
enum : err_t { ERR_OK = 0, ERR_MEM = -1, ERR_INPROGRESS = -5 };
constexpr int LWIP_DNS_ADDRTYPE_IPV4 = 0;
struct ip4_addr_t { uint32_t addr; };
struct ip_addr_t { ip4_addr_t ip4; };
const ip4_addr_t* ip_2_ip4(const ip_addr_t* address) {return &address->ip4;}
bool dnsCached = false, dnsTableFull = false;
unsigned lookupsStarted = 0;
// Runs in the lwIP task: nothing here may take a lease or start another probe.
err_t dns_gethostbyname_addrtype(const char* host, ip_addr_t* address,
                                 void (*found)(const char*, const ip_addr_t*, void*), void* arg, int type) {
    assert(inWorker && type == LWIP_DNS_ADDRTYPE_IPV4);
    lookedUp = host;
    if (dnsTableFull) return ERR_MEM;
    bool ok = dnsOk;
    if (!strcmp(host, "pool.ntp.org")) {
        ++udp.lookups;
        ok = udp.failure != Failure::Lookup;
    }
    const ip_addr_t answer{{strcmp(host, "pool.ntp.org") ? providerAddress : 0x04030201}};
    if (dnsCached && ok) {
        *address = answer;
        return ERR_OK;
    }
    found(host, ok ? &answer : nullptr, arg);
    return ERR_INPROGRESS;
}
static void begin_lookup(void*);
std::function<void()> lwipCall; // Work queued for the lwIP task beside a running TLS probe.
err_t tcpip_try_callback(void (*run)(void*), void* arg) {
    assert(!inWorker);
    if (run != begin_lookup) {
        if (taskFails) return ERR_MEM;
        lwipCall = [run, arg] {run(arg);};
        return ERR_OK;
    }
    assert(!worker);
    ++taskAttempts;
    taskStack = 0;
    if (taskFails) return ERR_MEM;
    ++tasks;
    ++lookupsStarted;
    worker = [run, arg] {run(arg);};
    return ERR_OK;
}
struct tcp_pcb { tcp_pcb* next; ip_addr_t remote_ip; uint16_t remote_port; };
tcp_pcb* tcp_active_pcbs = nullptr;
std::string aborted;
void tcp_abort(tcp_pcb* pcb) {
    for (tcp_pcb** at = &tcp_active_pcbs; *at; at = &(*at)->next) {
        if (*at == pcb) {*at = pcb->next;break;}
    }
    aborted += std::to_string(pcb->remote_ip.ip4.addr) + ":" + std::to_string(pcb->remote_port) + " ";
}
bool memoryRunsOut = false;
struct WiFiClientSecure {
    unsigned long handshake = 120; // The framework default outlasts the watchdog.
    void setInsecure() {}
    void setTimeout(int seconds) {timeout = seconds;}
    void setHandshakeTimeout(unsigned long seconds) {handshake = seconds;}
    unsigned long timeout = 30;
    // connect() with only a hostname is deliberately missing: it blocks on another
    // lookup, for up to 15 s, with the network lease held.
    bool connect(IPAddress address, int port, const char* host, const char*, const char*, const char*) {
        assert(inWorker && leases == releases + 1);
        assert(port == 443 && (timeout + handshake) * 1000 < 30000);
        connectedAddress = address.value;
        connectedTo = host;
        probeLimitMs = (timeout + handshake) * 1000;
        ++probes;
        if (memoryRunsOut) allocationFailed(16717, MALLOC_CAP_8BIT, "calloc");
        return dataOk;
    }
    void stop() {}
};
struct NtpSocket {
    bool begin(int port) {
        assert(!inWorker && !udp.open && port == 0);
        udp.open = true; // Even failed setup may need cleanup.
        ++udp.opens;
        return udp.failure != Failure::Begin;
    }
    bool beginPacket(IPAddress address, int port) {
        assert(udp.open && port == 123 && address.value == 0x04030201);
        return udp.failure != Failure::Packet;
    }
    bool sendRequest(IPAddress address, int port, const uint8_t (&packet)[48]) {
        assert(packet[0] == 0x23);
        if (begin(0) && beginPacket(address, port) && udp.failure != Failure::Write) {
            ++udp.sends;
            if (udp.failure != Failure::Send) return true;
        }
        stop();
        return false;
    }
    int receive() {
        assert(udp.open);
        ++udp.polls;
        if (udp.invalidateOnReceive) netcheck_configuration_changed();
        udp.unread = false;
        return udp.replySize;
    }
    void stop() {
        assert(udp.open);
        ++udp.stops;
        udp.open = udp.unread = false;
    }
};

#include "../src/net_check.cpp"
enum WiFiEvent_t { ARDUINO_EVENT_WIFI_STA_CONNECTED,
                  ARDUINO_EVENT_WIFI_STA_DISCONNECTED, ARDUINO_EVENT_WIFI_STA_GOT_IP };
struct WiFiEventInfo_t {struct {int reason=0;} wifi_sta_disconnected;};
bool assoc_done=false;
int last_disconnect_reason=0;
unsigned disconnect_count=0;
#include "wifi_event.inc"

// One main-loop pass. If it hands a probe to the worker, let that finish at once
// and collect it, so each call still advances the run by one stage.
void run_pass() {
 netcheck_loop();
 if(worker) {finish_worker();netcheck_loop();}
}
void finish_probes() {
 now+=SETTLE_MS;
 for(unsigned i=0;i<4;++i) run_pass();
}

void test_provider_recovery() {
 netcheck_init();run_pass();finish_probes();
 assert(!strcmp(netcheck_data_host(),"example.test"));
 assert(!netcheck_running() && netcheck_data()==NC_FAIL);
 assert(probes==1 && leases==releases);
 assert(strstr(netcheck_summary(),"cannot reach") && !strstr(netcheck_summary(),"blocked"));
 // Old unpublished/current-source-unknown success cannot clear a failed probe.
 responseCode=200;run_pass();assert(netcheck_data()==NC_FAIL);
 // A completed real fetch recovers immediately, without another TLS probe or
 // waiting for the diagnostic interval. No glucose value is needed here.
 ++generation;run_pass();
 assert(netcheck_data()==NC_OK && netcheck_dns()==NC_OK && !netcheck_has_problem());
 assert(probes==1);
 // Periodic diagnostics retain same-source evidence while rechecking time.
 netcheck_request();finish_probes();
 assert(netcheck_data()==NC_OK && netcheck_dns()==NC_OK && probes==1);

 // Source changes discard the previous HTTP success, and wait for evidence
 // from the newly configured source. A new authentication failure still proves
 // reachability without claiming that provider authentication succeeded.
 cfg.data_source=1;netcheck_configuration_changed();run_pass();
 assert(!strcmp(netcheck_data_host(),"shareous1.dexcom.com"));
 assert(netcheck_data()==NC_UNKNOWN && !netcheck_summary()[0]);
 finish_probes();assert(netcheck_data()==NC_FAIL && probes==2);
 responseCode=401;++generation;run_pass();assert(netcheck_data()==NC_OK);

 // New successful traffic arriving during settle bypasses redundant DNS/TLS.
 netcheck_configuration_changed();run_pass();
 responseCode=200;++generation;run_pass();
 assert(netcheck_data()==NC_OK);dnsOk=false;
 finish_probes();assert(probes==2);
 assert(netcheck_data()==NC_OK && netcheck_dns()==NC_OK);dnsOk=true;
 assert(!netcheck_running());

 // A reconnect cannot reuse reachability from the old Wi-Fi connection.
 connected=false;run_pass();connected=true;run_pass();
 finish_probes();assert(netcheck_data()==NC_FAIL && probes==3);
 responseCode=-1;++generation;run_pass();assert(netcheck_data()==NC_UNKNOWN);
 responseCode=200;++generation;run_pass();assert(netcheck_data()==NC_OK);

 // Synthetic readings cannot establish real source reachability.
 cfg.data_source=2;netcheck_configuration_changed();run_pass();
 assert(!netcheck_data_host()[0]);
 ++generation;run_pass();assert(netcheck_data()==NC_UNKNOWN);
 // Source invalidation also works while disconnected.
 connected=false;cfg.data_source=0;netcheck_configuration_changed();run_pass();
 assert(netcheck_data()==NC_UNKNOWN && !netcheck_running());
 connected=true;run_pass();finish_probes();
 assert(netcheck_data()==NC_FAIL && probes==4);
 assert(leases==releases && !strcmp(netcheck_data_host(),"example.test"));

 // A disconnect/reconnect completely hidden while network work gates the main
 // loop still retires evidence, even though every sampled connected value is true.
 responseCode=200;++generation;run_pass();assert(netcheck_data()==NC_OK);
 unsigned before=leases;
 on_wifi_event(ARDUINO_EVENT_WIFI_STA_DISCONNECTED,{});
 on_wifi_event(ARDUINO_EVENT_WIFI_STA_GOT_IP,{});
 assert(connected && leases==before); // Event task only signals; no probes.
 run_pass();assert(netcheck_data()==NC_UNKNOWN && netcheck_dns()==NC_UNKNOWN);
 netcheck_request();assert(netcheck_data()==NC_UNKNOWN); // Cannot reuse old OK.
 // The old worker can publish only after invalidation has been consumed. Its
 // HTTP 200 belongs to the old connection even though its result generation is new.
 ++generation;run_pass();assert(netcheck_data()==NC_UNKNOWN);
 assert(connection_generation==2 && responseWifiGeneration==0);
 finish_probes();assert(netcheck_data()==NC_FAIL && probes==5);

 // A transport failure retires previous success without asserting a particular
 // network cause or initiating an additional immediate Bluetooth interruption.
 responseWifiGeneration=wifi_connection_generation();
 responseCode=200;++generation;run_pass();assert(netcheck_data()==NC_OK);
 responseCode=-1;++generation;run_pass();
 assert(netcheck_data()==NC_UNKNOWN && netcheck_dns()==NC_UNKNOWN);
 assert(!netcheck_summary()[0] && !netcheck_running() && probes==5);
 netcheck_request();finish_probes();assert(netcheck_data()==NC_FAIL && probes==6);
 assert(leases==releases);
 // A result that finished before the event but is published afterward must
 // likewise never be attributed to the new connection (even with the same IP).
 responseCode=200;responseWifiGeneration=wifi_connection_generation();
 on_wifi_event(ARDUINO_EVENT_WIFI_STA_GOT_IP,{});
 run_pass();++generation;run_pass();assert(netcheck_data()==NC_UNKNOWN);
 responseWifiGeneration=wifi_connection_generation();++generation;run_pass();
 assert(netcheck_data()==NC_OK && netcheck_dns()==NC_OK);

 // A failed provider result between successful DNS and the data probe must not
 // discard DNS evidence and finish silently with UNKNOWN for 15 minutes.
 netcheck_init();run_pass();now+=SETTLE_MS;run_pass();
 run_pass();assert(step==STEP_DATA && netcheck_dns()==NC_OK);
 dataOk=true;before=probes;
 responseCode=-1;++generation;run_pass();
 assert(step==STEP_NTP && netcheck_dns()==NC_OK && netcheck_data()==NC_OK);
 run_pass();assert(!netcheck_running() && probes==before+1);
 assert(strstr(netcheck_summary(),"all reachable"));

 // The same interleaving after the direct TLS probe retains both direct results
 // and never repeats an already completed TLS operation.
 netcheck_init();run_pass();now+=SETTLE_MS;run_pass();run_pass();
 before=probes;run_pass();assert(step==STEP_NTP && probes==before+1);
 ++generation;run_pass();
 assert(!netcheck_running() && probes==before+1);
 assert(netcheck_dns()==NC_OK && netcheck_data()==NC_OK);
 assert(strstr(netcheck_summary(),"all reachable"));

 // If HTTP success skipped the probes, a later failure must resume the missing
 // stages, not claim direct evidence that was never gathered.
 netcheck_init();run_pass();responseCode=200;++generation;run_pass();
 now+=SETTLE_MS;run_pass();assert(step==STEP_NTP);
 responseCode=-1;++generation;before=probes;run_pass();
 assert(step==STEP_DATA && netcheck_dns()==NC_OK && netcheck_data()==NC_UNKNOWN);
 run_pass();run_pass();
 assert(!netcheck_running() && probes==before+1);
 assert(strstr(netcheck_summary(),"all reachable"));
}

// Stop just before the first NTP pass, with no reply available by default.
void prepare_ntp(bool providerAlreadyReached = false) {
    assert(!udp.open);
    udp = {};
    udp.replySize = 0;
    now = 10000;
    dataOk = connected = true;
    responseWifiGeneration = wifi_connection_generation();
    netcheck_init();
    run_pass();
    if (providerAlreadyReached) {
        responseCode = 200;
        ++generation;
        run_pass();
    }
    now += SETTLE_MS;
    run_pass();
    if (!providerAlreadyReached) {
        run_pass();
        run_pass();
    }
    assert(step == STEP_NTP && !udp.opens && netcheck_ntp() == NC_UNKNOWN);
}

void test_udp_while_busy() {
    // A short pause neither receives nor resends. The original reply is valid.
    prepare_ntp();
    finish_probes();
    udp.replySize = 48;
    now += 100;
    netcheck_while_busy();
    assert(udp.open && udp.polls == 1);
    netcheck_loop();
    assert(netcheck_ntp() == NC_OK && udp.sends == 1 && udp.stops == 1);

    // A long update must not retain UDP buffers or accept a queued late reply.
    prepare_ntp();
    now = UINT32_MAX - SETTLE_MS - 999;
    finish_probes();
    udp.replySize = 48;
    now += 2999;
    netcheck_while_busy();
    assert(udp.open && udp.polls == 1);
    ++now;
    netcheck_while_busy();
    assert(!udp.open && udp.stops == 1 && netcheck_ntp() == NC_UNKNOWN);
    now += 57000;
    netcheck_while_busy();
    netcheck_loop();
    assert(netcheck_ntp() == NC_FAIL && udp.sends == 1 && udp.polls == 1 && udp.stops == 1);

    // A provider failure can invalidate skipped stages before timeout publication.
    prepare_ntp(true);
    finish_probes();
    now += 3000;
    netcheck_while_busy();
    responseCode = -1;
    ++generation;
    udp.replySize = 48;
    finish_probes();
    assert(netcheck_ntp() == NC_OK && udp.sends == 2 && udp.stops == 2);

    // Callbacks invalidate immediately but only the main loop closes the socket.
    prepare_ntp();
    finish_probes();
    on_wifi_event(ARDUINO_EVENT_WIFI_STA_DISCONNECTED, {});
    on_wifi_event(ARDUINO_EVENT_WIFI_STA_GOT_IP, {});
    assert(udp.open);
    netcheck_while_busy();
    assert(!udp.open && udp.stops == 1 && udp.polls == 1);
    netcheck_loop();
    assert(step == STEP_WAIT_SETTLE && netcheck_ntp() == NC_UNKNOWN);

    // A sampled disconnect must also survive a reconnect before the next probe.
    prepare_ntp();
    finish_probes();
    connected = false;
    netcheck_while_busy();
    connected = true;
    netcheck_loop();
    assert(udp.stops == 1 && udp.sends == 1 && step == STEP_WAIT_SETTLE);

    // A settings event during the receive must beat a seemingly valid reply.
    prepare_ntp();
    finish_probes();
    now += 20;
    udp.replySize = 48;
    udp.invalidateOnReceive = true;
    netcheck_loop();
    assert(udp.stops == 1 && netcheck_ntp() == NC_UNKNOWN && !netcheck_last_run_ms());
    netcheck_loop();
    assert(step == STEP_WAIT_SETTLE && !netcheck_summary()[0]);
}

void test_udp_timing() {
    for (unsigned arrival : {1527u, 5000u}) {
        prepare_ntp();
        now = UINT32_MAX - 999; // Cross the ESP32 millis() rollover while waiting.
        const unsigned finish = arrival == 1527 ? 1540 : 3000;
        for (unsigned elapsed = 0; elapsed <= finish; ++elapsed, ++now) {
            if (elapsed == arrival) udp.replySize = 48;
            const unsigned before = udp.polls;
            run_pass();
            assert(udp.polls == before + (elapsed < 3000 && elapsed % 20 == 0));
            if (elapsed < finish) {
                assert(udp.open && netcheck_running() && netcheck_ntp() == NC_UNKNOWN);
                assert(!netcheck_last_run_ms() && !netcheck_has_problem());
            } else {
                assert(!netcheck_running() && netcheck_last_run_ms() == now);
                assert(netcheck_ntp() == (arrival == 1527 ? NC_OK : NC_FAIL));
            }
        }
        assert(udp.lookups == 1 && udp.opens == 1 && udp.sends == 1 && udp.stops == 1);
    }
    // Recovery after the dropped reply, without reconnecting.
    assert(strstr(netcheck_summary(), "UDP 123"));
    udp.replySize = 48;
    netcheck_request();
    finish_probes();
    assert(netcheck_ntp() == NC_OK && udp.stops == 2 && !netcheck_has_problem());

    prepare_ntp();
    udp.unread = true;
    udp.replySize = 12;
    run_pass();
    assert(udp.open && !udp.unread && netcheck_ntp() == NC_UNKNOWN);
    udp.replySize = 48;
    now += 20;
    run_pass();
    assert(netcheck_ntp() == NC_OK && udp.polls == 2 && udp.stops == 1);

    // The first pass after a long gate must expire the request before polling.
    prepare_ntp();
    run_pass();
    now += 6000;
    udp.replySize = 48;
    run_pass();
    assert(netcheck_ntp() == NC_FAIL && udp.polls == 1 && udp.stops == 1);

    // Finishing exactly at rollover still schedules a periodic retry.
    prepare_ntp();
    now = UINT32_MAX - 2999;
    run_pass();
    now += 3000;
    run_pass();
    assert(now == 0 && netcheck_ntp() == NC_FAIL);
    now += RERUN_INTERVAL_MS + 1;
    run_pass();
    assert(step == STEP_WAIT_SETTLE);
}

void test_udp_cleanup() {
    for (auto failure : {Failure::Lookup, Failure::Begin, Failure::Packet, Failure::Write, Failure::Send}) {
        prepare_ntp();
        udp.failure = failure;
        run_pass();
        assert(!netcheck_running() && netcheck_ntp() == NC_FAIL && !udp.polls);
        assert(!udp.open && udp.stops == (failure == Failure::Lookup ? 0u : 1u));
        assert(udp.sends == (failure == Failure::Send ? 1u : 0u));
    }

    prepare_ntp();
    run_pass();
    connected = false;
    run_pass();
    assert(!netcheck_running() && udp.stops == 1);

    prepare_ntp();
    run_pass();
    netcheck_request();
    assert(step == STEP_WAIT_SETTLE && udp.stops == 1);

    prepare_ntp();
    run_pass();
    netcheck_init();
    assert(!netcheck_running() && udp.stops == 1);

    prepare_ntp();
    run_pass();
    on_wifi_event(ARDUINO_EVENT_WIFI_STA_DISCONNECTED, {});
    on_wifi_event(ARDUINO_EVENT_WIFI_STA_GOT_IP, {});
    assert(udp.open && !udp.stops); // Callbacks only signal the main loop.
    now += 4000;
    run_pass();
    assert(step == STEP_WAIT_SETTLE && udp.stops == 1 && netcheck_ntp() == NC_UNKNOWN);
}

void test_udp_provider_changes() {
    prepare_ntp(true);
    run_pass();
    const unsigned before = probes;
    responseCode = -1;
    ++generation;
    run_pass(); // Resume skipped DNS/TLS and abandon the pending socket.
    assert(udp.stops == 1 && step == STEP_DATA && netcheck_dns() == NC_OK);
    run_pass();
    run_pass();
    assert(probes == before + 1 && udp.sends == 2 && udp.open);

    // With direct evidence, provider traffic must leave that second socket alone.
    responseCode = 401;
    ++generation;
    run_pass();
    responseCode = -1;
    ++generation;
    now += 20;
    run_pass();
    assert(netcheck_dns() == NC_OK && netcheck_data() == NC_OK);
    assert(udp.open && udp.stops == 1 && udp.sends == 2 && probes == before + 1);

    cfg.data_source = 1;
    netcheck_configuration_changed();
    assert(udp.open);
    run_pass();
    assert(udp.stops == 2 && step == STEP_WAIT_SETTLE && netcheck_data() == NC_UNKNOWN);
}

// Reach the first DNS lookup of a new run, started but not finished.
void start_lookup() {
    assert(!worker && !udp.open);
    udp = {};
    now = 10000;
    cfg.data_source = 0;
    dnsOk = dataOk = connected = leaseAvailable = true;
    taskFails = glucoseDue = false;
    netcheck_init();
    netcheck_loop();
    now += SETTLE_MS;
    netcheck_loop();
    netcheck_loop();
    assert(worker && step == STEP_DNS && taskStack == 0);
}

void start_tls() {
    start_lookup();
    finish_worker();
    netcheck_loop();
    netcheck_loop();
    assert(worker && step == STEP_DATA && leases == releases + 1 && taskStack == 12288);
}

void test_loop_keeps_running() {
    // Silent DNS: 14 s of passes start nothing else and claim nothing.
    start_lookup();
    unsigned before = tasks;
    for (int i = 0; i < 1400; ++i, now += 10) netcheck_loop();
    assert(tasks == before && netcheck_running() && netcheck_dns() == NC_UNKNOWN);
    assert(!netcheck_has_problem() && leases == releases); // Bluetooth stays up for DNS.
    dnsOk = false;
    finish_worker();
    assert(netcheck_dns() == NC_UNKNOWN); // Only the main loop publishes.
    netcheck_loop();
    assert(netcheck_dns() == NC_FAIL && !netcheck_running() && netcheck_has_problem());

    // Blocked port or unanswered handshake, for the whole time limit.
    start_tls();
    before = tasks;
    for (int i = 0; i < 2100; ++i, now += 10) netcheck_loop();
    assert(tasks == before && netcheck_data() == NC_UNKNOWN && leases == releases + 1);
    dataOk = false;
    finish_worker();
    assert(leases == releases); // Released without waiting for another netcheck pass.
    run_pass();
    assert(netcheck_data() == NC_FAIL && netcheck_dns() == NC_OK);
    run_pass();
    assert(netcheck_ntp() == NC_OK && !netcheck_running());

    // The NTP lookup does not block either, and the reply is still polled afterwards.
    prepare_ntp();
    netcheck_loop();
    assert(worker && lookedUp != "pool.ntp.org" && !udp.opens && !ntp_pending);
    now += 14000;
    netcheck_loop();
    assert(!udp.opens && netcheck_ntp() == NC_UNKNOWN);
    finish_worker();
    netcheck_loop();
    assert(udp.open && netcheck_ntp() == NC_UNKNOWN); // The 3 s wait starts here.
    now += 20;
    udp.replySize = 48;
    netcheck_loop();
    assert(netcheck_ntp() == NC_OK && !udp.open);
}

void test_stale_results() {
    // Reconnect while DNS is silent. The old answer finishes during the new run,
    // at the same stage, and must not be credited to the new connection.
    for (bool oldAnswer : {false, true}) {
        start_lookup();
        on_wifi_event(ARDUINO_EVENT_WIFI_STA_DISCONNECTED, {});
        on_wifi_event(ARDUINO_EVENT_WIFI_STA_GOT_IP, {});
        netcheck_loop();
        now += SETTLE_MS;
        for (int i = 0; i < 5; ++i) netcheck_loop();
        assert(step == STEP_DNS); // The stubs assert there is no second probe.
        dnsOk = oldAnswer;
        finish_worker();
        netcheck_loop();
        assert(step == STEP_DNS && netcheck_dns() == NC_UNKNOWN && worker);
        dnsOk = !oldAnswer;
        finish_worker();
        netcheck_loop();
        assert(netcheck_dns() == (oldAnswer ? NC_FAIL : NC_OK));
    }

    // A changed source rewrites data_host under the worker. It keeps its own copy,
    // and neither its host nor its result reaches the new source.
    start_tls();
    cfg.data_source = 1;
    netcheck_configuration_changed();
    netcheck_loop();
    assert(!strcmp(netcheck_data_host(), "shareous1.dexcom.com") && leases == releases + 1);
    dataOk = false;
    finish_worker();
    assert(connectedTo == "example.test" && leases == releases);
    now += SETTLE_MS;
    netcheck_loop();
    netcheck_loop();
    assert(netcheck_data() == NC_UNKNOWN && worker);
    finish_worker();
    assert(lookedUp == "shareous1.dexcom.com");
    dataOk = true;
    netcheck_loop();
    run_pass();
    assert(connectedTo == "shareous1.dexcom.com" && netcheck_data() == NC_OK && leases == releases);

    // Wi-Fi drops and stays down: the lease comes back and nothing is reported.
    start_tls();
    connected = false;
    netcheck_loop();
    dataOk = false;
    finish_worker();
    assert(leases == releases);
    for (int i = 0; i < 5; ++i) netcheck_loop();
    assert(!worker && !netcheck_running() && netcheck_data() == NC_UNKNOWN);
    assert(!netcheck_has_problem());

    // A sampled drop without an event also retires the old answer.
    start_lookup();
    connected = false;
    netcheck_loop();
    connected = true;
    netcheck_loop();
    now += SETTLE_MS;
    netcheck_loop();
    dnsOk = false;
    finish_worker();
    netcheck_loop();
    assert(netcheck_dns() == NC_UNKNOWN && worker);
    finish_worker();
    netcheck_loop();

    // Glucose arrives while DNS is silent. The late failure cannot override it.
    start_lookup();
    responseWifiGeneration = wifi_connection_generation();
    responseCode = 200;
    ++generation;
    netcheck_loop();
    assert(step == STEP_NTP && netcheck_dns() == NC_OK);
    dnsOk = false;
    finish_worker();
    run_pass();
    assert(netcheck_dns() == NC_OK && netcheck_ntp() == NC_OK && !netcheck_has_problem());

    // OTA or a long request gates the loop after the worker ends. Nothing is lost.
    start_tls();
    finish_worker();
    assert(leases == releases);
    now += 120000;
    netcheck_loop();
    assert(netcheck_data() == NC_OK);
}

void test_task_creation_failure() {
    for (bool tls : {false, true}) {
        if (tls) {
            start_tls();
            finish_worker();
            netcheck_init();
            netcheck_loop();
            now += SETTLE_MS;
            netcheck_loop();
            netcheck_loop();
            finish_worker();
            netcheck_loop();
        } else {
            start_lookup();
            finish_worker();
            netcheck_init();
            netcheck_loop();
            now += SETTLE_MS;
            netcheck_loop();
        }
        const uint32_t began = now = UINT32_MAX - 5000; // Back off across the rollover.
        step_ready_ms = data_address_ms = began;
        const unsigned before = taskAttempts, leasesBefore = leases;
        taskFails = true;
        for (; now - began < 180000; now += 10) {
            netcheck_loop();
            assert(leases == releases);
        }
        // TLS waits longer each time because every attempt pauses Bluetooth.
        assert(taskAttempts == before + (tls ? 2 : 3) && leases == leasesBefore + (tls ? 2 : 0));
        assert(!netcheck_has_problem()); // Low memory is not a network failure.
        netcheck_request(); // A restarted run does not shorten the wait.
        taskFails = false;
        now += SETTLE_MS;
        netcheck_loop();
        now = began + 180000;
        for (int i = 0; i < 4; ++i) run_pass();
        assert(!netcheck_running() && netcheck_dns() == NC_OK && netcheck_data() == NC_OK);
    }
}

void test_low_memory() {
    // A handshake that cannot get its buffers must not be reported as a blocked provider.
    for (bool fragmented : {false, true}) {
        start_lookup();
        finish_worker();
        netcheck_loop();
        const auto healthy = heap;
        if (fragmented) heap.block = 29999; else heap.free = 69999;
        const unsigned before = taskAttempts, leasesBefore = leases;
        const uint32_t began = now;
        for (; now - began < 3600000; now += 100) {
            netcheck_loop();
            assert(leases == releases && (!worker || taskStack == 0)); // Never the TLS worker.
            if (worker) finish_worker();
        }
        // At 0, 1, 3, 7, 15, 30 and 45 minutes, rather than 60 Bluetooth pauses an hour.
        // The last four first look up an address that has become too old to use.
        assert(taskAttempts == before + 4 && leases == leasesBefore + 7);
        assert(netcheck_data() == NC_UNKNOWN && !netcheck_has_problem());

        // Reconnecting still gets a prompt lookup. Once memory returns, so does TLS.
        connected = false;
        netcheck_loop();
        connected = true;
        netcheck_loop();
        now += SETTLE_MS;
        netcheck_loop();
        now += 60000;
        netcheck_loop();
        assert(worker && taskStack == 0);
        heap = healthy;
        finish_worker();
        netcheck_loop();
        run_pass();
        run_pass();
        assert(!netcheck_running() && netcheck_data() == NC_OK && leases == releases);
    }
}

void test_event_during_the_pass() {
    // Wi-Fi and settings events come from other tasks, so one can land after the
    // pass has checked for them. The old answer must not be published, nor a new
    // probe started for the old network.
    for (bool tls : {false, true}) {
        if (tls) start_tls(); else start_lookup();
        dnsOk = dataOk = false;
        finish_worker();
        eventDuringPass = true;
        const unsigned before = taskAttempts;
        netcheck_loop();
        assert(!eventDuringPass && taskAttempts == before && leases == releases);
        assert(!netcheck_has_problem() && !netcheck_last_run_ms());
        netcheck_loop();
        assert(step == STEP_WAIT_SETTLE && !netcheck_has_problem());
        dnsOk = dataOk = true;
        finish_probes();
        assert(!netcheck_running() && netcheck_data() == NC_OK && !netcheck_has_problem());
    }
}

void test_repeated_reconnects() {
    // A link that flaps while the old TLS probe is stuck: one worker, one lease, no backlog.
    start_tls();
    const unsigned before = tasks, leasesBefore = leases;
    for (int i = 0; i < 20; ++i, now += 1000) {
        on_wifi_event(ARDUINO_EVENT_WIFI_STA_DISCONNECTED, {});
        connected = false;
        netcheck_while_busy(); // The held lease keeps main.cpp on this path.
        on_wifi_event(ARDUINO_EVENT_WIFI_STA_GOT_IP, {});
        connected = true;
        netcheck_while_busy();
    }
    assert(tasks == before && leases == leasesBefore && leases == releases + 1);
    dataOk = false;
    finish_worker();
    netcheck_loop();
    assert(leases == releases && netcheck_data() == NC_UNKNOWN && !netcheck_has_problem());
    dataOk = true;
    finish_probes();
    assert(!netcheck_running() && netcheck_data() == NC_OK && tasks == before + 3);
}

void test_tls_time_limit_is_enforced() {
    // A server that never stops sending outlasts the TLS library's own limit. Only that
    // connection is aborted, on lwIP's task, and the worker then releases the network.
    for (bool hurried : {false, true}) {
        if (hurried) {
            start_lookup();
            finish_worker();
            netcheck_loop();
            glucoseDue = true;
            now = step_ready_ms + 120000;
            netcheck_loop();
            assert(worker && leases == releases + 1);
        } else {
            start_tls();
        }
        const uint32_t limit = hurried ? 12000 : 22000;
        tcp_pcb provider{nullptr, {{providerAddress}}, 443};
        tcp_pcb page{&provider, {{providerAddress}}, 50000}, other{&page, {{0x01010101}}, 443};
        tcp_active_pcbs = &other;
        aborted.clear();
        const uint32_t began = now;
        for (; now - began < limit; now += 100) netcheck_while_busy();
        assert(!lwipCall);
        taskFails = true; // lwIP's queue is full: try again, but not on every pass.
        netcheck_while_busy();
        taskFails = false;
        netcheck_while_busy();
        assert(!lwipCall && worker);
        now += 1000;
        netcheck_while_busy();
        assert(lwipCall && worker && leases == releases + 1);
        lwipCall();
        lwipCall = nullptr;
        assert(aborted == std::to_string(providerAddress) + ":443 ");
        dataOk = false;
        finish_worker();
        assert(leases == releases);
        run_pass();
        assert(netcheck_data() == NC_FAIL); // Still a useful diagnosis.
        now += 5000;
        netcheck_while_busy();
        assert(!lwipCall); // Nothing left to abort.
    }

    // The probe ends just before lwIP gets to the request. A glucose request may
    // already be using the same address, so its connection must be left alone.
    for (bool nextProbe : {false, true}) {
        start_tls();
        now += 22000;
        netcheck_while_busy();
        assert(lwipCall);
        finish_worker();
        auto late = lwipCall;
        lwipCall = nullptr;
        if (nextProbe) start_tls();
        tcp_pcb glucose{nullptr, {{providerAddress}}, 443};
        tcp_active_pcbs = &glucose;
        aborted.clear();
        late();
        assert(aborted.empty() && tcp_active_pcbs == &glucose);
        if (nextProbe) finish_worker();
        tcp_active_pcbs = nullptr;
    }

    // A probe that never started leaves nothing to enforce.
    start_lookup();
    finish_worker();
    netcheck_loop();
    heap.free = 50000;
    netcheck_loop();
    heap.free = 83000;
    assert(!worker && leases == releases);
    now += 30000;
    netcheck_while_busy();
    assert(!lwipCall);
    now += PROBE_RETRY_MS;
    finish_probes();
    assert(!netcheck_running() && leases == releases);
}

void test_glucose_goes_first() {
    start_lookup();
    finish_worker();
    netcheck_loop();
    // Due but unable to start, as when Libre waits for network time. The diagnosis
    // is not put off forever, and the network comes back within 11 s, not 21 s.
    glucoseDue = true;
    dueWindow = 0;
    unsigned before = leases;
    const uint32_t began = step_ready_ms;
    for (; now - began < 120000; now += 100) netcheck_loop();
    assert(!worker && leases == before && netcheck_running());
    // The window covers the longest time the probe can hold the lease.
    assert(dueWindow >= 6000 + 15000);
    netcheck_loop();
    assert(worker && leases == before + 1);
    finish_worker();
    assert(probeLimitMs == 11000);

    // Frequent polling leaves gaps too short for a full probe. After a minute the
    // short one uses such a gap, but never starts just before a scheduled request.
    start_lookup();
    finish_worker();
    netcheck_loop();
    glucoseDue = true;
    glucoseDueIn = 11000;
    before = leases;
    for (; now - step_ready_ms < 90000; now += 100) netcheck_loop();
    assert(!worker && leases == before);
    glucoseDueIn = 13000;
    netcheck_loop();
    assert(worker && leases == before + 1);
    finish_worker();
    assert(probeLimitMs == 11000);
    glucoseDueIn = 0;

    start_lookup();
    finish_worker();
    netcheck_loop();
    glucoseDue = true;
    netcheck_loop();
    glucoseDue = false; // The request finished without reaching the provider.
    netcheck_loop();
    assert(worker);
    finish_worker();
    assert(probeLimitMs == 21000); // Nothing is waiting: allow for a slow provider.
    netcheck_loop();
    assert(netcheck_data() == NC_OK && leases == releases);
}

void test_lookups_add_no_task() {
    // A lookup can last 14 s while glucose is fetched, so it must not hold a task stack.
    for (bool cached : {false, true}) {
        dnsCached = cached;
        prepare_ntp();
        glucoseDue = true;
        const unsigned before = lookupsStarted, leasesBefore = leases;
        netcheck_loop();
        assert(worker && taskStack == 0 && lookupsStarted == before + 1 && leases == leasesBefore);
        finish_worker();
        glucoseDue = false;
        udp.replySize = 48;
        netcheck_loop();
        assert(netcheck_ntp() == NC_OK && !netcheck_running());
    }
    dnsCached = false;
}

void test_out_of_memory_is_not_a_network_failure() {
    // Memory can also run out after the probe has started.
    start_tls();
    dataOk = false;
    memoryRunsOut = true;
    const unsigned before = leases;
    const uint32_t began = now;
    for (; now - began < 180000; now += 100) {
        netcheck_loop();
        if (worker) finish_worker();
        assert(leases == releases && netcheck_data() == NC_UNKNOWN && !netcheck_has_problem());
    }
    assert(leases == before + 1 && netcheck_running()); // One retry after a minute; the next is due at three.
    // An earlier shortage must not excuse a provider that is really blocked.
    memoryRunsOut = false;
    finish_probes();
    assert(!netcheck_running() && netcheck_data() == NC_FAIL);
    // A handshake that succeeds in spite of one still counts.
    start_tls();
    memoryRunsOut = true;
    finish_worker();
    memoryRunsOut = false;
    netcheck_loop();
    assert(netcheck_data() == NC_OK);
    finish_probes();

    start_lookup();
    dnsTableFull = true;
    finish_worker();
    netcheck_loop();
    assert(netcheck_dns() == NC_UNKNOWN && netcheck_running() && !netcheck_has_problem());
    dnsTableFull = false;
    now += 59999;
    netcheck_loop();
    assert(!worker);
    ++now;
    finish_probes();
    assert(!netcheck_running() && netcheck_dns() == NC_OK && netcheck_data() == NC_OK);
}

void test_probe_uses_the_address_it_was_given() {
    // The time server's address, looked up in an earlier run, must not be used.
    providerAddress = 0x0a0b0c0d;
    start_tls();
    finish_worker();
    assert(connectedAddress == 0x0a0b0c0d && connectedTo == "example.test"); // Still sent for TLS.
    netcheck_loop();
    run_pass();
    netcheck_request();
    providerAddress = 0x0a0b0c0e;
    finish_probes();
    assert(connectedAddress == 0x0a0b0c0e);

    // A reading skips the TLS probe, then a failure resumes it after the time lookup.
    start_lookup();
    finish_worker();
    netcheck_loop();
    connectedAddress = 0;
    responseWifiGeneration = wifi_connection_generation();
    responseCode = 200;
    ++generation;
    netcheck_loop();
    assert(worker && step == STEP_NTP);
    finish_worker();
    assert(lookedUp == "pool.ntp.org");
    responseCode = -1;
    ++generation;
    netcheck_loop();
    run_pass();
    assert(connectedAddress == 0x0a0b0c0e);
    finish_probes();

    // Waiting for memory can outlast an address. It is looked up again before use.
    start_lookup();
    finish_worker();
    netcheck_loop();
    const auto healthy = heap;
    heap.free = 1000;
    const uint32_t began = now;
    for (; now - began < 1000000; now += 100) {
        netcheck_loop();
        if (worker) finish_worker();
    }
    heap = healthy;
    providerAddress = 0x0a0b0c0f;
    for (; now - began < 1900000; now += 100) run_pass();
    assert(connectedAddress == 0x0a0b0c0f && netcheck_data() == NC_OK && leases == releases);
    providerAddress = 0x04030201;
}

void test_demo_mode_leaves_bluetooth_alone() {
    start_lookup();
    finish_worker();
    netcheck_loop();
    const unsigned before = leases;
    cfg.data_source = 2;
    netcheck_configuration_changed();
    netcheck_loop();
    finish_probes();
    assert(!netcheck_running() && netcheck_data() == NC_OK && leases == before);
}

int main() {
    cfg.glucose_enabled = true;
    strcpy(cfg.server_url, "https://example.test/api");
    test_provider_recovery();
    test_udp_while_busy();
    test_udp_timing();
    test_udp_cleanup();
    test_udp_provider_changes();
    test_loop_keeps_running();
    test_stale_results();
    test_task_creation_failure();
    test_low_memory();
    test_event_during_the_pass();
    test_repeated_reconnects();
    test_tls_time_limit_is_enforced();
    test_glucose_goes_first();
    test_lookups_add_no_task();
    test_out_of_memory_is_not_a_network_failure();
    test_probe_uses_the_address_it_was_given();
    test_demo_mode_leaves_bluetooth_alone();
}
