#include <ArduinoJson.h>
#include <cassert>
#include <cstdio>
#include <cstring>
#include <map>
#include <string>
#include <vector>
#include "config_manager.h"
#include "ota_manager.h"
using String=std::string;
struct AsyncWebServerRequest {
    int code=0;String body, optIn;
    std::map<String,String> headers;
    String header(const String& name) {
        assert(name=="X-SugarClock-Config");
        return optIn;
    }
    AsyncWebServerRequest* beginResponse(int status,const char*,const String& output) {
        code=status;body=output;return this;
    }
    void addHeader(const String& name,const String& value) {headers[name]=value;}
    void send(AsyncWebServerRequest* response) {assert(response==this);}
    void send(int status,const char*,const String& output) {code=status;body=output;}
};
AppConfig config{};
int configDepth=0;
bool durable=false,pending=true,failed=false,completeDuringSnapshot=false;
std::vector<int> order;
void config_lock() {++configDepth;}
void config_unlock() {--configDepth;}
AppConfig& config_get() {assert(configDepth>0);return config;}
bool config_is_durable() {assert(configDepth>0);return durable;}
int caChecks=0, peopleReads=0;
bool config_ca_exists() {++caChecks;return false;}
void add_libre_people(JsonDocument&) {++peopleReads;}
String color_to_hex(uint32_t color) {char value[8];snprintf(value,sizeof(value),"#%06x",unsigned(color));return value;}
bool fleet_request_pending() {order.push_back(1);return pending;}
bool fleet_request_failed() {order.push_back(3);return failed;}
void ota_get_status(OtaStatusSnapshot& snapshot) {
    order.push_back(2);snapshot={};snapshot.state=OTA_IDLE;
    strcpy(snapshot.current_version,"0.3.6");
    if(completeDuringSnapshot) pending=false;
}
const char* ota_state_name(OtaState) {return "idle";}
#include "http_evidence.inc"

static void test_dashboard_capabilities() {
    struct Card {const char* key; bool AppConfig::*field;};
    const Card cards[]={
        {"time_display_enabled",&AppConfig::time_display_enabled},
        {"weather_enabled",&AppConfig::weather_enabled},
        {"ambient_enabled",&AppConfig::ambient_enabled},
        {"timer_enabled",&AppConfig::timer_enabled},
        {"stopwatch_enabled",&AppConfig::stopwatch_enabled},
        {"countdown_enabled",&AppConfig::countdown_enabled},
        {"notify_enabled",&AppConfig::notify_enabled},
        {"sysmon_enabled",&AppConfig::sysmon_enabled},
        {"auto_cycle_enabled",&AppConfig::auto_cycle_enabled},
    };
    strcpy(config.wifi_ssid,"private");
    strcpy(config.libre_email,"demo@example.invalid");
    for(int mask=0;mask<2048;++mask) {
        int bit=1;
        for(auto card:cards) {
            config.*card.field=(mask&bit)!=0;
            bit<<=1;
        }
        config.use_mmol=(mask&bit)!=0;
        config.weather_api_key[0]=(mask&(bit<<1))?'x':0;
        AsyncWebServerRequest full, compact;
        full.optIn=mask%2?"capabilities-v2":"";
        caChecks=peopleReads=0;
        handle_get_config(&full);
        assert(full.code==200 && full.headers.empty() && caChecks==1 && peopleReads==1);
        compact.optIn="capabilities-v1";
        handle_get_config(&compact);
        assert(compact.code==200 && configDepth==0 && caChecks==1 && peopleReads==1);
        assert(compact.headers["Cache-Control"]=="no-store" && compact.headers["Vary"]=="X-SugarClock-Config");
        JsonDocument configDoc, actual, expected;
        assert(!deserializeJson(configDoc,full.body) && !deserializeJson(actual,compact.body));
        for(auto key:{"use_mmol","has_weather_api_key"}) expected[key]=configDoc[key];
        for(auto card:cards) if(configDoc[card.key]==true) expected[card.key]=true;
        // Exact equality also excludes credentials, identities and disabled cards.
        assert(actual.as<JsonObjectConst>()==expected.as<JsonObjectConst>());
    }
    config={};
}

int main() {
    test_dashboard_capabilities();
    config.brightness=120;
    for(bool saved:{false,true}) {
        durable=saved;AsyncWebServerRequest request;handle_get_config(&request);
        assert(request.code==200 && configDepth==0);
        JsonDocument doc;assert(!deserializeJson(doc,request.body));
        assert(doc["configuration_saved"].is<bool>());
        assert(doc["configuration_saved"].as<bool>()==saved);
        assert(doc["brightness"].as<int>()==120);
    }
    for(bool queued:{false,true}) for(bool failure:{false,true}) {
        pending=queued;failed=failure;order.clear();AsyncWebServerRequest request;
        handle_ota_status(&request);assert(request.code==200);
        JsonDocument doc;assert(!deserializeJson(doc,request.body));
        assert(doc["request_pending"].is<bool>() && doc["request_failed"].is<bool>());
        assert(doc["request_pending"].as<bool>()==queued);
        assert(doc["request_failed"].as<bool>()==(!queued && failure));
        assert(order[0]==1 && order[1]==2);
    }
    // A worker finishing during the snapshot cannot attach "finished" to an
    // earlier idle state: this poll remains pending and the next one is fresh.
    pending=true;failed=false;completeDuringSnapshot=true;order.clear();
    AsyncWebServerRequest request;handle_ota_status(&request);
    JsonDocument doc;assert(!deserializeJson(doc,request.body));
    assert(doc["request_pending"].as<bool>() && !pending);
}
