#include "glucose_render.h"
#include "display.h"
#include "glucose_format.h"
#include "compact_digits.h"
#include <string.h>

namespace {
// Three-digit changes need a narrower value and arrow. Keep the value seven
// rows high and the sign explicit, even for a two-digit mmol/L change.
constexpr uint8_t narrow_digits[10][7] = {
    {7,5,5,5,5,5,7}, {2,6,2,2,2,2,7}, {7,1,1,7,4,4,7},
    {7,1,1,7,1,1,7}, {5,5,5,7,1,1,1}, {7,4,4,7,1,1,7},
    {7,4,4,7,5,5,7}, {7,1,1,2,2,2,2}, {7,5,5,7,5,5,7},
    {7,5,5,7,1,1,7}
};
constexpr uint8_t narrow_arrows[TREND_UNKNOWN][7] = {
    {2,5,2,5,2,2,2}, {2,7,2,2,2,2,2}, {0,4,2,7,2,4,0},
    {2,2,2,2,2,7,2}, {2,2,2,5,2,5,2}, {0,7,3,5,4,0,0}, {0,0,4,5,3,7,0}
};

void glyph(const uint8_t* rows, int x, int y, int width, int height, uint16_t color) {
    for (int row = 0; row < height; ++row)
        for (int col = 0; col < width; ++col)
            if (rows[row] & (1 << (width - col - 1)))
                display_draw_pixel(x + col, y + row, color);
}

int number(const char* text, int x, int width, bool small, uint16_t color) {
    const uint8_t plus[] = {0,2,7,2,0}, minus[] = {0,0,7,0,0};
    for (; *text; ++text) {
        if (*text == '.') {
            // Place the decimal just below the baseline in the inter-digit gap.
            display_draw_pixel(x - 1, small ? 6 : 7, color);
            continue;
        }
        const int d = *text - '0';
        const uint8_t* rows = *text == '+' ? plus : *text == '-' ? minus :
            small ? compact_digits::small_digits[d] :
            width == 4 ? compact_digits::tall_digits[d] : narrow_digits[d];
        glyph(rows, x, small ? 1 : 0, width, small ? 5 : 7, color);
        x += width + 1;
    }
    return x;
}
} // namespace

void glucose_draw_reading(const GlucoseReading& r, const AppConfig& cfg, uint16_t color) {
    if (!cfg.show_delta || !r.delta_valid || r.delta < -999 || r.delta > 999 ||
        r.glucose < 1 || r.glucose > 999) {
        int x = display_draw_glucose(r.glucose, color, cfg.use_mmol);
        display_draw_trend(r.trend, x, 0, color);
        return;
    }

    char value[8], change[8];
    format_glucose_value(value, sizeof(value), r.glucose, cfg.use_mmol);
    format_glucose_delta(change, sizeof(change), r.delta, cfg.use_mmol);
    const int digits = strlen(value) - cfg.use_mmol;
    const int delta_width = (strlen(change) - cfg.use_mmol) * 4 - 1;
    // 14 + 1 + 5 + 1 + 11 = 32. For ±100: 11 + 1 + 3 + 1 + 15 = 31.
    const bool narrow = digits == 3 && delta_width == 15;
    const int width = narrow ? 3 : 4;
    const bool arrow = static_cast<unsigned>(r.trend) < TREND_UNKNOWN;
    const int arrow_width = arrow ? (narrow ? 3 : 5) : 0;
    const int total = digits * (width + 1) + arrow_width + 1 + delta_width;
    display_clear();
    int x = number(value, (32 - total) / 2, width, false, color);
    if (arrow) {
        if (narrow) glyph(narrow_arrows[r.trend], x, 0, 3, 7, color);
        else display_draw_trend(r.trend, x, 0, color);
    }
    number(change, x + arrow_width + 1, 3, true, color);
}

void glucose_render_stale(const GlucoseReading& reading, const AppConfig& config,
                          uint8_t brightness) {
    display_set_brightness(brightness);
    const uint32_t packed = config.color_stale;
    const uint16_t color = display_color((packed >> 16) & 0xFF,
                                        (packed >> 8) & 0xFF, packed & 0xFF);
    if (!reading.valid) {
        display_clear();
        display_draw_text("---", 7, 0, color);
    } else {
        glucose_draw_reading(reading, config, color);
    }
    display_show();
}
