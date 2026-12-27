// Use the production display and System Monitor engines with the host peripherals.
#define TEST_SYSMON
#define main low_glucose_main
#include "test_low_glucose.cpp"
#undef main
#include <thread>

static void start(int mode = 1) {
    cfg = {};
    cfg.default_mode = mode;
    cfg.time_display_enabled = cfg.weather_enabled = cfg.glucose_enabled = true;
    cfg.brightness = 40;
    cfg.stale_timeout_min = 20;
    cfg.thresh_low = 80;
    cfg.thresh_urgent_low = 65;
    cfg.thresh_urgent_high = 250;
    reading.valid = true;
    reading.glucose = 120;
    reading.force_mode = -1;
    weather_data = false;
    sysmon_init();
    engine_init();
    tick(5050);
    for (int i = 0; i < 101; ++i) tick(); // Finish boot and align to a rebuild.
    assert(toggle_count == 3 && frame_level == 255);
}

static void check_first_press(int mode, int offset) {
    start(mode);
    const DisplayState selected = engine_get_user_mode();
    tick(offset);
    publish_weather_reading();
    tick(49 - offset);
    assert(toggle_count == 3);
    tick(1);
    assert(toggle_count == 4 && user_mode == selected && frame_level == 255);
    assert(mode == 1 ? engine_toggle_mode() : engine_toggle_mode_prev());
    assert(user_mode == STATE_WEATHER_DISPLAY);
    settle();
    assert(engine_get_state() == STATE_WEATHER_DISPLAY && frame_level == 255);
}

static void check_selection() {
    start();
    cfg.ambient_enabled = cfg.timer_enabled = cfg.stopwatch_enabled = cfg.countdown_enabled = true;
    engine_rebuild_toggle_order();
    publish_weather_reading();
    assert(engine_toggle_mode() && user_mode == STATE_AMBIENT_CREATURE_DISPLAY);
    const unsigned long selected_at = last_cycle_ms;
    tick();
    assert(toggle_count == 8 && toggle_index == 4 && last_cycle_ms == selected_at);
    assert(engine_toggle_mode_prev() && user_mode == STATE_WEATHER_DISPLAY);
    assert(engine_toggle_mode() && user_mode == STATE_AMBIENT_CREATURE_DISPLAY);

    start();
    publish_weather_reading();
    engine_set_default_mode(STATE_GLUCOSE_DISPLAY);
    tick();
    assert(user_mode == STATE_GLUCOSE_DISPLAY && toggle_index == 0);
    assert(engine_toggle_mode_prev() && user_mode == STATE_WEATHER_DISPLAY);

    start();
    cfg.auto_cycle_enabled = true;
    cfg.auto_cycle_sec = 3;
    engine_reset_auto_cycle();
    tick(2950);
    publish_weather_reading();
    tick();
    assert(user_mode == STATE_WEATHER_DISPLAY);
}

static void check_missing_and_disabled() {
    start();
    for (int i = 0; i < 1200; ++i) tick();
    assert(toggle_count == 3);
    publish_weather_reading();
    weather_data = false; // Invalidated again before the next frame.
    tick();
    assert(toggle_count == 3);
    publish_weather_reading();
    cfg.weather_enabled = false;
    toggle_rebuild_pending = true;
    tick();
    assert(toggle_count == 3);
    cfg.weather_enabled = true;
    engine_rebuild_toggle_order();
    publish_weather_reading();
    tick();
    assert(toggle_count == 4);
    weather_data = false;
    tick(5050);
    assert(toggle_count == 3);
    weather_data = true; // Lost callback.
    tick(5050);
    assert(toggle_count == 4);

    cfg = {};
    cfg.weather_enabled = true;
    weather_data = false;
    engine_init();
    assert(toggle_count == 1 && user_mode == STATE_TIME_DISPLAY);
    publish_weather_reading();
    tick();
    assert(toggle_count == 1 && user_mode == STATE_WEATHER_DISPLAY);
}

static void check_expiry(int arrival) {
    start();
    cfg.sysmon_enabled = true;
    tick();
    sysmon_push("CPU", 50, 100);
    engine_rebuild_toggle_order();
    assert(engine_toggle_mode() && user_mode == STATE_SYSMON_DISPLAY);
    for (int t = 100; t <= 30300; t += 50) {
        if (t == arrival) publish_weather_reading();
        tick();
        if (t >= arrival) assert(toggle_order[3] == STATE_WEATHER_DISPLAY);
        // The monitor goes stale at 30050 but stays selected up to the next
        // regular rebuild, even if Weather arrives during that gap.
        assert(user_mode == (t < 30300 ? STATE_SYSMON_DISPLAY : STATE_GLUCOSE_DISPLAY));
        assert(toggle_order[toggle_index] == user_mode);
    }
    assert(toggle_count == 4);
}

static void check_concurrent_navigation() {
    for (int i = 0; i < 512; ++i) {
        start(i % 2);
        std::atomic<bool> ready{false};
        std::thread web([&] {
            ready = true;
            assert(i % 2 ? engine_toggle_mode() : engine_toggle_mode_prev());
        });
        while (!ready) std::this_thread::yield();
        publish_weather_reading();
        admit_weather(cfg);
        web.join();
        const DisplayState selected = engine_get_user_mode();
        assert(toggle_count == 4 && toggle_order[toggle_index] == selected);
        assert(selected == STATE_WEATHER_DISPLAY ||
               selected == (i % 2 ? STATE_GLUCOSE_DISPLAY : STATE_TIME_DISPLAY));
        assert(engine_toggle_mode() && engine_toggle_mode_prev() && user_mode == selected);
    }
}

int main() {
    for (int mode : {0, 1}) {
        for (int offset = 0; offset < 50; ++offset) check_first_press(mode, offset);
    }
    check_selection();
    check_missing_and_disabled();
    for (int arrival : {100, 29950, 30100, 30300}) check_expiry(arrival);
    check_concurrent_navigation();
}
