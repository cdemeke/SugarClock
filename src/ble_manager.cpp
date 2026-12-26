#include "ble_manager.h"
#include "ble_protocol.h"
#include "ble_discovery.h"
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
#include <esp_heap_caps.h>
#include <esp_system.h>
#include <atomic>
#include <mbedtls/sha256.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>
#include <nimble/porting/nimble/include/os/os_mbuf.h>
#include <esp_bt.h>

#ifndef SUGARCLOCK_BLE_COEXIST_TEST
#define SUGARCLOCK_BLE_COEXIST_TEST 0
#endif
#if SUGARCLOCK_BLE_COEXIST_TEST && SUGARCLOCK_TLS_TX_BYTES != 4096
#error "The coexistence experiment requires the reduced TLS send buffer"
#endif

// NimBLE's count of free controller send buffers. It returns to its starting
// value only after the phone's radio has acknowledged every packet sent to it.
extern "C" uint16_t ble_hs_hci_avail_pkts;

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
std::atomic<bool> secure{false},admittedPairing{false};
scble::BondOrder bondOrder; // NimBLE host task only, after ble_init loads it.
bool enabled=false,queued=false,working=false,suspended=false,responsePending=false;
std::atomic<bool> networkLease{false};
std::atomic<uint32_t> networkReleasedAt{0};
uint32_t networkWaitingSince=0;
// Reply notifications. Guarded by mutex except the lock-free idle check.
constexpr int NotifyReserve=6; // NimBLE buffers left free for ATT and pairing traffic.
constexpr uint32_t NotifyBudgetMs=2; // Longest one loop pass keeps starting sends.
constexpr uint32_t DeliveryWaitMs=2000; // Longer than the phone waits before it reads instead.
std::atomic<bool> streaming{false};
bool subscribed=false,pulled=false;
uint16_t streamOffset=0,sendBuffers=0;
ble_store_write_fn* storeWrite=nullptr;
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
bool windowOpen() { uint32_t end=windowUntil;return end && int32_t(end-millis())>0; }
bool peerAuthorized(NimBLEConnInfo& c) {
 return scble::authorized(c.isEncrypted(),c.isAuthenticated(),c.isBonded(),ble_hs_cfg.sm_sc_only) && c.getSecKeySize()==16;
}
bool allowed(NimBLEConnInfo& c) {
 return secure && connection==c.getConnHandle() && peerAuthorized(c);
}
void disconnect() { uint16_t c=connection;if(server && c!=BLE_HS_CONN_HANDLE_NONE) server->disconnect(c); }
void clearMailbox() { receiver.reset();memset(response,0,sizeof(response));responseID=responseLen=responseOffset=lastID=0;queued=false;responsePending=subscribed=streaming=pulled=false;streamOffset=0; }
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
  uint32_t code=esp_random()%1000000;passkey=code;passkeyUntil=millis()+30000;return code;
 }
 void onConfirmPassKey(NimBLEConnInfo& c,uint32_t) override { NimBLEDevice::injectConfirmPasskey(c,false); }
 void onAuthenticationComplete(NimBLEConnInfo& c) override {
  admittedPairing=false;
  if(!peerAuthorized(c)) {
   if(connection==c.getConnHandle()) secure=false;
   rejectPeer(c,"authentication");return;
  }
  if(!beginSession(c)) return;
  secure=true;passkeyUntil=0;windowUntil=0;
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
   if(scble::u16(p+2)==responseID && scble::u16(p+6)==responseLen && scble::u16(p+4)<=responseLen) {
    // The phone is reading instead, so stop pushing and protect the rest of the reply.
    streaming=false;pulled=true;responseOffset=scble::u16(p+4);
    responsePending=responsePending || responseOffset<responseLen;
   }
   return;
  }
  if(queued || working) {disconnect();return;}
  auto result=receiver.accept(p,n,millis());
  if(result==scble::Result::Invalid) { receiver.reset();disconnect();return; }
  if(result==scble::Result::Complete) {queued=true;streaming=pulled=false;}
 }
 void onRead(NimBLECharacteristic* ch,NimBLEConnInfo& c) override {
  if(!allowed(c)) {ch->setValue("");rejectPeer(c,"read_security");return;}
  Guard g;lastActivity=millis();streaming=false;pulled=true;
  uint8_t packet[scble::MaxPacket];
  size_t capacity=std::min<size_t>(scble::MaxPacket,c.getMTU()-3);
  size_t len=std::min<size_t>(capacity-scble::Header,responseLen-responseOffset);
  scble::header(packet,1,responseID,responseOffset,responseLen);
  memcpy(packet+scble::Header,response+responseOffset,len);ch->setValue(packet,len+scble::Header);
  if(responseLen && responseOffset+len==responseLen) responsePending=false;
 }
 void onSubscribe(NimBLECharacteristic*,NimBLEConnInfo& c,uint16_t value) override {
  // Also runs when NimBLE restores a bonded phone's subscription, after encryption.
  if(!allowed(c)) {rejectPeer(c,"subscribe_security");return;}
  Guard g;subscribed=value&1;if(!subscribed) streaming=false;
 }
} characteristics;
// Main loop task only. NimBLE's host task runs the callbacks above and may take
// the mailbox lock in them, so each piece is copied under the lock and sent
// outside it. Advertising restarts only on this task, so no other phone can take
// over the connection handle between the security check and the send.
void pushReply() {
 if(!streaming) return;
 const uint32_t started=millis();
 do {
  const uint16_t handle=connection;
  // Ask the driver first: with no room, a send could hold this task for 2 seconds.
  const int mtu=esp_vhci_host_check_send_available() ? server->getPeerMTU(handle) : 0;
  const size_t capacity=std::min<size_t>(scble::MaxPacket,std::max(mtu-3,0));
  uint8_t packet[scble::MaxPacket];size_t len=0;uint32_t epoch;uint16_t id,offset;
  { Guard g;if(!streaming || !subscribed) return;
    epoch=sessionEpoch;id=responseID;offset=streamOffset;
    if(offset==responseLen) {
     // Handed to the stack is not delivered: keep the network from pausing
     // Bluetooth until the phone has acknowledged every piece. Stop waiting if
     // that count never recovers, or it would hold back glucose requests.
     if(ble_hs_hci_avail_pkts>=sendBuffers) {streaming=responsePending=false;lastActivity=millis();}
     else if(millis()-lastActivity>=DeliveryWaitMs) streaming=responsePending=false;
     return;
    }
    if(capacity<=scble::Header) return;
    len=std::min<size_t>(capacity-scble::Header,responseLen-offset);
    scble::header(packet,1,id,offset,responseLen);memcpy(packet+scble::Header,response+offset,len); }
  if(os_msys_num_free()<NotifyReserve) return; // Resume on a later pass.
  NimBLEConnInfo peer=server->getPeerInfoByHandle(handle);
  if(epoch!=sessionEpoch) return;
  if(!allowed(peer)) {
   {Guard g;if(epoch==sessionEpoch) streaming=false;}
   if(connection==handle) rejectPeer(peer,"notify_security");
   return;
  }
  if(!tx->notify(packet,len+scble::Header,handle)) return;
  { Guard g;if(epoch!=sessionEpoch || !streaming || id!=responseID || offset!=streamOffset) return;
    streamOffset+=len;lastActivity=millis(); }
 } while(millis()-started<NotifyBudgetMs);
}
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
  for(auto cap:{"settings.patch","wifi.trial","wifi.enterprise.preserve","ota.signed_wifi","bonds.physical_reset","schema","network.pause","identify","alarm.test","response.stream"}) a.add(cap);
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
 if(!NimBLEDevice::init(name)) { Serial.println("[BLE] Unavailable; normal clock operation continues");return; }
 sendBuffers=ble_hs_hci_avail_pkts; // Host is synchronized and no phone can be connected yet.
 NimBLEDevice::setDeviceCallbacks(&deviceCallbacks);
 // init() reinstalls NimBLE's own writer each time. Keep its flash writes (bonds
 // and subscriptions) out of LED transfers, like every other flash write.
 storeWrite=ble_hs_cfg.store_write_cb;
 ble_hs_cfg.store_write_cb=[](int type,const ble_store_value* value) {DisplayFlashGuard guard;return storeWrite(type,value);};
 if(config_bond_reset_pending() && NimBLEDevice::deleteAllBonds()) config_bond_reset_finished();
 NimBLEDevice::setSecurityAuth(true,true,true);ble_hs_cfg.sm_sc_only=1;
 NimBLEDevice::setSecurityInitKey(BLE_SM_PAIR_KEY_DIST_ENC|BLE_SM_PAIR_KEY_DIST_ID);
 NimBLEDevice::setSecurityRespKey(BLE_SM_PAIR_KEY_DIST_ENC|BLE_SM_PAIR_KEY_DIST_ID);
 NimBLEDevice::setSecurityIOCap(BLE_HS_IO_DISPLAY_ONLY);NimBLEDevice::setMTU(185);
 server=NimBLEDevice::createServer();if(!server) { NimBLEDevice::deinit(true);return; }
 server->setCallbacks(&serverCallbacks,false);server->advertiseOnDisconnect(false);
 auto* service=server->createService(scble::Service);
 if(!service) { NimBLEDevice::deinit(true);server=nullptr;return; }
 auto* rx=service->createCharacteristic(scble::Request,NIMBLE_PROPERTY::WRITE|NIMBLE_PROPERTY::WRITE_ENC|NIMBLE_PROPERTY::WRITE_AUTHEN,scble::MaxPacket);
 tx=service->createCharacteristic(scble::Response,NIMBLE_PROPERTY::NOTIFY|NIMBLE_PROPERTY::READ|NIMBLE_PROPERTY::READ_ENC|NIMBLE_PROPERTY::READ_AUTHEN,scble::MaxPacket);
 if(!service || !rx || !tx) { NimBLEDevice::deinit(true);server=nullptr;return; }
 rx->setCallbacks(&characteristics);tx->setCallbacks(&characteristics);if(!server->start()) {NimBLEDevice::deinit(true);server=nullptr;return;}
 auto* adv=NimBLEDevice::getAdvertising();
 if(!scble::configure_advertisement(*adv,scble::Service,name)) {
  Serial.println("[BLE] Advertisement unavailable; normal clock operation continues");
  NimBLEDevice::deinit(true);server=nullptr;tx=nullptr;return;
 }
 Serial.printf("[BLE MEM] free=%u min=%u largest=%u\n",ESP.getFreeHeap(),ESP.getMinFreeHeap(),heap_caps_get_largest_free_block(MALLOC_CAP_8BIT));
 enabled=true;if(!config_has_wifi() && NimBLEDevice::getNumBonds()==0) ble_pairing_window();adv->start();
}
void ble_pairing_window() { if(enabled || suspended) windowUntil=millis()+120000; }
bool ble_is_connected() { return connection!=BLE_HS_CONN_HANDLE_NONE; }
void ble_identify() { identifyUntil=millis()+3000; buzzer_beep(2,2400,100); }
void ble_suspend_for_ota() {
 if(!enabled) return;
 disconnect();NimBLEDevice::stopAdvertising();
 if(NimBLEDevice::deinit(true)) {enabled=false;suspended=true;server=nullptr;tx=nullptr;connection=BLE_HS_CONN_HANDLE_NONE;secure=false;Guard g;++sessionEpoch;clearMailbox();}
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
 networkReleasedAt=millis();networkLease=false;
}
bool ble_network_is_busy() {return networkLease;}
bool ble_network_batch_window() {
 return suspended && !enabled && !networkLease && millis()-networkReleasedAt<1500;
}
void ble_loop() {
#if SUGARCLOCK_BLE_COEXIST_TEST
 uint32_t failures=failedAllocations.exchange(0);
 if(failures) Serial.printf("[BLE TEST] Allocation failures=%u last_size=%u caps=%u\n",failures,failedAllocationSize.load(),failedAllocationCaps.load());
#endif
 if(suspended && !ota_is_busy() && !networkLease && millis()-networkReleasedAt>=1500) {ble_init();if(enabled) suspended=false;else networkReleasedAt=millis();}
 if(!enabled) return;
 // Keep pairing open continuously on unconfigured clocks until Wi-Fi or a phone bond is saved.
 if(!config_has_wifi() && NimBLEDevice::getNumBonds()==0 && !ble_is_connected() && !windowOpen()) ble_pairing_window();
 uint32_t now=millis();
 if(ble_is_connected() && ((!secure && now-connectedAt>45000) || now-lastActivity>60000 || now-connectedAt>600000)) disconnect();
 if(!ble_is_connected()) {
  if(tx && tx->getValue().size()) tx->setValue("");
  if(!ota_is_busy() && !NimBLEDevice::getAdvertising()->isAdvertising()) NimBLEDevice::startAdvertising();
 }
 if(ota_is_busy()) NimBLEDevice::stopAdvertising();
 pushReply();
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
   responseLen=serializeJson(out,response,sizeof(response));responsePending=true;working=false;lastActivity=millis();
   streamOffset=0;streaming=subscribed && !pulled && (in["stream"]|false); }
 memset(work,0,sizeof(work));
 pushReply();
}
void ble_render() {
 if((!enabled && !suspended) || ota_is_busy() || buzzer_is_active() || notify_is_urgent()) return;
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
 uint32_t until=passkeyUntil;
 if(enabled && until && int32_t(until-millis())>0) {
  // Six 3x5 digits fit in 24 pixels; no scrolling or truncation of the pairing code.
  char code[7];snprintf(code,sizeof(code),"%06u",unsigned(passkey));display_clear();display_set_transition_level(255);
  drawHex6(code,display_color(0,220,220));
  display_show();
 } else if(identifyUntil && int32_t(identifyUntil-millis())>0) {
  display_clear();display_set_transition_level(255);
  display_draw_text("HI!",7,0,display_color(52,217,122));
  display_show();
 } else if(windowOpen() && !secure) {
  // Admission is steady, not a blinking overlay on top of the glucose frame.
  // Network memory leases temporarily pause the radio without ending admission.
  // Periodically show the 6-char device suffix so the clock matches its app name.
  display_clear();display_set_transition_level(255);
  if(enabled && identity[0] && (millis() % 6500) >= 4500) {
   drawHex6(identity,display_color(0,220,220));
  } else {
   display_draw_text(enabled ? "PAIR" : "WAIT",3,0,display_color(0,200,200));
  }
  display_show();
 }
}
