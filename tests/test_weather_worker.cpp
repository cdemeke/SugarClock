#include <algorithm>
#include <atomic>
#include <cassert>
#include <cstdio>
#include <cstring>
#include "weather_client.h"
using std::max;
using portMUX_TYPE=int;
constexpr int portMUX_INITIALIZER_UNLOCKED=0,pdPASS=1;
bool configLocked=false;
void portENTER_CRITICAL(int*) {assert(!configLocked);}
void portEXIT_CRITICAL(int*) {}
struct AppConfig {
    bool weather_enabled=false;
    char weather_api_key[48]="test",weather_city[64]="London,GB";
    int weather_poll_min=5;
    AppConfig()=default;
    AppConfig(const AppConfig&)=delete;
    AppConfig& operator=(const AppConfig&)=default;
} cfg;
struct ConfigGuard {
    ConfigGuard() {assert(!configLocked);configLocked=true;}
    ~ConfigGuard() {configLocked=false;}
};
AppConfig& config_get() {assert(configLocked);return cfg;}
unsigned long now=1000;
unsigned long millis() {assert(!configLocked);return now;}
bool online=true,lease=false,taskFails=false,fetchOK=true;
unsigned acquisitions=0,releases=0,fetches=0,tasks=0,redraws=0;
void (*pendingWorker)(void*)=nullptr;
void (*onAcquire)()=nullptr;
bool wifi_is_connected() {assert(!configLocked);return online;}
bool ble_acquire_network() {
    assert(!configLocked);
    if(lease) return false;
    lease=true;++acquisitions;
    if(onAcquire) onAcquire();
    return true;
}
void ble_release_network() {assert(!configLocked && lease);lease=false;++releases;}
void vTaskDelete(void*) {}
int xTaskCreate(void (*worker)(void*),const char*,int,void*,int,void*) {
    assert(!configLocked);
    if(taskFails) return 0;
    ++tasks;pendingWorker=worker;return pdPASS;
}
bool weather_do_fetch(const AppConfig& settings,WeatherSnapshot& result) {
    assert(!configLocked);++fetches;
    result.http_code=0;
    if(!online || !settings.weather_api_key[0] || !settings.weather_city[0]) {
        assert(!lease);return false;
    }
    assert(lease);result.http_code=fetchOK ? 200:503;
    if(fetchOK) {result.reading.temp=70;result.reading.valid=true;result.ever_received=true;}
    return fetchOK;
}
void redraw() {assert(!configLocked);++redraws;}
#include "weather_worker.inc"

int main() {
    weather_init();pre_fetch_cb=redraw;
    weather_set_paused(true);assert(!weather_force_fetch());
    weather_set_paused(false);assert(weather_force_fetch());
    // A competing HTTPS owner leaves the test queued without touching it.
    lease=true;weather_loop();assert(tasks==0 && weather_force_pending());
    lease=false;weather_loop();
    assert(tasks==1 && fetches==0 && fetch_running && weather_force_pending());
    assert(lease && redraws==1 && weather_force_generation()==0);
    // A blocked worker never runs inline: main-loop work keeps progressing.
    for(int buttonTicks=0;buttonTicks<100;++buttonTicks) weather_loop();
    assert(tasks==1 && fetches==0 && !weather_has_data());
    assert(!weather_force_fetch());
    pendingWorker(nullptr);
    assert(!lease && releases==1 && weather_force_pending());
    assert(!weather_has_data()); // Incomplete publication is never visible.
    weather_set_paused(true);weather_loop();
    assert(weather_has_data() && weather_get_reading().temp==70);
    assert(weather_last_force_ok() && weather_force_generation()==1 && !weather_force_pending());
    weather_set_paused(false);taskFails=true;assert(weather_force_fetch());weather_loop();
    assert(!fetch_running && !lease && !weather_force_pending());
    assert(!weather_last_force_ok() && weather_force_generation()==2);
    assert(weather_snapshot().http_code==-1000);
    assert(weather_has_data()); // Failure keeps the last valid reading.
    taskFails=false;fetchOK=false;assert(weather_force_fetch());weather_loop();
    pendingWorker(nullptr);weather_loop();
    assert(weather_force_generation()==3 && !weather_last_force_ok());
    assert(weather_snapshot().http_code==503 && releases==acquisitions);
    // Regular polling uses the same worker and lease, even with no queued test.
    cfg.weather_enabled=true;now+=300001;weather_loop();
    assert(fetch_running && !weather_force_pending() && lease);
    pendingWorker(nullptr);weather_loop();
    assert(!lease && weather_force_generation()==3);

    // A gate that fails must not overwrite the worker's previous settings.
    strcpy(cfg.weather_city,"Paris,FR");cfg.weather_poll_min=10;now+=300000;
    weather_loop();assert(!fetch_running);
    cfg.weather_poll_min=5;online=false;weather_loop();assert(!fetch_running);
    online=true;cfg.weather_api_key[0]=0;weather_loop();assert(!fetch_running);
    strcpy(cfg.weather_api_key,"new");lease=true;weather_loop();assert(!fetch_running);
    assert(!strcmp(worker_config.weather_city,"London,GB"));
    lease=false;
    // Recheck settings after acquiring BLE, before consuming a force or launching.
    onAcquire=[] {cfg.weather_enabled=false;};
    weather_loop();assert(!fetch_running && !lease && releases==acquisitions);
    assert(weather_force_fetch());
    onAcquire=[] {cfg.weather_city[0]=0;};
    weather_loop();assert(!fetch_running && !lease && weather_force_pending());
    assert(!strcmp(worker_config.weather_city,"London,GB"));
    onAcquire=nullptr;weather_loop();assert(fetch_running && !lease);
    pendingWorker(nullptr);weather_loop();
    assert(weather_force_generation()==4 && !weather_last_force_ok());
    online=false;strcpy(cfg.weather_city,"Paris,FR");
    assert(weather_force_fetch());weather_loop();assert(fetch_running && !lease);
    pendingWorker(nullptr);weather_loop();
    assert(weather_force_generation()==5 && !weather_last_force_ok());
    online=true;cfg.weather_enabled=true;now+=300000;weather_loop();
    assert(fetch_running && lease && !strcmp(worker_config.weather_api_key,"new"));
    strcpy(cfg.weather_city,"Boston,US");
    assert(!strcmp(worker_config.weather_city,"Paris,FR"));
    pendingWorker(nullptr);weather_loop();assert(releases==acquisitions);
}
