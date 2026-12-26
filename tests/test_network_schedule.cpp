#include <cassert>
#include <cstdint>
#include <random>
#include <vector>
#include "network_schedule.h"
struct Window {uint32_t from=0,to=0;bool has(uint32_t t) const {return t>=from && t<to;}};
struct World {
 uint32_t start=0;            // millis() at the first failure
 std::vector<char> why;       // by half minute: Lost connection, Empty list or Other failure
 uint32_t hold=0;             // seconds each attempt takes
 std::vector<uint32_t> forced;// seconds at which the owner asks for a fetch
 Window offline,phone;        // seconds without Wi-Fi, and with a phone connected
};
// Seconds from the first failure to each counted one, with or without extra tries.
static std::vector<uint32_t> counted_at(const World& w,scnet::DexcomSchedule s,bool extras) {
 std::vector<uint32_t> times;uint32_t t=0,answered=0;bool extra=false;
 while(times.size()<10) {
  // The cause of a failure depends on when it happens, not on earlier tries.
  const char why=w.why[t/30%w.why.size()];
  if(!times.empty()) t+=w.hold;
  s.complete(w.start+t*1000,2000000600+t,0,false,60,extra,why=='L',w.hold*1000,why=='E');
  if(!extra) times.push_back(t);
  else if(why=='O') assert(++answered==1); // At most one more request that ends in an error.
  if(why=='O') assert(!s.extraPlanned);
  const uint32_t now=w.start+t*1000;
  uint32_t next=scnet::due(now,s.deadline) ? t:t+(s.deadline-now)/1000;extra=false;
  if(extras && s.extraPlanned) {
   uint32_t at=t+(s.extraAt-now)/1000;
   for(int j=0;j<2;++j) for(const Window& window:{w.offline,w.phone}) if(window.has(at)) at=window.to;
   if(at<next && s.extra_ready(w.start+at*1000)) {next=at;extra=true;}
  }
  for(uint32_t f:w.forced) if(f>t && f<=next) {next=f;extra=false;}
  if(w.offline.has(next)) next=w.offline.to;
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

 // No connection: the schedule is unchanged, with an extra try every minute.
 for(uint32_t start:{0U,UINT32_MAX-200000}) {
  s={};unsigned extras=0;
  for(uint32_t t=0;t<=780;t+=60) {
   const uint32_t now=start+t*1000;
   const bool scheduled=t==0 || t==60 || t==180 || t==480 || t==780;
   if(t) assert(s.ready(now) && s.extra_ready(now)==!scheduled);
   s.complete(now,epoch+t,0,false,60,!scheduled,true);extras+=!scheduled;
   assert(!s.ready(now+59999) && !s.extra_ready(now+59999));
  }
  assert(extras==9);
 }
 // No extra try so close to a scheduled one that it could delay it.
 s={};s.complete(0,epoch,0,false,60,false,true);assert(!s.extraPlanned);
 s.complete(60000,epoch,0,false,60,false,true);assert(s.extraPlanned && s.deadline==180000);
 assert(s.extra_ready(150000) && !s.extra_ready(150001) && !s.ready(179999) && s.ready(180000));
 // Any other result, or a stall, ends the extra tries until the next success,
 // and still leaves the schedule alone.
 for(uint32_t held:{0U,30001U}) {
  s={};s.complete(0,epoch,0,false,60,false,true);s.complete(60000,epoch,0,false,60,false,true);
  assert(s.complete(120000+held,epoch,0,false,60,true,held!=0,held)==(60000-held)/1000);
  assert(!s.extraPlanned && s.deadline==180000 && s.failures==2);
  for(uint32_t t=180000;t<1900000;t+=300000) {
   assert(s.complete(t,epoch,0,false,60,false,true)==300 && !s.extraPlanned);
  }
  s.complete(2000000,epoch,epoch-20,true,60);assert(!s.failures && !s.extraPlanned);
  assert(s.complete(2100000,epoch,0,false,60,false,true)==60);
  s.complete(2160000,epoch,0,false,60,false,true);assert(s.extraPlanned);
 }
 // Sensor gap: an empty list is followed by an extra try two minutes later, twice
 // per five minutes at most, until four hours after the last sample.
 for(uint32_t start:{0U,UINT32_MAX-1000000}) {
  s={};s.complete(start,epoch,epoch-20,true,60);
  uint32_t t=600,last=0;unsigned extras=0;bool extra=false;
  std::vector<uint32_t> scheduled;
  while(t<20000) {
   s.complete(start+t*1000,epoch+t,0,false,60,extra,false,0,true);
   if(extra) {++extras;last=t;} else scheduled.push_back(t);
   assert(!s.extraPlanned || s.extraAt==start+(t+120)*1000);
   extra=s.extraPlanned;t+=((extra ? s.extraAt:s.deadline)-(start+t*1000))/1000;
   assert(s.ready(start+t*1000) && s.extra_ready(start+t*1000)==extra);
  }
  // Scheduled attempts stay where they were: 60, 120, then every 300 s.
  assert(scheduled[1]==660 && scheduled[2]==780);
  for(size_t i=3;i<scheduled.size();++i) assert(scheduled[i]-scheduled[i-1]==300);
  assert(last+20<=14400 && last+20>14400-300 && extras<=2*(last-780)/300+2 && extras>=2*(last-780)/300);
 }
 // It needs a last sample, and a clock that agrees with it.
 for(uint32_t now:{0U,1000U,epoch-20,epoch-21,epoch+14261,UINT32_MAX}) {
  s={};s.complete(0,epoch,epoch-20,true,60);
  for(int i=0;i<4;++i) {s.complete(600000,now,0,false,60,false,false,0,true);assert(!s.extraPlanned);}
 }
 for(uint32_t now:{1000U,epoch}) {
  s={};for(int i=0;i<4;++i) {s.complete(600000,now,0,false,60,false,false,0,true);assert(!s.extraPlanned);}
 }
 // A lost connection pauses these tries until the next empty list. Any other
 // error, or an attempt that stalls, ends them until the next success.
 for(int kind=0;kind<3;++kind) {
  s={};s.complete(0,epoch,epoch-20,true,60);
  for(int i=0;i<3;++i) s.complete(600000,epoch+600,0,false,60,false,false,0,true);
  assert(s.extraPlanned && s.extraAt==720000 && s.deadline==900000);
  s.complete(720000,epoch+720,0,false,60,true,kind==0,kind==2 ? 30001:0,kind==2);
  assert(!s.extraPlanned && s.deadline==900000 && s.failures==3);
  s.complete(900000,epoch+900,0,false,60,false,false,0,true);assert(s.extraPlanned==(kind==0));
  s.complete(1200000,epoch+1200,epoch+1190,true,60);
  for(int i=0;i<3;++i) s.complete(1800000,epoch+1800,0,false,60,false,false,0,true);
  assert(s.extraPlanned);
 }
 // An extra try planned before weeks without Wi-Fi is no longer due.
 assert(!s.extra_ready(s.deadline) && !s.extra_ready(s.deadline+3000000000U));
 // The rule that protects alarms: whatever the mix of failures, forced fetches,
 // phones and lost Wi-Fi, each failure is counted when it always was. Only a try
 // that stalls past the 30 s left for it can delay that, and only once.
 std::mt19937 random(177);
 for(int run=0;run<20000;++run) {
  World w;w.start=run%3 ? uint32_t(random()):UINT32_MAX-random()%3000000;
  w.hold=random()%(run%2 ? 31:151);
  const unsigned mostly=random()%12;
  const char* usual=run%3 ? "LLLO":run%2 ? "EEEL":"EEEO";
  for(int i=0;i<400;++i) w.why.push_back(random()%12>=mostly ? usual[0]:usual[random()%4]);
  // With no hold: a fetch forced during an extra try would have to wait for it.
  if(random()%4==0) {w.hold=0;for(int i=1+random()%4;i>0;--i) w.forced.push_back(random()%2400);}
  const bool offline=random()%2;
  if(offline) {w.offline.from=random()%2400;w.offline.to=w.offline.from+random()%7200;}
  if(random()%2) {w.phone.from=random()%2400;w.phone.to=w.phone.from+random()%2400;}
  s={};
  if(random()%2) { // Leave state behind from an earlier run of failures.
   uint32_t t=w.start-3000000;
   for(int i=random()%6;i>0;--i,t+=60000) s.complete(t,0,0,false,60,false,random()%2);
   s.complete(w.start-1000,epoch,epoch-20,true,60);
  }
  if(random()%4) s.lastTimestamp=epoch;
  const auto with=counted_at(w,s,true),without=counted_at(w,s,false);
  if(w.hold<=30) assert(with==without);
  else for(size_t n=0;n<10;++n) assert(with[n]>=without[n] && (offline || with[n]-without[n]<=w.hold-30));
 }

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
