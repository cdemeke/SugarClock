#include "ble_manager.h"
#include "http_client.h"
#include "weather_client.h"
#include "config_manager.h"
#include "wifi_manager.h"
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#include <Arduino.h>
#include <atomic>
#include <math.h>

// Only a completed snapshot is exposed to renderers and web handlers. The
// HTTPS worker owns its result until the main loop publishes it.
static WeatherSnapshot published;
static portMUX_TYPE weather_mux=portMUX_INITIALIZER_UNLOCKED;
static std::atomic<bool> weather_paused{false};
static unsigned long last_poll_ms=0;
static WeatherPreFetchCallback pre_fetch_cb=nullptr;
static std::atomic<bool> force_requested{false},force_inflight{false};
static std::atomic<bool> fetch_running{false},fetch_complete{false};
static WeatherSnapshot worker_result;
static AppConfig worker_config;
static bool worker_ok=false,worker_holds_network=false;
// Settings are saved on other tasks. Numbering each change means one made during
// a request is never mistaken for the change that request already covers.
static std::atomic<unsigned> refresh_wanted{0},city_version{0}; // 0: no refresh
static std::atomic<unsigned long> settings_changed_ms{0};
static unsigned refresh_done=0,worker_city=0;
static unsigned long last_refresh_ms=0,held_poll_ms=0;
static bool others_waiting=false;

WeatherSnapshot weather_snapshot() {
    portENTER_CRITICAL(&weather_mux);auto snapshot=published;portEXIT_CRITICAL(&weather_mux);
    return snapshot;
}
// False, publishing nothing, if the city changed after the request started.
static bool publish_weather(const WeatherSnapshot& result) {
    portENTER_CRITICAL(&weather_mux);
    const bool current=worker_city==city_version;
    if(current) published=result;
    portEXIT_CRITICAL(&weather_mux);
    return current;
}

// Detect whether the location string looks like a zip/postal code.
// Returns true for patterns like "90210", "90210,US", "SW1A 1AA,GB"
// Returns false for city patterns like "London,GB", "New York,US"
static bool is_zip_code(const char* loc) {
    if (!loc || strlen(loc) == 0) return false;

    // If first character is a digit, treat as zip code
    // This covers: "90210", "90210,US", "10001", "EC1A,GB", etc.
    if (loc[0] >= '0' && loc[0] <= '9') return true;

    // Check for UK-style postcodes that start with letters: "SW1A 1AA,GB"
    // These have a digit within the first 3 chars and no comma before it
    // Simple heuristic: if there's a space before any comma, and digits mixed in, it's a postcode
    const char* comma = strchr(loc, ',');
    const char* space = strchr(loc, ' ');
    if (space && (!comma || space < comma)) {
        // Has a space before comma (or no comma) — check if digits are present
        for (const char* p = loc; p < (comma ? comma : loc + strlen(loc)); p++) {
            if (*p >= '0' && *p <= '9') return true;
        }
    }

    return false;
}

static void url_encode_query(const char* src, char* dst, size_t dst_len) {
    if (!dst || dst_len == 0) return;
    size_t out = 0;
    for (const unsigned char* p = reinterpret_cast<const unsigned char*>(src ? src : ""); *p && out + 1 < dst_len; ++p) {
        if ((*p >= 'A' && *p <= 'Z') || (*p >= 'a' && *p <= 'z') || (*p >= '0' && *p <= '9') ||
            *p == '-' || *p == '_' || *p == '.' || *p == ',' || *p == '~') {
            dst[out++] = static_cast<char>(*p);
        } else if (out + 3 < dst_len) {
            snprintf(dst + out, dst_len - out, "%%%02X", *p);
            out += 3;
        } else {
            break;
        }
    }
    dst[out] = '\0';
}

// Build the weather API URL with auto-detected location type
static void build_weather_url(const AppConfig& cfg, char* url, size_t url_len) {
    const char* units = cfg.weather_use_f ? "imperial" : "metric";
    char encoded_city[192];
    url_encode_query(cfg.weather_city, encoded_city, sizeof(encoded_city));

    if (is_zip_code(cfg.weather_city)) {
        // Zip/postal code — use zip= parameter
        // If no country code provided, default to US
        if (strchr(cfg.weather_city, ',')) {
            snprintf(url, url_len,
                     "https://api.openweathermap.org/data/2.5/weather?zip=%s&appid=%s&units=%s",
                     encoded_city, cfg.weather_api_key, units);
        } else {
            snprintf(url, url_len,
                     "https://api.openweathermap.org/data/2.5/weather?zip=%s,US&appid=%s&units=%s",
                     encoded_city, cfg.weather_api_key, units);
        }
        Serial.printf("[WEATHER] Using zip code: %s\n", cfg.weather_city);
    } else {
        // City name — use q= parameter
        snprintf(url, url_len,
                 "https://api.openweathermap.org/data/2.5/weather?q=%s&appid=%s&units=%s",
                 encoded_city, cfg.weather_api_key, units);
        Serial.printf("[WEATHER] Using city: %s\n", cfg.weather_city);
    }
}

// Internal fetch logic (shared by loop and force_fetch)
static bool weather_do_fetch(const AppConfig& cfg, WeatherSnapshot& result) {
    auto& current_weather=result.reading;
    auto& last_http_code=result.http_code;
    auto& last_response=result.response;
    auto& ever_received=result.ever_received;
    last_http_code=0;

    if (strlen(cfg.weather_api_key) == 0) {
        strncpy(last_response, "No API key configured", sizeof(last_response) - 1);
        return false;
    }
    if (strlen(cfg.weather_city) == 0) {
        strncpy(last_response, "No location configured", sizeof(last_response) - 1);
        return false;
    }
    if (!wifi_is_connected()) {
        strncpy(last_response, "WiFi not connected", sizeof(last_response) - 1);
        return false;
    }

    char url[300];
    build_weather_url(cfg, url, sizeof(url));

    WiFiClientSecure client;
    client.setInsecure();
    client.setTimeout(10);

    HTTPClient http;
    if (!http.begin(client, url)) {
        Serial.println("[WEATHER] Failed to begin connection");
        last_http_code = -1;
        strncpy(last_response, "Failed to connect", sizeof(last_response) - 1);
        return false;
    }

    http.setTimeout(10000);

    int httpCode = http.GET();
    last_http_code = httpCode;

    if (httpCode == HTTP_CODE_OK) {
        String payload = http.getString();
        strncpy(last_response, payload.c_str(), sizeof(last_response) - 1);
        last_response[sizeof(last_response) - 1] = '\0';

        JsonDocument doc;
        DeserializationError err = deserializeJson(doc, payload);

        if (err) {
            Serial.printf("[WEATHER] JSON parse error: %s\n", err.c_str());
            snprintf(last_response, sizeof(last_response), "JSON parse error: %s", err.c_str());
            http.end();
            return false;
        }

        current_weather.temp = doc["main"]["temp"] | 0.0f;
        current_weather.use_f = cfg.weather_use_f;
        current_weather.humidity = doc["main"]["humidity"] | 0;

        const char* desc = doc["weather"][0]["main"] | "Unknown";
        strncpy(current_weather.description, desc, sizeof(current_weather.description) - 1);
        current_weather.description[sizeof(current_weather.description) - 1] = '\0';

        current_weather.condition_id = doc["weather"][0]["id"] | 0;

        current_weather.received_at_ms = millis();
        current_weather.valid = true;
        ever_received = true;

        Serial.printf("[WEATHER] Temp: %.1f%s, %s, Humidity: %d%%\n",
                      current_weather.temp,
                      cfg.weather_use_f ? "F" : "C",
                      current_weather.description,
                      current_weather.humidity);
        http.end();
        return true;
    } else {
        // Capture error response body for debugging
        String body = http.getString();
        Serial.printf("[WEATHER] HTTP error: %d, body: %s\n", httpCode, body.c_str());

        // Try to extract OWM's error message from JSON
        JsonDocument errDoc;
        if (deserializeJson(errDoc, body) == DeserializationError::Ok) {
            const char* msg = errDoc["message"] | "";
            if (strlen(msg) > 0) {
                snprintf(last_response, sizeof(last_response), "HTTP %d: %s", httpCode, msg);
            } else {
                snprintf(last_response, sizeof(last_response), "HTTP %d", httpCode);
            }
        } else {
            snprintf(last_response, sizeof(last_response), "HTTP %d: %s",
                     httpCode, body.length() > 0 ? body.c_str() : "No response");
        }
    }

    http.end();
    return false;
}

static void weather_worker(void*) {
    worker_ok=weather_do_fetch(worker_config,worker_result);
    if(worker_holds_network) ble_release_network();
    fetch_complete=true;fetch_running=false;
    vTaskDelete(nullptr);
}

void weather_init() {
    refresh_wanted=0;last_refresh_ms=held_poll_ms=0;
    worker_city=city_version;publish_weather(WeatherSnapshot{});
    last_poll_ms=0;force_requested=false;force_inflight=false;
}

void weather_settings_changed(bool new_city,bool fetch) {
    static unsigned version=0; // Callers hold the configuration lock.
    portENTER_CRITICAL(&weather_mux);
    if(new_city) {
        ++city_version;
        auto& reading=published.reading;
        reading.temp=NAN;reading.humidity=0;reading.condition_id=0;reading.description[0]='\0';
    }
    portEXIT_CRITICAL(&weather_mux);
    settings_changed_ms=millis();
    refresh_wanted=fetch ? ++version : 0;
}

// Wait 2 s for further edits, which also lets a new glucose source go first, and
// 30 s between refreshes. Starting would drop a connected phone, so wait for it
// to leave or for a glucose request to pause Bluetooth anyway.
static bool refresh_may_start() {
    const unsigned long changed=settings_changed_ms,now=millis();
    return now-changed>=2000UL && (!last_refresh_ms || now-last_refresh_ms>=30000UL) &&
        !weather_paused && wifi_is_connected() && !ble_network_is_busy() && !ble_is_connected() &&
        !http_request_due_within(20000);
}

void weather_loop() {
    if(fetch_running) return;
    // Read before the settings, so a change in between counts as a later one.
    const unsigned refresh=refresh_wanted,city=city_version;
    // A refresh makes the regular poll due for this pass only. If it cannot start,
    // as when a phone has just connected, the next pass restores the schedule and
    // checks everything again. A wait that was already running must keep its start
    // time, or repeated refusals could hold that request off forever.
    if(held_poll_ms) {last_poll_ms=held_poll_ms;held_poll_ms=0;if(!others_waiting) ble_cancel_network_wait();}
    const bool refresh_pending=refresh && refresh!=refresh_done;
    const bool refresh_due=refresh_pending && refresh_may_start();
    if(refresh_due) {held_poll_ms=last_poll_ms;last_poll_ms=0;others_waiting=ble_network_is_waiting();}
    if(fetch_complete.exchange(false)) {
        if(force_inflight) {worker_result.force_ok=worker_ok;++worker_result.force_generation;}
        // Repeat a web test whose city changed while it ran.
        if(!publish_weather(worker_result) && force_inflight) force_requested=true;
        force_inflight=false;
    }
    if (weather_paused) return;
    const AppConfig cfg=config_snapshot();
    bool forced=force_requested;
    if(!forced) {
        if(!cfg.weather_enabled || !strlen(cfg.weather_api_key) || !wifi_is_connected()) return;
        if(last_poll_ms) {
            const unsigned long interval_ms=(unsigned long)max(5,cfg.weather_poll_min)*60UL*1000UL;
            const unsigned long elapsed=millis()-last_poll_ms;
            if(elapsed<interval_ms) return;
            // Yield only to glucose work due before our original deadline + 10 s.
            // Waiting for a later request would just leave it less room to run.
            // Leave the phone's existing grace period and any BLE wait untouched.
            constexpr uint32_t yield_ms=10000;
            const unsigned long overdue=elapsed-interval_ms;
            if(!refresh_pending && cfg.weather_city[0] && overdue<yield_ms &&
               !ble_is_connected() && !ble_network_is_waiting() &&
               http_request_due_within(yield_ms-overdue)) return;
        }
    }
    const bool needs_network=strlen(cfg.weather_api_key) && strlen(cfg.weather_city) && wifi_is_connected();
    if(needs_network && !ble_acquire_network()) return;
    forced=force_requested.exchange(false);force_inflight=forced;worker_holds_network=needs_network;
    worker_config=cfg;worker_result=weather_snapshot();
    last_poll_ms=millis();
    if(!last_poll_ms) last_poll_ms=~0UL; // Reserve zero for startup, even at rollover.
    fetch_running=true;
    // Drawing belongs to the engine task, before HTTPS starts on the worker.
    if(needs_network && pre_fetch_cb) pre_fetch_cb();
    if(refresh_due) last_refresh_ms=last_poll_ms;
    held_poll_ms=0;
    refresh_done=refresh;worker_city=city;
    if(xTaskCreate(weather_worker,"weather_https",12288,nullptr,1,nullptr)!=pdPASS) {
        if(needs_network) ble_release_network();
        fetch_running=false;
        worker_result.http_code=-1000;
        snprintf(worker_result.response,sizeof(worker_result.response),"Could not start weather request");
        if(forced) {worker_result.force_ok=false;++worker_result.force_generation;}
        publish_weather(worker_result);force_inflight=false;
    }
}

void weather_set_paused(bool paused) {weather_paused=paused;}
bool weather_is_paused() {return weather_paused;}
bool weather_force_fetch() {
    if(weather_paused || force_requested || force_inflight) return false;
    force_requested=true;return true;
}
bool weather_force_pending() {return force_requested || force_inflight;}
bool weather_last_force_ok() {return weather_snapshot().force_ok;}
unsigned long weather_force_generation() {return weather_snapshot().force_generation;}
int weather_get_last_http_code() {return weather_snapshot().http_code;}
WeatherReading weather_get_reading() {return weather_snapshot().reading;}
bool weather_has_data() {const auto snapshot=weather_snapshot();return snapshot.ever_received && snapshot.reading.valid;}

void weather_set_pre_fetch_callback(WeatherPreFetchCallback cb) {
    pre_fetch_cb = cb;
}

void weather_set_mock(float temp, const char* desc, int condition_id) {
    const char* label = desc ? desc : "";
    const bool use_f = config_get().weather_use_f;
    portENTER_CRITICAL(&weather_mux);
    auto& current_weather=published.reading;
    current_weather.temp = temp;
    current_weather.use_f = use_f;
    strncpy(current_weather.description, label, sizeof(current_weather.description) - 1);
    current_weather.description[sizeof(current_weather.description) - 1] = '\0';
    current_weather.condition_id = condition_id;
    current_weather.humidity = 50;
    current_weather.received_at_ms = millis();
    current_weather.valid = true;
    published.ever_received = true;
    portEXIT_CRITICAL(&weather_mux);
    Serial.printf("[WEATHER] Mock set: %.0f° %s (id=%d)\n", temp, label, condition_id);
}
