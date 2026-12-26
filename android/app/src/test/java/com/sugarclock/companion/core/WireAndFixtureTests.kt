package com.sugarclock.companion.core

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

    override suspend fun write(packet: ByteArray) {
        writes.add(packet)
    }

    override suspend fun read(): ByteArray {
        if (replies.isEmpty()) throw ClockError.Disconnected
        return replies.removeFirst()
    }

    override fun close() {
        closed = true
    }

    fun enqueueResponse(obj: Map<String, Any?>, id: Int = 1) {
        val bytes = JsonCodec.encodeSorted(obj).toByteArray(Charsets.UTF_8)
        for (f in Frame.split(bytes, id = id, packetLimit = 20)) {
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
    fun matchedSchemaUsesExactlyTheOrderedWireDescriptors() = runTest {
        val expected = JsonCodec.decodeObject(File(repoRoot(), "protocol/companion/schema.json").readText())
        val reply = mapOf("v" to 1, "id" to 1, "state" to "applied", "profile" to CompanionSpec.BLE_FINGERPRINT)
        val progress = SchemaProgress()
        val interrupted = MockClockTransport()
        interrupted.enqueueResponse(reply)
        interrupted.replies.removeLast() // Drop the last fragment at MTU 23.
        assertThrowsSuspend<ClockError.Disconnected> { ClockClient(interrupted).schema(progress) }

        val retry = MockClockTransport()
        retry.enqueueResponse(reply)
        val fields = ClockClient(retry).schema(progress)
        assertEquals(expected["fields"], fields)
        val packets = retry.writes.map(Frame::parse).filter { it.flags == 0 }
        val request = JsonCodec.decodeObject(packets.flatMap { it.payload.toList() }.toByteArray().decodeToString())
        assertEquals(CompanionSpec.BLE_FINGERPRINT, request["known"])
        assertEquals(0, request["page"])
        val snapshot = LocalSettingsSnapshot.create(
            mapOf("libre_patient_id" to "test", "libre_patient_id_configured" to true), fields,
        )
        assertNull(snapshot.settings()["libre_patient_id"])
        assertEquals(true, snapshot.settings()["libre_patient_id_configured"])
        assertNull(snapshot.draft.text["libre_patient_id"])
        assertTrue(LocalClockSchema.fieldsSupportedBy(mapOf("has_libre_patient_id" to true)).isEmpty())
        assertThrows<ClockError.Rejected> { LocalClockSchema.httpBodyForPatch(mapOf("libre_patient_id" to "test")) }
    }

    @Test
    fun unknownProfileRetriesOnceAndUsesFirmwarePages() = runTest {
        val radio = MockClockTransport(packetLimit = 180)
        listOf(
            mapOf("profile" to "unknown"),
            mapOf("fields" to listOf(mapOf("key" to "future")), "more" to true, "profile" to CompanionSpec.BLE_FINGERPRINT),
            mapOf("fields" to listOf(mapOf("key" to "last")), "more" to false),
        ).forEachIndexed { index, payload ->
            val envelope = mapOf("v" to 1, "id" to index + 1, "state" to "applied")
            radio.enqueueResponse(envelope + payload, id = index + 1)
        }
        assertEquals(listOf("future", "last"), ClockClient(radio).schema().map { it["key"] })
        val requests = radio.writes.map(Frame::parse).filter { it.flags == 0 }
            .map { JsonCodec.decodeObject(it.payload.decodeToString()) }
        assertEquals(listOf(0, 0, 1), requests.map { it["page"] })
        assertEquals(listOf(CompanionSpec.BLE_FINGERPRINT), requests.mapNotNull { it["known"] })
    }

    @Test
    fun matchingProfileWithDamagedBundleRetriesOnceWithoutKnown() = runTest {
        val damaged = CompanionSpec.bleFields.map { field ->
            if (field.key == "brightness") field.copy(max = requireNotNull(field.max) - 1) else field
        }
        val radio = MockClockTransport(packetLimit = 180)
        val clockFields = listOf(mapOf("key" to "clock_only", "type" to "bool"))
        radio.enqueueResponse(mapOf("v" to 1, "id" to 1, "state" to "applied", "profile" to CompanionSpec.BLE_FINGERPRINT))
        radio.enqueueResponse(mapOf("v" to 1, "id" to 2, "state" to "applied", "fields" to clockFields, "more" to false), id = 2)

        val fields = ClockClient(radio).schema(progress = null, bundledFields = damaged)
        assertEquals(clockFields, fields)
        val requests = radio.writes.map(Frame::parse).filter { it.flags == 0 }
            .map { JsonCodec.decodeObject(it.payload.decodeToString()) }
        assertEquals(listOf("schema.get", "schema.get"), requests.map { it["op"] })
        assertEquals(listOf(0, 0), requests.map { it["page"] })
        assertEquals(CompanionSpec.BLE_FINGERPRINT, requests.first()["known"])
        assertFalse("known" in requests.last())
    }

    @Test
    fun schemaProfileRequiresAppliedAndNoError() = runTest {
        val reply = mapOf("v" to 1, "id" to 1, "profile" to CompanionSpec.BLE_FINGERPRINT)
        for (state in listOf("queued", "failed")) {
            val radio = MockClockTransport()
            radio.enqueueResponse(reply + ("state" to state))
            assertThrowsSuspend<ClockError.Malformed> { ClockClient(radio).schema() }
        }
        val radio = MockClockTransport()
        radio.enqueueResponse(reply + mapOf("state" to "applied", "error" to "denied"))
        assertThrowsSuspend<ClockError.Rejected> { ClockClient(radio).schema() }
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
