package com.sugarclock.companion.core

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.EOFException
import java.io.IOException
import java.net.SocketException

private class StubLocalHTTP(
    private val handler: suspend (LocalHttpRequest) -> LocalHttpResponse,
) : LocalHTTP {
    val requests = ArrayList<LocalHttpRequest>()
    override suspend fun send(request: LocalHttpRequest): LocalHttpResponse {
        requests.add(request)
        return handler(request)
    }
}

private class StubConnectionTransport(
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

@OptIn(ExperimentalCoroutinesApi::class)
class LocalNetworkAndCoordinatorTests {
    @Test
    fun identityNormalizationAndSubnetOrdering() {
        assertEquals("88572117790C", LocalClockIdentity.identityFromMAC("0c:79:17:21:57:88"))
        assertNull(LocalClockIdentity.identityFromMAC("invalid"))
        assertEquals("SugarClock-885721", LocalClockIdentity.nameFor("88572117790C"))
        val pid = LocalClockIdentity.peripheralIdFor("88572117790C")!!
        assertTrue(LocalClockIdentity.isLocalOnly(pid))
        assertEquals("192.168.1.81", LocalClockIdentity.normalizedHost(" http://192.168.1.81/ "))
        assertNull(LocalClockIdentity.normalizedHost("http://bad host/foo"))

        // 192.168.1.10 /24 -> closest hosts first (.9, .11, .8, .12...)
        val own = (192L shl 24) or (168L shl 16) or (1L shl 8) or 10L
        val hosts = LocalSubnet.hosts(own, 0xFFFF_FF00L, 1022)
        assertEquals(253, hosts.size)
        assertTrue(hosts[0] in setOf("192.168.1.9", "192.168.1.11"))
        assertFalse("192.168.1.10" in hosts)
    }

    @Test
    fun localClockSchemaHttpTranslationAndIdentityPinning() = runTest {
        val rawConfig = mapOf<String, Any?>(
            "brightness" to 88,
            "use_mmol" to false,
            "color_in_range" to "#16894a",
            "has_dexcom_password" to true,
            "wifi_ssid" to "HomeNet",
            "has_wifi_password" to true,
            "configuration_saved" to true,
        )
        val settings = LocalClockSchema.settingsFromHttp(rawConfig)
        assertEquals(88, settings["brightness"])
        assertEquals(0x16894A, settings["color_in_range"])
        assertEquals(true, settings["dexcom_password_configured"])
        assertEquals("HomeNet", settings["wifi_ssid"])

        val httpBody = LocalClockSchema.httpBodyForPatch(mapOf("color_in_range" to 0x16894A, "brightness" to 99))
        assertEquals("#16894a", httpBody["color_in_range"])
        assertEquals(99, httpBody["brightness"])

        // Clearing a secret over Wi-Fi must fail explicitly
        try {
            LocalClockSchema.httpBodyForPatch(mapOf("dexcom_password" to null))
            fail("Expected ClockError.Unavailable")
        } catch (_: ClockError.Unavailable) {}

        // Identity pinning detects DHCP reassignment mid-session
        var activeMac = "0c:79:17:21:57:88"
        val http = StubLocalHTTP { req ->
            val path = req.url.substringAfter("192.168.1.50")
            val json = when (path) {
                "/api/debug" -> mapOf("mac" to activeMac)
                "/api/status" -> mapOf("firmware_version" to "0.3.6", "wifi_connected" to true, "glucose" to 118, "valid" to true)
                "/api/config" -> rawConfig
                else -> emptyMap<String, Any?>()
            }
            LocalHttpResponse(200, JsonCodec.encodeSorted(json).toByteArray())
        }
        val client = LocalNetworkClockClient("192.168.1.50", http, expecting = "88572117790C")
        val hello = client.request("hello")
        assertEquals("88572117790C", hello["device_id"])

        // Now another clock takes the same IP -> must reject save!
        activeMac = "aa:bb:cc:dd:ee:ff"
        try {
            client.save(mapOf("brightness" to 50))
            fail("Expected disconnect on MAC mismatch")
        } catch (_: ClockError.Disconnected) {}
    }

    @Test
    fun coordinatorWiFiConnectOfflineDraftAndBatchUpdate() = runTest {
        var clockBrightness = 77
        val http = StubLocalHTTP { req ->
            val path = req.url.substringAfter("192.168.1.82")
            when {
                req.method == "POST" && path == "/api/config" -> {
                    val body = JsonCodec.decodeObject(req.body!!.toString(Charsets.UTF_8))
                    body["brightness"].asIntOrNull()?.let { clockBrightness = it }
                    LocalHttpResponse(200, """{"ok":true}""".toByteArray())
                }
                path == "/api/debug" -> LocalHttpResponse(200, """{"mac":"0c:79:17:21:57:88"}""".toByteArray())
                path == "/api/status" -> LocalHttpResponse(
                    200,
                    """{"firmware_version":"0.3.6","wifi_connected":true,"glucose":118,"trend":"Flat","valid":true,"data_age_sec":42}""".toByteArray(),
                )
                path == "/api/config" -> LocalHttpResponse(
                    200,
                    """{"brightness":$clockBrightness,"use_mmol":false,"glucose_enabled":true,"data_source":2,"wifi_ssid":"Home","configuration_saved":true}""".toByteArray(),
                )
                path == "/api/wifi/status" -> LocalHttpResponse(
                    200,
                    """{"state":"connected","ssid":"Home","trial":"idle","checks":{"dns":"ok","data":"ok"}}""".toByteArray(),
                )
                path == "/api/ota/status" -> LocalHttpResponse(
                    200,
                    """{"state":"idle","progress":0,"current_version":"0.3.6","request_pending":false,"request_failed":false}""".toByteArray(),
                )
                else -> LocalHttpResponse(200, "{}".toByteArray())
            }
        }
        val testScope = TestScope(StandardTestDispatcher(testScheduler))
        val network = LocalClockNetwork(http = http, probeHttp = http, hosts = { listOf("192.168.1.82") })
        val prefs = MemoryPreferencesStore()
        val store = MemoryLocalSettingsStore()
        val coordinator = ClockCoordinator(
            transport = StubConnectionTransport(powered = false),
            localNetwork = network,
            preferences = prefs,
            localSettingsStore = store,
            loadSaved = false,
            retryDelayMs = 10L,
            scope = testScope,
        )

        val candidate = network.probe("192.168.1.82")!!
        assertEquals("88572117790C", candidate.identity)
        coordinator.addLocalClock(candidate)

        val afterConnect = coordinator.state.value
        assertTrue(afterConnect.sessionReady)
        assertEquals(ClockLink.LocalNetwork("192.168.1.82"), afterConnect.activeLink)
        assertEquals(1, afterConnect.clocks.size)
        assertEquals(77, afterConnect.settings["brightness"].asIntOrNull())

        // Make a draft edit and persist it locally
        coordinator.updateDraftInt(140, "brightness")
        assertEquals(1, coordinator.state.value.pendingChangeCount)
        assertNotNull(store.load("88572117790C"))

        // Send batch update and confirm readback
        coordinator.updateSettings(timeoutMs = 5_000L, pollDelayMs = 10L)
        assertEquals(140, clockBrightness)
        assertEquals(0, coordinator.state.value.pendingChangeCount)
        assertEquals("Updated on clock.", coordinator.state.value.settingsUpdateMessage)
        assertTrue(coordinator.state.value.saveReceipts["88572117790C"]?.phase is SavePhase.Saved)

        // Rename & Wi-Fi network merge helpers
        coordinator.renameSelected("Bedroom Clock")
        assertEquals("Bedroom Clock", coordinator.state.value.selected?.nickname)
        val merged = ClockCoordinator.mergeWiFiNetworks(
            fresh = listOf(mapOf("ssid" to "Home", "rssi" to -40)),
            cached = listOf(mapOf("ssid" to "Home", "rssi" to -70), mapOf("ssid" to "OldAP", "rssi" to -65)),
        )
        assertEquals(2, merged.size)
        assertEquals(-40, merged.first { it["ssid"] == "Home" }["rssi"])
    }

    @Test
    fun discoveryShowsDeviceNameAndSyncsAcrossDevices() = runTest {
        assertNull(LocalClockIdentity.normalizedDeviceName("   \n"))
        assertEquals("Kitchen Clock", LocalClockIdentity.normalizedDeviceName("  Kitchen Clock  "))
        val clipped = LocalClockIdentity.normalizedDeviceName("a".repeat(60))
        assertEquals(47, clipped?.toByteArray(Charsets.UTF_8)?.size)

        val legacy = LocalClockCandidate("192.168.1.55", "0C7917215788", "0.3.6")
        assertEquals("SugarClock-0C7917" to "192.168.1.55 · Firmware 0.3.6", legacy.displayRow())
        assertEquals(
            "Bedside Clock" to "SugarClock-0C7917 · 192.168.1.55 · Already in My Clocks",
            legacy.displayRow(savedNickname = "Bedside Clock"),
        )

        val named = LocalClockCandidate("192.168.1.55", "0C7917215788", "0.3.7", deviceName = "Kitchen Clock")
        assertEquals("Kitchen Clock" to "SugarClock-0C7917 · 192.168.1.55 · Firmware 0.3.7", named.displayRow())
        assertEquals(
            "Kitchen Clock" to "SugarClock-0C7917 · 192.168.1.55 · Already in My Clocks",
            named.displayRow(savedNickname = "Old Name"),
        )

        var clockDeviceName = "Kitchen Clock"
        val http = StubLocalHTTP { req ->
            val path = req.url.substringAfter("192.168.1.82")
            when {
                req.method == "POST" && path == "/api/config" -> {
                    val body = JsonCodec.decodeObject(req.body!!.toString(Charsets.UTF_8))
                    (body["device_name"] as? String)?.let { clockDeviceName = it }
                    LocalHttpResponse(200, """{"ok":true}""".toByteArray())
                }
                path == "/api/debug" -> LocalHttpResponse(200, """{"mac":"0c:79:17:21:57:88"}""".toByteArray())
                path == "/api/status" -> LocalHttpResponse(
                    200,
                    JsonCodec.encodeSorted(
                        mapOf(
                            "firmware_version" to "0.3.7",
                            "device_name" to clockDeviceName,
                            "wifi_connected" to true,
                            "glucose" to 118,
                            "valid" to true,
                        )
                    ).toByteArray(),
                )
                path == "/api/config" -> LocalHttpResponse(
                    200,
                    JsonCodec.encodeSorted(
                        mapOf(
                            "brightness" to 77,
                            "device_name" to clockDeviceName,
                            "glucose_enabled" to true,
                            "data_source" to 2,
                            "wifi_ssid" to "Home",
                            "configuration_saved" to true,
                        )
                    ).toByteArray(),
                )
                path == "/api/wifi/status" -> LocalHttpResponse(
                    200,
                    """{"state":"connected","ssid":"Home","trial":"idle","checks":{"dns":"ok","data":"ok"}}""".toByteArray(),
                )
                path == "/api/ota/status" -> LocalHttpResponse(
                    200,
                    """{"state":"idle","progress":0,"current_version":"0.3.7","request_pending":false,"request_failed":false}""".toByteArray(),
                )
                else -> LocalHttpResponse(200, "{}".toByteArray())
            }
        }
        val testScope = TestScope(StandardTestDispatcher(testScheduler))
        val network = LocalClockNetwork(http = http, probeHttp = http, hosts = { listOf("192.168.1.82") })
        val coordinator = ClockCoordinator(
            transport = StubConnectionTransport(powered = false),
            localNetwork = network,
            preferences = MemoryPreferencesStore(),
            localSettingsStore = MemoryLocalSettingsStore(),
            loadSaved = false,
            retryDelayMs = 10L,
            scope = testScope,
        )

        val found = network.discover()
        assertEquals(1, found.size)
        assertEquals("Kitchen Clock", found[0].normalizedDeviceName)
        assertEquals("Kitchen Clock", found[0].displayName)

        coordinator.addLocalClock(found[0])
        assertTrue(coordinator.state.value.sessionReady)
        assertEquals("Kitchen Clock", coordinator.state.value.selected?.nickname)
        assertEquals("Kitchen Clock", coordinator.state.value.clocks.first().nickname)

        coordinator.renameSelected("Office Clock")
        assertTrue(coordinator.syncSelectedDeviceName())
        assertEquals("Office Clock", clockDeviceName)

        val rediscovered = network.discover()
        assertEquals("Office Clock", rediscovered.first().normalizedDeviceName)
        assertEquals("Office Clock", rediscovered.first().displayRow().first)

        // Offline rename followed by undo must not leave the undone rename queued in settingsDraft.
        coordinator.stopReconnecting()
        assertFalse(coordinator.state.value.canSend)
        coordinator.renameSelected("Bedroom Clock")
        assertFalse(coordinator.syncSelectedDeviceName())
        assertTrue("device_name" in coordinator.state.value.settingsDraft.changed)
        assertEquals("Bedroom Clock", coordinator.state.value.settingsDraft.text["device_name"])

        coordinator.renameSelected("Office Clock")
        assertTrue(coordinator.syncSelectedDeviceName())
        assertFalse("device_name" in coordinator.state.value.settingsDraft.changed)
        assertEquals("Office Clock", coordinator.state.value.settingsDraft.text["device_name"])
    }

    @Test
    fun liveDisplayPollerVerifiesIdentityPerFrameAndRejectsAddressReassignment() = runTest {
        val expectedId = "88572117790C"
        val expectedFrame = ByteArray(LiveDisplayPoller.BYTE_COUNT) { 0x2A }
        val imposterFrame = ByteArray(LiveDisplayPoller.BYTE_COUNT) { 0x7F }
        var activeMac = "0c:79:17:21:57:88"
        var frameHeaderId: String? = expectedId
        var currentFrame = expectedFrame

        val http = StubLocalHTTP { req ->
            when {
                req.url.endsWith("/api/debug") -> LocalHttpResponse(
                    200,
                    """{"mac":"$activeMac"}""".toByteArray(),
                )
                req.url.endsWith("/api/display/frame") -> {
                    val headers = LinkedHashMap<String, String>()
                    headers["x-display-mode"] = "GLUCOSE"
                    headers["etag"] = "\"frame-1\""
                    frameHeaderId?.let { headers["x-device-id"] = it }
                    LocalHttpResponse(200, currentFrame, headers)
                }
                else -> LocalHttpResponse(404, ByteArray(0))
            }
        }

        val poller = LiveDisplayPoller(scope = this, http = http)

        // 1. Header-bound frame matches without needing /api/debug
        poller.fetchOnce("192.168.1.82", expectedId)
        assertTrue(poller.state.value.live)
        assertTrue(poller.state.value.hasFrame)
        assertTrue(poller.state.value.rgb.contentEquals(expectedFrame))
        assertTrue(http.requests.none { it.url.endsWith("/api/debug") })

        // 2. Different clock takes IP and returns mismatched X-Device-Id -> immediately rejected
        frameHeaderId = "FFEEDDCCBBAA"
        currentFrame = imposterFrame
        poller.fetchOnce("192.168.1.82", expectedId)
        assertFalse(poller.state.value.live)
        assertFalse(poller.state.value.hasFrame)
        assertFalse(poller.state.value.rgb.contentEquals(imposterFrame))

        // 3. Legacy firmware (no X-Device-Id): verifies /api/debug before publishing every frame
        frameHeaderId = null
        activeMac = "0c:79:17:21:57:88"
        currentFrame = expectedFrame
        poller.fetchOnce("192.168.1.82", expectedId)
        assertTrue(poller.state.value.live)
        assertTrue(poller.state.value.hasFrame)
        assertTrue(poller.state.value.rgb.contentEquals(expectedFrame))

        // Immediately reassign IP on next poll (no 30s stale trust window): imposter frame must NEVER publish
        activeMac = "aa:bb:cc:dd:ee:ff"
        currentFrame = imposterFrame
        poller.fetchOnce("192.168.1.82", expectedId)
        assertFalse(poller.state.value.live)
        assertFalse(poller.state.value.hasFrame)
        assertFalse(poller.state.value.rgb.contentEquals(imposterFrame))
    }

    @Test
    fun appRouteEncodingRoundTripsForConfigurationChanges() {
        val routes = listOf(
            com.sugarclock.companion.ui.AppRoute.MyClocks,
            com.sugarclock.companion.ui.AppRoute.Onboarding(
                entry = com.sugarclock.companion.ui.screens.OnboardingEntry.WELCOME,
                embeddedWelcome = true,
            ),
            com.sugarclock.companion.ui.AppRoute.Device("5C0C1000-0000-4000-8000-88572117790C"),
            com.sugarclock.companion.ui.AppRoute.BloodSugar,
            com.sugarclock.companion.ui.AppRoute.SettingEditor("device_name"),
        )
        for (route in routes) {
            val encoded = com.sugarclock.companion.ui.AppRoute.encode(route)
            assertEquals(route, com.sugarclock.companion.ui.AppRoute.decode(encoded))
        }
    }

    @Test
    fun completingEarlierDeviceNameSavePreservesNewerQueuedRename() = runTest {
        var clockDeviceName = "Kitchen"
        val saveStarted = CompletableDeferred<Unit>()
        val releaseSave = CompletableDeferred<Unit>()
        val http = StubLocalHTTP { req ->
            val path = req.url.substringAfter("192.168.1.82")
            when {
                req.method == "POST" && path == "/api/config" -> {
                    val body = JsonCodec.decodeObject(req.body!!.toString(Charsets.UTF_8))
                    saveStarted.complete(Unit)
                    releaseSave.await()
                    (body["device_name"] as? String)?.let { clockDeviceName = it }
                    LocalHttpResponse(200, """{"ok":true}""".toByteArray())
                }
                path == "/api/debug" -> LocalHttpResponse(200, """{"mac":"0c:79:17:21:57:88"}""".toByteArray())
                path == "/api/status" -> LocalHttpResponse(
                    200,
                    JsonCodec.encodeSorted(
                        mapOf(
                            "firmware_version" to "0.3.7",
                            "device_name" to clockDeviceName,
                            "wifi_connected" to true,
                            "glucose" to 118,
                            "valid" to true,
                        )
                    ).toByteArray(),
                )
                path == "/api/config" -> LocalHttpResponse(
                    200,
                    JsonCodec.encodeSorted(
                        mapOf(
                            "brightness" to 77,
                            "device_name" to clockDeviceName,
                            "glucose_enabled" to true,
                            "data_source" to 2,
                            "wifi_ssid" to "Home",
                            "configuration_saved" to true,
                        )
                    ).toByteArray(),
                )
                path == "/api/wifi/status" -> LocalHttpResponse(
                    200,
                    """{"state":"connected","ssid":"Home","trial":"idle","checks":{"dns":"ok","data":"ok"}}""".toByteArray(),
                )
                path == "/api/ota/status" -> LocalHttpResponse(
                    200,
                    """{"state":"idle","progress":0,"current_version":"0.3.7","request_pending":false,"request_failed":false}""".toByteArray(),
                )
                else -> LocalHttpResponse(200, "{}".toByteArray())
            }
        }
        val testScope = TestScope(StandardTestDispatcher(testScheduler))
        val network = LocalClockNetwork(http = http, probeHttp = http, hosts = { listOf("192.168.1.82") })
        val coordinator = ClockCoordinator(
            transport = StubConnectionTransport(powered = false),
            localNetwork = network,
            preferences = MemoryPreferencesStore(),
            localSettingsStore = MemoryLocalSettingsStore(),
            loadSaved = false,
            retryDelayMs = 10L,
            scope = testScope,
        )
        coordinator.addLocalClock(network.discover().first())
        assertEquals("Kitchen", coordinator.state.value.selected?.nickname)

        coordinator.renameSelected("Office")
        val firstSave = launch { coordinator.syncSelectedDeviceName() }
        saveStarted.await()

        // While "Office" is still saving, user renames again to "Bedroom"
        coordinator.renameSelected("Bedroom")
        assertFalse(coordinator.syncSelectedDeviceName())
        assertEquals("Bedroom", coordinator.state.value.settingsDraft.text["device_name"])
        assertTrue("device_name" in coordinator.state.value.settingsDraft.changed)

        // First save ("Office") finishes — must NOT erase the newer queued "Bedroom" draft or nickname
        releaseSave.complete(Unit)
        firstSave.join()
        assertEquals("Office", clockDeviceName)
        assertEquals("Bedroom", coordinator.state.value.selected?.nickname)
        assertTrue("device_name" in coordinator.state.value.settingsDraft.changed)
        assertEquals("Bedroom", coordinator.state.value.settingsDraft.text["device_name"])
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class SavedWiFiReconnectTests {
    private val fixture = generateSequence(java.io.File(".").absoluteFile) { it.parentFile }
        .map { java.io.File(it, "protocol/fixtures/companion-status.json") }.first { it.isFile }.readText()
    private val saved = SavedClock("ABCDEF123456", "p1", "Desk", "192.0.2.1")
    private val mac = "56:34:12:EF:CD:AB"
    private val other = "00:00:00:00:00:01"
    private val debug = """{"mac":"$mac"}"""
    private val hello = """{"firmware_version":"0.3.6","hardware":"test","device_name":"Desk","glucose":90}"""
    private val config = """{"brightness":42,"configuration_saved":true}"""

    private fun TestScope.model(
        http: LocalHTTP,
        clock: SavedClock? = saved,
        hosts: () -> List<String> = { emptyList() },
    ): ClockCoordinator {
        val prefs = MemoryPreferencesStore()
        if (clock != null) prefs.putString("clocks.v1", JsonCodec.encodeSortedList(listOf(clock.toMap())))
        return ClockCoordinator(StubConnectionTransport(), LocalClockNetwork(http, http, hosts),
            preferences = prefs, scope = backgroundScope, retryTime = testScheduler.timeSource)
    }

    private val local = saved.copy(peripheral = LocalClockIdentity.peripheralIdFor(saved.id)!!)

    private fun reply(request: LocalHttpRequest): LocalHttpResponse {
        val body = when (request.endpoint()) {
            "debug" -> debug
            "status" -> hello
            "config" -> config
            "full" -> fixture
            else -> error(request.url)
        }
        return LocalHttpResponse(200, body.toByteArray())
    }

    @Test fun savedGreetingRecoversOnceAndKeepsNormalTimeoutsForSlowVerification() = runTest {
        for (latency in listOf(30L, 450L)) {
            val start = testScheduler.currentTime
            var calls = 0
            val http = StubLocalHTTP { request ->
                delay(latency)
                if (++calls == 1) throw SocketException()
                reply(request)
            }
            var searches = 0
            val model = model(http, local) {
                searches++
                emptyList()
            }
            model.connect(local.peripheral)
            assertEquals(0, searches)
            assertTrue(model.state.value.canSend)
            assertEquals(6 * latency, testScheduler.currentTime - start)
            val expected = listOf("debug", "debug", "status", "debug", "config", "full")
            assertEquals(expected, http.requests.map { it.endpoint() })
            assertEquals(listOf(2500, 500, 2500, 2500, 6000, 6000), http.requests.map { it.timeoutMs })
            assertTrue(http.requests.all { it.method == "GET" && it.body == null })
            assertEquals(42, model.state.value.settings["brightness"])
            assertEquals(112, model.state.value.status["glucose"])
            model.suspend()
        }
    }

    @Test fun lostGreetingSharesOneRetryAndStillRequiresBothMacChecksAndVerifiedStatus() = runTest {
        for (failAt in listOf(2, 4, 5, 6)) {
            var calls = 0
            val http = StubLocalHTTP { request ->
                if (++calls == 1) throw EOFException()
                if (calls != failAt) return@StubLocalHTTP reply(request)
                if (request.endpoint() == "debug") LocalHttpResponse(200, debug.replace(mac, other).toByteArray())
                else throw SocketException()
            }
            val model = model(http, local)
            val job = launch { model.connect(local.peripheral) }
            delay(1_000)
            assertEquals(failAt, calls)
            assertFalse(model.state.value.canSend)
            assertNull(model.state.value.lastSettingsRefreshMs)
            assertNull(model.state.value.lastStatusRefreshMs)
            model.suspend()
            job.join()
        }
    }

    @Test fun persistentOrStalledGreetingSpendsOnlyOneExtraGetAcrossBackoffs() = runTest {
        for (stall in listOf(false, true)) {
            val start = testScheduler.currentTime
            val attempts = mutableListOf<Long>()
            val http = StubLocalHTTP {
                attempts.add(testScheduler.currentTime - start)
                if (stall && attempts.size == 2) delay(10_000)
                throw SocketException()
            }
            val model = model(http, local)
            val job = launch { model.connect(local.peripheral) }
            delay(16_000)
            assertEquals(listOf(0L, 0L, 2_000L, 6_000L, 14_000L), attempts)
            assertFalse(model.state.value.canSend)
            model.suspend()
            job.join()
        }
    }

    @Test fun onlyFirstFastLossOnSavedLocalIdentityQualifies() = runTest {
        for (case in listOf("bluetooth", "pending", "slow", "http", "malformed", "wrong", "secondDebug")) {
            var calls = 0
            val http = StubLocalHTTP { request ->
                calls++
                when (case) {
                    "slow" -> delay(500)
                    "http" -> return@StubLocalHTTP LocalHttpResponse(503, byteArrayOf())
                    "malformed" -> return@StubLocalHTTP LocalHttpResponse(200, "{".toByteArray())
                    "wrong" -> return@StubLocalHTTP LocalHttpResponse(200, debug.replace(mac, other).toByteArray())
                    "secondDebug" -> if (calls < 3) return@StubLocalHTTP reply(request)
                }
                throw SocketException()
            }
            val clock = when (case) {
                "bluetooth" -> saved
                "pending" -> null
                else -> local
            }
            val model = model(http, clock)
            val job = launch {
                if (clock == null) model.addLocalClock(LocalClockCandidate(local.host!!, local.id, "0.3.6"))
                else model.connect(clock.peripheral)
            }
            delay(1_000)
            assertEquals(case, if (case == "secondDebug") 3 else 1, calls)
            assertFalse(model.state.value.canSend)
            model.suspend()
            job.join()
        }
    }

    @Test fun uncertainSaveDoesNotRetryGreetingOrReplayWrite() = runTest {
        var saving = false
        val http = StubLocalHTTP { request ->
            if (request.method == "POST") saving = true
            if (saving) throw SocketException()
            reply(request)
        }
        val model = model(http, local)
        model.connect(local.peripheral)
        http.requests.clear()
        assertFalse(model.save(mapOf("brightness" to 32)))
        delay(1_000)
        val sent = http.requests.map { "${it.method} ${it.endpoint()}" }
        assertEquals(listOf("GET debug", "POST config", "GET debug"), sent)
        assertFalse(model.state.value.canSend)
        model.suspend()
    }

    @Test fun cancellationDuringGreetingOrRetryStopsBeforeDiscovery() = runTest {
        for (stopAt in 1..2) {
            val waiting = CompletableDeferred<Unit>()
            var calls = 0
            val http = StubLocalHTTP { request ->
                if (++calls == stopAt) {
                    waiting.complete(Unit)
                    runCatching { kotlinx.coroutines.awaitCancellation() }
                }
                if (calls == 1) throw SocketException()
                reply(request)
            }
            var searches = 0
            val model = model(http, local) {
                searches++
                emptyList()
            }
            val job = launch { model.connect(local.peripheral) }
            waiting.await()
            model.suspend()
            job.join()
            assertEquals(stopAt, calls)
            assertEquals(0, searches)
            assertFalse(model.state.value.canSend)
            assertTrue(model.state.value.hello.isEmpty())
        }
    }

    @Test fun oneLostConfigOrStatusCostsOneGetAndPublishesOnlyVerifiedSettings() = runTest {
        for (lost in listOf("config", "full")) {
            val start = testScheduler.currentTime
            var dropped = false
            val http = StubLocalHTTP { request ->
                assertEquals("GET", request.method)
                assertNull(request.body)
                delay(30)
                val body = when (val endpoint = request.endpoint()) {
                    "debug" -> debug
                    "status" -> hello
                    else -> {
                        if (endpoint == lost && !dropped) {
                            dropped = true
                            if (lost == "full") throw EOFException() else throw SocketException()
                        }
                        if (endpoint == "full") fixture else """{"brightness":77,"wifi_password":"test-only"}"""
                    }
                }
                LocalHttpResponse(200, body.toByteArray())
            }
            val model = model(http)
            model.connect(saved.peripheral)
            val state = model.state.value
            assertTrue(state.canSend)
            assertEquals(180L, testScheduler.currentTime - start)
            val pair = if (lost == "config") listOf("config", "config", "full") else listOf("config", "full", "full")
            assertEquals(listOf("debug", "status", "debug") + pair, http.requests.map { it.endpoint() })
            assertEquals(mapOf("brightness" to 77, "wifi_password_configured" to true), state.settings)
            assertEquals(listOf("brightness"), state.fields.map { it["key"] })
            assertEquals(112, state.status["glucose"])
            model.suspend()
        }
    }

    private fun LocalHttpRequest.endpoint() =
        if (headers["X-SugarClock-Status"] == "1") "full" else url.substringAfterLast('/')

    @Test fun persistentLossAndStalledRetryKeepTheOriginalBackoff() = runTest {
        for (stall in listOf(false, true)) {
            val start = testScheduler.currentTime
            val attempts = mutableListOf<Long>()
            val http = StubLocalHTTP { request ->
                val body = when (request.endpoint()) {
                    "debug" -> debug
                    "status" -> hello
                    else -> {
                        attempts.add(testScheduler.currentTime - start)
                        if (stall && attempts.size == 2) {
                            assertEquals(500, request.timeoutMs)
                            delay(10_000)
                        }
                        throw SocketException()
                    }
                }
                LocalHttpResponse(200, body.toByteArray())
            }
            val model = model(http)
            val job = launch { model.connect(saved.peripheral) }
            delay(16_000)
            assertEquals(listOf(0L, 0L, 2_000L, 6_000L, 14_000L), attempts)
            assertFalse(model.state.value.canSend)
            model.suspend()
            job.join()
        }
    }

    @Test fun failedVerificationCannotSpendASecondRetryOrPublish() = runTest {
        for (failure in listOf("drop", "wrong", "version", "malformed", "http", "legacySwap")) {
            var calls = 0
            val http = StubLocalHTTP {
                val body = when (++calls) {
                    1 -> throw SocketException()
                    2 -> config
                    3 -> when (failure) {
                        "drop" -> throw EOFException()
                        "wrong" -> fixture.replace(mac, other)
                        "version" -> fixture.replace("0.3.6", "0.3.7")
                        "malformed" -> fixture.dropLast(8)
                        "http" -> return@StubLocalHTTP LocalHttpResponse(503, fixture.toByteArray())
                        else -> hello
                    }
                    else -> debug.replace(mac, other)
                }
                LocalHttpResponse(200, body.toByteArray())
            }
            val client = LocalNetworkClockClient(saved.host!!, http, saved.id)
            try {
                client.reconnect("0.3.6", ReconnectRetry(testScheduler.timeSource)) { fail("Unverified settings") }
                fail(failure)
            } catch (error: ClockError) {
                assertEquals(if (failure == "malformed") ClockError.Malformed else ClockError.Disconnected, error)
            }
            assertEquals(if (failure == "legacySwap") 4 else 3, calls)
        }
    }

    @Test fun backgroundDuringLossOrRetryNeverPublishes() = runTest {
        for (stopAt in 1..2) {
            val waiting = CompletableDeferred<Unit>()
            var calls = 0
            val http = StubLocalHTTP { request ->
                val body = when (request.endpoint()) {
                    "debug" -> debug
                    "status" -> hello
                    "config" -> config
                    else -> {
                        if (++calls == stopAt) {
                            waiting.complete(Unit)
                            runCatching { kotlinx.coroutines.awaitCancellation() }
                        }
                        if (calls == 1) throw EOFException()
                        fixture
                    }
                }
                LocalHttpResponse(200, body.toByteArray())
            }
            val model = model(http)
            val job = launch { model.connect(saved.peripheral) }
            waiting.await()
            model.suspend()
            job.join()
            assertEquals(stopAt, calls)
            assertNull(model.state.value.lastSettingsRefreshMs)
            assertNull(model.state.value.lastStatusRefreshMs)
            assertFalse(model.state.value.canSend)
        }
    }

    @Test fun slowLossOrdinaryReadsAndWritesNeverRetryInline() = runTest {
        for (operation in listOf("reconnect", "settings.get", "status.get", "settings.patch")) {
            val http = StubLocalHTTP { request ->
                if (request.endpoint() == "debug") return@StubLocalHTTP LocalHttpResponse(200, debug.toByteArray())
                if (operation == "reconnect") delay(500)
                throw SocketException()
            }
            val client = LocalNetworkClockClient(saved.host!!, http, saved.id)
            try {
                when (operation) {
                    "reconnect" -> client.reconnect("0.3.6", ReconnectRetry(testScheduler.timeSource)) { fail() }
                    "settings.patch" -> client.save(mapOf("brightness" to 32))
                    else -> client.request(operation)
                }
                fail(operation)
            } catch (e: ClockError) {
                assertEquals(ClockError.Disconnected, e)
            }
            val methods = if (operation == "settings.patch") listOf("GET", "POST") else listOf("GET")
            assertEquals(methods, http.requests.map { it.method })
        }
    }

    @Test fun httpAdapterRequiresEarlyLossBeforeResponseCode() = runTest {
        for ((code, error, expected) in listOf(
            Triple(null, SocketException(), 2), Triple(null, IOException(EOFException()), 2),
            Triple(null, java.net.ConnectException(), 1), Triple(null, java.net.SocketTimeoutException(), 1),
            Triple(null, IOException(), 1), Triple(200, EOFException(), 1), Triple(503, SocketException(), 1),
        )) {
            var calls = 0
            val http = HttpUrlLocalHTTP(dispatcher = StandardTestDispatcher(testScheduler), openConnection = { url ->
                calls++
                object : java.net.HttpURLConnection(url) {
                    override fun connect() {}
                    override fun disconnect() {}
                    override fun usingProxy() = false
                    override fun getResponseCode(): Int = code ?: throw error
                    override fun getInputStream(): java.io.InputStream = throw error
                    override fun getErrorStream(): java.io.InputStream = throw error
                }
            })
            val client = LocalNetworkClockClient(saved.host!!, http, saved.id)
            try {
                client.reconnect("0.3.6", ReconnectRetry(testScheduler.timeSource)) { fail() }
                fail()
            } catch (_: ClockError) {}
            assertEquals("HTTP $code, $error", expected, calls)
            calls = 0
            val net = LocalClockNetwork(http)
            assertNull(net.connect(local.host!!, local.id, ReconnectRetry(testScheduler.timeSource)))
            assertEquals("Greeting HTTP $code, $error", expected, calls)
            calls = 0
            assertNull(net.connect(local.host, null, ReconnectRetry(testScheduler.timeSource)))
            assertEquals("Unpinned greeting", 1, calls)
        }
    }

    @Test fun reconnectUsesPostConfigReadingAndRebuildsFieldsOnEverySession() = runTest {
        val replies = listOf(debug, hello, debug, config, fixture,
            debug, hello, debug, """{"use_mmol":true}""", fixture.replace("112", "133")).iterator()
        val http = StubLocalHTTP { req ->
            assertEquals("GET", req.method)
            LocalHttpResponse(200, replies.next().toByteArray())
        }
        val model = model(http)
        for ((key, glucose) in listOf("brightness" to 112, "use_mmol" to 133)) {
            model.connect(saved.peripheral)
            val state = model.state.value
            assertTrue(state.sessionReady)
            assertEquals(glucose, state.status["glucose"])
            assertEquals(false, state.status["configuration_saved"])
            assertEquals("test", state.hello["hardware"])
            assertEquals(listOf(key), state.fields.map { it["key"] })
            assertEquals(setOf(key), state.settings.keys)
            model.stopReconnecting()
        }
        val route = listOf("debug", "status", "debug", "config", "full")
        assertEquals(route + route, http.requests.map {
            if (it.headers["X-SugarClock-Status"] == "1") "full" else it.url.substringAfterLast('/')
        })
    }

    @Test fun lateReconnectCannotPublishAfterBackgroundOrSelection() = runTest {
        for (switchClock in listOf(false, true)) {
            val second = debug.replace(mac, other)
            val replies = listOf(debug, hello, debug, config, fixture,
                second, hello, second, """{"use_mmol":true}""", second, fixture.replace(mac, other), second).iterator()
            val waiting = CompletableDeferred<Unit>()
            val http = StubLocalHTTP {
                val reply = replies.next()
                if (reply == fixture) {
                    waiting.complete(Unit)
                    runCatching { kotlinx.coroutines.awaitCancellation() } // Deliver late success anyway.
                }
                LocalHttpResponse(200, reply.toByteArray())
            }
            val model = model(http)
            val job = launch { model.connect(saved.peripheral) }
            waiting.await()
            assertNull(model.state.value.lastSettingsRefreshMs)
            assertFalse(model.state.value.sessionReady)
            if (switchClock) {
                val next = SavedClock("010000000000", "p2", "Other", "192.0.2.2")
                model.applyPreviewState { it.copy(clocks = it.clocks + next) }
                model.connect(next.peripheral)
                assertEquals(next.id, model.state.value.selected?.id)
                assertEquals(true, model.state.value.settings["use_mmol"])
                assertTrue(model.state.value.sessionReady)
            } else {
                model.suspend()
                assertNull(model.state.value.lastStatusRefreshMs)
            }
            job.join()
            assertNull(model.state.value.settings["brightness"])
            model.suspend()
        }
    }

    private suspend fun rejects(replies: List<String>, expected: ClockError, calls: Int = replies.size) {
        val responses = replies.iterator()
        val http = StubLocalHTTP { LocalHttpResponse(200, responses.next().toByteArray()) }
        try {
            LocalNetworkClockClient(saved.host!!, http, saved.id).reconnect("0.3.6") {
                assertTrue("Published before verification", http.requests.size >= 3 && calls > 3)
            }
            fail("Accepted invalid reconnect")
        } catch (error: ClockError) {
            assertEquals(expected, error)
        }
        assertEquals(calls, http.requests.size)
    }

    @Test fun rejectsChangedIdentityVersionAndPartialTransfers() = runTest {
        for (partialAt in 0..1) {
            var index = 0
            val http = StubLocalHTTP {
                val code = if (index == partialAt) 206 else 200
                LocalHttpResponse(code, listOf(config, fixture)[index++].toByteArray())
            }
            try {
                LocalNetworkClockClient(saved.host!!, http, saved.id).reconnect("0.3.6") { fail("Published partial settings") }
                fail("Accepted HTTP 206")
            } catch (error: ClockError) {
                assertEquals(ClockError.Disconnected, error)
            }
            assertEquals(partialAt + 1, index)
        }
        rejects(listOf(config, fixture.replace(mac, other)), ClockError.Disconnected)
        rejects(listOf(config, fixture.replace("0.3.6", "0.3.7")), ClockError.Disconnected)
        rejects(listOf(config, fixture.take(60)), ClockError.Malformed)
        rejects(listOf(config, """{"companion":null}"""), ClockError.Malformed)
        for (bad in listOf(config.dropLast(1), "{}", config + "{}")) rejects(listOf(bad), ClockError.Malformed)
    }

    @Test fun missingCompanionKeepsLegacyChecksAndRejectsTransientSwap() = runTest {
        val replies = listOf(config, hello, debug, "{}", debug, """{"configuration_saved":false}""", debug,
            "{}", debug, "{}", debug, debug)
        val responses = replies.iterator()
        val http = StubLocalHTTP { LocalHttpResponse(200, responses.next().toByteArray()) }
        var settingsSaved: Boolean? = null
        val read = LocalNetworkClockClient(saved.host!!, http, saved.id).reconnect("0.3.6") {
            assertEquals(3, http.requests.size)
            settingsSaved = it.saved
        }
        assertEquals(true, settingsSaved)
        assertEquals(false, read.status["configuration_saved"])
        assertEquals(listOf("config", "status", "debug", "wifi/status", "debug", "config", "debug",
            "ota/status", "debug", "test/glucose/result", "debug", "debug"),
            http.requests.map { it.url.substringAfter("/api/") })
        val old = replies.toMutableList().apply {
            this[0] = """{"brightness":35}"""
            this[1] = """{"firmware_version":"0.2.18"}"""
            this[5] = this[0]
        }.iterator()
        val legacyHttp = StubLocalHTTP { LocalHttpResponse(200, old.next().toByteArray()) }
        val legacy = LocalNetworkClockClient(saved.host!!, legacyHttp, saved.id).reconnect("0.2.18") {
            assertFalse(it.durabilityReported)
            assertFalse(it.saved)
        }
        assertEquals(false, legacy.status["configuration_saved"])
        for (index in listOf(2, 4, 11)) {
            val swapped = replies.toMutableList().apply { this[index] = debug.replace(mac, other) }
            rejects(swapped, ClockError.Disconnected, if (index == 2) 3 else replies.size)
        }
    }
}
