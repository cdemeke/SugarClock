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
    var age = 95_000
    var hold: String? = null
    val release = CompletableDeferred<Unit>()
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
                "device_id" to "clock-a", "firmware" to "1", "hardware" to "tc001",
                "boot_id" to boot, "capabilities" to listOf("settings.patch", "identify"),
            ))
            "settings.get" -> reply["settings"] = mapOf("brightness" to 77)
            "status.get" -> reply["status"] = mapOf("data_age_ms" to age)
        }
        replies.clear()
        Frame.split(JsonCodec.encodeSorted(reply).encodeToByteArray(), frame.id, packetLimit)
            .forEach { replies.add(it.copy(flags = 1).toByteArray()) }
    }

    override suspend fun read(): ByteArray {
        if (operations.last() == hold) release.await()
        return replies.removeFirst()
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class ResumeStatusTests {
    private suspend fun TestScope.resumeClock(radio: ResumeRadio, awayMs: Long = 20_000): ClockCoordinator {
        val model = ClockCoordinator(radio, localNetwork = null, scope = backgroundScope, nowMs = { testScheduler.currentTime })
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
