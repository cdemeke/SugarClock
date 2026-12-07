#include "net_check.h"
#include "http_client.h"
#include <atomic>
#include <cassert>
#include <cstdio>
#include <cstring>

constexpr unsigned long SETTLE_MS=4000, RERUN_INTERVAL_MS=900000,
                        RERUN_OK_INTERVAL_MS=3600000, NTP_FRESH_MS=21600000;
unsigned long now=10000,generation=0;
unsigned long millis() {return now;}
bool sntpSynced=false;
unsigned long sntpSyncAgeMs=0;
uint32_t sntpSyncWifiGen=0;
bool time_is_network_synced() {return sntpSynced;}
bool time_network_synced_recently(unsigned long max_age_ms) {
 return sntpSynced && sntpSyncAgeMs<=max_age_ms;
}
uint32_t time_last_network_sync_wifi_generation() {return sntpSyncWifiGen;}
unsigned long http_fetch_generation() {return generation;}
int responseCode=0;
int http_get_last_response_code() {return responseCode;}
std::atomic<uint32_t> connection_generation{0};
uint32_t wifi_connection_generation() {return connection_generation.load();}
uint32_t responseWifiGeneration=0;
HttpReachabilityResult http_get_reachability_result() {return {responseCode,responseWifiGeneration};}
struct AppConfig {bool glucose_enabled=true;int data_source=0;} cfg;
AppConfig& config_get() {return cfg;}
bool connected=true;
bool wifi_is_connected() {return connected;}
bool dnsOk=true,dataOk=false,ntpOk=true,leaseAvailable=true;
unsigned probes=0,ntpProbes=0,leases=0,releases=0,hostsResolved=0;
void resolve_data_host() {++hostsResolved;}
bool probe_dns() {return dnsOk;}
bool probe_data() {++probes;return dataOk;}
bool probe_ntp() {++ntpProbes;return ntpOk;}
bool ble_acquire_network() {if(!leaseAvailable)return false;++leases;return true;}
void ble_release_network() {++releases;}
struct {template<class... T> void printf(const char*,T...) {}} Serial;
#include "netcheck.inc"
enum WiFiEvent_t { ARDUINO_EVENT_WIFI_STA_CONNECTED,
                  ARDUINO_EVENT_WIFI_STA_DISCONNECTED, ARDUINO_EVENT_WIFI_STA_GOT_IP };
struct WiFiEventInfo_t {struct {int reason=0;} wifi_sta_disconnected;};
bool assoc_done=false;
int last_disconnect_reason=0;
unsigned disconnect_count=0;
#include "wifi_event.inc"

void finish_probes() {
 now+=SETTLE_MS;
 for(unsigned i=0;i<4;++i) netcheck_loop();
}

int main() {
 netcheck_init();netcheck_loop();finish_probes();
 assert(!netcheck_running() && netcheck_data()==NC_FAIL);
 assert(probes==1 && leases==releases);
 assert(strstr(netcheck_summary(),"cannot reach") && !strstr(netcheck_summary(),"blocked"));
 // Old unpublished/current-source-unknown success cannot clear a failed probe.
 responseCode=200;netcheck_loop();assert(netcheck_data()==NC_FAIL);
 // A completed real fetch recovers immediately, without another TLS probe or
 // waiting for the diagnostic interval. No glucose value is needed here.
 ++generation;netcheck_loop();
 assert(netcheck_data()==NC_OK && netcheck_dns()==NC_OK && !netcheck_has_problem());
 assert(probes==1);
 // Periodic diagnostics retain same-source evidence while rechecking time.
 netcheck_request();finish_probes();
 assert(netcheck_data()==NC_OK && netcheck_dns()==NC_OK && probes==1);

 // Source changes discard the previous HTTP success, and wait for evidence
 // from the newly configured source. A new authentication failure still proves
 // reachability without claiming that provider authentication succeeded.
 cfg.data_source=1;netcheck_configuration_changed();netcheck_loop();
 assert(netcheck_data()==NC_UNKNOWN && !netcheck_summary()[0]);
 finish_probes();assert(netcheck_data()==NC_FAIL && probes==2);
 responseCode=401;++generation;netcheck_loop();assert(netcheck_data()==NC_OK);

 // New successful traffic arriving during settle bypasses redundant DNS/TLS.
 netcheck_configuration_changed();netcheck_loop();
 responseCode=200;++generation;netcheck_loop();
 assert(netcheck_data()==NC_OK);dnsOk=false;
 finish_probes();assert(probes==2);
 assert(netcheck_data()==NC_OK && netcheck_dns()==NC_OK);dnsOk=true;
 assert(!netcheck_running());

 // A reconnect cannot reuse reachability from the old Wi-Fi connection.
 connected=false;netcheck_loop();connected=true;netcheck_loop();
 finish_probes();assert(netcheck_data()==NC_FAIL && probes==3);
 responseCode=-1;++generation;netcheck_loop();assert(netcheck_data()==NC_UNKNOWN);
 responseCode=200;++generation;netcheck_loop();assert(netcheck_data()==NC_OK);

 // Synthetic readings cannot establish real source reachability.
 cfg.data_source=2;netcheck_configuration_changed();netcheck_loop();
 ++generation;netcheck_loop();assert(netcheck_data()==NC_UNKNOWN);
 // Source invalidation also works while disconnected.
 connected=false;cfg.data_source=0;netcheck_configuration_changed();netcheck_loop();
 assert(netcheck_data()==NC_UNKNOWN && !netcheck_running());
 connected=true;netcheck_loop();finish_probes();
 assert(netcheck_data()==NC_FAIL && probes==4);
 assert(leases==releases && hostsResolved>=5);

 // A disconnect/reconnect completely hidden while network work gates the main
 // loop still retires evidence, even though every sampled connected value is true.
 responseCode=200;++generation;netcheck_loop();assert(netcheck_data()==NC_OK);
 unsigned before=leases;
 on_wifi_event(ARDUINO_EVENT_WIFI_STA_DISCONNECTED,{});
 on_wifi_event(ARDUINO_EVENT_WIFI_STA_GOT_IP,{});
 assert(connected && leases==before); // Event task only signals; no probes.
 netcheck_loop();assert(netcheck_data()==NC_UNKNOWN && netcheck_dns()==NC_UNKNOWN);
 netcheck_request();assert(netcheck_data()==NC_UNKNOWN); // Cannot reuse old OK.
 // The old worker can publish only after invalidation has been consumed. Its
 // HTTP 200 belongs to the old connection even though its result generation is new.
 ++generation;netcheck_loop();assert(netcheck_data()==NC_UNKNOWN);
 assert(connection_generation==2 && responseWifiGeneration==0);
 finish_probes();assert(netcheck_data()==NC_FAIL && probes==5);

 // A transport failure retires previous success without asserting a particular
 // network cause or initiating an additional immediate Bluetooth interruption.
 responseWifiGeneration=wifi_connection_generation();
 responseCode=200;++generation;netcheck_loop();assert(netcheck_data()==NC_OK);
 responseCode=-1;++generation;netcheck_loop();
 assert(netcheck_data()==NC_UNKNOWN && netcheck_dns()==NC_UNKNOWN);
 assert(!netcheck_summary()[0] && !netcheck_running() && probes==5);
 netcheck_request();finish_probes();assert(netcheck_data()==NC_FAIL && probes==6);
 assert(leases==releases);
 // A result that finished before the event but is published afterward must
 // likewise never be attributed to the new connection (even with the same IP).
 responseCode=200;responseWifiGeneration=wifi_connection_generation();
 on_wifi_event(ARDUINO_EVENT_WIFI_STA_GOT_IP,{});
 netcheck_loop();++generation;netcheck_loop();assert(netcheck_data()==NC_UNKNOWN);
 responseWifiGeneration=wifi_connection_generation();++generation;netcheck_loop();
 assert(netcheck_data()==NC_OK && netcheck_dns()==NC_OK);

 // A failed provider result between successful DNS and the data probe must not
 // discard DNS evidence and finish silently with UNKNOWN for 15 minutes.
 netcheck_init();netcheck_loop();now+=SETTLE_MS;netcheck_loop();
 netcheck_loop();assert(step==STEP_DATA && netcheck_dns()==NC_OK);
 dataOk=true;before=probes;
 responseCode=-1;++generation;netcheck_loop();
 assert(step==STEP_NTP && netcheck_dns()==NC_OK && netcheck_data()==NC_OK);
 netcheck_loop();assert(!netcheck_running() && probes==before+1);
 assert(strstr(netcheck_summary(),"all reachable"));

 // The same interleaving after the direct TLS probe retains both direct results
 // and never repeats an already completed TLS operation.
 netcheck_init();netcheck_loop();now+=SETTLE_MS;netcheck_loop();netcheck_loop();
 before=probes;netcheck_loop();assert(step==STEP_NTP && probes==before+1);
 ++generation;netcheck_loop();
 assert(!netcheck_running() && probes==before+1);
 assert(netcheck_dns()==NC_OK && netcheck_data()==NC_OK);
 assert(strstr(netcheck_summary(),"all reachable"));

 // If HTTP success skipped the probes, a later failure must resume the missing
 // stages, not claim direct evidence that was never gathered.
 netcheck_init();netcheck_loop();responseCode=200;++generation;netcheck_loop();
 now+=SETTLE_MS;netcheck_loop();assert(step==STEP_NTP);
 responseCode=-1;++generation;before=probes;netcheck_loop();
 assert(step==STEP_DATA && netcheck_dns()==NC_OK && netcheck_data()==NC_UNKNOWN);
 netcheck_loop();netcheck_loop();
 assert(!netcheck_running() && probes==before+1);
 assert(strstr(netcheck_summary(),"all reachable"));

 // Recent SNTP sync (<6h) on the CURRENT Wi-Fi connection skips redundant UDP NTP probe.
 sntpSynced=true;sntpSyncAgeMs=60000;sntpSyncWifiGen=wifi_connection_generation();
 unsigned ntpBefore=ntpProbes;
 netcheck_init();netcheck_loop();finish_probes();
 assert(!netcheck_running() && netcheck_ntp()==NC_OK && ntpProbes==ntpBefore);
 // Reconnecting to a new Wi-Fi network that blocks NTP must NOT trust the old sync!
 ntpOk=false;
 on_wifi_event(ARDUINO_EVENT_WIFI_STA_DISCONNECTED,{});
 on_wifi_event(ARDUINO_EVENT_WIFI_STA_GOT_IP,{});
 netcheck_loop();finish_probes();
 assert(!netcheck_running() && netcheck_ntp()==NC_FAIL && ntpProbes==ntpBefore+1);
 ntpOk=true;
 // Stale SNTP sync (>6h) on the current connection falls back to probing NTP directly.
 sntpSyncWifiGen=wifi_connection_generation();
 sntpSyncAgeMs=NTP_FRESH_MS+1;
 netcheck_request();finish_probes();
 assert(!netcheck_running() && netcheck_ntp()==NC_OK && ntpProbes==ntpBefore+2);

 // Healthy network waits 60m before rerunning; degraded network reruns after 15m.
 sntpSyncAgeMs=0;dataOk=true;ntpOk=true;
 netcheck_init();netcheck_loop();finish_probes();
 assert(!netcheck_running() && netcheck_dns()==NC_OK && netcheck_data()==NC_OK && netcheck_ntp()==NC_OK);
 now+=RERUN_INTERVAL_MS+1000;netcheck_loop();
 assert(!netcheck_running()); // 15m is not enough when healthy
 now+=RERUN_OK_INTERVAL_MS;netcheck_loop();
 assert(netcheck_running()); // 60m triggers rerun when healthy
 finish_probes();
 dataOk=false;netcheck_request();finish_probes();
 assert(!netcheck_running() && netcheck_data()==NC_FAIL);
 now+=RERUN_INTERVAL_MS+1000;netcheck_loop();
 assert(netcheck_running()); // 15m still reruns when degraded
}
