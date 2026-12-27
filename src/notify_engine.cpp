#include "notify_engine.h"
#include "config_manager.h"
#include "buzzer.h"
#include <Arduino.h>
#include <atomic>
#include <freertos/portmacro.h>
#include <string.h>

namespace {
constexpr int MAX_NOTIFICATIONS = 3;
struct Notification {
    NotificationView view;
    uint32_t expire_ms;
};

portMUX_TYPE notification_mux = portMUX_INITIALIZER_UNLOCKED;
Notification notifications[MAX_NOTIFICATIONS];
int active_count = 0;

// Keep idle loop and BLE/OTA checks independent of queue copies. Publish only
// the newest entry's urgency, including when an older entry becomes current.
enum class Status { Empty, Normal, Urgent };
std::atomic<Status> current_status{Status::Empty};

void publish_status() {
    if (!active_count) current_status = Status::Empty;
    else current_status = notifications[active_count - 1].view.urgent ? Status::Urgent : Status::Normal;
}

// Stable removal keeps insertion order even if an earlier message expires
// before a later one. The final active entry is always the newest.
void remove_expired(uint32_t now) {
    int kept = 0;
    for (int i = 0; i < active_count; ++i) {
        if (static_cast<int32_t>(now - notifications[i].expire_ms) >= 0) continue;
        if (kept != i) notifications[kept] = notifications[i];
        ++kept;
    }
    active_count = kept;
}
}

void notify_init() {
    notify_dismiss();
}

void notify_loop() {
    if (!notify_has_active()) return;
    portENTER_CRITICAL(&notification_mux);
    const int before = active_count;
    remove_expired(millis());
    const int expired = before - active_count;
    if (expired) publish_status();
    portEXIT_CRITICAL(&notification_mux);
    if (expired) Serial.printf("[NOTIFY] Expired: %d\n", expired);
}

void notify_push(const char* text, int duration_sec, bool urgent) {
    if (!text) return;
    if (duration_sec < 1) duration_sec = 1;

    portENTER_CRITICAL(&notification_mux);
    const uint32_t now = millis();
    // An asynchronous push can arrive before the next expiry tick.
    remove_expired(now);
    if (active_count == MAX_NOTIFICATIONS) {
        for (int i = 1; i < active_count; ++i) notifications[i - 1] = notifications[i];
        --active_count;
    }
    auto& item = notifications[active_count++];
    strncpy(item.view.text, text, sizeof(item.view.text) - 1);
    item.view.text[sizeof(item.view.text) - 1] = '\0';
    item.expire_ms = now + static_cast<uint32_t>(duration_sec) * 1000U;
    item.view.urgent = urgent;
    publish_status();
    portEXIT_CRITICAL(&notification_mux);

    Serial.printf("[NOTIFY] Pushed: \"%s\" duration=%ds urgent=%d\n", text, duration_sec, urgent);

    // Buzzer for urgent notifications
    AppConfig& cfg = config_get();
    if (urgent && cfg.notify_allow_buzzer) {
        buzzer_beep(2, 2500, 150);
    }
}

bool notify_has_active() {
    return current_status.load() != Status::Empty;
}

NotificationView notify_current() {
    portENTER_CRITICAL(&notification_mux);
    const auto view = active_count ? notifications[active_count - 1].view : NotificationView{};
    portEXIT_CRITICAL(&notification_mux);
    return view;
}

bool notify_is_urgent() {
    return current_status.load() == Status::Urgent;
}

void notify_dismiss() {
    portENTER_CRITICAL(&notification_mux);
    active_count = 0;
    publish_status();
    portEXIT_CRITICAL(&notification_mux);
}
