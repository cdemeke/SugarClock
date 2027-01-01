#include <atomic>
#include <cassert>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <thread>
#include <sys/time.h>
#include "config_manager.h"
#include "wifi_manager.h"
#include "esp_sntp.h"

static AppConfig config{};
static bool online = false;
static uint32_t tick = 0;
static time_t epoch = 0;
static bool reply_during_start = false;
static unsigned starts = 0, reads = 0;
static constexpr uint32_t six_hours = 21600000;
static constexpr time_t jan1 = 1704088923; // 2024-01-01 06:02:03 UTC

AppConfig& config_get() { return config; }
bool wifi_is_connected() { return online; }
unsigned long millis() { return tick; }
void configTzTime(const char* zone, const char*, const char*, const char*) {
    assert(online && sync_callback && !strcmp(zone, config.timezone));
    ++starts;
    if (reply_during_start) {
        epoch = jan1;
        timeval tv = {epoch, 0};
        sync_callback(&tv);
    }
}
time_t fake_time(time_t* out) {
    ++reads;
    if (out) *out = epoch;
    return epoch;
}
void fake_settimeofday(const timeval* tv, void*) { epoch = tv->tv_sec; }

// Neither delay nor getLocalTime is available to the production code here.
#define time fake_time
#define settimeofday fake_settimeofday
#include "../src/time_engine.cpp"
#undef settimeofday
#undef time

static void advance(uint32_t ms) {
    tick += ms;
    time_loop();
}

static void receive(time_t value) {
    const unsigned before = Wire.writes;
    epoch = value;
    timeval tv = {value, 0};
    sync_callback(&tv);
    assert(time_is_network_synced() && Wire.writes == before);
}

static void dropped_and_slow() {
    online = true;
    Wire.present = true; // Invalid RTC, connected at boot, millis() == 0.
    time_init();
    assert(starts == 1 && !time_is_available() && !time_is_network_synced());
    assert(time_get_second() == -1);
    epoch = 1599999999; // Below the firmware's minimum valid epoch.
    const unsigned before = reads;
    for (int i = 0; i < 120; ++i) advance(1);
    online = false;
    for (int i = 120; i < 5000; ++i) advance(1);
    assert(reads > before && reads - before <= 101);
    assert(!time_is_available() && !Wire.writes);
    online = true;
    const unsigned after_timeout = reads;
    for (int i = 5000; i < 59999; ++i) advance(1);
    assert(reads == after_timeout && starts == 1);
    advance(1);
    assert(starts == 2 && tick == 60000);
    advance(2149);
    assert(!time_is_network_synced());
    ++tick;
    receive(jan1);
    advance(0);
    assert(Wire.writes == 1 && Wire.registers[0] == 0x03 && time_get_second() == 3);
    advance(six_hours - 1);
    assert(starts == 2 && Wire.writes == 1);
    epoch = 0; // Even a failed periodic refresh must back off.
    assert(!time_is_network_synced());
    advance(1);
    assert(starts == 3);
    advance(5000);
    advance(54999);
    assert(starts == 3);
    advance(1);
    assert(starts == 4);
}

static void offline_and_seeded() {
    strcpy(config.timezone, "EST5");
    Wire.present = true;
    const uint8_t seed[] = {0x03, 0x02, 0x01, 2, 1, 1, 0x24};
    memcpy(Wire.registers, seed, sizeof(seed));
    time_init();
    assert(epoch == jan1 && time_get_hour() == 1 && time_is_available());
    assert(!starts && !Wire.writes && !time_is_network_synced());
    tick = UINT32_MAX - 10000;
    online = true;
    time_loop();
    assert(starts == 1 && Wire.writes == 1 && !time_is_network_synced());
    timeval bad = {1599999999, 0};
    sync_callback(nullptr);
    sync_callback(&bad);
    advance(1);
    assert(!time_is_network_synced() && Wire.writes == 1);
    advance(59999);
    assert(starts == 1 && !time_is_network_synced());
    receive(jan1 + 30);
    advance(0);
    assert(Wire.writes == 2 && Wire.registers[0] == 0x33);
    online = false;
    strcpy(config.timezone, "UTC0");
    time_apply_timezone();
    assert(time_get_hour() == 6 && Wire.writes == 2);
    advance(0);
    assert(Wire.writes == 3 && Wire.registers[2] == 0x06);
    online = true;
    advance(six_hours - 60001);
    assert(starts == 1);
    advance(1);
    assert(starts == 2 && time_is_network_synced());
}

static void retry_across_wrap() {
    tick = UINT32_MAX - 100;
    time_init();
    assert(!starts && !time_is_available());
    online = true;
    time_loop();
    advance(4999);
    advance(1);
    advance(54999);
    assert(starts == 1);
    advance(1);
    assert(starts == 2);
    advance(5000);
    online = false;
    receive(jan1); // SNTP is still active after the foreground timeout.
    advance(1);
    online = true;
    advance(60000);
    assert(starts == 2 && time_is_available() && !Wire.writes);
}

static void valid_at_deadline() {
    Wire.present = true;
    time_init();
    online = true;
    time_loop();
    advance(4999);
    assert(starts == 1 && !time_is_available() && !Wire.writes);
    epoch = 1600000000;
    advance(1); // Check again at timeout, even one ms after the last poll.
    assert(time_is_available() && !time_is_network_synced() && Wire.writes == 1);
    advance(60000);
    assert(starts == 1 && Wire.writes == 1);
}

static void late_at_retry(bool reconnect) {
    tick = UINT32_MAX - 2500;
    Wire.present = true;
    online = true;
    time_init();
    advance(5000);
    online = false;
    tick += 55000;
    if (reconnect) time_loop(); // Retry became due while still offline.
    receive(jan1);
    receive(jan1 + 1);
    online = true;
    advance(0);
    assert(starts == 1 && Wire.writes == 1 && Wire.registers[0] == 0x04);
    advance(six_hours - 1);
    assert(starts == 1);
    advance(1);
    assert(starts == 2);
}

static void daylight_saving(bool fall) {
    strcpy(config.timezone, "EST5EDT,M3.2.0,M11.1.0");
    Wire.present = true;
    // Start outside the repeated hour. The DS1307 counts local seconds
    // continuously, including through the missing or repeated hour.
    const uint8_t spring_seed[] = {0x59, 0x59, 1, 1, 8, 3, 0x26};
    memcpy(Wire.registers, spring_seed, sizeof(spring_seed));
    if (fall) {
        Wire.registers[2] = 0;  // Nov 1, 2026 at 00:59:59
        Wire.registers[4] = 1;
        Wire.registers[5] = 0x11;
    }
    time_init();
    assert(time_is_available() && !time_is_network_synced());
    const unsigned before = reads;
    for (unsigned i = 0; i < 10801; ++i) {
        const unsigned seconds = bcd_to_dec(Wire.registers[2]) * 3600 +
                                 bcd_to_dec(Wire.registers[1]) * 60 + bcd_to_dec(Wire.registers[0]) + 1;
        Wire.registers[2] = dec_to_bcd(seconds / 3600);
        Wire.registers[1] = dec_to_bcd(seconds / 60 % 60);
        Wire.registers[0] = dec_to_bcd(seconds % 60);
        ++epoch;
        advance(1000);
    }
    assert(reads - before <= 181 && !starts && !time_is_network_synced());
    assert(time_get_hour() == (fall ? 3 : 6));
    const time_t expected = epoch;
    epoch = 0;
    assert(rtc_read_time() && epoch == expected && Wire.writes == 1);
}

static void clock_jumps() {
    tick = UINT32_MAX - 30000;
    online = Wire.present = true;
    time_init();
    receive(jan1);
    advance(0);
    assert(Wire.writes == 1 && Wire.registers[2] == 6);

    // Apply the latest zone and clock together, even across a season change.
    receive(jan1 + 182 * 86400); // July 1, 06:02 UTC
    strcpy(config.timezone, "EST5EDT,M3.2.0,M11.1.0");
    time_apply_timezone();
    advance(60000);
    assert(Wire.writes == 2 && Wire.registers[2] == 2 && Wire.registers[5] == 7);
    receive(jan1);
    advance(60000);
    assert(Wire.writes == 3 && Wire.registers[2] == 1 && Wire.registers[5] == 1);
    advance(six_hours - 120001);
    assert(starts == 1 && Wire.writes == 3 && time_is_network_synced());
    advance(1);
    assert(starts == 2);
}

static void concurrent_updates() {
    Wire.present = true;
    online = reply_during_start = true;
    time_init();
    assert(time_is_network_synced() && Wire.writes == 1);
    advance(0);
    assert(Wire.writes == 1); // The startup callback was already consumed.

    // Only the loop accesses Wire. Concurrent callbacks must never clear the
    // trust seen by a reader while the loop consumes their notifications.
    std::thread network([] {
        timeval tv = {jan1, 0};
        for (int i = 0; i < 10000; ++i) sync_callback(&tv);
    });
    for (int i = 0; i < 10000; ++i) {
        advance(1);
        assert(time_is_network_synced());
    }
    network.join();
    advance(0);
    assert(starts == 1 && Wire.writes > 1);
    const unsigned writes = Wire.writes;
    advance(0);
    assert(Wire.writes == writes);
}

int main(int argc, char** argv) {
    assert(argc == 2);
    strcpy(config.timezone, "UTC0");
    if (!strcmp(argv[1], "dropped")) dropped_and_slow();
    else if (!strcmp(argv[1], "seeded")) offline_and_seeded();
    else if (!strcmp(argv[1], "wrap")) retry_across_wrap();
    else if (!strcmp(argv[1], "deadline")) valid_at_deadline();
    else if (!strcmp(argv[1], "late")) late_at_retry(false);
    else if (!strcmp(argv[1], "reconnect")) late_at_retry(true);
    else if (!strcmp(argv[1], "spring")) daylight_saving(false);
    else if (!strcmp(argv[1], "fall")) daylight_saving(true);
    else if (!strcmp(argv[1], "jumps")) clock_jumps();
    else if (!strcmp(argv[1], "concurrent")) concurrent_updates();
    else return 1;
}
