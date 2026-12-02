package com.sugarclock.companion.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Error
import androidx.compose.material.icons.rounded.Info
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
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.sugarclock.companion.core.ClockCoordinator
import com.sugarclock.companion.core.ClockState
import com.sugarclock.companion.core.FriendlyLabels
import com.sugarclock.companion.core.PixelPetArtwork
import com.sugarclock.companion.core.SavePhase
import com.sugarclock.companion.core.SettingsDraft
import com.sugarclock.companion.core.SettingsFeedback
import com.sugarclock.companion.core.SettingsUpdatePhase
import com.sugarclock.companion.core.asIntOrNull
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.util.Locale

@Composable
fun ClockSettingsDockBar(
    coordinator: ClockCoordinator,
    state: ClockState,
    openReviewInitially: Boolean = false,
) {
    var reviewing by remember(openReviewInitially) { mutableStateOf(openReviewInitially) }
    val selected = state.selected ?: return
    val receipt = state.saveReceipts[selected.id]
    val needsAttention = state.draftStorageMessage.isNotEmpty() ||
        receipt?.phase is SavePhase.Unconfirmed ||
        receipt?.phase is SavePhase.Failed
    val visible = state.pendingChangeCount > 0 ||
        state.settingsUpdatePhase != SettingsUpdatePhase.IDLE ||
        needsAttention

    if (visible) {
        Box(
            modifier = Modifier
                .widthIn(max = 720.dp)
                .fillMaxWidth()
                .padding(horizontal = 16.dp, vertical = 10.dp),
        ) {
            PendingSettingsBar(
                coordinator = coordinator,
                state = state,
                onReview = { reviewing = true },
            )
        }
    }

    if (reviewing) {
        PendingSettingsReviewSheet(
            coordinator = coordinator,
            state = state,
            onDismiss = { reviewing = false },
        )
    }
}

@Composable
private fun PendingSettingsBar(
    coordinator: ClockCoordinator,
    state: ClockState,
    onReview: () -> Unit,
) {
    val palette = SugarTheme.colors
    val scope = rememberCoroutineScope()
    val labelText = when (state.settingsUpdatePhase) {
        SettingsUpdatePhase.WAITING -> "Connecting to clock…"
        SettingsUpdatePhase.SENDING -> "Sending to clock…"
        SettingsUpdatePhase.IDLE -> when (val n = state.pendingChangeCount) {
            0 -> "Update needs attention"
            1 -> "1 change waiting"
            else -> "$n changes waiting"
        }
    }
    val sendTitle = when (state.settingsUpdatePhase) {
        SettingsUpdatePhase.WAITING, SettingsUpdatePhase.SENDING -> "Sending"
        SettingsUpdatePhase.IDLE -> if (state.pendingChangeCount > 0) "Send" else "Review"
    }
    val sendDisabled = state.settingsUpdatePhase != SettingsUpdatePhase.IDLE ||
        (state.pendingChangeCount > 0 && !state.canRequestSettingsUpdate)

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .shadow(16.dp, RoundedCornerShape(22.dp))
            .clip(RoundedCornerShape(22.dp))
            .background(palette.dockBackground)
            .padding(start = 14.dp, end = 14.dp, top = 12.dp, bottom = 14.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(
            text = labelText,
            fontSize = 14.sp,
            fontWeight = FontWeight.SemiBold,
            color = Color.White.copy(alpha = 0.92f),
            textAlign = TextAlign.Center,
            maxLines = 2,
        )

        if (state.pendingChangeCount == 0 && state.settingsUpdatePhase == SettingsUpdatePhase.IDLE) {
            DockSendButton(
                title = sendTitle,
                spinning = false,
                enabled = !sendDisabled,
                onClick = onReview,
                modifier = Modifier.fillMaxWidth(),
            )
        } else {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Box(
                    modifier = Modifier
                        .weight(1f)
                        .height(46.dp)
                        .clip(RoundedCornerShape(14.dp))
                        .background(Color.White.copy(alpha = 0.14f))
                        .clickable {
                            if (state.settingsUpdatePhase == SettingsUpdatePhase.WAITING) {
                                coordinator.cancelSettingsUpdate()
                            } else {
                                onReview()
                            }
                        },
                    contentAlignment = Alignment.Center,
                ) {
                    Text(
                        text = if (state.settingsUpdatePhase == SettingsUpdatePhase.WAITING) "Cancel" else "Review",
                        fontSize = 15.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = Color.White.copy(alpha = 0.9f),
                    )
                }

                DockSendButton(
                    title = sendTitle,
                    spinning = state.settingsUpdatePhase != SettingsUpdatePhase.IDLE,
                    enabled = !sendDisabled,
                    onClick = {
                        if (state.pendingChangeCount == 0) onReview()
                        else scope.launch { coordinator.updateSettings() }
                    },
                    modifier = Modifier.weight(1f),
                )
            }
        }
    }
}

@Composable
private fun DockSendButton(
    title: String,
    spinning: Boolean,
    enabled: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val palette = SugarTheme.colors
    Row(
        modifier = modifier
            .height(46.dp)
            .clip(RoundedCornerShape(14.dp))
            .background(palette.ledMint)
            .alpha(if (enabled) 1f else 0.55f)
            .clickable(enabled = enabled, onClick = onClick),
        horizontalArrangement = Arrangement.Center,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (spinning) {
            CircularProgressIndicator(
                modifier = Modifier.size(16.dp),
                strokeWidth = 2.dp,
                color = palette.dockBackground,
            )
            Spacer(Modifier.width(6.dp))
        }
        Text(
            text = title,
            fontSize = 16.sp,
            fontWeight = FontWeight.Bold,
            color = palette.dockBackground,
        )
    }
}

@Composable
fun OperationFeedbackBanner(
    coordinator: ClockCoordinator,
    state: ClockState,
    showsSettingsFeedback: Boolean = false,
) {
    val palette = SugarTheme.colors
    val scope = rememberCoroutineScope()

    if (showsSettingsFeedback) {
        PendingSettingsFeedbackBanner(coordinator = coordinator, state = state, includesConnection = true)
        return
    }

    val showConnection = (state.selected != null || state.reconnecting) &&
        (!state.sessionReady || state.syncingSettings || state.updatingClock)
    val showBusy = state.busy && !state.reconnecting && !state.checkingConnection &&
        !state.scanningWiFi && state.settingsUpdatePhase == SettingsUpdatePhase.IDLE &&
        state.operationTitle != "Saving…"
    val showMessage = state.message.isNotEmpty()

    if (showConnection || showBusy || showMessage) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(14.dp))
                .background(palette.surface)
                .padding(horizontal = 14.dp, vertical = 10.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            if (showConnection) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    if (state.syncingSettings || (state.updatingClock && !state.sessionReady) || state.reconnecting) {
                        CircularProgressIndicator(
                            modifier = Modifier.size(16.dp),
                            strokeWidth = 2.dp,
                            color = palette.accent,
                        )
                    } else {
                        Icon(
                            imageVector = if (state.sessionReady) Icons.Rounded.CheckCircle else Icons.Rounded.Error,
                            contentDescription = null,
                            tint = if (state.sessionReady) palette.accent else palette.amberText,
                            modifier = Modifier.size(18.dp),
                        )
                    }
                    Text(
                        text = state.connectionSummary,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Medium,
                        color = palette.secondary,
                        modifier = Modifier.weight(1f),
                    )
                    if (!state.sessionReady && !state.reconnecting && !state.updatingClock) {
                        Text(
                            text = "Retry",
                            fontSize = 13.sp,
                            fontWeight = FontWeight.SemiBold,
                            color = palette.accent,
                            modifier = Modifier.clickable { scope.launch { coordinator.retrySelected() } }.padding(4.dp),
                        )
                    }
                }
            }
            if (showBusy) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(16.dp),
                        strokeWidth = 2.dp,
                        color = palette.accent,
                    )
                    Text(
                        text = state.operationTitle,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Medium,
                        color = palette.secondary,
                    )
                }
            }
            if (showMessage) {
                Text(text = state.message, fontSize = 13.sp, color = palette.secondary)
            }
        }
    }
}

@Composable
fun PendingSettingsFeedbackBanner(
    coordinator: ClockCoordinator,
    state: ClockState,
    includesConnection: Boolean = false,
) {
    val palette = SugarTheme.colors
    val scope = rememberCoroutineScope()
    var showingDetails by remember { mutableStateOf(false) }
    var nowMs by remember { mutableLongStateOf(System.currentTimeMillis()) }
    val receipt = state.selected?.let { state.saveReceipts[it.id]?.phase }

    LaunchedEffect(receipt) {
        nowMs = System.currentTimeMillis()
        if (receipt is SavePhase.Saved) {
            val remaining = (receipt.timestampMs + SettingsFeedback.SUCCESS_DURATION_MS) - System.currentTimeMillis()
            if (remaining > 0) {
                delay(remaining)
                nowMs = System.currentTimeMillis()
            }
        }
    }

    val feedback = SettingsFeedback.resolve(
        phase = receipt,
        nowMs = nowMs,
        storage = state.draftStorageMessage,
        update = if (state.settingsUpdatePhase == SettingsUpdatePhase.IDLE) state.settingsUpdateMessage else "",
        message = if (includesConnection) state.message else "",
        updating = state.settingsUpdatePhase != SettingsUpdatePhase.IDLE,
        loaded = state.hasLoadedSettings,
        ready = state.sessionReady,
        syncing = state.syncingSettings,
        includesConnection = includesConnection,
    ) ?: return

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(14.dp))
            .background(if (feedback.attention) palette.warningTint else palette.accentTint)
            .clickable { showingDetails = true }
            .padding(horizontal = 14.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(9.dp),
    ) {
        Icon(
            imageVector = if (feedback.attention) Icons.Rounded.Error else Icons.Rounded.CheckCircle,
            contentDescription = null,
            tint = if (feedback.attention) palette.amberText else palette.accent,
            modifier = Modifier.size(18.dp),
        )
        Text(
            text = feedback.title,
            fontSize = 13.5.sp,
            fontWeight = FontWeight.SemiBold,
            color = palette.text,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.weight(1f),
        )
        Icon(
            imageVector = Icons.Rounded.Info,
            contentDescription = "Details",
            tint = palette.secondary,
            modifier = Modifier.size(16.dp),
        )
    }

    if (showingDetails) {
        AlertDialog(
            onDismissRequest = { showingDetails = false },
            containerColor = palette.card,
            titleContentColor = palette.text,
            textContentColor = palette.secondary,
            title = { Text(feedback.title, fontWeight = FontWeight.Bold) },
            text = { Text(feedback.detail) },
            confirmButton = {
                TextButton(onClick = { showingDetails = false }) {
                    Text("OK", color = palette.accent, fontWeight = FontWeight.SemiBold)
                }
            },
            dismissButton = if (includesConnection && !state.sessionReady && !state.reconnecting && !state.updatingClock) {
                {
                    TextButton(
                        onClick = {
                            showingDetails = false
                            scope.launch { coordinator.retrySelected() }
                        }
                    ) {
                        Text("Retry connection", color = palette.accent)
                    }
                }
            } else null,
        )
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun PendingSettingsReviewSheet(
    coordinator: ClockCoordinator,
    state: ClockState,
    onDismiss: () -> Unit,
) {
    val palette = SugarTheme.colors
    val scope = rememberCoroutineScope()
    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    val keys = state.settingsDraft.changed.sorted()
    val headlineText = when (val n = keys.size) {
        0 -> "No changes waiting"
        1 -> "1 change waiting"
        else -> "$n changes waiting"
    }

    fun friendlyName(key: String): String = when (key) {
        "ambient_character", "ambient_creature" -> "Pixel Pet"
        "use_24h" -> "Clock style"
        else -> FriendlyLabels.label(key)
    }

    fun isSecret(key: String): Boolean =
        state.settingsDraft.secrets.containsKey(key) ||
            state.fields.firstOrNull { it["key"] == key }?.get("type") == "secret"

    fun displayValue(value: Any?, key: String): String {
        val raw = value?.toString() ?: return "—"
        if (key == "ambient_creature" || key == "ambient_character") {
            raw.toIntOrNull()?.let { id -> PixelPetArtwork.fromId(id)?.displayName?.let { return it } }
        }
        if (key == "brightness") {
            raw.toIntOrNull()?.let { return FriendlyLabels.formatBrightnessPct(it) }
        }
        if (key == "data_source") {
            raw.toIntOrNull()?.let { id ->
                return mapOf(0 to "Nightscout", 1 to "Dexcom", 2 to "Demo", 3 to "FreeStyle Libre")[id] ?: raw
            }
        }
        if (key == "alert_mode") {
            raw.toIntOrNull()?.let { id ->
                return mapOf(0 to "Low & High", 1 to "Low only", 2 to "High only")[id] ?: raw
            }
        }
        if (SettingsDraft.isThreshold(key)) {
            raw.toIntOrNull()?.let { n ->
                return if (state.settingsDraft.mmol(key)) {
                    String.format(Locale.US, "%.1f mmol/L", n / 18.0)
                } else "$n mg/dL"
            }
        }
        return raw
    }

    fun clockValue(key: String): String {
        if (isSecret(key)) return if (state.settings["${key}_configured"] == true) "Saved" else "Not set"
        val v = state.settings[key] ?: return "—"
        if (key == "use_24h") return if (v == true) "24-hour" else "12-hour"
        if (state.fields.firstOrNull { it["key"] == key }?.get("type") == "bool") {
            return if (v == true) "On" else "Off"
        }
        return displayValue(v, key)
    }

    fun draftValue(key: String): String {
        if (isSecret(key)) return if (state.settingsDraft.secrets[key] == 2) "Remove" else "Replace"
        if (key == "use_24h") {
            state.settingsDraft.booleans[key]?.let { return if (it) "24-hour" else "12-hour" }
        }
        state.settingsDraft.booleans[key]?.let { return if (it) "On" else "Off" }
        val text = state.settingsDraft.text[key] ?: ""
        if (SettingsDraft.isThreshold(key)) {
            return text + if (state.settingsDraft.mmol(key)) " mmol/L" else " mg/dL"
        }
        return displayValue(text, key)
    }

    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = sheetState,
        containerColor = palette.background,
        shape = RoundedCornerShape(topStart = 30.dp, topEnd = 30.dp),
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .navigationBarsPadding()
                .padding(horizontal = 24.dp)
                .padding(bottom = 20.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            Column(
                modifier = Modifier.fillMaxWidth(),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Text(headlineText, fontSize = 24.sp, fontWeight = FontWeight.ExtraBold, color = palette.text)
                Text(
                    "Send them when you’re near the clock.",
                    fontSize = 16.sp,
                    color = palette.secondary,
                    textAlign = TextAlign.Center,
                )
            }

            PendingSettingsFeedbackBanner(coordinator = coordinator, state = state)

            if (keys.isNotEmpty()) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(max = 320.dp)
                        .verticalScroll(rememberScrollState()),
                ) {
                    SugarGroup {
                        keys.forEachIndexed { idx, key ->
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(horizontal = 16.dp, vertical = 12.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(12.dp),
                            ) {
                                Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                                    Text(friendlyName(key), fontSize = 16.5.sp, color = palette.text)
                                    Row(
                                        verticalAlignment = Alignment.CenterVertically,
                                        horizontalArrangement = Arrangement.spacedBy(4.dp),
                                    ) {
                                        Text(clockValue(key), fontSize = 14.5.sp, color = palette.secondary)
                                        Icon(
                                            imageVector = Icons.AutoMirrored.Rounded.KeyboardArrowRight,
                                            contentDescription = "to",
                                            tint = palette.secondary.copy(alpha = 0.65f),
                                            modifier = Modifier.size(16.dp),
                                        )
                                        Text(
                                            draftValue(key),
                                            fontSize = 14.5.sp,
                                            fontWeight = FontWeight.SemiBold,
                                            color = palette.text,
                                        )
                                    }
                                }
                                Box(
                                    modifier = Modifier
                                        .size(32.dp)
                                        .clip(CircleShape)
                                        .background(palette.card)
                                        .clickable(
                                            enabled = state.canEditSettingsDraft &&
                                                state.settingsUpdatePhase == SettingsUpdatePhase.IDLE
                                        ) { coordinator.discardSettingChange(key) },
                                    contentAlignment = Alignment.Center,
                                ) {
                                    Icon(
                                        imageVector = Icons.Rounded.Close,
                                        contentDescription = "Remove ${FriendlyLabels.label(key)} change",
                                        tint = palette.secondary,
                                        modifier = Modifier.size(16.dp),
                                    )
                                }
                            }
                            if (idx < keys.lastIndex) SugarDivider(inset = 16.dp)
                        }
                    }
                }
            }

            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                when (state.settingsUpdatePhase) {
                    SettingsUpdatePhase.WAITING -> {
                        SugarButton(
                            text = "Connecting…",
                            loading = true,
                            onClick = { coordinator.cancelSettingsUpdate() },
                        )
                        SugarButton(
                            text = "Cancel",
                            variant = SugarButtonVariant.TERTIARY,
                            onClick = { coordinator.cancelSettingsUpdate() },
                        )
                    }
                    SettingsUpdatePhase.SENDING -> {
                        SugarButton(text = "Sending", loading = true, enabled = false, onClick = {})
                    }
                    SettingsUpdatePhase.IDLE -> {
                        if (state.pendingChangeCount > 0) {
                            SugarButton(
                                text = "Send to clock",
                                enabled = state.canRequestSettingsUpdate,
                                onClick = {
                                    scope.launch {
                                        coordinator.updateSettings()
                                        if (coordinator.state.value.pendingChangeCount == 0) onDismiss()
                                    }
                                },
                            )
                        }
                        SugarButton(
                            text = "Keep for later",
                            variant = SugarButtonVariant.TERTIARY,
                            onClick = onDismiss,
                        )
                    }
                }
            }
        }
    }
}
