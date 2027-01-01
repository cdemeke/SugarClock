#include "ble_manager.h"
#include "fleet_manager.h"

#include "config_manager.h"
#include "config_patch.h"
#include "display.h"
#include "sensitive_memory.h"
#include <memory>
#include <new>
#include "companion.h"
#include "settings_apply.h"
#include "fleet_policy.h"
#include "network_schedule.h"
#include "glucose_engine.h"
#include "http_client.h"
#include "notify_engine.h"
#include "ota_manager.h"
#include "ota_trusted_roots.h"
#include "sensors.h"
#include "time_engine.h"
#include "weather_client.h"
#include "wifi_manager.h"

#include <Arduino.h>
#include <ArduinoJson.h>
#include <HTTPClient.h>
#include <Preferences.h>
#include <WiFiClient.h>
#include <WiFiClientSecure.h>
#include <esp_ota_ops.h>
#include <esp_system.h>
#include <time.h>
#include <ctype.h>
#include <stdlib.h>
#include <atomic>

#ifndef SUGARCLOCK_VERSION
#error "SUGARCLOCK_VERSION must be injected from VERSION"
#endif
#ifndef SUGARCLOCK_HARDWARE_ID
#define SUGARCLOCK_HARDWARE_ID "ulanzi-tc001-esp32-4mb"
#endif
#ifndef SUGARCLOCK_FLEET_BASE_URL
#define SUGARCLOCK_FLEET_BASE_URL "https://fleet.sugarclock.com"
#endif
#ifndef SUGARCLOCK_FLEET_ALLOW_INSECURE
#define SUGARCLOCK_FLEET_ALLOW_INSECURE 0
#endif
#if SUGARCLOCK_FLEET_ALLOW_INSECURE
#include <lwip/sockets.h>
#endif

static const char* FLEET_NAMESPACE = "sugarfleet";
static const uint32_t INITIAL_DELAY_MS = 30000;

static char installation_id[37];
static char credential[44];
static char channel[16] = "stable";
static std::atomic<bool> registered{false};
static std::atomic<bool> worker_running{false};
static std::atomic<bool> local_request_pending{false};
// Outcome of the last explicit request's visit; published before pending clears.
static std::atomic<bool> local_request_failed{false};
static bool restart_requested = false;
static std::atomic<uint32_t> next_attempt_ms{0};
static unsigned failure_count = 0;

static char pending_ota_command[37];
static char pending_ota_version[24];
static char pending_ota_channel[16];
static bool pending_install_authorized = false;
static time_t authorization_expires_at = 0;
static bool pending_is_target = false;
static bool pending_from_boot = false;
static char pending_outcome[20];
static char pending_outcome_reason[32];
static FleetManualIntent manual_intent;
static portMUX_TYPE manual_intent_mux = portMUX_INITIALIZER_UNLOCKED;
static bool pending_manual_install = false;
static portMUX_TYPE fleet_diag_mux = portMUX_INITIALIZER_UNLOCKED;
struct FleetDiagState {
    uint32_t attempts = 0;
    uint32_t successes = 0;
    uint32_t failures = 0;
    uint32_t consecutive_failures = 0;
    int last_http_code = 0;
    uint32_t last_duration_ms = 0;
    char last_stage[16] = "none";
    int last_failure_http_code = 0;
    int last_failure_tls_error = 0;
    char last_failure_stage[16] = "none";
    uint32_t last_failure_ms = 0;
    uint32_t last_success_ms = 0;
    uint32_t max_gap_sec = 0;
};
static FleetDiagState fleet_diag;

static void record_fleet_visit(bool ok, int http_code, int tls_error,
                               const char* stage, uint32_t duration_ms,
                               unsigned consecutive) {
    uint32_t now_ms = millis();
    uint32_t stamp = now_ms ? now_ms : 1U;
    portENTER_CRITICAL(&fleet_diag_mux);
    ++fleet_diag.attempts;
    fleet_diag.consecutive_failures = consecutive;
    fleet_diag.last_http_code = http_code;
    fleet_diag.last_duration_ms = duration_ms;
    snprintf(fleet_diag.last_stage, sizeof(fleet_diag.last_stage), "%s", stage ? stage : "none");
    if (ok) {
        ++fleet_diag.successes;
        if (fleet_diag.last_success_ms != 0) {
            uint32_t gap = uint32_t(now_ms - fleet_diag.last_success_ms) / 1000UL;
            if (gap > fleet_diag.max_gap_sec) fleet_diag.max_gap_sec = gap;
        }
        fleet_diag.last_success_ms = stamp;
    } else {
        ++fleet_diag.failures;
        fleet_diag.last_failure_http_code = http_code;
        fleet_diag.last_failure_tls_error = tls_error;
        snprintf(fleet_diag.last_failure_stage, sizeof(fleet_diag.last_failure_stage),
                 "%s", stage ? stage : "error");
        fleet_diag.last_failure_ms = stamp;
    }
    portEXIT_CRITICAL(&fleet_diag_mux);
}

static void record_fleet_task_alloc_failure() {
    record_fleet_visit(false, -1000, 0, "task_alloc", 0, failure_count);
}

static uint8_t maintenance_days = 0x7f;
static uint16_t maintenance_start = 180;
static uint16_t maintenance_end = 240;
static bool maintenance_automatic = true;
static bool maintenance_custom = false;

static void copy_text(char* destination, size_t size, const char* source) {
    if (!destination || size == 0) return;
    snprintf(destination, size, "%s", source ? source : "");
}

static void make_uuid(char* output) {
    uint8_t bytes[16];
    esp_fill_random(bytes, sizeof(bytes));
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    snprintf(output, 37,
             "%02x%02x%02x%02x-%02x%02x-%02x%02x-%02x%02x-%02x%02x%02x%02x%02x%02x",
             bytes[0], bytes[1], bytes[2], bytes[3], bytes[4], bytes[5], bytes[6], bytes[7],
             bytes[8], bytes[9], bytes[10], bytes[11], bytes[12], bytes[13], bytes[14], bytes[15]);
}

static void make_credential(char* output) {
    static const char alphabet[] =
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    uint8_t bytes[32];
    esp_fill_random(bytes, sizeof(bytes));
    size_t source = 0;
    size_t target = 0;
    while (source + 3 <= sizeof(bytes)) {
        uint32_t value = (static_cast<uint32_t>(bytes[source]) << 16) |
                         (static_cast<uint32_t>(bytes[source + 1]) << 8) |
                         bytes[source + 2];
        output[target++] = alphabet[(value >> 18) & 63];
        output[target++] = alphabet[(value >> 12) & 63];
        output[target++] = alphabet[(value >> 6) & 63];
        output[target++] = alphabet[value & 63];
        source += 3;
    }
    uint32_t value = static_cast<uint32_t>(bytes[source]) << 16 |
                     static_cast<uint32_t>(bytes[source + 1]) << 8;
    output[target++] = alphabet[(value >> 18) & 63];
    output[target++] = alphabet[(value >> 12) & 63];
    output[target++] = alphabet[(value >> 6) & 63];
    output[target] = '\0';
}

static void load_identity() {
    Preferences prefs;
    if (!prefs.begin(FLEET_NAMESPACE, false)) return;
    prefs.getString("id", installation_id, sizeof(installation_id));
    prefs.getString("credential", credential, sizeof(credential));
    prefs.getString("channel", channel, sizeof(channel));
    registered = prefs.getBool("registered", false);
    prefs.getString("ota_cmd", pending_ota_command, sizeof(pending_ota_command));
    prefs.getString("ota_version", pending_ota_version, sizeof(pending_ota_version));
    prefs.getString("ota_outcome", pending_outcome, sizeof(pending_outcome));
    prefs.getString("ota_reason", pending_outcome_reason, sizeof(pending_outcome_reason));
    prefs.getString("ota_channel", pending_ota_channel, sizeof(pending_ota_channel));
    pending_install_authorized = prefs.getBool("ota_started", false);
    pending_is_target = prefs.getBool("ota_target", false);
    pending_from_boot = pending_ota_command[0] != '\0';
    maintenance_custom = prefs.isKey("window_start");
    maintenance_days = prefs.getUChar("window_days", 0x7f);
    maintenance_start = prefs.getUShort("window_start", 180);
    maintenance_end = prefs.getUShort("window_end", 240);
    maintenance_automatic = prefs.getBool("window_auto", true);

    bool changed = false;
    if (strlen(installation_id) != 36) {
        make_uuid(installation_id);
        prefs.putString("id", installation_id);
        registered = false;
        changed = true;
    }
    if (strlen(credential) != 43) {
        make_credential(credential);
        prefs.putString("credential", credential);
        registered = false;
        changed = true;
    }
    if (strcmp(channel, "stable") != 0 && strcmp(channel, "preview") != 0) {
        copy_text(channel, sizeof(channel), "stable");
        prefs.putString("channel", channel);
    }
    if (changed) prefs.putBool("registered", false);
    prefs.end();
}

static bool begin_request(HTTPClient& http, WiFiClientSecure& secure, WiFiClient& plain,
                          const String& url, uint32_t timeout_ms = 5000,
                          unsigned handshake_timeout_sec = 0) {
    if (url.startsWith("https://")) {
        secure.setCACert(OTA_TRUSTED_ROOTS_PEM);
        unsigned handshake_sec = handshake_timeout_sec > 0
            ? handshake_timeout_sec
            : (timeout_ms >= 1000 ? timeout_ms / 1000U : 1U);
        secure.setHandshakeTimeout(handshake_sec);
        return http.begin(secure, url);
    }
#if SUGARCLOCK_FLEET_ALLOW_INSECURE
    if (url.startsWith("http://")) return http.begin(plain, url);
#endif
    return false;
}

// Arduino-ESP32 2.0.17's writeToStream polls forever on an open, silent
// socket. Use its parsed framing, but time actual reads, including chunk
// metadata. Keep the transport on this worker and never replay a POST.
class FleetHttpClient final : public HTTPClient {
public:
    bool readBody(String& output) {
        last_read_ms_ = millis();
        if (_size < -1 || _size > MAX_BODY) return false;
        if (_transferEncoding == HTTPC_TE_IDENTITY) return readBlock(output, _size);
        if (_transferEncoding != HTTPC_TE_CHUNKED || _size != -1) return false;

        framing_start_ms_ = last_read_ms_;
        for (;;) {
            int size = 0;
            int c = nextByte();
            if (!isxdigit(c)) return false;
            do {
                size = size * 16 + (isdigit(c) ? c - '0' : tolower(c) - 'a' + 10);
                if (size > MAX_BODY - int(output.length())) return false;
                c = nextByte();
            } while (isxdigit(c));
            while (c == ' ' || c == '\t') c = nextByte();
            if (c == ';') {
                do { c = nextByte(); } while (c == ' ' || c == '\t');
                if (!tokenByte(c)) return false;
                c = skipToCR();  // ignore extension values
            }
            if (c != '\r' || nextByte() != '\n') return false;
            if (!size) {
                // Only header fields may precede the final empty line. Never
                // mistake a second chunk or a damaged trailer for completion.
                while ((c = nextByte()) != '\r') {
                    if (!tokenByte(c)) return false;
                    do { c = nextByte(); } while (tokenByte(c));
                    if (c != ':' || skipToCR() != '\r' || nextByte() != '\n') return false;
                }
                return nextByte() == '\n';
            }
            if (!readBlock(output, size)) return false;
            framing_start_ms_ = last_read_ms_;
            if (nextByte() != '\r' || nextByte() != '\n') return false;
        }
    }

private:
    static constexpr int MAX_BODY = 8192;
    // Allow five framing bytes per one-byte chunk plus room for extensions
    // and trailers. Even an endless line of zeroes must eventually fail.
    int framing_left_ = 6 * MAX_BODY;
    uint32_t last_read_ms_ = 0;
    uint32_t framing_start_ms_ = 0;

    // Positive byte count, zero for orderly EOF, negative for timeout/error.
    int readSome(uint8_t* data, int capacity, uint32_t timeout_ms) {
        for (;;) {
            int pending = _client->available();
            if (uint32_t(millis() - last_read_ms_) > timeout_ms) return -1;
            // In this SDK connected() probes TLS again and loses the error.
            // Only close_notify can finish an unframed HTTPS response.
            if (pending < 0) return pending == MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY ? 0 : -1;
            if (pending > 0) {
                int count = _client->read(data, pending < capacity ? pending : capacity);
                if (count < 0) return -1;
                if (count > 0) {
                    uint32_t now = millis();
                    if (uint32_t(now - last_read_ms_) > timeout_ms) return -1;
                    last_read_ms_ = now;
                    return count;
                }
            }
#if SUGARCLOCK_FLEET_ALLOW_INSECURE
            else if (!_secure) {
                // WiFiClient::connected() can't distinguish a FIN from idle.
                int n = recv(_client->fd(), data, 1, MSG_PEEK | MSG_DONTWAIT);
                if (!n) return 0;
                if (n < 0 && errno != EWOULDBLOCK) return -1;
            }
#endif
            if (uint32_t(millis() - last_read_ms_) >= timeout_ms) return -1;
            delay(1);
        }
    }

    int nextByte() {
        if (!framing_left_) return -1;
        --framing_left_;
        // Even "\r\n2000\r\n" fits at one byte per idle interval. Don't let
        // extension or trailer bytes alone renew the network lease forever.
        uint32_t budget = 8U * _tcpTimeout;
        uint32_t elapsed = last_read_ms_ - framing_start_ms_;
        if (elapsed > budget) return -1;
        uint32_t left = budget - elapsed;
        uint8_t byte;
        return readSome(&byte, 1, left < _tcpTimeout ? left : _tcpTimeout) == 1 ? byte : -1;
    }

    static bool tokenByte(int c) {
        return c > 0 && (isalnum(c) || strchr("!#$%&'*+-.^_`|~", c));
    }

    int skipToCR() {
        int c;
        do {
            c = nextByte();
        } while (c == '\t' || (c >= ' ' && c != 127));
        return c;
    }

    bool readBlock(String& output, int remaining) {
        // ESP32 String::concat copies the terminator as well as the data.
        uint8_t buffer[257];
        while (remaining != 0) {
            int count = readSome(buffer, remaining > 0 && remaining < 256 ? remaining : 256, _tcpTimeout);
            if (count <= 0) return count == 0 && remaining == -1;
            buffer[count] = 0;
            if (output.length() + count > MAX_BODY ||
                !output.concat(reinterpret_cast<const char*>(buffer), count)) return false;
            if (remaining > 0) remaining -= count;
        }
        return true;
    }
};

static int post_json_to_base(const char* base_url, const char* path,
                             const String& payload, String& response,
                             uint32_t timeout_ms = 5000,
                             bool* body_failed = nullptr,
                             int* tls_error = nullptr,
                             int* status_before_body = nullptr) {
    if (body_failed) *body_failed = false;
    if (tls_error) *tls_error = 0;
    if (status_before_body) *status_before_body = 0;
    String url = String(base_url) + path;
    WiFiClientSecure secure;
    WiFiClient plain;
    FleetHttpClient http;
    unsigned handshake_sec = fleet_handshake_timeout_seconds(path, timeout_ms);
    if (!begin_request(http, secure, plain, url, timeout_ms, handshake_sec)) return -1;
    http.setConnectTimeout(timeout_ms);
    http.setTimeout(timeout_ms);
    http.setUserAgent(String("SugarClock/") + SUGARCLOCK_VERSION);
    http.addHeader("Content-Type", "application/json");
    http.addHeader("Authorization", String("Bearer ") + credential);
    int code = http.POST(reinterpret_cast<uint8_t*>(const_cast<char*>(payload.c_str())),
                         payload.length());
    if (status_before_body) *status_before_body = code;
    if (code <= 0 && tls_error && url.startsWith("https://")) {
        char err_buf[2];
        int err = secure.lastError(err_buf, sizeof(err_buf));
        *tls_error = err < 0 ? err : 0;
    }
    if (code > 0 && code != 204 && code != 304 && !http.readBody(response)) {
        if (body_failed) *body_failed = true;
        if (tls_error && url.startsWith("https://")) {
            char err_buf[2];
            int err = secure.lastError(err_buf, sizeof(err_buf));
            *tls_error = err < 0 ? err : 0;
        }
        response.clear();
        code = -1;
    }
    http.end();
    return code;
}

static int post_json(const char* path, const String& payload, String& response,
                     uint32_t timeout_ms = 5000,
                     bool* body_failed = nullptr,
                     int* tls_error = nullptr,
                     int* status_before_body = nullptr) {
    return post_json_to_base(SUGARCLOCK_FLEET_BASE_URL, path, payload, response,
                             timeout_ms, body_failed, tls_error, status_before_body);
}

static bool post_result(const char* command_id, const char* status,
                        const char* reason = nullptr, const char* firmware_version = nullptr, bool target = false) {
    JsonDocument doc;
    doc["installation_id"] = installation_id;
    doc["status"] = status;
    if (reason && *reason) doc["reason"] = reason;
    if (firmware_version && *firmware_version) doc["firmware_version"] = firmware_version;
    String payload;
    serializeJson(doc, payload);
    String response;
    String path = String(target ? "/device/v1/updates/" : "/device/v1/commands/") + command_id + "/result";
    int code = post_json(path.c_str(), payload, response);
    // A target removed by bounded server retention cannot be reconciled; forget
    // its local ACK so a returning clock can accept its new authoritative target.
    return code == 200 || (target && code == 404);
}

static bool save_pending_ota(const char* command_id, const char* version, const char* release_channel) {
    copy_text(pending_ota_command, sizeof(pending_ota_command), command_id);
    copy_text(pending_ota_version, sizeof(pending_ota_version), version);
    copy_text(pending_ota_channel, sizeof(pending_ota_channel), release_channel);
    pending_install_authorized = false;
    authorization_expires_at = 0;
    pending_outcome[0] = '\0';
    pending_outcome_reason[0] = '\0';
    pending_manual_install = false;
    pending_is_target = true;
    pending_from_boot = false;
    DisplayFlashGuard display_guard;
    Preferences prefs;
    if (!prefs.begin(FLEET_NAMESPACE, false)) return false;
    prefs.remove("ota_outcome");
    prefs.remove("ota_reason");
    bool ok = prefs.putString("ota_cmd", pending_ota_command) &&
              prefs.putString("ota_version", pending_ota_version) &&
              prefs.putString("ota_channel", pending_ota_channel) &&
              prefs.putBool("ota_target", true) && prefs.putBool("ota_started", false);
    prefs.end();
    return ok;
}

static void clear_pending_ota() {
    pending_manual_install = false;
    pending_ota_command[0] = '\0';
    pending_ota_version[0] = '\0';
    DisplayFlashGuard display_guard;
    Preferences prefs;
    if (prefs.begin(FLEET_NAMESPACE, false)) {
        prefs.remove("ota_cmd");
        prefs.remove("ota_version");
        prefs.remove("ota_target");
        prefs.remove("ota_outcome");
        prefs.remove("ota_reason");
        prefs.remove("ota_started");
        prefs.remove("ota_channel");
        prefs.end();
    }
}

static bool report_pending_ota() {
    if (!pending_ota_command[0]) return true;
    OtaStatusSnapshot ota = {};
    ota_get_status(ota);
    const char* status = nullptr;
    const char* reason = nullptr;
    esp_ota_img_states_t image_state = ESP_OTA_IMG_UNDEFINED;
    const esp_partition_t* running = esp_ota_get_running_partition();
    bool image_valid = running && esp_ota_get_state_partition(running, &image_state) == ESP_OK &&
                       image_state == ESP_OTA_IMG_VALID;
    FleetBootOutcome boot = fleet_boot_outcome(
        strcmp(pending_ota_version, SUGARCLOCK_VERSION) == 0, image_valid,
        ota.pending_verification, strcmp(ota.last_error, "rollback_detected") == 0,
        pending_from_boot, !pending_is_target || pending_install_authorized);
    if (boot == FLEET_BOOT_VALIDATED) {
        status = pending_is_target ? "boot_validated" : "succeeded";
        if (strcmp(pending_ota_channel, "stable") == 0 || strcmp(pending_ota_channel, "preview") == 0) {
            copy_text(channel, sizeof(channel), pending_ota_channel);
            DisplayFlashGuard display_guard;
            Preferences prefs;
            if (prefs.begin(FLEET_NAMESPACE, false)) {
                prefs.putString("channel", channel);
                prefs.end();
            }
        }
    }
    else if (boot == FLEET_BOOT_ROLLED_BACK) {
        status = pending_is_target ? "rolled_back" : "failed";
        reason = "rollback_detected";
    } else if (pending_outcome[0]) {
        status = pending_outcome;
        reason = pending_outcome_reason[0] ? pending_outcome_reason :
                 (strcmp(status, "deferred") == 0 ? "local_safety" : "update_failed");
    } else if (boot == FLEET_BOOT_DEFERRED) {
        status = "deferred";
        reason = "interrupted_before_authorization";
    } else if (boot == FLEET_BOOT_INTERRUPTED) {
        status = "failed";
        reason = "interrupted";
    } else if (ota.state == OTA_ERROR) {
        status = "failed";
        reason = "update_failed";
    } else if (ota.state == OTA_DEFERRED) {
        status = "deferred";
        reason = "local_safety";
    }
    if (status && post_result(pending_ota_command, status, reason, SUGARCLOCK_VERSION,
                              pending_is_target)) clear_pending_ota();
    // A lost result must not stop routine reporting; don't replace it with another offer.
    return true;
}

static bool register_device(uint32_t& next_seconds, int& diag_http_code,
                            int& diag_tls_error, const char*& diag_stage) {
    JsonDocument doc;
    doc["installation_id"] = installation_id;
    doc["hardware"] = SUGARCLOCK_HARDWARE_ID;
    doc["firmware_version"] = SUGARCLOCK_VERSION;
    doc["timezone"] = config_get().timezone;
    doc["management_protocol"] = 1;
    String payload;
    serializeJson(doc, payload);
    String response;
    bool body_failed = false;
    int tls_err = 0;
    int raw_code = 0;
    int code = post_json("/device/v1/register", payload, response, 5000, &body_failed, &tls_err, &raw_code);
    diag_http_code = body_failed ? raw_code : code;
    diag_tls_error = tls_err;
    if (code != 200 && code != 201) {
        diag_stage = body_failed ? "register_body" : "register_http";
        return false;
    }

    JsonDocument result;
    if (deserializeJson(result, response) || !result["status"].is<const char*>()) {
        diag_stage = "register_json";
        return false;
    }
    next_seconds = result["next_checkin_seconds"] | 300;
    registered = true;
    {
        DisplayFlashGuard display_guard;
        Preferences prefs;
        if (prefs.begin(FLEET_NAMESPACE, false)) {
            prefs.putBool("registered", true);
            prefs.end();
        }
    }
    Serial.printf("[FLEET] Registered installation %s\n", installation_id);
    return true;
}

static const char* heap_bucket() {
    uint32_t heap = ESP.getFreeHeap();
    if (heap >= 100000) return "100k_plus";
    if (heap >= 75000) return "75k_plus";
    if (heap >= 50000) return "50k_plus";
    return "under_50k";
}

static const char* signal_bucket() {
    int rssi = wifi_get_rssi();
    if (rssi >= -55) return "excellent";
    if (rssi >= -67) return "good";
    if (rssi >= -75) return "fair";
    return "poor";
}

static bool minute_in_window() {
    int hour = time_get_hour();
    if (hour < 0) return false;
    if (!maintenance_custom) return hour == config_get().auto_update_hour;
    int day = time_get_weekday();
    int min = time_get_minute();
    if (day < 0 || min < 0) return false;
    int minute = hour * 60 + min;
    if (maintenance_start == maintenance_end) return (maintenance_days & (1U << day)) != 0;
    if (maintenance_start < maintenance_end) {
        return (maintenance_days & (1U << day)) &&
               minute >= maintenance_start && minute < maintenance_end;
    }
    if (minute >= maintenance_start) return (maintenance_days & (1U << day)) != 0;
    int previous_day = (day + 6) % 7;
    return minute < maintenance_end && (maintenance_days & (1U << previous_day));
}

static bool save_maintenance(JsonObjectConst payload) {
    const char* timezone = payload["timezone"] | "";
    const char* start = payload["start"] | "";
    const char* end = payload["end"] | "";
    if (strlen(timezone) == 0 || strlen(timezone) >= sizeof(config_get().timezone) ||
        strlen(start) != 5 || strlen(end) != 5 || start[2] != ':' || end[2] != ':' ||
        !isdigit((unsigned char)start[0]) || !isdigit((unsigned char)start[1]) ||
        !isdigit((unsigned char)start[3]) || !isdigit((unsigned char)start[4]) ||
        !isdigit((unsigned char)end[0]) || !isdigit((unsigned char)end[1]) ||
        !isdigit((unsigned char)end[3]) || !isdigit((unsigned char)end[4]) ||
        !payload["days"].is<JsonArrayConst>() || !payload["automatic_install"].is<bool>()) return false;
    int start_hour = (start[0] - '0') * 10 + start[1] - '0';
    int start_minute = (start[3] - '0') * 10 + start[4] - '0';
    int end_hour = (end[0] - '0') * 10 + end[1] - '0';
    int end_minute = (end[3] - '0') * 10 + end[4] - '0';
    if (start_hour > 23 || end_hour > 23 || start_minute > 59 || end_minute > 59) return false;
    uint8_t days = 0;
    for (JsonVariantConst value : payload["days"].as<JsonArrayConst>()) {
        if (!value.is<int>() || value.as<int>() < 0 || value.as<int>() > 6) return false;
        days |= 1U << value.as<int>();
    }
    if (!days) return false;
    maintenance_custom = true;
    maintenance_days = days;
    maintenance_start = start_hour * 60 + start_minute;
    maintenance_end = end_hour * 60 + end_minute;
    maintenance_automatic = payload["automatic_install"].as<bool>();
    ConfigGuard guard;
    AppConfig& cfg = config_get();
    copy_text(cfg.timezone, sizeof(cfg.timezone), timezone);
    cfg.auto_update_enabled = maintenance_automatic;
    cfg.auto_update_hour = start_hour;
    setenv("TZ", cfg.timezone, 1);
    tzset();
    config_save();
    DisplayFlashGuard display_guard;
    Preferences prefs;
    if (prefs.begin(FLEET_NAMESPACE, false)) {
        prefs.putUChar("window_days", maintenance_days);
        prefs.putUShort("window_start", maintenance_start);
        prefs.putUShort("window_end", maintenance_end);
        prefs.putBool("window_auto", maintenance_automatic);
        prefs.end();
    }
    return true;
}

static bool apply_config_patch(JsonObjectConst changes) {
    for (JsonPairConst pair : changes) {
        const char* name = pair.key().c_str();
        JsonVariantConst value = pair.value();
        bool valid =
            (strcmp(name, "ambient_enabled") == 0 && value.is<bool>()) ||
            (strcmp(name, "notify_allow_buzzer") == 0 && value.is<bool>()) ||
            (strcmp(name, "sysmon_enabled") == 0 && value.is<bool>()) ||
            (strcmp(name, "notify_default_duration") == 0 && value.is<int>() && value.as<int>() >= 5 && value.as<int>() <= 300) ||
            (strcmp(name, "sysmon_display_mode") == 0 && value.is<int>() && value.as<int>() >= 0 && value.as<int>() <= 1) ||
            (strcmp(name, "sysmon_warn_pct") == 0 && value.is<int>() && value.as<int>() >= 0 && value.as<int>() <= 100) ||
            (strcmp(name, "sysmon_crit_pct") == 0 && value.is<int>() && value.as<int>() >= 0 && value.as<int>() <= 100) ||
            (strcmp(name, "sysmon_label") == 0 && value.is<const char*>() && strlen(value.as<const char*>()) >= 1 && strlen(value.as<const char*>()) <= 7) ||
            (strcmp(name, "brightness") == 0 && value.is<int>() && value.as<int>() >= 1 && value.as<int>() <= 255) ||
            (strcmp(name, "auto_brightness") == 0 && value.is<bool>()) ||
            (strcmp(name, "show_delta") == 0 && value.is<bool>()) ||
            (strcmp(name, "use_mmol") == 0 && value.is<bool>()) ||
            (strcmp(name, "time_display_enabled") == 0 && value.is<bool>()) ||
            (strcmp(name, "default_mode") == 0 && value.is<int>() && value.as<int>() >= 0 && value.as<int>() <= 3) ||
            (strcmp(name, "ambient_use_glucose_colors") == 0 && value.is<bool>()) ||
            (strcmp(name, "ambient_style") == 0 && value.is<int>() && companion_style_valid(value.as<int>())) ||
            (strcmp(name, "ambient_creature") == 0 && value.is<int>() && value.as<int>() >= 0 && value.as<int>() <= 1) ||
            (strcmp(name, "ambient_character") == 0 && value.is<int>() && value.as<int>() >= 0 && value.as<int>() <= 6) ||
            (strcmp(name, "ambient_seasonal") == 0 && value.is<bool>()) ||
            (strcmp(name, "notify_enabled") == 0 && value.is<bool>()) ||
            (strcmp(name, "glucose_only_when_low") == 0 && value.is<bool>()) ||
            (strcmp(name, "auto_cycle_enabled") == 0 && value.is<bool>()) ||
            (strcmp(name, "auto_cycle_sec") == 0 && value.is<int>() && value.as<int>() >= 3 && value.as<int>() <= 300);
        if (!valid) return false;
    }
    ConfigGuard guard;
    // The expanded configuration must not consume the OTA/fleet worker stack.
    std::unique_ptr<AppConfig> candidate(new (std::nothrow) AppConfig);
    if(!candidate) return false;
    *candidate=config_get();
    SensitiveScope<AppConfig> erase_candidate(*candidate);
    if(config_patch(*candidate,changes)) return false;
    return settings_apply(*candidate);
}

static bool handle_command(JsonObjectConst command) {
    const char* id = command["id"] | "";
    const char* type = command["type"] | "";
    JsonObjectConst payload = command["payload"].as<JsonObjectConst>();
    if (strlen(id) != 36 || !*type || payload.isNull()) return false;
    time_t now = time(nullptr);
    if (command["expires_at"].is<long>() && command["expires_at"].as<long>() <= now) {
        post_result(id, "failed", "command_expired");
        return true;
    }

    if (strcmp(type, "notify") == 0) {
        const char* message = payload["message"] | "";
        int duration = payload["duration_seconds"] | 60;
        if (!*message || strlen(message) >= 64 || duration < 5 || duration > 120)
            return post_result(id, "failed", "invalid_payload");
        // Fleet can redeliver the oldest command when its result POST was
        // lost. During this boot, acknowledge the same notification again
        // without putting it back on the display. Only the Fleet worker writes.
        static char last_notification_id[37] = {};
        if (strcmp(last_notification_id, id) != 0) {
            notify_push(message, duration, false);
            memcpy(last_notification_id, id, sizeof(last_notification_id));
        }
        return post_result(id, "succeeded");
    }
    if (strcmp(type, "set_channel") == 0) {
        const char* value = payload["channel"] | "";
        if (strcmp(value, "stable") != 0 && strcmp(value, "preview") != 0)
            return post_result(id, "failed", "invalid_channel");
        copy_text(channel, sizeof(channel), value);
        {
            DisplayFlashGuard display_guard;
            Preferences prefs;
            if (prefs.begin(FLEET_NAMESPACE, false)) {
                prefs.putString("channel", channel);
                prefs.end();
            }
        }
        return post_result(id, "succeeded");
    }
    if (strcmp(type, "set_maintenance_window") == 0) {
        bool ok = save_maintenance(payload);
        return post_result(id, ok ? "succeeded" : "failed", ok ? nullptr : "invalid_payload");
    }
    if (strcmp(type, "config_patch") == 0) {
        bool ok = payload["changes"].is<JsonObjectConst>() &&
                  apply_config_patch(payload["changes"].as<JsonObjectConst>());
        return post_result(id, ok ? "succeeded" : "failed", ok ? nullptr : "unsupported_config_field");
    }
    if (strcmp(type, "ota_pause") == 0 && payload["paused"].is<bool>()) {
        { ConfigGuard guard;
        config_get().auto_update_enabled = !payload["paused"].as<bool>();
        config_save(); }
        return post_result(id, "succeeded");
    }
    if (strcmp(type, "ota_check") == 0) {
        // The check-in itself obtains the current authoritative offer.
        return post_result(id, "succeeded");
    }
    if (strcmp(type, "ota_install") == 0) {
        // Old queued JSON installs cannot bypass current rollout authorization.
        return post_result(id, "failed", "requires_rollout_target");
    }
    if (strcmp(type, "restart") == 0) {
        bool override_window = payload["override_window"] | false;
        if (!override_window && !minute_in_window()) return post_result(id, "deferred", "outside_maintenance_window");
        bool posted = post_result(id, "succeeded");
        if (posted) restart_requested = true;
        return posted;
    }
    return post_result(id, "failed", "unsupported_command");
}

static void handle_update_offer(JsonObjectConst offer, bool manual) {
    if (offer.isNull() || pending_ota_command[0] || ota_is_busy()) return;
    const char* id = offer["target_id"] | "";
    const char* version = offer["version"] | "";
    if (strlen(id) != 36 || !*version || strlen(version) >= sizeof(pending_ota_version)) return;
    const char* local_block = fleet_local_install_block(
        manual, config_get().auto_update_enabled && maintenance_automatic, minute_in_window());
    if (local_block) {
        post_result(id, "deferred", local_block, nullptr, true);
        return;
    }
    if (!save_pending_ota(id, version, offer["channel"] | "")) {
        clear_pending_ota();
        post_result(id, "failed", "persistence_failed", nullptr, true);
        return;
    }
    pending_manual_install = manual;
    OtaRequestResult queued = ota_request_managed_install(
        offer["manifest_url"] | "", version, offer["channel"] | "", offer["sha256"] | "");
    if (queued != OTA_REQUEST_QUEUED && !pending_outcome[0]) {
        // start_worker already persisted task-create failure classification.
        // Never overwrite that deferred outcome with a generic terminal failure.
        fleet_record_update_outcome(queued == OTA_REQUEST_BUSY, "invalid_managed_offer");
    }
}

bool fleet_authorize_update(const char* manifest_url, const char* version,
                            const char* release_channel, const char* sha256) {
    if (!pending_is_target || !pending_ota_command[0] ||
        fleet_local_install_block(pending_manual_install,
            config_get().auto_update_enabled && maintenance_automatic, minute_in_window())) return false;
    JsonDocument doc;
    doc["installation_id"] = installation_id;
    String body, response;
    serializeJson(doc, body);
    String path = String("/device/v1/updates/") + pending_ota_command + "/authorize";
    int code = post_json(path.c_str(), body, response, 10000);
    if (code != 200) {
        Serial.printf("[FLEET] Authorize failed: HTTP %d\n", code);
        return false;
    }
    JsonDocument result;
    if (deserializeJson(result, response) || !(result["authorized"] | false) ||
        (result["expires_at"] | 0L) <= time(nullptr)) return false;
    JsonObjectConst offer = result["update_offer"].as<JsonObjectConst>();
    if (strcmp(offer["target_id"] | "", pending_ota_command) ||
        strcmp(offer["manifest_url"] | "", manifest_url) ||
        strcmp(offer["version"] | "", version) ||
        strcmp(offer["channel"] | "", release_channel) ||
        strcmp(offer["sha256"] | "", sha256)) return false;
    bool saved = false;
    {
        DisplayFlashGuard display_guard;
        Preferences prefs;
        if (!prefs.begin(FLEET_NAMESPACE, false)) return false;
        saved = prefs.putBool("ota_started", true);
        prefs.end();
    }
    if (!saved) return false;
    pending_install_authorized = true;
    authorization_expires_at = result["expires_at"] | 0L;
    if (!fleet_update_authorization_current()) return false;
    // An authorization is the server's durable start record. No network call
    // between this fresh authorization and starting the verified image install.
    return true;
}

bool fleet_update_authorization_current() {
    return pending_is_target && pending_ota_command[0] && pending_install_authorized &&
           fleet_authorization_valid(time(nullptr), authorization_expires_at, time_is_available(),
                                     pending_manual_install || (config_get().auto_update_enabled && maintenance_automatic),
                                     pending_manual_install || minute_in_window());
}

static bool check_in(uint32_t& next_seconds, bool manual, bool allow_offer,
                     int& diag_http_code, int& diag_tls_error, const char*& diag_stage) {
    OtaStatusSnapshot ota = {};
    ota_get_status(ota);
    JsonDocument doc;
    doc["installation_id"] = installation_id;
    doc["firmware_version"] = SUGARCLOCK_VERSION;
    doc["running_partition"] = ota.running_partition;
    doc["boot_partition"] = ota.boot_partition;
    doc["channel"] = channel;
    doc["timezone"] = config_get().timezone;
    doc["uptime_seconds"] = time_get_uptime_sec();
    doc["free_heap_bucket"] = heap_bucket();
    doc["wifi_signal_bucket"] = signal_bucket();
    int battery = sensors_get_battery_percent();
    if (battery >= 0) doc["battery_percent"] = battery;
    JsonObject window = doc["maintenance_window"].to<JsonObject>();
    window["timezone"] = config_get().timezone;
    JsonArray days = window["days"].to<JsonArray>();
    for (int day = 0; day < 7; ++day) if (maintenance_days & (1U << day)) days.add(day);
    char start[6];
    char end[6];
    unsigned start_minute = maintenance_custom ? maintenance_start : config_get().auto_update_hour * 60;
    unsigned end_minute = maintenance_custom ? maintenance_end : (start_minute + 60) % 1440;
    snprintf(start, sizeof(start), "%02u:%02u", start_minute / 60, start_minute % 60);
    snprintf(end, sizeof(end), "%02u:%02u", end_minute / 60, end_minute % 60);
    window["start"] = start;
    window["end"] = end;
    window["automatic_install"] = maintenance_automatic && config_get().auto_update_enabled;
    doc["health_codes"].to<JsonArray>();
    doc["capabilities"].to<JsonArray>().add("fleet_rollout_v1");
    const AppConfig& cfg = config_get();
    JsonObject features = doc["features"].to<JsonObject>();
    features["schema_version"] = 1;
    static const char* sources[] = {"custom", "dexcom", "demo", "libre"};
    if (cfg.data_source >= 0 && cfg.data_source < 4) features["data_source"] = sources[cfg.data_source];
    features["companion_enabled"] = cfg.ambient_enabled;
    features["companion_character"] = companion_or_default(cfg.ambient_character);
    features["weather_enabled"] = cfg.weather_enabled;
    features["timer_enabled"] = cfg.timer_enabled;
    features["stopwatch_enabled"] = cfg.stopwatch_enabled;
    features["notifications_enabled"] = cfg.notify_enabled;
    features["sysmon_enabled"] = cfg.sysmon_enabled;
    features["auto_cycle_enabled"] = cfg.auto_cycle_enabled;
    features["countdown_enabled"] = cfg.countdown_enabled;
    features["night_mode_enabled"] = cfg.night_mode_enabled;
    features["auto_brightness"] = cfg.auto_brightness;
    features["time_display_enabled"] = cfg.time_display_enabled;

    String payload;
    serializeJson(doc, payload);
    String response;
    bool body_failed = false;
    int tls_err = 0;
    int raw_code = 0;
    int code = post_json("/device/v1/check-in", payload, response, 5000, &body_failed, &tls_err, &raw_code);
    diag_http_code = body_failed ? raw_code : code;
    diag_tls_error = tls_err;
    if (code == 401 || code == 404) {
        diag_stage = "checkin_auth";
        registered = false;
        DisplayFlashGuard display_guard;
        Preferences prefs;
        if (prefs.begin(FLEET_NAMESPACE, false)) {
            prefs.putBool("registered", false);
            prefs.end();
        }
        return false;
    }
    if (code != 200) {
        diag_stage = body_failed ? "checkin_body" : "checkin_http";
        return false;
    }
    JsonDocument result;
    if (deserializeJson(result, response) || !result["commands"].is<JsonArrayConst>()) {
        diag_stage = "checkin_json";
        return false;
    }
    diag_stage = "ok";
    next_seconds = result["next_checkin_seconds"] | 300;
    // Bound a fleet visit even if a server sends a large command batch. Remaining
    // commands stay retryable on the service, preserving time for core requests.
    for (JsonObjectConst command : result["commands"].as<JsonArrayConst>()) {
        handle_command(command);
        break;
    }
    if (!restart_requested && allow_offer)
        handle_update_offer(result["update_offer"].as<JsonObjectConst>(), manual);
    return true;
}

static void fleet_worker(void*) {
    uint32_t visit_start_ms = millis();
    // Consume even if reporting/network fails: a failed visit does not leave a
    // standing permission to install during an unrelated automatic visit.
    portENTER_CRITICAL(&manual_intent_mux);
    bool manual = manual_intent.consume(millis());
    portEXIT_CRITICAL(&manual_intent_mux);
    uint32_t next_seconds = 300;
    int diag_http_code = 0;
    int diag_tls_error = 0;
    const char* diag_stage = "pending_ota";
    bool had_pending_outcome = pending_ota_command[0] != '\0';
    bool ok = report_pending_ota();
    if (ok && !registered) ok = register_device(next_seconds, diag_http_code, diag_tls_error, diag_stage);
    // Reporting a transient outcome promptly must not immediately launch the
    // same attempt again in a tight loop. Automatic retries wait one heartbeat;
    // only a new explicit manual request may retry in this reporting visit.
    if (ok && registered) ok = check_in(next_seconds, manual, !had_pending_outcome || manual,
                                        diag_http_code, diag_tls_error, diag_stage);
    if (ok) {
        failure_count = 0;
        next_seconds = scnet::management_interval(next_seconds);
        int jitter = static_cast<int>(esp_random() % 31U) - 15;
        next_attempt_ms = millis() + (next_seconds + jitter) * 1000UL;
    } else {
        ++failure_count;
        uint32_t delay_ms = fleet_retry_delay_ms(failure_count);
        next_attempt_ms = millis() + delay_ms;
        if (fleet_circuit_is_open(failure_count)) {
            Serial.printf("[FLEET] Endpoint circuit open; probing again in %lu minutes\n",
                          static_cast<unsigned long>(delay_ms / 60000UL));
        } else {
            Serial.printf("[FLEET] Check-in failed; retry %u in %lu seconds\n", failure_count,
                          static_cast<unsigned long>(delay_ms / 1000UL));
        }
    }
    record_fleet_visit(ok, diag_http_code, diag_tls_error, diag_stage,
                       uint32_t(millis() - visit_start_ms), failure_count);
    Serial.printf("[NET SCHEDULE] Management end result=%s next_in=%us\n",
                  ok ? "ok":"retry",unsigned((next_attempt_ms-millis())/1000));
    // Any OTA work this visit queued is already reflected in OTA status. A
    // visit that never reached the service leaves OTA state unchanged, so the
    // explicit request's failure is published separately before pending clears.
    if (local_request_pending) local_request_failed = !ok;
    local_request_pending = false;
    if (!ota_is_busy()) {
        http_set_paused(false);
        weather_set_paused(false);
    }
    ble_release_network();
    worker_running = false;
    if (restart_requested) {
        delay(500);
        ESP.restart();
    }
    vTaskDelete(nullptr);
}

void fleet_init() {
    memset(installation_id, 0, sizeof(installation_id));
    memset(credential, 0, sizeof(credential));
    memset(pending_ota_command, 0, sizeof(pending_ota_command));
    memset(pending_ota_version, 0, sizeof(pending_ota_version));
    load_identity();
    next_attempt_ms = millis() + INITIAL_DELAY_MS;
    Serial.printf("[FLEET] Ready: %s via %s\n", installation_id, SUGARCLOCK_FLEET_BASE_URL);
}

void fleet_loop() {
    if (worker_running || http_is_fetching() || ota_is_busy() || !wifi_is_connected() || wifi_is_ap_mode() ||
        !time_is_available()) return;
    bool grouped=ble_network_batch_window();
    portENTER_CRITICAL(&manual_intent_mux);
    bool manual_pending = manual_intent.fresh(millis());
    portEXIT_CRITICAL(&manual_intent_mux);
    // A phone-requested check is monitored for a bounded time, like an install.
    bool explicit_pending = manual_pending || local_request_pending;
    if(!scnet::management_ready(millis(),next_attempt_ms,grouped,failure_count!=0,
                               http_dexcom_due_within(300000),explicit_pending)) return;
    if(!ble_acquire_network()) return;
    Serial.printf("[NET SCHEDULE] Management start grouped=%d retry=%u\n",int(grouped),failure_count);
    worker_running = true;
    // The ESP32 cannot reliably hold simultaneous TLS handshakes. This bounded
    // attempt runs after core traffic and pauses only future requests. Failed
    // attempts open the circuit, so core traffic is not repeatedly suspended.
    http_set_paused(true);
    weather_set_paused(true);
    if (xTaskCreate(fleet_worker, "fleet", 14336, nullptr, 1, nullptr) != pdPASS) {
        if (local_request_pending) local_request_failed = true;
        local_request_pending = false;
        ble_release_network();worker_running = false;
        http_set_paused(false);
        weather_set_paused(false);
        ++failure_count;
        next_attempt_ms = millis() + fleet_retry_delay_ms(failure_count);
        record_fleet_task_alloc_failure();
        Serial.println("[FLEET] Task creation failed");
    }
}

const char* fleet_installation_id() { return installation_id; }
bool fleet_is_registered() { return registered; }

FleetDiagnostics fleet_diagnostics() {
    FleetDiagnostics out;
    portENTER_CRITICAL(&fleet_diag_mux);
    out.attempts = fleet_diag.attempts;
    out.successes = fleet_diag.successes;
    out.failures = fleet_diag.failures;
    out.consecutive_failures = fleet_diag.consecutive_failures;
    out.last_http_code = fleet_diag.last_http_code;
    out.last_duration_ms = fleet_diag.last_duration_ms;
    copy_text(out.last_stage, sizeof(out.last_stage), fleet_diag.last_stage);
    out.last_failure_http_code = fleet_diag.last_failure_http_code;
    out.last_failure_tls_error = fleet_diag.last_failure_tls_error;
    copy_text(out.last_failure_stage, sizeof(out.last_failure_stage), fleet_diag.last_failure_stage);
    uint32_t fail_ms = fleet_diag.last_failure_ms;
    uint32_t ok_ms = fleet_diag.last_success_ms;
    out.max_gap_sec = fleet_diag.max_gap_sec;
    portEXIT_CRITICAL(&fleet_diag_mux);
    uint32_t now_ms = millis();
    if (fail_ms != 0) {
        int32_t diff = static_cast<int32_t>(now_ms - fail_ms);
        out.last_failure_age_sec = diff > 0 ? diff / 1000 : 0;
    }
    if (ok_ms != 0) {
        int32_t diff = static_cast<int32_t>(now_ms - ok_ms);
        uint32_t age = diff > 0 ? static_cast<uint32_t>(diff) / 1000UL : 0U;
        out.last_success_age_sec = static_cast<int32_t>(age);
        if (age > out.max_gap_sec) out.max_gap_sec = age;
    }
    int32_t rem = static_cast<int32_t>(next_attempt_ms.load() - now_ms);
    out.next_attempt_in_sec = rem > 0 ? rem / 1000 : 0;
    return out;
}

bool fleet_request_check() {
    if (worker_running || ota_is_busy()) return false;
    local_request_failed = false;
    local_request_pending = true;
    next_attempt_ms = millis();
    return true;
}

bool fleet_request_manual_install() {
    if (worker_running || ota_is_busy()) return false;
    portENTER_CRITICAL(&manual_intent_mux);
    manual_intent.request(millis());
    portEXIT_CRITICAL(&manual_intent_mux);
    local_request_failed = false;
    local_request_pending = true;
    next_attempt_ms = millis();
    return true;
}

bool fleet_request_pending() { return local_request_pending; }
bool fleet_request_failed() { return local_request_failed; }

bool fleet_record_update_outcome(bool deferred, const char* error) {
    if (!pending_is_target || !pending_ota_command[0]) return deferred;
    bool transient = !deferred && fleet_preflight_error_is_retryable(error, pending_install_authorized);
    deferred = deferred || transient;
    copy_text(pending_outcome_reason, sizeof(pending_outcome_reason),
              transient ? "transient_update_error" : deferred ? "local_safety" : "update_failed");
    copy_text(pending_outcome, sizeof(pending_outcome), deferred ? "deferred" : "failed");
    {
        DisplayFlashGuard display_guard;
        Preferences prefs;
        if (prefs.begin(FLEET_NAMESPACE, false)) {
            prefs.putString("ota_outcome", pending_outcome);
            prefs.putString("ota_reason", pending_outcome_reason);
            prefs.end();
        }
    }
    next_attempt_ms = millis();
    return deferred;
}
