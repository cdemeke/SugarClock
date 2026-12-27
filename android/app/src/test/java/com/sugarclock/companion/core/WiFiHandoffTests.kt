package com.sugarclock.companion.core

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.withContext
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.URI
import java.util.concurrent.CopyOnWriteArrayList

private class TrialRadio : ClockConnectionTransport {
    override val packetLimit = Frame.MAX_PACKET
    override var operationTimeoutMs = 15_000L
    override val connectedFlow = MutableStateFlow(false)
    override val poweredOnFlow = MutableStateFlow(true)
    override val scanningFlow = MutableStateFlow(false)
    override val devicesFlow = MutableStateFlow<List<DiscoveredBleDevice>>(emptyList())
    override val stateFlow = MutableStateFlow("Bluetooth ready")
    override suspend fun connect(id: String) { connectedFlow.value = true }
    override fun close() { connectedFlow.value = false }

    var ssid = ""
    var saved = true
    var status = mapOf<String, Any?>("trial" to "idle")
    var reply = "queued"
    var success = mapOf<String, Any?>(
        "trial" to "connected", "wifi" to "CONNECTED", "network_saved" to true,
        "trial_detail" to "Connected. IP 192.168.1.250",
    )
    private val replies = ArrayDeque<ByteArray>()
    override suspend fun read() = replies.removeFirst()

    override suspend fun write(packet: ByteArray) {
        val frame = Frame.parse(packet)
        if (frame.flags == 2) return
        val request = JsonCodec.decodeObject(frame.payload.decodeToString())
        val body = mutableMapOf<String, Any?>("v" to 1, "id" to frame.id, "state" to "applied")
        when (request["op"]) {
            "hello" -> body.putAll(mapOf(
                "device_id" to "060504030201", "capabilities" to listOf("settings.patch", "wifi.trial"),
            ))
            "wifi.trial" -> {
                body["state"] = reply
                ssid = request["patch"].asStringMapOrNull()!!["wifi_ssid"] as String
                status = success
            }
            "settings.get" -> {
                body["settings"] = mapOf("wifi_ssid" to ssid)
                body["saved"] = saved
            }
            "status.get" -> body["status"] = status
            else -> error("Unexpected operation")
        }
        Frame.split(JsonCodec.encodeSorted(body).encodeToByteArray(), frame.id, packetLimit)
            .forEach { replies.add(it.copy(flags = 1).toByteArray()) }
    }
}

private const val hint = "192.168.1.250"
private const val alternate = "192.168.1.5"
private const val mac = "01:02:03:04:05:06"

private class HandoffFixture(scope: TestScope) : LocalHTTP {
    val radio = TrialRadio()
    var addresses = listOf(alternate, hint)
    val network = LocalClockNetwork(this, this, hosts = { addresses })
    val clock = ClockCoordinator(radio, network, scope = scope.backgroundScope)
    val requests = CopyOnWriteArrayList<LocalHttpRequest>()
    var target = hint
    var duplicate: String? = null
    var beforeRead: suspend (URI) -> Unit = {}

    override suspend fun send(request: LocalHttpRequest): LocalHttpResponse {
        requests.add(request)
        val uri = URI(request.url)
        beforeRead(uri)
        val data = when (uri.path) {
            "/api/debug" -> if (uri.host == target || uri.host == duplicate) """{"mac":"$mac"}""" else """{"mac":"10:20:30:40:50:60"}"""
            "/api/status" -> """{"hardware":"ulanzi-tc001","firmware_version":"0.3.6"}"""
            "/api/config" -> """{"wifi_ssid":"Cafe","configuration_saved":true,"brightness":77}"""
            else -> "{}"
        }
        return LocalHttpResponse(200, data.encodeToByteArray())
    }

    suspend fun join(): ClockCoordinator.WiFiTrial {
        if (!clock.state.value.sessionReady) clock.connect("ble")
        return checkNotNull(clock.startWiFiTrial(mapOf("wifi_ssid" to "Cafe")))
    }

    suspend fun awaitReady() {
        val end = clock.state.first { it.canSend && it.activeLink?.host == target }
        assertEquals(target, end.selected?.host)
        assertEquals(77, end.settings["brightness"].asIntOrNull())
        assertTrue(end.fields.any { it["key"] == "brightness" })
        assertTrue(requests.all { it.method == "GET" })
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class WiFiHandoffTests {
    @Test fun earlyAndLateAddressesUseOnlyPinnedHelloBeforeReconnect() = runTest {
        for (host in listOf(alternate, hint)) {
            val f = HandoffFixture(this)
            f.addresses = (2..254).map { "192.168.1.$it" }
            f.target = host
            f.radio.success += "trial_detail" to "Connected. IP $host"
            if (host == alternate) f.radio.reply = "applied"
            assertTrue(f.clock.tryUpgradeToLocalWiFi(f.join()))
            assertEquals(listOf("/api/debug", "/api/status", "/api/debug"), f.requests.map { URI(it.url).path })
            f.awaitReady()
            assertTrue(f.requests.all { URI(it.url).host == host })
            assertFalse(f.network.searched.value)
            assertTrue(f.network.shouldSweep())
        }
    }

    @Test fun onlyExactFirmwareDetailAndCanonicalDiscoveryAddressQualify() {
        val invalid = listOf("192.168.1.05", "192.168.1.256", "192.168.1.+5", "192.168.1.５",
            "$hint:80", "$hint/", "$hint@other", "$hint\n", "$hint\u0000", "clock.local")
        val net = LocalClockNetwork(hosts = { invalid + hint })
        assertEquals(hint, net.trialHost("Connected. IP $hint"))
        for (address in invalid + alternate) assertNull(net.trialHost("Connected. IP $address"))
        assertNull(net.trialHost("connected. IP $hint"))
        assertNull(net.trialHost(hint))
        assertNull(LocalClockIdentity.identityFromMAC("+1:02:03:04:05:06"))
        assertNull(LocalClockIdentity.identityFromMAC("０1:02:03:04:05:06"))
    }

    @Test fun ambiguousOrUnsavedSuccessUsesDiscovery() = runTest {
        for (change in listOf(
            "trial" to "idle", "wifi" to "connecting", "network_saved" to 1, "network_saved" to false,
            "trial_detail" to null, "trial_detail" to "Connected. IP 10.0.0.1", "trial_detail" to "Connected. IP $hint@bad",
            "stale" to true, "saved" to false, "configuration_saved" to false,
        )) {
            val f = HandoffFixture(this)
            when (change.first) {
                "stale" -> f.radio.status = f.radio.success
                "saved" -> f.radio.saved = false
                else -> f.radio.success += change
            }
            assertTrue(f.clock.tryUpgradeToLocalWiFi(f.join()))
            f.awaitReady()
            assertTrue(f.network.searched.value)
            assertTrue(f.requests.all { URI(it.url).host in f.addresses })
            assertTrue(f.requests.first().url.endsWith("/api/status"))
        }
    }

    @Test fun failedOrReplacedAttemptCannotReuseSuccess() = runTest {
        val f = HandoffFixture(this)
        val old = f.join()
        val next = f.join()
        assertFalse(f.clock.tryUpgradeToLocalWiFi(old))
        f.radio.reply = "failed"
        assertNull(f.clock.startWiFiTrial(mapOf("wifi_ssid" to "Cafe")))
        assertFalse(f.clock.tryUpgradeToLocalWiFi(next))
        assertTrue(f.requests.isEmpty())
    }

    @Test fun reassignmentBeforeOrDuringHelloCannotReceiveSettingsOrBecomeSaved() = runTest {
        for (swap in listOf(false, true)) {
            val f = HandoffFixture(this)
            if (!swap) f.target = alternate
            f.beforeRead = { if (it.path == "/api/status" && it.host == hint) f.target = alternate }
            f.clock.tryUpgradeToLocalWiFi(f.join())
            f.awaitReady()
            assertFalse(f.network.searched.value)
            assertEquals(alternate, f.clock.state.value.clocks.single().host)
            assertFalse(f.requests.any { it.url == "http://$hint/api/config" })
        }
    }

    @Test fun silentOrDroppedHelloRetriesTheAddressPrivately() = runTest {
        for (silent in listOf(true, false)) {
            val f = HandoffFixture(this)
            f.beforeRead = {
                if (f.requests.size == 1) {
                    if (silent) delay(10_000)
                    throw ClockError.Disconnected
                }
            }
            val start = testScheduler.currentTime
            f.clock.tryUpgradeToLocalWiFi(f.join())
            f.awaitReady()
            assertFalse(f.network.searched.value)
            assertTrue(testScheduler.currentTime - start <= 400)
        }
    }

    @Test fun earlyRetryStopsQueuedProbesWithoutReplacingMyClocks() = runTest {
        val f = HandoffFixture(this)
        f.addresses = listOf(hint)
        val previous = f.network.discover()
        f.requests.clear()
        f.addresses = (2..254).map { "192.168.1.$it" }
        f.target = alternate
        f.radio.success += "trial_detail" to "Connected. IP $alternate"
        val firstWave = CompletableDeferred<Unit>()
        f.beforeRead = {
            if (f.requests.size == 1) throw ClockError.Disconnected
            if (f.requests.size >= 65) firstWave.complete(Unit) // dropped hint plus 64 probes
            if (it.host != alternate) awaitCancellation()
            firstWave.await()
        }

        assertTrue(f.clock.tryUpgradeToLocalWiFi(f.join()))
        assertEquals(64, f.requests.drop(1).map { URI(it.url).host }.distinct().size)
        assertEquals(previous, f.network.candidates.value)
        assertFalse(f.network.searching.value)
        f.awaitReady()
    }

    @Test fun slowPinnedHelloCanFinishAfterTheHintDeadline() = runTest {
        val f = HandoffFixture(this)
        f.addresses = listOf(hint)
        f.beforeRead = { if (f.requests.last().timeoutMs == 2_500) delay(150) }
        assertTrue(f.clock.tryUpgradeToLocalWiFi(f.join()))
        assertEquals(400L + 3 * 150L, testScheduler.currentTime)
        assertTrue(f.network.shouldSweep())
        f.awaitReady()
    }

    @Test fun firstReverifiedDuplicateWinsEvenIfTheLowerAddressAnsweredFirst() = runTest {
        for (reassigned in listOf(false, true)) {
            val f = HandoffFixture(this)
            f.duplicate = alternate
            val rechecking = CompletableDeferred<Unit>()
            f.beforeRead = { uri ->
                if (f.requests.size == 1) throw ClockError.Disconnected
                if (uri.host == hint) rechecking.await()
                if (uri.host == alternate && uri.path == "/api/debug" &&
                    f.requests.count { it.url == "http://$alternate/api/debug" } == 2
                ) {
                    rechecking.complete(Unit)
                    if (reassigned) f.duplicate = null else awaitCancellation()
                }
            }
            assertTrue(f.clock.tryUpgradeToLocalWiFi(f.join()))
            f.awaitReady()
            assertEquals(hint, f.clock.state.value.clocks.single().host)
            assertFalse(f.requests.any { it.url == "http://$alternate/api/config" })
        }
    }

    @Test fun unreachableHintAndHostileNamesCannotSetARoute() = runTest {
        val f = HandoffFixture(this)
        val name = "Connected. IP 10.0.0.1"
        f.radio.success += "device_name" to name
        f.beforeRead = { if (it.host == hint) throw ClockError.Timeout }
        f.clock.connect("ble")
        val trial = checkNotNull(f.clock.startWiFiTrial(mapOf("wifi_ssid" to name)))
        assertTrue(f.clock.tryUpgradeToLocalWiFi(trial))
        assertFalse(f.network.searched.value)
        assertEquals(f.addresses.toSet(), f.requests.drop(1).map { URI(it.url).host }.toSet())
        assertTrue(f.requests.all { it.method == "GET" && URI(it.url).host in f.addresses })
        assertTrue(f.clock.state.value.canSend)
        assertEquals(ClockLink.Bluetooth, f.clock.state.value.activeLink)
        assertNull(f.clock.state.value.selected?.host)
    }

    @Test fun blockedSocketCannotDelayDiscoveryOrPublishAfterTimeout() = runTest {
        val f = HandoffFixture(this)
        val release = CompletableDeferred<Unit>()
        val probing = CompletableDeferred<Unit>()
        f.beforeRead = {
            if (f.requests.size == 3) withContext(NonCancellable) { release.await() }
            if (f.requests.size > 3) probing.complete(Unit)
        }
        val upgrade = async { f.clock.tryUpgradeToLocalWiFi(f.join()) }
        testScheduler.advanceTimeBy(401)
        probing.await()
        release.complete(Unit)
        assertTrue(upgrade.await())
        f.awaitReady()
        assertEquals(1, f.requests.count { it.url.endsWith("/api/wifi/status") })
    }

    @Test fun subnetChangeDuringHelloForcesFreshDiscovery() = runTest {
        val f = HandoffFixture(this)
        f.beforeRead = { if (f.requests.size == 3) f.addresses = listOf(alternate) }
        f.clock.tryUpgradeToLocalWiFi(f.join())
        assertEquals(listOf(alternate, alternate), f.requests.drop(3).map { URI(it.url).host })
        assertFalse(f.network.searched.value)
        assertNull(f.clock.state.value.selected?.host)
        assertEquals(ClockLink.Bluetooth, f.clock.state.value.activeLink)
    }

    @Test fun inFlightVerificationCannotOutliveItsTrialSessionOrOnboarding() = runTest {
        for (fallback in listOf(false, true)) checkOwnership(fallback)
    }

    private suspend fun TestScope.checkOwnership(fallback: Boolean) {
        for (event in listOf("cancel", "disconnect", "dropped", "another trial", "SSID")) {
            val f = HandoffFixture(this)
            val trial = f.join()
            val release = CompletableDeferred<Unit>()
            f.addresses = listOf(hint)
            val verifying = CompletableDeferred<Unit>()
            f.beforeRead = {
                if (fallback && f.requests.size == 1) throw ClockError.Disconnected
                if (f.requests.size == (if (fallback) 6 else 3)) {
                    verifying.complete(Unit)
                    release.await()
                }
            }
            val upgrade = async { f.clock.tryUpgradeToLocalWiFi(trial) }
            verifying.await()
            when (event) {
                "cancel" -> upgrade.cancelAndJoin()
                "disconnect" -> f.clock.disconnect()
                "dropped" -> {
                    f.radio.poweredOnFlow.value = false
                    f.radio.close()
                    assertFalse(f.clock.isCurrentTrial(trial))
                    f.clock.suspend()
                }
                "another trial" -> f.join()
                "SSID" -> {
                    f.radio.ssid = "Cafe "
                    f.clock.refresh()
                }
            }
            release.complete(Unit)
            if (!upgrade.isCancelled) assertFalse(event, upgrade.await())
            assertNull(event, f.clock.state.value.clocks.single().host)
            assertTrue(f.requests.all { it.method == "GET" && !it.url.endsWith("/api/config") })
        }
    }
}
