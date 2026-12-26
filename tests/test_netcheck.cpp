#include "net_check.h"
#include "http_client.h"
#include "config_manager.h"
#include <atomic>
#include <cassert>
#include <cstdio>
#include <cstring>
#include <string>

uint32_t now=10000;
unsigned long generation=0;
unsigned long millis() {return now;}
void delay(unsigned long) = delete;
unsigned long http_fetch_generation() {return generation;}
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
bool ble_acquire_network() {if(!leaseAvailable)return false;++leases;return true;}
void ble_release_network() {++releases;}

enum class Failure { None, Lookup, Begin, Packet, Write, Send };
struct {
    Failure failure = Failure::None;
    unsigned lookups = 0, opens = 0, sends = 0, polls = 0, stops = 0;
    int replySize = 48;
    bool open = false, unread = false;
    bool invalidateOnReceive = false;
} udp;

struct IPAddress { std::string toString() const {return "127.0.0.1";} };
struct {
    bool hostByName(const char* host, IPAddress&) {
        if (strcmp(host, "pool.ntp.org")) return dnsOk;
        ++udp.lookups;
        return udp.failure != Failure::Lookup;
    }
} WiFi;
struct WiFiClientSecure {
    void setInsecure() {}
    void setTimeout(int) {}
    bool connect(const char*, int, int) {++probes; return dataOk;}
    void stop() {}
};
struct WiFiUDP {
    bool begin(int port) {
        assert(!udp.open && port == 0);
        udp.open = true; // Even failed setup may need cleanup.
        ++udp.opens;
        return udp.failure != Failure::Begin;
    }
    bool beginPacket(IPAddress, int port) {
        assert(udp.open && port == 123);
        return udp.failure != Failure::Packet;
    }
    size_t write(const uint8_t* packet, size_t size) {
        assert(udp.open && size == 48 && packet[0] == 0x23);
        return udp.failure == Failure::Write ? size - 1 : size;
    }
    bool endPacket() {
        assert(udp.open);
        ++udp.sends;
        return udp.failure != Failure::Send;
    }
    int parsePacket() {
        assert(udp.open && !udp.unread);
        ++udp.polls;
        if (udp.invalidateOnReceive) netcheck_configuration_changed();
        udp.unread = udp.replySize > 0;
        return udp.replySize;
    }
    void flush() {assert(udp.unread); udp.unread = false;}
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

void finish_probes() {
 now+=SETTLE_MS;
 for(unsigned i=0;i<4;++i) netcheck_loop();
}

void test_provider_recovery() {
 netcheck_init();netcheck_loop();finish_probes();
 assert(!strcmp(netcheck_data_host(),"example.test"));
 assert(!netcheck_running() && netcheck_data()==NC_FAIL);
 assert(probes==1 && leases==releases);
 assert(strstr(netcheck_summary(),"cannot reach") && !strstr(netcheck_summary(),"blocked"));
 // Old unpublished/current-source-unknown success cannot clear a failed probe.
 responseCode=200;netcheck_loop();assert(netcheck_data()==NC_FAIL);
 // A completed real fetch recovers immediately, without another TLS probe or
 // waiting for the diagnostic interval. No glucose value is needed here.
 ++generation;netcheck_loop();
 assert(netcheck_data()==NC_OK && netcheck_dns()==NC_OK && !netcheck_has_problem());
 assert(probes==1);
 // Periodic diagnostics retain same-source evidence while rechecking time.
 netcheck_request();finish_probes();
 assert(netcheck_data()==NC_OK && netcheck_dns()==NC_OK && probes==1);

 // Source changes discard the previous HTTP success, and wait for evidence
 // from the newly configured source. A new authentication failure still proves
 // reachability without claiming that provider authentication succeeded.
 cfg.data_source=1;netcheck_configuration_changed();netcheck_loop();
 assert(!strcmp(netcheck_data_host(),"shareous1.dexcom.com"));
 assert(netcheck_data()==NC_UNKNOWN && !netcheck_summary()[0]);
 finish_probes();assert(netcheck_data()==NC_FAIL && probes==2);
 responseCode=401;++generation;netcheck_loop();assert(netcheck_data()==NC_OK);

 // New successful traffic arriving during settle bypasses redundant DNS/TLS.
 netcheck_configuration_changed();netcheck_loop();
 responseCode=200;++generation;netcheck_loop();
 assert(netcheck_data()==NC_OK);dnsOk=false;
 finish_probes();assert(probes==2);
 assert(netcheck_data()==NC_OK && netcheck_dns()==NC_OK);dnsOk=true;
 assert(!netcheck_running());

 // A reconnect cannot reuse reachability from the old Wi-Fi connection.
 connected=false;netcheck_loop();connected=true;netcheck_loop();
 finish_probes();assert(netcheck_data()==NC_FAIL && probes==3);
 responseCode=-1;++generation;netcheck_loop();assert(netcheck_data()==NC_UNKNOWN);
 responseCode=200;++generation;netcheck_loop();assert(netcheck_data()==NC_OK);

 // Synthetic readings cannot establish real source reachability.
 cfg.data_source=2;netcheck_configuration_changed();netcheck_loop();
 assert(!netcheck_data_host()[0]);
 ++generation;netcheck_loop();assert(netcheck_data()==NC_UNKNOWN);
 // Source invalidation also works while disconnected.
 connected=false;cfg.data_source=0;netcheck_configuration_changed();netcheck_loop();
 assert(netcheck_data()==NC_UNKNOWN && !netcheck_running());
 connected=true;netcheck_loop();finish_probes();
 assert(netcheck_data()==NC_FAIL && probes==4);
 assert(leases==releases && !strcmp(netcheck_data_host(),"example.test"));

 // A disconnect/reconnect completely hidden while network work gates the main
 // loop still retires evidence, even though every sampled connected value is true.
 responseCode=200;++generation;netcheck_loop();assert(netcheck_data()==NC_OK);
 unsigned before=leases;
 on_wifi_event(ARDUINO_EVENT_WIFI_STA_DISCONNECTED,{});
 on_wifi_event(ARDUINO_EVENT_WIFI_STA_GOT_IP,{});
 assert(connected && leases==before); // Event task only signals; no probes.
 netcheck_loop();assert(netcheck_data()==NC_UNKNOWN && netcheck_dns()==NC_UNKNOWN);
 netcheck_request();assert(netcheck_data()==NC_UNKNOWN); // Cannot reuse old OK.
 // The old worker can publish only after invalidation has been consumed. Its
 // HTTP 200 belongs to the old connection even though its result generation is new.
 ++generation;netcheck_loop();assert(netcheck_data()==NC_UNKNOWN);
 assert(connection_generation==2 && responseWifiGeneration==0);
 finish_probes();assert(netcheck_data()==NC_FAIL && probes==5);

 // A transport failure retires previous success without asserting a particular
 // network cause or initiating an additional immediate Bluetooth interruption.
 responseWifiGeneration=wifi_connection_generation();
 responseCode=200;++generation;netcheck_loop();assert(netcheck_data()==NC_OK);
 responseCode=-1;++generation;netcheck_loop();
 assert(netcheck_data()==NC_UNKNOWN && netcheck_dns()==NC_UNKNOWN);
 assert(!netcheck_summary()[0] && !netcheck_running() && probes==5);
 netcheck_request();finish_probes();assert(netcheck_data()==NC_FAIL && probes==6);
 assert(leases==releases);
 // A result that finished before the event but is published afterward must
 // likewise never be attributed to the new connection (even with the same IP).
 responseCode=200;responseWifiGeneration=wifi_connection_generation();
 on_wifi_event(ARDUINO_EVENT_WIFI_STA_GOT_IP,{});
 netcheck_loop();++generation;netcheck_loop();assert(netcheck_data()==NC_UNKNOWN);
 responseWifiGeneration=wifi_connection_generation();++generation;netcheck_loop();
 assert(netcheck_data()==NC_OK && netcheck_dns()==NC_OK);

 // A failed provider result between successful DNS and the data probe must not
 // discard DNS evidence and finish silently with UNKNOWN for 15 minutes.
 netcheck_init();netcheck_loop();now+=SETTLE_MS;netcheck_loop();
 netcheck_loop();assert(step==STEP_DATA && netcheck_dns()==NC_OK);
 dataOk=true;before=probes;
 responseCode=-1;++generation;netcheck_loop();
 assert(step==STEP_NTP && netcheck_dns()==NC_OK && netcheck_data()==NC_OK);
 netcheck_loop();assert(!netcheck_running() && probes==before+1);
 assert(strstr(netcheck_summary(),"all reachable"));

 // The same interleaving after the direct TLS probe retains both direct results
 // and never repeats an already completed TLS operation.
 netcheck_init();netcheck_loop();now+=SETTLE_MS;netcheck_loop();netcheck_loop();
 before=probes;netcheck_loop();assert(step==STEP_NTP && probes==before+1);
 ++generation;netcheck_loop();
 assert(!netcheck_running() && probes==before+1);
 assert(netcheck_dns()==NC_OK && netcheck_data()==NC_OK);
 assert(strstr(netcheck_summary(),"all reachable"));

 // If HTTP success skipped the probes, a later failure must resume the missing
 // stages, not claim direct evidence that was never gathered.
 netcheck_init();netcheck_loop();responseCode=200;++generation;netcheck_loop();
 now+=SETTLE_MS;netcheck_loop();assert(step==STEP_NTP);
 responseCode=-1;++generation;before=probes;netcheck_loop();
 assert(step==STEP_DATA && netcheck_dns()==NC_OK && netcheck_data()==NC_UNKNOWN);
 netcheck_loop();netcheck_loop();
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
    netcheck_loop();
    if (providerAlreadyReached) {
        responseCode = 200;
        ++generation;
        netcheck_loop();
    }
    now += SETTLE_MS;
    netcheck_loop();
    if (!providerAlreadyReached) {
        netcheck_loop();
        netcheck_loop();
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
            netcheck_loop();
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
    udp.replySize = 12;
    netcheck_loop();
    assert(udp.open && !udp.unread && netcheck_ntp() == NC_UNKNOWN);
    udp.replySize = 48;
    now += 20;
    netcheck_loop();
    assert(netcheck_ntp() == NC_OK && udp.polls == 2 && udp.stops == 1);

    // The first pass after a long gate must expire the request before polling.
    prepare_ntp();
    netcheck_loop();
    now += 6000;
    udp.replySize = 48;
    netcheck_loop();
    assert(netcheck_ntp() == NC_FAIL && udp.polls == 1 && udp.stops == 1);

    // Finishing exactly at rollover still schedules a periodic retry.
    prepare_ntp();
    now = UINT32_MAX - 2999;
    netcheck_loop();
    now += 3000;
    netcheck_loop();
    assert(now == 0 && netcheck_ntp() == NC_FAIL);
    now += RERUN_INTERVAL_MS + 1;
    netcheck_loop();
    assert(step == STEP_WAIT_SETTLE);
}

void test_udp_cleanup() {
    for (auto failure : {Failure::Lookup, Failure::Begin, Failure::Packet, Failure::Write, Failure::Send}) {
        prepare_ntp();
        udp.failure = failure;
        netcheck_loop();
        assert(!netcheck_running() && netcheck_ntp() == NC_FAIL && !udp.polls);
        assert(!udp.open && udp.stops == (failure == Failure::Lookup ? 0u : 1u));
        assert(udp.sends == (failure == Failure::Send ? 1u : 0u));
    }

    prepare_ntp();
    netcheck_loop();
    connected = false;
    netcheck_loop();
    assert(!netcheck_running() && udp.stops == 1);

    prepare_ntp();
    netcheck_loop();
    netcheck_request();
    assert(step == STEP_WAIT_SETTLE && udp.stops == 1);

    prepare_ntp();
    netcheck_loop();
    netcheck_init();
    assert(!netcheck_running() && udp.stops == 1);

    prepare_ntp();
    netcheck_loop();
    on_wifi_event(ARDUINO_EVENT_WIFI_STA_DISCONNECTED, {});
    on_wifi_event(ARDUINO_EVENT_WIFI_STA_GOT_IP, {});
    assert(udp.open && !udp.stops); // Callbacks only signal the main loop.
    now += 4000;
    netcheck_loop();
    assert(step == STEP_WAIT_SETTLE && udp.stops == 1 && netcheck_ntp() == NC_UNKNOWN);
}

void test_udp_provider_changes() {
    prepare_ntp(true);
    netcheck_loop();
    const unsigned before = probes;
    responseCode = -1;
    ++generation;
    netcheck_loop(); // Resume skipped DNS/TLS and abandon the pending socket.
    assert(udp.stops == 1 && step == STEP_DATA && netcheck_dns() == NC_OK);
    netcheck_loop();
    netcheck_loop();
    assert(probes == before + 1 && udp.sends == 2 && udp.open);

    // With direct evidence, provider traffic must leave that second socket alone.
    responseCode = 401;
    ++generation;
    netcheck_loop();
    responseCode = -1;
    ++generation;
    now += 20;
    netcheck_loop();
    assert(netcheck_dns() == NC_OK && netcheck_data() == NC_OK);
    assert(udp.open && udp.stops == 1 && udp.sends == 2 && probes == before + 1);

    cfg.data_source = 1;
    netcheck_configuration_changed();
    assert(udp.open);
    netcheck_loop();
    assert(udp.stops == 2 && step == STEP_WAIT_SETTLE && netcheck_data() == NC_UNKNOWN);
}

int main() {
    cfg.glucose_enabled = true;
    strcpy(cfg.server_url, "https://example.test/api");
    test_provider_recovery();
    test_udp_while_busy();
    test_udp_timing();
    test_udp_cleanup();
    test_udp_provider_changes();
}
