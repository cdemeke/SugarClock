package com.sugarclock.companion.core

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

private class ResumeRadio : ClockConnectionTransport {
    override var packetLimit = Frame.MAX_PACKET
    override var operationTimeoutMs = 15_000L
    override val connectedFlow = MutableStateFlow(false)
    override val poweredOnFlow = MutableStateFlow(true)
    override val scanningFlow = MutableStateFlow(false)
    override val devicesFlow = MutableStateFlow<List<DiscoveredBleDevice>>(emptyList())
    override val stateFlow = MutableStateFlow("Bluetooth ready")
    var boot: Long? = 1
    var identity = "clock-a"
    var withSchema = false
    var failStatus = false
    var age = 95_000
    var hold: String? = null
    var release = CompletableDeferred<Unit>()
    val operations = mutableListOf<String>()
    private var incoming = byteArrayOf()
    private val replies = ArrayDeque<ByteArray>()

    override suspend fun connect(id: String) { connectedFlow.value = true }
    override fun close() { connectedFlow.value = false }

    override suspend fun write(packet: ByteArray) {
        val frame = Frame.parse(packet)
        if (frame.flags == 2) return
        incoming = if (frame.offset == 0) frame.payload else incoming + frame.payload
        if (incoming.size != frame.total) return
        val op = JsonCodec.decodeObject(incoming.decodeToString())["op"] as String
        operations.add(op)
        val reply = mutableMapOf<String, Any?>("v" to 1, "id" to frame.id, "state" to "applied")
        when (op) {
            "hello" -> reply.putAll(mapOf(
                "device_id" to identity, "firmware" to "1", "hardware" to "tc001",
                "boot_id" to boot, "capabilities" to listOfNotNull("settings.patch", "identify", "schema".takeIf { withSchema }),
            ))
            "schema.get" -> {
                reply["fields"] = listOf(mapOf("key" to "brightness", "type" to "int"))
                reply["more"] = false
            }
            "settings.patch" -> reply["saved"] = true
            "settings.get" -> {
                reply["settings"] = mapOf("brightness" to if ("settings.patch" in operations) 66 else 77)
                reply["saved"] = true
            }
            "status.get" -> reply["status"] = mapOf("data_age_ms" to age)
        }
        replies.clear()
        Frame.split(JsonCodec.encodeSorted(reply).encodeToByteArray(), frame.id, packetLimit)
            .forEach { replies.add(it.copy(flags = 1).toByteArray()) }
    }

    override suspend fun read(): ByteArray {
        if (operations.last() == hold) release.await()
        if (operations.last() == "status.get" && failStatus) throw ClockError.Timeout
        return replies.removeFirst()
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class ResumeStatusTests {
    private fun TestScope.coordinator(radio: ResumeRadio, wall: () -> Long = { testScheduler.currentTime }) =
        ClockCoordinator(radio, localNetwork = null, scope = backgroundScope,
            nowMs = wall, elapsedMs = { testScheduler.currentTime })

    private suspend fun TestScope.resumeClock(radio: ResumeRadio, awayMs: Long = 20_000): ClockCoordinator {
        val model = coordinator(radio)
        model.connect("AA:BB:CC:DD:EE:FF")
        assertTrue(model.state.value.sessionReady)
        model.suspend()
        radio.operations.clear()
        radio.age = 3_000
        delay(awayMs)
        model.resume()
        model.state.first { it.canSend }
        return model
    }

    private suspend fun TestScope.beforeTick(radio: ResumeRadio): ClockCoordinator {
        val model = coordinator(radio)
        model.connect("AA:BB:CC:DD:EE:FF")
        model.resume()
        radio.operations.clear()
        radio.age = 3_000
        delay(19_950)
        return model
    }

    @Test
    fun foregroundTickGivesSaveAndIdentifyOneGraceCheck() = runTest {
        for (operation in listOf("identify", "settings.patch", "settings.get")) {
            val radio = ResumeRadio()
            val model = beforeTick(radio)
            radio.hold = operation
            val command = async {
                if (operation == "identify") model.identifyClock() else model.save(mapOf("brightness" to 66))
            }
            delay(100)
            assertEquals(operation, radio.operations.last())
            radio.release.complete(Unit)
            assertTrue(command.await())
            assertTrue(model.state.value.canSend)
            delay(749)
            val expected = if (operation == "identify") listOf(operation) else listOf("settings.patch", "settings.get")
            assertEquals(expected, radio.operations)
            delay(2)
            assertEquals(expected + "status.get", radio.operations)
            assertEquals(3_000, model.state.value.status["data_age_ms"].asIntOrNull())
            delay(19_998)
            assertEquals(1, radio.operations.count { it == "status.get" })
            delay(2)
            assertEquals(2, radio.operations.count { it == "status.get" })
            model.suspend()
        }
    }

    @Test
    fun stalledIdentifyKeepsOriginalNextTickAndNoExtraPolls() = runTest {
        val radio = ResumeRadio()
        val model = beforeTick(radio)
        radio.hold = "identify"
        val command = async { model.identifyClock() }
        delay(900)
        radio.release.complete(Unit)
        assertTrue(command.await())
        delay(19_149)
        assertEquals(listOf("identify"), radio.operations)
        delay(2)
        assertEquals(listOf("identify", "status.get"), radio.operations)
        model.suspend()
    }

    @Test
    fun changedOrUnverifiedSessionsCannotBorrowGrace() = runTest {
        for (mode in listOf("legacy", "tiny", "shrink", "cancel", "suspend", "drop", "switch", "new command", "refresh", "failed refresh")) {
            val radio = ResumeRadio()
            if (mode == "legacy") radio.boot = null
            if (mode == "tiny") radio.packetLimit = 20
            val model = beforeTick(radio)
            radio.hold = "identify"
            val command = async { model.identifyClock() }
            delay(100)
            if (mode == "cancel") command.cancel()
            radio.release.complete(Unit)
            command.join()
            when (mode) {
                "shrink" -> radio.packetLimit = 20
                "suspend" -> model.suspend()
                "drop" -> radio.close()
                "switch" -> {
                    radio.identity = "clock-b"
                    model.connect("11:22:33:44:55:66")
                }
                "new command" -> assertTrue(model.identifyClock())
                "refresh", "failed refresh" -> {
                    radio.failStatus = mode == "failed refresh"
                    model.checkConnection()
                }
            }
            runCurrent()
            val before = radio.operations.toList()
            delay(1_000)
            assertEquals(mode, before, radio.operations)
            model.suspend()
        }
    }

    @Test
    fun stalledGraceReadCannotOverlapAnotherTickOrSurviveSuspension() = runTest {
        val radio = ResumeRadio()
        val model = beforeTick(radio)
        radio.hold = "identify"
        val command = async { model.identifyClock() }
        delay(100)
        radio.release.complete(Unit)
        assertTrue(command.await())
        radio.hold = "status.get"
        radio.release = CompletableDeferred()
        delay(41_000)
        assertTrue(model.state.value.checkingConnection)
        assertEquals(listOf("identify", "status.get"), radio.operations)
        model.suspend()
        runCurrent()
        assertFalse(model.state.value.busy)
        assertEquals(95_000, model.state.value.status["data_age_ms"].asIntOrNull())
        radio.hold = null
        model.resume()
        delay(500)
        assertTrue(model.state.value.canSend)
        assertEquals(1, radio.operations.count { it == "status.get" })
        model.suspend()
    }

    @Test
    fun directStatusFailureInvalidatesCurrentAndNextGrace() = runTest {
        for (cancel in listOf(false, true)) {
            val radio = ResumeRadio()
            val model = beforeTick(radio)
            repeat(2) { tick ->
                radio.hold = "identify"
                radio.release = CompletableDeferred()
                val command = async { model.identifyClock() }
                delay(100)
                radio.release.complete(Unit)
                assertTrue(command.await())
                if (tick == 0) {
                    // Fail a direct read outside refresh() without dropping this session.
                    radio.hold = "status.get"
                    radio.release = CompletableDeferred()
                    val read = async { model.command("status.get") }
                    runCurrent()
                    assertEquals("status.get", radio.operations.last())
                    radio.hold = null
                    if (cancel) read.cancel() else radio.release.completeExceptionally(ClockError.Rejected("busy"))
                    read.join()
                    assertTrue(model.state.value.canSend)
                }
                delay(19_900)
            }
            assertEquals(listOf("identify", "status.get", "identify"), radio.operations)
            delay(51)
            assertEquals(listOf("identify", "status.get", "identify", "status.get"), radio.operations)
            model.suspend()
        }
    }

    @Test
    fun slowOrReconnectedLinksAndPendingEditsKeepTheRegularTick() = runTest {
        for (mode in listOf("slow", "reconnect", "edit")) {
            val radio = ResumeRadio().apply { withSchema = true }
            val model = coordinator(radio)
            model.connect("AA:BB:CC:DD:EE:FF")
            if (mode == "slow") {
                radio.hold = "status.get"
                val read = async { model.checkConnection() }
                delay(2_000)
                radio.release.complete(Unit)
                read.await()
            } else if (mode == "reconnect") {
                model.stopReconnecting()
                model.connect("AA:BB:CC:DD:EE:FF")
            }
            model.resume()
            radio.operations.clear()
            delay(19_950)
            radio.hold = "identify"
            radio.release = CompletableDeferred()
            val command = async { model.identifyClock() }
            delay(100)
            radio.release.complete(Unit)
            assertTrue(command.await())
            if (mode == "edit") model.updateDraftInt(66, "brightness")
            delay(19_949)
            assertEquals(mode, listOf("identify"), radio.operations)
            delay(2)
            assertEquals(mode, listOf("identify", "status.get"), radio.operations)
            model.suspend()
        }
    }

    @Test
    fun updateDuringStalledGraceReadWaitsAndSendsOnceEvenAfterDrop() = runTest {
        for (drop in listOf(false, true)) {
            val radio = ResumeRadio().apply { withSchema = true }
            val model = beforeTick(radio)
            radio.hold = "identify"
            val identify = async { model.identifyClock() }
            delay(100)
            radio.release.complete(Unit)
            assertTrue(identify.await())
            radio.hold = "status.get"
            radio.release = CompletableDeferred()
            delay(800)
            assertTrue(model.state.value.checkingConnection)
            assertFalse(model.identifyClock())
            model.updateDraftInt(66, "brightness")
            assertTrue(model.state.value.canRequestSettingsUpdate)
            val send = async { model.updateSettings() }
            delay(2_500)
            assertEquals(SettingsUpdatePhase.WAITING, model.state.value.settingsUpdatePhase)
            assertEquals(listOf("identify", "status.get"), radio.operations)
            radio.hold = null
            if (drop) {
                radio.close()
                radio.release.completeExceptionally(ClockError.Disconnected)
            } else radio.release.complete(Unit)
            send.await()
            assertEquals(1, radio.operations.count { it == "settings.patch" })
            assertEquals(66, model.state.value.settings["brightness"].asIntOrNull())
            assertTrue(model.state.value.canSend)
            model.suspend()
        }
    }

    @Test
    fun failedGraceReadHonorsCooldownAcrossRapidSwitches() = runTest {
        val radio = ResumeRadio()
        val model = beforeTick(radio)
        radio.hold = "identify"
        val command = async { model.identifyClock() }
        delay(100)
        radio.release.complete(Unit)
        assertTrue(command.await())
        radio.failStatus = true
        delay(800)
        assertEquals(95_000, model.state.value.status["data_age_ms"].asIntOrNull())
        repeat(6) {
            model.suspend()
            delay(2_500)
            model.resume()
            delay(500)
        }
        assertEquals(1, radio.operations.count { it == "status.get" })
        model.suspend()
    }

    @Test
    fun dueCheckReplacesFirstHeartbeatAndLeavesControlsReady() = runTest {
        val radio = ResumeRadio()
        val model = resumeClock(radio)
        assertEquals(listOf("hello", "settings.get"), radio.operations)
        assertTrue(model.state.value.canChooseAnotherClock)
        model.resume()
        delay(249)
        assertTrue(model.state.value.canSend)
        delay(2)
        assertEquals(3_000, model.state.value.status["data_age_ms"].asIntOrNull())
        delay(19_998)
        assertEquals(listOf("hello", "settings.get", "status.get"), radio.operations)
        delay(2)
        assertEquals(2, radio.operations.count { it == "status.get" })
        model.suspend()
    }

    @Test
    fun repeatedShortSwitchesRefreshOnTheFirstDueReturn() = runTest {
        val radio = ResumeRadio()
        val model = coordinator(radio)
        model.connect("AA:BB:CC:DD:EE:FF")
        model.resume()
        radio.operations.clear()
        repeat(6) { index ->
            delay(7_000)
            model.suspend()
            delay(8_000)
            model.resume()
            model.state.first { it.canSend }
            delay(1_000)
            assertEquals((index + 1) / 2, radio.operations.count { it == "status.get" })
        }
        model.suspend()
    }

    @Test
    fun shortAbsencesCountTimeSinceRefreshRegardlessOfWallClock() = runTest {
        val radio = ResumeRadio()
        var wall = 0L
        val model = coordinator(radio) { wall }
        model.connect("AA:BB:CC:DD:EE:FF")
        model.resume()
        radio.operations.clear()
        delay(14_000)
        model.suspend()
        wall += 86_400_000
        delay(5_999)
        model.resume()
        delay(300)
        assertEquals(listOf("hello", "settings.get"), radio.operations)

        wall -= 172_800_000
        model.suspend()
        delay(100)
        model.resume()
        delay(251)
        assertEquals(1, radio.operations.count { it == "status.get" })
        assertEquals(wall, model.state.value.lastStatusRefreshMs)
        model.suspend()
    }

    @Test
    fun wifiTrialReadbackRestartsResumeInterval() = runTest {
        val radio = ResumeRadio()
        val model = coordinator(radio)
        model.connect("AA:BB:CC:DD:EE:FF")
        delay(19_000)
        model.command("wifi.trial", mapOf("patch" to mapOf("wifi_ssid" to "Home")))
        delay(2_000)
        radio.age = 3_000
        model.refresh()
        assertEquals(3_000, model.state.value.status["data_age_ms"].asIntOrNull())

        radio.failStatus = true
        for (away in listOf(1_000L, 17_500L)) {
            model.suspend()
            radio.operations.clear()
            delay(away)
            model.resume()
            delay(500)
            assertEquals(listOf("hello", "settings.get"), radio.operations)
            assertEquals(21_000L, model.state.value.lastStatusRefreshMs)
            assertTrue(model.state.value.canSend)
        }
        // A full interval since the final readback, including time in the foreground.
        model.suspend()
        radio.operations.clear()
        radio.failStatus = false
        delay(500)
        model.resume()
        delay(251)
        assertEquals(listOf("hello", "settings.get", "status.get"), radio.operations)
        model.suspend()
    }

    @Test
    fun slowFailureKeepsSnapshotAndSpacesRetriesAcrossRapidSwitches() = runTest {
        val radio = ResumeRadio()
        val model = resumeClock(radio)
        radio.hold = "status.get"
        radio.failStatus = true
        delay(21_000)
        assertTrue(model.state.value.checkingConnection)
        assertFalse(model.state.value.canSend)
        assertEquals(1, radio.operations.count { it == "status.get" })
        radio.release.complete(Unit)
        runCurrent()
        assertTrue(model.state.value.canSend)
        assertEquals(0L, model.state.value.lastStatusRefreshMs)
        assertEquals(95_000, model.state.value.status["data_age_ms"].asIntOrNull())
        repeat(6) {
            model.suspend()
            delay(2_500)
            model.resume()
            delay(500)
        }
        assertEquals(1, radio.operations.count { it == "status.get" })
        radio.failStatus = false
        model.suspend()
        delay(2_000)
        model.resume()
        delay(251)
        assertEquals(2, radio.operations.count { it == "status.get" })
        assertEquals(3_000, model.state.value.status["data_age_ms"].asIntOrNull())
        model.suspend()
    }

    @Test
    fun activationWithoutSuspensionAndReplacementDoNotBorrowDueCheck() = runTest {
        val radio = ResumeRadio()
        val model = coordinator(radio)
        model.connect("AA:BB:CC:DD:EE:FF")
        radio.operations.clear()
        delay(22_000)
        model.stopReconnecting()
        model.resume()
        delay(500)
        assertEquals(listOf("hello", "settings.get"), radio.operations)
        model.suspend()
        model.resume()
        model.state.first { it.canSend }
        radio.identity = "clock-b"
        model.connect("11:22:33:44:55:66")
        delay(500)
        assertEquals("clock-b", model.state.value.selected?.id)
        assertEquals(1, radio.operations.count { it == "status.get" })
        model.suspend()
    }

    @Test
    fun directCommandKeepsTheLinkAndDoesNotRaceStatus() = runTest {
        val radio = ResumeRadio()
        val model = resumeClock(radio)
        radio.hold = "identify"
        val result = async { model.identifyClock() }
        delay(500)
        assertEquals(listOf("hello", "settings.get", "identify"), radio.operations)
        radio.release.complete(Unit)
        assertTrue(result.await())
        assertTrue(model.state.value.canSend)
        model.suspend()
    }

    @Test
    fun cancellingStalledCheckKeepsPreviousSnapshot() = runTest {
        val radio = ResumeRadio()
        val model = resumeClock(radio)
        radio.hold = "status.get"
        delay(500)
        assertTrue(model.state.value.checkingConnection)
        model.suspend()
        runCurrent()
        assertFalse(model.state.value.busy)
        assertFalse(model.state.value.sessionReady)
        assertEquals(95_000, model.state.value.status["data_age_ms"].asIntOrNull())
        assertEquals(listOf("hello", "settings.get", "status.get"), radio.operations)
        radio.hold = null
        model.resume()
        delay(500)
        assertTrue(model.state.value.canSend)
        assertEquals(1, radio.operations.count { it == "status.get" })
        model.suspend()
    }

    @Test
    fun briefAbsenceConstrainedLinkAndLegacyFirmwareKeepNormalSchedule() = runTest {
        for (mode in listOf("brief", "constrained", "legacy", "refreshed")) {
            val radio = ResumeRadio()
            if (mode == "legacy") radio.boot = null
            if (mode == "constrained") radio.packetLimit = 20
            val model = resumeClock(radio, if (mode == "brief") 19_999 else 20_000)
            if (mode == "refreshed") model.checkConnection()
            delay(500)
            val expected = if (mode == "legacy" || mode == "refreshed") 1 else 0
            assertEquals(mode, expected, radio.operations.count { it == "status.get" })
            assertTrue(model.state.value.canSend)
            model.suspend()
        }
    }
}
