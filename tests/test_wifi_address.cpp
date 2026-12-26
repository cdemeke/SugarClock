// Exercise the complete Wi-Fi manager with independent status and address signals.
#include <cassert>
#include <WiFi.h>

struct MeasuredStation : WiFiStub {
    unsigned status_reads = 0, address_reads = 0;
    bool has_ip = false, event_during_read = false;

    int status() {
        ++status_reads;
        return WiFiStub::status();
    }
    IPAddress localIP() {
        ++address_reads;
        if (event_during_read) {
            event_during_read = false;
            emit(ARDUINO_EVENT_WIFI_STA_GOT_IP);
        }
        return has_ip ? WiFiStub::localIP() : IPAddress();
    }
} station;

#define WiFi station
#include "wifi_manager.cpp"
#undef WiFi

uint64_t sim_now = 100;
unsigned long millis() { return uint32_t(sim_now); }
void sim_log(const char*, const char*) {}
// Exercise station address polling with no Bluetooth session or pairing window.
bool ble_is_connected() { return false; }
bool ble_pairing_open() { return false; }
static AppConfig cfg = {};
AppConfig& config_get() { return cfg; }
bool config_has_wifi() { return cfg.wifi_ssid[0] != '\0'; }
bool config_save() { return true; }
void config_lock() {}
void config_unlock() {}
bool config_ca_exists() { return false; }
size_t config_ca_size() { return 0; }
size_t config_ca_read(char*, size_t) { return 0; }
void captive_portal_start(IPAddress) {}
void captive_portal_stop() {}
void captive_portal_loop() {}
void netcheck_configuration_changed() {}

static void step(unsigned ms = 0) {
    sim_now += ms;
    station.tick();
    wifi_loop();
}

int main() {
    // Slow association, then status precedes the first usable address.
    strcpy(cfg.wifi_ssid, "HomeNet");
    station.join_ms = 24000;
    wifi_init();
    step(station.scan_ms);
    assert(station.join_at == sim_now + station.join_ms);
    step(station.join_ms);
    assert(wifi_get_state() == WIFI_ST_CONNECTING);
    station.has_ip = true;
    step();
    assert(wifi_get_state() == WIFI_ST_CONNECTED);
    assert(strcmp(wifi_get_ip(), "192.168.1.2") == 0);

    // Even a one-pass status drop wins over a very recent positive read.
    station.connected = false;
    step();
    assert(wifi_get_state() == WIFI_ST_RETRY_WAIT);
    station.connected = true;
    station.has_ip = false;
    step();
    assert(wifi_get_state() == WIFI_ST_RETRY_WAIT);
    station.has_ip = true;
    step();
    assert(wifi_get_state() == WIFI_ST_CONNECTED);

    // A whole disconnect and reconnect can happen between two loop passes.
    unsigned before = station.address_reads;
    station.emit(ARDUINO_EVENT_WIFI_STA_DISCONNECTED, WIFI_REASON_BEACON_TIMEOUT);
    station.emit(ARDUINO_EVENT_WIFI_STA_GOT_IP);
    step();
    assert(station.address_reads == before + 1);
    assert(wifi_get_state() == WIFI_ST_CONNECTED);

    // A disconnect can arrive with stale status, and a new event can land
    // during localIP(). Each generation needs its own check.
    before = station.address_reads;
    station.emit(ARDUINO_EVENT_WIFI_STA_DISCONNECTED, WIFI_REASON_AUTH_EXPIRE);
    station.event_during_read = true;
    step();
    assert(station.address_reads == before + 1);
    step();
    assert(station.address_reads == before + 2);
    station.emit(ARDUINO_EVENT_WIFI_STA_GOT_IP);
    station.has_ip = false;
    step();
    assert(wifi_get_state() == WIFI_ST_RETRY_WAIT);
    station.has_ip = true;
    step();

    // An active scan and a trial both take priority over steady polling.
    assert(wifi_scan_start());
    before = station.address_reads;
    step();
    assert(station.address_reads == before + 1);
    portal_start();
    WifiTrialParams params = {};
    strcpy(params.ssid, "NewNet");
    assert(wifi_trial_start(params));
    step();
    assert(station.ssid == "NewNet");
    station.has_ip = false;
    step(station.join_ms);
    assert(wifi_trial_get_state() != WIFI_TRIAL_CONNECTED);
    station.has_ip = true;
    step();
    assert(wifi_trial_get_state() == WIFI_TRIAL_CONNECTED);

    // Keep polling every pass through the setup portal's shutdown grace.
    before = station.address_reads;
    step();
    step();
    assert(station.address_reads == before + 2);
    step(9999);
    assert(wifi_is_ap_mode());
    step(1);
    assert(!wifi_is_ap_mode());

    // One minute of confirmed connectivity at 10,000 passes per second.
    step(20);
    station.status_reads = station.address_reads = 0;
    for (int ms = 0; ms < 60000; ++ms) {
        for (int pass = 0; pass < 10; ++pass) step(pass == 0);
    }
    assert(station.status_reads == 600000);
    assert(station.address_reads == 3000);

    // Silent loss immediately after a successful check, across millis() wrap.
    sim_now = (uint64_t(1) << 32) - 10;
    step();
    before = station.address_reads;
    station.has_ip = false;
    for (int ms = 1; ms < 20; ++ms) {
        step(1);
        assert(wifi_get_state() == WIFI_ST_CONNECTED);
    }
    step(1);
    assert(station.address_reads == before + 1);
    assert(wifi_get_state() != WIFI_ST_CONNECTED);
}
