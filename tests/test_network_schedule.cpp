#include <cassert>
#include "network_schedule.h"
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

 // No connection: every minute, while the counted failures keep the old pace.
 constexpr auto unreachable=DexcomFailure::Unreachable,noReading=DexcomFailure::NoReading;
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
 s.complete(3000000000U,epoch,0,false,60,unreachable);assert(s.counted && s.failures==2);
 // Any other failure is always counted and waits as before.
 s={};s.complete(0,epoch,0,false,60,unreachable);
 assert(s.complete(1000,epoch,0,false,60)==120 && s.counted);
 assert(s.complete(121000,epoch,0,false,60)==300 && s.counted);
 assert(s.complete(421000,epoch,0,false,60,unreachable)==60 && s.counted);
 assert(s.complete(481000,epoch,0,false,60)==300 && s.counted);
 // Empty list: 45 s after an expected sample, 15 to 314 s away, at any age.
 for(uint32_t age=1;age<=7200;++age) {
  s={};s.complete(0,epoch,epoch,true,60);
  uint32_t wait=s.complete(age*1000,epoch+age,epoch,false,60,noReading);
  assert(wait>=15 && wait<315 && (age+wait)%300==45 && s.counted);
 }
 // No known sample, or a clock that is unset, behind it or out of range.
 for(uint32_t clock:{0U,epoch-1,epoch,4102444800U}) {
  s={};s.complete(0,epoch,epoch,true,60);
  assert(s.complete(0,clock,epoch,false,60,noReading)==60);
  assert(s.complete(0,clock,epoch,false,60,noReading)==120);
  assert(s.complete(0,clock,epoch,false,60,noReading)==300);
 }
 s={};assert(s.complete(0,epoch,0,false,60,noReading)==60);
 // Attempts that take time still never reach a count sooner than the backoff,
 // which starts its next attempt only after waiting in full.
 for(uint32_t held:{1U,5U,15U,20U,30U}) {
  s={};DexcomSchedule old;uint32_t t=0,oldTime=0;unsigned counted=0;
  for(unsigned n=1;n<=10;++n) {
   oldTime+=held;const uint32_t wait=old.complete(oldTime*1000,epoch,0,false,60);
   do {t+=held;s.complete(t*1000,epoch,0,false,60,unreachable,held*1000);t+=60;counted+=s.counted;} while(counted<n);
   assert(t-60>=oldTime);oldTime+=wait;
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
  DexcomSchedule gap=s;uint32_t wait=gap.complete(0,epoch+300+age,epoch,false,60,noReading);
  assert(wait>=15 && wait<315 && (age+wait)%300==107);
 }
 s.complete(0,epoch+615,epoch+600,true,60);assert(s.sampleDelay==45);
 // A sample found after a missing one says nothing about publishing.
 s.complete(0,epoch+915,epoch+600,true,60);
 s.complete(0,epoch+1300,epoch+1200,true,60);assert(s.sampleDelay==45);
 // A replacement sensor on another rhythm moves the alignment.
 s={};s.complete(0,epoch,epoch,true,60);s.complete(0,epoch+1000,epoch,false,60,noReading);
 assert(s.complete(0,epoch+1150,epoch+1130,true,60)==295);
 assert((1800+s.complete(0,epoch+1800,epoch,false,60,noReading)-1130)%300==45);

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
