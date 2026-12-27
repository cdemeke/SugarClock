package com.sugarclock.companion.core

import android.content.Context
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.cancel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.job
import kotlinx.coroutines.launch
import kotlinx.coroutines.selects.select
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.util.UUID
import kotlin.coroutines.AbstractCoroutineContextElement
import kotlin.coroutines.CoroutineContext
import kotlin.coroutines.coroutineContext
import kotlin.math.roundToInt
import kotlin.time.Duration.Companion.milliseconds
import kotlin.time.TimeMark
import kotlin.time.TimeSource

data class SavedClock(
    val id: String,
    val peripheral: String,
    val nickname: String,
    val host: String? = null,
) {
    fun toMap(): Map<String, Any?> = buildMap {
        put("id", id)
        put("peripheral", peripheral)
        put("nickname", nickname)
        if (host != null) put("host", host)
    }

    companion object {
        fun fromMap(map: Map<String, Any?>): SavedClock? {
            val id = map["id"] as? String ?: return null
            val peripheral = map["peripheral"] as? String ?: return null
            val nickname = map["nickname"] as? String ?: return null
            val host = map["host"] as? String
            return SavedClock(id = id, peripheral = peripheral, nickname = nickname, host = host)
        }
    }
}

sealed interface ClockLink {
    data object Bluetooth : ClockLink
    data class LocalNetwork(val hostAddress: String) : ClockLink

    val host: String?
        get() = (this as? LocalNetwork)?.hostAddress
}

data class ConnectionStatus(
    val level: Level,
    val title: String,
    val link: String?,
    val detail: String,
) {
    enum class Level { CONNECTED, CONNECTING, FAILED, IDLE }
}

sealed interface ClockAvailability {
    data object Checking : ClockAvailability
    data class OnWiFi(val host: String) : ClockAvailability
    data object NotFound : ClockAvailability
}

enum class SettingsUpdatePhase { IDLE, WAITING, SENDING }

data class SaveReceipt(
    val id: String,
    val clockId: String,
    val keys: Set<String>,
    val phase: SavePhase,
)

private data class PendingSave(
    val receiptId: String,
    val clockId: String,
    val expected: Map<String, Any?>,
    val acknowledged: Boolean,
    val containsSecrets: Boolean,
)

private data class EstablishedRoute(
    val client: ClockRequesting,
    val greeting: Map<String, Any?>,
    val link: ClockLink,
)

data class ClockState(
    val clocks: List<SavedClock> = emptyList(),
    val selected: SavedClock? = null,
    val settings: Map<String, Any?> = emptyMap(),
    val status: Map<String, Any?> = emptyMap(),
    val hello: Map<String, Any?> = emptyMap(),
    val fields: List<Map<String, Any?>> = emptyList(),
    val networks: List<Map<String, Any?>> = emptyList(),
    val scanningWiFi: Boolean = false,
    val wifiScanMessage: String = "",
    val message: String = "",
    val saveReceipts: Map<String, SaveReceipt> = emptyMap(),
    val lastSettingsRefreshMs: Long? = null,
    val lastStatusRefreshMs: Long? = null,
    val refreshingSettings: Boolean = false,
    val settingsDraft: SettingsDraft = SettingsDraft(),
    val settingsUpdatePhase: SettingsUpdatePhase = SettingsUpdatePhase.IDLE,
    val settingsUpdateMessage: String = "",
    val draftStorageMessage: String = "",
    val busy: Boolean = false,
    val checkingConnection: Boolean = false,
    val reconnecting: Boolean = false,
    val connectionState: String = "Not connected",
    val sessionReady: Boolean = false,
    val activeLink: ClockLink? = null,
    val availability: Map<String, ClockAvailability> = emptyMap(),
    val operationTitle: String = "Saving…",
    val updateMessage: String = "",
    val updatingClock: Boolean = false,
    val localRestoreFailed: Boolean = false,
    val localPersistenceFailed: Boolean = false,
    val canAttemptConnection: Boolean = true,
    val transportAvailabilityMessage: String = "",
    val foreground: Boolean = true,
    val updateMonitorActive: Boolean = false,
) {
    val hasLoadedSettings: Boolean get() = settings.isNotEmpty() && fields.isNotEmpty()
    val canEditSettingsDraft: Boolean get() = selected != null && hasLoadedSettings && !localRestoreFailed
    val pendingChangeCount: Int get() = settingsDraft.changed.size

    val canRequestSettingsUpdate: Boolean
        get() = foreground && canEditSettingsDraft && pendingChangeCount > 0 &&
            settingsUpdatePhase == SettingsUpdatePhase.IDLE && !updateMonitorActive && !updatingClock &&
            (!busy || reconnecting || checkingConnection)

    val isWiFiConfigured: Boolean
        get() = !((settings["wifi_ssid"] as? String).orEmpty().isEmpty()) ||
            status["network_saved"] == true ||
            (status["wifi"] as? String)?.equals("CONNECTED", ignoreCase = true) == true

    val isGlucoseSourceConfigured: Boolean
        get() {
            if (settings["glucose_enabled"] == false) return true
            if (status["data_received"] == true) return true
            return when (settings["data_source"].asIntOrNull() ?: 0) {
                0 -> settings["server_url_configured"] == true
                1 -> settings["dexcom_password_configured"] == true &&
                    !((settings["dexcom_username"] as? String).orEmpty().isEmpty())
                2 -> true
                3 -> settings["libre_email_configured"] == true && settings["libre_password_configured"] == true
                else -> false
            }
        }

    val needsSetup: Boolean get() = selected != null && hasLoadedSettings && (!isWiFiConfigured || !isGlucoseSourceConfigured)
    val capabilities: List<String> get() = hello["capabilities"].asStringListOrNull() ?: emptyList()
    val supportsIdentify: Boolean get() = "identify" in capabilities
    val supportsAlarmTest: Boolean get() = "alarm.test" in capabilities
    val syncingSettings: Boolean get() = !updatingClock && (reconnecting || checkingConnection || refreshingSettings)

    val connectionStatus: ConnectionStatus
        get() {
            val link = activeLink?.let { it.host?.let { h -> "Wi-Fi · $h" } ?: "Bluetooth" }
            if (sessionReady) {
                return ConnectionStatus(ConnectionStatus.Level.CONNECTED, "Connected", link, "")
            }
            if (reconnecting || updatingClock) {
                val step = if (updatingClock) updateMessage else connectionState
                return ConnectionStatus(
                    ConnectionStatus.Level.CONNECTING,
                    "Connecting",
                    null,
                    message.ifEmpty { step },
                )
            }
            if (selected != null && connectionState.startsWith("Couldn")) {
                return ConnectionStatus(
                    ConnectionStatus.Level.FAILED,
                    "Not connected",
                    null,
                    message.ifEmpty { connectionState },
                )
            }
            if (selected != null && !canAttemptConnection) {
                return ConnectionStatus(
                    ConnectionStatus.Level.FAILED,
                    "Not connected",
                    null,
                    transportAvailabilityMessage,
                )
            }
            return ConnectionStatus(ConnectionStatus.Level.IDLE, "Not connected", null, "Tap Retry to connect.")
        }

    val connectionSummary: String
        get() = when {
            updatingClock -> "Updating clock…"
            reconnecting -> when {
                connectionState == "Loading settings…" -> "Updating settings…"
                connectionState.startsWith("Looking") || connectionState.startsWith("Waiting") -> "Searching…"
                else -> "Connecting…"
            }
            syncingSettings -> "Updating settings…"
            sessionReady -> if (activeLink?.host != null) "Connected via Wi-Fi" else "Connected via Bluetooth"
            else -> "Not connected"
        }

    val readyForOperation: Boolean
        get() = sessionReady && !busy && !updateMonitorActive

    val canSend: Boolean
        get() = readyForOperation && settingsUpdatePhase == SettingsUpdatePhase.IDLE

    val canChooseAnotherClock: Boolean
        get() = !updateMonitorActive && !updatingClock &&
            settingsUpdatePhase != SettingsUpdatePhase.SENDING &&
            !localPersistenceFailed &&
            (!busy || reconnecting || settingsUpdatePhase == SettingsUpdatePhase.WAITING)

    fun listStatus(clock: SavedClock): Pair<ConnectionStatus.Level, String>? {
        if (clock.id == selected?.id) {
            val text = if (sessionReady && !updatingClock && !syncingSettings) "Connected" else connectionSummary
            return connectionStatus.level to text
        }
        return when (availability[clock.id]) {
            ClockAvailability.Checking -> ConnectionStatus.Level.CONNECTING to "Searching…"
            is ClockAvailability.OnWiFi -> ConnectionStatus.Level.CONNECTED to "Connected"
            ClockAvailability.NotFound -> ConnectionStatus.Level.IDLE to "Not connected"
            null -> null
        }
    }

    // Centralized draft value readers (zero duplication across service screens)
    fun draftBool(key: String, fallback: Boolean = false): Boolean =
        settingsDraft.booleans[key] ?: settings[key].asBoolOrNull() ?: fallback

    fun draftInt(key: String, fallback: Int): Int {
        settingsDraft.text[key]?.replace(',', '.')?.toDoubleOrNull()?.let { return it.roundToInt() }
        return settings[key].asIntOrNull() ?: fallback
    }

    fun draftText(key: String, fallback: String = ""): String =
        settingsDraft.text[key] ?: (settings[key] as? String) ?: fallback

    fun secretIsSaved(key: String): Boolean {
        val action = settingsDraft.secrets[key] ?: 0
        if (action == 2) return false
        if (action == 1) return true
        return settings["${key}_configured"] == true
    }

    fun hasField(key: String): Boolean =
        fields.isEmpty() || fields.any { it["key"] == key }
}

class AndroidPreferencesStore(context: Context) : PreferencesStore {
    private val prefs = context.getSharedPreferences("com.sugarclock.companion.prefs", Context.MODE_PRIVATE)
    override fun getString(key: String): String? = prefs.getString(key, null)
    override fun putString(key: String, value: String) { prefs.edit().putString(key, value).apply() }
    override fun remove(key: String) { prefs.edit().remove(key).apply() }
}

/**
 * Centralized companion session & settings coordinator (Android equivalent of `ClockModel`).
 * Owns saved clocks, Wi-Fi-first + BLE-fallback racing, offline encrypted drafts,
 * batch confirmed updates, Wi-Fi trials, and signed OTA monitoring.
 */
class ClockCoordinator(
    val transport: ClockConnectionTransport,
    val localNetwork: LocalClockNetwork? = LocalClockNetwork(),
    private val preferences: PreferencesStore = MemoryPreferencesStore(),
    private val localSettingsStore: LocalSettingsStore = MemoryLocalSettingsStore(),
    loadSaved: Boolean = true,
    private val retryDelayMs: Long = 2_000L,
    val scope: CoroutineScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate),
    private val retryTime: TimeSource = TimeSource.Monotonic,
    private val nowMs: () -> Long = { System.currentTimeMillis() },
) {
    private val _state = MutableStateFlow(ClockState())
    val state: StateFlow<ClockState> = _state.asStateFlow()

    var availabilitySweepIntervalMs: Long = 120_000L
    var localWatchIntervalMs: Long = 4_000L
    var updatePollIntervalMs: Long = 2_000L
    var updateWatchTimeoutMs: Long = 180_000L

    private var settingsDurable = false
    private var settingsDurabilityReported = true
    private var pendingSave: PendingSave? = null
    private var draftClockId: String? = null
    private var submittedSettingsDraft: SettingsDraft? = null
    private var settingsUpdateJob: Job? = null
    private var settingsUpdateId: String = UUID.randomUUID().toString()
    private var lastAvailabilitySweepMs: Long? = null
    private val pendingLocalClocks = LinkedHashMap<String, LocalClockCandidate>()
    private var unconfirmedChange = false
    private var foreground = true
    private var automaticReconnect = true
    private var schemaIdentity: SchemaIdentity? = null
    private var schemaProgressIdentity: SchemaIdentity? = null
    private var schemaProgress = SchemaProgress()
    private var client: ClockRequesting? = null
    private var updateMonitor: Job? = null
    private var updateWatchId: String? = null
    private var reconnectJob: Job? = null
    /** The running background search. One that has ended, or was cancelled, no longer blocks the next. */
    private var hostSearch: Job? = null
        get() = field?.takeIf { it.isActive }
    /** Addresses a search has put in [state] but not yet in storage. Saving writes the whole library. */
    private var hostsUnsaved = false
    private val rediscoveryGreetings = mutableMapOf<String, Job>()
    private var upgradeCheck: Job? = null
        get() = field?.takeIf { it.isActive }
    private var lastUpgradeMs: Long? = null
    private var selectionRequest: String = UUID.randomUUID().toString()
    private var healthJob: Job? = null

    init {
        updateTransportMeta()
        if (loadSaved) {
            val saved = loadSavedClocks()
            val initialSelected = if (saved.size == 1) saved.first() else null
            _state.update { it.copy(clocks = saved, selected = initialSelected) }
            if (initialSelected != null) restoreLocalSettings(initialSelected)
        }

        scope.launch {
            transport.connectedFlow.drop(1).distinctUntilChanged().collect { connected ->
                updateTransportMeta()
                val current = _state.value
                if (!connected && !transport.connected && current.activeLink?.host == null) {
                    client = null
                    _state.update { it.copy(sessionReady = false, activeLink = null) }
                    if (foreground && automaticReconnect && reconnectJob == null && !current.busy && updateMonitor == null) {
                        startReconnect()
                    }
                }
            }
        }
        scope.launch {
            transport.poweredOnFlow.drop(1).distinctUntilChanged().collect { powered ->
                updateTransportMeta()
                if (powered && foreground && automaticReconnect) {
                    startReconnect()
                }
            }
        }
        scope.launch {
            transport.stateFlow.collect { updateTransportMeta() }
        }
    }

    private fun updateTransportMeta() {
        _state.update {
            it.copy(
                canAttemptConnection = transport.isPoweredOn || localNetwork != null,
                transportAvailabilityMessage = transport.availabilityMessage,
            )
        }
    }

    private fun loadSavedClocks(): List<SavedClock> {
        val raw = preferences.getString("clocks.v1") ?: return emptyList()
        val list = JsonCodec.decodeArrayOfObjectsOrNull(raw) ?: return emptyList()
        return list.mapNotNull(SavedClock::fromMap)
    }

    fun remember() {
        hostsUnsaved = false
        val encoded = JsonCodec.encodeSortedList(_state.value.clocks.map { it.toMap() })
        preferences.putString("clocks.v1", encoded)
        preferences.remove("clock.selected")
    }

    // Centralized draft mutation helpers (used by all service screens)
    fun setDraft(draft: SettingsDraft) {
        val s = _state.value
        val selected = s.selected ?: return
        if (!s.canEditSettingsDraft) return
        draftClockId = selected.id
        _state.update { it.copy(settingsDraft = draft) }
        persistLocalSettings()
    }

    fun updateDraftBool(value: Boolean, key: String) =
        setDraft(_state.value.settingsDraft.setBool(value, key))

    fun updateDraftInt(value: Int, key: String) =
        setDraft(_state.value.settingsDraft.setText(value.toString(), key))

    fun updateDraftText(value: String, key: String) =
        setDraft(_state.value.settingsDraft.setText(value, key))

    fun updateDraftSecret(value: String, key: String) =
        setDraft(_state.value.settingsDraft.setSecretAction(1, key).setText(value, key))

    fun clearDraftSecret(key: String) =
        setDraft(_state.value.settingsDraft.setSecretAction(2, key))

    fun discardSettingChange(key: String) {
        val s = _state.value
        if (!s.canEditSettingsDraft || s.settingsUpdatePhase != SettingsUpdatePhase.IDLE) return
        val previous = s.settingsDraft
        val previousSubmission = submittedSettingsDraft
        val nextDraft = previous.discardChange(key, s.settings, s.fields)
        if (submittedSettingsDraft?.secrets?.get(key) != null) {
            submittedSettingsDraft = submittedSettingsDraft?.redactSubmittedSecret(key)
        }
        _state.update { it.copy(settingsDraft = nextDraft) }
        if (persistLocalSettings()) {
            _state.update { it.copy(settingsUpdateMessage = "Local changes discarded.") }
        } else {
            submittedSettingsDraft = previousSubmission
            _state.update {
                it.copy(
                    settingsDraft = previous,
                    settingsUpdateMessage = "Couldn’t discard the saved local change securely. Unlock your phone and try again.",
                )
            }
        }
    }

    fun discardSettingsChanges() {
        val s = _state.value
        if (s.settingsUpdatePhase == SettingsUpdatePhase.SENDING) return
        cancelSettingsUpdate()
        val previous = s.settingsDraft
        val previousSubmission = submittedSettingsDraft
        val previousRestoreFailure = s.localRestoreFailed
        submittedSettingsDraft = null
        _state.update {
            it.copy(
                settingsDraft = SettingsDraft.from(s.settings, s.fields),
                localRestoreFailed = false,
            )
        }
        if (persistLocalSettings()) {
            _state.update { it.copy(settingsUpdateMessage = "Local changes discarded.") }
        } else {
            submittedSettingsDraft = previousSubmission
            _state.update {
                it.copy(
                    settingsDraft = previous,
                    localRestoreFailed = previousRestoreFailure,
                    settingsUpdateMessage = "Couldn’t discard the saved local changes securely. Unlock your phone and try again.",
                )
            }
        }
    }

    private fun restoreLocalSettings(clock: SavedClock) {
        settingsDurable = false
        settingsDurabilityReported = true
        draftClockId = clock.id
        submittedSettingsDraft = null
        _state.update {
            it.copy(
                settingsUpdateMessage = "",
                draftStorageMessage = "",
                settingsDraft = SettingsDraft(),
                localRestoreFailed = false,
                localPersistenceFailed = false,
            )
        }
        try {
            val snapshot = localSettingsStore.load(clock.id) ?: return
            val restoredSettings = snapshot.settings()
            val restoredFields = snapshot.fields()
            submittedSettingsDraft = snapshot.submittedDraft
            val receipts = _state.value.saveReceipts.toMutableMap()
            var updateMsg = ""
            snapshot.submittedDraft?.let { submitted ->
                receipts[clock.id] = SaveReceipt(
                    id = UUID.randomUUID().toString(),
                    clockId = clock.id,
                    keys = submitted.changed,
                    phase = SavePhase.Unconfirmed,
                )
                updateMsg = "An earlier update was not confirmed. Review the clock’s settings before updating again."
            }
            _state.update {
                it.copy(
                    settings = restoredSettings,
                    fields = restoredFields,
                    settingsDraft = snapshot.draft,
                    lastSettingsRefreshMs = snapshot.lastSyncedMs,
                    saveReceipts = receipts,
                    settingsUpdateMessage = updateMsg,
                    draftStorageMessage = "",
                )
            }
        } catch (_: Exception) {
            _state.update {
                it.copy(
                    localRestoreFailed = true,
                    draftStorageMessage = "Couldn’t unlock this clock’s saved local changes. Unlock your phone and reopen the app.",
                )
            }
        }
    }

    private fun refreshLocalDraft() {
        val s = _state.value
        val selected = s.selected ?: return
        if (!s.hasLoadedSettings) return
        if (s.localRestoreFailed && draftClockId == selected.id) {
            try {
                val snapshot = localSettingsStore.load(selected.id)
                if (snapshot != null) {
                    submittedSettingsDraft = snapshot.submittedDraft
                    _state.update { it.copy(settingsDraft = snapshot.draft, localRestoreFailed = false) }
                } else {
                    _state.update { it.copy(localRestoreFailed = false) }
                }
            } catch (_: Exception) {
                return
            }
        }
        val current = _state.value
        when {
            draftClockId != selected.id -> {
                draftClockId = selected.id
                submittedSettingsDraft = null
                _state.update {
                    it.copy(
                        localRestoreFailed = false,
                        settingsDraft = SettingsDraft.from(current.settings, current.fields),
                    )
                }
            }
            current.settingsDraft.changed.isEmpty() -> {
                _state.update { it.copy(settingsDraft = SettingsDraft.from(current.settings, current.fields)) }
            }
            settingsDurable -> {
                val (reconciled, _) = current.settingsDraft.reconcileConfirmedValues(current.settings, current.fields)
                _state.update { it.copy(settingsDraft = reconciled) }
            }
        }
        persistLocalSettings()
    }

    private fun persistLocalSettings(): Boolean {
        val s = _state.value
        val selected = s.selected ?: return false
        val synced = s.lastSettingsRefreshMs ?: return false
        if (draftClockId != selected.id || s.localRestoreFailed || !s.hasLoadedSettings) return false
        return try {
            val snapshot = LocalSettingsSnapshot.create(
                settings = s.settings,
                fields = s.fields,
                draft = s.settingsDraft,
                lastSyncedMs = synced,
                submittedDraft = submittedSettingsDraft,
            )
            localSettingsStore.save(snapshot, selected.id)
            _state.update { it.copy(draftStorageMessage = "", localPersistenceFailed = false) }
            true
        } catch (_: Exception) {
            _state.update {
                it.copy(
                    localPersistenceFailed = true,
                    draftStorageMessage = "Couldn’t save local changes securely. Keep this screen open and try again after unlocking your phone.",
                )
            }
            false
        }
    }

    fun cancelSettingsUpdate() {
        if (_state.value.settingsUpdatePhase != SettingsUpdatePhase.WAITING) return
        settingsUpdateJob?.cancel()
        _state.update { it.copy(settingsUpdateMessage = "Update cancelled. Your local changes are kept.") }
    }

    suspend fun updateSettings(timeoutMs: Long = 90_000L, pollDelayMs: Long = 100L) {
        val initial = _state.value
        val clock = initial.selected ?: return
        if (!initial.canRequestSettingsUpdate) return
        val submitted = initial.settingsDraft
        val requestId = UUID.randomUUID().toString()
        settingsUpdateId = requestId
        _state.update {
            it.copy(
                settingsUpdatePhase = SettingsUpdatePhase.WAITING,
                settingsUpdateMessage = "Waiting for your clock. You can keep editing.",
            )
        }
        automaticReconnect = true
        startReconnect()

        val job = scope.launch {
            var ownsBusy = false
            val deadlineJob = scope.launch {
                delay(timeoutMs.coerceIn(0L, 90_000L))
                if (settingsUpdateId == requestId && _state.value.settingsUpdatePhase == SettingsUpdatePhase.WAITING) {
                    _state.update {
                        it.copy(
                            settingsUpdateMessage = "The clock didn’t reconnect in time. Your local changes are kept; tap Update clock to try again."
                        )
                    }
                    settingsUpdateJob?.cancel()
                }
            }
            try {
                var preparedPatch: Map<String, Any?>? = null
                while (preparedPatch == null) {
                    while (!readyForOperationInternal()) {
                        coroutineContext.ensureActive()
                        val cur = _state.value
                        if (!foreground || cur.selected?.id != clock.id ||
                            cur.selected.peripheral != clock.peripheral || updateMonitor != null
                        ) {
                            throw CancellationException()
                        }
                        if (!automaticReconnect && !cur.reconnecting) {
                            throw ClockError.Unavailable("Reconnect to the clock, then tap Update clock again.")
                        }
                        delay(pollDelayMs)
                    }
                    coroutineContext.ensureActive()
                    val cur = _state.value
                    if (!foreground || cur.selected?.id != clock.id || cur.selected.peripheral != clock.peripheral) {
                        throw CancellationException()
                    }
                    ownsBusy = true
                    _state.update {
                        it.copy(busy = true, settingsUpdateMessage = "Checking the clock’s current settings…")
                    }
                    try {
                        refreshSettings()
                        coroutineContext.ensureActive()
                        val after = _state.value
                        if (!foreground || after.selected?.id != clock.id ||
                            after.selected.peripheral != clock.peripheral ||
                            "settings.patch" !in after.capabilities
                        ) {
                            throw ClockError.Unavailable("Reconnect to compatible firmware before updating.")
                        }
                        val remaining = if (settingsDurable) {
                            submitted.reconcileConfirmedValues(after.settings, after.fields).first
                        } else {
                            submitted
                        }
                        val patch = if (remaining.changed.isEmpty()) emptyMap()
                        else remaining.validatedPatch(after.settings, after.fields)
                        val envelopeBytes = JsonCodec.encodeSorted(
                            mapOf("v" to 1, "id" to 65535, "op" to "settings.patch", "patch" to patch)
                        ).toByteArray(Charsets.UTF_8)
                        val maxMsg = minOf(Frame.MAXIMUM, after.hello["max_message"].asIntOrNull() ?: Frame.MAXIMUM)
                        if (envelopeBytes.size > maxMsg) throw ClockError.Oversized
                        preparedPatch = patch
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        if (!canRetryConnection(e)) throw e
                        ownsBusy = false
                        client = null
                        closeLink()
                        _state.update {
                            it.copy(
                                busy = false,
                                sessionReady = false,
                                settingsUpdateMessage = "Waiting for your clock. Your update has not been sent.",
                            )
                        }
                        startReconnect()
                    }
                }

                val patch = preparedPatch
                if (patch.isEmpty()) {
                    _state.update { it.copy(settingsUpdateMessage = "These settings already match your clock.") }
                    return@launch
                }
                val previousSubmission = submittedSettingsDraft
                submittedSettingsDraft = submitted
                if (!persistLocalSettings()) {
                    submittedSettingsDraft = previousSubmission
                    throw ClockError.Unavailable("Update not sent because your local changes could not be saved securely.")
                }
                coroutineContext.ensureActive()
                deadlineJob.cancel()
                ownsBusy = false
                _state.update {
                    it.copy(
                        busy = false,
                        settingsUpdatePhase = SettingsUpdatePhase.SENDING,
                        settingsUpdateMessage = "Updating clock…",
                    )
                }
                val saved = save(patch, fromSettingsUpdate = true)
                val receiptPhase = _state.value.saveReceipts[clock.id]?.phase
                when {
                    saved -> _state.update { it.copy(settingsUpdateMessage = "Updated on clock.") }
                    receiptPhase is SavePhase.Failed -> {
                        submittedSettingsDraft = null
                        persistLocalSettings()
                        _state.update { it.copy(settingsUpdateMessage = receiptPhase.detail) }
                    }
                    else -> _state.update {
                        it.copy(
                            settingsUpdateMessage = "Update not confirmed. Your local changes are kept; check the saved settings before trying again."
                        )
                    }
                }
            } catch (_: CancellationException) {
                // Keep cancellation message already set
            } catch (e: Exception) {
                _state.update { it.copy(settingsUpdateMessage = e.message ?: "Update failed.") }
                if (canRetryConnection(e)) {
                    client = null
                    closeLink()
                    _state.update { it.copy(sessionReady = false) }
                }
            } finally {
                deadlineJob.cancel()
                settingsUpdateJob = null
                _state.update {
                    it.copy(
                        busy = if (ownsBusy) false else it.busy,
                        settingsUpdatePhase = SettingsUpdatePhase.IDLE,
                    )
                }
                if (!_state.value.sessionReady) startReconnect()
            }
        }
        settingsUpdateJob = job
        job.join()
    }

    fun resume() {
        foreground = true
        automaticReconnect = true
        transport.refreshRadioState()
        _state.update { it.copy(foreground = true) }
        startReconnect()
        healthJob?.cancel()
        healthJob = scope.launch {
            while (isActive) {
                delay(20_000L)
                if (!foreground) return@launch
                checkConnection()
            }
        }
    }

    fun suspend() {
        foreground = false
        automaticReconnect = false
        healthJob?.cancel()
        healthJob = null
        stopReconnecting()
        _state.update { it.copy(foreground = false, connectionState = "Not connected") }
    }

    private fun startReconnect() {
        val s = _state.value
        val selected = s.selected ?: return
        if (!foreground || !automaticReconnect || updateMonitor != null || s.busy ||
            reconnectJob != null || s.sessionReady || !canAttemptConnectionInternal()
        ) return
        launchConnection(selected.peripheral)
    }

    private fun launchConnection(id: String) {
        upgradeCheck?.cancel()
        val addingNewClock = _state.value.clocks.none { it.peripheral == id }
        _state.update {
            it.copy(
                reconnecting = true,
                busy = true,
                message = "",
                sessionReady = false,
                connectionState = "Connecting…",
            )
        }
        reconnectJob = scope.launch {
            var failures = 0
            try {
                while (isActive) {
                    try {
                        coroutineContext.ensureActive()
                        if (!foreground) throw CancellationException()
                        if (failures > 0) {
                            val waitingText = if (transport.isPoweredOn || localNetwork == null) {
                                "Waiting for clock…"
                            } else {
                                "Waiting for clock on Wi-Fi…"
                            }
                            _state.update { it.copy(connectionState = waitingText) }
                            delay(SessionPolicy.retryDelayMs(afterFailures = failures, baseMs = retryDelayMs))
                        }
                        establish(id)
                        _state.update {
                            it.copy(
                                connectionState = "Connected",
                                sessionReady = true,
                                message = if (unconfirmedChange) {
                                    "Reconnected. Review the saved settings before retrying your change."
                                } else "",
                            )
                        }
                        preferLocalNetwork()
                        return@launch
                    } catch (e: CancellationException) {
                        closeLink()
                        client = null
                        _state.update { it.copy(sessionReady = false) }
                        throw e
                    } catch (e: Exception) {
                        closeLink()
                        client = null
                        _state.update { it.copy(sessionReady = false) }
                        if (!foreground) return@launch
                        if (!canAttemptConnectionInternal()) {
                            finishPendingAsUnconfirmed()
                            _state.update { it.copy(connectionState = transport.availabilityMessage) }
                            return@launch
                        }
                        if (!canRetryConnection(e)) {
                            automaticReconnect = false
                            finishPendingAsUnconfirmed()
                            _state.update {
                                it.copy(
                                    connectionState = "Couldn't connect",
                                    message = e.message ?: "Connection failed.",
                                )
                            }
                            return@launch
                        }
                        failures = minOf(failures + 1, 5)
                        if (addingNewClock && failures >= SessionPolicy.NEW_CLOCK_MAXIMUM_ATTEMPTS) {
                            automaticReconnect = false
                            pendingLocalClocks.remove(id)
                            val errMsg = if (LocalClockIdentity.isLocalOnly(id)) {
                                "Couldn’t reach this clock on Wi-Fi. Check that your phone is on the same network as the clock, then try again."
                            } else {
                                "Move closer, hold the clock’s middle button for 3 seconds, then release and tap it to try again. If it was already added, open it from My Clocks."
                            }
                            _state.update {
                                it.copy(connectionState = "Couldn’t finish adding clock", message = errMsg)
                            }
                            return@launch
                        }
                        if (failures == 3 && localNetwork != null) {
                            _state.update {
                                it.copy(
                                    message = "Still looking for your clock. Check that it’s powered on and that your phone is on the same Wi-Fi, or nearby with Bluetooth on."
                                )
                            }
                        }
                    }
                }
            } finally {
                val wasCancelled = !isActive
                reconnectJob = null
                _state.update { it.copy(busy = false, reconnecting = false) }
                if (wasCancelled) startReconnect()
            }
        }
    }

    suspend fun connect(id: String) {
        if (updateMonitor != null || _state.value.settingsUpdatePhase == SettingsUpdatePhase.SENDING) return
        if (_state.value.selected?.peripheral != id && settingsUpdateJob != null) {
            cancelSettingsUpdate()
            settingsUpdateJob?.join()
        }
        val activeReconnect = reconnectJob
        if (_state.value.selected?.peripheral == id && activeReconnect != null && activeReconnect.isActive) {
            activeReconnect.join()
            return
        }
        if (!_state.value.canChooseAnotherClock) return
        val request = UUID.randomUUID().toString()
        selectionRequest = request
        if (activeReconnect != null) {
            automaticReconnect = false
            activeReconnect.cancel()
            closeLink()
            activeReconnect.join()
            if (selectionRequest != request || !foreground || updateMonitor != null) return
        }
        if (_state.value.busy) return
        automaticReconnect = true
        if (_state.value.selected?.peripheral != id) {
            finishPendingAsUnconfirmed()
            pendingSave = null
            unconfirmedChange = false
            settingsDurable = false
            settingsDurabilityReported = true
            schemaIdentity = null
            draftClockId = null
            submittedSettingsDraft = null
            val target = _state.value.clocks.firstOrNull { it.peripheral == id }
            _state.update {
                it.copy(
                    lastSettingsRefreshMs = null,
                    lastStatusRefreshMs = null,
                    sessionReady = false,
                    selected = target,
                    settings = emptyMap(),
                    status = emptyMap(),
                    hello = emptyMap(),
                    fields = emptyList(),
                    networks = emptyList(),
                    wifiScanMessage = "",
                    settingsDraft = SettingsDraft(),
                    localRestoreFailed = false,
                    localPersistenceFailed = false,
                    settingsUpdateMessage = "",
                    draftStorageMessage = "",
                )
            }
            if (target != null) restoreLocalSettings(target)
        }
        if (_state.value.sessionReady && linkConnectedInternal() && _state.value.selected?.peripheral == id) return
        launchConnection(id)
        reconnectJob?.join()
    }

    private suspend fun establish(id: String) {
        connectToKnownLocalHost(id)?.let { (local, greeting) ->
            adopt(local, greeting, id, ClockLink.LocalNetwork(local.host))
            return
        }
        val bluetoothPossible = !LocalClockIdentity.isLocalOnly(id) && transport.isPoweredOn
        val hasLocalIdentity = _state.value.clocks.any { it.peripheral == id } || pendingLocalClocks.containsKey(id)
        val net = localNetwork
        if (net == null || !hasLocalIdentity) {
            if (!bluetoothPossible) throw ClockError.Timeout
            val route = connectBluetooth(id)
            adopt(route.client, route.greeting, id, route.link)
            return
        }
        if (!bluetoothPossible) {
            _state.update { it.copy(connectionState = "Looking for your clock on Wi-Fi…") }
            val (local, greeting) = searchLocalNetwork(id, net) ?: throw ClockError.Timeout
            adopt(local, greeting, id, ClockLink.LocalNetwork(local.host))
            return
        }

        // Concurrent Wi-Fi search + Bluetooth connect race
        var triedHost = savedHost(id)
        // Only a search started by this race can wake its same-address retry.
        val rediscovered = MutableStateFlow<LocalClockCandidate?>(null)
        searchForLocalHost(id, net, rediscovered)
        val interval = localWatchIntervalMs
        val route = coroutineScope {
            val bleDeferred = async {
                var failures = 0
                while (isActive) {
                    try {
                        return@async connectBluetooth(id)
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        transport.close()
                        _state.update { it.copy(connectionState = "Looking for your clock on Wi-Fi…") }
                        if (!canRetryConnection(e) && transport.isPoweredOn) return@async null
                        failures = minOf(failures + 1, 5)
                        delay(SessionPolicy.retryDelayMs(afterFailures = failures, baseMs = retryDelayMs))
                    }
                }
                null
            }
            val wifiDeferred = async {
                var pollAt: TimeMark? = null
                while (isActive) {
                    val deadline = pollAt ?: retryTime.markNow() + interval.milliseconds
                    val woke = withTimeoutOrNull(-deadline.elapsedNow()) {
                        combine(_state, rediscovered) { _, match ->
                            savedHost(id) != triedHost || (match != null && match.host == triedHost)
                        }.first { it }
                    }
                    val host = savedHost(id)
                    val early = rediscovered.value?.takeIf { woke == true && it.host == host && host == triedHost }
                    triedHost = host
                    val result = if (early != null) {
                        greetRediscoveredClock(net, early)
                    } else {
                        connectToKnownLocalHost(id, quiet = true)
                    }
                    result?.let { (c, greeting) ->
                        return@async EstablishedRoute(c, greeting, ClockLink.LocalNetwork(c.host))
                    }
                    ensureActive()
                    // A match during a greeting is already covered by that attempt. A quick miss
                    // keeps the scheduled poll. A greeting spanning the deadline counts as the poll.
                    rediscovered.value = null
                    pollAt = deadline.takeIf { early != null && it.hasNotPassedNow() }
                    if (early == null) searchForLocalHost(id, net, rediscovered)
                }
                null
            }
            try {
                val first = select<EstablishedRoute?> {
                    bleDeferred.onAwait { it }
                    wifiDeferred.onAwait { it }
                }
                if (first != null) {
                    first
                } else {
                    // If BLE returned null (permanent pairing error), keep waiting on Wi-Fi
                    wifiDeferred.await() ?: throw ClockError.Timeout
                }
            } finally {
                bleDeferred.cancel()
                wifiDeferred.cancel()
            }
        }
        coroutineContext.ensureActive()
        if (route.link.host != null) transport.close()
        adopt(route.client, route.greeting, id, route.link)
    }

    private suspend fun connectBluetooth(id: String): EstablishedRoute {
        _state.update { it.copy(connectionState = "Connecting over Bluetooth…") }
        transport.operationTimeoutMs = 45_000L
        transport.connect(id)
        coroutineContext.ensureActive()
        _state.update { it.copy(connectionState = "Verifying clock…") }
        val next = ClockClient(transport = transport)
        val greeting = next.request("hello")
        coroutineContext.ensureActive()
        next.requestTimeoutMs = 15_000L
        transport.operationTimeoutMs = 15_000L
        return EstablishedRoute(next, greeting, ClockLink.Bluetooth)
    }

    private suspend fun connectToKnownLocalHost(
        id: String,
        quiet: Boolean = false,
    ): Pair<LocalNetworkClockClient, Map<String, Any?>>? {
        val net = localNetwork ?: return null
        val saved = _state.value.clocks.firstOrNull { it.peripheral == id }
        val pending = pendingLocalClocks[id]
        val tried = HashSet<String>()
        for (host in listOfNotNull(saved?.host, pending?.host)) {
            if (!tried.add(host)) continue
            coroutineContext.ensureActive()
            if (!quiet) _state.update { it.copy(connectionState = "Connecting over Wi-Fi…") }
            net.connect(host, expecting = saved?.id ?: pending?.identity)?.let { return it }
        }
        return null
    }

    private suspend fun greetRediscoveredClock(
        net: LocalClockNetwork,
        match: LocalClockCandidate,
    ): Pair<LocalNetworkClockClient, Map<String, Any?>>? {
        // A blocking HTTP read may outlive cancellation. Let Bluetooth finish without joining
        // that read. Only the waiter in this race can adopt the result.
        val greeting = scope.async {
            if (match.host in rediscoveryGreetings) return@async null
            rediscoveryGreetings[match.host] = coroutineContext.job
            try {
                net.connect(match.host, expecting = match.identity)
            } finally {
                rediscoveryGreetings.remove(match.host)
            }
        }
        return try {
            greeting.await()
        } finally {
            greeting.cancel()
        }
    }

    private fun searchForLocalHost(
        id: String,
        net: LocalClockNetwork,
        rediscovered: MutableStateFlow<LocalClockCandidate?>,
    ) {
        if (hostSearch != null || !net.shouldSweep()) return
        val expected = _state.value.clocks.firstOrNull { it.peripheral == id }?.id
            ?: pendingLocalClocks[id]?.identity ?: return
        startHostSearch(net, expected) { match ->
            rediscovered.value = match
            preferLocalNetwork()
        }
    }

    private fun savedHost(id: String): String? = _state.value.clocks.firstOrNull { it.peripheral == id }?.host

    /**
     * Sweeps in the background, remembering each saved clock's address as it answers. The result is ready
     * as soon as [expected] is verified, or null if the sweep ends without it. The sweep itself stops once
     * every saved clock has answered, or if the result is cancelled. Only [expected] is saved at once: the
     * others are current in [state] straight away and saved together.
     */
    private fun startHostSearch(
        net: LocalClockNetwork,
        expected: String,
        onMatch: (LocalClockCandidate) -> Unit = {},
    ): Deferred<LocalClockCandidate?> {
        val match = CompletableDeferred<LocalClockCandidate?>()
        val unseen = _state.value.clocks.mapTo(HashSet()) { it.id }.apply { add(expected) }
        hostSearch?.cancel()
        hostSearch = scope.launch {
            try {
                net.discover { candidate ->
                    rememberLocalHosts(listOf(candidate), save = candidate.identity == expected)
                    if (candidate.identity == expected && match.complete(candidate)) onMatch(candidate)
                    unseen.remove(candidate.identity)
                    if (unseen.isEmpty()) {
                        saveLocalHosts()
                        this@launch.cancel()
                    }
                }
            } finally {
                saveLocalHosts()
            }
        }.also { search ->
            search.invokeOnCompletion { match.complete(null) }
            match.invokeOnCompletion { if (match.isCancelled) search.cancel() }
        }
        return match
    }

    private fun preferLocalNetwork() {
        val net = localNetwork ?: return
        val s = _state.value
        val clock = s.selected ?: return
        val host = clock.host ?: return
        if (upgradeCheck != null || s.activeLink != ClockLink.Bluetooth) return
        val last = lastUpgradeMs
        if (last != null && nowMs() - last < 60_000L) return
        val session = client ?: return
        fun sameSession(): Boolean {
            val cur = _state.value
            return foreground && client === session && transport.connected && cur.activeLink == ClockLink.Bluetooth &&
                cur.selected?.id == clock.id && cur.selected.host == host && cur.sessionReady
        }
        upgradeCheck = scope.launch {
            // Bluetooth can win while a cancelled HTTP read is still draining. Only this
            // background check waits for it, then verifies the address with a fresh hello.
            rediscoveryGreetings[host]?.join()
            if (!sameSession() || net.connect(host, expecting = clock.id) == null) return@launch
            if (!isActive || !sameSession() || _state.value.busy || pendingSave != null ||
                settingsUpdateJob != null || updateMonitor != null
            ) return@launch
            lastUpgradeMs = nowMs()
            client = null
            closeLink()
            _state.update { it.copy(sessionReady = false) }
            startReconnect()
        }
    }

    private suspend fun searchLocalNetwork(
        id: String,
        net: LocalClockNetwork,
    ): Pair<LocalNetworkClockClient, Map<String, Any?>>? {
        val expected = _state.value.clocks.firstOrNull { it.peripheral == id }?.id
            ?: pendingLocalClocks[id]?.identity ?: return null
        if (!net.shouldSweep()) return null
        val search = startHostSearch(net, expected)
        val match = try {
            search.await()
        } catch (e: CancellationException) {
            search.cancel()
            throw e
        } ?: return null
        return net.connect(match.host, expecting = expected)
    }

    private suspend fun adopt(
        next: ClockRequesting,
        greeting: Map<String, Any?>,
        peripheralId: String,
        link: ClockLink,
    ) {
        val identity = greeting["device_id"] as? String
        val caps = greeting["capabilities"].asStringListOrNull()
        if (identity == null || caps == null || "settings.patch" !in caps) {
            throw ClockError.Unavailable("This clock needs companion-compatible firmware.")
        }
        val known = _state.value.clocks.firstOrNull { it.peripheral == peripheralId }
        if (known != null && known.id != identity) {
            throw ClockError.Unavailable("This clock's identity changed. Remove it from My Clocks and add it again.")
        }
        val greetedIdentity = SchemaIdentity.fromHello(greeting)
        val curBefore = _state.value
        val needsStatus = curBefore.status.isEmpty() || greetedIdentity == null ||
            SchemaIdentity.fromHello(curBefore.hello) != greetedIdentity
        if (curBefore.selected?.id != identity) {
            schemaIdentity = null
            _state.update {
                it.copy(
                    settings = emptyMap(),
                    status = emptyMap(),
                    fields = emptyList(),
                    lastSettingsRefreshMs = null,
                    lastStatusRefreshMs = null,
                )
            }
        }
        val clockDeviceName = LocalClockIdentity.normalizedDeviceName(greeting["device_name"] as? String)
        val saved = _state.value.clocks.firstOrNull { it.id == identity }
            ?: SavedClock(identity, peripheralId, clockDeviceName ?: (greeting["name"] as? String) ?: "SugarClock")
        val host = link.host ?: saved.host
        val selectedNow = SavedClock(identity, peripheralId, saved.nickname, host)
        _state.update { it.copy(selected = selectedNow) }
        if (draftClockId != identity) restoreLocalSettings(selectedNow)
        client = next
        _state.update { it.copy(hello = greeting, activeLink = link, connectionState = "Loading settings…") }

        refreshSettings()
        if (needsStatus) refreshStatus()
        loadSchema(greeting, next)
        coroutineContext.ensureActive()

        val curAfter = _state.value
        val existingNickname = curAfter.clocks.firstOrNull { it.id == identity }?.nickname
            ?: curAfter.selected?.takeIf { it.id == identity }?.nickname
            ?: saved.nickname
        val reportedName = LocalClockIdentity.normalizedDeviceName(curAfter.settings["device_name"] as? String)
            ?: clockDeviceName
        val hasPendingRename = draftClockId == identity && "device_name" in curAfter.settingsDraft.changed
        val renamedDuringAdopt = existingNickname != saved.nickname
        val nickname = (if (!hasPendingRename && !renamedDuringAdopt) reportedName else null) ?: existingNickname
        val confirmed = SavedClock(identity, peripheralId, nickname, host)
        val updatedClocks = curAfter.clocks.toMutableList()
        val existingIdx = updatedClocks.indexOfFirst { it.id == identity }
        if (existingIdx >= 0) updatedClocks[existingIdx] = confirmed else updatedClocks.add(confirmed)
        pendingLocalClocks.remove(peripheralId)
        _state.update { it.copy(selected = confirmed, clocks = updatedClocks) }
        remember()
        refreshLocalDraft()
    }

    /** Stores any addresses remembered without saving. It writes the current ones, so it is safe at any time. */
    fun saveLocalHosts() {
        if (hostsUnsaved) remember()
    }

    fun rememberLocalHosts(found: List<LocalClockCandidate>, save: Boolean = true) {
        var changed = false
        val updated = _state.value.clocks.toMutableList()
        var selected = _state.value.selected
        for (candidate in found) {
            val idx = updated.indexOfFirst { it.id == candidate.identity }
            if (idx < 0) continue
            if (updated[idx].host != candidate.host) {
                updated[idx] = updated[idx].copy(host = candidate.host)
                if (selected?.id == candidate.identity) selected = selected.copy(host = candidate.host)
                changed = true
            }
            val deviceName = candidate.normalizedDeviceName
            if (deviceName != null && (updated[idx].nickname == candidate.name || updated[idx].nickname == "SugarClock")) {
                updated[idx] = updated[idx].copy(nickname = deviceName)
                if (selected?.id == candidate.identity) selected = selected.copy(nickname = deviceName)
                changed = true
            }
        }
        if (changed) {
            _state.update { it.copy(clocks = updated, selected = selected) }
            hostsUnsaved = true
        }
        if (save) saveLocalHosts()
    }

    /** Carries the number of the search a refresh started, so overlapping refreshes can't mix them up. */
    private class RefreshSweep : AbstractCoroutineContextElement(RefreshSweep) {
        companion object Key : CoroutineContext.Key<RefreshSweep>
        var number = 0
    }

    suspend fun refreshAvailability() {
        val sweep = RefreshSweep()
        try {
            withContext(sweep) { checkAvailability() }
        } catch (e: CancellationException) {
            // Opening a clock ends a search started here. That clock must not wait to be looked for.
            localNetwork?.allowSweepNow(cutShort = sweep.number)
            throw e
        }
    }

    private suspend fun checkAvailability() {
        val net = localNetwork ?: return
        if (!foreground) return
        val current = _state.value
        val others = current.clocks.filter { it.id != current.selected?.id }
        if (others.isNotEmpty()) {
            val avail = current.availability.toMutableMap()
            for (clock in others) {
                if (!avail.containsKey(clock.id)) avail[clock.id] = ClockAvailability.Checking
            }
            _state.update { it.copy(availability = avail) }
        }

        val found = LinkedHashMap<String, String>()
        coroutineScope {
            others.map { clock ->
                async {
                    val host = clock.host ?: return@async null
                    if (net.isAvailable(host, clock.id)) clock.id to host else null
                }
            }.awaitAll().filterNotNull().forEach { (id, host) -> found[id] = host }
        }

        val missing = others.filter { !found.containsKey(it.id) }
        val lastSweep = lastAvailabilitySweepMs
        if (missing.isNotEmpty() && hostSearch == null && net.shouldSweep() &&
            (lastSweep == null || nowMs() - lastSweep >= availabilitySweepIntervalMs)
        ) {
            lastAvailabilitySweepMs = nowMs()
            coroutineContext[RefreshSweep]?.number = net.nextSweep
            val candidates = net.discover()
            rememberLocalHosts(candidates)
            for (candidate in candidates) {
                if (missing.any { it.id == candidate.identity }) {
                    found[candidate.identity] = candidate.host
                }
            }
        }

        coroutineContext.ensureActive()
        val latest = _state.value
        val next = LinkedHashMap<String, ClockAvailability>()
        for (clock in latest.clocks) {
            if (clock.id == latest.selected?.id) continue
            if (others.any { it.id == clock.id }) {
                next[clock.id] = found[clock.id]?.let { ClockAvailability.OnWiFi(it) } ?: ClockAvailability.NotFound
            } else {
                latest.availability[clock.id]?.let { next[clock.id] = it }
            }
        }
        _state.update { it.copy(availability = next) }
    }

    suspend fun addLocalClock(candidate: LocalClockCandidate) {
        val existing = _state.value.clocks.firstOrNull { it.id == candidate.identity }
        if (existing != null) {
            rememberLocalHosts(listOf(candidate))
            connect(existing.peripheral)
            return
        }
        val pid = candidate.peripheralId ?: return
        pendingLocalClocks[pid] = candidate
        connect(pid)
    }

    suspend fun checkConnection() {
        val s = _state.value
        if (!foreground || s.busy || settingsUpdateJob != null || reconnectJob != null ||
            updateMonitor != null || !s.sessionReady || client == null
        ) return
        _state.update { it.copy(busy = true, checkingConnection = true) }
        try {
            refreshStatus()
        } catch (_: Exception) {
            client = null
            closeLink()
            _state.update { it.copy(sessionReady = false) }
        } finally {
            _state.update { it.copy(busy = false, checkingConnection = false) }
            if (!_state.value.sessionReady) startReconnect()
        }
    }

    private suspend fun loadSchema(hello: Map<String, Any?>, activeClient: ClockRequesting) {
        val identity = SchemaIdentity.fromHello(hello)
        val caps = hello["capabilities"].asStringListOrNull() ?: emptyList()
        if ("schema" !in caps) {
            schemaIdentity = null
            _state.update { it.copy(fields = emptyList()) }
            return
        }
        if (identity != null && _state.value.fields.isNotEmpty() && schemaIdentity == identity) return
        val cache = SchemaCache(preferences)
        if (identity != null) {
            cache.read(identity)?.let { cached ->
                schemaIdentity = identity
                _state.update { it.copy(fields = cached) }
                return
            }
        }
        schemaIdentity = null
        if (identity == null || schemaProgressIdentity != identity) {
            schemaProgress = SchemaProgress()
            schemaProgressIdentity = identity
        }
        val loaded = activeClient.schema(schemaProgress)
        coroutineContext.ensureActive()
        schemaIdentity = identity
        _state.update { it.copy(fields = loaded) }
        if (identity != null) cache.store(loaded, identity)
    }

    private suspend fun refreshSettings() {
        val activeClient = client ?: throw ClockError.Disconnected
        _state.update { it.copy(refreshingSettings = true) }
        try {
            val response = activeClient.request("settings.get")
            val loaded = response["settings"].asStringMapOrNull() ?: throw ClockError.Malformed
            coroutineContext.ensureActive()
            settingsDurable = response["saved"] == true
            settingsDurabilityReported = response["durability_reported"].asBoolOrNull() ?: true
            _state.update { it.copy(settings = loaded, lastSettingsRefreshMs = nowMs()) }
            verifyPendingSave(loaded, settingsDurable, settingsDurabilityReported)
            if (!_state.value.reconnecting) {
                refreshLocalDraft()
                val cur = _state.value
                val clockId = cur.selected?.id
                val reportedName = LocalClockIdentity.normalizedDeviceName(loaded["device_name"] as? String)
                if (clockId != null && reportedName != null &&
                    !(draftClockId == clockId && "device_name" in cur.settingsDraft.changed)
                ) {
                    val list = cur.clocks.toMutableList()
                    val idx = list.indexOfFirst { it.id == clockId }
                    if (idx >= 0 && list[idx].nickname != reportedName) {
                        list[idx] = list[idx].copy(nickname = reportedName)
                        _state.update { it.copy(clocks = list, selected = list[idx]) }
                        remember()
                    }
                }
            }
        } finally {
            _state.update { it.copy(refreshingSettings = false) }
        }
    }

    suspend fun refresh() {
        refreshSettings()
        refreshStatus()
    }

    private suspend fun refreshStatus() {
        val activeClient = client ?: throw ClockError.Disconnected
        val loadedStatus = activeClient.request("status.get")["status"].asStringMapOrNull() ?: emptyMap()
        coroutineContext.ensureActive()
        _state.update { it.copy(status = loadedStatus, lastStatusRefreshMs = nowMs()) }
    }

    private fun verifyPendingSave(
        loaded: Map<String, Any?>,
        durable: Boolean,
        durabilityReported: Boolean = true,
    ) {
        val pending = pendingSave ?: return
        val s = _state.value
        if (pending.clockId != s.selected?.id || s.saveReceipts[pending.clockId]?.id != pending.receiptId) return

        val legacyAcknowledged = !durabilityReported && pending.acknowledged
        if (!durable && !legacyAcknowledged) {
            updateReceiptPhase(pending.clockId, SavePhase.Unconfirmed)
            return
        }
        val matches = pending.expected.all { (key, expectedVal) ->
            loaded.containsKey(key) && jsonValuesEqual(expectedVal, loaded[key])
        }
        if (matches && (pending.acknowledged || !pending.containsSecrets)) {
            updateReceiptPhase(pending.clockId, SavePhase.Saved(nowMs()))
            if (s.settingsUpdatePhase == SettingsUpdatePhase.IDLE && s.settingsUpdateMessage.isNotEmpty()) {
                _state.update { it.copy(settingsUpdateMessage = "Updated on clock.") }
            }
            val submitted = submittedSettingsDraft
            if (draftClockId == pending.clockId && submitted != null) {
                val confirmedDraft = _state.value.settingsDraft.confirm(submitted, loaded, _state.value.fields)
                submittedSettingsDraft = null
                _state.update { it.copy(settingsDraft = confirmedDraft) }
                persistLocalSettings()
            }
            pendingSave = null
        } else {
            val nextPhase = if (pending.acknowledged) {
                SavePhase.Failed("The clock's saved values differ. Review your changes.")
            } else {
                SavePhase.Unconfirmed
            }
            updateReceiptPhase(pending.clockId, nextPhase)
            pendingSave = null
        }
    }

    private fun updateReceiptPhase(clockId: String, phase: SavePhase) {
        _state.update { s ->
            val current = s.saveReceipts[clockId] ?: return@update s
            s.copy(saveReceipts = s.saveReceipts + (clockId to current.copy(phase = phase)))
        }
    }

    private fun finishPendingAsUnconfirmed() {
        val pending = pendingSave ?: return
        if (_state.value.saveReceipts[pending.clockId]?.id == pending.receiptId) {
            updateReceiptPhase(pending.clockId, SavePhase.Unconfirmed)
        }
    }

    private fun linkConnectedInternal(): Boolean =
        _state.value.activeLink?.host != null || transport.connected

    private fun readyForOperationInternal(): Boolean =
        _state.value.sessionReady && linkConnectedInternal() && !_state.value.busy && updateMonitor == null

    private fun canAttemptConnectionInternal(): Boolean =
        transport.isPoweredOn || localNetwork != null

    private fun closeLink() {
        transport.close()
        _state.update { it.copy(activeLink = null) }
    }

    suspend fun prepareToAddClock(): Boolean {
        if (!_state.value.canChooseAnotherClock) return false
        settingsUpdateJob?.let {
            cancelSettingsUpdate()
            it.join()
        }
        val pending = reconnectJob
        stopReconnecting()
        val request = selectionRequest
        pending?.join()
        if (selectionRequest != request || !foreground || _state.value.busy || updateMonitor != null) {
            return false
        }
        disconnect()
        return true
    }

    fun cancelConnection() {
        if (updateMonitor != null || reconnectJob == null) return
        stopReconnecting()
    }

    fun stopReconnecting() {
        cancelSettingsUpdate()
        selectionRequest = UUID.randomUUID().toString()
        automaticReconnect = false
        reconnectJob?.cancel()
        updateMonitor?.cancel()
        hostSearch?.cancel(); hostSearch = null
        saveLocalHosts()
        upgradeCheck?.cancel(); upgradeCheck = null
        finishPendingAsUnconfirmed()
        closeLink()
        client = null
        _state.update {
            it.copy(
                sessionReady = false,
                connectionState = "Not connected",
                message = "",
                updateMonitorActive = false,
            )
        }
    }

    suspend fun retrySelected() {
        if (updateMonitor != null) return
        reconnectJob?.let {
            it.cancel()
            closeLink()
            it.join()
        }
        _state.value.selected?.let { connect(it.peripheral) }
    }

    suspend fun perform(action: suspend () -> Unit) {
        if (!readyForOperationInternal() || _state.value.settingsUpdatePhase != SettingsUpdatePhase.IDLE) return
        unconfirmedChange = false
        _state.update { it.copy(busy = true, message = "") }
        try {
            action()
        } catch (_: CancellationException) {
            return
        } catch (e: Exception) {
            if (!foreground) return
            if (canRetryConnection(e)) {
                unconfirmedChange = true
                client = null
                closeLink()
                _state.update {
                    it.copy(
                        sessionReady = false,
                        message = "Connection interrupted. Check saved settings before trying your change again.",
                    )
                }
            } else {
                _state.update { it.copy(message = e.message ?: "Operation failed.") }
            }
        } finally {
            _state.update { it.copy(busy = false) }
            if (!_state.value.sessionReady) startReconnect()
        }
    }

    suspend fun save(patch: Map<String, Any?>, fromSettingsUpdate: Boolean = false): Boolean {
        val s = _state.value
        val clock = s.selected ?: return false
        val activeClient = client ?: return false
        if (patch.isEmpty() || !readyForOperationInternal()) return false
        if (s.settingsUpdatePhase != SettingsUpdatePhase.IDLE && !fromSettingsUpdate) return false

        val receipt = SaveReceipt(
            id = UUID.randomUUID().toString(),
            clockId = clock.id,
            keys = patch.keys,
            phase = SavePhase.Saving,
        )
        pendingSave = null
        _state.update {
            it.copy(
                saveReceipts = it.saveReceipts + (clock.id to receipt),
                busy = true,
                operationTitle = "Saving…",
                message = "",
            )
        }

        val secretKeys = s.fields.filter { it["type"] == "secret" }.mapNotNull { it["key"] as? String }.toSet()
        val expected = LinkedHashMap<String, Any?>()
        for ((key, value) in patch) {
            if (key in secretKeys) {
                expected["${key}_configured"] = value != null && value != ""
            } else {
                expected[key] = value
            }
        }
        val containsSecrets = patch.keys.any { it in secretKeys }
        var acknowledged = false

        return try {
            activeClient.save(patch)
            acknowledged = true
            pendingSave = PendingSave(receipt.id, clock.id, expected, acknowledged = true, containsSecrets = containsSecrets)
            updateReceiptPhase(clock.id, SavePhase.Checking)

            val readbackAttempts = if (_state.value.activeLink?.host != null) 3 else 1
            for (attempt in 1..readbackAttempts) {
                try {
                    refreshSettings()
                    break
                } catch (e: Exception) {
                    if (attempt < readbackAttempts && canRetryConnection(e) && foreground && e !is CancellationException) {
                        delay(350)
                        continue
                    }
                    throw e
                }
            }
            _state.value.saveReceipts[clock.id]?.phase is SavePhase.Saved
        } catch (e: Exception) {
            if (canRetryConnection(e) || isUncertainPersistence(e) || !foreground || e is CancellationException) {
                pendingSave = PendingSave(receipt.id, clock.id, expected, acknowledged = acknowledged, containsSecrets = containsSecrets)
                updateReceiptPhase(clock.id, SavePhase.Unconfirmed)
                client = null
                closeLink()
                _state.update { it.copy(sessionReady = false) }
            } else {
                updateReceiptPhase(clock.id, SavePhase.Failed(e.message ?: "Save failed."))
            }
            false
        } finally {
            _state.update { it.copy(busy = false) }
            if (!_state.value.sessionReady) startReconnect()
        }
    }

    suspend fun command(op: String, fields: Map<String, Any?> = emptyMap()) {
        _state.update { it.copy(operationTitle = "Updating clock…") }
        perform {
            val activeClient = client ?: throw ClockError.Disconnected
            val result = activeClient.request(op, fields)
            val msg = if (result["state"] == "queued") {
                "Request queued. The clock is completing the operation."
            } else {
                "Request applied."
            }
            _state.update { it.copy(message = msg) }
            if (op.startsWith("ota.")) {
                val clock = _state.value.selected
                if (clock != null) {
                    val ota = _state.value.status["ota"].asStringMapOrNull() ?: emptyMap()
                    val expected = if (op == "ota.install") ota["available_version"] as? String else null
                    monitorUpdate(clock, expected)
                }
            } else {
                refresh()
            }
        }
    }

    private fun monitorUpdate(clock: SavedClock, expected: String?) {
        updateMonitor?.cancel()
        val watchId = UUID.randomUUID().toString()
        updateWatchId = watchId
        if (expected != null) preferences.putString("update.expected.${clock.id}", expected)
        _state.update {
            it.copy(
                updateMessage = "Update request accepted. Waiting for the clock; Bluetooth may temporarily disconnect.",
                updatingClock = true,
                updateMonitorActive = true,
            )
        }
        updateMonitor = scope.launch {
            val deadlineJob = scope.launch {
                delay(updateWatchTimeoutMs)
                if (updateWatchId == watchId && updateMonitor?.isActive == true) {
                    _state.update {
                        it.copy(
                            updateMessage = "Automatic reconnection timed out. Reconnect from My Clocks and check the current version and update status."
                        )
                    }
                    updateMonitor?.cancel()
                }
            }
            var ownsBusy = false
            try {
                while (isActive) {
                    delay(updatePollIntervalMs)
                    if (!isActive) return@launch
                    if (_state.value.busy) continue
                    ownsBusy = true
                    _state.update { it.copy(busy = true) }
                    try {
                        if (!linkConnectedInternal()) establish(clock.peripheral)
                        refresh()
                        coroutineContext.ensureActive()
                        val ota = _state.value.status["ota"].asStringMapOrNull() ?: emptyMap()
                        val otaState = (ota["state"] as? String) ?: ""
                        val progress = ota["progress"].asIntOrNull() ?: 0
                        _state.update { it.copy(updateMessage = "Clock update: $otaState · $progress%") }
                        if (expected != null && ota["current_version"] == expected && ota["pending_verification"] == false) {
                            preferences.remove("update.expected.${clock.id}")
                            ownsBusy = false
                            _state.update {
                                it.copy(
                                    updateMessage = "Reconnected. Firmware $expected passed startup validation.",
                                    sessionReady = true,
                                    connectionState = "Connected",
                                    busy = false,
                                )
                            }
                            return@launch
                        }
                        if (updateRequestSettled(ota)) {
                            val msg = if (ota["request_failed"] == true) {
                                "Reconnected. The clock couldn’t reach the update service; try again later."
                            } else {
                                "Reconnected · $otaState. ${(ota["error"] as? String).orEmpty()} ${(ota["deferral"] as? String).orEmpty()}".trim()
                            }
                            ownsBusy = false
                            _state.update {
                                it.copy(
                                    updateMessage = msg,
                                    sessionReady = true,
                                    connectionState = "Connected",
                                    busy = false,
                                )
                            }
                            return@launch
                        }
                    } catch (e: CancellationException) {
                        throw e
                    } catch (_: Exception) {
                        client = null
                        closeLink()
                        _state.update {
                            it.copy(
                                sessionReady = false,
                                updateMessage = "Waiting to reconnect. The clock may be updating or rebooting.",
                            )
                        }
                    }
                    ownsBusy = false
                    _state.update { it.copy(busy = false) }
                }
            } finally {
                deadlineJob.cancel()
                if (ownsBusy) _state.update { it.copy(busy = false) }
                if (updateWatchId == watchId) {
                    updateWatchId = null
                    updateMonitor = null
                    _state.update { it.copy(updatingClock = false, updateMonitorActive = false) }
                    startReconnect()
                }
            }
        }
    }

    suspend fun loadCachedWiFiNetworks(): List<Map<String, Any?>> {
        val activeClient = client ?: return _state.value.networks
        if (!readyForOperationInternal() || _state.value.settingsUpdatePhase != SettingsUpdatePhase.IDLE) {
            return _state.value.networks
        }
        val response = runCatching { activeClient.request("wifi.results") }.getOrNull() ?: return _state.value.networks
        val found = response["networks"].asMapListOrNull()?.takeIf { it.isNotEmpty() } ?: return _state.value.networks
        val merged = mergeWiFiNetworks(found, _state.value.networks)
        _state.update { it.copy(networks = merged) }
        return merged
    }

    suspend fun scanWiFi(pollDelayMs: Long = 1_500L): Boolean {
        val activeClient = client ?: return false
        if (!readyForOperationInternal() || _state.value.settingsUpdatePhase != SettingsUpdatePhase.IDLE) return false
        _state.update {
            it.copy(busy = true, scanningWiFi = true, wifiScanMessage = "", operationTitle = "Finding networks…")
        }
        return try {
            activeClient.request("wifi.scan")
            for (poll in 0 until 15) {
                val wait = if (poll == 0 && pollDelayMs >= 500L) minOf(pollDelayMs * 2, 2_500L) else pollDelayMs
                if (wait > 0) delay(wait)
                val response = activeClient.request("wifi.results")
                val scanning = response["scanning"].asBoolOrNull() ?: throw ClockError.Malformed
                val nets = response["networks"].asMapListOrNull() ?: throw ClockError.Malformed
                if (!scanning) {
                    val emptyMsg = if (NearbyNetwork.sorted(nets).isEmpty()) {
                        "No networks found. Try again or enter a hidden network."
                    } else ""
                    _state.update { it.copy(networks = nets, wifiScanMessage = emptyMsg) }
                    return true
                }
            }
            _state.update { it.copy(wifiScanMessage = "The search took too long. Try again.") }
            false
        } catch (e: Exception) {
            _state.update { it.copy(wifiScanMessage = "Couldn’t finish the search. Reconnect and try again.") }
            if (canRetryConnection(e)) {
                client = null
                closeLink()
                _state.update { it.copy(sessionReady = false) }
            }
            false
        } finally {
            _state.update { it.copy(busy = false, scanningWiFi = false) }
            if (!_state.value.sessionReady) startReconnect()
        }
    }

    fun renameSelected(rawName: String) {
        val name = LocalClockIdentity.normalizedDeviceName(rawName) ?: return
        val selectedId = _state.value.selected?.id ?: return
        val list = _state.value.clocks.toMutableList()
        val idx = list.indexOfFirst { it.id == selectedId }
        if (idx < 0) return
        list[idx] = list[idx].copy(nickname = name)
        _state.update { it.copy(clocks = list, selected = list[idx]) }
        remember()
    }

    /**
     * Persists the selected clock's nickname onto the clock when supported by firmware
     * so other devices discovering it over Wi-Fi display the same label.
     */
    suspend fun syncSelectedDeviceName(): Boolean {
        val cur = _state.value
        val clock = cur.selected ?: return false
        val name = LocalClockIdentity.normalizedDeviceName(clock.nickname) ?: return false
        if (!cur.hasField("device_name")) return false
        if (LocalClockIdentity.normalizedDeviceName(cur.settings["device_name"] as? String) == name) {
            if (draftClockId == clock.id && "device_name" in cur.settingsDraft.changed && cur.canEditSettingsDraft) {
                setDraft(cur.settingsDraft.discardChange("device_name", cur.settings, cur.fields))
            }
            return true
        }
        if (cur.canSend) {
            val draftBeforeSave = cur.settingsDraft.text["device_name"]
            val saved = save(mapOf("device_name" to name))
            val latest = _state.value
            val currentNickname = LocalClockIdentity.normalizedDeviceName(latest.selected?.nickname)
            val currentDraft = latest.settingsDraft.text["device_name"]
            val draftStillCovered = currentDraft == draftBeforeSave ||
                LocalClockIdentity.normalizedDeviceName(currentDraft) == name
            if (saved && latest.selected?.id == clock.id && draftClockId == clock.id &&
                currentNickname == name && draftStillCovered &&
                "device_name" in latest.settingsDraft.changed && latest.canEditSettingsDraft
            ) {
                setDraft(latest.settingsDraft.discardChange("device_name", latest.settings, latest.fields))
            }
            return saved
        }
        if (cur.canEditSettingsDraft) {
            updateDraftText(name, "device_name")
        }
        return false
    }

    suspend fun identifyClock(): Boolean {
        val activeClient = client ?: return false
        if (!_state.value.canSend) return false
        return runCatching { activeClient.request("identify"); true }.getOrDefault(false)
    }

    suspend fun testAlarmSound(style: Int, hz: Int): Boolean {
        val activeClient = client ?: return false
        if (!_state.value.canSend) return false
        return runCatching { activeClient.request("alarm.test", mapOf("style" to style, "hz" to hz)); true }
            .getOrDefault(false)
    }

    suspend fun stopAlarmSound() {
        val activeClient = client ?: return
        if (!_state.value.canSend) return
        runCatching { activeClient.request("alarm.stop") }
    }

    suspend fun triggerGlucoseTest() {
        val activeClient = client ?: return
        if (!_state.value.canSend) return
        runCatching { activeClient.request("glucose.test") }
    }

    suspend fun stepDisplay(direction: String): String? {
        val activeClient = client ?: return null
        if (!_state.value.canSend || _state.value.activeLink?.host == null) return null
        val op = if (direction == "prev") "display.prev" else "display.next"
        val resp = runCatching { activeClient.request(op) }.getOrNull() ?: return null
        return resp["mode"] as? String
    }

    suspend fun tryUpgradeToLocalWiFi() {
        val net = localNetwork ?: return
        val clock = _state.value.selected ?: return
        if (_state.value.activeLink != ClockLink.Bluetooth) return
        if (startHostSearch(net, clock.id).await() != null) {
            lastUpgradeMs = null
            preferLocalNetwork()
        }
    }

    fun disconnect() {
        stopReconnecting()
        pendingSave = null
        settingsDurable = false
        settingsDurabilityReported = true
        schemaIdentity = null
        draftClockId = null
        submittedSettingsDraft = null
        _state.update {
            it.copy(
                lastSettingsRefreshMs = null,
                lastStatusRefreshMs = null,
                selected = null,
                settings = emptyMap(),
                status = emptyMap(),
                hello = emptyMap(),
                fields = emptyList(),
                networks = emptyList(),
                wifiScanMessage = "",
                settingsDraft = SettingsDraft(),
                localRestoreFailed = false,
                localPersistenceFailed = false,
                settingsUpdateMessage = "",
                draftStorageMessage = "",
            )
        }
        remember()
    }

    fun remove(clock: SavedClock) {
        if (!_state.value.canChooseAnotherClock) return
        try {
            localSettingsStore.remove(clock.id)
        } catch (_: Exception) {
            _state.update {
                it.copy(
                    draftStorageMessage = "Couldn’t remove this clock’s encrypted local changes. Unlock your phone and try again."
                )
            }
            return
        }
        if (_state.value.selected?.id == clock.id) disconnect()
        _state.update { s ->
            s.copy(
                clocks = s.clocks.filter { it.id != clock.id },
                saveReceipts = s.saveReceipts - clock.id,
            )
        }
        SchemaCache(preferences).remove(clock.id)
        remember()
    }

    /**
     * Debug-only preview state injection (never invoked in production).
     */
    internal fun applyPreviewState(transform: (ClockState) -> ClockState) {
        _state.update(transform)
    }

    companion object {
        fun canRetryConnection(error: Throwable): Boolean =
            error is ClockError.Disconnected || error is ClockError.Timeout

        fun isUncertainPersistence(error: Throwable): Boolean =
            error is ClockError.Rejected &&
                (error.detail == "persistence_failed" || error.detail.startsWith("persistence_failed:"))

        fun updateRequestSettled(ota: Map<String, Any?>): Boolean {
            if (ota["request_pending"] == true) return false
            if (ota["request_failed"] == true) return true
            return (ota["state"] as? String) in setOf("error", "deferred", "update_available", "idle")
        }

        fun mergeWiFiNetworks(
            fresh: List<Map<String, Any?>>,
            cached: List<Map<String, Any?>>,
        ): List<Map<String, Any?>> {
            val bySsid = LinkedHashMap<String, Map<String, Any?>>()
            for (entry in cached) {
                val ssid = (entry["ssid"] as? String)?.takeIf { it.isNotEmpty() } ?: continue
                bySsid[ssid] = entry
            }
            for (entry in fresh) {
                val ssid = (entry["ssid"] as? String)?.takeIf { it.isNotEmpty() } ?: continue
                bySsid[ssid] = entry
            }
            return bySsid.values.toList()
        }
    }
}
