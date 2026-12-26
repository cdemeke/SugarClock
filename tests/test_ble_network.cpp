#include <cassert>
#include <cstdint>
#include <initializer_list>
#include "ble_memory_policy.h"
#include "ble_protocol.h"
struct Logger {
 template<typename... T> void printf(const char*,T...) {}
 void println(const char*) {}
} Serial;
struct { unsigned getFreeHeap() { return 100000; } } ESP;
constexpr int MALLOC_CAP_8BIT=1;
unsigned heap_caps_get_largest_free_block(int) {return 50000;}
uint32_t now=20000;
uint32_t millis() {return now;}
bool connected=true,enabled=true,networkLease=false,secure=true,suspended=false;
bool queued=false,working=false,responsePending=false;
void* mutex=nullptr;
void (*beforeLock)()=nullptr;
struct Guard {Guard() {if(beforeLock) beforeLock();}};
scble::Receiver receiver;
uint32_t lastActivity=1000,connectedAt=1000,networkWaitingSince=0,networkReleasedAt=0;
unsigned suspensions=0;
bool ble_is_connected() {return connected;}
void ble_suspend_for_ota() {++suspensions;enabled=false;connected=false;suspended=true;}
#include "ble_network.inc"
scble::Result fragment(uint16_t offset) {
 uint8_t packet[20]={};
 scble::header(packet,0,1,offset,36);
 lastActivity=now;
 return receiver.accept(packet,sizeof(packet),now);
}

void testAbandonedRequest(uint32_t start) {
 now=start;
 enabled=connected=secure=true;
 suspended=queued=working=responsePending=false;
 connectedAt=now-1000;
 receiver.reset();
 assert(fragment(0)==scble::Result::More);
 assert(!ble_acquire_network());
 now+=10000;
 assert(!ble_acquire_network()); // Still resumable at exactly 10 seconds.
 ++now;
 assert(ble_acquire_network());
 assert(connected==bool(SUGARCLOCK_BLE_COEXIST_TEST));
 assert(!ble_acquire_network());
 ble_release_network();
}

int main() {
 // The production lease path keeps one network worker at a time in both modes.
 assert(ble_acquire_network());
 assert(networkLease);
 assert(enabled==bool(SUGARCLOCK_BLE_COEXIST_TEST));
 assert(connected==bool(SUGARCLOCK_BLE_COEXIST_TEST));
 assert(suspensions==unsigned(!SUGARCLOCK_BLE_COEXIST_TEST));
 assert(!ble_acquire_network());
 ble_release_network();assert(!networkLease && networkReleasedAt==now);
 assert(ble_network_batch_window()==!bool(SUGARCLOCK_BLE_COEXIST_TEST));
 now+=1500;assert(!ble_network_batch_window());
 // Protection for an in-progress authenticated transfer remains in place.
 enabled=connected=true;mutex=&connected;responsePending=true;lastActivity=now;
 assert(!ble_acquire_network());
 // Bounded deferral cannot starve readings, and the coexistence path still
 // must not clear a pending response when that deadline arrives.
 now+=45000;
 assert(ble_acquire_network());assert(responsePending);
 assert(enabled==bool(SUGARCLOCK_BLE_COEXIST_TEST));
 ble_release_network();assert(!networkLease);

 for(uint32_t start:{100000u,200000u,0xffffee00u}) testAbandonedRequest(start);
 // The lease doesn't consume the mailbox. A late continuation is invalid
 // even when the radio stays up, and offset zero can start over.
 assert(receiver.used==12);
 assert(fragment(12)==scble::Result::Invalid);
 assert(fragment(0)==scble::Result::More);
 enabled=connected=true;
 now+=9999;
 // A callback wins the lock and updates touched after our first millis().
 beforeLock=[] {++now;assert(fragment(12)==scble::Result::More);beforeLock=nullptr;};
 assert(!ble_acquire_network());
 now+=10000;
 assert(!ble_acquire_network());
 assert(fragment(24)==scble::Result::Complete);
 queued=true;
 now+=10001;
 // Neither queued nor borrowed completed bytes can expire out of ownership.
 assert(!ble_acquire_network());
 queued=false;working=true;
 assert(!ble_acquire_network());
 assert(receiver.used==36);
 working=false;receiver.reset();
 assert(fragment(0)==scble::Result::More);
 now+=10001;
 responsePending=true;assert(!ble_acquire_network());
 responsePending=false;secure=false;assert(!ble_acquire_network());
 secure=true;assert(ble_acquire_network());
 ble_release_network();

 // A duplicate counts as phone activity but doesn't advance reassembly.
 enabled=connected=true;receiver.reset();
 assert(fragment(0)==scble::Result::More);
 now+=9999;
 assert(fragment(0)==scble::Result::More);
 now+=1499;assert(!ble_acquire_network());
 ++now;assert(ble_acquire_network());
 ble_release_network();
}
