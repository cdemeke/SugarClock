#include "web_server.h"
#include "glucose_freshness.h"
#include "config_manager.h"
#include "config_patch.h"
#include "companion.h"
#include "fleet_manager.h"
#include "settings_apply.h"
#include "wifi_manager.h"
#include "http_client.h"
#include "libre_client.h"
#include "glucose_engine.h"
#include "time_engine.h"
#include "sensors.h"
#include "display.h"
#include "weather_client.h"
#include "timer_engine.h"
#include "notify_engine.h"
#include "sysmon_engine.h"
#include "countdown_engine.h"
#include "buzzer.h"
#include "ble_manager.h"
#include "hardware_pins.h"
#include "captive_portal.h"
#include "net_check.h"
#include "web_assets.h"
#include "ota_manager.h"
#include "web_request_body.h"
#include "sensitive_json.h"

#include <ESPAsyncWebServer.h>
#include <WebResponseImpl.h>
#include <LittleFS.h>
#include <ArduinoJson.h>
#include <Arduino.h>

static AsyncWebServer server(80);
static bool started = false;

#ifndef SUGARCLOCK_VERSION
#define SUGARCLOCK_VERSION "unknown"
#endif
#ifndef SUGARCLOCK_HARDWARE_ID
#define SUGARCLOCK_HARDWARE_ID "ulanzi-tc001-esp32-4mb"
#endif

// Helper: convert uint32_t RGB to "#RRGGBB" hex string
static String color_to_hex(uint32_t c) {
    char buf[8];
    snprintf(buf, sizeof(buf), "#%02x%02x%02x", (c >> 16) & 0xFF, (c >> 8) & 0xFF, c & 0xFF);
    return String(buf);
}

static const char* wifi_state_name(WifiState st);
static const char* netcheck_name(NetCheckResult r);

static void add_ota_evidence(JsonObject doc, const OtaStatusSnapshot& snapshot, bool pending) {
    doc["current_version"] = snapshot.current_version;
    doc["state"] = ota_state_name(snapshot.state);
    doc["available_version"] = snapshot.available_version;
    doc["progress"] = snapshot.progress;
    doc["last_error"] = snapshot.last_error;
    doc["safety_reason"] = snapshot.safety_reason;
    doc["pending_verification"] = snapshot.pending_verification;
    // Read pending first, as on BLE: failure is final only after pending clears.
    doc["request_pending"] = pending;
    doc["request_failed"] = !pending && fleet_request_failed();
}

static String reading_token(uint32_t revision) {
    char token[9];
    snprintf(token, sizeof(token), "%08x", unsigned(revision));
    return String(token);
}

static void add_clock_reading(JsonDocument& doc, const GlucoseReading& r, int delta, int failures) {
    doc["glucose"] = r.valid ? r.glucose : 0;
    doc["trend"] = r.valid ? TREND_NAMES[r.trend] : "Unknown";
    doc["valid"] = r.valid;
    doc["data_age_sec"] = r.valid ? (millis() - r.received_at_ms) / 1000 : -1;
    doc["state"] = engine_state_name(engine_get_state());
    doc["wifi_connected"] = wifi_is_connected();
    doc["wifi_ip"] = wifi_get_ip();
    doc["wifi_rssi"] = wifi_get_rssi();
    doc["failure_count"] = failures;
    doc["firmware_version"] = SUGARCLOCK_VERSION;
    doc["delta"] = delta;
}

// An explicit projection for status.get. Never include the debug response,
// configuration, saved SSID or provider body in this representation.
static void handle_companion_status(AsyncWebServerRequest* request) {
    JsonDocument doc;
    const auto reading = http_dashboard_reading();
    add_clock_reading(doc, reading.reading, reading.delta, reading.failures);
    JsonObject companion = doc["companion"].to<JsonObject>();
    companion["v"] = 1;
    companion["reading_revision"] = reading_token(reading.revision);
    companion["mac"] = WiFi.macAddress();
    {
        ConfigGuard guard;
        JsonObject wifi = companion["wifi"].to<JsonObject>();
        wifi["state"] = wifi_state_name(wifi_get_state());
        wifi["trial"] = wifi_trial_status_str();
        wifi["detail"] = String(wifi_trial_detail());
        wifi["network_saved"] = config_get().wifi_ssid[0] != 0;
        JsonObject checks = wifi["checks"].to<JsonObject>();
        checks["dns"] = netcheck_name(netcheck_dns());
        checks["data"] = netcheck_name(netcheck_data());
        companion["configuration_saved"] = config_is_durable();
    }
    // Sample admission before the OTA snapshot, as in /api/ota/status.
    const bool pending = fleet_request_pending();
    OtaStatusSnapshot snapshot;
    ota_get_status(snapshot);
    add_ota_evidence(companion["ota"].to<JsonObject>(), snapshot, pending);
    JsonObject result = companion["glucose_result"].to<JsonObject>();
    result["pending"] = http_is_fetching();
    result["http_code"] = reading.code;

    String output;
    serializeJson(doc, output);
    if (doc.overflowed() || output.length() != measureJson(doc)) {
        request->send(503, "application/json", "{}");
        return;
    }
    auto* response = request->beginResponse(200, "application/json", output);
    response->addHeader("Cache-Control", "no-store");
    response->addHeader("Vary", "X-SugarClock-Status");
    request->send(response);
}

static void handle_public_status(AsyncWebServerRequest* request) {
    JsonDocument doc;

    const auto r = http_get_reading();
    add_clock_reading(doc, r, http_get_delta(), http_get_failure_count());
    doc["glucose_display_locked"] = engine_low_glucose_lock_active();
    doc["uptime_sec"] = time_get_uptime_sec();
    doc["brightness"] = display_get_brightness();
    doc["message"] = r.message;
    OtaStatusSnapshot ota;
    ota_get_status(ota);
    doc["installation_id"] = fleet_installation_id();
    doc["hardware"] = SUGARCLOCK_HARDWARE_ID;
    doc["running_partition"] = ota.running_partition;
    doc["boot_partition"] = ota.boot_partition;

    // Glucose color info
    ConfigGuard guard;
    AppConfig& cfg = config_get();
    doc["device_name"] = cfg.device_name;
    doc["use_mmol"] = cfg.use_mmol;
    unsigned long age = http_time_since_last_reading();
    int failures = http_get_failure_count();
    bool is_stale = glucose_display_is_stale(cfg.data_source, age, cfg.stale_timeout_min, failures, cfg.poll_interval_sec);

    if (r.valid) {
        if (is_stale) {
            doc["color"] = "gray";
        } else if (r.glucose < cfg.thresh_urgent_low || r.glucose > cfg.thresh_urgent_high) {
            doc["color"] = "red";
        } else if (r.glucose < cfg.thresh_low || r.glucose > cfg.thresh_high) {
            doc["color"] = "orange";
        } else {
            doc["color"] = "green";
        }
    } else {
        doc["color"] = "gray";
    }

    // Thresholds (for web UI graph)
    JsonObject thresholds = doc["thresholds"].to<JsonObject>();
    thresholds["urgent_low"] = cfg.thresh_urgent_low;
    thresholds["low"] = cfg.thresh_low;
    thresholds["high"] = cfg.thresh_high;
    thresholds["urgent_high"] = cfg.thresh_urgent_high;

    // Weather
    if (weather_has_data()) {
        const WeatherReading& wx = weather_get_reading();
        doc["weather_temp"] = wx.temp;
        doc["weather_desc"] = wx.description;
        doc["weather_humidity"] = wx.humidity;
    }

    // Timer status
    doc["timer_state"] = (int)timer_get_state();
    doc["timer_remaining"] = timer_get_remaining_sec();
    doc["timer_session"] = timer_get_session();

    // Stopwatch status
    doc["stopwatch_state"] = (int)stopwatch_get_state();
    doc["stopwatch_elapsed"] = stopwatch_get_elapsed_sec();

    // Sysmon
    if (sysmon_has_data()) {
        doc["sysmon_label"] = sysmon_get_label();
        doc["sysmon_value"] = sysmon_get_value();
        doc["sysmon_max"] = sysmon_get_max();
    }

    // Countdown
    if (cfg.countdown_enabled && countdown_is_configured()) {
        doc["countdown_remaining"] = countdown_get_remaining_sec();
        doc["countdown_name"] = cfg.countdown_name;
    }

    String output;
    serializeJson(doc, output);
    request->send(200, "application/json", output);
}

// GET /api/status
static void handle_status(AsyncWebServerRequest* request) {
    if (request->header("X-SugarClock-Status") == "1") {
        handle_companion_status(request);
        return;
    }
    handle_public_status(request);
}

static void add_libre_people(JsonDocument& doc) {
    LibreConfigLock lock(config_libre_mutex());
    const AppConfig& cfg = config_get();
    doc["libre_patient_id"] = String(cfg.libre_patient_id);
    doc["libre_patient_name"] = String(cfg.libre_patient_name);
    LibrePatients snapshot = libre_get_patients();
    JsonArray list = doc["libre_patients"].to<JsonArray>();
    if (!snapshot) return;
    for (const LibrePatient& entry : snapshot->people) {
        JsonObject person = list.add<JsonObject>();
        // Explicit string copies: JSON serialization outlives this snapshot.
        person["id"] = String(entry.id);
        person["name"] = String(entry.name);
    }
}

// GET /api/config
static void handle_get_config(AsyncWebServerRequest* request) {
    ConfigGuard guard;
    AppConfig& cfg = config_get();
    JsonDocument doc;
    doc["configuration_saved"] = config_is_durable();

    // Secrets are never echoed back. This endpoint is reachable over plain HTTP,
    // including from an open setup AP, so the UI is told only whether a value is
    // set. POST treats an empty string as "leave unchanged", which is what makes
    // a round-trip through the form safe.
    doc["wifi_ssid"] = cfg.wifi_ssid;
    doc["has_wifi_password"] = strlen(cfg.wifi_password) > 0;
    doc["wifi_security"] = cfg.wifi_security;
    doc["wifi_eap_method"] = cfg.wifi_eap_method;
    doc["wifi_identity"] = cfg.wifi_identity;
    doc["has_wifi_eap_password"] = strlen(cfg.wifi_eap_password) > 0;
    doc["wifi_anon_identity"] = cfg.wifi_anon_identity;
    doc["wifi_validate_ca"] = cfg.wifi_validate_ca;
    doc["has_wifi_ca"] = config_ca_exists();
    doc["glucose_enabled"] = cfg.glucose_enabled;
    doc["data_source"] = cfg.data_source;
    doc["has_server_url"] = strlen(cfg.server_url) > 0;
    doc["has_auth_token"] = strlen(cfg.auth_token) > 0;
    doc["dexcom_username"] = cfg.dexcom_username;
    doc["has_dexcom_password"] = strlen(cfg.dexcom_password) > 0;
    doc["dexcom_us"] = cfg.dexcom_us;
    doc["libre_email"] = cfg.libre_email;
    doc["has_libre_password"] = strlen(cfg.libre_password) > 0;
    doc["libre_region"] = cfg.libre_region;
    add_libre_people(doc);
    doc["poll_interval"] = cfg.poll_interval_sec;
    doc["brightness"] = cfg.brightness;
    doc["auto_brightness"] = cfg.auto_brightness;
    doc["glucose_only_when_low"] = cfg.glucose_only_when_low;
    doc["show_delta"] = cfg.show_delta;
    doc["use_mmol"] = cfg.use_mmol;
    doc["thresh_urgent_low"] = cfg.thresh_urgent_low;
    doc["thresh_low"] = cfg.thresh_low;
    doc["thresh_high"] = cfg.thresh_high;
    doc["thresh_urgent_high"] = cfg.thresh_urgent_high;
    doc["timezone"] = cfg.timezone;
    doc["use_24h"] = cfg.use_24h;
    doc["time_display_enabled"] = cfg.time_display_enabled;
    doc["default_mode"] = cfg.default_mode;
    doc["ambient_enabled"] = cfg.ambient_enabled;
    doc["ambient_style"] = cfg.ambient_style;
    doc["ambient_use_glucose_colors"] = cfg.ambient_use_glucose_colors;
    doc["ambient_character"] = cfg.ambient_creature;
    doc["ambient_creature"] = cfg.ambient_creature == 1 ? 1 : 0;
    doc["ambient_seasonal"] = cfg.ambient_seasonal;

    // Alerts
    doc["alert_enabled"] = cfg.alert_enabled;
    doc["alert_mode"] = cfg.alert_mode;
    doc["alert_low"] = cfg.alert_low;
    doc["alert_high"] = cfg.alert_high;
    doc["alert_snooze_min"] = cfg.alert_snooze_min;
    doc["alarm_hz"] = cfg.alarm_hz;
    doc["alarm_style"] = cfg.alarm_style;

    // Theme colors
    doc["color_urgent_low"] = color_to_hex(cfg.color_urgent_low);
    doc["color_low"] = color_to_hex(cfg.color_low);
    doc["color_in_range"] = color_to_hex(cfg.color_in_range);
    doc["color_high"] = color_to_hex(cfg.color_high);
    doc["color_urgent_high"] = color_to_hex(cfg.color_urgent_high);
    doc["color_stale"] = color_to_hex(cfg.color_stale);

    // Clock & weather colors
    doc["color_clock"] = color_to_hex(cfg.color_clock);
    doc["color_weather"] = color_to_hex(cfg.color_weather);

    // Night mode
    doc["night_mode_enabled"] = cfg.night_mode_enabled;
    doc["night_start_hour"] = cfg.night_start_hour;
    doc["night_end_hour"] = cfg.night_end_hour;
    doc["night_brightness"] = cfg.night_brightness;

    // Stale timeout
    doc["stale_timeout_min"] = cfg.stale_timeout_min;

    // Weather
    doc["weather_enabled"] = cfg.weather_enabled;
    doc["has_weather_api_key"] = strlen(cfg.weather_api_key) > 0;
    doc["weather_city"] = cfg.weather_city;
    doc["weather_use_f"] = cfg.weather_use_f;
    doc["weather_poll_min"] = cfg.weather_poll_min;

    // Date
    doc["date_on_time_screen"] = cfg.date_on_time_screen;
    doc["date_format"] = cfg.date_format;

    // Timer
    doc["timer_enabled"] = cfg.timer_enabled;
    doc["timer_work_min"] = cfg.timer_work_min;
    doc["timer_break_min"] = cfg.timer_break_min;
    doc["timer_long_break_min"] = cfg.timer_long_break_min;
    doc["timer_sessions"] = cfg.timer_sessions;
    doc["timer_buzzer"] = cfg.timer_buzzer;

    // Stopwatch
    doc["stopwatch_enabled"] = cfg.stopwatch_enabled;

    // Notifications
    doc["notify_enabled"] = cfg.notify_enabled;
    doc["notify_default_duration"] = cfg.notify_default_duration;
    doc["notify_allow_buzzer"] = cfg.notify_allow_buzzer;

    // Sysmon
    doc["sysmon_enabled"] = cfg.sysmon_enabled;
    doc["sysmon_label"] = cfg.sysmon_label;
    doc["sysmon_display_mode"] = cfg.sysmon_display_mode;
    doc["sysmon_warn_pct"] = cfg.sysmon_warn_pct;
    doc["sysmon_crit_pct"] = cfg.sysmon_crit_pct;

    // Countdown
    doc["countdown_enabled"] = cfg.countdown_enabled;
    doc["countdown_name"] = cfg.countdown_name;
    doc["countdown_target"] = cfg.countdown_target;

    // Auto-cycle & automatic updates
    doc["auto_cycle_enabled"] = cfg.auto_cycle_enabled;
    doc["auto_cycle_sec"] = cfg.auto_cycle_sec;
    doc["auto_update_enabled"] = cfg.auto_update_enabled;
    doc["auto_update_hour"] = cfg.auto_update_hour;
    doc["device_name"] = cfg.device_name;

    String output;
    serializeJson(doc, output);
    request->send(200, "application/json", output);
}

// POST /api/config (JSON body) — accumulate chunks before parsing
static void handle_post_config(AsyncWebServerRequest* request, uint8_t* data, size_t len, size_t index, size_t total) {
    WebRequestBody body;
    if (!body.receive(request,data,len,index,total,4095)) return;
    SensitiveJsonAllocator allocator;
    JsonDocument doc(&allocator);
    DeserializationError err=deserializeJson(doc,body.data(),body.size(),DeserializationOption::NestingLimit(6));
    if(err) {request->send(400,"application/json","{\"error\":\"Invalid JSON\"}");return;}
    if(ota_is_busy()) {request->send(409,"application/json","{\"error\":\"ota_busy\"}");return;}
    ConfigGuard guard;
    AppConfig candidate=config_get();
    SensitiveScope<AppConfig> erase_candidate(candidate);
    LibrePatients people=libre_get_patients();
    const char* error=config_patch(candidate,doc.as<JsonObjectConst>(),true,people.get());
    if(error) { request->send(400,"application/json",String("{\"error\":\"")+error+"\"}");return; }
    const AppConfig& current=config_get();
    if(strcmp(candidate.wifi_ssid,current.wifi_ssid) || strcmp(candidate.wifi_password,current.wifi_password) ||
       candidate.wifi_security!=current.wifi_security || candidate.wifi_eap_method!=current.wifi_eap_method ||
       strcmp(candidate.wifi_identity,current.wifi_identity) || strcmp(candidate.wifi_eap_password,current.wifi_eap_password) ||
       strcmp(candidate.wifi_anon_identity,current.wifi_anon_identity) || candidate.wifi_validate_ca!=current.wifi_validate_ca) {
        request->send(409,"application/json","{\"error\":\"use_wifi_trial\"}");return;
    }
    if(!settings_apply(candidate)) { request->send(500,"application/json","{\"error\":\"persistence_failed\"}");return; }

    request->send(200, "application/json", "{\"status\":\"ok\"}");
}

static String frame_etag(uint32_t epoch, uint32_t sequence) {
    char value[48];
    snprintf(value, sizeof(value), "\"frame-%08lx-%lu\"", (unsigned long)epoch, (unsigned long)sequence);
    return String(value);
}

// Own pixels inside the response object: no growable 768-byte String and no
// reference to a render buffer that might be reused before TCP finishes sending.
class DisplayFrameResponse final : public AsyncAbstractResponse {
    DisplayFrame frame_;
    size_t offset_ = 0;
public:
    explicit DisplayFrameResponse(uint32_t epoch) {
        display_copy_frame(frame_);
        _code = 200;
        _contentType = "application/octet-stream";
        _contentLength = sizeof(frame_.rgb);
        addHeader("ETag", frame_etag(epoch, frame_.sequence));
        addHeader("X-Display-Sequence", String(frame_.sequence));
    }
    bool _sourceValid() const override { return true; }
    size_t _fillBuffer(uint8_t* buffer, size_t max_len) override {
        const size_t remaining = sizeof(frame_.rgb) - offset_;
        const size_t count = max_len < remaining ? max_len : remaining;
        memcpy(buffer, frame_.rgb + offset_, count);
        offset_ += count;
        return count;
    }
};

// GET /api/display/frame: renew demand before checking the conditional ETag.
static void handle_display_frame(AsyncWebServerRequest* request) {
    const DisplayFrameStatus frame = display_request_frame();
    AsyncWebServerResponse* response;
    if (!frame.ready) {
        response = request->beginResponse(204); // Render loop will capture a fresh frame shortly.
    } else if (request->header("If-None-Match") == frame_etag(frame.epoch, frame.sequence)) {
        response = request->beginResponse(304);
        response->addHeader("ETag", frame_etag(frame.epoch, frame.sequence));
        response->addHeader("X-Display-Sequence", String(frame.sequence));
    } else {
        response = new DisplayFrameResponse(frame.epoch);
    }
    response->addHeader("Cache-Control", "no-store");
    response->addHeader("X-Display-Mode", engine_state_name(engine_get_state()));
    char device_id[13];
    snprintf(device_id, sizeof(device_id), "%012llX", ESP.getEfuseMac());
    response->addHeader("X-Device-Id", device_id);
    // Independent of pixel ETags. A correction or invalidation can arrive
    // while a different screen is displayed, including on 304 responses.
    if (request->header("X-R") == "1") {
        response->addHeader("X-R", reading_token(http_reading_revision()));
    }
    request->send(response);
}

// GET /api/debug
static void handle_debug(AsyncWebServerRequest* request) {
    JsonDocument doc;

    doc["last_http_code"] = http_get_last_response_code();
    doc["last_http_body"] = http_get_last_response_body();
    doc["failure_count"] = http_get_failure_count();
    doc["ever_received"] = http_has_ever_received();
    doc["wifi_rssi"] = wifi_get_rssi();
    doc["wifi_status"] = wifi_get_status();
    doc["free_heap"] = ESP.getFreeHeap();
    doc["min_free_heap"] = ESP.getMinFreeHeap();
    doc["largest_free_block"] = ESP.getMaxAllocHeap();
    doc["uptime_sec"] = time_get_uptime_sec();
    doc["display_state"] = engine_state_name(engine_get_state());
    doc["ldr_raw"] = sensors_get_ldr();
    doc["auto_brightness_val"] = sensors_get_auto_brightness();
    doc["battery_voltage"] = sensors_get_battery_voltage();
    doc["battery_percent"] = sensors_get_battery_percent();

    // Button GPIO states (LOW = pressed on active-LOW buttons)
    doc["btn_left_raw"] = digitalRead(PIN_BUTTON_LEFT);
    doc["btn_middle_raw"] = digitalRead(PIN_BUTTON_MIDDLE);
    doc["btn_right_raw"] = digitalRead(PIN_BUTTON_RIGHT);
    doc["user_mode"] = engine_state_name(engine_get_user_mode());

    // MAC address
    doc["mac"] = WiFi.macAddress();

    // LittleFS info
    doc["fs_used"] = LittleFS.usedBytes();
    doc["fs_total"] = LittleFS.totalBytes();

    unsigned long age = http_time_since_last_reading();
    doc["data_age_ms"] = (age == ULONG_MAX) ? -1 : (long)age;

    const GlucoseReading& r = http_get_reading();
    if (r.valid) {
        doc["raw_glucose"] = r.glucose;
        doc["raw_trend"] = TREND_NAMES[r.trend];
        doc["raw_message"] = r.message;
        doc["raw_force_mode"] = r.force_mode;
        doc["raw_delta"] = http_get_delta();
    }

    String output;
    serializeJson(doc, output);
    request->send(200, "application/json", output);
}

// GET /api/history
static void handle_history(AsyncWebServerRequest* request) {
    JsonDocument doc;

    GlucoseHistoryEntry entries[GLUCOSE_HISTORY_SIZE];
    int count = http_get_history(entries, GLUCOSE_HISTORY_SIZE);

    JsonArray readings = doc["readings"].to<JsonArray>();
    for (int i = 0; i < count; i++) {
        JsonObject entry = readings.add<JsonObject>();
        entry["glucose"] = entries[i].glucose;
        entry["delta"] = entries[i].delta;
        entry["ts"] = entries[i].timestamp;
    }
    doc["count"] = count;

    String output;
    serializeJson(doc, output);
    request->send(200, "application/json", output);
}

// GET /api/timer
static void handle_timer_status(AsyncWebServerRequest* request) {
    JsonDocument doc;
    doc["timer_state"] = (int)timer_get_state();
    doc["timer_remaining"] = timer_get_remaining_sec();
    doc["timer_session"] = timer_get_session();
    doc["timer_total_sessions"] = timer_get_total_sessions();
    doc["stopwatch_state"] = (int)stopwatch_get_state();
    doc["stopwatch_elapsed"] = stopwatch_get_elapsed_sec();

    String output;
    serializeJson(doc, output);
    request->send(200, "application/json", output);
}

// GET /api/ota/status
static void handle_ota_status(AsyncWebServerRequest* request) {
    // Sample admission first so a completed request's OTA snapshot cannot be
    // paired with a terminal flag read after an older snapshot was captured.
    const bool pending=fleet_request_pending();
    OtaStatusSnapshot snapshot;
    ota_get_status(snapshot);
    JsonDocument doc;
    add_ota_evidence(doc.to<JsonObject>(), snapshot, pending);
    doc["last_check"] = snapshot.last_check;
    doc["auto_update_enabled"] = snapshot.auto_update_enabled;
    doc["auto_update_hour"] = snapshot.auto_update_hour;
    doc["running_partition"] = snapshot.running_partition;
    doc["boot_partition"] = snapshot.boot_partition;
    String output;
    serializeJson(doc, output);
    request->send(200, "application/json", output);
}

static void send_ota_request_result(AsyncWebServerRequest* request, OtaRequestResult result) {
    switch (result) {
        case OTA_REQUEST_QUEUED:
            request->send(202, "application/json", "{\"status\":\"queued\"}");
            break;
        case OTA_REQUEST_BUSY:
            request->send(409, "application/json", "{\"error\":\"ota_busy\"}");
            break;
        case OTA_REQUEST_UNSAFE: {
            OtaStatusSnapshot snapshot;
            ota_get_status(snapshot);
            JsonDocument doc;
            doc["error"] = "safety_requirements_not_met";
            doc["reason"] = snapshot.safety_reason;
            String output;
            serializeJson(doc, output);
            request->send(412, "application/json", output);
            break;
        }
        case OTA_REQUEST_NO_UPDATE:
            request->send(409, "application/json", "{\"error\":\"no_update_available\"}");
            break;
        default:
            request->send(500, "application/json", "{\"error\":\"internal_failure\"}");
            break;
    }
}

static void handle_ota_settings(AsyncWebServerRequest* request,uint8_t* data,size_t len,size_t index,size_t total) {
    handle_post_config(request,data,len,index,total);
}

// POST /api/notify
static void handle_post_notify(AsyncWebServerRequest* request, uint8_t* data, size_t len, size_t index, size_t total) {
    WebRequestBody body;
    if (!body.receive(request, data, len, index, total, 511)) return;

    ConfigGuard guard;
    AppConfig& cfg = config_get();
    if (!cfg.notify_enabled) {
        request->send(403, "application/json", "{\"error\":\"Notifications disabled\"}");
        return;
    }

    JsonDocument doc;
    DeserializationError err = deserializeJson(doc, body.data(), body.size());
    if (err) {
        request->send(400, "application/json", "{\"error\":\"Invalid JSON\"}");
        return;
    }

    const char* text = doc["text"] | "";
    if (strlen(text) == 0) {
        request->send(400, "application/json", "{\"error\":\"Missing text\"}");
        return;
    }

    int duration = doc["duration_sec"] | cfg.notify_default_duration;
    if (duration < 1) duration = 1;
    if (duration > 600) duration = 600;
    bool urgent = doc["urgent"] | false;

    notify_push(text, duration, urgent);
    request->send(200, "application/json", "{\"status\":\"ok\"}");
}

// POST /api/sysmon
static void handle_post_sysmon(AsyncWebServerRequest* request, uint8_t* data, size_t len, size_t index, size_t total) {
    WebRequestBody body;
    if (!body.receive(request, data, len, index, total, 511)) return;

    ConfigGuard guard;
    AppConfig& cfg = config_get();
    if (!cfg.sysmon_enabled) {
        request->send(403, "application/json", "{\"error\":\"System monitor disabled\"}");
        return;
    }

    JsonDocument doc;
    DeserializationError err = deserializeJson(doc, body.data(), body.size());
    if (err) {
        request->send(400, "application/json", "{\"error\":\"Invalid JSON\"}");
        return;
    }

    const char* label = doc["label"] | cfg.sysmon_label;
    int value = doc["value"] | 0;
    int max_val = doc["max"] | 100;

    sysmon_push(label, value, max_val);
    request->send(200, "application/json", "{\"status\":\"ok\"}");
}

// POST /api/test/weather
static void handle_test_weather(AsyncWebServerRequest* request) {
    unsigned long generation = weather_force_generation();
    if (!weather_force_fetch()) {
        request->send(409, "application/json", "{\"ok\":false,\"error\":\"Network busy\"}");
        return;
    }
    JsonDocument doc;
    doc["queued"] = true;
    doc["after_generation"] = generation;
    String output;
    serializeJson(doc, output);
    request->send(202, "application/json", output);
}

// GET /api/test/weather/result
static void handle_test_weather_result(AsyncWebServerRequest* request) {
    const auto snapshot=weather_snapshot();
    bool ok = snapshot.force_ok;
    JsonDocument doc;
    doc["generation"] = snapshot.force_generation;
    doc["pending"] = weather_force_pending();
    doc["ok"] = ok;
    doc["http_code"] = snapshot.http_code;

    if (ok) {
        const WeatherReading& wx = snapshot.reading;
        doc["temp"] = wx.temp;
        doc["description"] = wx.description;
        doc["humidity"] = wx.humidity;
    } else {
        doc["error"] = snapshot.response;
    }

    String output;
    serializeJson(doc, output);
    request->send(200, "application/json", output);
}

// POST /api/test/weather-mock
static void handle_test_weather_mock(AsyncWebServerRequest* request, uint8_t* data, size_t len, size_t index, size_t total) {
    WebRequestBody body;
    if (!body.receive(request, data, len, index, total, 511)) return;

    JsonDocument doc;
    DeserializationError err = deserializeJson(doc, body.data(), body.size());
    if (err) {
        request->send(400, "application/json", "{\"error\":\"Invalid JSON\"}");
        return;
    }

    float temp = doc["temp"] | 32.0f;
    const char* desc = doc["description"] | "Mock";
    int cid = doc["condition_id"] | 800;

    weather_set_mock(temp, desc, cid);

    // Force weather enabled + switch to weather display
    ConfigGuard guard;
    AppConfig& cfg = config_get();
    cfg.weather_enabled = true;
    engine_rebuild_toggle_order();
    engine_force_state(STATE_WEATHER_DISPLAY);

    JsonDocument resp;
    resp["status"] = "ok";
    resp["condition_id"] = cid;
    resp["description"] = desc;
    resp["temp"] = temp;

    String output;
    serializeJson(resp, output);
    request->send(200, "application/json", output);
}

// POST /api/test/glucose
static void handle_test_glucose(AsyncWebServerRequest* request) {
    AppConfig cfg=config_snapshot();
    if(cfg.data_source!=2 && (!wifi_is_connected() || !config_has_server())) {
        request->send(400,"application/json","{\"ok\":false,\"error\":\"Configure WiFi and a data source first\"}");return;
    }
    unsigned long generation=http_fetch_generation();
    if(!http_force_fetch()) {request->send(409,"application/json","{\"ok\":false,\"error\":\"Network busy\"}");return;}
    JsonDocument doc;doc["queued"]=true;doc["after_generation"]=generation;
    String output;serializeJson(doc,output);request->send(202,"application/json",output);
}
static void handle_test_glucose_result(AsyncWebServerRequest* request) {
    auto reading=http_get_reading();JsonDocument doc;
    doc["generation"]=http_fetch_generation();doc["pending"]=http_is_fetching();
    doc["ok"]=reading.valid && http_get_failure_count()==0;
    doc["glucose"]=reading.valid ? reading.glucose : 0;doc["trend"]=reading.valid ? TREND_NAMES[reading.trend] : "Unknown";
    doc["http_code"]=http_get_last_response_code();
    if(!reading.valid || http_get_failure_count()) doc["error"]="No new valid reading; check provider credentials and network access";
    String output;serializeJson(doc,output);request->send(200,"application/json",output);
}

// POST /api/display/next
static void handle_display_navigation(AsyncWebServerRequest* request, bool forward) {
    const bool changed = forward ? engine_toggle_mode() : engine_toggle_mode_prev();
    JsonDocument doc;
    doc["status"] = changed ? "ok" : "locked";
    doc["locked"] = !changed;
    doc["mode"] = engine_state_name(engine_get_user_mode());
    if (!changed) {
        doc["error"] = "Blood sugar display is locked while glucose is low.";
        doc["reason"] = "low_glucose";
    }
    String output;
    serializeJson(doc, output);
    request->send(changed ? 200 : 409, "application/json", output);
}

static void handle_display_next(AsyncWebServerRequest* request) {
    handle_display_navigation(request, true);
}

static void handle_display_prev(AsyncWebServerRequest* request) {
    handle_display_navigation(request, false);
}

// POST /api/restart
static void handle_restart(AsyncWebServerRequest* request) {
    request->send(200, "application/json", "{\"status\":\"restarting\"}");
    delay(500);
    ESP.restart();
}

// POST /api/factory-reset
static void handle_factory_reset(AsyncWebServerRequest* request) {
    config_reset();
    request->send(200, "application/json", "{\"status\":\"factory reset, restarting\"}");
    delay(500);
    ESP.restart();
}

// ---------------------------------------------------------------------------
// Sound tests. Every test is time-limited; the buzzer task starts it and a
// middle-button tap (snooze) or /api/test/sound/stop ends it early.

// Reads an optional integer query parameter. False if present but malformed
// or outside [lo, hi]; `value` keeps its default when absent.
static bool sound_param(AsyncWebServerRequest* request, const char* name, long lo, long hi, long& value) {
    if (!request->hasParam(name)) return true;
    const char* text = request->getParam(name)->value().c_str();
    char* end = nullptr;
    long parsed = strtol(text, &end, 10);
    if (end == text || *end || parsed < lo || parsed > hi) return false;
    value = parsed;
    return true;
}

static void send_sound_error(AsyncWebServerRequest* request, const char* error) {
    char body[96];
    snprintf(body, sizeof(body), "{\"ok\":false,\"error\":\"%s\"}", error);
    request->send(400, "application/json", body);
}

static void send_sound_started(AsyncWebServerRequest* request, unsigned long duration_ms) {
    char body[64];
    snprintf(body, sizeof(body), "{\"ok\":true,\"duration_ms\":%lu}", duration_ms);
    request->send(200, "application/json", body);
}

// POST /api/test/alarm?kind=urgent|warning|technical&seconds=1-300&freq=200-8000
//      &style=steady|chirp|warble|siren|mix   (chirp=1 is short for style=chirp)
// Pitch and style default to the saved alarm settings.
static void handle_test_alarm(AsyncWebServerRequest* request) {
    const AppConfig cfg = config_snapshot();
    AlarmKind kind = request->hasParam("kind") ?
        alarm_kind_from_name(request->getParam("kind")->value().c_str()) : ALARM_NONE;
    long seconds = 30, hz = cfg.alarm_hz, chirp = 0;
    AlarmStyle style = cfg.alarm_style >= 0 && cfg.alarm_style < ALARM_STYLE_COUNT
        ? (AlarmStyle)cfg.alarm_style : ALARM_STYLE_STEADY;
    if (kind == ALARM_NONE) return send_sound_error(request, "kind must be urgent, warning or technical");
    if (!sound_param(request, "seconds", 1, 300, seconds)) return send_sound_error(request, "seconds must be 1-300");
    if (!sound_param(request, "freq", 200, 8000, hz)) return send_sound_error(request, "freq must be 200-8000");
    if (!sound_param(request, "chirp", 0, 1, chirp)) return send_sound_error(request, "chirp must be 0 or 1");
    if (chirp) style = ALARM_STYLE_CHIRP;
    if (request->hasParam("style")) {
        style = alarm_style_from_name(request->getParam("style")->value().c_str());
        if (style == ALARM_STYLE_COUNT) return send_sound_error(request, "style must be steady, chirp, warble, siren or mix");
    }
    buzzer_test_drill(kind, seconds * 1000UL, (uint16_t)hz, style);
    send_sound_started(request, seconds * 1000UL);
}

// POST /api/test/tone?freq=200-8000&ms=50-10000[&style=name] (style plays continuously)
static void handle_test_tone(AsyncWebServerRequest* request) {
    long hz = ALARM_DEFAULT_HZ, ms = 1000;
    if (!sound_param(request, "freq", 200, 8000, hz)) return send_sound_error(request, "freq must be 200-8000");
    if (!sound_param(request, "ms", 50, 10000, ms)) return send_sound_error(request, "ms must be 50-10000");
    AlarmStyle style = ALARM_STYLE_STEADY;
    if (request->hasParam("style")) {
        style = alarm_style_from_name(request->getParam("style")->value().c_str());
        if (style == ALARM_STYLE_COUNT) return send_sound_error(request, "style must be steady, chirp, warble, siren or mix");
    }
    buzzer_test_tone((uint16_t)hz, ms, style);
    send_sound_started(request, ms);
}

// POST /api/test/sweep?from=200-8000&to=200-8000&step=&ms=300-5000 (at most 100 steps)
static void handle_test_sweep(AsyncWebServerRequest* request) {
    long from = 2000, to = 4000, step = 100, ms = 1000;
    if (!sound_param(request, "from", 200, 8000, from) || !sound_param(request, "to", 200, 8000, to)) {
        return send_sound_error(request, "from and to must be 200-8000");
    }
    if (!sound_param(request, "step", 1, 7800, step)) return send_sound_error(request, "step must be 1-7800");
    if (!sound_param(request, "ms", 300, 5000, ms)) return send_sound_error(request, "ms must be 300-5000");
    const long steps = labs(to - from) / step + 1;
    if (steps > 100) return send_sound_error(request, "at most 100 steps");
    buzzer_test_sweep((uint16_t)from, (uint16_t)to, (uint16_t)step, ms);
    send_sound_started(request, steps * ms);
}

// POST /api/test/sound/stop
static void handle_test_sound_stop(AsyncWebServerRequest* request) {
    buzzer_test_stop();
    request->send(200, "application/json", "{\"ok\":true}");
}


// ---------------------------------------------------------------------------
// WiFi setup portal API
//
// ESPAsyncWebServer runs handlers on the async TCP task; blocking there stalls
// every other connection and can trip the watchdog. Nothing below waits on the
// radio — scans and connection attempts are queued and driven from wifi_loop().

static const char* wifi_state_name(WifiState st) {
    switch (st) {
        case WIFI_ST_CONNECTING: return "connecting";
        case WIFI_ST_CONNECTED:  return "connected";
        case WIFI_ST_RETRY_WAIT: return "retry_wait";
        case WIFI_ST_SETUP_AP:   return "setup_ap";
        default:                 return "idle";
    }
}

static const char* netcheck_name(NetCheckResult r) {
    switch (r) {
        case NC_OK:   return "ok";
        case NC_FAIL: return "fail";
        default:      return "unknown";
    }
}

// GET /api/wifi/scan — cached results only; scanning is never background-polled
static void handle_wifi_scan(AsyncWebServerRequest* request) {
    JsonDocument doc;
    doc["scanning"] = wifi_scan_in_progress();
    doc["age_ms"] = wifi_scan_age_ms();
    if(wifi_scan_failed()) doc["error"] = "Wi-Fi search failed. Previous results may be out of date.";

    JsonArray arr = doc["networks"].to<JsonArray>();
    for (int i = 0; i < wifi_scan_count(); i++) {
        const WifiScanEntry* e = wifi_scan_get(i);
        if (!e) continue;
        JsonObject o = arr.add<JsonObject>();
        o["ssid"] = e->ssid;
        o["rssi"] = e->rssi;
        o["channel"] = e->channel;
        o["enc"] = e->enc;
        o["enterprise"] = e->enterprise;
    }

    String output;
    serializeJson(doc, output);
    request->send(200, "application/json", output);
}

// POST /api/wifi/scan/refresh — kicks off an async scan and returns immediately
static void handle_wifi_scan_refresh(AsyncWebServerRequest* request) {
    bool ok = wifi_scan_start();
    JsonDocument doc;
    doc["started"] = ok;
    doc["scanning"] = wifi_scan_in_progress();
    if (!ok) doc["error"] = wifi_scan_in_progress() ? "A scan is already running":"Wi-Fi search failed to start";
    String output;
    serializeJson(doc, output);
    request->send(200, "application/json", output);
}

// GET /api/wifi/status — poll target for the portal page
static void handle_wifi_status(AsyncWebServerRequest* request) {
    ConfigGuard guard;
    JsonDocument doc;
    doc["state"] = wifi_state_name(wifi_get_state());
    doc["trial"] = wifi_trial_status_str();
    doc["trial_ssid"] = wifi_trial_ssid();
    doc["detail"] = wifi_trial_detail();
    doc["connected"] = wifi_is_connected();
    doc["ip"] = wifi_get_ip();
    doc["rssi"] = wifi_get_rssi();
    doc["ssid"] = config_get().wifi_ssid;
    doc["enterprise"] = config_has_enterprise();
    doc["ap_active"] = wifi_is_ap_mode();
    doc["ap_ssid"] = wifi_get_ap_ssid();
    doc["ap_ip"] = wifi_get_ap_ip();
    doc["ap_stations"] = wifi_ap_station_count();

    JsonObject checks = doc["checks"].to<JsonObject>();
    checks["dns"] = netcheck_name(netcheck_dns());
    checks["data"] = netcheck_name(netcheck_data());
    checks["ntp"] = netcheck_name(netcheck_ntp());
    checks["host"] = netcheck_data_host();
    checks["summary"] = netcheck_summary();
    checks["running"] = netcheck_running();

    String output;
    serializeJson(doc, output);
    request->send(200, "application/json", output);
}

// POST /api/wifi/connect — start a trial. Credentials are not persisted here;
// wifi_loop() writes them to NVS only once the join actually succeeds.
static void handle_wifi_connect(AsyncWebServerRequest* request, uint8_t* data, size_t len, size_t index, size_t total) {
    WebRequestBody body;
    if (!body.receive(request,data,len,index,total,1023)) return;
    SensitiveJsonAllocator allocator;
    JsonDocument doc(&allocator);
    if (deserializeJson(doc, body.data(), body.size(), DeserializationOption::NestingLimit(6))) {
        request->send(400, "application/json", "{\"error\":\"Invalid JSON\"}");
        return;
    }

    WifiTrialParams p;
    memset(&p, 0, sizeof(p));
    SensitiveScope<WifiTrialParams> erase_params(p);
    strncpy(p.ssid, doc["ssid"] | "", sizeof(p.ssid) - 1);
    p.security = doc["security"] | 0;
    p.eap_method = doc["eap_method"] | 0;
    strncpy(p.identity, doc["identity"] | "", sizeof(p.identity) - 1);
    strncpy(p.password, doc["password"] | "", sizeof(p.password) - 1);
    strncpy(p.anon_identity, doc["anon_identity"] | "", sizeof(p.anon_identity) - 1);
    p.validate_ca = doc["validate_ca"] | false;

    if (p.ssid[0] == '\0') {
        request->send(400, "application/json", "{\"error\":\"ssid is required\"}");
        return;
    }
    if (strlen(p.ssid) > 32) {
        request->send(400, "application/json", "{\"error\":\"ssid must be 32 characters or fewer\"}");
        return;
    }
    if (p.security != 0 && p.security != 1) {
        request->send(400, "application/json", "{\"error\":\"unsupported security type\"}");
        return;
    }
    if (p.eap_method != 0 && p.eap_method != 1) {
        request->send(400, "application/json", "{\"error\":\"unsupported EAP method\"}");
        return;
    }
    if (p.security == 1 && p.identity[0] == '\0') {
        request->send(400, "application/json", "{\"error\":\"identity is required for enterprise networks\"}");
        return;
    }

    if (p.validate_ca && !config_ca_exists()) {
        request->send(400, "application/json", "{\"error\":\"upload a CA certificate before enabling validation\"}");
        return;
    }

    if (!wifi_trial_start(p)) {
        request->send(409, "application/json", "{\"error\":\"A connection attempt is already running\"}");
        return;
    }

    request->send(202, "application/json", "{\"status\":\"started\"}");
}

// POST /api/wifi/ca — raw PEM body
static void handle_wifi_ca_upload(AsyncWebServerRequest* request, uint8_t* data, size_t len, size_t index, size_t total) {
    WebRequestBody body;
    if (!body.receive(request,data,len,index,total,4095)) return;
    const char* ca_body = body.data();

    if (!strstr(ca_body, "-----BEGIN CERTIFICATE-----") ||
        !strstr(ca_body, "-----END CERTIFICATE-----")) {
        request->send(400, "application/json", "{\"error\":\"Expected a PEM certificate\"}");
        return;
    }
    if (!config_ca_write(ca_body, body.size())) {
        request->send(500, "application/json", "{\"error\":\"Failed to store certificate\"}");
        return;
    }
    request->send(200, "application/json", "{\"status\":\"ok\"}");
}

// DELETE /api/wifi/ca
static void handle_wifi_ca_delete(AsyncWebServerRequest* request) {
    if (!config_ca_delete()) {
        request->send(500, "application/json", "{\"error\":\"Failed to remove certificate\"}");
        return;
    }
    ConfigGuard guard;
    AppConfig& cfg = config_get();
    cfg.wifi_validate_ca = false;
    config_save();
    request->send(200, "application/json", "{\"status\":\"ok\"}");
}

// Sends a built-in web asset straight from flash, keeping at most two TCP
// segments unacknowledged. The library's own response fills the whole 5.7 KB
// send window of every connection through a temporary heap buffer; when a
// browser fetches several large files at once that exhausts the heap, the
// transfers stall, and the 3 s receive timeout cuts them off (a page missing
// its bottom half or its stylesheet). Two full segments are acked at once, so
// throughput stays bound by the round trip, not the delayed-ack timer.
#define ASSET_IN_FLIGHT_BYTES (2 * 1436)
class FlashAssetResponse : public AsyncWebServerResponse {
    const uint8_t* _data;
    String _head;

  public:
    explicit FlashAssetResponse(const WebAsset& asset) : _data(asset.data) {
        _code = 200;
        _contentType = asset.mime_type;
        _contentLength = asset.size;
    }
    bool _sourceValid() const override { return true; }
    void _respond(AsyncWebServerRequest* request) override {
        addHeader("Connection", "close", false);
        _assembleHead(_head, request->version());
        _state = RESPONSE_HEADERS;
        _ack(request, 0, 0);
    }
    size_t _ack(AsyncWebServerRequest* request, size_t len, uint32_t) override {
        _ackedLength += len;
        AsyncClient* client = request->client();
        size_t written = 0;
        while (_state == RESPONSE_HEADERS || _state == RESPONSE_CONTENT) {
            const size_t in_flight = _writtenLength - _ackedLength;
            if (in_flight >= ASSET_IN_FLIGHT_BYTES) break;
            const bool head = _state == RESPONSE_HEADERS;
            const char* src = head ? _head.c_str() : (const char*)_data + _sentLength;
            size_t n = head ? _head.length() : _contentLength - _sentLength;
            if (!head && n > ASSET_IN_FLIGHT_BYTES - in_flight) n = ASSET_IN_FLIGHT_BYTES - in_flight;
            if (n > client->space()) n = client->space();
            if (n) n = client->write(src, n);
            if (!n && !(head ? _head.isEmpty() : _sentLength == _contentLength)) break;
            _writtenLength += n;
            written += n;
            if (head) {
                _head = _head.substring(n);
                if (_head.isEmpty()) _state = RESPONSE_CONTENT;
            } else {
                _sentLength += n;
            }
            if (_state == RESPONSE_CONTENT && _sentLength == _contentLength) _state = RESPONSE_WAIT_ACK;
        }
        if (_state == RESPONSE_WAIT_ACK && _ackedLength >= _writtenLength) _state = RESPONSE_END;
        return written;
    }
};

void webserver_init() {
    // LittleFS is only an optional config/certificate overlay. Embedded web
    // assets keep the UI and firmware atomic and remain available if it fails.
    if (!LittleFS.begin(false)) {
        Serial.println("[WEB] LittleFS mount failed; continuing with embedded UI");
    } else {
        Serial.println("[WEB] LittleFS mounted for config overlay");
    }

    for (size_t i = 0; i < get_web_assets_count(); ++i) {
        const WebAsset* asset = get_web_asset_at(i);
        server.on(asset->path, HTTP_GET, [asset](AsyncWebServerRequest* request) {
            // The browser revalidates on every load (no-cache); an unchanged
            // asset costs a few bytes instead of the whole file.
            if (request->hasHeader("If-None-Match") &&
                request->getHeader("If-None-Match")->value() == asset->etag) {
                AsyncWebServerResponse* response = request->beginResponse(304);
                response->addHeader("Cache-Control", "no-cache");
                response->addHeader("ETag", asset->etag);
                request->send(response);
                return;
            }
            AsyncWebServerResponse* response = new FlashAssetResponse(*asset);
            if (asset->content_encoding) response->addHeader("Content-Encoding", asset->content_encoding);
            response->addHeader("Cache-Control", "no-cache");
            response->addHeader("ETag", asset->etag);
            request->send(response);
        });
    }

    // API routes
    server.on("/api/status", HTTP_GET, handle_status);
    server.on("/api/display/frame", HTTP_GET, handle_display_frame);
    server.on("/api/config", HTTP_GET, handle_get_config);
    server.on("/api/debug", HTTP_GET, handle_debug);
    server.on("/api/history", HTTP_GET, handle_history);
    server.on("/api/timer", HTTP_GET, handle_timer_status);
    server.on("/api/ota/status", HTTP_GET, handle_ota_status);
    server.on("/api/ota/check", HTTP_POST, [](AsyncWebServerRequest* r) {
        send_ota_request_result(r, ota_request_check());
    });
    server.on("/api/ota/install", HTTP_POST, [](AsyncWebServerRequest* r) {
        send_ota_request_result(r, ota_request_install(true));
    });
    server.on("/api/ota/settings", HTTP_POST,
        [](AsyncWebServerRequest* request) {}, NULL, handle_ota_settings);
    server.on("/api/restart", HTTP_POST, [](AsyncWebServerRequest* r) { handle_restart(r); });
    server.on("/api/factory-reset", HTTP_POST, [](AsyncWebServerRequest* r) { handle_factory_reset(r); });
    server.on("/api/test/weather/result", HTTP_GET, [](AsyncWebServerRequest* r) { handle_test_weather_result(r); });
    server.on("/api/test/weather", HTTP_POST, [](AsyncWebServerRequest* r) { handle_test_weather(r); });
    server.on("/api/test/glucose/result", HTTP_GET, [](AsyncWebServerRequest* r) { handle_test_glucose_result(r); });
    server.on("/api/test/glucose", HTTP_POST, [](AsyncWebServerRequest* r) { handle_test_glucose(r); });
    server.on("/api/identify", HTTP_POST, [](AsyncWebServerRequest* r) {
        ble_identify();
        r->send(200, "application/json", "{\"ok\":true}");
    });
    server.on("/api/test/alarm", HTTP_POST, [](AsyncWebServerRequest* r) { handle_test_alarm(r); });
    server.on("/api/test/tone", HTTP_POST, [](AsyncWebServerRequest* r) { handle_test_tone(r); });
    server.on("/api/test/sweep", HTTP_POST, [](AsyncWebServerRequest* r) { handle_test_sweep(r); });
    server.on("/api/test/sound/stop", HTTP_POST, [](AsyncWebServerRequest* r) { handle_test_sound_stop(r); });

    // POST /api/test/weather-mock with body
    server.on("/api/test/weather-mock", HTTP_POST,
        [](AsyncWebServerRequest* request) {},
        NULL,
        handle_test_weather_mock
    );
    // WiFi setup portal
    server.on("/api/wifi/scan", HTTP_GET, handle_wifi_scan);
    server.on("/api/wifi/status", HTTP_GET, handle_wifi_status);
    server.on("/api/wifi/scan/refresh", HTTP_POST, [](AsyncWebServerRequest* r) { handle_wifi_scan_refresh(r); });
    server.on("/api/wifi/ca", HTTP_DELETE, [](AsyncWebServerRequest* r) { handle_wifi_ca_delete(r); });
    server.on("/api/wifi/connect", HTTP_POST,
        [](AsyncWebServerRequest* request) {},
        NULL,
        handle_wifi_connect
    );
    server.on("/api/wifi/ca", HTTP_POST,
        [](AsyncWebServerRequest* request) {},
        NULL,
        handle_wifi_ca_upload
    );

    server.on("/api/display/next", HTTP_POST, [](AsyncWebServerRequest* r) { handle_display_next(r); });
    server.on("/api/display/prev", HTTP_POST, [](AsyncWebServerRequest* r) { handle_display_prev(r); });

    // POST /api/config with body
    server.on("/api/config", HTTP_POST,
        [](AsyncWebServerRequest* request) {},
        NULL,
        handle_post_config
    );

    // POST /api/notify with body
    server.on("/api/notify", HTTP_POST,
        [](AsyncWebServerRequest* request) {},
        NULL,
        handle_post_notify
    );

    // POST /api/sysmon with body
    server.on("/api/sysmon", HTTP_POST,
        [](AsyncWebServerRequest* request) {},
        NULL,
        handle_post_sysmon
    );

    // Same-origin production UI needs no wildcard CORS. It can be enabled for
    // local development only with -DSUGARCLOCK_DEV_CORS.
#ifdef SUGARCLOCK_DEV_CORS
    DefaultHeaders::Instance().addHeader("Access-Control-Allow-Origin", "*");
    DefaultHeaders::Instance().addHeader("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS");
    DefaultHeaders::Instance().addHeader("Access-Control-Allow-Headers", "Content-Type");
#endif

    // Registered last: this installs the onNotFound catch-all, which must not
    // shadow any real route.
    captive_portal_register_routes(server);

    Serial.println("[WEB] Routes registered");
}

void webserver_start() {
    if (started) return;
    server.begin();
    started = true;
    Serial.printf("[WEB] Server started at http://%s/\n", wifi_get_ip());
}
