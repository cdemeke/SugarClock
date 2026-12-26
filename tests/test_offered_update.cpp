// Runs the real check-in, offer and Bluetooth status code (see test_offered_update.py).
// stdin: <auto 0|1> <in window 0|1> <manual 0|1> <HTTP code> <reply JSON>, or
// "restart", or "ble <n>" to finish a check-in between Bluetooth status reads.
#include <ArduinoJson.h>
#include <cstring>
#include <ctime>
#include <functional>
#include <iostream>
#include <sstream>
#include <string>
#include "config_manager.h"
#include "fleet_policy.h"
#include "ota_manager.h"
#include "semver.h"
#define SUGARCLOCK_VERSION "1.0.0"
#define portENTER_CRITICAL(mutex) (void)(mutex)
#define portEXIT_CRITICAL(mutex) (void)(mutex)
typedef std::string String;

static AppConfig cfg{};
AppConfig& config_get() { return cfg; }
static int status_mux = 0;
static OtaStatusSnapshot status_snapshot{};
static bool worker_running = false;
static void http_set_paused(bool) {}
static void weather_set_paused(bool) {}
static unsigned long millis() { return 0; }
static void inspect_boot_state() {}
static struct { void println(const char*) {} } Serial;
static void copy_text(char* out, size_t size, const char* text) { snprintf(out, size, "%s", text ? text : ""); }
#include "offered_ota.inc"
bool ota_is_busy() { return worker_running; }

static char installation_id[37] = "clock", channel[16] = "stable";
static char pending_ota_command[37], pending_ota_version[24], pending_outcome[20];
static bool registered = true, pending_manual_install, restart_requested, maintenance_automatic = true;
static bool maintenance_custom, in_window;
static uint8_t maintenance_days = 0x7f;
static uint16_t maintenance_start = 180, maintenance_end = 240;
static int reply_code, installs;
static std::string reply, posted;
struct DisplayFlashGuard { DisplayFlashGuard() {} };
struct Preferences { bool begin(const char*, bool) { return false; } void putBool(const char*, bool) {} void end() {} };
static const char* FLEET_NAMESPACE = "test";
static const char* heap_bucket() { return "100k_plus"; }
static const char* signal_bucket() { return "good"; }
static bool minute_in_window() { return in_window; }
static unsigned long time_get_uptime_sec() { return 1; }
static int sensors_get_battery_percent() { return -1; }
static int companion_or_default(int value) { return value; }
static void handle_command(JsonObjectConst) {}
static int post_json(const char*, const String&, String& response) { response = reply; return reply_code; }
static bool post_result(const char*, const char* status, const char* reason, const char*, bool) {
    posted = std::string(status) + ":" + reason;
    return true;
}
static bool save_pending_ota(const char* id, const char*, const char*) {
    copy_text(pending_ota_command, sizeof(pending_ota_command), id);
    return true;
}
static void clear_pending_ota() { pending_ota_command[0] = 0; }
bool fleet_record_update_outcome(bool deferred, const char*) { return deferred; }
OtaRequestResult ota_request_managed_install(const char*, const char*, const char*, const char*) {
    ++installs;
    return OTA_REQUEST_QUEUED;
}
#include "offered_fleet.inc"

// The Bluetooth task and the Fleet task run independently, so a check-in can
// finish between any two reads that build one status reply.
namespace ble {
static int finish_before_read, reads;
static bool request_pending;
static void read_point() {
    if (reads++ != finish_before_read) return;
    uint32_t next = 0;
    check_in(next, false, true);
    request_pending = false;
}
static void snapshot(OtaStatusSnapshot& out) { read_point(); ota_get_status(out); }
static bool fleet_request_pending() { read_point(); return request_pending; }
static bool fleet_request_failed() { return false; }
#define ota_get_status snapshot
#include "offered_ble.inc"
#undef ota_get_status
}

int main() {
    std::string line;
    while (std::getline(std::cin, line)) {
        std::istringstream in(line);
        std::string first;
        in >> first;
        installs = 0;
        posted.clear();
        pending_ota_command[0] = 0;
        if (first == "restart") ota_init();
        else if (first == "ble") {
            in >> ble::finish_before_read;
            ble::reads = 0;
            ble::request_pending = true;
            status_snapshot.available_version[0] = 0;
            JsonDocument doc;
            ble::ota_section(doc.to<JsonObject>());
            const bool pending = doc["ota"]["request_pending"];
            const char* version = doc["ota"]["available_version"];
            std::cout << (pending ? "pending" : "settled") << "|" << version << "\n";
            continue;
        } else {
            bool manual;
            cfg.auto_update_enabled = first == "1";
            in >> in_window >> manual >> reply_code;
            std::getline(in >> std::ws, reply);
            uint32_t next = 0;
            check_in(next, manual, true);
        }
        OtaStatusSnapshot now;
        ota_get_status(now);
        std::cout << now.available_version << "|" << ota_state_name(now.state) << "|" << installs << "|" << posted << "\n";
    }
}
