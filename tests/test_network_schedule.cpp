#include <cassert>
#include <cstdint>
#include <random>
#include <vector>
#include "network_schedule.h"
constexpr uint32_t sampled=2000000000;
struct World {
 uint32_t start=0;                     // millis() at the first failure
 std::vector<scnet::DexcomFailure> reasons;
 std::vector<uint32_t> holds;          // seconds, by attempt
 std::vector<uint32_t> forced;         // seconds at which the owner asks for a fetch
 uint32_t offlineFrom=0,offlineTo=0;   // seconds without Wi-Fi
};
// Seconds from the first failure to each counted one, on this schedule or, for
// comparison, on the one before it: 60, 120, then 300 s, with every failure counted.
static std::vector<uint32_t> counted_at(const World& w,scnet::DexcomSchedule s,bool before,uint32_t age) {
 std::vector<uint32_t> times;uint32_t t=0;
 for(size_t i=0;times.size()<10;++i) {
  assert(i<w.reasons.size()); // The count never stalls.
  if(i) t+=w.holds[i];
  const uint32_t wait=s.complete(w.start+t*1000,sampled+age+t,sampled,false,60,w.reasons[i],w.holds[i]*1000);
  const uint32_t old=i==0 ? 60 : i==1 ? 120 : 300;
  // An HTTP error never brings the next request forward.
  if(w.reasons[i]==scnet::DexcomFailure::Other) assert(wait==old);
  assert(wait>=15 && wait<315);
  if(before || s.counted) times.push_back(t);
  uint32_t next=t+(before ? old:wait);
  for(uint32_t f:w.forced) if(f>t && f<next) next=f;
  if(next>=w.offlineFrom && next<w.offlineTo) next=w.offlineTo;
  t=next;
 }
 return times;
}
int main() {
 using namespace scnet;
 constexpr uint32_t epoch=2000000000;
 assert(dexcom_timestamp("/Date(2000000000000)/")==epoch);
 assert(dexcom_timestamp("Date(2000000000123+0000)")==epoch);
 for(const char* bad : {"", "Date()", "Date(-1)", "Date(2000000000000oops)",
      "Date(20000000000000000000)", "/Date(2000000000000)", "Date(2000000000000)+0000",
      "Date(2000000000000+00)", "Date(2000000000000)junk", "Date(1)"})
  assert(dexcom_timestamp(bad)==0);
 assert(dexcom_timestamp(nullptr)==0);

 DexcomSchedule s;
 assert(s.ready(0));
 // A reading 20 seconds old: aim 15 seconds after the next five-minute sample.
 assert(s.complete(100,epoch,epoch-20,true,60)==295);
 assert(!s.ready(295099));assert(s.ready(295100));
 // A manual fetch before that time retains the timestamp-based target.
 assert(s.complete(20100,epoch+20,epoch-20,true,60)==275);
 // The expected sample is late: two short retries, then a steady two minutes.
 assert(s.complete(295100,epoch+295,epoch-20,true,60)==30);
 assert(s.complete(325100,epoch+325,epoch-20,true,60)==60);
 assert(s.complete(385100,epoch+385,epoch-20,true,60)==120);
 assert(s.complete(505100,epoch+505,epoch-20,true,60)==120);
 // A newly published sample restores alignment immediately.
 assert(s.complete(505100,epoch+505,epoch+300,true,60)==110);
 assert(s.complete(600000,epoch+600,epoch+300,false,60)==60);
 assert(s.complete(660000,epoch+660,epoch+300,false,60)==120);
 assert(s.complete(780000,epoch+780,epoch+300,false,60)==300);
 assert(s.complete(1080000,epoch+1080,epoch+900,true,60)==135);
 // Invalid/missing/future dates and an unset clock use bounded fallback polling.
 assert(s.complete(0,0,epoch,true,60)==60);
 assert(s.complete(0,epoch,0,true,270)==270);
 assert(s.complete(0,epoch,epoch+1,true,3600)==300);
 assert(s.complete(0,epoch,epoch-3601,true,1)==15);
 // Monotonic deadlines survive millis() rollover and NTP changes after receipt.
 assert(s.complete(UINT32_MAX-1000,epoch,epoch,true,60)==315);
 assert(!s.ready(1000));assert(s.ready(313999));
 s={};assert(s.ready(0));

 constexpr auto unreachable=DexcomFailure::Unreachable,noReading=DexcomFailure::NoReading;
 // No connection: every minute, while the counted failures keep the old pace.
 for(uint32_t start:{0U,UINT32_MAX-200000}) {
  s={};unsigned counted=0;
  for(uint32_t t=0;t<=780;t+=60) {
   assert(s.complete(start+t*1000,epoch+t,0,false,60,unreachable)==60);
   assert(!s.ready(start+t*1000+59999) && s.ready(start+t*1000+60000));
   assert(s.counted==(t==0 || t==60 || t==180 || t==480 || t==780));counted+=s.counted;
  }
  assert(counted==5);
 }
 // A backoff left from before a very long Wi-Fi outage does not stop counting.
 s={};s.complete(0,epoch,0,false,60,unreachable);
 s.complete(3000000000U,epoch,0,false,60,unreachable);assert(s.counted && s.countedFailures==2);
 // Whatever ends an extra retry, it does not count, and an HTTP error still
 // waits as long as the same failure in a row always did.
 for(auto why:{DexcomFailure::Other,unreachable,noReading}) {
  s={};s.complete(0,epoch,0,false,60,unreachable);s.complete(60000,epoch,0,false,60,unreachable);
  assert(s.complete(120000,epoch,0,false,60,why)==(why==unreachable ? 60:300) && !s.counted);
  s.complete(180000,epoch,0,false,60,why);assert(s.counted);
 }
 // A success starts both the backoff and the count again.
 s.complete(181000,epoch,epoch-20,true,60);assert(s.counted && !s.failures && !s.countedFailures);
 assert(s.complete(182000,epoch,0,false,60)==60 && s.counted);
 // Empty list, from the third failure: 45 to 60 s after an expected sample.
 for(uint32_t age=1;age<=7200;++age) {
  s={};s.complete(0,epoch,epoch,true,60);s.failures=2;
  const uint32_t wait=s.complete(age*1000,epoch+age,epoch,false,60,noReading),phase=(age+wait)%300;
  assert(wait>=15 && wait<315 && phase>=45 && phase<=60);
 }
 // No known sample, or a clock that is unset, behind it or out of range.
 for(uint32_t clock:{0U,epoch-1,epoch,4102444800U}) {
  s={};s.complete(0,epoch,epoch,true,60);
  assert(s.complete(0,clock,epoch,false,60,noReading)==60);
  assert(s.complete(0,clock,epoch,false,60,noReading)==120);
  assert(s.complete(0,clock,epoch,false,60,noReading)==300);
 }
 s={};s.failures=2;assert(s.complete(0,epoch,0,false,60,noReading)==300);
 // The rule that protects alarms: no mix of failures, holds, forced fetches or
 // lost Wi-Fi reaches a count sooner than the old schedule did.
 std::mt19937 random(177);
 for(int run=0;run<20000;++run) {
  World w;w.start=run%3 ? uint32_t(random()):UINT32_MAX-random()%3000000;
  const bool steady=run%2;const uint32_t hold=random()%(run%4<2 ? 4:31),only=random()%6;
  for(int i=0;i<400;++i) {
   w.reasons.push_back(DexcomFailure(only<3 ? only:random()%3));
   w.holds.push_back(steady ? hold:random()%(hold+1));
  }
  // The old schedule makes fewer attempts, so give both the same hold when the
  // time of an attempt matters.
  if(steady) {
   for(int i=random()%4;i>0;--i) w.forced.push_back(random()%2400);
   if(random()%2) {w.offlineFrom=random()%2400;w.offlineTo=w.offlineFrom+random()%7200;}
  }
  s={};s.lastTimestamp=sampled;
  if(random()%2) { // Leave state behind from an earlier run of failures.
   for(int i=random()%6;i>0;--i) s.complete(w.start-random()%400000,sampled+700,0,false,60,DexcomFailure(random()%3));
   s.complete(w.start,sampled+15,sampled,true,60);
  }
  const uint32_t age=600+random()%600;
  const auto now=counted_at(w,s,false,age),old=counted_at(w,s,true,age);
  for(size_t n=0;n<10;++n) assert(now[n]>=old[n]);
  // Nor much later while one cause lasts and requests take a few seconds.
  if(only<3 && steady && hold<4 && w.forced.empty() && !w.offlineTo) {
   assert(now[4]-old[4]<=300 && now[9]-old[9]<=600);
  }
 }
 // A stalled attempt is not repeated every minute.
 s={};assert(s.complete(0,epoch,0,false,60,unreachable,30000)==60);
 assert(s.complete(60000,epoch,0,false,60,unreachable,30001)==120);
 // Learn slow publishing from the next sample in sequence, and forget it again.
 s={};s.complete(0,epoch,epoch,true,60);
 s.complete(0,epoch+315,epoch,true,60);s.complete(0,epoch+345,epoch,true,60);
 s.complete(0,epoch+407,epoch+300,true,60);assert(s.sampleDelay==107);
 for(uint32_t age=1;age<=7200;++age) {
  DexcomSchedule gap=s;gap.failures=2;
  const uint32_t wait=gap.complete(0,epoch+300+age,epoch,false,60,noReading),phase=(age+wait)%300;
  assert(wait>=15 && wait<315 && phase>=107 && phase<=122);
 }
 s.complete(0,epoch+615,epoch+600,true,60);assert(s.sampleDelay==45);
 // Neither an outage nor a poll held up by lost Wi-Fi changes what was learned.
 for(uint32_t learned:{45U,107U}) for(bool outage:{true,false}) for(uint32_t late:{16U,60U,240U}) {
  DexcomSchedule flap;const uint32_t next=epoch+300;
  flap.complete(0,next+15,epoch,true,60);assert(flap.late==1 && flap.deadline==30000);
  flap.sampleDelay=learned;
  if(outage) flap.complete(30000,next+45,0,false,60,unreachable);
  flap.complete(flap.deadline+(outage ? 0:late*1000),next+45+late,next,true,60);
  assert(flap.sampleDelay==learned && !flap.failures);
 }
 // A sample found after a missing one says nothing about publishing.
 s.complete(0,epoch+915,epoch+600,true,60);
 s.complete(0,epoch+1300,epoch+1200,true,60);assert(s.sampleDelay==45);
 // A replacement sensor on another rhythm moves the alignment.
 s={};s.complete(0,epoch,epoch,true,60);s.complete(0,epoch+1000,epoch,false,60,noReading);
 assert(s.complete(0,epoch+1150,epoch+1130,true,60)==295);
 s.failures=2;
 const uint32_t moved=(1800+s.complete(0,epoch+1800,epoch,false,60,noReading)-1130)%300;
 assert(moved>=45 && moved<=60);

 assert(management_interval(120)==300);
 assert(management_interval(450)==450);
 assert(management_interval(UINT32_MAX)==600);
 // Existing pauses can be reused up to a minute early; idle radio waits a minute.
 assert(!management_ready(239999,300000,true,false));
 assert(management_ready(240000,300000,true,false));
 assert(!management_ready(300000,300000,false,false));
 assert(management_ready(360000,300000,false,false));
 assert(!management_ready(360000,300000,false,false,true));
 assert(management_ready(500000,300000,true,false,true));
 assert(management_ready(600000,300000,false,false,true));
 // Retry and circuit-open deadlines must never be shortened for batching.
 assert(!management_ready(299999,300000,true,true));
 assert(management_ready(300000,300000,true,true));
 assert(!management_ready(300000,300000,false,true));
 assert(management_ready(360000,300000,false,true));
 assert(management_ready(500,UINT32_MAX-500,true,true));
 assert(!management_ready(UINT32_MAX-1000,500,true,true));
 // A fresh manual install runs at its target, before its 60 s permission expires,
 // even with no other paused window and Dexcom or retry batching pending.
 assert(!management_ready(299999,300000,false,false,true,true));
 assert(management_ready(300000,300000,false,false,true,true));
 assert(management_ready(300000,300000,false,true,true,true));
}
