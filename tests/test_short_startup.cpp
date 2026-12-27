// Production display engine with the same clock and peripherals as the low tests.
#define main low_glucose_main
#include "test_low_glucose.cpp"
#undef main
#include <climits>

static void start(int seconds, int mode = 3, bool glucose = false) {
    cfg = {};
    cfg.glucose_enabled = glucose;
    cfg.auto_cycle_enabled = cfg.time_display_enabled = cfg.ambient_enabled = true;
    cfg.timer_enabled = cfg.stopwatch_enabled = true;
    cfg.default_mode = mode;
    cfg.auto_cycle_sec = seconds;
    cfg.brightness = 40;
    last_cycle_ms = 0;
    now_ms += 100;
    engine_init();
}

static void check_turns(int seconds, int mode, int offset) {
    start(seconds, mode);
    const DisplayState order[] = {STATE_TIME_DISPLAY, STATE_AMBIENT_CREATURE_DISPLAY,
                                  STATE_TIMER_DISPLAY, STATE_STOPWATCH_DISPLAY};
    now_ms += offset;
    for (int elapsed = 50; elapsed < 3000; elapsed += 50) {
        tick();
        assert(engine_get_state() == STATE_BOOT);
    }
    // The first turn starts with the fade out of the marquee. Check a whole
    // lap plus the next visit, including the exact boundary of every turn.
    for (int turn = 0; turn <= 4; ++turn) {
        const DisplayState selected = order[(turn + (mode == 3)) % 4];
        for (int elapsed = 0; elapsed < seconds * 1000; elapsed += 50) {
            tick();
            assert(engine_get_user_mode() == selected);
            if (elapsed >= 1200) {
                assert(engine_get_state() == selected && frame_level == 255);
            }
        }
    }
}

int main() {
    for (int seconds : {3, 4}) {
        for (int offset = 0; offset < 50; ++offset) {
            check_turns(seconds, 3, offset);
            check_turns(seconds, 1, offset);
        }
    }

    // Rollover during the splash, at the first fade, and mid-turn.
    for (int until_wrap : {1200, 3000, 4700}) {
        now_ms = ULONG_MAX - until_wrap - 99;
        check_turns(3, 3, 0);
    }

    // A stalled loop crosses the splash deadline after a manual choice.
    // Neither the old default nor a catch-up rotation can replace it.
    start(3);
    tick();
    assert(engine_toggle_mode_prev());
    tick(5000);
    tick(800);
    tick(800);
    assert(engine_get_state() == STATE_TIME_DISPLAY && frame_level == 255);
    tick(1350);
    assert(engine_get_user_mode() == STATE_TIME_DISPLAY);
    tick();
    assert(engine_get_user_mode() == STATE_AMBIENT_CREATURE_DISPLAY);

    // Navigation after boot still starts an interval at the button press.
    assert(engine_toggle_mode());
    tick(2950);
    assert(engine_get_user_mode() == STATE_TIMER_DISPLAY);
    tick();
    assert(engine_get_user_mode() == STATE_STOPWATCH_DISPLAY);

    // The Time/Date subpages share one slot, even if Date is showing.
    now_ms = 0;
    start(4, 1);
    cfg.date_on_time_screen = true;
    for (int elapsed = 50; elapsed <= 6950; elapsed += 50) {
        tick();
        assert(engine_get_user_mode() == STATE_TIME_DISPLAY);
        if (elapsed == 4200) assert(engine_get_state() == STATE_TIME_DISPLAY && frame_level == 255);
        if (elapsed == 6500) assert(engine_get_state() == STATE_DATE_DISPLAY && frame_level == 255);
    }
    tick();
    assert(engine_get_user_mode() == STATE_AMBIENT_CREATURE_DISPLAY);

    // Glucose-enabled clocks and longer rotations keep the original anchor.
    for (bool glucose : {false, true}) {
        for (int seconds : {3, 4, 5, 10, 300}) {
            if (!glucose && seconds < 5) continue;
            start(seconds, 3, glucose);
            tick();
            tick(seconds * 1000 - 50);
            assert(engine_get_user_mode() == STATE_AMBIENT_CREATURE_DISPLAY);
            tick();
            assert(engine_get_user_mode() == STATE_TIMER_DISPLAY);
        }
    }
}
