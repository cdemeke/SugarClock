#pragma once
#include <sys/time.h>

static void (*sync_callback)(timeval*) = nullptr;
inline void sntp_set_time_sync_notification_cb(void (*callback)(timeval*)) {
    sync_callback = callback;
}
