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

static void test_lost_flash(int losses) {
    cfg.glucose_only_when_low = true;
    cfg.alert_enabled = true;
    cfg.alert_low = 80;
    cfg.alert_high = 180;
    reading.glucose = 45;
    frame(50);
    assert(buzzer_active_alarm() == ALARM_URGENT);

    // A 150 ms pulse gets three scheduled renders. If its rising edge falls
    // between renders, it gets a fourth opportunity to reach the panel.
    const unsigned long render_origin = now_ms;
    for (unsigned phase = 0; phase < 50; ++phase) {
        while ((now_ms - render_origin) % 50 != phase) frame(1);
        const bool starts_on_render = phase + 1 == 50;
        FastLED.drops_remaining = losses;
        for (unsigned ms = 0; ms < 200; ++ms) {
            alarm_output_on = alarm_pattern_at(ALARM_URGENT, ms).on;
            frame(1);
            if (losses == 2 && ms >= 100 && ms < 150) assert(FastLED.brightness == 200);
            if (losses == 3 && ms == 149) assert(FastLED.brightness == (starts_on_render ? 40 : 200));
            if (ms >= 150) assert(FastLED.brightness == 40);
        }
        assert(FastLED.drops_remaining == 0);
    }
}

static void test_reading_during_flash(unsigned losses) {
    cfg.alert_enabled = true;
    cfg.alert_low = 80;
    cfg.auto_brightness = false;
    cfg.brightness = 200; // The flash forces a send without changing brightness.
    reading.glucose = 45;
    frame(50);
    assert(buzzer_active_alarm() == ALARM_URGENT);

    // Change the reading at every offset in the last 150 ms pulse. If the
    // falling edge is between renders it provides one extra opportunity.
    for (unsigned phase = 0; phase < 150; ++phase) {
        const auto before = FastLED;
        reading.glucose = reading.glucose == 45 ? 58 : 45;
        FastLED.drops_remaining = losses;
        const unsigned recovery_ms = losses * 50 - (phase % 50 == 0 ? 0 : 50);
        for (unsigned ms = 0; ms <= 300; ++ms) {
            alarm_output_on = alarm_pattern_at(ALARM_URGENT, 1150 + phase + ms).on;
            frame(ms == 0 ? 50 : 1);
            const bool updated = memcmp(before.last, FastLED.last, sizeof(before.last)) != 0;
            assert(updated == (ms >= recovery_ms));
        }
        assert(FastLED.shows == before.shows + 7);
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
    const bool ordinary = !strcmp(mode, "lost-reading") || !strcmp(mode, "lost-reading-four") ||
                          !strcmp(mode, "lost-reading-five") || !strcmp(mode, "lost-reading-six");
    int losses = 0;
    if (!strcmp(mode, "lost-low")) losses = 1;
    if (!strcmp(mode, "lost-low-twice")) losses = 2;
    if (!strcmp(mode, "lost-low-thrice") || !strcmp(mode, "lost-reading")) losses = 3;
    if (!strcmp(mode, "lost-low-four") || !strcmp(mode, "lost-reading-four")) losses = 4;
    if (!strcmp(mode, "lost-low-five") || !strcmp(mode, "lost-reading-five")) losses = 5;
    if (!strcmp(mode, "lost-low-six") || !strcmp(mode, "lost-reading-six")) losses = 6;
    if (!strcmp(mode, "lost-low-seven")) losses = 7;
    cfg.glucose_only_when_low = !ordinary && (!strcmp(mode, "low") || losses > 0);
    reading.valid = true;
    reading.glucose = 120;
    reading.force_mode = -1;
    display_init();
    engine_init();
    frame(6000);
    frame(600);
    frame(600);
    if (!strcmp(mode, "lost-flash")) {
        test_lost_flash(2);
        test_lost_flash(3);
        return 0;
    }
    if (!strcmp(mode, "reading-during-flash")) {
        test_reading_during_flash(5);
        test_reading_during_flash(6);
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
        if (i == 10000 && (cfg.glucose_only_when_low || ordinary)) {
            reading.glucose = ordinary ? 135 : 58;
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
