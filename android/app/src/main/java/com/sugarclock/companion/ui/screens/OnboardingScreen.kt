package com.sugarclock.companion.ui.screens

import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.HelpOutline
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowLeft
import androidx.compose.material.icons.automirrored.rounded.VolumeUp
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.ArrowDownward
import androidx.compose.material.icons.rounded.Bed
import androidx.compose.material.icons.rounded.Bluetooth
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.DesktopWindows
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.MonitorHeart
import androidx.compose.material.icons.rounded.NotificationsOff
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Restaurant
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material.icons.rounded.SwapVert
import androidx.compose.material.icons.rounded.VerifiedUser
import androidx.compose.material.icons.rounded.Weekend
import androidx.compose.material.icons.rounded.Wifi
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.listSaver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshots.SnapshotStateList
import androidx.compose.runtime.toMutableStateList
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.draw.scale
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.sugarclock.companion.core.AndroidBluetoothTransport
import com.sugarclock.companion.core.ClockCoordinator
import com.sugarclock.companion.core.ClockLink
import com.sugarclock.companion.core.ClockState
import com.sugarclock.companion.core.ClockTimeZone
import com.sugarclock.companion.core.CompanionSpec
import com.sugarclock.companion.core.LocalClockCandidate
import com.sugarclock.companion.core.LocalClockIdentity
import com.sugarclock.companion.core.NearbyNetwork
import com.sugarclock.companion.core.asIntOrNull
import com.sugarclock.companion.ui.components.HeroStyle
import com.sugarclock.companion.ui.components.HeroTone
import com.sugarclock.companion.ui.components.LedAnimation
import com.sugarclock.companion.ui.components.LedTone
import com.sugarclock.companion.ui.components.NumberedStepRow
import com.sugarclock.companion.ui.components.PixelMatrixPreview
import com.sugarclock.companion.ui.components.SourceBrandMark
import com.sugarclock.companion.ui.components.SugarButton
import com.sugarclock.companion.ui.components.SugarButtonVariant
import com.sugarclock.companion.ui.components.SugarDivider
import com.sugarclock.companion.ui.components.SugarHeroBadge
import com.sugarclock.companion.ui.components.SugarHeroIconButton
import com.sugarclock.companion.ui.components.SugarHeroShell
import com.sugarclock.companion.ui.components.SugarOptionCard
import com.sugarclock.companion.ui.components.SugarPasswordField
import com.sugarclock.companion.ui.components.SugarSwitch
import com.sugarclock.companion.ui.components.SugarTextField
import com.sugarclock.companion.ui.components.SugarTheme
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.util.Locale
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin

enum class OnboardingEntry { WELCOME, PLUG_IN, ALREADY_SET_UP, RESUME_SETUP }

private sealed class SourceSyncStatus {
    data object Idle : SourceSyncStatus()
    data class Syncing(val title: String, val detail: String) : SourceSyncStatus()
    data class Failed(val message: String) : SourceSyncStatus()
}

enum class OnboardingStep {
    WELCOME, PLUG_IN, FOUND_BLUETOOTH, FOUND_WIFI, ENTER_CODE, FAILED_PAIR,
    SAY_HI, ROOM, WIFI, SOURCE, SIGN_IN, ALARMS, DONE,
}

private val OnboardingHistorySaver = listSaver<SnapshotStateList<OnboardingStep>, String>(
    save = { list -> list.map { it.name } },
    restore = { names ->
        names.mapNotNull { runCatching { OnboardingStep.valueOf(it) }.getOrNull() }.toMutableStateList()
    },
)

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun OnboardingScreen(
    coordinator: ClockCoordinator,
    state: ClockState,
    entry: OnboardingEntry = OnboardingEntry.WELCOME,
    embeddedWelcome: Boolean = false,
    previewStep: OnboardingStep? = null,
    previewPlugHelp: Boolean = false,
    onFinished: (String?) -> Unit,
    onCancel: () -> Unit = {},
    onOpenHelp: (() -> Unit)? = null,
) {
    val palette = SugarTheme.colors
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    val bleDevices by coordinator.transport.devicesFlow.collectAsState()
    val blePoweredOn by coordinator.transport.poweredOnFlow.collectAsState()
    val bleStateText by coordinator.transport.stateFlow.collectAsState()

    val isPreview = previewStep != null
    var initializedEntry by rememberSaveable { mutableStateOf(false) }
    var screen by rememberSaveable { mutableStateOf(previewStep ?: OnboardingStep.WELCOME) }
    val history = rememberSaveable(saver = OnboardingHistorySaver) { mutableStateListOf<OnboardingStep>() }
    var showPlugHelp by rememberSaveable { mutableStateOf(previewPlugHelp) }
    var showWiFiPasswordSheet by rememberSaveable { mutableStateOf(false) }
    var showManualIPSheet by rememberSaveable { mutableStateOf(false) }

    // Discovery & pairing (non-secret state survives configuration changes)
    var selectedPeripheralId by rememberSaveable { mutableStateOf<String?>(null) }
    var selectedPeripheralName by rememberSaveable { mutableStateOf("SugarClock") }
    var localCandidates by remember { mutableStateOf<List<LocalClockCandidate>>(emptyList()) }
    var selectedLocalId by rememberSaveable { mutableStateOf<String?>(null) }
    var searchingWiFiClocks by remember { mutableStateOf(false) }
    var manualHost by rememberSaveable { mutableStateOf("") }
    var manualHostError by remember { mutableStateOf("") }
    var checkingManualHost by remember { mutableStateOf(false) }
    var addingExistingClock by remember { mutableStateOf(false) }
    var existingClockAdded by rememberSaveable { mutableStateOf(false) }
    var pairError by rememberSaveable { mutableStateOf("") }
    var pairAttempt by rememberSaveable { mutableIntStateOf(0) }
    var flashToken by remember { mutableIntStateOf(0) }

    // Room / naming
    var selectedRoom by rememberSaveable { mutableStateOf("Bedroom") }
    var customRoom by rememberSaveable { mutableStateOf("") }

    // Wi-Fi (password stays in-memory only, never serialized into saved instance state)
    var wifiNetworks by remember { mutableStateOf<List<NearbyNetwork>>(emptyList()) }
    var selectedSSID by rememberSaveable { mutableStateOf("") }
    var selectedNetworkOpen by rememberSaveable { mutableStateOf(false) }
    var chooseOtherNetwork by rememberSaveable { mutableStateOf(false) }
    var manualSSID by rememberSaveable { mutableStateOf("") }
    var wifiPassword by remember { mutableStateOf("") }
    var wifiIdentity by rememberSaveable { mutableStateOf("") }
    var wifiEnterprise by rememberSaveable { mutableStateOf(false) }
    var joiningWiFi by remember { mutableStateOf(false) }
    var wifiError by rememberSaveable { mutableStateOf("") }

    // Blood sugar (passwords/tokens stay in-memory only, never serialized into saved instance state)
    var selectedSource by rememberSaveable { mutableIntStateOf(1) }
    var dexcomUser by rememberSaveable { mutableStateOf("") }
    var dexcomPass by remember { mutableStateOf("") }
    var dexcomUS by rememberSaveable { mutableStateOf(true) }
    var libreEmail by rememberSaveable { mutableStateOf("") }
    var librePass by remember { mutableStateOf("") }
    var nightscoutURL by rememberSaveable { mutableStateOf("") }
    var nightscoutToken by remember { mutableStateOf("") }
    var connectingSource by remember { mutableStateOf(false) }
    var sourceConnectingLabel by remember { mutableStateOf("Connecting…") }
    var sourceError by rememberSaveable { mutableStateOf("") }
    var sourceSyncStatus by remember { mutableStateOf<SourceSyncStatus>(SourceSyncStatus.Idle) }
    var sourceNeedsSave by remember { mutableStateOf(true) }
    var sourceBackgroundJob by remember { mutableStateOf<Job?>(null) }

    // Alarms
    var selectedAlarm by rememberSaveable { mutableStateOf("both") }
    var savingAlarms by remember { mutableStateOf(false) }
    var alarmError by rememberSaveable { mutableStateOf("") }
    var playingAlarmSound by remember { mutableStateOf(false) }
    var alarmPreviewJob by remember { mutableStateOf<Job?>(null) }
    var toastText by remember { mutableStateOf<String?>(null) }

    val permissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) {
        coordinator.transport.refreshRadioState()
        if (screen == OnboardingStep.FOUND_BLUETOOTH && coordinator.transport.isPoweredOn) {
            coordinator.transport.scan()
        }
    }

    fun showToast(msg: String) {
        toastText = msg
        scope.launch {
            delay(2_400)
            if (toastText == msg) toastText = null
        }
    }

    fun stopAlarmPreview() {
        alarmPreviewJob?.cancel(); alarmPreviewJob = null
        if (playingAlarmSound) {
            playingAlarmSound = false
            scope.launch { coordinator.stopAlarmSound() }
        }
    }

    fun stopBackgroundSourceSync() {
        sourceBackgroundJob?.cancel()
        sourceBackgroundJob = null
    }

    fun markSourceCredentialsEdited() {
        if (connectingSource) return
        sourceNeedsSave = true
        stopBackgroundSourceSync()
        if (sourceSyncStatus != SourceSyncStatus.Idle) sourceSyncStatus = SourceSyncStatus.Idle
    }

    fun go(next: OnboardingStep, push: Boolean = true) {
        if (next != OnboardingStep.SIGN_IN) stopBackgroundSourceSync()
        if (push && next != screen) history.add(screen)
        screen = next
    }

    fun goBack() {
        stopAlarmPreview()
        stopBackgroundSourceSync()
        if (history.isNotEmpty()) {
            screen = history.removeAt(history.lastIndex)
        } else if (embeddedWelcome) {
            screen = OnboardingStep.WELCOME
        } else {
            onCancel()
        }
    }

    fun preloadFromClock() {
        val s = coordinator.state.value
        dexcomUser = (s.settings["dexcom_username"] as? String) ?: ""
        dexcomUS = s.settings["dexcom_us"] != false
        (s.settings["wifi_ssid"] as? String)?.takeIf { it.isNotEmpty() }?.let { selectedSSID = it }
        s.settings["data_source"].asIntOrNull()?.let { selectedSource = it }
        val alertOn = s.settings["alert_enabled"] != false
        val mode = s.settings["alert_mode"].asIntOrNull() ?: 0
        selectedAlarm = if (!alertOn) "none" else if (mode == 1) "low" else "both"
    }

    fun selectFirstNetworkIfNeeded(sorted: List<NearbyNetwork>) {
        if (chooseOtherNetwork) return
        if (selectedSSID.isEmpty() || sorted.none { it.ssid == selectedSSID }) {
            sorted.firstOrNull()?.let { first ->
                selectedSSID = first.ssid
                selectedNetworkOpen = first.open
                wifiEnterprise = first.enterprise
            }
        }
    }

    suspend fun loadWiFiNetworks() {
        wifiError = ""
        val cachedRaw = coordinator.loadCachedWiFiNetworks()
        val cachedSorted = NearbyNetwork.sorted(cachedRaw)
        if (cachedSorted.isNotEmpty()) {
            wifiNetworks = cachedSorted
            selectFirstNetworkIfNeeded(cachedSorted)
        }
        repeat(2) { attempt ->
            if (coordinator.scanWiFi()) {
                val merged = ClockCoordinator.mergeWiFiNetworks(coordinator.state.value.networks, cachedRaw)
                val sorted = NearbyNetwork.sorted(merged)
                wifiNetworks = sorted
                selectFirstNetworkIfNeeded(sorted)
                if (sorted.isNotEmpty() || attempt == 1) return
            } else {
                return
            }
        }
    }

    suspend fun searchLocalClocks() {
        val net = coordinator.localNetwork ?: return
        searchingWiFiClocks = true
        val found = net.discover()
        coordinator.rememberLocalHosts(found)
        val unadded = found.filter { c -> coordinator.state.value.clocks.none { it.id == c.identity } }
        localCandidates = unadded.ifEmpty { found }
        if (selectedLocalId == null || localCandidates.none { it.identity == selectedLocalId }) {
            selectedLocalId = localCandidates.firstOrNull()?.identity
        }
        searchingWiFiClocks = false
    }

    fun findWiFiClocks() {
        go(OnboardingStep.FOUND_WIFI)
        scope.launch { searchLocalClocks() }
    }

    fun startBluetoothDiscovery() {
        go(OnboardingStep.FOUND_BLUETOOTH)
        scope.launch {
            // A health check can delay switching clocks, but discovery can still run.
            coordinator.prepareToAddClock()
            if (screen != OnboardingStep.FOUND_BLUETOOTH) return@launch
            val bluetooth = coordinator.transport
            bluetooth.refreshRadioState()
            if (bluetooth.needsPermissions) {
                permissionLauncher.launch(AndroidBluetoothTransport.requiredPermissions())
            } else {
                bluetooth.scan()
            }
        }
    }

    LaunchedEffect(Unit) {
        if (isPreview) {
            wifiNetworks = NearbyNetwork.sorted(state.networks)
            selectedSSID = wifiNetworks.firstOrNull()?.ssid ?: "Home Wi-Fi"
            localCandidates = listOf(LocalClockCandidate("192.168.1.55", "0C7917215788", "0.3.6"))
            selectedLocalId = localCandidates.first().identity
            return@LaunchedEffect
        }
        if (initializedEntry) {
            // Restored after a configuration change (e.g., rotation): stay on the
            // active step and repopulate transient scan results if needed.
            when (screen) {
                OnboardingStep.FOUND_WIFI -> if (localCandidates.isEmpty()) searchLocalClocks()
                OnboardingStep.WIFI -> if (wifiNetworks.isEmpty()) loadWiFiNetworks()
                OnboardingStep.FOUND_BLUETOOTH -> {
                    if (!coordinator.transport.needsPermissions && coordinator.transport.isPoweredOn) {
                        coordinator.transport.scan()
                    }
                }
                else -> {}
            }
            return@LaunchedEffect
        }
        initializedEntry = true
        when (entry) {
            OnboardingEntry.WELCOME -> screen = OnboardingStep.WELCOME
            OnboardingEntry.PLUG_IN -> screen = OnboardingStep.PLUG_IN
            OnboardingEntry.ALREADY_SET_UP -> {
                screen = OnboardingStep.FOUND_WIFI
                searchLocalClocks()
            }
            OnboardingEntry.RESUME_SETUP -> {
                preloadFromClock()
                when {
                    !state.isWiFiConfigured -> {
                        screen = OnboardingStep.WIFI
                        loadWiFiNetworks()
                    }
                    !state.isGlucoseSourceConfigured -> screen = OnboardingStep.SOURCE
                    else -> screen = OnboardingStep.ROOM
                }
            }
        }
    }

    LaunchedEffect(bleDevices) {
        if (selectedPeripheralId != null && bleDevices.any { it.id == selectedPeripheralId }) return@LaunchedEffect
        val preferred = bleDevices.firstOrNull { d -> state.clocks.none { it.peripheral == d.id } }
            ?: bleDevices.firstOrNull()
        selectedPeripheralId = preferred?.id
        if (preferred != null) selectedPeripheralName = preferred.name
    }

    LaunchedEffect(pairAttempt) {
        if (isPreview || screen != OnboardingStep.ENTER_CODE) return@LaunchedEffect
        val id = selectedPeripheralId ?: return@LaunchedEffect
        val alreadyReady = coordinator.state.value.let { it.sessionReady && it.selected?.peripheral == id }
        if (!alreadyReady) {
            delay(450)
            coordinator.connect(id)
        }
        val cur = coordinator.state.value
        if (cur.sessionReady && cur.selected?.peripheral == id) {
            preloadFromClock()
            if (!cur.needsSetup) {
                existingClockAdded = true
                go(OnboardingStep.DONE)
            } else {
                if (cur.supportsIdentify && coordinator.identifyClock()) {
                    flashToken += 1
                    go(OnboardingStep.SAY_HI)
                } else {
                    go(OnboardingStep.ROOM)
                }
            }
        } else {
            pairError = cur.message
            go(OnboardingStep.FAILED_PAIR)
        }
    }

    DisposableEffect(Unit) {
        onDispose {
            stopAlarmPreview()
            stopBackgroundSourceSync()
            if (!isPreview && !coordinator.state.value.reconnecting && !coordinator.state.value.busy) {
                coordinator.transport.stopScan()
            }
        }
    }

    val canGoBack = screen != OnboardingStep.DONE && (screen != OnboardingStep.WELCOME || !embeddedWelcome)
    BackHandler(enabled = canGoBack) { goBack() }

    val computedClockName = if (existingClockAdded) {
        state.selected?.nickname ?: "SugarClock"
    } else if (selectedRoom == "Somewhere else") {
        val t = customRoom.trim()
        if (t.isEmpty()) "My Clock" else if (t.lowercase().endsWith("clock")) t else "$t Clock"
    } else {
        "${selectedRoom.replaceFirstChar { it.uppercase() }} Clock"
    }

    val activeSsidLabel = when {
        chooseOtherNetwork -> manualSSID.trim().ifEmpty { "Other network" }
        selectedSSID.isNotEmpty() -> selectedSSID
        else -> (state.settings["wifi_ssid"] as? String)?.ifEmpty { "Wi-Fi" } ?: "Wi-Fi"
    }

    val sourceRecapLabel = when (selectedSource) {
        1 -> "Dexcom"
        3 -> "FreeStyle Libre"
        0 -> "Nightscout"
        else -> "Sample readings"
    }

    val alarmRecapLabel = when (selectedAlarm) {
        "low" -> "Lows only"
        "none" -> "No alarm"
        else -> "Lows and highs"
    }

    val alertsAlreadyEnabled = state.settings["alert_enabled"] == true
    val onboardingAlarmLow = if (alertsAlreadyEnabled) state.settings["alert_low"].asIntOrNull() ?: 55 else 55
    val onboardingAlarmHigh = if (alertsAlreadyEnabled) state.settings["alert_high"].asIntOrNull() ?: 320 else 320

    val heroTone = when (screen) {
        OnboardingStep.PLUG_IN, OnboardingStep.FOUND_BLUETOOTH, OnboardingStep.FOUND_WIFI,
        OnboardingStep.ENTER_CODE, OnboardingStep.FAILED_PAIR, OnboardingStep.ALARMS -> HeroTone.NIGHT
        else -> HeroTone.GREEN
    }
    val heroStyle = when (screen) {
        OnboardingStep.WELCOME, OnboardingStep.FOUND_BLUETOOTH,
        OnboardingStep.FOUND_WIFI, OnboardingStep.FAILED_PAIR, OnboardingStep.SAY_HI -> HeroStyle.TALL
        OnboardingStep.ENTER_CODE, OnboardingStep.DONE -> HeroStyle.MEDIUM_TALL
        else -> HeroStyle.COMPACT
    }
    val stepNumber: Int? = when (screen) {
        OnboardingStep.PLUG_IN, OnboardingStep.FOUND_BLUETOOTH, OnboardingStep.ENTER_CODE,
        OnboardingStep.FAILED_PAIR, OnboardingStep.SAY_HI -> 1
        OnboardingStep.ROOM -> 2
        OnboardingStep.WIFI -> 3
        OnboardingStep.SOURCE, OnboardingStep.SIGN_IN -> 4
        OnboardingStep.ALARMS -> 5
        else -> null
    }

    val canConnectSource = state.canSend && when (selectedSource) {
        1 -> dexcomUser.trim().isNotEmpty() && (dexcomPass.isNotEmpty() || state.settings["dexcom_password_configured"] == true)
        3 -> (libreEmail.trim().isNotEmpty() || state.settings["libre_email_configured"] == true) &&
            (librePass.isNotEmpty() || state.settings["libre_password_configured"] == true)
        0 -> nightscoutURL.trim().isNotEmpty() || state.settings["server_url_configured"] == true
        else -> true
    }

    fun authRejectedMessage(): String = when (selectedSource) {
        1 -> "Dexcom didn't accept that login. Check your username, password, and US/International server."
        3 -> "LibreLinkUp didn't accept that login. Check your email and password."
        else -> "Nightscout rejected the connection. Check your URL and API token."
    }

    fun evaluateSourceSyncSnapshot(cur: ClockState): SourceSyncStatus? {
        val received = cur.status["data_received"] == true
        val failures = cur.status["provider_failures"].asIntOrNull() ?: 0
        val fetching = cur.status["provider_fetching"] == true
        val code = cur.status["provider_http"].asIntOrNull() ?: 0
        if (received && failures == 0) return SourceSyncStatus.Idle
        if (failures <= 0 || fetching) return null
        return when {
            code == 200 -> SourceSyncStatus.Syncing(
                title = "Signed in to $sourceRecapLabel — no reading yet",
                detail = if (selectedSource == 1) {
                    "Make sure Share is turned on in the Dexcom app with at least one follower. You can continue while it syncs."
                } else {
                    "Your clock is signed in, but no recent reading is available yet. You can continue while it syncs."
                },
            )
            code in setOf(401, 403, 500) -> SourceSyncStatus.Failed(authRejectedMessage())
            code > 0 -> SourceSyncStatus.Failed(
                "Saved on your clock, but $sourceRecapLabel returned an error (HTTP $code). Check your details and try again."
            )
            else -> null
        }
    }

    fun startBackgroundSourceSync() {
        stopBackgroundSourceSync()
        val overBle = coordinator.state.value.activeLink == ClockLink.Bluetooth
        sourceBackgroundJob = scope.launch {
            repeat(8) {
                delay(if (overBle) 6_000L else 4_000L)
                if (screen != OnboardingStep.SIGN_IN || connectingSource || sourceSyncStatus !is SourceSyncStatus.Syncing) {
                    return@launch
                }
                if (runCatching { coordinator.refresh() }.isFailure) return@repeat
                if (screen != OnboardingStep.SIGN_IN || connectingSource) return@launch
                val cur = coordinator.state.value
                val received = cur.status["data_received"] == true
                val failures = cur.status["provider_failures"].asIntOrNull() ?: 0
                if (received && failures == 0) {
                    sourceSyncStatus = SourceSyncStatus.Idle
                    showToast("$sourceRecapLabel connected")
                    go(OnboardingStep.ALARMS)
                    return@launch
                }
                when (val outcome = evaluateSourceSyncSnapshot(cur)) {
                    is SourceSyncStatus.Failed -> {
                        sourceSyncStatus = outcome
                        return@launch
                    }
                    is SourceSyncStatus.Syncing -> sourceSyncStatus = outcome
                    else -> Unit
                }
            }
        }
    }

    suspend fun connectSelectedGlucoseSource() {
        stopBackgroundSourceSync()
        connectingSource = true
        sourceSyncStatus = SourceSyncStatus.Idle
        try {
            val savedJustNow = sourceNeedsSave
            if (savedJustNow) {
                sourceConnectingLabel = "Saving to clock…"
                val patch = LinkedHashMap<String, Any?>()
                patch["data_source"] = selectedSource
                if (coordinator.state.value.hasField("glucose_enabled")) patch["glucose_enabled"] = true
                when (selectedSource) {
                    1 -> {
                        patch["dexcom_username"] = dexcomUser.trim()
                        if (dexcomPass.isNotEmpty()) patch["dexcom_password"] = dexcomPass
                        patch["dexcom_us"] = dexcomUS
                    }
                    3 -> {
                        if (libreEmail.trim().isNotEmpty()) patch["libre_email"] = libreEmail.trim()
                        if (librePass.isNotEmpty()) patch["libre_password"] = librePass
                    }
                    0 -> {
                        if (nightscoutURL.trim().isNotEmpty()) patch["server_url"] = nightscoutURL.trim()
                        if (nightscoutToken.isNotEmpty()) patch["auth_token"] = nightscoutToken
                    }
                }
                val ok = coordinator.save(patch)
                dexcomPass = ""; librePass = ""; nightscoutToken = ""
                if (!ok) {
                    sourceNeedsSave = true
                    sourceSyncStatus = SourceSyncStatus.Failed(
                        coordinator.state.value.message.ifEmpty {
                            "Couldn't save your account. Check your details and try again."
                        }
                    )
                    return
                }
                sourceNeedsSave = false
            }

            sourceConnectingLabel = if (savedJustNow) "Connecting to $sourceRecapLabel…" else "Checking…"
            val overBle = coordinator.state.value.activeLink == ClockLink.Bluetooth

            // If re-checking without re-saving, check current status first in case a reading already arrived.
            if (!savedJustNow && runCatching { coordinator.refresh() }.isSuccess) {
                val cur = coordinator.state.value
                val received = cur.status["data_received"] == true
                val failures = cur.status["provider_failures"].asIntOrNull() ?: 0
                if (received && failures == 0) {
                    showToast("$sourceRecapLabel connected")
                    go(OnboardingStep.ALARMS)
                    return
                }
            }

            // Over local Wi-Fi, explicitly queue an immediate fetch. Over Bluetooth,
            // saving already reset the provider schedule and leaving BLE idle lets
            // the clock acquire its network lease without starvation.
            if (!overBle) {
                coordinator.triggerGlucoseTest()
            }

            val pollDelayMs = if (overBle) 4_500L else 2_000L
            val maxPolls = if (overBle) 4 else 10
            var confirmed = false
            for (i in 0 until maxPolls) {
                delay(pollDelayMs)
                if (runCatching { coordinator.refresh() }.isFailure) continue
                val cur = coordinator.state.value
                val received = cur.status["data_received"] == true
                val failures = cur.status["provider_failures"].asIntOrNull() ?: 0
                if (received && failures == 0) {
                    confirmed = true
                    break
                }
                val outcome = evaluateSourceSyncSnapshot(cur)
                if (outcome != null && outcome != SourceSyncStatus.Idle) {
                    sourceSyncStatus = outcome
                    if (outcome is SourceSyncStatus.Syncing) startBackgroundSourceSync()
                    return
                }
            }
            if (confirmed) {
                sourceSyncStatus = SourceSyncStatus.Idle
                showToast("$sourceRecapLabel connected")
                go(OnboardingStep.ALARMS)
            } else {
                sourceSyncStatus = SourceSyncStatus.Syncing(
                    title = "Saved on your clock",
                    detail = "Your clock is fetching your first $sourceRecapLabel reading in the background. It usually shows up within a minute.",
                )
                startBackgroundSourceSync()
            }
        } finally {
            connectingSource = false
        }
    }

    fun targetSSID() = if (chooseOtherNetwork) manualSSID.trim() else selectedSSID

    suspend fun joinSelectedWiFi() {
        val targetSsid = targetSSID()
        if (!coordinator.state.value.canSubmitWiFi(targetSsid, joiningWiFi)) return
        joiningWiFi = true
        wifiError = ""
        try {
            val savedSame = targetSsid == (coordinator.state.value.settings["wifi_ssid"] as? String)
            val pwKey = if (wifiEnterprise) "wifi_eap_password" else "wifi_password"
            val savedPw = savedSame && coordinator.state.value.settings["${pwKey}_configured"] == true
            val patch = LinkedHashMap<String, Any?>()
            patch["wifi_ssid"] = targetSsid
            patch["wifi_security"] = if (wifiEnterprise) 1 else 0
            if (wifiEnterprise) {
                patch["wifi_eap_method"] = 0
                patch["wifi_identity"] = wifiIdentity.trim()
            }
            if (wifiPassword.isNotEmpty()) patch[pwKey] = wifiPassword
            else if (!savedPw) patch[pwKey] = null

            // The transport can disconnect before its state reaches Compose.
            if (!coordinator.command("wifi.trial", mapOf("patch" to patch))) {
                wifiError = coordinator.state.value.message
                return
            }
            var sawInProgress = false
            repeat(16) {
                delay(1_500)
                if (runCatching { coordinator.refresh() }.isFailure) return@repeat
                val cur = coordinator.state.value
                val trial = ((cur.status["trial"] as? String) ?: "").lowercase()
                if (trial.startsWith("failed")) {
                    val detail = (cur.status["trial_detail"] as? String) ?: ""
                    wifiError = detail.ifEmpty { "Couldn't join $targetSsid. Check the password and make sure it's 2.4 GHz." }
                    return
                }
                if (trial in setOf("associating", "authenticating", "trying", "connecting", "running", "pending")) {
                    sawInProgress = true
                    return@repeat
                }
                val connected = (cur.status["wifi"] as? String)?.equals("CONNECTED", ignoreCase = true) == true
                val activeSsid = (cur.settings["wifi_ssid"] as? String) ?: ""
                val confirmed = ((trial == "connected" || trial == "succeeded") && activeSsid == targetSsid) ||
                    (trial == "idle" && connected && activeSsid == targetSsid && (!savedSame || sawInProgress))
                if (confirmed) {
                    wifiPassword = ""
                    selectedSSID = targetSsid
                    coordinator.tryUpgradeToLocalWiFi()
                    showWiFiPasswordSheet = false
                    showToast("Joined $targetSsid")
                    go(OnboardingStep.SOURCE)
                    return
                }
            }
            wifiError = "Couldn't confirm that the clock joined $targetSsid. Check the clock’s Wi-Fi before trying again."
        } finally {
            joiningWiFi = false
        }
    }

    suspend fun addSelectedLocalClock() {
        val id = selectedLocalId ?: return
        val candidate = localCandidates.firstOrNull { it.identity == id } ?: return
        addingExistingClock = true
        coordinator.addLocalClock(candidate)
        addingExistingClock = false
        val cur = coordinator.state.value
        if (!cur.sessionReady || cur.selected?.id != candidate.identity) return
        preloadFromClock()
        if (cur.needsSetup) {
            go(OnboardingStep.ROOM)
        } else {
            existingClockAdded = true
            go(OnboardingStep.DONE)
        }
    }

    Box(modifier = Modifier.fillMaxSize()) {
        SugarHeroShell(
            hero = heroStyle,
            tone = heroTone,
            showBack = canGoBack,
            backIcon = if (screen == OnboardingStep.WELCOME && !embeddedWelcome) Icons.Rounded.Close else Icons.AutoMirrored.Rounded.KeyboardArrowLeft,
            backLabel = if (screen == OnboardingStep.WELCOME && !embeddedWelcome) "Close" else "Back",
            onBack = if (canGoBack) ({ goBack() }) else null,
            stepNumber = stepNumber,
            heroArt = {
                OnboardingHeroArt(
                    screen = screen,
                    selectedSource = selectedSource,
                    flashToken = flashToken,
                    playingAlarmSound = playingAlarmSound,
                    useMMOL = state.settings["use_mmol"] == true,
                )
            },
            topRight = {
                when (screen) {
                    OnboardingStep.WELCOME -> {
                        if (onOpenHelp != null) {
                            SugarHeroIconButton(
                                icon = Icons.AutoMirrored.Rounded.HelpOutline,
                                contentDescription = "Help & Privacy",
                                onClick = onOpenHelp,
                            )
                        } else {
                            Spacer(Modifier.size(40.dp))
                        }
                    }
                    OnboardingStep.PLUG_IN, OnboardingStep.FOUND_BLUETOOTH,
                    OnboardingStep.ENTER_CODE, OnboardingStep.FAILED_PAIR -> {
                        SugarHeroIconButton(
                            icon = Icons.AutoMirrored.Rounded.HelpOutline,
                            contentDescription = "Help",
                            onClick = { showPlugHelp = true },
                        )
                    }
                    OnboardingStep.ROOM, OnboardingStep.WIFI, OnboardingStep.SOURCE,
                    OnboardingStep.SIGN_IN, OnboardingStep.ALARMS -> {
                        Text(
                            text = "Later",
                            fontSize = 15.sp,
                            fontWeight = FontWeight.Medium,
                            color = Color.White.copy(alpha = 0.88f),
                            modifier = Modifier
                                .clickable { onFinished(state.selected?.peripheral) }
                                .padding(horizontal = 6.dp, vertical = 8.dp),
                        )
                    }
                    else -> Spacer(Modifier.size(40.dp))
                }
            },
            actions = {
                when (screen) {
                    OnboardingStep.WELCOME -> {
                        SugarButton("Set up a new clock", onClick = { go(OnboardingStep.PLUG_IN) })
                        SugarButton(
                            text = "My clock is on Wi-Fi",
                            variant = SugarButtonVariant.TERTIARY,
                            onClick = { findWiFiClocks() },
                        )
                    }
                    OnboardingStep.PLUG_IN -> {
                        SugarButton("Find on Wi-Fi", onClick = { findWiFiClocks() })
                        SugarButton(
                            text = "I see PAIR · Use Bluetooth",
                            variant = SugarButtonVariant.SECONDARY,
                            onClick = { startBluetoothDiscovery() },
                        )
                        SugarButton(
                            text = "Setup help",
                            variant = SugarButtonVariant.TERTIARY,
                            onClick = { showPlugHelp = true },
                        )
                    }
                    OnboardingStep.FOUND_BLUETOOTH -> {
                        SugarButton(
                            text = "Pair",
                            enabled = selectedPeripheralId != null,
                            onClick = {
                                if (selectedPeripheralId != null) {
                                    pairError = ""
                                    go(OnboardingStep.ENTER_CODE)
                                    pairAttempt += 1
                                }
                            },
                        )
                        SugarButton(
                            text = "This isn't my clock",
                            variant = SugarButtonVariant.TERTIARY,
                            onClick = {
                                coordinator.transport.stopScan()
                                go(OnboardingStep.PLUG_IN)
                            },
                        )
                    }
                    OnboardingStep.FOUND_WIFI -> {
                        SugarButton(
                            text = if (addingExistingClock) "Adding…" else "Add this clock",
                            loading = addingExistingClock,
                            enabled = !addingExistingClock && selectedLocalId != null,
                            onClick = { scope.launch { addSelectedLocalClock() } },
                        )
                        SugarButton(
                            text = "Set up a new clock instead",
                            variant = SugarButtonVariant.TERTIARY,
                            onClick = { go(OnboardingStep.PLUG_IN) },
                        )
                    }
                    OnboardingStep.ENTER_CODE -> {
                        SugarButton(
                            text = "Cancel",
                            variant = SugarButtonVariant.TERTIARY,
                            onClick = {
                                coordinator.cancelConnection()
                                go(OnboardingStep.PLUG_IN)
                            },
                        )
                    }
                    OnboardingStep.FAILED_PAIR -> {
                        SugarButton(
                            text = "Try again",
                            onClick = {
                                pairError = ""
                                go(OnboardingStep.ENTER_CODE)
                                pairAttempt += 1
                            },
                        )
                        SugarButton(
                            text = "Setup help",
                            variant = SugarButtonVariant.TERTIARY,
                            onClick = { showPlugHelp = true },
                        )
                    }
                    OnboardingStep.SAY_HI -> {
                        SugarButton("Yes, it did", onClick = { go(OnboardingStep.ROOM) })
                        if (state.supportsIdentify) {
                            SugarButton(
                                text = "Flash it again",
                                variant = SugarButtonVariant.TERTIARY,
                                enabled = state.canSend,
                                onClick = {
                                    flashToken += 1
                                    scope.launch { coordinator.identifyClock() }
                                },
                            )
                        }
                    }
                    OnboardingStep.ROOM -> {
                        SugarButton(
                            text = "Name it $computedClockName",
                            onClick = {
                                coordinator.renameSelected(computedClockName)
                                val alreadyOnWiFi = state.activeLink is ClockLink.LocalNetwork && state.isWiFiConfigured
                                go(if (alreadyOnWiFi) OnboardingStep.SOURCE else OnboardingStep.WIFI)
                                scope.launch {
                                    coordinator.syncSelectedDeviceName()
                                    if (!alreadyOnWiFi) loadWiFiNetworks()
                                }
                            },
                        )
                    }
                    OnboardingStep.WIFI -> {
                        val opensSheet = chooseOtherNetwork || !selectedNetworkOpen
                        if (!opensSheet && wifiError.isNotEmpty()) {
                            Text(wifiError, fontSize = 13.sp, color = palette.dangerRed, textAlign = TextAlign.Center)
                        }
                        if (!joiningWiFi && (!state.scanningWiFi || wifiNetworks.isNotEmpty())) {
                            state.wifiJoinUnavailableReason?.let {
                                Text(it, fontSize = 13.sp, color = palette.secondary)
                            }
                        }
                        SugarButton(
                            text = if (joiningWiFi && !opensSheet) "Joining…" else "Continue",
                            loading = joiningWiFi && !opensSheet,
                            enabled = if (opensSheet) !joiningWiFi && (chooseOtherNetwork || selectedSSID.isNotEmpty())
                                      else state.canSubmitWiFi(selectedSSID, joiningWiFi),
                            onClick = {
                                if (opensSheet) {
                                    wifiError = ""
                                    showWiFiPasswordSheet = true
                                } else {
                                    scope.launch { joinSelectedWiFi() }
                                }
                            },
                        )
                    }
                    OnboardingStep.SOURCE -> {
                        SugarButton(
                            text = if (connectingSource) "Saving…" else "Continue",
                            loading = connectingSource,
                            enabled = !connectingSource,
                            onClick = {
                                if (selectedSource == 2) {
                                    scope.launch {
                                        connectingSource = true
                                        sourceError = ""
                                        val patch = LinkedHashMap<String, Any?>()
                                        patch["data_source"] = 2
                                        if (state.hasField("glucose_enabled")) patch["glucose_enabled"] = true
                                        if (state.hasField("timezone")) {
                                            ClockTimeZone.forPhoneTimeZone()?.let { patch["timezone"] = it.posix }
                                        }
                                        val ok = coordinator.save(patch)
                                        connectingSource = false
                                        if (ok) go(OnboardingStep.ALARMS)
                                        else sourceError = coordinator.state.value.message.ifEmpty {
                                            "Couldn't switch to demo readings. Check the clock connection and try again."
                                        }
                                    }
                                } else {
                                    sourceError = ""
                                    sourceSyncStatus = SourceSyncStatus.Idle
                                    sourceNeedsSave = true
                                    stopBackgroundSourceSync()
                                    go(OnboardingStep.SIGN_IN)
                                }
                            },
                        )
                    }
                    OnboardingStep.SIGN_IN -> {
                        if (sourceSyncStatus is SourceSyncStatus.Syncing && !connectingSource) {
                            SugarButton(
                                text = "Continue",
                                onClick = {
                                    stopBackgroundSourceSync()
                                    sourceSyncStatus = SourceSyncStatus.Idle
                                    go(OnboardingStep.ALARMS)
                                },
                            )
                            SugarButton(
                                text = "Check again",
                                variant = SugarButtonVariant.TERTIARY,
                                onClick = { scope.launch { connectSelectedGlucoseSource() } },
                            )
                        } else {
                            val isRetry = sourceSyncStatus is SourceSyncStatus.Failed && !sourceNeedsSave
                            SugarButton(
                                text = if (connectingSource) sourceConnectingLabel else if (isRetry) "Try again" else "Connect",
                                loading = connectingSource,
                                enabled = !connectingSource && canConnectSource,
                                onClick = { scope.launch { connectSelectedGlucoseSource() } },
                            )
                            if (isRetry && !connectingSource) {
                                SugarButton(
                                    text = "Continue anyway",
                                    variant = SugarButtonVariant.TERTIARY,
                                    onClick = {
                                        stopBackgroundSourceSync()
                                        sourceSyncStatus = SourceSyncStatus.Idle
                                        go(OnboardingStep.ALARMS)
                                    },
                                )
                            }
                        }
                    }
                    OnboardingStep.ALARMS -> {
                        SugarButton(
                            text = if (savingAlarms) "Saving…" else "Continue",
                            loading = savingAlarms,
                            enabled = !savingAlarms,
                            onClick = {
                                stopAlarmPreview()
                                scope.launch {
                                    savingAlarms = true
                                    alarmError = ""
                                    val patch = LinkedHashMap<String, Any?>()
                                    if (state.hasField("timezone")) {
                                        ClockTimeZone.forPhoneTimeZone()?.let { patch["timezone"] = it.posix }
                                    }
                                    if (state.hasField("alert_enabled")) {
                                        val on = selectedAlarm != "none"
                                        patch["alert_enabled"] = on
                                        if (on) {
                                            val lowOnly = selectedAlarm == "low" && state.hasField("alert_mode")
                                            if (state.hasField("alert_mode")) patch["alert_mode"] = if (lowOnly) 1 else 0
                                            if (state.hasField("alert_low")) patch["alert_low"] = onboardingAlarmLow
                                            if (!lowOnly && state.hasField("alert_high")) patch["alert_high"] = onboardingAlarmHigh
                                        }
                                    }
                                    if (patch.isNotEmpty()) {
                                        val ok = coordinator.save(patch)
                                        if (!ok) {
                                            savingAlarms = false
                                            alarmError = coordinator.state.value.message.ifEmpty {
                                                "Couldn't save preferences. You can change them in Settings anytime."
                                            }
                                            return@launch
                                        }
                                    }
                                    savingAlarms = false
                                    go(OnboardingStep.DONE)
                                }
                            },
                        )
                    }
                    OnboardingStep.DONE -> {
                        SugarButton("Go to my clock", onClick = { onFinished(state.selected?.peripheral) })
                    }
                }
            },
        ) {
            when (screen) {
                OnboardingStep.WELCOME -> {
                    OnboardingHeading(
                        title = "Your glucose,\nat a glance",
                        subtitle = "Set up your SugarClock in about two minutes.",
                    )
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 8.dp),
                        horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        Text(
                            text = "Companion display utility only — not a medical device. Always use your primary glucose monitor and consult a healthcare professional for medical decisions.",
                            fontSize = 12.sp,
                            lineHeight = 16.sp,
                            color = palette.secondary,
                            textAlign = TextAlign.Center,
                        )
                        Text(
                            text = "Privacy Policy",
                            fontSize = 13.sp,
                            fontWeight = FontWeight.SemiBold,
                            color = palette.accent,
                            textDecoration = TextDecoration.Underline,
                            modifier = Modifier
                                .clickable {
                                    runCatching {
                                        context.startActivity(
                                            Intent(Intent.ACTION_VIEW, Uri.parse("https://sugarclock.com/privacy/"))
                                        )
                                    }
                                }
                                .padding(horizontal = 8.dp, vertical = 4.dp),
                        )
                    }
                }
                OnboardingStep.PLUG_IN -> {
                    OnboardingHeading(
                        title = "Plug in your clock",
                        subtitle = "Already on Wi-Fi? Join the same network on your phone, then tap Find on Wi-Fi.",
                    )
                    Text(
                        "New 0.2.x clock? Holding the middle button snoozes alerts. Join SugarClock-Setup and open http://192.168.4.1 in your browser. Choose your 2.4 GHz Wi-Fi, then reconnect your phone to it.",
                        color = palette.secondary,
                    )
                    Text(
                        "0.3.x Bluetooth clock? Choose Bluetooth when PAIR appears. If it doesn’t appear, open Setup help.",
                        color = palette.secondary,
                    )
                }
                OnboardingStep.FOUND_BLUETOOTH -> {
                    OnboardingHeading(
                        title = if (bleDevices.isEmpty()) "Looking for your clock" else "Found your clock",
                    )
                    if (coordinator.transport.needsPermissions) {
                        Column(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalAlignment = Alignment.CenterHorizontally,
                            verticalArrangement = Arrangement.spacedBy(12.dp),
                        ) {
                            OnboardingStatusChip(spinning = false, text = "Bluetooth permission is needed to find nearby clocks.")
                            SugarButton(
                                text = "Allow Bluetooth",
                                variant = SugarButtonVariant.SECONDARY,
                                onClick = { permissionLauncher.launch(AndroidBluetoothTransport.requiredPermissions()) },
                            )
                        }
                    } else if (!blePoweredOn) {
                        Column(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalAlignment = Alignment.CenterHorizontally,
                            verticalArrangement = Arrangement.spacedBy(10.dp),
                        ) {
                            OnboardingStatusChip(spinning = false, text = bleStateText)
                            SugarButton(
                                text = "Open Bluetooth Settings",
                                variant = SugarButtonVariant.SECONDARY,
                                onClick = {
                                    runCatching { context.startActivity(Intent(Settings.ACTION_BLUETOOTH_SETTINGS)) }
                                },
                            )
                        }
                    } else if (bleDevices.isEmpty()) {
                        Box(modifier = Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                            OnboardingStatusChip(spinning = true, text = "Scanning nearby clocks…")
                        }
                    } else {
                        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                            for (device in bleDevices) {
                                val suffix = device.name.removePrefix("SugarClock-")
                                val saved = state.clocks.firstOrNull { it.peripheral == device.id }
                                val sub = if (saved != null) "$suffix · Already in My Clocks (${saved.nickname})"
                                else "$suffix · ${device.proximityShortLabel}"
                                SugarOptionCard(
                                    title = saved?.nickname ?: "SugarClock",
                                    subtitle = sub,
                                    selected = selectedPeripheralId == device.id,
                                    onClick = {
                                        selectedPeripheralId = device.id
                                        selectedPeripheralName = device.name
                                    },
                                ) {
                                    Icon(Icons.Rounded.Bluetooth, contentDescription = null, tint = palette.text, modifier = Modifier.size(20.dp))
                                }
                            }
                        }
                    }
                }
                OnboardingStep.FOUND_WIFI -> {
                    OnboardingHeading(
                        title = if (localCandidates.isEmpty() && searchingWiFiClocks) "Searching your Wi-Fi" else "Found on your Wi-Fi",
                    )
                    if (searchingWiFiClocks && localCandidates.isEmpty()) {
                        Box(modifier = Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                            OnboardingStatusChip(spinning = true, text = "Looking for clocks on your Wi-Fi…")
                        }
                    } else if (localCandidates.isEmpty()) {
                        Column(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalAlignment = Alignment.CenterHorizontally,
                            verticalArrangement = Arrangement.spacedBy(12.dp),
                        ) {
                            Text(
                                "No clocks found on this Wi-Fi yet.",
                                fontSize = 15.sp,
                                color = palette.secondary,
                                textAlign = TextAlign.Center,
                            )
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.spacedBy(10.dp),
                            ) {
                                SugarButton(
                                    text = "Search again",
                                    variant = SugarButtonVariant.SECONDARY,
                                    onClick = { scope.launch { searchLocalClocks() } },
                                    modifier = Modifier.weight(1f),
                                )
                                SugarButton(
                                    text = "Enter address",
                                    variant = SugarButtonVariant.SECONDARY,
                                    onClick = { showManualIPSheet = true },
                                    modifier = Modifier.weight(1f),
                                )
                            }
                        }
                    } else {
                        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                            for (candidate in localCandidates) {
                                val saved = state.clocks.firstOrNull { it.id == candidate.identity }
                                val (title, subtitle) = candidate.displayRow(savedNickname = saved?.nickname)
                                SugarOptionCard(
                                    title = title,
                                    subtitle = subtitle,
                                    selected = selectedLocalId == candidate.identity,
                                    onClick = { selectedLocalId = candidate.identity },
                                ) {
                                    Icon(Icons.Rounded.Wifi, contentDescription = null, tint = palette.text, modifier = Modifier.size(20.dp))
                                }
                            }
                        }
                    }
                }
                OnboardingStep.ENTER_CODE -> {
                    OnboardingHeading(
                        title = "Enter this code\non your phone",
                        subtitle = "Type the 6-digit code shown on your clock when Android asks to pair.",
                    )
                    val chipText = when {
                        state.connectionState.contains("Loading") -> "Loading your clock…"
                        state.connectionState.contains("Verifying") -> "Waiting for your phone"
                        else -> "Connecting to $selectedPeripheralName…"
                    }
                    Box(modifier = Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                        OnboardingStatusChip(spinning = true, text = chipText)
                    }
                }
                OnboardingStep.FAILED_PAIR -> {
                    OnboardingHeading(
                        title = "That didn't connect",
                        subtitlePrefix = "Make sure the clock still shows ",
                        subtitleBold = "PAIR",
                        subtitleTrailing = ", then try again.",
                    )
                    if (pairError.isNotEmpty()) {
                        Text(
                            pairError,
                            fontSize = 13.sp,
                            color = palette.secondary,
                            textAlign = TextAlign.Center,
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }
                }
                OnboardingStep.SAY_HI -> {
                    OnboardingHeading(
                        title = "Did your clock say hi?",
                        subtitlePrefix = "Its screen just flashed ",
                        subtitleBold = "HI!",
                        subtitleTrailing = "",
                    )
                }
                OnboardingStep.ROOM -> {
                    OnboardingHeading(title = "Where will it live?", compact = true)
                    val rooms = listOf(
                        "Bedroom" to Icons.Rounded.Bed,
                        "Kitchen" to Icons.Rounded.Restaurant,
                        "Desk" to Icons.Rounded.DesktopWindows,
                        "Living room" to Icons.Rounded.Weekend,
                        "Somewhere else" to Icons.Rounded.LocationOn,
                    )
                    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        for ((name, icon) in rooms) {
                            SugarOptionCard(
                                title = name,
                                selected = selectedRoom == name,
                                onClick = { selectedRoom = name },
                            ) {
                                Icon(icon, contentDescription = null, tint = palette.text, modifier = Modifier.size(20.dp))
                            }
                        }
                        if (selectedRoom == "Somewhere else") {
                            SugarTextField(
                                value = customRoom,
                                onValueChange = { customRoom = it },
                                placeholder = "Room name, like Office",
                                elevated = true,
                            )
                        }
                    }
                }
                OnboardingStep.WIFI -> {
                    OnboardingHeading(title = "Choose your Wi-Fi", compact = true)
                    if (state.scanningWiFi && wifiNetworks.isEmpty()) {
                        Box(modifier = Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                            OnboardingStatusChip(spinning = true, text = "Finding 2.4 GHz networks…")
                        }
                    } else {
                        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                            for (net in wifiNetworks) {
                                SugarOptionCard(
                                    title = net.ssid,
                                    subtitle = if (net.open) "Open network" else null,
                                    selected = !chooseOtherNetwork && selectedSSID == net.ssid,
                                    trailingLock = !net.open,
                                    enabled = !joiningWiFi,
                                    onClick = {
                                        chooseOtherNetwork = false
                                        selectedSSID = net.ssid
                                        selectedNetworkOpen = net.open
                                        wifiEnterprise = net.enterprise
                                        wifiError = ""
                                    },
                                ) {
                                    Icon(Icons.Rounded.Wifi, contentDescription = null, tint = palette.text, modifier = Modifier.size(20.dp))
                                }
                            }
                            SugarOptionCard(
                                title = "Other network",
                                selected = chooseOtherNetwork,
                                enabled = !joiningWiFi,
                                onClick = {
                                    chooseOtherNetwork = true
                                    wifiError = ""
                                },
                            ) {
                                Icon(Icons.Rounded.Add, contentDescription = null, tint = palette.text, modifier = Modifier.size(20.dp))
                            }
                        }
                        Text(
                            "Don't see yours? SugarClock needs a 2.4 GHz network.",
                            fontSize = 13.sp,
                            color = palette.secondary,
                            textAlign = TextAlign.Center,
                            modifier = Modifier.fillMaxWidth(),
                        )
                        if (state.canSend && !joiningWiFi) {
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .clickable { scope.launch { loadWiFiNetworks() } }
                                    .padding(4.dp),
                                horizontalArrangement = Arrangement.Center,
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Icon(Icons.Rounded.Refresh, contentDescription = null, tint = palette.accent, modifier = Modifier.size(16.dp))
                                Spacer(Modifier.width(6.dp))
                                Text("Rescan networks", fontSize = 14.sp, fontWeight = FontWeight.Medium, color = palette.accent)
                            }
                        }
                    }
                }
                OnboardingStep.SOURCE -> {
                    OnboardingHeading(title = "Where do your\nreadings come from?", compact = true)
                    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        SugarOptionCard("Dexcom", selectedSource == 1, { selectedSource = 1; sourceError = "" }, subtitle = "Through Dexcom Share") { SourceBrandMark(1, 28.dp) }
                        SugarOptionCard("FreeStyle Libre", selectedSource == 3, { selectedSource = 3; sourceError = "" }, subtitle = "Through LibreLinkUp") { SourceBrandMark(3, 28.dp) }
                        SugarOptionCard("Nightscout", selectedSource == 0, { selectedSource = 0; sourceError = "" }, subtitle = "Requires a compatible JSON adapter") { SourceBrandMark(0, 28.dp) }
                        SugarOptionCard("I'm just exploring", selectedSource == 2, { selectedSource = 2; sourceError = "" }, subtitle = "Show sample readings") {
                            Icon(Icons.Rounded.PlayArrow, contentDescription = null, tint = palette.accent, modifier = Modifier.size(22.dp))
                        }
                    }
                    if (sourceError.isNotEmpty()) {
                        Text(sourceError, fontSize = 13.sp, color = palette.dangerRed, textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth())
                    }
                }
                OnboardingStep.SIGN_IN -> {
                    val (title, sub) = when (selectedSource) {
                        1 -> "Sign in to Dexcom" to "Use your Dexcom Share login."
                        3 -> "Sign in to LibreLinkUp" to "Use the login from the LibreLinkUp app."
                        else -> "Connect Nightscout" to "Paste your JSON adapter URL."
                    }
                    OnboardingHeading(title = title, subtitle = sub, compact = true)
                    ReadingSourceGuidance(selectedSource, state)
                    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        when (selectedSource) {
                            1 -> {
                                SugarTextField(dexcomUser, { dexcomUser = it; markSourceCredentialsEdited() }, "Username")
                                SugarPasswordField(dexcomPass, { dexcomPass = it; markSourceCredentialsEdited() }, "Password", isSavedOnClock = state.settings["dexcom_password_configured"] == true)
                                Text(
                                    text = if (dexcomUS) "Outside the US? Switch to International" else "Using International server · Switch to US",
                                    fontSize = 14.sp,
                                    fontWeight = FontWeight.Medium,
                                    color = palette.accent,
                                    textAlign = TextAlign.Center,
                                    modifier = Modifier.fillMaxWidth().clickable {
                                        dexcomUS = !dexcomUS
                                        markSourceCredentialsEdited()
                                    }.padding(vertical = 4.dp),
                                )
                            }
                            3 -> {
                                SugarTextField(
                                    libreEmail,
                                    { libreEmail = it; markSourceCredentialsEdited() },
                                    if (state.settings["libre_email_configured"] == true) "Email (saved)" else "Email",
                                    keyboardType = KeyboardType.Email,
                                )
                                SugarPasswordField(librePass, { librePass = it; markSourceCredentialsEdited() }, "Password", isSavedOnClock = state.settings["libre_password_configured"] == true)
                            }
                            else -> {
                                SugarTextField(nightscoutURL, { nightscoutURL = it; markSourceCredentialsEdited() }, NIGHTSCOUT_ADAPTER_URL, keyboardType = KeyboardType.Uri)
                                SugarPasswordField(nightscoutToken, { nightscoutToken = it; markSourceCredentialsEdited() }, "API token (if you use one)", isSavedOnClock = state.settings["auth_token_configured"] == true)
                            }
                        }
                        when (val status = sourceSyncStatus) {
                            is SourceSyncStatus.Idle -> Unit
                            is SourceSyncStatus.Syncing -> {
                                Row(
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .padding(top = 2.dp)
                                        .clip(RoundedCornerShape(16.dp))
                                        .background(palette.accentTint)
                                        .padding(14.dp),
                                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                                    verticalAlignment = Alignment.Top,
                                ) {
                                    Icon(
                                        Icons.Rounded.CheckCircle,
                                        contentDescription = null,
                                        tint = palette.accent,
                                        modifier = Modifier.padding(top = 1.dp).size(18.dp),
                                    )
                                    Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                                        Text(
                                            status.title,
                                            fontSize = 14.sp,
                                            fontWeight = FontWeight.SemiBold,
                                            color = palette.text,
                                        )
                                        Text(
                                            status.detail,
                                            fontSize = 13.sp,
                                            lineHeight = 18.sp,
                                            color = palette.secondary,
                                        )
                                    }
                                }
                            }
                            is SourceSyncStatus.Failed -> {
                                Text(
                                    status.message,
                                    fontSize = 13.sp,
                                    color = palette.dangerRed,
                                    textAlign = TextAlign.Center,
                                    modifier = Modifier.fillMaxWidth(),
                                )
                            }
                        }
                        Row(
                            modifier = Modifier.fillMaxWidth().padding(top = 4.dp),
                            horizontalArrangement = Arrangement.Center,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Icon(Icons.Rounded.VerifiedUser, contentDescription = null, tint = palette.accent, modifier = Modifier.size(16.dp))
                            Spacer(Modifier.width(6.dp))
                            Text("Saved only on your clock.", fontSize = 13.sp, color = palette.secondary)
                        }
                    }
                }
                OnboardingStep.ALARMS -> {
                    val supportsMode = state.hasField("alert_mode")
                    val useMMOL = state.settings["use_mmol"] == true
                    val loText = if (useMMOL) String.format(Locale.US, "%.1f", onboardingAlarmLow / 18.0) else "$onboardingAlarmLow"
                    val hiText = if (useMMOL) String.format(Locale.US, "%.1f", onboardingAlarmHigh / 18.0) else "$onboardingAlarmHigh"
                    val unit = if (useMMOL) "mmol/L" else "mg/dL"

                    OnboardingHeading(title = "Want an alarm when\nyou're out of range?", compact = true)
                    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        SugarOptionCard(
                            title = "Lows and highs",
                            subtitle = "Below $loText or above $hiText $unit",
                            badge = "Suggested",
                            selected = selectedAlarm == "both" || (!supportsMode && selectedAlarm == "low"),
                            onClick = { selectedAlarm = "both" },
                        ) { Icon(Icons.Rounded.SwapVert, contentDescription = null, tint = palette.text, modifier = Modifier.size(20.dp)) }

                        if (supportsMode) {
                            SugarOptionCard(
                                title = "Lows only",
                                subtitle = "Below $loText $unit",
                                selected = selectedAlarm == "low",
                                onClick = { selectedAlarm = "low" },
                            ) { Icon(Icons.Rounded.ArrowDownward, contentDescription = null, tint = palette.text, modifier = Modifier.size(20.dp)) }
                        }

                        SugarOptionCard(
                            title = "No alarm",
                            subtitle = "Show readings only",
                            selected = selectedAlarm == "none",
                            onClick = {
                                selectedAlarm = "none"
                                stopAlarmPreview()
                            },
                        ) { Icon(Icons.Rounded.NotificationsOff, contentDescription = null, tint = palette.text, modifier = Modifier.size(20.dp)) }
                    }

                    if (selectedAlarm != "none" && state.supportsAlarmTest) {
                        SugarButton(
                            text = if (playingAlarmSound) "Stop alarm sound" else "Play alarm sound",
                            variant = SugarButtonVariant.SECONDARY,
                            leadingIcon = if (playingAlarmSound) Icons.Rounded.Stop else Icons.AutoMirrored.Rounded.VolumeUp,
                            enabled = state.canSend || playingAlarmSound,
                            onClick = {
                                if (playingAlarmSound) {
                                    stopAlarmPreview()
                                } else {
                                    alarmPreviewJob?.cancel()
                                    playingAlarmSound = true
                                    flashToken += 1
                                    val style = state.settings["alarm_style"].asIntOrNull() ?: 0
                                    val hz = state.settings["alarm_hz"].asIntOrNull() ?: 2800
                                    alarmPreviewJob = scope.launch {
                                        val ok = coordinator.testAlarmSound(style, hz)
                                        if (!ok) {
                                            playingAlarmSound = false
                                            return@launch
                                        }
                                        delay(4_000)
                                        playingAlarmSound = false
                                    }
                                }
                            },
                        )
                    }
                    if (alarmError.isNotEmpty()) {
                        Text(alarmError, fontSize = 13.sp, color = palette.dangerRed, textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth())
                    }
                    Text(
                        "Change levels and sounds anytime in Settings.",
                        fontSize = 13.sp,
                        color = palette.secondary,
                        textAlign = TextAlign.Center,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
                OnboardingStep.DONE -> {
                    OnboardingHeading(
                        title = if (existingClockAdded) "Clock added" else "You're all set",
                        subtitlePrefix = "",
                        subtitleBold = computedClockName,
                        subtitleTrailing = if (selectedSource == 2) " is now showing sample readings." else " is now showing your readings.",
                    )
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(18.dp))
                            .background(palette.surface)
                            .padding(horizontal = 16.dp),
                    ) {
                        RecapRow("Wi-Fi", activeSsidLabel)
                        SugarDivider()
                        RecapRow("Readings", sourceRecapLabel)
                        SugarDivider()
                        RecapRow("Alarm", alarmRecapLabel)
                    }
                }
            }
        }

        // Floating confirmation toast
        AnimatedVisibility(
            visible = toastText != null,
            enter = fadeIn(),
            exit = fadeOut(),
            modifier = Modifier
                .align(Alignment.TopCenter)
                .statusBarsPadding()
                .padding(top = 18.dp),
        ) {
            toastText?.let { msg ->
                Surface(
                    shape = CircleShape,
                    color = palette.card,
                    shadowElevation = 10.dp,
                ) {
                    Row(
                        modifier = Modifier.padding(horizontal = 16.dp, vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Icon(Icons.Rounded.Check, contentDescription = null, tint = palette.accent, modifier = Modifier.size(16.dp))
                        Text(msg, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, color = palette.text)
                    }
                }
            }
        }
    }

    if (showPlugHelp) {
        val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
        ModalBottomSheet(
            onDismissRequest = { showPlugHelp = false },
            sheetState = sheetState,
            containerColor = palette.card,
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
                verticalArrangement = Arrangement.spacedBy(16.dp),
            ) {
                val topic = remember { CompanionSpec.helpTopics().first { it.id == "pair" } }
                Text(topic.title, fontSize = 24.sp, fontWeight = FontWeight.ExtraBold, color = palette.text)
                Text(topic.subtitle, fontSize = 15.sp, color = palette.secondary)
                topic.steps.forEachIndexed { index, instruction ->
                    NumberedStepRow(index + 1, instruction)
                }
                SugarButton("Got it", onClick = { showPlugHelp = false })
            }
        }
    }

    if (showWiFiPasswordSheet) {
        val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
        ModalBottomSheet(
            onDismissRequest = { if (!joiningWiFi) showWiFiPasswordSheet = false },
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
                Text(
                    if (chooseOtherNetwork) "Join another network" else "Join $selectedSSID",
                    fontSize = 24.sp,
                    fontWeight = FontWeight.ExtraBold,
                    color = palette.text,
                    textAlign = TextAlign.Center,
                )
                if (chooseOtherNetwork) {
                    Text("Type its name and password.", fontSize = 15.sp, color = palette.secondary)
                    SugarTextField(manualSSID, { manualSSID = it }, "Network name")
                    Row(
                        modifier = Modifier.fillMaxWidth().padding(horizontal = 4.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text("WPA2 Enterprise", fontSize = 16.sp, color = palette.text, modifier = Modifier.weight(1f))
                        SugarSwitch(checked = wifiEnterprise, onCheckedChange = { wifiEnterprise = it })
                    }
                }
                if (wifiEnterprise) {
                    SugarTextField(wifiIdentity, { wifiIdentity = it }, "Username / Identity")
                }
                val isSavedPw = !chooseOtherNetwork &&
                    selectedSSID == (state.settings["wifi_ssid"] as? String) &&
                    state.settings[if (wifiEnterprise) "wifi_eap_password_configured" else "wifi_password_configured"] == true
                SugarPasswordField(wifiPassword, { wifiPassword = it }, "Password", isSavedOnClock = isSavedPw)
                if (!joiningWiFi) state.wifiJoinUnavailableReason?.let {
                    Text(it, fontSize = 13.sp, color = palette.secondary)
                }
                if (wifiError.isNotEmpty()) {
                    Text(wifiError, fontSize = 13.sp, color = palette.dangerRed, textAlign = TextAlign.Center)
                }
                SugarButton(
                    text = if (joiningWiFi) "Joining…" else "Join network",
                    loading = joiningWiFi,
                    enabled = state.canSubmitWiFi(targetSSID(), joiningWiFi),
                    onClick = { scope.launch { joinSelectedWiFi() } },
                )
            }
        }
    }

    if (showManualIPSheet) {
        val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
        ModalBottomSheet(
            onDismissRequest = { if (!checkingManualHost) showManualIPSheet = false },
            sheetState = sheetState,
            containerColor = palette.background,
            shape = RoundedCornerShape(topStart = 28.dp, topEnd = 28.dp),
        ) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .navigationBarsPadding()
                    .padding(horizontal = 24.dp)
                    .padding(bottom = 28.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                Text("Enter clock address", fontSize = 22.sp, fontWeight = FontWeight.ExtraBold, color = palette.text)
                Text("Use a private IP or .local name. The clock connects over HTTP on your Wi-Fi.", color = palette.secondary)
                SugarTextField(manualHost, { manualHost = it }, "192.168.1.50", keyboardType = KeyboardType.Uri)
                if (manualHostError.isNotEmpty()) {
                    Text(manualHostError, fontSize = 13.sp, color = palette.dangerRed)
                }
                SugarButton(
                    text = if (checkingManualHost) "Checking…" else "Connect",
                    loading = checkingManualHost,
                    enabled = !checkingManualHost && manualHost.trim().isNotEmpty(),
                    onClick = {
                        scope.launch {
                            val net = coordinator.localNetwork ?: return@launch
                            val host = LocalClockIdentity.normalizedHost(manualHost)
                            if (host == null) {
                                manualHostError = "Enter a private IP address like 192.168.1.50 or a name like clock.local."
                                return@launch
                            }
                            checkingManualHost = true
                            manualHostError = ""
                            val candidate = net.probe(host)
                            checkingManualHost = false
                            if (candidate == null) {
                                manualHostError = "No SugarClock answered at $host."
                                return@launch
                            }
                            showManualIPSheet = false
                            localCandidates = listOf(candidate)
                            selectedLocalId = candidate.identity
                            addSelectedLocalClock()
                        }
                    },
                )
            }
        }
    }
}

@Composable
private fun OnboardingHeroArt(
    screen: OnboardingStep,
    selectedSource: Int,
    flashToken: Int,
    playingAlarmSound: Boolean,
    useMMOL: Boolean,
) {
    val palette = SugarTheme.colors
    when (screen) {
        OnboardingStep.WELCOME -> {
            SparkleOverlay(dense = false)
            PixelMatrixPreview("118 >", modifier = Modifier.width(274.dp), elevatedShadow = true)
        }
        OnboardingStep.PLUG_IN -> {
            Box(
                modifier = Modifier.size(276.dp).border(1.5.dp, Color.White.copy(alpha = 0.14f), CircleShape),
            )
            PixelMatrixPreview("SETUP", animation = LedAnimation.BLINK, modifier = Modifier.width(274.dp), elevatedShadow = true)
        }
        OnboardingStep.FOUND_BLUETOOTH -> {
            RadarRings()
            PixelMatrixPreview("PAIR", animation = LedAnimation.BLINK, modifier = Modifier.width(274.dp), elevatedShadow = true)
        }
        OnboardingStep.FOUND_WIFI -> {
            RadarRings()
            PixelMatrixPreview("118 >", modifier = Modifier.width(274.dp), elevatedShadow = true)
        }
        OnboardingStep.ENTER_CODE -> {
            Box(
                modifier = Modifier.size(286.dp).border(1.5.dp, Color.White.copy(alpha = 0.15f), CircleShape),
            )
            PixelMatrixPreview("482910", modifier = Modifier.width(292.dp), elevatedShadow = true)
        }
        OnboardingStep.FAILED_PAIR -> {
            PixelMatrixPreview("PAIR", animation = LedAnimation.DIM, modifier = Modifier.width(274.dp), elevatedShadow = true)
        }
        OnboardingStep.SAY_HI -> {
            SparkleOverlay(dense = false)
            PixelMatrixPreview("HI!", animation = LedAnimation.FLASH, flashToken = flashToken, modifier = Modifier.width(274.dp), elevatedShadow = true)
        }
        OnboardingStep.ROOM -> {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                PixelMatrixPreview("HI!", modifier = Modifier.width(196.dp), elevatedShadow = true)
                Box(
                    modifier = Modifier
                        .offset(y = (-2).dp)
                        .size(230.dp, 10.dp)
                        .clip(RoundedCornerShape(6.dp))
                        .background(Color.White.copy(alpha = 0.28f)),
                )
                Row(modifier = Modifier.width(178.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                    Box(modifier = Modifier.size(5.dp, 14.dp).background(Color.White.copy(alpha = 0.18f)))
                    Box(modifier = Modifier.size(5.dp, 14.dp).background(Color.White.copy(alpha = 0.18f)))
                }
            }
        }
        OnboardingStep.WIFI -> SugarHeroBadge(icon = Icons.Rounded.Wifi, color = palette.accent, size = 86.dp, iconSize = 36.dp)
        OnboardingStep.SOURCE -> SugarHeroBadge(icon = Icons.Rounded.MonitorHeart, color = palette.accent, size = 86.dp, iconSize = 34.dp)
        OnboardingStep.SIGN_IN -> {
            Box(contentAlignment = Alignment.BottomEnd) {
                Surface(modifier = Modifier.size(86.dp).shadow(12.dp, CircleShape), shape = CircleShape, color = Color.White) {
                    Box(contentAlignment = Alignment.Center) { SourceBrandMark(selectedSource, 48.dp) }
                }
                Box(
                    modifier = Modifier
                        .offset(x = 3.dp, y = 2.dp)
                        .size(30.dp)
                        .clip(CircleShape)
                        .background(palette.dockBackground)
                        .border(3.dp, palette.heroGreen, CircleShape),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(Icons.Rounded.Lock, contentDescription = null, tint = Color.White, modifier = Modifier.size(14.dp))
                }
            }
        }
        OnboardingStep.ALARMS -> {
            if (playingAlarmSound) RadarRings()
            PixelMatrixPreview(
                text = if (useMMOL) "3.1 v" else "55 v",
                tone = LedTone.LOW,
                animation = if (playingAlarmSound) LedAnimation.FLASH else LedAnimation.BLINK,
                flashToken = flashToken,
                modifier = Modifier.width(224.dp),
                elevatedShadow = true,
            )
        }
        OnboardingStep.DONE -> {
            SparkleOverlay(dense = true)
            PixelMatrixPreview("118 >", modifier = Modifier.width(266.dp), elevatedShadow = true)
        }
    }
}

@Composable
private fun OnboardingHeading(
    title: String,
    subtitle: String? = null,
    subtitlePrefix: String? = null,
    subtitleBold: String? = null,
    subtitleTrailing: String? = null,
    compact: Boolean = false,
) {
    val palette = SugarTheme.colors
    Column(
        modifier = Modifier.fillMaxWidth(),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(
            text = title,
            fontSize = if (compact) 26.sp else 30.sp,
            lineHeight = if (compact) 32.sp else 36.sp,
            fontWeight = FontWeight.ExtraBold,
            color = palette.text,
            textAlign = TextAlign.Center,
        )
        if (subtitlePrefix != null && subtitleBold != null) {
            Text(
                text = buildAnnotatedString {
                    append(subtitlePrefix)
                    withStyle(SpanStyle(fontWeight = FontWeight.SemiBold, color = palette.text)) {
                        append(subtitleBold)
                    }
                    append(subtitleTrailing ?: "")
                },
                fontSize = 17.sp,
                color = palette.secondary,
                textAlign = TextAlign.Center,
            )
        } else if (subtitle != null) {
            Text(
                text = subtitle,
                fontSize = 17.sp,
                color = palette.secondary,
                textAlign = TextAlign.Center,
            )
        }
    }
}

@Composable
private fun OnboardingStatusChip(spinning: Boolean, text: String) {
    val palette = SugarTheme.colors
    Row(
        modifier = Modifier
            .clip(CircleShape)
            .background(palette.surface)
            .padding(horizontal = 18.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        if (spinning) {
            CircularProgressIndicator(modifier = Modifier.size(16.dp), strokeWidth = 2.dp, color = palette.accent)
        }
        Text(text, fontSize = 15.sp, fontWeight = FontWeight.Medium, color = palette.secondary)
    }
}

@Composable
private fun RecapRow(label: String, value: String) {
    val palette = SugarTheme.colors
    Row(
        modifier = Modifier.fillMaxWidth().padding(vertical = 13.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(label, fontSize = 15.sp, color = palette.secondary, modifier = Modifier.weight(1f))
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(value, fontSize = 15.sp, fontWeight = FontWeight.Medium, color = palette.text)
            Icon(Icons.Rounded.Check, contentDescription = null, tint = palette.accent, modifier = Modifier.size(16.dp))
        }
    }
}

@Composable
private fun RadarRings() {
    val transition = rememberInfiniteTransition(label = "radar")
    val p0 by transition.animateFloat(0f, 1f, infiniteRepeatable(tween(2600, easing = LinearEasing)), label = "r0")
    val p1 = (p0 + 0.33f) % 1f
    val p2 = (p0 + 0.66f) % 1f
    Box(contentAlignment = Alignment.Center) {
        for (p in listOf(p0, p1, p2)) {
            val scale = 0.62f + p * 0.76f
            val alpha = (1f - p) * 0.85f
            Box(
                modifier = Modifier
                    .size(210.dp)
                    .scale(scale)
                    .alpha(alpha)
                    .border(1.5.dp, Color.White.copy(alpha = 0.25f), CircleShape),
            )
        }
    }
}

@Composable
private fun SparkleOverlay(dense: Boolean) {
    val palette = SugarTheme.colors
    val transition = rememberInfiniteTransition(label = "sparkles")
    val t by transition.animateFloat(
        initialValue = 0f,
        targetValue = (2.0 * PI).toFloat(),
        animationSpec = infiniteRepeatable(tween(5000, easing = LinearEasing), RepeatMode.Restart),
        label = "sparklePhase",
    )
    data class Spec(val x: Float, val y: Float, val size: Float, val star: Boolean, val color: Color, val phase: Float)
    val base = listOf(
        Spec(-124f, -74f, 20f, true, palette.ledSun, 0f),
        Spec(122f, -88f, 15f, true, palette.ledSun, 1.3f),
        Spec(126f, 72f, 22f, true, palette.ledSun, 2.6f),
        Spec(-130f, 80f, 13f, true, palette.ledSun, 3.9f),
        Spec(-92f, -42f, 8f, false, Color.White.copy(alpha = 0.55f), 0.8f),
        Spec(96f, -46f, 7f, false, palette.ledSun, 2.1f),
        Spec(-86f, 66f, 7f, false, palette.ledMint, 3.3f),
        Spec(84f, 74f, 10f, false, Color.White.copy(alpha = 0.45f), 4.7f),
    )
    val specs = if (dense) base + listOf(
        Spec(-4f, -102f, 12f, true, Color.White, 1.7f),
        Spec(-54f, -86f, 6f, false, palette.ledSun, 4.2f),
        Spec(56f, -84f, 7f, false, Color.White.copy(alpha = 0.6f), 5.3f),
    ) else base

    Box(contentAlignment = Alignment.Center) {
        for (s in specs) {
            val wave = sin(t + s.phase)
            val cosW = cos(t + s.phase)
            val twinkle = 0.5f + 0.5f * sin(t * 2f + s.phase)
            Box(
                modifier = Modifier
                    .offset(x = (s.x + cosW * 3.5f).dp, y = (s.y + wave * 5f).dp)
                    .scale(0.78f + 0.35f * twinkle)
                    .alpha(0.6f + 0.4f * twinkle)
                    .rotate(wave * 16f)
                    .size(s.size.dp),
            ) {
                if (s.star) {
                    Canvas(modifier = Modifier.fillMaxSize()) {
                        val w = size.width; val h = size.height
                        val cx = w / 2f; val cy = h / 2f
                        val p = Path().apply {
                            moveTo(cx, 0f)
                            quadraticTo(cx + w * 0.08f, cy - h * 0.08f, w, cy)
                            quadraticTo(cx + w * 0.08f, cy + h * 0.08f, cx, h)
                            quadraticTo(cx - w * 0.08f, cy + h * 0.08f, 0f, cy)
                            quadraticTo(cx - w * 0.08f, cy - h * 0.08f, cx, 0f)
                            close()
                        }
                        drawPath(p, s.color)
                    }
                } else {
                    Box(modifier = Modifier.fillMaxSize().clip(RoundedCornerShape(2.dp)).background(s.color))
                }
            }
        }
    }
}
