// Run the clock's check-in response and offer handler with no flash or radio.
#include <ArduinoJson.h>
#include <cassert>
#include <cstring>
#include <iostream>
#include <string>
#include "config_manager.h"
#include "fleet_manager.h"
#include "fleet_policy.h"
#include "ota_manager.h"

AppConfig config{};
AppConfig& config_get() { return config; }
bool inside_window, pending_manual_install, restart_requested;
bool maintenance_automatic = true;
char pending_ota_command[37], pending_ota_version[24], pending_outcome[20];
bool minute_in_window() { return inside_window; }
bool ota_is_busy() { return false; }
bool download_retry_waiting(const char*) { return false; }
void handle_command(JsonObjectConst) { assert(false); }
void clear_pending_ota() { assert(false); }
bool fleet_record_update_outcome(bool, const char*) { assert(false); return false; }

bool post_result(const char* id, const char* status, const char* reason, const char*, bool target) {
    assert(target && strcmp(status, "deferred") == 0);
    std::cout << id << ' ' << reason;
    return true;
}
bool save_pending_ota(const char*, const char*, const char*) { return true; }
OtaRequestResult ota_request_managed_install(const char*, const char*, const char*, const char*) {
    std::cout << (pending_manual_install ? "manual" : "automatic");
    return OTA_REQUEST_QUEUED;
}

#include "handle_update_offer.inc"

bool check_in_response(const std::string& response, bool manual, bool allow_offer, uint32_t& next_seconds) {
#include "check_in_response.inc"
}

int main() {
    bool manual;
    std::string response;
    while (std::cin >> config.auto_update_enabled >> inside_window >> manual && std::getline(std::cin, response)) {
        uint32_t next_seconds = 0;
        assert(check_in_response(response, manual, true, next_seconds));
        assert(next_seconds == 300);
        std::cout << '\n';
    }
}
