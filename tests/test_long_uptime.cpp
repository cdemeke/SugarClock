// Production Dexcom, Fleet and alarm code over weeks of virtual time.
// test_long_uptime.py slices the sources and narrows unsigned long to 32 bits,
// as on the ESP32; the host's 64-bit type would hide every millis() wrap.
#include <Arduino.h>
#include <algorithm>
#include <atomic>
#include <cassert>
#include <climits>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <initializer_list>
#include "config_manager.h"
#include "alarm_pattern.h"
#include "http_client.h"
#include "glucose_freshness.h"
#include "network_schedule.h"
#include "fleet_policy.h"
using std::max;
using std::min;

constexpr uint64_t MINUTE = 60000, DAY = 86400000;
constexpr uint32_t EPOCH = 1900000000;
static uint64_t now_ms = 0;
uint32_t millis() { return uint32_t(now_ms); }
static uint32_t wall_clock() { return EPOCH + uint32_t(now_ms / 1000); }

struct portMUX_TYPE { bool locked; };
#define portMUX_INITIALIZER_UNLOCKED {false}
#define portENTER_CRITICAL(m) do { assert(!(m)->locked); (m)->locked = true; } while (0)
#define portEXIT_CRITICAL(m) do { (m)->locked = false; } while (0)
#define MALLOC_CAP_8BIT 0
constexpr int pdPASS = 1;
static struct { int getFreeHeap() { return 0; } int getMinFreeHeap() { return 0; } } ESP;
static int heap_caps_get_largest_free_block(int) { return 0; }
static int uxTaskGetStackHighWaterMark(void*) { return 0; }
static void vTaskDelete(void*) {}
static int xTaskCreate(void (*worker)(void*), const char*, int, void* arg, int, void*) {
    worker(arg);  // Finishes within one loop pass; the loops see only its flags.
    return pdPASS;
}
static long random(long low, long) { return low; }

static AppConfig cfg{};
AppConfig& config_get() { return cfg; }
AppConfig config_snapshot() { return cfg; }
bool config_has_server() { return true; }
void config_lock() {}
void config_unlock() {}
static bool online = true, answers = true, phone = false, updating = false, clock_set = true;
bool wifi_is_connected() { return online; }
bool wifi_is_ap_mode() { return false; }
uint32_t wifi_connection_generation() { return 1; }
bool time_is_available() { return clock_set; }
bool time_is_network_synced() { return clock_set; }
bool ota_is_busy() { return updating; }
void weather_set_paused(bool) {}
void libre_reset_session() {}
static bool lease = false, window_open = false;
static uint64_t released_ms = 0;
bool ble_is_connected() { return phone; }
bool ble_acquire_network() {
    if (lease || phone) return false;
    return lease = window_open = true;
}
void ble_release_network() { lease = false; released_ms = now_ms; }
bool ble_network_batch_window() { return window_open && !lease && now_ms - released_ms < 1500; }

static int glucose = 120;
static uint64_t sensor_ms = 0;  // when the newest reading was measured
static unsigned readings = 0, checkins = 0;
#define time(x) wall_clock()
#include "http_state.inc"
static bool dexcom_fetch_glucose() {
    if (!answers) { ++failure_count; return false; }
    ++readings;
    sensor_ms = now_ms / (5 * MINUTE) * (5 * MINUTE);
    current_reading.glucose = glucose;
    current_reading.valid = true;
    current_reading.timestamp = EPOCH + uint32_t(sensor_ms / 1000);
    current_reading.received_at_ms = glucose_received_at(current_reading.timestamp,
        last_recorded_timestamp, ever_received, last_success_ms, millis(), true, wall_clock());
    record_reading(glucose, current_reading.timestamp);
    failure_count = 0;
    ever_received = true;
    last_success_ms = current_reading.received_at_ms;
    return true;
}
static bool libre_fetch_glucose() { return false; }
static void generic_fetch() {}
#include "http_loop.inc"
#undef time

#define FAILURE_STALE_COUNT 5
static bool alert_snoozed = false;
static uint32_t alert_snooze_start_ms = 0;
#include "alarm_due.inc"

namespace fleet {
static std::atomic<bool> worker_running{false}, local_request_pending{false}, local_request_failed{false};
static uint32_t next_attempt_ms = 0;
static unsigned failure_count = 0;
static portMUX_TYPE manual_intent_mux = portMUX_INITIALIZER_UNLOCKED;
static FleetManualIntent manual_intent;
static void fleet_worker(void*) {
    ++checkins;
    next_attempt_ms = millis() + 5 * MINUTE;
    http_set_paused(false);
    ble_release_network();
    worker_running = false;
}
#include "fleet_loop.inc"
}

static void run(uint64_t duration, uint64_t step = 1000) {
    for (uint64_t end = now_ms + duration; now_ms < end; now_ms += step) {
        http_loop();
        fleet::fleet_loop();
    }
}
static void start() {
    now_ms = 0;
    online = answers = clock_set = true;
    phone = updating = false;
    http_init();
    fleet::next_attempt_ms = 90000;
    fleet::failure_count = 0;
    run(DAY);
    assert(checkins > 280 && readings > 280);
}

// Block the network for a while, then expect one prompt read and one check-in.
static void outage(double days, bool& switch_, bool blocked, bool glucose_blocked = true) {
    start();
    switch_ = blocked;
    unsigned reads = readings, checks = checkins;
    run(uint64_t(days * DAY), 10000);
    assert(checkins == checks && (readings == reads || !glucose_blocked));
    switch_ = !blocked;
    reads = readings;
    run(2 * MINUTE);
    if (glucose_blocked && readings == reads) { printf("%.1f days: no reading\n", days); exit(1); }
    if (checkins == checks) { printf("%.1f days: no check-in\n", days); exit(1); }
    assert(checkins == checks + 1);   // one visit, not a burst
    run(DAY);
    assert(checkins - checks > 280 && checkins - checks < 295);
}

// The last reading was low, then nothing more arrives for 101 days.
static void old_reading(bool wifi_off) {
    glucose = 50;
    start();
    assert(glucose_alarm_due() == ALARM_URGENT);
    (wifi_off ? online : answers) = false;
    const uint64_t begin = now_ms;
    while (now_ms < begin + 101 * DAY) {
        const uint64_t age = now_ms - sensor_ms;
        // Small steps around both alarm limits and each wrap of the reading's age.
        const uint64_t in_wrap = age % (1ULL << 32);
        run(1000, in_wrap < 60 * MINUTE || in_wrap > (1ULL << 32) - 5 * MINUTE ? 1000 : 60000);
        const uint64_t real = now_ms - sensor_ms;
        const uint32_t shown = http_time_since_last_reading();
        assert(shown == millis() - http_get_reading().received_at_ms);
        if (real < 49 * DAY) assert(shown == real);
        else assert(shown >= 49 * DAY);
        const AlarmKind expected = real >= 30 * MINUTE ? ALARM_TECHNICAL
            : real >= 20 * MINUTE || http_get_failure_count() >= 5 ? ALARM_NONE : ALARM_URGENT;
        assert(glucose_alarm_due() == expected);
    }
    online = answers = true;
    run(6 * MINUTE);
    assert(http_time_since_last_reading() == now_ms - sensor_ms);
    assert(glucose_alarm_due() == ALARM_URGENT);
    glucose = 120;
}

// Holding a deadline must not change any decision that was already correct.
static void held_deadline_decides_the_same() {
    for (uint32_t now : {0U, 1000U, 0x7fffffffU, 0x80000000U, UINT32_MAX})
        for (int64_t late = -int64_t(23 * DAY); late < int64_t(24 * DAY); late += 59999)
            for (int flags = 0; flags < 16; ++flags) {
                const uint32_t target = now - uint32_t(late);
                uint32_t held = target;
                scnet::hold_overdue(now, held);
                assert(late > int64_t(DAY) || held == target);
                assert(scnet::due(now, held) == scnet::due(now, target));
                assert(scnet::management_ready(now, held, flags & 1, flags & 2, flags & 4, flags & 8) ==
                       scnet::management_ready(now, target, flags & 1, flags & 2, flags & 4, flags & 8));
            }
}

int main() {
    setvbuf(stdout, nullptr, _IONBF, 0);
    cfg.glucose_enabled = cfg.alert_enabled = true;
    cfg.data_source = 1; cfg.poll_interval_sec = 60; cfg.stale_timeout_min = 20;
    cfg.thresh_urgent_low = 55; cfg.alert_low = 70; cfg.alert_high = 250;

    held_deadline_decides_the_same();
    for (double days : {24.8, 25., 30., 40., 49.8, 60.}) outage(days, online, false);
    // The other reasons a due visit cannot start.
    outage(30, phone, true);
    outage(30, updating, true, false);
    outage(30, clock_set, false, false);
    old_reading(true);
    old_reading(false);
}
