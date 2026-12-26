#pragma once
// Host boundary for the complete, real ble_manager.cpp. test_ble_notify.cpp
// defines the radio's behavior.
#include <algorithm>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>
uint32_t millis();
inline uint32_t esp_random() {return 123456;}
struct Logger {
 std::string output;
 void printf(const char* format,...) {
  char line[512];va_list args;va_start(args,format);vsnprintf(line,sizeof(line),format,args);va_end(args);output+=line;
 }
 void println(const char* line) {output+=line;output+='\n';}
};
extern Logger Serial;
struct EspClass {
 uint32_t getFreeHeap() {return 71000;}
 uint32_t getMinFreeHeap() {return 21000;}
 unsigned long long getEfuseMac() {return 0x1A2B3C4D5E6FULL;}
};
extern EspClass ESP;
constexpr int MALLOC_CAP_8BIT=0;
inline size_t heap_caps_get_largest_free_block(int) {return 42000;}
struct StaticSemaphore_t {};
typedef StaticSemaphore_t* SemaphoreHandle_t;
constexpr uint32_t portMAX_DELAY=0xffffffff;
extern int mailboxLocks; // The real mutex is not recursive.
inline SemaphoreHandle_t xSemaphoreCreateMutexStatic(StaticSemaphore_t* storage) {return storage;}
void xSemaphoreTake(SemaphoreHandle_t,uint32_t);
void xSemaphoreGive(SemaphoreHandle_t);
constexpr uint16_t BLE_HS_CONN_HANDLE_NONE=0xffff;
constexpr int BLE_HS_ENOMEM=6;
struct ble_addr_t {uint8_t type;uint8_t val[6];};
struct ble_store_value {struct {ble_addr_t peer_addr;} sec;};
enum {BLE_STORE_EVENT_OVERFLOW=1,BLE_STORE_EVENT_FULL=2};
enum {BLE_STORE_OBJ_TYPE_OUR_SEC=1,BLE_STORE_OBJ_TYPE_PEER_SEC=2,BLE_STORE_OBJ_TYPE_CCCD=3};
struct ble_store_status_event {int event_code;struct {int obj_type;const ble_store_value* value;} overflow;};
inline int ble_store_util_bonded_peers(ble_addr_t* peers,int* count,int) {*count=1;peers[0]={0,{9}};return 0;}
int ble_gap_unpair(const ble_addr_t*);
typedef int ble_store_write_fn(int,const ble_store_value*);
struct HostConfig {int sm_sc_only=0;ble_store_write_fn* store_write_cb=nullptr;};
extern HostConfig ble_hs_cfg;
enum {BLE_SM_PAIR_KEY_DIST_ENC=1,BLE_SM_PAIR_KEY_DIST_ID=2,BLE_HS_IO_DISPLAY_ONLY=0};
struct NimBLEAddress {ble_addr_t address{};const ble_addr_t* getBase() const {return &address;}};
struct NimBLEConnInfo {
 uint16_t handle=0,mtu=185;
 bool encrypted=false,authenticated=false,bonded=false;
 uint8_t keySize=0;
 uint16_t getConnHandle() const {return handle;}
 uint16_t getConnInterval() const {return 24;}
 uint16_t getConnLatency() const {return 0;}
 uint16_t getConnTimeout() const {return 600;}
 uint16_t getMTU() const {return mtu;}
 NimBLEAddress getIdAddress() const {return {};}
 bool isEncrypted() const {return encrypted;}
 bool isAuthenticated() const {return authenticated;}
 bool isBonded() const {return bonded;}
 uint8_t getSecKeySize() const {return keySize;}
};
struct NimBLEAttValue {
 std::vector<uint8_t> bytes;
 const uint8_t* data() const {return bytes.data();}
 size_t size() const {return bytes.size();}
};
struct NimBLECharacteristic;
struct NimBLECharacteristicCallbacks {
 virtual ~NimBLECharacteristicCallbacks() {}
 virtual void onWrite(NimBLECharacteristic*,NimBLEConnInfo&) {}
 virtual void onRead(NimBLECharacteristic*,NimBLEConnInfo&) {}
 virtual void onSubscribe(NimBLECharacteristic*,NimBLEConnInfo&,uint16_t) {}
};
struct NimBLECharacteristic {
 int properties=0;
 NimBLEAttValue value;
 NimBLECharacteristicCallbacks* callbacks=nullptr;
 NimBLEAttValue getValue() {return value;}
 size_t getLength() {return value.size();}
 void setValue(const char* s) {value.bytes.assign(s,s+strlen(s));}
 void setValue(const uint8_t* p,size_t n) {value.bytes.assign(p,p+n);}
 void setCallbacks(NimBLECharacteristicCallbacks* c) {callbacks=c;}
 // The handle has no default here: broadcasting must not compile.
 bool notify(const uint8_t* p,size_t n,uint16_t handle);
};
namespace NIMBLE_PROPERTY {enum {READ=0x2,WRITE=0x8,NOTIFY=0x10,READ_ENC=0x200,READ_AUTHEN=0x400,WRITE_ENC=0x1000,WRITE_AUTHEN=0x2000};}
struct NimBLEService {NimBLECharacteristic* createCharacteristic(const char*,int properties,int);};
struct NimBLEServer;
struct NimBLEServerCallbacks {
 virtual ~NimBLEServerCallbacks() {}
 virtual void onConnect(NimBLEServer*,NimBLEConnInfo&) {}
 virtual void onDisconnect(NimBLEServer*,NimBLEConnInfo&,int) {}
 virtual uint32_t onPassKeyDisplay() {return 0;}
 virtual void onConfirmPassKey(NimBLEConnInfo&,uint32_t) {}
 virtual void onAuthenticationComplete(NimBLEConnInfo&) {}
 virtual void onConnParamsUpdate(NimBLEConnInfo&) {}
 virtual void onMTUChange(uint16_t,NimBLEConnInfo&) {}
};
struct NimBLEDeviceCallbacks {virtual int onStoreStatus(ble_store_status_event*,void*) {return 0;}};
struct NimBLEServer {
 NimBLEServerCallbacks* callbacks=nullptr;
 std::vector<uint16_t> disconnected;
 uint16_t getPeerMTU(uint16_t handle);
 NimBLEConnInfo getPeerInfoByHandle(uint16_t handle);
 void disconnect(uint16_t handle) {disconnected.push_back(handle);}
 void updateConnParams(uint16_t,int,int,int,int) {}
 void setCallbacks(NimBLEServerCallbacks* c,bool) {callbacks=c;}
 void advertiseOnDisconnect(bool) {}
 NimBLEService* createService(const char*);
 bool start() {return true;}
};
struct NimBLEAdvertising {
 bool on=false;
 bool isAdvertising() {return on;}
 void start() {on=true;}
 void enableScanResponse(bool) {}
 bool addServiceUUID(const char*) {return true;}
 bool setName(const char*) {return true;}
};
struct NimBLEDevice {
 static bool init(const char*);
 static bool deinit(bool) {return true;}
 static void setDeviceCallbacks(NimBLEDeviceCallbacks*) {}
 static bool deleteAllBonds() {return true;}
 static void setSecurityAuth(bool,bool,bool) {}
 static void setSecurityInitKey(int) {}
 static void setSecurityRespKey(int) {}
 static void setSecurityIOCap(int) {}
 static void setMTU(int) {}
 static NimBLEServer* createServer();
 static NimBLEAdvertising* getAdvertising();
 static void startAdvertising() {getAdvertising()->on=true;}
 static void stopAdvertising() {getAdvertising()->on=false;}
 static int getNumBonds() {return 1;}
 static bool isBonded(NimBLEAddress) {return true;}
 static void injectConfirmPasskey(NimBLEConnInfo&,bool) {}
};
