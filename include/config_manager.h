#ifndef CONFIG_MANAGER_H
#define CONFIG_MANAGER_H

#include <stdint.h>
#include <stddef.h>
#include <mutex>

// Application configuration stored in NVS
struct AppConfig {
    // WiFi
    char wifi_ssid[64];
    char wifi_password[64];

    // WiFi security. Defaults keep personal/open behaviour byte-for-byte identical
    // to pre-enterprise builds: a saved config with none of these keys loads as
    // security=0 and never touches the 802.1X code path.
    int  wifi_security;            // 0 = personal/open (default), 1 = WPA2-Enterprise
    int  wifi_eap_method;          // 0 = PEAP (default), 1 = EAP-TTLS
    char wifi_identity[128];       // 802.1X username
    char wifi_eap_password[128];   // 802.1X password
    char wifi_anon_identity[128];  // optional outer identity
    bool wifi_validate_ca;         // default false; only meaningful with /wifi_ca.pem present

    // Data source: 0=custom URL, 1=Dexcom Share, 2=Demo (synthetic data), 3=FreeStyle Libre
    int data_source;

    // Custom server
    char server_url[256];
    char auth_token[256];

    // Dexcom Share
    char dexcom_username[64];
    char dexcom_password[64];
    bool dexcom_us;            // true=US (share2), false=international (shareous1)

    int poll_interval_sec;     // default 60, min 15

    // Display
    uint8_t brightness;        // 0-255, default 40
    bool auto_brightness;      // default true
    bool show_delta;           // show delta on LED display, default false
    bool use_mmol;             // true = mmol/L, false = mg/dL, default false

    // Glucose thresholds (mg/dL)
    int thresh_urgent_low;     // default 70
    int thresh_low;            // default 80
    int thresh_high;           // default 180
    int thresh_urgent_high;    // default 250

    // Time
    char timezone[64];         // POSIX timezone string
    bool use_24h;              // default false
    bool time_display_enabled; // include the time screen in navigation/auto-cycle

    // Display mode
    int default_mode;          // 0=glucose, 1=time, 2=weather, 3=pixel companion

    // Ambient creature display
    bool ambient_enabled;      // include the ambient creature in navigation/auto-cycle, default false
    union { int ambient_creature; int ambient_character; }; // Same persisted slot; canonical IDs 0...6
    bool ambient_seasonal;     // Halloween/New Year surprises, default true

    // Alerts (buzzer on PIN 15)
    bool alert_enabled;        // default false
    int alert_low;             // beep when below this, default 70
    int alert_high;            // beep when above this, default 250
    int alert_snooze_min;      // snooze duration in minutes, default 15
    int alarm_hz;              // alarm pitch 200-8000 Hz, default 2800
    int alarm_style;           // AlarmStyle: 0 steady, 1 chirp, 2 warble, 3 siren, 4 mix

    // Theme colors (stored as 24-bit RGB packed into uint32_t)
    uint32_t color_urgent_low;   // default 0xEA4335 (red)
    uint32_t color_low;          // default 0xFBBC04 (orange/yellow)
    uint32_t color_in_range;     // default 0x34A853 (green)
    uint32_t color_high;         // default 0xFBBC04 (orange/yellow)
    uint32_t color_urgent_high;  // default 0xEA4335 (red)
    uint32_t color_stale;        // default 0x390E3B (dim purple)

    // Clock & weather display colors
    uint32_t color_clock;        // default 0x00FFFF (cyan)
    uint32_t color_weather;      // default 0x00FFFF (cyan)

    // Night mode
    bool night_mode_enabled;   // default false
    int night_start_hour;      // default 22 (10 PM)
    int night_end_hour;        // default 7 (7 AM)
    uint8_t night_brightness;  // default 10

    // Data freshness
    int stale_timeout_min;     // default 20 minutes

    // Weather
    bool weather_enabled;       // default false
    char weather_api_key[48];   // OWM API key (32 hex chars + padding)
    char weather_city[64];      // "City,CC" format, default "New York,US"
    bool weather_use_f;         // true=Fahrenheit, false=Celsius, default true
    int weather_poll_min;       // update interval, default 15, min 5

    // Date display on time screen
    bool date_on_time_screen;  // default true
    int date_format;           // 0=M/DD, 1=MMMDD, 2=DD/MM, default 0

    // Pomodoro timer
    bool timer_enabled;        // default true
    int timer_work_min;        // default 25
    int timer_break_min;       // default 5
    int timer_long_break_min;  // default 15
    int timer_sessions;        // default 4
    bool timer_buzzer;         // default true

    // Stopwatch
    bool stopwatch_enabled;    // default true

    // Notifications
    bool notify_enabled;           // default true
    int notify_default_duration;   // default 60 seconds
    bool notify_allow_buzzer;      // default true

    // System monitor
    bool sysmon_enabled;       // default true
    char sysmon_label[8];      // default "CPU"
    int sysmon_display_mode;   // 0=text, 1=bar, default 0
    int sysmon_warn_pct;       // default 50
    int sysmon_crit_pct;       // default 80

    // Auto-cycle display
    bool auto_cycle_enabled;   // default true
    int auto_cycle_sec;        // default 10, min 3, max 300

    // Secure OTA (new Preferences keys; absent keys preserve old NVS configs)
    bool auto_update_enabled;  // default true
    int auto_update_hour;      // local hour, default 3

    // Countdown to event
    bool countdown_enabled;    // default false
    char countdown_name[16];   // event name, default ""
    unsigned long countdown_target; // unix timestamp, default 0

    // Config validity marker
    uint32_t magic;            // 0xGLUC to verify config is initialized

    // Appended to preserve the previous redo-journal layout.
    bool glucose_enabled; // stop readings and glucose alerts when false

    // Append-only extension; old BLE redo-journal prefix remains unchanged.
    int ambient_style;
    bool ambient_use_glucose_colors;
    bool glucose_only_when_low; // keep the glucose value visible below the low threshold, default false
    // FreeStyle Libre (LibreLinkUp follower account)
    char libre_email[64];
    char libre_password[64];
    char libre_region[8];      // auto-detected from login redirect, e.g. "us"; "" = unknown
    char libre_patient_id[64]; // stable LibreLinkUp patientId, never an array index
    char libre_patient_name[128];
    int alert_mode;            // 0 = low & high (default), 1 = low only, 2 = high only
    char device_name[48];      // user-assigned clock label (e.g. "Kitchen Clock"), default ""


};

// Initialize config manager - loads from NVS or writes defaults
void config_init();

// Save current config to NVS
bool config_save();

// Install a validated settings candidate. Only exact repeats from a detached
// candidate can reuse a successful save. Hold ConfigGuard across in-place edits
// and the call when passing config_get() directly.
bool config_save_settings(const AppConfig& candidate);

// Serialize short configuration transactions; never hold across network I/O.
void config_lock();
void config_unlock();
struct ConfigGuard { ConfigGuard() { config_lock(); } ~ConfigGuard() { config_unlock(); } };

// Reset to factory defaults
void config_reset();
bool config_bond_reset_pending();
void config_bond_reset_finished();

// Get reference to current config (mutable)
AppConfig& config_get();
AppConfig config_snapshot();

// Check if config has WiFi credentials set
bool config_has_wifi();

// Check if config has server URL set
bool config_has_server();

// Check if Dexcom Share is configured
bool config_has_dexcom();

// Check if FreeStyle Libre (LibreLinkUp) is configured
bool config_has_libre();

// Shared by the web API and installer overlay. nullptr leaves a field alone;
// an empty password keeps the saved secret. Email changes clear account caches.
bool config_update_libre_credentials(AppConfig& cfg, const char* email, const char* password);

// Libre identity writers, snapshot readers, and NVS saves share this lock.
// Recursive so a settings transaction can call the credential helper/save.
// Never hold it during an HTTP request.
std::recursive_mutex& config_libre_mutex();
using LibreConfigLock = std::lock_guard<std::recursive_mutex>;

struct LibreConfigSnapshot {
    char email[64];
    char password[64];
    char region[8];
    char patient_id[64];
    char patient_name[128];
    explicit LibreConfigSnapshot(const AppConfig& cfg);
    bool matches(const AppConfig& cfg) const;
};

// Apply only to the identity captured before the fetch. Caller holds the lock
// through config_save() so no unrelated save can persist a mixed identity.
bool config_apply_libre_discovery(AppConfig& cfg, const LibreConfigSnapshot& expected,
                                  const char* region, const char* patient_id,
                                  const char* patient_name);

// True when the saved network is configured as WPA2-Enterprise
bool config_has_enterprise();

// True after defaults or saved Preferences have been loaded successfully.
bool config_is_loaded();
bool config_is_durable();

// --- 802.1X CA certificate, stored on LittleFS at /wifi_ca.pem ---

// True if a CA certificate has been uploaded
bool config_ca_exists();

// Size of the stored CA in bytes (0 if none)
size_t config_ca_size();

// Read the stored CA into `out` (NUL-terminated). Returns bytes read, 0 if none.
size_t config_ca_read(char* out, size_t out_size);

// Write a PEM CA certificate. Returns false on failure.
bool config_ca_write(const char* pem, size_t len);

// Remove the stored CA certificate
bool config_ca_delete();

#endif // CONFIG_MANAGER_H
