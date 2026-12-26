#include <algorithm>
#include <atomic>
#include <cassert>
#include <cstring>
#include <climits>
#include "http_client.h"
#include "network_schedule.h"
using std::max;
int published_mux=0;
void portENTER_CRITICAL(int*) {}
void portEXIT_CRITICAL(int*) {}
GlucoseReading current_reading{};
GlucoseHistoryEntry history_buf[GLUCOSE_HISTORY_SIZE]{};
int failure_count=0,last_response_code=200,current_delta=5,history_count=1,history_write_idx=1;
bool ever_received=true;
unsigned long last_success_ms=100,last_poll_ms=0,demo_last_update_ms=0;
uint32_t fetch_wifi_generation=1,dexcom_fallback_seconds=60;
std::atomic<bool> fetch_running{true},fetch_complete{false},http_paused{false},force_requested{false};
int polling_source=0;
scnet::DexcomSchedule dexcom_schedule;
unsigned long millis() {return 1000;}
struct AppConfig {bool glucose_enabled=true;int data_source=0,poll_interval_sec=60;} cfg;
AppConfig config_snapshot() {return cfg;}
struct ConfigGuard {ConfigGuard() {}};
AppConfig& config_get() {return cfg;}
bool online=false, leased=false, fail_task=true;
unsigned tasks=0;
void (*at_create)()=nullptr;
bool wifi_is_connected() {return online;}
bool config_has_server() {return true;}
bool ble_acquire_network() {if(leased) return false;leased=true;return true;}
void ble_release_network() {assert(leased);leased=false;}
uint32_t wifi_connection_generation() {return 1;}
void fetch_worker(void*) {}
constexpr int pdPASS=1;
int xTaskCreate(void (*)(void*),const char*,int,void*,int,void*) {
    ++tasks;
    if(at_create) at_create();
    return fail_task ? 0 : pdPASS;
}
void demo_generate() {}
void http_init();
#include "http_publication.inc"
void http_init() {
    current_reading={};current_reading.force_mode=-1;
    memset(history_buf,0,sizeof(history_buf));history_count=history_write_idx=0;
    failure_count=0;last_poll_ms=0;current_delta=0;ever_received=false;last_response_code=0;last_success_ms=0;
    publish_result();
}
int main() {
    current_reading.glucose=45;current_reading.valid=true;current_reading.force_mode=-1;
    history_buf[0].glucose=45;publish_result();
    assert(published.reading.valid && published.history_count==1);
    http_configuration_changed();
    assert(fetch_running && configuration_changed);
    assert(!published.reading.valid && !published.ever && published.history_count==0);
    assert(published.reading.force_mode==-1 && published.history[0].glucose==0);
    assert(published.code==0 && published.wifi_generation==0);
    http_loop();assert(fetch_running && configuration_changed);
    assert(!published.reading.valid); // The worker can remain blocked indefinitely.
    // An obsolete result cannot republish the old person's reading/history.
    current_reading.glucose=50;publish_result();assert(!published.reading.valid);
    fetch_running=false;fetch_complete=true;http_loop();
    assert(!configuration_changed && !published.reading.valid && fetch_generation==0);
    current_reading.glucose=110;current_reading.valid=true;ever_received=true;
    fetch_complete=true;http_loop();assert(published.reading.glucose==110 && fetch_generation==1);

    // A queued test waits for the lease. Retrying the POST joins the same test.
    unsigned long after=99;
    online=true;leased=true;
    assert(http_force_fetch(&after) && after==0);
    http_loop();
    assert(tasks==0 && http_get_test_result().pending);
    assert(http_force_fetch(&after) && after==0);
    leased=false;
    http_loop();
    auto result=http_get_test_result();
    assert(!result.pending && !result.ok && result.start_failed && result.http_code==-1000);
    assert(result.generation==1 && result.glucose==0 && http_fetch_generation()==1);
    assert(http_get_reading().glucose==110 && http_get_failure_count()==1);
    http_loop();
    assert(tasks==1 && !leased && !fetch_running && !force_requested);

    // A scheduled failure cannot finish a test. A later scheduled success
    // updates live diagnostics but cannot overwrite the user's launch error.
    last_poll_ms=0;http_loop();
    assert(tasks==2 && http_get_test_result().generation==1 && http_fetch_generation()==1);
    fail_task=false;last_poll_ms=0;http_loop();
    assert(tasks==3 && leased && http_get_test_result().pending);
    ble_release_network();fetch_running=false;fetch_complete=true;
    last_response_code=200;failure_count=0;http_loop();
    result=http_get_test_result();
    assert(!result.ok && result.start_failed && result.http_code==200 && result.generation==1);

    // Queue while a background worker finishes. Its cached success must not
    // complete the test, even if the forced worker cannot start immediately.
    last_poll_ms=0;http_loop();
    assert(tasks==4 && leased && http_force_fetch(&after) && after==1);
    fetch_running=false;fetch_complete=true;http_loop();
    assert(http_get_test_result().pending && http_get_test_result().generation==after);
    ble_release_network();http_loop();
    assert(tasks==5 && leased && http_force_fetch(&after) && after==1);
    ble_release_network();fetch_running=false;fetch_complete=true;
    current_reading.glucose=108;http_loop();
    result=http_get_test_result();
    assert(result.ok && !result.pending && result.generation==2 && result.glucose==108);
    assert(tasks==5 && !leased && !force_requested && http_fetch_generation()==4);

    // A source change inside xTaskCreate cancels this test. A new request
    // queued in the same window survives and never sees the old reading.
    fail_task=true;
    assert(http_force_fetch(&after) && after==2);
    at_create=[] {
        http_configuration_changed();
        auto cancelled=http_get_test_result();
        assert(!cancelled.ok && !cancelled.start_failed && cancelled.glucose==0);
        unsigned long next;
        assert(http_force_fetch(&next) && next==3);
    };
    http_loop();at_create=nullptr;
    assert(tasks==6 && !leased && !http_get_reading().valid && force_requested);
    assert(http_get_test_result().generation==3 && http_fetch_generation()==4);
    http_loop();
    result=http_get_test_result();
    assert(tasks==7 && !leased && !result.pending && !result.ok && result.start_failed);
    assert(result.generation==4 && http_fetch_generation()==4 && !http_get_reading().valid);
}
