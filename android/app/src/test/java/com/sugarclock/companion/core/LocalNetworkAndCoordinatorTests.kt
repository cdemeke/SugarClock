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

    @Test fun dashboardReadingUsesOnlyVerifiedChangesAndKeepsHeartbeat() = runTest {
        val fixture = generateSequence(java.io.File(".").absoluteFile) { it.parentFile }
            .map { java.io.File(it, "protocol/fixtures/companion-status.json") }.first { it.isFile }.readText()
        for (scenario in listOf("legacy", "changed", "304", "foreign", "wrong frame", "bad hint",
                                "missing", "downgrade", "mismatch", "invalidate", "animation", "superseded",
                                "drop", "timeout", "stop", "background", "control", "switch", "burst")) {
            val host = "192.0.2.1"
            val identity = "88572117790C"
            var value = 112
            var revision = "00000001"
            var frames = 0
            var reads = 0
            var delayed = false
            val http = StubLocalHTTP { req ->
                val changed = value != 112
                val body = when (java.net.URL(req.url).path) {
                    "/api/display/frame" -> {
                        frames++
                        val headers = mutableMapOf("x-device-id" to identity, "etag" to frames.toString())
                        if (scenario != "legacy") {
                            assertEquals("1", req.headers["X-R"])
                            headers["x-r"] = revision
                        } else assertNull(req.headers["X-R"])
                        if (changed && scenario == "missing") headers.remove("x-r")
                        if (changed && scenario == "mismatch") headers["x-r"] = "bbbbbbbb"
                        if (changed && scenario == "wrong frame") headers["x-device-id"] = "ABCDEF123456"
                        if (changed && scenario == "bad hint") headers["x-r"] = "+0000012"
                        if (changed && scenario == "304") return@StubLocalHTTP LocalHttpResponse(304, byteArrayOf(), headers)
                        return@StubLocalHTTP LocalHttpResponse(200, ByteArray(768) {
                            if (it == 1) frames.toByte() else value.toByte()
                        }, headers)
                    }
                    "/api/debug" -> """{"mac":"0c:79:17:21:57:88"}"""
                    "/api/config" -> """{"brightness":77,"configuration_saved":true}"""
                    "/api/status" -> {
                        reads++
                        if (changed && scenario == "drop") throw java.io.IOException()
                        if (changed && scenario == "downgrade") return@StubLocalHTTP LocalHttpResponse(200, "{}".toByteArray())
                        if (changed && delayed) runCatching { kotlinx.coroutines.delay(5_000) }
                        val mac = if (changed && scenario == "foreign") "00:00:00:00:00:01" else "0c:79:17:21:57:88"
                        val token = if (scenario == "legacy") "" else ", \"reading_revision\": \"$revision\""
                        if (changed && scenario == "superseded") kotlinx.coroutines.delay(850)
                        fixture.replace("56:34:12:EF:CD:AB", mac).replace("112", value.toString())
                            .replace("\"v\": 1", "\"v\": 1$token")
                            .replace("\"valid\": true", "\"valid\": ${value > 0}")
                    }
                    else -> "{}"
                }
                LocalHttpResponse(200, body.toByteArray())
            }
            val network = LocalClockNetwork(http = http, probeHttp = http, hosts = { listOf(host) })
            val model = ClockCoordinator(transport = StubConnectionTransport(), localNetwork = network,
                scope = backgroundScope, nowMs = { testScheduler.currentTime })
            model.addLocalClock(network.probe(host)!!)
            val poller = LiveDisplayPoller(backgroundScope, http, { testScheduler.currentTime }, model)
            fun glucose() = model.state.value.status["glucose"].asIntOrNull()
            assertEquals(112, glucose())
            reads = 0
            model.resume()
            poller.start(host, identity)
            testScheduler.advanceTimeBy(400)
            assertEquals(0, reads)
            delayed = scenario in listOf("timeout", "stop", "background", "control", "switch")
            if (scenario != "animation") {
                revision = "0123abcd"
                value = if (scenario == "invalidate") 0 else 133
            }
            testScheduler.advanceTimeBy(300)
            assertEquals(112, glucose())
            testScheduler.runCurrent()
            assertFalse(model.state.value.busy)
            if (delayed) assertEquals(1, reads)
            when (scenario) {
                "stop" -> poller.stop()
                "background" -> { poller.stop(); model.suspend() }
                "control" -> model.stepDisplay("next")
                "superseded" -> revision = "0123abce"
                "switch" -> poller.start("192.0.2.2", "ABCDEF123456")
                "burst" -> repeat(50) {
                    revision = "%08x".format(it)
                    testScheduler.advanceTimeBy(350)
                }
            }
            when (scenario) {
                "legacy", "changed", "304" -> {
                    if (scenario != "304") assertEquals(133.toByte(), poller.state.value.rgb[0])
                    assertEquals(if (scenario == "legacy") 112 else 133, glucose())
                    testScheduler.advanceTimeBy(19_300)
                    assertEquals(if (scenario == "legacy") 112 else 133, glucose())
                    testScheduler.advanceTimeBy(1_000)
                    assertEquals(133, glucose())
                    assertEquals(60, frames)
                    assertEquals(if (scenario == "legacy") 1 else 2, reads)
                }
                "animation" -> {
                    testScheduler.advanceTimeBy(299_300)
                    assertEquals(858, frames)
                    assertEquals(14, reads) // Only heartbeats before t=300s.
                }
                "invalidate" -> {
                    assertEquals(0, glucose())
                    assertEquals(false, model.state.value.status["data_received"])
                }
                "burst" -> assertEquals(2, reads)
                else -> {
                    testScheduler.advanceTimeBy(6_000)
                    assertEquals(scenario, 112, glucose())
                    assertEquals(scenario, if (scenario in listOf("bad hint", "wrong frame", "missing")) 0 else 1, reads)
                    if (scenario != "background") assertTrue(model.state.value.sessionReady)
                }
            }
            poller.stop()
            model.suspend()
        }
    }

    @Test fun heartbeatRevalidatesCachedFrameImmediatelyAndReadsNewRevision() = runTest {
        val host = "192.0.2.1"
        val identity = "88572117790C"
        val fixture = generateSequence(java.io.File(".").absoluteFile) { it.parentFile }
            .map { java.io.File(it, "protocol/fixtures/companion-status.json") }.first { it.isFile }.readText()
            .replace("56:34:12:EF:CD:AB", "0c:79:17:21:57:88")
        var fullFrames = 0
        val http = StubLocalHTTP { req ->
            // The heartbeat snapshots the old reading at 20s. Pixels stay identical.
            val changed = testScheduler.currentTime >= 20_010
            val revision = if (changed) "00000002" else "00000001"
            val path = java.net.URL(req.url).path
            if (testScheduler.currentTime > 0 || path == "/api/display/frame") delay(20)
            val body = when (path) {
                "/api/display/frame" -> {
                    val headers = mapOf("x-device-id" to identity, "etag" to "v1", "x-r" to revision)
                    if (req.headers["If-None-Match"] == "v1") {
                        return@StubLocalHTTP LocalHttpResponse(304, byteArrayOf(), headers)
                    }
                    fullFrames++
                    return@StubLocalHTTP LocalHttpResponse(200, ByteArray(768), headers)
                }
                "/api/debug" -> """{"mac":"0c:79:17:21:57:88"}"""
                "/api/config" -> """{"brightness":77,"configuration_saved":true}"""
                "/api/status" -> fixture.replace("\"v\": 1", "\"v\": 1, \"reading_revision\": \"$revision\"")
                    .replace("112", if (changed) "145" else "112")
                else -> "{}"
            }
            LocalHttpResponse(200, body.toByteArray())
        }
        val network = LocalClockNetwork(http = http, probeHttp = http, hosts = { listOf(host) })
        val model = ClockCoordinator(StubConnectionTransport(), localNetwork = network,
            scope = backgroundScope, nowMs = { testScheduler.currentTime })
        model.addLocalClock(network.probe(host)!!)
        model.resume()
        val poller = LiveDisplayPoller(backgroundScope, http, { testScheduler.currentTime }, model)
        backgroundScope.launch { model.state.collect { poller.updateDashboard(it, host, identity) } }
        testScheduler.advanceTimeBy(20_010)
        assertFalse(model.state.value.needsSetup)
        assertTrue(model.state.value.checkingConnection)
        assertTrue(poller.state.value.live)
        testScheduler.advanceTimeBy(51)
        assertEquals(145, model.state.value.status["glucose"])
        testScheduler.advanceTimeBy(500)
        assertTrue(poller.state.value.live)
        assertEquals(1, fullFrames)
        model.suspend()
        testScheduler.runCurrent()
        assertFalse(poller.state.value.hasFrame)
    }

    @Test fun heartbeatRetentionIsBoundedAndRequiresTheSameVerifiedClock() = runTest {
        val host = "192.0.2.1"
        val identity = "88572117790C"
        val ready = ClockState(sessionReady = true, activeLink = ClockLink.LocalNetwork(host),
            selected = SavedClock(identity, "device", "Office"))
        val checking = ready.copy(busy = true, checkingConnection = true)
        var mac = "0c:79:17:21:57:88"
        val http = StubLocalHTTP { req ->
            when {
                req.url.endsWith("/api/debug") -> LocalHttpResponse(200, """{"mac":"$mac"}""".toByteArray())
                req.headers["If-None-Match"] == "v1" -> LocalHttpResponse(304, byteArrayOf())
                else -> LocalHttpResponse(200, ByteArray(768), mapOf("etag" to "v1"))
            }
        }
        val poller = LiveDisplayPoller(backgroundScope, http)
        fun update(state: ClockState) {
            poller.updateDashboard(state, host, identity)
            testScheduler.runCurrent()
        }
        update(ready)
        update(checking)
        testScheduler.advanceTimeBy(349)
        assertTrue(poller.state.value.live)
        update(checking)
        testScheduler.advanceTimeBy(2)
        assertFalse(poller.state.value.live)
        assertEquals(2, http.requests.size)
        mac = "00:00:00:00:00:01"
        update(ready)
        assertEquals("v1", http.requests[2].headers["If-None-Match"])
        assertFalse(poller.state.value.hasFrame)

        mac = "0c:79:17:21:57:88"
        val blockedStates = listOf(
            ready.copy(busy = true),
            checking.copy(settingsUpdatePhase = SettingsUpdatePhase.WAITING),
            checking.copy(updateMonitorActive = true),
            checking.copy(foreground = false),
            checking.copy(sessionReady = false),
            checking.copy(activeLink = ClockLink.Bluetooth),
            checking.copy(activeLink = ClockLink.LocalNetwork("192.0.2.2")),
            checking.copy(selected = SavedClock("ABCDEF123456", "other", "Kitchen")),
        )
        for (blocked in blockedStates) {
            poller.stop()
            update(ready)
            update(checking)
            assertTrue(poller.state.value.live)
            update(blocked)
            assertFalse(poller.state.value.live)
            if (!blocked.foreground || !blocked.sessionReady || blocked.activeLink != ready.activeLink ||
                blocked.selected != ready.selected) assertFalse(poller.state.value.hasFrame)
            val count = http.requests.size
            testScheduler.advanceTimeBy(500)
            assertEquals(count, http.requests.size)
            update(ready)
            assertNull(http.requests[count].headers["If-None-Match"])
        }
        poller.stop()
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
