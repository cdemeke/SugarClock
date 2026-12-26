#include <ArduinoJson.h>
#include <cassert>
#include <cstring>
#include <string>
#include "config_manager.h"
#include "glucose_freshness.h"
#include "http_client.h"
#include "ota_manager.h"
#include "weather_client.h"

#define SUGARCLOCK_VERSION "0.3.7"
#define SUGARCLOCK_HARDWARE_ID "tc001"
using String = std::string;
struct AsyncWebServerRequest {
    String body;
    void send(int code, const char* type, const String& output) {
        assert(code == 200 && !strcmp(type, "application/json"));
        body = output;
    }
};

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
    strcpy(config.wifi_password, "private-credential");
    weather = {20, "Sunny", 40, 800, 0, true};
    PUBLIC_STATUS(&request);
    assert(!deserializeJson(result, request.body));
    assert(result["weather_temp"] == 20 && result["weather_humidity"] == 40);
    assert(result["weather_desc"] == "Sunny");
    assert(request.body.find("private-credential") == String::npos);

    memset(weather.description, '"', sizeof(weather.description) - 1);
    PUBLIC_STATUS(&request);
    assert(!deserializeJson(result, request.body));
    assert(result["weather_desc"] == weather.description);

    have_weather = false;
    PUBLIC_STATUS(&request);
    assert(!deserializeJson(result, request.body));
    for (auto key : {"weather_temp", "weather_humidity", "weather_desc"})
        assert(!result[key].is<JsonVariantConst>());
}
