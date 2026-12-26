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
    const bool lose_low = !strcmp(mode, "lost-low");
    cfg.glucose_only_when_low = !strcmp(mode, "low") || lose_low;
    reading.valid = true;
    reading.glucose = 120;
    reading.force_mode = -1;
    display_init();
    engine_init();
    frame(6000);
    frame(600);
    frame(600);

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
            if (lose_low) FastLED.drops_remaining = 1;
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
