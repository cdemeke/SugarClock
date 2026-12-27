#include <Arduino.h>
#include <cassert>
#include <string>

static uint32_t now;
unsigned long millis() { return now; }

constexpr int AP_STARTED_BIT = 1, AP_HAS_CLIENT_BIT = 4, STA_STARTED_BIT = 8, STA_CONNECTED_BIT = 16;
static int bits = AP_STARTED_BIT | STA_STARTED_BIT;
static unsigned reads, checks, polls, starts, stops;
struct { int getStatusBits() { ++reads; return bits; } } WiFi;
struct wifi_sta_list_t { int num; };
constexpr int ESP_OK = 0;
static int clients;
static bool lookup_failed, start_failed;
int esp_wifi_ap_get_sta_list(wifi_sta_list_t* list) {
    ++checks;
    if (lookup_failed) return -1;
    list->num = clients;
    return ESP_OK;
}

struct IPAddress { std::string toString() const { return "192.168.4.1"; } };
enum class DNSReplyCode { NoError };
struct DNSServer {
    void setErrorReplyCode(DNSReplyCode) {}
    bool start(int port, const char* domain, IPAddress) {
        assert(port == 53 && !strcmp(domain, "*"));
        ++starts;
        return !start_failed;
    }
    void stop() { ++stops; }
    void processNextRequest() { ++polls; }
};
#include "portal_dns.inc"

static unsigned run(unsigned passes) {
    const unsigned before = polls;
    for (unsigned i = 0; i < passes; ++i, ++now) captive_portal_loop();
    return polls - before;
}

int main() {
    start_failed = true;
    captive_portal_start({});
    assert(run(1) == 0 && reads == 0 && checks == 0);
    start_failed = false;
    now = 0;
    captive_portal_start({});
    captive_portal_start({});
    assert(starts == 2 && run(1) == 1);
    for (int i = 0; i < 500; ++i) captive_portal_loop();
    assert(polls == 1 && checks == 1);
    assert(run(59999) == 1199 && checks == 1200);

    // Join between idle polls. Neither a second join nor one departure
    // should interrupt service, even if the core incorrectly clears the bit.
    assert(run(1) == 1);
    clients = 1;
    bits |= AP_HAS_CLIENT_BIT;
    const unsigned before = checks;
    assert(run(2) == 2);
    clients = 2;
    assert(run(2) == 2 && checks == before);
    clients = 1;
    bits &= ~AP_HAS_CLIENT_BIT;
    assert(run(150) == 150 && checks == before + 3);
    clients = 0;
    lookup_failed = true;
    assert(run(100) == 100 && checks == before + 5);
    lookup_failed = false;
    // The last check was 5 ms ago. Poll through the next check, then only at 50 ms.
    assert(run(100) == 47);
    assert(run(1000) == 20);

    // STA startup alone is idle. Connected STA and stale positive AP bits
    // both err toward full service on the wildcard listener.
    bits |= STA_CONNECTED_BIT;
    assert(run(1000) == 1000);
    bits = AP_HAS_CLIENT_BIT;
    assert(run(1000) == 1000);
    bits = 0;
    assert(run(1000) == 20);

    captive_portal_stop();
    captive_portal_stop();
    const unsigned stopped_reads = reads;
    assert(stops == 1 && run(1) == 0 && reads == stopped_reads);
    now = UINT32_MAX - 20;
    captive_portal_start({});
    assert(run(1) == 1);
    clients = 1;  // No connect event. The next check must restore full service.
    assert(run(49) == 0);
    assert(run(1000) == 1000);
    clients = 0;
    assert(run(1) == 1);
    captive_portal_stop();
    captive_portal_start({});
    assert(run(1) == 1);
}
