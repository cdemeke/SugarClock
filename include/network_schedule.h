#pragma once
#include <stdint.h>
#include <string.h>

namespace scnet {
inline bool due(uint32_t now, uint32_t deadline) { return int32_t(now-deadline)>=0; }

// Dexcom's JSON date is milliseconds since the epoch, optionally with a zone
// suffix. Reject malformed dates instead of reusing the previous reading's date.
inline uint32_t dexcom_timestamp(const char* text) {
 if(!text) return 0;
 bool slash=*text=='/';if(slash) ++text;
 if(strncmp(text,"Date(",5)) return 0;
 text+=5;uint64_t value=0;unsigned digits=0;
 while(*text>='0' && *text<='9') {
  if(++digits>13) return 0;
  value=value*10+unsigned(*text++-'0');
 }
 if(!digits) return 0;
 if(*text=='+' || *text=='-') {
  ++text;
  for(unsigned i=0;i<4;++i) {if(*text<'0' || *text>'9') return 0;++text;}
 }
 if(*text++!=')') return 0;
 if(slash && *text++!='/') return 0;
 if(*text || value<1577836800000ULL || value>=4102444800000ULL) return 0;
 return uint32_t(value/1000);
}

// Unreachable: no connection, so nothing was sent to Dexcom. NoReading: Dexcom
// answered with an empty list. Other covers every HTTP error, including login
// failures and rate limiting.
enum class DexcomFailure {Other,Unreachable,NoReading};

struct DexcomSchedule {
 uint32_t deadline=0, lastTimestamp=0, backoffUntil=0;
 uint32_t sampleDelay=45; // Seconds from a sample to a poll likely to find it.
 unsigned late=0, failures=0, countedFailures=0;
 bool scheduled=false;
 // Enough counted failures mark glucose stale and silence its alarms, so extra
 // retries must not bring that forward. A failure counts only once the ordinary
 // backoff since the last counted one has passed, whatever caused either.
 // Callers must leave their failure count unchanged when this is false.
 bool counted=true;
 static uint32_t backoff(unsigned count) {return count<=1 ? 60 : count==2 ? 120 : 300;}
 bool ready(uint32_t now) const {return !scheduled || due(now,deadline);}
 uint32_t complete(uint32_t now, uint32_t epoch, uint32_t timestamp,
                   bool success, uint32_t fallbackSeconds,
                   DexcomFailure why=DexcomFailure::Other, uint32_t heldMs=0) {
  uint32_t seconds;
  // A server that connects but never finishes TLS holds the network, with
  // Bluetooth paused, for up to two minutes. Do not repeat that every minute.
  if(why==DexcomFailure::Unreachable && heldMs>30000) why=DexcomFailure::Other;
  counted=true;
  if(!success) {
   if(failures<3) ++failures;
   seconds=backoff(failures);
   uint32_t remaining=backoffUntil-(now-heldMs);
   counted=!countedFailures || !remaining || remaining>300000;
   if(counted) {
    if(countedFailures<3) ++countedFailures;
    remaining=backoff(countedFailures)*1000;backoffUntil=now+remaining;
   } else backoffUntil+=heldMs; // The backoff is waiting time between attempts.
   if(why==DexcomFailure::Unreachable) seconds=60;
   else if(why==DexcomFailure::NoReading && failures==3 && lastTimestamp &&
           epoch>lastTimestamp && epoch<4102444800UL) {
    // Look once per sensor interval, shortly after each expected sample.
    seconds=300+sampleDelay-(epoch-lastTimestamp)%300;
    if(seconds>=315) seconds-=300;
    // A request takes a second or two, so this lands just before a five-minute
    // backoff ends. Wait for it, or only every second failure would count.
    const uint32_t untilCounted=(remaining+999)/1000;
    if(untilCounted>seconds && untilCounted-seconds<=15) seconds=untilCounted;
   }
  } else {
   const bool onTime=!failures && int32_t(now-heldMs-deadline)<=15000;
   failures=countedFailures=0;
   if(epoch<1577836800UL || epoch>=4102444800UL ||
      timestamp<1577836800UL || timestamp>epoch || epoch-timestamp>3600) {
    seconds=fallbackSeconds<15 ? 15 : fallbackSeconds>300 ? 300 : fallbackSeconds;
    lastTimestamp=0;late=0;
   } else {
    if(timestamp>lastTimestamp) {
     // A sample that arrived late shows how slowly Dexcom is publishing, unless
     // an outage or a delayed poll is why it was found late.
     const uint32_t age=epoch-timestamp;
     if(onTime) sampleDelay=late && timestamp-lastTimestamp<=330 && age>45 && age<300 ? age : 45;
     lastTimestamp=timestamp;late=0;
    }
    int64_t wait=int64_t(timestamp)+315-epoch;
    if(wait>0 && timestamp==lastTimestamp) seconds=wait<15 ? 15 : uint32_t(wait);
    else {if(late<3) ++late;seconds=late==1 ? 30 : late==2 ? 60 : 120;}
   }
  }
  deadline=now+seconds*1000;scheduled=true;return seconds;
 }
};

// Prefer the tail of an existing radio pause. An unavailable glucose source
// must not starve management; it gets its own turn after a bounded extra minute.
// A fresh explicit check or install request runs at its target: the phone
// monitors it for a bounded time and install permission expires.
inline bool management_ready(uint32_t now,uint32_t target,bool pausedWindow,bool retry,
                             bool glucoseExpected=false,bool explicitRequest=false) {
 if(explicitRequest) return due(now,target);
 if(!pausedWindow && glucoseExpected && !due(now,target+300000)) return false;
 if(retry) return (pausedWindow && due(now,target)) || due(now,target+60000);
 return (pausedWindow && int32_t(target-now)<=60000) || due(now,target+60000);
}
inline uint32_t management_interval(uint32_t requested) {
 return requested<300 ? 300 : requested>600 ? 600 : requested;
}
}
