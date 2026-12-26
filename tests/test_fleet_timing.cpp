// Exercise the production Fleet loop and Dexcom timing query together.
#include <atomic>
#include <cassert>
#include <initializer_list>
#include "fleet_policy.h"
#include "network_schedule.h"

bool locked=false;
unsigned reads=0, batchChecks=0;
struct Config {
    bool glucose_enabled=true;
    Config()=default;
    Config(const Config&)=delete; // Never copy credentials to check a deadline.
} config;
struct ConfigGuard {
    ConfigGuard() {assert(!locked); locked=true;}
    ~ConfigGuard() {locked=false;}
};
Config& config_get() {assert(locked); ++reads; return config;}
uint32_t now=0;
uint32_t millis() {assert(!locked); return now;}
scnet::DexcomSchedule dexcom_schedule;
int polling_source=1;
bool fetch_running=false, http_paused=false;
#include "dexcom_due.inc"

std::atomic<uint32_t> next_attempt_ms{0};
unsigned failure_count=0;
bool worker_running=false, local_request_pending=false, local_request_failed=false;
FleetManualIntent manual_intent;
int manual_intent_mux=0;
void portENTER_CRITICAL(int*) {}
void portEXIT_CRITICAL(int*) {}
bool grouped=false, ap=false;
bool http_is_fetching() {return fetch_running;}
bool ota_is_busy() {return false;}
bool wifi_is_connected() {return true;}
bool wifi_is_ap_mode() {return ap;}
bool time_is_available() {return true;}
bool ble_network_batch_window() {++batchChecks; return grouped;}
bool ble_acquire_network() {assert(!locked); return true;}
void ble_release_network() {}
void http_set_paused(bool b) {http_paused=b;}
void weather_set_paused(bool) {}
void fleet_worker(void*) {}
constexpr int pdPASS=1;
int xTaskCreate(void (*)(void*),const char*,int,void*,int,void*) {return pdPASS;}
struct {template<class... T> void printf(const char*,T...) {} void println(const char*) {}} Serial;
#include "fleet_timing.inc"

int main() {
    // Inactive schedules and other sources need no access to configuration.
    assert(!http_dexcom_due_within(300000));
    dexcom_schedule.scheduled=true;
    fetch_running=true; assert(!http_dexcom_due_within(300000));
    fetch_running=false; http_paused=true; assert(!http_dexcom_due_within(300000));
    http_paused=false;
    for (int source : {0, 2, 3}) {
        polling_source=source;
        assert(!http_dexcom_due_within(300000));
    }
    assert(!reads);
    polling_source=1;

    // Compare with the original scheduling policy on both sides of each boundary.
    for (uint32_t target : {0u, 1u, UINT32_MAX, 60000u, 0x80000000u, UINT32_MAX-16000}) {
        for (int offset : {-3600000, -60000, 0, 60000, 300000, 3600000}) {
            for (int delta=-2; delta<=2; ++delta) {
                now=target+offset+delta;
                for (unsigned flags=0; flags<16; ++flags) {
                    worker_running=http_paused=false;
                    next_attempt_ms=target;
                    grouped=flags&1;
                    failure_count=(flags&2) ? 3 : 0;
                    const bool expected=flags&4;
                    local_request_pending=flags&8;
                    dexcom_schedule.deadline=now+(expected ? 300000 : 300001);
                    reads=batchChecks=0;
                    fleet_loop();
                    assert(worker_running==scnet::management_ready(now,target,grouped,
                           failure_count!=0,expected,local_request_pending));
                    const bool needsTiming=!grouped && !local_request_pending &&
                                           scnet::due(now,target+60000) && !scnet::due(now,target+300000);
                    assert(reads==unsigned(needsTiming) && !locked);
                    if (offset==-3600000) assert(!batchChecks);
                }
            }
        }
    }

    // Changes to the enabled flag must be visible on the next pass, even
    // when a scheduled Dexcom reading is overdue across millis() rollover.
    worker_running=http_paused=grouped=local_request_pending=false;
    now=100;
    next_attempt_ms=now-60000;
    dexcom_schedule.deadline=UINT32_MAX;
    fleet_loop(); assert(!worker_running);
    config.glucose_enabled=false;
    fleet_loop(); assert(worker_running);
    config.glucose_enabled=true;

    // A phone request interrupts circuit backoff but cannot bypass AP mode.
    worker_running=http_paused=false;
    next_attempt_ms=now+fleet_retry_delay_ms(3);
    assert(fleet_request_check());
    ap=true; fleet_loop(); assert(!worker_running);
    ap=false; fleet_loop(); assert(worker_running);
    worker_running=http_paused=local_request_pending=false;
    next_attempt_ms=now+fleet_retry_delay_ms(3);
    assert(fleet_request_manual_install());
    fleet_loop(); assert(worker_running && manual_intent.consume(now));
}
