// Reuse the engine and display spies without running the rest of the host suite.
#define main low_glucose_main
#include "tests/test_low_glucose.cpp"
#undef main
#include <algorithm>
#include <vector>

static void report(std::vector<int> times, int misses) {
    assert(times.size() == 50);
    std::sort(times.begin(), times.end());
    printf(" median_ms=%.1f p95_ms=%d misses=%d/50\n",
           (times[24] + times[25]) * 0.5, times[47], misses);
}

static void firstPet(int seconds, int screens, int tickMs) {
    std::vector<int> times;
    int misses = 0;
    for (int phase = 0; phase < 50; ++phase) {
        cfg = {};
        cfg.time_display_enabled = cfg.ambient_enabled = cfg.auto_cycle_enabled = true;
        cfg.default_mode = 3;
        cfg.timer_enabled = cfg.stopwatch_enabled = screens >= 4;
        cfg.countdown_enabled = screens >= 5;
        cfg.auto_cycle_sec = seconds;
        cfg.brightness = 40;
        last_cycle_ms = 0;
        now_ms += 100;
        engine_init();
        assert(toggle_count == screens);
        const int offset = phase * tickMs / 50;
        now_ms += offset;
        for (int t = tickMs + offset; t < 60000; t += tickMs) {
            tick(tickMs);
            if (engine_get_state() == STATE_AMBIENT_CREATURE_DISPLAY && frame_level == 255) {
                times.push_back(t - 3000);  // Exclude the startup splash.
                if (t > 4500) ++misses;  // Allow the usual 1.2 s fade plus 300 ms.
                break;
            }
        }
    }
    printf("pet seconds=%d screens=%d tick_ms=%d", seconds, screens, tickMs);
    report(times, misses);
}

static void manualReading(int seconds, bool showDelta, bool change) {
    std::vector<int> times;
    int misses = 0, flashes = 0;
    for (int phase = 0; phase < 50; ++phase) {
        cfg = {};
        cfg.time_display_enabled = cfg.glucose_enabled = cfg.auto_cycle_enabled = true;
        cfg.auto_cycle_sec = seconds;
        cfg.stale_timeout_min = 20;
        cfg.thresh_low = 80;
        cfg.thresh_urgent_low = 65;
        cfg.thresh_urgent_high = 250;
        cfg.brightness = 40;
        cfg.show_delta = showDelta;
        reading = {};
        reading.force_mode = -1;
        connected = ever_received = reading.valid = true;
        reading.glucose = 110;
        age_ms = last_cycle_ms = last_seen_glucose = 0;
        delta_flash_active = false;
        now_ms += 100;
        engine_init();
        for (int t = 0; t < 6100; t += 50) tick();
        for (int n = 0; n < toggle_count && user_mode != STATE_TIME_DISPLAY; ++n)
            engine_toggle_mode();
        assert(user_mode == STATE_TIME_DISPLAY);
        tick();
        for (int t = 0; t < 1500; t += 50) tick();
        reading.glucose = change ? 105 : 110;
        now_ms += phase;
        engine_toggle_mode();
        delta_frames = 0;
        int lag = -1;
        for (int t = 50 - phase; t < 18000; t += 50) {
            drawn_glucose = 0;
            tick(t == 50 - phase ? t : 50);
            if (lag < 0 && engine_get_state() == STATE_GLUCOSE_DISPLAY &&
                drawn_glucose == reading.glucose && frame_level == 255) lag = t;
        }
        assert(lag >= 0);
        flashes += delta_frames;
        if (lag >= seconds * 1000) ++misses;
        times.push_back(lag);
    }
    printf("manual seconds=%d delta=%d changed=%d delta_frames=%.1f",
           seconds, showDelta, change, flashes / 50.0);
    report(times, misses);
}

int main() {
    for (int seconds : {3, 4, 10})
        for (int screens : {2, 4, 5}) firstPet(seconds, screens, 50);
    for (int tickMs : {100, 200, 500}) firstPet(4, 4, tickMs);
    for (int seconds : {3, 10})
        for (bool enabled : {false, true})
            for (bool changed : {false, true}) manualReading(seconds, enabled, changed);
}
