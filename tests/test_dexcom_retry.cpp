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
static bool lease=false,online=true,fail_task=false;
static AppConfig config{};
bool scripted_begin=true;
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
 advance(reply.seconds);response=reply.body;return reply.code;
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
// Wait for the scheduled poll, and check that it is not early.
static unsigned next() {
 const size_t queued=replies.size();
 if(!dexcom_schedule.ready(millis())) {
  advance_ms(dexcom_schedule.deadline-uint32_t(millis())-1);http_loop();
  assert(replies.size()==queued);advance_ms(1);
 }
 http_loop();return finish();
}
static void fresh(bool session=true) {
 config.glucose_enabled=true;config.dexcom_us=true;config.data_source=1;config.poll_interval_sec=60;
 scripted_begin=online=true;fail_task=false;http_init();
 if(session) {strcpy(dexcom_session_id,"session-id-0123456789");dexcom_session_time_ms=millis();}
}
// Four failures in a row wait as they always have, and each one counts.
template<typename Script> static void keeps_backoff(Script script) {
 const unsigned expected[]={60,120,300,300};
 const int before=failure_count;
 for(int i=0;i<4;++i) {script();assert(next()==expected[i] && failure_count==before+i+1);}
}
template<typename Script> static void every_minute(Script script) {
 for(int i=0;i<4;++i) {script();assert(next()==60);}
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

 // From the third failure, an empty list is checked 45 s after each expected sample.
 fresh();
 uint32_t sampled=epoch-20;
 expect(READ,200,reading(sampled));poll();assert(dexcom_schedule.lastTimestamp==sampled);
 advance(700);
 expect(READ,200,"[]");assert(poll()==60);
 expect(READ,200,"[]");assert(next()==120);
 for(int i=0;i<6;++i) {
  expect(READ,200,"[]");
  const unsigned wait=next(),phase=(epoch+wait-sampled)%300;
  assert(wait>=15 && wait<315 && phase>=45 && phase<=60);
 }
 // Only an empty list counts: an error object or a non-JSON page does not.
 for(const char* body:{"{\"Code\":\"SessionIdNotFound\"}","null","<html>",""}) {
  fresh();expect(READ,200,reading(epoch-20));poll();
  keeps_backoff([body] {expect(READ,200,body);});
 }
 // With no reading to align to, or no clock, use the ordinary backoff.
 fresh();keeps_backoff([] {expect(READ,200,"[]");});
 fresh();expect(READ,200,reading(epoch-20));poll();
 const uint32_t kept=epoch;epoch=0;
 keeps_backoff([] {expect(READ,200,"[]");});
 epoch=kept;

 // A failure before the request must not reuse the previous attempt's code.
 fresh();expect(READ,-1);assert(next()==60 && last_response_code==-1);
 scripted_begin=false;
 assert(next()==120);assert(next()==300);assert(next()==300);
 scripted_begin=true;

 // Five failures silence glucose alarms. One-minute retries must not reach that
 // count sooner than the 60, 120, 300, 300 s backoff did (780 s).
 fresh();expect(READ,200,reading(epoch-20));poll();
 expect(READ,-1,"",0);poll();assert(failure_count==1);
 uint64_t first=clock_ms;
 while(http_get_failure_count()<5) {expect(READ,-1,"",0);next();}
 assert(clock_ms-first==780000);
 // A new reading, five seconds old when it arrives, clears the count.
 expect(READ,200,reading(epoch+60-5),0);
 assert(next()==310 && http_get_failure_count()==0 && http_time_since_last_reading()==5000);
 expect(READ,-1,"",0);poll();assert(http_get_failure_count()==1);

 // The same when an extra retry ends in another kind of failure: no connection
 // at 0, 60, 420 and 780 s, HTTP errors at 120 and 480 s. Counting every HTTP
 // error reached five at 480 s.
 fresh();expect(READ,200,reading(epoch-20));poll();
 first=clock_ms;
 const unsigned at[]={0,60,120,420,480,780,840,1140};
 const int code[]={-1,-1,503,-1,503,-1,503,-1},counts[]={1,2,2,3,3,4,4,5};
 for(int i=0;i<8;++i) {
  expect(READ,code[i],"",0);const unsigned wait=i ? next():poll();
  assert(clock_ms-first==at[i]*1000ULL && http_get_failure_count()==counts[i]);
  assert(wait==(code[i]==-1 ? 60u:300u));
 }
 // Nor does a retry whose worker could not start, or one the owner asked for.
 fresh();expect(READ,-1,"",0);poll();expect(READ,-1,"",0);next();
 fail_task=true;next();assert(last_response_code==-1000 && failure_count==2 && !lease);
 fail_task=false;
 for(int i=0;i<10;++i) {expect(READ,-1,"",0);poll();}
 assert(failure_count==2);

 // A reply without a usable value is a failure too. It must not clear the last
 // good reading: an extra retry could then silence its alarm sooner.
 for(const char* body:{"[{}]","[null]","[7]","[{\"Value\":0}]","[{\"Value\":-5}]","[{\"Value\":\"x\",\"Trend\":4}]"}) {
  fresh();const uint32_t good=epoch-20;expect(READ,200,reading(good),0);poll();
  const unsigned long age=http_time_since_last_reading();const uint64_t since=clock_ms;
  for(int i=0;i<4;++i) {
   expect(READ,200,body,0);const unsigned wait=next();
   assert(wait==(i==0 ? 60u : i==1 ? 120u : 300u) && http_get_failure_count()==i+1);
   const GlucoseReading kept=http_get_reading();
   assert(kept.valid && kept.glucose==60 && kept.timestamp==good && kept.trend==TREND_FLAT);
   // It still ages, so it still becomes stale.
   assert(http_time_since_last_reading()==age+(clock_ms-since));
  }
  assert(glucose_display_is_stale(1,http_time_since_last_reading(),20,http_get_failure_count()));
 }
 // With nothing good to keep, it does not invent a reading.
 fresh();expect(READ,200,"[{}]");poll();assert(!http_get_reading().valid && !http_has_ever_received());

 // Any mix, through a dropped Wi-Fi link, compared with the old schedule.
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
   const unsigned kind=random_source()%4;
   if(attempt) advance_ms(dexcom_schedule.deadline-uint32_t(millis()));
   if(clock_ms>=down && clock_ms<up) {online=false;http_loop();advance_ms(up-clock_ms);online=true;}
   expect(READ,kind==0 ? -1 : kind==1 ? 503 : 200,kind==2 ? "[]" : kind==3 ? "[{}]" : "",hold);
   if(attempt) next();else poll();
   assert(http_get_reading().valid && http_get_reading().glucose==60);
   if(http_get_failure_count()==seen) continue;
   assert(http_get_failure_count()==++seen);
   if(seen==1) {old=clock_ms;continue;}
   old+=seen==2 ? 60000 : seen==3 ? 120000 : 300000;
   if(old>=down && old<up) old=up;
   old+=hold*1000;
   assert(clock_ms>=old);
  }
 }
}
