#include "wifi_manager.h"
#include "wifi_trial_policy.h"
#include <atomic>
#include <cassert>
#include <cstdio>
#include <cstring>

struct IPAddress {
    uint32_t value;
    IPAddress(uint32_t v) : value(v) {}
    bool operator!=(IPAddress other) const { return value != other.value; }
    uint8_t operator[](int i) const { return value >> (8 * i); }
};
constexpr int WL_CONNECTED = 3;
struct {
    bool connected = false;
    IPAddress address = 0;
    int status_reads = 0, ip_reads = 0;
    int status() { ++status_reads; return connected ? WL_CONNECTED : 0; }
    IPAddress localIP() { ++ip_reads; return address; }
} WiFi;

bool webserver_started = false, portal = false;
int starts = 0, portal_reads = 0;
bool wifi_is_connected() { return WiFi.status() == WL_CONNECTED; }
bool wifi_is_ap_mode() { ++portal_reads; return portal; }
void webserver_start() { ++starts; }
unsigned long now = 0;
unsigned long millis() { return now; }
struct { void printf(const char*, ...) {} } Serial;
int saves = 0;
bool persist_trial(const WifiTrialParams&) { ++saves; return true; }
WifiTrialState classify_reason(int) { return WIFI_TRIAL_FAILED_NO_AP; }
void trial_finish_failure(WifiTrialState, int);
#include "wifi_polling.inc"

void trial_finish_failure(WifiTrialState failure, int) {
    trial_state = failure;
    trial_active = false;
}

int main() {
    poll_server();
    assert(!webserver_started && starts == 0);
    WiFi.connected = true;
    poll_server();
    assert(webserver_started && starts == 1);
    WiFi.connected = false;
    portal = true;
    for (int i = 0; i < 1000; ++i) poll_server();
    assert(starts == 1 && WiFi.status_reads == 2 && portal_reads == 1);
    webserver_started = false;
    poll_server();
    assert(webserver_started && starts == 2);

    // A stale address while disconnected cannot complete a trial.
    WiFi.status_reads = 0;
    trial_active = true;
    trial_state = WIFI_TRIAL_ASSOCIATING;
    WiFi.address = 1;
    last_disconnect_reason = 201;
    for (now = 10; now <= 12010; now += 10) {
        assert(trial_active);
        trial_loop();
    }
    assert(WiFi.status_reads == 1201 && WiFi.ip_reads == 0);
    assert(!trial_active && trial_state == WIFI_TRIAL_FAILED_NO_AP && saves == 0);

    // A connected station still needs a fresh, nonzero DHCP address.
    last_disconnect_reason = 0;
    trial_start_ms = now;
    trial_active = true;
    trial_state = WIFI_TRIAL_ASSOCIATING;
    assoc_done = true;
    trial_loop();
    assert(trial_state == WIFI_TRIAL_AUTHENTICATING && WiFi.ip_reads == 0);
    WiFi.connected = true;
    WiFi.address = 0;
    trial_loop();
    trial_loop();
    assert(trial_active && saves == 0 && WiFi.ip_reads == 2);
    WiFi.address = 0x0201a8c0;
    trial_loop();
    assert(!trial_active && trial_state == WIFI_TRIAL_CONNECTED && saves == 1);
    assert(WiFi.ip_reads == 4 && std::strcmp(ip_buf, "192.168.1.2") == 0);
}
