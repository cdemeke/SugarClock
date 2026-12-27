// Runs the real http_client.cpp, from the poll loop to the retry deadline,
// against scripted Dexcom replies and a virtual clock.
#include <cassert>
#include <ctime>
#include <deque>
#include <random>
#include "Arduino.h"
uint32_t epoch_now();
#define time(unused) time_t(epoch_now())
#include "../src/http_client.cpp"

struct Reply {const char* path;int code;const char* body;unsigned seconds;};
static std::deque<Reply> replies;
static uint64_t clock_ms=1000;
static uint32_t epoch=2000000000;
static bool lease=false,online=true,fail_task=false,phone=false;
static AppConfig config{};
bool scripted_begin=true;
// A server that connects, then never answers: the library decides how long it holds.
constexpr unsigned STALL=~0U;
constexpr const char* AUTH="AuthenticatePublisherAccount";
constexpr const char* LOGIN="LoginPublisherAccountById";
constexpr const char* READ="ReadPublisherLatestGlucoseValues";
// Queue one Dexcom reply. The body must outlive the poll.
static void expect(const char* path,int code,const char* body="",unsigned seconds=1) {
 Reply reply;reply.path=path;reply.code=code;reply.body=body;reply.seconds=seconds;replies.push_back(reply);
}
static void expect_auth() {expect(AUTH,200,"\"account-id-0123456789\"");}
static void expect_login() {expect_auth();expect(LOGIN,200,"\"session-id-0123456789\"");}

unsigned long millis() {return uint32_t(clock_ms);}
uint32_t epoch_now() {return epoch;}
// Both clocks move together, so a sensor timestamp ages during waits.
static void advance_ms(uint64_t ms) {
 const uint64_t before=clock_ms;clock_ms+=ms;
 if(epoch) epoch+=uint32_t(clock_ms/1000-before/1000);
}
static void advance(unsigned seconds) {advance_ms(seconds*1000ULL);}
int scripted_request(const String& url,String& response) {
 assert(!replies.empty());
 const Reply reply=replies.front();replies.pop_front();
 assert(url.contains(reply.path));
 advance(reply.seconds==STALL ? unsigned(handshake_limit):reply.seconds);response=reply.body;return reply.code;
}
long random(long low,long) {return low;}
int xTaskCreate(void (*task)(void*),const char*,int,void* parameter,int,TaskHandle_t*) {
 if(fail_task) return 0;
 task(parameter);return pdPASS;
}
AppConfig config_snapshot() {return config;}
AppConfig& config_get() {return config;}
void config_lock() {}
void config_unlock() {}
bool config_has_server() {return true;}
bool wifi_is_connected() {return online;}
uint32_t wifi_connection_generation() {return 1;}
bool ble_acquire_network() {if(lease) return false;return lease=true;}
void ble_release_network() {lease=false;}
bool ble_is_connected() {return phone;}
bool time_is_network_synced() {return epoch!=0;}
bool libre_fetch(LibreReading&,bool*) {return false;}
int libre_last_http_code() {return 0;}
void libre_reset_session() {}

static const char* reading(uint32_t sampled) {
 static char body[128];
 snprintf(body,sizeof(body),"[{\"WT\":\"Date(%u000)\",\"Value\":60,\"Trend\":\"Flat\"}]",unsigned(sampled));
 return body;
}
static unsigned finish() {
 assert(replies.empty() && !lease);
 http_loop(); // Publish the finished result.
 return unsigned((dexcom_schedule.deadline-uint32_t(millis()))/1000);
}
// Fetch now, as the web page's test button does, using the queued replies.
// Both return the seconds until the next scheduled poll.
static unsigned poll() {assert(http_force_fetch());http_loop();return finish();}
// Wait for the next automatic poll, and check that it is not early.
static unsigned next() {
 const size_t queued=replies.size();
 const uint32_t at=dexcom_schedule.extraPlanned && !phone ? dexcom_schedule.extraAt:dexcom_schedule.deadline;
 if(!scnet::due(millis(),at)) {
  advance_ms(at-uint32_t(millis())-1);http_loop();
  assert(replies.size()==queued);advance_ms(1);
 }
 http_loop();return finish();
}
static void fresh(bool session=true) {
 config.glucose_enabled=true;config.dexcom_us=true;config.data_source=1;config.poll_interval_sec=60;
 scripted_begin=online=true;fail_task=phone=false;http_init();
 if(session) {strcpy(dexcom_session_id,"session-id-0123456789");dexcom_session_time_ms=millis();}
}
// Four failures in a row wait as they always have, and each one counts.
template<typename Script> static void keeps_backoff(Script script,int from=0) {
 const unsigned expected[]={60,120,300,300};
 const int before=failure_count-from;
 for(int i=from;i<4;++i) {script();assert(next()==expected[i] && failure_count==before+i+1);}
}
// A lost connection is tried again every minute, on top of that schedule.
template<typename Script> static void every_minute(Script script) {
 for(int i=0;i<12;++i) {
  const uint64_t before=clock_ms;script();next();
  assert(!i || clock_ms-before<=90000);
 }
}

int main() {
 // No connection: retry every minute, on a cached session and before login.
 fresh();every_minute([] {expect(READ,-1);});
 fresh(false);every_minute([] {expect(AUTH,-1);});
 // The link can fail after Dexcom accepted the password. Repeating that would
 // send credentials every minute, so it keeps the ordinary backoff.
 fresh(false);keeps_backoff([] {expect_auth();expect(LOGIN,-1);});
 // A stall that held the network for two minutes is not repeated every minute.
 fresh();keeps_backoff([] {expect(READ,-1,"",125);});
 fresh();every_minute([] {expect(READ,-1,"",20);});

 // Login failures, rate limiting, server errors, broken replies and timeouts
 // after connecting all keep the backoff they had.
 for(int code:{400,401,403,429,500,503,-2,-5,-11}) {
  fresh(false);keeps_backoff([code] {expect(AUTH,code,"denied");});
  fresh(false);keeps_backoff([code] {expect_auth();expect(LOGIN,code,"denied");});
  for(bool cached:{true,false}) {
   fresh(cached);
   keeps_backoff([code] {
    if(!dexcom_session_id[0]) expect_login(); // A 500 ends the session.
    expect(READ,code,"denied");
   });
  }
 }
 // Sharing turned off (a null session) is a login failure too.
 fresh(false);
 keeps_backoff([] {expect_auth();expect(LOGIN,200,"\"" DEXCOM_NULL_SESSION "\"");});

 // Replies that are not a list of readings keep it too, even with no elements.
 for(const char* body:{"{}","{\"Code\":\"SessionIdNotFound\"}","null","<html>","","[{}]"}) {
  fresh();expect(READ,200,reading(epoch-20));poll();
  keeps_backoff([body] {expect(READ,200,body);});
 }
 // So does an empty list if no reading, or no network time, came before it.
 fresh();keeps_backoff([] {expect(READ,200,"[]");});
 fresh();const uint32_t set=epoch;epoch=0;expect(READ,200,reading(set-20));poll();
 keeps_backoff([] {expect(READ,200,"[]");});epoch=set;

 // Sensor gap: the reading list is empty. Look again two minutes after each
 // attempt, so a new reading is found long before the next scheduled one.
 fresh();expect(READ,200,reading(epoch-20),0);poll();advance(600);
 uint64_t gap=clock_ms;unsigned tries=0;
 expect(READ,200,"[]",0);poll();
 while(clock_ms-gap<3600000) {
  const uint64_t before=clock_ms;const int counted=failure_count;
  dexcom_session_time_ms=millis();
  expect(READ,200,"[]",0);next();++tries;
  assert(clock_ms-before<=120000 && clock_ms-before>=60000);
  // The schedule's own attempts count when they always did; the extra ones never.
  const uint64_t since=clock_ms-gap;
  const bool scheduled=since==60000 || (since>=180000 && (since-180000)%300000==0);
  assert(dexcom_extra_try==!scheduled && failure_count==counted+scheduled);
  assert(http_get_failure_count()==failure_count && http_get_reading().glucose==60);
 }
 assert(tries==36); // At most one request every 100 s.
 // The new reading ends the gap at once.
 while(!dexcom_schedule.extraPlanned) {expect(READ,200,"[]",0);next();}
 expect(READ,200,reading(epoch+120-5),0);
 assert(next()==310 && dexcom_extra_try && http_get_failure_count()==0 && http_time_since_last_reading()==5000);

 // A connected phone is not interrupted by them, and they resume when it leaves.
 for(bool connected:{false,true}) {
  fresh();expect(READ,200,reading(epoch-20),0);poll();advance(600);phone=connected;
  gap=clock_ms;tries=0;
  while(clock_ms-gap<3600000) {
   if(replies.empty()) expect(READ,200,"[]",0);
   dexcom_session_time_ms=millis();
   http_loop();if(replies.empty()) {finish();++tries;}
   advance(1);
  }
  replies.clear();
  assert(tries==(connected ? 14:36));
 }
 phone=false;advance(130);expect(READ,200,"[]",0);http_loop();finish();

 // They never log in. Once an hour has passed they keep using the session, and
 // the next scheduled attempt logs in as it always has.
 fresh();expect(READ,200,reading(epoch-20),0);poll();advance(600);
 expect(READ,200,"[]",0);poll();for(int i=0;i<2;++i) {expect(READ,200,"[]",0);next();}
 assert(dexcom_schedule.extraPlanned);dexcom_session_time_ms=millis()-3500000;
 expect(READ,200,"[]",0);next();assert(dexcom_extra_try && dexcom_schedule.extraPlanned);
 expect(READ,200,"[]",0);next();assert(dexcom_extra_try);
 expect_login();expect(READ,200,"[]",0);next();assert(!dexcom_extra_try && dexcom_schedule.extraPlanned);
 // If that session has ended, finding that out is left to the schedule as well.
 expect(READ,500,"{}",0);next();assert(dexcom_extra_try && dexcom_session_id[0] && !dexcom_schedule.extraPlanned);
 expect(READ,500,"{}",0);next();assert(!dexcom_extra_try && !dexcom_session_id[0]);
 expect_login();expect(READ,200,"[]",0);next();assert(!dexcom_extra_try && !dexcom_schedule.extraPlanned);

 // Extra tries for a lost connection still log in when that is due.
 fresh();for(int i=0;i<2;++i) {expect(READ,-1,"",0);i ? next():poll();}
 dexcom_session_time_ms=millis()-3600000;expect(AUTH,-1,"",0);next();assert(dexcom_extra_try);

 // Any error during the gap leaves the reading, the count and the schedule alone.
 // It also ends these tries until the next success, except a lost connection,
 // which only pauses them until Dexcom answers again.
 for(const char* body:{"<html>","[{\"Value\":0}]","{}","[{\"WT\":"}) for(int code:{200,429,500,503,-11,-1}) {
  fresh();const uint32_t good=epoch-20;expect(READ,200,reading(good),0);poll();
  advance(600);gap=clock_ms;expect(READ,200,"[]",0);poll();
  for(int i=0;i<2;++i) {expect(READ,200,"[]",0);next();}
  expect(READ,code,body,0);next();
  assert(clock_ms-gap==300000 && dexcom_extra_try && !dexcom_schedule.extraPlanned);
  const GlucoseReading kept=http_get_reading();
  assert(kept.valid && kept.glucose==60 && kept.timestamp==good && http_get_failure_count()==3);
  expect(READ,200,"[]",0);next();
  assert(clock_ms-gap==480000 && !dexcom_extra_try && http_get_failure_count()==4);
  assert(dexcom_schedule.extraPlanned==(code==-1));
 }
 // A stalled extra try gives up before the next scheduled attempt, which still
 // runs on time. Other tries, and #177's extra ones, keep their two minutes.
 fresh();expect(READ,200,reading(epoch-20),0);poll();advance(600);gap=clock_ms;
 expect(READ,200,"[]",0);poll();for(int i=0;i<3;++i) {expect(READ,200,"[]",0);next();}
 assert(clock_ms-gap==300000 && dexcom_schedule.extraPlanned);
 expect(READ,-1,"",STALL);next();assert(dexcom_extra_try && http_get_failure_count()==3);
 assert(clock_ms-gap==435000 && !dexcom_schedule.extraPlanned);
 expect(READ,200,reading(epoch+45-5),0);next();
 assert(clock_ms-gap==480000 && !dexcom_extra_try && http_get_failure_count()==0);
 assert(handshake_limit==120);
 fresh();for(int i=0;i<3;++i) {expect(READ,-1,"",0);i ? next():poll();assert(handshake_limit==120);}
 assert(dexcom_extra_try);

 // A new account, or a fetch that was asked for, starts from a clean state.
 fresh();expect(READ,200,reading(epoch-20),0);poll();advance(600);
 for(int i=0;i<3;++i) {expect(READ,200,"[]",0);i ? next():poll();}
 assert(dexcom_schedule.extraPlanned);const int asked=failure_count;advance(120);
 expect(READ,200,"[]",0);poll();assert(!dexcom_extra_try && failure_count==asked+1);
 http_configuration_changed();expect_login();expect(READ,200,"[]",0);http_loop();finish();
 assert(!dexcom_extra_try && !dexcom_schedule.extraPlanned && failure_count==1);

 // A failure before the request must not reuse the previous attempt's code.
 fresh();expect(READ,-1);assert(next()==60 && last_response_code==-1);
 scripted_begin=false;
 assert(next()==120 && !dexcom_schedule.extraPlanned);assert(next()==300);assert(next()==300);
 scripted_begin=true;

 // Five failures silence glucose alarms. Extra tries must not reach that count
 // sooner than the 60, 120, 300, 300 s schedule does (780 s).
 fresh();expect(READ,200,reading(epoch-20));poll();
 expect(READ,-1,"",0);poll();assert(failure_count==1);
 uint64_t first=clock_ms;unsigned attempts=1;
 while(http_get_failure_count()<5) {expect(READ,-1,"",0);next();++attempts;}
 assert(clock_ms-first==780000 && attempts==14);
 // A new reading, five seconds old when it arrives, clears the count.
 expect(READ,200,reading(epoch+60-5),0);
 assert(next()==310 && http_get_failure_count()==0 && http_time_since_last_reading()==5000);

 // The same outage seen only from the main loop, called every second: extra
 // tries have to start on their own, whatever decides that nothing is due yet.
 for(bool connected:{false,true}) {
  fresh();expect(READ,200,reading(epoch-20));poll();advance(400);phone=connected;
  first=clock_ms;attempts=0;uint64_t last=first;
  while(http_get_failure_count()<5) {
   if(replies.empty()) expect(READ,-1,"",0);
   http_loop();
   if(replies.empty()) {finish();++attempts;assert(clock_ms-last<=(connected ? 300000:60000));last=clock_ms;}
   if(http_get_failure_count()<5) advance(1);
  }
  replies.clear();
  // The fifth failure counts when it always did, with or without them.
  assert(clock_ms-first==780000 && attempts==(connected ? 5:14));
 }
 // A phone can connect or leave at any time. Extra tries stop, then resume
 // within a minute, and the schedule does not move.
 const uint32_t scheduled=dexcom_schedule.deadline;
 advance(60);http_loop();assert(!fetch_complete && !dexcom_schedule.ready(millis()));
 phone=false;advance(59);http_loop();assert(!fetch_complete);
 expect(READ,-1,"",0);advance(1);http_loop();finish();assert(dexcom_extra_try);
 phone=true;advance_ms(scheduled-uint32_t(millis())-1);http_loop();assert(!fetch_complete);
 expect(READ,-1,"",0);advance_ms(1);http_loop();finish();assert(!dexcom_extra_try && failure_count==6);
 // A fetch that was asked for is never an extra try, even when one is due.
 phone=false;advance(60);assert(dexcom_schedule.extra_ready(millis()));
 expect(READ,-1,"",0);poll();
 assert(!dexcom_extra_try && failure_count==7 && dexcom_schedule.deadline==uint32_t(millis())+300000);

 // An extra try that fails in any way leaves no trace on the reading, the count
 // or the schedule. An answer from Dexcom also ends them until the next success.
 for(const char* body:{"[{}]","[null]","[{\"Value\":0}]","[]","<html>"}) for(int code:{200,503}) {
  fresh();const uint32_t good=epoch-20;expect(READ,200,reading(good),0);poll();
  const unsigned long age=http_time_since_last_reading();first=clock_ms;
  expect(READ,-1,"",0);poll();expect(READ,-1,"",0);next();
  expect(READ,code,body,0);assert(next()==60 && clock_ms-first==120000 && dexcom_extra_try);
  const GlucoseReading kept=http_get_reading();
  assert(kept.valid && kept.glucose==60 && kept.timestamp==good && kept.trend==TREND_FLAT);
  // The reading keeps its age, so it still turns stale on time.
  assert(http_time_since_last_reading()==age+120000 && http_get_failure_count()==2);
  keeps_backoff([] {expect(READ,-1,"",0);},2);
  assert(clock_ms-first==480000 && http_get_failure_count()==4 && !(http_get_failure_count()>=5));
  expect(READ,-1,"",0);next();assert(clock_ms-first==780000 && (http_get_failure_count()>=5));
 }
 // An extra try whose worker could not start is not counted either.
 fresh();expect(READ,-1,"",0);poll();expect(READ,-1,"",0);next();
 fail_task=true;next();assert(last_response_code==-1000 && failure_count==2 && !lease);
 assert(dexcom_schedule.failures==2 && dexcom_schedule.deadline==uint32_t(millis())+60000);
 next();assert(failure_count==3);fail_task=false;

 // Any mix, through a dropped Wi-Fi link and a phone coming and going, compared
 // with the schedule without extra tries.
 std::mt19937 random_source(177);
 for(int run=0;run<300;++run) {
  fresh();expect(READ,200,reading(epoch-20-random_source()%200));poll();
  advance(600+random_source()%600);
  const unsigned hold=random_source()%4;
  const uint64_t down=clock_ms+random_source()%1500*1000,up=down+random_source()%600*1000;
  uint64_t old=0;int seen=0;
  for(int attempt=0;seen<10;++attempt) {
   assert(attempt<200);
   dexcom_session_time_ms=millis();
   phone=random_source()%4==0;
   const unsigned kind=random_source()%8;
   if(attempt) {
    advance_ms((dexcom_schedule.extraPlanned && !phone ? dexcom_schedule.extraAt:dexcom_schedule.deadline)-uint32_t(millis()));
    if(clock_ms>=down && clock_ms<up) {online=false;http_loop();advance_ms(up-clock_ms);online=true;}
    if(!dexcom_schedule.ready(millis()) && (phone || !dexcom_schedule.extra_ready(millis()))) {
     advance_ms(dexcom_schedule.deadline-uint32_t(millis()));
    }
   }
   expect(READ,kind>1 ? -1 : kind ? 503 : 200,kind ? "" : "[]",hold);
   if(attempt) {http_loop();finish();} else poll();
   if(http_get_failure_count()==seen) continue;
   assert(http_get_failure_count()==++seen);
   if(seen==1) {old=clock_ms;continue;}
   old+=seen==2 ? 60000 : seen==3 ? 120000 : 300000;
   if(old>=down && old<up) old=up;
   old+=hold*1000;
   assert(clock_ms==old); // Not one failure sooner, or later.
  }
 }
}
