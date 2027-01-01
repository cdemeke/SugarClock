#pragma once
#include <stdint.h>

// Self-healing Wi-Fi recovery policy for clocks with saved Wi-Fi credentials.
// Periodically resets a wedged Wi-Fi driver and performs a last-resort bounded
// reboot after a prolonged unattended outage, while deferring resets while a
// manually opened setup portal or BLE setup session is active.

constexpr uint32_t WIFI_STACK_RESET_EVERY_ATTEMPTS = 3;
constexpr uint32_t WIFI_STACK_RESET_WAIT_MS = 500;
constexpr uint32_t WIFI_RECOVERY_REBOOT_AFTER_MS = 15UL * 60UL * 1000UL; // 15 minutes initial
constexpr uint32_t WIFI_RECOVERY_REBOOT_MAX_MS = 60UL * 60UL * 1000UL;   // 60 minutes cap

inline uint32_t wifi_recovery_reboot_after_ms(uint32_t prior_recovery_reboots) {
    if (prior_recovery_reboots == 0) return WIFI_RECOVERY_REBOOT_AFTER_MS;
    if (prior_recovery_reboots == 1) return WIFI_RECOVERY_REBOOT_AFTER_MS * 2UL;
    return WIFI_RECOVERY_REBOOT_MAX_MS;
}

enum class WifiRecoveryAction {
    None,
    NormalRetry,
    StackReset,
    Reboot
};

struct WifiRecoveryInputs {
    bool has_saved_wifi = false;
    bool trial_active = false;
    bool scan_running = false;
    bool ble_active = false;
    bool ble_connected = false;
    bool ble_pairing_open = false;
    bool ota_busy = false;
    bool improv_active = false;
    int ap_station_count = 0;
    uint32_t failed_attempts = 0;
    uint32_t prior_recovery_reboots = 0;
    uint32_t outage_elapsed_ms = 0;
    bool retry_due = false;
};

// Interactive or critical activity blocks recovery reboot and resets the
// outage timer anchor so a reboot never triggers the instant a user finishes.
inline bool wifi_recovery_reboot_blocked(const WifiRecoveryInputs& in) {
    return !in.has_saved_wifi ||
           in.ap_station_count > 0 ||
           in.trial_active ||
           in.ota_busy ||
           in.ble_connected ||
           in.ble_pairing_open ||
           in.improv_active;
}

// Clean Wi-Fi stack reset (SoftAP down -> WIFI_OFF -> 500ms -> WIFI_STA) is
// allowed only when no user or active radio task is using the portal, BLE, or Improv.
inline bool wifi_recovery_stack_reset_allowed(const WifiRecoveryInputs& in) {
    return in.has_saved_wifi &&
           in.ap_station_count == 0 &&
           !in.trial_active &&
           !in.scan_running &&
           !in.ble_active &&
           !in.ble_connected &&
           !in.ble_pairing_open &&
           !in.improv_active &&
           !in.ota_busy;
}

// Choose the next recovery action while saved Wi-Fi is disconnected.
inline WifiRecoveryAction wifi_recovery_decide(const WifiRecoveryInputs& in) {
    if (!in.has_saved_wifi) return WifiRecoveryAction::None;

    if (!wifi_recovery_reboot_blocked(in) &&
        in.outage_elapsed_ms >= wifi_recovery_reboot_after_ms(in.prior_recovery_reboots)) {
        return WifiRecoveryAction::Reboot;
    }

    if (in.ap_station_count > 0 || in.trial_active || in.scan_running || !in.retry_due) {
        return WifiRecoveryAction::None;
    }

    if (wifi_recovery_stack_reset_allowed(in) &&
        in.failed_attempts > 0 &&
        (in.failed_attempts % WIFI_STACK_RESET_EVERY_ATTEMPTS) == 0) {
        return WifiRecoveryAction::StackReset;
    }

    return WifiRecoveryAction::NormalRetry;
}
