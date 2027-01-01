// Run the production reader and its caller against a scripted, decrypted peer.
#include <algorithm>
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <string>
#include <utility>
#include "ota_manifest.h"

using std::min;
using String = std::string;
constexpr int MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY = -0x7880;
constexpr int HTTP_CODE_OK = 200;
constexpr char OTA_TRUSTED_ROOTS_PEM[] = "fixture";
enum { HTTPC_TE_IDENTITY, HTTPC_TE_CHUNKED };

struct Peer {
    std::deque<std::pair<uint32_t, String>> packets;
    uint32_t elapsed = 0, close_at = 120000, read_delay = 0;
    int length = -1, encoding = HTTPC_TE_IDENTITY, close_code = -80;
    size_t max_read = 8192;
    bool stuck = false, ended = false;
    String parsed;
} peer;

// Cross the 32-bit millis boundary during every long wait.
uint32_t millis() { return UINT32_MAX - 4000 + peer.elapsed; }
void delay(uint32_t ms) { peer.elapsed += ms; assert(peer.elapsed <= 305000); }

struct WiFiClientSecure {
    void setCACert(const char* roots) { assert(roots == OTA_TRUSTED_ROOTS_PEM); }
    void setHandshakeTimeout(unsigned seconds) { assert(seconds == 15); }
    int available() {
        if (!peer.packets.empty() && peer.packets.front().first <= peer.elapsed)
            return int(peer.packets.front().second.size());
        return peer.elapsed >= peer.close_at ? peer.close_code : 0;
    }
    int read(uint8_t* out, size_t n) {
        if (peer.stuck) return 0;
        peer.elapsed += peer.read_delay;
        n = min(n, peer.max_read);
        auto& bytes = peer.packets.front().second;
        assert(n <= bytes.size());
        memcpy(out, bytes.data(), n);
        bytes.erase(0, n);
        if (bytes.empty()) peer.packets.pop_front();
        return int(n);
    }
};

struct HTTPClient {
    WiFiClientSecure* _client = nullptr;
    int _size = peer.length, _transferEncoding = peer.encoding;
    uint16_t _tcpTimeout = 15000;
    int getSize() { return _size; }
    void end() { assert(!peer.ended); peer.ended = true; }
};
int open_https_with_redirects(HTTPClient& http, WiFiClientSecure& client, String&, char*, size_t) {
    http._client = &client;
    return HTTP_CODE_OK;
}
bool ota_manifest_parse(const char* body, size_t n, OtaManifest&, char*, size_t) {
    assert(peer.ended && peer.parsed.empty() && n && n <= OTA_MANIFEST_MAX_BYTES && !body[n]);
    peer.parsed.assign(body, n);
    return true;
}
#include "manifest.inc"

void expect(unsigned elapsed, const String& parsed = "", const char* failure = "manifest_read_failed") {
    OtaManifest manifest{};
    char error[64] = {};
    bool ok = download_manifest_from_url("https://example.invalid/", manifest, error, sizeof(error));
    assert(ok == !parsed.empty() && peer.parsed == parsed && peer.ended);
    assert(peer.elapsed == elapsed && (ok || strcmp(error, failure) == 0));
    peer = Peer{};
}

int main() {
    peer.length = 2;
    expect(15000);
    peer.length = 2;
    peer.packets = {{100, "{}"}};
    expect(100, "{}");
    peer.length = 3;
    peer.packets = {{8000, "{}"}};
    expect(23000);
    peer.length = 2;
    peer.packets = {{14000, "{"}, {28000, "}"}};
    expect(28000, "{}");
    peer.length = 2;
    peer.packets = {{15000, "{}"}};
    expect(15000, "{}");
    peer.length = 2;
    peer.packets = {{15001, "{}"}};
    expect(15000);
    peer.packets = {{0, "{}"}};
    peer.stuck = true;
    expect(15000);
    peer.length = 2;
    peer.packets = {{0, "{}"}};
    peer.read_delay = 15001;
    expect(15001);

    // Only a clean TLS close terminates an unknown-length body.
    for (int close : {-80, MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY}) {
        peer.packets = {{0, "{}"}};
        peer.close_at = 200;
        peer.close_code = close;
        expect(200, close == -80 ? "" : "{}");
        peer.length = 3;
        peer.packets = {{0, "{}"}};
        peer.close_at = 200;
        peer.close_code = close;
        expect(200);
    }
    peer.packets = {{0, "{}"}};
    expect(15000);

    const String chunked = "2\r\n{}\r\n0\r\n\r\n";
    for (size_t cut = 0; cut < chunked.size(); ++cut) {
        for (int close : {0, -80, MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY}) {
            peer.encoding = HTTPC_TE_CHUNKED;
            if (cut) peer.packets = {{0, chunked.substr(0, cut)}};
            peer.close_at = 200;
            peer.close_code = close;
            expect(close == 0 ? 15000 : 200);
        }
    }
    for (const char* tail : {"xyz\r\n", "0x0\r\n\r\n", "-0\r\n\r\n", "0 junk\r\n\r\n",
                             "0;\r\n\r\n", "0; \t\r\n\r\n", "0;=foo\r\n\r\n",
                             "0\r\n\n", "0\r\nBad trailer\r\n\r\n", "0\r\nX: t\n\r\n"}) {
        peer.encoding = HTTPC_TE_CHUNKED;
        peer.packets = {{0, String("2\r\n{}\r\n") + tail}};
        expect(0);
    }
    peer.encoding = HTTPC_TE_CHUNKED;
    peer.length = 2;
    peer.packets = {{0, chunked}};
    expect(0);
    peer.encoding = HTTPC_TE_CHUNKED;
    peer.max_read = 1;
    peer.packets = {{0, chunked}};
    expect(0, "{}");
    peer.encoding = HTTPC_TE_CHUNKED;
    peer.packets = {{0, "1;x=y\r\n"}, {12000, "{\r\n1\r\n}"}, {24000, "\r\n0\r\nX: t\r\n"}, {36000, "\r\n"}};
    expect(36000, "{}");
    peer.encoding = HTTPC_TE_CHUNKED;
    peer.packets = {{0, "2\r\n{}\r\n0 ; \t"}, {14000, "mode=ok\r\n\r\n"}};
    expect(14000, "{}");

    // A proxy can send only metadata before or after a valid body.
    // Accept buffered framing at the deadline but never wait past it.
    for (bool trailer : {false, true}) {
        for (unsigned end : {120000, 120001, 300000}) {
            peer.encoding = HTTPC_TE_CHUNKED;
            peer.close_at = 305000;
            peer.packets = {{0, trailer ? "2\r\n{}\r\n0\r\nX-Proxy: " : "2;proxy="}};
            for (unsigned t = 13000; t < end; t += 13000)
                peer.packets.emplace_back(t, "x");
            peer.packets.emplace_back(end, trailer ? "\r\n\r\n" : "\r\n{}\r\n0\r\n\r\n");
            expect(120000, end == 120000 ? "{}" : "");
        }
    }
    // Each payload restarts the framing allowance. A full transfer can
    // take longer, even with one byte per idle interval across millis wrap.
    peer.encoding = HTTPC_TE_CHUNKED;
    peer.close_at = 305000;
    unsigned arrival = 0;
    for (char c : String("1\r\n{\r\n1\r\n}\r\n0\r\n\r\n"))
        peer.packets.emplace_back(arrival += 15000, String(1, c));
    expect(arrival, "{}");

    // Include worst-case fragmentation, an overlong line and excess metadata.
    String tiny;
    for (int i = 0; i < 8192; ++i) tiny += "1\r\nx\r\n";
    const String full(8192, 'x');
    peer.encoding = HTTPC_TE_CHUNKED;
    peer.packets = {{0, tiny + "0\r\n\r\n"}};
    expect(0, full);
    peer.encoding = HTTPC_TE_CHUNKED;
    peer.packets = {{0, String(256, '0') + "\r\n\r\n"}};
    expect(0);
    peer.encoding = HTTPC_TE_CHUNKED;
    String trailers;
    for (int i = 0; i < 300; ++i) trailers += "X: " + String(200, 'a') + "\r\n";
    peer.packets = {{0, "2\r\n{}\r\n0\r\n" + trailers + "\r\n"}};
    expect(0);
    peer.encoding = HTTPC_TE_CHUNKED;
    peer.packets = {{0, "FFFFFFFFFFFFFFFFFFFF\r\n"}};
    expect(0, "", "manifest_too_large");

    peer.length = 8192;
    peer.packets = {{0, full}};
    expect(0, full);
    peer.length = 8193;
    expect(0, "", "manifest_too_large");
    peer.packets = {{0, full + "x"}};
    expect(0, "", "manifest_too_large");
    peer.encoding = HTTPC_TE_CHUNKED;
    peer.packets = {{0, "2000\r\n" + full + "\r\n1\r\n"}};
    expect(0, "", "manifest_too_large");
    peer.encoding = HTTPC_TE_CHUNKED;
    peer.packets = {{0, "2000\r\n" + full + "\r\n0\r\n\r\n"}};
    expect(0, full);
}
