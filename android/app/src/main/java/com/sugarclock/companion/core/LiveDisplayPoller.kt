package com.sugarclock.companion.core

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.util.Locale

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
 * (`GET /api/display/frame` with ETag caching) and periodically pins MAC identity
 * via `/api/debug` so a DHCP reassignment cannot display another clock's readings.
 */
class LiveDisplayPoller(
    private val scope: CoroutineScope,
    private val http: LocalHTTP = HttpUrlLocalHTTP(defaultTimeoutMs = 3_000),
    private val nowMs: () -> Long = { System.currentTimeMillis() },
) {
    private val _state = MutableStateFlow(LiveDisplayState())
    val state: StateFlow<LiveDisplayState> = _state.asStateFlow()

    private var pollJob: Job? = null
    private var activeHost: String? = null
    private var activeIdentity: String? = null
    private var verifiedIdentityAtMs: Long? = null
    private var consecutiveFailures = 0
    private var etag: String? = null

    fun start(host: String?, expectedIdentity: String?) {
        if (host.isNullOrEmpty() || expectedIdentity.isNullOrEmpty()) {
            stop(clearFrame = true)
            return
        }
        if (activeHost == host && activeIdentity == expectedIdentity && pollJob?.isActive == true) return
        val changedTarget = activeHost != host || activeIdentity != expectedIdentity
        stop(clearFrame = changedTarget)
        activeHost = host
        activeIdentity = expectedIdentity
        pollJob = scope.launch {
            while (isActive) {
                val delayMs = fetchOnce(host, expectedIdentity)
                delay(delayMs)
            }
        }
    }

    fun stop(clearFrame: Boolean = false) {
        pollJob?.cancel()
        pollJob = null
        activeHost = null
        activeIdentity = null
        verifiedIdentityAtMs = null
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
        if (_state.value.switching) return
        _state.value = _state.value.copy(switching = true)
        try {
            coordinator.stepDisplay(direction)?.let { mode ->
                _state.value = _state.value.copy(modeName = friendlyMode(mode))
            }
            delay(160)
            fetchOnce(host, expected)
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
        if (LocalClockIdentity.identityFromMAC(mac) != expectedIdentity) return false
        verifiedIdentityAtMs = nowMs()
        return true
    }

    private suspend fun fetchOnce(host: String, expectedIdentity: String): Long {
        val lastVerified = verifiedIdentityAtMs
        if (lastVerified == null || nowMs() - lastVerified >= 30_000L) {
            if (!verifyIdentity(host, expectedIdentity)) {
                verifiedIdentityAtMs = null
                etag = null
                _state.value = _state.value.copy(live = false, hasFrame = false)
                return 2_000L
            }
        }
        val headers = etag?.let { mapOf("If-None-Match" to it) } ?: emptyMap()
        val resp = runCatching {
            http.send(LocalHttpRequest("GET", "http://$host/api/display/frame", headers = headers, timeoutMs = 3_000))
        }.getOrNull()
        if (resp == null) {
            recordFailure()
            return 1_500L
        }
        val modeHeader = resp.headers["x-display-mode"]
        val nextMode = if (!modeHeader.isNullOrEmpty()) friendlyMode(modeHeader) else _state.value.modeName
        return when {
            resp.statusCode == 204 -> {
                consecutiveFailures = 0
                _state.value = _state.value.copy(modeName = nextMode)
                250L
            }
            resp.statusCode == 304 -> {
                consecutiveFailures = 0
                _state.value = _state.value.copy(modeName = nextMode, live = true)
                350L
            }
            resp.statusCode == 200 && resp.body.size == BYTE_COUNT -> {
                consecutiveFailures = 0
                etag = resp.headers["etag"]
                _state.value = _state.value.copy(
                    rgb = resp.body,
                    modeName = nextMode,
                    hasFrame = true,
                    live = true,
                )
                350L
            }
            else -> {
                recordFailure()
                1_500L
            }
        }
    }

    private fun recordFailure() {
        verifiedIdentityAtMs = null
        consecutiveFailures += 1
        if (consecutiveFailures >= 2) {
            etag = null
            _state.value = _state.value.copy(live = false, hasFrame = false)
        } else {
            _state.value = _state.value.copy(live = false)
        }
    }

    companion object {
        const val COLUMNS = 32
        const val ROWS = 8
        const val BYTE_COUNT = COLUMNS * ROWS * 3

        fun friendlyMode(raw: String): String =
            CompanionSpec.friendlyDisplayModes[raw]
                ?: raw.replace('_', ' ').lowercase(Locale.US)
                    .split(' ').joinToString(" ") { w -> w.replaceFirstChar { it.uppercase(Locale.US) } }
    }
}
