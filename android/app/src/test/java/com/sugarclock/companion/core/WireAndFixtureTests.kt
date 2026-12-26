package com.sugarclock.companion.core

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.File

private class MockClockTransport(override var packetLimit: Int = 20) : ClockTransport {
    val writes = ArrayList<ByteArray>()
    val replies = ArrayDeque<ByteArray>()
    var closed = false
    var time = 0L
    val readTimes = ArrayDeque<Long>()
    val writeTimes = ArrayDeque<Long>()
    var readCount = 0
    var readError: Exception = ClockError.Disconnected

    override suspend fun write(packet: ByteArray) {
        writes.add(packet)
        if (writeTimes.isNotEmpty()) time = writeTimes.removeFirst()
    }

    override suspend fun read(): ByteArray {
        readCount += 1
        if (replies.isEmpty()) throw readError
        if (readTimes.isNotEmpty()) time = readTimes.removeFirst()
        return replies.removeFirst()
    }

    override fun close() {
        closed = true
    }

    fun enqueueResponse(obj: Map<String, Any?>, id: Int = 1, replyLimit: Int = packetLimit) {
        val bytes = JsonCodec.encodeSorted(obj).toByteArray(Charsets.UTF_8)
        for (f in Frame.split(bytes, id = id, packetLimit = replyLimit)) {
            replies.addLast(Frame(flags = 1, id = id, offset = f.offset, total = f.total, payload = f.payload).toByteArray())
        }
    }
}

class WireAndFixtureTests {
    private fun repoRoot(): File {
        var dir = File(System.getProperty("user.dir") ?: ".").absoluteFile
        repeat(4) {
            if (File(dir, "protocol/fixtures/frames.json").exists()) return dir
            dir = dir.parentFile ?: return dir
        }
        error("Could not locate SugarClock repo root from ${System.getProperty("user.dir")}")
    }

    @Test
    fun pairingSheetDoesNotEndForegroundSession() {
        for (phase in listOf(ForegroundSessionPhase.ACTIVE, ForegroundSessionPhase.INACTIVE)) {
            assertFalse(phase.mustDisconnect)
        }
        assertTrue(ForegroundSessionPhase.BACKGROUND.mustDisconnect)
    }

    @Test
    fun defaultMtuAndMaxMessageFragmentation() {
        val message = ByteArray(4096) { 0x5A }
        val frames = Frame.split(message, id = 65534, packetLimit = 20)
        assertEquals(342, frames.size)
        val assembly = Reassembly()
        for (f in frames) {
            val parsed = Frame.parse(Frame(flags = 1, id = f.id, offset = f.offset, total = f.total, payload = f.payload).toByteArray())
            assembly.append(parsed, expectedId = 65534)
        }
        assertArrayEquals(message, assembly.bytes)

        assertThrows<ClockError.Oversized> { Frame.split(ByteArray(4097), id = 1, packetLimit = 20) }
        assertThrows<ClockError.Malformed> { Frame.split(message, id = 1, packetLimit = 8) }
    }

    @Test
    fun outOfOrderAndChangedDuplicatesRejected() {
        val a = Reassembly()
        assertThrows<ClockError.Malformed> {
            a.append(Frame(flags = 1, id = 1, offset = 1, total = 3, payload = byteArrayOf(2)), expectedId = 1)
        }
        val b = Reassembly()
        assertFalse(b.append(Frame(flags = 1, id = 1, offset = 0, total = 3, payload = byteArrayOf(1, 2)), expectedId = 1))
        assertFalse(b.append(Frame(flags = 1, id = 1, offset = 0, total = 3, payload = byteArrayOf(1, 2)), expectedId = 1))
        assertThrows<ClockError.Malformed> {
            b.append(Frame(flags = 1, id = 1, offset = 0, total = 3, payload = byteArrayOf(9, 2)), expectedId = 1)
        }
        assertThrows<ClockError.Malformed> {
            b.append(Frame(flags = 1, id = 2, offset = 2, total = 3, payload = byteArrayOf(3)), expectedId = 1)
        }
    }

    @Test
    fun sharedFramesFixturesMatchBitForBit() {
        val file = File(repoRoot(), "protocol/fixtures/frames.json")
        val fixtures = JsonCodec.decodeArrayOfObjectsOrNull(file.readText())!!
        assertTrue(fixtures.isNotEmpty())
        for (fixture in fixtures) {
            val hex = fixture["hex"] as String
            val bytes = ByteArray(hex.length / 2) { i ->
                hex.substring(i * 2, i * 2 + 2).toInt(16).toByte()
            }
            val valid = fixture["valid"] as Boolean
            if (valid) {
                assertNotNull("Expected valid fixture ${fixture["name"]}", Frame.parse(bytes))
            } else {
                assertThrows<ClockError.Malformed> { Frame.parse(bytes) }
            }
        }
    }

    @Test
    fun allSevenPixelPetsMatchSharedFirmwareFixtures() {
        assertEquals((0..6).toList(), PixelPetArtwork.entries.map { it.id })
        assertEquals(
            listOf("Pip", "Boo", "Mochi", "Sprout", "Pebble", "Inky", "Maple"),
            PixelPetArtwork.entries.map { it.displayName },
        )
        assertNull(PixelPetArtwork.fromId(7))

        val file = File(repoRoot(), "protocol/fixtures/companions.json")
        val root = JsonCodec.decodeObject(file.readText())
        val palette = root["palette"].asStringMapOrNull()!!.mapValues { it.value.asIntOrNull()!! }
        val frames = root["frames"].asMapListOrNull()!!
        assertEquals(77, frames.size)

        for (sample in frames) {
            val id = sample["id"].asIntOrNull()!!
            val frame = sample["frame"].asIntOrNull()!!
            val rows = sample["rows"].asStringListOrNull()!!
            val pet = PixelPetArtwork.fromId(id)!!
            val expected = IntArray(32 * 8)
            rows.forEachIndexed { y, row ->
                row.forEachIndexed { x, c ->
                    expected[y * 32 + x] = palette[c.toString()] ?: 0
                }
            }
            assertArrayEquals(
                "Mismatch for pet $id frame $frame",
                expected,
                pet.pixels(if (frame < 0) null else frame),
            )
        }

        // Reduce-motion static poses are distinct and 32x8
        val staticPoses = PixelPetArtwork.entries.map { it.pixels(null).toList() }.toSet()
        assertEquals(7, staticPoses.size)
        for (pet in PixelPetArtwork.entries) {
            assertEquals(256, pet.pixels(null).size)
            assertEquals(8, pet.rows.size)
            assertTrue(pet.rows.all { it.length == 32 })
            assertNotEquals(pet.pixels(0).toList(), pet.pixels(7).toList())
        }
    }

    @Test
    fun savedAckReadbackFragmentationAndMailboxPolling() = runTest {
        val transport = MockClockTransport()
        transport.enqueueResponse(mapOf("v" to 1, "id" to 1, "state" to "applied", "saved" to true), id = 1)
        val client = ClockClient(transport, pollDelayMs = 0L)
        client.save(mapOf("brightness" to 77))
        assertTrue(transport.writes.size > 1)

        // Idle mailbox frame before real response must not resend command
        transport.replies.addLast(Frame(flags = 1, id = 0, offset = 0, total = 0).toByteArray())
        transport.enqueueResponse(mapOf("v" to 1, "id" to 2, "state" to "applied", "settings" to mapOf("brightness" to 77)), id = 2)
        val response = client.request("settings.get")
        assertEquals(77, response["settings"].asStringMapOrNull()?.get("brightness").asIntOrNull())
        val requestStarts = transport.writes.map(Frame::parse).filter { it.flags == 0 && it.offset == 0 }
        assertEquals(2, requestStarts.size)
    }

    @Test
    fun onlyProgressingSmallSettingsReadsGetMoreTime() = runTest {
        for ((op, timeout, packet) in listOf(
            Triple("settings.get", 15_000L, 20), Triple("settings.get", 14_000L, 20),
            Triple("settings.get", 15_000L, 180), Triple("settings.patch", 15_000L, 20),
            Triple("status.get", 15_000L, 20), Triple("schema.get", 15_000L, 20),
            Triple("hello", 45_000L, 20),
        )) {
            val t = MockClockTransport(packet)
            t.enqueueResponse(mapOf("v" to 1, "id" to 1, "state" to "applied", "value" to "a".repeat(packet * 3)))
            val count = t.replies.size
            for (i in 1..count) t.readTimes.addLast(21_000L * i / count)
            val client = ClockClient(t, requestTimeoutMs = timeout, nowMs = { t.time })
            val succeeds = op == "hello" || (op == "settings.get" && timeout == 15_000L && packet == 20)
            if (succeeds) assertEquals("applied", client.request(op)["state"])
            else assertThrowsSuspend<ClockError.Timeout> { client.request(op) }
            assertEquals(op, !succeeds, t.closed)
            assertEquals(op, succeeds, t.replies.isEmpty())
        }
    }

    @Test
    fun smallSettingsReplyRecoversWithLargeWriteLimit() = runTest {
        val t = MockClockTransport(packetLimit = 180)
        t.enqueueResponse(mapOf("v" to 1, "id" to 1, "state" to "applied", "value" to 42), replyLimit = 20)
        t.readTimes.addAll(listOf(5_000L, 10_000L, 18_000L, 21_000L))
        val client = ClockClient(t, requestTimeoutMs = 15_000L, nowMs = { t.time })
        assertEquals(42, client.request("settings.get")["value"].asIntOrNull())
        assertEquals(21_000L, t.time)
        assertEquals(listOf(0, 2, 2, 2), t.writes.map { Frame.parse(it).flags })
        assertFalse(t.closed)
    }

    @Test
    fun requestWritesCountTowardSettingsCutoff() = runTest {
        // The third write crosses 30 s, both with and without a fourth fragment waiting.
        for (fields in listOf(emptyMap(), mapOf("extra" to true))) {
            val t = MockClockTransport()
            t.writeTimes.addAll(listOf(11_000L, 22_000L, 33_000L))
            val client = ClockClient(t, requestTimeoutMs = 15_000L, nowMs = { t.time })
            assertThrowsSuspend<ClockError.Timeout> { client.request("settings.get", fields) }
            assertEquals(33_000L, t.time)
            assertEquals(3, t.writes.size)
            assertEquals(0, t.readCount)
            assertTrue(t.closed)
        }
    }

    @Test
    fun slowSettingsAckCannotStartReadPastCutoff() = runTest {
        val t = MockClockTransport(packetLimit = 180)
        t.enqueueResponse(mapOf("v" to 1, "id" to 1, "state" to "applied", "value" to 42), replyLimit = 20)
        t.readTimes.addAll(listOf(5_000L, 10_000L, 21_000L))
        // One request write and three ACKs. The last ACK takes 12 s.
        t.writeTimes.addAll(listOf(0L, 5_000L, 10_000L, 33_000L))
        val client = ClockClient(t, requestTimeoutMs = 15_000L, nowMs = { t.time })
        assertThrowsSuspend<ClockError.Timeout> { client.request("settings.get") }
        assertEquals(33_000L, t.time)
        assertEquals(listOf(0, 2, 2, 2), t.writes.map { Frame.parse(it).flags })
        assertEquals(3, t.readCount)
        assertEquals(1, t.replies.size)
        assertTrue(t.closed)
    }

    @Test
    fun onlyNewBytesRenewSettingsDeadline() = runTest {
        val first = Frame(1, 1, 0, 48, ByteArray(12) { 1 }).toByteArray()
        val second = Frame(1, 1, 12, 48, ByteArray(12) { 2 }).toByteArray()
        val empty = Frame(1, 0, 0, 0).toByteArray()
        val stale = Frame(1, 2, 0, 48, byteArrayOf(1)).toByteArray()
        for ((frames, times) in listOf(
            listOf(empty, stale, empty) to listOf(5, 10, 15),
            listOf(first, first, first) to listOf(5, 10, 15),
            listOf(first, second, second, empty, stale) to listOf(5, 10, 16, 20, 25),
            listOf(first, second) to listOf(5, 16),
        )) {
            val t = MockClockTransport()
            t.replies.addAll(frames)
            t.readTimes.addAll(times.map { it * 1_000L })
            val client = ClockClient(t, requestTimeoutMs = 15_000L, pollDelayMs = 0L, nowMs = { t.time })
            assertThrowsSuspend<ClockError.Timeout> { client.request("settings.get") }
            assertTrue(t.closed)
            assertEquals(times.last() * 1_000L, t.time)
        }
    }

    @Test
    fun interruptedSlowSettingsReadPropagatesWithoutReplay() = runTest {
        for (cancel in listOf(false, true)) {
            val t = MockClockTransport()
            if (cancel) t.readError = CancellationException()
            t.readTimes.addAll(listOf(5_000L, 10_000L, 18_000L))
            repeat(3) { t.replies.addLast(Frame(1, 1, it * 12, 48, ByteArray(12) { 1 }).toByteArray()) }
            val client = ClockClient(t, requestTimeoutMs = 15_000L, nowMs = { t.time })
            if (cancel) assertThrowsSuspend<CancellationException> { client.request("settings.get") }
            else assertThrowsSuspend<ClockError.Disconnected> { client.request("settings.get") }
            assertEquals(18_000L, t.time)
            assertEquals(1, t.writes.map(Frame::parse).count { it.flags == 0 && it.offset == 0 })
        }
    }

    @Test
    fun slowSettingsCannotStartAnotherWaitAfterThirtySeconds() = runTest {
        for (last in listOf(30_000L, 44_000L)) {
            val t = MockClockTransport()
            t.readTimes.addAll(listOf(2_000L, 6_000L, 11_000L, 24_000L, 29_000L, last))
            repeat(6) { t.replies.addLast(Frame(1, 1, it * 12, 72, ByteArray(12) { 1 }).toByteArray()) }
            val client = ClockClient(t, requestTimeoutMs = 15_000L, nowMs = { t.time })
            assertThrowsSuspend<ClockError.Timeout> { client.request("settings.get") }
            assertTrue(t.closed)
            assertEquals(last, t.time)
            assertEquals(5, t.writes.map(Frame::parse).count { it.flags == 2 })
        }
    }

    @Test
    fun interruptedSchemaNeverReturnsPartialFields() = runTest {
        val interrupted = MockClockTransport()
        interrupted.enqueueResponse(
            mapOf("v" to 1, "id" to 1, "state" to "applied", "fields" to listOf(mapOf("key" to "brightness")), "more" to true),
            id = 1,
        )
        assertThrowsSuspend<ClockError.Disconnected> { ClockClient(interrupted, pollDelayMs = 0L).schema() }

        val recovered = MockClockTransport()
        recovered.enqueueResponse(
            mapOf("v" to 1, "id" to 1, "state" to "applied", "fields" to listOf(mapOf("key" to "brightness")), "more" to true),
            id = 1,
        )
        recovered.enqueueResponse(
            mapOf("v" to 1, "id" to 2, "state" to "applied", "fields" to listOf(mapOf("key" to "use_mmol")), "more" to false),
            id = 2,
        )
        val fields = ClockClient(recovered, pollDelayMs = 0L).schema()
        assertEquals(listOf("brightness", "use_mmol"), fields.map { it["key"] })
    }

    @Test
    fun connectionLifecycleAndSessionPolicyAndSchemaCache() {
        val lifecycle = ConnectionLifecycle()
        lifecycle.begin("dev-1")
        assertFalse(lifecycle.didDiscover("dev-1"))
        assertFalse(lifecycle.didConnect("dev-2"))
        assertTrue(lifecycle.didConnect("dev-1"))
        assertTrue(lifecycle.didDiscover("dev-1"))
        assertTrue(lifecycle.acceptsDisconnect("dev-1"))
        val gen = lifecycle.generation
        lifecycle.reset()
        lifecycle.begin("dev-2")
        assertTrue(lifecycle.generation > gen)
        assertFalse(lifecycle.acceptsDisconnect("dev-1"))
        assertFalse(lifecycle.acceptsDisconnect("dev-2"))
        assertTrue(lifecycle.didConnect("dev-2"))

        assertEquals(2_000L, SessionPolicy.retryDelayMs(1))
        assertEquals(4_000L, SessionPolicy.retryDelayMs(2))
        assertEquals(30_000L, SessionPolicy.retryDelayMs(5))
        assertEquals(20L, SessionPolicy.mailboxDelayMs(1, 200L))
        assertEquals(40L, SessionPolicy.mailboxDelayMs(2, 200L))
        assertEquals(200L, SessionPolicy.mailboxDelayMs(5, 200L))

        val prefs = MemoryPreferencesStore()
        val cache = SchemaCache(prefs)
        val id = SchemaIdentity("AABBCCDDEEFF", 42L, "0.3.6", "ulanzi-tc001-esp32-4mb", listOf("schema", "settings.patch"))
        val fields = listOf(mapOf("key" to "brightness", "type" to "int", "min" to 1, "max" to 255))
        cache.store(fields, id)
        assertEquals(1, cache.read(id)?.size)
        assertNull(cache.read(id.copy(boot = 43L)))
    }

    @Test
    fun secretsHaveThreeDistinctActions() {
        val patch = LinkedHashMap<String, Any?>()
        patch["brightness"] = 55
        SecretChange.Unchanged.applyTo(patch, "dexcom_password")
        assertFalse(patch.containsKey("dexcom_password"))
        SecretChange.Replace("test-only").applyTo(patch, "dexcom_password")
        assertEquals("test-only", patch["dexcom_password"])
        SecretChange.Clear.applyTo(patch, "dexcom_password")
        assertTrue(patch.containsKey("dexcom_password"))
        assertNull(patch["dexcom_password"])
    }
}

private inline fun <reified T : Throwable> assertThrows(block: () -> Unit) {
    try {
        block()
        fail("Expected ${T::class.simpleName} to be thrown")
    } catch (e: Throwable) {
        if (e !is T) fail("Expected ${T::class.simpleName}, got ${e::class.simpleName}: ${e.message}")
    }
}

private suspend inline fun <reified T : Throwable> assertThrowsSuspend(crossinline block: suspend () -> Unit) {
    try {
        block()
        fail("Expected ${T::class.simpleName} to be thrown")
    } catch (e: Throwable) {
        if (e !is T) fail("Expected ${T::class.simpleName}, got ${e::class.simpleName}: ${e.message}")
    }
}
