package com.sugarclock.companion.core

import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.delay
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.withContext
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.EOFException
import java.io.IOException
import java.io.InputStream
import java.net.ConnectException
import java.net.NoRouteToHostException
import java.net.SocketException
import java.net.SocketTimeoutException

@OptIn(ExperimentalCoroutinesApi::class)
class LiveDisplayRecoveryTests {
    private val host = "192.0.2.1"
    private val identity = "88572117790C"
    private val ready = ClockState(sessionReady = true, activeLink = ClockLink.LocalNetwork(host),
        selected = SavedClock(identity, "device", "Office"))
    private val headers = mapOf("x-device-id" to identity, "etag" to "v1")
    private val good = LocalHttpResponse(200, ByteArray(768) { 1 }, headers)
    private val cached = LocalHttpResponse(304, byteArrayOf(), headers)

    private class Frames(val reply: suspend (Int) -> LocalHttpResponse) : LocalHTTP {
        val requests = mutableListOf<LocalHttpRequest>()
        override suspend fun send(request: LocalHttpRequest): LocalHttpResponse {
            requests.add(request)
            return reply(requests.size)
        }
    }

    @Test fun oneEarlyResetAdvancesOnlyTheNextConditionalGet() = runTest {
        val io = StandardTestDispatcher(testScheduler)
        val http = Frames { n ->
            delay(30)
            when (n) {
                1 -> good
                2 -> cached
                3 -> withContext(io) { throw SocketException("Connection reset by peer") }
                else -> good.copy(body = ByteArray(768) { 2 })
            }
        }
        val poller = LiveDisplayPoller(backgroundScope, http, { testScheduler.currentTime })
        poller.start(host, identity)
        testScheduler.advanceTimeBy(760 + 109)
        assertFalse(poller.state.value.live)
        assertTrue(poller.state.value.hasFrame)
        assertEquals(1, poller.state.value.rgb.first().toInt())
        testScheduler.advanceTimeBy(2)
        assertTrue(poller.state.value.live)
        assertEquals(2, poller.state.value.rgb.first().toInt())
        assertEquals(4, http.requests.size)
        assertEquals(http.requests[2], http.requests[3])
        assertEquals("v1", http.requests.last().headers["If-None-Match"])
        assertTrue(http.requests.all { it.method == "GET" && it.body == null && it.url == "http://$host/api/display/frame" })
        testScheduler.advanceTimeBy(349)
        assertEquals(4, http.requests.size)
        testScheduler.runCurrent()
        assertEquals(5, http.requests.size)
    }

    @Test fun repeatedDropsClearPixelsAndBackOffEvenAfterAnInterveningGoodFrame() = runTest {
        val starts = mutableListOf<Long>()
        val http = Frames { n ->
            starts.add(testScheduler.currentTime)
            if (n == 1 || n == 4 || n == 6 || n == 8) good else throw EOFException()
        }
        val poller = LiveDisplayPoller(backgroundScope, http, { testScheduler.currentTime })
        poller.start(host, identity)
        testScheduler.advanceTimeBy(401)
        assertFalse(poller.state.value.hasFrame)
        testScheduler.advanceTimeBy(5_400)
        assertEquals(listOf(0L, 350L, 400L, 1900L, 2250L, 3750L, 4100L, 5600L), starts)
        assertNull(http.requests[3].headers["If-None-Match"])
        testScheduler.advanceTimeBy(1_650)
        assertEquals(listOf(5950L, 7450L), starts.takeLast(2))
    }

    @Test fun alternatingLossesGetOnlyOneFastRetryEvenAcrossHeartbeatPauses() = runTest {
        val starts = mutableListOf<Long>()
        val http = Frames { n ->
            starts.add(testScheduler.currentTime)
            delay(30)
            if (n % 2 == 0) throw SocketException("connection reset")
            good
        }
        val poller = LiveDisplayPoller(backgroundScope, http, { testScheduler.currentTime })
        poller.updateDashboard(ready, host, identity)
        repeat(3) {
            testScheduler.advanceTimeBy(19_960)
            poller.updateDashboard(ready.copy(busy = true, checkingConnection = true), host, identity)
            testScheduler.advanceTimeBy(40)
            poller.updateDashboard(ready, host, identity)
        }
        assertEquals(listOf(0L, 380L, 460L), starts.take(3))
        assertEquals(1, starts.zipWithNext().count { (a, b) -> b - a == 80L })
        poller.stop()
    }

    @Test fun rearmingRequiresAnUnbrokenRunOfVerifiedFramesOrConditionalReplies() = runTest {
        for (count in listOf(31, 32)) {
            val starts = mutableListOf<Long>()
            val http = Frames { n ->
                starts.add(testScheduler.currentTime)
                when (n) {
                    1, 3 -> good
                    2, 3 + count -> throw EOFException()
                    else -> cached
                }
            }
            val poller = LiveDisplayPoller(backgroundScope, http, { testScheduler.currentTime })
            poller.start(host, identity)
            val untilLoss = 400L + 350L * count
            val nextLoss = testScheduler.currentTime + untilLoss
            testScheduler.advanceTimeBy(untilLoss + 51)
            assertEquals(if (count == 32) nextLoss + 50 else nextLoss, starts.last())
            assertEquals("v1", http.requests.last().headers["If-None-Match"])
            poller.stop()
        }
    }

    @Test fun healthyFramesAndCacheHitsKeepTheirOriginalCadence() = runTest {
        for (response in listOf(good, cached)) {
            val http = Frames { n ->
                delay(30)
                if (n == 1) good else response
            }
            val poller = LiveDisplayPoller(backgroundScope, http, { testScheduler.currentTime })
            poller.start(host, identity)
            testScheduler.advanceTimeBy(380L * 200)
            assertEquals(200, http.requests.size)
            assertTrue(poller.state.value.live)
            poller.stop()
        }
    }

    @Test fun aDifferentClockAtTheSameAddressMustEarnItsOwnFirstRetry() = runTest {
        val secondId = "ABCDEF123456"
        val second = good.copy(headers = mapOf("x-device-id" to secondId, "etag" to "v2"))
        val http = Frames { n ->
            when (n) {
                1, 3 -> good
                2, 4, 6 -> throw EOFException()
                else -> second
            }
        }
        val poller = LiveDisplayPoller(backgroundScope, http, { testScheduler.currentTime })
        poller.start(host, identity)
        testScheduler.advanceTimeBy(401)
        assertEquals(3, http.requests.size)
        poller.start(host, secondId)
        testScheduler.advanceTimeBy(1_500)
        assertEquals(4, http.requests.size)
        assertNull(http.requests.last().headers["If-None-Match"])
        assertFalse(poller.state.value.hasFrame)
        testScheduler.advanceTimeBy(401)
        assertEquals(7, http.requests.size)
        assertEquals("v2", http.requests.last().headers["If-None-Match"])
        assertTrue(poller.state.value.live)
    }

    @Test fun coldSlowPermanentMalformedAndUnverifiedReadsKeepNormalBackoff() = runTest {
        for (case in listOf("cold", "204", "slow", "refused", "route", "timeout", "generic", "permission",
                "status", "short", "broken body", "foreign", "legacy failure")) {
            val http = Frames { n ->
                when {
                    case == "cold" -> throw SocketException("connection reset")
                    n == 1 -> good
                    case == "204" && n == 2 -> LocalHttpResponse(204, byteArrayOf(), headers)
                    case == "slow" -> { delay(250); throw SocketException("connection reset") }
                    case == "refused" -> throw ConnectException()
                    case == "route" -> throw NoRouteToHostException()
                    case == "timeout" -> throw SocketTimeoutException()
                    case == "generic" -> throw IOException()
                    case == "permission" -> throw SocketException("Permission denied")
                    case == "status" -> good.copy(statusCode = 503)
                    case == "short" -> good.copy(body = ByteArray(767))
                    case == "broken body" -> {
                        val body = LocalHttpRequest("GET", "http://$host/api/display/frame").readResponseBody {
                            object : InputStream() {
                                override fun read(): Int = throw SocketException("connection reset")
                            }
                        }
                        good.copy(body = body)
                    }
                    case == "foreign" -> good.copy(headers = mapOf("x-device-id" to "ABCDEF123456"))
                    case == "legacy failure" && n == 2 -> good.copy(headers = emptyMap())
                    else -> throw EOFException()
                }
            }
            val poller = LiveDisplayPoller(backgroundScope, http, { testScheduler.currentTime })
            poller.start(host, identity)
            testScheduler.advanceTimeBy(1_500)
            val expected = when (case) {
                "cold" -> 1
                "204", "legacy failure" -> 3
                else -> 2
            }
            assertEquals(case, expected, http.requests.size)
            assertFalse(case, poller.state.value.live)
            if (case in listOf("foreign", "legacy failure", "cold")) assertFalse(case, poller.state.value.hasFrame)
            poller.stop()
        }
    }

    @Test fun pendingRetryCannotCrossStopSwitchOrHeartbeat() = runTest {
        for (case in listOf("stop", "background", "switch", "heartbeat")) {
            val http = Frames { if (it == 1) good else throw SocketException("connection reset") }
            val poller = LiveDisplayPoller(backgroundScope, http, { testScheduler.currentTime })
            poller.updateDashboard(ready, host, identity)
            testScheduler.advanceTimeBy(375)
            assertEquals(2, http.requests.size)
            when (case) {
                "stop" -> poller.stop()
                "background" -> poller.updateDashboard(ready.copy(foreground = false), host, identity)
                "switch" -> poller.start(host, "ABCDEF123456")
                else -> poller.updateDashboard(ready.copy(checkingConnection = true, busy = true), host, identity)
            }
            testScheduler.advanceTimeBy(100)
            assertEquals(case, if (case == "switch") 3 else 2, http.requests.size)
            if (case == "switch") assertNull(http.requests.last().headers["If-None-Match"])
            if (case == "heartbeat") {
                poller.updateDashboard(ready, host, identity)
                testScheduler.advanceTimeBy(500)
                assertEquals(3, http.requests.size)
            }
            poller.stop()
        }
    }

    @Test fun heartbeatCannotLendRetainedPixelsToANewPollJob() = runTest {
        val http = Frames { if (it == 1) good else throw EOFException() }
        val poller = LiveDisplayPoller(backgroundScope, http, { testScheduler.currentTime })
        poller.updateDashboard(ready, host, identity)
        testScheduler.runCurrent()
        poller.updateDashboard(ready.copy(checkingConnection = true, busy = true), host, identity)
        assertTrue(poller.state.value.live)
        poller.updateDashboard(ready, host, identity)
        testScheduler.advanceTimeBy(1_500)
        assertEquals(2, http.requests.size)
        assertFalse(poller.state.value.live)
        assertTrue(poller.state.value.hasFrame)
    }

    @Test fun cancelledRecoveryCannotPublishEvenWhenTransportReturnsAfterSwitch() = runTest {
        val http = Frames { n ->
            when (n) {
                1 -> good
                2 -> throw EOFException()
                3 -> {
                    runCatching { delay(1_000) }
                    good.copy(body = ByteArray(768) { 2 })
                }
                else -> throw EOFException()
            }
        }
        val poller = LiveDisplayPoller(backgroundScope, http, { testScheduler.currentTime })
        poller.start(host, identity)
        testScheduler.advanceTimeBy(410)
        assertEquals(3, http.requests.size)
        poller.start("192.0.2.2", identity)
        testScheduler.advanceTimeBy(1_100)
        assertFalse(poller.state.value.live)
        assertFalse(poller.state.value.hasFrame)
        assertEquals(0, poller.state.value.rgb.first().toInt())
        assertNull(http.requests.last().headers["If-None-Match"])
    }

    @Test fun recoveryStillVerifiesHeaderAndLegacyMacBeforePublishing() = runTest {
        for (legacy in listOf(false, true)) {
            val http = Frames { n ->
                when (n) {
                    1 -> good
                    2 -> throw SocketException("connection reset")
                    3 -> good.copy(body = ByteArray(768) { 2 }, headers =
                        if (legacy) emptyMap() else mapOf("x-device-id" to "ABCDEF123456"))
                    else -> LocalHttpResponse(200, """{"mac":"00:00:00:00:00:01"}""".toByteArray())
                }
            }
            val poller = LiveDisplayPoller(backgroundScope, http, { testScheduler.currentTime })
            poller.start(host, identity)
            testScheduler.advanceTimeBy(401)
            assertFalse(poller.state.value.hasFrame)
            assertFalse(poller.state.value.live)
            assertEquals(1, poller.state.value.rgb.first().toInt())
            assertEquals(if (legacy) 4 else 3, http.requests.size)
            if (legacy) assertTrue(http.requests.last().url.endsWith("/api/debug"))
            poller.stop()
        }
    }
}
