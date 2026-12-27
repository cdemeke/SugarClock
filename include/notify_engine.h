#ifndef NOTIFY_ENGINE_H
#define NOTIFY_ENGINE_H

#include <stdint.h>

constexpr int NOTIFY_TEXT_CAPACITY = 64;  // Includes the terminating NUL.

// Initialize notification engine
void notify_init();

// Notification loop - expires old notifications
void notify_loop();

// Push a new notification
void notify_push(const char* text, int duration_sec = 60, bool urgent = false);

// Check if there's an active notification to display
bool notify_has_active();

// An owned copy of the newest active notification, or an empty view.
// A writer may reuse the queue slot while the renderer draws this frame.
struct NotificationView {
    char text[NOTIFY_TEXT_CAPACITY];
    bool urgent;
};
NotificationView notify_current();

// Check if current notification is urgent
bool notify_is_urgent();

// Dismiss all notifications
void notify_dismiss();

#endif // NOTIFY_ENGINE_H
