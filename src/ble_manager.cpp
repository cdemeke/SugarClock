#include "ble_manager.h"
#include "ble_protocol.h"
#include "ble_discovery.h"
#include "ble_lifecycle_policy.h"
#include "ble_memory_policy.h"
#include "config_patch.h"
#include "settings_apply.h"
#include "wifi_manager.h"
#include "ota_manager.h"
#include "fleet_manager.h"
#include "http_client.h"
#include "libre_client.h"
#include "net_check.h"
#include "display.h"
#include "glucose_engine.h"
#include "buzzer.h"
#include "notify_engine.h"
#include <NimBLEDevice.h>
#include <Preferences.h>
#include <nvs.h>
#include <esp_bt.h>
#include <esp_heap_caps.h>
#include <esp_system.h>
#include <atomic>
#include <mbedtls/sha256.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>

#ifndef SUGARCLOCK_BLE_COEXIST_TEST
#define SUGARCLOCK_BLE_COEXIST_TEST 0
#endif
#if SUGARCLOCK_BLE_COEXIST_TEST && SUGARCLOCK_TLS_TX_BYTES != 4096
#error "The coexistence experiment requires the reduced TLS send buffer"
#endif

namespace {
NimBLEServer* server=nullptr;
NimBLECharacteristic* tx=nullptr;
StaticSemaphore_t storage;
SemaphoreHandle_t mutex;
struct Guard { Guard(){xSemaphoreTake(mutex,portMAX_DELAY);} ~Guard(){xSemaphoreGive(mutex);} };
scble::Receiver receiver;
char response[scble::MaxMessage+1]={};
char work[scble::MaxMessage+1]={};
uint16_t responseID=0,responseLen=0,responseOffset=0,lastID=0;
uint8_t lastHash[32]={};
std::atomic<uint16_t> connection{BLE_HS_CONN_HANDLE_NONE};
std::atomic<uint32_t> windowUntil{0},passkeyUntil{0},passkey{0},identifyUntil{0},connectedAt{0},lastActivity{0};
std::atomic<bool> secure{false},admittedPairing{false},hasBonds{false};
scble::BondOrder bondOrder; // NimBLE host task only, after ble_init loads it.
bool enabled=false,queued=false,working=false,suspended=false,dormant=false,responsePending=false;
std::atomic<bool> networkLease{false};
std::atomic<uint32_t> networkReleasedAt{0};
uint32_t networkWaitingSince=0,startRetryAt=0,lastBondCheckMs=0;
uint16_t workID=0,workLen=0;
std::atomic<uint32_t> sessionEpoch{0};
uint32_t workEpoch=0;
char identity[20],name[26];
uint32_t bootID;
#if SUGARCLOCK_BLE_COEXIST_TEST
std::atomic<uint32_t> failedAllocations{0},failedAllocationSize{0},failedAllocationCaps{0};
void allocationFailed(size_t size,uint32_t caps,const char*) {
 // Do not allocate or print from inside an allocator failure callback.
 failedAllocationSize=size;failedAllocationCaps=caps;++failedAllocations;
}
#endif
bool windowOpen() {
 uint32_t end=windowUntil.load();
 if(!end) return false;
 if(int32_t(end-millis())>0) return true;
 windowUntil.compare_exchange_strong(end,0);
 return false;
}
bool peerAuthorized(NimBLEConnInfo& c) {
 return scble::authorized(c.isEncrypted(),c.isAuthenticated(),c.isBonded(),ble_hs_cfg.sm_sc_only) && c.getSecKeySize()==16;
}
bool allowed(NimBLEConnInfo& c) {
 return secure && connection==c.getConnHandle() && peerAuthorized(c);
}
void disconnect() { uint16_t c=connection;if(server && c!=BLE_HS_CONN_HANDLE_NONE) server->disconnect(c); }
void clearMailbox() { receiver.reset();memset(response,0,sizeof(response));responseID=responseLen=responseOffset=lastID=0;queued=false;responsePending=false; }
void rejectPeer(NimBLEConnInfo& c,const char* reason) {
 Serial.printf("[BLE] Rejecting handle=%u reason=%s\n",unsigned(c.getConnHandle()),reason);
 if(server) server->disconnect(c.getConnHandle());
}
bool beginSession(NimBLEConnInfo& c) {
 if(connection==c.getConnHandle()) return true;
 if(connection!=BLE_HS_CONN_HANDLE_NONE) {rejectPeer(c,"different_session");return false;}
 Guard g;
 secure=false;connectedAt=lastActivity=millis();connection=c.getConnHandle();
 ++sessionEpoch;clearMailbox();
 return true;
}
scble::BondPeer bondPeer(const ble_addr_t& addr) {
 static_assert(sizeof(ble_addr_t)==sizeof(scble::BondPeer::bytes),"ble_addr_t layout");
 scble::BondPeer peer;memcpy(peer.bytes,&addr,sizeof(peer.bytes));return peer;
}
unsigned bondedPeers(scble::BondPeer* out) {
 ble_addr_t addrs[scble::MaxBonds];int n=0;
 if(ble_store_util_bonded_peers(addrs,&n,scble::MaxBonds)) return 0;
 for(int i=0;i<n;++i) out[i]=bondPeer(addrs[i]);
 return unsigned(n);
}
void loadBondOrder() {
 bondOrder=scble::BondOrder();Preferences p;
 if(!p.begin("scble_bonds",true)) return;
 if(p.getBytesLength("order")==sizeof(bondOrder)) p.getBytes("order",&bondOrder,sizeof(bondOrder));
 if(bondOrder.count>scble::MaxBonds) bondOrder=scble::BondOrder();
 p.end();
}
void recordBondUse(NimBLEConnInfo& c) {
 scble::BondPeer bonded[scble::MaxBonds];unsigned n=bondedPeers(bonded);
 if(!bondOrder.touch(bondPeer(*c.getIdAddress().getBase()),bonded,n)) return;
 DisplayFlashGuard display_guard;
 Preferences p;if(p.begin("scble_bonds",false)) {p.putBytes("order",&bondOrder,sizeof(bondOrder));p.end();}
}
int replaceLeastRecentBond(const ble_addr_t& incoming) {
 scble::BondPeer bonded[scble::MaxBonds];unsigned n=bondedPeers(bonded);
 int victim=scble::leastRecentBond(bondOrder,bonded,n,bondPeer(incoming));
 if(victim<0) return BLE_HS_ENOMEM;
 ble_addr_t addr;memcpy(&addr,bonded[victim].bytes,sizeof(addr));
 Serial.println("[BLE] Bond storage full; replacing least recently used phone");
 return ble_gap_unpair(&addr);
}
class DeviceCallbacks:public NimBLEDeviceCallbacks {
 int onStoreStatus(ble_store_status_event* event,void*) override {
  // Only a phone admitted through the owner's pairing window may displace a bond.
  if(!windowOpen() && !admittedPairing) return BLE_HS_ENOMEM;
  // Pairing start reports full storage; make room only once keys are saved.
  if(event->event_code==BLE_STORE_EVENT_FULL) return 0;
  if(event->event_code!=BLE_STORE_EVENT_OVERFLOW) return BLE_HS_ENOMEM;
  int type=event->overflow.obj_type;
  if(type!=BLE_STORE_OBJ_TYPE_OUR_SEC && type!=BLE_STORE_OBJ_TYPE_PEER_SEC) return BLE_HS_ENOMEM;
  return replaceLeastRecentBond(event->overflow.value->sec.peer_addr);
 }
} deviceCallbacks;
class ServerCallbacks:public NimBLEServerCallbacks {
 void onConnect(NimBLEServer* s,NimBLEConnInfo& c) override {
  if(!scble::canAdmit(NimBLEDevice::isBonded(c.getIdAddress()),windowOpen())) {rejectPeer(c,"admission");return;}
  if(!beginSession(c)) return;
  // Bond encryption can complete before NimBLE finishes remote feature discovery
  // and calls onConnect. Use the peer's verified security, and initialize the
  // session only once so a late connect event preserves an in-flight request.
  secure=peerAuthorized(c);
  Serial.printf("[BLE] Phone connected handle=%u secure=%d interval_us=%u latency=%u timeout_ms=%u mtu=%u\n",
   unsigned(c.getConnHandle()),int(secure.load()),unsigned(c.getConnInterval())*1250,
   unsigned(c.getConnLatency()),unsigned(c.getConnTimeout())*10,unsigned(c.getMTU()));
  // Apple accessory guidance now requires a 6–18 second supervision timeout.
  // This is one request per connection; the central chooses the actual values.
  s->updateConnParams(c.getConnHandle(),24,48,0,600);
 }
 void onDisconnect(NimBLEServer*,NimBLEConnInfo& c,int reason) override {
  Serial.printf("[BLE] Phone disconnected handle=%u reason=%d network=%d interval_us=%u latency=%u timeout_ms=%u\n",
   unsigned(c.getConnHandle()),reason,int(networkLease.load()),unsigned(c.getConnInterval())*1250,
   unsigned(c.getConnLatency()),unsigned(c.getConnTimeout())*10);
  if(connection!=c.getConnHandle()) return;
  secure=false;connection=BLE_HS_CONN_HANDLE_NONE;passkeyUntil=0;admittedPairing=false;
  Guard g;++sessionEpoch;clearMailbox(); // queued but unexecuted work is canceled; Wi-Fi/OTA already started continues.
 }
 uint32_t onPassKeyDisplay() override {
  if(!windowOpen()) { disconnect();return esp_random()%1000000; }
  admittedPairing=true; // Lets this pairing replace a bond even if the window expires.
  uint32_t code=esp_random()%1000000;passkey=code;uint32_t end=millis()+30000;passkeyUntil=end?end:1;return code;
 }
 void onConfirmPassKey(NimBLEConnInfo& c,uint32_t) override { NimBLEDevice::injectConfirmPasskey(c,false); }
 void onAuthenticationComplete(NimBLEConnInfo& c) override {
  admittedPairing=false;
  if(!peerAuthorized(c)) {
   if(connection==c.getConnHandle()) secure=false;
   rejectPeer(c,"authentication");return;
  }
  if(!beginSession(c)) return;
  secure=true;passkeyUntil=0;windowUntil=0;hasBonds=true;
  recordBondUse(c);
  Serial.printf("[BLE] Phone authenticated handle=%u interval_us=%u latency=%u timeout_ms=%u mtu=%u\n",
   unsigned(c.getConnHandle()),unsigned(c.getConnInterval())*1250,unsigned(c.getConnLatency()),
   unsigned(c.getConnTimeout())*10,unsigned(c.getMTU()));
 }
 void onConnParamsUpdate(NimBLEConnInfo& c) override {
  Serial.printf("[BLE] Link parameters handle=%u interval_us=%u latency=%u timeout_ms=%u\n",
   unsigned(c.getConnHandle()),unsigned(c.getConnInterval())*1250,unsigned(c.getConnLatency()),
   unsigned(c.getConnTimeout())*10);
 }
 void onMTUChange(uint16_t mtu,NimBLEConnInfo& c) override {
  Serial.printf("[BLE] Link MTU handle=%u mtu=%u\n",unsigned(c.getConnHandle()),unsigned(mtu));
 }
} serverCallbacks;
class Characteristics:public NimBLECharacteristicCallbacks {
 void onWrite(NimBLECharacteristic* ch,NimBLEConnInfo& c) override {
  if(!allowed(c)) {rejectPeer(c,"write_security");return;}
  auto value=ch->getValue();ch->setValue(""); // do not retain credentials in GATT attribute
  Guard g;lastActivity=millis();
  const uint8_t* p=value.data();size_t n=value.size();
  if(n==scble::Header && p[0]==1 && p[1]==2) {
   if(scble::u16(p+2)==responseID && scble::u16(p+6)==responseLen && scble::u16(p+4)<=responseLen) responseOffset=scble::u16(p+4);
   return;
  }
  if(queued || working) {disconnect();return;}
  auto result=receiver.accept(p,n,millis());
  if(result==scble::Result::Invalid) { receiver.reset();disconnect();return; }
  if(result==scble::Result::Complete) queued=true;
 }
 void onRead(NimBLECharacteristic* ch,NimBLEConnInfo& c) override {
  if(!allowed(c)) {ch->setValue("");rejectPeer(c,"read_security");return;}
  Guard g;lastActivity=millis();
  uint8_t packet[scble::MaxPacket];
  size_t capacity=std::min<size_t>(scble::MaxPacket,c.getMTU()-3);
  size_t len=std::min<size_t>(capacity-scble::Header,responseLen-responseOffset);
  scble::header(packet,1,responseID,responseOffset,responseLen);
  memcpy(packet+scble::Header,response+responseOffset,len);ch->setValue(packet,len+scble::Header);
  if(responseLen && responseOffset+len==responseLen) responsePending=false;
 }
} characteristics;
void status(JsonObject o) {
 o["wifi"]=wifi_get_status();o["trial"]=wifi_trial_status_str();
 o["trial_detail"]=wifi_trial_detail();o["network_saved"]=config_has_wifi();o["configuration_saved"]=config_is_durable();
 o["internet_dns"]=int(netcheck_dns());o["provider_reachable"]=int(netcheck_data());
 o["data_received"]=http_has_ever_received();o["data_age_ms"]=http_time_since_last_reading();
 o["provider_fetching"]=http_is_fetching();o["provider_http"]=http_get_last_response_code();o["provider_failures"]=http_get_failure_count();
 o["free_heap"]=ESP.getFreeHeap();o["min_heap"]=ESP.getMinFreeHeap();
 o["largest_block"]=heap_caps_get_largest_free_block(MALLOC_CAP_8BIT);
 o["bonds"]=NimBLEDevice::getNumBonds();o["pairing_open"]=windowOpen();
 OtaStatusSnapshot s;ota_get_status(s);JsonObject ota=o["ota"].to<JsonObject>();
 ota["state"]=ota_state_name(s.state);ota["progress"]=s.progress;ota["current_version"]=s.current_version;
 ota["available_version"]=s.available_version;ota["error"]=s.last_error;ota["deferral"]=s.safety_reason;
 ota["pending_verification"]=s.pending_verification;
 // Read pending first: a false value guarantees the failure flag is final.
 bool pending=fleet_request_pending();
 ota["request_pending"]=pending;ota["request_failed"]=!pending && fleet_request_failed();
}
void execute(JsonDocument& in,JsonDocument& out) {
 out["v"]=1;out["id"]=workID;out["state"]="applied";
 const char* op=in["op"]|"";
 if(!in["v"].is<unsigned>() || !in["id"].is<unsigned>() || in["v"].as<int>()!=1 || in["id"].as<unsigned>()!=workID) { out["error"]="unsupported_protocol";return; }
 if(!strcmp(op,"hello")) {
  ConfigGuard guard;
  out["device_id"]=identity;out["boot_id"]=bootID;out["name"]=name;
  out["device_name"]=config_get().device_name;
  out["firmware"]=SUGARCLOCK_VERSION;out["hardware"]="ulanzi-tc001-esp32-4mb";
  out["ota_disconnect"]=true;out["max_message"]=scble::MaxMessage;out["max_packet"]=scble::MaxPacket;
  auto a=out["capabilities"].to<JsonArray>();
  for(auto cap:{"settings.patch","wifi.trial","wifi.enterprise.preserve","ota.signed_wifi","bonds.physical_reset","schema","network.pause","identify","alarm.test"}) a.add(cap);
 } else if(!strcmp(op,"settings.get")) {
  ConfigGuard guard;config_public(out["settings"].to<JsonObject>(),config_get());out["saved"]=config_is_durable();
 } else if(!strcmp(op,"schema.get")) {
  // Page to stay below the fixed message budget.
  JsonDocument all;config_schema(all.to<JsonArray>());int page=in["page"]|0;
  if(page<0 || page>10) { out["error"]="invalid_page";return; }
  auto fields=out["fields"].to<JsonArray>();for(size_t i=page*16;i<all.size() && i<size_t((page+1)*16);++i) fields.add(all[i]);
  out["more"]=(page+1)*16<int(all.size());
 } else if(!strcmp(op,"status.get")) status(out["status"].to<JsonObject>());
 else if(!strcmp(op,"settings.patch")) {
  if(ota_is_busy()) { out["error"]="busy";return; }
  ConfigGuard guard;AppConfig candidate=config_get();JsonObjectConst patch=in["patch"].as<JsonObjectConst>();
  for(JsonPairConst p:patch) if(!strncmp(p.key().c_str(),"wifi_",5)) { out["error"]="use_wifi_trial";return; }
  LibrePatients people=libre_get_patients();
  const char* error=config_patch(candidate,patch,false,people.get());if(error) { out["error"]="validation";out["field"]=error;return; }
  if(!settings_apply(candidate)) { out["error"]="persistence_failed";return; }
  // Refresh idle activity for the immediate settings.get readback without
  // resetting networkWaitingSince, preserving the 45-second starvation bound.
  lastActivity=millis();
  out["saved"]=true;
 } else if(!strcmp(op,"wifi.scan")) {
  if(ota_is_busy()) { out["error"]="busy";return; }
  if(!wifi_scan_in_progress() && !wifi_scan_start()) {out["error"]="scan_failed";return;}
  out["state"]="queued";
 } else if(!strcmp(op,"wifi.results")) {
  if(wifi_scan_failed()) {out["error"]="scan_failed";return;}
  out["scanning"]=wifi_scan_in_progress();auto a=out["networks"].to<JsonArray>();
  for(int i=0;i<wifi_scan_count();++i) { const auto* e=wifi_scan_get(i);auto n=a.add<JsonObject>();n["ssid"]=e->ssid;n["rssi"]=e->rssi;n["enterprise"]=e->enterprise;n["auth"]=e->enc; }
 } else if(!strcmp(op,"wifi.trial")) {
  if(ota_is_busy()) { out["error"]="busy";return; }
  WifiTrialParams p={};
  { ConfigGuard guard;AppConfig candidate=config_get();auto patch=in["patch"].as<JsonObjectConst>();
    for(JsonPairConst f:patch) if(strncmp(f.key().c_str(),"wifi_",5)) { out["error"]="validation";return; }
    const char* err=config_patch(candidate,patch);if(err) {out["error"]="validation";out["field"]=err;return;}
    if(!strlen(candidate.wifi_ssid) || strlen(candidate.wifi_ssid)>32 || (candidate.wifi_security==1 && (!strlen(candidate.wifi_identity) || (candidate.wifi_validate_ca && !config_ca_exists())))) { out["error"]="wifi_credentials_or_ca_required";return; }
    strncpy(p.ssid,candidate.wifi_ssid,sizeof(p.ssid)-1);p.security=candidate.wifi_security;p.eap_method=candidate.wifi_eap_method;
    strncpy(p.password,p.security?candidate.wifi_eap_password:candidate.wifi_password,sizeof(p.password)-1);
    strncpy(p.identity,candidate.wifi_identity,sizeof(p.identity)-1);strncpy(p.anon_identity,candidate.wifi_anon_identity,sizeof(p.anon_identity)-1);p.validate_ca=candidate.wifi_validate_ca;
  }
  if(!wifi_trial_start(p)) out["error"]="busy";else out["state"]="queued";
  memset(&p,0,sizeof(p));
 } else if(!strcmp(op,"ota.check") || !strcmp(op,"ota.install")) {
  OtaRequestResult r=!strcmp(op,"ota.check")?ota_request_check():ota_request_install(true);
  if(r==OTA_REQUEST_QUEUED) out["state"]="queued";
  else out["error"]=r==OTA_REQUEST_BUSY?"busy":r==OTA_REQUEST_UNSAFE?"deferred":r==OTA_REQUEST_NO_UPDATE?"no_update":"internal";
 } else if(!strcmp(op,"identify")) {
  ble_identify();
 } else if(!strcmp(op,"alarm.test")) {
  const AppConfig cfg=config_snapshot();
  long hz=in["hz"]|cfg.alarm_hz;
  if(hz<200 || hz>8000) hz=ALARM_DEFAULT_HZ;
  int rawStyle=in["style"]|cfg.alarm_style;
  AlarmStyle style=(rawStyle>=0 && rawStyle<ALARM_STYLE_COUNT)?(AlarmStyle)rawStyle:ALARM_STYLE_STEADY;
  buzzer_test_tone((uint16_t)hz,style==ALARM_STYLE_MIX?6000:3000,style);
 } else if(!strcmp(op,"alarm.stop")) {
  buzzer_test_stop();
 } else if(!strcmp(op,"bonds.reset")) { out["error"]="physical_action_required"; }
 else out["error"]="unsupported_operation";
}
bool hasStoredBondsInNvs() {
 nvs_handle_t handle=0;
 esp_err_t err=nvs_open("nimble_bond",NVS_READONLY,&handle);
 if(err==ESP_ERR_NVS_NOT_FOUND) return false;
 if(err!=ESP_OK) return true; // Fail open on unexpected NVS errors so bonded users keep BLE access.
 bool found=false;
 char key[16];
 for(unsigned i=1;i<=scble::MaxBonds;++i) {
  size_t len=0;
  snprintf(key,sizeof(key),"our_sec_%u",i);
  if(nvs_get_blob(handle,key,nullptr,&len)==ESP_OK && len>0) {found=true;break;}
 }
 nvs_close(handle);
 return found;
}
void clearBondOrder() {
 bondOrder=scble::BondOrder();
 DisplayFlashGuard display_guard;
 Preferences p;if(p.begin("scble_bonds",false)) {p.clear();p.end();}
}
void syncSleepIfBtIdle() {
 if(esp_bt_controller_get_status()==ESP_BT_CONTROLLER_STATUS_IDLE) wifi_sync_sleep(false);
}
bool ble_stop(bool toSuspended) {
 if(!enabled) return true;
 disconnect();NimBLEDevice::stopAdvertising();
 bool ok=NimBLEDevice::deinit(true);
 // deinit(true) deletes m_pServer/characteristics even if controller stop fails.
 server=nullptr;tx=nullptr;connection=BLE_HS_CONN_HANDLE_NONE;secure=false;admittedPairing=false;passkeyUntil=0;
 lastBondCheckMs=0;
 if(mutex) {Guard g;clearMailbox();}
 if(!ok) {
  enabled=NimBLEDevice::isInitialized();
  if(!enabled) { suspended=toSuspended;dormant=!toSuspended;syncSleepIfBtIdle(); }
  return !enabled;
 }
 enabled=false;suspended=toSuspended;dormant=!toSuspended;
 syncSleepIfBtIdle();
 return true;
}
bool ble_start() {
 if(enabled) return true;
 if(!wifi_sync_sleep(true)) {
  Serial.println("[BLE] Wi-Fi sleep sync failed; skipping BLE start");
  return false;
 }
 admittedPairing=false;
 auto failStart=[&](bool doDeinit) {
  if(doDeinit) NimBLEDevice::deinit(true);
  server=nullptr;tx=nullptr;enabled=false;
  syncSleepIfBtIdle();
  return false;
 };
 if(!NimBLEDevice::init(name)) {
  Serial.println("[BLE] Unavailable; normal clock operation continues");
  return failStart(false);
 }
 NimBLEDevice::setDeviceCallbacks(&deviceCallbacks);
 if(config_bond_reset_pending() && NimBLEDevice::deleteAllBonds()) {
  clearBondOrder();
  config_bond_reset_finished();
 }
 hasBonds=NimBLEDevice::getNumBonds()>0;
 uint32_t now=millis();lastBondCheckMs=now?now:1;
 NimBLEDevice::setSecurityAuth(true,true,true);ble_hs_cfg.sm_sc_only=1;
 NimBLEDevice::setSecurityInitKey(BLE_SM_PAIR_KEY_DIST_ENC|BLE_SM_PAIR_KEY_DIST_ID);
 NimBLEDevice::setSecurityRespKey(BLE_SM_PAIR_KEY_DIST_ENC|BLE_SM_PAIR_KEY_DIST_ID);
 NimBLEDevice::setSecurityIOCap(BLE_HS_IO_DISPLAY_ONLY);NimBLEDevice::setMTU(185);
 server=NimBLEDevice::createServer();if(!server) return failStart(true);
 server->setCallbacks(&serverCallbacks,false);server->advertiseOnDisconnect(false);
 auto* service=server->createService(scble::Service);
 if(!service) return failStart(true);
 auto* rx=service->createCharacteristic(scble::Request,NIMBLE_PROPERTY::WRITE|NIMBLE_PROPERTY::WRITE_ENC|NIMBLE_PROPERTY::WRITE_AUTHEN,scble::MaxPacket);
 tx=service->createCharacteristic(scble::Response,NIMBLE_PROPERTY::READ|NIMBLE_PROPERTY::READ_ENC|NIMBLE_PROPERTY::READ_AUTHEN,scble::MaxPacket);
 if(!service || !rx || !tx) return failStart(true);
 rx->setCallbacks(&characteristics);tx->setCallbacks(&characteristics);
 if(!server->start()) return failStart(true);
 auto* adv=NimBLEDevice::getAdvertising();
 if(!scble::configure_advertisement(*adv,scble::Service,name)) {
  Serial.println("[BLE] Advertisement unavailable; normal clock operation continues");
  return failStart(true);
 }
 Serial.printf("[BLE MEM] free=%u min=%u largest=%u\n",ESP.getFreeHeap(),ESP.getMinFreeHeap(),heap_caps_get_largest_free_block(MALLOC_CAP_8BIT));
 enabled=true;suspended=false;dormant=false;
 if(!config_has_wifi() && !hasBonds.load()) ble_pairing_window();
 adv->start();
 return true;
}
}
// Called by the patched NimBLE server (scripts/patch_nimble.py) before it would
// delete a bonded peer's keys for a new pairing. Only the owner's physical
// pairing window may replace a bond; otherwise the stack keeps it and ignores the request.
extern "C" bool sugarclock_repeat_pairing_allowed(uint16_t conn_handle) {
 if(windowOpen()) return true;
 Serial.printf("[BLE] Ignoring repeat pairing handle=%u reason=window_closed\n",unsigned(conn_handle));
 return false;
}
void ble_init() {
#if SUGARCLOCK_BLE_COEXIST_TEST
 heap_caps_register_failed_alloc_callback(allocationFailed);
 Serial.println("[BLE TEST] Coexistence enabled for ordinary network requests; OTA still suspends BLE");
#endif
 if(!mutex) {mutex=xSemaphoreCreateMutexStatic(&storage);bootID=esp_random();}
 snprintf(identity,sizeof(identity),"%012llX",ESP.getEfuseMac());scble::discovery_name(name,sizeof(name),identity);
 loadBondOrder();admittedPairing=false; // Before the NimBLE host task can call back.
 hasBonds=hasStoredBondsInNvs();
 switch(ble_boot_mode(config_has_wifi(),hasBonds.load(),config_bond_reset_pending(),wifi_is_connected())) {
  case BleBootMode::StandbyDormant:
   enabled=false;suspended=false;dormant=true;
   wifi_sync_sleep(false);
   Serial.println("[BLE] Standby (Wi-Fi configured, 0 bonds); hold middle button 3s to pair");
   return;
  case BleBootMode::WaitForWifi:
   enabled=false;suspended=true;dormant=false;
   wifi_sync_sleep(false);
   Serial.println("[BLE] Deferred start until Wi-Fi connects (bonded clock)");
   return;
  case BleBootMode::StartActive:
   if(ble_start() &&
      ble_active_action(config_has_wifi(),hasBonds.load(),wifi_is_connected(),false,windowOpen(),false,false,false)==BleActiveAction::EnterDormant) {
    ble_stop(false);
    Serial.println("[BLE] Standby (Wi-Fi configured, 0 bonds); hold middle button 3s to pair");
   }
   return;
 }
}
void ble_pairing_window() { if(enabled || suspended || dormant) { uint32_t end=millis()+120000; windowUntil=end?end:1; } }
bool ble_is_connected() { return connection!=BLE_HS_CONN_HANDLE_NONE; }
bool ble_is_active() { return enabled; }
bool ble_is_pairing_open() { return windowOpen(); }
void ble_identify() { uint32_t end=millis()+3000; identifyUntil=end?end:1; buzzer_beep(2,2400,100); }
void ble_suspend_for_ota() {
 ble_stop(true);
}
bool ble_acquire_network() {
 if(networkLease) return false;
 uint32_t now=millis();
 if(!networkWaitingSince) networkWaitingSince=now;
 bool transfer=false;
 if(mutex) {Guard g;transfer=queued || working || receiver.used || responsePending;}
 if(!ble_network_can_start(networkLease,ble_is_connected(),now-lastActivity,now-networkWaitingSince,!secure,transfer,now-connectedAt)) return false;
 networkLease=true;
 if(enabled && !SUGARCLOCK_BLE_COEXIST_TEST) {
  Serial.println("[BLE] Pausing for network TLS; reconnect after request");
  ble_suspend_for_ota();
  if(enabled) {networkLease=false;return false;}
 }
#if SUGARCLOCK_BLE_COEXIST_TEST
 Serial.printf("[BLE TEST] Network begin connected=%d free=%u largest=%u\n",int(ble_is_connected()),ESP.getFreeHeap(),heap_caps_get_largest_free_block(MALLOC_CAP_8BIT));
#endif
 networkWaitingSince=0;networkLease=true;return true;
}
void ble_release_network() {
#if SUGARCLOCK_BLE_COEXIST_TEST
 Serial.printf("[BLE TEST] Network end connected=%d free=%u largest=%u\n",int(ble_is_connected()),ESP.getFreeHeap(),heap_caps_get_largest_free_block(MALLOC_CAP_8BIT));
#endif
 uint32_t now=millis();networkReleasedAt=now?now:1;networkLease=false;
}
bool ble_network_is_busy() {return networkLease;}
bool ble_network_batch_window() {
 uint32_t released=networkReleasedAt.load();
 return suspended && !enabled && !networkLease && released!=0 && uint32_t(millis()-released)<1500;
}
void ble_loop() {
#if SUGARCLOCK_BLE_COEXIST_TEST
 uint32_t failures=failedAllocations.exchange(0);
 if(failures) Serial.printf("[BLE TEST] Allocation failures=%u last_size=%u caps=%u\n",failures,failedAllocationSize.load(),failedAllocationCaps.load());
#endif
 uint32_t now=millis();
 if(!enabled) {
  if(startRetryAt && int32_t(now-startRetryAt)>=0) startRetryAt=0;
  uint32_t released=networkReleasedAt.load();
  if(released && uint32_t(now-released)>=1500) {
   networkReleasedAt.compare_exchange_strong(released,0);
   released=0;
  }
  bool retryReady=(startRetryAt==0);
  bool batchReady=(!suspended || released==0);
  bool cooldownReady=retryReady && batchReady;
  switch(ble_inactive_action(suspended,dormant,config_has_wifi(),hasBonds.load(),wifi_is_connected(),windowOpen(),ota_is_busy(),networkLease.load(),cooldownReady)) {
   case BleInactiveAction::EnterDormant:
    suspended=false;dormant=true;startRetryAt=0;
    wifi_sync_sleep(false);
    Serial.println("[BLE] Standby (Wi-Fi configured, 0 bonds)");
    return;
   case BleInactiveAction::StartBle: {
    if(ble_start()) {
     startRetryAt=0;
     if(released) networkReleasedAt.compare_exchange_strong(released,0);
    } else {
     uint32_t retry=now+1500;startRetryAt=retry?retry:1;
    }
    break;
   }
   case BleInactiveAction::StayInactive:
    return;
  }
  if(!enabled) return;
 }
 if(lastBondCheckMs==0 || uint32_t(now-lastBondCheckMs)>=1000) {
  lastBondCheckMs=now?now:1;
  hasBonds=NimBLEDevice::getNumBonds()>0;
 }
 bool transfer=false;
 if(mutex) {Guard g;transfer=queued || working || receiver.used || responsePending;}
 switch(ble_active_action(config_has_wifi(),hasBonds.load(),wifi_is_connected(),ble_is_connected(),windowOpen(),admittedPairing.load(),transfer,networkLease.load())) {
  case BleActiveAction::EnterDormant:
   if(ble_stop(false)) { Serial.println("[BLE] Standby (Wi-Fi configured, 0 bonds)"); return; }
   break;
  case BleActiveAction::SuspendForWifi:
   if(ble_stop(true)) { Serial.println("[BLE] Suspended while Wi-Fi is disconnected"); return; }
   break;
  case BleActiveAction::StayActive:
   break;
 }
 // Keep pairing open continuously on unconfigured clocks until Wi-Fi or a phone bond is saved.
 if(!config_has_wifi() && !hasBonds.load() && !ble_is_connected() && !windowOpen()) ble_pairing_window();
 now=millis();
 if(ble_is_connected() && ((!secure && now-connectedAt>45000) || now-lastActivity>60000 || now-connectedAt>600000)) disconnect();
 if(!ble_is_connected()) {
  if(tx && tx->getValue().size()) tx->setValue("");
  if(!ota_is_busy() && !NimBLEDevice::getAdvertising()->isAdvertising()) NimBLEDevice::startAdvertising();
 }
 if(ota_is_busy()) NimBLEDevice::stopAdvertising();
 // Copy bounded work while locked, then release before configuration or network queues.
 { Guard g;if(!queued || working) return;working=true;queued=false;workID=receiver.id;workLen=receiver.total;workEpoch=sessionEpoch;
   memcpy(work,receiver.bytes,receiver.total+1);receiver.reset(); }
 uint8_t hash[32];mbedtls_sha256_ret(reinterpret_cast<const unsigned char*>(work),workLen,hash,0);
 { Guard g;if(workID<=lastID) { working=false;memset(work,0,sizeof(work));if(workID!=lastID || memcmp(hash,lastHash,32)!=0) disconnect();else responseOffset=0;return; } }
 JsonDocument in,out;
 auto err=deserializeJson(in,work,workLen,DeserializationOption::NestingLimit(6));
 if(err || memchr(work,0,workLen)) {out["v"]=1;out["id"]=workID;out["error"]="invalid_json";}
 else execute(in,out);
 if(!out["error"].isNull()) out["state"]="failed";
 { Guard g;if(workEpoch!=sessionEpoch) {working=false;memset(work,0,sizeof(work));return;}
   responseOffset=0;responseID=lastID=workID;memcpy(lastHash,hash,32);
   if(measureJson(out)>scble::MaxMessage) {out.clear();out["v"]=1;out["id"]=workID;out["state"]="failed";out["error"]="response_too_large";}
   responseLen=serializeJson(out,response,sizeof(response));responsePending=true;working=false;lastActivity=millis(); }
 memset(work,0,sizeof(work));
}
void ble_render() {
 if((!enabled && !suspended && !dormant) || ota_is_busy() || buzzer_is_active() || notify_is_urgent()) return;
 // Urgent lows still preempt pairing, while urgent highs allow pairing and passkey display.
 // Match the engine's freshness rules so a stale urgent low cannot hide pairing.
 if(engine_urgent_low_active()) return;
 static const uint16_t hexGlyphs[]={0x7B6F,0x2492,0x73E7,0x73CF,0x5BC9,0x79CF,0x79EF,0x7249,0x7BEF,0x7BCF,0x7BED,0x6BAE,0x7927,0x6B6E,0x79A7,0x79A4};
 auto drawHex6=[&](const char* s,uint16_t col) {
  for(int d=0;d<6 && s[d];++d) {
   int v=(s[d]>='0'&&s[d]<='9')?s[d]-'0':(s[d]>='A'&&s[d]<='F')?10+s[d]-'A':(s[d]>='a'&&s[d]<='f')?10+s[d]-'a':-1;
   if(v<0) continue;
   for(int y=0;y<5;++y) for(int x=0;x<3;++x)
    if(hexGlyphs[v] & (1 << (14-y*3-x))) display_draw_pixel(4+d*4+x,1+y,col);
  }
 };
 uint32_t now=millis();
 uint32_t until=passkeyUntil.load();
 if(until && int32_t(until-now)<=0) { passkeyUntil.compare_exchange_strong(until,0); until=0; }
 uint32_t idUntil=identifyUntil.load();
 if(idUntil && int32_t(idUntil-now)<=0) { identifyUntil.compare_exchange_strong(idUntil,0); idUntil=0; }
 if(enabled && until) {
  // Six 3x5 digits fit in 24 pixels; no scrolling or truncation of the pairing code.
  char code[7];snprintf(code,sizeof(code),"%06u",unsigned(passkey));display_clear();display_set_transition_level(255);
  drawHex6(code,display_color(0,220,220));
  display_show();
 } else if(idUntil) {
  display_clear();display_set_transition_level(255);
  display_draw_text("HI!",7,0,display_color(52,217,122));
  display_show();
 } else if(windowOpen() && !secure) {
  // When the Wi-Fi setup portal is also active, alternate the 6.5s BLE pairing
  // cycle (PAIR/WAIT + 6-char device suffix) with 6.5s of the underlying
  // STATE_SETUP_AP banner so both app onboarding and web setup stay visible.
  if(wifi_is_ap_mode() && (now % 13000) >= 6500) return;
  // Admission is steady, not a blinking overlay on top of the glucose frame.
  // Network memory leases temporarily pause the radio without ending admission.
  // Periodically show the 6-char device suffix so the clock matches its app name.
  display_clear();display_set_transition_level(255);
  if(enabled && identity[0] && (now % 6500) >= 4500) {
   drawHex6(identity,display_color(0,220,220));
  } else {
   display_draw_text(enabled ? "PAIR" : "WAIT",3,0,display_color(0,200,200));
  }
  display_show();
 }
}
