#include "time_engine.h"
#include "config_manager.h"
#include "hardware_pins.h"
#include "wifi_manager.h"
#include <Arduino.h>
#include <time.h>
#include <cstdlib>
#include <cstring>
#include <atomic>
#include <Wire.h>
#include "esp_sntp.h"

// DS1307 RTC I2C address
#define DS1307_ADDR 0x68

#define NTP_RESYNC_INTERVAL_MS (6UL * 60 * 60 * 1000)  // 6 hours
#define NTP_RETRY_INTERVAL_MS  (60UL * 1000)           // between attempt starts
#define NTP_TIMEOUT_MS         5000UL
#define NTP_POLL_MS            50UL

enum class NtpState { Idle, Waiting, Backoff, Ready };
static NtpState ntp_state = NtpState::Idle;
static uint32_t ntp_since_ms = 0;
static uint32_t last_ntp_poll_ms = 0;

// A valid local clock (including an RTC seed) satisfies the scheduler. Only
// the SNTP callback can establish network trust for glucose readers.
static std::atomic<bool> sntp_time_received{false};
static std::atomic<bool> sntp_update_pending{false};

static void on_sntp_time_sync(struct timeval* tv) {
    (void)tv;
    sntp_time_received = true;
    sntp_update_pending = true;
}
static bool rtc_available = false;
static std::atomic<bool> rtc_timezone_update_pending{false};
static unsigned long boot_millis = 0;

static bool get_valid_local_time(struct tm* out) {
    time_t now = time(nullptr);
    if (now < 1600000000) return false;
    return localtime_r(&now, out) != nullptr;
}

// BCD conversion helpers
static uint8_t bcd_to_dec(uint8_t bcd) {
    return ((bcd >> 4) * 10) + (bcd & 0x0F);
}

static uint8_t dec_to_bcd(uint8_t dec) {
    return ((dec / 10) << 4) | (dec % 10);
}

// Try to detect DS1307 RTC on I2C bus
static bool rtc_detect() {
    Wire.beginTransmission(DS1307_ADDR);
    return (Wire.endTransmission() == 0);
}

// Write current system time to DS1307
static void rtc_write_time(const struct tm& timeinfo) {
    Wire.beginTransmission(DS1307_ADDR);
    Wire.write(0x00); // register 0
    Wire.write(dec_to_bcd(timeinfo.tm_sec));
    Wire.write(dec_to_bcd(timeinfo.tm_min));
    Wire.write(dec_to_bcd(timeinfo.tm_hour));
    Wire.write(dec_to_bcd(timeinfo.tm_wday + 1));
    Wire.write(dec_to_bcd(timeinfo.tm_mday));
    Wire.write(dec_to_bcd(timeinfo.tm_mon + 1));
    Wire.write(dec_to_bcd(timeinfo.tm_year - 100));
    Wire.endTransmission();

    Serial.println("[TIME] Written to RTC");
}

// Read time from DS1307 and set system time
static bool rtc_read_time() {
    Wire.beginTransmission(DS1307_ADDR);
    Wire.write(0x00);
    if (Wire.endTransmission() != 0) return false;

    Wire.requestFrom(DS1307_ADDR, 7);
    if (Wire.available() < 7) return false;

    uint8_t sec = bcd_to_dec(Wire.read() & 0x7F);
    uint8_t min = bcd_to_dec(Wire.read());
    uint8_t hour = bcd_to_dec(Wire.read() & 0x3F);
    Wire.read(); // day of week
    uint8_t day = bcd_to_dec(Wire.read());
    uint8_t month = bcd_to_dec(Wire.read());
    uint8_t year = bcd_to_dec(Wire.read());

    struct tm t = {};
    t.tm_sec = sec;
    t.tm_min = min;
    t.tm_hour = hour;
    t.tm_mday = day;
    t.tm_mon = month - 1;
    t.tm_year = year + 100;
    t.tm_isdst = -1;

    time_t epoch = mktime(&t);
    if (epoch < 1600000000) return false; // sanity check

    struct timeval tv = { .tv_sec = epoch, .tv_usec = 0 };
    settimeofday(&tv, NULL);

    Serial.printf("[TIME] Read from RTC: %02d:%02d:%02d\n", hour, min, sec);
    return true;
}

void time_apply_timezone() {
    const char* timezone = config_get().timezone;
    const char* previous = getenv("TZ");
    const bool changed = !previous || strcmp(previous, timezone) != 0;
    setenv("TZ", timezone, 1);
    tzset();
    // The DS1307 stores local wall time. Update it when the zone changes so
    // an offline reboot interprets its contents using the same timezone.
    // Settings handlers run on other tasks; leave I2C writes to time_loop().
    if (changed && rtc_available && time_is_available()) rtc_timezone_update_pending.store(true);
}

void time_init() {
    boot_millis = millis();

    // RTC wall time must be interpreted in the configured zone, even offline.
    time_apply_timezone();

    sntp_set_time_sync_notification_cb(on_sntp_time_sync);

    // Init I2C
    Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL);

    // Detect RTC
    rtc_available = rtc_detect();
    if (rtc_available) {
        Serial.println("[TIME] DS1307 RTC detected");
        // Read time from RTC as initial source
        if (rtc_read_time()) {
            Serial.println("[TIME] Using RTC time until NTP sync");
        }
    } else {
        Serial.println("[TIME] No RTC detected");
    }

    time_loop();
}

void time_loop() {
    const uint32_t now = millis();
    const uint32_t elapsed = now - ntp_since_ms;
    if ((ntp_state == NtpState::Ready && elapsed >= NTP_RESYNC_INTERVAL_MS) ||
        (ntp_state == NtpState::Backoff && elapsed >= NTP_RETRY_INTERVAL_MS)) {
        ntp_state = NtpState::Idle;
    }

    bool check_time = false;
    if (ntp_state == NtpState::Idle && wifi_is_connected()) {
        ntp_since_ms = now;
        ntp_state = NtpState::Waiting;
        configTzTime(config_get().timezone, "pool.ntp.org", "time.nist.gov", "time.google.com");
        check_time = true;  // An RTC seed can satisfy the wait immediately.
    } else if (ntp_state == NtpState::Waiting &&
               (now - last_ntp_poll_ms >= NTP_POLL_MS || elapsed >= NTP_TIMEOUT_MS)) {
        check_time = true;
    }

    // SNTP can correct an RTC seed or deliver a late response after timeout.
    // Service both kinds of RTC update on the loop task, even after WiFi drops.
    const bool received = sntp_update_pending.exchange(false);
    const bool timezone_changed = rtc_timezone_update_pending.exchange(false);
    if (!check_time && !received && !timezone_changed) return;

    last_ntp_poll_ms = now;
    struct tm timeinfo;
    if (get_valid_local_time(&timeinfo)) {
        if (ntp_state == NtpState::Waiting || (received && ntp_state == NtpState::Backoff)) {
            ntp_state = NtpState::Ready;
            ntp_since_ms = now;
            Serial.printf("[TIME] Clock ready: %02d:%02d:%02d\n",
                          timeinfo.tm_hour, timeinfo.tm_min, timeinfo.tm_sec);
        }
        if (rtc_available) rtc_write_time(timeinfo);
    } else if (ntp_state == NtpState::Waiting && now - ntp_since_ms >= NTP_TIMEOUT_MS) {
        ntp_state = NtpState::Backoff;
        Serial.println("[TIME] NTP sync failed");
    }
}

bool time_is_network_synced() {
    return sntp_time_received;
}

bool time_is_available() {
    return time(nullptr) >= 1600000000;
}

int time_get_hour() {
    struct tm timeinfo;
    if (get_valid_local_time(&timeinfo)) {
        return timeinfo.tm_hour;
    }
    return -1;
}

int time_get_minute() {
    struct tm timeinfo;
    if (get_valid_local_time(&timeinfo)) {
        return timeinfo.tm_min;
    }
    return -1;
}

int time_get_second() {
    struct tm timeinfo;
    if (get_valid_local_time(&timeinfo)) {
        return timeinfo.tm_sec;
    }
    return -1;
}

void time_get_string(char* buf, int bufsize, bool use_24h) {
    struct tm timeinfo;
    if (!get_valid_local_time(&timeinfo)) {
        snprintf(buf, bufsize, "--:--");
        return;
    }

    int h = timeinfo.tm_hour;
    if (!use_24h) {
        h = h % 12;
        if (h == 0) h = 12;
    }
    snprintf(buf, bufsize, "%d:%02d", h, timeinfo.tm_min);
}

int time_get_day() {
    struct tm timeinfo;
    if (get_valid_local_time(&timeinfo)) {
        return timeinfo.tm_mday;
    }
    return -1;
}

int time_get_month() {
    struct tm timeinfo;
    if (get_valid_local_time(&timeinfo)) {
        return timeinfo.tm_mon + 1;  // tm_mon is 0-11
    }
    return -1;
}

int time_get_weekday() {
    struct tm timeinfo;
    if (get_valid_local_time(&timeinfo)) {
        return timeinfo.tm_wday;  // 0=Sun
    }
    return -1;
}

static const char* MONTH_ABBRS[] = {
    "JAN", "FEB", "MAR", "APR", "MAY", "JUN",
    "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"
};

const char* time_get_month_abbr() {
    struct tm timeinfo;
    if (get_valid_local_time(&timeinfo)) {
        return MONTH_ABBRS[timeinfo.tm_mon];
    }
    return "???";
}

unsigned long time_get_uptime_sec() {
    return (millis() - boot_millis) / 1000;
}
