#if SUGARCLOCK_FLEET_TLS_PROBE
#include "fleet_tls_probe.h"
#include <Arduino.h>
#include <atomic>
#include <lwip/sockets.h>
#include <mbedtls/ssl.h>

// Linker wrappers are present only in the USB probe. Fleet serializes its
// visits. Other tasks call the original functions without touching the trace.
namespace {
std::atomic<TaskHandle_t> owner{nullptr};
fleet_tls_probe::Trace trace;
bool tracing() {
    TaskHandle_t task = owner.load();
    return task && task == xTaskGetCurrentTaskHandle();
}
}

namespace fleet_tls_probe {
void begin() {
    trace = {};
    trace.start = millis();
    owner.store(xTaskGetCurrentTaskHandle());
}

void finish(int http_code) {
    owner.store(nullptr);
    const uint32_t post_ms = millis() - trace.start;
    Serial.printf("[FLEET TLS] tcp_start=%ld tcp_ready=%ld tls_start=%ld tls_ms=%ld "
                  "wait_state=%d waited_past_5s=%d tls_rc=%d post_ms=%lu http=%d\n",
                  long(trace.tcp_start), long(trace.tcp_ready), long(trace.tls_start),
                  long(trace.tls_elapsed), trace.wait_state, int(trace.waited_past_baseline),
                  trace.last_result, static_cast<unsigned long>(post_ms), http_code);
}
}

extern "C" {
int __real_lwip_connect(int, const struct sockaddr*, socklen_t);
int __wrap_lwip_connect(int fd, const struct sockaddr* address, socklen_t length) {
    if (tracing()) trace.tcp_start = millis() - trace.start;
    return __real_lwip_connect(fd, address, length);
}

int __real_lwip_getsockopt(int, int, int, void*, socklen_t*);
int __wrap_lwip_getsockopt(int fd, int level, int option, void* value, socklen_t* length) {
    int rc = __real_lwip_getsockopt(fd, level, option, value, length);
    if (rc == 0 && level == SOL_SOCKET && option == SO_ERROR && tracing() &&
        trace.tcp_ready < 0 && *length == sizeof(int) && *static_cast<int*>(value) == 0)
        trace.tcp_ready = millis() - trace.start;
    return rc;
}

int __real_mbedtls_ssl_handshake(mbedtls_ssl_context*);
int __wrap_mbedtls_ssl_handshake(mbedtls_ssl_context* ssl) {
    if (!tracing()) return __real_mbedtls_ssl_handshake(ssl);
    if (trace.tls_start < 0) trace.tls_start = millis() - trace.start;
    int rc = __real_mbedtls_ssl_handshake(ssl);
    bool waiting = rc == MBEDTLS_ERR_SSL_WANT_READ || rc == MBEDTLS_ERR_SSL_WANT_WRITE;
    trace.handshake(millis(), rc, waiting, ssl->state);
    return rc;
}
}
#endif
