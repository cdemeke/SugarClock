#pragma once
#include "Arduino.h"
// Virtual-time model of the arduino-esp32 2.x station driver. Join and failure
// times are assumptions, not measurements of a real clock.
enum { WL_CONNECTED = 3, WL_DISCONNECTED = 6 };
enum { WIFI_SCAN_RUNNING = -1, WIFI_SCAN_FAILED = -2 };
enum { WIFI_MODE_NULL = 0, WIFI_STA = 1, WIFI_AP_STA = 3 };
enum { WIFI_AUTH_WPA2_ENTERPRISE = 5 };
enum {
    WIFI_REASON_AUTH_EXPIRE = 2,
    WIFI_REASON_ASSOC_LEAVE = 8,
    WIFI_REASON_4WAY_HANDSHAKE_TIMEOUT = 15,
    WIFI_REASON_IE_IN_4WAY_DIFFERS = 17,
    WIFI_REASON_802_1X_AUTH_FAILED = 23,
    WIFI_REASON_BEACON_TIMEOUT = 200,
    WIFI_REASON_NO_AP_FOUND = 201,
    WIFI_REASON_AUTH_FAIL = 202,
    WIFI_REASON_ASSOC_FAIL = 203,
    WIFI_REASON_HANDSHAKE_TIMEOUT = 204
};
enum WiFiEvent_t {
    ARDUINO_EVENT_WIFI_STA_CONNECTED,
    ARDUINO_EVENT_WIFI_STA_DISCONNECTED,
    ARDUINO_EVENT_WIFI_STA_GOT_IP
};
struct WiFiEventInfo_t {
    struct { uint8_t reason; } wifi_sta_disconnected;
};
struct IPAddress {
    uint32_t value;
    IPAddress(uint32_t v = 0) : value(v) {}
    uint8_t operator[](int i) const { return (uint8_t)(value >> (8 * i)); }
    bool operator!=(const IPAddress& other) const { return value != other.value; }
};

extern uint64_t sim_now;
void sim_log(const char* event, const char* detail = "");

struct WiFiStub {
    bool home_up = true, connected = false, auto_reconnect = true, first_failure = true;
    bool portal = false, found = false, waiting_for_ip = false;
    bool left = false, late_result = false;
    int current_mode = WIFI_MODE_NULL, stations = 0;
    int join_fault = 0;                                     // reason the router refuses with; -1: no DHCP
    uint64_t join_ms = 2500, fail_ms = 2500, scan_ms = 1300;
    uint64_t join_at = 0, scan_at = 0;
    int scan_result = WIFI_SCAN_FAILED;
    std::string ssid;
    void (*callback)(WiFiEvent_t, WiFiEventInfo_t) = nullptr;
    void (*began)() = nullptr;                              // a test's hook at the end of begin()

    void emit(WiFiEvent_t event, uint8_t reason = 0) {
        WiFiEventInfo_t info;
        info.wifi_sta_disconnected.reason = reason;
        callback(event, info);
    }
    bool in_range() const { return ssid == "HomeNet" ? home_up : ssid == "NewNet"; }
    // Joining retunes the shared radio: it ends a scan and throws a phone off
    // the setup network.
    void associate() {
        waiting_for_ip = false;
        found = in_range();                                 // on the air as the driver's scan starts
        join_at = sim_now + (found ? join_ms : fail_ms);
        if (scan_result == WIFI_SCAN_RUNNING) {
            scan_result = WIFI_SCAN_FAILED;
            sim_log("scan_cancelled");
        }
        if (portal && stations) sim_log("phone_kicked");
    }

    void onEvent(void (*cb)(WiFiEvent_t, WiFiEventInfo_t)) { callback = cb; }
    void persistent(bool) {}
    void setAutoReconnect(bool on) { auto_reconnect = on; }
    void mode(int m) { current_mode = m; }
    int getMode() { return current_mode; }
    void softAP(const char*) { portal = true; sim_log("portal_up"); }
    IPAddress softAPIP() { return IPAddress(0x0104a8c0); }
    void softAPdisconnect(bool) { portal = false; sim_log("portal_down"); }
    int softAPgetStationNum() { return stations; }
    int status() { return connected ? WL_CONNECTED : WL_DISCONNECTED; }
    IPAddress localIP() { return IPAddress(connected ? 0x0201a8c0 : 0); }
    void begin(const char* name, const char* = nullptr) {
        ssid = name;
        if (late_result) {                                  // the attempt before reports only now
            late_result = false;
            emit(ARDUINO_EVENT_WIFI_STA_DISCONNECTED, WIFI_REASON_NO_AP_FOUND);
        }
        sim_log("attempt", name);
        associate();
        if (began) began();
    }
    void disconnect(bool) {
        bool active = connected || join_at;
        if (join_at || waiting_for_ip) sim_log("join_stopped");
        connected = waiting_for_ip = false;
        join_at = 0;
        left |= active;                                     // reported from the driver's own task
    }
    void fail(uint8_t reason) {
        connected = false;
        join_at = 0;
        emit(ARDUINO_EVENT_WIFI_STA_DISCONNECTED, reason);
        // The core retries once by itself on the first failure since boot, even
        // with auto-reconnect off. Later drops depend on wifi_loop() alone.
        if (first_failure || auto_reconnect) {
            first_failure = false;
            sim_log("core_retry", ssid.c_str());
            associate();
        }
    }
    void tick() {
        if (left) {
            left = false;
            emit(ARDUINO_EVENT_WIFI_STA_DISCONNECTED, WIFI_REASON_ASSOC_LEAVE);
        }
        if (connected && !in_range()) {
            sim_log("lost");
            fail(WIFI_REASON_BEACON_TIMEOUT);
        }
        if (join_at && sim_now >= join_at) {
            join_at = 0;
            if (portal && stations) sim_log("phone_kicked");
            if (!found || !in_range()) {
                fail(WIFI_REASON_NO_AP_FOUND);
                return;
            }
            if (join_fault > 0) {
                fail((uint8_t)join_fault);
                return;
            }
            if (join_fault < 0) {
                waiting_for_ip = true;
                emit(ARDUINO_EVENT_WIFI_STA_CONNECTED);
                return;
            }
            connected = true;
            sim_log("connected", ssid.c_str());
            emit(ARDUINO_EVENT_WIFI_STA_CONNECTED);
            emit(ARDUINO_EVENT_WIFI_STA_GOT_IP);
        }
    }

    int scanNetworks(bool, bool, bool, uint32_t) {
        if (join_at) return WIFI_SCAN_FAILED;               // the driver refuses while joining
        scan_at = sim_now + scan_ms;
        return scan_result = WIFI_SCAN_RUNNING;
    }
    int scanComplete() {
        if (scan_result == WIFI_SCAN_RUNNING && sim_now >= scan_at) scan_result = 1;
        return scan_result;
    }
    void scanDelete() {}
    String SSID(int) { return "HomeNet"; }
    int RSSI(int = 0) { return -50; }
    int channel(int) { return 6; }
    int encryptionType(int) { return 3; }
};
extern WiFiStub WiFi;
