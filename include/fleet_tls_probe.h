#pragma once

#include <stdint.h>

namespace fleet_tls_probe {
constexpr unsigned baseline_ms = 5000;
constexpr unsigned handshake_seconds = 8;

// One check-in, expressed in offsets from HTTP POST. -1 means unobserved.
// The SDK tests the deadline only on WANT_READ / WANT_WRITE, not on success.
struct Trace {
    uint32_t start = 0;
    int32_t tcp_start = -1;
    int32_t tcp_ready = -1;
    int32_t tls_start = -1;
    int32_t tls_elapsed = -1;
    int last_result = 0;
    int wait_state = -1;
    bool waited_past_baseline = false;

    void handshake(uint32_t now, int result, bool waiting, int state) {
        tls_elapsed = (now - start) - tls_start;
        last_result = result;
        if (waiting) {
            wait_state = state;
            if (tls_elapsed > static_cast<int32_t>(baseline_ms)) waited_past_baseline = true;
        }
    }
};

void begin();
void finish(int http_code);
}
