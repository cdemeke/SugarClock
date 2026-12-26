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

struct DexcomSchedule {
 uint32_t deadline=0, lastTimestamp=0;
 unsigned late=0, failures=0;
 bool scheduled=false;
 // While every failure since the last success was a lost connection, also try
 // once a minute between the scheduled attempts. An extra try that fails must
 // leave no trace: not on this schedule, nor on the caller's failure count,
 // which marks glucose stale and silences its alarms.
 uint32_t extraAt=0;
 bool extraPlanned=false, onlyLost=true;
 // An empty list means Dexcom works but the sensor has gone quiet. The attempts
 // are five minutes apart, like its samples, so they would keep asking at the
 // same wrong moment. After one, also try two minutes later. Any error since the
 // last success rules that out, and so does going four hours without a sample.
 bool noErrors=true;
 // Leave room for the try to finish before the next scheduled attempt.
 bool extra_ready(uint32_t now) const {
  return extraPlanned && due(now,extraAt) && int32_t(deadline-now)>=30000;
 }
 bool ready(uint32_t now) const {return !scheduled || due(now,deadline) || extra_ready(now);}
 uint32_t complete(uint32_t now, uint32_t epoch, uint32_t timestamp,
                   bool success, uint32_t fallbackSeconds,
                   bool extra=false, bool lostConnection=false, uint32_t heldMs=0,
                   bool emptyList=false) {
  uint32_t seconds;
  extraPlanned=false;
  if(!success) {
   // A server that connects but never answers can hold the network, with
   // Bluetooth paused, for two minutes. Do not repeat that every minute.
   onlyLost=onlyLost && lostConnection && heldMs<=30000;
   noErrors=noErrors && (lostConnection || emptyList) && heldMs<=30000;
   if(!extra) {
    if(failures<3) ++failures;
    seconds=failures==1 ? 60 : failures==2 ? 120 : 300;
    deadline=now+seconds*1000;scheduled=true;
   }
   const int32_t remaining=int32_t(deadline-now);
   const bool sensorGap=emptyList && noErrors && lastTimestamp &&
                        epoch>lastTimestamp && epoch-lastTimestamp<=14400-120;
   seconds=onlyLost ? 60 : sensorGap ? 120 : 0;
   if(seconds && remaining>=int32_t(seconds*1000+30000)) {
    extraPlanned=true;extraAt=now+seconds*1000;return seconds;
   }
   return remaining>0 ? uint32_t(remaining)/1000 : 0;
  } else {
   failures=0;onlyLost=noErrors=true;
   if(epoch<1577836800UL || epoch>=4102444800UL ||
      timestamp<1577836800UL || timestamp>epoch || epoch-timestamp>3600) {
    seconds=fallbackSeconds<15 ? 15 : fallbackSeconds>300 ? 300 : fallbackSeconds;
    lastTimestamp=0;late=0;
   } else {
    if(timestamp>lastTimestamp) {lastTimestamp=timestamp;late=0;}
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
