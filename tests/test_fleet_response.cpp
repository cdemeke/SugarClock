// The synthetic peer starts just after POST returns the response headers.
#include <algorithm>
#include <cassert>
#include <cctype>
#include <cerrno>
#include <cstdint>
#include <cstring>
#include <deque>
#include <string>
#include <utility>

#define SUGARCLOCK_FLEET_ALLOW_INSECURE 1
#define SUGARCLOCK_FLEET_BASE_URL "https://example.invalid"
#define SUGARCLOCK_VERSION "host"
constexpr char OTA_TRUSTED_ROOTS_PEM[] = "test roots", credential[] = "test";
constexpr int MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY = -0x7880;
enum { HTTPC_TE_IDENTITY, HTTPC_TE_CHUNKED };
enum { MSG_PEEK = 1, MSG_DONTWAIT = 2 };

struct Peer {
    std::deque<std::pair<uint32_t, std::string>> fragments;
    int length = -1, status = 200, encoding = HTTPC_TE_IDENTITY;
    uint32_t elapsed = 0, close_at = UINT32_MAX, read_cost = 0;
    bool reset = false, stuck = false, read_error = false;
    size_t max_read = 8192;
    size_t allocation_limit = 8192;
    unsigned posts = 0, ends = 0;
} peer;

uint32_t millis() { return UINT32_MAX - 2000 + peer.elapsed; }
void delay(unsigned ms) { peer.elapsed += ms; assert(peer.elapsed <= 310000); }

struct String : std::string {
    using std::string::string;
    String(std::string value) : std::string(value) {}
    bool startsWith(const char* prefix) const { return find(prefix) == 0; }
    bool concat(const char* data, size_t size) {
        assert(data[size] == 0 && length() + size <= 8192);
        if (length() + size > peer.allocation_limit) return false;
        append(data, size);
        return true;
    }
};

struct WiFiClient {
    int fd() const { return 42; }
    int available() const {
        if (!peer.fragments.empty() && peer.fragments.front().first <= peer.elapsed)
            return int(peer.fragments.front().second.size());
        if (secure && peer.elapsed >= peer.close_at)
            return peer.reset ? -80 : MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY;
        return 0;
    }
    int read(uint8_t* data, size_t size) {
        peer.elapsed += peer.read_cost;
        if (peer.stuck) return 0;  // positive availability, no progress
        if (peer.read_error) return -80;
        auto& bytes = peer.fragments.front().second;
        assert(size <= bytes.size());
        size = std::min(size, peer.max_read);
        memcpy(data, bytes.data(), size);
        bytes.erase(0, size);
        if (bytes.empty()) peer.fragments.pop_front();
        return int(size);
    }
    bool secure = false;
};

int recv(int fd, void*, size_t n, int flags) {
    assert(fd == 42 && n == 1 && flags == (MSG_PEEK | MSG_DONTWAIT));
    if (peer.elapsed >= peer.close_at && !peer.reset) return 0;
    errno = peer.elapsed >= peer.close_at ? ECONNRESET : EWOULDBLOCK;
    return -1;
}

struct WiFiClientSecure : WiFiClient {
    void setCACert(const char* roots) { assert(roots == OTA_TRUSTED_ROOTS_PEM); secure = true; }
    void setHandshakeTimeout(unsigned seconds) { assert(seconds == 5 || seconds == 8 || seconds == 10); }
    int lastError(char*, size_t) { return 0; }
};

unsigned fleet_handshake_timeout_seconds(const char* path, uint32_t timeout_ms) {
    unsigned base = timeout_ms >= 1000 ? timeout_ms / 1000U : 1U;
    return (path && strcmp(path, "/device/v1/check-in") == 0 && base < 8U) ? 8U : base;
}

struct HTTPClient {
    WiFiClient* _client = nullptr;
    bool _secure = false;
    int _size = peer.length, _transferEncoding = peer.encoding;
    uint32_t _tcpTimeout = 0;
    bool begin(WiFiClient& client, const String& url) {
        _client = &client;
        _secure = client.secure;
        assert(_secure == url.startsWith("https://"));
        return true;
    }
    void setTimeout(unsigned ms) { _tcpTimeout = ms; }
    void setConnectTimeout(unsigned) {}
    void setUserAgent(const String&) {}
    void addHeader(const char*, const String&) {}
    int POST(uint8_t*, size_t) { ++peer.posts; return peer.status; }
    void end() { ++peer.ends; }
};
#include "fleet_post.inc"

void expect(int status, uint32_t elapsed, const std::string& body = "", bool plain = false,
            unsigned timeout = 5000) {
    String response;
    int code = plain ? post_json_to_base("http://example.invalid", "/", "{}", response, timeout)
                     : post_json("/device/v1/check-in", "{}", response, timeout);
    assert(code == status && response == body && peer.elapsed == elapsed);
    assert(peer.posts == 1 && peer.ends == 1);
    peer = Peer{};
}

int main() {
    const std::string command = R"({"commands":[{"type":"notify"}]})";
    for (bool plain : {false, true}) {
        // available() can advertise more bytes than read() actually copies.
        peer.max_read = 3;
        peer.fragments = {{0, command}};
        peer.length = int(command.size());
        expect(200, 0, command, plain);
        peer.max_read = 1;
        peer.fragments = {{0, "2\r\n{}\r\n0\r\n\r\n"}};
        peer.encoding = HTTPC_TE_CHUNKED;
        expect(200, 0, "{}", plain);
        peer.fragments = {{0, command}};
        peer.read_error = true;
        expect(-1, 0, "", plain);
        // Even a clean close after valid JSON can't satisfy a longer length.
        peer.max_read = 3;
        peer.fragments = {{0, command}};
        peer.length = int(command.size()) + 1;
        peer.close_at = 200;
        expect(-1, 200, "", plain);
        peer.fragments = {{0, command}};
        peer.length = int(command.size()) + 1;
        expect(-1, 5000, "", plain);
        // The pinned TLS SDK also reports zero availability for a bare FIN.
        peer.fragments = {{0, command}};
        expect(-1, 5000, "", plain);
        peer.fragments = {{0, command}};
        peer.close_at = 200;
        peer.reset = true;
        expect(-1, 200, "", plain);
        peer.fragments = {{0, command}};
        peer.close_at = 200;
        expect(200, 200, command, plain);
        peer.fragments = {{0, "1\r\na\r\n0\r\n\r\n"}};
        peer.encoding = HTTPC_TE_CHUNKED;
        expect(200, 0, "a", plain);
    }

    peer.length = 4;
    peer.fragments = {{0,"a"}, {4000,"b"}, {8000,"c"}, {12000,"d"}};
    expect(200, 12000, "abcd");
    for (unsigned time : {4999, 5000, 5001}) {
        peer.length = 1;
        peer.fragments = {{time, "a"}};
        if (time <= 5000) expect(200, time, "a");
        else expect(-1, 5000);
    }
    peer.length = 1;
    peer.fragments = {{0, "a"}};
    peer.read_cost = 5001;
    expect(-1, 5001);
    peer.fragments = {{0, "a"}};
    peer.stuck = true;
    expect(-1, 5000);
    peer.length = 2;
    peer.fragments = {{2500, "a"}};
    expect(-1, 12500, "", false, 10000);
    peer.length = 2;
    peer.fragments = {{0, "a"}};
    peer.close_at = 100;
    expect(-1, 100);
    peer.status = 401;
    peer.length = 3;
    peer.fragments = {{0, "bad"}};
    expect(401, 0, "bad");
    peer.status = 503;
    peer.length = 3;
    expect(-1, 5000);
    peer.status = 204;
    expect(204, 0);

    peer.encoding = HTTPC_TE_CHUNKED;
    peer.length = 2;
    peer.fragments = {{0, "2\r\n{}\r\n0\r\n\r\n"}};
    expect(-1, 0);
    const std::string chunk = "2\r\n{}\r\n0\r\n\r\n";
    for (size_t i = 0; i < chunk.size(); ++i) {
        for (uint32_t close : {UINT32_MAX, 200U}) {
            peer.encoding = HTTPC_TE_CHUNKED;
            if (i) peer.fragments = {{0, chunk.substr(0, i)}};
            peer.close_at = close;
            expect(-1, close == UINT32_MAX ? 5000 : close);
        }
    }
    // Never accept a valid JSON prefix when the zero chunk or trailers
    // are malformed, even if another blank line eventually arrives.
    for (const auto* tail : {"0;\r\n\r\n", "0\r\nBad trailer\r\n\r\n", "0\r\n: value\r\n\r\n",
                            "0\r\nX: bad\x01value\r\n\r\n", "0\r\n1\r\nx\r\n0\r\n\r\n"}) {
        peer.encoding = HTTPC_TE_CHUNKED;
        peer.fragments = {{0, std::string("2\r\n{}\r\n") + tail}};
        expect(-1, 0);
    }
    peer.encoding = HTTPC_TE_CHUNKED;
    peer.fragments = {{0, "2 ;name=value\r"}, {4000,"\n{}"}, {8000,"\r\n0\r\nX: y\r\n"}, {12000,"\r\n"}};
    expect(200, 12000, "{}");
    peer.encoding = HTTPC_TE_CHUNKED;
    peer.fragments = {{0, "2; ext=ok\r\n{}\r\n0\r\nX-1:"}, {4500, "\tvalue\r\nX-2:\r\n\r\n"}};
    expect(200, 4500, "{}");
    // A peer can keep a tiny response open by trickling only metadata.
    // Exercise both sides of the payload, including a valid-looking prefix.
    for (bool plain : {false, true}) {
        for (const char* prefix : {"2;ext=", "2\r\n{}\r\n0\r\nX-Request: "}) {
            peer.encoding = HTTPC_TE_CHUNKED;
            peer.fragments = {{0, prefix}};
            for (unsigned t = 4000; t <= 300000; t += 4000)
                peer.fragments.emplace_back(t, "x");
            peer.close_at = 301000;
            expect(-1, 40000, "", plain);
        }
    }
    // The framing budget restarts at each payload. Even if each byte
    // takes a whole idle interval, normal chunk boundaries still fit.
    peer.encoding = HTTPC_TE_CHUNKED;
    unsigned arrival = 0;
    for (char c : std::string("1\r\n{\r\n1\r\n}\r\n0\r\n\r\n"))
        peer.fragments.emplace_back(arrival += 5000, std::string(1, c));
    expect(200, arrival, "{}");
    // Update authorization uses a longer idle timeout. Accept all bytes
    // already buffered at the framing deadline, but never a later terminator.
    for (unsigned end : {80000, 80001}) {
        peer.encoding = HTTPC_TE_CHUNKED;
        peer.fragments = {{0, "2\r\n{}\r\n0\r\nX: "}};
        for (unsigned t = 9000; t <= 72000; t += 9000)
            peer.fragments.emplace_back(t, "x");
        peer.fragments.emplace_back(end, "\r\n\r\n");
        if (end == 80000) expect(200, 80000, "{}", false, 10000);
        else expect(-1, 80000, "", false, 10000);
    }
    for (const auto* invalid : {"FFFFFFFFFFFFFFFF", "2001", "z\r\n", "1\r\naZZ", "0\r\n\n"}) {
        peer.encoding = HTTPC_TE_CHUNKED;
        peer.fragments = {{0, invalid}};
        expect(-1, 0);
    }
    peer.encoding = HTTPC_TE_CHUNKED;
    peer.fragments = {{0, std::string(50000, '0')}};
    expect(-1, 0);
    const std::string full(8192, 'x');
    peer.length = 8192;
    peer.fragments = {{0, full}};
    expect(200, 0, full);
    peer.length = INT32_MAX;
    expect(-1, 0);
    peer.fragments = {{0, full + "x"}};
    expect(-1, 0);
    peer.encoding = HTTPC_TE_CHUNKED;
    peer.fragments = {{0, "2000\r\n" + full + "\r\n1\r\nx\r\n0\r\n\r\n"}};
    expect(-1, 0);
    peer.length = 8192;
    peer.fragments = {{0, full}};
    peer.allocation_limit = 256;
    expect(-1, 0);
}
