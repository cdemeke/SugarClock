// Compiled by compare-notifications.py with the production display and queue.
#include <algorithm>
#include <cassert>
#include <cstdio>
#include <cstring>
#include <random>
#include <vector>

static char screen[66];
static bool red;

void display_draw_text(const char* text, int x, int, uint16_t color) {
    if (engine_get_state() != STATE_NOTIFY_DISPLAY || frame_level != 255 || !brightness) return;
    if (x < 0 || x + 6 * (int)strlen(text) > 32) return;
    snprintf(screen, sizeof(screen), "%s", text);
    red = color == display_color(255, 0, 0);
}

static void step(int delta) {
    screen[0] = 0;
    now_ms += delta;
    notify_loop();
    engine_loop();
}

static void startClock() {
    cfg = {};
    cfg.brightness = 40;
    cfg.default_mode = 1;
    cfg.time_display_enabled = cfg.notify_enabled = cfg.notify_allow_buzzer = true;
    cfg.glucose_enabled = cfg.glucose_only_when_low = true;
    cfg.thresh_urgent_low = 65;
    cfg.thresh_urgent_high = 250;
    cfg.thresh_low = 80;
    cfg.stale_timeout_min = 20;
    cfg.poll_interval_sec = 60;
    reading.valid = true;
    reading.glucose = 110;
    reading.force_mode = -1;
    notify_init();
    engine_init();
    step(5500);
    step(600);
    step(600);
}

static void checkOverlap(int duration, bool hole, bool urgent) {
    std::vector<int> waits;
    for (int phase = 0; phase < 50; ++phase) {
        startClock();
        // Expire A while B is active. The control has no A.
        if (hole) notify_push("A", 2, false);
        for (int t = 0; t < 1000; t += 50) step(50);
        notify_push("B", 30, false);
        for (int t = 0; t < 2000; t += 50) step(50);
        assert(!strcmp(screen, "B"));
        now_ms += phase;
        notify_push("NEW", duration, urgent);
        for (int t = 50 - phase; t < duration * 1000; t += 50) {
            step(std::min(50, t));
            if (strcmp(screen, "NEW")) continue;
            assert(red == urgent);
            waits.push_back(t);
            break;
        }
        notify_dismiss();
    }
    std::sort(waits.begin(), waits.end());
    printf("duration=%d hole=%d urgent=%d delivered=%zu/50", duration, hole, urgent, waits.size());
    if (!waits.empty()) {
        size_t n = waits.size();
        printf(" median=%.1f max=%d", (waits[(n - 1) / 2] + waits[n / 2]) / 2., waits.back());
    }
    puts("");
}

int main() {
    for (int duration : {5, 60})
        for (bool hole : {false, true})
            for (bool urgent : {false, true}) checkOverlap(duration, hole, urgent);

    // The final series uses random intervals from 5 through 74 seconds.
    for (int every : {10, 20, 25, 30, 35, 45, 55, 65, 0}) {
        startClock();
        std::mt19937 rng(26);
        std::vector<int> times;
        int immediate = 0, urgent = 0;
        for (int i = 0; i < 600; ++i) {
            const int gap = every ? every : 5 + rng() % 70;
            char name[6];
            snprintf(name, sizeof(name), "%d", i);
            notify_push(name, 60, i % 5 == 0);
            int first = 0;
            for (int t = 50; t <= gap * 1000; t += 50) {
                step(50);
                if (strcmp(screen, name)) continue;
                assert(red == (i % 5 == 0));
                if (!first) first = t;
            }
            if (!first) continue;
            times.push_back(first);
            if (first <= 50) ++immediate;
            if (i % 5 == 0) ++urgent;
        }
        std::sort(times.begin(), times.end());
        const int shown = times.size();
        assert(shown > 0);
        printf("gap=%2d shown=%d/600 next-frame=%d urgent=%d/120 p50=%d p95=%d\n",
               every, shown, immediate, urgent, times[(shown - 1) / 2], times[(shown * 95 - 1) / 100]);
    }
}
