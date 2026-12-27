// Reuse the full production engine and fake peripherals.
#define main low_glucose_main
#include "test_low_glucose.cpp"
#undef main
#include <climits>

static void start_clock(bool glucose, bool timer) {
    cfg = {};
    cfg.glucose_enabled = glucose;
    cfg.time_display_enabled = cfg.date_on_time_screen = cfg.notify_enabled = true;
    cfg.timer_enabled = timer;
    cfg.brightness = 40;
    cfg.color_clock = 0xffffff;
    cfg.stale_timeout_min = 20;
    cfg.thresh_low = 80;
    cfg.thresh_urgent_low = 65;
    cfg.thresh_urgent_high = 250;
    cfg.auto_cycle_sec = 3;
    reading.valid = true;
    reading.glucose = 110;
    reading.force_mode = -1;
    engine_init();
    tick(3000);
    tick(600);
    tick(600);
}

static void full(DisplayState state) {
    assert(engine_get_state() == state && frame_level == 255 && brightness == 40);
}

static void render_for(int ms) {
    for (int elapsed = 0; elapsed < ms; elapsed += 50) tick();
}

static void rotate_to_time(bool glucose, int seconds) {
    start_clock(glucose, !glucose);
    // Trend precedes Time with glucose on, Timer precedes it with glucose off.
    assert(engine_toggle_mode());
    settle();
    full(glucose ? STATE_TREND_DISPLAY : STATE_TIMER_DISPLAY);
    cfg.auto_cycle_sec = seconds;
    cfg.auto_cycle_enabled = true;
    engine_reset_auto_cycle();
    tick(seconds * 1000UL);
    assert(engine_get_user_mode() == STATE_TIME_DISPLAY);
    assert(transition_phase == TRANSITION_FADE_OUT && transition_target == STATE_TIME_DISPLAY);
}

int main() {
    for (bool glucose : {false, true}) {
        for (int seconds : {3, 4, 5, 6, 7, 8, 9, 10, 15}) {
            // Cover every 50 ms render phase in the old 10-second uptime cycle.
            for (int phase = 0; phase < 10000; phase += 50) {
                now_ms = 100000 + phase;
                rotate_to_time(glucose, seconds);
                const int page = seconds < 10 ? seconds * 500 : 5000;
                for (int elapsed = 50; elapsed < seconds * 1000; elapsed += 50) {
                    tick();
                    assert(engine_get_user_mode() == STATE_TIME_DISPLAY);
                    if (elapsed == 600) assert(frame_level == 0);
                    if (elapsed % page >= 1200) {
                        full((elapsed / page) % 2 ? STATE_DATE_DISPLAY : STATE_TIME_DISPLAY);
                    }
                }
                tick();
                assert(engine_get_user_mode() != STATE_TIME_DISPLAY);
            }
        }

        // A delayed fade-in gets a full Time frame even past the midpoint.
        rotate_to_time(glucose, 3);
        for (int i = 0; i < 4; ++i) tick(400);
        full(STATE_TIME_DISPLAY);
        tick(1400);
        assert(engine_get_user_mode() != STATE_TIME_DISPLAY);

        // Manual entry across rollover, with auto-cycle off. Overlays end a
        // visit even though the selected mode is still Time underneath.
        now_ms = ULONG_MAX - 7000;
        start_clock(glucose, !glucose);
        if (!glucose) { assert(engine_toggle_mode()); settle(); }
        assert(engine_toggle_mode_prev());
        settle();
        full(STATE_TIME_DISPLAY);
        render_for(3750);
        full(STATE_TIME_DISPLAY);
        render_for(1250);
        full(STATE_DATE_DISPLAY);
        notification = true;
        settle();
        full(STATE_NOTIFY_DISPLAY);
        notification = false;
        settle();
        full(STATE_TIME_DISPLAY);
        render_for(5000);
        full(STATE_DATE_DISPLAY);
        engine_show_connection_info();
        settle();
        full(STATE_CONNECTION_INFO_DISPLAY);
        engine_dismiss_connection_info();
        settle();
        full(STATE_TIME_DISPLAY);

        clock_available = false;
        render_for(5500);
        full(STATE_TIME_DISPLAY);
        clock_available = true;
        render_for(4500);
        full(STATE_TIME_DISPLAY);
        render_for(2000);
        full(STATE_DATE_DISPLAY);
        cfg.date_on_time_screen = false;
        render_for(7000);
        full(STATE_TIME_DISPLAY);

        if (glucose) {
            cfg.date_on_time_screen = true;
            engine_force_state(STATE_TIME_DISPLAY);
            render_for(6500);
            full(STATE_TIME_DISPLAY);
            engine_force_state(STATE_DATE_DISPLAY);
            render_for(6500);
            full(STATE_DATE_DISPLAY);
            engine_clear_force();
            settle();
            full(STATE_TIME_DISPLAY);
        }
    }

    // A single eligible mode never rotates away. Keep five-second pages.
    start_clock(false, false);
    cfg.auto_cycle_enabled = true;
    render_for(3750);
    full(STATE_TIME_DISPLAY);
    render_for(1250);
    full(STATE_DATE_DISPLAY);
    render_for(5000);
    full(STATE_TIME_DISPLAY);
}
