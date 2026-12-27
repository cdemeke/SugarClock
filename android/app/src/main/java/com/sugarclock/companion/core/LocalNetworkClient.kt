package com.sugarclock.companion.core

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.io.ByteArrayOutputStream
import java.io.EOFException
import java.io.IOException
import java.net.HttpURLConnection
import java.net.Inet4Address
import java.net.NetworkInterface
import java.net.SocketException
import java.net.SocketTimeoutException
import java.net.URL
import java.util.Locale
import kotlin.coroutines.coroutineContext
import kotlin.math.abs
import kotlin.time.TimeMark
import kotlin.time.TimeSource

data class LocalHttpRequest(
    val method: String,
    val url: String,
    val headers: Map<String, String> = emptyMap(),
    val body: ByteArray? = null,
    val timeoutMs: Int = 6_000,
)

data class LocalHttpResponse(
    val statusCode: Int,
    val body: ByteArray,
    val headers: Map<String, String> = emptyMap(),
)

interface LocalHTTP {
    // On debug/config/status GETs, report EOF or socket loss only before a response
    // code. Setup failures and broken bodies must not look like a lost GET.
    suspend fun send(request: LocalHttpRequest): LocalHttpResponse
}

// Classify on the IO dispatcher, before coroutine stack recovery can wrap the cause.
private class DroppedResponse(cause: IOException) : IOException(cause)

private fun IOException.isDroppedResponse(): Boolean = when (javaClass) {
    DroppedResponse::class.java -> true
    IOException::class.java -> cause is EOFException
    EOFException::class.java, SocketException::class.java -> cause !is IOException
    else -> false
}

// A setup error or broken body (including an HTTP error body) is not a lost GET.
private fun IOException.statusFailure(awaitingStatus: Boolean): Exception = when {
    this is SocketTimeoutException -> this
    awaitingStatus && isDroppedResponse() -> DroppedResponse(this)
    else -> ClockError.Disconnected
}

class HttpUrlLocalHTTP(
    private val defaultTimeoutMs: Int = 6_000,
    private val dispatcher: CoroutineDispatcher = Dispatchers.IO,
    private val openConnection: (URL) -> HttpURLConnection = { it.openConnection() as HttpURLConnection },
) : LocalHTTP {
    override suspend fun send(request: LocalHttpRequest): LocalHttpResponse =
        withContext(dispatcher) {
            var conn: HttpURLConnection? = null
            var awaitingStatus = false
            try {
                conn = openConnection(URL(request.url))
                conn.requestMethod = request.method
                conn.connectTimeout = request.timeoutMs.coerceAtLeast(500)
                conn.readTimeout = (request.timeoutMs * 2).coerceAtLeast(1_000)
                conn.useCaches = false
                conn.instanceFollowRedirects = false
                conn.setRequestProperty("Cache-Control", "no-cache")
                conn.setRequestProperty("Connection", "close")
                for ((k, v) in request.headers) {
                    conn.setRequestProperty(k, v)
                }
                val payload = request.body
                if (payload != null) {
                    conn.doOutput = true
                    conn.setRequestProperty("Content-Type", "application/json")
                    conn.setFixedLengthStreamingMode(payload.size)
                    conn.outputStream.use { it.write(payload) }
                }
                awaitingStatus = true
                val code = conn.responseCode
                awaitingStatus = false
                val stream = if (code in 200..399) conn.inputStream else conn.errorStream
                val data = if (stream != null) {
                    stream.use { input ->
                        val out = ByteArrayOutputStream()
                        val buf = ByteArray(4096)
                        while (true) {
                            val n = input.read(buf)
                            if (n <= 0) break
                            out.write(buf, 0, n)
                        }
                        out.toByteArray()
                    }
                } else {
                    ByteArray(0)
                }
                val respHeaders = LinkedHashMap<String, String>()
                conn.headerFields?.forEach { (k, values) ->
                    if (k != null && !values.isNullOrEmpty()) {
                        respHeaders[k.lowercase(Locale.US)] = values.first()
                    }
                }
                LocalHttpResponse(statusCode = code, body = data, headers = respHeaders)
            } catch (e: IOException) {
                if (request.method == "GET" &&
                    ("X-SugarClock-Status" in request.headers || request.url.endsWith("/api/config") ||
                        request.url.endsWith("/api/debug"))
                ) throw e.statusFailure(awaitingStatus)
                throw e
            } finally {
                conn?.disconnect()
            }
        }
}

object LocalClockIdentity {
    private const val LOCAL_ONLY_PREFIX = CompanionSpec.ProtocolConstants.LOCAL_ONLY_UUID_PREFIX

    fun identityFromMAC(mac: String): String? {
        val parts = mac.split(':')
        if (parts.size != 6) return null
        if (!parts.all { it.length == 2 && it.all { c -> c in "0123456789abcdefABCDEF" } }) return null
        return parts.reversed().joinToString("").uppercase(Locale.US)
    }

    fun nameFor(identity: String): String = "SugarClock-${identity.take(6)}"

    /** Trims whitespace and clips on a codepoint boundary so UTF-8 length fits firmware NVS storage. */
    fun normalizedDeviceName(raw: String?, maxBytes: Int = 47): String? {
        val trimmed = raw?.trim() ?: return null
        if (trimmed.isEmpty() || maxBytes <= 0) return null
        if (trimmed.toByteArray(Charsets.UTF_8).size <= maxBytes) return trimmed
        val out = StringBuilder()
        var bytes = 0
        var i = 0
        while (i < trimmed.length) {
            val cp = trimmed.codePointAt(i)
            val charCount = Character.charCount(cp)
            val piece = trimmed.substring(i, i + charCount)
            val pieceBytes = piece.toByteArray(Charsets.UTF_8).size
            if (bytes + pieceBytes > maxBytes) break
            out.append(piece)
            bytes += pieceBytes
            i += charCount
        }
        return out.toString().trim().takeIf { it.isNotEmpty() }
    }

    fun peripheralIdFor(identity: String): String? {
        if (identity.length != 12 || !identity.all { it.isDigit() || it.lowercaseChar() in 'a'..'f' }) {
            return null
        }
        return LOCAL_ONLY_PREFIX + identity.uppercase(Locale.US)
    }

    fun isLocalOnly(id: String): Boolean = id.uppercase(Locale.US).startsWith(LOCAL_ONLY_PREFIX)

    fun normalizedHost(text: String): String? {
        var host = text.trim()
        for (scheme in listOf("http://", "https://")) {
            if (host.lowercase(Locale.US).startsWith(scheme)) {
                host = host.substring(scheme.length)
            }
        }
        while (host.endsWith("/")) host = host.dropLast(1)
        val allowed = host.all { it in 'a'..'z' || it in 'A'..'Z' || it in '0'..'9' || it == '.' || it == '-' || it == ':' }
        return if (host.isNotEmpty() && host.length <= 253 && allowed) host else null
    }
}

data class LocalClockCandidate(
    val host: String,
    val identity: String,
    val firmware: String,
    val deviceName: String? = null,
) {
    val id: String get() = identity
    val name: String get() = LocalClockIdentity.nameFor(identity)
    val normalizedDeviceName: String? get() = LocalClockIdentity.normalizedDeviceName(deviceName)
    val displayName: String get() = normalizedDeviceName ?: name
    val peripheralId: String? get() = LocalClockIdentity.peripheralIdFor(identity)

    fun displayRow(savedNickname: String? = null): Pair<String, String> {
        val localName = LocalClockIdentity.normalizedDeviceName(savedNickname)
        val title = normalizedDeviceName ?: localName ?: name
        val detail = if (savedNickname != null) "Already in My Clocks" else "Firmware $firmware"
        val subtitle = if (title != name) "$name · $host · $detail" else "$host · $detail"
        return title to subtitle
    }
}

object LocalClockSchema {
    val all: List<CompanionSpec.FieldSpec> = CompanionSpec.fields
    private val byKey: Map<String, CompanionSpec.FieldSpec> = all.associateBy { it.key }
    private val wifiMetadata: List<CompanionSpec.FieldSpec> = CompanionSpec.wifiMetadata
    private val colors: Set<String> = CompanionSpec.colorKeys

    private fun supported(field: CompanionSpec.FieldSpec, config: Map<String, Any?>): Boolean =
        config.containsKey(field.key) || config.containsKey("has_${field.key}")

    fun fieldsSupportedBy(config: Map<String, Any?>): List<Map<String, Any?>> =
        all.filter { supported(it, config) }.map { field ->
            val entry = LinkedHashMap<String, Any?>()
            entry["key"] = field.key
            entry["type"] = field.type
            field.min?.let { entry["min"] = it }
            field.max?.let { entry["max"] = it }
            field.maxLength?.let { entry["max_length"] = it }
            entry
        }

    fun settingsFromHttp(config: Map<String, Any?>): Map<String, Any?> {
        val settings = LinkedHashMap<String, Any?>()
        for (field in all + wifiMetadata) {
            if (!supported(field, config)) continue
            when {
                field.type == "secret" -> {
                    val configured = config["has_${field.key}"].asBoolOrNull()
                        ?: !((config[field.key] as? String).orEmpty().isEmpty())
                    settings["${field.key}_configured"] = configured
                }
                field.key in colors && config[field.key] is String -> {
                    colorFromHex(config[field.key] as String)?.let { settings[field.key] = it }
                }
                config[field.key] != null -> settings[field.key] = config[field.key]
            }
        }
        return settings
    }

    fun httpBodyForPatch(patch: Map<String, Any?>): Map<String, Any?> {
        val body = LinkedHashMap<String, Any?>()
        for ((key, value) in patch) {
            val field = byKey[key] ?: throw ClockError.Rejected("unsupported_field: $key")
            when {
                field.type == "secret" -> {
                    val text = value as? String
                    if (text.isNullOrEmpty()) {
                        throw ClockError.Unavailable(
                            "Removing a saved password or key isn’t available over Wi-Fi. Enter a replacement, or use the clock’s web page."
                        )
                    }
                    body[key] = text
                }
                key in colors && value.asIntOrNull() != null -> {
                    val num = value.asIntOrNull()!!
                    body[key] = String.format(Locale.US, "#%06x", num and 0xFFFFFF)
                }
                else -> body[key] = value
            }
        }
        return body
    }

    fun colorFromHex(hex: String): Int? {
        if (hex.length != 7 || !hex.startsWith("#")) return null
        return hex.substring(1).toIntOrNull(16)
    }
}

// The first saved greeting, pinned config and verifying status share one extra GET.
// A failed recovery spends part of the normal reconnect delay, never another turn.
internal class ReconnectRetry(private val time: TimeSource) {
    private var started: TimeMark? = null
    val spent: Boolean get() = started != null
    var elapsedMs: Long = 0L
        private set

    suspend fun send(http: LocalHTTP, request: LocalHttpRequest): LocalHttpResponse {
        if (request.method != "GET") return http.send(request)
        if (started == null) {
            val sent = time.markNow()
            try {
                return http.send(request)
            } catch (e: IOException) {
                coroutineContext.ensureActive()
                if (!e.isDroppedResponse() || sent.elapsedNow().inWholeMilliseconds >= 500) throw e
                started = time.markNow()
            }
        }
        // The adapter allows 500 ms to connect and 1 s per read. Bound the
        // verification GET too if config needed the retry.
        val recovery = checkNotNull(started)
        return try {
            withTimeoutOrNull(1_500L - recovery.elapsedNow().inWholeMilliseconds) {
                http.send(request.copy(timeoutMs = 500))
            } ?: throw ClockError.Timeout
        } finally {
            elapsedMs = recovery.elapsedNow().inWholeMilliseconds
        }
    }
}

class LocalNetworkClockClient(
    val host: String,
    private val http: LocalHTTP,
    expecting: String? = null,
) : ClockRequesting {
    override var requestTimeoutMs: Long = 6_000L
    private var nextId = 1
    private var lastConfig: Map<String, Any?>? = null
    private var expectedIdentity: String? = expecting
    private var identityRejected = false

    private fun newResponse(): LinkedHashMap<String, Any?> {
        val id = nextId
        nextId = if (nextId >= 0xFFFF) 1 else nextId + 1
        val response = LinkedHashMap<String, Any?>()
        response["v"] = 1
        response["id"] = id
        response["state"] = "applied"
        return response
    }

    override suspend fun request(operation: String, fields: Map<String, Any?>): Map<String, Any?> {
        if (operation == "hello") return hello()
        val response = newResponse()
        when (operation) {
            "settings.get" -> {
                val read = settings()
                response["settings"] = read.values
                response["saved"] = read.saved
                response["durability_reported"] = read.durabilityReported
            }
            "schema.get" -> {
                val page = fields["page"].asIntOrNull() ?: 0
                response["fields"] = if (page == 0) schema(null) else emptyList<Map<String, Any?>>()
                response["more"] = false
            }
            "status.get" -> response["status"] = status()
            "settings.patch" -> {
                save(fields["patch"].asStringMapOrNull() ?: emptyMap())
                response["saved"] = settings().saved
            }
            "wifi.scan" -> {
                val (code, body) = send("POST", "/api/wifi/scan/refresh")
                if (code !in 200..299 || (body["started"] != true && body["scanning"] != true)) {
                    throw ClockError.Rejected("scan_failed")
                }
                response["state"] = "queued"
            }
            "wifi.results" -> {
                val body = get("/api/wifi/scan")
                val err = body["error"] as? String
                if (!err.isNullOrEmpty()) throw ClockError.Rejected("scan_failed")
                response["scanning"] = body["scanning"].asBoolOrNull() ?: false
                response["networks"] = (body["networks"].asMapListOrNull() ?: emptyList()).map { net ->
                    mapOf(
                        "ssid" to (net["ssid"] ?: ""),
                        "rssi" to (net["rssi"] ?: -100),
                        "enterprise" to (net["enterprise"] ?: false),
                        "auth" to (net["enc"] ?: 0),
                    )
                }
            }
            "wifi.trial" -> {
                startWiFiTrial(fields["patch"].asStringMapOrNull() ?: emptyMap())
                response["state"] = "queued"
            }
            "identify" -> {
                val (code, _) = send("POST", "/api/identify")
                if (code !in 200..299) throw ClockError.Rejected("unsupported_operation")
            }
            "alarm.test" -> {
                val styleNames = listOf("steady", "chirp", "warble", "siren", "mix")
                val rawStyle = fields["style"].asIntOrNull() ?: 0
                val styleName = styleNames.getOrElse(rawStyle) { "steady" }
                val hz = (fields["hz"].asIntOrNull() ?: 2800).coerceIn(200, 8000)
                val ms = if (rawStyle == 4) 6000 else 3000
                val (code, _) = send("POST", "/api/test/tone?style=$styleName&freq=$hz&ms=$ms")
                if (code !in 200..299) throw ClockError.Rejected("unsupported_operation")
            }
            "alarm.stop" -> {
                val (code, _) = send("POST", "/api/test/sound/stop")
                if (code !in 200..299) throw ClockError.Rejected("unsupported_operation")
            }
            "glucose.test" -> {
                val (code, _) = send("POST", "/api/test/glucose")
                if (code !in 200..299) throw ClockError.Rejected("unsupported_operation")
                response["state"] = "queued"
            }
            "display.prev", "display.next" -> {
                val path = if (operation == "display.prev") "/api/display/prev" else "/api/display/next"
                val (code, body) = send("POST", path)
                if (code !in 200..299) {
                    throw ClockError.Rejected((body["error"] as? String) ?: "unsupported_operation")
                }
                (body["mode"] as? String)?.let { response["mode"] = it }
            }
            "ota.check", "ota.install" -> {
                val ota = get("/api/ota/status")
                if (ota["request_pending"].asBoolOrNull() == null || ota["request_failed"].asBoolOrNull() == null) {
                    throw ClockError.Unavailable(
                        "This clock’s firmware can’t confirm update requests over Wi-Fi. Use its web page to check or install firmware updates."
                    )
                }
                val path = if (operation == "ota.check") "/api/ota/check" else "/api/ota/install"
                val (code, body) = send("POST", path)
                if (code !in 200..299) {
                    val err = body["error"] as? String ?: "internal"
                    val mapped = when {
                        code == 412 -> "deferred"
                        err == "no_update_available" -> "no_update"
                        err == "ota_busy" -> "busy"
                        else -> err
                    }
                    throw ClockError.Rejected(mapped)
                }
                response["state"] = "queued"
            }
            else -> throw ClockError.Rejected("unsupported_operation")
        }
        return response
    }

    override suspend fun schema(progress: SchemaProgress?): List<Map<String, Any?>> {
        val config = lastConfig?.also { verifyIdentity() } ?: get("/api/config").also { lastConfig = it }
        return LocalClockSchema.fieldsSupportedBy(config)
    }

    override suspend fun save(patch: Map<String, Any?>) {
        val body = LocalClockSchema.httpBodyForPatch(patch)
        val (code, response) = send("POST", "/api/config", body)
        if (code !in 200..299) {
            throw ClockError.Rejected((response["error"] as? String) ?: "http_$code")
        }
    }

    internal suspend fun hello(retry: ReconnectRetry? = null): Map<String, Any?> {
        val greeting = newResponse()
        val identity = verifyIdentity(retry)
        val status = get("/api/status")
        val firmware = (status["firmware_version"] as? String)?.takeIf { it.isNotEmpty() }
            ?: throw ClockError.Malformed
        greeting["device_id"] = identity
        greeting["name"] = LocalClockIdentity.nameFor(identity)
        greeting["firmware"] = firmware
        greeting["hardware"] = (status["hardware"] as? String) ?: "ulanzi-tc001-esp32-4mb"
        greeting["capabilities"] = CompanionSpec.ProtocolConstants.localCapabilities
        greeting["max_message"] = Frame.MAXIMUM
        greeting["transport"] = "wifi"
        greeting["host"] = host
        LocalClockIdentity.normalizedDeviceName(status["device_name"] as? String)?.let {
            greeting["device_name"] = it
        }
        return greeting
    }

    internal data class SettingsRead(
        val values: Map<String, Any?>,
        val saved: Boolean,
        val durabilityReported: Boolean,
    )

    internal data class ReconnectRead(
        val status: Map<String, Any?>,
        val fields: List<Map<String, Any?>>,
    )

    // The greeting has already pinned the host. Keep config private until the
    // very next read verifies it (in-band MAC, or debug on legacy firmware).
    // Derive both outputs from this response, never a previous lastConfig.
    internal suspend fun reconnect(
        firmware: String,
        retry: ReconnectRetry? = null,
        onSettings: (SettingsRead) -> Unit,
    ): ReconnectRead {
        if (expectedIdentity == null || identityRejected) throw ClockError.Disconnected
        val (code, config) = send("GET", "/api/config", strictJson = true, retry = retry)
        if (code != 200) throw ClockError.Disconnected
        val fields = LocalClockSchema.fieldsSupportedBy(config)
        if (fields.isEmpty()) throw ClockError.Malformed
        val current = status(expectedFirmware = firmware, retry = retry) {
            coroutineContext.ensureActive()
            if (identityRejected) throw ClockError.Disconnected
            onSettings(settings(config))
        }
        coroutineContext.ensureActive()
        // Legacy diagnostics tolerate missing endpoints, never a different MAC.
        if (identityRejected) throw ClockError.Disconnected
        return ReconnectRead(current, fields)
    }

    private suspend fun settings(): SettingsRead {
        val config = get("/api/config")
        lastConfig = config
        return settings(config)
    }

    private fun settings(config: Map<String, Any?>): SettingsRead {
        val durabilityReported = config.containsKey("configuration_saved")
        return SettingsRead(
            values = LocalClockSchema.settingsFromHttp(config),
            saved = config["configuration_saved"].asBoolOrNull() == true,
            durabilityReported = durabilityReported,
        )
    }

    private suspend fun status(
        expectedFirmware: String? = null,
        retry: ReconnectRetry? = null,
        verified: suspend () -> Unit = {},
    ): Map<String, Any?> {
        val (code, clock) = send("GET", "/api/status", companionStatus = true, retry = retry)
        if (code != 200) throw ClockError.Disconnected
        val version = clock["firmware_version"] as? String
        if (expectedFirmware != null && version != null && version != expectedFirmware) throw ClockError.Disconnected
        if ("companion" in clock) {
            val current = companionStatus(clock)
            verified()
            return current
        }

        // Old firmware ignored the header. Finish the verified GET without
        // repeating it, and keep the final check after all optional reads.
        verifyIdentity()
        if (version.isNullOrEmpty()) throw ClockError.Malformed
        // Release verified settings before waiting on optional legacy diagnostics.
        verified()
        val wifi = runCatching { get("/api/wifi/status") }.getOrDefault(emptyMap())
        val config = runCatching { get("/api/config") }.getOrDefault(emptyMap())
        val ota = runCatching { get("/api/ota/status") }.getOrDefault(emptyMap())
        val glucoseResult = runCatching { get("/api/test/glucose/result") }.getOrDefault(emptyMap())
        verifyIdentity()
        return statusFields(clock, wifi, config, ota, glucoseResult, !(wifi["ssid"] as? String).isNullOrEmpty())
    }

    // A present but incomplete extension is never a legacy response. In
    // particular, do not let fallbacks imply an idle trial or completed OTA.
    private fun companionStatus(clock: Map<String, Any?>): Map<String, Any?> {
        val snapshot = clock["companion"].asStringMapOrNull() ?: throw ClockError.Malformed
        val wifi = snapshot["wifi"].asStringMapOrNull() ?: throw ClockError.Malformed
        val checks = wifi["checks"].asStringMapOrNull() ?: throw ClockError.Malformed
        val ota = snapshot["ota"].asStringMapOrNull() ?: throw ClockError.Malformed
        val result = snapshot["glucose_result"].asStringMapOrNull() ?: throw ClockError.Malformed
        val saved = wifi["network_saved"] as? Boolean ?: throw ClockError.Malformed
        val trials = setOf("idle", "associating", "authenticating", "connected", "failed_auth",
            "failed_no_ap", "failed_save", "failed_timeout")
        val states = setOf("idle", "checking", "update_available", "deferred", "downloading", "verifying", "pending_reboot", "error")
        val age = clock["data_age_sec"].asLongOrNull() ?: throw ClockError.Malformed
        if (snapshot["v"] != 1 || (clock["firmware_version"] as? String).isNullOrEmpty() ||
            clock["valid"] !is Boolean || clock["wifi_connected"] !is Boolean ||
            clock["wifi_ip"] !is String || clock["state"] !is String || clock["trend"] !is String ||
            listOf("glucose", "delta", "wifi_rssi").any { clock[it] !is Int } ||
            (clock["failure_count"] as? Int ?: -1) < 0 || age !in -1L..0xffff_ffffL ||
            snapshot["configuration_saved"] !is Boolean ||
            wifi["state"] !in setOf("idle", "connecting", "connected", "retry_wait", "setup_ap") ||
            wifi["trial"] !in trials || wifi["detail"] !is String ||
            listOf("dns", "data").any { checks[it] !in setOf("ok", "fail", "unknown") } ||
            ota["state"] !in states || (ota["progress"] as? Int ?: -1) !in 0..100 ||
            ota["current_version"] != clock["firmware_version"] || ota["available_version"] !is String ||
            ota["last_error"] !is String || ota["safety_reason"] !is String ||
            ota["pending_verification"] !is Boolean || ota["request_pending"] !is Boolean ||
            ota["request_failed"] !is Boolean || result["pending"] !is Boolean || result["http_code"] !is Int
        ) throw ClockError.Malformed
        verifyIdentity(snapshot["mac"] as? String)
        return statusFields(clock, wifi, snapshot, ota, result, saved)
    }

    private fun statusFields(
        clock: Map<String, Any?>,
        wifi: Map<String, Any?>,
        config: Map<String, Any?>,
        ota: Map<String, Any?>,
        glucoseResult: Map<String, Any?>,
        networkSaved: Boolean,
    ): Map<String, Any?> {
        val pending = ota["request_pending"].asBoolOrNull()
        val failed = ota["request_failed"].asBoolOrNull()
        fun probe(v: Any?): Int = when (v as? String) {
            "ok" -> 1
            "fail" -> 2
            else -> 0
        }
        val checks = wifi["checks"].asStringMapOrNull() ?: emptyMap()
        val out = LinkedHashMap<String, Any?>()
        out["wifi"] = if (clock["wifi_connected"] == true) "CONNECTED"
        else ((wifi["state"] as? String) ?: "unknown").uppercase(Locale.US)
        out["trial"] = (wifi["trial"] as? String) ?: "idle"
        out["trial_detail"] = (wifi["detail"] as? String) ?: ""
        out["network_saved"] = networkSaved
        out["configuration_saved"] = config["configuration_saved"].asBoolOrNull() == true
        out["internet_dns"] = probe(checks["dns"])
        out["provider_reachable"] = probe(checks["data"])
        out["data_received"] = clock["valid"].asBoolOrNull() ?: false
        out["provider_failures"] = clock["failure_count"].asIntOrNull() ?: 0
        glucoseResult["pending"].asBoolOrNull()?.let { out["provider_fetching"] = it }
        glucoseResult["http_code"].asIntOrNull()?.let { out["provider_http"] = it }
        out["ota"] = mapOf(
            "state" to ((ota["state"] as? String) ?: "unknown"),
            "progress" to (ota["progress"].asIntOrNull() ?: 0),
            "current_version" to ((ota["current_version"] as? String) ?: (clock["firmware_version"] as? String) ?: ""),
            "available_version" to ((ota["available_version"] as? String) ?: ""),
            "error" to ((ota["last_error"] as? String) ?: ""),
            "deferral" to ((ota["safety_reason"] as? String) ?: ""),
            "pending_verification" to (ota["pending_verification"].asBoolOrNull() ?: false),
            "request_pending" to if (pending == null || failed == null) true else pending,
            "request_failed" to if (pending == false) (failed ?: false) else false,
        )
        clock["data_age_sec"].asDoubleOrNull()?.takeIf { it >= 0 }?.let { out["data_age_ms"] = it * 1000.0 }
        clock["wifi_rssi"].asIntOrNull()?.let { out["wifi_rssi"] = it }
        clock["glucose"].asIntOrNull()?.let { out["glucose"] = it }
        clock["delta"].asIntOrNull()?.let { out["delta"] = it }
        (clock["trend"] as? String)?.let { out["trend"] = it }
        (clock["state"] as? String)?.let { out["display_state"] = it }
        (clock["wifi_ip"] as? String)?.takeIf { it.isNotEmpty() }?.let { out["wifi_ip"] = it }
        return out
    }

    private suspend fun startWiFiTrial(patch: Map<String, Any?>) {
        val security = patch["wifi_security"].asIntOrNull() ?: 0
        val passwordKey = if (security == 1) "wifi_eap_password" else "wifi_password"
        val password: String = when {
            !patch.containsKey(passwordKey) -> throw ClockError.Unavailable(
                "Enter the network password to change Wi-Fi from this phone."
            )
            patch[passwordKey] == null -> ""
            patch[passwordKey] is String -> patch[passwordKey] as String
            else -> throw ClockError.Unavailable(
                "Enter the network password to change Wi-Fi from this phone."
            )
        }
        val body = mapOf(
            "ssid" to ((patch["wifi_ssid"] as? String) ?: ""),
            "security" to security,
            "eap_method" to (patch["wifi_eap_method"].asIntOrNull() ?: 0),
            "identity" to ((patch["wifi_identity"] as? String) ?: ""),
            "anon_identity" to ((patch["wifi_anon_identity"] as? String) ?: ""),
            "validate_ca" to (patch["wifi_validate_ca"].asBoolOrNull() ?: false),
            "password" to password,
        )
        val (code, response) = send("POST", "/api/wifi/connect", body)
        if (code !in 200..299) {
            throw ClockError.Rejected((response["error"] as? String) ?: "http_$code")
        }
    }

    private suspend fun get(path: String, retry: ReconnectRetry? = null): Map<String, Any?> {
        val (code, body) = send("GET", path, retry = retry)
        if (code !in 200..299) throw ClockError.Disconnected
        if (path != "/api/debug") verifyIdentity()
        return body
    }

    private suspend fun verifyIdentity(retry: ReconnectRetry? = null): String {
        val debug = get("/api/debug", retry)
        return verifyIdentity(debug["mac"] as? String)
    }

    private fun verifyIdentity(mac: String?): String {
        val identity = mac?.let { LocalClockIdentity.identityFromMAC(it) }
        if (identity == null || (expectedIdentity != null && expectedIdentity != identity)) {
            lastConfig = null
            identityRejected = true
            throw ClockError.Disconnected
        }
        expectedIdentity = identity
        return identity
    }

    private suspend fun send(
        method: String,
        path: String,
        body: Map<String, Any?>? = null,
        companionStatus: Boolean = false,
        strictJson: Boolean = companionStatus,
        retry: ReconnectRetry? = null,
    ): Pair<Int, Map<String, Any?>> {
        if (method != "GET") verifyIdentity()
        val url = "http://$host$path"
        val bodyBytes = body?.let { JsonCodec.encodeSorted(it).toByteArray(Charsets.UTF_8) }
        val response = try {
            val request = LocalHttpRequest(
                method = method,
                url = url,
                headers = if (companionStatus) mapOf("X-SugarClock-Status" to "1", "Cache-Control" to "no-cache") else emptyMap(),
                body = bodyBytes,
                timeoutMs = requestTimeoutMs.toInt(),
            )
            retry?.send(http, request) ?: http.send(request)
        } catch (e: CancellationException) {
            throw e
        } catch (e: ClockError) {
            throw e
        } catch (e: SocketTimeoutException) {
            throw ClockError.Timeout
        } catch (_: Exception) {
            throw ClockError.Disconnected
        }
        coroutineContext.ensureActive()
        if (response.body.isEmpty() && !strictJson) return response.statusCode to emptyMap()
        val parsed = if (strictJson) JsonCodec.decodeSingleObjectOrNull(response.body)
            else JsonCodec.decodeObjectOrNull(response.body.toString(Charsets.UTF_8))
        if (parsed == null) {
            if (response.statusCode in 200..299) throw ClockError.Malformed
            return response.statusCode to emptyMap()
        }
        return response.statusCode to parsed
    }
}

class LocalClockNetwork(
    private val http: LocalHTTP = HttpUrlLocalHTTP(),
    private val probeHttp: LocalHTTP = HttpUrlLocalHTTP(defaultTimeoutMs = 1_500),
    private val hosts: () -> List<String> = { LocalSubnet.candidateHosts() },
    private val minimumSweepIntervalMs: Long = 30_000L,
    private val nowMs: () -> Long = { System.currentTimeMillis() },
) {
    private val _candidates = MutableStateFlow<List<LocalClockCandidate>>(emptyList())
    val candidates: StateFlow<List<LocalClockCandidate>> = _candidates.asStateFlow()

    private val _searching = MutableStateFlow(false)
    val searching: StateFlow<Boolean> = _searching.asStateFlow()

    private val _searched = MutableStateFlow(false)
    val searched: StateFlow<Boolean> = _searched.asStateFlow()

    private var lastSweepMs: Long? = null
    private var activeSearches = 0

    fun client(host: String, expecting: String? = null): LocalNetworkClockClient =
        LocalNetworkClockClient(host = host, http = http, expecting = expecting)

    suspend fun connect(
        host: String,
        expecting: String?,
    ): Pair<LocalNetworkClockClient, Map<String, Any?>>? = connect(host, expecting, greetingRetry = null)

    internal suspend fun connect(
        host: String,
        expecting: String?,
        greetingRetry: ReconnectRetry?,
    ): Pair<LocalNetworkClockClient, Map<String, Any?>>? {
        val c = client(host = host, expecting = expecting)
        c.requestTimeoutMs = 2_500L
        val greeting = try {
            c.hello(greetingRetry?.takeIf { expecting != null })
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            return null
        }
        val found = greeting["device_id"] as? String ?: return null
        if (expecting != null && found != expecting) return null
        c.requestTimeoutMs = 6_000L
        return c to greeting
    }

    fun shouldSweep(now: Long = nowMs()): Boolean {
        val last = lastSweepMs ?: return true
        return now - last >= minimumSweepIntervalMs
    }

    suspend fun discover(): List<LocalClockCandidate> {
        lastSweepMs = nowMs()
        activeSearches += 1
        _searching.value = true
        try {
            val addresses = hosts()
            val semaphore = Semaphore(64)
            val found = coroutineScope {
                addresses.map { host ->
                    async(Dispatchers.IO) {
                        semaphore.withPermit {
                            probeHost(host, probeHttp)
                        }
                    }
                }.awaitAll().filterNotNull()
            }.sortedWith(compareBy { numericIpSortKey(it.host) })
            coroutineContext.ensureActive()
            _candidates.value = found
            return found
        } finally {
            activeSearches = maxOf(0, activeSearches - 1)
            _searching.value = activeSearches > 0
            _searched.value = true
        }
    }

    suspend fun probe(host: String): LocalClockCandidate? = probeHost(host, http)

    suspend fun isAvailable(host: String, identity: String): Boolean =
        probeHost(host, probeHttp)?.identity == identity

    companion object {
        internal suspend fun probeHost(host: String, http: LocalHTTP): LocalClockCandidate? {
            suspend fun getJson(path: String, timeoutMs: Int): Map<String, Any?>? {
                val resp = runCatching {
                    http.send(LocalHttpRequest("GET", "http://$host$path", timeoutMs = timeoutMs))
                }.getOrNull() ?: return null
                if (resp.statusCode !in 200..299) return null
                return JsonCodec.decodeObjectOrNull(resp.body.toString(Charsets.UTF_8))
            }

            val status = getJson("/api/status", 1_500) ?: return null
            val firmware = (status["firmware_version"] as? String)?.takeIf { it.isNotEmpty() } ?: return null
            val isClock = status.containsKey("glucose") ||
                (status["hardware"] as? String)?.startsWith("ulanzi-tc001") == true
            if (!isClock) return null
            val debug = getJson("/api/debug", 4_000) ?: return null
            val mac = debug["mac"] as? String ?: return null
            val identity = LocalClockIdentity.identityFromMAC(mac) ?: return null
            val deviceName = LocalClockIdentity.normalizedDeviceName(status["device_name"] as? String)
            return LocalClockCandidate(host = host, identity = identity, firmware = firmware, deviceName = deviceName)
        }

        private fun numericIpSortKey(host: String): String =
            host.split('.').joinToString(".") { it.padStart(5, '0') }
    }
}

object LocalSubnet {
    fun candidateHosts(limit: Int = 1022): List<String> {
        val result = LinkedHashSet<String>()
        val interfaces = runCatching { NetworkInterface.getNetworkInterfaces()?.toList() }.getOrNull()
            ?: return emptyList()
        for (iface in interfaces) {
            if (!iface.isUp || iface.isLoopback) continue
            val name = iface.name.lowercase(Locale.US)
            // Wi-Fi or wired LAN interfaces only; skip cellular/VPN/tunnels
            if (!(name.startsWith("wlan") || name.startsWith("eth") || name.startsWith("en") || name.startsWith("ap"))) {
                continue
            }
            for (addr in iface.interfaceAddresses) {
                val inet = addr.address as? Inet4Address ?: continue
                val prefixLen = addr.networkPrefixLength.toInt().coerceIn(0, 32)
                val bytes = inet.address
                val own = ((bytes[0].toLong() and 0xFF) shl 24) or
                    ((bytes[1].toLong() and 0xFF) shl 16) or
                    ((bytes[2].toLong() and 0xFF) shl 8) or
                    (bytes[3].toLong() and 0xFF)
                val mask = if (prefixLen == 0) 0L else (0xFFFF_FFFFL shl (32 - prefixLen)) and 0xFFFF_FFFFL
                result.addAll(hosts(own, mask, limit))
            }
        }
        return result.toList()
    }

    internal fun hosts(own: Long, mask: Long, limit: Int): List<String> {
        val invMask = mask.inv() and 0xFFFF_FFFFL
        val effective = if (invMask > (limit + 1).toLong()) 0xFFFF_FF00L else mask
        val network = own and effective
        val broadcast = network or (effective.inv() and 0xFFFF_FFFFL)
        if (broadcast <= network + 1) return emptyList()
        val addresses = ArrayList<Long>()
        var ip = network + 1
        while (ip < broadcast) {
            if (ip != own) addresses.add(ip)
            ip += 1
        }
        addresses.sortBy { abs(it - own) }
        return addresses.map { v ->
            "${(v ushr 24) and 255}.${(v ushr 16) and 255}.${(v ushr 8) and 255}.${v and 255}"
        }
    }
}
