#include "http_client.h"
#include "ble_manager.h"
#include "time_engine.h"
#include "glucose_freshness.h"
#include "trend_mapping.h"
#include "config_manager.h"
#include "wifi_manager.h"
#include "libre_client.h"
#include "network_schedule.h"
#include <time.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#include <Arduino.h>
#include <atomic>
#include <esp_heap_caps.h>

// Dexcom Share constants
#define DEXCOM_APP_ID "d89443d2-327c-4a6f-89e5-496bbb0317db"
#define DEXCOM_US_BASE "https://share2.dexcom.com/ShareWebServices/Services"
#define DEXCOM_OUS_BASE "https://shareous1.dexcom.com/ShareWebServices/Services"
#define DEXCOM_AUTH_PATH "/General/AuthenticatePublisherAccount"
#define DEXCOM_LOGIN_PATH "/General/LoginPublisherAccountById"
#define DEXCOM_GLUCOSE_PATH "/Publisher/ReadPublisherLatestGlucoseValues"
#define DEXCOM_NULL_SESSION "00000000-0000-0000-0000-000000000000"
#define DEXCOM_SESSION_LIFETIME_MS (3600000UL) // re-auth every hour

static GlucoseReading current_reading;
static int failure_count = 0;
static int last_response_code = 0;
static bool ever_received = false;
static unsigned long last_poll_ms = 0;
static scnet::DexcomSchedule dexcom_schedule;
static uint32_t dexcom_fallback_seconds=60;
static int polling_source=0;
static unsigned long last_success_ms = 0;
static uint32_t fetch_wifi_generation = 0;
static std::atomic<bool> http_paused{false};
static std::atomic<bool> fetch_running{false},fetch_complete{false},force_requested{false};
static portMUX_TYPE published_mux=portMUX_INITIALIZER_UNLOCKED;
struct PublishedHTTP {
 GlucoseReading reading;
 GlucoseHistoryEntry history[GLUCOSE_HISTORY_SIZE];
 int failure_count=0,code=0,delta=0,history_count=0,history_write=0;
 bool ever=false;
 unsigned long last_success=0;
 uint32_t wifi_generation=0;
};
static PublishedHTTP published;
static HttpTestResult test_result; // Protected by published_mux, like published.
static std::atomic<bool> configuration_changed{false};
static std::atomic<unsigned long> fetch_generation{0};
unsigned long http_fetch_generation() {return fetch_generation;}
bool http_is_fetching() {return fetch_running;}
bool http_dexcom_due_within(uint32_t milliseconds) {
 if(!config_snapshot().glucose_enabled || fetch_running || http_paused || polling_source!=1 || !dexcom_schedule.scheduled) return false;
 return dexcom_schedule.ready(millis()) || dexcom_schedule.deadline-millis()<=milliseconds;
}


// Delta tracking
static int prev_glucose = 0;
static int current_delta = 0;
static bool has_prev_reading = false;
static unsigned long last_recorded_timestamp = 0;

// History circular buffer
static GlucoseHistoryEntry history_buf[GLUCOSE_HISTORY_SIZE];
static int history_write_idx = 0;
static int history_count = 0;

// Dexcom session state
static char dexcom_session_id[64] = "";
static unsigned long dexcom_session_time_ms = 0;

// Demo mode: synthetic glucose that gently wanders in a normal 80-100 range.
// Used for recording videos / demos without a real CGM connection.
#define DEMO_UPDATE_MS 5000
static unsigned long demo_last_update_ms = 0;
static int demo_value = 90;

// Record a glucose value to history and update delta.
// reading_timestamp is the CGM timestamp (epoch seconds) so we can skip
// duplicate readings that arrive when we poll faster than the CGM updates.
static void record_reading(int glucose, unsigned long reading_timestamp) {
    // Skip duplicate readings — same CGM timestamp means same reading
    if (reading_timestamp > 0 && reading_timestamp == last_recorded_timestamp) {
        return;
    }
    last_recorded_timestamp = reading_timestamp;

    if (has_prev_reading) {
        current_delta = glucose - prev_glucose;
    } else {
        current_delta = 0;
    }
    prev_glucose = glucose;
    has_prev_reading = true;

    // Add to history buffer
    history_buf[history_write_idx].glucose = glucose;
    history_buf[history_write_idx].delta = current_delta;
    history_buf[history_write_idx].timestamp = millis();
    history_write_idx = (history_write_idx + 1) % GLUCOSE_HISTORY_SIZE;
    if (history_count < GLUCOSE_HISTORY_SIZE) {
        history_count++;
    }

    Serial.printf("[HTTP] Delta: %+d (prev: %d, now: %d)\n", current_delta, prev_glucose - current_delta, glucose);
}

// Helper: POST JSON to Dexcom endpoint, return response string
static String dexcom_post(const char* url, const String& body, int& httpCode) {
    if(!config_snapshot().glucose_enabled) {httpCode=0;return "";}
    WiFiClientSecure client;
    client.setInsecure();
    client.setTimeout(15);

    HTTPClient http;
    if (!http.begin(client, url)) {
        httpCode = -1;
        return "";
    }

    http.setTimeout(15000);
    http.addHeader("Content-Type", "application/json");
    http.addHeader("Accept", "application/json");

    httpCode = http.POST(body);
    String response = http.getString();
    http.end();
    return response;
}

// Dexcom Share: two-step authenticate and get session ID
static bool dexcom_login() {
    AppConfig cfg = config_snapshot();
    const char* base = cfg.dexcom_us ? DEXCOM_US_BASE : DEXCOM_OUS_BASE;

    // Step 1: AuthenticatePublisherAccount (get account ID)
    JsonDocument authDoc;
    authDoc["accountName"] = cfg.dexcom_username;
    authDoc["password"] = cfg.dexcom_password;
    authDoc["applicationId"] = DEXCOM_APP_ID;
    String authBody;
    serializeJson(authDoc, authBody);

    Serial.printf("[DEXCOM] Authenticating (%s)...\n", cfg.dexcom_us ? "US" : "OUS");

    char auth_url[256];
    snprintf(auth_url, sizeof(auth_url), "%s%s", base, DEXCOM_AUTH_PATH);

    int authCode;
    String authResp = dexcom_post(auth_url, authBody, authCode);
    last_response_code = authCode;

    Serial.printf("[DEXCOM] Auth step 1: HTTP %d\n", authCode);

    if (authCode != HTTP_CODE_OK) {
        Serial.printf("[DEXCOM] Auth failed: HTTP %d\n", authCode);
        return false;
    }

    // Extract account ID from step 1 response
    String accountId = authResp;
    accountId.trim();
    accountId.replace("\"", "");

    // Step 2: LoginPublisherAccountById (get session ID using account ID)
    JsonDocument loginDoc;
    loginDoc["accountId"] = accountId;
    loginDoc["password"] = cfg.dexcom_password;
    loginDoc["applicationId"] = DEXCOM_APP_ID;
    String loginBody;
    serializeJson(loginDoc, loginBody);

    char login_url[256];
    snprintf(login_url, sizeof(login_url), "%s%s", base, DEXCOM_LOGIN_PATH);

    int loginCode;
    String loginResp = dexcom_post(login_url, loginBody, loginCode);
    last_response_code = loginCode;

    Serial.printf("[DEXCOM] Auth step 2: HTTP %d\n", loginCode);

    if (loginCode == HTTP_CODE_OK) {
        loginResp.trim();
        loginResp.replace("\"", "");

        // Check for null session (means Share not enabled or no followers)
        if (loginResp == DEXCOM_NULL_SESSION || loginResp.length() < 10) {
            Serial.println("[DEXCOM] Got null session! Dexcom Share may not be enabled.");
            Serial.println("[DEXCOM] Enable Share in Dexcom app: Settings > Share > enable sharing");
            return false;
        }

        strncpy(dexcom_session_id, loginResp.c_str(), sizeof(dexcom_session_id) - 1);
        dexcom_session_time_ms = millis();
        Serial.println("[DEXCOM] Login OK");
        return true;
    }

    Serial.printf("[DEXCOM] Login failed: HTTP %d\n", loginCode);
    return false;
}

// Dexcom Share: fetch latest glucose reading
static bool dexcom_fetch_glucose() {
    AppConfig cfg = config_snapshot();

    // Check if session needs refresh
    if (strlen(dexcom_session_id) == 0 ||
        (millis() - dexcom_session_time_ms > DEXCOM_SESSION_LIFETIME_MS)) {
        if (!dexcom_login()) {
            failure_count++;
            return false;
        }
    }

    const char* base = cfg.dexcom_us ? DEXCOM_US_BASE : DEXCOM_OUS_BASE;
    char url[384];
    snprintf(url, sizeof(url), "%s%s?sessionId=%s&minutes=10&maxCount=1",
             base, DEXCOM_GLUCOSE_PATH, dexcom_session_id);

    WiFiClientSecure client;
    client.setInsecure();
    client.setTimeout(10);

    HTTPClient http;
    if (!http.begin(client, url)) {
        Serial.println("[DEXCOM] Fetch: failed to begin");
        failure_count++;
        return false;
    }

    http.setTimeout(15000);
    http.addHeader("Accept", "application/json");

    if(!config_snapshot().glucose_enabled) {http.end();return false;}
    int httpCode = http.POST(""); // Dexcom requires POST even for reads
    last_response_code = httpCode;

    if (httpCode == HTTP_CODE_OK) {
        String payload = http.getString();

        // Parse JSON array response
        JsonDocument doc;
        DeserializationError err = deserializeJson(doc, payload);

        if (err) {
            Serial.printf("[DEXCOM] JSON parse error: %s\n", err.c_str());
            failure_count++;
            http.end();
            return false;
        }

        // Response is an array, get first element
        JsonArray arr = doc.as<JsonArray>();
        if (arr.size() == 0) {
            Serial.println("[DEXCOM] Empty glucose array");
            failure_count++;
            http.end();
            return false;
        }

        JsonObject reading = arr[0];

        current_reading.glucose = reading["Value"] | 0;
        current_reading.received_at_ms = millis();
        current_reading.force_mode = -1;
        current_reading.message[0] = '\0';

        // Parse trend - can be string or number
        if (reading["Trend"].is<int>()) {
            current_reading.trend = parse_trend_number(reading["Trend"].as<int>());
        } else if (reading["Trend"].is<const char*>()) {
            current_reading.trend = parse_trend(reading["Trend"] | "Unknown");
        } else {
            current_reading.trend = TREND_UNKNOWN;
        }

        // Parse timestamp from "Date(1234567890000)" or "WT" field
        current_reading.timestamp = scnet::dexcom_timestamp(reading["WT"] | "");
        if(!current_reading.timestamp)
            current_reading.timestamp = scnet::dexcom_timestamp(reading["ST"] | "");

        current_reading.valid = (current_reading.glucose > 0);

        if (current_reading.valid) {
            const bool synced = time_is_network_synced();
            current_reading.received_at_ms = glucose_received_at(
                current_reading.timestamp, last_recorded_timestamp, ever_received,
                last_success_ms, millis(), synced, synced ? uint32_t(time(nullptr)) : 0);
            record_reading(current_reading.glucose, current_reading.timestamp);
            failure_count = 0;
            ever_received = true;
            last_success_ms = current_reading.received_at_ms;
            Serial.printf("[DEXCOM] Glucose: %d, Trend: %s\n",
                          current_reading.glucose,
                          TREND_NAMES[current_reading.trend]);
        } else {
            failure_count++;
        }

        http.end();
        return current_reading.valid;
    }

    // Session expired? Try re-login
    if (httpCode == 500) {
        Serial.println("[DEXCOM] Session expired, re-authenticating");
        dexcom_session_id[0] = '\0';
    }

    Serial.printf("[DEXCOM] Fetch failed: HTTP %d\n", httpCode);
    failure_count++;
    http.end();
    return false;
}

// FreeStyle Libre: fetch latest reading via LibreLinkUp
static bool libre_fetch_glucose() {
    LibreReading reading;
    bool attempted = false;
    bool ok = libre_fetch(reading, &attempted);

    last_response_code = libre_last_http_code();

    if (!ok) {
        if (attempted) failure_count++;
        return false;
    }

    // Date the reading by its sensor timestamp, not by when we polled, so
    // staleness reflects the reading's real age.
    unsigned long sensor_ms = millis() - reading.age_sec * 1000UL;

    current_reading.glucose = reading.glucose;
    current_reading.trend = reading.trend;
    current_reading.timestamp = reading.timestamp;
    current_reading.received_at_ms = sensor_ms;
    current_reading.force_mode = -1;
    current_reading.message[0] = '\0';
    current_reading.valid = true;

    record_reading(current_reading.glucose, current_reading.timestamp);
    failure_count = 0;
    ever_received = true;
    last_success_ms = sensor_ms;
    Serial.printf("[LIBRE] Glucose: %d, Trend: %s\n",
                  current_reading.glucose,
                  TREND_NAMES[current_reading.trend]);
    return true;
}

// Generic URL fetch (original behavior)
static void generic_fetch() {
    AppConfig cfg = config_snapshot();
    if(!cfg.glucose_enabled) return;

    WiFiClientSecure client;
    client.setInsecure();
    client.setTimeout(10);

    HTTPClient http;
    Serial.println("[HTTP] Polling configured endpoint");

    if (!http.begin(client, cfg.server_url)) {
        Serial.println("[HTTP] Failed to begin connection");
        failure_count++;
        last_response_code = -1;
        return;
    }

    http.setTimeout(10000);
    http.addHeader("Accept", "application/json");

    if (strlen(cfg.auth_token) > 0) {
        char auth_header[280];
        snprintf(auth_header, sizeof(auth_header), "Bearer %s", cfg.auth_token);
        http.addHeader("Authorization", auth_header);
    }

    int httpCode = http.GET();
    last_response_code = httpCode;

    if (httpCode == HTTP_CODE_OK) {
        String payload = http.getString();

        JsonDocument doc;
        DeserializationError err = deserializeJson(doc, payload);

        if (err) {
            Serial.printf("[HTTP] JSON parse error: %s\n", err.c_str());
            failure_count++;
        } else {
            current_reading.glucose = doc["glucose"] | 0;
            current_reading.timestamp = doc["timestamp"] | 0UL;
            current_reading.received_at_ms = millis();
            current_reading.force_mode = doc["force_mode"] | -1;
            current_reading.valid = (current_reading.glucose > 0);

            const char* trend_str = doc["trend"] | "Unknown";
            current_reading.trend = parse_trend(trend_str);

            const char* msg = doc["message"] | "";
            strncpy(current_reading.message, msg, sizeof(current_reading.message) - 1);
            current_reading.message[sizeof(current_reading.message) - 1] = '\0';

            if (current_reading.valid) {
                const bool synced = time_is_network_synced();
                current_reading.received_at_ms = glucose_received_at(
                    current_reading.timestamp, last_recorded_timestamp, ever_received,
                    last_success_ms, millis(), synced, synced ? uint32_t(time(nullptr)) : 0);
                record_reading(current_reading.glucose, current_reading.timestamp);
                failure_count = 0;
                ever_received = true;
                last_success_ms = current_reading.received_at_ms;
                Serial.printf("[HTTP] Glucose: %d, Trend: %s\n",
                              current_reading.glucose,
                              TREND_NAMES[current_reading.trend]);
            } else {
                failure_count++;
                Serial.println("[HTTP] Invalid glucose value");
            }
        }
    } else {
        Serial.printf("[HTTP] Error: %d\n", httpCode);
        failure_count++;
    }

    http.end();
}

// Demo mode: generate a synthetic in-range reading. Wanders gently via a
// small random walk clamped to 80-100 so the display looks "alive" on camera.
static void demo_generate() {
    unsigned long now = millis();

    // First reading is produced immediately; after that, update on an interval
    // slow enough to look like a real CGM but fast enough to visibly fluctuate.
    if (demo_last_update_ms != 0 && (now - demo_last_update_ms < DEMO_UPDATE_MS)) {
        return;
    }
    demo_last_update_ms = now;

    demo_value += (int)random(-4, 5);   // -4..+4
    if (demo_value < 80) demo_value = 80;
    if (demo_value > 100) demo_value = 100;

    // Derive a plausible trend arrow from the change (before record_reading
    // overwrites prev_glucose).
    int delta = has_prev_reading ? (demo_value - prev_glucose) : 0;
    if (delta > 1)       current_reading.trend = TREND_RISING;
    else if (delta < -1) current_reading.trend = TREND_FALLING;
    else                 current_reading.trend = TREND_FLAT;

    current_reading.glucose = demo_value;
    current_reading.received_at_ms = now;
    current_reading.force_mode = -1;
    current_reading.message[0] = '\0';
    current_reading.timestamp = now / 1000;   // synthetic, unique per update
    current_reading.valid = true;

    record_reading(demo_value, current_reading.timestamp);
    failure_count = 0;
    ever_received = true;
    last_response_code = 200;
    last_success_ms = now;
}

static void publish_result() {
 portENTER_CRITICAL(&published_mux);
 if(configuration_changed) {portEXIT_CRITICAL(&published_mux);return;}
 published.reading=current_reading;memcpy(published.history,history_buf,sizeof(history_buf));
 published.failure_count=failure_count;published.code=last_response_code;published.delta=current_delta;
 published.history_count=history_count;published.history_write=history_write_idx;
 published.ever=ever_received;published.last_success=last_success_ms;
 published.wifi_generation=fetch_wifi_generation;
 // A test queued behind an earlier worker still has force_requested set.
 // Only the dispatched test may finish it, including a failed xTaskCreate.
 if(test_result.pending && !force_requested) {
     ++test_result.generation;
     test_result.pending=false;
     test_result.start_failed=last_response_code==-1000;
     test_result.ok=current_reading.valid && failure_count==0 && last_response_code==200;
     test_result.glucose=test_result.ok ? current_reading.glucose : 0;
     test_result.trend=test_result.ok ? current_reading.trend : TREND_UNKNOWN;
 }
 portEXIT_CRITICAL(&published_mux);
}
static void fetch_worker(void* parameter) {
 int source=int(reinterpret_cast<intptr_t>(parameter));
 Serial.printf("[GLUCOSE MEM] start free=%u min=%u largest=%u\n",ESP.getFreeHeap(),ESP.getMinFreeHeap(),heap_caps_get_largest_free_block(MALLOC_CAP_8BIT));
 if(source==1) {
  bool ok=dexcom_fetch_glucose();
  uint32_t seconds=dexcom_schedule.complete(millis(),uint32_t(time(nullptr)),
      current_reading.timestamp,ok,dexcom_fallback_seconds);
  Serial.printf("[NET SCHEDULE] Dexcom next=%us result=%s\n",unsigned(seconds),ok ? "reading":"retry");
 } else if(source==3) libre_fetch_glucose();
 else generic_fetch();
 Serial.printf("[GLUCOSE MEM] end free=%u min=%u largest=%u\n",ESP.getFreeHeap(),ESP.getMinFreeHeap(),heap_caps_get_largest_free_block(MALLOC_CAP_8BIT));
 Serial.printf("[GLUCOSE MEM] stack_unused=%u\n",unsigned(uxTaskGetStackHighWaterMark(nullptr)));
 ble_release_network();fetch_complete=true;fetch_running=false;
 vTaskDelete(nullptr);
}
void http_clear_readings() {
    memset(&current_reading, 0, sizeof(GlucoseReading));
    current_reading.valid = false;
    current_reading.force_mode = -1;
    last_poll_ms = 0;
    dexcom_schedule={};
    last_success_ms = 0;
    ever_received = false;
    failure_count = 0;

    // Reset history
    history_write_idx = 0;
    history_count = 0;
    has_prev_reading = false;
    current_delta = 0;
    prev_glucose = 0;
    last_recorded_timestamp = 0;
}

void http_init() {
    http_clear_readings();
    dexcom_session_id[0] = '\0';
    libre_reset_session();

    // Demo mode state
    demo_last_update_ms = 0;
    demo_value = 90;
    ever_received=false;failure_count=0;last_response_code=0;
    publish_result();
}

void http_configuration_changed() {
 // Invalidate the public view now, even while an obsolete worker is blocked.
 // Worker-owned accumulators/session state are reset only after it finishes.
 portENTER_CRITICAL(&published_mux);
 configuration_changed=true;
 published={};published.reading.force_mode=-1;
 force_requested=false;
 const unsigned long generation=test_result.generation + (test_result.pending ? 1 : 0);
 test_result={};
 test_result.generation=generation;
 portEXIT_CRITICAL(&published_mux);
}
void http_loop() {
    if(fetch_running) return;
    const bool complete=fetch_complete.exchange(false);
    // A result started before a source change must never become a fresh reading.
    if(configuration_changed.exchange(false)) {
        // The previous loop may have consumed or requeued a request during
        // the change. Retain only tests accepted for the new configuration.
        portENTER_CRITICAL(&published_mux);
        force_requested=test_result.pending;
        portEXIT_CRITICAL(&published_mux);
        http_init();
    }
    else if(complete && config_snapshot().glucose_enabled) {publish_result();++fetch_generation;}
    if(http_paused) return;
    AppConfig cfg=config_snapshot();
    polling_source=cfg.data_source;
    if(!cfg.glucose_enabled) {force_requested=false;return;}
    bool force=force_requested.exchange(false);
    if(configuration_changed) return;
    if(cfg.data_source==2) {if(force)demo_last_update_ms=0;unsigned long before=demo_last_update_ms;demo_generate();if(before!=demo_last_update_ms) {publish_result();++fetch_generation;}return;}
    if(!wifi_is_connected() || !config_has_server()) {if(force) force_requested=true;return;}
    unsigned long interval_ms=max(15,cfg.poll_interval_sec)*1000UL;
    if(!force && (cfg.data_source==1 ? !dexcom_schedule.ready(millis()) :
       last_poll_ms && millis()-last_poll_ms<interval_ms)) return;
    if(!ble_acquire_network()) {if(force) force_requested=true;return;}
    dexcom_fallback_seconds=uint32_t(max(15,cfg.poll_interval_sec));
    last_poll_ms=millis();fetch_running=true;
    fetch_wifi_generation=wifi_connection_generation();
    if(xTaskCreate(fetch_worker,"glucose_https",14336,reinterpret_cast<void*>(static_cast<intptr_t>(cfg.data_source)),1,nullptr)!=pdPASS) {
        if(cfg.data_source==1) dexcom_schedule.complete(millis(),0,0,false,60);
        ble_release_network();fetch_running=false;last_response_code=-1000;++failure_count;publish_result();
    }
}

GlucoseReading http_get_reading() {
 portENTER_CRITICAL(&published_mux);auto reading=published.reading;portEXIT_CRITICAL(&published_mux);return reading;
}
int http_get_failure_count() {portENTER_CRITICAL(&published_mux);int n=published.failure_count;portEXIT_CRITICAL(&published_mux);return n;}
int http_get_last_response_code() {portENTER_CRITICAL(&published_mux);int n=published.code;portEXIT_CRITICAL(&published_mux);return n;}
HttpReachabilityResult http_get_reachability_result() {
 portENTER_CRITICAL(&published_mux);
 HttpReachabilityResult result{published.code,published.wifi_generation};
 portEXIT_CRITICAL(&published_mux);
 return result;
}
const char* http_get_last_response_body() {return "Response bodies omitted from diagnostics";}
bool http_has_ever_received() {portENTER_CRITICAL(&published_mux);bool b=published.ever;portEXIT_CRITICAL(&published_mux);return b;}
unsigned long http_time_since_last_reading() {
 portENTER_CRITICAL(&published_mux);bool ever=published.ever;unsigned long last=published.last_success;portEXIT_CRITICAL(&published_mux);
 return !ever ? ULONG_MAX:millis()-last;
}
int http_get_delta() {portENTER_CRITICAL(&published_mux);int n=published.delta;portEXIT_CRITICAL(&published_mux);return n;}
bool http_force_fetch(unsigned long* after_generation) {
 ConfigGuard guard;
 if(http_paused || !config_get().glucose_enabled) return false;
 portENTER_CRITICAL(&published_mux);
 if(after_generation) *after_generation=test_result.generation;
 if(!test_result.pending) {
     test_result.ok=test_result.start_failed=false;
     test_result.glucose=0;
     test_result.trend=TREND_UNKNOWN;
     test_result.pending=true;
     force_requested=true;
 }
 portEXIT_CRITICAL(&published_mux);
 return true;
}
HttpTestResult http_get_test_result() {
 portENTER_CRITICAL(&published_mux);
 auto result=test_result;
 // The mobile diagnostics also use these two fields for background traffic.
 result.pending=result.pending || fetch_running;
 result.http_code=published.code;
 portEXIT_CRITICAL(&published_mux);
 return result;
}
int http_get_history(GlucoseHistoryEntry* out,int max_count) {
 if(!out || max_count<=0) return 0;
 portENTER_CRITICAL(&published_mux);
 int count=min(max_count,published.history_count);
 int start=published.history_count<GLUCOSE_HISTORY_SIZE?0:published.history_write;
 for(int i=0;i<count;++i) out[i]=published.history[(start+published.history_count-count+i)%GLUCOSE_HISTORY_SIZE];
 portEXIT_CRITICAL(&published_mux);return count;
}

void http_set_paused(bool paused) {
    http_paused = paused;
}

bool http_is_paused() {
    return http_paused;
}
