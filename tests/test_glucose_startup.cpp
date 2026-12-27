// Exercise the production render loop with the same peripherals as the low tests.
#define main low_glucose_main
#include "test_low_glucose.cpp"
#undef main
#include <climits>

static void boot(int mode = 0, int source = 0, bool rotate = true) {
    cfg = {};
    cfg.default_mode = mode;
    cfg.data_source = source;
    cfg.auto_cycle_enabled = rotate;
    cfg.auto_cycle_sec = 10;
    cfg.glucose_enabled = cfg.time_display_enabled = cfg.weather_enabled = true;
    cfg.stale_timeout_min = 20;
    cfg.thresh_low = 80;
    cfg.thresh_urgent_low = 65;
    cfg.thresh_urgent_high = 250;
    cfg.brightness = 40;
    reading = {};
    reading.force_mode = -1;
    ever_received = weather_data = connected = false;
    age_ms = ULONG_MAX;
    drawn_glucose = 0;
    last_cycle_ms = 0;
    engine_init();
    tick();
}

static void publish(int value = 110) {
    age_ms = 0;
    reading.glucose = value;
    ever_received = reading.valid = true;
    tick();
}

static void check_slow_boot(unsigned long arrival) {
    boot();
    for (unsigned long elapsed = 100; elapsed < arrival; elapsed += 50) {
        connected = elapsed >= 9000;
        tick();
    }
    assert(engine_get_state() == STATE_NO_DATA);
    publish();
    assert(engine_get_user_mode() == STATE_GLUCOSE_DISPLAY);
    tick(600);
    assert(engine_get_state() == STATE_GLUCOSE_DISPLAY && frame_level == 0);
    tick();
    assert(drawn_glucose == 110 && frame_level > 0 && frame_level < 255);
    tick(550);
    assert(drawn_glucose == 110 && frame_level == 255);

    // Subsequent publications cannot restart the clock or steal the next turn.
    tick(8700);
    publish(111);
    assert(engine_get_user_mode() == STATE_GLUCOSE_DISPLAY);
    tick();
    assert(engine_get_user_mode() == STATE_TREND_DISPLAY);
    publish(112);
    assert(engine_get_user_mode() == STATE_TREND_DISPLAY);
}

int main() {
    now_ms = ULONG_MAX - 12500;
    check_slow_boot(12000); // The fade and cycle cross millis() rollover.
    for (unsigned long arrival : {10050UL, 19950UL, 20050UL, 25000UL, 35000UL})
        check_slow_boot(arrival);

    // A fast result and the shortest rotations still allow the boot splash
    // and both halves of the fade to finish before cycling away.
    for (int interval : {3, 4}) {
        boot();
        cfg.auto_cycle_sec = interval;
        connected = true;
        publish();
        for (int elapsed = 100; elapsed < 4200; elapsed += 50) tick();
        assert(engine_get_state() == STATE_GLUCOSE_DISPLAY && frame_level == 255);
        assert(drawn_glucose == 110);
    }

    // An outage and a blocked loop do not freeze the underlying rotation.
    boot();
    tick(10000);
    assert(engine_get_user_mode() == STATE_TREND_DISPLAY);
    tick(60000);
    assert(engine_get_user_mode() == STATE_TIME_DISPLAY);
    tick(600); tick(600);
    assert(engine_get_state() == STATE_NO_WIFI);
    connected = true;
    publish();
    assert(engine_get_user_mode() == STATE_GLUCOSE_DISPLAY);
    assert(engine_toggle_mode() && engine_get_user_mode() == STATE_TREND_DISPLAY);
    connected = ever_received = reading.valid = false;
    tick(2000);
    connected = true;
    publish();
    assert(engine_get_user_mode() == STATE_TREND_DISPLAY);

    // An explicit choice between publication and the next render wins.
    for (bool forward : {false, true}) {
        boot();
        connected = true;
        reading.valid = ever_received = true;
        reading.glucose = 110;
        age_ms = 0;
        assert(forward ? engine_toggle_mode() : engine_toggle_mode_prev());
        tick();
        assert(engine_get_user_mode() == (forward ? STATE_TREND_DISPLAY : STATE_TIME_DISPLAY));
    }
    boot();
    engine_set_default_mode(STATE_TIME_DISPLAY);
    publish();
    assert(engine_get_user_mode() == STATE_TIME_DISPLAY);

    // Other startup choices, including a pending Weather default, stay intact.
    boot(1);
    publish();
    assert(engine_get_user_mode() == STATE_TIME_DISPLAY);
    boot(2);
    weather_data = true;
    engine_rebuild_toggle_order();
    publish();
    assert(engine_get_user_mode() == STATE_WEATHER_DISPLAY);
    boot(0, 2);
    tick(10000);
    publish();
    assert(engine_get_user_mode() == STATE_TREND_DISPLAY);
    boot(0, 0, false);
    engine_set_default_mode(STATE_TIME_DISPLAY);
    publish();
    assert(engine_get_user_mode() == STATE_TIME_DISPLAY);

    // Leaving the eligible configuration cancels startup even if restored.
    boot();
    tick(10000);
    cfg.auto_cycle_enabled = false;
    tick();
    cfg.auto_cycle_enabled = true;
    publish();
    assert(engine_get_user_mode() == STATE_TREND_DISPLAY);

    // A notification may cover the reading without losing its priority.
    boot();
    connected = cfg.notify_enabled = notification = true;
    tick(10000);
    publish();
    settle();
    assert(engine_get_state() == STATE_NOTIFY_DISPLAY);
    notification = false;
    settle();
    assert(engine_get_state() == STATE_GLUCOSE_DISPLAY);

    // A first low takes over immediately without replacing the saved screen.
    boot();
    cfg.glucose_only_when_low = true;
    connected = true;
    tick(10000);
    publish(55);
    assert_low_frame();
    assert(!engine_toggle_mode());
    publish();
    settle();
    assert(engine_get_state() == STATE_TREND_DISPLAY);
    return 0;
}
