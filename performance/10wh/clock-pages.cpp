// Sweep the arrival phase, including requests between the 50 ms render ticks.
#define main original_fixture_main
#include "fixture.cpp"
#undef main
#include <algorithm>
#include <vector>

using Samples = std::vector<int>;
static void report(const char* name, Samples& values) {
    std::sort(values.begin(), values.end());
    assert(!values.empty());
    printf("%s n=%zu median=%.1f p95=%d ms\n", name, values.size(),
           (values[(values.size()-1)/2] + values[values.size()/2]) / 2.0, values[values.size()*95/100]);
}

static void start(bool server, int period, int phase, bool boot = false) {
    cfg = {};
    cfg.glucose_enabled = cfg.time_display_enabled = cfg.date_on_time_screen = true;
    cfg.color_clock = 0xffffff;
    cfg.brightness = 40;
    cfg.stale_timeout_min = 20;
    cfg.thresh_low = 80;
    cfg.thresh_urgent_low = 65;
    cfg.thresh_urgent_high = 250;
    reading = {};
    reading.valid = true;
    reading.glucose = 110;
    reading.force_mode = -1;
    has_server = server;
    now_ms = boot ? 0 : (now_ms / period + 3) * period + phase - phase % 50;
    engine_init();
    if (!boot) {
        tick(5000);
        settle();
        tick(period - 6250);
    }
}

static void prompt(bool boot) {
    Samples first, ip, full;
    const char address[] = "Visit 192.168.100.200";
    const int length = sizeof(address) - 1;
    const int period = (length * 6 + MATRIX_WIDTH) * 80;
    WiFi.ip = IPAddress(192, 168, 100, 200);
    for (int phase = 0; phase < (boot ? 1 : period); ++phase) {
        start(!boot, period, phase, boot);
        has_server = false;
        int next = 0, digit = 6;
        for (int t = 50 - phase % 50; t < 35000; t += 50) {
            drawn_text_x = -999;
            tick();
            if (engine_get_state() != STATE_NO_CFG || frame_level * brightness < 128) continue;
            assert(!strcmp(drawn_text, address));
            if (drawn_text_x >= 0 && drawn_text_x + 29 <= MATRIX_WIDTH && first.size() == size_t(phase))
                first.push_back(t);
            auto visible = [](int k) {
                int x = drawn_text_x + 6 * k;
                return x >= 0 && x + 5 <= MATRIX_WIDTH;
            };
            while (digit < length && visible(digit)) ++digit;
            if (digit == length && ip.size() == size_t(phase)) ip.push_back(t);
            while (next < length && visible(next)) ++next;
            if (next == length) { full.push_back(t); break; }
        }
        assert(first.size() == size_t(phase + 1) && first.size() == full.size() && ip.size() == full.size());
    }
    printf("%s, over 15s=%ld\n", boot ? "Boot" : "Return",
           long(std::count_if(full.begin(), full.end(), [](int t){return t > 15000;})));
    report("Visit", first);
    report("IP", ip);
    report("Complete prompt", full);
}

static void clock_turn(bool automatic) {
    Samples times;
    int dark = 0, missed = 0, dates = 0;
    for (int phase = 0; phase < 10000; ++phase) {
        start(true, 10000, phase);
        if (automatic) {
            assert(engine_toggle_mode());
            tick();
            assert(engine_get_state() == STATE_TREND_DISPLAY);
            cfg.auto_cycle_enabled = true;
            cfg.auto_cycle_sec = 3;
            last_cycle_ms = now_ms - 3000;
        } else assert(engine_toggle_mode_prev());
        bool lit = false, complete = false, date = false;
        for (int t = 50 - phase % 50; t < (automatic ? 3000 : 10000); t += 50) {
            tick();
            if (engine_get_state() == STATE_TIME_DISPLAY && frame_level * brightness >= 128) {
                lit = true;
                if (!complete && frame_level == 255) { times.push_back(t); complete = true; }
            }
            if (engine_get_state() == STATE_DATE_DISPLAY && frame_level == 255) date = true;
        }
        dark += !lit;
        missed += !complete;
        dates += date;
    }
    printf("Never lit=%d no full Time=%d full Date=%d\n", dark, missed, dates);
    report(automatic ? "Automatic, full Time" : "Manual, full Time", times);
}

int main() {
    prompt(true);
    prompt(false);
    clock_turn(false);
    clock_turn(true);
}
