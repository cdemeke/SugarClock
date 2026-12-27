package com.sugarclock.companion.core

import java.io.EOFException
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.io.InterruptedIOException
import java.net.ConnectException
import java.net.HttpURLConnection
import java.net.ProtocolException
import java.net.SocketException
import java.net.SocketTimeoutException
import java.net.URL
import java.net.UnknownHostException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.yield
import org.junit.Assert.*
import org.junit.Test

class CompanionStatusTests {
    private val mac = "56:34:12:EF:CD:AB"
    private val other = "00:00:00:00:00:01"
    private val fixture = generateSequence(File(".").absoluteFile) { it.parentFile }
        .map { File(it, "protocol/fixtures/companion-status.json") }.first { it.isFile }.readText()

    private class StatusHttp(
        val replies: List<String>,
        val error: IOException? = null,
        val slow: Boolean = false,
    ) : LocalHTTP {
        val paths = mutableListOf<String>()
        override suspend fun send(request: LocalHttpRequest): LocalHttpResponse {
            val url = URL(request.url)
            assertEquals("GET", request.method)
            assertNull(url.query)
            if (url.path == "/api/status") {
                assertEquals("1", request.headers["X-SugarClock-Status"])
                assertEquals("no-cache", request.headers["Cache-Control"])
            } else {
                assertNull(request.headers["X-SugarClock-Status"])
            }
            paths.add(url.path)
            if (error != null) throw error
            if (slow) runCatching { delay(2_000) } // Simulate a late success after cancellation.
            return LocalHttpResponse(200, replies[paths.lastIndex].toByteArray())
        }
    }

    private fun client(http: LocalHTTP) = LocalNetworkClockClient("192.0.2.1", http, "ABCDEF123456")

    private suspend fun expectFailure(client: LocalNetworkClockClient, expected: ClockError) {
        try {
            client.request("status.get", emptyMap())
            fail("Expected $expected")
        } catch (error: ClockError) {
            assertEquals(expected, error)
        }
    }

    @Test fun sameStatusAsAllElevenLegacyReads() = runTest {
        val clock = JsonCodec.decodeObject(fixture).toMutableMap()
        val snapshot = clock.remove("companion").asStringMapOrNull()!!
        val wifi = snapshot["wifi"].asStringMapOrNull()!! - "network_saved" + ("ssid" to "lab")
        val debug = JsonCodec.encodeSorted(mapOf("mac" to mac))
        val replies = listOf(
            JsonCodec.encodeSorted(clock), debug, JsonCodec.encodeSorted(wifi), debug,
            """{"configuration_saved":false}""", debug, JsonCodec.encodeSorted(snapshot["ota"].asStringMapOrNull()!!),
            debug, JsonCodec.encodeSorted(snapshot["glucose_result"].asStringMapOrNull()!!), debug, debug,
        )
        val legacy = StatusHttp(replies)
        val fast = StatusHttp(listOf(fixture))
        val old = client(legacy).request("status.get", emptyMap())
        val new = client(fast).request("status.get", emptyMap())
        assertEquals(old, new)
        val status = new["status"].asStringMapOrNull()!!
        assertEquals(3000.0, status["data_age_ms"])
        assertEquals("failed_save", status["trial"])
        assertEquals(false, status["configuration_saved"])
        assertEquals(true, status["ota"].asStringMapOrNull()!!["request_pending"])
        assertEquals(listOf("/api/status"), fast.paths)
        assertEquals(listOf(
            "/api/status", "/api/debug", "/api/wifi/status", "/api/debug", "/api/config", "/api/debug",
            "/api/ota/status", "/api/debug", "/api/test/glucose/result", "/api/debug", "/api/debug",
        ), legacy.paths)
        val swapped = StatusHttp(replies.dropLast(1) + debug.replace(mac, other))
        expectFailure(client(swapped), ClockError.Disconnected)
        val unknown = replies.toMutableList().apply { this[4] = "{}"; this[6] = "{}" }
        val unconfirmed = client(StatusHttp(unknown)).request("status.get", emptyMap())["status"].asStringMapOrNull()!!
        assertEquals(false, unconfirmed["configuration_saved"])
        assertEquals(true, unconfirmed["ota"].asStringMapOrNull()!!["request_pending"])
    }

    @Test fun freshEvidenceAndPinnedIdentityOnEveryRead() = runTest {
        val changed = fixture.replace("\"configuration_saved\": false", "\"configuration_saved\": true")
        val http = StatusHttp(listOf(fixture, changed, fixture.replace(mac, other), fixture))
        val client = LocalNetworkClockClient("192.0.2.1", http)
        for (saved in listOf(false, true)) {
            val status = client.request("status.get", emptyMap())["status"].asStringMapOrNull()!!
            assertEquals(saved, status["configuration_saved"])
        }
        expectFailure(client, ClockError.Disconnected)
        client.request("status.get", emptyMap())
        assertEquals(List(4) { "/api/status" }, http.paths)
    }

    @Test fun invalidSnapshotsNeverDowngrade() = runTest {
        for (bad in listOf(other, ":$mac", "+6:34:12:EF:CD:AB")) {
            val http = StatusHttp(listOf(fixture.replace(mac, bad)))
            expectFailure(client(http), ClockError.Disconnected)
            assertEquals(1, http.paths.size)
        }
        for (bad in listOf(
            fixture.replace("\"v\": 1", "\"v\": true"), fixture.replace("\"valid\": true", "\"valid\": 1"),
            fixture.replace("failed_save", "bad"), """{"companion":null}""", fixture.take(60), "", fixture + "{}",
        ) + listOf("configuration_saved", "request_pending", "request_failed", "glucose_result", "wifi_rssi",
            "data_age_sec", "dns", "network_saved", "pending_verification").map { fixture.replace(it, "missing") }) {
            val http = StatusHttp(listOf(bad))
            expectFailure(client(http), ClockError.Malformed)
            assertEquals(1, http.paths.size)
        }
    }

    @Test fun onlyEarlyTransportLossAllowsOneExtraHintPerWindow() = runTest {
        for ((error, expected) in listOf(
            IOException() to 2, EOFException() to 2, SocketException() to 2,
            IOException(EOFException()) to 2,
            SocketTimeoutException() to 1, InterruptedIOException() to 1,
            IOException(SocketTimeoutException()) to 1, ConnectException() to 1,
            ProtocolException() to 1, UnknownHostException() to 1,
        )) {
            val http = StatusHttp(emptyList(), error)
            val client = client(http)
            var previous: Job? = null
            suspend fun frame(ms: Long) {
                val job = client.readChangedStatus(this@runTest, "0123abcd", ms, previous) { fail() }
                if (job != null) {
                    previous = job
                    job.join()
                }
            }
            frame(0)
            frame(350)
            frame(700)
            frame(9_999)
            assertEquals(error.toString(), expected, http.paths.size)
            frame(10_000)
            frame(11_501) // Too late for a second opportunity.
            assertEquals(error.toString(), expected + 1, http.paths.size)
        }
    }

    @Test fun httpAdapterOnlyRetriesLossBeforeTheResponseCode() = runBlocking {
        for ((code, failure, expected) in listOf(
            Triple(null, EOFException(), 2),
            Triple(null, SocketException(), 2),
            Triple(null, IOException(), 1),
            Triple(null, SocketTimeoutException(), 1),
            Triple(200, EOFException(), 1),
            Triple(503, SocketException(), 1),
        )) {
            var requests = 0
            var bodyReads = 0
            val http = HttpUrlLocalHTTP(openConnection = { url ->
                assertEquals("/api/status", url.path)
                requests++
                object : HttpURLConnection(url) {
                    override fun connect() {}
                    override fun disconnect() {}
                    override fun usingProxy() = false
                    override fun getResponseCode(): Int = code ?: throw failure
                    override fun getInputStream() = brokenBody(200)
                    override fun getErrorStream() = brokenBody(503)

                    private fun brokenBody(expectedCode: Int): InputStream {
                        assertEquals(expectedCode, code)
                        return object : InputStream() {
                            override fun read(): Int {
                                bodyReads++
                                throw failure
                            }
                        }
                    }
                }
            })
            val client = client(http)
            var previous: Job? = null
            repeat(3) { index ->
                client.readChangedStatus(this, "0123abcd", index * 350L, previous) { fail() }?.let {
                    previous = it
                    it.join()
                }
            }
            assertEquals("HTTP $code, $failure", expected, requests)
            assertEquals(if (code == null) 0 else 1, bodyReads)
        }
    }

    @Test fun timeoutDropAndLateResponseAfterCancellation() = runTest {
        for ((error, expected) in listOf(SocketTimeoutException() to ClockError.Timeout, IOException() to ClockError.Disconnected)) {
            val http = StatusHttp(emptyList(), error)
            expectFailure(client(http), expected)
            assertEquals(1, http.paths.size)
        }
        val http = StatusHttp(listOf(fixture), slow = true)
        val task = async { client(http).request("status.get", emptyMap()) }
        yield()
        assertEquals(1, http.paths.size)
        task.cancel()
        try {
            task.await()
            fail("Published after cancellation")
        } catch (_: CancellationException) {}
        assertEquals(1, http.paths.size)
    }
}
