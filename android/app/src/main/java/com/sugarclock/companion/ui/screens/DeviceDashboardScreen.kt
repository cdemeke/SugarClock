package com.sugarclock.companion.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.AvTimer
import androidx.compose.material.icons.rounded.Bluetooth
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Cloud
import androidx.compose.material.icons.rounded.Error
import androidx.compose.material.icons.rounded.Flag
import androidx.compose.material.icons.rounded.Pending
import androidx.compose.material.icons.rounded.RadioButtonUnchecked
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.rounded.Timer
import androidx.compose.material.icons.rounded.WaterDrop
import androidx.compose.material.icons.rounded.Wifi
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.sugarclock.companion.core.ClockCoordinator
import com.sugarclock.companion.core.ClockState
import com.sugarclock.companion.core.ConnectionStatus
import com.sugarclock.companion.core.FriendlyLabels
import com.sugarclock.companion.core.PixelPetArtwork
import com.sugarclock.companion.core.asDoubleOrNull
import com.sugarclock.companion.core.asIntOrNull
import com.sugarclock.companion.ui.components.ClockSettingsDockBar
import com.sugarclock.companion.ui.components.HeroStyle
import com.sugarclock.companion.ui.components.HeroTone
import com.sugarclock.companion.ui.components.LedTone
import com.sugarclock.companion.ui.components.LiveClockDisplayCard
import com.sugarclock.companion.ui.components.OperationFeedbackBanner
import com.sugarclock.companion.ui.components.PixelMatrixPreview
import com.sugarclock.companion.ui.components.StatusChipStyle
import com.sugarclock.companion.ui.components.SugarButton
import com.sugarclock.companion.ui.components.SugarHeroIconButton
import com.sugarclock.companion.ui.components.SugarHeroShell
import com.sugarclock.companion.ui.components.SugarSectionHeader
import com.sugarclock.companion.ui.components.SugarStatusChip
import com.sugarclock.companion.ui.components.SugarTheme
import kotlinx.coroutines.launch
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.ceil
import kotlin.math.roundToInt

enum class ServiceDestination {
    BLOOD_SUGAR, TIME, PIXEL_PETS, WEATHER, POMODORO, COUNTDOWN, STOPWATCH
}

@Composable
fun DeviceDashboardScreen(
    coordinator: ClockCoordinator,
    state: ClockState,
    onBack: () -> Unit,
    onOpenClockDetails: () -> Unit,
    onOpenService: (ServiceDestination) -> Unit,
    onFinishSetup: () -> Unit,
    previewMode: Boolean = false,
) {
    val palette = SugarTheme.colors
    val scope = rememberCoroutineScope()
    var showingConnectionDetails by remember { mutableStateOf(false) }

    val clockName = state.selected?.nickname ?: "SugarClock"
    val useMMOL = state.settings["use_mmol"] == true

    val statusChip: Pair<String, StatusChipStyle> = remember(state) {
        if (state.needsSetup) {
            "Not showing readings yet" to StatusChipStyle.AMBER
        } else {
            val conn = state.connectionStatus
            when (conn.level) {
                ConnectionStatus.Level.CONNECTED -> {
                    val via = conn.link?.let { if (it.startsWith("Wi-Fi")) "Wi-Fi" else "Bluetooth" }
                    val age = state.status["data_age_ms"].asDoubleOrNull()
                    if (age != null && age >= 0 && age < 4_000_000_000.0) {
                        val mins = maxOf(1, (age / 60_000.0).roundToInt())
                        val text = if (via != null) "Connected via $via · $mins min ago" else "Live · updated $mins min ago"
                        text to StatusChipStyle.GREEN
                    } else if (via != null) {
                        "Connected via $via" to StatusChipStyle.GREEN
                    } else {
                        "Connected" to StatusChipStyle.GREEN
                    }
                }
                ConnectionStatus.Level.CONNECTING -> "Syncing with clock…" to StatusChipStyle.AMBER
                ConnectionStatus.Level.FAILED, ConnectionStatus.Level.IDLE -> {
                    val synced = state.lastSettingsRefreshMs
                    if (synced != null) "Offline · ${relativeTimeLabel(synced)}" to StatusChipStyle.GREY
                    else "Offline" to StatusChipStyle.GREY
                }
            }
        }
    }

    val glucoseTileValue = remember(state) {
        if (!state.draftBool("glucose_enabled", fallback = true)) return@remember "Off"
        val g = state.status["glucose"].asIntOrNull()
        if (g != null && g > 0) {
            val formatted = if (useMMOL) String.format(Locale.US, "%.1f mmol/L", g / 18.0) else "$g mg/dL"
            val arrow = FriendlyLabels.trendArrow(state.status["trend"] as? String)
            if (arrow.isNotEmpty()) "$formatted $arrow" else formatted
        } else {
            val src = state.draftInt("data_source", 1)
            mapOf(1 to "Dexcom", 3 to "Libre", 2 to "Demo", 0 to "Nightscout")[src] ?: "On"
        }
    }

    val timeTileValue = remember(state) {
        if (!state.draftBool("time_display_enabled", fallback = true)) return@remember "Off"
        val pattern = if (state.draftBool("use_24h", fallback = false)) "HH:mm" else "h:mm a"
        SimpleDateFormat(pattern, Locale.getDefault()).format(Date())
    }

    val petTileValue = remember(state) {
        if (!state.draftBool("ambient_enabled", fallback = false)) return@remember "Off"
        val id = state.draftInt("ambient_character", state.draftInt("ambient_creature", 0))
        PixelPetArtwork.fromId(id)?.displayName ?: "On"
    }

    val weatherTileValue = remember(state) {
        if (!state.draftBool("weather_enabled", fallback = false)) return@remember "Off"
        val city = state.draftText("weather_city")
        if (city.isEmpty()) "On" else city.substringBefore(',').ifEmpty { "On" }
    }

    val pomoTileValue = remember(state) {
        if (!state.draftBool("timer_enabled", fallback = false)) return@remember "Off"
        when (state.draftInt("timer_work_min", 25)) {
            15 -> "Quick"
            50 -> "Deep work"
            else -> "Classic"
        }
    }

    val countdownTileValue = remember(state) {
        if (!state.draftBool("countdown_enabled", fallback = false)) return@remember "Off"
        val ts = state.draftText("countdown_target", "0").toDoubleOrNull() ?: 0.0
        if (ts > 0) {
            val days = maxOf(0, ceil((ts * 1000.0 - System.currentTimeMillis()) / 86_400_000.0).toInt())
            if (days == 1) "1 day" else "$days days"
        } else "Ready"
    }

    val stopwatchTileValue = if (state.draftBool("stopwatch_enabled", fallback = false)) "Ready" else "Off"

    SugarHeroShell(
        hero = HeroStyle.MID,
        tone = HeroTone.NIGHT,
        showBack = true,
        onBack = onBack,
        heroArt = {
            if (state.needsSetup) {
                PixelMatrixPreview(
                    text = "HI!",
                    tone = LedTone.ON,
                    dim = true,
                    modifier = Modifier.width(282.dp),
                )
            } else {
                LiveClockDisplayCard(
                    coordinator = coordinator,
                    state = state,
                    previewMode = previewMode,
                    modifier = Modifier.widthIn(max = 320.dp).padding(horizontal = 16.dp),
                )
            }
        },
        topRight = {
            SugarHeroIconButton(
                icon = Icons.Rounded.Settings,
                contentDescription = "Clock settings",
                onClick = onOpenClockDetails,
            )
        },
        bottomDock = { ClockSettingsDockBar(coordinator = coordinator, state = state) },
    ) {
        Column(
            modifier = Modifier.fillMaxWidth(),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(
                text = clockName,
                fontSize = 28.sp,
                fontWeight = FontWeight.ExtraBold,
                color = palette.text,
                textAlign = TextAlign.Center,
            )
            SugarStatusChip(
                text = statusChip.first,
                style = statusChip.second,
                onClick = { showingConnectionDetails = true },
            )
        }

        OperationFeedbackBanner(coordinator = coordinator, state = state, showsSettingsFeedback = true)

        if (state.needsSetup) {
            SetupChecklistCard(
                wifiDone = state.isWiFiConfigured,
                sourceDone = state.isGlucoseSourceConfigured,
                onFinishSetup = onFinishSetup,
            )
        } else {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                SugarSectionHeader("On your clock")

                val tiles = listOf(
                    ServiceTileSpec(Icons.Rounded.WaterDrop, "Blood sugar", glucoseTileValue, state.draftBool("glucose_enabled", true), ServiceDestination.BLOOD_SUGAR),
                    ServiceTileSpec(Icons.Rounded.Schedule, "Time", timeTileValue, state.draftBool("time_display_enabled", true), ServiceDestination.TIME),
                    ServiceTileSpec(Icons.Rounded.AutoAwesome, "Pixel Pets", petTileValue, state.draftBool("ambient_enabled", false), ServiceDestination.PIXEL_PETS),
                    ServiceTileSpec(Icons.Rounded.Cloud, "Weather", weatherTileValue, state.draftBool("weather_enabled", false), ServiceDestination.WEATHER),
                    ServiceTileSpec(Icons.Rounded.Timer, "Pomodoro", pomoTileValue, state.draftBool("timer_enabled", false), ServiceDestination.POMODORO),
                    ServiceTileSpec(Icons.Rounded.Flag, "Countdown", countdownTileValue, state.draftBool("countdown_enabled", false), ServiceDestination.COUNTDOWN),
                    ServiceTileSpec(Icons.Rounded.AvTimer, "Stopwatch", stopwatchTileValue, state.draftBool("stopwatch_enabled", false), ServiceDestination.STOPWATCH),
                )

                for (row in tiles.chunked(2)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        for (tile in row) {
                            ServiceTileCard(
                                spec = tile,
                                modifier = Modifier.weight(1f),
                                onClick = { onOpenService(tile.destination) },
                            )
                        }
                        if (row.size == 1) Spacer(modifier = Modifier.weight(1f))
                    }
                }
            }
        }
    }

    if (showingConnectionDetails) {
        val status = state.connectionStatus
        val (icon, tint) = when (status.level) {
            ConnectionStatus.Level.CONNECTED -> Icons.Rounded.CheckCircle to palette.accent
            ConnectionStatus.Level.CONNECTING -> Icons.Rounded.Pending to palette.amberText
            ConnectionStatus.Level.FAILED -> Icons.Rounded.Error to palette.dangerRed
            ConnectionStatus.Level.IDLE -> Icons.Rounded.RadioButtonUnchecked to palette.secondary
        }
        AlertDialog(
            onDismissRequest = { showingConnectionDetails = false },
            containerColor = palette.card,
            title = {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Icon(icon, contentDescription = null, tint = tint, modifier = Modifier.size(22.dp))
                    Text(status.title, fontWeight = FontWeight.Bold, color = palette.text)
                }
            },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    status.link?.let { link ->
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            Icon(
                                imageVector = if (link.startsWith("Wi-Fi")) Icons.Rounded.Wifi else Icons.Rounded.Bluetooth,
                                contentDescription = null,
                                tint = palette.accent,
                                modifier = Modifier.size(18.dp),
                            )
                            Text(link, color = palette.text, fontSize = 15.sp)
                        }
                    }
                    if (status.detail.isNotEmpty()) {
                        Text(status.detail, color = palette.secondary, fontSize = 14.sp)
                    }
                    if (state.supportsIdentify && state.canSend) {
                        Row(
                            modifier = Modifier
                                .clip(CircleShape)
                                .background(palette.accentTint)
                                .clickable { scope.launch { coordinator.identifyClock() } }
                                .padding(horizontal = 14.dp, vertical = 8.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            Icon(Icons.Rounded.AutoAwesome, contentDescription = null, tint = palette.accent, modifier = Modifier.size(16.dp))
                            Text("Blink clock to identify", color = palette.accent, fontWeight = FontWeight.SemiBold, fontSize = 14.sp)
                        }
                    }
                }
            },
            confirmButton = {
                if (status.level == ConnectionStatus.Level.FAILED || status.level == ConnectionStatus.Level.IDLE) {
                    TextButton(
                        onClick = {
                            showingConnectionDetails = false
                            scope.launch { coordinator.retrySelected() }
                        }
                    ) {
                        Text("Retry connection", color = palette.accent, fontWeight = FontWeight.SemiBold)
                    }
                } else {
                    TextButton(onClick = { showingConnectionDetails = false }) {
                        Text("Done", color = palette.accent, fontWeight = FontWeight.SemiBold)
                    }
                }
            },
        )
    }
}

private data class ServiceTileSpec(
    val icon: ImageVector,
    val title: String,
    val value: String,
    val on: Boolean,
    val destination: ServiceDestination,
)

@Composable
private fun ServiceTileCard(
    spec: ServiceTileSpec,
    modifier: Modifier = Modifier,
    onClick: () -> Unit,
) {
    val palette = SugarTheme.colors
    Row(
        modifier = modifier
            .heightIn(min = 68.dp)
            .clip(RoundedCornerShape(18.dp))
            .background(palette.surface)
            .clickable(onClick = onClick)
            .padding(12.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(11.dp),
    ) {
        Box(
            modifier = Modifier
                .size(40.dp)
                .clip(RoundedCornerShape(12.dp))
                .background(palette.card),
            contentAlignment = Alignment.Center,
        ) {
            Icon(
                imageVector = spec.icon,
                contentDescription = null,
                tint = if (spec.on) palette.accent else palette.secondary.copy(alpha = 0.65f),
                modifier = Modifier.size(20.dp),
            )
        }
        Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(
                text = spec.title,
                fontSize = 15.sp,
                fontWeight = FontWeight.SemiBold,
                color = if (spec.on) palette.text else palette.secondary,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            Text(
                text = spec.value,
                fontSize = 13.sp,
                color = palette.secondary,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}

@Composable
private fun SetupChecklistCard(
    wifiDone: Boolean,
    sourceDone: Boolean,
    onFinishSetup: () -> Unit,
) {
    val palette = SugarTheme.colors
    val stepsRemaining = (if (wifiDone) 0 else 1) + (if (sourceDone) 0 else 1)
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(22.dp))
            .background(palette.accentTint)
            .padding(18.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Text(
            text = if (stepsRemaining == 1) "One step left" else "Two steps left",
            fontSize = 20.sp,
            fontWeight = FontWeight.Bold,
            color = palette.text,
        )
        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            SetupStepRow("Paired with this phone", done = true)
            SetupStepRow("Connect to Wi-Fi", done = wifiDone)
            SetupStepRow("Choose where readings come from", done = sourceDone)
        }
        SugarButton(text = "Finish setup", onClick = onFinishSetup)
    }
}

@Composable
private fun SetupStepRow(title: String, done: Boolean) {
    val palette = SugarTheme.colors
    Row(
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Box(
            modifier = Modifier
                .size(24.dp)
                .clip(CircleShape)
                .background(if (done) palette.accent else Color.Transparent)
                .border(2.dp, if (done) palette.accent else palette.border, CircleShape),
            contentAlignment = Alignment.Center,
        ) {
            if (done) {
                Icon(Icons.Rounded.Check, contentDescription = null, tint = Color.White, modifier = Modifier.size(14.dp))
            }
        }
        Text(
            text = title,
            fontSize = 16.sp,
            fontWeight = FontWeight.Medium,
            color = if (done) palette.text else palette.secondary,
        )
    }
}

internal fun relativeTimeLabel(timestampMs: Long): String {
    val diffSec = maxOf(0L, (System.currentTimeMillis() - timestampMs) / 1000L)
    return when {
        diffSec < 60 -> "just now"
        diffSec < 3600 -> "${diffSec / 60}m ago"
        diffSec < 86400 -> "${diffSec / 3600}h ago"
        else -> "${diffSec / 86400}d ago"
    }
}
