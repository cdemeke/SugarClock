// Compile the complete production engine; fake only its hardware/services.
// GCC diagnoses the existing timer/stopwatch snprintf bounds when compiling
// the whole engine. Keep those warnings visible without making this display
// policy regression test depend on unrelated timer formatting changes.
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC diagnostic push
#pragma GCC diagnostic warning "-Wformat-truncation"
#endif
#include "../src/glucose_engine.cpp"
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC diagnostic pop
#endif
#include <cassert>
#include <initializer_list>

static AppConfig cfg = [] { AppConfig c{}; c.glucose_enabled=true; return c; }();
static GlucoseReading reading = {};
static unsigned long now_ms = 0, age_ms = 0;
static int failures = 0, drawn_glucose = 0, delta_frames = 0, button_actions = 0;
static int hour = 12, trend_frames = 0, trend_delta_frames = 0;
static uint16_t drawn_color = 0, trend_color = 0;
static uint8_t brightness = 0;
static uint8_t frame_level = 0;
static bool connected = true, ap_mode = false, notification = false, ever_received = true;
static NetCheckResult network = NC_OK, data_network = NC_OK;

unsigned long millis() { return now_ms; }
AppConfig& config_get() { return cfg; }
bool config_has_wifi() { return true; }
bool config_has_server() { return true; }
GlucoseReading http_get_reading() { return reading; }
unsigned long http_time_since_last_reading() { return age_ms; }
int http_get_failure_count() { return failures; }
bool http_has_ever_received() { return ever_received; }
int http_get_delta() { return -5; }
int http_get_history(GlucoseHistoryEntry*, int) { return 0; }
bool wifi_is_connected() { return connected; }
bool wifi_is_ap_mode() { return ap_mode; }
const char* wifi_get_ip() { return "192.0.2.1"; }
const char* wifi_get_ap_ip() { return "192.0.2.2"; }
const char* wifi_get_ap_ssid() { return "SugarClock"; }
int wifi_ap_station_count() { return 0; }
WifiTrialState wifi_trial_get_state() { return WIFI_TRIAL_IDLE; }
const char* wifi_trial_ssid() { return "test"; }
NetCheckResult netcheck_dns() { return network; }
NetCheckResult netcheck_data() { return data_network; }
const char* netcheck_summary() { return "offline"; }
bool notify_has_active() { return notification; }
bool notify_is_urgent() { return true; }
const char* notify_get_text() { return "message"; }
bool time_is_available() { return true; }
int time_get_hour() { return hour; }
int time_get_minute() { return 0; }
int time_get_second() { return 0; }
int time_get_day() { return 1; }
int time_get_month() { return 1; }
const char* time_get_month_abbr() { return "JAN"; }
uint8_t sensors_get_auto_brightness() { return 40; }
void buzzer_beep(int, int, int) {}
static AlarmKind buzzer_alarm = ALARM_NONE;
void buzzer_set_alarm(AlarmKind kind, uint16_t, AlarmStyle) { buzzer_alarm = kind; }
AlarmKind buzzer_active_alarm() { return buzzer_alarm; }
bool buzzer_alarm_output_on() { return false; }
bool buzzer_test_active() { return false; }
void buzzer_test_stop() {}
uint16_t buzzer_sweep_hz() { return 0; }
void notify_push(const char*, int, bool) {}
void ambient_fish_init() {}
void ambient_fish_render() {}
void ambient_fish_interact() { ++button_actions; }
void timer_toggle_start_pause() { ++button_actions; }
void timer_reset() { ++button_actions; }
TimerState timer_get_state() { return TIMER_IDLE; }
int timer_get_remaining_sec() { return 60; }
void stopwatch_toggle_start_pause() { ++button_actions; }
void stopwatch_reset() { ++button_actions; }
StopwatchState stopwatch_get_state() { return SW_IDLE; }
int stopwatch_get_elapsed_sec() { return 0; }
bool sysmon_has_data() { return true; }
int sysmon_get_value() { return 50; }
int sysmon_get_max() { return 100; }
const char* sysmon_get_label() { return "CPU"; }
bool countdown_is_configured() { return false; }
long countdown_get_remaining_sec() { return 0; }
static bool weather_data = false;
bool weather_has_data() { return weather_data; }
WeatherReading weather_get_reading() { return {}; }
void weather_set_pre_fetch_callback(WeatherPreFetchCallback) {}
void display_set_brightness(uint8_t value) { brightness = value; }
void display_set_transition_level(uint8_t level) { frame_level = level; }
void display_clear() {}
void display_show() {}
void display_scroll_reset() {}
bool display_scroll_text(const char*, int, uint16_t, unsigned int) { return false; }
void display_draw_text(const char*, int, int, uint16_t) {}
void display_draw_pixel(int, int, uint16_t) {}
void display_draw_time(int, int, bool, bool, uint16_t) {}
void display_draw_trend(int, int, int, uint16_t color) { ++trend_frames; trend_color = color; }
void display_draw_bar(int, int, uint16_t) {}
int display_draw_glucose(int value, uint16_t color, bool) {
    drawn_glucose = value; drawn_color = color; return 24;
}
uint16_t display_color(uint8_t r, uint8_t g, uint8_t b) {
    return ((r & 0xf8) << 8) | ((g & 0xfc) << 3) | (b >> 3);
}
void display_draw_glucose_delta(int, int, uint16_t color, bool) { ++trend_delta_frames; trend_color = color; }
void glucose_render_delta_flash(int, uint16_t, bool) { ++delta_frames; }
void glucose_render_stale(const GlucoseReading&, const AppConfig&, uint8_t) {}

static void tick(unsigned long elapsed = 50) { now_ms += elapsed; engine_loop(); }
static void settle() { tick(); tick(600); tick(600); }
static void assert_low_frame() {
    delta_frames = 0;
    tick();
    assert(engine_get_state() == STATE_GLUCOSE_DISPLAY);
    assert(drawn_glucose == reading.glucose);
    assert(frame_level == 255);
    assert(delta_frames == 0);
}

int main() {
    cfg.thresh_low = 80; cfg.thresh_urgent_low = 70; cfg.thresh_urgent_high = 250;
    cfg.stale_timeout_min = 20; cfg.auto_cycle_sec = 3;
    cfg.time_display_enabled = true; cfg.weather_enabled = true;
    cfg.timer_enabled = true; cfg.stopwatch_enabled = true;
    cfg.ambient_enabled = true; cfg.sysmon_enabled = true; cfg.countdown_enabled = true;
    cfg.notify_enabled = true; cfg.show_delta = true; cfg.default_mode = 1;
    cfg.color_low = 0xFFAA00; cfg.color_stale = 0x808080;
    reading.valid = true; reading.glucose = 75; reading.force_mode = -1;
    engine_init(); tick(6000); settle();
    // Off by default: low readings don't change normal screen selection.
    assert(engine_get_state() == STATE_TIME_DISPLAY);
    notification = true; settle();
    assert(engine_get_state() == STATE_NOTIFY_DISPLAY);

    cfg.glucose_only_when_low = true;
    cfg.auto_cycle_enabled = true;
    // Enter during a partially completed fade and delta flash.
    transition_phase = TRANSITION_FADE_OUT; transition_level = 80;
    delta_flash_active = true; delta_flash_start_ms = now_ms;
    last_seen_glucose = 100;
    engine_force_state(STATE_WEATHER_DISPLAY);
    reading.force_mode = STATE_AMBIENT_CREATURE_DISPLAY;
    strcpy(reading.message, "hello");
    assert_low_frame();
    assert_low_frame();
    // Stale readings change color instead of dimming, so the new manual/night
    // minimum levels stay visible. Explicit brightness 0 still means off.
    age_ms = 600000;
    const uint8_t levels[] = {0, 1, 2, 3, 6};
    for (int i = 0; i < 5; ++i) {
        cfg.brightness = levels[i];
        assert_low_frame();
        assert(brightness == levels[i]);
    }
    cfg.night_mode_enabled = true;
    cfg.night_start_hour = 0; cfg.night_end_hour = 23;
    cfg.auto_brightness = true;
    for (int i = 0; i < 5; ++i) {
        cfg.night_brightness = levels[i];
        assert_low_frame();
        assert(brightness == levels[i]);
    }
    cfg.night_mode_enabled = false;
    cfg.auto_brightness = false;
    cfg.brightness = 40;
    age_ms = 0;
    for (int mode = STATE_BOOT; mode <= STATE_AMBIENT_CREATURE_DISPLAY; ++mode) {
        engine_force_state(static_cast<DisplayState>(mode));
        reading.force_mode = mode;
        assert_low_frame();
    }

    // Both navigation directions, address overlay, and contextual buttons stay
    // inactive, preserving the pre-low screen even over many rotation intervals.
    const DisplayState saved_mode = engine_get_user_mode();
    for (int i = 0; i < 10; ++i) {
        assert(!engine_toggle_mode()); assert(!engine_toggle_mode_prev()); engine_show_connection_info();
        engine_right_button_action(); engine_right_long_action(); tick(5000);
        assert(engine_get_user_mode() == saved_mode);
        assert(engine_get_state() == STATE_GLUCOSE_DISPLAY);
        assert(!connection_info_visible);
    }
    for (DisplayState mode : {STATE_TIMER_DISPLAY, STATE_STOPWATCH_DISPLAY, STATE_AMBIENT_CREATURE_DISPLAY}) {
        engine_set_default_mode(mode);
        engine_right_button_action(); engine_right_long_action();
        assert(button_actions == 0);
    }
    engine_set_default_mode(saved_mode); engine_rebuild_toggle_order();

    // Actual glucose updates keep rendering; urgent lows use the same lock.
    for (int glucose : {79, 70, 69, 55, 78}) {
        reading.glucose = glucose; assert_low_frame();
    }
    cfg.use_mmol = true; assert_low_frame();
    // Remove unrelated overrides to observe diagnostic precedence directly.
    cfg.auto_cycle_enabled = false;
    engine_clear_force(); reading.force_mode = -1; reading.message[0] = '\0';
    notification = false;
    engine_set_default_mode(STATE_GLUCOSE_DISPLAY); engine_rebuild_toggle_order();

    // Freshness boundaries match urgent-glucose behavior. A stale low releases
    // the lock, including controls and the deliberate connection-info shortcut.
    age_ms = 20UL * 60000 - 1; failures = 4; assert_low_frame();
    age_ms += 1;
    assert(!engine_low_glucose_lock_active());
    settle(); assert(engine_get_state() == STATE_STALE_WARNING);
    engine_show_connection_info(); settle();
    assert(engine_get_state() == STATE_CONNECTION_INFO_DISPLAY);
    engine_dismiss_connection_info();
    assert(engine_toggle_mode());
    assert(engine_toggle_mode_prev());
    age_ms = 0; failures = 5;
    assert(!engine_low_glucose_lock_active());
    settle(); assert(engine_get_state() == STATE_STALE_WARNING);
    failures = 10; settle(); assert(engine_get_state() == STATE_NO_DATA);
    failures = 0;

    // Fresh urgent lows remain fully visible through WiFi blips, without even
    // starting a fade. Exercise the entire outage and the reconnection frame.
    reading.glucose = 55; age_ms = 20000;
    for (int duration : {200, 700, 3000}) {
        connected = false;
        for (int elapsed = 0; elapsed < duration; elapsed += 50) assert_low_frame();
        connected = true; assert_low_frame();
    }

    // Either cached probe can fail for a full 15-minute retry window while
    // glucose polling keeps readings fresh. Neither may disable the lock.
    for (int probe = 0; probe < 2; ++probe) {
        network = probe == 0 ? NC_FAIL : NC_OK;
        data_network = probe == 1 ? NC_FAIL : NC_OK;
        for (int elapsed = 0; elapsed < 15 * 60 * 1000; elapsed += 50) {
            age_ms = 20000 + elapsed % 60000;
            assert_low_frame();
        }
        failures = 5;
        settle(); assert(engine_get_state() == STATE_NET_LIMITED);
        failures = 0; assert_low_frame();
    }
    network = NC_OK; data_network = NC_OK;

    // Real glucose fetch failures still expose outage diagnostics, and AP
    // setup is an immediate escape even with fresh data and no poll failures.
    connected = false; failures = 5;
    settle(); assert(engine_get_state() == STATE_NO_WIFI);
    failures = 0; assert_low_frame();
    ap_mode = true; settle(); assert(engine_get_state() == STATE_SETUP_AP);
    assert(!engine_low_glucose_lock_active());
    connected = true; ap_mode = false; assert_low_frame();

    // Demo uses synthetic readings, independently of network and data age.
    age_ms = 20UL * 60000; failures = 10;
    connected = false; ap_mode = true; network = NC_FAIL;
    cfg.data_source = 2; assert_low_frame();
    cfg.data_source = 0;

    // Invalid/cleared readings don't lock the display or invent a low value.
    reading.valid = false;
    assert(!engine_low_glucose_lock_active());
    assert(evaluate_state() == STATE_SETUP_AP);
    reading.valid = true;
    connected = true; ap_mode = false; network = NC_OK; age_ms = 0; failures = 0;
    engine_set_default_mode(saved_mode); engine_rebuild_toggle_order();
    cfg.auto_cycle_enabled = true;

    // At the exact low threshold, restore the saved screen for a full interval.
    tick(); reading.glucose = 80; settle();
    assert(engine_get_state() == saved_mode);
    tick(100); assert(engine_get_state() == saved_mode);
    tick(3000); settle(); assert(engine_get_state() != saved_mode);
    // Updated thresholds take effect without rebooting, with strict boundaries.
    cfg.thresh_low = 90; reading.glucose = 89; assert_low_frame();
    reading.glucose = 90; assert(!engine_low_glucose_lock_active());
    reading.glucose = 300; assert(!engine_low_glucose_lock_active());
    // Preserve urgent-low handling even with misordered configured thresholds.
    cfg.thresh_low = 60; reading.glucose = 65; assert_low_frame();
    cfg.glucose_enabled = false;
    assert(!engine_low_glucose_lock_active());
    cfg.glucose_enabled = true;
    // Disabling the option while low restores normal override precedence.
    cfg.glucose_only_when_low = false; notification = true; settle();
    assert(engine_get_state() == STATE_NOTIFY_DISPLAY);
    notification = false; cfg.auto_cycle_enabled = false;
    engine_force_state(STATE_WEATHER_DISPLAY); settle();
    assert(engine_get_state() == STATE_WEATHER_DISPLAY);

    // Show Delta controls both manual/automatic trend participation and delta
    // rendering, including a forced trend frame after the setting changes.
    engine_clear_force();
    cfg.show_delta = false; reading.trend = TREND_FLAT;
    engine_set_default_mode(STATE_GLUCOSE_DISPLAY); engine_rebuild_toggle_order();
    assert(engine_toggle_mode());
    assert(engine_get_user_mode() == STATE_TIME_DISPLAY);
    assert(engine_toggle_mode_prev());
    assert(engine_get_user_mode() == STATE_GLUCOSE_DISPLAY);
    cfg.auto_cycle_enabled = true; engine_reset_auto_cycle();
    tick(3000); assert(engine_get_user_mode() == STATE_TIME_DISPLAY);
    trend_frames = trend_delta_frames = 0;
    render_state(STATE_TREND_DISPLAY);
    assert(trend_frames > 0 && trend_delta_frames == 0);
    cfg.show_delta = true; engine_rebuild_toggle_order();
    engine_set_default_mode(STATE_GLUCOSE_DISPLAY); engine_rebuild_toggle_order();
    assert(engine_toggle_mode());
    assert(engine_get_user_mode() == STATE_TREND_DISPLAY);
    trend_frames = trend_delta_frames = 0;
    render_state(STATE_TREND_DISPLAY);
    assert(trend_frames == 0 && trend_delta_frames > 0);
    engine_set_default_mode(STATE_GLUCOSE_DISPLAY); engine_rebuild_toggle_order(); engine_reset_auto_cycle();
    tick(3000); assert(engine_get_user_mode() == STATE_TREND_DISPLAY);
    cfg.show_delta = false; engine_rebuild_toggle_order();
    assert(engine_get_user_mode() == STATE_GLUCOSE_DISPLAY);
    delta_flash_active = true; delta_flash_start_ms = now_ms; delta_frames = 0;
    render_state(STATE_GLUCOSE_DISPLAY);
    assert(!delta_flash_active && delta_frames == 0 && drawn_glucose == reading.glucose);
    ++reading.glucose; render_state(STATE_GLUCOSE_DISPLAY);
    assert(!delta_flash_active && delta_frames == 0 && drawn_glucose == reading.glucose);

    // An overnight pause (22:00-07:00) restarts with a full interval, whether
    // it ends on schedule or by disabling the pause setting during the night.
    cfg.night_mode_enabled = true; cfg.night_disable_auto_cycle = true;
    cfg.night_start_hour = 22; cfg.night_end_hour = 7;
    hour = 23;
    const DisplayState night_mode = engine_get_user_mode();
    tick(3600000); assert(engine_get_user_mode() == night_mode);
    assert(engine_toggle_mode());
    assert(engine_get_user_mode() != night_mode);
    assert(engine_toggle_mode_prev());
    assert(engine_get_user_mode() == night_mode);
    hour = 6;
    tick(7UL * 3600000); assert(engine_get_user_mode() == night_mode);
    hour = 7;
    tick(); assert(engine_get_user_mode() == night_mode);
    tick(2900); assert(engine_get_user_mode() == night_mode);
    tick(50); assert(engine_get_user_mode() != night_mode);

    hour = 23;
    tick(3600000);
    const DisplayState paused_mode = engine_get_user_mode();
    // The default false keeps cycling at night, even when night mode is on.
    cfg.night_disable_auto_cycle = false;
    tick(); assert(engine_get_user_mode() == paused_mode);
    tick(2900); assert(engine_get_user_mode() == paused_mode);
    tick(50); assert(engine_get_user_mode() != paused_mode);

    // With night mode disabled, the pause setting has no effect.
    cfg.night_mode_enabled = false; cfg.night_disable_auto_cycle = true;
    const DisplayState daytime = engine_get_user_mode();
    tick(3000); assert(engine_get_user_mode() != daytime);
    cfg.auto_cycle_enabled = false;
    cfg.night_mode_enabled = true; cfg.night_disable_auto_cycle = true;
    cfg.glucose_only_when_low = true; reading.glucose = 55; age_ms = 0;
    assert_low_frame();
    cfg.glucose_only_when_low = false;
    engine_show_connection_info();
    settle(); assert(engine_get_state() == STATE_GLUCOSE_DISPLAY);
    engine_dismiss_connection_info();
    engine_set_default_mode(STATE_GLUCOSE_DISPLAY);
    age_ms = 20UL * 60000;
    settle(); assert(engine_get_state() == STATE_STALE_WARNING);
    cfg.night_mode_enabled = false; cfg.show_delta = true;

    // Existing installations retain their alert timeout, but numeric readings
    // and arrows turn gray strictly after seven minutes, for either provider.
    cfg.color_in_range = 0x34A853; cfg.brightness = 100; cfg.thresh_high = 180;
    cfg.auto_brightness = false; reading.glucose = 112; reading.trend = TREND_FLAT;
    const uint16_t gray = color_from_uint32(cfg.color_stale);
    const uint16_t green = color_from_uint32(cfg.color_in_range);
    for (int provider : {0, 1}) {
        cfg.data_source = provider;
        for (unsigned long age : {300000UL, 360000UL, 419999UL, 420000UL, 420001UL, 600000UL}) {
            age_ms = age; delta_flash_active = false; last_seen_glucose = 112;
            render_state(STATE_GLUCOSE_DISPLAY);
            assert(drawn_glucose == 112);
            assert(drawn_color == (age > 420000UL ? gray : green));
            assert(trend_color == drawn_color);
            assert(brightness == effective_brightness());
            render_state(STATE_TREND_DISPLAY);
            assert(trend_color == drawn_color);
        }
        delta_flash_active = true; delta_flash_start_ms = now_ms;
        delta_frames = 0; age_ms = 420001;
        render_state(STATE_GLUCOSE_DISPLAY);
        assert(!delta_flash_active && delta_frames == 0 && drawn_glucose == 112);
        age_ms = 0; render_state(STATE_GLUCOSE_DISPLAY);
        assert(drawn_color == green && trend_color == green);
    }
    cfg.data_source = 2; age_ms = 600000;
    render_state(STATE_GLUCOSE_DISPLAY);
    assert(drawn_color == green);

    // A weather startup screen waits for the first reading after boot.
    cfg.data_source = 0; age_ms = 0; cfg.default_mode = 2; cfg.auto_cycle_enabled = false;
    weather_data = false; engine_init();
    assert(user_mode == STATE_GLUCOSE_DISPLAY);
    weather_data = true; engine_rebuild_toggle_order();
    assert(user_mode == STATE_WEATHER_DISPLAY && default_mode == STATE_WEATHER_DISPLAY);
    // A manual selection before the first reading takes precedence.
    weather_data = false; engine_init(); engine_toggle_mode();
    const DisplayState chosen = user_mode;
    weather_data = true; engine_rebuild_toggle_order();
    assert(user_mode == chosen && chosen != STATE_WEATHER_DISPLAY);
    return 0;
}
