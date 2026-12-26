// Runs the real http_client.cpp, from the poll loop to the retry deadline,
// against scripted Dexcom replies and a virtual clock.
#include <cassert>
#include <ctime>
#include <deque>
#include "Arduino.h"
uint32_t epoch_now();
#define time(unused) time_t(epoch_now())
#include "../src/http_client.cpp"

struct Reply {const char* path;int code;String body;unsigned seconds=1;};
static std::deque<Reply> replies;
static uint64_t clock_ms=1000;
static uint32_t epoch=2000000000;
static bool lease=false;
static AppConfig config{};
bool scripted_begin=true;
constexpr const char* AUTH="AuthenticatePublisherAccount";
constexpr const char* LOGIN="LoginPublisherAccountById";
constexpr const char* READ="ReadPublisherLatestGlucoseValues";
const Reply authenticated{AUTH,200,"\"account-id-0123456789\""},logged_in{LOGIN,200,"\"session-id-0123456789\""};

unsigned long millis() {return uint32_t(clock_ms);}
uint32_t epoch_now() {return epoch;}
static void advance(unsigned seconds) {clock_ms+=seconds*1000ULL;if(epoch) epoch+=seconds;}
int scripted_request(const String& url,String& response) {
 assert(!replies.empty());
 Reply reply=replies.front();replies.pop_front();
 assert(url.contains(reply.path));
 advance(reply.seconds);response=reply.body;return reply.code;
}
long random(long low,long) {return low;}
int xTaskCreate(void (*task)(void*),const char*,int,void* parameter,int,TaskHandle_t*) {task(parameter);return pdPASS;}
AppConfig config_snapshot() {return config;}
AppConfig& config_get() {return config;}
void config_lock() {}
void config_unlock() {}
bool config_has_server() {return true;}
bool wifi_is_connected() {return true;}
uint32_t wifi_connection_generation() {return 1;}
bool ble_acquire_network() {if(lease) return false;return lease=true;}
void ble_release_network() {lease=false;}
bool time_is_network_synced() {return epoch!=0;}
bool libre_fetch(LibreReading&,bool*) {return false;}
int libre_last_http_code() {return 0;}
void libre_reset_session() {}

static String reading(uint32_t sampled) {
 char body[128];
 snprintf(body,sizeof(body),"[{\"WT\":\"Date(%u000)\",\"Value\":60,\"Trend\":\"Flat\"}]",unsigned(sampled));
 return body;
}
// Run one poll and return the seconds until the next.
static unsigned poll(std::deque<Reply> script) {
 replies=script;assert(http_force_fetch());http_loop();
 assert(replies.empty() && !lease);
 http_loop(); // Publish the finished result.
 return unsigned((dexcom_schedule.deadline-uint32_t(millis()))/1000);
}
// Wait for the scheduled retry instead of forcing one.
static unsigned next(std::deque<Reply> script) {
 clock_ms+=dexcom_schedule.deadline-uint32_t(millis())-1;http_loop();assert(!lease);
 const size_t expected=script.size();replies=script;
 clock_ms+=1;http_loop();assert(expected && replies.empty());http_loop();
 return unsigned((dexcom_schedule.deadline-uint32_t(millis()))/1000);
}
static void fresh(bool session=true) {
 config.glucose_enabled=true;config.dexcom_us=true;config.data_source=1;config.poll_interval_sec=60;
 scripted_begin=true;http_init();
 if(session) {strcpy(dexcom_session_id,"session-id-0123456789");dexcom_session_time_ms=millis();}
}

int main() {
 // No connection: retry every minute, on a cached session and before login.
 fresh();
 for(int i=0;i<4;++i) assert((i ? next({{READ,-1,""}}):poll({{READ,-1,""}}))==60);
 fresh(false);
 for(int i=0;i<4;++i) assert((i ? next({{AUTH,-1,""}}):poll({{AUTH,-1,""}}))==60);
 // The link can fail after Dexcom accepted the password. Repeating that would
 // send credentials every minute, so it keeps the ordinary backoff.
 fresh(false);
 for(unsigned expected:{60,120,300,300}) assert(poll({authenticated,{LOGIN,-1,""}})==expected);
 // A stall that held the network for two minutes is not repeated every minute.
 fresh();
 for(unsigned expected:{60,120,300,300}) assert(poll({{READ,-1,"",125}})==expected);
 fresh();
 for(int i=0;i<4;++i) assert(poll({{READ,-1,"",20}})==60);

 // Login failures, rate limiting, server errors, broken replies and timeouts
 // after connecting all keep the backoff they had.
 for(int code:{400,401,403,429,500,503,-2,-5,-11}) {
  fresh(false);
  for(unsigned expected:{60,120,300,300}) assert(poll({{AUTH,code,"denied"}})==expected);
  assert(failure_count==4);
  fresh(false);
  for(unsigned expected:{60,120,300,300}) assert(poll({authenticated,{LOGIN,code,"denied"}})==expected);
  for(bool cached:{true,false}) {
   fresh(cached);std::deque<Reply> script{{READ,code,"denied"}};
   if(!cached) {script.push_front(logged_in);script.push_front(authenticated);}
   assert(poll(script)==60);
   if(code==500) script={authenticated,logged_in,{READ,code,"denied"}};else script={{READ,code,"denied"}};
   for(unsigned expected:{120,300,300}) assert(poll(script)==expected);
  }
 }
 // Sharing turned off (a null session) is a login failure too.
 fresh(false);
 for(unsigned expected:{60,120,300})
  assert(poll({authenticated,{LOGIN,200,"\"" DEXCOM_NULL_SESSION "\""}})==expected);

 // An empty list is checked 45 s after each expected sample.
 fresh();
 uint32_t sampled=epoch-20;
 poll({{READ,200,reading(sampled)}});assert(dexcom_schedule.lastTimestamp==sampled);
 advance(700);
 for(int i=0;i<4;++i) {
  unsigned wait=poll({{READ,200,"[]"}});
  assert(wait>=15 && wait<315 && (epoch+wait-sampled)%300==45);
  advance(wait);
 }
 // Only an empty list counts: an error object or a non-JSON page does not.
 for(const char* body:{"{\"Code\":\"SessionIdNotFound\"}","null","<html>",""}) {
  fresh();poll({{READ,200,reading(epoch-20)}});
  for(unsigned expected:{60,120,300,300}) assert(poll({{READ,200,body}})==expected);
 }
 // With no reading to align to, or no clock, use the ordinary backoff.
 fresh();
 for(unsigned expected:{60,120,300,300}) assert(poll({{READ,200,"[]"}})==expected);
 fresh();poll({{READ,200,reading(epoch-20)}});
 const uint32_t kept=epoch;epoch=0;
 for(unsigned expected:{60,120,300,300}) assert(poll({{READ,200,"[]"}})==expected);
 epoch=kept;

 // A failure before the request must not reuse the previous attempt's code.
 fresh();assert(poll({{READ,-1,""}})==60);assert(last_response_code==-1);
 scripted_begin=false;
 for(unsigned expected:{120,300,300}) assert(poll({})==expected);
 scripted_begin=true;

 // Five failures silence glucose alarms. One-minute retries must not reach that
 // count sooner than the 60, 120, 300, 300 s backoff did (780 s).
 fresh();poll({{READ,200,reading(epoch-20)}});
 poll({{READ,-1,"",0}});assert(failure_count==1);
 const uint64_t first=clock_ms;
 while(http_get_failure_count()<5) next({{READ,-1,"",0}});
 assert(clock_ms-first==780000);
 // A new reading clears the count; the next outage starts over.
 next({{READ,200,reading(epoch-5)}});assert(http_get_failure_count()==0);
 poll({{READ,-1,"",0}});assert(http_get_failure_count()==1);
 // An HTTP error during an outage continues the ordinary backoff.
 assert(next({{READ,-1,"",0}})==60 && failure_count==2);
 assert(next({{READ,-1,"",0}})==60 && failure_count==2);
 assert(next({{READ,503,"",0}})==300 && failure_count==3);
 // Slow attempts are timed from their start.
 fresh();poll({{READ,-1,"",15}});next({{READ,-1,"",15}});assert(failure_count==2);
 next({{READ,-1,"",15}});assert(failure_count==2);
 next({{READ,-1,"",15}});assert(failure_count==3);
}
