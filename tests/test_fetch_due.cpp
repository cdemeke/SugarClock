#include <algorithm>
#include <atomic>
#include <cassert>
#include <cstdint>
#include "network_schedule.h"
using std::max;
bool configLocked=false,server=true;
uint32_t now=100000;
unsigned long millis() {assert(!configLocked);return now;}
struct AppConfig {
 int data_source=1,poll_interval_sec=60;bool glucose_enabled=true;
 AppConfig()=default;
 AppConfig(const AppConfig&)=delete; // The real one is about 2 KB; never copy it per pass.
} config;
struct ConfigGuard {
 ConfigGuard() {assert(!configLocked);configLocked=true;}
 ~ConfigGuard() {configLocked=false;}
};
AppConfig& config_get() {assert(configLocked);return config;}
bool config_has_server() {assert(configLocked);return server;}
std::atomic<bool> fetch_running{false},http_paused{false},force_requested{false};
unsigned long last_poll_ms=0;
scnet::DexcomSchedule dexcom_schedule;
#include "http_due.inc"

int main() {
 // The reachability probe holds the network lease only when no request is near.
 constexpr uint32_t probe=22000;
 now=UINT32_MAX-30000; // Deadlines span the rollover.
 dexcom_schedule.complete(now,0,0,false,60);
 assert(!http_fetch_due_within(probe));
 now+=60000-probe-1;assert(!http_fetch_due_within(probe));
 ++now;assert(http_fetch_due_within(probe));
 now+=probe+5000;assert(http_fetch_due_within(probe)); // Overdue still counts.
 dexcom_schedule={};assert(http_fetch_due_within(probe)); // First request is due at once.
 for(int source:{0,3}) {
  config.data_source=source;last_poll_ms=0;assert(http_fetch_due_within(probe));
  last_poll_ms=now;assert(!http_fetch_due_within(probe));
  now+=60000-probe-1;assert(!http_fetch_due_within(probe));
  ++now;assert(http_fetch_due_within(probe));
 }
 last_poll_ms=now;force_requested=true;assert(http_fetch_due_within(probe));
 // Requests that cannot start must not hold the diagnosis back.
 server=false;assert(!http_fetch_due_within(probe));server=true;
 fetch_running=true;assert(!http_fetch_due_within(probe));fetch_running=false;
 http_paused=true;assert(!http_fetch_due_within(probe));http_paused=false;
 config.glucose_enabled=false;assert(!http_fetch_due_within(probe));config.glucose_enabled=true;
 config.data_source=2;assert(!http_fetch_due_within(probe));
 assert(!configLocked);
}
