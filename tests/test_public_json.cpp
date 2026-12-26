#include <ArduinoJson.h>
#include <cassert>
#include <cstring>
#include <memory>
#include <new>
#include <string>
#include "config_manager.h"
#include "glucose_freshness.h"
#include "http_client.h"
#include "ota_manager.h"
#include "weather_client.h"

#define SUGARCLOCK_VERSION "0.3.7"
#define SUGARCLOCK_HARDWARE_ID "tc001"
using String = std::string;
// Mirror the server's non-owning byte source. Read only after the handler returns.
struct AsyncProgmemResponse {
    const uint8_t* data;
    size_t length;
    AsyncProgmemResponse(int code, const char* type, const uint8_t* bytes, size_t size)
        : data(bytes), length(size) {
        assert(code == 200 && !strcmp(type, "application/json"));
    }
    virtual ~AsyncProgmemResponse() = default;
};
struct AsyncWebServerRequest {
    std::unique_ptr<AsyncProgmemResponse> response;
    String error;
    void send(AsyncProgmemResponse* value) {
        response.reset(value);
        error.clear();
    }
    void send(int code, const char* type, const String& output) {
        assert(code == 503 && !strcmp(type, "application/json"));
        response.reset();
        error = output;
    }
    String body() const {
        assert(response && error.empty());
        return String(reinterpret_cast<const char*>(response->data), response->length);
    }
};

enum Failure { NONE, BODY, RESPONSE, UNDERESTIMATE, OVERESTIMATE };
Failure failure = NONE;
size_t allocations = 0, allocated_bytes = 0;
void* operator new[](size_t size, const std::nothrow_t&) noexcept {
    ++allocations;
    allocated_bytes = size;
    return failure == BODY ? nullptr : ::operator new[](size);
}
void* operator new(size_t size, const std::nothrow_t&) noexcept {
    return failure == RESPONSE ? nullptr : ::operator new(size);
}
size_t measureJson(const JsonDocument& doc) {
    return ArduinoJson::measureJson(doc) + (failure == OVERESTIMATE) - (failure == UNDERESTIMATE);
}
struct NoMemory : ArduinoJson::Allocator {
    void* allocate(size_t) override { return nullptr; }
    void* reallocate(void*, size_t) override { return nullptr; }
    void deallocate(void*) override {}
};

int history_count = 0;
int http_get_history(GlucoseHistoryEntry* entries, int limit) {
    assert(history_count <= limit);
    for (int i = 0; i < history_count; ++i)
        entries[i] = {110 + i, i % 7 - 3, 1761216349UL + i * 300UL};
    return history_count;
}

AppConfig config{};
GlucoseReading reading{};
WeatherReading weather{};
bool have_weather = true;
void config_lock() {}
void config_unlock() {}
AppConfig& config_get() { return config; }
GlucoseReading http_get_reading() { return reading; }
unsigned long millis() { return 63748823; }
bool engine_low_glucose_lock_active() { return false; }
int engine_get_state() { return 1; }
const char* engine_state_name(int) { return "GLUCOSE"; }
bool wifi_is_connected() { return true; }
const char* wifi_get_ip() { return "192.0.2.85"; }
int wifi_get_rssi() { return -70; }
unsigned long time_get_uptime_sec() { return 60500; }
int http_get_failure_count() { return 0; }
uint8_t display_get_brightness() { return 40; }
void ota_get_status(OtaStatusSnapshot& s) {
    s = {};
    strcpy(s.running_partition, "ota_0");
    strcpy(s.boot_partition, "ota_0");
}
const char* fleet_installation_id() { return "4fb24598ccbaa8eb"; }
int http_get_delta() { return -1; }
unsigned long http_time_since_last_reading() { return 4000; }
bool weather_has_data() { return have_weather; }
WeatherReading weather_get_reading() { assert(have_weather); return weather; }
int timer_get_state() { return 0; }
int timer_get_remaining_sec() { return 1500; }
int timer_get_session() { return 1; }
int stopwatch_get_state() { return 0; }
int stopwatch_get_elapsed_sec() { return 0; }
bool sysmon_has_data() { return false; }
int sysmon_get_max() { return 100; }
int sysmon_get_value() { return 50; }
const char* sysmon_get_label() { return "CPU"; }
bool countdown_is_configured() { return false; }
long countdown_get_remaining_sec() { return 0; }
#include "public_json.inc"

int main() {
    AsyncWebServerRequest request;
    JsonDocument result;
    reading = {110, TREND_FLAT, "", 0, 0, 0, true};
    config.thresh_low = 80;
    config.thresh_high = 180;
    config.thresh_urgent_high = 250;
    config.thresh_urgent_low = 55;
    config.stale_timeout_min = 20;
    config.poll_interval_sec = 60;
    strcpy(config.wifi_password, "private-credential");
    weather = {20, "Sunny", 40, 800, 0, true};
    PUBLIC_STATUS(&request);
    assert(!deserializeJson(result, request.body()));
    assert(allocations == 1 && allocated_bytes == request.body().size() + 1);
    assert(result["weather_temp"] == 20 && result["weather_humidity"] == 40);
    assert(result["weather_desc"] == "Sunny");
    assert(request.body().find("private-credential") == String::npos);

    memset(reading.message, '\\', sizeof(reading.message) - 1);
    memset(config.device_name, '\n', sizeof(config.device_name) - 1);
    memset(weather.description, '"', sizeof(weather.description) - 1);
    PUBLIC_STATUS(&request);
    assert(!deserializeJson(result, request.body()));
    assert(result["weather_desc"] == weather.description);
    assert(result["device_name"] == config.device_name && result["message"] == reading.message);

    have_weather = false;
    PUBLIC_STATUS(&request);
    assert(!deserializeJson(result, request.body()));
    for (auto key : {"weather_temp", "weather_humidity", "weather_desc"})
        assert(!result[key].is<JsonVariantConst>());

    // Keep a prior response in flight while serializing another request.
    AsyncWebServerRequest empty;
    handle_history(&empty);
    history_count = GLUCOSE_HISTORY_SIZE;
    allocations = 0;
    handle_history(&request);
    assert(empty.body() == R"({"readings":[],"count":0})");
    assert(allocations == 1 && allocated_bytes == request.body().size() + 1);
    assert(!deserializeJson(result, request.body()));
    assert(result["count"] == history_count && result["readings"].size() == GLUCOSE_HISTORY_SIZE);
    for (int i = 0; i < history_count; ++i) {
        auto entry = result["readings"][i];
        assert(entry["glucose"] == 110 + i && entry["delta"] == i % 7 - 3);
        assert(entry["ts"] == 1761216349UL + i * 300UL);
    }

    for (auto fault : {BODY, RESPONSE, UNDERESTIMATE, OVERESTIMATE}) {
        failure = fault;
        for (auto handler : {PUBLIC_STATUS, handle_history}) {
            AsyncWebServerRequest failed;
            handler(&failed);
            assert(!failed.response && failed.error == "{}");
        }
    }
    failure = NONE;
    NoMemory allocator;
    JsonDocument incomplete(&allocator);
    incomplete["field"] = 123;
    assert(incomplete.overflowed());
    allocations = 0;
    send_sized_json(&request, incomplete);
    assert(!request.response && request.error == "{}" && allocations == 0);
    handle_history(&request);
    assert(!deserializeJson(result, request.body()) && result["count"] == history_count);
}
