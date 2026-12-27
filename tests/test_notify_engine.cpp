#include "config_manager.h"
#include "notify_engine.h"
#include <atomic>
#include <cassert>
#include <cstring>
#include <initializer_list>
#include <thread>

static AppConfig cfg{};
static std::atomic<uint32_t> now_ms{0};
static int beeps = 0;
unsigned long millis() { return now_ms.load(); }
AppConfig& config_get() { return cfg; }
void buzzer_beep(int count, int hz, int duration) {
    assert(count == 2 && hz == 2500 && duration == 150);
    ++beeps;
}

static void expect(const char* text, bool urgent = false) {
    const auto view = notify_current();
    assert(!strcmp(view.text, text) && view.urgent == urgent);
    assert(notify_has_active() == (*text != '\0'));
    assert(notify_is_urgent() == urgent);
}

static void check_hole(bool urgent) {
    notify_init();
    now_ms = UINT32_MAX - 2500;
    notify_push("A", 2);
    now_ms += 1000;
    notify_push("B", 30, !urgent);
    now_ms += 2000;  // A expired across millis() rollover.
    notify_loop();
    expect("B", !urgent);
    notify_push("C", 5, urgent);
    expect("C", urgent);
    now_ms += 4999;
    notify_loop();
    expect("C", urgent);
    ++now_ms;
    notify_loop();
    expect("B", !urgent);
    // Covering B neither pauses its original deadline nor restarts its buzzer.
    now_ms += 22999;
    notify_loop();
    expect("B", !urgent);
    ++now_ms;
    notify_loop();
    expect("");
}

static void check_eviction() {
    // Push before the next expiry tick. The expired middle slot must not
    // displace the oldest live entry, nor hide the new one behind "third".
    notify_push("first", 60, true);
    notify_push("second", 1);
    notify_push("third", 3);
    now_ms += 1000;
    notify_push("fourth", 1, true);
    expect("fourth", true);
    now_ms += 1000;
    notify_loop();
    expect("third");
    now_ms += 1000;
    notify_loop();
    expect("first", true);

    // Equal timestamps still have a definite push order. Evict only first.
    notify_push("five", 3);
    notify_push("six", 2, true);
    notify_push("seven", 0);
    notify_push(nullptr, 5, true);
    expect("seven");
    for (const char* text : {"six", "five", ""}) {
        now_ms += 1000;
        notify_loop();
        expect(text, !strcmp(text, "six"));
    }
}

static void check_snapshots() {
    char long_text[80];
    memset(long_text, 'U', sizeof(long_text) - 1);
    long_text[sizeof(long_text) - 1] = '\0';
    notify_push(long_text, 60, true);
    long_text[0] = 'X';
    const auto saved = notify_current();
    notify_push("another", 1);
    notify_dismiss();
    expect("");
    notify_push("overwrite", 1);
    assert(saved.urgent && saved.text[0] == 'U' && strlen(saved.text) == 63);
    notify_init();
    expect("");
}

static void writer(char letter) {
    char text[NOTIFY_TEXT_CAPACITY];
    memset(text, letter, sizeof(text) - 1);
    text[sizeof(text) - 1] = '\0';
    for (int i = 0; i < 20000; ++i) notify_push(text, 1, letter == 'U');
}

static void check_concurrent_access() {
    std::thread urgent(writer, 'U'), normal(writer, 'N');
    for (int i = 0; i < 20000; ++i) {
        const auto view = notify_current();
        if (i % 257 == 0) notify_dismiss();
        ++now_ms;
        notify_loop();
        if (!view.text[0]) {
            assert(!view.urgent);
            continue;
        }
        assert(view.text[NOTIFY_TEXT_CAPACITY - 1] == '\0');
        for (int j = 0; j < NOTIFY_TEXT_CAPACITY - 1; ++j)
            assert(view.text[j] == (view.urgent ? 'U' : 'N'));
    }
    urgent.join();
    normal.join();
    now_ms += 1000;
    notify_loop();
    expect("");
}

int main() {
    cfg.notify_allow_buzzer = true;
    check_hole(true);
    check_hole(false);
    assert(beeps == 2);
    cfg.notify_allow_buzzer = false;
    check_eviction();
    check_snapshots();
    check_concurrent_access();
    assert(beeps == 2);
}
