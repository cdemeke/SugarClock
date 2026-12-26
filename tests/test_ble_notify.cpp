// The complete, real firmware Bluetooth manager runs against a fake radio, so
// these checks cover its callbacks, main-loop sends and network pause together.
#include <cassert>
#include <functional>
// Use the real flash guard, which host builds otherwise compile away.
#define ARDUINO_ARCH_ESP32
#include "../include/display.h"
#undef ARDUINO_ARCH_ESP32
#include "../src/ble_manager.cpp"

Logger Serial;EspClass ESP;HostConfig ble_hs_cfg;
int mailboxLocks=0;
uint32_t now=1000;
uint32_t millis() {return now;}
void xSemaphoreTake(SemaphoreHandle_t,uint32_t) {assert(!mailboxLocks);++mailboxLocks;}
void xSemaphoreGive(SemaphoreHandle_t) {--mailboxLocks;assert(!mailboxLocks);}
uint16_t ble_hs_hci_avail_pkts=10;
int freeBuffers=12;
int os_msys_num_free() {return freeBuffers;}
bool driverReady=true;
bool esp_vhci_host_check_send_available() {return driverReady;}
int unpaired=0,flashWrites=0,flashGuards=0,guardDepth=0;
void display_flash_lock() {++flashGuards;++guardDepth;}
void display_flash_unlock() {--guardDepth;}
int ble_gap_unpair(const ble_addr_t*) {++unpaired;return 0;}
// Every init reinstalls NimBLE's store functions and resets its buffer count.
bool NimBLEDevice::init(const char*) {
 ble_hs_cfg.store_write_cb=[](int,const ble_store_value*) {assert(guardDepth==1);++flashWrites;return 7;};
 ble_hs_hci_avail_pkts=10;return true;
}

NimBLEServer fakeServer;NimBLEService fakeService;NimBLEAdvertising fakeAdvertising;
NimBLECharacteristic attributes[2];int created=0;
struct Sent {uint16_t handle;std::vector<uint8_t> bytes;};
std::vector<Sent> sent;
int attempts=0,roomFor=1000;
NimBLEConnInfo peer;bool linked=false;
std::function<void()> beforeCheck,duringSend;
NimBLECharacteristic* NimBLEService::createCharacteristic(const char*,int properties,int) {
 auto* c=&attributes[created++ & 1];*c=NimBLECharacteristic();c->properties=properties;return c;
}
NimBLEService* NimBLEServer::createService(const char*) {created=0;return &fakeService;}
NimBLEServer* NimBLEDevice::createServer() {return &fakeServer;}
NimBLEAdvertising* NimBLEDevice::getAdvertising() {return &fakeAdvertising;}
uint16_t NimBLEServer::getPeerMTU(uint16_t handle) {return linked && handle==peer.handle ? peer.mtu : 0;}
NimBLEConnInfo NimBLEServer::getPeerInfoByHandle(uint16_t handle) {
 assert(!mailboxLocks);
 if(beforeCheck) {auto event=beforeCheck;beforeCheck=nullptr;event();}
 return linked && handle==peer.handle ? peer : NimBLEConnInfo();
}
bool NimBLECharacteristic::notify(const uint8_t* p,size_t n,uint16_t handle) {
 assert(this==&attributes[1]);
 assert(driverReady); // Otherwise the real send may hold the main loop.
 assert(!mailboxLocks); // A host-task callback may need the lock during a send.
 ++attempts;
 if(!linked || handle!=peer.handle || !roomFor) return false;
 // Nothing private may leave unless every protection holds at this moment.
 assert(peer.encrypted && peer.authenticated && peer.bonded && peer.keySize==16 && ble_hs_cfg.sm_sc_only);
 assert(n>scble::Header && n<=scble::MaxPacket && n<=size_t(peer.mtu-3));
 --roomFor;sent.push_back({handle,std::vector<uint8_t>(p,p+n)});
 if(duringSend) {auto event=duringSend;duringSend=nullptr;event();}
 return true;
}

AppConfig config;int saves=0;bool bondResetPending=false;
void config_lock() {}
void config_unlock() {}
AppConfig& config_get() {return config;}
AppConfig config_snapshot() {return config;}
bool config_has_wifi() {return true;}
bool config_is_durable() {return true;}
bool config_ca_exists() {return false;}
bool config_bond_reset_pending() {return bondResetPending;}
void config_bond_reset_finished() {bondResetPending=false;}
bool settings_apply(const AppConfig& c) {config=c;++saves;return true;}
const char* wifi_get_status() {return "CONNECTED";}
bool wifi_scan_start() {return true;}
bool wifi_scan_in_progress() {return false;}
bool wifi_scan_failed() {return false;}
int wifi_scan_count() {return 24;}
const WifiScanEntry* wifi_scan_get(int i) {
 static WifiScanEntry entry;const std::string name="Neighbour-network-number-"+std::to_string(i);
 memset(entry.ssid,0,sizeof(entry.ssid));memcpy(entry.ssid,name.data(),std::min(name.size(),sizeof(entry.ssid)-1));
 entry.rssi=-50-i;return &entry;
}
bool wifi_trial_start(const WifiTrialParams&) {return true;}
const char* wifi_trial_status_str() {return "idle";}
const char* wifi_trial_detail() {return "";}
void ota_get_status(OtaStatusSnapshot& s) {memset(&s,0,sizeof(s));}
bool ota_is_busy() {return false;}
const char* ota_state_name(OtaState) {return "idle";}
OtaRequestResult ota_request_check() {return OTA_REQUEST_BUSY;}
OtaRequestResult ota_request_install(bool) {return OTA_REQUEST_BUSY;}
bool fleet_request_pending() {return false;}
bool fleet_request_failed() {return false;}
bool http_has_ever_received() {return true;}
unsigned long http_time_since_last_reading() {return 1000;}
bool http_is_fetching() {return false;}
int http_get_last_response_code() {return 200;}
int http_get_failure_count() {return 0;}
NetCheckResult netcheck_dns() {return NC_OK;}
NetCheckResult netcheck_data() {return NC_OK;}
LibrePatients libre_get_patients() {return nullptr;}
void buzzer_beep(int,int,int) {}
void buzzer_test_tone(uint16_t,uint32_t,AlarmStyle) {}
void buzzer_test_stop() {}
bool buzzer_is_active() {return false;}
bool notify_is_urgent() {return false;}
bool engine_urgent_low_active() {return false;}
void display_clear() {}
void display_show() {}
void display_set_transition_level(uint8_t) {}
void display_draw_pixel(int,int,uint16_t) {}
void display_draw_text(const char*,int,int,uint16_t) {}
uint16_t display_color(uint8_t,uint8_t,uint8_t) {return 0;}

NimBLECharacteristicCallbacks& gatt() {return *attributes[1].callbacks;}
void loops(int n=1) {while(n--) {now+=10;ble_loop();}}
void hangUp() {
 linked=false;auto gone=peer;gone.encrypted=gone.authenticated=gone.bonded=false;
 fakeServer.callbacks->onDisconnect(&fakeServer,gone,19);
}
// NimBLE keeps a bonded phone's subscription and restores it after encryption.
void dial(uint16_t mtu=185,bool encrypt=true,bool restoreSubscription=true) {
 sent.clear();attempts=0;roomFor=1000;freeBuffers=12;ble_hs_hci_avail_pkts=10;fakeServer.disconnected.clear();
 beforeCheck=duringSend=nullptr;
 peer=NimBLEConnInfo();peer.handle=0;peer.mtu=mtu;linked=true;
 fakeServer.callbacks->onConnect(&fakeServer,peer);
 if(!encrypt) return;
 peer.encrypted=peer.authenticated=peer.bonded=true;peer.keySize=16;
 fakeServer.callbacks->onAuthenticationComplete(peer);
 if(restoreSubscription) gatt().onSubscribe(&attributes[1],peer,1);
}
void put(const std::vector<uint8_t>& packet) {
 attributes[0].setValue(packet.data(),packet.size());attributes[0].callbacks->onWrite(&attributes[0],peer);
}
void ask(uint16_t id,std::string fields) {
 std::string json="{\"v\":1,\"id\":"+std::to_string(id)+","+fields+"}";
 const size_t room=std::min<size_t>(180,peer.mtu-3)-8;
 for(size_t at=0;at<json.size();at+=room) {
  size_t n=std::min(room,json.size()-at);std::vector<uint8_t> packet(8+n);
  scble::header(packet.data(),0,id,at,json.size());memcpy(packet.data()+8,json.data()+at,n);put(packet);
 }
}
void acknowledge(uint16_t id,uint16_t offset,uint16_t total) {
 std::vector<uint8_t> packet(8);scble::header(packet.data(),2,id,offset,total);put(packet);
}
std::vector<uint8_t> get() {gatt().onRead(&attributes[1],peer);return attributes[1].value.bytes;}
std::string readRest(uint16_t id,size_t from=0) {
 std::string out;
 while(true) {
  auto packet=get();assert(scble::u16(&packet[2])==id && scble::u16(&packet[4])==from);
  out.append(packet.begin()+8,packet.end());from+=packet.size()-8;
  uint16_t total=scble::u16(&packet[6]);if(from==total) return out;
  acknowledge(id,from,total);
 }
}
std::string joined(uint16_t id) {
 std::string out;
 for(auto& piece:sent) {
  assert(piece.handle==peer.handle && piece.bytes[0]==1 && piece.bytes[1]==1);
  assert(scble::u16(&piece.bytes[2])==id && scble::u16(&piece.bytes[4])==out.size());
  out.append(piece.bytes.begin()+8,piece.bytes.end());
 }
 return out;
}
const std::string Settings="\"op\":\"settings.get\",\"stream\":true";
void slowSend() {++now;duringSend=slowSend;}
// Leaves a settings reply part-way through, with `pieces` already sent.
void startReply(uint16_t id=1,int pieces=2) {
 roomFor=pieces;ask(id,Settings);loops();
 assert(int(sent.size())==pieces && streaming && responsePending);
}
bool canPause(uint32_t idle) {
 // Mirrors a due glucose request arriving long after the connection began.
 now+=idle;connectedAt=now-20000;networkWaitingSince=0;
 bool ok=ble_acquire_network();networkLease=false;return ok;
}
void resume() {networkReleasedAt=now-1500;loops();assert(enabled);}

int main() {
 memset(&config,0,sizeof(config));config.brightness=40;
 config.thresh_urgent_low=55;config.thresh_low=70;config.thresh_high=180;config.thresh_urgent_high=250;
 config.alert_low=70;config.alert_high=250;ble_init();
 assert(attributes[1].properties & NIMBLE_PROPERTY::NOTIFY);
 // Subscription security is derived from these (see test_ble_notify.py).
 assert((attributes[1].properties & NIMBLE_PROPERTY::READ_ENC) && (attributes[1].properties & NIMBLE_PROPERTY::READ_AUTHEN));

 // Pushed and read replies are byte-identical at large and minimum packet sizes.
 size_t largest=0;
 for(uint16_t mtu:{23,64,185,517}) for(const char* op:{"hello","settings.get","schema.get","wifi.results"}) {
  dial(mtu);ask(1,std::string("\"op\":\"")+op+"\",\"stream\":true");loops(400);
  std::string pushed=joined(1);assert(pushed.size()>200 && !streaming && !responsePending);
  assert(sent.size()==(pushed.size()+std::min(180,mtu-3)-9)/(std::min(180,mtu-3)-8));
  assert(readRest(1)==pushed);largest=std::max(largest,pushed.size());hangUp();
 }
 assert(largest>1500 && largest<=scble::MaxMessage);

 // Old app: never asks, so nothing is pushed and the read path is unchanged.
 dial();ask(1,"\"op\":\"settings.get\"");loops(5);assert(!attempts && !streaming);
 assert(readRest(1).find("\"settings\"")!=std::string::npos);assert(!attempts && !responsePending);hangUp();
 // Asking without a subscription, or after ending one, pushes nothing.
 dial(185,true,false);ask(1,Settings);loops(5);assert(!attempts);readRest(1);hangUp();
 dial();startReply();gatt().onSubscribe(&attributes[1],peer,0);roomFor=99;loops(5);
 assert(sent.size()==2 && responsePending);readRest(1);hangUp();

 // Every protection is rechecked on the live link before each piece, even
 // though the session flag still says it is secure.
 for(int missing=0;missing<5;++missing) {
  dial();startReply();attempts=0;roomFor=99;
  if(missing==0) peer.encrypted=false;
  if(missing==1) peer.authenticated=false;
  if(missing==2) peer.bonded=false;
  if(missing==3) peer.keySize=15;
  if(missing==4) ble_hs_cfg.sm_sc_only=0;
  assert(secure);loops(5);
  assert(!attempts && !streaming && fakeServer.disconnected==std::vector<uint16_t>({peer.handle}));
  ble_hs_cfg.sm_sc_only=1;hangUp();
 }
 // The same five apply to subscribing, including a restored subscription.
 for(int missing=0;missing<5;++missing) {
  dial(185,true,false);auto weak=peer;
  if(missing==0) weak.encrypted=false;
  if(missing==1) weak.authenticated=false;
  if(missing==2) weak.bonded=false;
  if(missing==3) weak.keySize=15;
  if(missing==4) ble_hs_cfg.sm_sc_only=0;
  gatt().onSubscribe(&attributes[1],weak,1);
  assert(!subscribed && fakeServer.disconnected==std::vector<uint16_t>({peer.handle}));
  ble_hs_cfg.sm_sc_only=1;hangUp();
 }
 // A different handle cannot subscribe on behalf of the session.
 dial(185,true,false);{auto other=peer;other.handle=7;gatt().onSubscribe(&attributes[1],other,1);}
 assert(!subscribed);hangUp();

 // A reconnecting phone reuses the handle. Nothing is sent before encryption,
 // and nothing from the old session is ever sent after it.
 dial();startReply();hangUp();
 assert(!streaming && !subscribed && !responseLen && !responsePending);
 dial(185,false);loops(20);assert(!attempts && !subscribed);
 peer.encrypted=peer.authenticated=peer.bonded=true;peer.keySize=16;
 fakeServer.callbacks->onAuthenticationComplete(peer);gatt().onSubscribe(&attributes[1],peer,1);
 loops(20);assert(!attempts);
 ask(1,Settings);loops(5);assert(joined(1).find("\"settings\"")!=std::string::npos);hangUp();

 // The link drops between copying a piece and checking the link.
 dial();startReply();attempts=0;roomFor=99;beforeCheck=hangUp;loops(5);assert(!attempts);
 // It drops and an authorized session takes the same handle before the check.
 dial();startReply();attempts=0;roomFor=99;beforeCheck=[] {hangUp();dial();};loops(5);
 assert(!attempts && !streaming && subscribed);hangUp();
 // It drops while the stack holds the piece: the new session keeps its own state.
 dial();startReply();roomFor=99;duringSend=[] {hangUp();dial();sent.clear();};loops(5);
 assert(sent.empty() && !streaming && !streamOffset && !responsePending);hangUp();

 // Full buffers cost one attempt per pass, then sending resumes without a gap.
 dial();startReply();attempts=0;loops(50);assert(attempts==50 && sent.size()==2);
 freeBuffers=NotifyReserve-1;attempts=0;roomFor=99;loops(50);assert(!attempts);
 freeBuffers=12;loops(20);assert(joined(1)==readRest(1));hangUp();
 // A driver without room is never asked to send; the app reads as before.
 dial();startReply();attempts=0;roomFor=99;driverReady=false;loops(200);assert(!attempts);
 readRest(1);assert(!responsePending);driverReady=true;loops(5);assert(!attempts);hangUp();
 // A pass stops starting sends once its time is spent.
 dial(23);roomFor=0;ask(1,"\"op\":\"wifi.results\",\"stream\":true");loops();roomFor=1000;
 {size_t before=sent.size();duringSend=slowSend;now+=10;ble_loop();assert(sent.size()-before==NotifyBudgetMs);}
 duringSend=nullptr;hangUp();

 // The app falls back mid-reply: pushing stops, reading continues from the
 // piece it needs, and the command runs exactly once.
 saves=0;dial();roomFor=0;ask(1,"\"op\":\"settings.patch\",\"stream\":true,\"patch\":{\"brightness\":77}");loops();
 assert(saves==1 && config.brightness==77 && streaming);
 assert(readRest(1).find("\"saved\":true")!=std::string::npos);
 roomFor=99;loops(5);assert(sent.empty() && saves==1 && !streaming);
 roomFor=2;ask(2,Settings);loops();
 {uint16_t total=scble::u16(&sent[0].bytes[6]);acknowledge(2,172,total);roomFor=99;loops(5);
  assert(sent.size()==2 && !streaming && responsePending);
  std::string rest=readRest(2,172);assert(rest.size()==total-172u && !responsePending);}
 // Reading before the reply exists also chooses reading for that request only.
 sent.clear();ask(3,Settings);get();loops(5);assert(sent.empty());readRest(3);
 ask(4,Settings);loops(5);assert(joined(4)==readRest(4));hangUp();

 // Bluetooth may not pause for the network while pieces are unsent, or sent
 // but not yet acknowledged by the phone; then the usual quiet period applies.
 dial();startReply();assert(!canPause(5000));
 roomFor=99;ble_hs_hci_avail_pkts=4;loops(20);assert(joined(1).size()==responseLen);
 assert(!canPause(5000) && responsePending);
 ble_hs_hci_avail_pkts=10;loops();assert(!responsePending && !canPause(1000));
 assert(canPause(600));assert(suspended && !streaming && !subscribed && !responseLen);
 linked=false;resume();
 // If the count of acknowledged packets never recovers, a due glucose request
 // still waits only briefly. A lost piece is read again well before that.
 dial();ble_hs_hci_avail_pkts=4;ask(1,Settings);loops(5);
 {assert(joined(1).size()==responseLen && responsePending);
  connectedAt=now-20000;networkWaitingSince=0;const uint32_t last=lastActivity;
  while(!ble_acquire_network()) loops();
  printf("BLE notifications: longest wait after an unacknowledged reply %u ms\n",unsigned(now-last));
  assert(now-last>1500 && now-last<=DeliveryWaitMs+10);networkLease=false;}
 linked=false;resume();
 // Falling back within that time protects the reply again until it is read.
 dial();ble_hs_hci_avail_pkts=4;ask(1,Settings);loops(5);now+=1000;loops();assert(responsePending);
 get();now+=1000;loops(100);assert(responsePending && !streaming);readRest(1,0);assert(!responsePending);hangUp();
 // A phone that stops acknowledging cannot postpone a reading past the old limit.
 dial();startReply();ble_hs_hci_avail_pkts=4;assert(!canPause(1500));
 networkWaitingSince=now-45000;assert(ble_acquire_network());networkLease=false;linked=false;resume();
 // Falling back after the last piece protects the remaining reads again.
 dial();ask(1,Settings);loops(20);assert(!responsePending);acknowledge(1,172,responseLen);
 assert(responsePending && !canPause(5000));readRest(1,172);assert(!responsePending);hangUp();

 // Losing security or the link with a reply waiting, or a request not yet run,
 // leaves nothing for the next session on the same handle.
 for(int lost=0;lost<3;++lost) {
  dial();saves=0;
  if(lost==2) ask(1,"\"op\":\"settings.patch\",\"stream\":true,\"patch\":{\"brightness\":12}");
  else startReply();
  if(lost==1) {peer.encrypted=false;roomFor=99;loops();assert(sent.size()==2 && !fakeServer.disconnected.empty());}
  hangUp();dial();assert(peer.handle==0);loops(50);
  assert(!attempts && !saves && !responseLen && get().size()==scble::Header);hangUp();
 }

 // A full subscription store is refused without touching any bond, so the
 // phone is told no and keeps reading. Pairing windows do not change that.
 dial(185,true,false);
 for(uint32_t window:{0u,now+60000}) {
  windowUntil=window;ble_store_value value{};ble_store_status_event full{};
  full.event_code=BLE_STORE_EVENT_OVERFLOW;full.overflow.obj_type=BLE_STORE_OBJ_TYPE_CCCD;full.overflow.value=&value;
  assert(static_cast<NimBLEDeviceCallbacks&>(deviceCallbacks).onStoreStatus(&full,nullptr)==BLE_HS_ENOMEM);
 }
 windowUntil=0;ask(1,"\"op\":\"settings.get\"");loops(5);assert(!attempts && readRest(1).size()>200);
 assert(!unpaired && fakeServer.disconnected.empty());hangUp();

 // NimBLE's flash writes wait for the LEDs, once each, after any restart.
 for(int restart=0;restart<2;++restart) {
  flashWrites=flashGuards=0;ble_store_value value{};
  assert(ble_hs_cfg.store_write_cb(BLE_STORE_OBJ_TYPE_CCCD,&value)==7 && flashWrites==1 && flashGuards==1);
  now+=20000;assert(ble_acquire_network());networkLease=false;resume();
 }

 // Suspending for an update, and a bond reset at the next start, both clear it.
 dial();startReply();uint32_t before=sessionEpoch;bondResetPending=true;
 ble_suspend_for_ota();assert(!streaming && !subscribed && !responseLen && sessionEpoch!=before);
 linked=false;resume();assert(!bondResetPending && !streaming && !subscribed);
 dial(185,true,false);attempts=0;loops(20);assert(!attempts);hangUp();

 assert(sizeof(response)==scble::MaxMessage+1);
 printf("BLE notifications: largest reply %zu bytes; security, session, buffer, fallback and pause checks passed\n",largest);
}
