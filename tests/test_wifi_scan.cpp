#include <cassert>
#include <atomic>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>
#include <ArduinoJson.h>
#include "wifi_manager.h"
constexpr int WIFI_SCAN_FAILED=-2,WIFI_SCAN_RUNNING=-1,WIFI_AP_STA=3,WIFI_MODE_NULL=0,WIFI_STA=1;
struct String {
 std::string value;
 String()=default;
 String(const char* s):value(s ? s : "") {}
 String(std::string s):value(std::move(s)) {}
 size_t length() const {return value.size();}
 const char* c_str() const {return value.c_str();}
 bool equals(const char* other) const {return value==other;}
};
struct RawAP {const char* ssid;int8_t rssi;uint8_t channel;uint8_t enc;};
struct Driver {
 int result=WIFI_SCAN_RUNNING,calls=0,deletes=0;
 std::vector<RawAP> aps;
 int getMode() {return WIFI_STA;}
 void mode(int) {}
 int scanNetworks(bool,bool,bool=false,uint32_t=300) {++calls;return result;}
 int scanComplete() {return result;}
 String SSID(int i) {return String(aps[i].ssid);}
 int32_t RSSI(int i) {return aps[i].rssi;}
 int32_t channel(int i) {return aps[i].channel;}
 uint8_t encryptionType(int i) {return aps[i].enc;}
 void scanDelete() {++deletes;}
} WiFi;
struct {
 void println(const char*) {}
 template <typename... Args> void printf(const char*, Args...) {}
} Serial;
#include "wifi_stubs/esp_timer.h"
uint64_t sim_now=1000;
static uint64_t& now_ms=sim_now;
unsigned long millis() {return uint32_t(now_ms);}
std::atomic<bool> boot_scan{false};
int64_t boot_scan_completed_us=-1;
bool scan_running=false,scan_failed=false,portal_up=false,boot_connect_pending=false,otaBusy=false;
unsigned long scan_completed_ms=0;
WifiScanEntry scan_cache[WIFI_SCAN_MAX];
int scan_cache_count=0;
bool auth_mode_is_enterprise(uint8_t enc) {return enc==5;}
bool config_has_wifi() {return false;}
void params_from_config(WifiTrialParams&) {}
void start_attempt(WifiTrialParams&) {}
bool wifi_scan_in_progress() {return scan_running;}
int wifi_scan_count() {return scan_cache_count;}
const WifiScanEntry* wifi_scan_get(int i) {return (i>=0 && i<scan_cache_count) ? &scan_cache[i] : nullptr;}
bool ota_is_busy() {return otaBusy;}
#include "wifi_scan.inc"
#include "ble_scan.inc"
int main() {
 JsonDocument out;
 WiFi.result=WIFI_SCAN_FAILED;
 execute_scan("wifi.scan",out);
 assert(out["error"]=="scan_failed" && !scan_running && wifi_scan_failed());
 out.clear();execute_scan("wifi.results",out);
 assert(out["error"]=="scan_failed" && out["networks"].isNull());
 WiFi.result=WIFI_SCAN_RUNNING;out.clear();execute_scan("wifi.scan",out);
 assert(out["state"]=="queued" && scan_running && !wifi_scan_failed());
 int calls=WiFi.calls;out.clear();execute_scan("wifi.scan",out);
 assert(WiFi.calls==calls && out["state"]=="queued");
 WiFi.result=WIFI_SCAN_FAILED;poll_scan();
 out.clear();execute_scan("wifi.results",out);
 assert(!scan_running && wifi_scan_failed() && out["error"]=="scan_failed");

 // Empty scan with NO cached networks: stays empty, clears running/failed, deletes scan.
 WiFi.result=WIFI_SCAN_RUNNING;out.clear();execute_scan("wifi.scan",out);
 now_ms=2000;WiFi.aps={};WiFi.result=0;
 int deletes_before=WiFi.deletes;
 poll_scan();
 assert(!scan_running && !wifi_scan_failed() && scan_cache_count==0);
 assert(WiFi.deletes==deletes_before+1 && scan_completed_ms==2000);
 out.clear();execute_scan("wifi.results",out);
 assert(out["scanning"]==false && out["networks"].size()==0);

 // The boot path marks only its own successful start as eligible.
 JsonDocument request;
 request["fresh_scan"]=true;
 WiFi.result=WIFI_SCAN_RUNNING;
 boot_scan=wifi_scan_start();
 out.clear();execute_scan("wifi.results",out,request);
 assert(out["scanning"]==true && out["fresh_scan"].isNull());
 WiFi.result=0;poll_scan();
 out.clear();execute_scan("wifi.results",out,request);
 assert(out["fresh_scan"].isNull());

 // Real scan populates deduplicated strongest-first cache.
 WiFi.result=WIFI_SCAN_RUNNING;out.clear();execute_scan("wifi.scan",out);
 now_ms=3000;
 WiFi.aps={{"WeakNet",-78,6,3},{"HomeNet",-65,1,3},{"HomeNet",-48,11,3},{"", -40, 1, 0}};
 boot_scan=true;
 WiFi.result=(int)WiFi.aps.size();
 poll_scan();
 assert(!scan_running && !wifi_scan_failed() && scan_cache_count==2);
 assert(strcmp(scan_cache[0].ssid,"HomeNet")==0 && scan_cache[0].rssi==-48);
 assert(strcmp(scan_cache[1].ssid,"WeakNet")==0 && scan_cache[1].rssi==-78);
 out.clear();execute_scan("wifi.results",out);
 assert(out["scanning"]==false && out["networks"][0]["ssid"]=="HomeNet");

 assert(out["fresh_scan"].isNull());
 JsonDocument legacy=out;
 JsonDocument invalid;invalid["fresh_scan"]=1;
 out.clear();execute_scan("wifi.results",out,invalid);
 assert(out==legacy);
 now_ms=32999;
 out.clear();execute_scan("wifi.results",out,request);
 assert(out["fresh_scan"]==true && out["networks"]==legacy["networks"]);
 now_ms=33000;
 out.clear();execute_scan("wifi.results",out,request);
 assert(out==legacy);
 now_ms=(1ULL<<32)+3001;
 assert(millis()==3001 && !wifi_boot_scan_fresh());
 now_ms=3001;

 // Empty scan WITH existing cached networks: preserves cache instead of blanking it.
 WiFi.result=WIFI_SCAN_RUNNING;out.clear();execute_scan("wifi.scan",out);
 now_ms=4000;WiFi.aps={};WiFi.result=0;
 deletes_before=WiFi.deletes;
 poll_scan();
 assert(!scan_running && !wifi_scan_failed() && scan_cache_count==2);
 assert(strcmp(scan_cache[0].ssid,"HomeNet")==0 && scan_cache[0].rssi==-48);
 assert(strcmp(scan_cache[1].ssid,"WeakNet")==0 && scan_cache[1].rssi==-78);
 assert(WiFi.deletes==deletes_before+1 && scan_completed_ms==4000);
 out.clear();execute_scan("wifi.results",out);
 assert(out["scanning"]==false && out["networks"].size()==2 && out["networks"][0]["ssid"]=="HomeNet");

 out.clear();execute_scan("wifi.results",out,request);
 assert(out["fresh_scan"].isNull());
 WiFi.result=WIFI_SCAN_RUNNING;assert(wifi_scan_start());
 WiFi.aps={{"Manual",-44,1,3}};WiFi.result=1;poll_scan();
 out.clear();execute_scan("wifi.results",out,request);
 assert(out["fresh_scan"].isNull() && out["networks"][0]["ssid"]=="Manual");
 WiFi.result=WIFI_SCAN_FAILED;assert(!wifi_scan_start());
 out.clear();execute_scan("wifi.results",out,request);
 assert(out["error"]=="scan_failed" && out["fresh_scan"].isNull());

 otaBusy=true;out.clear();execute_scan("wifi.scan",out);assert(out["error"]=="busy");
}
