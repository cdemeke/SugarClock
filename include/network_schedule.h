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

// Libre and custom sources: ask for each reading just after it is published,
// not at a fixed interval counted from boot. Only for sources with a new
// reading every minute or every five; others keep the fixed interval.
//
// It learns one number, `offset`: how long after its timestamp a reading can be
// fetched, as millis() minus the timestamp in ms. That is modulo 2^32, so it
// survives millis() rollover, and wall clock corrections do not move it.
struct ReadingTimer {
 static constexpr uint32_t STEP_MS=16000;   // Shortest wait, and first steps towards the
                                            // publish time. Libre refuses under 15 s.
 static constexpr uint32_t LATER_MS=2000;   // Step back after asking too early.
 static constexpr uint32_t CREEP_MS=15;     // Then try earlier again, a bit more each time.
 static constexpr uint32_t WOBBLE=3;        // Seconds a gap may differ from the rhythm.
 uint32_t newest=0, askedAt=0, offset=0, earlier=0;
 uint32_t fixedAt=0;   // A request at the fixed interval, to return to those times.
 uint32_t rhythm=0;    // Seconds between readings: 60, 300, or 0 while unknown.
 uint32_t wait=0;      // From the last request to the next, in ms. 0 = the interval.
 bool confirmed=false; // Two gaps in a row had this rhythm.
 bool unsuitable=false;
 bool moved=false;     // Some request was not at the fixed interval.

 static uint32_t rhythm_of(uint32_t gap) {
  return gap+WOBBLE-60<=2*WOBBLE ? 60 : gap+WOBBLE-300<=2*WOBBLE ? 300 : 0;
 }
 uint32_t next_wait(uint32_t interval) const {return wait && wait<interval ? wait : interval;}
 // Go back to the fixed interval, at the times it had before.
 void stop(uint32_t now, uint32_t interval) {
  if(moved) {
   wait=interval-(now-fixedAt)%interval;
   if(wait<STEP_MS) wait=STEP_MS; // The next good reply corrects this.
  }
  confirmed=false;rhythm=0;newest=0;
 }
 // After a good reply to a request sent at `now`. `epoch` is network time, 0 if
 // not set. `interval` is the longest wait allowed, in ms.
 void replied(uint32_t now, uint32_t timestamp, uint32_t epoch, uint32_t interval) {
  wait=0;
  if(!moved) fixedAt=now;
  // A reading the clock cannot date counts as new when it arrives. Fetching it
  // sooner would also make it stale, and end its alarm, sooner. Leave those alone.
  const bool dated=timestamp && epoch>=timestamp && epoch-timestamp<=3600;
  if(!dated || unsuitable || interval<30000) {stop(now,interval);return;}

  // How long after its timestamp we asked for this reading, now and last time.
  const uint32_t delay=now-timestamp*1000, previousDelay=askedAt-timestamp*1000;
  const uint32_t gap=timestamp-newest;
  newest=timestamp;askedAt=now;
  if(gap && !confirmed) {
   const uint32_t found=rhythm_of(gap);
   confirmed=found && found==rhythm;
   if(!found || int32_t(delay-offset)<0) offset=delay; // Start from the soonest one.
   rhythm=found;earlier=STEP_MS;
  } else if(gap && (gap+WOBBLE)%rhythm>2*WOBBLE) {
   // Readings that come faster than the rhythm follow our requests, not a sensor.
   unsuitable=gap<rhythm;
   stop(now,interval);
  }
  if(!confirmed) return;

  // It cannot be fetched sooner than this without losing its date. Also leaves
  // sources that stamp each reply with the current time on the fixed interval.
  const uint32_t age=epoch-timestamp;
  if(gap && age<=2) {offset=delay;return;}
  const int32_t error=int32_t(delay-offset);
  if(gap && int32_t(previousDelay-offset+WOBBLE*1000)>=0) {
   // We asked on time and it was not there yet. If it came much later, that may
   // be this reading only, so keep trying earlier as well.
   if(error<int32_t(STEP_MS+WOBBLE*1000)) earlier=CREEP_MS;
   offset+=LATER_MS;
  } else if(gap && error<int32_t(STEP_MS)) {
   // It was there when we asked. (After failed requests we may know neither.)
   if(error<-int32_t(WOBBLE*1000)) offset=delay; // Much sooner than we thought.
   const uint32_t room=(age-2)*1000;
   offset-=earlier<room ? earlier : room;
   if(earlier<STEP_MS) earlier+=CREEP_MS;
  }

  const int32_t late=int32_t(delay-offset-rhythm*1000);
  wait=late<0 ? uint32_t(-late)                       // Ask when the next one is due.
      : late<int32_t(STEP_MS) ? STEP_MS               // It is late: ask again soon,
      : rhythm*1000-uint32_t(late)%(rhythm*1000);     // then when the one after is due.
  // At a long interval, look for a late reading twice more, a minute apart.
  const uint32_t longest=late>=int32_t(STEP_MS) && late<2*60000 && interval>60000 ? 60000 : interval;
  // Longer than that: ask in between, in equal parts that end on time.
  const uint32_t slack=WOBBLE*1000;
  if(wait>longest+slack) wait/=(wait-slack+longest-1)/longest;
  wait=wait<STEP_MS ? STEP_MS : wait>longest ? longest : wait;
  if(wait!=interval) moved=true;
 }
 // Five failures in a row silence glucose alarms. A moved request can meet an
 // outage up to one interval sooner than a fixed one would, so the second
 // failure in a row does not count: 1, 1, 2, 3, 4, 5.
 int counted(int failures) const {return moved && failures>1 ? failures-1 : failures;}
};

struct DexcomSchedule {
 uint32_t deadline=0, lastTimestamp=0;
 unsigned late=0, failures=0;
 bool scheduled=false;
 bool ready(uint32_t now) const {return !scheduled || due(now,deadline);}
 uint32_t complete(uint32_t now, uint32_t epoch, uint32_t timestamp,
                   bool success, uint32_t fallbackSeconds) {
  uint32_t seconds;
  if(!success) {
   if(failures<3) ++failures;
   seconds=failures==1 ? 60 : failures==2 ? 120 : 300;
  } else {
   failures=0;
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
