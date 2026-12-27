// Use the same low value, sampling phase and publication delay for each pair.
#define READING_TIMER_EXPERIMENT
#include "test_reading_timer.cpp"

static World scenario(int i, int interval, int cadence, bool priorFailure) {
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
    return w;
}

// Each task attempt here either succeeds or increments the raw failure count.
// The published count can discount one failure after a timing adjustment.
static size_t lastSuccess() {
    assert(failure_count > 0 && requests.size() > size_t(failure_count));
    return requests.size() - failure_count - 1;
}

static void compare(int interval, int cadence, bool priorFailure) {
    int both = 0, earlier = 0, later = 0, laterFixedSuccess = 0, sameSample = 0;
    int byCount = 0, belowBound = 0, shiftedEarlier = 0;
    double maxEarly = 0, maxLate = 0, minElapsed = NEVER, maxShift = 0;
    for (int i = 0; i < 10000; ++i) {
        const World w = scenario(i, interval, cadence, priorFailure);
        const Result fixed = run(w, w.outageFrom + 3600000, true);
        const double fixedGood = requests[lastSuccess()];
        const Result adaptive = run(w, w.outageFrom + 3600000, false);
        const size_t good = lastSuccess();
        const double adaptiveGood = requests[good];
        if (!fixed.soundingBefore || !adaptive.soundingBefore ||
            fixed.silentAt == NEVER || adaptive.silentAt == NEVER) continue;
        ++both;
        if (adaptive.silencedByFailures) {
            ++byCount;
            const double elapsed = adaptive.silentAt - adaptiveGood;
            minElapsed = min(elapsed, minElapsed);
            const double extra = reading_timer.moved ? requests[good + 1] - adaptiveGood : 0;
            if (elapsed < 5 * interval * 1000 + extra) ++belowBound;
        }

        // Boot a second fixed clock up to one interval later. Keep the same
        // wall-clock samples and failures, including whole-second timestamps.
        const double shift = floor(hash01(w.seed * 5 + 5) * interval) * 1000;
        World alt = w;
        alt.phase -= shift;
        alt.outageFrom -= shift;
        if (priorFailure) {
            alt.noTaskFrom -= shift;
            alt.noTaskTo -= shift;
        }
        const Result shifted = run(alt, alt.outageFrom + 3600000, true);
        assert(shifted.soundingBefore && shifted.silentAt != NEVER);
        const double advanceBy = fixed.silentAt - (shifted.silentAt + shift);
        if (advanceBy > 1100) {
            ++shiftedEarlier;
            maxShift = max(maxShift, advanceBy);
        }

        // Allow for whole-second timestamps in both directions.
        const double change = adaptive.silentAt - fixed.silentAt;
        if (change < -1100) {
            ++earlier;
            if (fixedGood > adaptiveGood) ++laterFixedSuccess;
            if (fixed.lastTimestamp == adaptive.lastTimestamp) ++sameSample;
            maxEarly = max(-change, maxEarly);
        } else if (change > 1100) {
            ++later;
            maxLate = max(change, maxLate);
        }
    }
    printf("interval=%d cadence=%d prior=%d both=%d earlier=%d earlier_by_max=%.2fs "
           "later=%d later_by_max=%.2fs ", interval, cadence, priorFailure, both,
           earlier, maxEarly / 1000, later, maxLate / 1000);
    printf("earlier_with_later_fixed_success=%d earlier_same_sample=%d "
           "fixed_shift_earlier=%d fixed_shift_max=%.2fs by_count=%d by_age=%d",
           laterFixedSuccess, sameSample, shiftedEarlier, maxShift / 1000, byCount, both - byCount);
    if (byCount) printf(" min_elapsed=%.3fs below_bound=%d", minElapsed / 1000, belowBound);
    puts("");
}

// Place each schedule's first failed request exactly at rollover, with
// adjacent ticks as controls. The zero sentinel also exists on main.
static void rollover(bool fixed) {
    World w = scenario(5, 60, 60, false);
    run(w, w.outageFrom + 3600000, fixed);
    const uint32_t firstFailure = uint32_t(requests[lastSuccess() + 1]);
    for (int offset : {-1, 0, 1}) {
        w.bootMillis = uint32_t(offset) - firstFailure;
        const Result r = run(w, w.outageFrom + 3600000, fixed);
        const size_t good = lastSuccess();
        assert(uint32_t(requests[good + 1]) + w.bootMillis == uint32_t(offset));
        assert(r.silencedByFailures);
        printf("fixed=%d rollover_offset=%dms retry=%.3fs elapsed=%.3fs\n", fixed, offset,
               (requests[good + 2] - requests[good + 1]) / 1000,
               (r.silentAt - requests[good]) / 1000);
    }
}

// The fixture assigns network contention in 20-second windows. Keep the
// same seed and boot time on both sides so the occupied windows match.
static void busyOutage(double contention) {
    int earlier = 0, later = 0, both = 0, newer = 0;
    double mostEarly = 0;
    for (int i = 0; i < 10000; ++i) {
        World w = scenario(i, 300, 300, true);
        w.contention = contention;
        const Result fixed = run(w, w.outageFrom + 3600000, true);
        const Result adaptive = run(w, w.outageFrom + 3600000, false);
        if (!fixed.soundingBefore || !adaptive.soundingBefore ||
            fixed.silentAt == NEVER || adaptive.silentAt == NEVER) continue;
        ++both;
        const double advanceBy = fixed.silentAt - adaptive.silentAt;
        if (advanceBy > 1100) {
            ++earlier;
            mostEarly = max(mostEarly, advanceBy);
            if (fixed.lastTimestamp > adaptive.lastTimestamp) ++newer;
        }
        if (advanceBy < -1100) ++later;
    }
    printf("interval=300 cadence=300 prior=1 busy=%.0f%% both=%d earlier=%d "
           "earlier_by_max=%.2fs earlier_with_newer_fixed_reading=%d later=%d\n",
           contention * 100, both, earlier, mostEarly / 1000, newer, later);
}

int main() {
    cfg.stale_timeout_min = 20;
    for (double busy : {0.03, 0.10}) busyOutage(busy);
    for (bool fixed : {true, false}) rollover(fixed);
    for (int interval : {60, 300})
        for (int cadence : {60, 300})
            for (bool prior : {false, true}) compare(interval, cadence, prior);
}
