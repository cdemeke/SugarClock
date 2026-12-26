#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <deque>
#include <map>
#include <string>

struct String : std::string {
    using std::string::string;
    using std::string::operator=;
    void trim() {}
    void replace(const char* from, const char* to) {
        assert(!strcmp(from, "\"") && !*to);
        erase(std::remove(begin(), end(), '"'), end());
    }
};
struct StreamString : String {
    virtual size_t write(uint8_t byte) { push_back(char(byte)); return 1; }
    virtual size_t write(const uint8_t* bytes, size_t size) {
        append(reinterpret_cast<const char*>(bytes), size);
        return size;
    }
};
using JsonDocument = std::map<std::string, String>;
void serializeJson(const JsonDocument& doc, String& body) {
    body = doc.count("accountName") ? "auth" : doc.at("accountId");
}
struct AppConfig {
    bool glucose_enabled = true, dexcom_us = true;
    String dexcom_username, dexcom_password;
} cfg;
AppConfig config_snapshot() { return cfg; }
unsigned long millis() { return 100; }
struct {
    void println(const char*) {}
    void printf(const char*, ...) {}
} Serial;
constexpr int HTTP_CODE_OK = 200;
int last_response_code;

struct Reply {
    const char* path;
    int status;
    const char* body = "";
    bool close = false, truncated = false, disable = false;
};
std::deque<Reply> replies;
int handshakes, sockets, clients, httpClientsCreated;

struct WiFiClientSecure {
    bool open = false, unread = false;
    int timeout = 0;
    WiFiClientSecure() { ++clients; assert(clients == 1); }
    ~WiFiClientSecure() { stop(); --clients; }
    void setInsecure() {}
    void setTimeout(int seconds) { timeout = seconds; }
    void stop() {
        if (open) --sockets;
        open = unread = false;
    }
};

struct HTTPClient {
    WiFiClientSecure* client = nullptr;
    bool reuse = false, accept = false, json = false, pending = false;
    HTTPClient() { ++httpClientsCreated; }
    ~HTTPClient() { if (client) client->stop(); }
    void setReuse(bool enabled) { reuse = enabled; }
    bool begin(WiFiClientSecure& tls, const char* host, int port, const char* path, bool secure) {
        assert(!pending && !replies.empty());
        assert(secure && port == 443);
        assert(!strcmp(host, cfg.dexcom_us ? "share2.dexcom.com" : "shareous1.dexcom.com"));
        assert(!strcmp(path, replies.front().path));
        client = &tls;
        pending = true;
        return true;
    }
    void setTimeout(int ms) { assert(ms == 15000); }
    void addHeader(const String& key, const String& value) {
        assert(value == "application/json");
        if (key == "Accept") accept = true;
        else { assert(key == "Content-Type"); json = true; }
    }
    bool connected() const { return client && client->open; }
    int POST(const String& body) {
        assert(pending && accept && cfg.glucose_enabled);
        const Reply& reply = replies.front();
        const bool read = strstr(reply.path, "?sessionId=");
        assert(json == !read && client->timeout == (read ? 10 : 15));
        assert(body == (read ? "" : strstr(reply.path, "Authenticate") ? "auth" : "account"));
        if (connected()) {
            // A terminal error can leave a body unread only if the socket closes.
            assert(!client->unread);
        } else {
            client->open = true;
            ++handshakes;
            ++sockets;
        }
        client->unread = getSize() != 0;
        if (reply.disable) cfg.glucose_enabled = false;
        // A stale socket can still look connected until explicitly stopped.
        return reply.status;
    }
    int getSize() const { return int(strlen(replies.front().body)); }
    int writeToStream(StreamString* output) {
        const Reply& reply = replies.front();
        const size_t size = strlen(reply.body);
        const auto written = output->write(reinterpret_cast<const uint8_t*>(reply.body), size);
        client->unread = reply.truncated || written != size;
        if (reply.status == 500) assert(output->empty());
        return client->unread ? -5 : getSize();
    }
    void end() {
        assert(pending);
        if (!reuse || replies.front().close) client->stop();
        replies.pop_front();
        pending = accept = json = false;
    }
};

#include "dexcom.inc"

const Reply auth{DEXCOM_AUTH_PATH, 200, "\"account\""};
const Reply login{DEXCOM_LOGIN_PATH, 200, "\"new-session\""};
const Reply readNew{DEXCOM_GLUCOSE_PATH "?sessionId=new-session&minutes=10&maxCount=1", 200, "reading"};
const Reply expired{DEXCOM_GLUCOSE_PATH "?sessionId=old-session&minutes=10&maxCount=1", 500, "expired"};

void fetch(std::initializer_list<Reply> sequence, int expectedCode, int expectedHandshakes,
           const char* session = "") {
    replies = sequence;
    handshakes = httpClientsCreated = 0;
    cfg.glucose_enabled = true;
    strcpy(dexcom_session_id, session);
    DexcomResponse payload;
    assert(dexcom_request_readings(payload) == (expectedCode == 200));
    if (expectedCode == 200) assert(payload == "reading");
    if (expectedCode == 403) assert(!payload.discard);
    assert(last_response_code == expectedCode && replies.empty());
    assert(handshakes == expectedHandshakes && httpClientsCreated == 1);
    assert(!clients && !sockets);
}

int main() {
    fetch({auth, login, readNew}, 200, 1);
    fetch({readNew}, 200, 1, "new-session"); // New poll, fresh socket.
    cfg.dexcom_us = false;
    fetch({auth, {login.path, -2}, login, readNew}, 200, 2);
    fetch({auth, login, {readNew.path, 200, "partial", false, true}, readNew}, 200, 2);
    fetch({{auth.path, 200, auth.body, true}, login, readNew}, 200, 2); // Connection: close
    fetch({auth, {login.path, -2}, {login.path, -5}}, -5, 2);
    fetch({{auth.path, -1}}, -1, 1);
    fetch({auth, {login.path, 403, "forbidden"}}, 403, 1);
    fetch({auth, {login.path, -2, "", false, false, true}}, 0, 1); // Disabled before retry.

    // A 500 on a fresh session must stop after the first three POSTs.
    fetch({auth, login, {readNew.path, 500, "err"}}, 500, 1);
    assert(!dexcom_session_id[0]);
    fetch({expired, auth, login, readNew}, 200, 1, "old-session");
    fetch({expired, auth, login, {readNew.path, 403, "forbidden"}}, 403, 1, "old-session");
    fetch({{expired.path, 500, "partial", false, true}, auth, login, readNew}, 200, 2, "old-session");
    fetch({expired, auth, login, {readNew.path, 500}}, 500, 1, "old-session");
    assert(!dexcom_session_id[0]);
    fetch({expired, {auth.path, 401, "unauthorized"}}, 401, 1, "old-session");
}
