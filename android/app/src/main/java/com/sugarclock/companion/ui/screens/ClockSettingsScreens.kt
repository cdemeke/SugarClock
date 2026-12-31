package com.sugarclock.companion.ui.screens

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.background
import androidx.compose.foundation.border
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.HelpOutline
import androidx.compose.material.icons.rounded.ArrowCircleDown
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.MonitorHeart
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material.icons.rounded.VerifiedUser
import androidx.compose.material.icons.rounded.WbSunny
import androidx.compose.material.icons.rounded.Wifi
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.sugarclock.companion.core.ClockCoordinator
import com.sugarclock.companion.core.ClockState
import com.sugarclock.companion.core.ClockTimeZone
import com.sugarclock.companion.core.FriendlyLabels
import com.sugarclock.companion.core.NearbyNetwork
import com.sugarclock.companion.core.PixelPetArtwork
import com.sugarclock.companion.core.SecretChange
import com.sugarclock.companion.core.SettingsDraft
import com.sugarclock.companion.core.asDoubleOrNull
import com.sugarclock.companion.core.asIntOrNull
import com.sugarclock.companion.core.asStringMapOrNull
import com.sugarclock.companion.ui.components.ClockSettingsDockBar
import com.sugarclock.companion.ui.components.HeroStyle
import com.sugarclock.companion.ui.components.HeroTone
import com.sugarclock.companion.ui.components.LedTone
import com.sugarclock.companion.ui.components.OperationFeedbackBanner
import com.sugarclock.companion.ui.components.PixelMatrixPreview
import com.sugarclock.companion.ui.components.SecretPasswordSheet
import com.sugarclock.companion.ui.components.SugarButton
import com.sugarclock.companion.ui.components.SugarButtonVariant
import com.sugarclock.companion.ui.components.SugarChipPicker
import com.sugarclock.companion.ui.components.SugarDivider
import com.sugarclock.companion.ui.components.SugarGroup
import com.sugarclock.companion.ui.components.SugarHeroBadge
import com.sugarclock.companion.ui.components.SugarHeroIconButton
import com.sugarclock.companion.ui.components.SugarHeroShell
import com.sugarclock.companion.ui.components.SugarListRow
import com.sugarclock.companion.ui.components.SugarOptionCard
import com.sugarclock.companion.ui.components.SugarPasswordField
import com.sugarclock.companion.ui.components.SugarSectionHeader
import com.sugarclock.companion.ui.components.SugarSegmentedControl
import com.sugarclock.companion.ui.components.SugarStepper
import com.sugarclock.companion.ui.components.SugarSwitch
import com.sugarclock.companion.ui.components.SugarTextField
import com.sugarclock.companion.ui.components.SugarTheme
import kotlinx.coroutines.launch
import kotlin.math.roundToInt

// MARK: - 18. Clock Details (Clock Settings)

@Composable
fun ClockDetailsScreen(
    coordinator: ClockCoordinator,
    state: ClockState,
    onBack: () -> Unit,
    onOpenDisplay: () -> Unit,
    onOpenWiFi: () -> Unit,
    onOpenFirmware: () -> Unit,
    onOpenDiagnostics: () -> Unit,
    onOpenHelp: () -> Unit,
    onOpenAllSettings: () -> Unit,
    onClockRemoved: () -> Unit,
) {
    val palette = SugarTheme.colors
    val scope = rememberCoroutineScope()
    var renaming by remember { mutableStateOf(false) }
    var nickname by remember { mutableStateOf("") }
    var confirmingRemove by remember { mutableStateOf(false) }

    val clockName = state.selected?.nickname ?: "SugarClock"
    val firmwareVersion = (state.hello["firmware"] as? String) ?: "—"
    val brightnessPct = FriendlyLabels.formatBrightnessPct(state.draftInt("brightness", 100))
    val wifiSsid = (state.settings["wifi_ssid"] as? String)?.ifEmpty { "Not set" } ?: "Not set"
    val ota = state.status["ota"].asStringMapOrNull() ?: emptyMap()
    val otaAvailable = !((ota["available_version"] as? String).orEmpty().isEmpty())
    val diagnosticsHealthy = (state.status["wifi"] as? String)?.equals("CONNECTED", ignoreCase = true) == true &&
        (state.status["data_received"] != false)

    fun commitRename() {
        val trimmed = nickname.trim()
        if (trimmed.isNotEmpty()) {
            coordinator.renameSelected(trimmed)
            scope.launch { coordinator.syncSelectedDeviceName() }
        }
        renaming = false
    }

    SugarHeroShell(
        hero = HeroStyle.COMPACT,
        tone = HeroTone.NIGHT,
        showBack = true,
        onBack = onBack,
        heroArt = {
            PixelMatrixPreview(text = "118 >", tone = LedTone.ON, modifier = Modifier.width(236.dp))
        },
        topRight = {
            if (state.supportsIdentify && state.canSend) {
                SugarHeroIconButton(
                    icon = Icons.Rounded.AutoAwesome,
                    contentDescription = "Blink clock",
                    onClick = { scope.launch { coordinator.identifyClock() } },
                )
            }
        },
        bottomDock = { ClockSettingsDockBar(coordinator = coordinator, state = state) },
    ) {
        if (renaming) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(56.dp)
                    .clip(RoundedCornerShape(16.dp))
                    .background(palette.card)
                    .border(2.dp, palette.accent, RoundedCornerShape(16.dp))
                    .padding(horizontal = 16.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                BasicTextField(
                    value = nickname,
                    onValueChange = { nickname = it },
                    singleLine = true,
                    textStyle = TextStyle(fontSize = 17.sp, fontWeight = FontWeight.Medium, color = palette.text),
                    cursorBrush = SolidColor(palette.accent),
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
                    keyboardActions = KeyboardActions(onDone = { commitRename() }),
                    modifier = Modifier.weight(1f),
                )
                Box(
                    modifier = Modifier
                        .size(34.dp)
                        .clip(CircleShape)
                        .background(palette.accent)
                        .clickable { commitRename() },
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(Icons.Rounded.Check, contentDescription = "Save name", tint = Color.White, modifier = Modifier.size(18.dp))
                }
            }
        } else {
            Column(
                modifier = Modifier.fillMaxWidth(),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text(clockName, fontSize = 28.sp, fontWeight = FontWeight.ExtraBold, color = palette.text)
                    Box(
                        modifier = Modifier
                            .size(32.dp)
                            .clip(CircleShape)
                            .background(palette.surface)
                            .clickable {
                                nickname = clockName
                                renaming = true
                            },
                        contentAlignment = Alignment.Center,
                    ) {
                        Icon(Icons.Rounded.Edit, contentDescription = "Rename clock", tint = palette.secondary, modifier = Modifier.size(16.dp))
                    }
                }
                Text("Firmware $firmwareVersion", fontSize = 15.sp, color = palette.secondary)
            }
        }

        SugarGroup {
            SugarListRow(icon = Icons.Rounded.WbSunny, title = "Display", value = brightnessPct, showChevron = true, onClick = onOpenDisplay)
            SugarDivider(inset = 60.dp)
            SugarListRow(icon = Icons.Rounded.Wifi, title = "Wi-Fi", value = wifiSsid, showChevron = true, onClick = onOpenWiFi)
        }

        SugarGroup {
            SugarListRow(
                icon = Icons.Rounded.ArrowCircleDown,
                title = "Updates",
                value = when {
                    state.hello.isEmpty() -> "—"
                    !state.supportsUpdateRequests -> "Web page"
                    otaAvailable -> "Available"
                    else -> "Up to date"
                },
                valueColor = palette.accent,
                showChevron = true,
                onClick = onOpenFirmware,
            )
            SugarDivider(inset = 60.dp)
            SugarListRow(
                icon = Icons.Rounded.MonitorHeart,
                title = "Check connection",
                value = if (diagnosticsHealthy) "All good" else "Check",
                valueColor = if (diagnosticsHealthy) palette.accent else palette.amberText,
                showChevron = true,
                onClick = onOpenDiagnostics,
            )
            SugarDivider(inset = 60.dp)
            SugarListRow(icon = Icons.AutoMirrored.Rounded.HelpOutline, title = "Help", showChevron = true, onClick = onOpenHelp)
        }

        SugarGroup {
            SugarListRow(icon = Icons.Rounded.Tune, title = "All settings", showChevron = true, onClick = onOpenAllSettings)
        }

        val current = state.selected
        if (current != null) {
            SugarGroup {
                SugarListRow(
                    icon = Icons.Rounded.Delete,
                    title = "Remove this clock",
                    destructive = true,
                    onClick = if (state.canChooseAnotherClock) ({ confirmingRemove = true }) else null,
                )
            }
            if (confirmingRemove) {
                AlertDialog(
                    onDismissRequest = { confirmingRemove = false },
                    containerColor = palette.card,
                    title = { Text("Remove ${current.nickname}?", fontWeight = FontWeight.Bold, color = palette.text) },
                    text = {
                        Text(
                            "Your clock’s Wi-Fi and blood sugar settings stay on the clock. You can add it again anytime.",
                            color = palette.secondary,
                        )
                    },
                    confirmButton = {
                        TextButton(
                            onClick = {
                                confirmingRemove = false
                                coordinator.remove(current)
                                onClockRemoved()
                            }
                        ) { Text("Remove from this phone", color = palette.dangerRed, fontWeight = FontWeight.SemiBold) }
                    },
                    dismissButton = {
                        TextButton(onClick = { confirmingRemove = false }) { Text("Cancel", color = palette.secondary) }
                    },
                )
            }
        }
    }
}

// MARK: - 15. Wi-Fi, 16. Work Wi-Fi & 17. Nearby Networks Sheet

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun WiFiScreen(
    coordinator: ClockCoordinator,
    state: ClockState,
    onBack: () -> Unit,
) {
    val palette = SugarTheme.colors
    val scope = rememberCoroutineScope()

    var ssid by remember { mutableStateOf((state.settings["wifi_ssid"] as? String) ?: "") }
    var password by remember { mutableStateOf("") }
    var identity by remember { mutableStateOf((state.settings["wifi_identity"] as? String) ?: "") }
    val anonymous = remember { (state.settings["wifi_anon_identity"] as? String) ?: "" }
    var security by remember { mutableIntStateOf(state.settings["wifi_security"].asIntOrNull() ?: 0) }
    var eap by remember { mutableIntStateOf(state.settings["wifi_eap_method"].asIntOrNull() ?: 0) }
    var secretAction by remember { mutableIntStateOf(0) }
    var validateCA by remember { mutableStateOf(state.settings["wifi_validate_ca"] == true) }
    var showingNetworks by remember { mutableStateOf(false) }
    var showingPasswordSheet by remember { mutableStateOf(false) }
    var showingManualSheet by remember { mutableStateOf(false) }
    var testing by remember { mutableStateOf(false) }

    val currentSsid = (state.settings["wifi_ssid"] as? String) ?: ""
    val wifiConnected = (state.status["wifi"] as? String)?.equals("CONNECTED", ignoreCase = true) == true
    val pwSaved = state.settings[(if (security == 1) "wifi_eap_password" else "wifi_password") + "_configured"] == true
    val signalSummary = if (!wifiConnected) "Saved network" else {
        val rssi = state.status["wifi_rssi"].asIntOrNull()
        when {
            rssi == null -> "Connected"
            rssi >= -60 -> "Connected · strong signal"
            rssi >= -75 -> "Connected · good signal"
            else -> "Connected · weak signal"
        }
    }

    fun join() {
        if (!coordinator.state.value.canSubmitWiFi(ssid, testing)) return
        val patch = LinkedHashMap<String, Any?>()
        patch["wifi_ssid"] = ssid
        patch["wifi_security"] = security
        if (security == 1) {
            patch["wifi_eap_method"] = eap
            patch["wifi_identity"] = identity
            patch["wifi_anon_identity"] = anonymous
            patch["wifi_validate_ca"] = validateCA
        }
        val action: SecretChange = when {
            secretAction == 2 -> SecretChange.Clear
            password.isNotEmpty() || secretAction == 1 -> SecretChange.Replace(password)
            else -> SecretChange.Unchanged
        }
        action.applyTo(patch, if (security == 1) "wifi_eap_password" else "wifi_password")
        testing = true
        scope.launch {
            try {
                if (coordinator.command("wifi.trial", mapOf("patch" to patch))) {
                    password = ""
                    secretAction = 0
                }
            } finally {
                testing = false
            }
        }
    }

    SugarHeroShell(
        hero = HeroStyle.COMPACT,
        tone = HeroTone.GREEN,
        showBack = true,
        onBack = onBack,
        heroArt = { SugarHeroBadge(icon = Icons.Rounded.Wifi, color = palette.accent) },
        actions = {
            if (security == 0) {
                SugarButton(
                    text = "Change network",
                    variant = SugarButtonVariant.SECONDARY,
                    onClick = { showingNetworks = true },
                )
            } else {
                SugarButton(
                    text = if (testing) "Testing…" else "Test and save",
                    loading = testing,
                    enabled = state.canSubmitWiFi(ssid, testing),
                    onClick = { join() },
                )
            }
        },
    ) {
        Text("Wi-Fi", fontSize = 28.sp, fontWeight = FontWeight.ExtraBold, color = palette.text)

        SugarSegmentedControl(
            options = listOf(0 to "Home", 1 to "Work or school"),
            selection = security,
            onSelect = { security = it },
        )

        if (security == 0) {
            SugarGroup {
                SugarListRow(
                    icon = Icons.Rounded.Wifi,
                    title = ssid.ifEmpty { "No network saved" },
                    subtitle = if (ssid.isEmpty()) "Tap Change network below" else signalSummary,
                    subtitleColor = if (wifiConnected && ssid == currentSsid) palette.accent else palette.secondary,
                )
                SugarDivider(inset = 60.dp)
                SugarListRow(
                    icon = Icons.Rounded.Lock,
                    title = "Password",
                    value = when {
                        password.isNotEmpty() -> "Ready to join"
                        pwSaved && ssid == currentSsid -> "Saved"
                        secretAction == 2 -> "Open"
                        else -> "Enter"
                    },
                    showChevron = true,
                    onClick = { showingPasswordSheet = true },
                )
            }

            if (ssid != currentSsid || password.isNotEmpty() || secretAction == 2) {
                SugarButton(
                    text = if (testing) "Testing…" else "Test and save",
                    loading = testing,
                    enabled = state.canSubmitWiFi(ssid, testing),
                    onClick = { join() },
                )
            }

            Text(
                text = "SugarClock joins 2.4 GHz networks.",
                fontSize = 14.sp,
                color = palette.secondary,
                textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth(),
            )
        } else {
            SugarGroup {
                SugarListRow(
                    icon = Icons.Rounded.Wifi,
                    title = ssid.ifEmpty { "Choose network" },
                    subtitle = "Needs your work or school login",
                    showChevron = true,
                    onClick = { showingNetworks = true },
                )
            }

            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                SugarSectionHeader("Sign-in method")
                SugarChipPicker(
                    options = listOf(0 to "PEAP", 1 to "TTLS"),
                    selection = eap,
                    onSelect = { eap = it },
                )
            }

            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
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
                    Text("Username", fontSize = 15.sp, color = palette.secondary)
                    Box(modifier = Modifier.weight(1f), contentAlignment = Alignment.CenterEnd) {
                        if (identity.isEmpty()) {
                            Text("name@school.edu", fontSize = 16.5.sp, color = palette.secondary.copy(alpha = 0.65f))
                        }
                        BasicTextField(
                            value = identity,
                            onValueChange = { identity = it },
                            singleLine = true,
                            textStyle = TextStyle(fontSize = 16.5.sp, color = palette.text, textAlign = TextAlign.End),
                            cursorBrush = SolidColor(palette.accent),
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }
                }

                SugarGroup {
                    SugarListRow(
                        icon = Icons.Rounded.Lock,
                        title = "Password",
                        value = when {
                            password.isNotEmpty() -> "Entered"
                            pwSaved -> "Saved"
                            else -> "Enter"
                        },
                        showChevron = true,
                        onClick = { showingPasswordSheet = true },
                    )
                    SugarDivider(inset = 60.dp)
                    SugarListRow(icon = Icons.Rounded.VerifiedUser, title = "Check server certificate") {
                        SugarSwitch(checked = validateCA, onCheckedChange = { validateCA = it })
                    }
                }
            }
        }

        if (!testing) state.wifiJoinUnavailableReason?.let {
            Text(it, fontSize = 13.sp, color = palette.secondary)
        }
        OperationFeedbackBanner(coordinator = coordinator, state = state)
    }

    if (showingNetworks) {
        NearbyNetworksSheet(
            coordinator = coordinator,
            state = state,
            currentSsid = ssid,
            onDismiss = { showingNetworks = false },
            onSelect = { net ->
                val changed = ssid != net.ssid || security != (if (net.enterprise) 1 else 0)
                ssid = net.ssid
                security = if (net.enterprise) 1 else 0
                if (changed || net.open) {
                    password = ""
                    val origSec = state.settings["wifi_security"].asIntOrNull() ?: 0
                    secretAction = if (net.open) 2 else if (ssid == currentSsid && security == origSec) 0 else 1
                }
                showingNetworks = false
                if (!net.open && net.ssid != currentSsid) showingPasswordSheet = true
            },
            onManual = {
                showingNetworks = false
                showingManualSheet = true
            },
        )
    }

    if (showingPasswordSheet) {
        SecretPasswordSheet(
            title = if (ssid.isEmpty()) "Wi-Fi password" else "$ssid password",
            isSaved = pwSaved && ssid == currentSsid && password.isEmpty(),
            placeholder = "Wi-Fi password",
            onDismiss = { showingPasswordSheet = false },
            onSave = { newPw ->
                password = newPw
                secretAction = 1
                if (security == 0 && ssid.isNotEmpty() && state.canSend) join()
            },
            onRemove = if (security == 0) ({
                password = ""
                secretAction = 2
            }) else null,
        )
    }

    if (showingManualSheet) {
        ManualWiFiSheet(
            onDismiss = { showingManualSheet = false },
            onJoin = { name, pw ->
                ssid = name
                password = pw
                secretAction = if (pw.isEmpty()) 2 else 1
                showingManualSheet = false
                if (state.canSend) join()
            },
        )
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun NearbyNetworksSheet(
    coordinator: ClockCoordinator,
    state: ClockState,
    currentSsid: String,
    onDismiss: () -> Unit,
    onSelect: (NearbyNetwork) -> Unit,
    onManual: () -> Unit,
) {
    val palette = SugarTheme.colors
    var results by remember { mutableStateOf<List<NearbyNetwork>>(emptyList()) }
    var searched by remember { mutableStateOf(false) }
    var message by remember { mutableStateOf("") }
    var searchId by remember { mutableIntStateOf(0) }
    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)

    LaunchedEffect(searchId) {
        searched = false
        message = ""
        if (!state.canSend) return@LaunchedEffect
        val cached = coordinator.loadCachedWiFiNetworks()
        if (cached.isNotEmpty()) results = NearbyNetwork.sorted(cached)
        if (coordinator.scanWiFi()) {
            val merged = ClockCoordinator.mergeWiFiNetworks(coordinator.state.value.networks, cached)
            results = NearbyNetwork.sorted(merged)
            searched = true
        } else {
            message = coordinator.state.value.wifiScanMessage
        }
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
                .verticalScroll(rememberScrollState())
                .navigationBarsPadding()
                .padding(horizontal = 24.dp)
                .padding(bottom = 28.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Text("Nearby networks", fontSize = 24.sp, fontWeight = FontWeight.ExtraBold, color = palette.text)

            if (state.scanningWiFi && results.isEmpty()) {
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
                    Text("Searching for 2.4 GHz networks…", fontSize = 15.sp, color = palette.secondary)
                }
            } else {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    for (net in results) {
                        SugarOptionCard(
                            title = net.ssid,
                            subtitle = if (net.open) "Open network" else if (net.enterprise) "Work or school" else null,
                            selected = net.ssid == currentSsid,
                            trailingLock = !net.open,
                            onClick = { onSelect(net) },
                        ) {
                            Icon(Icons.Rounded.Wifi, contentDescription = null, tint = palette.text, modifier = Modifier.size(20.dp))
                        }
                    }
                }
                if (message.isNotEmpty()) {
                    Text(message, fontSize = 13.sp, color = palette.secondary, textAlign = TextAlign.Center)
                } else if (searched && results.isEmpty()) {
                    Text("No 2.4 GHz networks found nearby.", fontSize = 15.sp, color = palette.secondary)
                }
            }

            Row(
                modifier = Modifier
                    .clickable(enabled = state.canSend && !state.scanningWiFi) { searchId += 1 }
                    .padding(8.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Icon(Icons.Rounded.Refresh, contentDescription = null, tint = palette.accent, modifier = Modifier.size(18.dp))
                Text("Search again", fontSize = 15.sp, fontWeight = FontWeight.SemiBold, color = palette.accent)
            }

            SugarButton(
                text = "Other network…",
                variant = SugarButtonVariant.TERTIARY,
                onClick = onManual,
            )
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ManualWiFiSheet(
    onDismiss: () -> Unit,
    onJoin: (String, String) -> Unit,
) {
    val palette = SugarTheme.colors
    var ssid by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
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
                .navigationBarsPadding()
                .padding(horizontal = 24.dp)
                .padding(bottom = 28.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Text("Join another network", fontSize = 24.sp, fontWeight = FontWeight.ExtraBold, color = palette.text)
            Text("Type its name and password.", fontSize = 15.sp, color = palette.secondary)
            SugarTextField(value = ssid, onValueChange = { ssid = it }, placeholder = "Network name")
            SugarPasswordField(value = password, onValueChange = { password = it }, placeholder = "Password (leave blank if open)")
            SugarButton(
                text = "Join network",
                enabled = ssid.trim().isNotEmpty(),
                onClick = { onJoin(ssid.trim(), password) },
            )
        }
    }
}

// MARK: - 21. Updates (Firmware)

@Composable
fun FirmwareScreen(
    coordinator: ClockCoordinator,
    state: ClockState,
    onBack: () -> Unit,
) {
    val palette = SugarTheme.colors
    val scope = rememberCoroutineScope()
    var checking by remember { mutableStateOf(false) }

    val ota = state.status["ota"].asStringMapOrNull() ?: emptyMap()
    val currentVersion = (ota["current_version"] as? String)?.takeIf { it.isNotEmpty() }
        ?: (state.hello["firmware"] as? String) ?: "—"
    val availableVersion = (ota["available_version"] as? String)?.takeIf { it.isNotEmpty() && it != currentVersion }
    val autoUpdate = state.draftBool("auto_update_enabled", true)
    val updateHour = state.draftInt("auto_update_hour", 3)

    fun formatHour(h: Int): String {
        val h12 = if (h % 12 == 0) 12 else h % 12
        return "$h12 ${if (h < 12) "AM" else "PM"}"
    }

    SugarHeroShell(
        hero = HeroStyle.COMPACT,
        tone = HeroTone.NIGHT,
        showBack = true,
        onBack = onBack,
        heroArt = { PixelMatrixPreview(text = currentVersion, tone = LedTone.ON, modifier = Modifier.width(244.dp)) },
        bottomDock = { ClockSettingsDockBar(coordinator = coordinator, state = state) },
        actions = actions@{
            if (state.hello.isEmpty()) return@actions
            if (!state.supportsUpdateRequests) {
                Text(
                    "Open the clock’s local web page to check for updates or install one.",
                    color = palette.secondary,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.fillMaxWidth(),
                )
            } else if (availableVersion != null) {
                SugarButton(
                    text = "Install update",
                    enabled = state.canSend,
                    onClick = { scope.launch { coordinator.command("ota.install") } },
                )
            } else {
                SugarButton(
                    text = if (checking) "Checking…" else "Check now",
                    variant = SugarButtonVariant.SECONDARY,
                    leadingIcon = Icons.Rounded.Refresh,
                    loading = checking,
                    enabled = state.canSend && !checking,
                    onClick = {
                        checking = true
                        scope.launch {
                            coordinator.command("ota.check")
                            checking = false
                        }
                    },
                )
            }
        },
    ) {
        Column(
            modifier = Modifier.fillMaxWidth(),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Text(
                text = when {
                    state.hello.isEmpty() -> "Connect to check for updates"
                    !state.supportsUpdateRequests -> "Clock firmware"
                    availableVersion == null -> "You’re up to date"
                    else -> "Update available"
                },
                fontSize = 28.sp,
                fontWeight = FontWeight.ExtraBold,
                color = palette.text,
                textAlign = TextAlign.Center,
            )
            if (state.hello.isEmpty()) return@Column
            Text(
                text = if (state.supportsUpdateRequests && availableVersion != null) {
                    "Version $availableVersion ready to install"
                } else {
                    "Version $currentVersion"
                },
                fontSize = 16.sp,
                color = palette.secondary,
            )
        }

        if (state.hello.isEmpty()) return@SugarHeroShell
        val progress = ota["progress"].asIntOrNull() ?: 0
        if (progress > 0) {
            LinearProgressIndicator(
                progress = { (progress / 100f).coerceIn(0f, 1f) },
                color = palette.accent,
                trackColor = palette.border,
                modifier = Modifier.fillMaxWidth().clip(CircleShape),
            )
        }
        val deferral = ota["deferral"] as? String
        if (!deferral.isNullOrEmpty()) {
            Text(deferral, fontSize = 13.sp, color = palette.amberText, textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth())
        }
        val error = ota["error"] as? String
        if (!error.isNullOrEmpty()) {
            Text(error, fontSize = 13.sp, color = palette.dangerRed, textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth())
        }

        if (state.hasField("auto_update_enabled")) {
            SugarGroup {
                SugarListRow(icon = Icons.Rounded.ArrowCircleDown, title = "Update automatically") {
                    SugarSwitch(
                        checked = autoUpdate,
                        onCheckedChange = { coordinator.updateDraftBool(it, "auto_update_enabled") },
                        enabled = state.canEditSettingsDraft,
                    )
                }
                if (autoUpdate && state.hasField("auto_update_hour")) {
                    SugarDivider(inset = 60.dp)
                    SugarListRow(icon = Icons.Rounded.Schedule, title = "Install at") {
                        SugarStepper(
                            valueText = formatHour(updateHour),
                            canDecrease = updateHour > 0 && state.canEditSettingsDraft,
                            canIncrease = updateHour < 23 && state.canEditSettingsDraft,
                            onDecrease = { coordinator.updateDraftInt(maxOf(0, updateHour - 1), "auto_update_hour") },
                            onIncrease = { coordinator.updateDraftInt(minOf(23, updateHour + 1), "auto_update_hour") },
                        )
                    }
                }
            }
        }

        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.Center,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(Icons.Rounded.VerifiedUser, contentDescription = null, tint = palette.accent, modifier = Modifier.size(18.dp))
            Spacer(Modifier.width(8.dp))
            Text("Updates are signed and checked by the clock.", fontSize = 14.sp, color = palette.secondary)
        }

        OperationFeedbackBanner(coordinator = coordinator, state = state)
    }
}

// MARK: - 22. Check Connection & 23. Problem Found (Diagnostics)

@Composable
fun DiagnosticsScreen(
    coordinator: ClockCoordinator,
    state: ClockState,
    onBack: () -> Unit,
    onOpenWiFi: () -> Unit,
    onOpenBloodSugar: () -> Unit,
    onOpenHelp: () -> Unit,
) {
    val palette = SugarTheme.colors
    val scope = rememberCoroutineScope()
    var showTech by remember { mutableStateOf(false) }
    var checking by remember { mutableStateOf(false) }

    val ssid = (state.settings["wifi_ssid"] as? String)?.ifEmpty { "Wi-Fi" } ?: "Wi-Fi"
    val wifiOK = (state.status["wifi"] as? String)?.equals("CONNECTED", ignoreCase = true) == true
    val dnsOK = state.status["internet_dns"].asIntOrNull() == 1
    val providerOK = state.status["provider_reachable"].asIntOrNull() == 1 || state.status["data_received"] == true
    val dataOK = state.status["data_received"] == true
    val hasProblem = !wifiOK || !dnsOK || !providerOK || !dataOK
    val sourceName = mapOf(1 to "Dexcom", 3 to "FreeStyle Libre", 2 to "Demo", 0 to "Nightscout")[
        state.settings["data_source"].asIntOrNull() ?: 1
    ] ?: "Provider"

    val readingAgeText = run {
        val age = state.status["data_age_ms"].asDoubleOrNull()
        if (age != null && age >= 0 && age < 4_000_000_000.0) {
            "${maxOf(1, (age / 60_000.0).roundToInt())} min ago"
        } else if (dataOK) "Just now" else "No reading yet"
    }

    val (problemTitle, problemSubtitle) = when {
        !wifiOK -> "Wi-Fi isn’t connected" to "Your clock can’t reach $ssid."
        !dnsOK -> "No internet connection" to "Your clock is on Wi-Fi, but can’t reach the internet."
        else -> "Readings stopped" to "$sourceName isn’t returning a reading."
    }

    fun runCheck() {
        checking = true
        scope.launch {
            coordinator.perform { coordinator.refresh() }
            checking = false
        }
    }

    SugarHeroShell(
        hero = HeroStyle.COMPACT,
        tone = if (hasProblem) HeroTone.NIGHT else HeroTone.GREEN,
        showBack = true,
        onBack = onBack,
        heroArt = {
            SugarHeroBadge(
                icon = if (hasProblem) Icons.Rounded.ErrorOutline else Icons.Rounded.Check,
                color = if (hasProblem) palette.dangerRed else palette.accent,
            )
        },
        actions = {
            if (hasProblem) {
                SugarButton(
                    text = if (!wifiOK) "Check Wi-Fi settings" else "Sign in to $sourceName again",
                    onClick = if (!wifiOK) onOpenWiFi else onOpenBloodSugar,
                )
                SugarButton(
                    text = if (checking) "Checking…" else "Run the check again",
                    variant = SugarButtonVariant.TERTIARY,
                    enabled = state.canSend && !checking,
                    onClick = { runCheck() },
                )
            } else {
                SugarButton(
                    text = if (checking) "Checking…" else "Run the check again",
                    variant = SugarButtonVariant.SECONDARY,
                    enabled = state.canSend && !checking,
                    onClick = { runCheck() },
                )
                SugarButton(
                    text = "Something’s not right?",
                    variant = SugarButtonVariant.TERTIARY,
                    onClick = onOpenHelp,
                )
            }
        },
    ) {
        Column(
            modifier = Modifier.fillMaxWidth(),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Text(
                text = if (hasProblem) problemTitle else "Everything’s working",
                fontSize = 28.sp,
                fontWeight = FontWeight.ExtraBold,
                color = palette.text,
                textAlign = TextAlign.Center,
            )
            Text(
                text = if (hasProblem) problemSubtitle else {
                    state.lastStatusRefreshMs?.let { "Checked ${relativeTimeLabel(it)}" } ?: "Checked just now"
                },
                fontSize = 16.sp,
                color = palette.secondary,
                textAlign = TextAlign.Center,
            )
        }

        SugarGroup {
            CheckRow(
                title = if (wifiOK) "Clock is on $ssid" else "Wi-Fi disconnected",
                subtitle = if (wifiOK) "Connected" else "Check your Wi-Fi settings",
                ok = wifiOK,
            )
            SugarDivider(inset = 16.dp)
            CheckRow(title = "Reaching the internet", subtitle = if (dnsOK) null else "DNS check failed", ok = dnsOK)
            SugarDivider(inset = 16.dp)
            CheckRow(
                title = if (providerOK) "$sourceName is responding" else "$sourceName login or server issue",
                subtitle = null,
                ok = providerOK,
            )
            SugarDivider(inset = 16.dp)
            CheckRow(title = "Newest reading", subtitle = readingAgeText, ok = dataOK)
        }

        if (!hasProblem) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clickable { showTech = !showTech }
                    .padding(vertical = 4.dp),
                horizontalArrangement = Arrangement.Center,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = if (showTech) "Hide technical details" else "Technical details",
                    fontSize = 15.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = palette.accent,
                )
                Spacer(Modifier.width(4.dp))
                Icon(
                    imageVector = if (showTech) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore,
                    contentDescription = null,
                    tint = palette.accent,
                    modifier = Modifier.size(18.dp),
                )
            }
            AnimatedVisibility(visible = showTech) {
                SugarGroup {
                    SugarListRow(title = "Wi-Fi / DHCP", value = (state.status["wifi"] as? String) ?: "Unknown")
                    SugarDivider(inset = 16.dp)
                    SugarListRow(title = "Internet DNS", value = if (dnsOK) "Available" else "Failed")
                    SugarDivider(inset = 16.dp)
                    SugarListRow(title = "Provider HTTP", value = state.status["provider_http"]?.toString() ?: "—")
                    SugarDivider(inset = 16.dp)
                    SugarListRow(title = "Settings saved on clock", value = if (state.status["configuration_saved"] == true) "Yes" else "Unconfirmed")
                    SugarDivider(inset = 16.dp)
                    SugarListRow(title = "Link", value = state.connectionStatus.link ?: "Disconnected")
                }
            }
        }

        OperationFeedbackBanner(coordinator = coordinator, state = state)
    }
}

@Composable
private fun CheckRow(title: String, subtitle: String?, ok: Boolean) {
    val palette = SugarTheme.colors
    SugarListRow(title = title, subtitle = subtitle) {
        Icon(
            imageVector = if (ok) Icons.Rounded.Check else Icons.Rounded.ErrorOutline,
            contentDescription = if (ok) "OK" else "Issue",
            tint = if (ok) palette.accent else palette.dangerRed,
            modifier = Modifier.size(20.dp),
        )
    }
}

// MARK: - 19. All Settings & Setting Editor

@Composable
fun AllSettingsScreen(
    coordinator: ClockCoordinator,
    state: ClockState,
    onBack: () -> Unit,
    onEditField: (String) -> Unit,
) {
    val palette = SugarTheme.colors
    var query by remember { mutableStateOf("") }

    val allFields = remember(state.fields) {
        FriendlyLabels.preferredFields(state.fields).filter {
            val k = (it["key"] as? String) ?: ""
            !k.startsWith("night_") && !k.startsWith("notify_") && !k.startsWith("sysmon_")
        }
    }

    val grouped = remember(allFields, query) {
        val q = query.trim().lowercase()
        val filtered = allFields.filter { f ->
            val k = f["key"] as? String ?: return@filter false
            q.isEmpty() || FriendlyLabels.label(k).lowercase().contains(q) || k.lowercase().contains(q)
        }
        fun pick(keys: List<String>) = keys.mapNotNull { k -> filtered.firstOrNull { it["key"] == k } }
        val readingKeys = listOf("glucose_enabled", "data_source", "dexcom_username", "dexcom_password", "dexcom_us", "server_url", "auth_token", "libre_email", "libre_password", "poll_interval", "stale_timeout_min", "use_mmol", "show_delta")
        val alarmKeys = listOf("alert_enabled", "alert_mode", "alert_low", "alert_high", "alert_snooze_min", "alarm_style", "alarm_hz")
        val displayKeys = listOf("brightness", "auto_brightness", "auto_cycle_enabled", "auto_cycle_sec", "default_mode", "ambient_enabled", "ambient_character", "ambient_creature", "ambient_seasonal")
        val timeKeys = listOf("time_display_enabled", "timezone", "use_24h", "date_on_time_screen", "date_format")
        val claimed = (readingKeys + alarmKeys + displayKeys + timeKeys).toSet()
        val other = filtered.filter { (it["key"] as? String) !in claimed }
        listOf(
            "Readings" to pick(readingKeys),
            "Alarms" to pick(alarmKeys),
            "Display" to pick(displayKeys),
            "Time" to pick(timeKeys),
            "More" to other,
        ).filter { it.second.isNotEmpty() }
    }

    fun currentValueText(field: Map<String, Any?>): Pair<String, Boolean> {
        val key = (field["key"] as? String) ?: ""
        val type = (field["type"] as? String) ?: ""
        if (type == "secret") {
            val saved = state.settings["${key}_configured"] == true
            return (if (saved) "Saved" else "Not set") to !saved
        }
        if (type == "bool") {
            return (if (state.draftBool(key, false)) "On" else "Off") to false
        }
        if (key == "data_source") {
            val v = state.draftInt(key, 0)
            return (mapOf(1 to "Dexcom", 3 to "Libre", 2 to "Demo", 0 to "Nightscout")[v] ?: "$v") to false
        }
        if (key == "brightness") {
            return FriendlyLabels.formatBrightnessPct(state.draftInt(key, 40)) to false
        }
        if (key == "ambient_character" || key == "ambient_creature") {
            val v = state.draftInt(key, 0)
            return (PixelPetArtwork.fromId(v)?.displayName ?: "$v") to false
        }
        if (SettingsDraft.isThreshold(key)) {
            val raw = state.settingsDraft.text[key] ?: state.settings[key]?.toString().orEmpty()
            val unit = if (state.settingsDraft.mmol(key)) "mmol/L" else "mg/dL"
            return (if (raw.isEmpty()) "Not set" else "$raw $unit") to raw.isEmpty()
        }
        val txt = state.settingsDraft.text[key] ?: state.settings[key]?.toString().orEmpty()
        return (txt.ifEmpty { "Not set" }) to txt.isEmpty()
    }

    SugarHeroShell(
        hero = HeroStyle.NONE,
        showBack = true,
        onBack = onBack,
        bottomDock = { ClockSettingsDockBar(coordinator = coordinator, state = state) },
    ) {
        Text("All settings", fontSize = 28.sp, fontWeight = FontWeight.ExtraBold, color = palette.text)

        Row(
            modifier = Modifier
                .fillMaxWidth()
                .height(48.dp)
                .clip(RoundedCornerShape(14.dp))
                .background(palette.surface)
                .padding(horizontal = 14.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Icon(Icons.Rounded.Search, contentDescription = null, tint = palette.secondary, modifier = Modifier.size(20.dp))
            Box(modifier = Modifier.weight(1f), contentAlignment = Alignment.CenterStart) {
                if (query.isEmpty()) Text("Search settings", fontSize = 16.sp, color = palette.secondary.copy(alpha = 0.7f))
                BasicTextField(
                    value = query,
                    onValueChange = { query = it },
                    singleLine = true,
                    textStyle = TextStyle(fontSize = 16.sp, color = palette.text),
                    cursorBrush = SolidColor(palette.accent),
                    modifier = Modifier.fillMaxWidth(),
                )
            }
            if (query.isNotEmpty()) {
                Icon(
                    Icons.Rounded.Close,
                    contentDescription = "Clear search",
                    tint = palette.secondary,
                    modifier = Modifier.size(18.dp).clickable { query = "" },
                )
            }
        }

        if (grouped.isEmpty()) {
            Text(
                text = "No settings match “$query”.",
                fontSize = 15.sp,
                color = palette.secondary,
                textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth().padding(top = 12.dp),
            )
        } else {
            for ((sectionTitle, sectionFields) in grouped) {
                SugarGroup(title = sectionTitle) {
                    sectionFields.forEachIndexed { idx, field ->
                        val key = (field["key"] as? String) ?: ""
                        val (v, muted) = currentValueText(field)
                        SugarListRow(
                            title = FriendlyLabels.label(key),
                            value = v,
                            valueColor = if (muted) palette.secondary.copy(alpha = 0.6f) else palette.secondary,
                            showChevron = true,
                            onClick = { onEditField(key) },
                        )
                        if (idx < sectionFields.lastIndex) SugarDivider(inset = 16.dp)
                    }
                }
            }
        }
    }
}

@Composable
fun SettingEditorScreen(
    coordinator: ClockCoordinator,
    state: ClockState,
    fieldKey: String,
    onBack: () -> Unit,
) {
    val palette = SugarTheme.colors
    val field = state.fields.firstOrNull { it["key"] == fieldKey } ?: mapOf("key" to fieldKey, "type" to "text")
    val type = (field["type"] as? String) ?: "text"
    val choices = FriendlyLabels.choicesFor(fieldKey)

    SugarHeroShell(
        hero = HeroStyle.NONE,
        showBack = true,
        onBack = onBack,
        bottomDock = { ClockSettingsDockBar(coordinator = coordinator, state = state) },
    ) {
        Text(FriendlyLabels.label(fieldKey), fontSize = 26.sp, fontWeight = FontWeight.ExtraBold, color = palette.text)
        OperationFeedbackBanner(coordinator = coordinator, state = state, showsSettingsFeedback = true)

        SugarGroup {
            Column(
                modifier = Modifier.fillMaxWidth().padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                when {
                    type == "bool" -> {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(FriendlyLabels.label(fieldKey), fontSize = 16.sp, color = palette.text, modifier = Modifier.weight(1f))
                            SugarSwitch(
                                checked = state.draftBool(fieldKey, false),
                                onCheckedChange = { coordinator.updateDraftBool(it, fieldKey) },
                                enabled = state.canEditSettingsDraft,
                            )
                        }
                    }
                    type == "secret" -> {
                        val configured = state.settings["${fieldKey}_configured"] == true
                        val action = state.settingsDraft.secrets[fieldKey] ?: 0
                        if (configured && action == 0) {
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .clip(RoundedCornerShape(14.dp))
                                    .background(palette.card)
                                    .padding(horizontal = 14.dp, vertical = 14.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                Text("••••••••••••", fontFamily = FontFamily.Monospace, color = palette.text, modifier = Modifier.weight(1f))
                                Text(
                                    "Saved",
                                    fontSize = 11.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    color = palette.accent,
                                    modifier = Modifier.clip(CircleShape).background(palette.accentTint).padding(horizontal = 8.dp, vertical = 3.dp),
                                )
                                Text(
                                    "Change",
                                    fontSize = 13.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    color = palette.accent,
                                    modifier = Modifier.clickable(enabled = state.canEditSettingsDraft) {
                                        coordinator.setDraft(state.settingsDraft.setSecretAction(1, fieldKey))
                                    }.padding(4.dp),
                                )
                                Text(
                                    "Remove",
                                    fontSize = 13.sp,
                                    color = palette.secondary,
                                    modifier = Modifier.clickable(enabled = state.canEditSettingsDraft) {
                                        coordinator.clearDraftSecret(fieldKey)
                                    }.padding(4.dp),
                                )
                            }
                        } else if (action == 2) {
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .clip(RoundedCornerShape(14.dp))
                                    .background(palette.dangerTint)
                                    .padding(14.dp),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Text("Will be removed on update", fontSize = 14.sp, fontWeight = FontWeight.Medium, color = palette.dangerRed, modifier = Modifier.weight(1f))
                                Text(
                                    "Undo",
                                    fontSize = 13.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    color = palette.accent,
                                    modifier = Modifier.clickable {
                                        coordinator.setDraft(state.settingsDraft.setSecretAction(0, fieldKey))
                                    }.padding(4.dp),
                                )
                            }
                        } else {
                            val currentVal = state.settingsDraft.text[fieldKey] ?: ""
                            SugarPasswordField(
                                value = currentVal,
                                onValueChange = { value ->
                                    val nextAction = if (value.isEmpty() && !configured) 0 else 1
                                    coordinator.setDraft(state.settingsDraft.setSecretAction(nextAction, fieldKey).setText(value, fieldKey))
                                },
                                placeholder = "New ${FriendlyLabels.label(fieldKey).lowercase()}",
                                elevated = true,
                            )
                        }
                    }
                    fieldKey == "timezone" -> {
                        val currentPosix = state.draftText("timezone")
                        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            for (zone in ClockTimeZone.choices) {
                                SugarOptionCard(
                                    title = zone.name,
                                    subtitle = if (zone.observesDaylightSaving) "Auto DST" else "Fixed offset",
                                    selected = currentPosix == zone.posix,
                                    enabled = state.canEditSettingsDraft,
                                    onClick = { coordinator.updateDraftText(zone.posix, "timezone") },
                                ) {
                                    Text("TZ", fontSize = 12.sp, fontWeight = FontWeight.Bold, color = palette.accent)
                                }
                            }
                        }
                    }
                    choices != null -> {
                        val current = state.draftInt(fieldKey, choices.keys.minOrNull() ?: 0)
                        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            for (choiceKey in choices.keys.sorted()) {
                                val title = choices[choiceKey] ?: continue
                                SugarOptionCard(
                                    title = title,
                                    selected = current == choiceKey,
                                    enabled = state.canEditSettingsDraft,
                                    onClick = { coordinator.updateDraftInt(choiceKey, fieldKey) },
                                ) {
                                    Text("$choiceKey", fontSize = 13.sp, fontWeight = FontWeight.SemiBold, color = palette.accent)
                                }
                            }
                        }
                    }
                    else -> {
                        val text = state.settingsDraft.text[fieldKey] ?: state.settings[fieldKey]?.toString().orEmpty()
                        SugarTextField(
                            value = text,
                            onValueChange = { coordinator.updateDraftText(it, fieldKey) },
                            placeholder = FriendlyLabels.label(fieldKey),
                            elevated = true,
                            enabled = state.canEditSettingsDraft,
                            keyboardType = if (type == "int") KeyboardType.Decimal else KeyboardType.Text,
                        )
                        if (fieldKey == "brightness") {
                            val min = (field["min"].asIntOrNull() ?: 1).toFloat()
                            val max = (field["max"].asIntOrNull() ?: 255).toFloat()
                            val current = (text.toFloatOrNull() ?: 40f).coerceIn(min, max)
                            Slider(
                                value = current,
                                onValueChange = { coordinator.updateDraftInt(it.roundToInt(), fieldKey) },
                                valueRange = min..max,
                                enabled = state.canEditSettingsDraft,
                                colors = SliderDefaults.colors(
                                    thumbColor = palette.accent,
                                    activeTrackColor = palette.accent,
                                    inactiveTrackColor = palette.border,
                                ),
                            )
                        }
                    }
                }
            }
        }
    }
}
