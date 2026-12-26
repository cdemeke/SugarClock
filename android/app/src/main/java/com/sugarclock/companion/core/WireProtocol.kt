package com.sugarclock.companion.core

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlin.coroutines.coroutineContext

sealed class ClockError(override val message: String) : Exception(message) {
    data class Unavailable(val detail: String) : ClockError(detail)
    data object Malformed : ClockError("The clock sent an invalid response. Disconnect and reconnect.")
    data object Oversized : ClockError("This request exceeds the clock’s supported message size.")
    data object Busy : ClockError("Wait for the current operation to finish.")
    data object Timeout : ClockError("The clock did not confirm the operation. Reconnect and read its settings before trying again.")
    data object Disconnected : ClockError("Connection ended. Move closer and reconnect. If pairing failed, open the clock’s pairing window and enter the displayed code.")
    data class Rejected(val detail: String) : ClockError(detail)
}

data class Frame(
    val flags: Int,
    val id: Int,
    val offset: Int,
    val total: Int,
    val payload: ByteArray = ByteArray(0),
) {
    fun toByteArray(): ByteArray {
        val out = ByteArray(8 + payload.size)
        out[0] = 1
        out[1] = (flags and 0xFF).toByte()
        out[2] = (id and 0xFF).toByte()
        out[3] = ((id ushr 8) and 0xFF).toByte()
        out[4] = (offset and 0xFF).toByte()
        out[5] = ((offset ushr 8) and 0xFF).toByte()
        out[6] = (total and 0xFF).toByte()
        out[7] = ((total ushr 8) and 0xFF).toByte()
        payload.copyInto(out, destinationOffset = 8)
        return out
    }

    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is Frame) return false
        return flags == other.flags && id == other.id && offset == other.offset &&
            total == other.total && payload.contentEquals(other.payload)
    }

    override fun hashCode(): Int {
        var r = flags
        r = 31 * r + id
        r = 31 * r + offset
        r = 31 * r + total
        r = 31 * r + payload.contentHashCode()
        return r
    }

    companion object {
        const val MAXIMUM = CompanionSpec.ProtocolConstants.MAX_MESSAGE_BYTES
        const val MAX_PACKET = CompanionSpec.ProtocolConstants.MAX_PACKET_BYTES

        fun parse(data: ByteArray): Frame {
            if (data.size < 8 || data.size > MAX_PACKET) throw ClockError.Malformed
            val version = data[0].toInt() and 0xFF
            val flags = data[1].toInt() and 0xFF
            if (version != 1 || flags > 2) throw ClockError.Malformed
            fun word(i: Int): Int = (data[i].toInt() and 0xFF) or ((data[i + 1].toInt() and 0xFF) shl 8)
            val id = word(2)
            val offset = word(4)
            val total = word(6)
            val payload = data.copyOfRange(8, data.size)
            if (total > MAXIMUM || offset > total || offset + payload.size > total) {
                throw ClockError.Malformed
            }
            return Frame(flags = flags, id = id, offset = offset, total = total, payload = payload)
        }

        fun split(data: ByteArray, id: Int, packetLimit: Int): List<Frame> {
            if (data.isEmpty() || data.size > MAXIMUM) throw ClockError.Oversized
            val limit = minOf(packetLimit, MAX_PACKET) - 8
            if (limit <= 0 || id <= 0 || id > 0xFFFF) throw ClockError.Malformed
            val frames = ArrayList<Frame>()
            var offset = 0
            while (offset < data.size) {
                val end = minOf(offset + limit, data.size)
                frames.add(
                    Frame(
                        flags = 0,
                        id = id,
                        offset = offset,
                        total = data.size,
                        payload = data.copyOfRange(offset, end),
                    )
                )
                offset = end
            }
            return frames
        }
    }
}

class Reassembly {
    private val buffer = ArrayList<Byte>()
    private var total: Int? = null
    private val held = HashMap<Int, Frame>()

    val bytes: ByteArray
        get() = ByteArray(buffer.size) { buffer[it] }

    val size: Int
        get() = buffer.size

    /** Keep a piece that arrived after a missing one, so it need not be read again. */
    fun hold(frame: Frame) {
        if (frame.flags == 1 && frame.payload.isNotEmpty()) held[frame.offset] = frame
    }

    fun append(frame: Frame, expectedId: Int): Boolean {
        if (frame.flags != 1 || frame.id != expectedId || frame.total <= 0 || frame.total > Frame.MAXIMUM ||
            frame.payload.isEmpty() || frame.offset + frame.payload.size > frame.total
        ) {
            throw ClockError.Malformed
        }
        val currentTotal = total
        if (currentTotal != null && currentTotal != frame.total) throw ClockError.Malformed
        total = frame.total
        if (frame.offset < buffer.size) {
            if (frame.offset + frame.payload.size > buffer.size) throw ClockError.Malformed
            for (i in frame.payload.indices) {
                if (buffer[frame.offset + i] != frame.payload[i]) throw ClockError.Malformed
            }
        } else {
            if (frame.offset != buffer.size) throw ClockError.Malformed
            for (b in frame.payload) buffer.add(b)
        }
        while (true) {
            val next = held.remove(buffer.size)?.takeIf { it.total == frame.total } ?: break
            for (b in next.payload) buffer.add(b)
        }
        return buffer.size == frame.total
    }
}

interface ClockTransport {
    val packetLimit: Int
    suspend fun write(packet: ByteArray)
    suspend fun read(): ByteArray

    /** Ask the clock to push replies. False keeps every reply on the read path. */
    suspend fun subscribe(): Boolean = false

    /** Forget packets pushed for earlier requests. */
    fun discardPushed() {}

    /** The next pushed packet, or null when none arrives within [timeoutMs]. */
    suspend fun pushed(timeoutMs: Long): ByteArray? = null
    fun close()
}

class SchemaProgress {
    internal var fields: List<Map<String, Any?>> = emptyList()
    internal var page: Int = 0
    internal var complete: Boolean = false
}

interface ClockRequesting {
    var requestTimeoutMs: Long
    suspend fun request(operation: String, fields: Map<String, Any?> = emptyMap()): Map<String, Any?>
    suspend fun schema(progress: SchemaProgress? = null): List<Map<String, Any?>>
    suspend fun save(patch: Map<String, Any?>)
}

class ClockClient(
    val transport: ClockTransport,
    override var requestTimeoutMs: Long = 45_000L,
    private val pollDelayMs: Long = 200L,
    private val nowMs: () -> Long = { System.currentTimeMillis() },
) : ClockRequesting {
    private var nextId: Int = 1
    private var busy: Boolean = false
    private var streaming: Boolean = false
    private var unpushedReplies: Int = 0

    override suspend fun schema(progress: SchemaProgress?): List<Map<String, Any?>> {
        val state = progress ?: SchemaProgress()
        if (state.complete) return state.fields
        while (state.page < 11) {
            val response = request("schema.get", mapOf("page" to state.page))
            val items = response["fields"].asMapListOrNull() ?: throw ClockError.Malformed
            val more = response["more"].asBoolOrNull() ?: throw ClockError.Malformed
            if (items.size > 16 || (more && items.isEmpty())) throw ClockError.Malformed
            val combined = state.fields + items
            val keys = combined.mapNotNull { it["key"] as? String }
            if (keys.size != combined.size || keys.toSet().size != keys.size) throw ClockError.Malformed
            coroutineContext.ensureActive()
            state.fields = combined
            state.page += 1
            state.complete = !more
            if (!more) return state.fields
        }
        throw ClockError.Oversized
    }

    override suspend fun request(operation: String, fields: Map<String, Any?>): Map<String, Any?> {
        if (busy) throw ClockError.Busy
        if (nextId >= 0xFFFF) {
            transport.close()
            throw ClockError.Disconnected
        }
        busy = true
        try {
            val id = nextId
            nextId += 1
            val message = LinkedHashMap<String, Any?>(fields)
            message["v"] = 1
            message["id"] = id
            message["op"] = operation
            var pushing = streaming
            if (pushing) {
                message["stream"] = true
                transport.discardPushed()
            }
            val bytes = JsonCodec.encodeSorted(message).toByteArray(Charsets.UTF_8)
            for (packet in Frame.split(bytes, id = id, packetLimit = transport.packetLimit)) {
                coroutineContext.ensureActive()
                transport.write(packet.toByteArray())
            }
            val assembly = Reassembly()
            val deadline = nowMs() + requestTimeoutMs
            var emptyReads = 0
            while (nowMs() < deadline) {
                coroutineContext.ensureActive()
                val frame = if (pushing) {
                    val pushed = transport.pushed(SessionPolicy.PUSHED_REPLY_TIMEOUT_MS)
                        ?.let { runCatching { Frame.parse(it) }.getOrNull() }
                    if (pushed != null && pushed.id != id) continue
                    if (pushed != null && pushed.offset > assembly.size &&
                        pushed.offset + pushed.payload.size < pushed.total
                    ) {
                        // Something is missing, but keep what follows it. The last piece is not kept:
                        // reading it tells the clock this reply is finished, so glucose need not wait.
                        unpushedReplies = 0
                        assembly.hold(pushed)
                        continue
                    }
                    if (pushed == null || pushed.offset > assembly.size) {
                        // A piece is late, lost or unreadable. The clock still holds this reply, so
                        // read the rest within the same deadline. Never send the command again.
                        if (pushed == null && assembly.size == 0) {
                            unpushedReplies += 1
                            if (unpushedReplies >= SessionPolicy.UNPUSHED_REPLY_LIMIT) streaming = false
                        }
                        pushing = false
                        continue
                    }
                    unpushedReplies = 0
                    pushed
                } else {
                    Frame.parse(transport.read())
                }
                if (frame.id != id || frame.total == 0) {
                    emptyReads += 1
                    val sleepMs = SessionPolicy.mailboxDelayMs(emptyReads = emptyReads, maximumMs = pollDelayMs)
                    if (sleepMs > 0) delay(sleepMs)
                    continue
                }
                emptyReads = 0
                val complete = assembly.append(frame, expectedId = id)
                if (complete) {
                    val response = JsonCodec.decodeObjectOrNull(assembly.bytes.toString(Charsets.UTF_8))
                        ?: throw ClockError.Malformed
                    val state = response["state"] as? String
                    if (response["v"].asIntOrNull() != 1 || response["id"].asIntOrNull() != id ||
                        state !in setOf("queued", "applied", "failed")
                    ) {
                        throw ClockError.Malformed
                    }
                    val error = response["error"] as? String
                    if (error != null) {
                        val fieldSuffix = response["field"]?.let { ": $it" } ?: ""
                        throw ClockError.Rejected(error + fieldSuffix)
                    }
                    // The link is authenticated by now, so subscribing never starts pairing.
                    if (operation == "hello" && !streaming &&
                        response["capabilities"].asStringListOrNull()?.contains("response.stream") == true
                    ) {
                        streaming = transport.subscribe()
                    }
                    return response
                }
                if (pushing) continue
                transport.write(
                    Frame(flags = 2, id = id, offset = assembly.size, total = frame.total).toByteArray()
                )
            }
            transport.close()
            throw ClockError.Timeout
        } catch (e: CancellationException) {
            throw e
        } finally {
            busy = false
        }
    }

    override suspend fun save(patch: Map<String, Any?>) {
        val response = request("settings.patch", mapOf("patch" to patch))
        if (response["state"] != "applied" || response["saved"] != true) {
            throw ClockError.Rejected("The clock has not confirmed a saved configuration.")
        }
    }
}

sealed interface SecretChange {
    data object Unchanged : SecretChange
    data class Replace(val value: String) : SecretChange
    data object Clear : SecretChange

    fun applyTo(patch: MutableMap<String, Any?>, key: String) {
        when (this) {
            Unchanged -> Unit
            is Replace -> patch[key] = value
            Clear -> patch[key] = null
        }
    }
}
