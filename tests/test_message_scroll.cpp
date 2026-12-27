// Exercise the production state machine with the existing host peripherals.
#define main low_glucose_main
#include "test_low_glucose.cpp"
#undef main

static void expect_message(unsigned elapsed, int x) {
    drawn_text_x = -999;
    tick(elapsed);
    assert(engine_get_state() == STATE_MESSAGE_DISPLAY);
    assert(drawn_text_x == x);
}

static void check_arrivals() {
    const char text[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZABCDEFGHIJKLMNOP";
    const int length = sizeof(text) - 1;
    // Sweep every render tick in the old uptime-based scroll cycle.
    for (int phase = 0; phase < (length * 6 + MATRIX_WIDTH) * 100; phase += 50) {
        now_ms = 10000 + phase;
        last_render_ms = 0;
        reading.message[0] = '\0';
        engine_init();
        tick(5000);
        settle();
        strcpy(reading.message, text);
        int next = 0;
        for (int ms = 50; ms < 30000; ms += 50) {
            drawn_text_x = -999;
            tick();
            if (engine_get_state() != STATE_MESSAGE_DISPLAY ||
                (brightness * frame_level + 127) / 255 == 0) continue;
            if (!next) assert(ms == 700 && drawn_text_x == 0);
            // Each five-pixel glyph must fit completely, in order, before replacement.
            while (next < length) {
                const int x = drawn_text_x + 6 * next;
                if (x < 0 || x + 5 > MATRIX_WIDTH) break;
                ++next;
            }
        }
        assert(next == length);
    }
}

int main() {
    cfg.glucose_enabled = cfg.notify_enabled = cfg.time_display_enabled = true;
    cfg.thresh_low = 80; cfg.thresh_urgent_low = 65; cfg.stale_timeout_min = 20;
    cfg.brightness = 40;
    reading.valid = true; reading.glucose = 110; reading.force_mode = -1;
    check_arrivals();

    // Identical publications advance even if other reading fields change.
    memset(reading.message, 'A', sizeof(reading.message) - 1);
    reading.message[sizeof(reading.message) - 1] = '\0';
    expect_message(50, 0);
    reading.timestamp++;
    reading.glucose++;
    expect_message(450, 0);
    expect_message(50, -1);
    reading.message[126] = 'B';
    expect_message(50, 0);
    expect_message(1500, -11);
    strcpy(reading.message, "SHORT");
    expect_message(50, 1);
    strcpy(reading.message, "LONGER");
    expect_message(50, 0);
    expect_message(900, -5);
    for (char c = 'A'; c <= 'Z'; ++c) {
        reading.message[5] = c;
        expect_message(250, 0);
    }
    expect_message(500, -1);

    // Clearing the reading and returning to identical text starts a new pass.
    reading.message[0] = '\0';
    settle();
    assert(engine_get_state() == engine_get_user_mode());
    strcpy(reading.message, "LONGEZ");
    tick(); tick(600);
    expect_message(600, 0);

    // A slow loop after a fade frame rounded down to black must show the opening.
    notification = true;
    settle();
    assert(engine_get_state() == STATE_NOTIFY_DISPLAY);
    cfg.brightness = 1;
    notification = false;
    tick(); tick(600); tick();
    assert(engine_get_state() == STATE_MESSAGE_DISPLAY && frame_level > 0);
    assert((brightness * frame_level + 127) / 255 == 0);
    expect_message(1500, 0);
    expect_message(600, -2);

    cfg.glucose_only_when_low = cfg.alert_enabled = true;
    reading.glucose = 50;
    tick();
    assert(engine_get_state() == STATE_GLUCOSE_DISPLAY && drawn_glucose == 50);
    assert(frame_level == 255 && buzzer_alarm == ALARM_URGENT);
    reading.glucose = 110;
    tick(); tick(600);
    expect_message(600, 0);

    // Rotation keeps its own schedule behind messages and forced screens.
    cfg.auto_cycle_enabled = true;
    cfg.auto_cycle_sec = 10;
    engine_reset_auto_cycle();
    const DisplayState saved = engine_get_user_mode();
    expect_message(10000, -28);
    assert(engine_get_user_mode() != saved);
    reading.force_mode = STATE_TIME_DISPLAY;
    settle();
    assert(engine_get_state() == STATE_TIME_DISPLAY);
    reading.force_mode = -1;
    tick(); tick(600);
    expect_message(600, 0);

    // Cross the ESP32 time boundary during the hold. Later laps have no hold.
    now_ms = UINT32_MAX - 250UL;
    strcpy(reading.message, "REPLACED");
    expect_message(50, 0);
    expect_message(450, 0);
    expect_message(50, -1);
    expect_message(7900, 0);
    expect_message(100, -1);

    // Explicitly switching off the LEDs still leaves the live preview moving.
    cfg.brightness = 0;
    strcpy(reading.message, "PREVIEW");
    expect_message(50, 0);
    expect_message(600, -2);
    assert(brightness == 0);
}
