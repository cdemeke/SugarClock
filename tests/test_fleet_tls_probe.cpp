#include <cassert>
#include "fleet_tls_probe.h"

int main() {
    using namespace fleet_tls_probe;
    static_assert(handshake_seconds == 8, "Keep the experiment bounded");
    Trace t;
    assert(t.tcp_start == -1 && t.tcp_ready == -1 && t.tls_elapsed == -1);
    t.start = UINT32_MAX - 100;
    t.tls_start = 2700;
    t.handshake(t.start + 7700, -1, true, 2);
    assert(t.tls_elapsed == 5000 && !t.waited_past_baseline);
    t.handshake(t.start + 7701, -1, true, 3);
    assert(t.waited_past_baseline && t.wait_state == 3);
    t.handshake(t.start + 8600, 0, false, 16);
    assert(t.tls_elapsed == 5900 && t.last_result == 0 && t.waited_past_baseline);
    // Success after a long blocking step alone does not prove a timeout.
    t = {};
    t.tls_start = 0;
    t.handshake(6000, 0, false, 16);
    assert(!t.waited_past_baseline && t.wait_state == -1);
    t.handshake(6200, -1234, false, 5);
    assert(t.last_result == -1234 && !t.waited_past_baseline);
}
