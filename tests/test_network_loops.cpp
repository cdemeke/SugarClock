#include <atomic>
#include <cassert>
#include <algorithm>
#include "network_schedule.h"
#include "fleet_policy.h"
using std::max;
uint32_t now=100000;
uint32_t millis() {return now;}
struct Config {int data_source=1,poll_interval_sec=60;bool glucose_enabled=true;} config;
using AppConfig=Config;
uint32_t dexcom_fallback_seconds=60;
uint32_t wifi_generation=10,fetch_wifi_generation=0;
uint32_t wifi_connection_generation() {return wifi_generation;}
int polling_source=0;
bool glucoseExpected=false;
bool http_dexcom_due_within(uint32_t) {return glucoseExpected;}
Config config_snapshot() {return config;}
bool online=true,server=true,pausedWindow=false,trustedTime=true,otaBusy=false;
bool lease=false,failTask=false;
bool wifi_is_connected() {return online;}
bool config_has_server() {return server;}
bool wifi_is_ap_mode() {return false;}
bool time_is_available() {return trustedTime;}
bool networkTime=false;
bool time_is_network_synced() {return networkTime;}
bool ota_is_busy() {return otaBusy;}
std::atomic<bool> fetch_running{false},fetch_complete{false},force_requested{false};
std::atomic<bool> configuration_changed{false},http_paused{false},worker_running{false};
bool http_is_fetching() {return fetch_running;}
void http_set_paused(bool value) {http_paused=value;}
bool weatherPaused=false;
void weather_set_paused(bool value) {weatherPaused=value;}
unsigned fetch_generation=0,publications=0;
void publish_result() {++publications;}
unsigned long last_poll_ms=0,demo_last_update_ms=0;
void demo_generate() {demo_last_update_ms=now;}
scnet::DexcomSchedule dexcom_schedule;
void http_init() {dexcom_schedule={};last_poll_ms=0;}
int last_response_code=0;
unsigned failure_count=0;
uint32_t next_attempt_ms=0;
unsigned acquisitions=0,glucoseTasks=0,fleetTasks=0;
bool ble_acquire_network() {if(lease)return false;lease=true;++acquisitions;return true;}
void ble_release_network() {lease=false;}
bool ble_network_batch_window() {return pausedWindow && !lease;}
void fetch_worker(void*) {}
void fleet_worker(void*) {}
FleetManualIntent manual_intent;
int manual_intent_mux=0;
void portENTER_CRITICAL(int*) {}
void portEXIT_CRITICAL(int*) {}
std::atomic<bool> local_request_pending{false},local_request_failed{false};
constexpr int pdPASS=1;
int xTaskCreate(void (*worker)(void*),const char*,int,void*,int,void*) {
 if(failTask) return 0;
 if(worker==fetch_worker) ++glucoseTasks;else ++fleetTasks;
 return pdPASS;
}
struct {template<class... T> void printf(const char*,T...) {} void println(const char*) {}} Serial;
#include "http_loop.inc"
#include "fleet_loop.inc"
#include "http_client.h"
#include "libre_client.h"
GlucoseReading current_reading{};
bool ever_received=false,libreAttempted=false;
unsigned long last_success_ms=0;
int libreCode=0;
int libre_last_http_code() {return libreCode;}
bool libre_fetch(LibreReading&,bool* attempted) {*attempted=libreAttempted;return false;}
void record_reading(int,unsigned long) {assert(false);}
#include "libre_poll.inc"
int main() {
 dexcom_schedule.complete(now,2000000000,2000000000,true,60);
 now+=60000;http_loop();assert(glucoseTasks==0); // Ignore fixed 60s on Dexcom.
 force_requested=true;online=false;http_loop();assert(force_requested && !fetch_running);
 online=true;lease=true;http_loop();assert(force_requested && !fetch_running);
 lease=false;http_loop();assert(glucoseTasks==1 && fetch_running && !force_requested);
 assert(fetch_wifi_generation==10);
 ++wifi_generation;http_loop();assert(fetch_wifi_generation==10); // Never relabel an active result.
 // An active glucose task prevents the management scheduler from overlapping it.
 pausedWindow=true;next_attempt_ms=now;fleet_loop();assert(fleetTasks==0);
 fetch_running=false;fetch_complete=true;lease=false;http_paused=true;
 http_loop();assert(publications==1 && fetch_generation==1);
 assert(fetch_wifi_generation==10);
 http_paused=false;
 // Task creation failure releases the lease and schedules a paced retry.
 force_requested=true;failTask=true;http_loop();
 assert(fetch_wifi_generation==11); // New attempts capture the new connection.
 assert(!lease && !fetch_running && last_response_code==-1000);
 assert(!dexcom_schedule.ready(now+59999) && dexcom_schedule.ready(now+60000));
 failTask=false;failure_count=0;
 configuration_changed=true;http_loop();assert(glucoseTasks==2); // Fresh config starts promptly.
 fetch_running=false;lease=false;
 config.data_source=0;last_poll_ms=now;now+=59999;http_loop();assert(glucoseTasks==2);
 ++now;http_loop();assert(glucoseTasks==3); // Custom HTTP keeps configured cadence.
 {
  // Scheduled Libre polling runs before time_loop on connection. An RTC seed
  // alone cannot authorize a fetch or consume the first poll interval.
  fetch_running=false;lease=false;config.data_source=3;configuration_changed=true;
  const unsigned tasksBefore=glucoseTasks,leasesBefore=acquisitions;
  assert(time_is_available() && !time_is_network_synced());
  http_loop();now+=2149;http_loop();
  assert(glucoseTasks==tasksBefore && acquisitions==leasesBefore && !last_poll_ms);
  ++now;networkTime=true;http_loop();
  assert(glucoseTasks==tasksBefore+1 && last_poll_ms==now && fetch_running);
  fetch_running=false;lease=false;now+=59999;http_loop();
  assert(glucoseTasks==tasksBefore+1);
  ++now;http_loop();assert(glucoseTasks==tasksBefore+2);
  // A manual test during startup reports its clock wait, then the first
  // scheduled poll can run immediately once SNTP delivers a valid reply.
  networkTime=false;fetch_running=false;lease=false;force_requested=true;http_loop();
  assert(glucoseTasks==tasksBefore+3 && !force_requested);
  assert(!libre_fetch_glucose() && !failure_count && last_response_code==0);
  fetch_running=false;fetch_complete=true;ble_release_network();
  ++now;http_loop();assert(!fetch_running && !lease && !last_poll_ms);
  ++now;networkTime=true;http_loop();
  assert(glucoseTasks==tasksBefore+4 && fetch_running && last_poll_ms==now);
  // A provider backoff, a transport failure and an established stream must
  // all keep their normal polling interval.
  libreCode=429;assert(!libre_fetch_glucose() && last_poll_ms==now);
  libreCode=-1;assert(!libre_fetch_glucose() && last_poll_ms==now);
  libreCode=0;libreAttempted=true;
  assert(!libre_fetch_glucose() && last_poll_ms==now && failure_count==1);
  libreAttempted=false;ever_received=true;
  assert(!libre_fetch_glucose() && last_poll_ms==now);
  failure_count=0;
  // SNTP may arrive on the first tick after millis() wraps. Publishing that
  // reply must not queue another worker or shorten Libre's 15 s retry gate.
  config.poll_interval_sec=15;
  fetch_running=false;lease=false;configuration_changed=true;networkTime=false;
  now=UINT32_MAX;http_loop();assert(!fetch_running && !lease);
  ++now;networkTime=true;http_loop();assert(fetch_running && lease);
  fetch_running=false;fetch_complete=true;ble_release_network();
  now=210;http_loop();assert(!fetch_running && !lease);
  now=14999;http_loop();assert(!fetch_running && !lease);
  ++now;http_loop();assert(fetch_running && lease);
  config.poll_interval_sec=60;
  config.data_source=0;networkTime=true;
 }
 fetch_running=false;lease=false;
 // Group a successful management check-in with the existing pause, even early.
 next_attempt_ms=now+30000;fleet_loop();assert(fleetTasks==1 && worker_running && lease);
 assert(http_paused && weatherPaused);
 worker_running=false;lease=false;http_paused=false;weatherPaused=false;
 failure_count=1;fleet_loop();assert(fleetTasks==1); // Do not shorten retry backoff.
 now=next_attempt_ms;fleet_loop();assert(fleetTasks==2);
 worker_running=false;lease=false;pausedWindow=false;failure_count=0;
 next_attempt_ms=now;fleet_loop();assert(fleetTasks==2);
 glucoseExpected=true;now+=60000;fleet_loop();assert(fleetTasks==2);
 glucoseExpected=false;
 now+=60000;trustedTime=false;fleet_loop();assert(fleetTasks==2);
 trustedTime=true;otaBusy=true;fleet_loop();assert(fleetTasks==2);
 otaBusy=false;failTask=true;fleet_loop();
 assert(!worker_running && !lease && !http_paused && !weatherPaused);
 pausedWindow=true;unsigned before=acquisitions;fleet_loop();assert(acquisitions==before);
 // Even with a radio pause available, failed tasks wait 1, 5, then 10 minutes.
 assert(next_attempt_ms==now+60000UL);
 for (uint32_t delay : {300000U,600000U,600000U}) {
  now=next_attempt_ms-1;fleet_loop();assert(acquisitions==before);
  ++now;fleet_loop();++before;
  assert(acquisitions==before && !worker_running && !lease);
  assert(next_attempt_ms==now+delay);
 }
 failTask=false;now=next_attempt_ms;fleet_loop();assert(fleetTasks==3);
 // A manual install runs at once, without a pause to join or a retry delay, so
 // the worker still sees the intent before its 60 s permission expires.
 worker_running=false;lease=false;pausedWindow=false;failure_count=1;glucoseExpected=true;
 manual_intent.request(now);next_attempt_ms=now;fleet_loop();assert(fleetTasks==4);
 assert(manual_intent.consume(now));
 worker_running=false;lease=false;failure_count=0;
 // An explicit check likewise skips batching before the app's 180 s monitor ends.
 local_request_pending=true;next_attempt_ms=now;fleet_loop();assert(fleetTasks==5);
 local_request_pending=false;worker_running=false;lease=false;glucoseExpected=false;
 // A request whose worker cannot start publishes failure before pending clears.
 failure_count=0;local_request_pending=true;failTask=true;next_attempt_ms=now;fleet_loop();
 assert(local_request_failed && !local_request_pending && !lease && !worker_running);
 failTask=false;local_request_failed=false;failure_count=0;
 // Disabled sources neither generate demo data nor acquire a network lease.
 worker_running=false;lease=false;http_paused=false;fetch_running=false;
 config.glucose_enabled=false;
 unsigned tasksBefore=glucoseTasks,leasesBefore=acquisitions,readsBefore=publications;
 for(int source=0;source<3;++source) {
  config.data_source=source;force_requested=true;now+=3600000;http_loop();
  assert(!force_requested && !fetch_running && !lease);
  assert(glucoseTasks==tasksBefore && acquisitions==leasesBefore && publications==readsBefore);
 }
 fetch_complete=true;configuration_changed=true;http_loop();assert(publications==readsBefore);
 fetch_complete=true;http_loop();assert(publications==readsBefore);
 config.glucose_enabled=true;config.data_source=1;configuration_changed=true;
 http_loop();assert(glucoseTasks==tasksBefore+1 && fetch_running);

}
