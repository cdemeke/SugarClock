package com.sugarclock.companion.core

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.io.EOFException
import java.io.IOException
import java.net.SocketException
import java.util.Locale
import kotlin.coroutines.coroutineContext

data class LiveDisplayState(
    val rgb: ByteArray = ByteArray(LiveDisplayPoller.BYTE_COUNT),
    val hasFrame: Boolean = false,
    val modeName: String = "",
    val live: Boolean = false,
    val switching: Boolean = false,
) {
    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is LiveDisplayState) return false
        return hasFrame == other.hasFrame && modeName == other.modeName &&
            live == other.live && switching == other.switching && rgb.contentEquals(other.rgb)
    }

    override fun hashCode(): Int {
        var r = rgb.contentHashCode()
        r = 31 * r + hasFrame.hashCode()
        r = 31 * r + modeName.hashCode()
        r = 31 * r + live.hashCode()
        r = 31 * r + switching.hashCode()
        return r
    }
}

/**
 * Fetches live 32x8 RGB pixel frames from a SugarClock on the local Wi-Fi
 * (`GET /api/display/frame` with ETag caching) and verifies the clock's eFuse
 * identity on every frame (`X-Device-Id` header, or `/api/debug` MAC check on
 * older firmware) so a DHCP reassignment cannot display another clock's readings.
 */
class LiveDisplayPoller(
    private val scope: CoroutineScope,
    private val http: LocalHTTP = HttpUrlLocalHTTP(defaultTimeoutMs = 3_000),
    private val nowMs: () -> Long = { System.nanoTime() / 1_000_000L },
    private val dashboard: ClockCoordinator? = null,
) {
    private val _state = MutableStateFlow(LiveDisplayState())
    val state: StateFlow<LiveDisplayState> = _state.asStateFlow()

    private var readingJob: Job? = null
    private var pollJob: Job? = null
    private var frameExpiry: Job? = null
    private var activeHost: String? = null
    private var activeIdentity: String? = null
    private var consecutiveFailures = 0
    private var etag: String? = null
    private var retryArmed = false
    private var lastRetryMs: Long? = null

    private fun ClockState.ownsDisplay(host: String, identity: String) =
        foreground && sessionReady && activeLink?.host == host && selected?.id == identity

    private fun ClockState.displayBlocked() =
        settingsUpdatePhase != SettingsUpdatePhase.IDLE || updateMonitorActive ||
            updatingClock || reconnecting || (busy && !checkingConnection)

    internal fun updateDashboard(state: ClockState, host: String, identity: String) {
        when {
            !state.ownsDisplay(host, identity) -> stop(clearFrame = true)
            state.displayBlocked() -> stop()
            state.checkingConnection -> pauseForHeartbeat()
            else -> start(host, identity)
        }
    }

    // Give status traffic priority. Only a verified reply after the check can
    // extend the live indicator beyond one normal polling interval.
    private fun pauseForHeartbeat() {
        if (pollJob == null) return
        cancelRequests()
        if (_state.value.live && frameExpiry == null) {
            frameExpiry = scope.launch {
                delay(FRAME_INTERVAL_MS)
                _state.value = _state.value.copy(live = false)
            }
        }
    }

    fun start(host: String?, expectedIdentity: String?) {
        if (host.isNullOrEmpty() || expectedIdentity.isNullOrEmpty()) {
            stop(clearFrame = true)
            return
        }
        if (activeHost != host || activeIdentity != expectedIdentity) {
            stop(clearFrame = true)
        } else if (pollJob?.isActive == true) return
        activeHost = host
        activeIdentity = expectedIdentity
        pollJob = scope.launch {
            while (isActive) {
                val delayMs = if (_state.value.switching) FRAME_INTERVAL_MS else fetchOnce(host, expectedIdentity)
                delay(delayMs)
            }
        }
    }

    private fun cancelRequests() {
        retryArmed = false
        readingJob?.cancel()
        readingJob = null
        pollJob?.cancel()
        pollJob = null
    }

    fun stop(clearFrame: Boolean = false) {
        cancelRequests()
        frameExpiry?.cancel()
        frameExpiry = null
        activeHost = null
        activeIdentity = null
        consecutiveFailures = 0
        etag = null
        _state.value = if (clearFrame) {
            LiveDisplayState()
        } else {
            _state.value.copy(live = false)
        }
    }

    fun loadSamplePreviewFrame() {
        val frame = ByteArray(BYTE_COUNT)
        val glyphs = mapOf(
            '1' to intArrayOf(0b010, 0b110, 0b010, 0b010, 0b010, 0b010, 0b111),
            '8' to intArrayOf(0b01110, 0b10001, 0b10001, 0b01110, 0b10001, 0b10001, 0b01110),
        )
        fun plot(x: Int, y: Int, r: Int, g: Int, b: Int) {
            if (x !in 0 until COLUMNS || y !in 0 until ROWS) return
            val i = (y * COLUMNS + x) * 3
            frame[i] = r.toByte()
            frame[i + 1] = g.toByte()
            frame[i + 2] = b.toByte()
        }
        val r = 108; val g = 247; val b = 160
        for ((ch, ox, w) in listOf(Triple('1', 5, 3), Triple('1', 10, 3), Triple('8', 15, 5))) {
            val rows = glyphs[ch] ?: continue
            rows.forEachIndexed { dy, bits ->
                for (dx in 0 until w) {
                    if ((bits and (1 shl (w - 1 - dx))) != 0) plot(ox + dx, dy, r, g, b)
                }
            }
        }
        for (x in 22..26) plot(x, 3, r, g, b)
        plot(24, 1, r, g, b); plot(25, 2, r, g, b); plot(25, 4, r, g, b); plot(24, 5, r, g, b)
        _state.value = LiveDisplayState(rgb = frame, hasFrame = true, modeName = "Blood Sugar", live = true)
    }

    suspend fun step(direction: String, coordinator: ClockCoordinator) {
        val host = activeHost ?: return
        val expected = activeIdentity ?: return
        val polling = pollJob ?: return
        if (_state.value.switching) return
        retryArmed = false
        _state.value = _state.value.copy(switching = true)
        try {
            coordinator.stepDisplay(direction)?.let { mode ->
                if (pollJob !== polling) return
                _state.value = _state.value.copy(modeName = friendlyMode(mode))
            }
            delay(160)
            if (pollJob === polling) fetchOnce(host, expected)
        } finally {
            _state.value = _state.value.copy(switching = false)
        }
    }

    private suspend fun verifyIdentity(host: String, expectedIdentity: String): Boolean {
        val resp = runCatching {
            http.send(LocalHttpRequest("GET", "http://$host/api/debug", timeoutMs = 3_000))
        }.getOrNull() ?: return false
        if (resp.statusCode !in 200..299) return false
        val json = JsonCodec.decodeObjectOrNull(resp.body.toString(Charsets.UTF_8)) ?: return false
        val mac = json["mac"] as? String ?: return false
        return LocalClockIdentity.identityFromMAC(mac) == expectedIdentity.uppercase(Locale.US)
    }

    /**
     * Verifies that [resp] belongs to [expectedIdentity]. Newer firmware binds
     * the eFuse identity directly via `X-Device-Id`; older firmware falls back
     * to checking `/api/debug` before publishing any fetched frame or live state.
     */
    private suspend fun verifyFrameIdentity(
        host: String,
        expectedIdentity: String,
        resp: LocalHttpResponse,
    ): Boolean {
        val headerId = resp.headers["x-device-id"]?.trim()?.uppercase(Locale.US)
        if (!headerId.isNullOrEmpty()) {
            return headerId == expectedIdentity.uppercase(Locale.US)
        }
        return verifyIdentity(host, expectedIdentity)
    }

    // A poll can wake on the same tick as a dashboard change, before its collector runs.
    private fun canPoll(host: String, identity: String): Boolean {
        val state = dashboard?.state?.value ?: return true
        return state.ownsDisplay(host, identity) && !state.displayBlocked() && !state.checkingConnection
    }

    private fun Throwable.isDroppedRead(): Boolean {
        // Coroutine stack recovery can copy the exception across the IO dispatcher.
        // Only unwrap that same-type copy. Connect and route errors subclass SocketException.
        val error = cause?.takeIf { it.javaClass == javaClass && it.message == message } ?: this
        return when (error.javaClass) {
            EOFException::class.java -> error.cause == null
            IOException::class.java -> error.cause is EOFException
            SocketException::class.java -> error.cause !is IOException &&
                error.message?.contains("connection reset", ignoreCase = true) == true
            else -> false
        }
    }

    internal suspend fun fetchOnce(host: String, expectedIdentity: String): Long {
        val armed = retryArmed
        retryArmed = false
        if (!canPoll(host, expectedIdentity)) return FRAME_INTERVAL_MS
        val polling = pollJob
        val owner = dashboard?.dashboardSession(host, expectedIdentity)
        val headers = buildMap {
            etag?.let { put("If-None-Match", it) }
            if (owner != null) put("X-R", "1")
        }
        val started = nowMs()
        val result = runCatching {
            http.send(LocalHttpRequest("GET", "http://$host/api/display/frame", headers = headers, timeoutMs = 3_000))
        }
        coroutineContext.ensureActive()
        if (pollJob !== polling || !canPoll(host, expectedIdentity)) return 500L
        val resp = result.getOrNull()
        if (resp == null) {
            recordFailure()
            // Advance just the next scheduled GET. A second loss follows normal
            // backoff, and a stream alternating good and lost frames is rate limited.
            val now = nowMs()
            if (armed && polling != null && polling === coroutineContext[Job] && !_state.value.switching &&
                result.exceptionOrNull()?.isDroppedRead() == true && now - started in 0 until EARLY_LOSS_MS &&
                lastRetryMs?.let { now - it < RETRY_COOLDOWN_MS } != true) {
                lastRetryMs = now
                return RETRY_DELAY_MS
            }
            return 1_500L
        }
        val validStatus = (resp.statusCode == 204 && resp.body.isEmpty()) ||
            (resp.statusCode == 304 && resp.body.isEmpty() && etag != null && _state.value.hasFrame) ||
            (resp.statusCode == 200 && resp.body.size == BYTE_COUNT)
        if (!validStatus) {
            readingJob?.cancel()
            recordFailure()
            return 1_500L
        }
        val verified = verifyFrameIdentity(host, expectedIdentity, resp)
        coroutineContext.ensureActive()
        if (pollJob !== polling || !canPoll(host, expectedIdentity)) return 500L
        if (!verified) {
            readingJob?.cancel()
            etag = null
            consecutiveFailures = 0
            _state.value = _state.value.copy(live = false, hasFrame = false)
            return 2_000L
        }
        val hint = resp.headers["x-r"]
        if (owner != null && hint != null && !_state.value.switching && activeHost == host &&
            activeIdentity == expectedIdentity && resp.headers["x-device-id"]?.uppercase(Locale.US) == expectedIdentity) {
            dashboard.refreshReading(hint, owner, expectedIdentity, nowMs())?.let { readingJob = it }
        }
        val modeHeader = resp.headers["x-display-mode"]
        val nextMode = if (!modeHeader.isNullOrEmpty()) friendlyMode(modeHeader) else _state.value.modeName
        if (resp.statusCode != 204) {
            frameExpiry?.cancel()
            frameExpiry = null
        }
        return when (resp.statusCode) {
            204 -> {
                consecutiveFailures = 0
                _state.value = _state.value.copy(modeName = nextMode)
                250L
            }
            304 -> {
                retryArmed = armed
                consecutiveFailures = 0
                _state.value = _state.value.copy(modeName = nextMode, live = true)
                FRAME_INTERVAL_MS
            }
            else -> {
                retryArmed = !_state.value.switching
                consecutiveFailures = 0
                etag = resp.headers["etag"]
                _state.value = _state.value.copy(
                    rgb = resp.body,
                    modeName = nextMode,
                    hasFrame = true,
                    live = true,
                )
                FRAME_INTERVAL_MS
            }
        }
    }

    private fun recordFailure() {
        consecutiveFailures += 1
        if (consecutiveFailures >= 2) {
            etag = null
            _state.value = _state.value.copy(live = false, hasFrame = false)
        } else {
            _state.value = _state.value.copy(live = false)
        }
    }

    companion object {
        private const val FRAME_INTERVAL_MS = 350L
        private const val EARLY_LOSS_MS = 250L
        private const val RETRY_DELAY_MS = 50L
        private const val RETRY_COOLDOWN_MS = 5_000L
        const val COLUMNS = 32
        const val ROWS = 8
        const val BYTE_COUNT = COLUMNS * ROWS * 3

        fun friendlyMode(raw: String): String =
            CompanionSpec.friendlyDisplayModes[raw]
                ?: raw.replace('_', ' ').lowercase(Locale.US)
                    .split(' ').joinToString(" ") { w -> w.replaceFirstChar { it.uppercase(Locale.US) } }
    }
}
