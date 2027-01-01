#ifndef FLEET_MANAGER_H
#define FLEET_MANAGER_H

#include <stdint.h>

// RAM-only operational diagnostics for /api/debug (contains no secrets).
struct FleetDiagnostics {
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
    int32_t last_failure_age_sec = -1;
    int32_t last_success_age_sec = -1;
    uint32_t max_gap_sec = 0;
    int32_t next_attempt_in_sec = -1;
};

// Initializes the persistent device identity and background fleet client.
// The identity lives in the dedicated "sugarfleet" NVS namespace and survives
// ordinary firmware uploads and OTA updates.
void fleet_init();

// Non-blocking scheduler. Network work runs on a low-priority FreeRTOS task.
void fleet_loop();

// Public local identifier only; never expose the device credential.
const char* fleet_installation_id();
// True once the fleet service has accepted this installation's credential.
bool fleet_is_registered();
FleetDiagnostics fleet_diagnostics();
bool fleet_request_check();
bool fleet_update_authorization_current();
bool fleet_request_manual_install();
// True from an accepted local check/install request until its fleet visit ends.
bool fleet_request_pending();
// True when the last explicit request's fleet visit did not complete. Set
// before fleet_request_pending() clears; reset by the next accepted request.
bool fleet_request_failed();
bool fleet_record_update_outcome(bool deferred, const char* error);

// Called by the OTA worker after validation, immediately before flashing.
bool fleet_authorize_update(const char* manifest_url, const char* version,
                            const char* release_channel, const char* sha256);

#endif
