// Real engine and display, with a simulated clock and a recording FastLED driver.
#include "engine_fixture.inc"
#include "FastLED.h"

FakeLEDs FastLED;

static void frame(unsigned elapsed) {
    now_ms += elapsed;
    display_begin_frame();
    engine_loop();
    display_end_frame();
}

static void test_lost_flash() {
    cfg.glucose_only_when_low = true;
    cfg.alert_enabled = true;
    cfg.alert_low = 80;
    cfg.alert_high = 180;
    reading.glucose = 45;
    frame(50);
    assert(buzzer_active_alarm() == ALARM_URGENT);

    // A pulse can start anywhere between 50 ms renders. Drop its first two
    // transfers and check that the flash still reaches the panel before it ends.
    for (unsigned phase = 0; phase < 50; ++phase) {
        while (now_ms % 50 != phase) frame(1);
        FastLED.drops_remaining = 2;
        for (unsigned ms = 0; ms < 200; ++ms) {
            alarm_output_on = alarm_pattern_at(ALARM_URGENT, ms).on;
            frame(1);
            if (ms >= 100) assert(FastLED.brightness == (alarm_output_on ? 200 : 40));
        }
        assert(FastLED.drops_remaining == 0);
    }
}

int main(int argc, char** argv) {
    assert(argc == 2);
    const char* mode = argv[1];
    cfg.thresh_low = 80;
    cfg.thresh_urgent_low = 70;
    cfg.thresh_high = 180;
    cfg.thresh_urgent_high = 250;
    cfg.stale_timeout_min = 20;
    cfg.poll_interval_sec = 60;
    cfg.time_display_enabled = true;
    cfg.brightness = 40;
    cfg.auto_brightness = true;
    cfg.color_in_range = 0x34A853;
    cfg.color_clock = 0xFFFFFF;
    cfg.default_mode = !strcmp(mode, "time");
    int losses = 0;
    if (!strcmp(mode, "lost-low")) losses = 1;
    if (!strcmp(mode, "lost-low-twice")) losses = 2;
    cfg.glucose_only_when_low = !strcmp(mode, "low") || losses > 0;
    reading.valid = true;
    reading.glucose = 120;
    reading.force_mode = -1;
    display_init();
    engine_init();
    frame(6000);
    frame(600);
    frame(600);
    if (!strcmp(mode, "lost-flash")) {
        test_lost_flash();
        return 0;
    }

    const int start = FastLED.shows;
    int changes = 0, first_change_ms = 0;
    for (int i = 0; i < 60000; ++i) {
        if (i == 10000 && !strcmp(mode, "drop")) {
            connected = false;
            failures = 1;
            age_ms = 60000;
        }
        if (i == 10000 && cfg.glucose_only_when_low) {
            reading.glucose = 58;
            FastLED.drops_remaining = losses;
        }
        if (i % 50 == 0 && !strcmp(mode, "changing")) reading.glucose = 120 + (i / 50) % 2;
        const auto before = FastLED;
        frame(1);
        if (before.brightness != FastLED.brightness ||
            memcmp(before.last, FastLED.last, sizeof(before.last)) != 0) {
            if (++changes == 1) first_change_ms = i + 1;
        }
    }
    printf("%d %d %d\n", FastLED.shows - start, changes, first_change_ms);
}
