package com.sugarclock.companion.core

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineExceptionHandler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.cancel
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.yield
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketException
import java.net.SocketTimeoutException
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.concurrent.thread
import kotlin.time.TimeSource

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
        val methods = CopyOnWriteArrayList<String>()

        /** Waits that ignore cancellation, like a blocked socket. */
        var stubborn = false

        /** Another clock takes over an address straight after its identity was read there. */
        val swapAfterIdentity = ConcurrentHashMap<String, String>()

        private suspend fun hold(gate: CompletableDeferred<Unit>) =
            if (stubborn) withContext(NonCancellable) { gate.await() } else gate.await()

        override suspend fun send(request: LocalHttpRequest): LocalHttpResponse {
            val host = request.url.removePrefix("http://").substringBefore('/')
            methods.add(request.method)
            val mac = macs[host]
            if (mac == null) {
                probed.value = true
                hold(silent)
                throw SocketTimeoutException()
            }
            gates[host]?.let { hold(it) }
            if (request.url.endsWith("/api/debug")) swapAfterIdentity.remove(host)?.let { macs[host] = it }
            return LocalHttpResponse(200, reply(request.url.substringAfter(host), mac).toByteArray())
        }
    }

    /** Bluetooth that never connects or, given an [identity], connects and answers as that clock. */
    private class Radio(
        powered: Boolean,
        private val identity: String? = null,
        private val gate: CompletableDeferred<Unit>? = null,
    ) : ClockConnectionTransport {
        private var id = 0
        override val packetLimit = 180
        override var operationTimeoutMs = 15_000L
        override val connectedFlow = MutableStateFlow(false)
        override val poweredOnFlow = MutableStateFlow(powered)
        override val scanningFlow = MutableStateFlow(false)
        override val devicesFlow = MutableStateFlow<List<DiscoveredBleDevice>>(emptyList())
        override val stateFlow = MutableStateFlow("")
        override suspend fun connect(id: String) {
            if (identity == null) awaitCancellation()
            gate?.await()
            connectedFlow.value = true
        }
        override suspend fun write(packet: ByteArray) { id = Frame.parse(packet).id }
        override suspend fun read(): ByteArray {
            val reply = """{"v":1,"id":$id,"state":"applied","saved":true,"device_id":"$identity",""" +
                """"capabilities":["settings.patch"],"settings":{},"status":{}}"""
            return Frame(1, id, 0, reply.length, reply.toByteArray()).toByteArray()
        }
        override fun close() { connectedFlow.value = false }
    }

    private fun quiet(count: Int) = (1..count).map { "10.0.0.$it" }

    private fun savedClock(id: String, host: String, peripheral: String = LocalClockIdentity.peripheralIdFor(id)!!) =
        """{"id":"$id","peripheral":"$peripheral","nickname":"Saved","host":"$host"}"""

    private fun coordinator(
        scope: CoroutineScope,
        network: LocalClockNetwork,
        vararg saved: String,
        bluetoothOn: Boolean = false,
        bluetoothClock: String? = null,
        bluetoothGate: CompletableDeferred<Unit>? = null,
        retryTime: TimeSource = TimeSource.Monotonic,
        store: PreferencesStore = MemoryPreferencesStore(),
        nowMs: () -> Long = { System.currentTimeMillis() },
    ) = ClockCoordinator(
        transport = Radio(bluetoothOn, bluetoothClock, bluetoothGate),
        retryTime = retryTime,
        localNetwork = network,
        preferences = store.apply { putString("clocks.v1", saved.joinToString(",", "[", "]")) },
        scope = scope,
        nowMs = nowMs,
    ).apply { localWatchIntervalMs = 60_000L }

    private class CountingStore(private val inner: PreferencesStore = MemoryPreferencesStore()) : PreferencesStore by inner {
        var saves = 0
        override fun putString(key: String, value: String) {
            if (key == "clocks.v1") saves += 1
            inner.putString(key, value)
        }
        fun hosts() = JsonCodec.decodeArrayOfObjectsOrNull(getString("clocks.v1")!!)!!.associate { it["id"] to it["host"] }
    }

    private fun bounded(block: suspend CoroutineScope.(CoroutineScope) -> Unit) = runBlocking {
        // On a phone, anything that reaches this handler is a crash.
        val crashes = CopyOnWriteArrayList<Throwable>()
        val clockScope = CoroutineScope(coroutineContext + SupervisorJob() + CoroutineExceptionHandler { _, e -> crashes.add(e) })
        try {
            withTimeout(10_000) { block(clockScope) }
            assertEquals(emptyList<Throwable>(), crashes)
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

    private val peripheral = "AA:BB:CC:DD:EE:01"
    private val host = "10.0.0.5"

    /** Discovery has its own client. Simulate the initial reset only on the session client. */
    private inner class Session(
        val mac: String = kitchenMac,
        val reset: Boolean = true,
        val onRequest: suspend (Int) -> Unit = {},
    ) : LocalHTTP {
        val paths = mutableListOf<String>()
        override suspend fun send(request: LocalHttpRequest): LocalHttpResponse {
            val path = request.url.removePrefix("http://$host")
            paths.add(path)
            if (reset && paths.size == 1) throw SocketException("reset")
            onRequest(paths.size)
            return LocalHttpResponse(200, reply(path, mac).toByteArray())
        }
    }

    @Test
    fun rediscoveryAtTheSavedAddressStartsAFreshHelloBeforeThePoll() = bounded { scope ->
        val clock = Session()
        val lan = Lan(host to kitchenMac)
        val network = LocalClockNetwork(clock, lan, hosts = { quiet(253) })
        val clocks = coordinator(scope, network, savedClock(kitchen, host, peripheral), bluetoothOn = true)
        clocks.connect(peripheral) // The regular poll is 60 s away and other addresses stay silent.
        assertTrue(clocks.state.value.canSend)
        assertEquals(ClockLink.LocalNetwork(host), clocks.state.value.activeLink)
        assertEquals(77, clocks.state.value.settings["brightness"].asIntOrNull())
        // The retry must perform every read of a direct connection, in the same order.
        val healthy = Session(reset = false)
        val direct = LocalClockNetwork(healthy, lan, hosts = { emptyList() })
        coordinator(scope, direct, savedClock(kitchen, host, peripheral), bluetoothOn = true).connect(peripheral)
        assertEquals(healthy.paths, clock.paths.drop(1))
        assertFalse(lan.silent.isCompleted)
    }

    @OptIn(ExperimentalCoroutinesApi::class)
    @Test
    fun aFailedRediscoveryGreetingKeepsThePollDeadlineWithoutStartingAnotherSweep() = runTest {
        for ((foundAt, missMs, poll) in listOf(
            Triple(500L, 300L, 4_000L),     // Quick miss leaves the original poll in place.
            Triple(500L, 4_500L, 9_000L),   // A slow miss counts as the poll.
            Triple(4_000L, 300L, 8_300L),   // Discovery during the poll must not retrigger it.
        )) {
            val start = testScheduler.currentTime
            val attempts = mutableListOf<Long>()
            val clock = Session { index ->
                attempts.add(testScheduler.currentTime - start)
                if (index == 2) delay(missMs)
                throw SocketException("reset again")
            }
            val lan = Lan(host to kitchenMac)
            val gate = CompletableDeferred<Unit>()
            lan.gates[host] = gate
            var sweeps = 0
            val network = LocalClockNetwork(
                clock, lan, hosts = {
                    sweeps++
                    listOf(host)
                },
                minimumSweepIntervalMs = if (foundAt < 4_000) 0 else 30_000,
            )
            val clocks = coordinator(
                backgroundScope, network, savedClock(kitchen, host, peripheral),
                bluetoothOn = true, retryTime = testScheduler.timeSource,
            ).apply { localWatchIntervalMs = 4_000 }
            backgroundScope.launch { clocks.connect(peripheral) }
            advanceTimeBy(foundAt)
            runCurrent()
            gate.complete(Unit)
            // The sweep uses a real IO dispatcher. Drain its result without advancing virtual time.
            while (!network.searched.value) yield()
            runCurrent()
            assertEquals(listOf(foundAt), attempts)
            advanceTimeBy(poll - foundAt)
            assertEquals(listOf(foundAt), attempts)
            assertEquals(1, sweeps)
            runCurrent()
            assertEquals(listOf(foundAt, poll), attempts.take(2))
            assertFalse(clocks.state.value.canSend)
            clocks.suspend()
            runCurrent()
        }
    }

    @Test
    fun aSwapAfterRediscoveryCannotLoadSettingsFromTheOtherClock() = bounded { scope ->
        val clock = Session(mac = bedroomMac)
        val network = LocalClockNetwork(clock, Lan(host to kitchenMac), hosts = { listOf(host) })
        val clocks = coordinator(scope, network, savedClock(kitchen, host, peripheral), bluetoothOn = true)
        launch { clocks.connect(peripheral) }
        while (clock.paths.size < 2) yield()
        assertEquals(listOf("/api/debug", "/api/debug"), clock.paths)
        assertFalse(clocks.state.value.canSend)
        assertEquals(kitchen, clocks.state.value.selected?.id)
        clocks.suspend()
        clocks.state.first { !it.reconnecting }
    }

    @OptIn(ExperimentalCoroutinesApi::class)
    @Test
    fun unrelatedOrStaleResultsDoNotWakeTheCurrentAttempt() = runTest {
        for (answer in listOf(null, bedroomMac, kitchenMac)) {
            val gate = CompletableDeferred<Unit>()
            val lan = Lan()
            if (answer == null) lan.silent.complete(Unit) else lan.macs[host] = answer
            lan.gates[host] = gate
            val clock = Session { throw SocketException("still offline") }
            val network = LocalClockNetwork(clock, lan, hosts = { listOf(host) })
            val clocks = coordinator(
                backgroundScope, network, savedClock(kitchen, host, peripheral),
                bluetoothOn = true, retryTime = testScheduler.timeSource,
            )
            backgroundScope.launch { clocks.connect(peripheral) }
            runCurrent()
            // Even a matching answer belongs to the search that started it, before Retry.
            if (answer == kitchenMac) {
                backgroundScope.launch { clocks.retrySelected() }
                runCurrent()
            }
            val expected = if (answer == kitchenMac) 2 else 1
            assertEquals(expected, clock.paths.size)
            gate.complete(Unit)
            while (!network.searched.value) yield()
            advanceTimeBy(59_999)
            assertEquals(expected, clock.paths.size)
            assertFalse(clocks.state.value.canSend)
            clocks.suspend()
            runCurrent()
        }
    }

    @Test
    fun bluetoothOrSuspendCanFinishWhileTheEarlyHelloIsBlocked() {
        for (bluetoothWins in listOf(false, true)) bounded { scope ->
            val started = CompletableDeferred<Unit>()
            val release = CompletableDeferred<Unit>()
            val clock = Session { index ->
                if (index == 2) {
                    started.complete(Unit)
                    withContext(NonCancellable) { release.await() }
                } else throw SocketTimeoutException()
            }
            val network = LocalClockNetwork(clock, Lan(host to kitchenMac), hosts = { listOf(host) })
            val clocks = coordinator(
                scope, network, savedClock(kitchen, host, peripheral),
                bluetoothOn = true, bluetoothClock = kitchen.takeIf { bluetoothWins }, bluetoothGate = started,
            )
            val connection = launch { clocks.connect(peripheral) }
            try {
                started.await()
                if (!bluetoothWins) clocks.suspend()
                connection.join()
                assertEquals(bluetoothWins, clocks.state.value.canSend)
                assertEquals(2, clock.paths.size)
            } finally {
                release.complete(Unit)
            }
            yield()
            assertEquals(if (bluetoothWins) ClockLink.Bluetooth else null, clocks.state.value.activeLink)
            assertEquals(bluetoothWins, clocks.state.value.canSend)
        }
    }

    private enum class AfterBluetooth { STAY, SUSPEND, MOVE, MOVE_DURING_CHECK, WRONG_CLOCK }

    @OptIn(ExperimentalCoroutinesApi::class)
    @Test
    fun bluetoothWinnerChecksWiFiOnceAfterTheCancelledGreetingDrains() = runTest {
        for (action in AfterBluetooth.entries) {
            val started = CompletableDeferred<Unit>()
            val release = CompletableDeferred<Unit>()
            val finishCheck = CompletableDeferred<Unit>()
            val clock = Session(mac = if (action == AfterBluetooth.WRONG_CLOCK) bedroomMac else kitchenMac) { index ->
                if (index == 2) {
                    started.complete(Unit)
                    withContext(NonCancellable) { release.await() }
                }
                if (index == 3 && action == AfterBluetooth.MOVE_DURING_CHECK) finishCheck.await()
            }
            val network = LocalClockNetwork(clock, Lan(host to kitchenMac), hosts = { listOf(host) })
            val clocks = coordinator(
                backgroundScope, network, savedClock(kitchen, host, peripheral),
                bluetoothOn = true, bluetoothClock = kitchen, bluetoothGate = started,
            )
            fun moveClock() = clocks.rememberLocalHosts(listOf(LocalClockCandidate("10.0.0.8", kitchen, "0.3.9")))
            try {
                backgroundScope.launch { clocks.connect(peripheral) }
                while (!network.searched.value) yield()
                runCurrent()
                assertEquals(ClockLink.Bluetooth, clocks.state.value.activeLink)
                assertTrue(clocks.state.value.canSend)
                assertEquals(2, clock.paths.size)

                if (action == AfterBluetooth.SUSPEND) clocks.suspend()
                if (action == AfterBluetooth.MOVE) moveClock()
                release.complete(Unit)
                runCurrent()
                if (action == AfterBluetooth.MOVE_DURING_CHECK) {
                    assertEquals(3, clock.paths.size)
                    moveClock()
                    finishCheck.complete(Unit)
                    runCurrent()
                }

                when (action) {
                    AfterBluetooth.STAY -> {
                        assertEquals(ClockLink.LocalNetwork(host), clocks.state.value.activeLink)
                        assertTrue(clocks.state.value.canSend)
                        // One fresh reachability check and the normal verified reconnect.
                        val reference = Session(reset = false)
                        val direct = LocalClockNetwork(reference, hosts = { emptyList() })
                        direct.connect(host, expecting = kitchen)
                        coordinator(backgroundScope, direct, savedClock(kitchen, host, peripheral)).connect(peripheral)
                        assertEquals(reference.paths, clock.paths.drop(2))
                    }
                    AfterBluetooth.SUSPEND -> {
                        assertNull(clocks.state.value.activeLink)
                        assertEquals(2, clock.paths.size)
                    }
                    else -> {
                        assertEquals(ClockLink.Bluetooth, clocks.state.value.activeLink)
                        assertTrue(clocks.state.value.canSend)
                        if (action == AfterBluetooth.MOVE) assertEquals(2, clock.paths.size)
                        if (action == AfterBluetooth.WRONG_CLOCK) assertEquals(3, clock.paths.size)
                    }
                }
            } finally {
                release.complete(Unit)
                finishCheck.complete(Unit)
                clocks.suspend()
                runCurrent()
            }
        }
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
    fun openingAMovedClockWhileMyClocksIsStillSearchingFindsIt() = bounded { scope ->
        // Two saved clocks, one switched off. Leaving My Clocks ends the search that screen started.
        val other = "00:00:00:00:00:01"
        val lan = Lan("10.0.1.7" to other, "10.0.1.8" to other, "10.0.1.9" to kitchenMac)
        val network = LocalClockNetwork(lan, lan, hosts = { quiet(5) + "10.0.1.9" })
        val clocks = coordinator(scope, network, savedClock(kitchen, "10.0.1.7"), savedClock(bedroom, "10.0.1.8"))
        clocks.resume()
        val myClocks = launch { clocks.refreshAvailability() }
        network.searching.first { it }
        myClocks.cancelAndJoin()
        clocks.connect(LocalClockIdentity.peripheralIdFor(kitchen)!!)
        assertEquals(ClockLink.LocalNetwork("10.0.1.9"), clocks.state.value.activeLink)
        // Only a search that was cut short may be repeated at once.
        network.searching.first { it }
        assertFalse(network.shouldSweep())
    }

    /** My Clocks starts a search at 0, [newer] starts another at [at], then My Clocks is left. */
    private fun leavingMyClocksDuringANewerSearch(
        at: Long,
        newerFinishes: Boolean,
        newer: suspend (ClockCoordinator, LocalClockNetwork) -> Unit = { _, network -> network.discover() },
    ) = bounded { scope ->
        var now = 0L
        var sweeps = 0
        val lan = Lan("10.0.1.8" to "00:00:00:00:00:01")
        val network = LocalClockNetwork(
            lan, lan, hosts = { if (++sweeps == 2 && newerFinishes) emptyList() else quiet(5) }, nowMs = { now },
        )
        val clocks = coordinator(scope, network, savedClock(kitchen, "10.0.1.8"), savedClock(bedroom, "10.0.1.8"), nowMs = { now })
        clocks.resume()
        val myClocks = launch { clocks.refreshAvailability() }
        network.searching.first { it }
        now = at
        val second = launch { newer(clocks, network) }
        while (sweeps < 2) yield()
        if (newerFinishes) second.join()
        myClocks.cancelAndJoin()
        assertEquals(!newerFinishes, second.isActive)
        now = at + 29_999
        assertFalse(network.shouldSweep())
        now = at + 30_000
        assertTrue(network.shouldSweep())
        second.cancel()
    }

    @Test
    fun leavingMyClocksKeepsTheCooldownOfANewerFinishedSearch() =
        leavingMyClocksDuringANewerSearch(at = 10_000, newerFinishes = true)

    @Test
    fun leavingMyClocksKeepsTheCooldownOfANewerSearchStillRunning() =
        leavingMyClocksDuringANewerSearch(at = 10_000, newerFinishes = false)

    @Test
    fun aNewerSearchStartedAtTheSameTimeStillKeepsItsCooldown() {
        for (finishes in listOf(true, false)) leavingMyClocksDuringANewerSearch(at = 0, newerFinishes = finishes)
    }

    @Test
    fun leavingMyClocksKeepsTheCooldownOfANewerMyClocksSearch() =
        leavingMyClocksDuringANewerSearch(at = 120_000, newerFinishes = false) { clocks, _ -> clocks.refreshAvailability() }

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

    @Test
    fun anUnreadableNetworkIsRetriedInsteadOfCrashing() = bounded { scope ->
        val lan = Lan("10.0.1.8" to bedroomMac)
        val network = LocalClockNetwork(lan, lan, hosts = { throw SocketException("interface went away") })
        val clocks = coordinator(scope, network, savedClock(kitchen, "10.0.1.8"))
        clocks.resume()
        clocks.state.first { it.connectionState.startsWith("Waiting for clock") }
        assertFalse(network.searching.value)
    }

    @Test
    fun anAnswerThatArrivesAfterTheSearchWasDroppedChangesNothing() = bounded { scope ->
        val lan = Lan("10.0.1.8" to bedroomMac, "10.0.1.9" to kitchenMac)
        lan.stubborn = true
        lan.gates["10.0.1.9"] = CompletableDeferred()
        val network = LocalClockNetwork(lan, lan, hosts = { quiet(5) + "10.0.1.9" })
        val clocks = coordinator(scope, network, savedClock(kitchen, "10.0.1.8"))
        val heard = CopyOnWriteArrayList<String>()
        val picker = launch { network.discover { heard.add(it.host) } }
        clocks.resume()
        lan.probed.first { it }
        picker.cancel()
        clocks.suspend()
        // The probes are still blocked, and the clock now answers one of them.
        assertTrue(network.searching.value)
        lan.gates.getValue("10.0.1.9").complete(Unit)
        lan.silent.complete(Unit)
        network.searching.first { !it }
        clocks.state.first { !it.reconnecting }
        assertTrue(heard.isEmpty())
        assertTrue(network.candidates.value.isEmpty())
        assertEquals("10.0.1.8", clocks.state.value.clocks.single().host)
        assertFalse(clocks.state.value.sessionReady)
    }

    @Test
    fun switchingOrRemovingAClockMidSearchKeepsTheNewSession() {
        for (remove in listOf(false, true)) bounded { scope ->
            val lan = Lan("10.0.1.7" to "00:00:00:00:00:01", "10.0.1.8" to bedroomMac, "10.0.1.9" to kitchenMac)
            lan.gates["10.0.1.9"] = CompletableDeferred()
            val network = LocalClockNetwork(lan, lan, hosts = { quiet(5) + "10.0.1.9" })
            val lost = "AA:BB:CC:DD:EE:01"
            val clocks = coordinator(
                scope, network, savedClock(kitchen, "10.0.1.7", lost), savedClock(bedroom, "10.0.1.8"), bluetoothOn = true,
            )
            launch { clocks.connect(lost) }
            lan.probed.first { it }
            clocks.connect(LocalClockIdentity.peripheralIdFor(bedroom)!!)
            assertEquals(bedroom, clocks.state.first { it.sessionReady }.selected?.id)
            if (remove) clocks.remove(clocks.state.value.clocks.first { it.id == kitchen })
            lan.gates.getValue("10.0.1.9").complete(Unit)
            lan.silent.complete(Unit)
            network.searching.first { !it }
            val end = clocks.state.value
            assertTrue(end.sessionReady)
            assertEquals(bedroom, end.selected?.id)
            assertEquals(ClockLink.LocalNetwork("10.0.1.8"), end.activeLink)
            // A clock that was only switched away from still gets its verified address. A removed one stays gone.
            assertEquals(if (remove) null else "10.0.1.9", end.clocks.firstOrNull { it.id == kitchen }?.host)
        }
    }

    @Test
    fun aCancelledWaiterStopsOnlyItsOwnSearch() = bounded { scope ->
        val lan = Lan("10.0.1.7" to "00:00:00:00:00:01", "10.0.1.9" to bedroomMac)
        lan.stubborn = true
        lan.gates["10.0.1.9"] = CompletableDeferred()
        var now = 0L
        val network = LocalClockNetwork(lan, lan, hosts = { quiet(5) + "10.0.1.9" }, nowMs = { now })
        val overBluetooth = "AA:BB:CC:DD:EE:01"
        val clocks = coordinator(
            scope, network, savedClock(kitchen, "10.0.1.7", overBluetooth), savedClock(bedroom, "10.0.1.7"),
            bluetoothOn = true, bluetoothClock = kitchen,
        )
        clocks.connect(overBluetooth)
        assertEquals(ClockLink.Bluetooth, clocks.state.value.activeLink)
        now += 60_000
        launch { clocks.connect(LocalClockIdentity.peripheralIdFor(bedroom)!!) }
        clocks.state.first { it.connectionState.startsWith("Looking for your clock") }
        // The upgrade's search replaces the reconnect's, whose blocked probes are still draining when it is cancelled.
        val upgrade = launch { clocks.tryUpgradeToLocalWiFi() }
        yield()
        launch { clocks.retrySelected() }
        yield()
        lan.gates.getValue("10.0.1.9").complete(Unit)
        val found = clocks.state.first { s -> s.sessionReady && s.selected?.id == bedroom }
        assertEquals(ClockLink.LocalNetwork("10.0.1.9"), found.activeLink)
        lan.silent.complete(Unit)
        upgrade.join()
        network.searching.first { !it }
    }

    @Test
    fun overlappingSearchesAllFinishWithTheirOwnResults() = bounded { scope ->
        val lan = Lan("10.0.1.7" to "00:00:00:00:00:01", "10.0.1.8" to bedroomMac, "10.0.1.9" to kitchenMac)
        listOf("10.0.1.8", "10.0.1.9").forEach { lan.gates[it] = CompletableDeferred() }
        val network = LocalClockNetwork(
            lan, lan, hosts = { quiet(70) + "10.0.1.8" + "10.0.1.9" }, minimumSweepIntervalMs = 0L,
        )
        val overBluetooth = "AA:BB:CC:DD:EE:01"
        val clocks = coordinator(
            scope, network, savedClock(kitchen, "10.0.1.7", overBluetooth), savedClock(bedroom, "10.0.1.7"),
            bluetoothOn = true, bluetoothClock = kitchen,
        )
        val availability = launch { clocks.refreshAvailability() }
        lan.probed.first { it }
        val picker = async { network.discover() }
        clocks.connect(overBluetooth)
        assertEquals(ClockLink.Bluetooth, clocks.state.value.activeLink)
        val upgrades = List(2) { launch { clocks.tryUpgradeToLocalWiFi() } }
        yield()
        assertTrue(network.searching.value)
        lan.silent.complete(Unit)
        lan.gates.values.forEach { it.complete(Unit) }

        assertEquals(listOf(bedroom, kitchen), picker.await().map { it.identity })
        upgrades.forEach { it.join() }
        availability.join()
        assertEquals(ClockAvailability.OnWiFi("10.0.1.8"), clocks.state.value.availability[bedroom])
        val end = clocks.state.first { it.sessionReady && it.activeLink == ClockLink.LocalNetwork("10.0.1.9") }
        assertEquals(kitchen, end.selected?.id)
        network.searching.first { !it }
    }

    @Test
    fun aClockThatSwapsAddressRightAfterItsProbeIsRefused() = bounded { scope ->
        val lan = Lan("10.0.1.8" to bedroomMac, "10.0.1.9" to kitchenMac)
        lan.swapAfterIdentity["10.0.1.9"] = bedroomMac
        val network = LocalClockNetwork(lan, lan, hosts = { listOf("10.0.1.8", "10.0.1.9") })
        val clocks = coordinator(scope, network, savedClock(kitchen, "10.0.1.8"))
        clocks.resume()
        val end = clocks.state.first { it.sessionReady || it.connectionState.startsWith("Waiting for clock") }
        assertFalse(end.sessionReady)
        assertEquals(bedroomMac, lan.macs["10.0.1.9"])
        assertEquals(setOf("GET"), lan.methods.toSet())
    }

    @Test
    fun twoAddressesReportingOneIdentityStillOpenOneVerifiedSession() = bounded { scope ->
        val both = listOf("10.0.1.9", "10.0.1.10")
        val lan = Lan("10.0.1.8" to bedroomMac, both[0] to kitchenMac, both[1] to kitchenMac)
        val network = LocalClockNetwork(lan, lan, hosts = { both })
        assertEquals(both, network.discover().map { it.host })
        val again = LocalClockNetwork(lan, lan, hosts = { both })
        val clocks = coordinator(scope, again, savedClock(kitchen, "10.0.1.8"))
        clocks.resume()
        val end = clocks.state.first { it.sessionReady }
        assertEquals(kitchen, end.selected?.id)
        assertTrue(end.activeLink?.host in both)
        assertEquals(1, end.clocks.size)
    }

    @Test
    fun aSearchThatMovesManyClocksShowsThemAtOnceButSavesThemTogether() = bounded { scope ->
        val ids = (1..40).map { "%012X".format(it) }
        fun mac(id: String) = id.chunked(2).reversed().joinToString(":")
        val lan = Lan("10.0.1.8" to bedroomMac, *ids.mapIndexed { i, id -> "10.0.2.${i + 1}" to mac(id) }.toTypedArray())
        // The last clock and a dead address hold the search open after the wanted one has connected.
        lan.gates["10.0.2.40"] = CompletableDeferred()
        val network = LocalClockNetwork(lan, lan, hosts = { quiet(1) + (1..40).map { "10.0.2.$it" } })
        val store = CountingStore()
        val clocks = coordinator(
            scope, network, *ids.map { savedClock(it, "10.0.1.8") }.toTypedArray(), store = store,
        )
        store.saves = 0
        clocks.connect(LocalClockIdentity.peripheralIdFor(ids[20])!!)
        assertTrue(clocks.state.value.sessionReady)
        assertEquals("10.0.2.21", store.hosts()[ids[20]])
        clocks.state.first { s -> s.clocks.count { it.host!!.startsWith("10.0.2.") } == 39 }
        assertTrue(network.searching.value)

        lan.gates.getValue("10.0.2.40").complete(Unit)
        clocks.state.first { s -> s.clocks.all { it.host!!.startsWith("10.0.2.") } }
        // Every clock has answered, so all of them are stored without waiting for the dead address.
        assertEquals(clocks.state.value.clocks.associate { it.id to it.host }, store.hosts())
        assertTrue("saved ${store.saves} times", store.saves <= 3)
        network.searching.first { !it }
    }

    @Test
    fun leavingMidSearchSavesWhatWasFoundAndALateAnswerCannotUndoANewerAddress() = bounded { scope ->
        val lan = Lan("10.0.1.7" to "00:00:00:00:00:01", "10.0.1.8" to bedroomMac, "10.0.1.9" to kitchenMac)
        lan.stubborn = true
        lan.gates["10.0.1.9"] = CompletableDeferred()
        val network = LocalClockNetwork(lan, lan, hosts = { quiet(1) + "10.0.1.8" + "10.0.1.9" })
        val store = CountingStore()
        val clocks = coordinator(
            scope, network, savedClock(kitchen, "10.0.1.7"), savedClock(bedroom, "10.0.1.7"), store = store,
        )
        launch { clocks.connect(LocalClockIdentity.peripheralIdFor(kitchen)!!) }
        clocks.state.first { s -> s.clocks.any { it.id == bedroom && it.host == "10.0.1.8" } }
        assertEquals("10.0.1.7", store.hosts()[bedroom])
        clocks.suspend()
        // Stored before the app can be stopped, though the cancelled probes are still blocked.
        assertTrue(network.searching.value)
        assertEquals("10.0.1.8", store.hosts()[bedroom])

        clocks.rememberLocalHosts(listOf(LocalClockCandidate("10.0.1.30", bedroom, "0.3.9")))
        lan.gates.getValue("10.0.1.9").complete(Unit)
        lan.silent.complete(Unit)
        network.searching.first { !it }
        yield()
        assertEquals(mapOf<Any?, Any?>(kitchen to "10.0.1.7", bedroom to "10.0.1.30"), store.hosts())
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
