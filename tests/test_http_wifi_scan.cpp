#include <ArduinoJson.h>
#include <cassert>
#include <cstdio>
#include <string>
#include "wifi_manager.h"

using String = std::string;
struct AsyncWebServerRequest {
    String poll, revision, body;
    String header(const String& name) const {
        assert(name == "X-SugarClock-Scan");
        return poll;
    }
    AsyncWebServerRequest* beginResponse(int code, const char*, const String& data) {
        assert(code == 200);
        body = data;
        revision.clear();
        return this;
    }
    void addHeader(const String& name, const String& value) {
        if (name == "X-SugarClock-Scan") revision = value;
    }
    void send(AsyncWebServerRequest* response) { assert(response == this); }
};

static WifiScanEntry cache[WIFI_SCAN_MAX];
static bool scanning, failed;
static int reads, count;
static uint32_t revision;
uint32_t esp_random() { return 1234; }
uint32_t wifi_scan_revision() { return revision; }
std::mutex& wifi_scan_cache_mutex() { static std::mutex m; return m; }
bool wifi_scan_in_progress() { return scanning; }
bool wifi_scan_failed() { return failed; }
unsigned long wifi_scan_age_ms() { return 6342; }
int wifi_scan_count() { return count; }
const WifiScanEntry* wifi_scan_get(int index) { ++reads; return &cache[index]; }
#include "http_wifi_scan.inc"

int main() {
    AsyncWebServerRequest request;
    handle_wifi_scan(&request);
    assert(request.body.find("\"networks\":[]") != String::npos);
    for (int i = 0; i < 24; ++i) {
        auto& ap = cache[i];
        snprintf(ap.ssid, sizeof(ap.ssid), "Guest-WiFiNetwork-%04d", i);
        ap.rssi = -49 - i;
        ap.channel = i % 11 + 1;
        ap.enc = i % 2 ? 3 : 5;
        ap.enterprise = i % 2 == 0;
    }
    count = 24;
    ++revision;
    handle_wifi_scan(&request);
    const String first = request.revision;
    assert(!first.empty());
    size_t total = request.body.size();

    scanning = true;
    handle_wifi_scan(&request); // No opt-in, even with a warm cache.
    assert(request.body.size() == 2052 && request.revision == first);
    request.poll = first;
    reads = 0;
    for (int i = 0; i < 3; ++i) {
        handle_wifi_scan(&request);
        assert(request.body == R"({"scanning":true,"age_ms":6342})");
        total += request.body.size();
    }
    assert(reads == 0);
    scanning = false;
    handle_wifi_scan(&request); // Always full, even if the list is identical.
    assert(reads == 24 && total + request.body.size() == 4199);

    // Another client completed a scan and started the next between polls.
    ++revision;
    scanning = true;
    cache[0].rssi = -42;
    handle_wifi_scan(&request);
    assert(request.revision != first && request.body.find("\"rssi\":-42") != String::npos);
    request.poll = request.revision;
    failed = true;
    scanning = false;
    handle_wifi_scan(&request);
    assert(request.body.find("\"error\"") != String::npos && request.body.find("\"networks\"") != String::npos);
}
