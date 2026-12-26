// Reuse the production engine with the same fake readings and peripherals.
#define main low_glucose_test_main
#include "test_low_glucose.cpp"
#undef main
#include <algorithm>

static bool configured = true, ble = false, updating = false, sound = false;
static unsigned watchdog_resets, pin_reads, waits, service_us, frame_us;
constexpr uint64_t replay_start_us = 200000000;
static uint64_t us;
static unsigned long previous_render;
static unsigned saves, tap_ms;
static bool slow_log;

struct FakeSerial : TestSerial {
    int pending = 0;
    int available() { return pending; }
    int read() { --pending; return 0; }
    void write(const uint8_t*, size_t) {}
    template<typename... Args> void printf(const char*, Args...) {
        if (slow_log) ++now_ms;
    }
} serial;
#define Serial serial
#define config_has_wifi() configured
bool wifi_trial_start(const WifiTrialParams&) { return true; }
#include "../src/improv_serial.cpp"
#undef config_has_wifi

#define INPUT_PULLUP 0
#define LOW 0
void pinMode(int, int) {}
int digitalRead(int pin) {
    ++pin_reads;
    // One 75 ms middle tap starting during the second LED transfer.
    return !(pin == PIN_BUTTON_MIDDLE && us >= replay_start_us + 100125 && us < replay_start_us + 175125);
}
#include "../src/buttons.cpp"

constexpr int configTICK_RATE_HZ = 1000;
void esp_task_wdt_reset() { ++watchdog_resets; }
void vTaskDelay(unsigned ticks) { assert(ticks == 1); ++waits; }
void config_lock() {}
void config_unlock() {}
bool config_save() { ++saves; tap_ms = now_ms - replay_start_us / 1000; return true; }
void wifi_loop() {}
void ble_loop() {}
void netcheck_loop() {}
bool http_is_fetching() { return false; }
bool ble_network_is_busy() { return false; }
bool ota_is_busy() { return updating; }
bool ble_is_connected() { return ble; }
void webserver_start() {}
void http_loop() {}
void weather_loop() {}
// Also support the combined firmware's deferred network work.
void weather_loop(bool) {}
void netcheck_while_busy() {}
void time_loop() {}
void ble_pairing_window() {}
void sensors_loop() {}
void buzzer_loop() {}
bool buzzer_is_active() { return sound || buzzer_alarm != ALARM_NONE; }
void timer_loop() {}
void notify_loop() {}
void sysmon_loop() {}
void countdown_loop() {}
void display_begin_frame() {}
void display_end_frame() {}
void ota_loop() {}
void ble_render() {}
// Charge service time before the final scheduling decision. Constrain the
// timer to 32 bits even when the host's unsigned long is wider.
void fleet_loop() {
    us += service_us + (previous_render != last_render_ms ? frame_us : 0);
    now_ms = uint32_t(us / 1000);
}
struct { int getFreeHeap() { return 0; } int getMinFreeHeap() { return 0; } } ESP;
#define MALLOC_CAP_8BIT 0
int heap_caps_get_largest_free_block(int) { return 0; }
#include "main_loop.inc"

static bool pass() {
    now_ms = uint32_t(us / 1000);
    previous_render = last_render_ms;
    waits = 0;
    loop();
    assert(waits <= 1);
    return waits != 0;
}

// Ten virtual seconds. Ignore wait requests for the unpaced comparison.
// RTOS ticks can have a different phase from Arduino's millis().
static unsigned replay(bool paced, unsigned cost, unsigned led, unsigned phase) {
    service_us = cost;
    frame_us = led;
    us = replay_start_us;
    last_diag_ms = last_render_ms = us / 1000;
    watchdog_resets = pin_reads = saves = 0;
    unsigned frames = 0, passes = 0;
    while (us < replay_start_us + 10000000) {
        ++passes;
        const bool wait = pass();
        if (last_render_ms != previous_render) {
            ++frames;
            const auto gap = last_render_ms - previous_render;
            assert(gap >= 50 && gap <= 51);
            if (led >= 1000) assert(!wait);
        }
        if (cost >= 1000) assert(!wait);
        if (paced && wait) us += 1000 - (us - phase) % 1000;
    }
    assert(watchdog_resets == passes && pin_reads == 5 * passes + 2);
    // Release + 50 ms debounce + 350 ms double-click window.
    assert(saves == 1 && tap_ms >= 575 && tap_ms <= 585);
    assert(frames == 199);
    return passes;
}

int main() {
    cfg.thresh_urgent_low = 70;
    cfg.stale_timeout_min = 20;
    reading.valid = true;
    reading.glucose = 115;
    reading.force_mode = -1;
    buttons_init();
    engine_init();

    // USB listening covers boot and OTA validation, even between packets.
    us = 15000000;
    assert(!pass());
    us = 120000000;
    serial.pending = 128;
    assert(!pass() && !serial.pending);
    us += 1000;
    assert(pass());
    for (bool* busy : {&ble, &updating, &sound, &active}) {
        *busy = true;
        assert(!pass());
        *busy = false;
    }
    configured = false;
    assert(!pass());
    configured = true;
    last_diag_ms = 0;
    slow_log = true;
    assert(!pass());
    slow_log = false;

    // An urgent alarm selected after buzzer_loop must not wait another tick.
    cfg.alert_enabled = true;
    reading.glucose = 55;
    us += 50000;
    assert(!pass() && buzzer_alarm == ALARM_URGENT);
    cfg.alert_enabled = false;
    reading.glucose = 115;
    us += 50000;
    assert(pass());
    service_us = 75;
    us = (uint64_t(UINT32_MAX) + 1) * 1000 - 25;
    assert(!pass() && now_ms == 0);
    assert(!pass());  // existing Improv window reopens on wrap

    assert(replay(false, 75, 0, 0) == 133334);
    assert(replay(true, 75, 0, 0) == 10000);
    const unsigned slow = replay(false, 1100, 0, 0);
    assert(replay(true, 1100, 0, 0) == slow);
    // 256 LEDs at 30 us each. Sweep the tick phase in 5 us steps.
    for (unsigned cost : {75, 200, 500, 1100}) {
        const unsigned baseline = replay(false, cost, 7680, 0);
        unsigned fewest = UINT32_MAX, most = 0;
        for (unsigned phase = 0; phase < 1000; phase += 5) {
            const unsigned passes = replay(true, cost, 7680, phase);
            fewest = std::min(fewest, passes);
            most = std::max(most, passes);
        }
        printf("%u us service + LED transfers, 199 frames, %u unpaced vs %u-%u paced passes\n",
               cost, baseline, fewest, most);
        if (cost < 1000) assert(most < baseline);
        else assert(fewest == baseline && most == baseline);
    }
}
