#include "fleet_policy.h"
#include <stdio.h>
#include <string.h>

uint32_t fleet_retry_delay_ms(unsigned consecutive_failures) {
    if (consecutive_failures == 0) return 0;
    if (consecutive_failures == 1) return 60UL * 1000UL;
    if (consecutive_failures == 2) return 5UL * 60UL * 1000UL;
    return 60UL * 60UL * 1000UL;
}

uint32_t fleet_retry_delay_for_status_ms(unsigned consecutive_failures, int http_status,
                                         const char* error_code) {
    // Only apply 24h backoff for explicit Fleet server device denial, never for
    // edge/WAF HTTP 403 responses (e.g. Cloudflare Bot Fight Mode).
    if (http_status == 403 && error_code &&
        (strcmp(error_code, "device_blocked") == 0 ||
         strcmp(error_code, "device_retired") == 0)) {
        return 24UL * 60UL * 60UL * 1000UL;
    }
    return fleet_retry_delay_ms(consecutive_failures);
}

uint32_t fleet_retry_delay_jittered_ms(uint32_t base_delay_ms, uint32_t random_value) {
    uint32_t span = base_delay_ms / 5U;
    if (span == 0) return base_delay_ms;
    uint32_t offset = random_value % (2U * span + 1U);
    return base_delay_ms - span + offset;
}

uint32_t fleet_checkin_jitter_ms(uint32_t interval_seconds, uint32_t random_value) {
    uint32_t max_jitter = interval_seconds / 10U;
    if (max_jitter < 15U) max_jitter = 15U;
    if (max_jitter > 300U) max_jitter = 300U;
    if (max_jitter > interval_seconds) max_jitter = interval_seconds;
    uint32_t offset = random_value % (2U * max_jitter + 1U);
    return (interval_seconds - max_jitter + offset) * 1000UL;
}

bool fleet_circuit_is_open(unsigned consecutive_failures) {
    return consecutive_failures >= 3;
}

uint16_t fleet_maintenance_stagger_minutes(const char* installation_id,
                                           const char* target_id,
                                           uint16_t window_duration_minutes) {
    if (window_duration_minutes <= 10U || window_duration_minutes >= 1440U) return 0;
    uint16_t max_offset = static_cast<uint16_t>(window_duration_minutes - 10U);
    if (max_offset > 50U) max_offset = 50U;
    uint32_t hash = 2166136261UL;
    if (installation_id) {
        for (const unsigned char* p = reinterpret_cast<const unsigned char*>(installation_id); *p; ++p) {
            hash ^= *p;
            hash *= 16777619UL;
        }
    }
    hash ^= static_cast<uint8_t>(':');
    hash *= 16777619UL;
    if (target_id) {
        for (const unsigned char* p = reinterpret_cast<const unsigned char*>(target_id); *p; ++p) {
            hash ^= *p;
            hash *= 16777619UL;
        }
    }
    return static_cast<uint16_t>(hash % (static_cast<uint32_t>(max_offset) + 1U));
}

bool fleet_should_post_deferred(const FleetDeferredState& state, const char* target_id,
                                const char* reason, uint32_t now_ms, uint32_t refresh_ms) {
    if (!target_id || !*target_id || !reason || !*reason) return false;
    if (!state.recorded) return true;
    if (strcmp(state.target_id, target_id) != 0) return true;
    if (strcmp(state.reason, reason) != 0) return true;
    return static_cast<uint32_t>(now_ms - state.last_post_ms) >= refresh_ms;
}

void fleet_record_deferred_post(FleetDeferredState& state, const char* target_id,
                                const char* reason, uint32_t now_ms) {
    snprintf(state.target_id, sizeof(state.target_id), "%s", target_id ? target_id : "");
    snprintf(state.reason, sizeof(state.reason), "%s", reason ? reason : "");
    state.last_post_ms = now_ms;
    state.recorded = state.target_id[0] != '\0' && state.reason[0] != '\0';
}

void fleet_reset_deferred_state(FleetDeferredState& state) {
    state.target_id[0] = '\0';
    state.reason[0] = '\0';
    state.last_post_ms = 0;
    state.recorded = false;
}

FleetBootOutcome fleet_boot_outcome(bool target_version_running, bool image_valid,
                                    bool verification_pending, bool rollback_detected,
                                    bool pending_record_from_boot, bool install_authorized) {
    if (target_version_running)
        return image_valid && !verification_pending ? FLEET_BOOT_VALIDATED : FLEET_BOOT_WAIT;
    if (rollback_detected) return FLEET_BOOT_ROLLED_BACK;
    if (!pending_record_from_boot) return FLEET_BOOT_WAIT;
    return install_authorized ? FLEET_BOOT_INTERRUPTED : FLEET_BOOT_DEFERRED;
}

uint32_t fleet_checkin_seconds(uint32_t requested) {
    if (requested < 270) return 270;
    return requested > 330 ? 330 : requested;
}

bool fleet_authorization_valid(uint32_t now, uint32_t expires_at, bool clock_available,
                               bool install_enabled, bool inside_window) {
    return clock_available && expires_at > now && install_enabled && inside_window;
}

bool fleet_preflight_error_is_retryable(const char* error, bool install_authorized) {
    if (install_authorized || !error) return false;
    const char* retryable[] = {"wifi_unavailable", "time_unavailable", "https_begin_failed",
        "manifest_transport_failed", "manifest_read_failed", "heap_low", "task_create_failed"};
    for (const char* value : retryable) if (strcmp(error, value) == 0) return true;
    if (strncmp(error, "manifest_http_", 14) != 0 || strlen(error) != 17) return false;
    const char* status = error + 14;
    return strcmp(status, "408") == 0 || strcmp(status, "425") == 0 ||
           strcmp(status, "429") == 0 ||
           (status[0] == '5' && status[1] >= '0' && status[1] <= '9' &&
            status[2] >= '0' && status[2] <= '9');
}

const char* fleet_local_install_block(bool manual, bool automatic_enabled, bool inside_window) {
    if (manual) return nullptr;
    if (!automatic_enabled) return "auto_update_disabled";
    return inside_window ? nullptr : "outside_maintenance_window";
}
