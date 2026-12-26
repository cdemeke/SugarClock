// Runs the real polling code (http_client.cpp) and the real alarm choice
// (glucose_engine.cpp), sliced by test_reading_timer.py, on a virtual clock with
// a synthetic glucose server. Each world is run twice: as shipped, and with the
// fixed interval that every clock used before ReadingTimer.
#include <Arduino.h>  // tests/engine_stubs
#include <algorithm>
#include <atomic>
#include <cassert>
#include <climits>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <random>
#include <vector>
#include "alarm_pattern.h"
#include "config_manager.h"
#include "glucose_freshness.h"
#include "http_client.h"
#include "libre_client.h"
#include "network_schedule.h"
#include "trend_mapping.h"
using std::max;
using std::min;

constexpr double NEVER=1e15;
constexpr uint32_t EPOCH=1900000000;
static double hash01(uint64_t x) {  // Repeatable: both runs of a world see the same server.
 x*=0x9E3779B97F4A7C15ull;x^=x>>31;x*=0xBF58476D1CE4E5B9ull;x^=x>>29;return double(x%1000003)/1000003;
}
// All times are ms of true time since boot.
struct World {
 int source=0,interval=60;
 double cadence=60000,phase=0,publish=20000;   // Sample k is taken at phase+k*cadence.
 double jitter=0,late=0,missing=0,flaky=0;     // ms, then chances per reading or request.
 double reply=1000,replySpread=0,failure=1000; // How long requests take.
 double outageFrom=NEVER,outageTo=NEVER,frozenFrom=NEVER;
 double noTaskFrom=NEVER,noTaskTo=NEVER;       // Too little memory to start a request.
 double syncedAt=0,clockError=0,contention=0;
 bool stampsRequestTime=false,timestamps=true;
 uint32_t bootMillis=5000;
 uint64_t seed=0;
 double chance(int64_t k,int kind) const {return hash01(seed*977+uint64_t(k+100000)*13+uint64_t(kind));}
 double sampled(int64_t k) const {return phase+double(k)*cadence;}
 double published(int64_t k) const {
  if(chance(k,1)<missing) return NEVER;
  return sampled(k)+publish+jitter*chance(k,2)+(chance(k,3)<late ? 30000+120000*chance(k,4) : 0);
 }
 int64_t newest(double at) const {
  if(at>=frozenFrom) at=frozenFrom;
  int64_t k=int64_t(floor((at-phase)/cadence));
  while(published(k)>at) --k;
  return k;
 }
};
static World world;
static double now=0;  // True ms since boot.
static std::mt19937 loopDelay;
static double synced_epoch(double at) {return EPOCH+(at+world.clockError)/1000;}

unsigned long millis() {return uint32_t(uint64_t(now)+world.bootMillis);}
bool time_is_network_synced() {return now>=world.syncedAt;}
#define time(unused) time_t(synced_epoch(now))
static AppConfig cfg{};
AppConfig& config_get() {return cfg;}
AppConfig config_snapshot() {return cfg;}
void config_lock() {}
void config_unlock() {}
bool ble_is_connected() {return false;}
bool wifi_is_connected() {return true;}
bool config_has_server() {return true;}
uint32_t wifi_connection_generation() {return 1;}
bool ble_acquire_network() {  // Weather, update checks or a phone use the network now and then.
 return !world.contention || hash01(world.seed+uint64_t(now/20000))>=world.contention;
}
void ble_release_network() {}
static double requestAt=0;
static std::vector<double> requests;
static void advance(double to);
// One request: moves the clock to the reply. Returns the reading, or -1.
static int64_t fetch_sample() {
 const double u=hash01(world.seed*31+uint64_t(requestAt/1000));
 const double end=requestAt+world.reply+world.replySpread*u;
 const bool fails=(end>=world.outageFrom && end<world.outageTo) || world.chance(int64_t(requestAt/1000),5)<world.flaky;
 advance(fails ? requestAt+world.failure : end);
 return fails ? INT64_MIN : world.newest(end);
}
static uint32_t stamp(int64_t k) {
 if(!world.timestamps) return 0;
 return uint32_t(EPOCH+(world.stampsRequestTime ? now : world.sampled(k))/1000);
}

// --- What generic_fetch() and libre_fetch_glucose() need
struct String {bool ok=false;uint32_t timestamp=0;};
struct JsonValue {
 const char* key;const String& reply;
 int operator|(int other) const {return !strcmp(key,"glucose") ? 50 : other;}
 unsigned long operator|(unsigned long other) const {return !strcmp(key,"timestamp") ? reply.timestamp : other;}
 const char* operator|(const char* other) const {return other;}
};
struct JsonDocument {String reply;JsonValue operator[](const char* key) const {return {key,reply};}};
struct DeserializationError {bool failed;explicit operator bool() const {return failed;} const char* c_str() const {return "";}};
static DeserializationError deserializeJson(JsonDocument& doc,const String& body) {doc.reply=body;return {!body.ok};}
struct WiFiClientSecure {void setInsecure() {} void setTimeout(int) {} void setHandshakeTimeout(unsigned long) {}};
#define HTTP_CODE_OK 200
struct HTTPClient {
 String body;
 bool begin(WiFiClientSecure&,const char*) {return true;}
 void setTimeout(int) {}
 void addHeader(const char*,const char*) {}
 void end() {}
 int GET() {
  const int64_t k=fetch_sample();
  if(k==INT64_MIN) return -1;
  body.ok=true;body.timestamp=stamp(k);
  return HTTP_CODE_OK;
 }
 String getString() {return body;}
};
static int libreCode=0;
int libre_last_http_code() {return libreCode;}
void libre_reset_session() {}
bool libre_fetch(LibreReading& out,bool* attempted) {
 *attempted=time_is_network_synced();
 if(!*attempted) return false;
 const int64_t k=fetch_sample();
 libreCode=k==INT64_MIN ? -1 : 200;
 if(k==INT64_MIN) return false;
 out.glucose=50;out.trend=TREND_FLAT;out.timestamp=stamp(k);
 const double age=floor(synced_epoch(now))-double(out.timestamp);
 out.age_sec=age>0 ? static_cast<unsigned long>(age) : 0;
 return out.age_sec<=600;  // Like LibreSession: older readings are a failure.
}
#define random(low,high) (low)
typedef int portMUX_TYPE;
#define portMUX_INITIALIZER_UNLOCKED 0
#define portENTER_CRITICAL(mux) (void)(mux)
#define portEXIT_CRITICAL(mux) (void)(mux)
constexpr int pdPASS=1;
static int xTaskCreate(void (*task)(void*),const char*,int,void* parameter,int,void*) {
 requestAt=now;requests.push_back(now);
 if(now>=world.noTaskFrom && now<world.noTaskTo) return pdPASS-1;
 task(parameter);return pdPASS;
}
static void vTaskDelete(void*) {}
static unsigned uxTaskGetStackHighWaterMark(void*) {return 0;}
struct {unsigned getFreeHeap() {return 0;} unsigned getMinFreeHeap() {return 0;}} ESP;
#define MALLOC_CAP_8BIT 0
static unsigned heap_caps_get_largest_free_block(int) {return 0;}
#define dexcom_fetch_glucose() false
#include "http_client_state.inc"
#include "http_client_polling.inc"
#define FAILURE_STALE_COUNT 5
#include "alarm_due.inc"

struct Result {
 double alarmFrom=NEVER,silentAt=NEVER,noDataAt=NEVER;
 bool silencedByFailures=false,soundingBefore=false;  // Before the outage.
 unsigned long lastTimestamp=0;
 std::vector<double> waits;  // From published to held by the clock, per reading.
};
static Result result;
static AlarmKind sounding=ALARM_NONE;
static void note_alarm(double at) {
 const AlarmKind due=glucose_alarm_due();
 if(due==sounding) return;
 if(due==ALARM_URGENT && result.alarmFrom==NEVER) result.alarmFrom=at;
 if(sounding==ALARM_URGENT) {  // Its last end counts.
  result.silentAt=at;result.silencedByFailures=http_get_failure_count()>=FAILURE_STALE_COUNT;
 }
 if(due==ALARM_TECHNICAL && result.noDataAt==NEVER) result.noDataAt=at;
 sounding=due;
 if(at<min(min(world.outageFrom,world.noTaskFrom),world.frozenFrom)) result.soundingBefore=due==ALARM_URGENT;
}
// Moves the clock, noting to the ms when a reading's age ends or starts an alarm.
static void advance(double to) {
 while(true) {
  double low=now,high=to;
  now=to;
  if(glucose_alarm_due()==sounding) return;
  while(high-low>1) {now=(low+high)/2;if(glucose_alarm_due()==sounding) low=now;else high=now;}
  now=high;note_alarm(high);
 }
}
static uint32_t next_wait() {
 return reading_timer.next_wait(uint32_t(max(15,cfg.poll_interval_sec))*1000);
}
static void start(const World& w,bool fixed) {
 world=w;now=0;requests.clear();result={};sounding=ALARM_NONE;loopDelay.seed(uint32_t(w.seed));
 cfg.glucose_enabled=cfg.alert_enabled=true;cfg.data_source=w.source;cfg.poll_interval_sec=w.interval;
 cfg.thresh_urgent_low=55;cfg.alert_low=70;cfg.alert_high=250;
 configuration_changed=fetch_complete=force_requested=false;
 http_init();reading_timer.unsuitable=fixed;
}
static void run_until(double end) {
 int64_t held=INT64_MIN;
 while(now<end) {
  const size_t before=requests.size();
  http_loop();
  if(requests.size()!=before) {  // The next pass publishes the reply.
   now+=1;http_loop();note_alarm(now);
   if(!world.stampsRequestTime && published.ever) {
    const int64_t k=int64_t(llround((double(published.reading.timestamp)+.5-EPOCH-world.phase/1000)*1000/world.cadence));
    if(k!=held && held!=INT64_MIN) result.waits.push_back(now-world.published(k));
    held=k;
   }
   continue;
  }
  const int32_t left=last_poll_ms ? int32_t(uint32_t(last_poll_ms)+next_wait()-uint32_t(millis())) : 0;
  if(left>1) {  // Never early.
   advance(min(end,now+left-1));http_loop();assert(requests.size()==before);
   if(now>=end) break;
  }
  advance(now+(left>0 ? 1+loopDelay()%3 : 50));
 }
 result.lastTimestamp=published.reading.timestamp;
}
static Result run(const World& w,double end,bool fixed) {
 start(w,fixed);run_until(end);return result;
}
static double quantile(std::vector<double> v,double q) {
 std::sort(v.begin(),v.end());return v[min(v.size()-1,size_t(double(v.size())*q))];
}

#ifndef READING_TIMER_EXPERIMENT
// Requests must be at least 15 s apart and never further apart than the interval.
static void check_spacing(const World& w) {
 for(size_t i=1;i<requests.size();++i) {
  const double gap=requests[i]-requests[i-1];
  assert(gap>=15000);
  assert(gap<=w.interval*1000+(w.contention ? 200000 : 5+w.reply+w.replySpread+w.failure));
 }
}
static void test_readings_arrive_sooner() {
 for(int source : {0,3}) for(double cadence : {60000.,300000.}) {
  std::vector<double> before,after;size_t requestsBefore=0,requestsAfter=0;
  for(int i=0;i<40;++i) {
   World w;w.source=source;w.cadence=cadence;w.seed=uint64_t(i+1);
   w.phase=-cadence*hash01(uint64_t(i)*7+1);w.publish=2000+43000*hash01(uint64_t(i)*7+2);
   w.bootMillis=i%2 ? UINT32_MAX-3600000 : 5000;  // Half of them roll over while running.
   Result r=run(w,12*3600000.,true);requestsBefore+=requests.size();before.insert(before.end(),r.waits.begin(),r.waits.end());
   check_spacing(w);
   r=run(w,12*3600000.,false);requestsAfter+=requests.size();after.insert(after.end(),r.waits.begin(),r.waits.end());
   check_spacing(w);
  }
  printf("%s %3.0f s readings: wait %.1f/%.1f/%.1f -> %.1f/%.1f/%.1f s (median/p90/worst), requests x%.3f\n",
      source ? "Libre " : "custom",cadence/1000,quantile(before,.5)/1000,quantile(before,.9)/1000,quantile(before,1)/1000,
      quantile(after,.5)/1000,quantile(after,.9)/1000,quantile(after,1)/1000,double(requestsAfter)/double(requestsBefore));
  assert(quantile(before,.5)>20000);
  assert(quantile(after,.5)<4000 && quantile(after,.9)<20000 && quantile(after,1)<=quantile(before,1)+1000);
  assert(double(requestsAfter)<1.08*double(requestsBefore));
 }
}
// Sources and clocks it does not suit must send every request exactly when the
// fixed interval does.
static void test_other_sources_are_untouched() {
 std::vector<World> worlds;
 for(double cadence : {45000.,90000.,120000.,240000.,600000.,900000.}) {World w;w.cadence=cadence;worlds.push_back(w);}
 {World w;w.stampsRequestTime=true;worlds.push_back(w);w.interval=300;worlds.push_back(w);}
 {World w;w.timestamps=false;worlds.push_back(w);}
 {World w;w.interval=15;worlds.push_back(w);}
 {World w;w.syncedAt=NEVER;worlds.push_back(w);}     // Readings are dated by arrival.
 {World w;w.clockError=-90000;worlds.push_back(w);}  // The clock is behind the source.
 for(World w : worlds) for(uint64_t seed=1;seed<=20;++seed) {
  w.seed=seed;w.phase=-w.cadence*hash01(seed);
  run(w,24*3600000.,true);const std::vector<double> fixed=requests;
  run(w,24*3600000.,false);
  assert(fixed==requests && !reading_timer.moved);
 }
}
// These look like a one or five minute source until a request is sent early.
// After a few early ones they keep the fixed interval for good.
static void test_lookalikes_are_left_alone() {
 std::vector<World> worlds;
 {World w;w.cadence=20000;worlds.push_back(w);w.cadence=30000;worlds.push_back(w);}
 {World w;w.interval=300;worlds.push_back(w);}  // A one minute source.
 {World w;w.stampsRequestTime=true;w.clockError=20000;worlds.push_back(w);}
 for(World w : worlds) for(uint64_t seed=1;seed<=20;++seed) {
  w.seed=seed;w.phase=-w.cadence*hash01(seed);
  run(w,24*3600000.,false);
  int early=0;
  for(size_t i=1;i<requests.size();++i) early+=requests[i]-requests[i-1]<w.interval*1000-100;
  assert(early<=5 && reading_timer.unsuitable);
  // Back at the times it had before, not up to 16 s off for good.
  assert((uint32_t(last_poll_ms)-reading_timer.fixedAt)%uint32_t(w.interval*1000)<100);
 }
}
static void test_source_and_settings_changes() {
 World w;w.seed=5;w.phase=-30000;
 start(w,false);run_until(3600000);
 assert(reading_timer.confirmed && reading_timer.moved);
 // A new source or account starts from nothing, at once.
 cfg.data_source=3;http_configuration_changed();
 size_t before=requests.size();http_loop();
 assert(requests.size()==before+1 && !reading_timer.confirmed && !reading_timer.moved);
 run_until(2*3600000.);assert(reading_timer.confirmed);
 // A forced fetch runs at once and does not lose the timing.
 now+=5000;force_requested=true;before=requests.size();http_loop();assert(requests.size()==before+1);
 result.waits.clear();run_until(3*3600000.);assert(quantile(result.waits,.5)<4000);
 // A shorter interval applies to the wait already running.
 cfg.poll_interval_sec=15;before=requests.size();run_until(now+61000);assert(requests.size()>=before+4);
 // Dexcom keeps its own schedule and never touches this one.
 cfg.poll_interval_sec=60;cfg.data_source=1;http_configuration_changed();run_until(now+3600000);
 assert(!reading_timer.newest && !reading_timer.wait && !reading_timer.moved);
}
// The count that silences alarms at 5. Once requests have moved, the second
// failure in a row repeats the count of the first; a first failure still shows.
static void test_counted_failures() {
 for(bool fixed : {true,false}) {
  World w;w.seed=3;w.phase=-20000;w.outageFrom=3600000;
  start(w,fixed);run_until(w.outageFrom-2000);assert(http_get_failure_count()==0);
  std::vector<int> counts;
  for(size_t seen=requests.size();counts.size()<6;) {run_until(now+100);if(requests.size()!=seen) {seen=requests.size();counts.push_back(http_get_failure_count());}}
  assert(counts==(fixed ? std::vector<int>{1,2,3,4,5,6} : std::vector<int>{1,1,2,3,4,5}));
 }
}
// Without memory to start a request there is no reply to set the next wait. Each
// failure must still be a full interval apart, and end the alarm no sooner.
static void test_requests_that_cannot_start() {
 for(int source : {0,3}) for(double cadence : {60000.,300000.}) for(int interval : {60,300}) for(bool once : {false,true}) {
  if(cadence<interval*1000) continue;  // Left at the fixed interval.
  World w;w.source=source;w.cadence=cadence;w.interval=interval;w.seed=3;w.phase=-20000;
  cfg.stale_timeout_min=60;
  start(w,false);run_until(4*3600000.);
  while(next_wait()>20000) run_until(now+100);  // About to ask again after 16 s.
  w.noTaskFrom=now;w.noTaskTo=once ? now+20000 : NEVER;
  const double end=now+3600000;
  const Result before=run(w,end,true),after=run(w,end,false);
  size_t first=0;
  while(requests[first]<w.noTaskFrom) ++first;
  assert(requests[first]-requests[first-1]<20000);
  assert(requests[first+1]-requests[first]>=interval*1000);
  if(once) {assert(after.silentAt==NEVER && http_get_failure_count()==0);continue;}
  for(size_t i=first+1;i<requests.size();++i) assert(requests[i]-requests[i-1]>=interval*1000);
  assert(before.silencedByFailures && after.silentAt>=before.silentAt-100);
 }
}
// At a long interval a late reading is not left until the next one is due. If an
// outage starts meanwhile, the fixed interval may have it and we would not.
static void test_late_readings_at_a_long_interval() {
 int newerBefore=0;
 const int RUNS=4000;
 for(int i=0;i<RUNS;++i) {
  World w;w.seed=uint64_t(i)+1;w.source=i%2 ? 3 : 0;w.interval=300;w.cadence=300000;
  w.phase=-w.cadence*hash01(w.seed*7+1);w.publish=2000+43000*hash01(w.seed*7+2);
  w.jitter=60000*hash01(w.seed*7+3);w.late=.1;w.missing=.05;
  w.outageFrom=w.cadence*(20+30*hash01(w.seed*7+4));cfg.stale_timeout_min=20;
  const Result before=run(w,w.outageFrom+1000,true);
  newerBefore+=before.lastTimestamp>run(w,w.outageFrom+1000,false).lastTimestamp;
  check_spacing(w);
 }
 printf("late readings at 300 s: the fixed interval had a newer one in %d of %d outages\n",newerBefore,RUNS);
 assert(newerBefore<RUNS*3/200);
}
// Random outages and frozen sources, each run both ways with a low reading.
static void test_alarms_never_end_sooner() {
 std::mt19937_64 random_(7);
 std::uniform_real_distribution<double> any(0,1);
 const int RUNS=100000;
 int newerBefore=0,moved=0,quiet[2]={0,0};double least=NEVER,most=-NEVER;
 for(int i=0;i<RUNS;++i) {
  World w;w.seed=uint64_t(i)+1;w.source=i%2 ? 3 : 0;w.cadence=i%4<2 ? 60000 : 300000;
  const int intervals[]={60,60,60,30,45,120,300,15};w.interval=intervals[random_()%8];
  w.phase=-w.cadence*any(random_);w.publish=2000+43000*any(random_);
  if(i%3==0) w.jitter=60000*any(random_);
  if(i%5==0) w.missing=.1;
  if(i%7==0) w.late=.1;
  if(i%11==0) w.clockError=-30000*any(random_);
  if(i%13==0) w.syncedAt=1200000*any(random_);
  w.reply=200+3000*any(random_);w.failure=i%2 ? w.reply : 10000;
  w.bootMillis=uint32_t(random_());
  cfg.stale_timeout_min=i%6 ? 20 : 5;
  const double from=w.cadence*(2+14*any(random_));
  (i%4==3 ? w.frozenFrom : i%9==0 ? w.noTaskFrom : w.outageFrom)=from;
  // Or one failure well before it. (If they are closer than an interval, only
  // one of the two may get a good reply in between and start counting again.)
  if(i%10==0 && w.noTaskFrom==NEVER) {w.noTaskFrom=from-w.interval*(3000+2000*any(random_));w.noTaskTo=w.noTaskFrom+w.interval*1000;}
  const double end=from+3600000;
  const Result before=run(w,end,true);
  const Result after=run(w,end,false);
  moved+=reading_timer.moved;
  quiet[0]+=!before.soundingBefore;quiet[1]+=!after.soundingBefore;
  if(before.silentAt==NEVER || !before.soundingBefore || !after.soundingBefore) continue;
  // The fixed interval sometimes has a reading that we were about to fetch.
  if(before.lastTimestamp>after.lastTimestamp) {++newerBefore;continue;}
  const double change=after.silentAt-before.silentAt;
  // 100 ms for loop passes. Ages count from a time in whole seconds, and a clock
  // behind its source dates a reading by its arrival if that comes first.
  const double ageTolerance=1100-w.clockError, tolerance=before.silencedByFailures ? 100 : ageTolerance;
  if(change<-tolerance) printf("world %d ends %.1f s sooner\n",i,-change/1000);
  assert(after.silentAt!=NEVER && change>=-tolerance);
  assert(after.noDataAt>=before.noDataAt-ageTolerance);
  least=min(least,change);most=max(most,change);
 }
 printf("%d paired outages: alarm ends %.1f to %.1f s later; %d moved, %d where the fixed interval had a newer reading, "
     "alarm already silent %d -> %d\n",RUNS,least/1000,most/1000,moved,newerBefore,quiet[0],quiet[1]);
 assert(moved>RUNS/4 && newerBefore<RUNS/50 && quiet[1]<=quiet[0]);
}
int main() {
 test_readings_arrive_sooner();
 test_other_sources_are_untouched();
 test_lookalikes_are_left_alone();
 test_source_and_settings_changes();
 test_counted_failures();
 test_requests_that_cannot_start();
 test_late_readings_at_a_long_interval();
 test_alarms_never_end_sooner();
}
#endif
