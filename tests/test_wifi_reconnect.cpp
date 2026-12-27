// Runs the production wifi_manager.cpp in virtual time. The command line is a
// script of steps; the event log goes to stdout for test_wifi_reconnect.py.
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <string>
// The ESP32's unsigned long is 32 bits, so millis() wraps every 49.7 days. The
// host's is 64 bits and would never wrap; give the firmware code the real width.
#define long int
#include "wifi_manager.cpp"
#undef long
static_assert(sizeof(millis()) == 4, "millis() must wrap like the ESP32");

uint64_t sim_now = 100;
static uint64_t log_zero = 0;
WiFiStub WiFi;
static AppConfig cfg = {};

unsigned int millis() { return (unsigned int)sim_now; }
void sim_log(const char* event, const char* detail) {
    std::printf("%lld %s %s\n", (long long)(sim_now - log_zero), event, detail);
}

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
static bool ble_connected = false;
// Stands in for something that keeps a due setup portal closed, as #122's Wi-Fi
// reset does. wifi_loop() asks about Bluetooth between opening it and looking.
static bool portal_held = false;
bool ble_is_connected() {
    if (portal_held) portal_up = false;
    return ble_connected;
}
static bool pairing_open = false;
bool ble_pairing_open() { return pairing_open; }

// An attempt that gives up before associating, as one short of memory for its
// certificate would: start_attempt() restarts the wait and goes back to it.
static bool gave_up = false;
static void give_up() {
    WiFi.join_at = 0;
    retry_wait_start_ms = millis();
    gave_up = true;
}

static void step() {
    sim_now += 10;
    WiFi.tick();
    wifi_loop();
    if (gave_up) state = WIFI_ST_RETRY_WAIT;
    gave_up = false;
}
static void run(uint64_t ms) {
    for (uint64_t end = sim_now + ms; sim_now < end;) step();
}
static void drop_link() {
    sim_log("lost");
    WiFi.fail(WIFI_REASON_BEACON_TIMEOUT);
}

int main(int argc, char** argv) {
    strcpy(cfg.wifi_ssid, "HomeNet");
    strcpy(cfg.wifi_password, "password");
    for (int i = 1; i < argc; i++) {
        std::string arg = argv[i], name = arg.substr(0, arg.find(':'));
        std::string text = name.size() < arg.size() ? arg.substr(name.size() + 1) : "";
        uint64_t value = std::strtoull(text.c_str(), nullptr, 10);
        if (name == "clock") sim_now = value;               // millis() at boot
        else if (name == "join") WiFi.join_ms = value;
        else if (name == "forget") cfg.wifi_ssid[0] = '\0';
        else if (name == "boot") wifi_init();
        else if (name == "mark") { log_zero = sim_now; sim_log("mark"); }
        else if (name == "run") run(value);
        else if (name == "drop") drop_link();
        else if (name == "router") WiFi.home_up = value;
        else if (name == "fault") WiFi.join_fault = std::atoi(text.c_str());
        else if (name == "phone") WiFi.stations = (int)value;
        else if (name == "bluetooth") ble_connected = value;
        else if (name == "pairing") pairing_open = value;
        else if (name == "slow") WiFi.fail_ms = value;      // how long finding nothing takes
        else if (name == "hold_portal") portal_held = value;
        else if (name == "give_up") WiFi.began = value ? give_up : nullptr;
        else if (name == "late_start") WiFi.late_result = true;
        else if (name == "late") WiFi.emit(ARDUINO_EVENT_WIFI_STA_DISCONNECTED, WIFI_REASON_NO_AP_FOUND);
        else if (name == "scan") sim_log(wifi_scan_start() ? "scan" : "scan_refused");
        else if (name == "networks") sim_log("networks", std::to_string(wifi_scan_failed() ? -1 : wifi_scan_count()).c_str());
        else if (name == "trial") {
            WifiTrialParams params = {};
            strncpy(params.ssid, text.c_str(), sizeof(params.ssid) - 1);
            if (!wifi_trial_start(params)) return 2;
        } else if (name == "flap") {                        // one hour, up for <value> ms at a time
            uint64_t up_since = sim_now;
            for (uint64_t end = sim_now + 3600000; sim_now < end;) {
                bool was_up = WiFi.connected;
                step();
                if (!was_up) up_since = sim_now;
                else if (sim_now - up_since >= value) drop_link();
            }
        } else return 2;
    }
}
