#include "ota_manager.h"
#include "ble_manager.h"
#include "ota_boot_validation.h"
#include "fleet_manager.h"
#include <esp_heap_caps.h>

#include "buzzer.h"
#include "config_manager.h"
#include "display.h"
#include "glucose_engine.h"
#include "http_client.h"
#include "improv_serial.h"
#include "notify_engine.h"
#include "ota_manifest.h"
#include "ota_policy.h"
#include "ota_trusted_roots.h"
#include "semver.h"
#include "sensors.h"
#include "time_engine.h"
#include "timer_engine.h"
#include "weather_client.h"
#include "web_assets.h"
#include "wifi_manager.h"

#include <Arduino.h>
#include <HTTPClient.h>
#include <Preferences.h>
#include <WiFiClientSecure.h>
#include <esp_app_format.h>
#include <esp_ota_ops.h>
#include <esp_partition.h>
#include <mbedtls/sha256.h>
#include <memory>
#include <new>
#include <time.h>

#ifndef SUGARCLOCK_VERSION
#error "SUGARCLOCK_VERSION must be injected from VERSION"
#endif


static const uint32_t OTA_DOWNLOAD_TIMEOUT_MS = 30000;
static const size_t OTA_TRANSFER_BUFFER_BYTES = 4096;
static const char* OTA_NVS_NAMESPACE = "sugarota";

static portMUX_TYPE status_mux = portMUX_INITIALIZER_UNLOCKED;
static OtaStatusSnapshot status_snapshot;
static volatile bool worker_running = false;
static bool validation_pending = false;
static OtaBootValidationState boot_validation = {};
static unsigned retry_failures = 0;
static uint32_t last_render_ms = 0;

struct ManagedInstallRequest {
    char manifest_url[513];
    char expected_version[24];
    char expected_channel[16];
    char expected_sha256[65];
};
static ManagedInstallRequest managed_request;

// Arduino-ESP32 2.0.17's writeToStream can wait indefinitely for payload
// bytes. Keep its header decisions, but time progress on this GET only.
class ManifestHttpClient final : public HTTPClient {
public:
    // The caller provides OTA_MANIFEST_MAX_BYTES plus one byte for NUL.
    // Return a byte count, one over the limit for overflow, or -1 on failure.
    int readManifest(char* body) {
        if (_size > OTA_MANIFEST_MAX_BYTES) return OTA_MANIFEST_MAX_BYTES + 1;
        last_read_ms_ = millis();
        if (_transferEncoding == HTTPC_TE_CHUNKED)
            return _size == -1 ? readChunks(body) : -1;
        if (_transferEncoding != HTTPC_TE_IDENTITY || _size < -1) return -1;

        const int limit = _size == -1 ? OTA_MANIFEST_MAX_BYTES + 1 : _size;
        int used = 0;
        while (used < limit) {
            int n = readSome(body + used, limit - used, _tcpTimeout);
            if (n <= 0) return n == 0 && _size == -1 ? used : -1;
            used += n;
        }
        return used;
    }

private:
    uint32_t last_read_ms_ = 0;
    uint32_t framing_start_ms_ = 0;

    int readSome(char* out, int capacity, uint32_t timeout_ms) {
        for (;;) {
            // connected() probes TLS again and can swallow the close reason.
            const int pending = _client->available();
            const int n = pending > 0
                ? _client->read(reinterpret_cast<uint8_t*>(out), min(pending, capacity)) : 0;
            const uint32_t now = millis();
            const uint32_t idle = now - last_read_ms_;
            if (idle > timeout_ms || n < 0) return -1;
            if (pending < 0) return pending == MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY ? 0 : -1;
            if (n > 0) {
                last_read_ms_ = now;
                return n;
            }
            if (idle >= timeout_ms) return -1;
            delay(1);
        }
    }

    // Even "\r\n2000\r\n" fits at one byte per idle interval. Extensions
    // and trailers alone must not renew this allowance while polling is paused.
    bool readFramingByte(char* out) {
        const uint32_t budget = 8U * _tcpTimeout;
        const uint32_t elapsed = last_read_ms_ - framing_start_ms_;
        if (elapsed > budget) return false;
        return readSome(out, 1, min(uint32_t(_tcpTimeout), budget - elapsed)) == 1;
    }

    // Bound both per-line scratch space and total framing. Even 8,192
    // one-byte chunks use only five framing bytes per byte of payload.
    static constexpr int LINE_BYTES = 256;
    bool readLine(char (&line)[LINE_BYTES], int& budget) {
        for (int i = 0; i < LINE_BYTES && budget >= 2; ++i) {
            if (!readFramingByte(line + i)) return false;
            --budget;
            if (line[i] == '\r') {
                line[i] = '\0';
                --budget;
                char lf;
                return readFramingByte(&lf) && lf == '\n';
            }
            unsigned char c = line[i];
            if ((c < ' ' && c != '\t') || c == 127) return false;
        }
        return false;
    }

    int readChunks(char* body) {
        static const char token_chars[] = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
                                          "0123456789!#$%&'*+-.^_`|~";
        char line[LINE_BYTES];
        int budget = 6 * OTA_MANIFEST_MAX_BYTES;
        framing_start_ms_ = last_read_ms_;
        int used = 0;
        for (;;) {
            if (!readLine(line, budget)) return -1;
            size_t digits = strspn(line, "0123456789abcdefABCDEF");
            if (!digits) return -1;
            const char* suffix = line + digits;
            suffix += strspn(suffix, " \t");
            if (*suffix) {
                if (*suffix != ';') return -1;
                const char* extension = suffix + 1;
                extension += strspn(extension, " \t");
                // Ignore extension values, but a semicolon must introduce a name.
                if (!strspn(extension, token_chars)) return -1;
            }
            // Check syntax before conversion so signs and 0x prefixes fail.
            unsigned long size = strtoul(line, nullptr, 16);
            if (size > static_cast<unsigned long>(OTA_MANIFEST_MAX_BYTES - used))
                return OTA_MANIFEST_MAX_BYTES + 1;
            if (!size) {
                // Require the final empty line, even when trailers are present.
                while (readLine(line, budget)) {
                    if (!line[0]) return used;
                    size_t name = strspn(line, token_chars);
                    if (!name || line[name] != ':') return -1;
                }
                return -1;
            }
            int end = used + size;
            while (used < end) {
                int n = readSome(body + used, end - used, _tcpTimeout);
                if (n <= 0) return -1;
                used += n;
            }
            framing_start_ms_ = last_read_ms_;
            if (!readLine(line, budget) || line[0]) return -1;
        }
    }
};

static void copy_text(char* destination, size_t size, const char* source) {
    if (!destination || size == 0) return;
    snprintf(destination, size, "%s", source ? source : "");
}

static void set_state(OtaState state, const char* error = nullptr,
                      const char* safety = nullptr) {
    if (state == OTA_ERROR || state == OTA_DEFERRED) {
        bool deferred = fleet_record_update_outcome(state == OTA_DEFERRED, error);
        if (deferred && state == OTA_ERROR) {
            state = OTA_DEFERRED;
            safety = "transient_update_error";
            error = nullptr;
        }
    }
    portENTER_CRITICAL(&status_mux);
    bool changed=status_snapshot.state!=state;
    status_snapshot.state = state;
    if (state == OTA_CHECKING) status_snapshot.last_error[0] = '\0';
    if (error) copy_text(status_snapshot.last_error, sizeof(status_snapshot.last_error), error);
    if (safety) copy_text(status_snapshot.safety_reason, sizeof(status_snapshot.safety_reason), safety);
    else if (state != OTA_DEFERRED) status_snapshot.safety_reason[0] = '\0';
    portEXIT_CRITICAL(&status_mux);
    if(changed) Serial.printf("[OTA MEM] state=%d free=%u min=%u largest=%u\n",int(state),ESP.getFreeHeap(),ESP.getMinFreeHeap(),heap_caps_get_largest_free_block(MALLOC_CAP_8BIT));
}

static void set_progress(int progress) {
    portENTER_CRITICAL(&status_mux);
    status_snapshot.progress = constrain(progress, 0, 100);
    portEXIT_CRITICAL(&status_mux);
}

const char* ota_state_name(OtaState state) {
    switch (state) {
        case OTA_IDLE: return "idle";
        case OTA_CHECKING: return "checking";
        case OTA_UPDATE_AVAILABLE: return "update_available";
        case OTA_DEFERRED: return "deferred";
        case OTA_DOWNLOADING: return "downloading";
        case OTA_VERIFYING: return "verifying";
        case OTA_PENDING_REBOOT: return "pending_reboot";
        case OTA_ERROR: return "error";
        default: return "unknown";
    }
}

static bool state_is_busy(OtaState state) {
    return worker_running || state == OTA_CHECKING || state == OTA_DOWNLOADING ||
           state == OTA_VERIFYING || state == OTA_PENDING_REBOOT;
}

bool ota_is_busy() {
    OtaState state;
    portENTER_CRITICAL(&status_mux);
    state = status_snapshot.state;
    portEXIT_CRITICAL(&status_mux);
    return state_is_busy(state);
}

static OtaSafetyInputs collect_safety_inputs() {
    TimerState timer_state = timer_get_state();

    OtaSafetyInputs inputs = {};
    inputs.wifi_connected = wifi_is_connected();
    inputs.time_available = time_is_available();
    inputs.setup_or_ap_active = wifi_is_ap_mode() || improv_is_active();
    inputs.buzzer_active = buzzer_is_active();
    inputs.urgent_notification = notify_is_urgent();
    inputs.urgent_glucose = engine_urgent_glucose_active();
    inputs.timer_running = timer_state == TIMER_RUNNING || timer_state == TIMER_BREAK ||
                           timer_state == TIMER_LONG_BREAK;
    inputs.stopwatch_running = stopwatch_get_state() == SW_RUNNING;
    inputs.battery_percent = sensors_get_battery_percent();
    inputs.free_heap = ESP.getFreeHeap();
    return inputs;
}

static String resolve_redirect(const String& current, const String& location) {
    if (location.startsWith("https://")) return location;
    if (!location.startsWith("/")) return String();
    int scheme_end = current.indexOf("//");
    if (scheme_end < 0) return String();
    int path_start = current.indexOf('/', scheme_end + 2);
    String origin = path_start < 0 ? current : current.substring(0, path_start);
    return origin + location;
}

static int open_https_with_redirects(HTTPClient& http, WiFiClientSecure& client,
                                     String& url, char* error, size_t error_size) {
    for (int redirect = 0; redirect <= 5; ++redirect) {
        if (!url.startsWith("https://")) {
            copy_text(error, error_size, "redirect_not_https");
            return -1;
        }
        if (!http.begin(client, url)) {
            copy_text(error, error_size, "https_begin_failed");
            return -1;
        }
        http.setConnectTimeout(10000);
        http.setTimeout(15000);
        http.setUserAgent(String("SugarClock/") + SUGARCLOCK_VERSION);
        int code = http.GET();
        if (code != HTTP_CODE_MOVED_PERMANENTLY && code != HTTP_CODE_FOUND &&
            code != HTTP_CODE_TEMPORARY_REDIRECT && code != HTTP_CODE_PERMANENT_REDIRECT) {
            return code;
        }
        String next = resolve_redirect(url, http.getLocation());
        http.end();
        if (next.isEmpty()) {
            copy_text(error, error_size, "invalid_https_redirect");
            return -1;
        }
        url = next;
    }
    copy_text(error, error_size, "too_many_redirects");
    return -1;
}

static bool download_manifest_from_url(const char* manifest_url, OtaManifest& manifest,
                                       char* error, size_t error_size) {
    WiFiClientSecure client;
    client.setCACert(OTA_TRUSTED_ROOTS_PEM);
    client.setHandshakeTimeout(15);
    ManifestHttpClient http;
    String url = manifest_url ? manifest_url : "";
    int code = open_https_with_redirects(http, client, url, error, error_size);
    if (code != HTTP_CODE_OK) {
        if (code >= 0) snprintf(error, error_size, "manifest_http_%d", code);
        else if (!error[0]) copy_text(error, error_size, "manifest_transport_failed");
        http.end();
        return false;
    }

    int content_length = http.getSize();
    if (content_length > OTA_MANIFEST_MAX_BYTES) {
        copy_text(error, error_size, "manifest_too_large");
        http.end();
        return false;
    }

    char* body = static_cast<char*>(malloc(OTA_MANIFEST_MAX_BYTES + 1));
    if (!body) {
        copy_text(error, error_size, "heap_low");
        http.end();
        return false;
    }
    int length = http.readManifest(body);
    http.end();
    if (length <= 0 || length > OTA_MANIFEST_MAX_BYTES) {
        copy_text(error, error_size, length > OTA_MANIFEST_MAX_BYTES ? "manifest_too_large" : "manifest_read_failed");
        free(body);
        return false;
    }
    body[length] = '\0';
    bool parsed = ota_manifest_parse(body, length, manifest, error, error_size);
    free(body);
    return parsed;
}



static bool constant_time_equal(const uint8_t* a, const uint8_t* b, size_t length) {
    uint8_t difference = 0;
    for (size_t i = 0; i < length; ++i) difference |= a[i] ^ b[i];
    return difference == 0;
}

static bool hex_to_bytes(const char* hex, uint8_t* output, size_t output_size) {
    if (!hex || strlen(hex) != output_size * 2) return false;
    for (size_t i = 0; i < output_size; ++i) {
        char pair[3] = {hex[i * 2], hex[i * 2 + 1], 0};
        char* end = nullptr;
        unsigned long value = strtoul(pair, &end, 16);
        if (!end || *end != '\0') return false;
        output[i] = static_cast<uint8_t>(value);
    }
    return true;
}

static bool save_pending_metadata(const OtaManifest& manifest,
                                  const esp_partition_t* target) {
    Preferences prefs;
    if (!prefs.begin(OTA_NVS_NAMESPACE, false)) return false;
    bool ok = prefs.putBool("pending", true) &&
              prefs.putString("previous", SUGARCLOCK_VERSION) > 0 &&
              prefs.putString("new", manifest.version) > 0 &&
              prefs.putString("partition", target ? target->label : "") > 0;
    prefs.end();
    return ok;
}

static void clear_pending_metadata() {
    Preferences prefs;
    if (!prefs.begin(OTA_NVS_NAMESPACE, false)) return;
    prefs.remove("pending");
    prefs.remove("previous");
    prefs.remove("new");
    prefs.remove("partition");
    prefs.end();
}

static bool install_firmware(const OtaManifest& manifest, char* error, size_t error_size) {
    const esp_partition_t* target = esp_ota_get_next_update_partition(nullptr);
    if (!target) return (copy_text(error, error_size, "no_inactive_partition"), false);
    if (manifest.size > target->size) return (copy_text(error, error_size, "firmware_too_large"), false);

    // This function can be inlined into the update task. A local 4 KiB array
    // would reserve stack space even during the earlier TLS handshakes.
    std::unique_ptr<uint8_t[]> buffer(new (std::nothrow) uint8_t[OTA_TRANSFER_BUFFER_BYTES]);
    if (!buffer) return (copy_text(error, error_size, "heap_low"), false);

    WiFiClientSecure client;
    client.setCACert(OTA_TRUSTED_ROOTS_PEM);
    client.setHandshakeTimeout(15);
    HTTPClient http;
    String url = manifest.firmware_url;
    int code = open_https_with_redirects(http, client, url, error, error_size);
    if (code != HTTP_CODE_OK) {
        if (code >= 0) snprintf(error, error_size, "firmware_http_%d", code);
        http.end();
        return false;
    }
    if (http.getSize() != static_cast<int>(manifest.size)) {
        copy_text(error, error_size, "firmware_size_mismatch");
        http.end();
        return false;
    }

    // Redirects/TLS may consume the authorization lease or cross a local window.
    // Recheck just before touching flash, using the post-TLS heap floor since
    // this firmware TLS session and transfer buffer are already allocated.
    const OtaSafetyInputs inputs = collect_safety_inputs();
    const char* safety = ota_active_transfer_safety_failure(inputs);
    const bool auth_current = fleet_update_authorization_current();
    if (!auth_current || safety) {
        Serial.printf("[OTA] Deferred before flash: auth=%d safety=%s free=%u\n",
                      int(auth_current), safety ? safety : "ok",
                      static_cast<unsigned>(inputs.free_heap));
        copy_text(error, error_size, "authorization_or_safety_changed");
        http.end();
        return false;
    }
    esp_ota_handle_t handle = 0;
    bool ota_active = false;
    if (esp_ota_begin(target, manifest.size, &handle) != ESP_OK) {
        copy_text(error, error_size, "ota_begin_failed");
        http.end();
        return false;
    }
    ota_active = true;

    mbedtls_sha256_context sha;
    mbedtls_sha256_init(&sha);
    mbedtls_sha256_starts_ret(&sha, 0);
    WiFiClient* stream = http.getStreamPtr();
    uint32_t received = 0;
    uint32_t last_data_ms = millis();
    bool ok = true;

    while (received < manifest.size) {
        int available = stream->available();
        if (available <= 0) {
            if (!http.connected() || millis() - last_data_ms > OTA_DOWNLOAD_TIMEOUT_MS) {
                copy_text(error, error_size, !http.connected() ? "firmware_short_read" : "firmware_timeout");
                ok = false;
                break;
            }
            vTaskDelay(pdMS_TO_TICKS(10));
            continue;
        }
        size_t remaining = manifest.size - received;
        size_t chunk = min(static_cast<size_t>(available), min(OTA_TRANSFER_BUFFER_BYTES, remaining));
        int count = stream->read(buffer.get(), chunk);
        if (count <= 0) continue;
        last_data_ms = millis();
        mbedtls_sha256_update_ret(&sha, buffer.get(), count);
        if (esp_ota_write(handle, buffer.get(), count) != ESP_OK) {
            copy_text(error, error_size, "ota_write_failed");
            ok = false;
            break;
        }
        received += count;
        set_progress(static_cast<int>((static_cast<uint64_t>(received) * 100ULL) / manifest.size));
    }
    http.end();

    uint8_t actual_sha[32];
    mbedtls_sha256_finish_ret(&sha, actual_sha);
    mbedtls_sha256_free(&sha);
    uint8_t expected_sha[32];
    if (ok && (!hex_to_bytes(manifest.sha256, expected_sha, sizeof(expected_sha)) ||
               !constant_time_equal(actual_sha, expected_sha, sizeof(actual_sha)))) {
        copy_text(error, error_size, "sha256_mismatch");
        ok = false;
    }

    if (ok) {
        set_state(OTA_VERIFYING);
        esp_err_t end_result = esp_ota_end(handle);
        ota_active = false;  // esp_ota_end consumes the handle, success or failure.
        if (end_result != ESP_OK) {
            copy_text(error, error_size, "invalid_esp_image");
            ok = false;
        }
    }
    if (!ok && ota_active) esp_ota_abort(handle);
    if (!ok) return false;

    esp_app_desc_t description = {};
    if (esp_ota_get_partition_description(target, &description) != ESP_OK) {
        copy_text(error, error_size, "image_description_failed");
        return false;
    }
    SemVer image_version = SemVer::parse(description.version);
    if (image_version.valid && image_version != SemVer::parse(manifest.version)) {
        copy_text(error, error_size, "image_version_mismatch");
        return false;
    }
    if (!image_version.valid) {
        Serial.printf("[OTA] Framework image metadata version '%s' is non-semantic; signed manifest version used\n",
                      description.version);
    }

    if (esp_ota_set_boot_partition(target) != ESP_OK) {
        copy_text(error, error_size, "set_boot_partition_failed");
        return false;
    }
    if (!save_pending_metadata(manifest, target)) {
        const esp_partition_t* running = esp_ota_get_running_partition();
        if (running) esp_ota_set_boot_partition(running);
        clear_pending_metadata();
        copy_text(error, error_size, "pending_metadata_failed");
        return false;
    }
    Serial.printf("[OTA] Verified %lu bytes; boot partition set to %s for v%s\n",
                  static_cast<unsigned long>(received), target->label, manifest.version);
    return true;
}

static void record_failure(const char* error) {
    ++retry_failures;
    Preferences prefs;
    if (prefs.begin(OTA_NVS_NAMESPACE, false)) {
        prefs.putUInt("failures", retry_failures);
        prefs.putString("last_error", error ? error : "unknown");
        prefs.end();
    }
    set_state(OTA_ERROR, error ? error : "unknown");
    Serial.printf("[OTA] Failed: %s\n", error ? error : "unknown");
}

static void run_ota_update() {
    char error[64] = "";

    // ota_worker resumes both services after every return, including heap_low.
    http_set_paused(true);
    weather_set_paused(true);

    if (!wifi_is_connected()) {
        record_failure("wifi_unavailable");
        return;
    }
    if (!time_is_available()) {
        record_failure("time_unavailable");
        return;
    }

    {
        // Keep the manifest off the task stack while TLS is using it. This
        // helper returns normally so allocation cleanup precedes vTaskDelete.
        std::unique_ptr<OtaManifest> storage(new (std::nothrow) OtaManifest{});
        if (!storage) {
            record_failure("heap_low");
            return;
        }
        OtaManifest& candidate = *storage;
        const esp_partition_t* target = esp_ota_get_next_update_partition(nullptr);
        if (!target) copy_text(error, sizeof(error), "no_inactive_partition");
        else if (!download_manifest_from_url(managed_request.manifest_url, candidate,
                                             error, sizeof(error))) {}
        else if (!ota_manifest_validate_identity_and_formats_for_channel(
                     candidate, managed_request.expected_channel, error, sizeof(error))) {}
        else if (!ota_manifest_verify_signature(candidate, error, sizeof(error))) {}
        else if (strcmp(candidate.version, managed_request.expected_version) != 0)
            copy_text(error, sizeof(error), "managed_version_mismatch");
        else if (strcmp(candidate.sha256, managed_request.expected_sha256) != 0)
            copy_text(error, sizeof(error), "managed_sha256_mismatch");
        else if (!ota_manifest_validate_offer_for_channel(
                     candidate, managed_request.expected_channel, SUGARCLOCK_VERSION,
                     target->size, error, sizeof(error))) {}
        else {
            portENTER_CRITICAL(&status_mux);
            copy_text(status_snapshot.available_version,
                      sizeof(status_snapshot.available_version), candidate.version);
            portEXIT_CRITICAL(&status_mux);

            const char* safety = ota_safety_failure(collect_safety_inputs());
            if (safety) {
                set_state(OTA_DEFERRED, nullptr, safety);
                return;
            }
            if (!fleet_authorize_update(managed_request.manifest_url,
                                        managed_request.expected_version,
                                        managed_request.expected_channel,
                                        managed_request.expected_sha256)) {
                set_state(OTA_DEFERRED, nullptr, "authorization_unavailable");
                return;
            }
            const char* final_safety = ota_safety_failure(collect_safety_inputs());
            if (final_safety) {
                set_state(OTA_DEFERRED, nullptr, final_safety);
                return;
            }
            set_state(OTA_DOWNLOADING);
            set_progress(0);
            if (install_firmware(candidate, error, sizeof(error))) {
                set_progress(100);
                set_state(OTA_PENDING_REBOOT);
                Serial.printf("[OTA] Minimum free update stack: %u bytes\n",
                              static_cast<unsigned>(uxTaskGetStackHighWaterMark(nullptr)));
                Serial.println("[OTA] Managed update complete; rebooting");
                delay(1000);
                ESP.restart();
            } else {
                if (strcmp(error, "authorization_or_safety_changed") == 0)
                    set_state(OTA_DEFERRED, nullptr, error);
                else record_failure(error[0] ? error : "install_failed");
            }
            return;
        }
        record_failure(error[0] ? error : "managed_manifest_failed");
    }
}

static void ota_worker(void*) {
    run_ota_update();
    // vTaskDelete does not unwind C++ objects. All update-owned allocations
    // have left scope before deleting this task, including on early failures.
    Serial.printf("[OTA] Minimum free update stack: %u bytes\n",
                  static_cast<unsigned>(uxTaskGetStackHighWaterMark(nullptr)));
    http_set_paused(false);
    weather_set_paused(false);
    worker_running = false;
    vTaskDelete(nullptr);
}

// Requests enqueue first, allowing the BLE acknowledgment to be read. The main
// loop releases Bluetooth memory before creating the existing OTA worker.
static int queued_worker_mode=-1;
static unsigned long queued_worker_at=0;
static OtaRequestResult start_worker(unsigned mode) {
    portENTER_CRITICAL(&status_mux);
    if(worker_running) {portEXIT_CRITICAL(&status_mux);return OTA_REQUEST_BUSY;}
    worker_running=true;queued_worker_mode=mode;queued_worker_at=millis();
    http_set_paused(true);weather_set_paused(true);
    portEXIT_CRITICAL(&status_mux);
    return OTA_REQUEST_QUEUED;
}

OtaRequestResult ota_request_check() {
    // Never fetch GitHub Latest: every check must respect current rollout membership.
    return fleet_request_check() ? OTA_REQUEST_QUEUED : OTA_REQUEST_BUSY;
}

OtaRequestResult ota_request_install(bool manual) {
    if (!manual) return ota_request_check();
    return fleet_request_manual_install() ? OTA_REQUEST_QUEUED : OTA_REQUEST_BUSY;
}

OtaRequestResult ota_request_managed_install(const char* manifest_url,
                                             const char* expected_version,
                                             const char* expected_channel,
                                             const char* expected_sha256) {
    if (ota_is_busy()) return OTA_REQUEST_BUSY;
    if (!manifest_url || strncmp(manifest_url, "https://", 8) != 0 ||
        strlen(manifest_url) >= sizeof(managed_request.manifest_url) ||
        !expected_version || strlen(expected_version) >= sizeof(managed_request.expected_version) ||
        !expected_channel ||
        (strcmp(expected_channel, "stable") != 0 && strcmp(expected_channel, "preview") != 0) ||
        !expected_sha256 || strlen(expected_sha256) != 64) {
        return OTA_REQUEST_INTERNAL_ERROR;
    }
    // A previous rollback must not be mistaken for the outcome of this attempt.
    Preferences outcome;
    if (!outcome.begin(OTA_NVS_NAMESPACE, false)) return OTA_REQUEST_INTERNAL_ERROR;
    outcome.remove("last_error");
    outcome.end();
    copy_text(managed_request.manifest_url, sizeof(managed_request.manifest_url), manifest_url);
    copy_text(managed_request.expected_version, sizeof(managed_request.expected_version), expected_version);
    copy_text(managed_request.expected_channel, sizeof(managed_request.expected_channel), expected_channel);
    copy_text(managed_request.expected_sha256, sizeof(managed_request.expected_sha256), expected_sha256);
    set_state(OTA_CHECKING);
    set_progress(0);
    return start_worker(2);
}

static void inspect_boot_state() {
    const esp_partition_t* running = esp_ota_get_running_partition();
    const esp_partition_t* boot = esp_ota_get_boot_partition();
    copy_text(status_snapshot.running_partition, sizeof(status_snapshot.running_partition), running ? running->label : "unknown");
    copy_text(status_snapshot.boot_partition, sizeof(status_snapshot.boot_partition), boot ? boot->label : "unknown");
    Serial.printf("[OTA] Running partition: %s; boot partition: %s\n",
                  status_snapshot.running_partition, status_snapshot.boot_partition);

    esp_ota_img_states_t image_state = ESP_OTA_IMG_UNDEFINED;
    if (running && esp_ota_get_state_partition(running, &image_state) == ESP_OK &&
        image_state == ESP_OTA_IMG_PENDING_VERIFY) {
        validation_pending = true;
        ota_boot_validation_begin(boot_validation, millis());
        status_snapshot.pending_verification = true;
        Serial.printf("[OTA] v%s pending local first-boot validation\n", SUGARCLOCK_VERSION);
    }

    Preferences prefs;
    if (!prefs.begin(OTA_NVS_NAMESPACE, false)) return;
    bool pending_record = prefs.getBool("pending", false);
    String previous = prefs.getString("previous", "");
    String next = prefs.getString("new", "");
    retry_failures = prefs.getUInt("failures", 0);
    status_snapshot.last_check = prefs.getULong("last_check", 0);
    String saved_error = prefs.getString("last_error", "");
    copy_text(status_snapshot.last_error, sizeof(status_snapshot.last_error), saved_error.c_str());
    prefs.end();

    if (pending_record) {
        Serial.printf("[OTA] Pending metadata: previous=%s new=%s\n", previous.c_str(), next.c_str());
        if (!validation_pending && next != SUGARCLOCK_VERSION) {
            Serial.printf("[OTA] Rollback detected: v%s did not validate; restored v%s\n",
                          next.c_str(), SUGARCLOCK_VERSION);
            set_state(OTA_ERROR, "rollback_detected");
            // Preserve the outcome through another power loss before fleet can ACK.
            Preferences outcome;
            if (outcome.begin(OTA_NVS_NAMESPACE, false)) {
                outcome.putString("last_error", "rollback_detected");
                outcome.end();
            }
            clear_pending_metadata();
        } else if (!validation_pending && next == SUGARCLOCK_VERSION) {
            clear_pending_metadata();
        }
    }
}

void ota_init() {
    memset(&status_snapshot, 0, sizeof(status_snapshot));
    status_snapshot.state = OTA_IDLE;
    copy_text(status_snapshot.current_version, sizeof(status_snapshot.current_version), SUGARCLOCK_VERSION);
    inspect_boot_state();
    Serial.println("[OTA] Automatic updates follow fleet rollout authorization");
}

static void validate_pending_image() {
    if (!validation_pending) return;
    const bool config_loaded = config_is_loaded();
    const uint32_t assets = get_web_assets_count();
    const uint32_t heap = ESP.getFreeHeap();
    const OtaBootValidationAction action = ota_boot_validation_next(
        boot_validation, millis(), config_loaded, assets, heap);
    if (action == OTA_BOOT_WAIT) return;

    if (action == OTA_BOOT_ACCEPT) {
        const esp_err_t result = esp_ota_mark_app_valid_cancel_rollback();
        if (result == ESP_OK) {
            validation_pending = false;
            status_snapshot.pending_verification = false;
            clear_pending_metadata();
            Serial.printf("[OTA] Local validation passed; v%s marked valid\n", SUGARCLOCK_VERSION);
        } else {
            Serial.printf("[OTA] Accepting image failed (%d); retrying in 5 seconds\n", result);
        }
    } else {
        Serial.printf("[OTA] Local validation failed (config=%d assets=%u loops=%lu heap=%u); rolling back\n",
                      config_loaded, static_cast<unsigned>(assets),
                      static_cast<unsigned long>(boot_validation.loop_count), heap);
        const esp_err_t result = esp_ota_mark_app_invalid_rollback_and_reboot();
        // Successful rollback reboots. If it returns (e.g. no valid fallback),
        // keep the image pending and avoid retrying flash writes on every loop.
        Serial.printf("[OTA] Rollback returned (%d); retrying in 5 seconds\n", result);
    }
}

static void render_update_status() {
    OtaStatusSnapshot snapshot;
    ota_get_status(snapshot);
    if (snapshot.state != OTA_DOWNLOADING && snapshot.state != OTA_VERIFYING &&
        snapshot.state != OTA_PENDING_REBOOT) return;
    if (millis() - last_render_ms < 200) return;
    last_render_ms = millis();
    char text[8];
    if (snapshot.state == OTA_DOWNLOADING) snprintf(text, sizeof(text), "%d%%", snapshot.progress);
    else if (snapshot.state == OTA_VERIFYING) snprintf(text, sizeof(text), "VERIFY");
    else snprintf(text, sizeof(text), "REBOOT");
    display_clear();
    display_draw_text(text, 1, 0, display_color(0, 200, 200));
    display_show();
}

void ota_loop() {
    if(queued_worker_mode>=0 && !http_is_fetching() && !ble_network_is_busy() && millis()-queued_worker_at>=1500) {
        int mode=queued_worker_mode;queued_worker_mode=-1;
        ble_suspend_for_ota();
        if(xTaskCreate(ota_worker,mode ? "ota_install":"ota_check",12288,
            reinterpret_cast<void*>(static_cast<uintptr_t>(mode)),1,nullptr)!=pdPASS) {
            worker_running=false;http_set_paused(false);weather_set_paused(false);set_state(OTA_ERROR,"task_create_failed");
        }
    }

    validate_pending_image();
    render_update_status();

    AppConfig& cfg = config_get();
    portENTER_CRITICAL(&status_mux);
    status_snapshot.auto_update_enabled = cfg.auto_update_enabled;
    status_snapshot.auto_update_hour = cfg.auto_update_hour;
    portEXIT_CRITICAL(&status_mux);

    // Automatic scheduling is owned by fleet check-ins. In particular, a
    // deferred cached manifest must never be installed without reauthorization.

}

void ota_get_status(OtaStatusSnapshot& output) {
    portENTER_CRITICAL(&status_mux);
    output = status_snapshot;
    portEXIT_CRITICAL(&status_mux);
}
