// Reuse the production engine, simulated clock and peripheral fakes.
#define main low_glucose_main
#include "test_low_glucose.cpp"
#undef main
#include <climits>

static void render_for(unsigned long duration) {
    for (unsigned long elapsed = 0; elapsed < duration; elapsed += RENDER_INTERVAL_MS) tick();
}

static void check_reset_before_rotation() {
    cfg.auto_cycle_enabled = true;
    cfg.auto_cycle_sec = 10;
    const unsigned long interval = cfg.auto_cycle_sec * 1000UL;
    engine_reset_auto_cycle();
    render_for(2 * interval - RENDER_INTERVAL_MS);
    assert(engine_get_state() == STATE_TREND_DISPLAY);

    // Long Left clears the override and selects glucose one render before
    // Trend would rotate to Time. The normal two-part fade must finish.
    engine_clear_force();
    engine_set_default_mode(STATE_GLUCOSE_DISPLAY);
    drawn_glucose = 0;
    tick();
    assert(engine_get_user_mode() == STATE_GLUCOSE_DISPLAY);
    render_for(DISPLAY_FADE_MS / 2);
    assert(engine_get_state() == STATE_TREND_DISPLAY && frame_level > 0 && frame_level < 255);
    render_for(DISPLAY_FADE_MS / 2);
    assert(engine_get_state() == STATE_GLUCOSE_DISPLAY && frame_level == 0);
    tick();
    assert(frame_level > 0 && frame_level < 255 && drawn_glucose == 110);
    render_for(DISPLAY_FADE_MS - RENDER_INTERVAL_MS);
    assert(frame_level == 255);
    render_for(interval - 2 * DISPLAY_FADE_MS - 2 * RENDER_INTERVAL_MS);
    assert(engine_get_user_mode() == STATE_GLUCOSE_DISPLAY);
    tick();
    assert(engine_get_user_mode() == STATE_TREND_DISPLAY);
    cfg.auto_cycle_enabled = false;
}

static void check_navigation() {
    // No intervening frame or periodic rebuild to repair a stale cursor.
    engine_force_state(STATE_WEATHER_DISPLAY);
    engine_right_long_action();
    assert(evaluate_state() == STATE_GLUCOSE_DISPLAY);
    engine_right_button_action();
    assert(engine_get_user_mode() == STATE_TREND_DISPLAY);
    engine_set_default_mode(STATE_GLUCOSE_DISPLAY);
    assert(engine_toggle_mode_prev() && engine_get_user_mode() == STATE_TIME_DISPLAY);

    // Unavailable Weather falls back to glucose. Explicit timer/stopwatch
    // selections still support their actions outside the rotation.
    engine_set_default_mode(STATE_WEATHER_DISPLAY);
    assert(engine_toggle_mode() && engine_get_user_mode() == STATE_TREND_DISPLAY);
    for (DisplayState mode : {STATE_TIMER_DISPLAY, STATE_STOPWATCH_DISPLAY}) {
        engine_set_default_mode(mode);
        const int before = button_actions;
        engine_right_long_action();
        assert(engine_get_user_mode() == mode && button_actions == before + 1);
    }

    cfg.glucose_enabled = false;
    cfg.ambient_enabled = true;
    engine_rebuild_toggle_order();
    assert(engine_toggle_mode() && engine_get_user_mode() == STATE_AMBIENT_CREATURE_DISPLAY);
    engine_right_long_action();
    assert(engine_get_user_mode() == STATE_AMBIENT_CREATURE_DISPLAY);
    engine_set_default_mode(STATE_GLUCOSE_DISPLAY);
    assert(engine_get_user_mode() == STATE_TIME_DISPLAY);
    assert(engine_toggle_mode() && engine_get_user_mode() == STATE_AMBIENT_CREATURE_DISPLAY);
    cfg.glucose_enabled = true;
    engine_rebuild_toggle_order();
}

static void check_priority_and_rollover() {
    engine_show_connection_info();
    engine_set_default_mode(STATE_GLUCOSE_DISPLAY);
    assert(evaluate_state() == STATE_CONNECTION_INFO_DISPLAY);
    reading.glucose = 260;
    assert(evaluate_state() == STATE_GLUCOSE_DISPLAY);
    cfg.notify_enabled = notification = true;
    engine_set_default_mode(STATE_GLUCOSE_DISPLAY);
    assert(evaluate_state() == STATE_NOTIFY_DISPLAY);
    cfg.glucose_only_when_low = true;
    reading.glucose = 55;
    engine_set_default_mode(STATE_TIME_DISPLAY);
    engine_right_long_action();
    assert_low_frame();
    assert(engine_get_user_mode() == STATE_TIME_DISPLAY);
    notification = false;
    reading.glucose = 110;

    // Cross the native unsigned millis() rollover during the new interval.
    now_ms = ULONG_MAX - 500;
    cfg.auto_cycle_enabled = true;
    engine_set_default_mode(STATE_GLUCOSE_DISPLAY);
    render_for(9950);
    assert(engine_get_user_mode() == STATE_GLUCOSE_DISPLAY);
    tick();
    assert(engine_get_user_mode() == STATE_TREND_DISPLAY);
}

int main() {
    cfg.time_display_enabled = true;
    cfg.stale_timeout_min = 20;
    cfg.thresh_low = 80;
    cfg.thresh_urgent_low = 65;
    cfg.thresh_urgent_high = 250;
    cfg.brightness = 40;
    reading.valid = true;
    reading.glucose = 110;
    reading.force_mode = -1;
    engine_init();
    tick(5050);
    settle();
    check_reset_before_rotation();
    check_navigation();
    check_priority_and_rollover();
}
