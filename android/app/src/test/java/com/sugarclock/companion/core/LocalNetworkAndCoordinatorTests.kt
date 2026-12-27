package com.sugarclock.companion.core

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.ExperimentalCoroutinesApi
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
    val helloIndices get() = requests.indices.filter { "X-SugarClock-Hello" in requests[it].headers }

    override suspend fun send(request: LocalHttpRequest): LocalHttpResponse {
        if ("X-SugarClock-Hello" in request.headers) {
            assertEquals("GET", request.method)
            assertTrue(request.url.endsWith("/api/debug"))
            assertEquals("1", request.headers["X-SugarClock-Hello"])
            assertEquals("no-cache", request.headers["Cache-Control"])
        }
        val identityRead = request.method == "GET" && request.url.endsWith("/api/debug")
        assertEquals(if (identityRead) "1" else null, request.headers["X-SugarClock-Identity"])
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
        var legacy = true
        val http = StubLocalHTTP { req ->
            val path = req.url.substringAfter("192.168.1.50")
            val json = when (path) {
                "/api/debug" -> if (legacy) mapOf("mac" to activeMac, "free_heap" to 160_000) else mapOf("mac" to activeMac)
                "/api/status" -> mapOf("firmware_version" to "0.3.6", "wifi_connected" to true, "glucose" to 118, "valid" to true)
                "/api/config" -> rawConfig
                else -> emptyMap<String, Any?>()
            }
            LocalHttpResponse(200, JsonCodec.encodeSorted(json).toByteArray())
        }
        assertEquals("88572117790C", LocalClockNetwork.probeHost("192.168.1.50", http)?.identity)
        legacy = false
        val client = LocalNetworkClockClient("192.168.1.50", http, expecting = "88572117790C")
        val hello = client.request("hello")
        assertEquals("88572117790C", hello["device_id"])
        client.request("settings.get")

        // Now another clock takes the same IP -> must reject save!
        activeMac = "aa:bb:cc:dd:ee:ff"
        try {
            client.save(mapOf("brightness" to 50))
            fail("Expected disconnect on MAC mismatch")
        } catch (_: ClockError.Disconnected) {}
        assertEquals(
            listOf("status", "debug", "debug", "status", "debug", "config", "debug", "debug"),
            http.requests.map { it.url.substringAfter("/api/") },
        )
        assertTrue(http.requests.all { it.method == "GET" })
        assertEquals(listOf(2), http.helloIndices)
    }

    // Captured from handle_debug with the inputs in tests/test_debug_identity.cpp.
    private val helloJson = """{"hello":1,"mac":"56:34:12:EF:CD:AB","firmware_version":"0.3.7","hardware":"ulanzi-tc001-esp32-4mb","device_name":"Clock \"A\" ☀"}"""
    private val helloHost = "192.168.1.250"
    private val helloId = "ABCDEF123456"

    @Test
    fun oneGetHelloReadsFreshMetadataAndNeverAuthorizesLaterOperations() = runTest {
        var reply = helloJson
        var drop = false
        val http = StubLocalHTTP { req ->
            if (drop) throw java.net.SocketTimeoutException()
            val json = if (req.url.endsWith("/api/config")) """{"brightness":77}""" else reply
            LocalHttpResponse(200, json.encodeToByteArray())
        }
        val client = LocalNetworkClockClient(helloHost, http)
        val first = client.request("hello")
        assertEquals(helloId, first["device_id"])
        assertEquals("SugarClock-ABCDEF", first["name"])
        assertEquals("Clock \"A\" ☀", first["device_name"])
        assertEquals("0.3.7", first["firmware"])
        assertEquals("ulanzi-tc001-esp32-4mb", first["hardware"])
        assertEquals("wifi", first["transport"])
        assertEquals(helloHost, first["host"])
        assertEquals(1, http.requests.size)

        drop = true
        assertEquals(ClockError.Timeout, runCatching { client.request("hello") }.exceptionOrNull())
        drop = false
        reply = """{"hello":1,"mac":"56:34:12:EF:CD:AB","firmware_version":"0.3.8","hardware":"ulanzi-tc001-esp32-4mb","device_name":""}"""
        val next = client.request("hello")
        assertEquals("0.3.8", next["firmware"])
        assertFalse("device_name" in next)

        reply = helloJson.replace("CD:AB", "CD:AA")
        assertEquals(ClockError.Disconnected, runCatching { client.request("hello") }.exceptionOrNull())
        reply = """{"mac":"56:34:12:EF:CD:AB"}"""
        client.request("settings.get")
        reply = """{"mac":"56:34:12:EF:CD:AA"}"""
        assertEquals(ClockError.Disconnected, runCatching { client.request("settings.get") }.exceptionOrNull())
        assertEquals(ClockError.Disconnected, runCatching { client.save(mapOf("brightness" to 10)) }.exceptionOrNull())
        assertEquals(
            listOf("debug", "debug", "debug", "debug", "config", "debug", "config", "debug", "debug"),
            http.requests.map { it.url.substringAfter("/api/") },
        )
        assertTrue(http.requests.all { it.method == "GET" })
        assertEquals(listOf(0, 1, 2, 3), http.helloIndices)
    }

    @Test
    fun badHelloCannotDowngradeToStatusOrReplaceAPin() = runTest {
        val valid = JsonCodec.decodeObject(helloJson)
        val badFields = listOf(
            "mac" to "56:34:12:EF:CD:AA", "mac" to null, "mac" to "56:34:12:EF:CD:+1",
            "hello" to null, "hello" to true, "hello" to "1", "hello" to 2,
            "hardware" to "other", "device_name" to false,
            "firmware_version" to "  ", "firmware_version" to 7,
        )
        val invalid = badFields.map { JsonCodec.encodeSorted(valid + it) } +
            listOf("mac", "device_name", "hardware", "firmware_version").map { JsonCodec.encodeSorted(valid - it) } +
            listOf(
                "", "{", "$helloJson{}", "$helloJson\u0000", helloJson.dropLast(1) + ",}",
                helloJson.replace("Clock", "\\uD800"),
                helloJson.replace("\"hello\":1", "hello:1"),
                helloJson.replace("\"hello\":1", "\"hello\":1.0"),
                helloJson.replace("\"hello\":1", "\"hello\":2,\"he\\u006clo\":1"),
                helloJson.replace("\"mac\":", "\"mac\":\"56:34:12:EF:CD:AA\",\"mac\":"),
            )
        val badUtf8 = helloJson.encodeToByteArray().also { it[helloJson.indexOf("Clock")] = 0xFF.toByte() }
        val replies = invalid.map { LocalHttpResponse(200, it.encodeToByteArray()) } +
            LocalHttpResponse(200, badUtf8) +
            listOf(206, 302, 503).map { LocalHttpResponse(it, helloJson.encodeToByteArray()) }
        for (reply in replies) {
            val http = StubLocalHTTP { reply }
            assertNull(LocalClockNetwork(http).connect(helloHost, helloId))
            assertEquals(listOf("http://$helloHost/api/debug"), http.requests.map { it.url })
        }
        assertNull(LocalClockIdentity.identityFromMAC("56:34:12:EF:CD:+1"))
        assertNull(LocalClockIdentity.identityFromMAC("56:34:12:EF:CD:１２"))
    }

    @Test
    fun slowHelloAndBothLegacyShapesKeepTheOriginalTimeoutAndIdentityChecks() = runTest {
        val compact = """{"mac":"56:34:12:EF:CD:AB"}"""
        val diagnostics = """{"mac":"56:34:12:EF:CD:AB","free_heap":160000,"last_http_code":200}"""
        for (debug in listOf(helloJson, compact, diagnostics)) {
            val legacy = debug != helloJson
            for (changed in listOf(false, true)) {
                val http = StubLocalHTTP { req ->
                    kotlinx.coroutines.delay(450)
                    val body = when {
                        req.url.endsWith("/api/status") -> """{"firmware_version":"0.3.6","glucose":112,"device_name":null}"""
                        "X-SugarClock-Hello" in req.headers && legacy -> debug
                        changed -> debug.replace("CD:AB", "CD:AA")
                        else -> debug
                    }
                    LocalHttpResponse(200, body.encodeToByteArray())
                }
                val result = LocalClockNetwork(http).connect(helloHost, helloId)
                if (changed) {
                    assertNull(result)
                } else {
                    assertEquals(if (legacy) "0.3.6" else "0.3.7", result!!.second["firmware"])
                    assertEquals(6_000L, result.first.requestTimeoutMs)
                }
                assertTrue(http.requests.all { it.timeoutMs == 2_500 })
                assertEquals(listOf(0), http.helloIndices)
                assertEquals(
                    if (legacy) listOf("debug", "status", "debug") else listOf("debug"),
                    http.requests.map { it.url.substringAfter("/api/") },
                )
            }
        }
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
