#pragma once
void ble_init();
void ble_loop();
void ble_pairing_window();
void ble_identify();
void ble_render();
bool ble_is_connected();

void ble_suspend_for_ota();

// Called by main-loop schedulers; release may run on the network worker.
bool ble_acquire_network();
void ble_release_network();
// Main-loop only: a caller refused the network is not going to keep asking, so
// its wait must not count towards overriding a busy phone later.
void ble_cancel_network_wait();
// Main-loop only: some caller has asked for the network and not had it yet.
bool ble_network_is_waiting();
bool ble_network_is_busy();
// Main-loop only: reuse an existing pause before Bluetooth resumes.
bool ble_network_batch_window();
