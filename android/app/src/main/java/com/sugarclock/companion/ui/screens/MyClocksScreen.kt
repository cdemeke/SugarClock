package com.sugarclock.companion.ui.screens

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.HelpOutline
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material.icons.automirrored.rounded.MenuBook
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Bluetooth
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.Power
import androidx.compose.material.icons.rounded.PrivacyTip
import androidx.compose.material.icons.rounded.QuestionMark
import androidx.compose.material.icons.rounded.WaterDrop
import androidx.compose.material.icons.rounded.Wifi
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.sugarclock.companion.BuildConfig
import com.sugarclock.companion.core.ClockCoordinator
import com.sugarclock.companion.core.ClockState
import com.sugarclock.companion.core.CompanionSpec
import com.sugarclock.companion.core.ConnectionStatus
import com.sugarclock.companion.core.SavedClock
import com.sugarclock.companion.core.asDoubleOrNull
import com.sugarclock.companion.core.asIntOrNull
import com.sugarclock.companion.ui.components.HardwareButtonsDiagram
import com.sugarclock.companion.ui.components.HeroStyle
import com.sugarclock.companion.ui.components.HeroTone
import com.sugarclock.companion.ui.components.LedTone
import com.sugarclock.companion.ui.components.NumberedStepRow
import com.sugarclock.companion.ui.components.PixelMatrixPreview
import com.sugarclock.companion.ui.components.SugarButton
import com.sugarclock.companion.ui.components.SugarButtonVariant
import com.sugarclock.companion.ui.components.SugarDivider
import com.sugarclock.companion.ui.components.SugarGroup
import com.sugarclock.companion.ui.components.SugarHeroBadge
import com.sugarclock.companion.ui.components.SugarHeroIconButton
import com.sugarclock.companion.ui.components.SugarHeroShell
import com.sugarclock.companion.ui.components.SugarListRow
import com.sugarclock.companion.ui.components.SugarTheme
import kotlinx.coroutines.delay
import java.util.Locale

private data class MiniClockInfo(
    val text: String,
    val dim: Boolean,
    val statusText: String,
    val dotColor: Color,
)

@OptIn(ExperimentalFoundationApi::class)
@Composable
fun MyClocksScreen(
    coordinator: ClockCoordinator,
    state: ClockState,
    onOpenClock: (SavedClock) -> Unit,
    onAddClock: () -> Unit,
    onOpenHelp: () -> Unit,
    previewMode: Boolean = false,
) {
    val palette = SugarTheme.colors
    var clockPendingRemove by remember { mutableStateOf<SavedClock?>(null) }

    LaunchedEffect(previewMode) {
        if (previewMode) return@LaunchedEffect
        while (true) {
            coordinator.refreshAvailability()
            delay(15_000L)
        }
    }

    val hasFreshLiveReading = remember(state.sessionReady, state.status, state.settings) {
        val g = state.status["glucose"].asIntOrNull()
        if (!state.sessionReady || state.status["data_received"] == false || g == null || g <= 0) {
            false
        } else if (state.status["display_state"] == "STALE") {
            false
        } else {
            val staleTimeoutMs = (state.settings["stale_timeout_min"].asIntOrNull() ?: 20) * 60_000.0
            val ageMs = state.status["data_age_ms"].asDoubleOrNull()
            ageMs == null || ageMs <= staleTimeoutMs
        }
    }

    val heroReadingText = remember(hasFreshLiveReading, state.status, state.settings) {
        val g = state.status["glucose"].asIntOrNull()
        if (hasFreshLiveReading && g != null) {
            val useMMOL = state.settings["use_mmol"] == true
            if (useMMOL) String.format(Locale.US, "%.1f >", g / 18.0) else "$g >"
        } else {
            "HI!"
        }
    }

    fun miniClockInfo(clock: SavedClock): MiniClockInfo {
        val isSelected = clock.id == state.selected?.id
        val listStatus = state.listStatus(clock)
        if (isSelected && state.needsSetup) {
            return MiniClockInfo("HI!", true, "Finish setup", palette.amberText)
        }
        val g = state.status["glucose"].asIntOrNull()
        if (isSelected && g != null && g > 0 && state.status["data_received"] != false) {
            val useMMOL = state.settings["use_mmol"] == true
            val v = if (useMMOL) String.format(Locale.US, "%.1f", g / 18.0) else "$g"
            val unit = if (useMMOL) "mmol/L" else "mg/dL"
            if (hasFreshLiveReading) {
                return MiniClockInfo("$v >", false, "Live · $v $unit", palette.accent)
            }
            if (state.sessionReady) {
                return MiniClockInfo(v, true, "Old reading · $v $unit", palette.amberText)
            }
            val offlineLabel = listStatus?.second ?: "Not connected"
            return MiniClockInfo(v, true, "$offlineLabel · Last $v $unit", palette.secondary)
        }
        if (listStatus != null) {
            val color = when (listStatus.first) {
                ConnectionStatus.Level.CONNECTED -> palette.accent
                ConnectionStatus.Level.CONNECTING -> palette.amberText
                ConnectionStatus.Level.FAILED, ConnectionStatus.Level.IDLE -> palette.secondary
            }
            val led = if (listStatus.first == ConnectionStatus.Level.CONNECTED) "---" else "HI!"
            return MiniClockInfo(led, listStatus.first != ConnectionStatus.Level.CONNECTED, listStatus.second, color)
        }
        return MiniClockInfo("HI!", true, "Tap to open", palette.secondary)
    }

    SugarHeroShell(
        hero = HeroStyle.COMPACT,
        tone = HeroTone.GREEN,
        showBack = false,
        heroArt = {
            PixelMatrixPreview(
                text = heroReadingText,
                tone = LedTone.ON,
                modifier = Modifier.width(222.dp),
                elevatedShadow = true,
            )
        },
        topRight = {
            SugarHeroIconButton(
                icon = Icons.Rounded.QuestionMark,
                contentDescription = "Help",
                onClick = onOpenHelp,
            )
        },
        actions = {
            SugarButton(
                text = "Add a clock",
                variant = SugarButtonVariant.SECONDARY,
                leadingIcon = Icons.Rounded.Add,
                enabled = state.canChooseAnotherClock,
                onClick = onAddClock,
            )
        },
    ) {
        Text(
            text = "My clocks",
            fontSize = 28.sp,
            fontWeight = FontWeight.ExtraBold,
            color = palette.text,
            textAlign = TextAlign.Center,
            modifier = Modifier.fillMaxWidth().semantics { heading() },
        )

        Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
            for (clock in state.clocks) {
                val info = miniClockInfo(clock)
                val isLoading = clock.id == state.selected?.id &&
                    (state.syncingSettings || (state.updatingClock && !state.sessionReady))
                val disabled = !state.canChooseAnotherClock && state.selected?.peripheral != clock.peripheral

                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(22.dp))
                        .background(palette.surface)
                        .alpha(if (disabled) 0.55f else 1f)
                        .combinedClickable(
                            enabled = !disabled,
                            onClick = { onOpenClock(clock) },
                            onLongClick = { if (state.canChooseAnotherClock) clockPendingRemove = clock },
                        )
                        .padding(start = 12.dp, end = 16.dp, top = 12.dp, bottom = 12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(14.dp),
                ) {
                    PixelMatrixPreview(
                        text = info.text,
                        tone = LedTone.ON,
                        dim = info.dim,
                        cornerRadius = 11.dp,
                        modifier = Modifier.width(114.dp),
                    )

                    Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Text(
                            text = clock.nickname,
                            fontSize = 18.sp,
                            fontWeight = FontWeight.SemiBold,
                            color = palette.text,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            if (isLoading) {
                                CircularProgressIndicator(
                                    modifier = Modifier.size(12.dp),
                                    strokeWidth = 2.dp,
                                    color = palette.accent,
                                )
                            } else {
                                Box(
                                    modifier = Modifier.size(8.dp).clip(CircleShape).background(info.dotColor)
                                )
                            }
                            Text(
                                text = info.statusText,
                                fontSize = 13.5.sp,
                                fontWeight = FontWeight.Medium,
                                color = info.dotColor,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }
                    }

                    Icon(
                        imageVector = Icons.AutoMirrored.Rounded.KeyboardArrowRight,
                        contentDescription = null,
                        tint = palette.secondary.copy(alpha = 0.6f),
                        modifier = Modifier.size(20.dp),
                    )
                }
            }

            if (state.reconnecting && !state.updatingClock) {
                SugarButton(
                    text = "Stop syncing",
                    variant = SugarButtonVariant.SECONDARY,
                    onClick = { coordinator.cancelConnection() },
                )
            }
        }
    }

    clockPendingRemove?.let { target ->
        AlertDialog(
            onDismissRequest = { clockPendingRemove = null },
            containerColor = palette.card,
            title = { Text("Remove ${target.nickname}?", color = palette.text, fontWeight = FontWeight.Bold) },
            text = {
                Text(
                    "Your clock’s Wi-Fi and blood sugar settings stay on the clock. You can add it again anytime.",
                    color = palette.secondary,
                )
            },
            confirmButton = {
                TextButton(
                    onClick = {
                        coordinator.remove(target)
                        clockPendingRemove = null
                    }
                ) {
                    Text("Remove", color = palette.dangerRed, fontWeight = FontWeight.SemiBold)
                }
            },
            dismissButton = {
                TextButton(onClick = { clockPendingRemove = null }) {
                    Text("Cancel", color = palette.secondary)
                }
            },
        )
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TroubleshootingScreen(onBack: () -> Unit) {
    val palette = SugarTheme.colors
    val context = LocalContext.current
    val topics = remember { CompanionSpec.helpTopics("Android phone") }
    var activeTopic by remember { mutableStateOf<CompanionSpec.HelpTopicSpec?>(null) }

    fun topicIcon(icon: String): ImageVector = when (icon) {
        "powerplug" -> Icons.Rounded.Power
        "drop" -> Icons.Rounded.WaterDrop
        "wifi" -> Icons.Rounded.Wifi
        "bluetooth" -> Icons.Rounded.Bluetooth
        "edit" -> Icons.Rounded.Edit
        "book" -> Icons.AutoMirrored.Rounded.MenuBook
        else -> Icons.AutoMirrored.Rounded.HelpOutline
    }

    SugarHeroShell(
        hero = HeroStyle.COMPACT,
        tone = HeroTone.GREEN,
        showBack = true,
        onBack = onBack,
        heroArt = {
            SugarHeroBadge(icon = Icons.Rounded.QuestionMark, color = palette.accent)
        },
        actions = {
            SugarButton(
                text = "Visit SugarClock.com",
                variant = SugarButtonVariant.TERTIARY,
                onClick = {
                    runCatching {
                        context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("https://sugarclock.com")))
                    }
                },
            )
        },
    ) {
        Text(
            text = "How can we help?",
            fontSize = 28.sp,
            fontWeight = FontWeight.ExtraBold,
            color = palette.text,
            textAlign = TextAlign.Center,
            modifier = Modifier.fillMaxWidth().semantics { heading() },
        )

        SugarGroup {
            topics.forEachIndexed { idx, topic ->
                SugarListRow(
                    icon = topicIcon(topic.icon),
                    title = topic.title,
                    showChevron = true,
                    onClick = { activeTopic = topic },
                )
                if (idx < topics.lastIndex) SugarDivider(inset = 60.dp)
            }
        }

        SugarGroup {
            SugarListRow(
                icon = Icons.Rounded.PrivacyTip,
                title = "Privacy Policy",
                subtitle = "sugarclock.com/privacy",
                showChevron = true,
                onClick = {
                    runCatching {
                        context.startActivity(
                            Intent(Intent.ACTION_VIEW, Uri.parse("https://sugarclock.com/privacy/"))
                        )
                    }
                },
            )
        }

        Column(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(18.dp))
                .background(palette.surface)
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Icon(
                    imageVector = Icons.Rounded.Info,
                    contentDescription = null,
                    tint = palette.secondary,
                    modifier = Modifier.size(18.dp),
                )
                Text(
                    text = "Important Medical Notice",
                    fontSize = 14.sp,
                    fontWeight = FontWeight.Bold,
                    color = palette.text,
                )
            }
            Text(
                text = "SugarClock configures a companion display only and is for informational purposes. It does not measure glucose, diagnose or treat any condition, calculate insulin doses, or replace your primary glucose monitoring device or its alarms. Always consult a qualified healthcare professional for medical advice, diagnoses, and treatment decisions.",
                fontSize = 13.sp,
                lineHeight = 18.sp,
                color = palette.secondary,
            )
        }

        Text(
            text = "SugarClock ${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE})",
            fontSize = 12.sp,
            color = palette.secondary,
            textAlign = TextAlign.Center,
            modifier = Modifier.fillMaxWidth(),
        )
    }

    activeTopic?.let { topic ->
        val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
        ModalBottomSheet(
            onDismissRequest = { activeTopic = null },
            sheetState = sheetState,
            containerColor = palette.background,
            shape = RoundedCornerShape(topStart = 30.dp, topEnd = 30.dp),
        ) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState())
                    .navigationBarsPadding()
                    .padding(horizontal = 24.dp)
                    .padding(bottom = 28.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(16.dp),
            ) {
                Column(
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    Text(topic.title, fontSize = 24.sp, fontWeight = FontWeight.ExtraBold, color = palette.text, textAlign = TextAlign.Center)
                    Text(topic.subtitle, fontSize = 16.sp, color = palette.secondary, textAlign = TextAlign.Center)
                }

                if (topic.showHardwareButtons) {
                    HardwareButtonsDiagram()
                }

                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    topic.steps.forEachIndexed { i, step ->
                        NumberedStepRow(number = i + 1, text = step)
                    }
                }

                Spacer(Modifier.size(2.dp))
                SugarButton(text = "Got it", onClick = { activeTopic = null })
            }
        }
    }
}
