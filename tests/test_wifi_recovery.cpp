#include "wifi_recovery_policy.h"
#include <cassert>
#include <cstdio>

static WifiRecoveryInputs baseOutage() {
    WifiRecoveryInputs in = {};
    in.has_saved_wifi = true;
    in.retry_due = true;
    return in;
}

int main() {
    // 1. Unconfigured clocks never stack-reset or recovery-reboot.
    {
        WifiRecoveryInputs in = {};
        in.has_saved_wifi = false;
        in.failed_attempts = 6;
        in.outage_elapsed_ms = WIFI_RECOVERY_REBOOT_AFTER_MS * 2;
        in.retry_due = true;
        assert(wifi_recovery_reboot_blocked(in));
        assert(!wifi_recovery_stack_reset_allowed(in));
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::None);
    }

    // 2. Clean Wi-Fi stack reset triggers on every 3rd failed reconnect attempt.
    {
        auto in = baseOutage();
        in.failed_attempts = 0;
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::NormalRetry);
        in.failed_attempts = 1;
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::NormalRetry);
        in.failed_attempts = 2;
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::NormalRetry);
        in.failed_attempts = 3;
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::StackReset);
        in.failed_attempts = 4;
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::NormalRetry);
        in.failed_attempts = 5;
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::NormalRetry);
        in.failed_attempts = 6;
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::StackReset);
    }

    // 3. Not due yet -> None (until 15-minute reboot threshold arrives).
    {
        auto in = baseOutage();
        in.retry_due = false;
        in.failed_attempts = 3;
        in.outage_elapsed_ms = WIFI_RECOVERY_REBOOT_AFTER_MS - 1;
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::None);
        in.outage_elapsed_ms = WIFI_RECOVERY_REBOOT_AFTER_MS;
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::Reboot);
    }

    // 4. Stack reset suppression for every conflicting activity.
    {
        auto in = baseOutage();
        in.failed_attempts = 3;

        in.ap_station_count = 1;
        assert(!wifi_recovery_stack_reset_allowed(in));
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::None);
        in.ap_station_count = 0;

        in.trial_active = true;
        assert(!wifi_recovery_stack_reset_allowed(in));
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::None);
        in.trial_active = false;

        in.ble_connected = true;
        assert(!wifi_recovery_stack_reset_allowed(in));
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::NormalRetry);
        in.ble_connected = false;

        in.ble_active = true;
        assert(!wifi_recovery_stack_reset_allowed(in));
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::NormalRetry);
        in.ble_active = false;

        in.ble_pairing_open = true;
        assert(!wifi_recovery_stack_reset_allowed(in));
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::NormalRetry);
        in.ble_pairing_open = false;

        in.improv_active = true;
        assert(!wifi_recovery_stack_reset_allowed(in));
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::NormalRetry);
        in.improv_active = false;

        in.scan_running = true;
        assert(!wifi_recovery_stack_reset_allowed(in));
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::None);
        in.scan_running = false;

        in.ota_busy = true;
        assert(!wifi_recovery_stack_reset_allowed(in));
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::NormalRetry);
        in.ota_busy = false;

        assert(wifi_recovery_decide(in) == WifiRecoveryAction::StackReset);
    }

    // 5. Recovery reboot threshold & suppression for every interactive/critical blocker.
    {
        auto in = baseOutage();
        in.outage_elapsed_ms = WIFI_RECOVERY_REBOOT_AFTER_MS - 1;
        assert(!wifi_recovery_reboot_blocked(in));
        assert(wifi_recovery_decide(in) != WifiRecoveryAction::Reboot);

        in.outage_elapsed_ms = WIFI_RECOVERY_REBOOT_AFTER_MS;
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::Reboot);

        in.ap_station_count = 1;
        assert(wifi_recovery_reboot_blocked(in));
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::None);
        in.ap_station_count = 0;

        in.trial_active = true;
        assert(wifi_recovery_reboot_blocked(in));
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::None);
        in.trial_active = false;

        in.ota_busy = true;
        assert(wifi_recovery_reboot_blocked(in));
        assert(wifi_recovery_decide(in) != WifiRecoveryAction::Reboot);
        in.ota_busy = false;

        in.ble_connected = true;
        assert(wifi_recovery_reboot_blocked(in));
        assert(wifi_recovery_decide(in) != WifiRecoveryAction::Reboot);
        in.ble_connected = false;

        in.ble_pairing_open = true;
        assert(wifi_recovery_reboot_blocked(in));
        assert(wifi_recovery_decide(in) != WifiRecoveryAction::Reboot);
        in.ble_pairing_open = false;

        in.improv_active = true;
        assert(wifi_recovery_reboot_blocked(in));
        assert(wifi_recovery_decide(in) != WifiRecoveryAction::Reboot);
        in.improv_active = false;

        assert(wifi_recovery_decide(in) == WifiRecoveryAction::Reboot);
    }

    // 6. Anchor-reset simulation: a phone joins SugarClock-Setup near 15 minutes
    // and leaves 30s later; reboot must be deferred for another full 15 minutes.
    {
        uint32_t anchor = 1000;
        uint32_t now = anchor + WIFI_RECOVERY_REBOOT_AFTER_MS - 10000; // 14m50s
        auto in = baseOutage();
        in.retry_due = false;

        // Phone connects at 14m50s and stays until 15m20s.
        in.ap_station_count = 1;
        for (uint32_t t = now; t <= now + 30000; t += 1000) {
            if (wifi_recovery_reboot_blocked(in)) anchor = t;
            in.outage_elapsed_ms = t - anchor;
            assert(wifi_recovery_decide(in) != WifiRecoveryAction::Reboot);
        }

        // Phone disconnects at 15m20s: must NOT reboot immediately.
        in.ap_station_count = 0;
        uint32_t afterLeave = now + 31000;
        in.outage_elapsed_ms = afterLeave - anchor;
        assert(in.outage_elapsed_ms == 1000);
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::None);

        // Full 15 minutes later with no further interaction -> Reboot triggers.
        uint32_t quietEnd = anchor + WIFI_RECOVERY_REBOOT_AFTER_MS;
        in.outage_elapsed_ms = quietEnd - anchor;
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::Reboot);
    }

    // 7. Exponential backoff across consecutive recovery reboots (15 -> 30 -> 60 min cap).
    {
        assert(wifi_recovery_reboot_after_ms(0) == 15UL * 60UL * 1000UL);
        assert(wifi_recovery_reboot_after_ms(1) == 30UL * 60UL * 1000UL);
        assert(wifi_recovery_reboot_after_ms(2) == 60UL * 60UL * 1000UL);
        assert(wifi_recovery_reboot_after_ms(5) == 60UL * 60UL * 1000UL);

        auto in = baseOutage();
        in.retry_due = false;
        in.prior_recovery_reboots = 1;
        in.outage_elapsed_ms = 15UL * 60UL * 1000UL;
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::None);
        in.outage_elapsed_ms = 30UL * 60UL * 1000UL;
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::Reboot);

        in.prior_recovery_reboots = 2;
        in.outage_elapsed_ms = 59UL * 60UL * 1000UL;
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::None);
        in.outage_elapsed_ms = 60UL * 60UL * 1000UL;
        assert(wifi_recovery_decide(in) == WifiRecoveryAction::Reboot);
    }

    puts("Wi-Fi recovery policy checks passed");
    return 0;
}
