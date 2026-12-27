#include "provider_http.h"
#include <StreamString.h>
#include <climits>
#include <cstring>
#include <mbedtls/ssl.h>

namespace {
// Arduino ESP32 2.0.17 checks connected() and available() indefinitely
// between payload reads. Interpose only while its decoder runs, counting
// actual bytes read, never a successful poll, as progress.
class BodyStream final : public WiFiClient {
    WiFiClient& source;
    const uint32_t idleMs;
    uint32_t lastRead = millis();
    bool ended = false;
    bool cleanClose = false;

    // writeToStream reads chunk-size lines with readStringUntil, everything
    // else with readBytes. strtol treats garbage and a partial "0" as EOF.
    struct ChunkLine {
        unsigned size = 0;
        bool digit = false, cr = false;
        bool space = false, extension = false;
    } line;
    unsigned declared = 0;
    bool terminal = false;

    // The SDK stops at the zero size and disconnects. Require the blank
    // line after any trailers before it does so. Keep Stream's framing
    // timeout and discard trailer fields without buffering them.
    bool finishTrailers() {
        enum { Start, Name, Value } state = Start;
        uint8_t c;
        while (source.readBytes(&c, 1) == 1) {
            if (c == '\r') {
                if (source.readBytes(&c, 1) != 1 || c != '\n') return false;
                if (state == Start) return true;
                // A second chunk after the zero size isn't a trailer.
                if (state != Value) return false;
                state = Start;
            } else if (state == Value) {
                if ((c < ' ' && c != '\t') || c == 127) return false;
            } else if (c == ':' && state == Name) {
                state = Value;
            } else if (isalnum(c) || (c && strchr("!#$%&'*+-.^_`|~", c))) {
                state = Name;
            } else {
                return false;
            }
        }
        return false;
    }

public:
    BodyStream(WiFiClient& client, uint32_t timeout) : source(client), idleMs(timeout) {}

    int available() override {
        if (ended) return 0;
        // A poll during an unfinished size line means readStringUntil
        // timed out but strtol still found a positive prefix.
        if (line.digit || uint32_t(millis() - lastRead) >= idleMs) {
            stop();
            return 0;
        }
        const int n = source.available();
        if (n >= 0) return n;
        // WiFiClientSecure::available stops the socket on a TLS error,
        // including the peer's close_notify. Never cast an error to size_t.
        ended = true;
        cleanClose = n == MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY;
        return 0;
    }

    // HTTPClient::connected always calls available first. Another TLS probe
    // here could swallow the close_notify of a close-delimited response.
    uint8_t connected() override { return !ended; }
    void stop() override { ended = true; source.stop(); }
    void flush() override { source.flush(); }

    size_t readBytes(uint8_t* buf, size_t len) override {
        // Arduino 2.0.17 caps payload reads at available() and accepts
        // short reads. Keep its timed read for the two-byte chunk CRLF.
        if (len > 2) {
            const int n = source.read(buf, len);
            if (n <= 0) {
                // Match the decoder's idle poll without claiming progress.
                delay(1);
                return 0;
            }
            lastRead = millis();
            return size_t(n);
        }
        const size_t n = source.readBytes(buf, len);
        if (n) lastRead = millis();
        return n;
    }

    int read() override {
        const int c = source.read();
        if (c < 0) return c;
        lastRead = millis();
        if (c == '\n') {
            if (!line.cr || !line.digit) return rejectLine();
            declared += line.size;
            if (!line.size) terminal = finishTrailers();
            line = {};
        } else if (line.cr) {
            return rejectLine();
        } else if (c == '\r') {
            line.cr = true;
        } else if (c == ';') {
            line.extension = true;
        } else if (c == ' ' || c == '\t') {
            line.space = true;  // Optional whitespace before extensions.
        } else if (!line.extension) {
            if (line.space || !isxdigit(c)) return rejectLine();
            const unsigned digit = isdigit(c) ? c - '0' : tolower(c) - 'a' + 10;
            // The SDK adds each parsed size to a signed int before it
            // reads any payload. Don't pass a digit that would overflow it.
            if (line.size > INT_MAX / 16 || line.size * 16 + digit > INT_MAX - declared)
                return rejectLine();
            line.size = line.size * 16 + digit;
            line.digit = true;
        }
        return c;
    }

    int rejectLine() {
        stop();
        return '\n';  // End readStringUntil without passing the offending byte.
    }

    bool complete(bool chunked, int length, int written) const {
        if (chunked) return terminal && declared == unsigned(written);
        return length < 0 ? cleanClose : written == length;
    }
};
} // namespace

String ProviderHTTPClient::getString() {
    const int length = getSize();
    if (length == 0 || length < -1 || !connected()) return "";
    StreamString body;
    if (length > 0 && !body.reserve(size_t(length) + 1)) return "";

    WiFiClient* transport = _client;
    BodyStream stream(*transport, _tcpTimeout);
    _client = &stream;
    const int written = writeToStream(&body);
    _client = transport;

    if (written < 0 || size_t(written) != body.length() ||
        !stream.complete(_transferEncoding == HTTPC_TE_CHUNKED, length, written)) return "";
    return body;
}
