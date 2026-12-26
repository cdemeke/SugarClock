// Use the real queue and renderer with the display engine's host peripherals.
#define TEST_NOTIFICATION_SCROLL
#define main low_glucose_main
#include "test_low_glucose.cpp"
#undef main
#include "../src/notify_engine.cpp"

static int text_x;
static uint16_t text_color;
void display_draw_text(const char*, int x, int, uint16_t color) {
    text_x = x;
    text_color = color;
}

static void frame(unsigned elapsed = 50) {
    text_x = -999;
    now_ms += elapsed;
    notify_loop();
    engine_loop();
}

static void start_clock(unsigned phase = 0) {
    notify_init();
    now_ms = 10000 + phase * 50;
    last_render_ms = 0;
    engine_init();
    tick(6000);
    settle();
    assert(engine_get_state() == STATE_TIME_DISPLAY);
}

static void check_arrival_phases() {
    // Sample both 50 ms render ticks at every position of the old marquee.
    const char text[] = "ABCDEFGHIJKLMNOPQRST";
    for (int phase = 0; phase < 2 * (20 * 6 + MATRIX_WIDTH); ++phase) {
        start_clock(phase);
        notify_push(text, 10, false);
        int next = 0;
        for (int ms = 50; ms < 10000; ms += 50) {
            frame();
            if (engine_get_state() != STATE_NOTIFY_DISPLAY || !frame_level) continue;
            if (!next) assert(ms == 700 && text_x == 0);
            while (next < 20) {
                const int x = text_x + next * 6;
                if (x < 0 || x + 5 > MATRIX_WIDTH) break;
                ++next;
            }
        }
        assert(next == 20);
        frame();
        assert(!notify_has_active());
    }
}

int main() {
    cfg.time_display_enabled = cfg.notify_enabled = true;
    cfg.default_mode = 1;
    cfg.glucose_enabled = false;
    cfg.brightness = 100;
    check_arrival_phases();

    for (int level : {0, 1, 2, 10, 100, 255}) {
        cfg.brightness = level;
        start_clock();
        notify_push("DIM DISPLAY", 2, false);
        int lit = 0;
        for (int ms = 50; ms < 2000; ms += 50) {
            frame();
            assert(brightness == level);
            if (engine_get_state() != STATE_NOTIFY_DISPLAY ||
                (brightness * frame_level + 127) / 255 == 0) continue;
            if (!lit) assert(text_x == 0);
            if (text_x == 0) ++lit;
        }
        assert(level ? lit >= 4 : lit == 0);
    }

    start_clock();
    notify_push("ORIGINAL", 60, false);
    frame(); frame(600);
    assert(engine_get_state() == STATE_NOTIFY_DISPLAY && frame_level == 0);
    frame(1500);  // A stalled loop during the fade must not skip the opening.
    assert(text_x == 0);
    frame(450); assert(text_x == 0);
    frame(); assert(text_x == -1);
    notify_push("ORIGINAL", 60, true);
    frame(100); assert(text_x == -2 && text_color == display_color(255, 0, 0));
    frame(7800); assert(text_x == 0);  // Second lap, no extra hold.
    frame(100); assert(text_x == -1);

    notify_push("REPLACED", 1, false);
    frame(); assert(text_x == 0 && text_color == display_color(255, 255, 255));
    frame(900); assert(text_x == -5);
    frame(); assert(text_x == 0 && notify_is_urgent());
    frame(700); assert(text_x == -3);
    notify_push("SHORT", 1, false);
    frame(); assert(text_x == 1);
    frame(950); assert(text_x == 0 && notify_is_urgent());
    frame(700); assert(text_x == -3);

    cfg.glucose_enabled = cfg.glucose_only_when_low = cfg.alert_enabled = true;
    cfg.thresh_low = 80; cfg.thresh_urgent_low = 70; cfg.stale_timeout_min = 20;
    reading.valid = true; reading.glucose = 55; reading.force_mode = -1;
    frame();
    assert(engine_get_state() == STATE_GLUCOSE_DISPLAY && frame_level == 255);
    assert(buzzer_alarm == ALARM_URGENT);
    reading.glucose = 110;
    frame(); frame(600); frame();
    assert(engine_get_state() == STATE_NOTIFY_DISPLAY && text_x == 0);

    // Cross the ESP32's 32-bit time boundary during the lead hold.
    now_ms = UINT32_MAX - 250UL;
    notify_push("BOUNDARY", 60, false);
    frame(); assert(text_x == 0);
    frame(450); assert(text_x == 0);
    frame(); assert(text_x == -1);
}
