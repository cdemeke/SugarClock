#ifndef FLEET_POLICY_H
#define FLEET_POLICY_H

#include <stdint.h>

// A failed management endpoint gets two bounded retries, then the circuit opens
// for an hour. Core clock traffic is not paused while the circuit is open.
uint32_t fleet_retry_delay_ms(unsigned consecutive_failures);
uint32_t fleet_retry_delay_for_status_ms(unsigned consecutive_failures, int http_status,
                                         const char* error_code = nullptr);
uint32_t fleet_retry_delay_jittered_ms(uint32_t base_delay_ms, uint32_t random_value);
uint32_t fleet_checkin_jitter_ms(uint32_t interval_seconds, uint32_t random_value);
bool fleet_circuit_is_open(unsigned consecutive_failures);

// Deterministic per-device stagger inside a maintenance window: returns an
// offset in 0 .. min(window_duration_minutes - 10, 50) via FNV-1a hash of
// installation_id + target_id. All-day windows (>=1440m) return 0 so they
// install promptly as before.
uint16_t fleet_maintenance_stagger_minutes(const char* installation_id,
                                           const char* target_id,
                                           uint16_t window_duration_minutes);

// Suppress duplicate deferred-update POSTs in RAM unless target_id or reason
// changes, or the 6-hour periodic refresh elapses.
static const uint32_t FLEET_DEFERRED_REFRESH_MS = 6UL * 60UL * 60UL * 1000UL;
struct FleetDeferredState {
    char target_id[37];
    char reason[32];
    uint32_t last_post_ms;
    bool recorded;
};
bool fleet_should_post_deferred(const FleetDeferredState& state, const char* target_id,
                                const char* reason, uint32_t now_ms,
                                uint32_t refresh_ms = FLEET_DEFERRED_REFRESH_MS);
void fleet_record_deferred_post(FleetDeferredState& state, const char* target_id,
                                const char* reason, uint32_t now_ms);
void fleet_reset_deferred_state(FleetDeferredState& state);

// A contact on the target version is never enough to acknowledge an update.
enum FleetBootOutcome { FLEET_BOOT_WAIT, FLEET_BOOT_VALIDATED,
                        FLEET_BOOT_ROLLED_BACK, FLEET_BOOT_INTERRUPTED, FLEET_BOOT_DEFERRED };
FleetBootOutcome fleet_boot_outcome(bool target_version_running, bool image_valid,
                                    bool verification_pending, bool rollback_detected,
                                    bool pending_record_from_boot, bool install_authorized = true);
uint32_t fleet_checkin_seconds(uint32_t requested);
bool fleet_authorization_valid(uint32_t now, uint32_t expires_at, bool clock_available,
                               bool install_enabled, bool inside_window);

// Only known transient errors may retry before authorization; trust failures stay final.
bool fleet_preflight_error_is_retryable(const char* error, bool install_authorized);
const char* fleet_local_install_block(bool manual, bool automatic_enabled, bool inside_window);

// Local button intent is RAM-only, expires while waiting, and is consumed once.
class FleetManualIntent {
public:
    void request(uint32_t now) { requested_at_ = now; pending_ = true; }
    bool fresh(uint32_t now) const {
        return pending_ && static_cast<uint32_t>(now - requested_at_) < 60000UL;
    }
    bool consume(uint32_t now) {
        bool was_fresh = fresh(now);
        pending_ = false;
        return was_fresh;
    }
private:
    bool pending_ = false;
    uint32_t requested_at_ = 0;
};

#endif
