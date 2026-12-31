package com.sugarclock.companion.ui

import com.sugarclock.companion.BuildConfig
import com.sugarclock.companion.core.AndroidBluetoothTransport
import com.sugarclock.companion.core.ClockCoordinator
import com.sugarclock.companion.core.ClockLink
import com.sugarclock.companion.core.ClockState
import com.sugarclock.companion.core.CompanionSpec
import com.sugarclock.companion.core.MemoryLocalSettingsStore
import com.sugarclock.companion.core.MemoryPreferencesStore
import com.sugarclock.companion.core.SavedClock
import com.sugarclock.companion.core.SettingsDraft
import com.sugarclock.companion.ui.screens.OnboardingEntry
import com.sugarclock.companion.ui.screens.OnboardingStep

/**
 * Debug-only deterministic preview fixture (matching iOS `ScreenshotPreview.swift`).
 * Never active in Release builds and never a fallback for a real clock connection.
 */
object PreviewFixture {
    fun buildIfRequested(screen: String?): Pair<ClockCoordinator, AppRoute>? {
        if (!BuildConfig.DEBUG || screen.isNullOrBlank()) return null

        val transport = AndroidBluetoothTransport(context = null, enableRadio = false)
        val coordinator = ClockCoordinator(
            transport = transport,
            localNetwork = null,
            preferences = MemoryPreferencesStore(),
            localSettingsStore = MemoryLocalSettingsStore(),
            loadSaved = false,
        )

        val clock1 = SavedClock("AABBCC123456", "11:22:33:44:55:66", "Bedside Clock", "192.168.1.82")
        val clock2 = SavedClock("AABBCC654321", "AA:BB:CC:DD:EE:FF", "Kitchen Clock", "192.168.1.55")
        val fields = CompanionSpec.fields.map { f ->
            buildMap<String, Any?> {
                put("key", f.key); put("type", f.type)
                f.min?.let { put("min", it) }
                f.max?.let { put("max", it) }
                f.maxLength?.let { put("max_length", it) }
            }
        }
        val settings = LinkedHashMap<String, Any?>(
            mapOf(
                "wifi_ssid" to "Home Wi-Fi",
                "wifi_security" to 0,
                "wifi_password_configured" to true,
                "glucose_enabled" to true,
                "data_source" to 1,
                "dexcom_username" to "alex.follower",
                "dexcom_password_configured" to true,
                "dexcom_us" to true,
                "server_url_configured" to false,
                "auth_token_configured" to false,
                "libre_email_configured" to false,
                "libre_password_configured" to false,
                "poll_interval" to 60,
                "stale_timeout_min" to 20,
                "default_mode" to 0,
                "show_delta" to false,
                "time_display_enabled" to true,
                "timezone" to "EST5EDT,M3.2.0,M11.1.0",
                "use_24h" to false,
                "date_on_time_screen" to true,
                "date_format" to 0,
                "auto_cycle_enabled" to true,
                "auto_cycle_sec" to 10,
                "thresh_urgent_low" to 55,
                "thresh_low" to 70,
                "thresh_high" to 180,
                "thresh_urgent_high" to 250,
                "brightness" to 77,
                "auto_brightness" to false,
                "use_mmol" to false,
                "alert_enabled" to true,
                "alert_mode" to 0,
                "alert_low" to 70,
                "alert_high" to 250,
                "alert_snooze_min" to 15,
                "alarm_style" to 0,
                "alarm_hz" to 2800,
                "ambient_enabled" to true,
                "ambient_character" to 0,
                "ambient_seasonal" to true,
                "weather_enabled" to false,
                "weather_city" to "New York,US",
                "weather_api_key_configured" to false,
                "weather_use_f" to true,
                "weather_poll_min" to 30,
                "timer_enabled" to true,
                "timer_work_min" to 25,
                "timer_break_min" to 5,
                "timer_long_break_min" to 15,
                "timer_sessions" to 4,
                "timer_buzzer" to true,
                "stopwatch_enabled" to true,
                "countdown_enabled" to true,
                "countdown_name" to "Vacation",
                "countdown_target" to ((System.currentTimeMillis() / 1000L) + 86400L * 47L).toInt(),
                "auto_update_enabled" to true,
                "auto_update_hour" to 3,
            )
        )
        val status = LinkedHashMap<String, Any?>(
            mapOf(
                "wifi" to "CONNECTED",
                "wifi_ip" to "192.168.1.82",
                "wifi_rssi" to -48,
                "glucose" to 118,
                "trend" to "Flat",
                "trial" to "idle",
                "configuration_saved" to true,
                "network_saved" to true,
                "internet_dns" to 1,
                "provider_reachable" to 1,
                "data_received" to true,
                "provider_http" to 200,
                "data_age_ms" to 42_000.0,
                "ota" to mapOf(
                    "current_version" to "0.3.6",
                    "state" to "idle",
                    "progress" to 0,
                    "pending_verification" to false,
                    "confirmation_supported" to true,
                ),
            )
        )
        if (screen == "needs-setup") {
            settings["wifi_ssid"] = ""
            settings["dexcom_username"] = ""
            settings["dexcom_password_configured"] = false
            status["wifi"] = "SETUP AP"
            status["network_saved"] = false
            status["data_received"] = false
        }
        if (screen == "diagnostics-problem") {
            status["provider_reachable"] = 2
            status["data_received"] = false
        }

        var draft = SettingsDraft.from(settings, fields)
        if (screen == "pending" || screen == "display-pending") {
            draft = draft.setText("140", "brightness").setBool(true, "use_24h").setText("1", "ambient_character")
        }

        coordinator.applyPreviewState {
            ClockState(
                clocks = listOf(clock1, clock2),
                selected = clock1,
                settings = settings,
                status = status,
                hello = mapOf(
                    "firmware" to "0.3.6",
                    "device_id" to clock1.id,
                    "capabilities" to CompanionSpec.ProtocolConstants.localCapabilities,
                ),
                fields = fields,
                networks = listOf(
                    mapOf("ssid" to "Home Wi-Fi", "rssi" to -42, "auth" to 3, "enterprise" to false),
                    mapOf("ssid" to "Studio_2.4G", "rssi" to -56, "auth" to 3, "enterprise" to false),
                    mapOf("ssid" to "Guest Network", "rssi" to -67, "auth" to 0, "enterprise" to false),
                    mapOf("ssid" to "Office-Corp", "rssi" to -74, "auth" to 5, "enterprise" to true),
                ),
                settingsDraft = draft,
                sessionReady = screen != "pending",
                busy = screen == "join-scanning",
                scanningWiFi = screen == "join-scanning",
                activeLink = if (screen != "pending") ClockLink.LocalNetwork("192.168.1.82") else null,
                connectionState = if (screen != "pending") "Connected" else "Not connected",
                lastSettingsRefreshMs = System.currentTimeMillis() - 60_000L,
                lastStatusRefreshMs = System.currentTimeMillis() - 30_000L,
            )
        }

        val route: AppRoute = when (screen) {
            "welcome" -> AppRoute.Onboarding(OnboardingEntry.WELCOME, embeddedWelcome = true, previewStep = OnboardingStep.WELCOME)
            "plug" -> AppRoute.Onboarding(OnboardingEntry.PLUG_IN, previewStep = OnboardingStep.PLUG_IN)
            "plug-help" -> AppRoute.Onboarding(OnboardingEntry.PLUG_IN, previewStep = OnboardingStep.PLUG_IN, previewPlugHelp = true)
            "join-scanning", "join-ready" -> AppRoute.Onboarding(OnboardingEntry.WELCOME, previewStep = OnboardingStep.WIFI)
            "room" -> AppRoute.Onboarding(OnboardingEntry.WELCOME, previewStep = OnboardingStep.ROOM)
            "source" -> AppRoute.Onboarding(OnboardingEntry.WELCOME, previewStep = OnboardingStep.SOURCE)
            "done" -> AppRoute.Onboarding(OnboardingEntry.WELCOME, previewStep = OnboardingStep.DONE)
            "clocks" -> AppRoute.MyClocks
            "device", "needs-setup", "pending" -> AppRoute.Device(clock1.peripheral)
            "blood-sugar" -> AppRoute.BloodSugar
            "alarms" -> AppRoute.Alarms
            "time" -> AppRoute.Time
            "pets" -> AppRoute.PixelPets
            "weather" -> AppRoute.Weather
            "pomodoro" -> AppRoute.Pomodoro
            "stopwatch" -> AppRoute.Stopwatch
            "countdown" -> AppRoute.Countdown
            "display", "display-pending" -> AppRoute.Display
            "clock-settings" -> AppRoute.ClockDetails
            "wifi" -> AppRoute.WiFi
            "firmware" -> AppRoute.Firmware
            "diagnostics", "diagnostics-problem" -> AppRoute.Diagnostics
            "help" -> AppRoute.Help
            "all-settings" -> AppRoute.AllSettings
            else -> AppRoute.Device(clock1.peripheral)
        }
        return coordinator to route
    }
}
