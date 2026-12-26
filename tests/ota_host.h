// Host stand-ins for the SDK calls made by the updater and Fleet client.
#pragma once
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <map>
#include <string>

struct String : std::string {
    String() = default;
    String(const char* text) : std::string(text ? text : "") {}
    String(const std::string& text) : std::string(text) {}
    String& append(const char* text) { std::string::append(text); return *this; }
    String& append(const char* text, size_t size) { std::string::append(text, size); return *this; }
    bool concat(const char* text, size_t size) { append(text, size); return true; }
    bool startsWith(const char* text) const { return rfind(text, 0) == 0; }
    bool isEmpty() const { return empty(); }
    int indexOf(const char* text) const { return int(find(text)); }
    int indexOf(char value, int from) const { return int(find(value, size_t(from))); }
    String substring(int from, int to) const { return String(substr(size_t(from), size_t(to - from))); }
};
inline String operator+(const String& a, const char* b) { String out(a); out.append(b); return out; }
inline String operator+(const String& a, const String& b) { return a + b.c_str(); }

using std::min;
#define constrain(value, low, high) (std::max((low), std::min((high), (value))))
#define pdMS_TO_TICKS(ms) (ms)
#define pdPASS 1
#define portMUX_INITIALIZER_UNLOCKED {0}
struct portMUX_TYPE { int unused; };
inline void portENTER_CRITICAL(portMUX_TYPE*) {}
inline void portEXIT_CRITICAL(portMUX_TYPE*) {}

extern const char* host_version;
uint32_t millis();
void delay(uint32_t ms);
inline void vTaskDelay(uint32_t ms) { delay(ms); }
inline void vTaskDelete(void*) {}
inline unsigned uxTaskGetStackHighWaterMark(void*) { return 5000; }
// Tasks run to completion here; the device waits for them through *_is_busy().
inline int xTaskCreate(void (*task)(void*), const char*, int, void* arg, int, void*) { task(arg); return pdPASS; }
inline uint32_t esp_random() { return uint32_t(rand()); }
inline void esp_fill_random(void* out, size_t size) { memset(out, 7, size); }
inline unsigned heap_caps_get_largest_free_block(int) { return 80000; }
#define MALLOC_CAP_8BIT 0
struct HostEsp {
    uint32_t getFreeHeap() { return 90000; }
    uint32_t getMinFreeHeap() { return 90000; }
    void restart();
};
extern HostEsp ESP;
struct HostSerial {
    template <class... T> void printf(const char*, T...) {}
    void println(const char*) {}
};
static HostSerial Serial;

// The test decides whether flash can be opened or written, and can cut the
// power right after any single write.
extern std::map<std::string, std::string> nvs;
bool nvs_can_open(const char* name);
bool nvs_can_write(const char* key);
bool nvs_can_erase(const char* key);
void nvs_written();
class Preferences {
public:
    bool begin(const char* name, bool) { prefix_ = std::string(name) + "/"; return nvs_can_open(name); }
    void end() {}
    bool isKey(const char* key) { return nvs.count(prefix_ + key) != 0; }
    bool remove(const char* key) {
        if (!isKey(key) || !nvs_can_erase(key)) return false;
        nvs.erase(prefix_ + key);
        nvs_written();
        return true;
    }
    size_t putString(const char* key, const char* value) {
        if (!nvs_can_write(key)) return 0;
        nvs[prefix_ + key] = value;
        nvs_written();
        return strlen(value);
    }
    size_t getString(const char* key, char* out, size_t size) {
        return isKey(key) ? size_t(snprintf(out, size, "%s", nvs[prefix_ + key].c_str())) : 0;
    }
    String getString(const char* key, const char* fallback) { return isKey(key) ? String(nvs[prefix_ + key]) : String(fallback); }
    size_t putUInt(const char* key, uint32_t value) { return putString(key, std::to_string(value).c_str()) ? 4 : 0; }
    uint32_t getUInt(const char* key, uint32_t fallback) { return isKey(key) ? uint32_t(strtoul(nvs[prefix_ + key].c_str(), nullptr, 10)) : fallback; }
    uint32_t getULong(const char* key, uint32_t fallback) { return getUInt(key, fallback); }
    size_t putBool(const char* key, bool value) { return putUInt(key, value); }
    bool getBool(const char* key, bool fallback) { return getUInt(key, fallback) != 0; }
    size_t putUChar(const char* key, uint8_t value) { return putUInt(key, value); }
    uint8_t getUChar(const char* key, uint8_t fallback) { return uint8_t(getUInt(key, fallback)); }
    size_t putUShort(const char* key, uint16_t value) { return putUInt(key, value); }
    uint16_t getUShort(const char* key, uint16_t fallback) { return uint16_t(getUInt(key, fallback)); }
private:
    std::string prefix_;
};

struct Stream {
    virtual ~Stream() {}
    virtual size_t write(uint8_t) = 0;
    virtual size_t write(const uint8_t*, size_t) = 0;
    virtual int available() = 0;
    virtual int read() = 0;
    virtual int peek() = 0;
    virtual void flush() = 0;
};
struct WiFiClient {
    int available();
    int read(uint8_t* out, size_t size);
    bool connected() { return false; }
    void stop() {}
};
struct WiFiClientSecure : WiFiClient {
    void setCACert(const char*) {}
    void setHandshakeTimeout(uint32_t) {}
    int lastError(char*, size_t);
};
#define HTTP_CODE_OK 200
#define HTTP_CODE_MOVED_PERMANENTLY 301
#define HTTP_CODE_FOUND 302
#define HTTP_CODE_TEMPORARY_REDIRECT 307
#define HTTP_CODE_PERMANENT_REDIRECT 308
enum { HTTPC_ERROR_CONNECTION_REFUSED = -1, HTTPC_ERROR_SEND_HEADER_FAILED = -2, HTTPC_ERROR_SEND_PAYLOAD_FAILED = -3,
       HTTPC_ERROR_NOT_CONNECTED = -4, HTTPC_ERROR_CONNECTION_LOST = -5 };
enum transferEncoding_t { HTTPC_TE_IDENTITY, HTTPC_TE_CHUNKED };
class HTTPClient {
public:
    bool begin(WiFiClient& client, const String& url) { _client = &client; url_ = url; return true; }
    void setConnectTimeout(int) {}
    void setTimeout(int) {}
    void setReuse(bool) {}
    void setUserAgent(const String&) {}
    void addHeader(const char*, const String&) {}
    int GET();
    int POST(uint8_t* body, size_t size);
    String getLocation();
    int getSize() { return _size; }
    int writeToStream(Stream* out) {
        return int(out->write(reinterpret_cast<const uint8_t*>(body_.data()), body_.size()));
    }
    WiFiClient* getStreamPtr() { return _client; }
    bool connected();
    void end() {}
protected:  // The SDK's names, for clients that read a reply themselves.
    WiFiClient* _client = nullptr;
    int _size = 0;
    transferEncoding_t _transferEncoding = HTTPC_TE_IDENTITY;
    uint16_t _tcpTimeout = 15000;
private:
    std::string url_, body_;
};

typedef int esp_err_t;
typedef uint32_t esp_ota_handle_t;
#define ESP_OK 0
struct esp_partition_t { char label[16]; uint32_t size; };
struct esp_app_desc_t { char version[32]; };
enum esp_ota_img_states_t { ESP_OTA_IMG_PENDING_VERIFY, ESP_OTA_IMG_VALID, ESP_OTA_IMG_UNDEFINED };
const esp_partition_t* esp_ota_get_next_update_partition(const void*);
const esp_partition_t* esp_ota_get_running_partition();
const esp_partition_t* esp_ota_get_boot_partition();
esp_err_t esp_ota_begin(const esp_partition_t*, size_t, esp_ota_handle_t*);
esp_err_t esp_ota_write(esp_ota_handle_t, const void*, size_t);
esp_err_t esp_ota_end(esp_ota_handle_t);
esp_err_t esp_ota_abort(esp_ota_handle_t);
esp_err_t esp_ota_set_boot_partition(const esp_partition_t*);
esp_err_t esp_ota_get_state_partition(const esp_partition_t*, esp_ota_img_states_t*);
esp_err_t esp_ota_get_partition_description(const esp_partition_t*, esp_app_desc_t*);
esp_err_t esp_ota_mark_app_valid_cancel_rollback();
esp_err_t esp_ota_mark_app_invalid_rollback_and_reboot();

#define MBEDTLS_ERR_SSL_CONN_EOF -0x7280
#define MBEDTLS_ERR_SSL_TIMEOUT -0x6800
#define MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY -0x7880
#define MBEDTLS_ERR_NET_RECV_FAILED -0x004C
#define MBEDTLS_ERR_NET_SEND_FAILED -0x004E
#define MBEDTLS_ERR_NET_CONN_RESET -0x0050
// A stand-in digest: these tests check what a mismatch does, not SHA-256.
struct mbedtls_sha256_context { uint64_t value; };
inline void mbedtls_sha256_init(mbedtls_sha256_context* c) { c->value = 0; }
inline void mbedtls_sha256_free(mbedtls_sha256_context*) {}
inline int mbedtls_sha256_starts_ret(mbedtls_sha256_context* c, int) { c->value = 14695981039346656037ULL; return 0; }
inline int mbedtls_sha256_update_ret(mbedtls_sha256_context* c, const unsigned char* data, size_t size) {
    while (size--) c->value = (c->value ^ *data++) * 1099511628211ULL;
    return 0;
}
inline int mbedtls_sha256_finish_ret(mbedtls_sha256_context* c, unsigned char out[32]) {
    for (int i = 0; i < 32; ++i) out[i] = uint8_t(c->value >> (i % 8 * 8));
    return 0;
}
struct mbedtls_pk_context { int unused; };
#define MBEDTLS_MD_SHA256 6
inline int mbedtls_md_info_from_type(int type) { return type; }
inline int mbedtls_md(int, const unsigned char*, size_t, unsigned char* out) { memset(out, 0, 32); return 0; }
inline int mbedtls_base64_decode(unsigned char*, size_t size, size_t* length, const unsigned char*, size_t) { *length = size; return 0; }
inline void mbedtls_pk_init(mbedtls_pk_context*) {}
inline void mbedtls_pk_free(mbedtls_pk_context*) {}
inline int mbedtls_pk_parse_public_key(mbedtls_pk_context*, const unsigned char*, size_t) { return 0; }
int mbedtls_pk_verify(mbedtls_pk_context*, int, const unsigned char*, size_t, const unsigned char*, size_t);
