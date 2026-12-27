package com.sugarclock.companion.core

import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.delay
import kotlinx.coroutines.test.currentTime
import kotlinx.coroutines.test.runTest
import org.junit.Test
import java.net.SocketException

@OptIn(ExperimentalCoroutinesApi::class)
class FrameBench {
    @Test fun intermittentLoss() = runTest {
        for (pattern in listOf("alt", "out", "healthy")) {
            var calls = 0
            val http = object : LocalHTTP {
                override suspend fun send(request: LocalHttpRequest): LocalHttpResponse {
                    check(request.url.endsWith("/api/display/frame"))
                    val n = ++calls
                    delay(30)
                    if ((pattern == "alt" && n % 2 == 0) || (pattern == "out" && n > 1)) {
                        throw SocketException("connection reset")
                    }
                    return LocalHttpResponse(
                        200, ByteArray(768) { 1 },
                        mapOf("x-device-id" to "ABCDEF123456", "etag" to n.toString())
                    )
                }
            }
            val poller = LiveDisplayPoller(this, http, { currentTime })
            poller.start("clock.invalid", "ABCDEF123456")
            delay(30_000)
            poller.stop()
            check(calls > 1)
            println("FRAME ms=30 pattern=$pattern requests=$calls")
        }
    }

    @Test fun afterLoss() = runTest {
        for (ms in listOf(10L, 30L, 50L, 300L)) for (lost in listOf(true, false)) {
            var start = 0L
            var calls = 0
            val http = object : LocalHTTP {
                override suspend fun send(request: LocalHttpRequest): LocalHttpResponse {
                    check(request.url.endsWith("/api/display/frame"))
                    if (++calls == 2) start = currentTime
                    delay(ms)
                    if (lost && calls == 2) throw SocketException("connection reset")
                    return LocalHttpResponse(
                        200, ByteArray(768) { if (calls == 1) 1 else 2 },
                        mapOf("x-device-id" to "ABCDEF123456", "etag" to calls.toString())
                    )
                }
            }
            val poller = LiveDisplayPoller(this, http, { currentTime })
            poller.start("clock.invalid", "ABCDEF123456")
            try {
                val end = currentTime + 4500
                while (poller.state.value.rgb.first().toInt() != 2 && currentTime < end) delay(1)
                check(poller.state.value.rgb.first().toInt() == 2)
                println("FRAME ms=$ms lost=$lost elapsed=${currentTime - start} calls=$calls")
            } finally {
                poller.stop()
            }
        }
    }
}
