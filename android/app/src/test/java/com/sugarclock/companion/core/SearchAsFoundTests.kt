package com.sugarclock.companion.core

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.cancel
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketTimeoutException
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.concurrent.thread

/**
 * Clocks are shown and connected to as they answer. "Silent" addresses stay silent until a test
 * releases them, so anything that still waits for the whole sweep times out here.
 */
class SearchAsFoundTests {
    private val kitchen = "88572117790C"
    private val kitchenMac = "0c:79:17:21:57:88"
    private val bedroom = "FFEEDDCCBBAA"
    private val bedroomMac = "aa:bb:cc:dd:ee:ff"

    private class Lan(vararg clocks: Pair<String, String>) : LocalHTTP {
        val macs = ConcurrentHashMap(mapOf(*clocks))
        val gates = ConcurrentHashMap<String, CompletableDeferred<Unit>>()
        val silent = CompletableDeferred<Unit>()
        val probed = MutableStateFlow(false)

        override suspend fun send(request: LocalHttpRequest): LocalHttpResponse {
            val host = request.url.removePrefix("http://").substringBefore('/')
            val mac = macs[host]
            if (mac == null) {
                probed.value = true
                silent.await()
                throw SocketTimeoutException()
            }
            gates[host]?.await()
            return LocalHttpResponse(200, reply(request.url.substringAfter(host), mac).toByteArray())
        }
    }

    private class Radio(powered: Boolean) : ClockConnectionTransport {
        override val packetLimit = 180
        override var operationTimeoutMs = 15_000L
        override val connectedFlow = MutableStateFlow(false)
        override val poweredOnFlow = MutableStateFlow(powered)
        override val scanningFlow = MutableStateFlow(false)
        override val devicesFlow = MutableStateFlow<List<DiscoveredBleDevice>>(emptyList())
        override val stateFlow = MutableStateFlow("")
        override suspend fun connect(id: String) { awaitCancellation() }
        override suspend fun write(packet: ByteArray) { throw ClockError.Disconnected }
        override suspend fun read(): ByteArray { throw ClockError.Disconnected }
        override fun close() {}
    }

    private fun quiet(count: Int) = (1..count).map { "10.0.0.$it" }

    private fun savedClock(id: String, host: String, peripheral: String = LocalClockIdentity.peripheralIdFor(id)!!) =
        """{"id":"$id","peripheral":"$peripheral","nickname":"Saved","host":"$host"}"""

    private fun coordinator(
        scope: CoroutineScope,
        network: LocalClockNetwork,
        vararg saved: String,
        bluetoothOn: Boolean = false,
    ) = ClockCoordinator(
        transport = Radio(bluetoothOn),
        localNetwork = network,
        preferences = MemoryPreferencesStore().apply { putString("clocks.v1", saved.joinToString(",", "[", "]")) },
        scope = scope,
    ).apply { localWatchIntervalMs = 60_000L }

    private fun bounded(block: suspend CoroutineScope.(CoroutineScope) -> Unit) = runBlocking {
        val clockScope = CoroutineScope(coroutineContext + SupervisorJob())
        try {
            withTimeout(10_000) { block(clockScope) }
        } finally {
            clockScope.cancel()
        }
    }

    @Test
    fun eachClockIsPublishedAsItAnswersAndTheFinalListKeepsAddressOrder() = bounded {
        val lan = Lan("10.0.1.9" to kitchenMac, "10.0.1.10" to bedroomMac)
        lan.gates["10.0.1.9"] = CompletableDeferred()
        val network = LocalClockNetwork(lan, lan, hosts = { quiet(5) + "10.0.1.9" + "10.0.1.10" })
        val heard = MutableStateFlow(emptyList<String>())
        val sweep = async { network.discover { heard.value += it.identity } }

        heard.first { it.size == 1 }
        assertEquals(listOf(bedroom), network.candidates.value.map { it.identity })
        assertTrue(network.searching.value)
        assertFalse(network.searched.value)

        lan.gates.getValue("10.0.1.9").complete(Unit)
        heard.first { it.size == 2 }
        assertEquals(listOf(bedroom, kitchen), heard.value)
        assertEquals(listOf(kitchen, bedroom), network.candidates.value.map { it.identity })
        assertTrue(sweep.isActive)

        lan.silent.complete(Unit)
        assertEquals(listOf("10.0.1.9", "10.0.1.10"), sweep.await().map { it.host })
        assertEquals(sweep.await(), network.candidates.value)
        assertFalse(network.searching.value)
    }

    @Test
    fun anEmptyNetworkClearsOldResultsOnlyWhenTheSweepEnds() = bounded {
        val lan = Lan("10.0.1.9" to kitchenMac)
        val network = LocalClockNetwork(lan, lan, hosts = { listOf("10.0.1.9") })
        assertEquals(1, network.discover().size)
        lan.macs.clear()
        val sweep = async { network.discover { error("nothing should be found") } }
        lan.probed.first { it }
        assertEquals(1, network.candidates.value.size)
        lan.silent.complete(Unit)
        assertTrue(sweep.await().isEmpty())
        assertTrue(network.candidates.value.isEmpty())
    }

    @Test
    fun aCancelledSweepReportsNothingMoreAndASecondOneStillCompletes() = bounded {
        val lan = Lan("10.0.1.9" to kitchenMac)
        lan.gates["10.0.1.9"] = CompletableDeferred()
        val network = LocalClockNetwork(lan, lan, hosts = { quiet(5) + "10.0.1.9" })
        val fromFirst = CopyOnWriteArrayList<String>()
        val first = launch { network.discover { fromFirst.add(it.host) } }
        lan.probed.first { it }
        val second = async { network.discover() }
        first.cancelAndJoin()
        lan.gates.getValue("10.0.1.9").complete(Unit)
        lan.silent.complete(Unit)
        assertEquals(1, second.await().size)
        assertTrue(fromFirst.isEmpty())
        assertFalse(network.searching.value)
    }

    @Test
    fun reconnectingToAMovedClockDoesNotWaitForSilentAddresses() = bounded { scope ->
        // Another clock now holds the saved address: it must be refused, and the real one found.
        val lan = Lan("10.0.1.8" to bedroomMac, "10.0.1.9" to kitchenMac)
        val network = LocalClockNetwork(lan, lan, hosts = { quiet(5) + "10.0.1.8" + "10.0.1.9" })
        val clocks = coordinator(scope, network, savedClock(kitchen, "10.0.1.8"))
        clocks.resume()
        val ready = clocks.state.first { it.sessionReady }
        assertEquals(ClockLink.LocalNetwork("10.0.1.9"), ready.activeLink)
        assertEquals(kitchen, ready.selected?.id)
        assertEquals("10.0.1.9", ready.clocks.single().host)
        // The only saved clock has answered, so the rest of the sweep is dropped.
        network.searching.first { !it }
        assertFalse(lan.silent.isCompleted)
    }

    @Test
    fun aMovedClockWinsTheBluetoothRaceAsSoonAsTheSearchFindsIt() = bounded { scope ->
        val lan = Lan("10.0.1.8" to bedroomMac, "10.0.1.9" to kitchenMac)
        val network = LocalClockNetwork(lan, lan, hosts = { quiet(5) + "10.0.1.8" + "10.0.1.9" })
        val saved = savedClock(kitchen, "10.0.1.8", peripheral = "AA:BB:CC:DD:EE:01")
        val clocks = coordinator(scope, network, saved, bluetoothOn = true)
        clocks.resume()
        assertEquals(ClockLink.LocalNetwork("10.0.1.9"), clocks.state.first { it.sessionReady }.activeLink)
    }

    @Test
    fun theSweepCarriesOnUntilEverySavedClockHasAnswered() = bounded { scope ->
        val lan = Lan("10.0.1.7" to "00:00:00:00:00:01", "10.0.1.8" to bedroomMac, "10.0.1.9" to kitchenMac)
        lan.gates["10.0.1.8"] = CompletableDeferred()
        val network = LocalClockNetwork(lan, lan, hosts = { quiet(5) + "10.0.1.8" + "10.0.1.9" })
        val clocks = coordinator(scope, network, savedClock(kitchen, "10.0.1.7"), savedClock(bedroom, "10.0.1.7"))
        clocks.connect(LocalClockIdentity.peripheralIdFor(kitchen)!!)
        assertTrue(clocks.state.value.sessionReady)
        assertTrue(network.searching.value)
        lan.gates.getValue("10.0.1.8").complete(Unit)
        clocks.state.first { s -> s.clocks.any { it.id == bedroom && it.host == "10.0.1.8" } }
        network.searching.first { !it }
    }

    @Test
    fun leavingTheAppMidSweepStopsTheSearchWithoutConnecting() = bounded { scope ->
        val lan = Lan("10.0.1.8" to bedroomMac, "10.0.1.9" to kitchenMac)
        lan.gates["10.0.1.9"] = CompletableDeferred()
        val network = LocalClockNetwork(lan, lan, hosts = { quiet(5) + "10.0.1.9" })
        val clocks = coordinator(scope, network, savedClock(kitchen, "10.0.1.8"))
        clocks.resume()
        lan.probed.first { it }
        clocks.suspend()
        network.searching.first { !it }
        lan.gates.getValue("10.0.1.9").complete(Unit)
        clocks.state.first { !it.reconnecting }
        assertFalse(clocks.state.value.sessionReady)
        assertEquals("10.0.1.8", clocks.state.value.clocks.single().host)
    }

    @Test
    fun aSearchWithNoNetworkDoesNotBlockTheNextOne() = bounded { scope ->
        val lan = Lan("10.0.1.8" to bedroomMac, "10.0.1.9" to kitchenMac)
        var addresses = emptyList<String>()
        val network = LocalClockNetwork(lan, lan, hosts = { addresses }, minimumSweepIntervalMs = 0L)
        val saved = savedClock(kitchen, "10.0.1.8", peripheral = "AA:BB:CC:DD:EE:01")
        val clocks = coordinator(scope, network, saved, bluetoothOn = true)
        clocks.localWatchIntervalMs = 20L
        clocks.resume()
        network.searched.first { it }
        addresses = quiet(5) + "10.0.1.9"
        clocks.state.first { it.sessionReady }
    }

    /**
     * Real sockets: a blocked read ignores cancellation and keeps its thread, which a suspending stub
     * hides. The second saved clock is off, so the sweep carries on and keeps every one of its threads
     * busy, each silent host holding one for its 3 s read timeout.
     */
    @Test
    fun blockedProbesDoNotHoldUpTheSessionWithAClockThatAnswered() = bounded { scope ->
        val loopback = InetAddress.getByName("127.0.0.1")
        val held = CopyOnWriteArrayList<Socket>()
        val silent = ServerSocket(0, 200, loopback)
        val clock = ServerSocket(0, 50, loopback)
        fun serve(server: ServerSocket, handle: (Socket) -> Unit) =
            thread(isDaemon = true) { runCatching { while (true) handle(server.accept()) } }
        serve(silent) { held.add(it) }
        serve(clock) { socket ->
            thread(isDaemon = true) {
                runCatching {
                    socket.use {
                        val input = it.getInputStream().bufferedReader()
                        val path = input.readLine().split(' ')[1]
                        while (!input.readLine().isNullOrEmpty()) Unit
                        // Answer only once the other probes are holding their threads.
                        while (held.size < 63) Thread.sleep(5)
                        val body = reply(path, kitchenMac)
                        val head = "HTTP/1.1 200 OK\r\nContent-Length: ${body.length}\r\nConnection: close\r\n\r\n"
                        it.getOutputStream().write((head + body).toByteArray())
                    }
                }
            }
        }
        try {
            val hosts = listOf("127.0.0.1:${clock.localPort}") + List(100) { "127.0.0.1:${silent.localPort}" }
            val network = LocalClockNetwork(hosts = { hosts })
            val clocks = coordinator(scope, network, savedClock(kitchen, "127.0.0.1:1"), savedClock(bedroom, "127.0.0.1:1"))
            val started = System.nanoTime()
            clocks.connect(LocalClockIdentity.peripheralIdFor(kitchen)!!)
            assertTrue(clocks.state.value.sessionReady)
            assertTrue(network.searching.value)
            val elapsedMs = (System.nanoTime() - started) / 1_000_000
            assertTrue("session took $elapsedMs ms", elapsedMs < 2_500)
        } finally {
            silent.close()
            clock.close()
            held.forEach { it.close() }
        }
    }

    @Test
    fun pickerRowsOnlyGrowAndTheHighlightStaysPutWhileSearching() {
        fun clock(last: Int, id: String) = LocalClockCandidate("10.0.1.$last", id, "0.3.9")
        val a = clock(20, "A")
        val b = clock(3, "B")
        val saved = clock(1, "SAVED")
        val ids = setOf("SAVED")

        var choices = LocalClockChoices().finding(saved, ids)
        assertTrue(choices.shown.isEmpty())
        choices = choices.finding(a, ids)
        assertEquals("A", choices.selectedId)
        choices = choices.finding(b, ids)
        assertEquals(listOf(b, a), choices.shown)
        assertEquals("A", choices.selectedId)
        assertEquals(LocalClockChoices(listOf(b, a), "A"), choices.finished(listOf(saved, b, a), ids))

        // A repeat search that hears B first, or finds A at a new address, keeps the user's row.
        choices = choices.finding(b, ids).finding(clock(30, "A"), ids)
        assertEquals(listOf("B" to "10.0.1.3", "A" to "10.0.1.30"), choices.shown.map { it.identity to it.host })
        assertEquals("A", choices.selectedId)

        // Same end state as before when nothing is new, or the selected clock has gone.
        assertEquals(LocalClockChoices(listOf(saved), "SAVED"), LocalClockChoices().finished(listOf(saved), ids))
        assertEquals("B", choices.finished(listOf(b), ids).selectedId)
        assertNull(choices.finished(emptyList(), ids).selectedId)

        // Rotation keeps the selection but not the rows: no adding until that clock is back or has gone.
        val rotated = LocalClockChoices(selectedId = "A").finding(b, ids)
        assertEquals("A", rotated.selectedId)
        assertFalse(rotated.canAdd)
        assertTrue(rotated.finding(a, ids).canAdd)
        assertTrue(rotated.finished(listOf(b), ids).canAdd)
        assertFalse(LocalClockChoices().canAdd)
    }

    private companion object {
        fun reply(path: String, mac: String): String = when (path) {
            "/api/debug" -> """{"mac":"$mac"}"""
            "/api/status" -> """{"firmware_version":"0.3.9","wifi_connected":true,"glucose":118,"valid":true,"data_age_sec":42}"""
            "/api/config" -> """{"brightness":77,"wifi_ssid":"Home","configuration_saved":true}"""
            "/api/wifi/status" -> """{"state":"connected","ssid":"Home","trial":"idle"}"""
            "/api/ota/status" -> """{"state":"idle","request_pending":false,"request_failed":false}"""
            else -> "{}"
        }
    }
}
