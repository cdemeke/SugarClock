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
    fun firmwareGatesLocalControlsAndRequests() = runTest {
        var version = "0.2.15"
        var ota = """{"request_pending":false,"request_failed":false}"""
        val http = StubLocalHTTP { request ->
            val body = when (request.url.substringAfter("192.168.1.50")) {
                "/api/debug" -> """{"mac":"02:00:00:00:00:01"}"""
                "/api/status" -> """{"firmware_version":"$version"}"""
                "/api/ota/status" -> ota
                else -> "{}"
            }
            LocalHttpResponse(200, body.toByteArray())
        }
        val client = LocalNetworkClockClient("192.168.1.50", http)
        suspend fun readState(): ClockState = ClockState(
            activeLink = ClockLink.LocalNetwork(client.host),
            hello = client.request("hello"),
            status = client.request("status.get")["status"].asStringMapOrNull()!!,
        )
        val operations = listOf("identify", "alarm.test", "alarm.stop", "ota.check", "ota.install")
        for (firmware in listOf("0.2.15", "v0.2.9", "unknown", "0.3.invalid")) {
            version = firmware
            val state = readState()
            assertEquals(setOf("settings.patch", "schema", "wifi.trial"), state.capabilities.toSet())
            assertFalse(state.supportsIdentify)
            assertFalse(state.supportsAlarmTest)
            assertFalse(state.supportsUpdateRequests)
            val count = http.requests.size
            for (operation in operations) {
                try {
                    client.request(operation)
                    fail("Unexpected $operation on $version")
                } catch (e: ClockError.Rejected) {
                    assertEquals("unsupported_operation", e.detail)
                }
            }
            assertEquals(count, http.requests.size)
        }

        version = ""
        try {
            readState()
            fail("An empty firmware version must not establish a session")
        } catch (_: ClockError.Malformed) {}

        for (firmware in listOf("0.3.0", "0.3.13-rc1", "V0.3.13", "  v0.3.13  ", "1.0.0", "0.3.13")) {
            version = firmware
            val modern = readState()
            assertTrue(firmware, modern.supportsIdentify)
            assertTrue(firmware, modern.supportsAlarmTest)
            assertTrue(firmware, modern.supportsUpdateRequests)
        }
        operations.forEach { client.request(it) }
        assertEquals(operations.size, http.requests.count { it.method == "POST" })

        ota = """{"request_pending":false}"""
        val incomplete = readState()
        assertFalse(incomplete.supportsUpdateRequests)
        assertTrue(incomplete.copy(activeLink = ClockLink.Bluetooth).supportsUpdateRequests)
        try {
            client.request("ota.install")
            fail("An update needs both confirmation fields")
        } catch (_: ClockError.Unavailable) {}
        assertEquals(operations.size, http.requests.count { it.method == "POST" })
    }

    private suspend fun TestScope.wifiFixture(
        connect: suspend () -> LocalHttpResponse,
    ): Pair<ClockCoordinator, StubLocalHTTP> {
        val http = StubLocalHTTP { req ->
            val body = when (req.url.substringAfter("192.168.1.82")) {
                "/api/debug" -> """{"mac":"02:00:00:00:00:01"}"""
                "/api/status" -> """{"firmware_version":"0.3.6","wifi_connected":true,"hardware":"ulanzi-tc001"}"""
                "/api/config" -> """{"wifi_ssid":"Home","brightness":77}"""
                "/api/wifi/status" -> """{"trial":"failed","detail":"Previous password error"}"""
                "/api/wifi/scan/refresh" -> """{"started":true}"""
                "/api/wifi/scan" -> """{"scanning":false,"networks":[{"ssid":"Cafe","enc":0}]}"""
                "/api/wifi/connect" -> return@StubLocalHTTP connect()
                else -> "{}"
            }
            LocalHttpResponse(200, body.toByteArray())
        }
        val network = LocalClockNetwork(http = http, probeHttp = http, hosts = { listOf("192.168.1.82") })
        val clock = ClockCoordinator(StubConnectionTransport(), network, MemoryPreferencesStore(), scope = backgroundScope)
        clock.addLocalClock(network.probe("192.168.1.82")!!)
        return clock to http
    }

    @Test
    fun wifiJoinWaitsForScanAndDoesNotReusePreviousFailure() = runTest {
        val (clock, http) = wifiFixture { LocalHttpResponse(400, """{"error":"wrong_password"}""".toByteArray()) }
        val fields = mapOf("patch" to mapOf("wifi_ssid" to "Cafe", "wifi_password" to "incorrect"))
        val scan = launch { assertTrue(clock.scanWiFi()) }
        testScheduler.runCurrent()
        val scanning = clock.state.value
        assertEquals("failed", scanning.status["trial"])
        assertEquals("Scanning for networks…", scanning.wifiJoinUnavailableReason)
        assertFalse(scanning.canSubmitWiFi("Cafe", joining = false))
        val count = http.requests.size
        assertFalse(clock.command("wifi.trial", fields))
        assertEquals(count, http.requests.size)
        scan.join()
        val ready = clock.state.value
        assertNull(ready.wifiJoinUnavailableReason)
        assertFalse(ready.canSubmitWiFi("", joining = false))
        assertFalse(ready.canSubmitWiFi("Cafe", joining = true))
        assertTrue(ready.canSubmitWiFi("Cafe", joining = false))
        assertFalse(clock.command("wifi.trial", fields))
        assertEquals(1, http.requests.count { it.url.endsWith("/api/wifi/connect") })
        assertTrue(clock.state.value.message.contains("wrong_password"))
        clock.suspend()
        assertFalse(clock.command("wifi.trial", fields))
    }

    @Test
    fun cancelledWifiTrialDoesNotReusePreviousAcknowledgement() = runTest {
        val reply = CompletableDeferred<LocalHttpResponse>()
        var first = true
        val (clock, http) = wifiFixture {
            if (first) {
                first = false
                LocalHttpResponse(200, "{}".toByteArray())
            } else reply.await()
        }
        val fields = mapOf("patch" to mapOf("wifi_ssid" to "Cafe", "wifi_password" to null))
        assertTrue(clock.command("wifi.trial", fields))
        val join = launch {
            clock.command("wifi.trial", fields)
            fail("A cancelled join must not continue to polling or clear credentials")
        }
        testScheduler.runCurrent()
        assertEquals(2, http.requests.count { it.url.endsWith("/api/wifi/connect") })
        val count = http.requests.size
        join.cancel()
        join.join()
        assertEquals(count, http.requests.size)
        assertTrue(clock.state.value.canSend)
        clock.suspend()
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

    @Test
    fun updateMonitorConfirmsAnUpdateSeenDuringItsStartupCheck() = runTest {
        var version = "0.3.6"
        var ota = mapOf<String, Any?>("state" to "idle", "available_version" to "0.3.7")
        var statusReads = 0
        val posts = mutableListOf<String>()
        val http = StubLocalHTTP { req ->
            val path = req.url.substringAfter("192.168.1.82")
            if (req.method == "POST") posts += path
            when (path) {
                "/api/debug" -> LocalHttpResponse(200, """{"mac":"0c:79:17:21:57:88"}""".toByteArray())
                "/api/status" -> LocalHttpResponse(200, """{"firmware_version":"$version","wifi_connected":true,"glucose":118,"valid":true}""".toByteArray())
                "/api/config" -> LocalHttpResponse(200, """{"brightness":77,"configuration_saved":true}""".toByteArray())
                "/api/ota/install" -> LocalHttpResponse(202, """{"status":"queued"}""".toByteArray())
                "/api/ota/status" -> {
                    statusReads++
                    LocalHttpResponse(
                        200,
                        JsonCodec.encodeSorted(
                            mapOf("current_version" to version, "request_pending" to false, "request_failed" to false) + ota
                        ).toByteArray(),
                    )
                }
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
        assertEquals("0.3.7", coordinator.state.value.status["ota"].asStringMapOrNull()!!["available_version"])
        assertFalse("Showing an offer must not start an update", coordinator.state.value.updatingClock)
        assertTrue(posts.isEmpty())

        coordinator.command("ota.install")
        version = "0.3.7"
        ota = mapOf("state" to "idle", "pending_verification" to true)
        val reads = statusReads
        delay(10_000L)
        assertTrue(statusReads > reads)
        assertTrue("The new firmware is still checking itself", coordinator.state.value.updatingClock)

        ota = mapOf("state" to "idle", "pending_verification" to false)
        delay(5_000L)
        assertFalse(coordinator.state.value.updatingClock)
        assertEquals("Reconnected. Firmware 0.3.7 passed startup validation.", coordinator.state.value.updateMessage)
        assertEquals(listOf("/api/ota/install"), posts)
    }
}
