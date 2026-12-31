package com.sugarclock.companion.ui.screens

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.VolumeUp
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Bolt
import androidx.compose.material.icons.rounded.CalendarToday
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Key
import androidx.compose.material.icons.rounded.Language
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.NorthEast
import androidx.compose.material.icons.rounded.Notifications
import androidx.compose.material.icons.rounded.PhoneAndroid
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material.icons.rounded.Timer
import androidx.compose.material.icons.rounded.WbSunny
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TimePicker
import androidx.compose.material3.rememberDatePickerState
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.material3.rememberTimePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.sugarclock.companion.core.ClockCoordinator
import com.sugarclock.companion.core.ClockState
import com.sugarclock.companion.core.ClockTimeZone
import com.sugarclock.companion.core.PixelPetArtwork
import com.sugarclock.companion.core.asDoubleOrNull
import com.sugarclock.companion.core.asIntOrNull
import com.sugarclock.companion.ui.components.AnimatedPetMatrixPreview
import com.sugarclock.companion.ui.components.ClockSettingsDockBar
import com.sugarclock.companion.ui.components.HardwareButtonsDiagram
import com.sugarclock.companion.ui.components.HeroStyle
import com.sugarclock.companion.ui.components.HeroTone
import com.sugarclock.companion.ui.components.LedAnimation
import com.sugarclock.companion.ui.components.LedSegment
import com.sugarclock.companion.ui.components.LedTone
import com.sugarclock.companion.ui.components.NumberedStepRow
import com.sugarclock.companion.ui.components.OperationFeedbackBanner
import com.sugarclock.companion.ui.components.PixelMatrixPreview
import com.sugarclock.companion.ui.components.SecretPasswordSheet
import com.sugarclock.companion.ui.components.SourceBrandMark
import com.sugarclock.companion.ui.components.SugarButton
import com.sugarclock.companion.ui.components.SugarButtonVariant
import com.sugarclock.companion.ui.components.SugarChipPicker
import com.sugarclock.companion.ui.components.SugarDivider
import com.sugarclock.companion.ui.components.SugarGroup
import com.sugarclock.companion.ui.components.SugarHeroShell
import com.sugarclock.companion.ui.components.SugarListRow
import com.sugarclock.companion.ui.components.SugarOptionCard
import com.sugarclock.companion.ui.components.SugarSectionHeader
import com.sugarclock.companion.ui.components.SugarSegmentedControl
import com.sugarclock.companion.ui.components.SugarStepper
import com.sugarclock.companion.ui.components.SugarSwitch
import com.sugarclock.companion.ui.components.SugarTextField
import com.sugarclock.companion.ui.components.SugarTheme
import com.sugarclock.companion.ui.components.TextEditSheet
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.roundToInt

internal const val NIGHTSCOUT_ADAPTER_URL = "https://adapter.example.com/glucose"

@Composable
internal fun ReadingSourceGuidance(source: Int, state: ClockState) {
    val message = when (source) {
        3 -> {
            val page = state.activeLink?.host?.let { " (http://$it)" }.orEmpty()
            "If several people share readings with you, save your LibreLinkUp login first. " +
                "On the same Wi-Fi, open the clock’s local web page$page. " +
                "Under FreeStyle Libre, tap Test Connection → Person to display → Save. Check the selected name."
        }
        0 -> "Nightscout requires a compatible JSON adapter. The raw Nightscout entries feed won’t work."
        else -> return
    }
    Text(message, fontSize = 14.sp, color = SugarTheme.colors.secondary)
}

@Composable
private fun ServiceHeadRow(
    title: String,
    subtitle: String? = null,
    checked: Boolean? = null,
    onCheckedChange: ((Boolean) -> Unit)? = null,
    disabled: Boolean = false,
) {
    val palette = SugarTheme.colors
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(title, fontSize = 28.sp, fontWeight = FontWeight.ExtraBold, color = palette.text)
            if (!subtitle.isNullOrEmpty()) {
                Text(subtitle, fontSize = 15.sp, color = palette.secondary)
            }
        }
        if (checked != null && onCheckedChange != null) {
            SugarSwitch(checked = checked, onCheckedChange = onCheckedChange, enabled = !disabled)
        }
    }
}

// MARK: - 05. Blood Sugar Screen

@Composable
fun BloodSugarScreen(
    coordinator: ClockCoordinator,
    state: ClockState,
    onBack: () -> Unit,
    onOpenAlarms: () -> Unit,
) {
    val palette = SugarTheme.colors
    var showMore by remember { mutableStateOf(false) }
    var showSourceSheet by remember { mutableStateOf(false) }
    var showPasswordSheet by remember { mutableStateOf(false) }

    val enabled = state.draftBool("glucose_enabled", fallback = true)
    val source = state.draftInt("data_source", 1)
    val alertsOn = state.draftBool("alert_enabled", fallback = false)
    val useMMOL = state.draftBool("use_mmol", fallback = false)

    val sourceTitle = when (source) {
        1 -> "Dexcom"
        3 -> "FreeStyle Libre"
        2 -> "Demo mode"
        else -> "Nightscout"
    }
    val sourceAccountSubtitle = when (source) {
        1 -> state.draftText("dexcom_username").ifEmpty { "Tap to sign in" }
        3 -> if (state.secretIsSaved("libre_email")) "Account saved" else "Tap to sign in"
        2 -> "Synthetic readings"
        else -> if (state.secretIsSaved("server_url")) "Server URL saved" else "Tap to configure"
    }
    val glucoseVal = state.status["glucose"].asIntOrNull()
    val hasReading = state.status["data_received"] != false && glucoseVal != null && glucoseVal > 0
    val liveReadingText = if (hasReading) {
        val g = glucoseVal!!
        val v = if (useMMOL) String.format(Locale.US, "%.1f", g / 18.0) else "$g"
        "$v >"
    } else "---"

    val statusSubtitle = when {
        !enabled -> "Off. Alarms are paused too."
        hasReading -> {
            val age = state.status["data_age_ms"].asDoubleOrNull()
            if (age != null && age >= 0 && age < 4_000_000_000.0) {
                "Live from $sourceTitle · ${maxOf(1, (age / 60_000.0).roundToInt())} min ago"
            } else "Connected to $sourceTitle"
        }
        else -> "No reading yet from $sourceTitle"
    }

    val alarmSummary = if (!alertsOn) "Off" else {
        val mode = state.draftInt("alert_mode", 0)
        val lo = state.draftText("alert_low", if (useMMOL) "3.1" else "55")
        val hi = state.draftText("alert_high", if (useMMOL) "17.8" else "320")
        when (mode) {
            1 -> "Low · $lo"
            2 -> "High · $hi"
            else -> "$lo · $hi"
        }
    }

    SugarHeroShell(
        hero = HeroStyle.COMPACT,
        tone = HeroTone.NIGHT,
        showBack = true,
        onBack = onBack,
        heroArt = {
            PixelMatrixPreview(
                text = liveReadingText,
                tone = LedTone.ON,
                dim = !enabled || !hasReading,
                modifier = Modifier.width(244.dp),
            )
        },
        bottomDock = { ClockSettingsDockBar(coordinator = coordinator, state = state) },
    ) {
        OperationFeedbackBanner(coordinator = coordinator, state = state, showsSettingsFeedback = true)

        ServiceHeadRow(
            title = "Blood sugar",
            subtitle = statusSubtitle,
            checked = if (state.hasField("glucose_enabled")) enabled else null,
            onCheckedChange = { coordinator.updateDraftBool(it, "glucose_enabled") },
            disabled = !state.canEditSettingsDraft,
        )

        if (enabled) {
            SugarGroup {
                SugarListRow(
                    sourceBrand = source,
                    title = sourceTitle,
                    subtitle = sourceAccountSubtitle,
                    showChevron = true,
                    onClick = { showSourceSheet = true },
                )
                if (source == 1) {
                    SugarDivider(inset = 60.dp)
                    SugarListRow(
                        icon = Icons.Rounded.Language,
                        title = "Region",
                        value = if (state.draftBool("dexcom_us", true)) "United States" else "Outside US",
                        onClick = if (state.canEditSettingsDraft) {
                            { coordinator.updateDraftBool(!state.draftBool("dexcom_us", true), "dexcom_us") }
                        } else null,
                    )
                    SugarDivider(inset = 60.dp)
                    SugarListRow(
                        icon = Icons.Rounded.Lock,
                        title = "Dexcom password",
                        value = if (state.secretIsSaved("dexcom_password")) "Saved" else "Not set",
                        showChevron = true,
                        onClick = { showPasswordSheet = true },
                    )
                } else if (source == 3) {
                    SugarDivider(inset = 60.dp)
                    SugarListRow(
                        icon = Icons.Rounded.Lock,
                        title = "Libre password",
                        value = if (state.secretIsSaved("libre_password")) "Saved" else "Not set",
                        showChevron = true,
                        onClick = { showPasswordSheet = true },
                    )
                } else if (source == 0) {
                    SugarDivider(inset = 60.dp)
                    SugarListRow(
                        icon = Icons.Rounded.Key,
                        title = "API token",
                        value = if (state.secretIsSaved("auth_token")) "Saved" else "Not set",
                        showChevron = true,
                        onClick = { showPasswordSheet = true },
                    )
                }
            }

            if (source == 3) ReadingSourceGuidance(source, state)

            SugarGroup {
                SugarListRow(
                    icon = Icons.Rounded.Notifications,
                    title = "Alarms",
                    value = alarmSummary,
                    showChevron = true,
                    onClick = onOpenAlarms,
                )
            }

            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clickable { showMore = !showMore }
                    .padding(vertical = 4.dp),
                horizontalArrangement = Arrangement.Center,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = if (showMore) "Fewer options" else "More options",
                    fontSize = 15.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = palette.accent,
                )
                Spacer(Modifier.width(4.dp))
                Icon(
                    imageVector = if (showMore) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore,
                    contentDescription = null,
                    tint = palette.accent,
                    modifier = Modifier.size(18.dp),
                )
            }

            AnimatedVisibility(visible = showMore) {
                Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        SugarSectionHeader("Check for new readings")
                        SugarSegmentedControl(
                            options = listOf(60 to "Every min", 300 to "Every 5 min"),
                            selection = if (state.draftInt("poll_interval", 60) >= 180) 300 else 60,
                            onSelect = { coordinator.updateDraftInt(it, "poll_interval") },
                            enabled = state.canEditSettingsDraft,
                        )
                    }
                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        SugarSectionHeader("Units")
                        SugarSegmentedControl(
                            options = listOf(false to "mg/dL", true to "mmol/L"),
                            selection = useMMOL,
                            onSelect = { coordinator.updateDraftBool(it, "use_mmol") },
                            enabled = state.canEditSettingsDraft,
                        )
                    }
                    SugarGroup {
                        SugarListRow(icon = Icons.Rounded.NorthEast, title = "Show change (delta)") {
                            SugarSwitch(
                                checked = state.draftBool("show_delta", false),
                                onCheckedChange = { coordinator.updateDraftBool(it, "show_delta") },
                                enabled = state.canEditSettingsDraft,
                            )
                        }
                        SugarDivider(inset = 60.dp)
                        val stale = state.draftInt("stale_timeout_min", 20)
                        SugarListRow(icon = Icons.Rounded.Schedule, title = "Stale after") {
                            SugarStepper(
                                valueText = "${stale}m",
                                canDecrease = stale > 5 && state.canEditSettingsDraft,
                                canIncrease = stale < 60 && state.canEditSettingsDraft,
                                onDecrease = { coordinator.updateDraftInt(maxOf(5, stale - 5), "stale_timeout_min") },
                                onIncrease = { coordinator.updateDraftInt(minOf(60, stale + 5), "stale_timeout_min") },
                            )
                        }
                    }
                }
            }
        } else {
            Text(
                text = "Shows your latest reading and sounds alarms.",
                fontSize = 15.sp,
                color = palette.secondary,
                textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
            )
        }
    }

    if (showSourceSheet) {
        ReadingSourceSheet(
            coordinator = coordinator,
            state = state,
            onDismiss = { showSourceSheet = false },
        )
    }

    if (showPasswordSheet) {
        val key = when (source) {
            1 -> "dexcom_password"
            3 -> "libre_password"
            else -> "auth_token"
        }
        val title = when (source) {
            1 -> "Dexcom password"
            3 -> "LibreLinkUp password"
            else -> "Nightscout token"
        }
        SecretPasswordSheet(
            title = title,
            isSaved = state.secretIsSaved(key),
            placeholder = "New ${title.lowercase(Locale.US)}",
            onDismiss = { showPasswordSheet = false },
            onSave = { coordinator.updateDraftSecret(it, key) },
            onRemove = { coordinator.clearDraftSecret(key) },
        )
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ReadingSourceSheet(
    coordinator: ClockCoordinator,
    state: ClockState,
    onDismiss: () -> Unit,
) {
    val palette = SugarTheme.colors
    var selectedSource by remember { mutableIntStateOf(state.draftInt("data_source", 1)) }
    var dexcomUser by remember { mutableStateOf(state.draftText("dexcom_username")) }
    var libreEmail by remember { mutableStateOf("") }
    var serverUrl by remember { mutableStateOf("") }
    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)

    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = sheetState,
        containerColor = palette.background,
        shape = RoundedCornerShape(topStart = 28.dp, topEnd = 28.dp),
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .navigationBarsPadding()
                .padding(horizontal = 24.dp)
                .padding(bottom = 28.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Text("Reading source", fontSize = 24.sp, fontWeight = FontWeight.ExtraBold, color = palette.text)
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                for ((id, label) in listOf(1 to "Dexcom Share", 3 to "FreeStyle Libre", 0 to "Nightscout", 2 to "Demo mode")) {
                    SugarOptionCard(
                        title = label,
                        selected = selectedSource == id,
                        onClick = { selectedSource = id },
                    ) {
                        SourceBrandMark(source = id, size = 26.dp)
                    }
                }
            }
            ReadingSourceGuidance(selectedSource, state)
            when (selectedSource) {
                1 -> SugarTextField(value = dexcomUser, onValueChange = { dexcomUser = it }, placeholder = "Dexcom username")
                3 -> SugarTextField(
                    value = libreEmail,
                    onValueChange = { libreEmail = it },
                    placeholder = "LibreLinkUp email (leave blank to keep saved)",
                    keyboardType = KeyboardType.Email,
                )
                0 -> SugarTextField(
                    value = serverUrl,
                    onValueChange = { serverUrl = it },
                    placeholder = NIGHTSCOUT_ADAPTER_URL,
                    keyboardType = KeyboardType.Uri,
                )
            }
            SugarButton(
                text = "Apply",
                enabled = state.canEditSettingsDraft,
                onClick = {
                    coordinator.updateDraftInt(selectedSource, "data_source")
                    when (selectedSource) {
                        1 -> coordinator.updateDraftText(dexcomUser.trim(), "dexcom_username")
                        3 -> if (libreEmail.trim().isNotEmpty()) coordinator.updateDraftSecret(libreEmail.trim(), "libre_email")
                        0 -> if (serverUrl.trim().isNotEmpty()) coordinator.updateDraftSecret(serverUrl.trim(), "server_url")
                    }
                    onDismiss()
                },
            )
        }
    }
}

// MARK: - 06. Alarms Screen

@Composable
fun AlarmsScreen(
    coordinator: ClockCoordinator,
    state: ClockState,
    onBack: () -> Unit,
) {
    val palette = SugarTheme.colors
    val scope = rememberCoroutineScope()
    var playingTest by remember { mutableStateOf(false) }
    var testJob by remember { mutableStateOf<Job?>(null) }

    val enabled = state.draftBool("alert_enabled", false)
    val alertMode = state.draftInt("alert_mode", 0)
    val useMMOL = state.draftBool("use_mmol", false)

    val lowMGDL = if (useMMOL) {
        val d = state.settingsDraft.text["alert_low"]?.replace(',', '.')?.toDoubleOrNull() ?: 3.1
        (d * 18.0).roundToInt()
    } else state.draftInt("alert_low", 55)

    val highMGDL = if (useMMOL) {
        val d = state.settingsDraft.text["alert_high"]?.replace(',', '.')?.toDoubleOrNull() ?: 17.8
        (d * 18.0).roundToInt()
    } else state.draftInt("alert_high", 320)

    fun setThreshold(mgdl: Int, key: String) {
        if (useMMOL) coordinator.updateDraftText(String.format(Locale.US, "%.1f", mgdl / 18.0), key)
        else coordinator.updateDraftInt(mgdl, key)
    }

    fun displayVal(mgdl: Int): String =
        if (useMMOL) String.format(Locale.US, "%.1f", mgdl / 18.0) else "$mgdl"

    fun stopTestAlarm() {
        testJob?.cancel(); testJob = null
        if (playingTest) {
            playingTest = false
            scope.launch { coordinator.stopAlarmSound() }
        }
    }

    DisposableEffect(Unit) { onDispose { stopTestAlarm() } }

    SugarHeroShell(
        hero = HeroStyle.COMPACT,
        tone = HeroTone.NIGHT,
        showBack = true,
        onBack = onBack,
        heroArt = {
            PixelMatrixPreview(
                text = if (useMMOL) "3.1 v" else "55 v",
                tone = LedTone.LOW,
                dim = !enabled,
                animation = if (enabled) LedAnimation.BLINK else LedAnimation.DIM,
                modifier = Modifier.width(244.dp),
            )
        },
        bottomDock = { ClockSettingsDockBar(coordinator = coordinator, state = state) },
        actions = {
            if (enabled && state.supportsAlarmTest) {
                SugarButton(
                    text = if (playingTest) "Stop test alarm" else "Play a test alarm",
                    variant = SugarButtonVariant.SECONDARY,
                    leadingIcon = if (playingTest) Icons.Rounded.Stop else Icons.AutoMirrored.Rounded.VolumeUp,
                    enabled = state.canSend || playingTest,
                    onClick = {
                        if (playingTest) {
                            stopTestAlarm()
                        } else {
                            testJob?.cancel()
                            playingTest = true
                            val style = state.draftInt("alarm_style", 0)
                            val hz = state.draftInt("alarm_hz", 2800)
                            testJob = scope.launch {
                                val ok = coordinator.testAlarmSound(style, hz)
                                if (!ok) {
                                    playingTest = false
                                    return@launch
                                }
                                delay(4_000)
                                playingTest = false
                            }
                        }
                    },
                )
            }
        },
    ) {
        OperationFeedbackBanner(coordinator = coordinator, state = state, showsSettingsFeedback = true)

        ServiceHeadRow(
            title = "Alarms",
            subtitle = "Sounds on the clock when you’re out of range.",
            checked = enabled,
            onCheckedChange = { coordinator.updateDraftBool(it, "alert_enabled") },
            disabled = !state.canEditSettingsDraft || !state.draftBool("glucose_enabled", true),
        )

        if (enabled) {
            SugarGroup {
                GlucoseRangeBar(
                    low = lowMGDL,
                    high = highMGDL,
                    showLow = alertMode != 2,
                    showHigh = alertMode != 1,
                    useMMOL = useMMOL,
                    modifier = Modifier.padding(start = 16.dp, end = 16.dp, top = 16.dp, bottom = 10.dp),
                )

                if (state.hasField("alert_mode")) {
                    SugarSegmentedControl(
                        options = listOf(0 to "Low & High", 1 to "Low only", 2 to "High only"),
                        selection = alertMode,
                        onSelect = { coordinator.updateDraftInt(it, "alert_mode") },
                        enabled = state.canEditSettingsDraft,
                        modifier = Modifier.padding(start = 16.dp, end = 16.dp, bottom = 12.dp),
                    )
                }

                if (alertMode != 2) {
                    SugarDivider(inset = 16.dp)
                    SugarListRow(title = "Low below") {
                        SugarStepper(
                            valueText = displayVal(lowMGDL),
                            canDecrease = lowMGDL > 50 && state.canEditSettingsDraft,
                            canIncrease = lowMGDL + 5 < highMGDL && lowMGDL < 140 && state.canEditSettingsDraft,
                            onDecrease = { setThreshold(maxOf(50, lowMGDL - 5), "alert_low") },
                            onIncrease = { setThreshold(minOf(highMGDL - 10, lowMGDL + 5), "alert_low") },
                        )
                    }
                }

                if (alertMode != 1) {
                    SugarDivider(inset = 16.dp)
                    SugarListRow(title = "High above") {
                        SugarStepper(
                            valueText = displayVal(highMGDL),
                            canDecrease = highMGDL - 10 > lowMGDL && highMGDL > 120 && state.canEditSettingsDraft,
                            canIncrease = highMGDL < 400 && state.canEditSettingsDraft,
                            onDecrease = { setThreshold(maxOf(lowMGDL + 10, highMGDL - 10), "alert_high") },
                            onIncrease = { setThreshold(minOf(400, highMGDL + 10), "alert_high") },
                        )
                    }
                }
            }

            if (state.hasField("alarm_style")) {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    SugarSectionHeader("Sound")
                    SugarChipPicker(
                        options = listOf(0 to "Steady beeps", 1 to "Chirps", 2 to "Warble", 3 to "Siren", 4 to "Mix"),
                        selection = state.draftInt("alarm_style", 0),
                        onSelect = { coordinator.updateDraftInt(it, "alarm_style") },
                        enabled = state.canEditSettingsDraft,
                    )
                }
            }

            if (state.hasField("alert_snooze_min")) {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    SugarSectionHeader("Snooze with the middle button for")
                    val snooze = state.draftInt("alert_snooze_min", 15)
                    val normalized = listOf(5, 15, 30, 60).minByOrNull { abs(it - snooze) } ?: 15
                    SugarSegmentedControl(
                        options = listOf(5 to "5 min", 15 to "15 min", 30 to "30 min", 60 to "1 hr"),
                        selection = normalized,
                        onSelect = { coordinator.updateDraftInt(it, "alert_snooze_min") },
                        enabled = state.canEditSettingsDraft,
                    )
                }
            }
        } else {
            Text(
                text = "The clock sounds when you go out of range.",
                fontSize = 15.sp,
                color = palette.secondary,
                textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
            )
        }
    }
}

@Composable
private fun GlucoseRangeBar(
    low: Int,
    high: Int,
    showLow: Boolean,
    showHigh: Boolean,
    useMMOL: Boolean,
    modifier: Modifier = Modifier,
) {
    val palette = SugarTheme.colors
    fun frac(v: Int): Float = ((v - 40.0) / 360.0).toFloat().coerceIn(0f, 1f)
    fun fmt(v: Int): String = if (useMMOL) String.format(Locale.US, "%.1f", v / 18.0) else "$v"

    val loF = if (showLow) frac(low) else 0f
    val hiF = if (showHigh) maxOf(loF + 0.05f, frac(high)) else 1f

    Column(modifier = modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .height(12.dp)
                .clip(CircleShape),
        ) {
            if (loF > 0f) {
                Box(modifier = Modifier.weight(loF).height(12.dp).background(palette.ledLow))
            }
            Box(modifier = Modifier.weight(maxOf(0.02f, hiF - loF)).height(12.dp).background(palette.accent))
            if (hiF < 1f) {
                Box(modifier = Modifier.weight(1f - hiF).height(12.dp).background(palette.ledAmber))
            }
        }

        BoxWithConstraints(modifier = Modifier.fillMaxWidth().height(18.dp)) {
            val w = maxWidth
            if (showLow) {
                val x = (w * loF - 14.dp).coerceIn(0.dp, maxOf(0.dp, w - 36.dp))
                Text(
                    text = fmt(low),
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Bold,
                    color = palette.dangerRed,
                    modifier = Modifier.offset(x = x),
                )
            }
            if (showHigh) {
                val x = (w * hiF - 16.dp).coerceIn(36.dp, maxOf(36.dp, w - 38.dp))
                Text(
                    text = fmt(high),
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Bold,
                    color = palette.amberText,
                    modifier = Modifier.offset(x = x),
                )
            }
        }
    }
}

// MARK: - 07. Time Screen

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TimeSettingsScreen(
    coordinator: ClockCoordinator,
    state: ClockState,
    onBack: () -> Unit,
) {
    val palette = SugarTheme.colors
    var showTimeZoneSheet by remember { mutableStateOf(false) }

    val enabled = state.draftBool("time_display_enabled", true)
    val use24h = state.draftBool("use_24h", false)
    val showDate = state.draftBool("date_on_time_screen", false)
    val tzPosix = state.draftText("timezone")
    val tzName = ClockTimeZone.matching(tzPosix)?.name?.substringAfterLast(" · ")
        ?: if (tzPosix.isEmpty()) "Phone" else "Custom"
    val phoneTz = remember { ClockTimeZone.forPhoneTimeZone() }

    SugarHeroShell(
        hero = HeroStyle.COMPACT,
        tone = HeroTone.NIGHT,
        showBack = true,
        onBack = onBack,
        heroArt = {
            PixelMatrixPreview(
                text = if (use24h) "09:41" else "9:41",
                tone = LedTone.ON,
                dim = !enabled,
                modifier = Modifier.width(244.dp),
            )
        },
        bottomDock = { ClockSettingsDockBar(coordinator = coordinator, state = state) },
    ) {
        OperationFeedbackBanner(coordinator = coordinator, state = state, showsSettingsFeedback = true)

        ServiceHeadRow(
            title = "Time",
            checked = enabled,
            onCheckedChange = { coordinator.updateDraftBool(it, "time_display_enabled") },
            disabled = !state.canEditSettingsDraft,
        )

        if (enabled) {
            SugarSegmentedControl(
                options = listOf(false to "12-hour", true to "24-hour"),
                selection = use24h,
                onSelect = { coordinator.updateDraftBool(it, "use_24h") },
                enabled = state.canEditSettingsDraft,
            )

            SugarGroup {
                SugarListRow(
                    icon = Icons.Rounded.Language,
                    title = "Time zone",
                    subtitle = if (phoneTz != null && tzPosix == phoneTz.posix) "Follows your phone" else null,
                    value = tzName,
                    showChevron = true,
                    onClick = { showTimeZoneSheet = true },
                )
                SugarDivider(inset = 60.dp)
                SugarListRow(icon = Icons.Rounded.CalendarToday, title = "Show the date") {
                    SugarSwitch(
                        checked = showDate,
                        onCheckedChange = { coordinator.updateDraftBool(it, "date_on_time_screen") },
                        enabled = state.canEditSettingsDraft,
                    )
                }
            }

            if (showDate && state.hasField("date_format")) {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    SugarSectionHeader("Date style")
                    SugarChipPicker(
                        options = listOf(0 to "11/29", 2 to "29/11", 1 to "Nov 29"),
                        selection = state.draftInt("date_format", 0),
                        onSelect = { coordinator.updateDraftInt(it, "date_format") },
                        enabled = state.canEditSettingsDraft,
                    )
                }
            }
        } else {
            Text(
                text = "Shows the time between your other screens.",
                fontSize = 15.sp,
                color = palette.secondary,
                textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
            )
        }
    }

    if (showTimeZoneSheet) {
        val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
        ModalBottomSheet(
            onDismissRequest = { showTimeZoneSheet = false },
            sheetState = sheetState,
            containerColor = palette.background,
            shape = RoundedCornerShape(topStart = 28.dp, topEnd = 28.dp),
        ) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .navigationBarsPadding()
                    .padding(horizontal = 20.dp)
                    .padding(bottom = 24.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text(
                    "Time zone",
                    fontSize = 22.sp,
                    fontWeight = FontWeight.ExtraBold,
                    color = palette.text,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.fillMaxWidth(),
                )
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(max = 460.dp)
                        .verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    if (phoneTz != null) {
                        SugarOptionCard(
                            title = "Use phone time zone",
                            subtitle = phoneTz.name,
                            selected = tzPosix == phoneTz.posix,
                            onClick = {
                                coordinator.updateDraftText(phoneTz.posix, "timezone")
                                showTimeZoneSheet = false
                            },
                        ) {
                            Icon(Icons.Rounded.PhoneAndroid, contentDescription = null, tint = palette.accent, modifier = Modifier.size(20.dp))
                        }
                    }
                    for (zone in ClockTimeZone.choices) {
                        SugarOptionCard(
                            title = zone.name,
                            subtitle = if (zone.observesDaylightSaving) "Auto DST" else "Fixed offset",
                            selected = tzPosix == zone.posix,
                            onClick = {
                                coordinator.updateDraftText(zone.posix, "timezone")
                                showTimeZoneSheet = false
                            },
                        ) {
                            Icon(Icons.Rounded.Language, contentDescription = null, tint = palette.accent, modifier = Modifier.size(20.dp))
                        }
                    }
                }
            }
        }
    }
}

// MARK: - 08. Pixel Pets Screen

@Composable
fun PixelPetsScreen(
    coordinator: ClockCoordinator,
    state: ClockState,
    onBack: () -> Unit,
) {
    val palette = SugarTheme.colors
    val enabled = state.draftBool("ambient_enabled", false)
    val petKey = if (state.fields.any { it["key"] == "ambient_character" }) "ambient_character" else "ambient_creature"
    val maxPet = state.fields.firstOrNull { it["key"] == petKey }?.get("max").asIntOrNull() ?: 6
    val selectedPetId = state.draftInt(petKey, 0)
    val selectedArtwork = PixelPetArtwork.fromId(selectedPetId) ?: PixelPetArtwork.FISH
    val choices = PixelPetArtwork.entries.filter { it.id <= maxPet }

    SugarHeroShell(
        hero = HeroStyle.COMPACT,
        tone = HeroTone.NIGHT,
        showBack = true,
        onBack = onBack,
        heroArt = {
            AnimatedPetMatrixPreview(
                artwork = selectedArtwork,
                animated = enabled,
                dim = !enabled,
                modifier = Modifier.width(244.dp),
            )
        },
        bottomDock = { ClockSettingsDockBar(coordinator = coordinator, state = state) },
    ) {
        OperationFeedbackBanner(coordinator = coordinator, state = state, showsSettingsFeedback = true)

        ServiceHeadRow(
            title = "Pixel Pets",
            checked = enabled,
            onCheckedChange = { coordinator.updateDraftBool(it, "ambient_enabled") },
            disabled = !state.canEditSettingsDraft,
        )

        if (enabled) {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                for (row in choices.chunked(3)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        for (pet in row) {
                            val isSelected = pet.id == selectedPetId
                            Column(
                                modifier = Modifier
                                    .weight(1f)
                                    .clip(RoundedCornerShape(18.dp))
                                    .background(if (isSelected) palette.accentTint else palette.surface)
                                    .border(
                                        width = if (isSelected) 2.dp else 0.dp,
                                        color = if (isSelected) palette.accent else Color.Transparent,
                                        shape = RoundedCornerShape(18.dp),
                                    )
                                    .clickable(enabled = state.canEditSettingsDraft) {
                                        coordinator.updateDraftInt(pet.id, petKey)
                                    }
                                    .padding(horizontal = 8.dp, vertical = 9.dp),
                                horizontalAlignment = Alignment.CenterHorizontally,
                                verticalArrangement = Arrangement.spacedBy(6.dp),
                            ) {
                                PixelMatrixPreview(
                                    segments = listOf(LedSegment.Pet(pet)),
                                    columns = 12,
                                    cornerRadius = 12.dp,
                                    modifier = Modifier.fillMaxWidth(),
                                )
                                Text(
                                    text = pet.displayName,
                                    fontSize = 15.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    color = palette.text,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                                Text(
                                    text = pet.species,
                                    fontSize = 12.sp,
                                    color = if (isSelected) palette.accent else palette.secondary,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                        }
                        repeat(3 - row.size) { Spacer(Modifier.weight(1f)) }
                    }
                }
            }

            if (state.hasField("ambient_seasonal")) {
                SugarGroup {
                    SugarListRow(
                        icon = Icons.Rounded.AutoAwesome,
                        title = "Holiday outfits",
                        subtitle = "Pets dress up on special days",
                    ) {
                        SugarSwitch(
                            checked = state.draftBool("ambient_seasonal", true),
                            onCheckedChange = { coordinator.updateDraftBool(it, "ambient_seasonal") },
                            enabled = state.canEditSettingsDraft,
                        )
                    }
                }
            }
        } else {
            Text(
                text = "A tiny companion that lives on your clock.",
                fontSize = 15.sp,
                color = palette.secondary,
                textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
            )
        }
    }
}

// MARK: - 09. Weather Screen

@Composable
fun WeatherSettingsScreen(
    coordinator: ClockCoordinator,
    state: ClockState,
    onBack: () -> Unit,
) {
    val palette = SugarTheme.colors
    var showKeySheet by remember { mutableStateOf(false) }
    var showCitySheet by remember { mutableStateOf(false) }

    val enabled = state.draftBool("weather_enabled", false)
    val hasKey = state.secretIsSaved("weather_api_key")
    val useF = state.draftBool("weather_use_f", true)
    val city = state.draftText("weather_city", "New York,US")
    val pollMin = state.draftInt("weather_poll_min", 30)

    SugarHeroShell(
        hero = HeroStyle.COMPACT,
        tone = HeroTone.NIGHT,
        showBack = true,
        onBack = onBack,
        heroArt = {
            PixelMatrixPreview(
                segments = listOf(LedSegment.Text(if (useF) "72°F" else "22°C", LedTone.ON), LedSegment.Sun),
                dim = !enabled,
                modifier = Modifier.width(244.dp),
            )
        },
        bottomDock = { ClockSettingsDockBar(coordinator = coordinator, state = state) },
    ) {
        OperationFeedbackBanner(coordinator = coordinator, state = state, showsSettingsFeedback = true)

        ServiceHeadRow(
            title = "Weather",
            subtitle = if (enabled) "Updates every $pollMin min" else null,
            checked = if (hasKey) enabled else null,
            onCheckedChange = { coordinator.updateDraftBool(it, "weather_enabled") },
            disabled = !state.canEditSettingsDraft,
        )

        if (!hasKey) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(22.dp))
                    .background(palette.accentTint)
                    .padding(18.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text("Add a weather key to turn this on", fontSize = 19.sp, fontWeight = FontWeight.Bold, color = palette.text)
                Text("Weather comes from OpenWeather. Their free key works.", fontSize = 15.sp, color = palette.secondary)
                SugarButton(
                    text = "Add key",
                    leadingIcon = Icons.Rounded.Key,
                    enabled = state.canEditSettingsDraft,
                    onClick = { showKeySheet = true },
                )
            }
        }

        SugarGroup {
            SugarListRow(
                icon = Icons.Rounded.LocationOn,
                title = "Location",
                value = city.ifEmpty { "Set city" },
                showChevron = true,
                onClick = { showCitySheet = true },
            )
            if (hasKey) {
                SugarDivider(inset = 60.dp)
                SugarListRow(
                    icon = Icons.Rounded.Key,
                    title = "OpenWeather key",
                    value = "Saved",
                    showChevron = true,
                    onClick = { showKeySheet = true },
                )
            }
        }

        SugarSegmentedControl(
            options = listOf(true to "Fahrenheit", false to "Celsius"),
            selection = useF,
            onSelect = { coordinator.updateDraftBool(it, "weather_use_f") },
            enabled = state.canEditSettingsDraft,
        )
    }

    if (showKeySheet) {
        SecretPasswordSheet(
            title = "OpenWeather API key",
            isSaved = hasKey,
            subtitle = "Saved on your clock. It’s never shown again.",
            placeholder = "Paste OpenWeather API key",
            onDismiss = { showKeySheet = false },
            onSave = {
                coordinator.updateDraftSecret(it, "weather_api_key")
                if (!enabled) coordinator.updateDraftBool(true, "weather_enabled")
            },
            onRemove = { coordinator.clearDraftSecret("weather_api_key") },
        )
    }

    if (showCitySheet) {
        TextEditSheet(
            title = "Weather location",
            subtitle = "City and country (e.g. New York,US) or a ZIP code.",
            placeholder = "New York,US",
            initialValue = city,
            onDismiss = { showCitySheet = false },
            onSave = { coordinator.updateDraftText(it, "weather_city") },
        )
    }
}

// MARK: - 10. Pomodoro Screen

@Composable
fun PomodoroSettingsScreen(
    coordinator: ClockCoordinator,
    state: ClockState,
    onBack: () -> Unit,
) {
    val palette = SugarTheme.colors
    val enabled = state.draftBool("timer_enabled", false)
    val workMin = state.draftInt("timer_work_min", 25)
    val breakMin = state.draftInt("timer_break_min", 5)
    val sessions = state.draftInt("timer_sessions", 4)

    val activePreset = when {
        workMin == 15 && breakMin == 3 -> "short"
        workMin == 50 && breakMin == 10 -> "deep"
        else -> "classic"
    }

    fun applyPreset(id: String) {
        when (id) {
            "short" -> {
                coordinator.updateDraftInt(15, "timer_work_min")
                coordinator.updateDraftInt(3, "timer_break_min")
                coordinator.updateDraftInt(10, "timer_long_break_min")
            }
            "deep" -> {
                coordinator.updateDraftInt(50, "timer_work_min")
                coordinator.updateDraftInt(10, "timer_break_min")
                coordinator.updateDraftInt(20, "timer_long_break_min")
            }
            else -> {
                coordinator.updateDraftInt(25, "timer_work_min")
                coordinator.updateDraftInt(5, "timer_break_min")
                coordinator.updateDraftInt(15, "timer_long_break_min")
            }
        }
    }

    SugarHeroShell(
        hero = HeroStyle.COMPACT,
        tone = HeroTone.NIGHT,
        showBack = true,
        onBack = onBack,
        heroArt = {
            PixelMatrixPreview(text = "$workMin:00", dim = !enabled, modifier = Modifier.width(244.dp))
        },
        bottomDock = { ClockSettingsDockBar(coordinator = coordinator, state = state) },
    ) {
        OperationFeedbackBanner(coordinator = coordinator, state = state, showsSettingsFeedback = true)

        ServiceHeadRow(
            title = "Pomodoro",
            checked = enabled,
            onCheckedChange = { coordinator.updateDraftBool(it, "timer_enabled") },
            disabled = !state.canEditSettingsDraft,
        )

        if (enabled) {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                SugarOptionCard(
                    title = "Classic",
                    subtitle = "25 min focus · 5 min break",
                    badge = "Popular",
                    selected = activePreset == "classic",
                    enabled = state.canEditSettingsDraft,
                    onClick = { applyPreset("classic") },
                ) { Icon(Icons.Rounded.Timer, contentDescription = null, tint = palette.accent, modifier = Modifier.size(20.dp)) }

                SugarOptionCard(
                    title = "Quick",
                    subtitle = "15 min focus · 3 min break",
                    selected = activePreset == "short",
                    enabled = state.canEditSettingsDraft,
                    onClick = { applyPreset("short") },
                ) { Icon(Icons.Rounded.Bolt, contentDescription = null, tint = palette.accent, modifier = Modifier.size(20.dp)) }

                SugarOptionCard(
                    title = "Deep work",
                    subtitle = "50 min focus · 10 min break",
                    selected = activePreset == "deep",
                    enabled = state.canEditSettingsDraft,
                    onClick = { applyPreset("deep") },
                ) { Icon(Icons.Rounded.Psychology, contentDescription = null, tint = palette.accent, modifier = Modifier.size(20.dp)) }
            }

            SugarGroup {
                SugarListRow(title = "Long break after") {
                    SugarStepper(
                        valueText = "$sessions rounds",
                        canDecrease = sessions > 2 && state.canEditSettingsDraft,
                        canIncrease = sessions < 8 && state.canEditSettingsDraft,
                        onDecrease = { coordinator.updateDraftInt(maxOf(2, sessions - 1), "timer_sessions") },
                        onIncrease = { coordinator.updateDraftInt(minOf(8, sessions + 1), "timer_sessions") },
                    )
                }
                if (state.hasField("timer_buzzer")) {
                    SugarDivider(inset = 16.dp)
                    SugarListRow(title = "Sound") {
                        SugarSwitch(
                            checked = state.draftBool("timer_buzzer", true),
                            onCheckedChange = { coordinator.updateDraftBool(it, "timer_buzzer") },
                            enabled = state.canEditSettingsDraft,
                        )
                    }
                }
            }

            Text(
                text = "Start and pause with the clock’s middle button.",
                fontSize = 14.sp,
                color = palette.secondary,
                textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth(),
            )
        } else {
            Text(
                text = "A focus timer you run from the clock’s buttons.",
                fontSize = 15.sp,
                color = palette.secondary,
                textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
            )
        }
    }
}

// MARK: - 11. Stopwatch Screen

@Composable
fun StopwatchSettingsScreen(
    coordinator: ClockCoordinator,
    state: ClockState,
    onBack: () -> Unit,
) {
    val palette = SugarTheme.colors
    val enabled = state.draftBool("stopwatch_enabled", false)

    SugarHeroShell(
        hero = HeroStyle.COMPACT,
        tone = HeroTone.NIGHT,
        showBack = true,
        onBack = onBack,
        heroArt = {
            PixelMatrixPreview(text = "00:00", dim = !enabled, modifier = Modifier.width(244.dp))
        },
        bottomDock = { ClockSettingsDockBar(coordinator = coordinator, state = state) },
    ) {
        OperationFeedbackBanner(coordinator = coordinator, state = state, showsSettingsFeedback = true)

        ServiceHeadRow(
            title = "Stopwatch",
            checked = enabled,
            onCheckedChange = { coordinator.updateDraftBool(it, "stopwatch_enabled") },
            disabled = !state.canEditSettingsDraft,
        )

        if (enabled) {
            Box(modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp), contentAlignment = Alignment.Center) {
                HardwareButtonsDiagram()
            }
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                NumberedStepRow(1, "Press the middle button to start or stop")
                NumberedStepRow(2, "Hold it for 2 seconds to reset")
            }
        } else {
            Text(
                text = "Start, stop and reset from the clock’s buttons.",
                fontSize = 15.sp,
                color = palette.secondary,
                textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
            )
        }
    }
}

// MARK: - 12. Countdown Screen

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun CountdownSettingsScreen(
    coordinator: ClockCoordinator,
    state: ClockState,
    onBack: () -> Unit,
) {
    val palette = SugarTheme.colors
    var showDatePicker by remember { mutableStateOf(false) }
    var showTimePicker by remember { mutableStateOf(false) }

    val enabled = state.draftBool("countdown_enabled", false)
    val eventName = state.draftText("countdown_name")
    val timestampSec = state.draftText("countdown_target", "0").toLongOrNull() ?: 0L
    val targetMs = if (timestampSec > 0) timestampSec * 1000L else System.currentTimeMillis() + 86_400_000L * 47L

    val daysPreview = remember(targetMs) {
        val secs = maxOf(0.0, (targetMs - System.currentTimeMillis()) / 1000.0)
        val days = ceil(secs / 86400.0).toInt()
        if (days >= 1) "${minOf(999, days)}d" else "${maxOf(1, ceil(secs / 3600.0).toInt())}h"
    }

    val dateStr = remember(targetMs) { SimpleDateFormat("MMM d, yyyy", Locale.getDefault()).format(Date(targetMs)) }
    val timeStr = remember(targetMs) { SimpleDateFormat("h:mm a", Locale.getDefault()).format(Date(targetMs)) }

    SugarHeroShell(
        hero = HeroStyle.COMPACT,
        tone = HeroTone.NIGHT,
        showBack = true,
        onBack = onBack,
        heroArt = {
            PixelMatrixPreview(text = daysPreview, dim = !enabled, modifier = Modifier.width(244.dp))
        },
        bottomDock = { ClockSettingsDockBar(coordinator = coordinator, state = state) },
        actions = {
            if (enabled) {
                SugarButton(
                    text = "Clear countdown",
                    variant = SugarButtonVariant.DESTRUCTIVE_TERTIARY,
                    enabled = state.canEditSettingsDraft,
                    onClick = {
                        coordinator.updateDraftBool(false, "countdown_enabled")
                        coordinator.updateDraftText("", "countdown_name")
                        coordinator.updateDraftText("0", "countdown_target")
                    },
                )
            }
        },
    ) {
        OperationFeedbackBanner(coordinator = coordinator, state = state, showsSettingsFeedback = true)

        ServiceHeadRow(
            title = "Countdown",
            checked = enabled,
            onCheckedChange = { on ->
                coordinator.updateDraftBool(on, "countdown_enabled")
                if (on && timestampSec <= 0L) {
                    val defaultTarget = (System.currentTimeMillis() / 1000L) + 86400L * 30L
                    coordinator.updateDraftText(defaultTarget.toString(), "countdown_target")
                }
            },
            disabled = !state.canEditSettingsDraft,
        )

        if (enabled) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(56.dp)
                    .clip(RoundedCornerShape(16.dp))
                    .background(palette.surface)
                    .padding(horizontal = 16.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Text("Counting down to", fontSize = 15.sp, color = palette.secondary)
                Box(modifier = Modifier.weight(1f), contentAlignment = Alignment.CenterEnd) {
                    if (eventName.isEmpty()) {
                        Text("Vacation", fontSize = 16.5.sp, color = palette.secondary.copy(alpha = 0.65f))
                    }
                    BasicTextField(
                        value = eventName,
                        onValueChange = { coordinator.updateDraftText(it, "countdown_name") },
                        enabled = state.canEditSettingsDraft,
                        singleLine = true,
                        textStyle = TextStyle(
                            fontSize = 16.5.sp,
                            fontWeight = FontWeight.Medium,
                            color = palette.text,
                            textAlign = TextAlign.End,
                        ),
                        cursorBrush = SolidColor(palette.accent),
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            }

            SugarGroup {
                SugarListRow(
                    icon = Icons.Rounded.CalendarToday,
                    title = "Date",
                    value = dateStr,
                    showChevron = true,
                    onClick = if (state.canEditSettingsDraft) ({ showDatePicker = true }) else null,
                )
                SugarDivider(inset = 60.dp)
                SugarListRow(
                    icon = Icons.Rounded.Schedule,
                    title = "Time",
                    value = timeStr,
                    showChevron = true,
                    onClick = if (state.canEditSettingsDraft) ({ showTimePicker = true }) else null,
                )
            }

            Text(
                text = "Shows days left, then hours on the last day (${TimeZone.getDefault().getDisplayName(false, TimeZone.SHORT)}).",
                fontSize = 14.sp,
                color = palette.secondary,
                textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth(),
            )
        } else {
            Text(
                text = "Counts the days to something you’re looking forward to.",
                fontSize = 15.sp,
                color = palette.secondary,
                textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
            )
        }
    }

    if (showDatePicker) {
        val datePickerState = rememberDatePickerState(initialSelectedDateMillis = targetMs)
        DatePickerDialog(
            onDismissRequest = { showDatePicker = false },
            confirmButton = {
                TextButton(
                    onClick = {
                        datePickerState.selectedDateMillis?.let { pickedUtc ->
                            val utcCal = Calendar.getInstance(TimeZone.getTimeZone("UTC")).apply { timeInMillis = pickedUtc }
                            val localCal = Calendar.getInstance().apply { timeInMillis = targetMs }
                            localCal.set(
                                utcCal.get(Calendar.YEAR),
                                utcCal.get(Calendar.MONTH),
                                utcCal.get(Calendar.DAY_OF_MONTH),
                            )
                            coordinator.updateDraftText((localCal.timeInMillis / 1000L).toString(), "countdown_target")
                        }
                        showDatePicker = false
                    }
                ) { Text("OK", color = palette.accent, fontWeight = FontWeight.SemiBold) }
            },
            dismissButton = {
                TextButton(onClick = { showDatePicker = false }) { Text("Cancel", color = palette.secondary) }
            },
        ) {
            DatePicker(state = datePickerState)
        }
    }

    if (showTimePicker) {
        val cal = remember(targetMs) { Calendar.getInstance().apply { timeInMillis = targetMs } }
        val timePickerState = rememberTimePickerState(
            initialHour = cal.get(Calendar.HOUR_OF_DAY),
            initialMinute = cal.get(Calendar.MINUTE),
        )
        AlertDialog(
            onDismissRequest = { showTimePicker = false },
            containerColor = palette.card,
            title = { Text("Event time", fontWeight = FontWeight.Bold, color = palette.text) },
            text = { TimePicker(state = timePickerState) },
            confirmButton = {
                TextButton(
                    onClick = {
                        val updated = Calendar.getInstance().apply {
                            timeInMillis = targetMs
                            set(Calendar.HOUR_OF_DAY, timePickerState.hour)
                            set(Calendar.MINUTE, timePickerState.minute)
                            set(Calendar.SECOND, 0)
                        }
                        coordinator.updateDraftText((updated.timeInMillis / 1000L).toString(), "countdown_target")
                        showTimePicker = false
                    }
                ) { Text("OK", color = palette.accent, fontWeight = FontWeight.SemiBold) }
            },
            dismissButton = {
                TextButton(onClick = { showTimePicker = false }) { Text("Cancel", color = palette.secondary) }
            },
        )
    }
}

// MARK: - 14. Display Screen

@Composable
fun DisplaySettingsScreen(
    coordinator: ClockCoordinator,
    state: ClockState,
    onBack: () -> Unit,
) {
    val palette = SugarTheme.colors
    val rawBrightness = state.draftInt("brightness", 100)
    val brightnessPct = (rawBrightness / 255.0 * 100.0).roundToInt().coerceIn(5, 100)
    val autoBright = state.draftBool("auto_brightness", true)
    val rotate = state.draftBool("auto_cycle_enabled", true)
    val rotateSec = state.draftInt("auto_cycle_sec", 10)
    val defaultMode = state.draftInt("default_mode", 0)

    SugarHeroShell(
        hero = HeroStyle.COMPACT,
        tone = HeroTone.NIGHT,
        showBack = true,
        onBack = onBack,
        heroArt = {
            PixelMatrixPreview(
                text = "118 >",
                tone = LedTone.ON,
                brightnessOpacity = (0.35f + brightnessPct / 100f * 0.65f),
                modifier = Modifier.width(244.dp),
            )
        },
        bottomDock = { ClockSettingsDockBar(coordinator = coordinator, state = state) },
    ) {
        OperationFeedbackBanner(coordinator = coordinator, state = state, showsSettingsFeedback = true)

        ServiceHeadRow(title = "Display")

        if (state.hasField("brightness") || state.hasField("auto_brightness")) {
            SugarGroup {
                if (state.hasField("brightness")) {
                    SugarListRow(title = "Brightness", value = "$brightnessPct%")
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(start = 16.dp, end = 16.dp, bottom = 12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        Icon(Icons.Rounded.WbSunny, contentDescription = null, tint = palette.secondary, modifier = Modifier.size(16.dp))
                        Slider(
                            value = brightnessPct.toFloat(),
                            onValueChange = { pct ->
                                val raw = (pct / 100.0 * 255.0).roundToInt().coerceIn(1, 255)
                                coordinator.updateDraftInt(raw, "brightness")
                            },
                            valueRange = 5f..100f,
                            enabled = state.canEditSettingsDraft,
                            colors = SliderDefaults.colors(
                                thumbColor = palette.accent,
                                activeTrackColor = palette.accent,
                                inactiveTrackColor = palette.border,
                            ),
                            modifier = Modifier.weight(1f),
                        )
                        Icon(Icons.Rounded.WbSunny, contentDescription = null, tint = palette.secondary, modifier = Modifier.size(22.dp))
                    }
                }
                if (state.hasField("auto_brightness")) {
                    SugarDivider(inset = 16.dp)
                    SugarListRow(
                        title = "Auto brightness",
                        subtitle = "Adjusts automatically to room lighting",
                    ) {
                        SugarSwitch(
                            checked = autoBright,
                            onCheckedChange = { coordinator.updateDraftBool(it, "auto_brightness") },
                            enabled = state.canEditSettingsDraft,
                        )
                    }
                }
            }
        }

        if (state.hasField("auto_cycle_enabled")) {
            SugarGroup {
                SugarListRow(title = "Rotate between screens") {
                    SugarSwitch(
                        checked = rotate,
                        onCheckedChange = { coordinator.updateDraftBool(it, "auto_cycle_enabled") },
                        enabled = state.canEditSettingsDraft,
                    )
                }
            }

            if (rotate) {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    SugarSectionHeader("Change screens every")
                    val snapped = listOf(5, 10, 30, 60).minByOrNull { abs(it - rotateSec) } ?: 10
                    SugarSegmentedControl(
                        options = listOf(5 to "5 sec", 10 to "10 sec", 30 to "30 sec", 60 to "1 min"),
                        selection = snapped,
                        onSelect = { coordinator.updateDraftInt(it, "auto_cycle_sec") },
                        enabled = state.canEditSettingsDraft,
                    )
                }
            } else if (state.hasField("default_mode")) {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    SugarSectionHeader("Always show")
                    SugarChipPicker(
                        options = listOf(0 to "Blood sugar", 1 to "Time", 2 to "Weather", 3 to "Pet"),
                        selection = defaultMode,
                        onSelect = { coordinator.updateDraftInt(it, "default_mode") },
                        enabled = state.canEditSettingsDraft,
                    )
                }
            }
        }
    }
}
