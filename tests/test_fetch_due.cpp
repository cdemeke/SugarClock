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
// The real test in http_loop() for starting a request. If this stops compiling, that rule
// uses something new: http_fetch_due_within() must follow it too, or the reachability
// probe can take the network just before a glucose request. Add it here and try its values.
bool request_starts(uint32_t at) {
 struct {int data_source;} cfg{config.data_source};
 const int source=cfg.data_source;
 const bool force=force_requested;
 const unsigned long interval_ms=max(15,config.poll_interval_sec)*1000UL;
 const uint32_t before=now;now=at;
 const bool starts=[&] {
  (void)source;
#include "http_start.inc"
  return true;
 }();
 now=before;return starts;
}
void test_matches_the_real_schedule() {
 for(int source:{0,1,3}) for(int poll:{5,15,60,300}) {
  config.data_source=source;config.poll_interval_sec=poll;now=1000000;
  last_poll_ms=0;dexcom_schedule={};
  assert(http_fetch_due_within(0) && request_starts(now));
  last_poll_ms=now;dexcom_schedule.complete(now,0,0,false,max(15,poll));
  for(const uint32_t end=now+310000;now<end;now+=250) for(uint32_t ahead:{0,12000,22000}) {
   assert(http_fetch_due_within(ahead)==request_starts(now+ahead));
  }
 }
 config.data_source=1;config.poll_interval_sec=60;last_poll_ms=0;dexcom_schedule={};now=100000;
}

int main() {
 test_matches_the_real_schedule();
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
