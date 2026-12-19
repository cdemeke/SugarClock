// Host probe for the demo/companion parity tests. Capture before driver clipping.
#include "glucose_render.h"
#include "display.h"
#include <cassert>
#include <cstdio>
#include <cstring>

static char frame[257];
static uint16_t expected_color;
void display_clear() { memset(frame, '.', 256); }
void display_draw_pixel(int x, int y, uint16_t color) {
    assert(x >= 0 && x < 32 && y >= 0 && y < 8);
    assert(color == expected_color && frame[y*32+x] == '.');
    frame[y*32+x] = '#';
}
void display_draw_trend(int trend, int x, int y, uint16_t color) {
    assert(trend >= 0 && trend < TREND_UNKNOWN);
    for (int row = 0; row < 7; ++row)
        for (int col = 0; col < 5; ++col)
            if (TREND_BITMAPS[trend][row] & (16 >> col))
                display_draw_pixel(x + col, y + row, color);
}
void display_draw_text(const char*, int, int, uint16_t) { assert(false); }
int display_draw_glucose(int, uint16_t, bool) { assert(false); return 0; }
void display_set_brightness(uint8_t) {}
void display_show() {}
uint16_t display_color(uint8_t r, uint8_t g, uint8_t b) {
    assert(r == 128 && g == 128 && b == 128);
    return 2;
}
int main() {
    AppConfig cfg{};
    cfg.show_delta = true;
    cfg.color_stale = 0x808080;
    GlucoseReading r{};
    r.valid = r.delta_valid = true;
    int trend, mmol;
    while (scanf("%d%d%d%d", &r.glucose, &trend, &r.delta, &mmol) == 4) {
        cfg.use_mmol = mmol;
        r.trend = static_cast<TrendType>(trend);
        expected_color = 1;
        glucose_draw_reading(r, cfg, expected_color);
        char fresh[257];
        memcpy(fresh, frame, sizeof(frame));
        expected_color = 2;
        glucose_render_stale(r, cfg, 50);
        assert(strcmp(fresh, frame) == 0);
        puts(frame);
    }
}
