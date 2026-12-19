// GENERATED FILE — DO NOT EDIT DIRECTLY.
// Source: protocol/companion/*.json via scripts/generate_companion_spec.py
package com.sugarclock.companion.core

object CompanionSpec {
    data class FieldSpec(
        val key: String,
        val type: String,
        val min: Int? = null,
        val max: Int? = null,
        val maxLength: Int? = null,
    )

    data class TimeZoneSpec(
        val name: String,
        val posix: String,
        val observesDaylightSaving: Boolean,
    )

    data class PetSpec(
        val id: Int,
        val key: String,
        val name: String,
        val species: String,
        val description: String,
        val sprite: List<String>,
    )

    data class HelpTopicSpec(
        val id: String,
        val icon: String,
        val title: String,
        val subtitle: String,
        val steps: List<String>,
        val showHardwareButtons: Boolean,
    )

    data class AdaptiveColor(val light: Long, val dark: Long)

    object ProtocolConstants {
        const val SERVICE_UUID = "ca7c0001-63a2-4b7c-9a5b-763e4e0c1000"
        const val REQUEST_UUID = "ca7c0002-63a2-4b7c-9a5b-763e4e0c1000"
        const val RESPONSE_UUID = "ca7c0003-63a2-4b7c-9a5b-763e4e0c1000"
        const val LOCAL_ONLY_UUID_PREFIX = "5C0C1000-0000-4000-8000-"
        const val MAX_MESSAGE_BYTES = 4096
        const val MAX_PACKET_BYTES = 180
        const val CONNECTION_TIMEOUT_MS = 60000L
        const val DISCOVERY_TIMEOUT_MS = 15000L
        const val NEW_CLOCK_MAX_ATTEMPTS = 3
        val localCapabilities: List<String> = listOf("settings.patch", "schema", "wifi.trial", "ota.signed_wifi", "identify", "alarm.test")
    }

    val colorKeys: Set<String> = setOf("color_urgent_low", "color_low", "color_in_range", "color_high", "color_urgent_high", "color_stale", "color_clock", "color_weather")
    val knownSecrets: Set<String> = setOf("wifi_password", "wifi_eap_password", "dexcom_password", "auth_token", "server_url", "weather_api_key", "libre_email", "libre_password")

    val fields: List<FieldSpec> = listOf(
        FieldSpec(key = "glucose_enabled", type = "bool"),
        FieldSpec(key = "data_source", type = "int", min = 0, max = 3),
        FieldSpec(key = "server_url", type = "secret", maxLength = 255),
        FieldSpec(key = "auth_token", type = "secret", maxLength = 255),
        FieldSpec(key = "dexcom_username", type = "text", maxLength = 63),
        FieldSpec(key = "dexcom_password", type = "secret", maxLength = 63),
        FieldSpec(key = "dexcom_us", type = "bool"),
        FieldSpec(key = "libre_email", type = "secret", maxLength = 63),
        FieldSpec(key = "libre_password", type = "secret", maxLength = 63),
        FieldSpec(key = "ambient_style", type = "int", min = 0, max = 2),
        FieldSpec(key = "ambient_use_glucose_colors", type = "bool"),
        FieldSpec(key = "glucose_only_when_low", type = "bool"),
        FieldSpec(key = "poll_interval", type = "int", min = 15, max = 3600),
        FieldSpec(key = "brightness", type = "int", min = 1, max = 255),
        FieldSpec(key = "auto_brightness", type = "bool"),
        FieldSpec(key = "show_delta", type = "bool"),
        FieldSpec(key = "use_mmol", type = "bool"),
        FieldSpec(key = "thresh_urgent_low", type = "int", min = 20, max = 600),
        FieldSpec(key = "thresh_low", type = "int", min = 20, max = 600),
        FieldSpec(key = "thresh_high", type = "int", min = 20, max = 600),
        FieldSpec(key = "thresh_urgent_high", type = "int", min = 20, max = 600),
        FieldSpec(key = "timezone", type = "text", maxLength = 63),
        FieldSpec(key = "use_24h", type = "bool"),
        FieldSpec(key = "time_display_enabled", type = "bool"),
        FieldSpec(key = "default_mode", type = "int", min = 0, max = 3),
        FieldSpec(key = "ambient_enabled", type = "bool"),
        FieldSpec(key = "ambient_character", type = "int", min = 0, max = 6),
        FieldSpec(key = "ambient_seasonal", type = "bool"),
        FieldSpec(key = "alert_enabled", type = "bool"),
        FieldSpec(key = "alert_mode", type = "int", min = 0, max = 2),
        FieldSpec(key = "alert_low", type = "int", min = 20, max = 600),
        FieldSpec(key = "alert_high", type = "int", min = 20, max = 600),
        FieldSpec(key = "alert_snooze_min", type = "int", min = 1, max = 120),
        FieldSpec(key = "alarm_hz", type = "int", min = 200, max = 8000),
        FieldSpec(key = "alarm_style", type = "int", min = 0, max = 4),
        FieldSpec(key = "color_urgent_low", type = "int", min = 0, max = 16777215),
        FieldSpec(key = "color_low", type = "int", min = 0, max = 16777215),
        FieldSpec(key = "color_in_range", type = "int", min = 0, max = 16777215),
        FieldSpec(key = "color_high", type = "int", min = 0, max = 16777215),
        FieldSpec(key = "color_urgent_high", type = "int", min = 0, max = 16777215),
        FieldSpec(key = "color_stale", type = "int", min = 0, max = 16777215),
        FieldSpec(key = "color_clock", type = "int", min = 0, max = 16777215),
        FieldSpec(key = "color_weather", type = "int", min = 0, max = 16777215),
        FieldSpec(key = "night_mode_enabled", type = "bool"),
        FieldSpec(key = "night_start_hour", type = "int", min = 0, max = 23),
        FieldSpec(key = "night_end_hour", type = "int", min = 0, max = 23),
        FieldSpec(key = "night_brightness", type = "int", min = 1, max = 255),
        FieldSpec(key = "stale_timeout_min", type = "int", min = 5, max = 60),
        FieldSpec(key = "weather_enabled", type = "bool"),
        FieldSpec(key = "weather_api_key", type = "secret", maxLength = 47),
        FieldSpec(key = "weather_city", type = "text", maxLength = 63),
        FieldSpec(key = "weather_use_f", type = "bool"),
        FieldSpec(key = "weather_poll_min", type = "int", min = 5, max = 60),
        FieldSpec(key = "date_on_time_screen", type = "bool"),
        FieldSpec(key = "date_format", type = "int", min = 0, max = 2),
        FieldSpec(key = "timer_enabled", type = "bool"),
        FieldSpec(key = "timer_work_min", type = "int", min = 1, max = 120),
        FieldSpec(key = "timer_break_min", type = "int", min = 1, max = 60),
        FieldSpec(key = "timer_long_break_min", type = "int", min = 1, max = 60),
        FieldSpec(key = "timer_sessions", type = "int", min = 1, max = 12),
        FieldSpec(key = "timer_buzzer", type = "bool"),
        FieldSpec(key = "stopwatch_enabled", type = "bool"),
        FieldSpec(key = "notify_enabled", type = "bool"),
        FieldSpec(key = "notify_default_duration", type = "int", min = 5, max = 600),
        FieldSpec(key = "notify_allow_buzzer", type = "bool"),
        FieldSpec(key = "sysmon_enabled", type = "bool"),
        FieldSpec(key = "sysmon_label", type = "text", maxLength = 7),
        FieldSpec(key = "sysmon_display_mode", type = "int", min = 0, max = 1),
        FieldSpec(key = "sysmon_warn_pct", type = "int", min = 0, max = 100),
        FieldSpec(key = "sysmon_crit_pct", type = "int", min = 0, max = 100),
        FieldSpec(key = "auto_cycle_enabled", type = "bool"),
        FieldSpec(key = "auto_cycle_sec", type = "int", min = 3, max = 300),
        FieldSpec(key = "auto_update_enabled", type = "bool"),
        FieldSpec(key = "auto_update_hour", type = "int", min = 0, max = 23),
        FieldSpec(key = "countdown_enabled", type = "bool"),
        FieldSpec(key = "countdown_name", type = "text", maxLength = 15),
        FieldSpec(key = "countdown_target", type = "int", min = 0, max = 2147483647),
        FieldSpec(key = "device_name", type = "text", maxLength = 47),
    )

    val wifiMetadata: List<FieldSpec> = listOf(
        FieldSpec(key = "wifi_ssid", type = "text", maxLength = 32),
        FieldSpec(key = "wifi_password", type = "secret", maxLength = 63),
        FieldSpec(key = "wifi_security", type = "int", min = 0, max = 1),
        FieldSpec(key = "wifi_eap_method", type = "int", min = 0, max = 1),
        FieldSpec(key = "wifi_identity", type = "text", maxLength = 63),
        FieldSpec(key = "wifi_eap_password", type = "secret", maxLength = 63),
        FieldSpec(key = "wifi_anon_identity", type = "text", maxLength = 63),
        FieldSpec(key = "wifi_validate_ca", type = "bool"),
    )

    val fieldLabels: Map<String, String> = mapOf(
        "weather_enabled" to "Enabled",
        "weather_city" to "Location",
        "weather_api_key" to "OpenWeather API key",
        "weather_use_f" to "Use Fahrenheit",
        "weather_poll_min" to "Refresh interval (minutes)",
        "timer_enabled" to "Enabled",
        "timer_work_min" to "Focus (minutes)",
        "timer_break_min" to "Short break (minutes)",
        "timer_long_break_min" to "Long break (minutes)",
        "timer_sessions" to "Sessions before a long break",
        "timer_buzzer" to "Sound",
        "stopwatch_enabled" to "Enabled",
        "countdown_enabled" to "Enabled",
        "countdown_name" to "Event name",
        "countdown_target" to "Event date and time",
        "sysmon_enabled" to "Enabled",
        "sysmon_label" to "Label",
        "sysmon_display_mode" to "Display style",
        "sysmon_warn_pct" to "Warning (%)",
        "sysmon_crit_pct" to "Critical (%)",
        "glucose_enabled" to "Blood sugar readings",
        "timezone" to "Time zone",
        "use_24h" to "24-hour time",
        "date_on_time_screen" to "Show date",
        "date_format" to "Date format",
        "ambient_enabled" to "Enabled",
        "ambient_seasonal" to "Holiday outfits",
        "alert_enabled" to "Enabled",
        "alert_mode" to "Alarm for",
        "alarm_style" to "Alarm sound",
        "alarm_hz" to "Alarm pitch",
        "time_display_enabled" to "Enabled",
        "auto_cycle_enabled" to "Rotate between screens",
        "auto_cycle_sec" to "Seconds per screen",
        "alert_low" to "Low below",
        "alert_high" to "High above",
        "alert_snooze_min" to "Snooze (minutes)",
        "use_mmol" to "Use mmol/L",
        "data_source" to "Source",
        "auto_update_hour" to "Install time",
        "auto_update_enabled" to "Update automatically",
        "dexcom_us" to "Dexcom US server",
        "libre_email" to "LibreLinkUp email",
        "libre_password" to "LibreLinkUp password",
        "server_url" to "Nightscout address",
        "auth_token" to "Nightscout token",
        "ambient_creature" to "Pixel Pet",
        "ambient_character" to "Pixel Pet",
        "default_mode" to "Default view",
        "wifi_security" to "Wi-Fi security",
        "poll_interval" to "Check every (seconds)",
        "stale_timeout_min" to "Stale timeout (minutes)",
        "show_delta" to "Show change beside glucose",
        "auto_brightness" to "Auto brightness",
        "thresh_urgent_low" to "Urgent low",
        "thresh_low" to "Low",
        "thresh_high" to "High",
        "thresh_urgent_high" to "Urgent high",
        "device_name" to "Clock name",
    )

    val fieldChoices: Map<String, Map<Int, String>> = mapOf(
        "data_source" to mapOf(0 to "Nightscout", 1 to "Dexcom Share", 2 to "Demo mode", 3 to "FreeStyle Libre"),
        "alert_mode" to mapOf(0 to "Low & High", 1 to "Low only", 2 to "High only"),
        "alarm_style" to mapOf(0 to "Steady beeps", 1 to "Chirps", 2 to "Warble", 3 to "Siren", 4 to "Mix"),
        "alarm_hz" to mapOf(2000 to "2000 Hz", 2500 to "2500 Hz", 2800 to "2800 Hz (default)", 3000 to "3000 Hz"),
        "default_mode" to mapOf(0 to "Blood Sugar", 1 to "Time", 2 to "Weather", 3 to "Pixel Pet"),
        "sysmon_display_mode" to mapOf(0 to "Number", 1 to "Bar"),
        "date_format" to mapOf(0 to "11/29", 1 to "Nov 29", 2 to "29/11"),
    )

    val friendlyDisplayModes: Map<String, String> = mapOf(
        "GLUCOSE" to "Blood Sugar",
        "TREND" to "Trend",
        "TIME" to "Clock",
        "DATE" to "Date",
        "WEATHER" to "Weather",
        "AMBIENT_CREATURE" to "Display Pet",
        "AMBIENT_FISH" to "Display Pet",
        "TIMER" to "Pomodoro",
        "STOPWATCH" to "Stopwatch",
        "SYSMON" to "System Monitor",
        "COUNTDOWN" to "Countdown",
        "NOTIFY" to "Notification",
        "MESSAGE" to "Message",
        "CONNECTION_INFO" to "Connection",
        "STALE" to "Stale Reading",
        "NO_DATA" to "Waiting for Data",
        "NO_WIFI" to "No Wi-Fi",
        "NO_CFG" to "Setup Needed",
        "NET_LIMITED" to "Limited Network",
        "SETUP_AP" to "Setup Mode",
        "BOOT" to "Starting Up",
    )

    val timeZones: List<TimeZoneSpec> = listOf(
        TimeZoneSpec("Eastern · New York", "EST5EDT,M3.2.0,M11.1.0", true),
        TimeZoneSpec("Central · Chicago", "CST6CDT,M3.2.0,M11.1.0", true),
        TimeZoneSpec("Mountain · Denver", "MST7MDT,M3.2.0,M11.1.0", true),
        TimeZoneSpec("Pacific · Los Angeles", "PST8PDT,M3.2.0,M11.1.0", true),
        TimeZoneSpec("Alaska · Anchorage", "AKST9AKDT,M3.2.0,M11.1.0", true),
        TimeZoneSpec("Hawaii · Honolulu", "HST10", false),
        TimeZoneSpec("Arizona · Phoenix", "MST7", false),
        TimeZoneSpec("Atlantic · Halifax", "AST4ADT,M3.2.0,M11.1.0", true),
        TimeZoneSpec("Brazil · São Paulo", "<-03>3", false),
        TimeZoneSpec("Greenwich Mean Time · GMT", "GMT0", false),
        TimeZoneSpec("Coordinated Universal Time · UTC", "UTC0", false),
        TimeZoneSpec("United Kingdom · London", "GMT0BST,M3.5.0/1,M10.5.0", true),
        TimeZoneSpec("Central Europe · Paris", "CET-1CEST,M3.5.0,M10.5.0/3", true),
        TimeZoneSpec("Eastern Europe · Athens", "EET-2EEST,M3.5.0/3,M10.5.0/4", true),
        TimeZoneSpec("East Africa · Addis Ababa", "EAT-3", false),
        TimeZoneSpec("Gulf · Dubai", "<+04>-4", false),
        TimeZoneSpec("India · Kolkata", "IST-5:30", false),
        TimeZoneSpec("China · Shanghai", "CST-8", false),
        TimeZoneSpec("Japan · Tokyo", "JST-9", false),
        TimeZoneSpec("Australia · Sydney", "AEST-10AEDT,M10.1.0,M4.1.0/3", true),
        TimeZoneSpec("New Zealand · Auckland", "NZST-12NZDT,M9.5.0,M4.1.0/3", true),
    )

    val ianaToPosix: Map<String, String> = mapOf(
        "America/New_York" to "EST5EDT,M3.2.0,M11.1.0",
        "America/Detroit" to "EST5EDT,M3.2.0,M11.1.0",
        "America/Toronto" to "EST5EDT,M3.2.0,M11.1.0",
        "America/Indiana/Indianapolis" to "EST5EDT,M3.2.0,M11.1.0",
        "America/Chicago" to "CST6CDT,M3.2.0,M11.1.0",
        "America/Winnipeg" to "CST6CDT,M3.2.0,M11.1.0",
        "America/Denver" to "MST7MDT,M3.2.0,M11.1.0",
        "America/Edmonton" to "MST7MDT,M3.2.0,M11.1.0",
        "America/Phoenix" to "MST7",
        "America/Los_Angeles" to "PST8PDT,M3.2.0,M11.1.0",
        "America/Vancouver" to "PST8PDT,M3.2.0,M11.1.0",
        "America/Anchorage" to "AKST9AKDT,M3.2.0,M11.1.0",
        "America/Halifax" to "AST4ADT,M3.2.0,M11.1.0",
        "America/Sao_Paulo" to "<-03>3",
        "America/Argentina/Buenos_Aires" to "<-03>3",
        "Pacific/Honolulu" to "HST10",
        "Europe/London" to "GMT0BST,M3.5.0/1,M10.5.0",
        "Europe/Dublin" to "GMT0BST,M3.5.0/1,M10.5.0",
        "Europe/Paris" to "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Berlin" to "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Madrid" to "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Rome" to "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Amsterdam" to "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Zurich" to "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Brussels" to "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Vienna" to "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Stockholm" to "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Warsaw" to "CET-1CEST,M3.5.0,M10.5.0/3",
        "Europe/Athens" to "EET-2EEST,M3.5.0/3,M10.5.0/4",
        "Europe/Helsinki" to "EET-2EEST,M3.5.0/3,M10.5.0/4",
        "Europe/Bucharest" to "EET-2EEST,M3.5.0/3,M10.5.0/4",
        "Europe/Sofia" to "EET-2EEST,M3.5.0/3,M10.5.0/4",
        "Africa/Addis_Ababa" to "EAT-3",
        "Africa/Nairobi" to "EAT-3",
        "Asia/Dubai" to "<+04>-4",
        "Asia/Muscat" to "<+04>-4",
        "Asia/Kolkata" to "IST-5:30",
        "Asia/Calcutta" to "IST-5:30",
        "Asia/Shanghai" to "CST-8",
        "Asia/Hong_Kong" to "CST-8",
        "Asia/Singapore" to "CST-8",
        "Asia/Taipei" to "CST-8",
        "Australia/Perth" to "CST-8",
        "Asia/Tokyo" to "JST-9",
        "Asia/Seoul" to "JST-9",
        "Australia/Sydney" to "AEST-10AEDT,M10.1.0,M4.1.0/3",
        "Australia/Melbourne" to "AEST-10AEDT,M10.1.0,M4.1.0/3",
        "Australia/Hobart" to "AEST-10AEDT,M10.1.0,M4.1.0/3",
        "Australia/Canberra" to "AEST-10AEDT,M10.1.0,M4.1.0/3",
        "Pacific/Auckland" to "NZST-12NZDT,M9.5.0,M4.1.0/3",
        "UTC" to "UTC0",
        "GMT" to "GMT0",
        "Etc/UTC" to "UTC0",
        "Etc/GMT" to "GMT0",
    )

    val fixedOffsetToPosix: Map<Int, String> = mapOf(
        -36000 to "HST10",
        -25200 to "MST7",
        -10800 to "<-03>3",
        0 to "UTC0",
        10800 to "EAT-3",
        14400 to "<+04>-4",
        19800 to "IST-5:30",
        28800 to "CST-8",
        32400 to "JST-9",
    )

    val petPalette: Map<Char, Int> = mapOf(
        'W' to 0xD1FFF1,
        'M' to 0x86DFD1,
        'S' to 0x4B9D9D,
        'E' to 0x0B1725,
        'O' to 0xFF9D48,
        'Y' to 0xFFD47C,
        'R' to 0xE57439,
        'P' to 0xFFC8D9,
        'G' to 0xEC779E,
        'L' to 0x94E6A1,
        'D' to 0x50AD7C,
        'H' to 0xFF83AC,
        'C' to 0xFFF1D7,
        'V' to 0xC997FF,
        'T' to 0x8F5C47,
        'B' to 0x74BFDC,
    )

    val pets: List<PetSpec> = listOf(
        PetSpec(0, "fish", "Pip", "Goldfish", "A goldfish with a golden tail", listOf(".....YY......", "....OOOOO..Y.", "..YOOOOOOOYY.", ".OOOEOOOOOYYY", "..OOOOOOOOYY.", "...RRRORR..Y.", "......Y......")),
        PetSpec(1, "ghost", "Boo", "Ghost", "A floating mint-white ghost", listOf("...WWW...", "..WWWWW..", ".WWWWWWW.", ".WEWWEWW.", ".WWWWWWW.", ".MWWEWWM.", ".MM.M.MM.")),
        PetSpec(2, "axolotl", "Mochi", "Axolotl", "A pink axolotl with rosy gills", listOf(".G.......G.", "..GPPPPPG..", "G.PPPPPPP.G", ".GPEPPPEPG.", "G.PGPEPGP.G", "...PPPPP...", "..P.....P..")),
        PetSpec(3, "dinosaur", "Sprout", "Dinosaur", "A green dinosaur with tiny feet", listOf("............", "......LLLLL.", ".....LLLELLL", ".....LLLLLLL", "L...DLLLL...", "LL.DLLLLLL..", ".LLLLLYL....", "...LL.LL....")),
        PetSpec(4, "turtle", "Pebble", "Turtle", "A gentle turtle with a patterned shell", listOf("..............", "....LLLL......", "...LDLLDL.....", "..LDDLDDDL.LL.", "..LDLLLDLL.LEL", ".LLLLLLLLLLLL.", "...L....L.....", "..LL...LL.....")),
        PetSpec(5, "octopus", "Inky", "Octopus", "A lavender octopus with waving arms", listOf("....VVVV......", "...VVVVVV.....", "..VVVVVVVV....", "..VCEVVCEV....", "..VVVVVVVV....", "...VVVVVV.....", "..VV.VV.VV....", ".VV..VV..VV...")),
        PetSpec(6, "redPanda", "Maple", "Red panda", "A red panda with cream cheeks and a striped tail", listOf(".O...O........", ".OCCCO........", "OOOOOOO.......", "OCECECO....OO.", "OCCYCCO...OYY.", ".OOOOO...YYOO.", ".TTTTT.OOYY...", ".TT.TT.OO.....")),
    )

    val glucoseColumns: Map<String, List<Int>> = mapOf(
        "tall0" to listOf(62, 65, 65, 62),
        "tall1" to listOf(0, 66, 127, 64),
        "tall2" to listOf(98, 81, 73, 70),
        "tall3" to listOf(65, 73, 73, 54),
        "tall4" to listOf(15, 8, 8, 127),
        "tall5" to listOf(79, 73, 73, 49),
        "tall6" to listOf(62, 73, 73, 48),
        "tall7" to listOf(1, 113, 13, 3),
        "tall8" to listOf(54, 73, 73, 54),
        "tall9" to listOf(6, 73, 73, 62),
        "narrow0" to listOf(127, 65, 127),
        "narrow1" to listOf(66, 127, 64),
        "narrow2" to listOf(121, 73, 79),
        "narrow3" to listOf(73, 73, 127),
        "narrow4" to listOf(15, 8, 127),
        "narrow5" to listOf(79, 73, 121),
        "narrow6" to listOf(127, 73, 121),
        "narrow7" to listOf(1, 121, 7),
        "narrow8" to listOf(127, 73, 127),
        "narrow9" to listOf(79, 73, 127),
        "small0" to listOf(62, 34, 62),
        "small1" to listOf(36, 62, 32),
        "small2" to listOf(50, 42, 36),
        "small3" to listOf(34, 42, 20),
        "small4" to listOf(14, 8, 62),
        "small5" to listOf(46, 42, 18),
        "small6" to listOf(60, 42, 58),
        "small7" to listOf(2, 58, 6),
        "small8" to listOf(62, 42, 62),
        "small9" to listOf(46, 42, 30),
        "tightRisingFast" to listOf(10, 117, 10),
        "tightRising" to listOf(2, 127, 2),
        "tightFlat" to listOf(42, 28, 8),
        "tightFalling" to listOf(32, 127, 32),
        "tightFallingFast" to listOf(40, 87, 40),
        "tightFortyFiveUp" to listOf(26, 6, 14),
        "tightFortyFiveDown" to listOf(44, 48, 56),
        "RisingFast" to listOf(2, 127, 2, 127, 2),
        "Rising" to listOf(4, 2, 127, 2, 4),
        "Flat" to listOf(8, 8, 42, 28, 8),
        "Falling" to listOf(16, 32, 127, 32, 16),
        "FallingFast" to listOf(32, 127, 32, 127, 32),
        "FortyFiveUp" to listOf(17, 9, 5, 3, 31),
        "FortyFiveDown" to listOf(68, 72, 80, 96, 124),
        "small+" to listOf(8, 28, 8),
        "small-" to listOf(8, 8, 8),
        "large0" to listOf(62, 81, 73, 69, 62),
        "large1" to listOf(0, 66, 127, 64, 0),
        "large2" to listOf(66, 97, 81, 73, 70),
        "large3" to listOf(33, 65, 69, 75, 49),
        "large4" to listOf(24, 20, 18, 127, 16),
        "large5" to listOf(39, 69, 69, 69, 57),
        "large6" to listOf(60, 74, 73, 73, 48),
        "large7" to listOf(1, 113, 9, 5, 3),
        "large8" to listOf(54, 73, 73, 73, 54),
        "large9" to listOf(6, 73, 73, 41, 30),
        "large." to listOf(0, 96, 96, 0, 0),
    )

    val ledGlyphs: Map<Char, List<String>> = mapOf(
        '0' to listOf(".##.", "#..#", "#..#", "#..#", "#..#", "#..#", ".##."),
        '1' to listOf("..#.", ".##.", "..#.", "..#.", "..#.", "..#.", ".###"),
        '2' to listOf(".##.", "#..#", "...#", "..#.", ".#..", "#...", "####"),
        '3' to listOf("###.", "...#", "...#", ".##.", "...#", "...#", "###."),
        '4' to listOf("..#.", ".##.", "#.#.", "####", "..#.", "..#.", "..#."),
        '5' to listOf("####", "#...", "###.", "...#", "...#", "#..#", ".##."),
        '6' to listOf(".##.", "#...", "#...", "###.", "#..#", "#..#", ".##."),
        '7' to listOf("####", "...#", "..#.", "..#.", ".#..", ".#..", ".#.."),
        '8' to listOf(".##.", "#..#", "#..#", ".##.", "#..#", "#..#", ".##."),
        '9' to listOf(".##.", "#..#", "#..#", ".###", "...#", "#..#", ".##."),
        'A' to listOf(".##.", "#..#", "#..#", "####", "#..#", "#..#", "#..#"),
        'B' to listOf("###.", "#..#", "#..#", "###.", "#..#", "#..#", "###."),
        'C' to listOf(".##.", "#..#", "#...", "#...", "#...", "#..#", ".##."),
        'D' to listOf("###.", "#..#", "#..#", "#..#", "#..#", "#..#", "###."),
        'E' to listOf("####", "#...", "#...", "###.", "#...", "#...", "####"),
        'F' to listOf("####", "#...", "#...", "###.", "#...", "#...", "#..."),
        'G' to listOf(".##.", "#..#", "#...", "#.##", "#..#", "#..#", ".###"),
        'H' to listOf("#..#", "#..#", "#..#", "####", "#..#", "#..#", "#..#"),
        'I' to listOf("###", ".#.", ".#.", ".#.", ".#.", ".#.", "###"),
        'L' to listOf("#...", "#...", "#...", "#...", "#...", "#...", "####"),
        'M' to listOf("#...#", "##.##", "#.#.#", "#...#", "#...#", "#...#", "#...#"),
        'N' to listOf("#..#", "##.#", "#.##", "#..#", "#..#", "#..#", "#..#"),
        'O' to listOf(".##.", "#..#", "#..#", "#..#", "#..#", "#..#", ".##."),
        'P' to listOf("###.", "#..#", "#..#", "###.", "#...", "#...", "#..."),
        'R' to listOf("###.", "#..#", "#..#", "###.", "#.#.", "#..#", "#..#"),
        'S' to listOf(".###", "#...", ".##.", "...#", "...#", "#..#", ".##."),
        'T' to listOf("###", ".#.", ".#.", ".#.", ".#.", ".#.", ".#."),
        'U' to listOf("#..#", "#..#", "#..#", "#..#", "#..#", "#..#", ".##."),
        'V' to listOf("#..#", "#..#", "#..#", "#..#", "#..#", ".##.", "..#."),
        'W' to listOf("#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"),
        'd' to listOf("...#", "...#", ".###", "#..#", "#..#", "#..#", ".###"),
        'h' to listOf("#...", "#...", "###.", "#..#", "#..#", "#..#", "#..#"),
        'm' to listOf(".....", ".....", "##.#.", "#.#.#", "#.#.#", "#...#", "#...#"),
        '%' to listOf("##..", "##.#", "..#.", ".#..", "#.##", "..##", "...."),
        '!' to listOf("#", "#", "#", "#", "#", ".", "#"),
        ':' to listOf(".", "#", ".", ".", ".", "#", "."),
        '.' to listOf(".", ".", ".", ".", ".", ".", "#"),
        '°' to listOf(".#.", "#.#", ".#.", "...", "...", "...", "..."),
        '-' to listOf("...", "...", "...", "###", "...", "...", "..."),
        '>' to listOf(".....", "..#..", "...#.", "#####", "...#.", "..#..", "....."),
        'v' to listOf("..#..", "..#..", "..#..", "#.#.#", ".###.", "..#..", "....."),
        ' ' to listOf("..", "..", "..", "..", "..", "..", ".."),
    )

    val sunSprite: List<String> = listOf("s..s..s", ".s.s.s.", "..sss..", "sssssss", "..sss..", ".s.s.s.", "s..s..s")

    object DesignTokens {
        val background = AdaptiveColor(0xFFFFFFFFL, 0xFF0F1117L)
        val surface = AdaptiveColor(0xFFF2F6F3L, 0xFF1A211DL)
        val card = AdaptiveColor(0xFFFFFFFFL, 0xFF222B26L)
        val input = AdaptiveColor(0xFFF2F6F3L, 0xFF1A211DL)
        val border = AdaptiveColor(0xFFDCE5DFL, 0xFF2B3530L)
        val accent = AdaptiveColor(0xFF188A4AL, 0xFF39D97AL)
        val accentTint = AdaptiveColor(0xFFE4F4EAL, 0xFF163222L)
        val text = AdaptiveColor(0xFF101814L, 0xFFEFF4F1L)
        val secondary = AdaptiveColor(0xFF5B6B62L, 0xFF99ABA0L)
        val buttonText = AdaptiveColor(0xFFFFFFFFL, 0xFF0B1E13L)
        val dangerTint = AdaptiveColor(0xFFFDECECL, 0xFF361B1BL)
        val warningTint = AdaptiveColor(0xFFFEF4E5L, 0xFF332714L)
        val segmentedTrack = AdaptiveColor(0xFFE6ECE8L, 0xFF222A25L)
        const val heroGreen: Long = 0xFF22A45DL
        const val heroGreenSoft: Long = 0xFF3DB771L
        const val heroNight: Long = 0xFF0E271BL
        const val heroNightSoft: Long = 0xFF163A28L
        const val ledBody: Long = 0xFF111513L
        const val ledOff: Long = 0xFF1F2823L
        const val ledMint: Long = 0xFF6CF7A0L
        const val ledLow: Long = 0xFFFF7A5CL
        const val ledAmber: Long = 0xFFFFB23FL
        const val ledSun: Long = 0xFFFFC857L
        const val dockBackground: Long = 0xFF0F1A14L
        const val amberText: Long = 0xFFC9761BL
        const val dangerRed: Long = 0xFFD0453BL
    }

    fun helpTopics(phoneName: String = "Android phone"): List<HelpTopicSpec> = listOf(
        HelpTopicSpec("not-found", "powerplug", "Clock not found", "Try these in order.", listOf("Check that the clock is plugged in and showing the time".replace("{phone}", phoneName), "Put your {phone} on the same Wi-Fi as the clock".replace("{phone}", phoneName), "Keep your {phone} within a few steps of the clock".replace("{phone}", phoneName)), false),
        HelpTopicSpec("readings", "drop", "Readings stopped", "Check your connection and sign-in.", listOf("Open Check connection in Clock settings to see which step failed".replace("{phone}", phoneName), "Make sure your Dexcom, Libre, or Nightscout login is still active".replace("{phone}", phoneName), "Check that your Wi-Fi network has internet access".replace("{phone}", phoneName)), false),
        HelpTopicSpec("wifi", "wifi", "Wi-Fi won’t connect", "SugarClock uses 2.4 GHz Wi-Fi.", listOf("Choose a 2.4 GHz network (5 GHz-only networks won’t appear)".replace("{phone}", phoneName), "Double-check the Wi-Fi password for typos".replace("{phone}", phoneName), "If a test fails, your clock automatically keeps its previous network".replace("{phone}", phoneName)), false),
        HelpTopicSpec("pair", "bluetooth", "Pair or replace a phone", "Use the buttons on top of the clock.", listOf("Hold the middle button for 3 seconds, then let go when PAIR appears".replace("{phone}", phoneName), "Enter the 6-digit code shown on the display".replace("{phone}", phoneName), "If re-pairing the same phone, forget SugarClock in {phone} Bluetooth Settings first".replace("{phone}", phoneName)), true),
        HelpTopicSpec("offline", "edit", "Changing settings offline", "Edit anytime, send when nearby.", listOf("Make changes across any screen — they wait safely on your {phone}".replace("{phone}", phoneName), "Tap the bottom bar to review or drop individual edits".replace("{phone}", phoneName), "Tap Send to clock when you’re back on the same Wi-Fi or near the clock".replace("{phone}", phoneName)), false),
        HelpTopicSpec("about", "book", "What SugarClock can do", "Your glucose and more, at a glance.", listOf("Live blood sugar from Dexcom Share, FreeStyle Libre, or Nightscout".replace("{phone}", phoneName), "Audible low & high alarms with one-tap middle-button snooze".replace("{phone}", phoneName), "Time, Weather, Pixel Pets, Pomodoro, Countdown, and Stopwatch".replace("{phone}", phoneName)), false),
    )
}
