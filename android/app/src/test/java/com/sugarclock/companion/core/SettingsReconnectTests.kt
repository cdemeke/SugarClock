package com.sugarclock.companion.core

import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.withContext
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class SettingsReconnectTests {
    private suspend fun TestScope.connected(raceWiFi: Boolean = true): Pair<ClockCoordinator, SettingsRadio> {
        val radio = SettingsRadio { testScheduler.currentTime }
        val model = ClockCoordinator(
            radio,
            localNetwork = if (raceWiFi) LocalClockNetwork(hosts = { emptyList() }) else null,
            scope = backgroundScope,
            retryTime = testScheduler.timeSource,
        )
        model.connect("clock-a")
        assertTrue(model.state.value.sessionReady)
        model.updateDraftInt(99, "brightness")
        radio.attempts.clear()
        return model to radio
    }

    @Test
    fun sendWakesLongBluetoothBackoffAndPatchesOnce() = runTest {
        val (model, radio) = connected()
        radio.onConnect = { throw ClockError.Timeout }
        radio.close()
        advanceTimeBy(32_000)
        assertEquals(listOf(0L, 2_000L, 6_000L, 14_000L, 30_000L), radio.attempts)
        radio.onConnect = { delay(300) }
        repeat(3) { launch { model.updateSettings() } }
        runCurrent()
        assertEquals(32_000L, radio.attempts.last())
        advanceTimeBy(30_000)
        assertEquals(6, radio.attempts.size)
        assertEquals(listOf("clock-a" to 99), radio.patches)
        assertEquals(0, model.state.value.pendingChangeCount)
    }

    @Test
    fun quickMissKeepsOriginalDeadlineAndDoesNotAdvanceBackoff() = runTest {
        for (raceWiFi in listOf(true, false)) {
            val (model, radio) = connected(raceWiFi)
            val start = testScheduler.currentTime
            radio.onConnect = { throw ClockError.Timeout }
            radio.close()
            advanceTimeBy(2_500)
            radio.onConnect = {
                if (radio.attempts.size == 3) delay(300)
                throw ClockError.Timeout
            }
            val send = launch { model.updateSettings() }
            runCurrent()
            advanceTimeBy(500)
            model.cancelSettingsUpdate()
            send.join()
            // Cancelling and tapping again cannot buy another attempt in the same interval.
            model.updateSettings()
            assertEquals(
                listOf(0L, 2_000L, 2_500L, 6_000L, 14_000L, 30_000L, 60_000L, 90_000L),
                radio.attempts.map { it - start },
            )
            assertEquals(1, model.state.value.pendingChangeCount)
            assertTrue(radio.patches.isEmpty())
            assertEquals(SettingsUpdatePhase.IDLE, model.state.value.settingsUpdatePhase)
            model.suspend()
        }
    }

    @Test
    fun slowMissCrossingDeadlineUsesNormalBackoffInsteadOfRetryingImmediately() = runTest {
        val (model, radio) = connected()
        radio.onConnect = { throw ClockError.Timeout }
        radio.close()
        advanceTimeBy(1_000)
        radio.onConnect = {
            if (radio.attempts.size == 2) {
                delay(3_000)
                throw ClockError.Timeout
            }
        }
        model.updateSettings()
        assertEquals(listOf(0L, 1_000L, 8_000L), radio.attempts)
        assertEquals(listOf("clock-a" to 99), radio.patches)
    }

    @Test
    fun sendDuringActiveConnectDoesNotInterruptItOrWakeItsNextSleep() = runTest {
        val (model, radio) = connected()
        radio.onConnect = {
            if (radio.attempts.size == 1) {
                delay(1_000)
                throw ClockError.Timeout
            }
        }
        radio.close()
        advanceTimeBy(500)
        model.updateSettings()
        assertEquals(listOf(0L, 3_000L), radio.attempts)
        assertEquals(listOf("clock-a" to 99), radio.patches)
    }

    @Test
    fun cancelBeforeWakeRunsKeepsDraftAndOriginalRetry() = runTest {
        val (model, radio) = connected()
        radio.onConnect = { throw ClockError.Timeout }
        radio.close()
        advanceTimeBy(500)
        radio.onConnect = {}
        val send = launch(start = CoroutineStart.UNDISPATCHED) { model.updateSettings() }
        model.cancelSettingsUpdate()
        send.join()
        advanceTimeBy(2_000)
        assertEquals(listOf(0L, 2_000L), radio.attempts)
        assertTrue(radio.patches.isEmpty())
        assertEquals(1, model.state.value.pendingChangeCount)
        assertEquals(SettingsUpdatePhase.IDLE, model.state.value.settingsUpdatePhase)
    }

    @Test
    fun cancelledSendDoesNotPatchWhenEarlyConnectReturnsLate() = runTest {
        for (action in listOf("cancel", "background", "switch", "remove")) {
            val (model, radio) = connected()
            radio.onConnect = { throw ClockError.Timeout }
            radio.close()
            advanceTimeBy(500)
            radio.onConnect = { withContext(NonCancellable) { delay(1_000) } }
            launch { model.updateSettings() }
            runCurrent()
            assertEquals(2, radio.attempts.size)
            when (action) {
                "cancel" -> model.cancelSettingsUpdate()
                "background" -> {
                    model.suspend()
                    model.updateSettings()
                }
                "switch" -> model.connect("clock-b")
                "remove" -> model.remove(model.state.value.selected!!)
            }
            advanceTimeBy(35_000)
            assertTrue(action, radio.patches.isEmpty())
            assertEquals(SettingsUpdatePhase.IDLE, model.state.value.settingsUpdatePhase)
            when (action) {
                "cancel" -> {
                    assertTrue(model.state.value.sessionReady)
                    assertEquals(1, model.state.value.pendingChangeCount)
                }
                "background" -> {
                    assertFalse(model.state.value.sessionReady)
                    assertEquals(2, radio.attempts.size)
                }
                "switch" -> assertEquals("clock-b", model.state.value.selected?.id)
                "remove" -> assertTrue(model.state.value.clocks.isEmpty())
            }
            model.suspend()
        }
    }
}

private class SettingsRadio(private val now: () -> Long) : ClockConnectionTransport {
    override val packetLimit = Frame.MAX_PACKET
    override var operationTimeoutMs = 15_000L
    override val connectedFlow = MutableStateFlow(false)
    override val poweredOnFlow = MutableStateFlow(true)
    override val scanningFlow = MutableStateFlow(false)
    override val devicesFlow = MutableStateFlow<List<DiscoveredBleDevice>>(emptyList())
    override val stateFlow = MutableStateFlow("Bluetooth ready")
    val attempts = mutableListOf<Long>()
    val patches = mutableListOf<Pair<String, Int>>()
    var onConnect: suspend () -> Unit = {}
    private var device = ""
    private var brightness = 77
    private val replies = ArrayDeque<ByteArray>()

    override suspend fun connect(id: String) {
        attempts.add(now())
        onConnect()
        device = id
        connectedFlow.value = true
    }

    override fun close() { connectedFlow.value = false }

    override suspend fun write(packet: ByteArray) {
        val frame = Frame.parse(packet)
        if (frame.flags == 2) return
        val request = JsonCodec.decodeObject(frame.payload.decodeToString())
        val reply = mutableMapOf<String, Any>("v" to 1, "id" to frame.id, "state" to "applied")
        when (request["op"]) {
            "hello" -> {
                reply["device_id"] = device
                reply["capabilities"] = listOf("settings.patch", "schema")
            }
            "schema.get" -> {
                reply["fields"] = listOf(mapOf("key" to "brightness", "type" to "int", "min" to 1, "max" to 255))
                reply["more"] = false
            }
            "settings.get" -> {
                reply["settings"] = mapOf("brightness" to brightness)
                reply["saved"] = true
            }
            "settings.patch" -> {
                brightness = request["patch"].asStringMapOrNull()!!["brightness"].asIntOrNull()!!
                patches.add(device to brightness)
                reply["saved"] = true
            }
            "status.get" -> reply["status"] = emptyMap<String, Any>()
            else -> error("Unexpected operation")
        }
        Frame.split(JsonCodec.encodeSorted(reply).encodeToByteArray(), frame.id, packetLimit)
            .forEach { replies.add(it.copy(flags = 1).toByteArray()) }
    }

    override suspend fun read(): ByteArray = replies.removeFirst()
}
