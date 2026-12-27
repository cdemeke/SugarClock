// Screens a person chooses appear at once; automatic changes still fade.
// Reuses the production engine and peripheral fakes from the low-glucose test.
#define main low_glucose_main
#include "test_low_glucose.cpp"
#undef main
#include <climits>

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

static void expect_glucose_frame(unsigned long elapsed, bool number) {
    drawn_glucose = delta_frames = 0;
    tick(elapsed);
    assert(lit(STATE_GLUCOSE_DISPLAY));
    assert(drawn_glucose == (number ? reading.glucose : 0));
    assert(delta_frames == (number ? 0 : 1));
}

static void test_manual_delta() {
    reading.glucose = 110;
    cfg.color_in_range = 0x34A853;
    cfg.color_stale = 0x888888;
    cfg.show_delta = true;
    cfg.alert_enabled = true;
    cfg.alert_low = 85;
    cfg.alert_high = 220;
    cfg.glucose_only_when_low = false;
    cfg.auto_cycle_enabled = false;
    select(STATE_GLUCOSE_DISPLAY);
    tick(3100);  // Finish any earlier flash.

    for (int seconds : {3, 10}) {
        cfg.auto_cycle_sec = seconds;
        cfg.auto_cycle_enabled = true;
        // Visit Trend, then return via Previous after an offscreen change.
        assert(engine_toggle_mode());
        tick();
        assert(lit(STATE_TREND_DISPLAY));
        reading.glucose -= 5;
        assert(engine_toggle_mode_prev());
        expect_glucose_frame(50, true);
        expect_glucose_frame(950, true);
        expect_glucose_frame(50, false);
        expect_glucose_frame(1900, false);
        tick();
        if (seconds == 3) {
            assert(engine_get_user_mode() == STATE_TREND_DISPLAY);
            assert(transition_phase == TRANSITION_FADE_OUT);
        } else {
            expect_glucose_frame(50, true);
            tick(6950);
            assert(engine_get_user_mode() == STATE_TREND_DISPLAY);
        }
        cfg.auto_cycle_enabled = false;
        select(STATE_GLUCOSE_DISPLAY);
    }

    // A change while already visible flashes immediately for the full 3 s.
    reading.glucose = 115;
    expect_glucose_frame(50, false);
    expect_glucose_frame(2950, false);
    expect_glucose_frame(50, true);

    // Re-enter an active flash via Next. A slow frame must not extend it.
    reading.glucose = 120;
    expect_glucose_frame(50, false);
    assert(engine_toggle_mode_prev());
    tick(1600);
    assert(engine_toggle_mode());
    expect_glucose_frame(100, true);
    expect_glucose_frame(1050, false);
    expect_glucose_frame(250, true);

    // A newer normal reading supersedes the hold. A warning or urgent
    // reading during a manual flash must keep the value and sound as usual.
    for (int value : {111, 82, 75, 60, 230, 270}) {
        assert(engine_toggle_mode());
        tick();
        reading.glucose = 125;
        assert(engine_toggle_mode_prev());
        expect_glucose_frame(50, true);
        reading.glucose = value;
        expect_glucose_frame(500, value != 111);
        assert(buzzer_alarm == (value == 60 ? ALARM_URGENT :
                                value == 111 ? ALARM_NONE : ALARM_WARNING));
        expect_glucose_frame(1200, value != 111);
        tick(3100);
    }

    // A warning can also interrupt the delta after it becomes visible.
    assert(engine_toggle_mode());
    tick();
    reading.glucose = 125;
    assert(engine_toggle_mode_prev());
    expect_glucose_frame(50, true);
    expect_glucose_frame(1100, false);
    reading.glucose = 82;
    expect_glucose_frame(50, true);
    assert(buzzer_alarm == ALARM_WARNING);

    // Low and urgent readings on entry stay visible with sound disabled.
    cfg.alert_enabled = false;
    for (int value : {75, 60, 270}) {
        assert(engine_toggle_mode());
        tick();
        reading.glucose = value;
        assert(engine_toggle_mode_prev());
        expect_glucose_frame(50, true);
        expect_glucose_frame(1500, true);
        assert(buzzer_alarm == ALARM_NONE);
    }

    // Visual staleness during the hold cancels the pending delta.
    assert(engine_toggle_mode());
    tick();
    reading.glucose = 115;
    assert(engine_toggle_mode_prev());
    expect_glucose_frame(50, true);
    age_ms = 420001;
    expect_glucose_frame(1100, true);
    assert(drawn_color == color_from_uint32(cfg.color_stale));
    age_ms = 0;
    expect_glucose_frame(50, true);

    // A forced Glucose screen isn't a manual visit when choosing Trend.
    engine_force_state(STATE_GLUCOSE_DISPLAY);
    assert(engine_toggle_mode());
    reading.glucose = 120;
    expect_glucose_frame(50, false);
    engine_clear_force();
    tick(3100);

    // Even a matching manual selection leaves a server override alone.
    reading.force_mode = STATE_GLUCOSE_DISPLAY;
    reading.glucose = 125;
    assert(engine_toggle_mode_prev());
    expect_glucose_frame(50, false);
    reading.force_mode = -1;
    tick(3100);

    // An automatic visit with a new value still fades in with the delta.
    select(STATE_SYSMON_DISPLAY);  // Last enabled screen in this fixture.
    cfg.auto_cycle_enabled = true;
    engine_reset_auto_cycle();
    reading.glucose = 120;
    tick(10000);
    assert(engine_get_user_mode() == STATE_GLUCOSE_DISPLAY);
    assert(transition_phase == TRANSITION_FADE_OUT);
    tick(600);
    assert(frame_level == 0);
    expect_glucose_frame(600, false);
    cfg.auto_cycle_enabled = false;

    // Cross the unsigned millis() boundary during the hold.
    now_ms = ULONG_MAX - 10000;
    engine_init();
    tick(6000);
    select(STATE_TREND_DISPLAY);
    tick(ULONG_MAX - 500 - now_ms);
    reading.glucose = 115;
    assert(engine_toggle_mode_prev());
    expect_glucose_frame(50, true);
    expect_glucose_frame(900, true);
    expect_glucose_frame(200, false);
    expect_glucose_frame(1900, true);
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
    test_manual_delta();
    return 0;
}
