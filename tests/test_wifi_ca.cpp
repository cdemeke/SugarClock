// Run the actual Wi-Fi manager with a controllable allocator, radio and CA file.
#include "config_manager.h"
#include "wifi_manager.h"
#include <atomic>
#include <cassert>
#include <cstdio>
#include <cstring>
#include <stdlib.h>
#include <string>

enum { WIFI_AUTH_WPA2_ENTERPRISE, WIFI_REASON_NO_AP_FOUND, WIFI_REASON_AUTH_FAIL,
       WIFI_REASON_AUTH_EXPIRE, WIFI_REASON_ASSOC_FAIL, WIFI_REASON_HANDSHAKE_TIMEOUT,
       WIFI_REASON_4WAY_HANDSHAKE_TIMEOUT, WIFI_REASON_802_1X_AUTH_FAILED,
       WIFI_REASON_IE_IN_4WAY_DIFFERS, WIFI_REASON_ASSOC_LEAVE, ARDUINO_EVENT_WIFI_STA_CONNECTED,
       ARDUINO_EVENT_WIFI_STA_DISCONNECTED, ARDUINO_EVENT_WIFI_STA_GOT_IP,
       ESP_EAP_TTLS_PHASE2_MSCHAPV2, WIFI_AP_STA, WIFI_STA, WIFI_MODE_NULL,
       WL_CONNECTED, WIFI_SCAN_FAILED = -2 };
using WiFiEvent_t = int;
struct WiFiEventInfo_t { struct { int reason; } wifi_sta_disconnected; };
struct IPAddress {
    unsigned value;
    IPAddress(unsigned v) : value(v) {}
    unsigned operator[](int) const { return 0; }
    bool operator!=(IPAddress other) const { return value != other.value; }
};
struct String : std::string { bool equals(const char* s) const { return *this == s; } };
struct { void println(const char*) {} void printf(const char*, ...) {} } Serial;
struct {
    int joins = 0, stations = 0, scan = WIFI_SCAN_FAILED;
    bool connected = false;
    std::string last;
    void disconnect(bool) { connected = false; }
    void begin(const char* ssid, const char* = nullptr) { ++joins; last = ssid; }
    IPAddress localIP() { return connected; }
    IPAddress softAPIP() { return 0; }
    int status() { return connected ? WL_CONNECTED : 0; }
    int softAPgetStationNum() { return stations; }
    void mode(int) {}
    void softAP(const char*) {}
    void softAPdisconnect(bool) {}
    void onEvent(...) {}
    void persistent(bool) {}
    void setAutoReconnect(bool) {}
    int getMode() { return WIFI_STA; }
    int scanNetworks(...) { return scan; }
    int scanComplete() { return scan; }
    void scanDelete() {}
    int RSSI(int = 0) { return 0; }
    int channel(int) { return 0; }
    int encryptionType(int) { return 0; }
    String SSID(int) { return {}; }
} WiFi;

unsigned long now = 100;
unsigned long millis() { return now; }
void netcheck_configuration_changed() {}
void captive_portal_start(IPAddress) {}
void captive_portal_stop() {}
void captive_portal_loop() {}
bool ble_is_connected() { return false; }
bool ble_pairing_open() { return false; }
void config_lock() {}
void config_unlock() {}
AppConfig cfg{};
int saves = 0;
bool save_ok = true;
AppConfig& config_get() { return cfg; }
bool config_has_wifi() { return cfg.wifi_ssid[0]; }
bool config_save() { ++saves; return save_ok; }

std::string pem = "first";
bool short_read = false, no_memory = true;
int allocations = 0, reads = 0, sets = 0, clears = 0, enables = 0;
const uint8_t* retained = nullptr;
bool config_ca_exists() { return !pem.empty(); }
size_t config_ca_size() { return pem.size(); }
size_t config_ca_read(char* out, size_t capacity) {
    ++reads;
    assert(capacity > pem.size());
    memcpy(out, pem.c_str(), pem.size() + 1);
    return pem.size() - short_read;
}
void esp_wifi_sta_wpa2_ent_set_identity(...) {}
void esp_wifi_sta_wpa2_ent_set_username(...) {}
void esp_wifi_sta_wpa2_ent_set_password(...) {}
void esp_wifi_sta_wpa2_ent_set_ttls_phase2_method(...) {}
void esp_wifi_sta_wpa2_ent_set_disable_time_check(bool disable) { assert(disable); }
void esp_wifi_sta_wpa2_ent_enable() { ++enables; }
void esp_wifi_sta_wpa2_ent_disable() {}
void esp_wifi_sta_wpa2_ent_clear_ca_cert() { ++clears; }
void esp_wifi_sta_wpa2_ent_set_ca_cert(const uint8_t* data, size_t size) {
    assert(!retained || retained == data);
    assert(size == pem.size() + 1 && !memcmp(data, pem.c_str(), size));
    retained = data;
    ++sets;
}
void* allocate(size_t size) {
    assert(size == 4096);
    ++allocations;
    return no_memory ? nullptr : malloc(size);
}
int releases = 0;
void release(void* block) {
    assert(block && block != retained);
    ++releases;
    free(block);
}
#define malloc allocate
#define free release
#include "wifi_manager.cpp"
#undef free
#undef malloc

static void test_portal_switch(bool low_memory) {
    wifi_init();
    WiFi.stations = 1;
    WifiTrialParams home{}, office{};
    strcpy(home.ssid, "Home");
    strcpy(office.ssid, "Office");
    office.security = 1;
    office.validate_ca = true;
    assert(wifi_trial_start(home));
    wifi_loop();
    WiFi.connected = true;
    wifi_loop();
    assert(saves == 1 && portal_up);

    // A new trial can arrive during the previous success grace period,
    // including on the pass that would have shut down the setup AP.
    now += low_memory ? 9000 : 10000;
    no_memory = low_memory;
    assert(wifi_trial_start(office));
    wifi_loop();
    now += 1001;
    wifi_loop();
    assert(portal_up && saves == 1 && !strcmp(cfg.wifi_ssid, "Home"));
    if (low_memory) {
        assert(trial_state == WIFI_TRIAL_FAILED_CA_MEMORY && WiFi.joins == 1 && !sets);
        now += 30001;
        wifi_loop();
        assert(portal_up && WiFi.joins == 1);
        no_memory = false;
        assert(wifi_trial_start(office));
        wifi_loop();
    }
    assert(trial_active && sets == 1 && WiFi.last == "Office");
    WiFi.connected = true;
    wifi_loop();
    assert(saves == 2 && cfg.wifi_security == 1);
    now += 9999;
    wifi_loop();
    assert(portal_up);
    ++now;
    wifi_loop();
    assert(!portal_up);
}

static void test_profile_change(const std::string& scenario) {
    strcpy(cfg.wifi_ssid, "Office");
    cfg.wifi_security = 1;
    cfg.wifi_validate_ca = true;
    WiFi.scan = -1;
    no_memory = false;
    wifi_init();
    assert(allocations == 1 && !sets && !WiFi.joins);
    no_memory = true;

    if (scenario == "saved-change") {
        cfg.wifi_security = 0;
        strcpy(cfg.wifi_ssid, "Home");
        WiFi.scan = 0;
        wifi_loop();
        assert(WiFi.last == "Home" && releases == 1 && !reads);
        return;
    }
    if (scenario == "borrowed") {
        WiFi.scan = 0;
        wifi_loop();
        assert(sets == 1 && retained);
    }

    // A personal trial can interrupt the boot scan. Keep the buffer until
    // the new profile is durable in case the saved network needs it again.
    WifiTrialParams home{};
    strcpy(home.ssid, "Home");
    assert(wifi_trial_start(home));
    // The scan may also finish on the pass that consumes the queued trial.
    if (scenario == "personal-ready") WiFi.scan = 0;
    if (scenario == "personal-scan-failed") WiFi.scan = WIFI_SCAN_FAILED;
    wifi_loop();
    assert(!releases && WiFi.last == "Home");
    if (scenario != "borrowed") assert(WiFi.joins == 1 && !sets && !boot_connect_pending);
    if (scenario == "rollback") {
        now += 26000;
        wifi_loop();
        assert(!releases && !saves && WiFi.last == "Office" && sets == 1);
        return;
    }
    save_ok = scenario != "save-failed";
    WiFi.connected = true;
    wifi_loop();
    assert(saves == 1);
    if (!save_ok) {
        assert(!releases && wifi_trial_get_state() == WIFI_TRIAL_FAILED_SAVE);
    } else if (scenario == "borrowed") {
        assert(!releases && retained[0] == 'f');
    } else {
        assert(releases == 1 && !sets && !cfg.wifi_security);
        home.security = 1;
        home.validate_ca = true;
        start_attempt(home);
        assert(allocations == 2 && !sets && state == WIFI_ST_RETRY_WAIT);
    }
}

// The CA becomes available during an outage. A failed intervening attempt
// must neither postpone the normal retry nor make it run immediately.
static void test_retry_deadline(bool boot) {
    strcpy(cfg.wifi_ssid, "Saved");
    cfg.wifi_security = 1;
    cfg.wifi_validate_ca = true;
    pem.clear();
    WiFi.scan = -1;
    wifi_init();
    assert(!allocations);  // No usable file at reservation time.
    WiFi.scan = 0;
    wifi_loop();
    // The first missing-router event can trigger a driver retry.
    now += 1000;
    on_wifi_event(ARDUINO_EVENT_WIFI_STA_DISCONNECTED, {{WIFI_REASON_NO_AP_FOUND}});
    if (!boot) {
        WiFi.connected = true;
        wifi_loop();
        now += 60000;
        WiFi.connected = false;
        wifi_loop();
    }
    const unsigned long start = boot ? attempt_start_ms : now;
    now = start + 3000;
    on_wifi_event(ARDUINO_EVENT_WIFI_STA_DISCONNECTED, {{WIFI_REASON_NO_AP_FOUND}});
    wifi_loop();
    const int joins = WiFi.joins;
    pem = "new";
    no_memory = true;
    now = start + 15001;
    wifi_loop();
    const int before = allocations;
    ++now;  // A future wait start must not look overdue by unsigned wrap.
    wifi_loop();
    now = start + 25001;
    wifi_loop();
    // At boot, wait for the 25 s timeout and the 30 s retry interval.
    // A lost connection only has the 30 s interval.
    now = start + (boot ? 55000 : 30000);
    wifi_loop();
    assert(allocations == before && WiFi.joins == joins && !sets);
    now += 2;
    wifi_loop();
    assert(allocations == before + 1 && WiFi.joins == joins && !sets);
    no_memory = false;
    now += 30001;
    wifi_loop();
    assert(WiFi.joins == joins + 1 && sets == 1 && !saves);
}

int main(int argc, char** argv) {
    assert(argc == 2);
    std::string scenario = argv[1];
    if (scenario == "portal-oom" || scenario == "portal-switch") {
        test_portal_switch(scenario == "portal-oom");
        return 0;
    }
    if (scenario == "saved-change" || scenario == "personal" || scenario == "personal-ready" ||
        scenario == "personal-scan-failed" || scenario == "borrowed" ||
        scenario == "rollback" || scenario == "save-failed") {
        test_profile_change(scenario);
        return 0;
    }
    if (scenario == "boot-deadline" || scenario == "drop-deadline") {
        test_retry_deadline(scenario == "boot-deadline");
        return 0;
    }
    WifiTrialParams p{};
    strcpy(p.ssid, "Candidate");
    if (scenario == "reload") {
        start_attempt(p);
        p.security = 1;
        start_attempt(p);
        p.validate_ca = true;
        pem.clear();
        start_attempt(p);
        pem.assign(4096, 'X');
        start_attempt(p);
        assert(!allocations && WiFi.joins == 4 && clears == 3);
        no_memory = false;
        pem.resize(1500);
        start_attempt(p);
        assert(sets == 1 && retained[1499] == 'X' && !retained[1500]);
        // A larger replacement must work without moving the retained pointer.
        no_memory = true;
        pem.assign(4095, 'Y');
        start_attempt(p);
        assert(sets == 2 && retained[4094] == 'Y' && !retained[4095]);
        p.eap_method = 1;
        pem = "replacement";
        start_attempt(p);
        assert(sets == 3 && allocations == 1);
        short_read = true;
        start_attempt(p);
        assert(clears == 4 && sets == 3 && WiFi.joins == 8);
        return 0;
    }

    if (scenario != "portal") strcpy(cfg.wifi_ssid, "Saved");
    const bool async_boot = scenario == "fragmented" || scenario == "early-miss";
    const bool restore = scenario == "restore" || scenario == "restore-ready";
    if (scenario == "boot" || restore || async_boot) {
        cfg.wifi_security = 1;
        cfg.wifi_validate_ca = true;
    }
    if (async_boot) {
        // The largest free block can change between wifi_init and the first
        // loop pass. Only read the file after the scan, even if it changed.
        WiFi.scan = -1;
        no_memory = scenario == "early-miss";
        wifi_init();
        assert(allocations == 1 && !reads && !enables && !WiFi.joins);
        pem.assign(4095, 'Z');
        no_memory = !no_memory;
        WiFi.scan = scenario == "fragmented" ? 0 : WIFI_SCAN_FAILED;
        wifi_loop();
        assert(allocations == (scenario == "fragmented" ? 1 : 2));
        assert(reads == 1 && sets == 1 && !clears && !saves);
        assert(WiFi.joins == 1 && WiFi.last == "Saved");
        return 0;
    }
    if (scenario == "boot") {
        wifi_init();
        assert(state == WIFI_ST_RETRY_WAIT && allocations == 1);
        now += 30000;
        wifi_loop();
        assert(allocations == 1);
        ++now;
        wifi_loop();
        assert(allocations == 2);
        now += 91000;
        wifi_loop();
        assert(portal_up && allocations == 3 && !WiFi.joins && !enables && !clears);
        WiFi.stations = 1;
        now += 30001;
        wifi_loop();
        assert(allocations == 3);
        WiFi.stations = 0;
        no_memory = false;
        wifi_loop();
        assert(WiFi.last == "Saved" && WiFi.joins == 1 && sets == 1 && !saves);

        // Slow join, then a dropped link and a changed certificate. Reuse
        // the original buffer even when another allocation would fail.
        now += 24000;
        WiFi.connected = true;
        wifi_loop();
        assert(state == WIFI_ST_CONNECTED);
        now += 10001;
        wifi_loop();
        assert(!portal_up);
        WiFi.connected = false;
        wifi_loop();
        no_memory = true;
        pem = "new";
        now += 30001;
        wifi_loop();
        assert(WiFi.joins == 2 && sets == 2 && allocations == 4);
        return 0;
    }

    WiFi.scan = -1;  // trial interrupts an asynchronous scan
    wifi_init();
    assert(allocations == (restore ? 1 : 0));
    p.security = 1;
    p.validate_ca = true;
    assert(wifi_trial_start(p));
    if (scenario == "restore-ready") WiFi.scan = 0;
    wifi_loop();
    assert(!trial_active && !boot_connect_pending && !enables && !clears && !saves);
    assert(wifi_trial_get_state() == WIFI_TRIAL_FAILED_CA_MEMORY);
    assert(!strcmp(wifi_trial_status_str(), "failed_auth") && strstr(wifi_trial_detail(), "memory"));
    if (scenario == "trial") {
        assert(WiFi.joins == 1 && WiFi.last == "Saved");
    } else if (restore) {
        // Reservation, trial and immediate restore all lack memory.
        assert(allocations == 3 && !WiFi.joins && state == WIFI_ST_RETRY_WAIT);
        no_memory = false;
        now += 30001;
        wifi_loop();
        assert(WiFi.last == "Saved" && sets == 1 && !saves);
        return 0;
    } else {
        assert(portal_up && !WiFi.joins && !config_has_wifi());
    }
    no_memory = false;
    assert(wifi_trial_start(p));
    wifi_loop();
    assert(WiFi.last == "Candidate" && sets == 1 && !saves);
    WiFi.connected = true;
    wifi_loop();
    assert(saves == 1 && cfg.wifi_validate_ca && !strcmp(cfg.wifi_ssid, p.ssid));
    return 0;
}
