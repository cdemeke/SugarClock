// Use the display engine's host peripherals with the real System Monitor.
#define TEST_SYSMON
#define main low_glucose_main
#include "test_low_glucose.cpp"
#undef main
#include <thread>

static void start_clock() {
    cfg = {};
    cfg.default_mode = 1;
    cfg.brightness = 40;
    cfg.time_display_enabled = cfg.sysmon_enabled = true;
    sysmon_init();
    engine_init();
    tick(5050); // Align with a periodic rebuild, then finish the boot fade.
    for (int i = 0; i < 101; ++i) tick();
    assert(toggle_count == 1 && engine_get_state() == STATE_TIME_DISPLAY);
}

static void check_arrival(int phase, int refresh) {
    start_clock();
    for (int t = 50; t < phase; t += 50) tick();
    now_ms += 50;
    sysmon_push("CPU", 50, 100);
    assert(toggle_count == 1);
    engine_loop();
    assert(toggle_count == 2 && user_mode == STATE_TIME_DISPLAY);

    // Next is processed before rendering the frame 500 ms after arrival.
    // Expiry must still fall on the original 5050 ms grid, including when a
    // new push comes just after the 30 s freshness boundary.
    bool removed = false;
    for (int age = 50; age <= 35500; age += 50) {
        now_ms += 50;
        if (age == 500) assert(engine_toggle_mode());
        if (age == refresh) sysmon_push("CPU", 55, 100);
        engine_loop();
        if (age == 2000) {
            assert(engine_get_state() == STATE_SYSMON_DISPLAY && frame_level && brightness);
        }
        const bool fresh = age < 30000 || (refresh && age >= refresh);
        assert(sysmon_has_data() == fresh);
        if (!fresh && (phase + age) % 5050 == 0) removed = true;
        assert(toggle_count == (removed && !fresh ? 1 : 2));
        if (age >= 500) assert(user_mode == (removed ? STATE_TIME_DISPLAY : STATE_SYSMON_DISPLAY));
    }
    if (!refresh) {
        assert(removed);
        sysmon_push("CPU", 60, 100);
        tick();
        assert(toggle_count == 2 && user_mode == STATE_TIME_DISPLAY);
    }
}

static void check_frame_boundary() {
    for (int offset = 0; offset < 50; ++offset) {
        start_clock();
        tick(offset);
        sysmon_push("CPU", 50, 100);
        tick(49 - offset);
        assert(toggle_count == 1);
        tick(1);
        assert(toggle_count == 2 && user_mode == STATE_TIME_DISPLAY);
    }
}

static void check_order() {
    start_clock();
    cfg.stopwatch_enabled = cfg.countdown_enabled = true;
    engine_rebuild_toggle_order();
    assert(engine_toggle_mode_prev() && user_mode == STATE_COUNTDOWN_DISPLAY);
    const unsigned long selected = last_cycle_ms;
    for (int i = 0; i < 50; ++i) {
        sysmon_push("CPU", i, 100);
        tick();
        assert(toggle_count == 4 && toggle_index == 3 && user_mode == STATE_COUNTDOWN_DISPLAY);
        assert(last_cycle_ms == selected);
    }
    assert(engine_toggle_mode_prev() && user_mode == STATE_SYSMON_DISPLAY);
    assert(engine_toggle_mode_prev() && user_mode == STATE_STOPWATCH_DISPLAY);
    assert(engine_toggle_mode() && user_mode == STATE_SYSMON_DISPLAY);
    assert(engine_toggle_mode() && user_mode == STATE_COUNTDOWN_DISPLAY);

    // Reinitialization with data, hiding via settings, and the clock fallback.
    engine_init();
    tick();
    assert(toggle_count == 4 && user_mode == STATE_TIME_DISPLAY);
    cfg.sysmon_enabled = false;
    toggle_rebuild_pending = true;
    sysmon_push("CPU", 60, 100);
    tick();
    assert(toggle_count == 3 && engine_toggle_mode_prev());
    assert(engine_toggle_mode_prev() && user_mode == STATE_STOPWATCH_DISPLAY);
    cfg = {};
    cfg.sysmon_enabled = true;
    sysmon_init();
    engine_init();
    assert(toggle_count == 1 && user_mode == STATE_TIME_DISPLAY);
    sysmon_push("CPU", 60, 100);
    tick();
    assert(toggle_count == 1 && user_mode == STATE_SYSMON_DISPLAY);
}

// A web command may run either side of insertion. Only a complete old or
// new order is valid, and the following press must start at the chosen mode.
static void check_concurrent_navigation() {
    start_clock();
    cfg.countdown_enabled = true;
    for (int i = 0; i < 512; ++i) {
        sysmon_init();
        engine_init();
        const bool forward = i % 2 == 0;
        std::atomic<bool> ready{false};
        std::thread web([&] {
            ready = true;
            assert(forward ? engine_toggle_mode() : engine_toggle_mode_prev());
        });
        while (!ready) std::this_thread::yield();
        sysmon_push("CPU", 50, 100);
        admit_sysmon(cfg);
        web.join();

        const DisplayState selected = engine_get_user_mode();
        assert(toggle_count == 3 && toggle_order[toggle_index] == selected);
        assert(selected == STATE_COUNTDOWN_DISPLAY || (forward && selected == STATE_SYSMON_DISPLAY));
        assert(engine_toggle_mode());
        assert(user_mode == (selected == STATE_SYSMON_DISPLAY ? STATE_COUNTDOWN_DISPLAY : STATE_TIME_DISPLAY));
        assert(engine_toggle_mode_prev() && user_mode == selected);
    }
}

static void check_cycle() {
    start_clock();
    cfg.auto_cycle_enabled = cfg.countdown_enabled = true;
    cfg.auto_cycle_sec = 3;
    engine_rebuild_toggle_order();
    engine_reset_auto_cycle();
    tick(2950);
    sysmon_push("CPU", 50, 100);
    tick();
    assert(user_mode == STATE_SYSMON_DISPLAY);
    tick(3000);
    assert(user_mode == STATE_COUNTDOWN_DISPLAY);
}

static void check_priority() {
    start_clock();
    cfg.glucose_enabled = cfg.glucose_only_when_low = cfg.notify_enabled = true;
    cfg.thresh_low = 80;
    cfg.stale_timeout_min = 20;
    reading.valid = true;
    reading.glucose = 65;
    reading.force_mode = STATE_TREND_DISPLAY;
    engine_rebuild_toggle_order();
    engine_force_state(STATE_TIMER_DISPLAY);
    notification = true;
    sysmon_push("CPU", 50, 100);
    assert_low_frame();
    assert(toggle_count == 4 && user_mode == STATE_TIME_DISPLAY);
    assert(!engine_toggle_mode() && !engine_toggle_mode_prev());
    reading.glucose = 110;
    settle();
    assert(engine_get_state() == STATE_NOTIFY_DISPLAY);
    assert(engine_toggle_mode() && user_mode == STATE_SYSMON_DISPLAY);
    notification = false;
    settle();
    assert(engine_get_state() == STATE_TIMER_DISPLAY);
    engine_clear_force();
    settle();
    assert(engine_get_state() == STATE_TREND_DISPLAY);
    reading.force_mode = -1;
    settle();
    assert(engine_get_state() == STATE_SYSMON_DISPLAY);
}

int main() {
    for (int phase = 50; phase <= 5050; phase += 50) {
        for (int refresh : {0, 29000, 30600}) check_arrival(phase, refresh);
    }
    check_frame_boundary();
    check_order();
    check_concurrent_navigation();
    check_cycle();
    check_priority();
}
