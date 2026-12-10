#pragma once

// Pure lifecycle policy for on-demand and bond-aware Bluetooth management.
// Keeps the BT controller off on configured clocks with no bonded phones,
// suspends BLE on bonded clocks while saved Wi-Fi is disconnected, and wakes
// BLE immediately for an owner-initiated pairing window.

enum class BleBootMode {
    StartActive,    // Unconfigured clock, pending bond reset, or bonded clock with Wi-Fi up
    StandbyDormant, // Wi-Fi configured, 0 bonds: keep BT controller off until pairing window opens
    WaitForWifi     // Wi-Fi configured, >=1 bond, Wi-Fi not yet up: defer BT start until Wi-Fi connects
};

inline BleBootMode ble_boot_mode(bool has_wifi, bool has_bonds,
                                 bool bond_reset_pending, bool wifi_connected) {
    if (bond_reset_pending || !has_wifi) return BleBootMode::StartActive;
    if (!has_bonds) return BleBootMode::StandbyDormant;
    return wifi_connected ? BleBootMode::StartActive : BleBootMode::WaitForWifi;
}

enum class BleActiveAction {
    StayActive,     // Keep NimBLE running
    EnterDormant,   // Tear down NimBLE and enter dormant standby (configured, 0 bonds)
    SuspendForWifi  // Tear down NimBLE and wait in suspended state until Wi-Fi reconnects
};

inline BleActiveAction ble_active_action(bool has_wifi, bool has_bonds, bool wifi_connected,
                                         bool connected, bool pairing_open, bool pairing_admitted,
                                         bool transfer_active, bool network_leased) {
    if (!has_wifi || connected || pairing_open || pairing_admitted || transfer_active || network_leased) {
        return BleActiveAction::StayActive;
    }
    if (!has_bonds) return BleActiveAction::EnterDormant;
    if (!wifi_connected) return BleActiveAction::SuspendForWifi;
    return BleActiveAction::StayActive;
}

enum class BleInactiveAction {
    StayInactive,   // Keep BT controller off
    StartBle,       // Initialize and start NimBLE
    EnterDormant    // Transition suspended -> dormant without starting NimBLE
};

inline BleInactiveAction ble_inactive_action(bool suspended, bool dormant,
                                             bool has_wifi, bool has_bonds, bool wifi_connected,
                                             bool pairing_open, bool ota_busy, bool network_leased,
                                             bool resume_cooldown_ready) {
    if (!suspended && !dormant) return BleInactiveAction::StayInactive;
    if (ota_busy || network_leased) return BleInactiveAction::StayInactive;

    const bool needed = !has_wifi || pairing_open || (has_bonds && wifi_connected);
    if (!needed) {
        if (suspended && has_wifi && !has_bonds) return BleInactiveAction::EnterDormant;
        return BleInactiveAction::StayInactive;
    }
    if (!resume_cooldown_ready) return BleInactiveAction::StayInactive;
    return BleInactiveAction::StartBle;
}
