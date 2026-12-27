// Synthetic decrypted fragments and a 32-bit clock. The decoder, including
// its availability loop and per-byte framing timeout, comes from PlatformIO.
#include <algorithm>
#include <cassert>
#include <cctype>
#include <cstdint>
#include <cstdlib>
#include <climits>
#include <cstring>
#include <string>
#include <vector>
#define log_d(...)
#define log_w(...)
constexpr int MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY = -30848;
uint32_t elapsed;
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
    using Stream::read;
    virtual int read(uint8_t*, size_t) { return -1; }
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
    int readLimit = INT_MAX;
    unsigned bulkReads = 0;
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
    int read(uint8_t* buf, size_t len) override {
        ++bulkReads;
        assert(len > 2 && int(len) <= available());
        if (readLimit <= 0) return readLimit;
        const auto& bytes = data[fragment].bytes;
        const int n = std::min(int(len), readLimit);
        memcpy(buf, bytes.data() + pos, n);
        pos += n;
        if (pos == bytes.size()) { ++fragment; pos = 0; }
        return n;
    }
    uint8_t connected() override { return !stopped; }
    void stop() override { stopped = true; }
};

template<class Client = ProviderHTTPClient>
void expectBody(Peer& peer, int length, bool chunked, unsigned timeout,
                unsigned duration, const std::string& expected) {
    elapsed = 0;
    Client http;
    http._client = &peer;
    http._size = length;
    http._transferEncoding = chunked ? HTTPC_TE_CHUNKED : HTTPC_TE_IDENTITY;
    http._tcpTimeout = timeout;
    assert(http.getString() == expected);
    assert(http._client == &peer && peer.stopped);
    assert(elapsed == duration);
}

template<class Client = ProviderHTTPClient>
void check(int length, std::vector<Fragment> data, unsigned duration, std::string expected,
           bool chunked = false, unsigned reset = 120000, int reason = -3, bool falseReady = false) {
    for (unsigned timeout : {10000, 15000}) {
        Peer peer;
        peer.data = data;
        peer.falseReady = falseReady;
        peer.reset = reset;
        peer.reason = reason;
        expectBody<Client>(peer, length, chunked, timeout, duration ? duration : timeout, expected);
    }
}

void checkPayloadReads() {
    std::string body;
    for (int i = 0; i < 4096; ++i) body += char('A' + i % 26);
    for (bool chunked : {false, true}) {
        for (int limit : {1460, 37}) {
            Peer peer;
            peer.readLimit = limit;
            peer.data = {{0, chunked ? "1000\r\n" + body + "\r\n0\r\n\r\n" : body}};
            expectBody(peer, chunked ? -1 : 4096, chunked, 10000, 0, body);
            assert(peer.bulkReads == (limit == 1460 ? 3u : 111u));
        }
    }
    Peer fragmented;
    for (char c : body) fragmented.data.push_back({0, std::string(1, c)});
    expectBody(fragmented, 4096, false, 10000, 0, body);
    assert(fragmented.bulkReads == 0);

    // A positive poll followed by repeated empty or failed reads must
    // neither produce bytes nor renew the inactivity deadline.
    for (int result : {0, -1}) {
        Peer peer;
        peer.data = {{0, "abcd"}};
        peer.readLimit = result;
        expectBody(peer, 4, false, 10000, 10000, "");
        assert(peer.bulkReads > 0);
    }
}

int main() {
    checkPayloadReads();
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
    check(9, {{0,"abc"},{8000,"def"},{16000,"ghi"}}, 16000, "abcdefghi");
    check(9, {{0,"abcdef"}}, 200, "", false, 200);
    check(-1, {{0,"abcdef"}}, 200, "", false, 200);
    check(-1, {{0,"abcdef"}}, 200, "abcdef", false, 200, MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY);
    check(-1, {{0,"6\r\nabc"}}, 200, "", true, 200);
    check(-1, {{0,"3\r\nabc\r"},{500,"\n0\r\n\r\n"}}, 500, "abc", true);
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
}
