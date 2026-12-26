package com.sugarclock.companion.core

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

private class ScanTransport : StubConnectionTransport(powered = true) {
    val operations = mutableListOf<String>()
    val freshRequests = mutableListOf<Any?>()
    val row = mapOf("ssid" to "Cafe", "rssi" to -42, "auth" to 0, "enterprise" to false)
    val initial = mutableMapOf<String, Any?>("fresh_scan" to true, "scanning" to false, "networks" to listOf(row))
    var dropRead = false
    var rejectScan = false
    var hold: CompletableDeferred<Unit>? = null
    val reading = CompletableDeferred<Unit>()
    private val replies = ArrayDeque<ByteArray>()

    override suspend fun connect(id: String) { connectedFlow.value = true }
    override suspend fun read(): ByteArray {
        if (dropRead) {
            dropRead = false
            replies.clear()
            throw ClockError.Timeout
        }
        return replies.removeFirst()
    }

    override suspend fun write(packet: ByteArray) {
        val frame = Frame.parse(packet)
        if (frame.flags == 2) return
        val request = JsonCodec.decodeObject(frame.payload.decodeToString())
        val op = request["op"] as String
        operations.add(op)
        val reply = mutableMapOf<String, Any?>("v" to 1, "id" to frame.id, "state" to "applied")
        when (op) {
            "hello" -> {
                reply["device_id"] = "clock-a"
                reply["capabilities"] = listOf("settings.patch")
            }
            "settings.get" -> reply["settings"] = mapOf("brightness" to 77)
            "status.get" -> reply["status"] = mapOf("data_received" to true)
            "wifi.trial", "wifi.scan" -> {
                if (rejectScan) reply["error"] = "scan_failed" else reply["state"] = "queued"
            }
            "wifi.results" -> {
                freshRequests.add(request["fresh_scan"])
                if (freshRequests.size == 1) {
                    reading.complete(Unit)
                    hold?.await()
                    reply.putAll(initial)
                } else {
                    reply["scanning"] = false
                    reply["networks"] = listOf(row + ("ssid" to "Home"))
                }
            }
        }
        val bytes = JsonCodec.encodeSorted(reply).encodeToByteArray()
        for (part in Frame.split(bytes, frame.id, packetLimit)) {
            replies.add(Frame(1, frame.id, part.offset, part.total, part.payload).toByteArray())
        }
    }
}

class SetupWiFiTests {
    @Test
    fun firstSetupUsesOnlyCurrentRowsAndLeavesJoinReady() = runTest {
        val radio = ScanTransport()
        val clock = ClockCoordinator(radio, localNetwork = null, scope = backgroundScope)
        clock.connect("phone")
        clock.applyPreviewState { it.copy(networks = listOf(mapOf("ssid" to "Old", "rssi" to -20))) }
        radio.operations.clear()
        val displays = mutableListOf<List<NearbyNetwork>>()
        clock.loadSetupWiFiNetworks(firstEntry = true) { displays.add(it) }
        assertEquals(listOf(listOf(NearbyNetwork("Cafe", -42, enterprise = false, open = true))), displays)
        assertEquals(1, clock.state.value.networks.size)
        assertEquals(listOf("wifi.results"), radio.operations)
        assertEquals(listOf(true), radio.freshRequests)
        assertTrue(clock.state.value.canSend && !clock.state.value.scanningWiFi)
        clock.command("wifi.trial", mapOf("patch" to mapOf("wifi_ssid" to "Cafe")))
        assertEquals(listOf("wifi.results", "wifi.trial", "settings.get", "status.get"), radio.operations)
        clock.suspend()
    }

    @Test
    fun fallsBackOnManualLegacyStaleIncompleteAndDroppedResults() = runTest {
        for (mode in listOf("manual", "legacy", "stale", "busy", "failed", "error", "dropped", "empty",
            "badFlag", "badScanning", "noScanning", "invalidRow", "duplicate", "wrongAuth", "badRSSI")) {
            val radio = ScanTransport()
            val clock = ClockCoordinator(radio, localNetwork = null, scope = backgroundScope)
            clock.connect("phone")
            radio.operations.clear()
            with(radio.initial) {
                when (mode) {
                    "legacy" -> remove("fresh_scan")
                    "stale" -> put("fresh_scan", false)
                    "busy" -> put("scanning", true)
                    "failed" -> put("state", "failed")
                    "error" -> put("error", "scan_failed")
                    "dropped" -> radio.dropRead = true
                    "empty" -> put("networks", emptyList<Any>())
                    "badFlag" -> put("fresh_scan", 1)
                    "badScanning" -> put("scanning", 0)
                    "noScanning" -> remove("scanning")
                    "invalidRow" -> put("networks", listOf(radio.row, mapOf("ssid" to "")))
                    "duplicate" -> put("networks", listOf(radio.row, radio.row))
                    "wrongAuth" -> put("networks", listOf(radio.row + ("auth" to false)))
                    "badRSSI" -> put("networks", listOf(radio.row + ("rssi" to "-42")))
                    else -> Unit
                }
            }
            var last = emptyList<NearbyNetwork>()
            clock.loadSetupWiFiNetworks(firstEntry = mode != "manual", pollDelayMs = 0) { last = it }
            assertEquals(mode, listOf("wifi.results", "wifi.scan", "wifi.results"), radio.operations)
            assertEquals(mode, listOf(if (mode == "manual") null else true, null), radio.freshRequests)
            assertTrue(mode, last.any { it.ssid == "Home" })
            assertTrue(mode, clock.state.value.canSend)
            clock.suspend()
        }
    }

    @Test
    fun bootListDoesNotSuppressRetryAfterFailedRescan() = runTest {
        val radio = ScanTransport()
        val clock = ClockCoordinator(radio, localNetwork = null, scope = backgroundScope)
        clock.connect("phone")
        radio.operations.clear()
        clock.loadSetupWiFiNetworks(firstEntry = true) {}
        var last = emptyList<NearbyNetwork>()
        for (fail in listOf(true, false)) {
            radio.rejectScan = fail
            clock.loadSetupWiFiNetworks(firstEntry = false, pollDelayMs = 0) { last = it }
            assertEquals(fail, clock.state.value.wifiScanMessage.isNotEmpty())
            assertTrue(last.any { it.ssid == "Cafe" })
        }
        assertEquals(
            listOf("wifi.results", "wifi.results", "wifi.scan", "wifi.results", "wifi.scan", "wifi.results"),
            radio.operations,
        )
        assertEquals(listOf(true, null, null, null), radio.freshRequests)
        clock.suspend()
    }

    @Test
    fun delayedListCannotCrossSelectionOrDisconnect() = runTest {
        for (drop in listOf(false, true)) {
            val radio = ScanTransport()
            val clock = ClockCoordinator(radio, localNetwork = null, scope = backgroundScope)
            clock.connect("phone")
            radio.operations.clear()
            radio.hold = CompletableDeferred()
            val read = launch { clock.loadSetupWiFiNetworks(firstEntry = true) { fail() } }
            radio.reading.await()
            assertFalse(clock.state.value.canSend)
            assertTrue(clock.state.value.scanningWiFi)
            if (drop) clock.disconnect() else {
                clock.applyPreviewState { it.copy(selected = SavedClock("other", "p2", "Other")) }
            }
            radio.hold!!.complete(Unit)
            read.join()
            assertEquals(listOf("wifi.results"), radio.operations)
            assertTrue(clock.state.value.networks.isEmpty())
            assertFalse(clock.state.value.busy || clock.state.value.scanningWiFi)
            clock.loadSetupWiFiNetworks(firstEntry = true) { fail() }
            assertEquals(listOf("wifi.results"), radio.operations)
            clock.suspend()
        }
    }
}
