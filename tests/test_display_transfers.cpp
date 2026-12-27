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

static void test_message_replacement() {
    strcpy(reading.message, "OK");
    for (int i = 0; i < 40; ++i) frame(50);
    assert(engine_get_state() == STATE_MESSAGE_DISPLAY);
    const auto old = FastLED;

    // A replacement in the same state has no fade to resend it. Three
    // missed transfers used to leave the old text visible for 650 ms.
    strcpy(reading.message, "STOP");
    FastLED.drops_remaining = 3;
    for (int i = 1; i <= 7; ++i) {
        frame(50);
        assert(FastLED.shows == old.shows + i);
        const bool changed = memcmp(old.last, FastLED.last, sizeof(old.last)) != 0;
        assert(changed == (i > 3));
    }
    frame(50);
    assert(FastLED.shows == old.shows + 7);
}

static void test_short_clock_pages() {
    cfg.auto_brightness = false;
    cfg.brightness = 1;
    engine_force_state(STATE_TREND_DISPLAY);
    for (int i = 0; i < 40; ++i) frame(50);
    cfg.date_on_time_screen = cfg.auto_cycle_enabled = true;
    cfg.auto_cycle_sec = 3;
    engine_reset_auto_cycle();

    // Isolate each page from the rotation timer. At brightness 1 the
    // first visible step is also the last brightness change in the fade.
    for (DisplayState page : {STATE_TIME_DISPLAY, STATE_DATE_DISPLAY}) {
        engine_force_state(page);
        frame(50);
        frame(600);
        frame(300);
        assert(engine_get_state() == page && FastLED.brightness == 0);
        const int before = FastLED.shows;
        FastLED.drops_remaining = 6;
        for (int attempt = 1; attempt <= 7; ++attempt) {
            frame(50);
            assert(FastLED.shows == before + attempt);
            assert(FastLED.brightness == (attempt == 7 ? 1 : 0));
        }
    }
}

static void test_stalled_startup() {
    cfg.auto_brightness = false;
    cfg.brightness = 1;
    reading.valid = ever_received = false;
    display_init();
    engine_init();
    frame(6000);
    frame(600);
    frame(600);
    assert(engine_get_state() == STATE_NO_DATA);

    reading.valid = ever_received = true;
    cfg.auto_cycle_enabled = true;
    cfg.auto_cycle_sec = 3;
    engine_reset_auto_cycle();
    frame(50);
    frame(600);
    frame(300);
    assert(engine_get_state() == STATE_GLUCOSE_DISPLAY && FastLED.brightness == 0);

    // The first visible step already has the final brightness. Stall after
    // two losses so the third attempt is also the periodic refresh.
    const int before = FastLED.shows;
    FastLED.drops_remaining = 6;
    for (int attempt = 1; attempt <= 7; ++attempt) {
        frame(attempt == 3 ? 600 : 50);
        assert(FastLED.shows == before + attempt);
        assert(FastLED.brightness == (attempt == 7 ? 1 : 0));
    }
    frame(350);
    assert(FastLED.shows == before + 7);
    frame(50); // 600 ms since the third attempt.
    assert(FastLED.shows == before + 8);
    frame(50);
    assert(FastLED.shows == before + 8);
}

static void test_panel_reset() {
    cfg.use_mmol = true;
    cfg.alert_enabled = true;
    cfg.alert_low = 70;
    cfg.alert_high = 250;
    cfg.alert_snooze_min = 1;
    reading.glucose = 57;
    reading.timestamp = 1000;
    frame(50);
    for (int i = 0; i < 7; ++i) frame(50);
    assert(buzzer_active_alarm() == ALARM_URGENT);

    // Only the panel loses its pixels. The driver's output buffer is intact.
    auto expect_restore = [] {
        const auto before = FastLED;
        for (auto& pixel : FastLED.last) pixel = {};
        assert(memcmp(before.last, FastLED.last, sizeof(before.last)) != 0);
        frame(50);
        assert(FastLED.shows == before.shows + 1);
        assert(memcmp(before.last, FastLED.last, sizeof(before.last)) == 0);
        frame(50);
        assert(FastLED.shows == before.shows + 1); // No continuous forcing.
    };

    reading.glucose = 58; // Both values display as 3.2 mmol/L.
    expect_restore();
    reading.timestamp += 300; // New sample, same value.
    expect_restore();
    reading.timestamp = 0;
    reading.received_at_ms = now_ms;
    frame(50);
    reading.received_at_ms += 100;
    expect_restore();

    reading.glucose = 253;
    frame(50);
    for (int i = 0; i < 7; ++i) frame(50);
    assert(buzzer_active_alarm() == ALARM_WARNING);
    reading.glucose = 254; // Both values display as 14.1 mmol/L.
    expect_restore();

    engine_snooze_alerts();
    frame(59950);
    assert(buzzer_active_alarm() == ALARM_NONE);
    expect_restore(); // Warning resumes with no brightness or sample change.
    assert(buzzer_active_alarm() == ALARM_WARNING);

    cfg.color_stale = 0x390E3B;
    age_ms = NO_DATA_ALARM_MS - 1000;
    frame(50);
    frame(600);
    frame(600);
    for (int i = 0; i < 7; ++i) frame(50);
    assert(buzzer_active_alarm() == ALARM_NONE);
    age_ms = NO_DATA_ALARM_MS;
    expect_restore(); // The stale screen stays the same when the alarm starts.
    assert(buzzer_active_alarm() == ALARM_TECHNICAL);
}

static void test_glucose_reset() {
    cfg.auto_brightness = false;
    cfg.brightness = 1;
    reading.trend = TREND_FLAT;
    for (int i = 0; i < 8; ++i) frame(50);
    frame(600);
    const auto glucose = FastLED;
    assert(glucose.brightness == 1);

    // Long Left selects the same reading after only the panel lost power.
    for (auto& pixel : FastLED.last) pixel = {};
    assert(memcmp(glucose.last, FastLED.last, sizeof(glucose.last)) != 0);
    engine_clear_force();
    engine_set_default_mode(STATE_GLUCOSE_DISPLAY);
    assert(FastLED.shows == glucose.shows);
    frame(50);
    assert(FastLED.shows == glucose.shows + 1);
    assert(memcmp(glucose.last, FastLED.last, sizeof(glucose.last)) == 0);
    frame(50);
    assert(FastLED.shows == glucose.shows + 1);

    cfg.auto_cycle_enabled = true;
    cfg.auto_cycle_sec = 10;
    engine_reset_auto_cycle();
    frame(9350);
    frame(600); // Periodic refresh just before rotation.
    const int before = FastLED.shows;
    for (auto& pixel : FastLED.last) pixel = {};
    frame(50);
    assert(engine_get_user_mode() == STATE_TREND_DISPLAY);
    assert(engine_get_state() == STATE_GLUCOSE_DISPLAY);
    assert(FastLED.shows == before + 1 && FastLED.brightness == 1);
    assert(memcmp(glucose.last, FastLED.last, sizeof(glucose.last)) == 0);
    frame(50);
    assert(FastLED.shows == before + 1);
    frame(550);
    assert(engine_get_state() == STATE_TREND_DISPLAY && FastLED.brightness == 0);
    frame(600);
    assert(FastLED.brightness == 1);
}

static void test_night_snooze() {
    cfg.night_mode_enabled = true;
    cfg.night_start_hour = 10; // Fixture clock is noon.
    cfg.night_end_hour = 14;
    cfg.night_brightness = 1;
    cfg.alert_enabled = true;
    cfg.alert_high = 250;
    cfg.alert_low = 70;
    cfg.alert_snooze_min = 1;
    reading.glucose = 254;
    for (int i = 0; i < 8; ++i) frame(50);
    assert(buzzer_active_alarm() == ALARM_WARNING);
    frame(600); // Start a fresh periodic interval.
    const auto panel = FastLED;
    assert(panel.brightness == 1);
    frame(500);
    for (auto& pixel : FastLED.last) pixel = {};
    assert(memcmp(panel.last, FastLED.last, sizeof(panel.last)) != 0);
    engine_snooze_alerts();
    assert(FastLED.shows == panel.shows); // Wait for composition.
    frame(50);
    assert(buzzer_active_alarm() == ALARM_NONE);
    assert(FastLED.shows == panel.shows + 1 && FastLED.brightness == 1);
    assert(memcmp(panel.last, FastLED.last, sizeof(panel.last)) == 0);
    // Another silent reset after snooze must still recover at the old deadline.
    for (auto& pixel : FastLED.last) pixel = {};
    frame(50);
    assert(FastLED.shows == panel.shows + 2);
    assert(memcmp(panel.last, FastLED.last, sizeof(panel.last)) == 0);
    frame(50);
    assert(FastLED.shows == panel.shows + 2);

    // At zero brightness only an urgent pulse should light the panel.
    cfg.night_brightness = 0;
    reading.glucose = 57;
    frame(60000); // Snooze expires.
    assert(buzzer_active_alarm() == ALARM_URGENT && FastLED.brightness == 0);
    alarm_output_on = true;
    frame(1);
    assert(FastLED.brightness == 200);
    engine_snooze_alerts();
    alarm_output_on = false;
    frame(1);
    assert(FastLED.brightness == 0);
    cfg.night_mode_enabled = false;
    frame(50);
    assert(FastLED.brightness == 40);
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
    if (!strcmp(mode, "stalled-startup")) {
        test_stalled_startup();
        return 0;
    }
    display_init();
    engine_init();
    frame(6000);
    frame(600);
    frame(600);
    if (!strcmp(mode, "message-replacement")) {
        test_message_replacement();
        return 0;
    }
    if (!strcmp(mode, "short-clock")) {
        test_short_clock_pages();
        return 0;
    }
    if (!strcmp(mode, "panel-reset")) {
        test_panel_reset();
        return 0;
    }
    if (!strcmp(mode, "glucose-reset")) {
        test_glucose_reset();
        return 0;
    }
    if (!strcmp(mode, "night-snooze")) {
        test_night_snooze();
        return 0;
    }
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
