// Use the same low value, sampling phase and publication delay for each pair.
#define READING_TIMER_EXPERIMENT
#include "test_reading_timer.cpp"

static void compare(int interval, int cadence, bool priorFailure) {
    int both = 0, earlier = 0, later = 0;
    double maxEarly = 0, maxLate = 0;
    for (int i = 0; i < 10000; ++i) {
        World w;
        w.seed = i + 313;
        w.source = i % 2 ? 3 : 0;
        w.interval = interval;
        w.cadence = 1000.0 * cadence;
        w.phase = -w.cadence * hash01(w.seed * 5 + 1);
        w.publish = 2000 + 43000 * hash01(w.seed * 5 + 2);
        w.outageFrom = 3600000 + 600000 * hash01(w.seed * 5 + 3);
        if (priorFailure) {
            // Task creation fails for one interval, ending zero to one
            // interval before the network goes down.
            w.noTaskFrom = w.outageFrom - (1 + hash01(w.seed * 5 + 4)) * interval * 1000.0;
            w.noTaskTo = w.noTaskFrom + interval * 1000.0;
        }
        cfg.stale_timeout_min = 20;
        const Result fixed = run(w, w.outageFrom + 3600000, true);
        const Result adaptive = run(w, w.outageFrom + 3600000, false);
        if (!fixed.soundingBefore || !adaptive.soundingBefore ||
            fixed.silentAt == NEVER || adaptive.silentAt == NEVER) continue;
        ++both;
        // Allow for whole-second timestamps in both directions.
        const double change = adaptive.silentAt - fixed.silentAt;
        if (change < -1100) {
            ++earlier;
            maxEarly = max(-change, maxEarly);
        } else if (change > 1100) {
            ++later;
            maxLate = max(change, maxLate);
        }
    }
    printf("interval=%d cadence=%d prior=%d both=%d earlier=%d earlier_by_max=%.2fs "
           "later=%d later_by_max=%.2fs\n", interval, cadence, priorFailure, both,
           earlier, maxEarly / 1000, later, maxLate / 1000);
}

int main() {
    for (int interval : {60, 300})
        for (int cadence : {60, 300})
            for (bool prior : {false, true}) compare(interval, cadence, prior);
}
