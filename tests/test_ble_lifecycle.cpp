#include "ble_lifecycle_policy.h"
#include <atomic>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <string>

#ifndef SUGARCLOCK_BLE_COEXIST_TEST
#define SUGARCLOCK_BLE_COEXIST_TEST 0
#endif

struct Logger {
 template<typename... T> void printf(const char*, T...) {}
 void println(const char*) {}
} Serial;

struct FakeAdv {
 bool advertising = false;
 bool isAdvertising() const { return advertising; }
};
struct FakeTx {
 std::string value;
 const std::string& getValue() const { return value; }
 void setValue(const char* v) { value = v; }
};

static FakeAdv fakeAdv;
static FakeTx fakeTx;
static FakeTx* tx = &fakeTx;
static int bondCount = 0;
static unsigned getNumBondsCalls = 0;

struct NimBLEDevice {
 static int getNumBonds() { ++getNumBondsCalls; return bondCount; }
 static FakeAdv* getAdvertising() { return &fakeAdv; }
 static void startAdvertising() { fakeAdv.advertising = true; }
 static void stopAdvertising() { fakeAdv.advertising = false; }
};

static uint32_t nowMs = 10000;
static uint32_t millis() { return nowMs; }

static bool hasWifi = true;
static bool wifiConnected = true;
static bool otaBusy = false;
static bool phoneConnected = false;
static bool startShouldFail = false;

static bool enabled = false, suspended = false, dormant = false;
static bool queued = false, working = false, responsePending = false;
static std::atomic<bool> hasBonds{false}, networkLease{false}, admittedPairing{false}, secure{false};
static std::atomic<uint32_t> windowUntil{0}, connectedAt{0}, lastActivity{0}, networkReleasedAt{0};
static uint32_t startRetryAt = 0, lastBondCheckMs = 0;
static void* mutex = nullptr;
struct Guard { ~Guard() {} };
static struct { unsigned used = 0; } receiver;

static unsigned startCalls = 0, stopDormantCalls = 0, stopSuspendCalls = 0, disconnectCalls = 0;
static unsigned sleepSyncCalls = 0;
static bool lastSleepSync = false;

static bool config_has_wifi() { return hasWifi; }
static bool wifi_is_connected() { return wifiConnected; }
static bool ota_is_busy() { return otaBusy; }
static bool ble_is_connected() { return phoneConnected; }
static bool windowOpen() {
 uint32_t end = windowUntil.load();
 if (!end) return false;
 if (int32_t(end - millis()) > 0) return true;
 windowUntil.compare_exchange_strong(end, 0);
 return false;
}
static void ble_pairing_window() {
 if (enabled || suspended || dormant) {
  uint32_t end = millis() + 120000;
  windowUntil = end ? end : 1;
 }
}
static void disconnect() { ++disconnectCalls; phoneConnected = false; }
static bool wifi_sync_sleep(bool bleActive) { ++sleepSyncCalls; lastSleepSync = bleActive; return true; }

static bool ble_start() {
 ++startCalls;
 if (!wifi_sync_sleep(true)) return false;
 if (startShouldFail) { wifi_sync_sleep(false); return false; }
 enabled = true;
 suspended = false;
 dormant = false;
 hasBonds = bondCount > 0;
 lastBondCheckMs = nowMs ? nowMs : 1;
 fakeAdv.advertising = true;
 return true;
}

static bool ble_stop(bool toSuspended) {
 if (!enabled) return true;
 enabled = false;
 suspended = toSuspended;
 dormant = !toSuspended;
 lastBondCheckMs = 0;
 fakeAdv.advertising = false;
 if (toSuspended) ++stopSuspendCalls;
 else ++stopDormantCalls;
 wifi_sync_sleep(false);
 return true;
}

#include "ble_loop_lifecycle.inc"

static void resetState() {
 nowMs = 10000;
 hasWifi = true;
 wifiConnected = true;
 otaBusy = false;
 phoneConnected = false;
 startShouldFail = false;
 bondCount = 0;
 enabled = false;
 suspended = false;
 dormant = false;
 queued = working = responsePending = false;
 receiver.used = 0;
 hasBonds = false;
 networkLease = false;
 admittedPairing = false;
 secure = false;
 windowUntil = 0;
 connectedAt = 0;
 lastActivity = 0;
 networkReleasedAt = 0;
 startRetryAt = 0;
 lastBondCheckMs = 0;
 getNumBondsCalls = 0;
 startCalls = stopDormantCalls = stopSuspendCalls = disconnectCalls = 0;
 sleepSyncCalls = 0;
 lastSleepSync = false;
 fakeAdv.advertising = false;
 fakeTx.value.clear();
}

int main() {
 // 1. Pure boot policy checks.
 assert(ble_boot_mode(false, false, false, false) == BleBootMode::StartActive);
 assert(ble_boot_mode(true, false, true, true) == BleBootMode::StartActive);
 assert(ble_boot_mode(true, false, false, true) == BleBootMode::StandbyDormant);
 assert(ble_boot_mode(true, false, false, false) == BleBootMode::StandbyDormant);
 assert(ble_boot_mode(true, true, false, true) == BleBootMode::StartActive);
 assert(ble_boot_mode(true, true, false, false) == BleBootMode::WaitForWifi);

 // 2. Configured 0-bond clock in dormant standby: never wakes during normal loop or network leases.
 resetState();
 dormant = true;
 ble_loop();
 assert(!enabled && !suspended && dormant && startCalls == 0);
 networkLease = true;
 ble_loop();
 networkLease = false;
 networkReleasedAt = nowMs;
 nowMs += 5000;
 ble_loop();
 assert(!enabled && !suspended && dormant && startCalls == 0);

 // 3. On-demand 3s pairing hold wakes dormant BLE immediately (even without waiting 1500ms).
 ble_pairing_window();
 assert(windowOpen());
 ble_loop();
 assert(enabled && !dormant && !suspended && startCalls == 1 && lastSleepSync);

 // While window is open (even with 0 bonds), BLE stays active.
 nowMs += 60000;
 ble_loop();
 assert(enabled && !dormant && stopDormantCalls == 0);

 // Once the 120s pairing window expires with 0 bonds and no phone, BLE returns to dormant.
 nowMs += 61000;
 assert(!windowOpen());
 ble_loop();
 assert(!enabled && dormant && !suspended && stopDormantCalls == 1 && !lastSleepSync);

 // 4. On-demand wake respects network lease / OTA, then wakes once clear.
 ble_pairing_window();
 networkLease = true;
 ble_loop();
 assert(!enabled && dormant && startCalls == 1);
 networkLease = false;
 ble_loop();
 assert(enabled && !dormant && startCalls == 2);

 // Failed start backs off 1500ms without losing dormant state.
 resetState();
 dormant = true;
 startShouldFail = true;
 ble_pairing_window();
 ble_loop();
 assert(!enabled && dormant && startCalls == 1);
 nowMs += 1000;
 ble_loop();
 assert(startCalls == 1); // Still in retry backoff.
 nowMs += 500;
 startShouldFail = false;
 ble_loop();
 assert(enabled && !dormant && startCalls == 2);

 // 5. Suspended 0-bond clock whose pairing window expired during a network pause
 // settles straight into dormant without waking NimBLE.
 resetState();
 suspended = true;
 hasWifi = true;
 hasBonds = false;
 networkReleasedAt = nowMs;
 nowMs += 2000;
 ble_loop();
 assert(!enabled && !suspended && dormant && startCalls == 0 && !lastSleepSync);

 // 6. Unconfigured clock stays active and keeps reopening pairing window.
 resetState();
 hasWifi = false;
 wifiConnected = false;
 enabled = true;
 ble_loop();
 assert(enabled && windowOpen() && stopDormantCalls == 0 && stopSuspendCalls == 0);

 // 7. Bonded clock suspends when Wi-Fi drops (if idle and window closed),
 // and resumes automatically when Wi-Fi reconnects.
 resetState();
 hasWifi = true;
 wifiConnected = true;
 bondCount = 1;
 hasBonds = true;
 enabled = true;
 ble_loop();
 assert(enabled && stopSuspendCalls == 0);

 // Wi-Fi drops while a phone is connected -> stay active so phone can reconfigure Wi-Fi.
 wifiConnected = false;
 phoneConnected = true;
 secure = true;
 connectedAt = nowMs;
 lastActivity = nowMs;
 ble_loop();
 assert(enabled && stopSuspendCalls == 0);

 // Phone disconnects while Wi-Fi is still down -> suspend BLE to free radio/heap.
 phoneConnected = false;
 secure = false;
 ble_loop();
 assert(!enabled && suspended && !dormant && stopSuspendCalls == 1 && !lastSleepSync);

 // While Wi-Fi stays down and no pairing window is open, BLE stays suspended.
 nowMs += 5000;
 ble_loop();
 assert(!enabled && suspended && startCalls == 0);

 // Owner holds middle button 3s during Wi-Fi outage -> BLE wakes immediately!
 ble_pairing_window();
 ble_loop();
 assert(enabled && !suspended && startCalls == 1 && lastSleepSync);

 // If window expires and Wi-Fi is still down, BLE suspends again.
 nowMs += 121000;
 ble_loop();
 assert(!enabled && suspended && stopSuspendCalls == 2 && !lastSleepSync);

 // Wi-Fi reconnects -> bonded clock resumes BLE cleanly.
 wifiConnected = true;
 ble_loop();
 assert(enabled && !suspended && startCalls == 2 && lastSleepSync);

 // 8. Expired windowUntil and startRetryAt clear to 0 so 24.85-day millis() wraparound
 // can never re-open pairing or suppress on-demand wake.
 resetState();
 dormant = true;
 ble_pairing_window();
 nowMs += 121000;
 assert(!windowOpen());
 assert(windowUntil.load() == 0);
 nowMs += 0x80000000u; // Jump 24.85 days forward.
 assert(!windowOpen());
 ble_loop();
 assert(!enabled && dormant && startCalls == 0);

 // Failed start in suspended state uses startRetryAt without falsely setting networkReleasedAt.
 resetState();
 suspended = true;
 hasWifi = true;
 bondCount = 1;
 hasBonds = true;
 wifiConnected = true;
 startShouldFail = true;
 ble_loop();
 assert(!enabled && suspended && startCalls == 1);
 assert(networkReleasedAt.load() == 0);
 assert(startRetryAt != 0);
 nowMs += 1500;
 startShouldFail = false;
 ble_loop();
 assert(enabled && !suspended && startCalls == 2 && startRetryAt == 0);

 // Bond count polling is rate-limited to once per second while active.
 unsigned callsBefore = getNumBondsCalls;
 ble_loop();
 ble_loop();
 assert(getNumBondsCalls == callsBefore);
 nowMs += 1000;
 ble_loop();
 assert(getNumBondsCalls == callsBefore + 1);

 puts("BLE lifecycle policy and actual ble_loop transitions passed");
 return 0;
}
