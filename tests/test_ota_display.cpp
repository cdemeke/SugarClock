#include "ota_manager.h"
#include <cassert>
#include <cstdio>
#include <string>

static OtaStatusSnapshot status_snapshot;
static uint32_t now, last_render_ms;
static int status_mux, entries;
static bool locked, advance_on_unlock;
static std::string frame;
static int clears, shows;

void portENTER_CRITICAL(int* mux) {
    assert(mux == &status_mux && !locked);
    locked = true;
    ++entries;
}
void portEXIT_CRITICAL(int* mux) {
    assert(mux == &status_mux && locked);
    locked = false;
    if (advance_on_unlock) {
        // Simulate the worker changing both fields before the display draws.
        advance_on_unlock = false;
        status_snapshot.state = OTA_VERIFYING;
        status_snapshot.progress = 100;
    }
}

uint32_t millis() { assert(!locked); return now; }
void display_clear() { assert(!locked); ++clears; }
int display_color(int r, int g, int b) { assert(!locked); return r << 16 | g << 8 | b; }
void display_draw_text(const char* text, int x, int y, int color) {
    assert(!locked && x == 1 && y == 0 && color == 0x00c8c8);
    frame = text;
}
void display_show() { assert(!locked); ++shows; }

struct AppConfig { bool auto_update_enabled; int auto_update_hour; } config;
AppConfig& config_get() { return config; }
void validate_pending_image() {}

// No worker queued in this foreground display test.
int queued_worker_mode = -1;
uint32_t queued_worker_at;
bool worker_running;
bool http_is_fetching() { return false; }
bool ble_network_is_busy() { return false; }
void ble_suspend_for_ota() { assert(false); }
void ota_worker(void*) {}
constexpr int pdPASS = 1;
int xTaskCreate(void (*)(void*), const char*, int, void*, int, void*) { return pdPASS; }
void http_set_paused(bool) {}
void weather_set_paused(bool) {}
void set_state(OtaState, const char*) {}

#include "ota_loop.inc"

void tick(uint32_t ms, OtaState state, const char* expected = "") {
    now = ms;
    status_snapshot.state = state;
    entries = clears = shows = 0;
    frame.clear();
    ota_loop();
    assert(!locked && entries == 1);
    assert(frame == expected);
    assert(clears == (*expected != 0) && shows == clears);
}

int main() {
    tick(199, OTA_DOWNLOADING);
    tick(200, OTA_DOWNLOADING, "0%");
    tick(1000, OTA_IDLE);
    tick(1001, OTA_CHECKING);
    tick(1002, OTA_UPDATE_AVAILABLE);
    tick(1003, OTA_DEFERRED);
    tick(1004, OTA_ERROR);
    tick(1005, OTA_DOWNLOADING, "0%");
    status_snapshot.progress = 100;
    tick(1204, OTA_DOWNLOADING);
    tick(1205, OTA_DOWNLOADING, "100%");
    tick(1206, OTA_VERIFYING);
    tick(1405, OTA_VERIFYING, "VERIFY");
    tick(1605, OTA_PENDING_REBOOT, "REBOOT");
    tick(1805, OTA_IDLE);

    status_snapshot.progress = 42;
    advance_on_unlock = true;
    tick(UINT32_MAX - 99, OTA_DOWNLOADING, "42%");
    tick(99, OTA_VERIFYING);
    config = {true, 3};
    tick(100, OTA_VERIFYING, "VERIFY");
    OtaStatusSnapshot output;
    ota_get_status(output);
    assert(output.state == OTA_VERIFYING && output.progress == 100);
    assert(output.auto_update_enabled && output.auto_update_hour == 3);
}
