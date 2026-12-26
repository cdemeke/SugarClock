package com.sugarclock.companion.core

import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlin.coroutines.coroutineContext

/**
 * Platform-neutral connection phase guard. A discovered GATT service is transport-ready;
 * authorization is established by the first authenticated `hello`.
 */
class ConnectionLifecycle {
    enum class Phase { IDLE, CONNECTING, DISCOVERING, READY }

    var phase: Phase = Phase.IDLE
        private set
    var device: String? = null
        private set
    var generation: Long = 0L
        private set

    fun begin(id: String) {
        generation += 1L
        device = id
        phase = Phase.CONNECTING
    }

    fun didConnect(id: String): Boolean {
        if (device != id || phase != Phase.CONNECTING) return false
        phase = Phase.DISCOVERING
        return true
    }

    fun didDiscover(id: String): Boolean {
        if (device != id || phase != Phase.DISCOVERING) return false
        phase = Phase.READY
        return true
    }

    fun acceptsDisconnect(id: String): Boolean =
        device == id && phase != Phase.IDLE && phase != Phase.CONNECTING

    fun reset() {
        generation += 1L
        phase = Phase.IDLE
        device = null
    }
}

enum class ForegroundSessionPhase {
    ACTIVE, INACTIVE, BACKGROUND;

    val mustDisconnect: Boolean get() = this == BACKGROUND
}

object SessionPolicy {
    const val CONNECTION_TIMEOUT_MS: Long = CompanionSpec.ProtocolConstants.CONNECTION_TIMEOUT_MS
    const val DISCOVERY_TIMEOUT_MS: Long = CompanionSpec.ProtocolConstants.DISCOVERY_TIMEOUT_MS
    const val NEW_CLOCK_MAXIMUM_ATTEMPTS: Int = CompanionSpec.ProtocolConstants.NEW_CLOCK_MAX_ATTEMPTS

    fun retryDelayMs(afterFailures: Int, baseMs: Long = 2_000L): Long {
        val shift = minOf(maxOf(afterFailures - 1, 0), 4)
        val multiplier = 1L shl shift
        return minOf(baseMs, 30_000L / multiplier) * multiplier
    }

    /**
     * Reading must take over before the clock's 1.5-second quiet period lets it
     * pause Bluetooth, or a reply that lost a piece would become unconfirmed.
     */
    const val PUSHED_REPLY_TIMEOUT_MS: Long = 1_000L

    /**
     * After this many replies in a row without one pushed piece, read for the
     * rest of the connection instead of waiting for a push every time.
     */
    const val UNPUSHED_REPLY_LIMIT: Int = 2
    const val SUBSCRIPTION_TIMEOUT_MS: Long = 3_000L

    fun mailboxDelayMs(emptyReads: Int, maximumMs: Long): Long {
        val shift = minOf(maxOf(emptyReads - 1, 0), 4)
        return minOf(maximumMs, 20L shl shift)
    }
}

data class SchemaIdentity(
    val device: String,
    val boot: Long,
    val firmware: String,
    val hardware: String,
    val capabilities: List<String>,
    val protocolVersion: Int = 1,
) {
    fun toMap(): Map<String, Any?> = mapOf(
        "device" to device,
        "boot" to boot,
        "firmware" to firmware,
        "hardware" to hardware,
        "capabilities" to capabilities,
        "protocolVersion" to protocolVersion,
    )

    companion object {
        fun fromHello(hello: Map<String, Any?>): SchemaIdentity? {
            val device = (hello["device_id"] as? String)?.takeIf { it.isNotEmpty() } ?: return null
            val boot = hello["boot_id"].asLongOrNull()?.takeIf { it in 0L..0xFFFF_FFFFL } ?: return null
            val firmware = (hello["firmware"] as? String)?.takeIf { it.isNotEmpty() } ?: return null
            val hardware = hello["hardware"] as? String ?: return null
            val capabilities = hello["capabilities"].asStringListOrNull() ?: return null
            if (hello["v"].asIntOrNull() != 1) return null
            return SchemaIdentity(
                device = device,
                boot = boot,
                firmware = firmware,
                hardware = hardware,
                capabilities = capabilities.sorted(),
                protocolVersion = 1,
            )
        }

        fun fromMap(map: Map<String, Any?>): SchemaIdentity? {
            val device = map["device"] as? String ?: return null
            val boot = map["boot"].asLongOrNull() ?: return null
            val firmware = map["firmware"] as? String ?: return null
            val hardware = map["hardware"] as? String ?: return null
            val capabilities = map["capabilities"].asStringListOrNull() ?: return null
            val pv = map["protocolVersion"].asIntOrNull() ?: return null
            return SchemaIdentity(device, boot, firmware, hardware, capabilities, pv)
        }
    }
}

interface PreferencesStore {
    fun getString(key: String): String?
    fun putString(key: String, value: String)
    fun remove(key: String)
}

class MemoryPreferencesStore : PreferencesStore {
    private val map = LinkedHashMap<String, String>()
    override fun getString(key: String): String? = map[key]
    override fun putString(key: String, value: String) { map[key] = value }
    override fun remove(key: String) { map.remove(key) }
}

class SchemaCache(private val preferences: PreferencesStore) {
    private fun key(device: String): String = "schema.v1.$device"

    fun read(identity: SchemaIdentity): List<Map<String, Any?>>? {
        val raw = preferences.getString(key(identity.device)) ?: return null
        if (raw.toByteArray(Charsets.UTF_8).size > 65_536) return null
        val entry = JsonCodec.decodeObjectOrNull(raw) ?: return null
        val header = entry["identity"].asStringMapOrNull() ?: return null
        val saved = SchemaIdentity.fromMap(header) ?: return null
        if (saved != identity) return null
        val fields = entry["fields"].asMapListOrNull() ?: return null
        return if (valid(fields)) fields else null
    }

    fun store(fields: List<Map<String, Any?>>, identity: SchemaIdentity) {
        if (!valid(fields)) return
        val encoded = JsonCodec.encodeSorted(
            mapOf("identity" to identity.toMap(), "fields" to fields)
        )
        if (encoded.toByteArray(Charsets.UTF_8).size > 65_536) return
        preferences.putString(key(identity.device), encoded)
    }

    fun remove(device: String) {
        preferences.remove(key(device))
    }

    companion object {
        private val METADATA_KEYS = setOf("key", "type", "min", "max", "max_length")
        private val VALID_TYPES = setOf("bool", "int", "text", "secret")

        fun valid(fields: List<Map<String, Any?>>): Boolean {
            if (fields.isEmpty() || fields.size > 176) return false
            val seen = HashSet<String>()
            return fields.all { field ->
                if (!METADATA_KEYS.containsAll(field.keys)) return@all false
                val key = (field["key"] as? String)?.takeIf { it.isNotEmpty() && it.toByteArray(Charsets.UTF_8).size <= 128 }
                    ?: return@all false
                if (!seen.add(key)) return@all false
                val type = field["type"] as? String ?: return@all false
                if (type !in VALID_TYPES) return@all false
                listOf("min", "max", "max_length").all { name ->
                    val v = field[name]
                    v == null || v is Number
                }
            }
        }
    }
}

object PeripheralDiscovery {
    suspend fun <T> resolve(
        lookup: () -> T?,
        start: () -> Unit,
        stop: () -> Unit,
        available: () -> Boolean,
        timeoutMs: Long = 20_000L,
        pollMs: Long = 100L,
        nowMs: () -> Long = { System.currentTimeMillis() },
    ): T {
        coroutineContext.ensureActive()
        lookup()?.let { return it }
        start()
        try {
            val deadline = nowMs() + timeoutMs
            while (nowMs() < deadline) {
                coroutineContext.ensureActive()
                if (!available()) throw ClockError.Disconnected
                lookup()?.let { return it }
                if (pollMs > 0) delay(pollMs)
            }
            throw ClockError.Timeout
        } finally {
            stop()
        }
    }
}
