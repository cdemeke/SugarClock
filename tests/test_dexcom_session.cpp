// The real http_client.cpp against a fake Dexcom server on a virtual clock:
// what happens to readings when the hourly login fails.
#undef NDEBUG
#include <cassert>
#include <functional>
#include <string>
#include <vector>
#include "Arduino.h"
#include "config_manager.h"
#include "config_patch.h"
#include "libre_client.h"
#include "wifi_manager.h"
#include "ble_manager.h"
#include "time_engine.h"

constexpr unsigned long BOOT=1900000000UL; // wall clock when millis() is 0
static unsigned long now_ms;
unsigned long millis() {return now_ms;}
static time_t fake_time(time_t*) {return time_t(BOOT+now_ms/1000);}
#define time fake_time
#include "../src/http_client.cpp"
#undef time

static AppConfig cfg;
AppConfig& config_get() {return cfg;}
AppConfig config_snapshot() {return cfg;}
void config_lock() {}
void config_unlock() {}
bool config_has_server() {return true;}
bool wifi_is_connected() {return true;}
uint32_t wifi_connection_generation() {return 1;}
static unsigned long lock_taken,lock_longest;
bool ble_acquire_network() {lock_taken=now_ms;return true;}
void ble_release_network() {lock_longest=max(lock_longest,now_ms-lock_taken);}
bool ble_is_connected() {return false;}
bool time_is_network_synced() {return true;}
long random(long low,long) {return low;}
bool libre_fetch(LibreReading&,bool*) {return false;}
int libre_last_http_code() {return 0;}
void libre_reset_session() {}
int xTaskCreate(void (*task)(void*),const char*,int,void* parameter,int,TaskHandle_t*) {task(parameter);return pdPASS;}

enum Step {AUTH,LOGIN,READ,OTHER};
struct Request {unsigned long at;Step step;std::string session,url;};
static std::vector<Request> requests;
static int auth_code,login_code,read_code; // 200 or the failure to return
static bool null_session;
static const char* odd_reply;              // a 200 reply without a usable reading
static std::string valid_session;          // the only one Dexcom accepts
static int sessions;
static std::function<void(Step)> during;   // runs while a request is in flight

int fake_server(const char* url_text,const char*,String& response) {
    const std::string url=url_text;
    const Step step=url.find("AuthenticatePublisherAccount")!=std::string::npos ? AUTH :
        url.find("LoginPublisherAccountById")!=std::string::npos ? LOGIN :
        url.find("ReadPublisherLatest")!=std::string::npos ? READ : OTHER;
    const size_t id=url.find("sessionId=");
    requests.push_back({now_ms,step,id==std::string::npos ? "" : url.substr(id+10,36),url});
    const int code=step==AUTH ? auth_code : step==LOGIN ? login_code : step==READ ? read_code : 503;
    now_ms+=code==HTTPC_ERROR_READ_TIMEOUT ? 20000 : 1000;
    if(during) during(step);
    response="";
    if(code!=200) return code;
    if(step==AUTH) response="\"11111111-2222-3333-4444-555555555555\"";
    else if(step==LOGIN) {
        if(null_session) {response="\"00000000-0000-0000-0000-000000000000\"";return 200;}
        char text[48];snprintf(text,sizeof(text),"\"aaaaaaaa-0000-0000-0000-%012d\"",++sessions);
        valid_session=std::string(text+1,36);response=text;
    } else {
        if(requests.back().session!=valid_session) return 500;
        const unsigned long sample=(now_ms-20000)/300000*300; // every 5 minutes, published 20 s later
        char text[96];
        snprintf(text,sizeof(text),"[{\"WT\":\"Date(%lu000)\",\"Value\":120,\"Trend\":\"Flat\"}]",BOOT+sample);
        response=odd_reply ? odd_reply : text;
    }
    return 200;
}

static void run_for(unsigned long ms) {for(const unsigned long end=now_ms+ms;now_ms<end;now_ms+=200) http_loop();}
static int count(Step step) {int n=0;for(const Request& r:requests) n+=r.step==step;return n;}
constexpr unsigned long MINUTE=60000,HOUR=60*MINUTE;
static bool reading_current() {
    return http_get_reading().valid && http_get_failure_count()==0 && http_time_since_last_reading()<=6*MINUTE;
}
// A clock with a working session, stopped just before its hourly login.
static void before_hourly_login() {
    memset(&cfg,0,sizeof(cfg));
    cfg.glucose_enabled=true;cfg.data_source=1;cfg.poll_interval_sec=60;cfg.dexcom_us=true;
    strcpy(cfg.dexcom_username,"first");strcpy(cfg.dexcom_password,"password");
    strcpy(cfg.server_url,"https://custom.example");
    auth_code=login_code=read_code=200;null_session=false;odd_reply=nullptr;during=nullptr;
    now_ms=HOUR;sessions=0;requests.clear();http_init();run_for(2*MINUTE);
    assert(count(AUTH)==1 && reading_current());
    while(now_ms-requests[0].at<=HOUR-2*MINUTE) run_for(1000);
    assert(count(AUTH)==1);
    requests.clear();lock_longest=0;
}
static void until_login() {while(!count(AUTH)) run_for(200);http_loop();}

static void failed_login_keeps_a_working_session() {
    // Either login step can fail, and Dexcom can answer 200 without a session.
    for(int how=0;how<3;++how) {
        before_hourly_login();
        const std::string old=valid_session;
        if(how==0) auth_code=503;
        if(how==1) login_code=503;
        if(how==2) null_session=true;
        until_login();
        assert(requests.back().step==READ && requests.back().session==old);
        assert(reading_current() && http_get_reading().glucose==120);
        // Dated by the sensor, like any other reading.
        assert(BOOT+(now_ms-http_time_since_last_reading())/1000-http_get_reading().timestamp<=1);
        run_for(HOUR);assert(reading_current());
        for(size_t i=1,last=0;i<requests.size();++i) if(requests[i].step==AUTH) {
            // Every third reading: no more often, and not slipping to the fourth.
            const unsigned long wait=requests[i].at-requests[last].at;
            assert(wait>=12*MINUTE && wait<=17*MINUTE);last=i;
        }
        assert(count(AUTH)>=4 && count(AUTH)<=5);
        // Login works again: the next try gets a new session and uses it.
        auth_code=login_code=200;null_session=false;requests.clear();run_for(17*MINUTE);
        assert(count(LOGIN)==1 && requests.back().session!=old && reading_current());
    }
}
static void refused_session_is_dropped() {
    before_hourly_login();
    auth_code=503;valid_session="ended";
    until_login();
    assert(requests.size()==2 && requests[1].step==READ);     // one extra request
    assert(http_get_failure_count()==1);                      // counted once
    const unsigned long failed=now_ms;requests.clear();
    run_for(HOUR);
    assert(count(READ)==0 && !reading_current());             // never offered again
    assert(requests[0].at-failed>=59000 && requests[0].at-failed<=61000);
    assert(requests[1].at-requests[0].at>=120000 && requests[2].at-requests[1].at>=300000);
    auth_code=200;run_for(6*MINUTE);assert(reading_current());
}
static void unanswered_login_does_not_wait_twice() {
    for(int code:{HTTPC_ERROR_READ_TIMEOUT,HTTPC_ERROR_CONNECTION_REFUSED}) for(int step:{AUTH,LOGIN}) {
        before_hourly_login();
        (step==AUTH ? auth_code : login_code)=code;
        until_login();
        assert(requests.back().step==step && http_get_failure_count()==1);
        requests.clear();run_for(HOUR);
        assert(count(READ)==0 && (step!=AUTH || lock_longest<=21000));
        auth_code=login_code=200;run_for(6*MINUTE);assert(reading_current());
    }
}
static void useless_reply_is_not_asked_for_twice() {
    for(const char* reply:{"[{\"WT\":\"Date(19000","<html>Maintenance</html>","{\"Code\":\"SessionIdNotFound\"}","null","[{\"WT\":\"Date(1900000000000)\",\"Value\":0}]"}) {
        before_hourly_login();
        auth_code=503;odd_reply=reply;
        until_login();
        assert(requests.back().step==READ && http_get_failure_count()==1);
        requests.clear();run_for(HOUR);assert(count(READ)==0);
    }
    before_hourly_login();
    auth_code=503;read_code=HTTPC_ERROR_READ_TIMEOUT;
    until_login();
    assert(requests.back().step==READ && http_get_failure_count()==1);
    requests.clear();run_for(HOUR);assert(count(READ)==0);
}
static void sensor_gap_keeps_the_session() {
    // An empty list means Dexcom accepted the session, so readings can resume
    // while login is still down. Until then the login is retried as before.
    before_hourly_login();
    auth_code=503;odd_reply="[]";
    until_login();
    assert(requests.back().step==READ && http_get_failure_count()==1);
    requests.clear();run_for(HOUR);
    assert(count(AUTH)<=13 && count(READ)==count(AUTH) && http_get_failure_count()==1+count(READ));
    odd_reply=nullptr;run_for(6*MINUTE);
    assert(reading_current() && !count(LOGIN));
}
static void login_attempts_with_a_wrong_password() {
    before_hourly_login();
    auth_code=500;run_for(8*HOUR);                            // changed at Dexcom, session still valid
    assert(count(AUTH)<=8*4+1 && reading_current());
    before_hourly_login();
    auth_code=500;valid_session="ended";run_for(8*HOUR);      // and session ended: as before this fallback
    assert(count(AUTH)<=8*12+2 && count(READ)<=2 && !reading_current());
}

static void change_settings(int what) {
    const AppConfig before=cfg;
    if(what==0) strcpy(cfg.dexcom_username,"second");
    if(what==1) strcpy(cfg.dexcom_password,"other");
    if(what==2) cfg.dexcom_us=false;
    if(what==3) cfg.data_source=0;
    assert(config_source_changed(before,cfg));                // settings_apply() then calls:
    http_configuration_changed();
}
static void previous_account_is_never_read() {
    for(int what=0;what<4;++what) for(int when=0;when<4;++when) {
        before_hourly_login();
        const std::string old=valid_session;
        auth_code=503;                                        // the old session still works
        size_t changed=0;
        auto change=[&] {change_settings(what);changed=requests.size();during=nullptr;};
        if(when==0) change();                                 // between requests
        if(when==1) during=[&](Step step) {if(step==AUTH) change();};
        if(when==2) {auth_code=200;login_code=503;during=[&](Step step) {if(step==LOGIN) change();};}
        if(when==3) during=[&](Step step) {if(step==READ && count(AUTH)) change();};
        while(during) run_for(200);
        auto check=[&] {
            assert(!http_get_reading().valid && !http_has_ever_received());
            for(size_t i=changed;i<requests.size();++i) assert(requests[i].session!=old);
        };
        check();
        for(int i=0;i<120;++i) {run_for(MINUTE);check();}
        if(what!=3) {
            auth_code=login_code=200;run_for(6*MINUTE);
            assert(reading_current() && requests.back().session!=old);
            continue;
        }
        // Back to Dexcom, login still down: the first session must not return.
        const AppConfig custom=cfg;
        cfg.data_source=1;assert(config_source_changed(custom,cfg));http_configuration_changed();
        for(int i=0;i<30;++i) {run_for(MINUTE);check();}
    }
}
int main() {
    failed_login_keeps_a_working_session();
    refused_session_is_dropped();
    unanswered_login_does_not_wait_twice();
    useless_reply_is_not_asked_for_twice();
    sensor_gap_keeps_the_session();
    login_attempts_with_a_wrong_password();
    previous_account_is_never_read();
}
