#include <ArduinoJson.h>
#include <cassert>
#include <climits>
#include <map>
#include <string>

using String = std::string;
struct AsyncWebServerRequest {
    String optIn, body;
    std::map<String, String> headers;
    int sends = 0;
    String header(const String& name) const { return name == "X-SugarClock-Identity" ? optIn : ""; }
    AsyncWebServerRequest* beginResponse(int code, const String& type, const String& output) {
        assert(code == 200 && type == "application/json");
        body = output;
        return this;
    }
    void addHeader(const String& name, const String& value) { headers[name] = value; }
    void send(AsyncWebServerRequest* response) { assert(response == this); ++sends; }
};

struct { String macAddress() { return "56:34:12:EF:CD:AB"; } } WiFi;
struct {
    int calls = 0;
    int usedBytes() { ++calls; return 8823; }
    int totalBytes() { ++calls; return 156782; }
} LittleFS;
struct {
    int getFreeHeap() { return 75162; }
    int getMinFreeHeap() { return 45162; }
    int getMaxAllocHeap() { return 46622; }
} ESP;
int http_get_last_response_code() { return 200; }
const char* http_get_last_response_body() { return "Response bodies omitted from diagnostics"; }
int http_get_failure_count() { return 0; }
bool http_has_ever_received() { return true; }
int wifi_get_rssi() { return -65; }
const char* wifi_get_status() { return "CONNECTED"; }
int time_get_uptime_sec() { return 7812; }
int engine_get_state() { return 1; }
int engine_get_user_mode() { return 1; }
const char* engine_state_name(int) { return "GLUCOSE"; }
int sensors_get_ldr() { return 2250; }
int sensors_get_auto_brightness() { return 50; }
float sensors_get_battery_voltage() { return 3.75f; }
int sensors_get_battery_percent() { return 60; }
int digitalRead(int) { return 1; }
enum { PIN_BUTTON_LEFT, PIN_BUTTON_MIDDLE, PIN_BUTTON_RIGHT };
unsigned long http_time_since_last_reading() { return 14000; }
struct GlucoseReading {
    bool valid;
    int glucose = 112, trend = 0;
    const char* message = "";
    int force_mode = -1;
} sample;
const GlucoseReading& http_get_reading() { return sample; }
const char* TREND_NAMES[] = {"Flat"};
int http_get_delta() { return -2; }

#include "debug.inc"

int main() {
    for (bool valid : {true, false}) {
        sample.valid = valid;
        String full;
        for (String value : {"", "1", "0", "true"}) {
            AsyncWebServerRequest request;
            request.optIn = value;
            LittleFS.calls = 0;
            handle_debug(&request);
            assert(request.sends == 1);
            assert(request.headers["Cache-Control"] == "no-store");
            assert(request.headers["Vary"] == "X-SugarClock-Identity");
            JsonDocument doc;
            assert(!deserializeJson(doc, request.body));
            assert(doc["mac"] == WiFi.macAddress());
            if (value == "1") {
                assert(doc.size() == 1 && request.body.size() == 27);
                assert(LittleFS.calls == 0);
            } else {
                if (value.empty()) full = request.body;
                assert(request.body == full);
                assert(LittleFS.calls == 2 && doc["fs_used"] == 8823 && doc["fs_total"] == 156782);
                assert(doc["raw_glucose"].is<int>() == valid);
                assert(doc["wifi_status"] == "CONNECTED" && doc["data_age_ms"] == 14000);
            }
        }
    }
}
