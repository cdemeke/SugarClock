// Synthetic decrypted fragments and a 32-bit clock. The decoder, including
// its availability loop and per-byte framing timeout, comes from PlatformIO.
#include <cassert>
#include <cctype>
#include <cerrno>
#include <cstdint>
#include <cstdlib>
#include <climits>
#include <cstring>
#include <string>
#include <vector>
#define log_d(...)
#define log_w(...)
constexpr int MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY = -30848;
enum { MSG_PEEK = 1, MSG_DONTWAIT = 2 };
uint32_t elapsed;
bool plainFin = false;
bool plainReset = false;
unsigned plainCloseAt = 120000;
int recv(int fd, void*, size_t n, int flags) {
    assert(fd == 42 && n == 1 && flags == (MSG_PEEK | MSG_DONTWAIT));
    if (plainFin && elapsed >= plainCloseAt) return 0;
    errno = (plainReset && elapsed >= plainCloseAt) ? ECONNRESET : EWOULDBLOCK;
    return -1;
}
uint32_t millis() { return uint32_t(0xfffff000u + elapsed); }
void delay(unsigned ms) {
    elapsed += ms;
    assert(elapsed < 310000);
}

struct String : std::string {
    using std::string::string;
    bool reserve(unsigned n) { std::string::reserve(n); return true; }
    void trim() { while (!empty() && isspace(back())) pop_back(); }
};
struct Stream {
    uint32_t _startMillis = 0, _timeout = 1000;
    int timedRead();
    String readStringUntil(char);
    size_t readBytes(char*, size_t);
    virtual size_t readBytes(uint8_t* buf, size_t len) { return readBytes((char*)buf, len); }
    virtual int read() { return -1; }
    virtual size_t write(const uint8_t*, size_t) { return 0; }
    int getWriteError() { return 0; }
    void clearWriteError() {}
};
struct StreamString : Stream, String {
    size_t write(const uint8_t* buf, size_t len) override { append((const char*)buf, len); return len; }
};
struct WiFiClient : Stream {
    virtual int fd() { return 42; }
    virtual int available() { return 0; }
    virtual uint8_t connected() { return false; }
    virtual void stop() {}
    virtual void flush() {}
};
enum { HTTPC_TE_IDENTITY, HTTPC_TE_CHUNKED };
struct HTTPClient {
    WiFiClient* _client;
    int _size, _transferEncoding;
    uint16_t _tcpTimeout;
    bool _secure = true;
    bool _reuse = false, _canReuse = false;
    bool connected();
    void disconnect(bool);
    int returnError(int);
    int getSize() { return _size; }
    int writeToStreamDataBlock(Stream*, int);
    int writeToStream(Stream*);
    String getString();
};
#include "decoder.inc"
#include "../src/provider_http.cpp"

struct Fragment { unsigned at; std::string bytes; };
struct Peer : WiFiClient {
    std::vector<Fragment> data;
    size_t fragment = 0, pos = 0;
    unsigned reset = 120000;
    int reason = -3;
    bool stopped = false, falseReady = false;
    int available() override {
        if (stopped) return 0;
        if (falseReady) return 1;
        if (fragment < data.size() && data[fragment].at <= elapsed)
            return data[fragment].bytes.size() - pos;
        if (elapsed < reset) return 0;
        stop();
        return reason;
    }
    int read() override {
        if (falseReady || available() <= 0) { delay(1); return -1; }
        const auto& bytes = data[fragment].bytes;
        int c = bytes[pos++];
        if (pos == bytes.size()) { ++fragment; pos = 0; }
        return c;
    }
    uint8_t connected() override { return !stopped; }
    void stop() override { stopped = true; }
};

template<class Client = ProviderHTTPClient>
void check(int length, std::vector<Fragment> data, unsigned duration, std::string expected,
           bool chunked = false, unsigned reset = 120000, int reason = -3, bool falseReady = false,
           bool secure = true, bool fin = false, bool rst = false) {
    for (unsigned timeout : {10000, 15000}) {
        elapsed = 0;
        plainFin = fin;
        plainReset = rst;
        plainCloseAt = reset;
        Peer peer;
        peer.data = data;
        peer.falseReady = falseReady;
        peer.reset = secure ? reset : 300000;
        peer.reason = reason;
        Client http;
        http._client = &peer;
        http._size = length;
        http._transferEncoding = chunked ? HTTPC_TE_CHUNKED : HTTPC_TE_IDENTITY;
        http._tcpTimeout = timeout;
        http._secure = secure;
        assert(http.getString() == expected);
        assert(http._client == &peer && peer.stopped);
        assert(elapsed == (duration ? duration : timeout));
    }
}

int main() {
    // The unguarded SDK waits for the injected reset and returns a short body.
    check<HTTPClient>(4, {{0,"{}"}}, 120000, "{}");
    // Zero duration denotes expiry of the configured timeout. Even a
    // positive available() cannot renew it unless a read actually succeeds.
    check(4, {}, 0, "", false, 120000, -3, true);
    check(4, {}, 1, "", false, 1);
    check(4, {}, 0, "", false, 300000);
    check(4, {{0,"{}"}}, 0, "");
    check(4, {{0,"{}"}}, 200, "", false, 200);
    check(4, {{0,"a"},{8000,"b"},{16000,"c"},{24000,"d"}}, 24000, "abcd");
    const std::string large(30000, 'x');
    check(large.size(), {{100,large}}, 100, large);
    check(-1, {{0,"{}"}}, 0, "");
    check(-1, {{0,"{}"}}, 200, "", false, 200);
    check(-1, {{0,"{}"}}, 200, "{}", false, 200, MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY);
    // A clean TLS shutdown cannot complete a declared or chunked body.
    check(4, {{0,"{}"}}, 200, "", false, 200, MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY);
    check(-1, {{0,"4\r\n{}"}}, 200, "", true, 200, MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY);
    check(-1, {}, 1000, "", true);
    check(-1, {{0,"2"}}, 1000, "", true);
    check(-1, {{0,"2\r\n{}\r\n1"}}, 1000, "", true);
    // Reading the new chunk header renews the idle budget.
    check(-1, {{0,"1\r\n"},{8000,"a\r\n1\r\n"},{16000,"b\r\n1\r\n"},
               {24000,"c\r\n0\r\n\r\n"}}, 24000, "abc", true);
    check(-1, {{0,"4\r\n{}"}}, 0, "", true);
    check(-1, {{0,"2\r\n{}\r\n"}}, 1000, "", true);
    check(-1, {{0,"2\r\n{}\r\n0"}}, 1000, "", true);
    check(-1, {{0,"2\r\n{}\r\n0\r\n"}}, 1000, "", true);
    check(-1, {{20,"2\r\n{}\r\ninvalid\r\n\r\n"}}, 20, "", true);
    check(-1, {{20,"2x\r\n{}\r\n0\r\n\r\n"}}, 20, "", true);
    check(-1, {{20,"2\r\n{}XX0\r\n\r\n"}}, 20, "", true);
    check(-1, {{20,"2\r\n{}\r\n7fffffff\r\n"}}, 20, "", true);
    check(-1, {{20,"2\r\n{}\r\n100000000\r\n"}}, 20, "", true);
    check(-1, {{20,"2\r\n{}\r\n+0\r\n\r\n"}}, 20, "", true);
    // Bytes following a zero chunk must be trailer fields or the empty line.
    check(-1, {{20,"2\r\n{}\r\n0\r\n2\r\n[]\r\n0\r\n\r\n"}}, 20, "", true);
    check(-1, {{20,"2\r\n{}\r\n0\r\n: bad\r\n\r\n"}}, 20, "", true);
    check(-1, {{20,"1 ;ext=a\r\n{\r\n1\r\n}\r\n00\r\nX-Test: ok\r\n\r\n"}}, 20, "{}", true);
    // Plain HTTP close-delimited responses complete on peer FIN, not on RST or timeout.
    check(-1, {{0,"{}"}}, 200, "{}", false, 200, -3, false, false, true, false);
    check(-1, {{0,"{}"}}, 200, "", false, 200, -3, false, false, false, true);
    check(-1, {{0,"{}"}}, 0, "", false, 120000, -3, false, false, false, false);
    // Trickling chunk extensions and trailers must be bounded by idleMs and byte budget.
    {
        std::vector<Fragment> trickleExt;
        trickleExt.push_back({0, "2;x="});
        for (unsigned t = 500; t <= 30000; t += 500) trickleExt.push_back({t, "a"});
        trickleExt.push_back({30500, "\r\n{}\r\n0\r\n\r\n"});
        check(-1, trickleExt, 0, "", true);
    }
    {
        std::vector<Fragment> trickleTrailer;
        trickleTrailer.push_back({0, "2\r\n{}\r\n0\r\nX-Slow: "});
        for (unsigned t = 500; t <= 30000; t += 500) trickleTrailer.push_back({t, "b"});
        trickleTrailer.push_back({30500, "\r\n\r\n"});
        check(-1, trickleTrailer, 0, "", true);
    }
    // Excessive framing bytes (even arriving immediately) are rejected by the framing budget.
    check(-1, {{20, "2;" + std::string(5000, 'a') + "\r\n{}\r\n0\r\n\r\n"}}, 20, "", true);
    check(-1, {{20, "2\r\n{}\r\n0\r\nX-Big: " + std::string(5000, 'b') + "\r\n\r\n"}}, 20, "", true);
}
