// GENERATED FILE — DO NOT EDIT DIRECTLY.
// Source: protocol/companion/*.json via scripts/generate_companion_spec.py
import Foundation

public enum CompanionSpec {
    public struct FieldSpec: Sendable, Equatable {
        public let key: String
        public let type: String
        public let min: Int?
        public let max: Int?
        public let maxLength: Int?
        public init(key: String, type: String, min: Int? = nil, max: Int? = nil, maxLength: Int? = nil) {
            self.key = key; self.type = type; self.min = min; self.max = max; self.maxLength = maxLength
        }
    }

    public struct TimeZoneSpec: Sendable, Equatable {
        public let name: String
        public let posix: String
        public let observesDaylightSaving: Bool
    }

    public struct PetSpec: Sendable, Equatable {
        public let id: Int
        public let name: String
        public let species: String
        public let description: String
        public let sprite: [String]
    }

    public struct HelpTopicSpec: Sendable, Equatable {
        public let id: String
        public let icon: String
        public let title: String
        public let subtitle: String
        public let steps: [String]
        public let showHardwareButtons: Bool
    }

    public enum ProtocolConstants {
        public static let serviceUUID = "ca7c0001-63a2-4b7c-9a5b-763e4e0c1000"
        public static let requestUUID = "ca7c0002-63a2-4b7c-9a5b-763e4e0c1000"
        public static let responseUUID = "ca7c0003-63a2-4b7c-9a5b-763e4e0c1000"
        public static let localOnlyUUIDPrefix = "5C0C1000-0000-4000-8000-"
        public static let maxMessageBytes = 4096
        public static let maxPacketBytes = 180
        public static let connectionTimeoutMs = 60000
        public static let discoveryTimeoutMs = 15000
        public static let newClockMaxAttempts = 3
        public static let localCapabilities: [String] = ["settings.patch", "schema", "wifi.trial", "ota.signed_wifi", "identify", "alarm.test"]
    }

    public static let colorKeys: [String] = ["color_urgent_low", "color_low", "color_in_range", "color_high", "color_urgent_high", "color_stale", "color_clock", "color_weather"]
    public static let knownSecrets: Set<String> = ["wifi_password", "wifi_eap_password", "dexcom_password", "auth_token", "server_url", "weather_api_key", "libre_email", "libre_password"]

    public static let fields: [FieldSpec] = [
        FieldSpec(key: "glucose_enabled", type: "bool"),
        FieldSpec(key: "data_source", type: "int", min: 0, max: 3),
        FieldSpec(key: "server_url", type: "secret", maxLength: 255),
        FieldSpec(key: "auth_token", type: "secret", maxLength: 255),
        FieldSpec(key: "dexcom_username", type: "text", maxLength: 63),
        FieldSpec(key: "dexcom_password", type: "secret", maxLength: 63),
        FieldSpec(key: "dexcom_us", type: "bool"),
        FieldSpec(key: "libre_email", type: "secret", maxLength: 63),
        FieldSpec(key: "libre_password", type: "secret", maxLength: 63),
        FieldSpec(key: "ambient_style", type: "int", min: 0, max: 2),
        FieldSpec(key: "ambient_use_glucose_colors", type: "bool"),
        FieldSpec(key: "glucose_only_when_low", type: "bool"),
        FieldSpec(key: "poll_interval", type: "int", min: 15, max: 3600),
        FieldSpec(key: "brightness", type: "int", min: 1, max: 255),
        FieldSpec(key: "auto_brightness", type: "bool"),
        FieldSpec(key: "show_delta", type: "bool"),
        FieldSpec(key: "use_mmol", type: "bool"),
        FieldSpec(key: "thresh_urgent_low", type: "int", min: 20, max: 600),
        FieldSpec(key: "thresh_low", type: "int", min: 20, max: 600),
        FieldSpec(key: "thresh_high", type: "int", min: 20, max: 600),
        FieldSpec(key: "thresh_urgent_high", type: "int", min: 20, max: 600),
        FieldSpec(key: "timezone", type: "text", maxLength: 63),
        FieldSpec(key: "use_24h", type: "bool"),
        FieldSpec(key: "time_display_enabled", type: "bool"),
        FieldSpec(key: "default_mode", type: "int", min: 0, max: 3),
        FieldSpec(key: "ambient_enabled", type: "bool"),
        FieldSpec(key: "ambient_character", type: "int", min: 0, max: 6),
        FieldSpec(key: "ambient_seasonal", type: "bool"),
        FieldSpec(key: "alert_enabled", type: "bool"),
        FieldSpec(key: "alert_mode", type: "int", min: 0, max: 2),
        FieldSpec(key: "alert_low", type: "int", min: 20, max: 600),
        FieldSpec(key: "alert_high", type: "int", min: 20, max: 600),
        FieldSpec(key: "alert_snooze_min", type: "int", min: 1, max: 120),
        FieldSpec(key: "alarm_hz", type: "int", min: 200, max: 8000),
        FieldSpec(key: "alarm_style", type: "int", min: 0, max: 4),
        FieldSpec(key: "color_urgent_low", type: "int", min: 0, max: 16777215),
        FieldSpec(key: "color_low", type: "int", min: 0, max: 16777215),
        FieldSpec(key: "color_in_range", type: "int", min: 0, max: 16777215),
        FieldSpec(key: "color_high", type: "int", min: 0, max: 16777215),
        FieldSpec(key: "color_urgent_high", type: "int", min: 0, max: 16777215),
        FieldSpec(key: "color_stale", type: "int", min: 0, max: 16777215),
        FieldSpec(key: "color_clock", type: "int", min: 0, max: 16777215),
        FieldSpec(key: "color_weather", type: "int", min: 0, max: 16777215),
        FieldSpec(key: "night_mode_enabled", type: "bool"),
        FieldSpec(key: "night_start_hour", type: "int", min: 0, max: 23),
        FieldSpec(key: "night_end_hour", type: "int", min: 0, max: 23),
        FieldSpec(key: "night_brightness", type: "int", min: 1, max: 255),
        FieldSpec(key: "stale_timeout_min", type: "int", min: 5, max: 60),
        FieldSpec(key: "weather_enabled", type: "bool"),
        FieldSpec(key: "weather_api_key", type: "secret", maxLength: 47),
        FieldSpec(key: "weather_city", type: "text", maxLength: 63),
        FieldSpec(key: "weather_use_f", type: "bool"),
        FieldSpec(key: "weather_poll_min", type: "int", min: 5, max: 60),
        FieldSpec(key: "date_on_time_screen", type: "bool"),
        FieldSpec(key: "date_format", type: "int", min: 0, max: 2),
        FieldSpec(key: "timer_enabled", type: "bool"),
        FieldSpec(key: "timer_work_min", type: "int", min: 1, max: 120),
        FieldSpec(key: "timer_break_min", type: "int", min: 1, max: 60),
        FieldSpec(key: "timer_long_break_min", type: "int", min: 1, max: 60),
        FieldSpec(key: "timer_sessions", type: "int", min: 1, max: 12),
        FieldSpec(key: "timer_buzzer", type: "bool"),
        FieldSpec(key: "stopwatch_enabled", type: "bool"),
        FieldSpec(key: "notify_enabled", type: "bool"),
        FieldSpec(key: "notify_default_duration", type: "int", min: 5, max: 600),
        FieldSpec(key: "notify_allow_buzzer", type: "bool"),
        FieldSpec(key: "sysmon_enabled", type: "bool"),
        FieldSpec(key: "sysmon_label", type: "text", maxLength: 7),
        FieldSpec(key: "sysmon_display_mode", type: "int", min: 0, max: 1),
        FieldSpec(key: "sysmon_warn_pct", type: "int", min: 0, max: 100),
        FieldSpec(key: "sysmon_crit_pct", type: "int", min: 0, max: 100),
        FieldSpec(key: "auto_cycle_enabled", type: "bool"),
        FieldSpec(key: "auto_cycle_sec", type: "int", min: 3, max: 300),
        FieldSpec(key: "auto_update_enabled", type: "bool"),
        FieldSpec(key: "auto_update_hour", type: "int", min: 0, max: 23),
        FieldSpec(key: "countdown_enabled", type: "bool"),
        FieldSpec(key: "countdown_name", type: "text", maxLength: 15),
        FieldSpec(key: "countdown_target", type: "int", min: 0, max: 2147483647),
        FieldSpec(key: "device_name", type: "text", maxLength: 47),
    ]

    public static let wifiMetadata: [FieldSpec] = [
        FieldSpec(key: "wifi_ssid", type: "text", maxLength: 32),
        FieldSpec(key: "wifi_password", type: "secret", maxLength: 63),
        FieldSpec(key: "wifi_security", type: "int", min: 0, max: 1),
        FieldSpec(key: "wifi_eap_method", type: "int", min: 0, max: 1),
        FieldSpec(key: "wifi_identity", type: "text", maxLength: 63),
        FieldSpec(key: "wifi_eap_password", type: "secret", maxLength: 63),
        FieldSpec(key: "wifi_anon_identity", type: "text", maxLength: 63),
        FieldSpec(key: "wifi_validate_ca", type: "bool"),
    ]

    public static let fieldLabels: [String: String] = [
        "weather_enabled": "Enabled",
        "weather_city": "Location",
        "weather_api_key": "OpenWeather API key",
        "weather_use_f": "Use Fahrenheit",
        "weather_poll_min": "Refresh interval (minutes)",
        "timer_enabled": "Enabled",
        "timer_work_min": "Focus (minutes)",
        "timer_break_min": "Short break (minutes)",
        "timer_long_break_min": "Long break (minutes)",
        "timer_sessions": "Sessions before a long break",
        "timer_buzzer": "Sound",
        "stopwatch_enabled": "Enabled",
        "countdown_enabled": "Enabled",
        "countdown_name": "Event name",
        "countdown_target": "Event date and time",
        "sysmon_enabled": "Enabled",
        "sysmon_label": "Label",
        "sysmon_display_mode": "Display style",
        "sysmon_warn_pct": "Warning (%)",
        "sysmon_crit_pct": "Critical (%)",
        "glucose_enabled": "Blood sugar readings",
        "timezone": "Time zone",
        "use_24h": "24-hour time",
        "date_on_time_screen": "Show date",
        "date_format": "Date format",
        "ambient_enabled": "Enabled",
        "ambient_seasonal": "Holiday outfits",
        "alert_enabled": "Enabled",
        "alert_mode": "Alarm for",
        "alarm_style": "Alarm sound",
        "alarm_hz": "Alarm pitch",
        "time_display_enabled": "Enabled",
        "auto_cycle_enabled": "Rotate between screens",
        "auto_cycle_sec": "Seconds per screen",
        "alert_low": "Low below",
        "alert_high": "High above",
        "alert_snooze_min": "Snooze (minutes)",
        "use_mmol": "Use mmol/L",
        "data_source": "Source",
        "auto_update_hour": "Install time",
        "auto_update_enabled": "Update automatically",
        "dexcom_us": "Dexcom US server",
        "libre_email": "LibreLinkUp email",
        "libre_password": "LibreLinkUp password",
        "server_url": "Nightscout address",
        "auth_token": "Nightscout token",
        "ambient_creature": "Pixel Pet",
        "ambient_character": "Pixel Pet",
        "default_mode": "Default view",
        "wifi_security": "Wi-Fi security",
        "poll_interval": "Check every (seconds)",
        "stale_timeout_min": "Stale timeout (minutes)",
        "show_delta": "Show change beside glucose",
        "auto_brightness": "Auto brightness",
        "thresh_urgent_low": "Urgent low",
        "thresh_low": "Low",
        "thresh_high": "High",
        "thresh_urgent_high": "Urgent high",
        "device_name": "Clock name",
    ]

    public static let fieldChoices: [String: [Int: String]] = [
        "data_source": [0: "Nightscout", 1: "Dexcom Share", 2: "Demo mode", 3: "FreeStyle Libre"],
        "alert_mode": [0: "Low & High", 1: "Low only", 2: "High only"],
        "alarm_style": [0: "Steady beeps", 1: "Chirps", 2: "Warble", 3: "Siren", 4: "Mix"],
        "alarm_hz": [2000: "2000 Hz", 2500: "2500 Hz", 2800: "2800 Hz (default)", 3000: "3000 Hz"],
        "default_mode": [0: "Blood Sugar", 1: "Time", 2: "Weather", 3: "Pixel Pet"],
        "sysmon_display_mode": [0: "Number", 1: "Bar"],
        "date_format": [0: "11/29", 1: "Nov 29", 2: "29/11"],
    ]

    public static let friendlyDisplayModes: [String: String] = [
        "GLUCOSE": "Blood Sugar",
        "TREND": "Trend",
        "TIME": "Clock",
        "DATE": "Date",
        "WEATHER": "Weather",
        "AMBIENT_CREATURE": "Display Pet",
        "AMBIENT_FISH": "Display Pet",
        "TIMER": "Pomodoro",
        "STOPWATCH": "Stopwatch",
        "SYSMON": "System Monitor",
        "COUNTDOWN": "Countdown",
        "NOTIFY": "Notification",
        "MESSAGE": "Message",
        "CONNECTION_INFO": "Connection",
        "STALE": "Stale Reading",
        "NO_DATA": "Waiting for Data",
        "NO_WIFI": "No Wi-Fi",
        "NO_CFG": "Setup Needed",
        "NET_LIMITED": "Limited Network",
        "SETUP_AP": "Setup Mode",
        "BOOT": "Starting Up",
    ]

    public static let timeZones: [TimeZoneSpec] = [
        TimeZoneSpec(name: "Eastern · New York", posix: "EST5EDT,M3.2.0,M11.1.0", observesDaylightSaving: true),
        TimeZoneSpec(name: "Central · Chicago", posix: "CST6CDT,M3.2.0,M11.1.0", observesDaylightSaving: true),
        TimeZoneSpec(name: "Mountain · Denver", posix: "MST7MDT,M3.2.0,M11.1.0", observesDaylightSaving: true),
        TimeZoneSpec(name: "Pacific · Los Angeles", posix: "PST8PDT,M3.2.0,M11.1.0", observesDaylightSaving: true),
        TimeZoneSpec(name: "Alaska · Anchorage", posix: "AKST9AKDT,M3.2.0,M11.1.0", observesDaylightSaving: true),
        TimeZoneSpec(name: "Hawaii · Honolulu", posix: "HST10", observesDaylightSaving: false),
        TimeZoneSpec(name: "Arizona · Phoenix", posix: "MST7", observesDaylightSaving: false),
        TimeZoneSpec(name: "Atlantic · Halifax", posix: "AST4ADT,M3.2.0,M11.1.0", observesDaylightSaving: true),
        TimeZoneSpec(name: "Brazil · São Paulo", posix: "<-03>3", observesDaylightSaving: false),
        TimeZoneSpec(name: "Greenwich Mean Time · GMT", posix: "GMT0", observesDaylightSaving: false),
        TimeZoneSpec(name: "Coordinated Universal Time · UTC", posix: "UTC0", observesDaylightSaving: false),
        TimeZoneSpec(name: "United Kingdom · London", posix: "GMT0BST,M3.5.0/1,M10.5.0", observesDaylightSaving: true),
        TimeZoneSpec(name: "Central Europe · Paris", posix: "CET-1CEST,M3.5.0,M10.5.0/3", observesDaylightSaving: true),
        TimeZoneSpec(name: "Eastern Europe · Athens", posix: "EET-2EEST,M3.5.0/3,M10.5.0/4", observesDaylightSaving: true),
        TimeZoneSpec(name: "East Africa · Addis Ababa", posix: "EAT-3", observesDaylightSaving: false),
        TimeZoneSpec(name: "Gulf · Dubai", posix: "<+04>-4", observesDaylightSaving: false),
        TimeZoneSpec(name: "India · Kolkata", posix: "IST-5:30", observesDaylightSaving: false),
        TimeZoneSpec(name: "China · Shanghai", posix: "CST-8", observesDaylightSaving: false),
        TimeZoneSpec(name: "Japan · Tokyo", posix: "JST-9", observesDaylightSaving: false),
        TimeZoneSpec(name: "Australia · Sydney", posix: "AEST-10AEDT,M10.1.0,M4.1.0/3", observesDaylightSaving: true),
        TimeZoneSpec(name: "New Zealand · Auckland", posix: "NZST-12NZDT,M9.5.0,M4.1.0/3", observesDaylightSaving: true),
    ]

    public static let ianaToPosix: [String: String] = [
        "America/New_York": "EST5EDT,M3.2.0,M11.1.0",
        "America/Detroit": "EST5EDT,M3.2.0,M11.1.0",
        "America/Toronto": "EST5EDT,M3.2.0,M11.1.0",
        "America/Indiana/Indianapolis": "EST5EDT,M3.2.0,M11.1.0",
        "America/Chicago": "CST6CDT,M3.2.0,M11.1.0",
        "America/Winnipeg": "CST6CDT,M3.2.0,M11.1.0",
        "America/Denver": "MST7MDT,M3.2.0,M11.1.0",
        "America/Edmonton": "MST7MDT,M3.2.0,M11.1.0",
        "America/Phoenix": "MST7",
        "America/Los_Angeles": "PST8PDT,M3.2.0,M11.1.0",
        "America/Vancouver": "PST8PDT,M3.2.0,M11.1.0",
        "America/Anchorage": "AKST9AKDT,M3.2.0,M11.1.0",
        "America/Halifax": "AST4ADT,M3.2.0,M11.1.0",
        "America/Sao_Paulo": "<-03>3",
        "America/Argentina/Buenos_Aires": "<-03>3",
        "Pacific/Honolulu": "HST10",
        "Europe/London": "GMT0BST,M3.5.0/1,M10.5.0",
        "Europe/Dublin": "GMT0BST,M3.5.0/1,M10.5.0",
        "Europe/Paris": "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Berlin": "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Madrid": "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Rome": "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Amsterdam": "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Zurich": "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Brussels": "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Vienna": "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Stockholm": "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Warsaw": "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Athens": "EET-2EEST,M3.5.0/3,M10.5.0/4",
        "Europe/Helsinki": "EET-2EEST,M3.5.0/3,M10.5.0/4",
        "Europe/Bucharest": "EET-2EEST,M3.5.0/3,M10.5.0/4",
        "Europe/Sofia": "EET-2EEST,M3.5.0/3,M10.5.0/4",
        "Africa/Addis_Ababa": "EAT-3",
        "Africa/Nairobi": "EAT-3",
        "Asia/Dubai": "<+04>-4",
        "Asia/Muscat": "<+04>-4",
        "Asia/Kolkata": "IST-5:30",
        "Asia/Calcutta": "IST-5:30",
        "Asia/Shanghai": "CST-8",
        "Asia/Hong_Kong": "CST-8",
        "Asia/Singapore": "CST-8",
        "Asia/Taipei": "CST-8",
        "Australia/Perth": "CST-8",
        "Asia/Tokyo": "JST-9",
        "Asia/Seoul": "JST-9",
        "Australia/Sydney": "AEST-10AEDT,M10.1.0,M4.1.0/3",
        "Australia/Melbourne": "AEST-10AEDT,M10.1.0,M4.1.0/3",
        "Australia/Hobart": "AEST-10AEDT,M10.1.0,M4.1.0/3",
        "Australia/Canberra": "AEST-10AEDT,M10.1.0,M4.1.0/3",
        "Pacific/Auckland": "NZST-12NZDT,M9.5.0,M4.1.0/3",
        "UTC": "UTC0",
        "GMT": "GMT0",
        "Etc/UTC": "UTC0",
        "Etc/GMT": "GMT0",
    ]

    public static let fixedOffsetToPosix: [Int: String] = [
        -36000: "HST10",
        -25200: "MST7",
        -10800: "<-03>3",
        0: "UTC0",
        10800: "EAT-3",
        14400: "<+04>-4",
        19800: "IST-5:30",
        28800: "CST-8",
        32400: "JST-9",
    ]

    public static let petPalette: [Character: UInt32] = [
        "W": 0xD1FFF1,
        "M": 0x86DFD1,
        "S": 0x4B9D9D,
        "E": 0x0B1725,
        "O": 0xFF9D48,
        "Y": 0xFFD47C,
        "R": 0xE57439,
        "P": 0xFFC8D9,
        "G": 0xEC779E,
        "L": 0x94E6A1,
        "D": 0x50AD7C,
        "H": 0xFF83AC,
        "C": 0xFFF1D7,
        "V": 0xC997FF,
        "T": 0x8F5C47,
        "B": 0x74BFDC,
    ]

    public static let pets: [PetSpec] = [
        PetSpec(id: 0, name: "Pip", species: "Goldfish", description: "A goldfish with a golden tail", sprite: [".....YY......", "....OOOOO..Y.", "..YOOOOOOOYY.", ".OOOEOOOOOYYY", "..OOOOOOOOYY.", "...RRRORR..Y.", "......Y......"]),
        PetSpec(id: 1, name: "Boo", species: "Ghost", description: "A floating mint-white ghost", sprite: ["...WWW...", "..WWWWW..", ".WWWWWWW.", ".WEWWEWW.", ".WWWWWWW.", ".MWWEWWM.", ".MM.M.MM."]),
        PetSpec(id: 2, name: "Mochi", species: "Axolotl", description: "A pink axolotl with rosy gills", sprite: [".G.......G.", "..GPPPPPG..", "G.PPPPPPP.G", ".GPEPPPEPG.", "G.PGPEPGP.G", "...PPPPP...", "..P.....P.."]),
        PetSpec(id: 3, name: "Sprout", species: "Dinosaur", description: "A green dinosaur with tiny feet", sprite: ["............", "......LLLLL.", ".....LLLELLL", ".....LLLLLLL", "L...DLLLL...", "LL.DLLLLLL..", ".LLLLLYL....", "...LL.LL...."]),
        PetSpec(id: 4, name: "Pebble", species: "Turtle", description: "A gentle turtle with a patterned shell", sprite: ["..............", "....LLLL......", "...LDLLDL.....", "..LDDLDDDL.LL.", "..LDLLLDLL.LEL", ".LLLLLLLLLLLL.", "...L....L.....", "..LL...LL....."]),
        PetSpec(id: 5, name: "Inky", species: "Octopus", description: "A lavender octopus with waving arms", sprite: ["....VVVV......", "...VVVVVV.....", "..VVVVVVVV....", "..VCEVVCEV....", "..VVVVVVVV....", "...VVVVVV.....", "..VV.VV.VV....", ".VV..VV..VV..."]),
        PetSpec(id: 6, name: "Maple", species: "Red panda", description: "A red panda with cream cheeks and a striped tail", sprite: [".O...O........", ".OCCCO........", "OOOOOOO.......", "OCECECO....OO.", "OCCYCCO...OYY.", ".OOOOO...YYOO.", ".TTTTT.OOYY...", ".TT.TT.OO....."]),
    ]

    public static let glucoseColumns: [String: [Int]] = [
        "tall0": [62, 65, 65, 62],
        "tall1": [0, 66, 127, 64],
        "tall2": [98, 81, 73, 70],
        "tall3": [65, 73, 73, 54],
        "tall4": [15, 8, 8, 127],
        "tall5": [79, 73, 73, 49],
        "tall6": [62, 73, 73, 48],
        "tall7": [1, 113, 13, 3],
        "tall8": [54, 73, 73, 54],
        "tall9": [6, 73, 73, 62],
        "narrow0": [127, 65, 127],
        "narrow1": [66, 127, 64],
        "narrow2": [121, 73, 79],
        "narrow3": [73, 73, 127],
        "narrow4": [15, 8, 127],
        "narrow5": [79, 73, 121],
        "narrow6": [127, 73, 121],
        "narrow7": [1, 121, 7],
        "narrow8": [127, 73, 127],
        "narrow9": [79, 73, 127],
        "small0": [62, 34, 62],
        "small1": [36, 62, 32],
        "small2": [50, 42, 36],
        "small3": [34, 42, 20],
        "small4": [14, 8, 62],
        "small5": [46, 42, 18],
        "small6": [60, 42, 58],
        "small7": [2, 58, 6],
        "small8": [62, 42, 62],
        "small9": [46, 42, 30],
        "tightRisingFast": [10, 117, 10],
        "tightRising": [2, 127, 2],
        "tightFlat": [42, 28, 8],
        "tightFalling": [32, 127, 32],
        "tightFallingFast": [40, 87, 40],
        "tightFortyFiveUp": [26, 6, 14],
        "tightFortyFiveDown": [44, 48, 56],
        "RisingFast": [2, 127, 2, 127, 2],
        "Rising": [4, 2, 127, 2, 4],
        "Flat": [8, 8, 42, 28, 8],
        "Falling": [16, 32, 127, 32, 16],
        "FallingFast": [32, 127, 32, 127, 32],
        "FortyFiveUp": [17, 9, 5, 3, 31],
        "FortyFiveDown": [68, 72, 80, 96, 124],
        "small+": [8, 28, 8],
        "small-": [8, 8, 8],
        "large0": [62, 81, 73, 69, 62],
        "large1": [0, 66, 127, 64, 0],
        "large2": [66, 97, 81, 73, 70],
        "large3": [33, 65, 69, 75, 49],
        "large4": [24, 20, 18, 127, 16],
        "large5": [39, 69, 69, 69, 57],
        "large6": [60, 74, 73, 73, 48],
        "large7": [1, 113, 9, 5, 3],
        "large8": [54, 73, 73, 73, 54],
        "large9": [6, 73, 73, 41, 30],
        "large.": [0, 96, 96, 0, 0],
    ]

    public static let ledGlyphs: [Character: [String]] = [
        "0": [".##.", "#..#", "#..#", "#..#", "#..#", "#..#", ".##."],
        "1": ["..#.", ".##.", "..#.", "..#.", "..#.", "..#.", ".###"],
        "2": [".##.", "#..#", "...#", "..#.", ".#..", "#...", "####"],
        "3": ["###.", "...#", "...#", ".##.", "...#", "...#", "###."],
        "4": ["..#.", ".##.", "#.#.", "####", "..#.", "..#.", "..#."],
        "5": ["####", "#...", "###.", "...#", "...#", "#..#", ".##."],
        "6": [".##.", "#...", "#...", "###.", "#..#", "#..#", ".##."],
        "7": ["####", "...#", "..#.", "..#.", ".#..", ".#..", ".#.."],
        "8": [".##.", "#..#", "#..#", ".##.", "#..#", "#..#", ".##."],
        "9": [".##.", "#..#", "#..#", ".###", "...#", "#..#", ".##."],
        "A": [".##.", "#..#", "#..#", "####", "#..#", "#..#", "#..#"],
        "B": ["###.", "#..#", "#..#", "###.", "#..#", "#..#", "###."],
        "C": [".##.", "#..#", "#...", "#...", "#...", "#..#", ".##."],
        "D": ["###.", "#..#", "#..#", "#..#", "#..#", "#..#", "###."],
        "E": ["####", "#...", "#...", "###.", "#...", "#...", "####"],
        "F": ["####", "#...", "#...", "###.", "#...", "#...", "#..."],
        "G": [".##.", "#..#", "#...", "#.##", "#..#", "#..#", ".###"],
        "H": ["#..#", "#..#", "#..#", "####", "#..#", "#..#", "#..#"],
        "I": ["###", ".#.", ".#.", ".#.", ".#.", ".#.", "###"],
        "L": ["#...", "#...", "#...", "#...", "#...", "#...", "####"],
        "M": ["#...#", "##.##", "#.#.#", "#...#", "#...#", "#...#", "#...#"],
        "N": ["#..#", "##.#", "#.##", "#..#", "#..#", "#..#", "#..#"],
        "O": [".##.", "#..#", "#..#", "#..#", "#..#", "#..#", ".##."],
        "P": ["###.", "#..#", "#..#", "###.", "#...", "#...", "#..."],
        "R": ["###.", "#..#", "#..#", "###.", "#.#.", "#..#", "#..#"],
        "S": [".###", "#...", ".##.", "...#", "...#", "#..#", ".##."],
        "T": ["###", ".#.", ".#.", ".#.", ".#.", ".#.", ".#."],
        "U": ["#..#", "#..#", "#..#", "#..#", "#..#", "#..#", ".##."],
        "V": ["#..#", "#..#", "#..#", "#..#", "#..#", ".##.", "..#."],
        "W": ["#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"],
        "d": ["...#", "...#", ".###", "#..#", "#..#", "#..#", ".###"],
        "h": ["#...", "#...", "###.", "#..#", "#..#", "#..#", "#..#"],
        "m": [".....", ".....", "##.#.", "#.#.#", "#.#.#", "#...#", "#...#"],
        "%": ["##..", "##.#", "..#.", ".#..", "#.##", "..##", "...."],
        "!": ["#", "#", "#", "#", "#", ".", "#"],
        ":": [".", "#", ".", ".", ".", "#", "."],
        ".": [".", ".", ".", ".", ".", ".", "#"],
        "°": [".#.", "#.#", ".#.", "...", "...", "...", "..."],
        "-": ["...", "...", "...", "###", "...", "...", "..."],
        ">": [".....", "..#..", "...#.", "#####", "...#.", "..#..", "....."],
        "v": ["..#..", "..#..", "..#..", "#.#.#", ".###.", "..#..", "....."],
        " ": ["..", "..", "..", "..", "..", "..", ".."],
    ]

    public static let sunSprite: [String] = ["s..s..s", ".s.s.s.", "..sss..", "sssssss", "..sss..", ".s.s.s.", "s..s..s"]

    public enum DesignTokens {
        public static let background: (light: UInt32, dark: UInt32) = (0xFFFFFF, 0x0F1117)
        public static let surface: (light: UInt32, dark: UInt32) = (0xF2F6F3, 0x1A211D)
        public static let card: (light: UInt32, dark: UInt32) = (0xFFFFFF, 0x222B26)
        public static let input: (light: UInt32, dark: UInt32) = (0xF2F6F3, 0x1A211D)
        public static let border: (light: UInt32, dark: UInt32) = (0xDCE5DF, 0x2B3530)
        public static let accent: (light: UInt32, dark: UInt32) = (0x188A4A, 0x39D97A)
        public static let accentTint: (light: UInt32, dark: UInt32) = (0xE4F4EA, 0x163222)
        public static let text: (light: UInt32, dark: UInt32) = (0x101814, 0xEFF4F1)
        public static let secondary: (light: UInt32, dark: UInt32) = (0x5B6B62, 0x99ABA0)
        public static let buttonText: (light: UInt32, dark: UInt32) = (0xFFFFFF, 0x0B1E13)
        public static let dangerTint: (light: UInt32, dark: UInt32) = (0xFDECEC, 0x361B1B)
        public static let warningTint: (light: UInt32, dark: UInt32) = (0xFEF4E5, 0x332714)
        public static let segmentedTrack: (light: UInt32, dark: UInt32) = (0xE6ECE8, 0x222A25)
        public static let heroGreen: UInt32 = 0x22A45D
        public static let heroGreenSoft: UInt32 = 0x3DB771
        public static let heroNight: UInt32 = 0x0E271B
        public static let heroNightSoft: UInt32 = 0x163A28
        public static let ledBody: UInt32 = 0x111513
        public static let ledOff: UInt32 = 0x1F2823
        public static let ledMint: UInt32 = 0x6CF7A0
        public static let ledLow: UInt32 = 0xFF7A5C
        public static let ledAmber: UInt32 = 0xFFB23F
        public static let ledSun: UInt32 = 0xFFC857
        public static let dockBackground: UInt32 = 0x0F1A14
        public static let amberText: UInt32 = 0xC9761B
        public static let dangerRed: UInt32 = 0xD0453B
    }

    public static func helpTopics(phoneName: String = "iPhone") -> [HelpTopicSpec] {
        [
            HelpTopicSpec(id: "not-found", icon: "powerplug", title: "Clock not found", subtitle: "Try these in order.", steps: ["Check that the clock is plugged in and showing the time".replacingOccurrences(of: "{phone}", with: phoneName), "Put your {phone} on the same Wi-Fi as the clock".replacingOccurrences(of: "{phone}", with: phoneName), "Keep your {phone} within a few steps of the clock".replacingOccurrences(of: "{phone}", with: phoneName)], showHardwareButtons: false),
            HelpTopicSpec(id: "readings", icon: "drop", title: "Readings stopped", subtitle: "Check your connection and sign-in.", steps: ["Open Check connection in Clock settings to see which step failed".replacingOccurrences(of: "{phone}", with: phoneName), "Make sure your Dexcom, Libre, or Nightscout login is still active".replacingOccurrences(of: "{phone}", with: phoneName), "Check that your Wi-Fi network has internet access".replacingOccurrences(of: "{phone}", with: phoneName)], showHardwareButtons: false),
            HelpTopicSpec(id: "wifi", icon: "wifi", title: "Wi-Fi won’t connect", subtitle: "SugarClock uses 2.4 GHz Wi-Fi.", steps: ["Choose a 2.4 GHz network (5 GHz-only networks won’t appear)".replacingOccurrences(of: "{phone}", with: phoneName), "Double-check the Wi-Fi password for typos".replacingOccurrences(of: "{phone}", with: phoneName), "If a test fails, your clock automatically keeps its previous network".replacingOccurrences(of: "{phone}", with: phoneName)], showHardwareButtons: false),
            HelpTopicSpec(id: "pair", icon: "bluetooth", title: "Pair or replace a phone", subtitle: "Use the buttons on top of the clock.", steps: ["Hold the middle button for 3 seconds, then let go when PAIR appears".replacingOccurrences(of: "{phone}", with: phoneName), "Enter the 6-digit code shown on the display".replacingOccurrences(of: "{phone}", with: phoneName), "If re-pairing the same phone, forget SugarClock in {phone} Bluetooth Settings first".replacingOccurrences(of: "{phone}", with: phoneName)], showHardwareButtons: true),
            HelpTopicSpec(id: "offline", icon: "edit", title: "Changing settings offline", subtitle: "Edit anytime, send when nearby.", steps: ["Make changes across any screen — they wait safely on your {phone}".replacingOccurrences(of: "{phone}", with: phoneName), "Tap the bottom bar to review or drop individual edits".replacingOccurrences(of: "{phone}", with: phoneName), "Tap Send to clock when you’re back on the same Wi-Fi or near the clock".replacingOccurrences(of: "{phone}", with: phoneName)], showHardwareButtons: false),
            HelpTopicSpec(id: "about", icon: "book", title: "What SugarClock can do", subtitle: "Your glucose and more, at a glance.", steps: ["Live blood sugar from Dexcom Share, FreeStyle Libre, or Nightscout".replacingOccurrences(of: "{phone}", with: phoneName), "Audible low & high alarms with one-tap middle-button snooze".replacingOccurrences(of: "{phone}", with: phoneName), "Time, Weather, Pixel Pets, Pomodoro, Countdown, and Stopwatch".replacingOccurrences(of: "{phone}", with: phoneName)], showHardwareButtons: false),
        ]
    }
}
