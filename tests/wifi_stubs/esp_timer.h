#pragma once
#include <cstdint>

extern uint64_t sim_now;
inline int64_t esp_timer_get_time() { return int64_t(sim_now) * 1000; }
