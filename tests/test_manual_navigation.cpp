// Screens a person chooses appear at once; automatic changes still fade.
// Reuses the production engine and peripheral fakes from the low-glucose test.
#define main low_glucose_main
#include "test_low_glucose.cpp"
#undef main

static bool lit(DisplayState state) { return engine_get_state() == state && frame_level == 255; }

// The next frame must show the selection at full level, and nothing may dim it
// for longer than a complete fade.
static void assert_cut_to_selection() {
    const DisplayState chosen = engine_get_user_mode();
    for (int elapsed = 0; elapsed <= 2 * DISPLAY_FADE_MS + 100; elapsed += 50) {
        tick();
        assert(lit(chosen));
        assert(transition_phase == TRANSITION_NONE && transition_level == 255);
    }
}

// Follow one automatic change and require the original two-part fade.
static void assert_fades_to(DisplayState target) {
    const DisplayState from = engine_get_state();
    assert(from != target);
    bool dimmed_old = false, black = false, dimmed_new = false;
    for (int elapsed = 0; elapsed <= 2 * DISPLAY_FADE_MS + 100; elapsed += 50) {
        tick();
        const bool dimmed = frame_level > 0 && frame_level < 255;
        if (engine_get_state() == from && dimmed) dimmed_old = true;
        if (engine_get_state() == target && frame_level == 0) black = true;
        if (engine_get_state() == target && dimmed) dimmed_new = true;
    }
    assert(dimmed_old && black && dimmed_new);
    assert(lit(target));
}

static void select(DisplayState mode) {
    engine_set_default_mode(mode); engine_rebuild_toggle_order(); settle(); tick(600);
    assert(lit(mode));
}

int main() {
    cfg.thresh_low = 80; cfg.thresh_urgent_low = 70; cfg.thresh_high = 180;
    cfg.thresh_urgent_high = 250; cfg.stale_timeout_min = 20; cfg.auto_cycle_sec = 60;
    cfg.time_display_enabled = true; cfg.weather_enabled = true; weather_data = true;
    cfg.ambient_enabled = true; cfg.sysmon_enabled = true; cfg.notify_enabled = true;
    cfg.brightness = 40; cfg.default_mode = 1;
    reading.valid = true; reading.glucose = 110; reading.force_mode = -1;
    engine_init(); tick(6000); settle(); tick(600);
    assert(lit(STATE_TIME_DISPLAY));

    // Every screen, both directions, by button and by the web/app functions.
    for (int i = 0; i < toggle_count; ++i) { engine_right_button_action(); assert_cut_to_selection(); }
    for (int i = 0; i < toggle_count; ++i) { assert(engine_toggle_mode_prev()); assert_cut_to_selection(); }
    for (int i = 0; i < toggle_count; ++i) { assert(engine_toggle_mode()); assert_cut_to_selection(); }

    // Several presses between two frames land on the last one.
    engine_toggle_mode(); engine_toggle_mode(); engine_toggle_mode(); assert_cut_to_selection();

    // A press at any moment of an auto-cycle fade, including one that returns
    // to the screen being faded out, never leaves a dimmed frame behind.
    for (int forward = 0; forward < 2; ++forward) {
        for (int into_fade = 0; into_fade <= 2 * DISPLAY_FADE_MS; into_fade += 50) {
            select(STATE_TIME_DISPLAY);
            cfg.auto_cycle_enabled = true; engine_reset_auto_cycle();
            tick(60000);
            assert(engine_get_state() == STATE_TIME_DISPLAY);
            assert(engine_get_user_mode() == STATE_WEATHER_DISPLAY);
            for (int t = 0; t < into_fade; t += 50) tick();
            if (forward) engine_toggle_mode(); else engine_toggle_mode_prev();
            assert(engine_get_user_mode() ==
                   (forward ? STATE_AMBIENT_CREATURE_DISPLAY : STATE_TIME_DISPLAY));
            assert_cut_to_selection();
            cfg.auto_cycle_enabled = false;
        }
    }

    // Auto-cycle itself keeps the fade, even right after a manual change.
    select(STATE_GLUCOSE_DISPLAY);
    while (engine_get_user_mode() != STATE_TIME_DISPLAY) engine_toggle_mode();
    assert_cut_to_selection();
    cfg.auto_cycle_enabled = true; engine_reset_auto_cycle(); now_ms += 60000;
    assert_fades_to(STATE_WEATHER_DISPLAY);
    cfg.auto_cycle_enabled = false;

    // Notifications fade in on schedule despite a press, stay on top, and fade
    // back to whatever was chosen underneath.
    notification = true; tick(); tick(300);
    const uint8_t before_press = frame_level;
    assert(before_press > 0 && before_press < 255);
    engine_toggle_mode(); tick();
    assert(engine_get_state() == STATE_WEATHER_DISPLAY && frame_level < before_press);
    tick(600); assert(engine_get_state() == STATE_NOTIFY_DISPLAY && frame_level == 0);
    tick(300); engine_toggle_mode(); tick();
    assert(engine_get_state() == STATE_NOTIFY_DISPLAY && frame_level < 255);
    tick(600); assert(lit(STATE_NOTIFY_DISPLAY));
    engine_toggle_mode(); tick(); assert(lit(STATE_NOTIFY_DISPLAY));
    notification = false;
    assert_fades_to(engine_get_user_mode());

    // The same holds for the connection address and a server override.
    engine_show_connection_info(); assert_fades_to(STATE_CONNECTION_INFO_DISPLAY);
    engine_toggle_mode(); tick(); assert(lit(STATE_CONNECTION_INFO_DISPLAY));
    engine_dismiss_connection_info(); assert_fades_to(engine_get_user_mode());
    select(STATE_TIME_DISPLAY);
    engine_force_state(STATE_AMBIENT_CREATURE_DISPLAY); assert_fades_to(STATE_AMBIENT_CREATURE_DISPLAY);
    engine_toggle_mode_prev(); tick(); assert(lit(STATE_AMBIENT_CREATURE_DISPLAY));
    engine_clear_force(); assert_fades_to(engine_get_user_mode());

    // Choosing glucose while it is stale goes straight to the stale warning.
    select(STATE_TIME_DISPLAY); age_ms = 20UL * 60000;
    while (engine_get_user_mode() != STATE_GLUCOSE_DISPLAY) engine_toggle_mode_prev();
    tick(); assert(lit(STATE_STALE_WARNING));
    engine_toggle_mode(); assert_cut_to_selection();
    age_ms = 0;

    // Diagnostics keep priority; a press while the first reading replaces
    // "Loading..." goes straight to the chosen screen.
    ever_received = false; assert_fades_to(STATE_NO_DATA);
    engine_toggle_mode(); tick(); assert(lit(STATE_NO_DATA));
    ever_received = true; tick(); tick(300);
    assert(engine_get_state() == STATE_NO_DATA && frame_level < 255);
    engine_toggle_mode(); assert_cut_to_selection();

    // A low reading arriving between the press and the next frame still wins.
    cfg.glucose_only_when_low = true;
    engine_toggle_mode(); reading.glucose = 60; tick(); assert(lit(STATE_GLUCOSE_DISPLAY));
    const DisplayState saved = engine_get_user_mode();
    assert(!engine_toggle_mode() && !engine_toggle_mode_prev()); tick(); assert(lit(STATE_GLUCOSE_DISPLAY));
    // The rejected presses are not replayed as a cut when the lock releases.
    reading.glucose = 110; assert_fades_to(saved);
    return 0;
}
