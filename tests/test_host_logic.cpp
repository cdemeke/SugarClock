#include "ota_policy.h"
#include "fleet_policy.h"
#include "double_click_detector.h"
#include "semver.h"
#include "libre_session.h"
#include "libre_patient.h"
#include "config_manager.h"

#include <assert.h>
#include <string.h>
#include <thread>
#include <future>

// Fake LibreLinkUp server for driving LibreSession through whole poll cycles
struct FakeLibre : public LibreTransport {
    int logins = 0;
    int reads = 0;
    LibreAuthResult login_result = LIBRE_AUTH_OK;
    LibreReadResult read_result = LIBRE_READ_OK;
    int unauthorized_reads_left = 0;  // refuse this many reads first
    int glucose = 131;
    int arrow = 3;
    const char* timestamp = "9/10/2026 6:40:00 PM";

    LibreAuthResult login() override { logins++; return login_result; }
    LibreReadResult read_latest(LibreRawReading& out) override {
        reads++;
        if (unauthorized_reads_left > 0) { unauthorized_reads_left--; return LIBRE_READ_UNAUTHORIZED; }
        if (read_result != LIBRE_READ_OK) return read_result;
        out.glucose = glucose;
        out.trend_arrow = arrow;
        strncpy(out.factory_timestamp, timestamp, sizeof(out.factory_timestamp) - 1);
        return LIBRE_READ_OK;
    }
};

static const uint32_t LIBRE_TS = 1789065600UL;  // 9/10/2026 6:40:00 PM UTC
static const uint32_t MIN_MS = 60UL * 1000UL;

static void test_libre_timestamps_and_trends() {
    assert(libre_parse_timestamp("9/10/2026 6:40:00 PM") == LIBRE_TS);
    assert(libre_parse_timestamp("1/1/2026 12:05:09 AM") == 1767225909UL);
    assert(libre_parse_timestamp("12/31/2025 12:00:00 PM") == 1767182400UL);
    assert(libre_parse_timestamp("2/29/2028 11:59:59 PM") == 1835481599UL);
    assert(libre_parse_timestamp("9/10/2026 18:40:00") == LIBRE_TS);    // 24-hour form
    assert(libre_parse_timestamp("9/10/2026 6:40:00 PM \t") == LIBRE_TS);
    assert(libre_parse_timestamp("1/1/2040 12:00:00 AM") == 2208988800UL);
    assert(libre_parse_timestamp("") == 0);
    assert(libre_parse_timestamp(nullptr) == 0);
    assert(libre_parse_timestamp("garbage") == 0);
    assert(libre_parse_timestamp("13/10/2026 6:40:00 PM") == 0);         // month
    assert(libre_parse_timestamp("2/30/2026 6:40:00 PM") == 0);          // day
    assert(libre_parse_timestamp("2/29/2026 6:40:00 PM") == 0);          // not a leap year
    assert(libre_parse_timestamp("9/10/2026 13:40:00 PM") == 0);         // 12-hour range
    assert(libre_parse_timestamp("9/10/2026 6:61:00 PM") == 0);
    assert(libre_parse_timestamp("9/10/2026 6:40:00 XM") == 0);
    assert(libre_parse_timestamp("9/10/2026 6:40:00 PMgarbage") == 0);
    assert(libre_parse_timestamp("9/10/2026 6:40:00 PM +0500") == 0);
    assert(libre_parse_timestamp("9/10/1999 6:40:00 PM") == 0);

    assert(libre_map_trend(1) == TREND_FALLING);
    assert(libre_map_trend(3) == TREND_FLAT);
    assert(libre_map_trend(5) == TREND_RISING);
    assert(libre_map_trend(0) == TREND_UNKNOWN);

    uint32_t age = 0;
    assert(libre_check_freshness(LIBRE_TS, false, LIBRE_TS + 60, &age) == LIBRE_CLOCK_UNSYNCED);
    assert(libre_check_freshness(0, true, LIBRE_TS, &age) == LIBRE_BAD_TIMESTAMP);
    assert(libre_check_freshness(LIBRE_TS + 6 * 60, true, LIBRE_TS, &age) == LIBRE_BAD_TIMESTAMP);
    assert(libre_check_freshness(LIBRE_TS + 60, true, LIBRE_TS, &age) == LIBRE_FRESH && age == 0);
    assert(libre_check_freshness(LIBRE_TS, true, LIBRE_TS + 600, &age) == LIBRE_FRESH && age == 600);
    assert(libre_check_freshness(LIBRE_TS, true, LIBRE_TS + 601, &age) == LIBRE_STALE && age == 601);
}

// Regression: a day-old reading was accepted for 120 polls while the clock was
// unsynchronized, and missing timestamps skipped the freshness check entirely.
static void test_libre_stale_readings_are_never_fresh() {
    const uint32_t day_later = LIBRE_TS + 24UL * 3600UL;

    {   // Clock never synchronized: nothing is accepted and no credentials are sent
        FakeLibre server; LibreSession session;
        for (int i = 0; i < 120; i++) {
            LibreResult r = session.fetch(server, 1000 + i * MIN_MS, false, 0);
            assert(r.status == LIBRE_FETCH_CLOCK_UNSYNCED);
        }
        assert(server.logins == 0 && server.reads == 0);
    }
    {   // Synchronized clock: the day-old reading is stale on every poll
        FakeLibre server; LibreSession session;
        for (int i = 0; i < 120; i++) {
            LibreResult r = session.fetch(server, 1000 + i * MIN_MS, true, day_later + i * 60);
            assert(r.status == LIBRE_FETCH_STALE);
            assert(r.age_sec >= 24UL * 3600UL);
        }
        assert(server.logins == 1);  // token reused, not re-authenticating each poll
    }
    {   // Missing, malformed and future timestamps are rejected, not trusted
        const char* bad[] = {"", "not a date", "2/30/2026 6:40:00 PM", "9/11/2026 6:40:00 PM"};
        for (const char* ts : bad) {
            FakeLibre server; LibreSession session;
            server.timestamp = ts;
            for (int i = 0; i < 120; i++) {
                LibreResult r = session.fetch(server, 1000 + i * MIN_MS, true, LIBRE_TS + 60);
                assert(r.status == LIBRE_FETCH_BAD_TIMESTAMP);
            }
        }
    }
    {   // A fresh reading is accepted with its real age
        FakeLibre server; LibreSession session;
        LibreResult r = session.fetch(server, 1000, true, LIBRE_TS + 90);
        assert(r.status == LIBRE_FETCH_OK && r.glucose == 131 && r.trend == TREND_FLAT);
        assert(r.timestamp == LIBRE_TS && r.age_sec == 90);
    }
}

// Regression: login succeeded but connections kept returning 403, so the
// device re-authenticated on every poll (20 logins in five minutes).
static void test_libre_authorization_failures_back_off() {
    const uint32_t poll = 15UL * 1000UL;  // minimum poll interval

    {   // Connections always refused: one login in the first five minutes
        FakeLibre server; LibreSession session;
        server.read_result = LIBRE_READ_UNAUTHORIZED;
        for (uint32_t t = 0; t < 5 * MIN_MS; t += poll) {
            LibreResult r = session.fetch(server, t, true, LIBRE_TS + 60);
            assert(r.status == (t == 0 ? LIBRE_FETCH_REJECTED : LIBRE_FETCH_BACKOFF));
        }
        assert(server.logins == 1);
        // ...and the backoff keeps growing: attempts at 0, 5, 15 and 35 minutes
        for (uint32_t t = 5 * MIN_MS; t < 60 * MIN_MS; t += poll) {
            session.fetch(server, t, true, LIBRE_TS + 60);
        }
        assert(server.logins == 4);
        assert(session.consecutive_rejections() == 4);
    }
    {   // Rejected logins (bad password) back off the same way
        FakeLibre server; LibreSession session;
        server.login_result = LIBRE_AUTH_REJECTED;
        for (uint32_t t = 0; t < 5 * MIN_MS; t += poll) session.fetch(server, t, true, LIBRE_TS + 60);
        assert(server.logins == 1 && server.reads == 0);
    }
    {   // An expired cached token gets one fresh login within the same poll
        FakeLibre server; LibreSession session;
        assert(session.fetch(server, 0, true, LIBRE_TS + 60).status == LIBRE_FETCH_OK);
        server.unauthorized_reads_left = 1;
        LibreResult r = session.fetch(server, MIN_MS, true, LIBRE_TS + 120);
        assert(r.status == LIBRE_FETCH_OK);
        assert(server.logins == 2 && session.consecutive_rejections() == 0);
    }
    {   // A successful read resets the backoff to its minimum
        FakeLibre server; LibreSession session;
        server.read_result = LIBRE_READ_UNAUTHORIZED;
        session.fetch(server, 0, true, LIBRE_TS + 60);                  // rejection 1
        session.fetch(server, 5 * MIN_MS, true, LIBRE_TS + 60);         // rejection 2
        assert(session.consecutive_rejections() == 2);
        server.read_result = LIBRE_READ_OK;
        assert(session.fetch(server, 15 * MIN_MS, true, LIBRE_TS + 60).status == LIBRE_FETCH_OK);
        assert(session.consecutive_rejections() == 0);
        server.unauthorized_reads_left = 2;                              // refused before and after re-login
        LibreResult r = session.fetch(server, 16 * MIN_MS, true, LIBRE_TS + 60);
        assert(r.status == LIBRE_FETCH_REJECTED && r.retry_in_ms == LIBRE_BACKOFF_MIN_MS);
    }
    {   // Rate limiting backs off but keeps the token
        FakeLibre server; LibreSession session;
        assert(session.fetch(server, 0, true, LIBRE_TS + 60).status == LIBRE_FETCH_OK);
        server.read_result = LIBRE_READ_REJECTED;
        assert(session.fetch(server, MIN_MS, true, LIBRE_TS + 60).status == LIBRE_FETCH_REJECTED);
        server.read_result = LIBRE_READ_OK;
        assert(session.fetch(server, 6 * MIN_MS, true, LIBRE_TS + 60).status == LIBRE_FETCH_OK);
        assert(server.logins == 1);
    }
    {   // Only an actual credential change lifts the backoff
        FakeLibre server; LibreSession session;
        server.login_result = LIBRE_AUTH_REJECTED;
        session.fetch(server, 0, true, LIBRE_TS + 60);
        session.reset();
        server.login_result = LIBRE_AUTH_OK;
        assert(session.fetch(server, poll, true, LIBRE_TS + 60).status == LIBRE_FETCH_OK);
    }
    {   // Backoff survives millis() wrapping
        FakeLibre server; LibreSession session;
        server.login_result = LIBRE_AUTH_REJECTED;
        session.fetch(server, 0xFFFFFFF0UL, true, LIBRE_TS + 60);
        assert(session.fetch(server, 0x00000100UL, true, LIBRE_TS + 60).status == LIBRE_FETCH_BACKOFF);
        session.fetch(server, (uint32_t)(0xFFFFFFF0UL + LIBRE_BACKOFF_MIN_MS), true, LIBRE_TS + 60);
        assert(server.logins == 2);
    }
    {   // Sessions are renewed daily
        FakeLibre server; LibreSession session;
        session.fetch(server, 0, true, LIBRE_TS + 60);
        session.fetch(server, LIBRE_SESSION_LIFETIME_MS - 1, true, LIBRE_TS + 60);
        assert(server.logins == 1);
        assert(session.fetch(server, LIBRE_SESSION_LIFETIME_MS, true, LIBRE_TS + 60).status == LIBRE_FETCH_BACKOFF);
        session.fetch(server, LIBRE_SESSION_LIFETIME_MS + LIBRE_MIN_REQUEST_INTERVAL_MS, true, LIBRE_TS + 60);
        assert(server.logins == 2);
    }
}

static void test_libre_person_binding_and_account_changes() {
    LibrePatient people[] = {{"person-a", "Alice"}, {"person-b", "Bob"}};
    assert(libre_patient_index(people, 2, "") == LIBRE_PATIENT_AMBIGUOUS);
    assert(libre_patient_index(people, 1, "") == 0);
    assert(libre_patient_index(people, 2, "person-a") == 0);
    LibrePatient reordered[] = {people[1], people[0]};
    assert(libre_patient_index(reordered, 2, "person-a") == 1);
    // Even when there is now only one sharer, never replace the saved person.
    assert(libre_patient_index(reordered, 1, "person-a") == LIBRE_PATIENT_MISSING);
    LibrePatient duplicate[] = {people[0], people[0]};
    assert(libre_patient_index(duplicate, 2, "person-a") == LIBRE_PATIENT_INVALID);
    LibrePatient missing[] = {{"", "Alice"}};
    assert(libre_patient_index(missing, 1, "") == LIBRE_PATIENT_INVALID);

    AppConfig cfg = {};
    strcpy(cfg.libre_email, "old@example.com");
    strcpy(cfg.libre_password, "old-password");
    strcpy(cfg.libre_region, "us");
    strcpy(cfg.libre_patient_id, "person-a");
    strcpy(cfg.libre_patient_name, "Alice");
    // Both web config and the installer overlay use this production helper.
    assert(!config_update_libre_credentials(cfg, "old@example.com", ""));
    assert(strcmp(cfg.libre_region, "us") == 0);
    assert(strcmp(cfg.libre_patient_id, "person-a") == 0);
    assert(config_update_libre_credentials(cfg, nullptr, "new-password"));
    assert(strcmp(cfg.libre_region, "us") == 0);
    assert(strcmp(cfg.libre_patient_id, "person-a") == 0);
    assert(config_update_libre_credentials(cfg, "new@example.com", "other-password"));
    assert(!cfg.libre_region[0] && !cfg.libre_patient_id[0] && !cfg.libre_patient_name[0]);
    assert(strcmp(cfg.libre_email, "new@example.com") == 0);
    assert(strcmp(cfg.libre_password, "other-password") == 0);
    assert(!config_update_libre_credentials(cfg, nullptr, nullptr));
}

static void test_libre_discovery_during_account_change() {
    AppConfig cfg = {};
    config_update_libre_credentials(cfg, "old@example.com", "password");
    std::promise<void> fetch_started, settings_saved;
    auto started = fetch_started.get_future();
    auto saved = settings_saved.get_future();
    std::thread poll([&]() {
        LibreConfigSnapshot original(cfg);
        fetch_started.set_value();
        // The response for the old account arrives after settings were saved.
        saved.wait();
        assert(!config_apply_libre_discovery(cfg, original, "us", "old-person", "Old Person"));
    });
    started.wait();
    config_update_libre_credentials(cfg, "new@example.com", "new-password");
    settings_saved.set_value();
    poll.join();
    assert(strcmp(cfg.libre_email, "new@example.com") == 0);
    assert(!cfg.libre_region[0] && !cfg.libre_patient_id[0] && !cfg.libre_patient_name[0]);

    // The new account can still auto-bind, with one combined region/person save.
    LibreConfigSnapshot current(cfg);
    assert(config_apply_libre_discovery(cfg, current, "eu2", "new-person", "New Person"));
    LibreConfigSnapshot bound(cfg);
    assert(!config_apply_libre_discovery(cfg, bound, "eu2", "new-person", "New Person"));
    assert(strcmp(cfg.libre_patient_id, "new-person") == 0);

    // Explicit selection and password changes also invalidate pending discovery.
    {
        LibreConfigLock lock(config_libre_mutex());
        strcpy(cfg.libre_patient_id, "chosen-person");
        strcpy(cfg.libre_patient_name, "Chosen Person");
    }
    assert(!config_apply_libre_discovery(cfg, bound, "us", "new-person", "Outdated Name"));
    LibreConfigSnapshot selected(cfg);
    config_update_libre_credentials(cfg, nullptr, "changed-password");
    assert(!config_apply_libre_discovery(cfg, selected, "us", "old-person", "Old Person"));
    assert(strcmp(cfg.libre_region, "eu2") == 0);
    assert(strcmp(cfg.libre_patient_id, "chosen-person") == 0);

    // Concurrent NVS-style snapshots never see mixed account/person fields.
    std::thread writer([&]() {
        for (int i = 0; i < 2000; ++i) {
            LibreConfigLock lock(config_libre_mutex());
            const char* account = i % 2 ? "a@example.com" : "b@example.com";
            config_update_libre_credentials(cfg, account, "password");
            LibreConfigSnapshot before(cfg);
            config_apply_libre_discovery(cfg, before, "us", account, account);
        }
    });
    for (int i = 0; i < 2000; ++i) {
        LibreConfigSnapshot snapshot(cfg);
        if (strcmp(snapshot.email, "new@example.com") != 0) {
            assert(strcmp(snapshot.email, snapshot.patient_id) == 0);
            assert(strcmp(snapshot.email, snapshot.patient_name) == 0);
        }
    }
    writer.join();
}

static void test_libre_manual_tests_and_transient_backoff() {
    {   // Test and scheduled polls share this gate: repeated clicks cannot log in.
        FakeLibre server; LibreSession session;
        server.login_result = LIBRE_AUTH_REJECTED;
        assert(session.fetch(server, 0, true, LIBRE_TS).status == LIBRE_FETCH_REJECTED);
        for (uint32_t t = 1; t < LIBRE_BACKOFF_MIN_MS; t += 100) {
            assert(session.fetch(server, t, true, LIBRE_TS).status == LIBRE_FETCH_BACKOFF);
        }
        assert(server.logins == 1);
    }
    {   // Even a healthy account cannot be hammered by forced requests.
        FakeLibre server; LibreSession session;
        assert(session.fetch(server, 0, true, LIBRE_TS).status == LIBRE_FETCH_OK);
        for (uint32_t t = 1; t < LIBRE_MIN_REQUEST_INTERVAL_MS; t += 100) {
            assert(session.fetch(server, t, true, LIBRE_TS).status == LIBRE_FETCH_BACKOFF);
        }
        assert(server.logins == 1 && server.reads == 1);
        assert(session.fetch(server, LIBRE_MIN_REQUEST_INTERVAL_MS, true, LIBRE_TS).status == LIBRE_FETCH_OK);
        assert(server.logins == 1 && server.reads == 2);
    }
    {   // Rejection -> allowed retry -> timeout must start another full cooldown.
        FakeLibre server; LibreSession session;
        server.login_result = LIBRE_AUTH_REJECTED;
        session.fetch(server, 0, true, LIBRE_TS);
        server.login_result = LIBRE_AUTH_TRANSIENT;
        assert(session.fetch(server, 5 * MIN_MS, true, LIBRE_TS).status == LIBRE_FETCH_TRANSIENT);
        for (uint32_t t = 5 * MIN_MS + 15000; t < 10 * MIN_MS; t += 15000) {
            assert(session.fetch(server, t, true, LIBRE_TS).status == LIBRE_FETCH_BACKOFF);
        }
        assert(server.logins == 2 && session.consecutive_rejections() == 1);
        server.login_result = LIBRE_AUTH_REJECTED;
        LibreResult r = session.fetch(server, 10 * MIN_MS, true, LIBRE_TS);
        assert(r.status == LIBRE_FETCH_REJECTED && r.retry_in_ms == 10 * MIN_MS);
    }
    {   // A read timeout after successful login also preserves the rejection gate.
        FakeLibre server; LibreSession session;
        server.read_result = LIBRE_READ_UNAUTHORIZED;
        session.fetch(server, 0, true, LIBRE_TS);
        server.read_result = LIBRE_READ_TRANSIENT;
        assert(session.fetch(server, 5 * MIN_MS, true, LIBRE_TS).status == LIBRE_FETCH_TRANSIENT);
        assert(session.fetch(server, 5 * MIN_MS + 15000, true, LIBRE_TS).status == LIBRE_FETCH_BACKOFF);
        assert(server.logins == 2 && server.reads == 2);
        server.read_result = LIBRE_READ_OK;
        assert(session.fetch(server, 10 * MIN_MS, true, LIBRE_TS).status == LIBRE_FETCH_OK);
        assert(session.consecutive_rejections() == 0 && server.logins == 2);
    }
}

static void test_libre_patient_snapshot_lifetime() {
    LibrePatientCache cache;
    auto single = std::make_shared<LibrePatientSnapshot>("first@example.com", 1);
    strcpy(single->people[0].id, "person-a");
    strcpy(single->people[0].name, "Alice");
    cache.publish(single);
    LibrePatients reader = cache.get("first@example.com");
    assert(reader && reader->people.size() == 1);
    assert(!cache.get("other@example.com"));

    auto replacement = std::make_shared<LibrePatientSnapshot>("second@example.com", 2);
    strcpy(replacement->people[0].id, "person-b");
    strcpy(replacement->people[1].id, "person-c");
    cache.publish(replacement);
    assert(!cache.get("first@example.com"));
    assert(cache.get("second@example.com")->people.size() == 2);
    // A web response can finish using its retained snapshot after replacement.
    assert(strcmp(reader->people[0].name, "Alice") == 0);
    cache.clear(); // rejected/oversized/empty response invalidates future reads
    assert(!cache.get("second@example.com"));
    assert(strcmp(reader->people[0].id, "person-a") == 0);

    std::thread publisher([&cache]() {
        for (int i = 0; i < 2000; ++i) {
            auto next = std::make_shared<LibrePatientSnapshot>("shared@example.com", 2);
            strcpy(next->people[0].id, i % 2 ? "odd" : "even");
            strcpy(next->people[1].id, next->people[0].id);
            cache.publish(next);
            if (i % 3 == 0) cache.clear();
        }
    });
    auto read = [&cache]() {
        for (int i = 0; i < 2000; ++i) {
            LibrePatients current = cache.get("shared@example.com");
            if (current) {
                assert(current->people.size() == 2);
                assert(strcmp(current->people[0].id, current->people[1].id) == 0);
            }
        }
    };
    std::thread reader1(read), reader2(read);
    publisher.join(); reader1.join(); reader2.join();
}

static void test_libre_account_action_cooldown() {
    FakeLibre server; LibreSession session;
    server.login_result = LIBRE_AUTH_NEEDS_ACTION;
    // Keep the first hour responsive while sharing the gate with Test clicks.
    for (uint32_t t = 0; t < 60 * MIN_MS; t += 5 * MIN_MS) {
        LibreResult r = session.fetch(server, t, true, LIBRE_TS);
        assert(r.status == LIBRE_FETCH_NEEDS_ACTION && r.account_action_required);
        assert(r.retry_in_ms == 5 * MIN_MS);
        for (uint32_t elapsed = 100; elapsed < 5 * MIN_MS; elapsed += 1000) {
            r = session.fetch(server, t + elapsed, true, LIBRE_TS);
            assert(r.status == LIBRE_FETCH_BACKOFF && r.account_action_required);
        }
    }
    assert(server.logins == 12 && server.reads == 0);
    assert(session.consecutive_rejections() == 0);

    // Terms accepted in the app: recover without changing credentials/resetting.
    server.login_result = LIBRE_AUTH_OK;
    assert(session.fetch(server, 60 * MIN_MS, true, LIBRE_TS).status == LIBRE_FETCH_OK);
    assert(server.logins == 13 && server.reads == 1);

    // A new invalid-password failure still follows exponential backoff.
    server.unauthorized_reads_left = 1;
    server.login_result = LIBRE_AUTH_REJECTED;
    assert(session.fetch(server, 61 * MIN_MS, true, LIBRE_TS).retry_in_ms == 5 * MIN_MS);
    assert(session.fetch(server, 66 * MIN_MS, true, LIBRE_TS).retry_in_ms == 10 * MIN_MS);

    // A transient failure while waiting for action preserves the fixed gate.
    session.reset();
    server.login_result = LIBRE_AUTH_NEEDS_ACTION;
    session.fetch(server, 0, true, LIBRE_TS);
    server.login_result = LIBRE_AUTH_TRANSIENT;
    assert(session.fetch(server, 5 * MIN_MS, true, LIBRE_TS).status == LIBRE_FETCH_TRANSIENT);
    assert(session.fetch(server, 6 * MIN_MS, true, LIBRE_TS).status == LIBRE_FETCH_BACKOFF);
    server.login_result = LIBRE_AUTH_OK;
    assert(session.fetch(server, 10 * MIN_MS, true, LIBRE_TS).status == LIBRE_FETCH_OK);

    // Abandoned accounts escalate after the first hour, including across wrap.
    session.reset();
    server.login_result = LIBRE_AUTH_NEEDS_ACTION;
    const uint32_t start = UINT32_MAX - 2 * MIN_MS;
    for (uint32_t minutes = 0; minutes < 60; minutes += 5) {
        assert(session.fetch(server, start + minutes * MIN_MS, true, LIBRE_TS).retry_in_ms == 5 * MIN_MS);
    }
    const uint32_t times[] = {60, 70, 90, 130, 190};
    const uint32_t waits[] = {10, 20, 40, 60, 60};
    for (unsigned i = 0; i < 5; ++i) {
        LibreResult r = session.fetch(server, start + times[i] * MIN_MS, true, LIBRE_TS);
        assert(r.status == LIBRE_FETCH_NEEDS_ACTION && r.retry_in_ms == waits[i] * MIN_MS);
        int logins = server.logins;
        r = session.fetch(server, start + (times[i] + 1) * MIN_MS, true, LIBRE_TS);
        assert(r.status == LIBRE_FETCH_BACKOFF && r.account_action_required);
        assert(r.retry_in_ms == (waits[i] - 1) * MIN_MS && server.logins == logins);
    }
    // Network failures cannot reopen the gate or discard its escalation.
    server.login_result = LIBRE_AUTH_TRANSIENT;
    assert(session.fetch(server, start + 250 * MIN_MS, true, LIBRE_TS).status == LIBRE_FETCH_TRANSIENT);
    assert(session.fetch(server, start + 255 * MIN_MS, true, LIBRE_TS).retry_in_ms == 55 * MIN_MS);
    server.login_result = LIBRE_AUTH_OK;
    assert(session.fetch(server, start + 310 * MIN_MS, true, LIBRE_TS).status == LIBRE_FETCH_OK);
    // After recovery, a later action starts a fresh five-minute grace period.
    server.unauthorized_reads_left = 1;
    server.login_result = LIBRE_AUTH_NEEDS_ACTION;
    assert(session.fetch(server, start + 311 * MIN_MS, true, LIBRE_TS).retry_in_ms == 5 * MIN_MS);
}

int main() {
    DoubleClickDetector single_click(350);
    assert(single_click.on_press(100) == DOUBLE_CLICK_NONE);
    assert(single_click.on_short_release(150) == DOUBLE_CLICK_NONE);
    assert(single_click.poll(499, false) == DOUBLE_CLICK_NONE);
    assert(single_click.poll(500, false) == DOUBLE_CLICK_SINGLE);

    DoubleClickDetector double_click(350);
    assert(double_click.on_short_release(1000) == DOUBLE_CLICK_NONE);
    assert(double_click.on_press(1200) == DOUBLE_CLICK_NONE);
    assert(double_click.on_short_release(1450) == DOUBLE_CLICK_DOUBLE);
    assert(double_click.poll(2000, false) == DOUBLE_CLICK_NONE);

    DoubleClickDetector late_second_click(350);
    assert(late_second_click.on_short_release(2000) == DOUBLE_CLICK_NONE);
    assert(late_second_click.on_press(2350) == DOUBLE_CLICK_SINGLE);
    assert(late_second_click.on_short_release(2400) == DOUBLE_CLICK_NONE);
    assert(late_second_click.poll(2750, false) == DOUBLE_CLICK_SINGLE);

    DoubleClickDetector long_second_press(350);
    assert(long_second_press.on_short_release(3000) == DOUBLE_CLICK_NONE);
    assert(long_second_press.on_press(3200) == DOUBLE_CLICK_NONE);
    assert(long_second_press.poll(3600, true) == DOUBLE_CLICK_NONE);
    long_second_press.cancel();
    assert(long_second_press.poll(4000, false) == DOUBLE_CLICK_NONE);

    DoubleClickDetector wrapped_clock(350);
    assert(wrapped_clock.on_short_release(0xfffffff0U) == DOUBLE_CLICK_NONE);
    assert(wrapped_clock.on_press(0x00000040U) == DOUBLE_CLICK_NONE);
    assert(wrapped_clock.on_short_release(0x00000080U) == DOUBLE_CLICK_DOUBLE);

    assert(SemVer::parse("0.2.0").valid);
    assert(SemVer::parse("10.20.300") > SemVer::parse("2.99.999"));
    assert(SemVer::parse("1.10.0") > SemVer::parse("1.9.99"));
    assert(SemVer::parse("1.0.0") == SemVer::parse("1.0.0"));
    assert(!SemVer::parse("v1.0.0").valid);
    assert(!SemVer::parse("1.0").valid);
    assert(!SemVer::parse("1.02.3").valid);
    assert(!SemVer::parse("1.2.3-beta").valid);

    OtaSafetyInputs safe = {};
    safe.wifi_connected = true;
    safe.time_available = true;
    safe.battery_percent = 80;
    safe.free_heap = 100000;
    assert(ota_safety_failure(safe) == nullptr);

    OtaSafetyInputs test = safe;
    test.battery_percent = 44;
    assert(strcmp(ota_safety_failure(test), "battery_low") == 0);
    test = safe; test.urgent_glucose = true;
    assert(strcmp(ota_safety_failure(test), "urgent_glucose") == 0);
    test = safe; test.timer_running = true;
    assert(strcmp(ota_safety_failure(test), "timer_active") == 0);
    test = safe; test.stopwatch_running = true;
    assert(strcmp(ota_safety_failure(test), "stopwatch_active") == 0);
    test = safe; test.time_available = false;
    assert(strcmp(ota_safety_failure(test), "time_unavailable") == 0);
    test = safe; test.free_heap = 74999;
    assert(strcmp(ota_safety_failure(test), "heap_low") == 0);
    assert(ota_active_transfer_safety_failure(test) == nullptr);
    test = safe; test.free_heap = OTA_ACTIVE_TRANSFER_MIN_FREE_HEAP_BYTES;
    assert(ota_active_transfer_safety_failure(test) == nullptr);
    test = safe; test.free_heap = OTA_ACTIVE_TRANSFER_MIN_FREE_HEAP_BYTES - 1;
    assert(strcmp(ota_active_transfer_safety_failure(test), "heap_low") == 0);
    test = safe; test.free_heap = 50000; test.urgent_glucose = true;
    assert(strcmp(ota_active_transfer_safety_failure(test), "urgent_glucose") == 0);
    test = safe; test.free_heap = 50000; test.battery_percent = 44;
    assert(strcmp(ota_active_transfer_safety_failure(test), "battery_low") == 0);

    assert(ota_in_install_window(3, 3));
    assert(!ota_in_install_window(4, 3));
    assert(!ota_in_install_window(-1, 3));
    assert(ota_retry_delay_ms(1) == 15UL * 60UL * 1000UL);
    assert(ota_retry_delay_ms(2) == 30UL * 60UL * 1000UL);
    assert(ota_retry_delay_ms(99) == 6UL * 60UL * 60UL * 1000UL);

    assert(fleet_retry_delay_ms(0) == 0);
    assert(fleet_retry_delay_ms(1) == 60UL * 1000UL);
    assert(fleet_retry_delay_ms(2) == 5UL * 60UL * 1000UL);
    assert(fleet_retry_delay_ms(3) == 60UL * 60UL * 1000UL);
    assert(fleet_retry_delay_ms(99) == 60UL * 60UL * 1000UL);
    assert(!fleet_circuit_is_open(2));
    assert(fleet_circuit_is_open(3));

    // Reboot, interrupted install, and lost ACK reconciliation. Neither matching
    // version nor merely completing download can produce deployment success.
    assert(fleet_boot_outcome(true, false, true, false, true) == FLEET_BOOT_WAIT);
    assert(fleet_boot_outcome(true, false, false, false, true) == FLEET_BOOT_WAIT);
    assert(fleet_boot_outcome(true, true, true, false, true) == FLEET_BOOT_WAIT);
    assert(fleet_boot_outcome(true, true, false, false, true) == FLEET_BOOT_VALIDATED);
    assert(fleet_boot_outcome(false, true, false, true, true) == FLEET_BOOT_ROLLED_BACK);
    assert(fleet_boot_outcome(false, true, false, false, true) == FLEET_BOOT_INTERRUPTED);
    assert(fleet_boot_outcome(false, true, false, false, false) == FLEET_BOOT_WAIT);
    // A power loss while merely validating an offer must not terminally fail it.
    assert(fleet_boot_outcome(false, true, false, false, true, false) == FLEET_BOOT_DEFERRED);
    assert(fleet_boot_outcome(false, true, false, false, true, true) == FLEET_BOOT_INTERRUPTED);
    assert(fleet_authorization_valid(100, 160, true, true, true));
    assert(!fleet_authorization_valid(160, 160, true, true, true));
    assert(!fleet_authorization_valid(161, 160, true, true, true));
    assert(!fleet_authorization_valid(100, 160, false, true, true));
    assert(!fleet_authorization_valid(100, 160, true, false, true));
    assert(!fleet_authorization_valid(100, 160, true, true, false));
    // Transport availability before authorization is retriable; invalid metadata
    // and failures after authorization still need an explicit administrator retry.
    for (const char* error : {"wifi_unavailable", "time_unavailable", "https_begin_failed",
         "manifest_transport_failed", "manifest_read_failed", "manifest_http_408",
         "manifest_http_429", "manifest_http_503", "heap_low", "task_create_failed"}) {
        assert(fleet_preflight_error_is_retryable(error, false));
        assert(!fleet_preflight_error_is_retryable(error, true));
    }
    for (const char* error : {"invalid_json", "signature_invalid", "managed_sha256_mismatch",
         "manifest_too_large", "manifest_http_404", "manifest_http_401", "redirect_not_https"})
        assert(!fleet_preflight_error_is_retryable(error, false));
    assert(!fleet_preflight_error_is_retryable(nullptr, false));
    assert(strcmp(fleet_local_install_block(false, false, true), "auto_update_disabled") == 0);
    assert(strcmp(fleet_local_install_block(false, true, false), "outside_maintenance_window") == 0);
    assert(fleet_local_install_block(false, true, true) == nullptr);
    assert(fleet_local_install_block(true, false, false) == nullptr);
    // Manual intent is consumed on the first visit, including failed/no-offer
    // visits, expires while offline, and does not survive a new boot instance.
    FleetManualIntent manual;
    assert(!manual.consume(10));
    manual.request(20);
    // Peeking for scheduling does not consume the intent.
    assert(manual.fresh(21));
    assert(!manual.fresh(60020));
    assert(manual.consume(21));
    assert(!manual.fresh(22));
    assert(!manual.consume(22));
    manual.request(30);
    assert(!manual.consume(60030));
    manual.request(UINT32_MAX - 10);
    assert(manual.consume(5));
    FleetManualIntent rebooted;
    assert(!rebooted.consume(5));
    // A manual schedule override must still leave expiry/time checks effective.
    assert(!fleet_authorization_valid(160, 160, true, true, true));
    assert(!fleet_authorization_valid(100, 160, false, true, true));

    assert(fleet_checkin_seconds(0) == 270);
    assert(fleet_checkin_seconds(120) == 270);
    assert(fleet_checkin_seconds(300) == 300);
    assert(fleet_checkin_seconds(86400) == 330);

    // Proportional check-in jitter: ±10% clamped to [15s, 300s].
    // 300s -> ±30s -> [270s, 330s]
    assert(fleet_checkin_jitter_ms(300, 0) == 270000UL);
    assert(fleet_checkin_jitter_ms(300, 30) == 300000UL);
    assert(fleet_checkin_jitter_ms(300, 60) == 330000UL);
    // 100s -> 10% is 10s, clamped up to ±15s -> [85s, 115s]
    assert(fleet_checkin_jitter_ms(100, 0) == 85000UL);
    assert(fleet_checkin_jitter_ms(100, 30) == 115000UL);
    // 1800s -> ±180s -> [1620s, 1980s]
    assert(fleet_checkin_jitter_ms(1800, 0) == 1620000UL);
    assert(fleet_checkin_jitter_ms(1800, 180) == 1800000UL);
    assert(fleet_checkin_jitter_ms(1800, 360) == 1980000UL);
    // 3600s -> 10% is 360s, clamped to ±300s -> [3300s, 3900s]
    assert(fleet_checkin_jitter_ms(3600, 0) == 3300000UL);
    assert(fleet_checkin_jitter_ms(3600, 600) == 3900000UL);
    // 86400s -> clamped to ±300s -> [86100s, 86700s]
    assert(fleet_checkin_jitter_ms(86400, 0) == 86100000UL);
    assert(fleet_checkin_jitter_ms(86400, 600) == 86700000UL);

    // Retry backoff: explicit Fleet 403 (device_blocked/device_retired) backs off 24h;
    // generic/WAF HTTP 403 uses normal bounded retry backoff; jitter is ±20%.
    assert(fleet_retry_delay_for_status_ms(1, 500) == 60UL * 1000UL);
    assert(fleet_retry_delay_for_status_ms(2, 503) == 5UL * 60UL * 1000UL);
    assert(fleet_retry_delay_for_status_ms(3, -1) == 60UL * 60UL * 1000UL);
    assert(fleet_retry_delay_for_status_ms(1, 403) == 60UL * 1000UL);
    assert(fleet_retry_delay_for_status_ms(1, 403, "waf_challenge") == 60UL * 1000UL);
    assert(fleet_retry_delay_for_status_ms(1, 403, "device_blocked") == 24UL * 60UL * 60UL * 1000UL);
    assert(fleet_retry_delay_for_status_ms(99, 403, "device_retired") == 24UL * 60UL * 60UL * 1000UL);
    assert(fleet_retry_delay_jittered_ms(0, 12345) == 0);
    assert(fleet_retry_delay_jittered_ms(60000UL, 0) == 48000UL);
    assert(fleet_retry_delay_jittered_ms(60000UL, 12000UL) == 60000UL);
    assert(fleet_retry_delay_jittered_ms(60000UL, 24000UL) == 72000UL);
    assert(fleet_retry_delay_jittered_ms(86400000UL, 0) == 69120000UL);
    assert(fleet_retry_delay_jittered_ms(86400000UL, 34560000UL) == 103680000UL);

    // Deterministic per-device maintenance stagger via FNV-1a.
    assert(fleet_maintenance_stagger_minutes("dev-1", "tgt-1", 0) == 0);
    assert(fleet_maintenance_stagger_minutes("dev-1", "tgt-1", 10) == 0);
    assert(fleet_maintenance_stagger_minutes("dev-1", "tgt-1", 11) <= 1);
    // All-day window (>=1440m) skips stagger; multi-hour windows cap at 50m.
    assert(fleet_maintenance_stagger_minutes("dev-1", "tgt-1", 1440) == 0);
    assert(fleet_maintenance_stagger_minutes("dev-1", "tgt-1", 360) <= 50);
    uint16_t s1 = fleet_maintenance_stagger_minutes(
        "0d9189e2-117a-42b8-95c1-8fc88f23a8a4", "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee", 60);
    uint16_t s1_repeat = fleet_maintenance_stagger_minutes(
        "0d9189e2-117a-42b8-95c1-8fc88f23a8a4", "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee", 60);
    assert(s1 == s1_repeat && s1 <= 50);
    // Verify smooth spread across a 60-minute window (51 buckets: 0..50).
    bool seen_bucket[51] = {};
    unsigned unique_buckets = 0;
    for (unsigned i = 0; i < 500; ++i) {
        char dev_id[40];
        snprintf(dev_id, sizeof(dev_id), "00000000-0000-4000-8000-%012u", i);
        uint16_t offset = fleet_maintenance_stagger_minutes(dev_id, "target-rollout-v1", 60);
        assert(offset <= 50);
        if (!seen_bucket[offset]) {
            seen_bucket[offset] = true;
            ++unique_buckets;
        }
    }
    assert(unique_buckets >= 45);
    // Different target IDs should not lock a device to the same offset.
    unsigned target_variations = 0;
    uint16_t base_offset = fleet_maintenance_stagger_minutes("dev-same", "target-0", 60);
    for (unsigned t = 1; t <= 10; ++t) {
        char tid[32];
        snprintf(tid, sizeof(tid), "target-%u", t);
        if (fleet_maintenance_stagger_minutes("dev-same", tid, 60) != base_offset) {
            ++target_variations;
        }
    }
    assert(target_variations >= 5);

    // Deferred-update POST suppression policy (6h periodic refresh, reset on change/start).
    FleetDeferredState deferred = {};
    fleet_reset_deferred_state(deferred);
    assert(!fleet_should_post_deferred(deferred, "", "outside_maintenance_window", 1000));
    assert(fleet_should_post_deferred(deferred, "target-a", "outside_maintenance_window", 1000));
    fleet_record_deferred_post(deferred, "target-a", "outside_maintenance_window", 1000);
    // Identical target + reason suppressed until 6 hours elapse.
    assert(!fleet_should_post_deferred(deferred, "target-a", "outside_maintenance_window", 1000));
    assert(!fleet_should_post_deferred(deferred, "target-a", "outside_maintenance_window",
                                       1000 + FLEET_DEFERRED_REFRESH_MS - 1));
    assert(fleet_should_post_deferred(deferred, "target-a", "outside_maintenance_window",
                                      1000 + FLEET_DEFERRED_REFRESH_MS));
    // Reason or target change triggers immediate POST.
    assert(fleet_should_post_deferred(deferred, "target-a", "auto_update_disabled", 2000));
    assert(fleet_should_post_deferred(deferred, "target-b", "outside_maintenance_window", 2000));
    // Wraparound-safe 6h refresh across UINT32_MAX.
    fleet_record_deferred_post(deferred, "target-a", "outside_maintenance_window", UINT32_MAX - 100);
    assert(!fleet_should_post_deferred(deferred, "target-a", "outside_maintenance_window", 500));
    assert(fleet_should_post_deferred(deferred, "target-a", "outside_maintenance_window",
                                      FLEET_DEFERRED_REFRESH_MS - 101));
    // Reset re-enables immediate POST (e.g. after offer cleared or update started).
    fleet_reset_deferred_state(deferred);
    assert(fleet_should_post_deferred(deferred, "target-a", "outside_maintenance_window", 500));

    test_libre_timestamps_and_trends();
    test_libre_stale_readings_are_never_fresh();
    test_libre_authorization_failures_back_off();
    test_libre_person_binding_and_account_changes();
    test_libre_discovery_during_account_change();
    test_libre_manual_tests_and_transient_backoff();
    test_libre_patient_snapshot_lifetime();
    test_libre_account_action_cooldown();
    return 0;
}
