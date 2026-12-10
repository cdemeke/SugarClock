#pragma once
void ble_init();
void ble_loop();
void ble_pairing_window();
void ble_identify();
void ble_render();
bool ble_is_connected();
bool ble_is_active();
bool ble_is_pairing_open();

void ble_suspend_for_ota();

// Called by main-loop schedulers; release may run on the network worker.
bool ble_acquire_network();
void ble_release_network();
bool ble_network_is_busy();
// Main-loop only: reuse an existing pause before Bluetooth resumes.
bool ble_network_batch_window();
