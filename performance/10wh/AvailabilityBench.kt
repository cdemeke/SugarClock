package com.sugarclock.companion.core

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

private object OfflineHTTP : LocalHTTP {
    override suspend fun send(request: LocalHttpRequest): LocalHttpResponse =
        error("Unexpected network request")
}

private class BenchTransport(
    powered: Boolean = false,
) : ClockConnectionTransport {
    override val packetLimit: Int = 180
    override var operationTimeoutMs: Long = 15_000L
    override val connectedFlow = MutableStateFlow(false)
    override val poweredOnFlow = MutableStateFlow(powered)
    override val scanningFlow = MutableStateFlow(false)
    override val devicesFlow = MutableStateFlow<List<DiscoveredBleDevice>>(emptyList())
    override val stateFlow = MutableStateFlow(if (powered) "Bluetooth ready" else "Bluetooth off")
    override suspend fun connect(id: String) { throw ClockError.Disconnected }
    override suspend fun write(packet: ByteArray) { throw ClockError.Disconnected }
    override suspend fun read(): ByteArray { throw ClockError.Disconnected }
    override fun close() { connectedFlow.value = false }
}

class AvailabilityBench {
    @Test fun benchmark() = runTest {
        for (n in listOf(4, 500, 2000, 10000)) {
            val prefs = MemoryPreferencesStore()
            val saved = (1..n).map { SavedClock("%012X".format(it), "peripheral$it", "clock$it", null) }
            prefs.putString("clocks.v1", JsonCodec.encodeSortedList(saved.map { it.toMap() }))
            val http = OfflineHTTP
            val coordinator = ClockCoordinator(
                transport = BenchTransport(),
                localNetwork = LocalClockNetwork(http = http, probeHttp = http, hosts = { emptyList() }),
                preferences = prefs,
                scope = backgroundScope,
            )
            assertEquals(n, coordinator.state.value.clocks.size)
            val start = System.nanoTime()
            coordinator.refreshAvailability()
            val first = (System.nanoTime() - start) / 1e6
            val times = (1..9).map {
                val t = System.nanoTime()
                coordinator.refreshAvailability()
                (System.nanoTime() - t) / 1e6
            }
            assertEquals(n, coordinator.state.value.availability.size)
            assertTrue(coordinator.state.value.availability.values.all { it == ClockAvailability.NotFound })
            println("AVAIL n=$n first=$first median=${times.sorted()[4]} times=$times")
        }
    }
}
