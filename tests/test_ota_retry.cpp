// One power-on of a clock: the production updater and Fleet client on a virtual
// clock. test_ota_retry.py answers its Fleet requests with the real service.
#include "ota_host.h"
#include "ble_manager.h"
#include "buzzer.h"
#include "config_manager.h"
#include "config_patch.h"
#include "display.h"
#include "fleet_manager.h"
#include "glucose_engine.h"
#include "http_client.h"
#include "improv_serial.h"
#include "notify_engine.h"
#include "ota_manager.h"
#include "sensors.h"
#include "settings_apply.h"
#include "time_engine.h"
#include "timer_engine.h"
#include "weather_client.h"
#include "web_assets.h"
#include "wifi_manager.h"
#include <climits>
#include <fstream>
#include <iostream>
#include <vector>

const char* host_version;
std::map<std::string, std::string> nvs;
HostEsp ESP;
static std::string nvs_path, state_line, fault;
static std::vector<std::string> faults;
static uint32_t started_at;
static uint64_t elapsed_ms;
static AppConfig config;
static bool paused;

uint32_t millis() { return uint32_t(elapsed_ms); }
// The clock's own idea of the time can be wrong until it is corrected.
static uint32_t real_time() { return uint32_t(started_at + elapsed_ms / 1000); }
static std::vector<std::pair<uint32_t, int>> corrections;
extern "C" time_t time(time_t* out) {
    time_t now = real_time();
    for (const auto& change : corrections) if (real_time() >= change.first) now = time_t(real_time()) + change.second;
    if (out) *out = now;
    return now;
}
static void report_state() {
    OtaStatusSnapshot ota;
    ota_get_status(ota);
    const std::string line = std::string("STATE ") + ota_state_name(ota.state) + "|" + ota.safety_reason + "|" + ota.last_error;
    if (line != state_line) std::cout << (state_line = line) << std::endl;
}
// The sensor has a new reading every five minutes. The clock sees it while
// polling isn't paused and the source is up.
static uint32_t reading_at, source_down_from, source_down_to;
static void poll_glucose() {
    const uint32_t newest = real_time() / 300 * 300;
    if (paused || newest == reading_at || (real_time() >= source_down_from && real_time() < source_down_to)) return;
    reading_at = newest;
    std::cout << "READING " << newest << std::endl;
}
bool http_has_ever_received() { return reading_at != 0; }
unsigned long http_time_since_last_reading() { return reading_at ? (real_time() - reading_at) * 1000UL : ULONG_MAX; }
void delay(uint32_t ms) { elapsed_ms += ms; poll_glucose(); report_state(); }

// Only flash and NVS outlive this process, exactly like a restart or power cut.
[[noreturn]] static void power_off(const char* why) {
    std::ofstream out(nvs_path);
    for (const auto& item : nvs) out << item.first << '\n' << item.second << '\n';
    out.close();
    std::cout << why << std::endl;
    _Exit(0);
}
void HostEsp::restart() { power_off("RESTART"); }

// ---- what goes wrong after a download has dropped: "cut_3" loses power right
// after the third flash write, "fail_KEY" can't write KEY, "erase_KEY" can't erase KEY,
// "open_NAME" can't open NAME,
// "keep_3" can't clear the reported attempt, then loses power after the third later write
static bool dropped;
static unsigned writes, writes_after_keeping;
static enum { KEEP_NONE, KEEP_NEXT, KEPT } keeping;
static bool fault_is(const char* kind, const std::string& detail) { return dropped && fault == kind + detail; }
bool nvs_can_open(const char* name) {
    if (keeping == KEEP_NEXT) {
        keeping = KEPT;
        std::cout << "KEPT" << std::endl;
        return false;
    }
    return !fault_is("open_", name);
}
bool nvs_can_write(const char* key) { return !fault_is("fail_", key); }
bool nvs_can_erase(const char* key) { return !fault_is("erase_", key); }
void nvs_written() {
    if (fault_is("cut_", std::to_string(writes += dropped))) power_off("POWER");
    if (keeping == KEPT && fault == "keep_" + std::to_string(++writes_after_keeping)) power_off("POWER");
}
static bool connection_drops() {
    for (const char* kind : {"closed", "cut_", "fail_", "open_", "keep_", "erase_"}) if (fault.rfind(kind, 0) == 0) return true;
    return false;
}

// ---- the release
static const size_t IMAGE_BYTES = 40000;
static uint8_t image_byte(size_t at) { return uint8_t(at * 31 + (at >> 8)); }
static std::string image_digest() {
    mbedtls_sha256_context sha;
    mbedtls_sha256_starts_ret(&sha, 0);
    for (size_t i = 0; i < IMAGE_BYTES; ++i) {
        const uint8_t value = image_byte(i);
        mbedtls_sha256_update_ret(&sha, &value, 1);
    }
    uint8_t raw[32];
    mbedtls_sha256_finish_ret(&sha, raw);
    std::string out;
    char pair[3];
    for (uint8_t value : raw) { snprintf(pair, sizeof(pair), "%02x", value); out += pair; }
    return out;
}

// ---- network: each install attempt takes the next fault from the list
static size_t sent, sendable;
static std::string reply;  // A manifest or Fleet reply; empty while the image is sent.
int HTTPClient::GET() {
    reply.clear();
    delay(1000);
    if (url_ == "https://example.com/m.json") {
        fault = faults.empty() ? "" : faults.front();
        if (!faults.empty()) faults.erase(faults.begin());
        dropped = false;
        writes = 0;
        std::cout << "ATTEMPT " << real_time() << std::endl;
        if (fault == "manifest_lost") return -1;
        JsonDocument doc;
        doc["schema"] = 1;
        doc["product"] = "sugarclock";
        doc["hardware"] = "ulanzi-tc001-esp32-4mb";
        doc["channel"] = fault == "wrong_channel" ? "preview" : "stable";
        doc["version"] = fault == "wrong_version" ? "0.6.0" : "0.5.0";
        doc["minimum_ota_version"] = "0.3.0";
        doc["size"] = IMAGE_BYTES;
        doc["sha256"] = fault == "wrong_digest" ? std::string(64, 'a') : image_digest();
        doc["firmware_url"] = "https://example.com/fw.bin";
        doc["key_id"] = "release-2026-01";
        doc["signature"] = "signed";
        doc["published_at"] = "2026-12-26T00:00:00Z";
        serializeJson(doc, body_);
        _size = int(body_.size());
        reply = body_;
        return 200;
    }
    const bool redirected = url_ == "https://example.com/moved.bin";
    if (!redirected) std::cout << "DOWNLOAD " << real_time() << std::endl;
    if (fault == "refused" || fault == "untrusted") return -1;
    if (fault.compare(0, 9, "redirect_") == 0) {
        if (!redirected || fault == "redirect_loop") return 302;
        if (fault == "redirect_dropped") return HTTPC_ERROR_CONNECTION_LOST;
    }
    if (fault.compare(0, 5, "http_") == 0) return atoi(fault.c_str() + 5);
    _size = fault == "no_length" ? -1 : int(IMAGE_BYTES) - (fault == "wrong_size") + (fault == "announced_extra");
    sent = 0;
    sendable = fault == "closed_first_byte" ? 0 : fault == "closed_last_byte" ? IMAGE_BYTES - 1 :
               fault == "closed_complete" ? IMAGE_BYTES : fault == "extra" ? IMAGE_BYTES + 500 :
               connection_drops() || fault == "stalled" || fault == "power" ? IMAGE_BYTES / 2 : IMAGE_BYTES;
    return 200;
}
String HTTPClient::getLocation() {
    return fault == "redirect_plain" ? "http://example.com/moved.bin" : fault == "redirect_nowhere" ? "" : "https://example.com/moved.bin";
}
int WiFiClientSecure::lastError(char*, size_t) { return fault == "untrusted" ? -0x2700 : fault == "refused" ? -1 : 54; }
bool HTTPClient::connected() {
    if (connection_drops() && sent == sendable) dropped = true;
    return !dropped;
}
int WiFiClient::available() {
    if (!reply.empty()) return int(reply.size());
    if (fault == "power" && sent == sendable) power_off("POWER");
    return int(sendable - sent);
}
int WiFiClient::read(uint8_t* out, size_t size) {
    if (!reply.empty()) {
        size = std::min(size, reply.size());
        memcpy(out, reply.data(), size);
        reply.erase(0, size);
        return int(size);
    }
    for (size_t i = 0; i < size; ++i, ++sent) out[i] = image_byte(sent) ^ (fault == "corrupt" && sent == 5000);
    return int(size);
}
int HTTPClient::POST(uint8_t* body, size_t size) {
    delay(1000);
    const std::string path = url_.substr(url_.find("/device/"));
    std::cout << "POST " << real_time() << ' ' << path << ' ' << std::string(reinterpret_cast<char*>(body), size) << std::endl;
    std::string code;
    std::getline(std::cin, code);
    std::getline(std::cin, body_);
    _size = int(body_.size());
    reply = body_;
    if (fault.rfind("keep_", 0) == 0 && !keeping && path.find("/result") != std::string::npos) keeping = KEEP_NEXT;
    return atoi(code.c_str());
}
int mbedtls_pk_verify(mbedtls_pk_context*, int, const unsigned char*, size_t, const unsigned char*, size_t) { return fault == "bad_signature"; }

// ---- flash: only a complete, checked image in the spare slot may become bootable
static const esp_partition_t slots[2] = {{"ota_0", 0x1C0000}, {"ota_1", 0x1C0000}};
static size_t running_slot, written;
static bool writing, image_checked;
static esp_ota_img_states_t image_state;
const esp_partition_t* esp_ota_get_running_partition() { return &slots[running_slot]; }
const esp_partition_t* esp_ota_get_boot_partition() { return &slots[running_slot]; }
const esp_partition_t* esp_ota_get_next_update_partition(const void*) { return &slots[1 - running_slot]; }
esp_err_t esp_ota_begin(const esp_partition_t* target, size_t, esp_ota_handle_t* handle) {
    assert(target == &slots[1 - running_slot] && !writing);
    writing = true; image_checked = false; written = 0; *handle = 1;
    return fault == "begin_failed" ? (writing = false, 1) : ESP_OK;
}
esp_err_t esp_ota_write(esp_ota_handle_t, const void*, size_t size) { assert(writing); written += size; return fault == "write_failed"; }
esp_err_t esp_ota_abort(esp_ota_handle_t) { assert(writing); writing = false; return ESP_OK; }
esp_err_t esp_ota_end(esp_ota_handle_t) {
    assert(writing && written == IMAGE_BYTES);
    if (fault == "power_complete") power_off("POWER");
    writing = false;
    image_checked = fault != "bad_image";
    return image_checked ? ESP_OK : 1;
}
esp_err_t esp_ota_set_boot_partition(const esp_partition_t* target) {
    assert(target == &slots[1 - running_slot] && image_checked && !writing);
    if (fault == "boot_failed") return 1;
    std::cout << "BOOTABLE" << std::endl;
    return ESP_OK;
}
esp_err_t esp_ota_get_state_partition(const esp_partition_t*, esp_ota_img_states_t* out) { *out = image_state; return ESP_OK; }
esp_err_t esp_ota_get_partition_description(const esp_partition_t*, esp_app_desc_t* out) {
    strcpy(out->version, fault == "wrong_image_version" ? "0.6.0" : "0.5.0");
    return ESP_OK;
}
esp_err_t esp_ota_mark_app_valid_cancel_rollback() { image_state = ESP_OTA_IMG_VALID; return ESP_OK; }
esp_err_t esp_ota_mark_app_invalid_rollback_and_reboot() { return ESP_OK; }

// ---- the rest of a healthy clock
AppConfig& config_get() { return config; }
void config_lock() {}
void config_unlock() {}
bool config_save() { return true; }
bool config_is_loaded() { return true; }
static bool source_configured;
bool config_has_server() { return source_configured; }
bool settings_apply(const AppConfig&) { return true; }
const char* config_patch(AppConfig&, JsonObjectConst, bool, const LibrePatientSnapshot*) { return nullptr; }
bool wifi_is_connected() { return true; }
bool wifi_is_ap_mode() { return false; }
int wifi_get_rssi() { return -60; }
bool time_is_available() { return true; }
int time_get_hour() { return int(time(nullptr) / 3600 % 24); }
int time_get_minute() { return int(time(nullptr) / 60 % 60); }
int time_get_weekday() { return int((time(nullptr) / 86400 + 4) % 7); }
unsigned long time_get_uptime_sec() { return millis() / 1000; }
TimerState timer_get_state() { return TIMER_IDLE; }
StopwatchState stopwatch_get_state() { return SW_IDLE; }
int sensors_get_battery_percent() { return 100; }
bool buzzer_is_active() { return false; }
bool notify_is_urgent() { return false; }
void notify_push(const char*, int, bool) {}
bool engine_urgent_glucose_active() { return false; }
bool improv_is_active() { return false; }
size_t get_web_assets_count() { return 20; }
void display_clear() {}
void display_draw_text(const char*, int, int, uint16_t) {}
void display_show() {}
void display_show(bool) {}  // PR #150 adds this parameter.
uint16_t display_color(uint8_t, uint8_t, uint8_t) { return 0; }
bool http_is_fetching() { return false; }
void http_set_paused(bool value) { paused = value; }
void weather_set_paused(bool) {}
bool http_dexcom_due_within(uint32_t) { return false; }
bool ble_acquire_network() { return true; }
void ble_release_network() {}
bool ble_network_is_busy() { return false; }
bool ble_network_batch_window() { return false; }
void ble_suspend_for_ota() {}

// argv: nvs file, start time, seconds, version, automatic updates, action, faults,
// glucose (1 on, 0 off, n no source), source down from, until, then pairs of when the clock's time
// is corrected and how far off it is from then on
int main(int argc, char** argv) {
    assert(argc >= 11 && argc % 2);
    nvs_path = argv[1];
    std::ifstream in(nvs_path);
    for (std::string key, value; std::getline(in, key) && std::getline(in, value);) nvs[key] = value;
    started_at = uint32_t(strtoul(argv[2], nullptr, 10));
    const uint64_t run_ms = strtoull(argv[3], nullptr, 10) * 1000;
    host_version = argv[4];
    running_slot = strcmp(host_version, "0.5.0") == 0;
    image_state = running_slot ? ESP_OTA_IMG_PENDING_VERIFY : ESP_OTA_IMG_VALID;
    config = AppConfig();
    strcpy(config.timezone, "UTC0");
    config.auto_update_enabled = argv[5][0] == '1';
    config.auto_update_hour = 3;
    config.data_source = 1;
    config.glucose_enabled = argv[8][0] != '0';
    source_configured = argv[8][0] != 'n';
    source_down_from = uint32_t(strtoul(argv[9], nullptr, 10));
    source_down_to = uint32_t(strtoul(argv[10], nullptr, 10));
    for (int i = 11; i < argc; i += 2) corrections.emplace_back(uint32_t(strtoul(argv[i], nullptr, 10)), atoi(argv[i + 1]));
    const std::string action = argv[6];
    std::string list = argv[7];
    for (size_t comma; !list.empty(); list = comma == std::string::npos ? "" : list.substr(comma + 1)) {
        comma = list.find(',');
        faults.push_back(list.substr(0, comma));
    }
    std::cout << "SHA " << image_digest() << std::endl;
    ota_init();
    fleet_init();
    bool acted = action.empty();
    while (elapsed_ms < run_ms) {
        delay(1000);
        if (!acted && elapsed_ms >= 60000) {
            assert((action == "install" ? ota_request_install() : ota_request_check()) == OTA_REQUEST_QUEUED);
            acted = true;
        }
        fleet_loop();
        ota_loop();
        report_state();
        // Glucose polling must resume as soon as an attempt is over.
        assert(paused == ota_is_busy());
    }
    power_off("END");
}
