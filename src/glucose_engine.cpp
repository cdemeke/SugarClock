#include "glucose_engine.h"
#include "glucose_freshness.h"
#include "glucose_render.h"
#include "hardware_pins.h"
#include "display.h"
#include "config_manager.h"
#include "wifi_manager.h"
#include <WiFi.h>
#include "http_client.h"
#include "time_engine.h"
#include "trend_arrows.h"
#include "weather_client.h"
#include "weather_render.h"
#include "ambient_fish.h"
#include "buzzer.h"
#include "timer_engine.h"
#include "notify_engine.h"
#include "sysmon_engine.h"
#include "countdown_engine.h"
#include "net_check.h"
#include "sensors.h"
#include <Arduino.h>
#include <atomic>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>

#define FAILURE_STALE_COUNT    5
#define FAILURE_NODATA_COUNT   10

static DisplayState current_state = STATE_BOOT;
static DisplayState forced_state = STATE_BOOT;
static bool state_forced = false;
static DisplayState default_mode = STATE_GLUCOSE_DISPLAY;
static DisplayState user_mode = STATE_GLUCOSE_DISPLAY;
// Weather was the requested startup screen but had no reading yet at boot.
static bool weather_startup_pending = false;
static char message_buf[128] = "";
static char connection_info_buf[96] = "";
static bool connection_info_visible = false;
static unsigned long connection_info_expires_ms = 0;
static unsigned long last_render_ms = 0;
static unsigned long boot_start_ms = 0;

// Delta display flash
static int last_seen_glucose = 0;
static unsigned long delta_flash_start_ms = 0;
static unsigned long delta_flash_delay_ms = 0;
static bool delta_flash_active = false;
#define DELTA_FLASH_DURATION_MS 3000
#define MANUAL_GLUCOSE_HOLD_MS 1000
#define CONNECTION_INFO_TIMEOUT_MS 30000

// Buzzer alarm state. Snooze stores its start, not its end, so the
// comparison stays correct when millis() wraps around.
static bool alert_snoozed = false;
static unsigned long alert_snooze_start_ms = 0;

#define RENDER_INTERVAL_MS 50   // ~20 FPS keeps fades smooth without blocking other work
#define DISPLAY_FADE_MS    600  // slow fade out, swap frame, then fade in

enum TransitionPhase {
    TRANSITION_NONE,
    TRANSITION_FADE_OUT,
    TRANSITION_FADE_IN
};

static TransitionPhase transition_phase = TRANSITION_NONE;
static DisplayState transition_target = STATE_BOOT;
static unsigned long transition_started_ms = 0;
static uint8_t transition_level = 255;
static uint8_t transition_start_level = 255;

// Someone just chose a screen, so show it without fading. Set last by the
// navigation functions, which can run on the web server's task.
static std::atomic<bool> manual_navigation{false};

// Helper: convert uint32_t packed RGB to 16-bit display color
static uint16_t color_from_uint32(uint32_t c) {
    return display_color((c >> 16) & 0xFF, (c >> 8) & 0xFF, c & 0xFF);
}

// The icon renderer uses elapsed time, independent of render frame rate. Unsigned
// subtraction keeps normal uptime rollover safe; gaps restart at a clean frame.
static WeatherAnimationState weather_animation = {};
static TaskHandle_t engine_task = nullptr;

static void draw_weather_content(uint32_t now) {
    const AppConfig& cfg = config_get();
    const uint16_t color = color_from_uint32(cfg.color_weather);
    if (!weather_has_data()) {
        // Missing key and pending fetch are reported in the web UI, not here.
        weather_animation_reset(weather_animation);
        return;
    }

    const WeatherReading& wx = weather_get_reading();
    weather_render(wx.temp, cfg.weather_use_f, wx.condition_id,
                   weather_animation_elapsed(weather_animation, wx.condition_id, now), color);
}

bool engine_low_glucose_lock_active() {
    const AppConfig& cfg = config_get();
    const GlucoseReading& reading = http_get_reading();
    if (!cfg.glucose_enabled || !cfg.glucose_only_when_low || !reading.valid) return false;

    // Match urgent-glucose freshness rules, but allow AP setup to take over.
    // Brief WiFi drops and cached reachability failures do not invalidate a
    // fresh glucose reading. Demo readings do not depend on connectivity.
    if (cfg.data_source != 2) {
        const unsigned long stale_ms = (unsigned long)cfg.stale_timeout_min * 60000UL;
        if (http_time_since_last_reading() >= stale_ms ||
            http_get_failure_count() >= FAILURE_STALE_COUNT ||
            wifi_is_ap_mode()) {
            return false;
        }
    }

    // Defensive: configuration does not require these thresholds to be ordered.
    return reading.glucose < cfg.thresh_low || reading.glucose < cfg.thresh_urgent_low;
}

// Refresh a complete compact frame before the weather worker starts, using the
// same numeric rounding, layout, and current fade level as normal rendering.
static void on_weather_pre_fetch() {
    // Only the engine's task may touch animation state or the LED buffer;
    // it keeps rendering normally while the HTTPS worker is fetching.
    if (xTaskGetCurrentTaskHandle() != engine_task) return;
    weather_animation_reset(weather_animation);
    if (current_state == STATE_WEATHER_DISPLAY) {
        display_clear();
        display_set_transition_level(transition_level);
        draw_weather_content(static_cast<uint32_t>(millis()));
        display_show();
    }
}

// Data-driven toggle order
static DisplayState toggle_order[12];
static int toggle_count = 0;
static int toggle_index = 0;
static volatile bool toggle_rebuild_pending = false;

// Auto-cycle timer
static unsigned long last_cycle_ms = 0;

void engine_rebuild_toggle_order() {
#ifdef ARDUINO_ARCH_ESP32
    // Web/BLE handlers run on other FreeRTOS tasks; defer mutation of
    // toggle_order and user_mode to engine_loop() so Core 1 never sees a
    // half-rebuilt list or flickers mid-transition.
    if (engine_task != nullptr && xTaskGetCurrentTaskHandle() != engine_task) {
        toggle_rebuild_pending = true;
        return;
    }
#endif
    AppConfig& cfg = config_get();
    toggle_count = 0;
    if (cfg.glucose_enabled) {
        toggle_order[toggle_count++] = STATE_GLUCOSE_DISPLAY;
        toggle_order[toggle_count++] = STATE_TREND_DISPLAY;
    }
    if (cfg.time_display_enabled) toggle_order[toggle_count++] = STATE_TIME_DISPLAY;
    // Never cycle into a permanent loading placeholder when weather is unconfigured
    // or its first fetch failed. The periodic rebuild admits it once data arrives.
    if (cfg.weather_enabled && weather_has_data()) toggle_order[toggle_count++] = STATE_WEATHER_DISPLAY;
    if (cfg.ambient_enabled) toggle_order[toggle_count++] = STATE_AMBIENT_CREATURE_DISPLAY;
    if (cfg.timer_enabled) toggle_order[toggle_count++] = STATE_TIMER_DISPLAY;
    if (cfg.stopwatch_enabled) toggle_order[toggle_count++] = STATE_STOPWATCH_DISPLAY;
    if (cfg.sysmon_enabled && sysmon_has_data()) toggle_order[toggle_count++] = STATE_SYSMON_DISPLAY;
    if (cfg.countdown_enabled) toggle_order[toggle_count++] = STATE_COUNTDOWN_DISPLAY;

    if (!toggle_count) toggle_order[toggle_count++] = STATE_TIME_DISPLAY;

    if (weather_startup_pending && (cfg.default_mode != 2 || !cfg.weather_enabled)) {
        weather_startup_pending = false;
    } else if (weather_startup_pending && weather_has_data()) {
        weather_startup_pending = false;
        default_mode = STATE_WEATHER_DISPLAY;
        user_mode = STATE_WEATHER_DISPLAY;
    }

    // Reset toggle_index to match current user_mode
    for (int i = 0; i < toggle_count; i++) {
        if (toggle_order[i] == user_mode) {
            toggle_index = i;
            return;
        }
    }
    toggle_index = 0;
    user_mode = toggle_order[0];
}

// Get color for glucose value using custom theme colors from config
static uint16_t themed_glucose_color(int mg_dl, const AppConfig& cfg) {
    uint32_t c;
    if (mg_dl < cfg.thresh_urgent_low) {
        c = cfg.color_urgent_low;
    } else if (mg_dl < cfg.thresh_low) {
        c = cfg.color_low;
    } else if (mg_dl <= cfg.thresh_high) {
        c = cfg.color_in_range;
    } else if (mg_dl <= cfg.thresh_urgent_high) {
        c = cfg.color_high;
    } else {
        c = cfg.color_urgent_high;
    }
    return display_color((c >> 16) & 0xFF, (c >> 8) & 0xFF, c & 0xFF);
}

// Check if currently in night mode hours
static bool is_night_mode() {
    AppConfig& cfg = config_get();
    if (!cfg.night_mode_enabled) return false;
    if (!time_is_available()) return false;

    int hour = time_get_hour();
    if (cfg.night_start_hour > cfg.night_end_hour) {
        // Wraps midnight: e.g., 22 to 7
        return (hour >= cfg.night_start_hour || hour < cfg.night_end_hour);
    } else {
        // Same day: e.g., 1 to 6
        return (hour >= cfg.night_start_hour && hour < cfg.night_end_hour);
    }
}

// Get effective brightness considering night mode
static uint8_t effective_brightness() {
    AppConfig& cfg = config_get();
    if (is_night_mode()) {
        return cfg.night_brightness;
    }
    if (cfg.auto_brightness) {
        return sensors_get_auto_brightness();
    }
    return cfg.brightness;
}

static bool alert_snooze_active() {
    if (!alert_snoozed) return false;
    const unsigned long length_ms = (unsigned long)config_get().alert_snooze_min * 60000UL;
    if (millis() - alert_snooze_start_ms < length_ms) return true;
    alert_snoozed = false;
    return false;
}

#define NO_DATA_ALARM_MS (30UL * 60UL * 1000UL)  // technical alarm after 30 min
#define ALARM_FLASH_BRIGHTNESS 200
static uint16_t shown_sweep_hz = 0;
static bool alarm_flash_on = false;

// Alarm due for the current reading, ignoring snooze.
static AlarmKind glucose_alarm_due() {
    AppConfig& cfg = config_get();
    if (!cfg.glucose_enabled || !cfg.alert_enabled) return ALARM_NONE;

    // Pushed data (source 2) never goes stale. Otherwise, once data has been
    // received, a long silence is itself an alarm.
    unsigned long age = http_time_since_last_reading();
    if (cfg.data_source != 2 && http_has_ever_received() && age >= NO_DATA_ALARM_MS) {
        return ALARM_TECHNICAL;
    }

    const GlucoseReading& reading = http_get_reading();
    if (!reading.valid) return ALARM_NONE;

    // Briefly stale data sounds nothing.
    unsigned long stale_ms = (unsigned long)cfg.stale_timeout_min * 60UL * 1000UL;
    int failures = http_get_failure_count();
    bool is_stale = (cfg.data_source != 2) && (age >= stale_ms || failures >= FAILURE_STALE_COUNT);
    if (is_stale) return ALARM_NONE;

    // Thresholds are not required to be ordered; urgent lows always escalate
    // when low alarms are active.
    const int mode = (cfg.alert_mode >= 0 && cfg.alert_mode <= 2) ? cfg.alert_mode : 0;
    const bool low_enabled = mode != 2;
    const bool high_enabled = mode != 1;
    if (low_enabled && reading.glucose < cfg.thresh_urgent_low) return ALARM_URGENT;
    if ((low_enabled && reading.glucose < cfg.alert_low) ||
        (high_enabled && reading.glucose > cfg.alert_high)) return ALARM_WARNING;
    return ALARM_NONE;
}

static AlarmKind select_alarm() {
    return alert_snooze_active() ? ALARM_NONE : glucose_alarm_due();
}

// True while a glucose alarm or a sound test can be silenced by the button.
bool engine_alert_sounding() {
    return select_alarm() != ALARM_NONE || buzzer_test_active();
}

// Urgent alarms flash the display bright in time with each pulse, even in
// night mode. Runs every loop so the flash edges track the buzzer.
static void update_alarm_flash() {
    const bool on = buzzer_active_alarm() == ALARM_URGENT && buzzer_alarm_output_on();
    const uint8_t normal = effective_brightness();
    if (on) display_set_brightness(normal < ALARM_FLASH_BRIGHTNESS ? ALARM_FLASH_BRIGHTNESS : normal);
    if (on != alarm_flash_on) {
        alarm_flash_on = on;
        if (!on) display_set_brightness(normal);
        display_show();
    }
}

// Choose the glucose alarm and show the pitch of a running sweep test.
static void check_alerts() {
    const AppConfig& cfg = config_get();
    const AlarmStyle style = cfg.alarm_style >= 0 && cfg.alarm_style < ALARM_STYLE_COUNT
        ? (AlarmStyle)cfg.alarm_style : ALARM_STYLE_STEADY;
    const uint16_t hz = cfg.alarm_hz >= 200 && cfg.alarm_hz <= 8000 ? cfg.alarm_hz : ALARM_DEFAULT_HZ;
    buzzer_set_alarm(select_alarm(), hz, style);

    const uint16_t sweep_hz = buzzer_sweep_hz();
    if (sweep_hz != 0 && sweep_hz != shown_sweep_hz) {
        char text[16];
        snprintf(text, sizeof(text), "%u Hz", (unsigned)sweep_hz);
        notify_push(text, 2, false);
    }
    shown_sweep_hz = sweep_hz;
}

static bool urgent_glucose_reading_fresh(const AppConfig& cfg, const GlucoseReading& reading) {
    if (!cfg.glucose_enabled || !reading.valid) return false;

    if (cfg.data_source != 2) {
        unsigned long stale_ms = (unsigned long)cfg.stale_timeout_min * 60UL * 1000UL;
        if (http_time_since_last_reading() >= stale_ms ||
            http_get_failure_count() >= FAILURE_STALE_COUNT) {
            return false;
        }
    }

    return true;
}

static bool urgent_low_is_active() {
    AppConfig& cfg = config_get();
    const GlucoseReading& reading = http_get_reading();
    return urgent_glucose_reading_fresh(cfg, reading) &&
           reading.glucose < cfg.thresh_urgent_low;
}

static bool urgent_glucose_is_active() {
    AppConfig& cfg = config_get();
    const GlucoseReading& reading = http_get_reading();
    return urgent_glucose_reading_fresh(cfg, reading) &&
           (reading.glucose < cfg.thresh_urgent_low ||
            reading.glucose > cfg.thresh_urgent_high);
}

bool engine_urgent_glucose_active() {
    return urgent_glucose_is_active();
}

bool engine_urgent_low_active() {
    return urgent_low_is_active();
}

// Snooze alerts (called from button handler). Also stops a sound test; when
// only a test was playing, stopping it must not snooze real alarms.
void engine_snooze_alerts() {
    const bool testing = buzzer_test_active();
    if (testing) buzzer_test_stop();
    if (testing && glucose_alarm_due() == ALARM_NONE) {
        Serial.println("[ENGINE] Sound test stopped");
        return;
    }
    AppConfig& cfg = config_get();
    alert_snoozed = true;
    alert_snooze_start_ms = millis();
    buzzer_set_alarm(ALARM_NONE);
    Serial.printf("[ENGINE] Alerts snoozed for %d minutes\n", cfg.alert_snooze_min);
}

void engine_init() {
    engine_task = xTaskGetCurrentTaskHandle();
    current_state = STATE_BOOT;
    weather_animation_reset(weather_animation);
    boot_start_ms = millis();

    AppConfig& cfg = config_get();
    if (cfg.default_mode == 3 && cfg.ambient_enabled) {
        default_mode = STATE_AMBIENT_CREATURE_DISPLAY;
    } else if (cfg.default_mode == 2 && cfg.weather_enabled && weather_has_data()) {
        default_mode = STATE_WEATHER_DISPLAY;
    } else if (cfg.default_mode == 1 && cfg.time_display_enabled) {
        default_mode = STATE_TIME_DISPLAY;
    } else {
        default_mode = STATE_GLUCOSE_DISPLAY;
    }
    weather_startup_pending = cfg.default_mode == 2 && cfg.weather_enabled &&
                              default_mode != STATE_WEATHER_DISPLAY;
    user_mode = default_mode;
    transition_phase = TRANSITION_NONE;
    transition_target = STATE_BOOT;
    transition_level = 255;
    transition_start_level = 255;

    ambient_fish_init();

    engine_rebuild_toggle_order();

    // Keep the compact weather frame coherent during blocking HTTP calls
    weather_set_pre_fetch_callback(on_weather_pre_fetch);

    // Show initial boot frame (scrolling animation starts in engine_loop)
    display_clear();
    display_draw_text("SugarClock", MATRIX_WIDTH, 0, display_color(255, 255, 255));
    display_show();
}

// Delay only the delta from a manual visit. Measure both boundaries from
// the original flash start so returning or missing a frame cannot extend it.
static bool should_show_delta(const AppConfig& cfg, const GlucoseReading& reading,
                              bool is_stale, bool chose_glucose) {
    const unsigned long now = millis();
    if (now - delta_flash_start_ms >= DELTA_FLASH_DURATION_MS || is_stale) {
        delta_flash_active = false;
    }

    const bool manual = chose_glucose || (delta_flash_active && delta_flash_delay_ms != 0);
    // Don't let a deferred flash cover a low, urgent value or alarm, even
    // if it arrives during the hold. Snoozing changes sound only.
    if (last_seen_glucose == 0 || engine_low_glucose_lock_active() ||
        (manual && (!cfg.show_delta || reading.glucose < cfg.thresh_low ||
                    reading.glucose < cfg.thresh_urgent_low ||
                    reading.glucose > cfg.thresh_urgent_high ||
                    glucose_alarm_due() != ALARM_NONE))) {
        delta_flash_active = false;
        last_seen_glucose = reading.glucose;
        return false;
    }

    if (!is_stale && cfg.show_delta && reading.glucose != last_seen_glucose) {
        last_seen_glucose = reading.glucose;
        delta_flash_active = true;
        delta_flash_start_ms = now;
        delta_flash_delay_ms = 0;  // A new reading while visible flashes as usual.
    }

    if (!delta_flash_active) return false;
    const unsigned long elapsed = now - delta_flash_start_ms;
    if (chose_glucose) delta_flash_delay_ms = elapsed + MANUAL_GLUCOSE_HOLD_MS;
    return elapsed >= delta_flash_delay_ms;
}

static DisplayState evaluate_state() {
    AppConfig& cfg = config_get();
    unsigned long stale_ms = (unsigned long)cfg.stale_timeout_min * 60UL * 1000UL;

    // Fresh low glucose takes priority over other content and overrides.
    // Stale readings, repeated glucose fetch failures, or AP setup release it.
    if (engine_low_glucose_lock_active()) return STATE_GLUCOSE_DISPLAY;

    // Boot screen: scroll "SugarClock" across the display
    if (millis() - boot_start_ms < 3000) {
        return STATE_BOOT;
    }

    // Connection information is a user-requested overlay. Active
    // notifications and fresh urgent glucose readings still take priority.
    if (connection_info_visible &&
        (int32_t)(millis() - connection_info_expires_ms) >= 0) {
        connection_info_visible = false;
        last_cycle_ms = millis();
    }
    if (connection_info_visible) {
        if (cfg.notify_enabled && notify_has_active()) return STATE_NOTIFY_DISPLAY;
        if (urgent_glucose_is_active()) return STATE_GLUCOSE_DISPLAY;
        return STATE_CONNECTION_INFO_DISPLAY;
    }

    if (!cfg.glucose_enabled) {
        if (cfg.notify_enabled && notify_has_active()) return STATE_NOTIFY_DISPLAY;
        if (user_mode==STATE_GLUCOSE_DISPLAY || user_mode==STATE_TREND_DISPLAY) engine_rebuild_toggle_order();
        if (user_mode==STATE_TIME_DISPLAY && cfg.date_on_time_screen &&
            time_is_available() && ((millis()/5000)%2==1)) return STATE_DATE_DISPLAY;
        return user_mode;
    }

    // Demo mode synthesizes its own readings, so skip all the connectivity and
    // freshness guards below — always fall through to the normal display.
    bool demo = (cfg.data_source == 2);

    if (!demo) {
        // Setup portal up — the user needs the AP name and portal address, and
        // nothing else on the display matters until they have them.
        if (wifi_is_ap_mode()) {
            return STATE_SETUP_AP;
        }

        // No WiFi
        if (!wifi_is_connected() && config_has_wifi()) {
            return STATE_NO_WIFI;
        }

        // A stale reachability probe must not replace fresh glucose or its
        // alerts. Keep the diagnostic only when no usable reading is available.
        if (wifi_is_connected() &&
            (netcheck_dns() == NC_FAIL || netcheck_data() == NC_FAIL) &&
            (!http_get_reading().valid || !http_has_ever_received() ||
             http_time_since_last_reading() >= stale_ms ||
             http_get_failure_count() >= FAILURE_STALE_COUNT)) {
            return STATE_NET_LIMITED;
        }

        // No config — either no WiFi at all, or WiFi but no glucose source
        if (!config_has_server()) {
            if (!config_has_wifi() || wifi_is_connected()) {
                return STATE_NO_CFG;
            }
        }
    }

    // Active notification takes priority
    if (cfg.notify_enabled && notify_has_active()) {
        return STATE_NOTIFY_DISPLAY;
    }

    if (!demo) {
        // Check for NO DATA conditions
        int failures = http_get_failure_count();
        if (failures >= FAILURE_NODATA_COUNT || !http_has_ever_received()) {
            if (config_has_server() && millis() - boot_start_ms > 5000) {
                return STATE_NO_DATA;
            }
        }

        // Check staleness using configurable timeout
        unsigned long age = http_time_since_last_reading();
        if (age >= stale_ms || failures >= FAILURE_STALE_COUNT) {
            if (user_mode == STATE_GLUCOSE_DISPLAY ||
                user_mode == STATE_AMBIENT_CREATURE_DISPLAY) {
                return STATE_STALE_WARNING;
            }
        }
    }

    // Server force override
    if (state_forced) {
        return forced_state;
    }

    // Check for server-pushed force_mode
    const GlucoseReading& reading = http_get_reading();
    if (reading.valid && reading.force_mode >= 0 &&
        reading.force_mode <= STATE_AMBIENT_CREATURE_DISPLAY) {
        return (DisplayState)reading.force_mode;
    }

    // Check for server message
    if (reading.valid && strlen(reading.message) > 0) {
        strncpy(message_buf, reading.message, sizeof(message_buf) - 1);
        message_buf[sizeof(message_buf) - 1] = '\0';
        return STATE_MESSAGE_DISPLAY;
    }

    if (user_mode == STATE_TIME_DISPLAY && cfg.date_on_time_screen &&
        time_is_available() && ((millis() / 5000) % 2 == 1)) {
        return STATE_DATE_DISPLAY;
    }

    return user_mode;
}

static void render_state(DisplayState state, bool chose_glucose = false) {
    AppConfig& cfg = config_get();
    display_set_brightness(effective_brightness());
    display_set_transition_level(transition_level);

    switch (state) {
        case STATE_BOOT: {
            display_clear();
            // Marquee scroll "SugarClock" across the display
            unsigned long elapsed = millis() - boot_start_ms;
            const char* boot_text = "SugarClock";
            int text_w = 10 * 6; // 60px
            int start_x = MATRIX_WIDTH;  // enter from right edge
            int end_x = -text_w;         // exit past left edge
            int total_dist = start_x - end_x; // 92px total travel
            int scroll_x = start_x - (int)((long)total_dist * elapsed / 3000);
            if (scroll_x < end_x) scroll_x = end_x;
            display_draw_text(boot_text, scroll_x, 0, display_color(255, 255, 255));
            display_show();
            break;
        }

        case STATE_GLUCOSE_DISPLAY: {
            const GlucoseReading& reading = http_get_reading();
            if (!reading.valid) {
                if (delta_flash_delay_ms != 0) delta_flash_active = false;
                display_clear();
                display_draw_text("---", 7, 0, display_color(100, 100, 100));
                display_show();
                break;
            }

            // Visual freshness is independent of the configured alert timeout.
            unsigned long age = http_time_since_last_reading();
            int failures = http_get_failure_count();
            bool is_stale = glucose_display_is_stale(cfg.data_source, age,
                                                      cfg.stale_timeout_min, failures, cfg.poll_interval_sec);

            uint16_t color;
            if (is_stale) {
                color = color_from_uint32(cfg.color_stale);
            } else {
                color = themed_glucose_color(reading.glucose, cfg);
            }

            const bool manual = chose_glucose && !state_forced &&
                                reading.force_mode != STATE_GLUCOSE_DISPLAY;
            if (should_show_delta(cfg, reading, is_stale, manual)) {
                glucose_render_delta_flash(http_get_delta(), color, cfg.use_mmol);
                break;
            }

            // Normal glucose display and shared trend-arrow placement
            int arrow_x = display_draw_glucose(reading.glucose, color, cfg.use_mmol);

            if (reading.trend != TREND_UNKNOWN) {
                display_draw_trend(reading.trend, arrow_x, 0, color);
            }

            display_show();
            break;
        }

        case STATE_TIME_DISPLAY: {
            if (!time_is_available()) {
                display_clear();
                display_draw_text("--:--", 4, 0, display_color(100, 100, 100));
                display_show();
                break;
            }

            int h = time_get_hour();
            int m = time_get_minute();
            int s = time_get_second();

            bool show_colon = (s % 2 == 0);
            display_draw_time(h, m, show_colon, cfg.use_24h, color_from_uint32(cfg.color_clock));
            display_show();
            break;
        }

        case STATE_DATE_DISPLAY: {
            display_clear();
            char dbuf[8];
            int day = time_get_day();
            int month = time_get_month();
            if (cfg.date_format == 1) {
                const char* abbr = time_get_month_abbr();
                snprintf(dbuf, sizeof(dbuf), "%s%d", abbr, day);
            } else if (cfg.date_format == 2) {
                snprintf(dbuf, sizeof(dbuf), "%d/%d", day, month);
            } else {
                snprintf(dbuf, sizeof(dbuf), "%d/%d", month, day);
            }
            int len = strlen(dbuf);
            int tx = (MATRIX_WIDTH - len * 6) / 2;
            display_draw_text(dbuf, tx, 0, color_from_uint32(cfg.color_clock));
            display_show();
            break;
        }

        case STATE_WEATHER_DISPLAY: {
            display_clear();
            draw_weather_content(static_cast<uint32_t>(millis()));
            display_show();
            break;
        }

        case STATE_AMBIENT_CREATURE_DISPLAY: {
            ambient_fish_render();
            display_show();
            break;
        }

        case STATE_TIMER_DISPLAY: {
            display_clear();

            TimerState ts = timer_get_state();
            int remaining = timer_get_remaining_sec();
            int mm = remaining / 60;
            int ss = remaining % 60;

            if (ts == TIMER_DONE) {
                display_draw_text("DONE!", 1, 0, display_color(0, 255, 0));
            } else if (ts == TIMER_BREAK || ts == TIMER_LONG_BREAK) {
                char tbuf[8];
                snprintf(tbuf, sizeof(tbuf), "B%d:%02d", mm, ss);
                int len = strlen(tbuf);
                int tx = (MATRIX_WIDTH - len * 6) / 2;
                display_draw_text(tbuf, tx, 0, display_color(0, 200, 200));
            } else {
                // IDLE, RUNNING, or PAUSED
                char tbuf[8];
                snprintf(tbuf, sizeof(tbuf), "%d:%02d", mm, ss);
                int len = strlen(tbuf);
                int tx = (MATRIX_WIDTH - len * 6) / 2;

                // Blink when paused
                if (ts == TIMER_PAUSED && (millis() / 500) % 2 == 0) {
                    // Don't draw (blink off)
                } else {
                    display_draw_text(tbuf, tx, 0, display_color(255, 165, 0));
                }
            }

            display_show();
            break;
        }

        case STATE_STOPWATCH_DISPLAY: {
            display_clear();

            int elapsed = stopwatch_get_elapsed_sec();
            int mm = elapsed / 60;
            int ss = elapsed % 60;
            char tbuf[8];
            snprintf(tbuf, sizeof(tbuf), "%02d:%02d", mm > 99 ? 99 : mm, ss);
            int len = strlen(tbuf);
            int tx = (MATRIX_WIDTH - len * 6) / 2;

            StopwatchState sws = stopwatch_get_state();
            if (sws == SW_PAUSED && (millis() / 500) % 2 == 0) {
                // Blink off
            } else {
                display_draw_text(tbuf, tx, 0, display_color(0, 255, 0));
            }

            display_show();
            break;
        }

        case STATE_SYSMON_DISPLAY: {
            display_clear();

            if (sysmon_has_data()) {
                int value = sysmon_get_value();
                int max_val = sysmon_get_max();
                const char* label = sysmon_get_label();
                int pct = (max_val > 0) ? (value * 100 / max_val) : 0;

                // Color based on thresholds
                uint16_t color;
                if (pct >= cfg.sysmon_crit_pct) {
                    color = display_color(255, 0, 0);      // Red
                } else if (pct >= cfg.sysmon_warn_pct) {
                    color = display_color(255, 255, 0);    // Yellow
                } else {
                    color = display_color(0, 255, 0);      // Green
                }

                if (cfg.sysmon_display_mode == 1) {
                    // Bar mode
                    display_draw_bar(value, max_val, color);
                    // Label on top
                    display_draw_text(label, 1, 0, color);
                } else {
                    // Text mode: LABEL + value
                    char tbuf[10];
                    snprintf(tbuf, sizeof(tbuf), "%s%d", label, value);
                    int len = strlen(tbuf);
                    int tx = (MATRIX_WIDTH - len * 6) / 2;
                    display_draw_text(tbuf, tx, 0, color);
                }
            }

            display_show();
            break;
        }

        case STATE_COUNTDOWN_DISPLAY: {
            display_clear();

            long secs = countdown_get_remaining_sec();

            if (secs <= 0) {
                display_draw_text("NOW!", 4, 0, display_color(0, 255, 0));
            } else if (secs < 86400) {
                // Less than 24 hours: show H:MM
                int hours = secs / 3600;
                int mins = (secs % 3600) / 60;
                char tbuf[8];
                snprintf(tbuf, sizeof(tbuf), "%d:%02d", hours, mins);
                int len = strlen(tbuf);
                int tx = (MATRIX_WIDTH - len * 6) / 2;
                display_draw_text(tbuf, tx, 0, display_color(255, 165, 0));
            } else {
                // Days
                int days = secs / 86400;
                char tbuf[8];
                snprintf(tbuf, sizeof(tbuf), "%d D", days);
                int len = strlen(tbuf);
                int tx = (MATRIX_WIDTH - len * 6) / 2;
                display_draw_text(tbuf, tx, 0, display_color(0, 255, 255));
            }

            display_show();
            break;
        }

        case STATE_TREND_DISPLAY: {
            display_clear();

            const GlucoseReading& reading = http_get_reading();
            if (!reading.valid || reading.trend == TREND_UNKNOWN) {
                display_draw_text("---", 7, 0, display_color(100, 100, 100));
            } else {
                unsigned long age = http_time_since_last_reading();
                int failures = http_get_failure_count();
                bool is_stale = glucose_display_is_stale(cfg.data_source, age,
                                                      cfg.stale_timeout_min, failures, cfg.poll_interval_sec);

                uint16_t tcolor = is_stale ? color_from_uint32(cfg.color_stale) : themed_glucose_color(reading.glucose, cfg);

                display_draw_glucose_delta(http_get_delta(), reading.trend, tcolor, cfg.use_mmol);
            }

            display_show();
            break;
        }

        case STATE_NOTIFY_DISPLAY: {
            display_clear();

            const char* text = notify_get_text();
            bool urgent = notify_is_urgent();
            uint16_t color = urgent ? display_color(255, 0, 0) : display_color(255, 255, 255);

            int len = strlen(text);
            if (len <= 5) {
                int x = (MATRIX_WIDTH - len * 6) / 2;
                display_draw_text(text, x, 0, color);
            } else {
                // Scrolling
                int total_w = len * 6;
                int offset = (millis() / 100) % (total_w + MATRIX_WIDTH);
                display_draw_text(text, MATRIX_WIDTH - offset, 0, color);
            }

            display_show();
            break;
        }

        case STATE_MESSAGE_DISPLAY: {
            display_clear();
            int len = strlen(message_buf);
            if (len <= 5) {
                int x = (MATRIX_WIDTH - len * 6) / 2;
                display_draw_text(message_buf, x, 0, display_color(255, 255, 255));
            } else {
                int total_w = len * 6;
                int offset = (millis() / 100) % (total_w + MATRIX_WIDTH);
                display_draw_text(message_buf, MATRIX_WIDTH - offset, 0,
                                  display_color(255, 255, 255));
            }
            display_show();
            break;
        }

        case STATE_CONNECTION_INFO_DISPLAY: {
            display_clear();
            const char* text = connection_info_buf[0]
                ? connection_info_buf
                : "Connection unavailable";
            bool complete = display_scroll_text(
                text, 0, display_color(255, 255, 255), 55);
            display_show();
            if (complete) {
                connection_info_visible = false;
                last_cycle_ms = millis();
            }
            break;
        }

        case STATE_STALE_WARNING: {
            glucose_render_stale(http_get_reading(), cfg, effective_brightness());
            break;
        }

        case STATE_NO_DATA: {
            display_clear();
            // Keep showing "Loading..." during the fade-out after the first reading
            // arrives so the display never flashes red "NO" / "DATA" before showing it.
            static bool no_data_loading = false;
            if (!http_has_ever_received() && http_get_failure_count() < 2) {
                no_data_loading = true;
            } else if (transition_phase != TRANSITION_FADE_OUT) {
                no_data_loading = false;
            }
            if (no_data_loading) {
                display_scroll_text("Loading...", 0, display_color(60, 220, 140), 70);
            } else if ((millis() / 2000) % 2 == 0) {
                display_draw_text("NO", 10, 0, display_color(255, 0, 0));
            } else {
                display_draw_text("DATA", 4, 0, display_color(255, 0, 0));
            }
            display_show();
            break;
        }

        case STATE_NO_WIFI: {
            display_clear();
            if ((millis() / 2000) % 2 == 0) {
                display_draw_text("NO", 10, 0, display_color(255, 0, 0));
            } else {
                display_draw_text("WIFI", 4, 0, display_color(255, 0, 0));
            }
            display_show();
            break;
        }

        case STATE_SETUP_AP: {
            display_clear();
            WifiTrialState trial = wifi_trial_get_state();
            if (trial != WIFI_TRIAL_IDLE) {
                char trial_line[96];
                switch (trial) {
                    case WIFI_TRIAL_ASSOCIATING:
                        snprintf(trial_line, sizeof(trial_line), "Joining %s", wifi_trial_ssid());
                        break;
                    case WIFI_TRIAL_AUTHENTICATING:
                        snprintf(trial_line, sizeof(trial_line), "Connecting %s", wifi_trial_ssid());
                        break;
                    case WIFI_TRIAL_CONNECTED:
                        snprintf(trial_line, sizeof(trial_line), "Successfully connected %s", wifi_get_ip());
                        break;
                    case WIFI_TRIAL_FAILED_AUTH:
                        snprintf(trial_line, sizeof(trial_line), "Password rejected");
                        break;
                    case WIFI_TRIAL_FAILED_NO_AP:
                        snprintf(trial_line, sizeof(trial_line), "Network not found. Check SSID and 2.4 GHz");
                        break;
                    case WIFI_TRIAL_FAILED_TIMEOUT:
                        snprintf(trial_line, sizeof(trial_line), "Connection timed out");
                        break;
                    case WIFI_TRIAL_FAILED_SAVE:
                        snprintf(trial_line, sizeof(trial_line), "Connected but save failed");
                        break;
                    default:
                        trial_line[0] = '\0';
                        break;
                }
                display_scroll_text(trial_line, 0, display_color(0, 200, 200), 70);
                display_show();
                break;
            }

            // Page between the AP name and portal address while no trial is
            // active: neither fits on 8x32 statically, and the user needs both.
            static int setup_page = 0;
            char line[64];
            if (setup_page == 0) {
                snprintf(line, sizeof(line), "join %s", wifi_get_ap_ssid());
            } else {
                snprintf(line, sizeof(line), "open %s", wifi_get_ap_ip());
            }
            if (display_scroll_text(line, 0, display_color(0, 200, 200), 70)) {
                setup_page ^= 1;
            }
            display_show();
            break;
        }

        case STATE_NET_LIMITED: {
            display_clear();
            const char* msg = netcheck_summary();
            display_scroll_text(msg[0] ? msg : "Connected but no data path",
                                0, display_color(255, 140, 0), 70);
            display_show();
            break;
        }

        case STATE_NO_CFG: {
            display_clear();
            char setup_msg[64];
            if (wifi_is_connected()) {
                // WiFi connected but no glucose source — show device IP
                IPAddress ip = WiFi.localIP();
                snprintf(setup_msg, sizeof(setup_msg), "Visit %d.%d.%d.%d",
                         ip[0], ip[1], ip[2], ip[3]);
            } else {
                // No WiFi — AP mode, show AP address
                snprintf(setup_msg, sizeof(setup_msg), "Visit 192.168.4.1");
            }
            int msg_len = strlen(setup_msg);
            int total_w = msg_len * 6;
            int scroll_offset = (millis() / 80) % (total_w + MATRIX_WIDTH);
            display_draw_text(setup_msg, MATRIX_WIDTH - scroll_offset, 0,
                              display_color(0, 200, 200));
            display_show();
            break;
        }
    }
}

// Whether a state is what the selected screen resolves to, rather than a
// notification, connection info, server override or diagnostic covering it.
static bool shows_selected_screen(DisplayState state) {
    return state == user_mode || state == STATE_STALE_WARNING ||
           (state == STATE_DATE_DISPLAY && user_mode == STATE_TIME_DISPLAY);
}

void engine_loop() {
    update_alarm_flash();

    // Throttle rendering
    if (millis() - last_render_ms < RENDER_INTERVAL_MS) return;
    last_render_ms = millis();

    // Periodically rebuild toggle order (catches sysmon data appearing/disappearing)
    // or apply a deferred rebuild requested from another task (e.g. web save).
    static unsigned long last_rebuild_ms = 0;
    if (toggle_rebuild_pending || millis() - last_rebuild_ms > 5000) {
        toggle_rebuild_pending = false;
        last_rebuild_ms = millis();
        engine_rebuild_toggle_order();
    }

    // Auto-cycle display modes
    AppConfig& cfg = config_get();
    const bool low_glucose_active = engine_low_glucose_lock_active();
    if (low_glucose_active) {
        // Preserve the selected screen, and give it a full cycle after recovery.
        last_cycle_ms = millis();
        connection_info_visible = false;
    }
    if (!low_glucose_active && !connection_info_visible && cfg.auto_cycle_enabled && toggle_count > 1) {
        unsigned long cycle_interval_ms = (unsigned long)cfg.auto_cycle_sec * 1000UL;
        if (last_cycle_ms == 0) last_cycle_ms = millis();
        if (millis() - last_cycle_ms >= cycle_interval_ms) {
            last_cycle_ms = millis();
            toggle_index = (toggle_index + 1) % toggle_count;
            user_mode = toggle_order[toggle_index];
            Serial.printf("[ENGINE] Auto-cycle to %s\n", engine_state_name(user_mode));
        }
    }

    // Take the request before evaluating: the selection it refers to is then
    // already visible, even when the web server's task made it.
    const bool navigated = manual_navigation.exchange(false);
    DisplayState desired_state = evaluate_state();
    unsigned long now = millis();

    if (low_glucose_active) {
        // Cancel an in-flight fade immediately: no unrelated frame or dimmed
        // glucose frame should linger after a low reading is received.
        if (current_state != STATE_GLUCOSE_DISPLAY) {
            weather_animation_reset(weather_animation);
            display_scroll_reset();
        }
        current_state = STATE_GLUCOSE_DISPLAY;
        transition_target = STATE_GLUCOSE_DISPLAY;
        transition_phase = TRANSITION_NONE;
        transition_level = 255;
        transition_start_level = 255;
    }

    const bool manual_cut = navigated && shows_selected_screen(desired_state);
    if (manual_cut) {
        // Cut to the chosen screen at full level, dropping any fade in flight.
        // Automatic changes below still fade.
        if (desired_state != current_state) {
            Serial.printf("[ENGINE] State: %s -> %s\n",
                          engine_state_name(current_state),
                          engine_state_name(desired_state));
            current_state = desired_state;
            weather_animation_reset(weather_animation);
            display_scroll_reset();
        }
        transition_target = desired_state;
        transition_phase = TRANSITION_NONE;
        transition_level = 255;
        transition_start_level = 255;
    }

    if (transition_phase == TRANSITION_NONE && desired_state != current_state) {
        transition_phase = TRANSITION_FADE_OUT;
        transition_target = desired_state;
        transition_started_ms = now;
        transition_start_level = transition_level;
    }

    if (transition_phase == TRANSITION_FADE_OUT) {
        if (desired_state == current_state) {
            // The condition disappeared before the fade completed; recover
            // smoothly from the current level instead of flashing back on.
            transition_phase = TRANSITION_FADE_IN;
            transition_started_ms = now;
            transition_start_level = transition_level;
        } else {
            transition_target = desired_state;
            unsigned long elapsed = now - transition_started_ms;
            if (elapsed >= DISPLAY_FADE_MS) {
                Serial.printf("[ENGINE] State: %s -> %s\n",
                              engine_state_name(current_state),
                              engine_state_name(transition_target));
                current_state = transition_target;
                weather_animation_reset(weather_animation);
                display_scroll_reset();
                transition_level = 0;
                transition_start_level = 0;
                transition_started_ms = now;
                transition_phase = TRANSITION_FADE_IN;
            } else {
                transition_level = (uint8_t)((uint16_t)transition_start_level *
                    (DISPLAY_FADE_MS - elapsed) / DISPLAY_FADE_MS);
            }
        }
    }

    if (transition_phase == TRANSITION_FADE_IN) {
        if (desired_state != current_state) {
            transition_phase = TRANSITION_FADE_OUT;
            transition_target = desired_state;
            transition_started_ms = now;
            transition_start_level = transition_level;
        } else {
            unsigned long elapsed = now - transition_started_ms;
            if (elapsed >= DISPLAY_FADE_MS) {
                transition_level = 255;
                transition_phase = TRANSITION_NONE;
            } else {
                transition_level = transition_start_level +
                    (uint8_t)((uint16_t)(255 - transition_start_level) * elapsed /
                              DISPLAY_FADE_MS);
            }
        }
    }

    render_state(current_state, manual_cut && desired_state == STATE_GLUCOSE_DISPLAY);
    alarm_flash_on = false;  // render_state restored normal brightness
    update_alarm_flash();

    // Choose the buzzer alarm (non-blocking)
    check_alerts();
}

DisplayState engine_get_state() {
    return current_state;
}

DisplayState engine_get_user_mode() {
    return user_mode;
}

const char* engine_state_name(DisplayState state) {
    switch (state) {
        case STATE_BOOT:              return "BOOT";
        case STATE_GLUCOSE_DISPLAY:   return "GLUCOSE";
        case STATE_TIME_DISPLAY:      return "TIME";
        case STATE_WEATHER_DISPLAY:   return "WEATHER";
        case STATE_TIMER_DISPLAY:     return "TIMER";
        case STATE_STOPWATCH_DISPLAY: return "STOPWATCH";
        case STATE_SYSMON_DISPLAY:    return "SYSMON";
        case STATE_COUNTDOWN_DISPLAY: return "COUNTDOWN";
        case STATE_TREND_DISPLAY:     return "TREND";
        case STATE_MESSAGE_DISPLAY:   return "MESSAGE";
        case STATE_NOTIFY_DISPLAY:    return "NOTIFY";
        case STATE_STALE_WARNING:     return "STALE";
        case STATE_NO_DATA:           return "NO_DATA";
        case STATE_NO_WIFI:           return "NO_WIFI";
        case STATE_NO_CFG:            return "NO_CFG";
        case STATE_SETUP_AP:          return "SETUP_AP";
        case STATE_NET_LIMITED:       return "NET_LIMITED";
        case STATE_DATE_DISPLAY:      return "DATE";
        case STATE_CONNECTION_INFO_DISPLAY: return "CONNECTION_INFO";
        case STATE_AMBIENT_CREATURE_DISPLAY: return "AMBIENT_CREATURE";
        default:                      return "UNKNOWN";
    }
}

void engine_force_state(DisplayState state) {
    forced_state = state;
    state_forced = true;
}

void engine_clear_force() {
    state_forced = false;
}

void engine_set_message(const char* msg) {
    strncpy(message_buf, msg ? msg : "", sizeof(message_buf) - 1);
    message_buf[sizeof(message_buf) - 1] = '\0';
}

void engine_set_default_mode(DisplayState mode) {
    if (mode == STATE_TIME_DISPLAY && !config_get().time_display_enabled) {
        mode = STATE_GLUCOSE_DISPLAY;
    }
    if (mode == STATE_WEATHER_DISPLAY && (!config_get().weather_enabled || !weather_has_data())) {
        mode = STATE_GLUCOSE_DISPLAY;
    }
    if (mode == STATE_AMBIENT_CREATURE_DISPLAY && !config_get().ambient_enabled) {
        mode = STATE_GLUCOSE_DISPLAY;
    }
    if (!config_get().glucose_enabled && (mode==STATE_GLUCOSE_DISPLAY || mode==STATE_TREND_DISPLAY)) mode=toggle_order[0];
    weather_startup_pending = false;
    default_mode = mode;
    user_mode = mode;
}

bool engine_toggle_mode() {
    if (engine_low_glucose_lock_active()) return false;
    weather_startup_pending = false;
    toggle_index = (toggle_index + 1) % toggle_count;
    user_mode = toggle_order[toggle_index];
    last_cycle_ms = millis(); // reset auto-cycle timer on manual toggle
    manual_navigation = true;
    Serial.printf("[ENGINE] Toggled to %s\n", engine_state_name(user_mode));
    return true;
}

bool engine_toggle_mode_prev() {
    if (engine_low_glucose_lock_active()) return false;
    weather_startup_pending = false;
    toggle_index = (toggle_index - 1 + toggle_count) % toggle_count;
    user_mode = toggle_order[toggle_index];
    last_cycle_ms = millis(); // reset auto-cycle timer on manual toggle
    manual_navigation = true;
    Serial.printf("[ENGINE] Toggled prev to %s\n", engine_state_name(user_mode));
    return true;
}

void engine_reset_auto_cycle() {
    last_cycle_ms = millis();
}

void engine_show_connection_info() {
    if (engine_low_glucose_lock_active()) return;
    if (wifi_is_connected() && strcmp(wifi_get_ip(), "0.0.0.0") != 0) {
        snprintf(connection_info_buf, sizeof(connection_info_buf),
                 "visit %s", wifi_get_ip());
    } else if (wifi_is_ap_mode()) {
        snprintf(connection_info_buf, sizeof(connection_info_buf),
                 "visit %s", wifi_get_ap_ip());
    } else {
        snprintf(connection_info_buf, sizeof(connection_info_buf),
                 "No Wifi");
    }

    connection_info_visible = true;
    connection_info_expires_ms = millis() + CONNECTION_INFO_TIMEOUT_MS;
    display_scroll_reset();
    last_cycle_ms = millis();
}

void engine_dismiss_connection_info() {
    connection_info_visible = false;
    connection_info_expires_ms = 0;
    display_scroll_reset();
    last_cycle_ms = millis();
}

void engine_right_button_action() {
    if (engine_low_glucose_lock_active()) return;
    switch (user_mode) {
        case STATE_TIMER_DISPLAY:
            timer_toggle_start_pause();
            break;
        case STATE_STOPWATCH_DISPLAY:
            stopwatch_toggle_start_pause();
            break;
        default:
            // Navigate forwards through screens, including Pixel Pets.
            engine_toggle_mode();
            break;
    }
}

void engine_right_long_action() {
    if (engine_low_glucose_lock_active()) return;
    switch (user_mode) {
        case STATE_TIMER_DISPLAY:
            timer_reset();
            break;
        case STATE_STOPWATCH_DISPLAY:
            stopwatch_reset();
            break;
        case STATE_AMBIENT_CREATURE_DISPLAY:
            ambient_fish_interact();
            engine_reset_auto_cycle();
            break;
        default:
            // Default: clear overrides
            engine_clear_force();
            engine_set_default_mode(STATE_GLUCOSE_DISPLAY);
            Serial.println("[ENGINE] Overrides cleared");
            break;
    }
}
