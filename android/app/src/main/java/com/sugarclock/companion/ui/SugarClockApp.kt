package com.sugarclock.companion.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.listSaver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshots.SnapshotStateList
import androidx.compose.runtime.toMutableStateList
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.sugarclock.companion.core.ClockCoordinator
import com.sugarclock.companion.ui.components.HeroStyle
import com.sugarclock.companion.ui.components.HeroTone
import com.sugarclock.companion.ui.components.PixelMatrixPreview
import com.sugarclock.companion.ui.components.SugarHeroShell
import com.sugarclock.companion.ui.components.SugarTheme
import com.sugarclock.companion.ui.screens.AlarmsScreen
import com.sugarclock.companion.ui.screens.AllSettingsScreen
import com.sugarclock.companion.ui.screens.BloodSugarScreen
import com.sugarclock.companion.ui.screens.ClockDetailsScreen
import com.sugarclock.companion.ui.screens.CountdownSettingsScreen
import com.sugarclock.companion.ui.screens.DeviceDashboardScreen
import com.sugarclock.companion.ui.screens.DiagnosticsScreen
import com.sugarclock.companion.ui.screens.DisplaySettingsScreen
import com.sugarclock.companion.ui.screens.FirmwareScreen
import com.sugarclock.companion.ui.screens.MyClocksScreen
import com.sugarclock.companion.ui.screens.OnboardingEntry
import com.sugarclock.companion.ui.screens.OnboardingScreen
import com.sugarclock.companion.ui.screens.OnboardingStep
import com.sugarclock.companion.ui.screens.PixelPetsScreen
import com.sugarclock.companion.ui.screens.PomodoroSettingsScreen
import com.sugarclock.companion.ui.screens.ServiceDestination
import com.sugarclock.companion.ui.screens.SettingEditorScreen
import com.sugarclock.companion.ui.screens.StopwatchSettingsScreen
import com.sugarclock.companion.ui.screens.TimeSettingsScreen
import com.sugarclock.companion.ui.screens.TroubleshootingScreen
import com.sugarclock.companion.ui.screens.WeatherSettingsScreen
import com.sugarclock.companion.ui.screens.WiFiScreen
import kotlinx.coroutines.launch

sealed interface AppRoute {
    data object MyClocks : AppRoute
    data class Onboarding(
        val entry: OnboardingEntry,
        val embeddedWelcome: Boolean = false,
        val previewStep: OnboardingStep? = null,
        val previewPlugHelp: Boolean = false,
    ) : AppRoute
    data class Device(val peripheralId: String) : AppRoute
    data object BloodSugar : AppRoute
    data object Alarms : AppRoute
    data object Time : AppRoute
    data object PixelPets : AppRoute
    data object Weather : AppRoute
    data object Pomodoro : AppRoute
    data object Stopwatch : AppRoute
    data object Countdown : AppRoute
    data object Display : AppRoute
    data object ClockDetails : AppRoute
    data object WiFi : AppRoute
    data object Firmware : AppRoute
    data object Diagnostics : AppRoute
    data object Help : AppRoute
    data object AllSettings : AppRoute
    data class SettingEditor(val fieldKey: String) : AppRoute

    companion object {
        fun encode(route: AppRoute): String = when (route) {
            MyClocks -> "MyClocks"
            is Onboarding -> "Onboarding:${route.entry.name}:${route.embeddedWelcome}"
            is Device -> "Device:${route.peripheralId}"
            BloodSugar -> "BloodSugar"
            Alarms -> "Alarms"
            Time -> "Time"
            PixelPets -> "PixelPets"
            Weather -> "Weather"
            Pomodoro -> "Pomodoro"
            Stopwatch -> "Stopwatch"
            Countdown -> "Countdown"
            Display -> "Display"
            ClockDetails -> "ClockDetails"
            WiFi -> "WiFi"
            Firmware -> "Firmware"
            Diagnostics -> "Diagnostics"
            Help -> "Help"
            AllSettings -> "AllSettings"
            is SettingEditor -> "SettingEditor:${route.fieldKey}"
        }

        fun decode(raw: String): AppRoute? = when {
            raw == "MyClocks" -> MyClocks
            raw.startsWith("Onboarding:") -> {
                val parts = raw.split(':')
                val entry = parts.getOrNull(1)?.let { runCatching { OnboardingEntry.valueOf(it) }.getOrNull() }
                    ?: return null
                val embedded = parts.getOrNull(2)?.toBooleanStrictOrNull() ?: false
                Onboarding(entry = entry, embeddedWelcome = embedded)
            }
            raw.startsWith("Device:") -> Device(raw.removePrefix("Device:"))
            raw == "BloodSugar" -> BloodSugar
            raw == "Alarms" -> Alarms
            raw == "Time" -> Time
            raw == "PixelPets" -> PixelPets
            raw == "Weather" -> Weather
            raw == "Pomodoro" -> Pomodoro
            raw == "Stopwatch" -> Stopwatch
            raw == "Countdown" -> Countdown
            raw == "Display" -> Display
            raw == "ClockDetails" -> ClockDetails
            raw == "WiFi" -> WiFi
            raw == "Firmware" -> Firmware
            raw == "Diagnostics" -> Diagnostics
            raw == "Help" -> Help
            raw == "AllSettings" -> AllSettings
            raw.startsWith("SettingEditor:") -> SettingEditor(raw.removePrefix("SettingEditor:"))
            else -> null
        }
    }
}

private val AppRouteBackStackSaver = listSaver<SnapshotStateList<AppRoute>, String>(
    save = { list -> list.map(AppRoute::encode) },
    restore = { saved ->
        val restored = saved.mapNotNull(AppRoute::decode)
        (if (restored.isEmpty()) listOf(AppRoute.MyClocks) else restored).toMutableStateList()
    },
)

@Composable
fun SugarClockRoot(
    coordinator: ClockCoordinator,
    initialPreviewRoute: AppRoute? = null,
) {
    val state by coordinator.state.collectAsState()
    val scope = rememberCoroutineScope()
    val backStack = rememberSaveable(saver = AppRouteBackStackSaver) {
        mutableStateListOf<AppRoute>().apply {
            if (initialPreviewRoute != null) {
                add(initialPreviewRoute)
            } else {
                add(AppRoute.MyClocks)
            }
        }
    }
    var inInitialOnboarding by rememberSaveable {
        mutableStateOf(initialPreviewRoute == null && state.clocks.isEmpty())
    }
    var showInitialHelp by rememberSaveable { mutableStateOf(false) }
    val isPreview = initialPreviewRoute != null

    LaunchedEffect(state.clocks.isEmpty()) {
        if (!isPreview && state.clocks.isEmpty() && backStack.size == 1 && backStack.first() == AppRoute.MyClocks) {
            inInitialOnboarding = true
        }
    }

    fun push(route: AppRoute) {
        backStack.add(route)
    }

    fun pop() {
        if (backStack.size > 1) {
            backStack.removeAt(backStack.lastIndex)
        }
    }

    fun popToRoot() {
        while (backStack.size > 1) backStack.removeAt(backStack.lastIndex)
    }

    // After process death, rememberSaveable may restore a Device route (or one of
    // its child screens) while a fresh ClockCoordinator has selected == null (when
    // 2+ clocks are saved). Reconnect the clock named by the restored route, or
    // return to My Clocks if that clock is no longer saved.
    LaunchedEffect(Unit) {
        if (isPreview || inInitialOnboarding) return@LaunchedEffect
        val restoredDeviceId = backStack.filterIsInstance<AppRoute.Device>().lastOrNull()?.peripheralId
        val current = coordinator.state.value
        if (restoredDeviceId != null) {
            if (current.selected?.peripheral != restoredDeviceId) {
                if (current.clocks.any { it.peripheral == restoredDeviceId }) {
                    coordinator.connect(restoredDeviceId)
                } else {
                    popToRoot()
                }
            }
        } else {
            val top = backStack.last()
            val needsSelectedClock = top !is AppRoute.MyClocks && top !is AppRoute.Onboarding && top !is AppRoute.Help
            if (needsSelectedClock && current.selected == null) {
                popToRoot()
            }
        }
    }

    BackHandler(enabled = backStack.size > 1) { pop() }

    if (inInitialOnboarding && !isPreview) {
        if (showInitialHelp) {
            BackHandler { showInitialHelp = false }
            TroubleshootingScreen(onBack = { showInitialHelp = false })
        } else {
            OnboardingScreen(
                coordinator = coordinator,
                state = state,
                entry = OnboardingEntry.WELCOME,
                embeddedWelcome = true,
                onFinished = { id ->
                    inInitialOnboarding = false
                    popToRoot()
                    if (id != null) push(AppRoute.Device(id))
                },
                onOpenHelp = { showInitialHelp = true },
            )
        }
        return
    }

    when (val route = backStack.last()) {
        AppRoute.MyClocks -> MyClocksScreen(
            coordinator = coordinator,
            state = state,
            previewMode = isPreview,
            onOpenClock = { clock ->
                push(AppRoute.Device(clock.peripheral))
                if (!isPreview) scope.launch { coordinator.connect(clock.peripheral) }
            },
            onAddClock = { push(AppRoute.Onboarding(OnboardingEntry.WELCOME)) },
            onOpenHelp = { push(AppRoute.Help) },
        )

        is AppRoute.Onboarding -> OnboardingScreen(
            coordinator = coordinator,
            state = state,
            entry = route.entry,
            embeddedWelcome = route.embeddedWelcome,
            previewStep = route.previewStep,
            previewPlugHelp = route.previewPlugHelp,
            onFinished = { id ->
                if (route.entry == OnboardingEntry.RESUME_SETUP) {
                    pop()
                } else {
                    popToRoot()
                    if (id != null) push(AppRoute.Device(id))
                }
            },
            onCancel = { pop() },
            onOpenHelp = { push(AppRoute.Help) },
        )

        is AppRoute.Device -> {
            if (state.selected?.peripheral == route.peripheralId || isPreview) {
                DeviceDashboardScreen(
                    coordinator = coordinator,
                    state = state,
                    previewMode = isPreview,
                    onBack = { pop() },
                    onOpenClockDetails = { push(AppRoute.ClockDetails) },
                    onOpenService = { dest ->
                        push(
                            when (dest) {
                                ServiceDestination.BLOOD_SUGAR -> AppRoute.BloodSugar
                                ServiceDestination.TIME -> AppRoute.Time
                                ServiceDestination.PIXEL_PETS -> AppRoute.PixelPets
                                ServiceDestination.WEATHER -> AppRoute.Weather
                                ServiceDestination.POMODORO -> AppRoute.Pomodoro
                                ServiceDestination.COUNTDOWN -> AppRoute.Countdown
                                ServiceDestination.STOPWATCH -> AppRoute.Stopwatch
                            }
                        )
                    },
                    onFinishSetup = { push(AppRoute.Onboarding(OnboardingEntry.RESUME_SETUP)) },
                )
            } else {
                val palette = SugarTheme.colors
                SugarHeroShell(
                    hero = HeroStyle.COMPACT,
                    tone = HeroTone.NIGHT,
                    showBack = true,
                    onBack = { pop() },
                    heroArt = { PixelMatrixPreview("HI!", dim = true, modifier = Modifier.width(244.dp)) },
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(18.dp))
                            .background(palette.surface)
                            .padding(18.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        CircularProgressIndicator(modifier = Modifier.size(18.dp), strokeWidth = 2.dp, color = palette.accent)
                        Text("Connecting to your clock…", fontSize = 15.sp, fontWeight = FontWeight.Medium, color = palette.secondary)
                    }
                }
            }
        }

        AppRoute.BloodSugar -> BloodSugarScreen(
            coordinator = coordinator,
            state = state,
            onBack = { pop() },
            onOpenAlarms = { push(AppRoute.Alarms) },
        )
        AppRoute.Alarms -> AlarmsScreen(coordinator = coordinator, state = state, onBack = { pop() })
        AppRoute.Time -> TimeSettingsScreen(coordinator = coordinator, state = state, onBack = { pop() })
        AppRoute.PixelPets -> PixelPetsScreen(coordinator = coordinator, state = state, onBack = { pop() })
        AppRoute.Weather -> WeatherSettingsScreen(coordinator = coordinator, state = state, onBack = { pop() })
        AppRoute.Pomodoro -> PomodoroSettingsScreen(coordinator = coordinator, state = state, onBack = { pop() })
        AppRoute.Stopwatch -> StopwatchSettingsScreen(coordinator = coordinator, state = state, onBack = { pop() })
        AppRoute.Countdown -> CountdownSettingsScreen(coordinator = coordinator, state = state, onBack = { pop() })
        AppRoute.Display -> DisplaySettingsScreen(coordinator = coordinator, state = state, onBack = { pop() })

        AppRoute.ClockDetails -> ClockDetailsScreen(
            coordinator = coordinator,
            state = state,
            onBack = { pop() },
            onOpenDisplay = { push(AppRoute.Display) },
            onOpenWiFi = { push(AppRoute.WiFi) },
            onOpenFirmware = { push(AppRoute.Firmware) },
            onOpenDiagnostics = { push(AppRoute.Diagnostics) },
            onOpenHelp = { push(AppRoute.Help) },
            onOpenAllSettings = { push(AppRoute.AllSettings) },
            onClockRemoved = { popToRoot() },
        )

        AppRoute.WiFi -> WiFiScreen(coordinator = coordinator, state = state, onBack = { pop() })
        AppRoute.Firmware -> FirmwareScreen(coordinator = coordinator, state = state, onBack = { pop() })
        AppRoute.Diagnostics -> DiagnosticsScreen(
            coordinator = coordinator,
            state = state,
            onBack = { pop() },
            onOpenWiFi = { push(AppRoute.WiFi) },
            onOpenBloodSugar = { push(AppRoute.BloodSugar) },
            onOpenHelp = { push(AppRoute.Help) },
        )
        AppRoute.Help -> TroubleshootingScreen(onBack = { pop() })
        AppRoute.AllSettings -> AllSettingsScreen(
            coordinator = coordinator,
            state = state,
            onBack = { pop() },
            onEditField = { key -> push(AppRoute.SettingEditor(key)) },
        )
        is AppRoute.SettingEditor -> SettingEditorScreen(
            coordinator = coordinator,
            state = state,
            fieldKey = route.fieldKey,
            onBack = { pop() },
        )
    }
}
