#ifndef TIME_ENGINE_H
#define TIME_ENGINE_H

#include <stdint.h>

// Initialize time engine (NTP + RTC)
void time_init();

// Apply the configured timezone without waiting for NTP; keep the local RTC in sync.
void time_apply_timezone();

// Time loop - handles NTP resync
void time_loop();

// Check if time is available from any source
bool time_is_available();

// True once network time (SNTP) has been received this boot; RTC time alone
// doesn't count. Use when correctness depends on the clock, e.g. data age.
bool time_is_network_synced();

// True when network time (SNTP) succeeded within max_age_ms of now.
bool time_network_synced_recently(unsigned long max_age_ms);

// Wi-Fi connection generation during which the most recent SNTP sync completed.
uint32_t time_last_network_sync_wifi_generation();

// Get current time components
int time_get_hour();    // 0-23
int time_get_minute();  // 0-59
int time_get_second();  // 0-59

// Get current date components
int time_get_day();       // 1-31
int time_get_month();     // 1-12
int time_get_weekday();   // 0=Sun, 1=Mon, ..., 6=Sat
const char* time_get_month_abbr();  // "JAN", "FEB", etc.

// Get formatted time string
void time_get_string(char* buf, int bufsize, bool use_24h);

// Get uptime in seconds
unsigned long time_get_uptime_sec();

#endif // TIME_ENGINE_H
