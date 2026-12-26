#include <ArduinoJson.h>
#include <cassert>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>
#include "config_manager.h"
#include "ota_manager.h"
using String=std::string;
struct AsyncWebServerRequest {
    int code=0;String body;
    String view, cache;
    const AsyncWebServerRequest* getParam(const char* name) const {
        assert(!strcmp(name, "view"));
        return view.empty() ? nullptr : this;
    }
    const String& value() const {return view;}
    AsyncWebServerRequest* beginResponse(int status, const char* type, const char* output) {
        assert(!strcmp(type, "application/json"));
        code=status;body=output;return this;
    }
    void addHeader(const String& name, const String& value) {assert(name=="Cache-Control");cache=value;}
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
bool config_ca_exists() {return false;}
void add_libre_people(JsonDocument&) {}
String color_to_hex(uint32_t color) {char value[8];snprintf(value,sizeof(value),"#%06x",unsigned(color));return value;}
bool fleet_request_pending() {order.push_back(1);return pending;}
bool fleet_request_failed() {order.push_back(3);return failed;}
void ota_get_status(OtaStatusSnapshot& snapshot) {
    order.push_back(2);snapshot={};snapshot.state=OTA_IDLE;
    strcpy(snapshot.current_version,"0.3.6");
    if(completeDuringSnapshot) pending=false;
}
const char* ota_state_name(OtaState) {return "idle";}
const char* mode = "GLUCOSE";
bool locked = false, haveWeather = false;
int engine_get_state() {return 0;}
const char* engine_state_name(int) {return mode;}
bool engine_low_glucose_lock_active() {return locked;}
bool weather_has_data() {return haveWeather;}
void handle_public_status(AsyncWebServerRequest* request) {request->send(200,"application/json","public");}
#include "http_evidence.inc"

static void test_settings_status() {
    AsyncWebServerRequest request;
    for (auto view : {"", "Settings", "settings-v2", "1"}) {
        request.view = view;
        handle_status(&request);
        assert(request.body == "public");
    }
    request.view = "settings";
    for (auto state : {"GLUCOSE", "TIME", "WEATHER", "AMBIENT_CREATURE", "CONNECTION_INFO"}) {
        mode = state;
        for (bool low : {false, true}) {
            for (bool available : {false, true}) {
                locked = low;
                haveWeather = available;
                handle_status(&request);
                assert(request.code == 200 && request.cache == "no-store");
                JsonDocument doc;
                assert(!deserializeJson(doc, request.body));
                assert(doc.size() == 3 && doc["state"] == state);
                assert(doc["locked"].is<bool>() && doc["locked"] == low);
                assert(doc["weather"].is<bool>() && doc["weather"] == available);
            }
        }
    }
    const String oversized(80, 'X');
    mode = oversized.c_str();
    handle_status(&request);
    assert(request.code == 503 && request.body == "{}");
    mode = "GLUCOSE";
}

int main() {
    test_settings_status();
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
