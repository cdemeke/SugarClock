// Runs the real settings, weather, glucose and Bluetooth pause code against a
// simulated clock, weather service, glucose service and phone.
#include <algorithm>
#include <atomic>
#include <cassert>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <map>
#include <string>
#include "ble_memory_policy.h"
#include "config_manager.h"
#include "network_schedule.h"
#include "weather_client.h"
using std::max;
using std::min;
using portMUX_TYPE=int;
constexpr int portMUX_INITIALIZER_UNLOCKED=0,pdPASS=1;
void portENTER_CRITICAL(int*) {}
void portEXIT_CRITICAL(int*) {}
struct {template<class... T> void printf(const char*,T...) {} void println(const char*) {}} Serial;

unsigned long now=1000;
unsigned long millis() {return now;}
bool online=true;
bool wifi_is_connected() {return online;}

// Configuration storage. A rejected save restores the last saved copy.
AppConfig active={},saved={};
bool rejectSave=false;
void config_lock() {}
void config_unlock() {}
AppConfig& config_get() {return active;}
AppConfig config_snapshot() {return active;}
bool config_save() {
    if(rejectSave) {active=saved;return false;}
    saved=active;return true;
}
bool config_save_settings(const AppConfig& candidate) {
    if(!memcmp(&candidate,&saved,sizeof(saved)) && !memcmp(&active,&saved,sizeof(saved))) return true;
    active=candidate;return config_save();
}
void http_configuration_changed();
unsigned rebuilds=0,timezones=0,netchecks=0;
int brightness=-1;
void netcheck_configuration_changed() {++netchecks;}
void engine_rebuild_toggle_order() {++rebuilds;}
void display_set_brightness(int value) {brightness=value;}
void time_apply_timezone() {++timezones;}
#include "config_changes.inc"
#include "settings_apply.inc"

// The phone. A network request stops Bluetooth, which drops a connected phone.
namespace phone {
bool connected=false,enabled=true,secure=true,suspended=false,appOpen=false;
bool queued=false,working=false,responsePending=false;
std::atomic<bool> networkLease{false};
std::atomic<uint32_t> networkReleasedAt{0};
void* mutex=nullptr;
struct Guard {~Guard() {}};
struct {unsigned used=0;} receiver;
uint32_t lastActivity=0,connectedAt=0,networkWaitingSince=0,resumedAt=0;
unsigned drops=0;
void ble_suspend_for_ota() {drops+=connected;enabled=connected=false;suspended=true;}
bool ble_is_connected() {return connected;}
#include "ble_network.inc"
void loop() {
    if(suspended && !networkLease && millis()-networkReleasedAt>=1500) {enabled=true;suspended=false;resumedAt=millis();}
    if(connected && millis()-connectedAt>600000) {connected=false;resumedAt=millis();}
    if(appOpen && enabled && !connected && millis()-resumedAt>=2000) {connected=true;connectedAt=lastActivity=millis();}
    if(connected && millis()-lastActivity>=3000) lastActivity=millis(); // The app's status poll.
}
}
bool ble_is_connected() {return phone::connected;}
bool connectOnAcquire=false;
bool ble_acquire_network() {
    if(connectOnAcquire) {
        connectOnAcquire=false;
        phone::appOpen=phone::connected=true;
        phone::connectedAt=phone::lastActivity=millis();
    }
    return phone::ble_acquire_network();
}
void ble_release_network() {phone::ble_release_network();}
bool ble_network_is_busy() {return phone::ble_network_is_busy();}
void ble_cancel_network_wait() {phone::ble_cancel_network_wait();}
bool ble_network_is_waiting() {return phone::ble_network_is_waiting();}

// One background request runs at a time; it finishes after its service replies.
void (*task)(void*)=nullptr;
unsigned long taskEnds=0,weatherReply=1500,glucoseReply=2000;
void vTaskDelete(void*) {}
int xTaskCreate(void (*worker)(void*),const char* name,int,void*,int,void*) {
    assert(!task);task=worker;
    taskEnds=millis()+(!strcmp(name,"weather_https") ? weatherReply:glucoseReply);
    return pdPASS;
}

namespace glucose {
std::atomic<bool> fetch_running{false},fetch_complete{false},force_requested{false};
std::atomic<bool> configuration_changed{false},http_paused{false};
unsigned long last_poll_ms=0,demo_last_update_ms=0,latest=0,dueAt=0;
uint32_t dexcom_fallback_seconds=60,fetch_wifi_generation=0;
unsigned fetch_generation=0,requests=0;
int polling_source=0,last_response_code=0,failure_count=0;
scnet::DexcomSchedule dexcom_schedule;
uint32_t wifi_connection_generation() {return 1;}
bool networkTime=true;
bool time_is_network_synced() {return networkTime;}
bool dexcom_extra_try=false;
bool config_has_server() {return true;}
void publish_result() {}
void demo_generate() {}
void http_init() {dexcom_schedule={};last_poll_ms=0;}
void fetch_worker(void*) {
    // Each reading appears on time, so the next request is due 315 s later.
    if(active.data_source==1) dexcom_schedule.complete(millis(),2000000000,2000000000,true,60);
    ble_release_network();fetch_complete=true;fetch_running=false;
}
#include "glucose_loop.inc"
// Time a due request spent waiting for its turn.
void loop() {
    const bool before=fetch_running;
    const bool due=!before && (polling_source==1 ? dexcom_schedule.scheduled && dexcom_schedule.ready(millis()) :
        last_poll_ms && millis()-last_poll_ms>=active.poll_interval_sec*1000UL);
    if(due && !dueAt) dueAt=millis();
    http_loop();
    if(!before && fetch_running) {++requests;if(dueAt) latest=max(latest,millis()-dueAt);dueAt=0;}
}
}
void http_configuration_changed() {glucose::configuration_changed=true;}
bool http_dexcom_due_within(uint32_t ms) {return glucose::http_dexcom_due_within(ms);}
bool http_request_due_within(uint32_t ms) {return glucose::http_request_due_within(ms);}

// The weather service. Each city has its own temperature, in the unit requested.
unsigned weatherRequests=0;
bool weatherOK=true;
std::string lastURL;
bool asked(const char* text) {return lastURL.find(text)!=std::string::npos;}
float cityCelsius(const char* city) {return !strcmp(city,"Paris,FR") ? 5:!strcmp(city,"Oslo,NO") ? -10:20;}
constexpr int HTTP_CODE_OK=200;
struct String {std::string text;const char* c_str() const {return text.c_str();}size_t length() const {return text.size();}};
struct WiFiClientSecure {void setInsecure() {}void setTimeout(int) {}void setHandshakeTimeout(int) {}};
struct HTTPClient {
    bool begin(WiFiClientSecure&,const char* url) {lastURL=url;return true;}
    void setTimeout(int) {}
    int GET() {++weatherRequests;return weatherOK ? 200:503;}
    String getString() {return {"{}"};}
    void end() {}
};
// Stands in for the JSON reply, looked up by path.
struct JsonDocument {
    std::string path;
    template<class Key> JsonDocument operator[](Key key) const {return {path+"/"+name(key)};}
    static std::string name(const char* key) {return key;}
    static std::string name(int key) {return std::to_string(key);}
    float celsius() const {return cityCelsius(asked("q=Paris,FR&") ? "Paris,FR":asked("q=Oslo,NO&") ? "Oslo,NO":"London,GB");}
    float operator|(float) const {assert(path=="/main/temp");return asked("units=imperial") ? celsius()*9/5+32:celsius();}
    int operator|(int) const {return path=="/weather/0/id" ? (celsius()<0 ? 600:800):50;}
    const char* operator|(const char* other) const {return path=="/weather/0/main" ? (celsius()<0 ? "Snow":"Clear"):other;}
};
struct DeserializationError {
    enum Code {Ok};
    operator bool() const {return false;}
    bool operator==(Code) const {return true;}
    const char* c_str() const {return "";}
};
DeserializationError deserializeJson(JsonDocument&,const String&) {return {};}
// GCC diagnoses the existing URL buffer bounds. Keep that visible, not fatal.
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC diagnostic push
#pragma GCC diagnostic warning "-Wformat-truncation"
#endif
#include "weather_loop.inc"
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC diagnostic pop
#endif

// What each reader of the weather shows, from the real drawing and status code.
struct WeatherAnimationState {} weather_animation;
float drawnTemp=0;
bool drawnF=false,drawn=false;
uint16_t color_from_uint32(uint32_t) {return 0;}
void weather_animation_reset(WeatherAnimationState&) {}
uint32_t weather_animation_elapsed(WeatherAnimationState&,int,uint32_t) {return 0;}
void weather_render(float temp,bool use_f,int,uint32_t,uint16_t) {drawnTemp=temp;drawnF=use_f;drawn=true;}
enum WaterWeather {WATER_QUIET,WATER_RAIN,WATER_COLD,WATER_SUN,WATER_CURRENT};
#include "weather_readers.inc"
struct StatusValue {
    double number=0;std::string text;
    StatusValue& operator=(double v) {number=v;return *this;}
    StatusValue& operator=(const char* v) {text=v;return *this;}
};
std::map<std::string,StatusValue> status_weather() {
    std::map<std::string,StatusValue> doc;
    const AppConfig& cfg=config_get();(void)cfg;
#include "weather_status.inc"
    return doc;
}
bool near(double a,double b) {return std::fabs(a-b)<0.01;}
// Draws the weather screen: true if it shows this city, in the chosen unit.
bool showing(const char* city) {
    drawn=false;draw_weather_content(0);
    const float c=cityCelsius(city);
    return drawn && drawnF==active.weather_use_f && near(drawnTemp,drawnF ? c*9/5+32:c);
}

void step(unsigned long ms=50) {
    now+=ms;
    if(task && now>=taskEnds) {auto worker=task;task=nullptr;worker(nullptr);}
    phone::loop();
    glucose::loop();
    if(!glucose::fetch_running) weather_loop();
}
void run(double seconds) {for(const unsigned long end=now+(unsigned long)(seconds*1000);now<end;) step();}
// Seconds until the screen shows this city, or -1 after the limit.
double until(const char* city,double limit) {
    const unsigned long start=now;
    while(!showing(city)) {if(now-start>limit*1000) return -1;step();}
    return (now-start)/1000.0;
}
// A clock that has shown London for one minute, polling every `minutes`.
void begin(int minutes,int source=1,bool glucoseOn=true) {
    active={};active.glucose_enabled=glucoseOn;active.data_source=source;active.poll_interval_sec=60;
    active.weather_enabled=true;active.weather_use_f=true;active.weather_poll_min=minutes;active.brightness=50;
    strcpy(active.weather_city,"London,GB");strcpy(active.weather_api_key,"key-one");
    saved=active;rejectSave=false;online=weatherOK=true;weatherReply=1500;task=nullptr;
    phone::connected=phone::appOpen=phone::suspended=phone::networkLease=false;phone::enabled=true;
    phone::networkWaitingSince=0;phone::drops=0;
    glucose::fetch_running=glucose::fetch_complete=glucose::configuration_changed=false;
    glucose::networkTime=true;glucose::http_init();glucose::requests=0;glucose::latest=glucose::dueAt=0;
    fetch_running=false;fetch_complete=false;weather_paused=false;weather_init();
    assert(until("London,GB",60)>=0);
    run(60);weatherRequests=0;phone::drops=0;glucose::latest=0;
}
void city(const char* name) {
    AppConfig next=active;snprintf(next.weather_city,sizeof(next.weather_city),"%s",name);
    settings_apply(next);
}

#ifndef WEATHER_REFRESH_BENCH
void test_city_change() {
    for(int minutes:{15,60,180}) {
        begin(minutes);
        city("Paris,FR");
        // London's weather goes at once, and the screen says so with "--".
        draw_weather_content(0);assert(drawn && std::isnan(drawnTemp));
        assert(choose_water_weather()==WATER_QUIET && std::isnan(status_weather()["weather_temp"].number));
        const double took=until("Paris,FR",60);
        assert(took>=0 && took<10 && weatherRequests==1);
        // The normal schedule restarts from here.
        run(minutes*60-10);assert(weatherRequests==1);
        run(20);assert(weatherRequests==2);
    }
}
void test_other_changes() {
    begin(15);
    AppConfig next=active;next.brightness=90;next.weather_poll_min=20;next.color_weather=5;
    assert(settings_apply(next));run(120);assert(weatherRequests==0 && showing("London,GB"));
    // An exact repeat still applies everything else, but fetches nothing.
    rebuilds=timezones=0;brightness=-1;
    assert(settings_apply(next));run(120);
    assert(weatherRequests==0 && rebuilds==1 && timezones==1 && brightness==90);
    city("Paris,FR");assert(until("Paris,FR",60)>=0);
    city("Paris,FR");run(120);assert(weatherRequests==1);
    // A new key fetches, and the same city's weather stays up meanwhile.
    next=active;strcpy(next.weather_api_key,"key-two");settings_apply(next);
    assert(showing("Paris,FR"));run(10);assert(weatherRequests==2 && asked("appid=key-two&"));
    // Off means no request. On means one soon.
    next=active;next.weather_enabled=false;settings_apply(next);run(120);assert(weatherRequests==2);
    next.weather_enabled=true;settings_apply(next);run(10);assert(weatherRequests==3);
    // A change undone by turning weather off leaves nothing queued.
    city("Oslo,NO");next=active;next.weather_enabled=false;settings_apply(next);
    run(120);assert(weatherRequests==3 && !showing("Paris,FR"));
}
void test_units() {
    begin(15);
    AppConfig next=active;
    for(int i=0;i<4;++i) {
        next.weather_use_f=!next.weather_use_f;settings_apply(next);
        assert(showing("London,GB"));
        assert(near(status_weather()["weather_temp"].number,next.weather_use_f ? 68:20));
        assert(choose_water_weather()==WATER_SUN);
        run(60);assert(weatherRequests==0); // Converted here, not requested again.
    }
    // 41 F must not be taken for a hot 41 C day.
    begin(15);city("Paris,FR");assert(until("Paris,FR",60)>=0);
    active.weather_use_f=false;assert(choose_water_weather()==WATER_COLD);
    // A unit change during a request is labelled with the unit it asked for.
    begin(15);city("Oslo,NO");while(!task) step();
    next=active;next.weather_use_f=false;settings_apply(next);
    assert(until("Oslo,NO",30)>=0 && weatherRequests==1);
}
void test_change_during_a_request() {
    begin(15);weatherReply=10000;city("Paris,FR");while(!task) step();
    city("Oslo,NO");
    while(task) {assert(!showing("Paris,FR"));step();}
    for(const unsigned long end=now+60000;now<end;) {assert(!showing("Paris,FR"));step();}
    assert(showing("Oslo,NO") && weatherRequests==2 && asked("q=Oslo,NO&"));
    // A web test caught by a change runs again and reports the new city.
    begin(15);weatherReply=5000;const auto generation=weather_force_generation();
    assert(weather_force_fetch());while(!task) step();
    city("Oslo,NO");
    while(weather_force_pending()) {assert(weather_force_generation()==generation);step();}
    assert(weather_force_generation()==generation+1 && weather_last_force_ok() && showing("Oslo,NO"));
    run(120);assert(weatherRequests==2);
}
void test_many_changes() {
    begin(15);
    for(int i=0;i<10;++i) {city(i%2 ? "Oslo,NO":"Paris,FR");run(1);}
    run(120);assert(showing("Oslo,NO") && weatherRequests==1);
    // Slower changes are held to one request every 30 seconds.
    begin(15);
    for(int i=0;i<10;++i) {city(i%2 ? "Oslo,NO":"Paris,FR");run(5);}
    run(120);assert(showing("Oslo,NO") && weatherRequests<=3);
}
void test_failure_and_rejected_save() {
    begin(15);weatherOK=false;city("Paris,FR");run(14*60);
    assert(weatherRequests==1 && !showing("London,GB"));
    draw_weather_content(0);assert(std::isnan(drawnTemp));
    weatherOK=true;assert(until("Paris,FR",120)>=0 && weatherRequests==2);
    // Storage refused the change, so the clock is still set to London.
    begin(15);rejectSave=true;
    AppConfig next=active;strcpy(next.weather_city,"Paris,FR");strcpy(next.weather_api_key,"key-two");
    assert(!settings_apply(next));run(120);assert(weatherRequests==0 && showing("London,GB"));
}
void test_offline_paused_and_restart() {
    begin(180);online=false;city("Paris,FR");run(600);assert(weatherRequests==0);
    online=true;assert(until("Paris,FR",60)>=0 && weatherRequests==1);
    begin(180);weather_set_paused(true);city("Paris,FR");run(600);assert(weatherRequests==0);
    weather_set_paused(false);assert(until("Paris,FR",60)>=0 && weatherRequests==1);
    begin(180);city("Paris,FR");weather_init();glucose::http_init();
    assert(until("Paris,FR",60)>=0 && weatherRequests==1);
}
void test_phone_keeps_its_connection() {
    // The change waits for the glucose request, which pauses Bluetooth anyway.
    begin(180);phone::appOpen=true;run(5);assert(phone::connected);
    city("Paris,FR");
    while(phone::connected) {step();assert(weatherRequests==0 && !(task && !glucose::fetch_running));}
    assert(glucose::fetch_running && phone::drops==1);
    assert(until("Paris,FR",30)>=0 && phone::drops==1);
    // With no glucose requests it waits for the session to end by itself.
    begin(180,1,false);phone::appOpen=true;run(5);
    city("Paris,FR");assert(until("Paris,FR",660)>=0 && phone::drops==0 && weatherRequests==1);
    // Closing the app is enough.
    begin(180,1,false);phone::appOpen=true;run(5);city("Paris,FR");run(20);
    phone::appOpen=phone::connected=false;assert(until("Paris,FR",10)>=0 && phone::drops==0);
    // The end of an update's pause, or Wi-Fi returning, must not cause a drop.
    for(bool wifi:{false,true}) {
        begin(180,1,false);
        if(wifi) online=false;else weather_set_paused(true);
        city("Paris,FR");run(60);phone::appOpen=true;run(5);assert(phone::connected);
        online=true;weather_set_paused(false);
        run(60);assert(phone::connected && weatherRequests==0);
    }
}
void test_phone_reconnects_during_acquisition() {
    begin(180,1,false);
    city("Paris,FR");connectOnAcquire=true;
    run(60);
    assert(!connectOnAcquire && phone::connected && !phone::drops && weatherRequests==0);
    phone::appOpen=phone::connected=false;
    assert(until("Paris,FR",5)>=0 && weatherRequests==1);
    // The refused try leaves the regular schedule where it was.
    begin(15,1,false);const unsigned long polled=last_poll_ms;
    city("Paris,FR");connectOnAcquire=true;
    run(5);assert(phone::connected && weatherRequests==0 && last_poll_ms==polled);
}
void test_refused_try_leaves_bluetooth_alone() {
    // A phone connects as a refresh starts, then is mid-transfer when glucose is
    // due. Glucose must still give the transfer its usual time to finish.
    begin(180);city("Paris,FR");connectOnAcquire=true;
    run(5);assert(phone::connected && weatherRequests==0);
    while(!http_dexcom_due_within(1000)) step();
    assert(!glucose::fetch_running && phone::connected);
    phone::mutex=&phone::connected;phone::responsePending=true;
    run(10);assert(phone::connected && !phone::drops);
    // The transfer still cannot hold glucose back for more than 45 seconds.
    run(36);assert(phone::drops==1 && glucose::latest<=45050);
    phone::responsePending=false;phone::mutex=nullptr;
}
// A phone stays busy, but drops and returns every 20 s just as a refresh starts.
// Seconds until `started` despite that, or 100 if the refusals hold it off.
template<class Started> double through_refusals(Started started) {
    phone::mutex=&phone::connected;phone::responsePending=true;
    const unsigned long asked=now;
    unsigned refusals=0;
    for(int i=1;!started() && now-asked<100000;++i) {
        if(i%400==0) {phone::connected=false;connectOnAcquire=true;weather_loop();refusals+=!connectOnAcquire;}
        step();
    }
    phone::responsePending=false;phone::mutex=nullptr;
    assert(refusals>=2);
    return (now-asked)/1000.0;
}
void test_refused_tries_keep_an_earlier_wait() {
    // An overdue regular poll still gets its turn after 45 seconds.
    begin(15,1,false);phone::appOpen=true;run(15);assert(phone::connected);
    city("Paris,FR");run(3);
    last_poll_ms=now-15*60000UL;
    const double weather=through_refusals([] {return fetch_running.load();});
    // So does a glucose test.
    begin(180);phone::appOpen=true;run(15);assert(phone::connected);
    city("Paris,FR");run(3);
    glucose::force_requested=true;
    const double sugar=through_refusals([] {return glucose::fetch_running.load();});
    printf("Busy phone, repeated refusals: weather %.2f s, glucose %.2f s\n",weather,sugar);
    assert(weather>=44.9 && weather<=45.2 && sugar>=44.9 && sugar<=45.2);
}
void test_libre_without_network_time() {
    // Libre cannot use its turn yet, so weather must not wait for it.
    begin(180,3);glucose::networkTime=false;glucose::last_poll_ms=0;
    assert(!http_request_due_within(20000));
    glucose::networkTime=true;assert(http_request_due_within(20000));
}
void test_short_dexcom_fallback() {
    begin(180);
    active.poll_interval_sec=15;
    glucose::dexcom_fallback_seconds=15;
    glucose::dexcom_schedule.complete(millis(),0,0,true,15);
    assert(!http_request_due_within(20000));
    run(7.5);
    assert(http_request_due_within(20000));
    glucose::dexcom_schedule.complete(millis(),0,0,true,15);
    city("Paris,FR");
    assert(until("Paris,FR",5)>=0 && weatherRequests==1);
}
void test_glucose_goes_first() {
    // Try the change at each second around a due glucose request.
    for(int second=0;second<330;second+=3) {
        begin(180);run(second);city("Paris,FR");weatherReply=12000;
        glucose::latest=0;
        assert(until("Paris,FR",120)>=0);run(330);
        assert(glucose::latest<=50);
    }
    // Custom and Libre sources poll on a plain interval, as short as 15 seconds.
    for(int seconds:{15,60}) for(int second=0;second<seconds;++second) {
        begin(180,0);active.poll_interval_sec=seconds;run(60+second);city("Paris,FR");
        weatherReply=seconds==15 ? 3000:12000;glucose::latest=0;
        assert(until("Paris,FR",60)>=0);run(60);
        assert(glucose::latest<=50);
    }
    // One save that also changes the glucose source: glucose is fetched first.
    begin(180);AppConfig next=active;strcpy(next.weather_city,"Paris,FR");next.data_source=0;
    const unsigned before=glucose::requests;settings_apply(next);
    while(!task) step();
    assert(glucose::fetch_running && glucose::requests==before+1);
}
// A regular 15-minute poll is due now. Shift the next glucose start relative
// to it without waiting for the two schedules to line up by chance.
void routine_due(int source,unsigned offset,int interval=60) {
    now=1000000;
    begin(15,source);
    active.poll_interval_sec=interval;
    last_poll_ms=now-900000UL;
    if(source==1) glucose::dexcom_schedule.deadline=now+offset;
    else glucose::last_poll_ms=now+offset-interval*1000UL;
    glucose::requests=0;
}

void test_routine_weather_yields() {
    for(int source:{0,3,1}) for(int interval:{60,15}) {
        if(source==1 && interval==15) continue; // Timestamped Dexcom has its own schedule.
        for(int duration:{10000,15000}) {
            unsigned delayed=0;
            unsigned long worst=0;
            for(int offset=0;offset<interval*1000;offset+=100) {
                routine_due(source,offset,interval);
                weatherReply=duration;
                const auto due=now;
                step(0);
                while((!glucose::requests || !weatherRequests) && now-due<65000) step();
                assert(glucose::requests && weatherRequests==1);
                assert(last_poll_ms-due<=12000); // Ten seconds plus the glucose worker.
                delayed+=glucose::latest!=0;
                worst=max(worst,glucose::latest);
            }
            // At 15 s the provider lookahead is capped at half the interval.
            // A 15 s weather reply can also overlap the *next* glucose start.
            if(interval==15) {
                assert(delayed<=(duration==10000 ? 24U:150U));
                assert(worst<=(duration==10000 ? 2400UL:7400UL));
            } else {
                assert(delayed<=(duration==10000 ? 0U:49U));
                assert(worst<=(duration==10000 ? 0UL:4900UL));
            }
        }
    }
}

void test_routine_weather_deadline() {
    // A slow glucose request takes 8 s of the 10 s allowance. The next one
    // is due at 15 s, so waiting another 2 s would only block it for longer.
    routine_due(0,0,15);
    glucoseReply=8000;weatherReply=10000;
    step(0);assert(glucose::fetch_running);
    step(glucoseReply);assert(fetch_running);
    run(10);assert(weatherRequests==1 && glucose::requests==2 && glucose::latest==3000);
    glucoseReply=2000;

    routine_due(0,10000);
    // Keep glucose due but never service it, even across unsigned millis wrap.
    now=0UL-5000;
    last_poll_ms=now-900000UL;
    glucose::last_poll_ms=now-60000UL;
    weather_loop();
    assert(!task && !ble_network_is_busy() && !ble_network_is_waiting() && phone::enabled);
    now+=9999;weather_loop();assert(!task);
    ++now;weather_loop();assert(fetch_running && ble_network_is_busy());
    step(weatherReply);assert(weatherRequests==1 && glucose::fetch_running);

    // Giving glucose its turn can put the weather start exactly at rollover.
    // Zero is the boot sentinel, so it must not trigger another request.
    routine_due(0,5000);
    now=0UL-7000;
    last_poll_ms=now-900000UL;
    glucose::last_poll_ms=now-55000UL;
    step(0);assert(!task);
    step(5000);assert(glucose::fetch_running);
    step(glucoseReply);assert(now==0 && fetch_running);
    step(weatherReply);assert(weatherRequests==1 && !task);

    routine_due(3,5000);
    online=false;run(20);assert(!task && !ble_network_is_waiting());
    online=true;step();assert(glucose::fetch_running);
    step(glucoseReply);assert(fetch_running);
    step(weatherReply);assert(weatherRequests==1 && !ble_network_is_busy());
}

void test_routine_weather_exceptions() {
    routine_due(0,5000);weather_init();weather_loop();assert(fetch_running);
    routine_due(0,5000);weather_loop();assert(!task);
    assert(weather_force_fetch());weather_loop();assert(fetch_running && force_inflight);
    routine_due(0,5000);city("Paris,FR");weather_loop();assert(fetch_running);
    routine_due(3,5000);glucose::networkTime=false;weather_loop();assert(fetch_running);

    // A connected phone starts its normal grace period. If it leaves, a wait
    // already in progress must keep its place even with glucose approaching.
    routine_due(0,5000);
    phone::connected=true;phone::connectedAt=phone::lastActivity=now;
    weather_loop();assert(!task && phone::networkWaitingSince==now);
    phone::connected=false;weather_loop();
    assert(fetch_running && !ble_network_is_waiting() && !phone::drops);
}
int main() {
    test_routine_weather_yields();test_routine_weather_deadline();test_routine_weather_exceptions();
    test_city_change();test_other_changes();test_units();test_change_during_a_request();
    test_many_changes();test_failure_and_rejected_save();test_offline_paused_and_restart();
    test_refused_try_leaves_bluetooth_alone();test_refused_tries_keep_an_earlier_wait();
    test_short_dexcom_fallback();test_libre_without_network_time();test_phone_reconnects_during_acquisition();
    test_phone_keeps_its_connection();test_glucose_goes_first();
}
#endif
