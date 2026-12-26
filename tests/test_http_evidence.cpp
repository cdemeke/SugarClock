#include <ArduinoJson.h>
#include <cassert>
#include <fstream>
#include <map>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>
#include "config_manager.h"
#include "ota_manager.h"
#include "wifi_manager.h"
#include "net_check.h"
#include "http_client.h"
#define SUGARCLOCK_VERSION "0.3.6"
using String=std::string;
struct AsyncWebServerRequest {
    int code=0;String body, optIn;
    std::map<String,String> headers;
    String header(const String& name) {
        if(name=="If-None-Match") return "same pixels";
        assert(name=="X-SugarClock-Status" || name=="X-R");
        return optIn;
    }
    AsyncWebServerRequest* beginResponse(int status) {code=status;return this;}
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
bool config_ca_exists() {return false;}
void add_libre_people(JsonDocument&) {}
String color_to_hex(uint32_t color) {char value[8];snprintf(value,sizeof(value),"#%06x",unsigned(color));return value;}
bool fleet_request_pending() {order.push_back(1);return pending;}
bool fleet_request_failed() {order.push_back(3);return failed;}
void ota_get_status(OtaStatusSnapshot& snapshot) {
    order.push_back(2);snapshot={};snapshot.state=OTA_IDLE;
    strcpy(snapshot.current_version,"0.3.6");
    strcpy(snapshot.available_version,"0.3.7");
    snapshot.pending_verification=true;
    if(completeDuringSnapshot) pending=false;
}
const char* ota_state_name(OtaState) {return "idle";}
struct { String macAddress() {return "56:34:12:EF:CD:AB";} } WiFi;
unsigned long millis() {return 4700;}
DashboardReading http_dashboard_reading() {return {{112,TREND_FLAT,"private",-1,0,1200,true},-4,2,503,0x123abc};}
int http_get_failure_count() {return 2;}
int http_get_delta() {return -4;}
int http_get_last_response_code() {return 503;}
bool http_is_fetching() {return true;}
int engine_get_state() {return 0;}
const char* engine_state_name(int) {return "GLUCOSE";}
bool wifi_is_connected() {return true;}
const char* wifi_get_ip() {return "192.0.2.1";}
int wifi_get_rssi() {return -57;}
WifiState wifi_get_state() {return WIFI_ST_CONNECTED;}
const char* wifi_trial_status_str() {return "failed_save";}
const char* wifi_trial_detail() {return "persistence_failed";}
NetCheckResult netcheck_dns() {return NC_OK;}
NetCheckResult netcheck_data() {return NC_FAIL;}
void handle_public_status(AsyncWebServerRequest* request) {request->send(200,"application/json","public");}
using AsyncWebServerResponse=AsyncWebServerRequest;
struct DisplayFrameResponse : AsyncWebServerResponse {explicit DisplayFrameResponse(int) {assert(false);}};
struct DisplayFrameStatus {bool ready;int epoch;String sequence;};
DisplayFrameStatus display_request_frame() {return {true,1,"2"};}
String frame_etag(int,const String&) {return "same pixels";}
struct { unsigned long long getEfuseMac() {return 0xabcdef123456ULL;} } ESP;
uint32_t revision=0x123abc;
uint32_t http_reading_revision() {return revision;}
#include "http_evidence.inc"

static void test_frame_hint() {
    for (auto optIn : {"","0","1"}) {
        AsyncWebServerRequest request;
        request.optIn=optIn;
        handle_display_frame(&request);
        assert(request.code==304 && request.headers["ETag"]=="same pixels");
        assert(request.headers["X-Device-Id"]=="ABCDEF123456");
        if(request.optIn!="1") {
            assert(!request.headers.count("X-R"));
            continue;
        }
        assert(request.headers["X-R"]=="00123abc");
        ++revision;
        handle_display_frame(&request);
        assert(request.code==304 && request.headers["X-R"]=="00123abd");
    }
}

static void test_companion_status() {
    for (auto optIn : {"", "2", "01"}) {
        AsyncWebServerRequest request;
        request.optIn=optIn;
        handle_status(&request);
        assert(request.body=="public");
    }
    strcpy(config.wifi_ssid,"private");
    strcpy(config.wifi_password,"secret");
    durable=false;pending=true;failed=true;completeDuringSnapshot=true;order.clear();
    AsyncWebServerRequest request;
    request.optIn="1";
    handle_status(&request);
    assert(request.code==200 && configDepth==0);
    assert(request.headers["Cache-Control"]=="no-store" && request.headers["Vary"]=="X-SugarClock-Status");
    assert((order==std::vector<int>{1,2}) && !pending);
    JsonDocument actual,fixture;
    std::ifstream input("protocol/fixtures/companion-status.json");
    assert(!deserializeJson(fixture,input) && !deserializeJson(actual,request.body));
    assert(actual["companion"]["reading_revision"]=="00123abc");
    actual["companion"].remove("reading_revision");
    assert(actual.as<JsonObjectConst>()==fixture.as<JsonObjectConst>());
    // Next poll must reflect both newly durable configuration and terminal OTA failure.
    durable=true;config.wifi_ssid[0]=0;order.clear();
    handle_status(&request);
    assert(!deserializeJson(actual,request.body));
    auto snapshot=actual["companion"];
    assert(snapshot["configuration_saved"]==true && snapshot["wifi"]["network_saved"]==false);
    assert(snapshot["ota"]["request_pending"]==false && snapshot["ota"]["request_failed"]==true);
    assert((order==std::vector<int>{1,2,3}));
}

int main() {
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
    test_companion_status();
    test_frame_hint();
}
