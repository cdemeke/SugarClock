package com.sugarclock.companion.core

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.async
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Holds one reply like the clock's mailbox: it can be pushed, and read from any
 * offset. [deliver] changes which pushed pieces reach the app.
 */
private class PushingClock(
    private val capabilities: List<String> = listOf("settings.patch", "response.stream"),
    private val canSubscribe: Boolean = true,
) : ClockTransport {
    override val packetLimit = 20
    var deliver: (List<ByteArray>) -> List<ByteArray> = { it }
    val commands = ArrayList<Map<String, Any?>>()
    val offsets = ArrayList<Int>()
    var subscriptions = 0
    var reads = 0
    var saves = 0
    private var incoming = ByteArray(0)
    private var reply = ByteArray(0)
    private var replyId = 0
    private var offset = 0
    private val queue = ArrayDeque<ByteArray>()

    override suspend fun write(packet: ByteArray) {
        val frame = Frame.parse(packet)
        if (frame.flags == 2) {
            offsets.add(frame.offset)
            offset = frame.offset
            return
        }
        incoming = if (frame.offset == 0) frame.payload else incoming + frame.payload
        if (incoming.size != frame.total) return
        val command = JsonCodec.decodeObject(incoming.toString(Charsets.UTF_8))
        commands.add(command)
        val response = mutableMapOf<String, Any?>("v" to 1, "id" to frame.id, "state" to "applied")
        when (command["op"]) {
            "hello" -> response["capabilities"] = capabilities
            "settings.patch" -> {
                saves += 1
                response["saved"] = true
            }
            else -> response["settings"] = mapOf("brightness" to 77, "name" to "x".repeat(90))
        }
        reply = JsonCodec.encodeSorted(response).toByteArray(Charsets.UTF_8)
        replyId = frame.id
        offset = 0
        if (command["stream"] == true) {
            queue.addAll(
                deliver(
                    Frame.split(reply, id = replyId, packetLimit = packetLimit).map {
                        Frame(flags = 1, id = it.id, offset = it.offset, total = it.total, payload = it.payload).toByteArray()
                    }
                )
            )
        }
    }

    override suspend fun read(): ByteArray {
        reads += 1
        val end = minOf(reply.size, offset + packetLimit - 8)
        return Frame(flags = 1, id = replyId, offset = offset, total = reply.size, payload = reply.copyOfRange(offset, end))
            .toByteArray()
    }

    val lastPiece get() = (reply.size - 1) / (packetLimit - 8) * (packetLimit - 8)

    override suspend fun subscribe(): Boolean {
        subscriptions += 1
        return canSubscribe
    }

    override fun discardPushed() = queue.clear()
    var onStall: () -> Unit = {}
    var closed = false
    override suspend fun pushed(timeoutMs: Long): ByteArray? {
        if (queue.isEmpty()) onStall()
        return queue.removeFirstOrNull()
    }

    override fun close() {
        closed = true
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class PushedReplyTests {
    private suspend fun ready(clock: PushingClock): ClockClient {
        val client = ClockClient(transport = clock)
        client.request("hello")
        clock.reads = 0
        clock.offsets.clear()
        return client
    }

    private fun brightness(response: Map<String, Any?>): Int? =
        response["settings"].asStringMapOrNull()?.get("brightness").asIntOrNull()

    @After
    fun restoreMain() = Dispatchers.resetMain()

    @Test
    fun pushedReplyNeedsNoReadsOrOffsets() = runTest {
        val clock = PushingClock()
        val client = ready(clock)
        assertNull(clock.commands[0]["stream"]) // hello is always read.
        assertEquals(77, brightness(client.request("settings.get")))
        assertEquals(true, clock.commands[1]["stream"])
        assertEquals(0, clock.reads)
        assertTrue(clock.offsets.isEmpty())
        assertEquals(1, clock.subscriptions)
    }

    @Test
    fun olderClockAndRefusedSubscriptionKeepReading() = runTest {
        val old = PushingClock(capabilities = listOf("settings.patch"))
        val refused = PushingClock(canSubscribe = false)
        for ((clock, subscriptions) in listOf(old to 0, refused to 1)) {
            val client = ready(clock)
            assertEquals(77, brightness(client.request("settings.get")))
            assertEquals(subscriptions, clock.subscriptions)
            assertNull(clock.commands[1]["stream"])
            assertTrue(clock.reads > 1)
        }
    }

    @Test
    fun damagedPushFallsBackToReadingWithoutRepeatingTheSave() = runTest {
        val damage = listOf<Triple<String, Int, (List<ByteArray>) -> List<ByteArray>>>(
            Triple("nothing arrives", 12) { emptyList() },
            Triple("stops part-way", 24) { it.take(2) },
            Triple("one missing", 24) { it.take(2) + it.drop(3) },
            Triple("first missing", 36) { it.drop(1) },
            Triple("unreadable", 12) { listOf(it[0], byteArrayOf(9)) + it.drop(2) },
        )
        for ((name, resume, deliver) in damage) {
            val clock = PushingClock()
            val client = ready(clock)
            clock.deliver = deliver
            client.save(mapOf("brightness" to 77))
            assertEquals(name, 1, clock.saves)
            assertEquals(name, 2, clock.commands.size)
            assertTrue(name, clock.reads > 0)
            assertEquals(name, resume, clock.offsets.first()) // Continues; keeps pieces already received.
            // The next request pushes again and ignores anything left over.
            clock.deliver = { it }
            clock.reads = 0
            assertEquals(name, 77, brightness(client.request("settings.get")))
            assertEquals(name, 0, clock.reads)
        }
    }

    @Test
    fun onlyMissingPiecesAndTheLastOneAreRead() = runTest {
        val cases = listOf<Triple<String, List<Int>, (List<ByteArray>) -> List<ByteArray>>>(
            Triple("one lost", listOf(36)) { it.take(3) + it.drop(4) },
            Triple("two lost", listOf(12, 60)) { it.filterIndexed { i, _ -> i != 1 && i != 5 } },
            Triple("lost, then the end never comes", listOf(36)) { (it.take(3) + it.drop(4)).dropLast(1) },
        )
        for ((name, missing, deliver) in cases) {
            val clock = PushingClock()
            val client = ready(clock)
            clock.deliver = deliver
            assertEquals(name, 77, brightness(client.request("settings.get")))
            // Reading the last piece is how the clock learns the reply is finished.
            assertEquals(name, missing + clock.lastPiece, clock.offsets)
            assertEquals(name, missing.size + 2, clock.reads)
        }
    }

    @Test
    fun piecesOutOfOrderNeedNoReads() = runTest {
        val clock = PushingClock()
        val client = ready(clock)
        clock.deliver = { listOf(it[0], it[2], it[1], it[3], it[6], it[5], it[4]) + it.drop(7) }
        assertEquals(77, brightness(client.request("settings.get")))
        assertEquals(0, clock.reads)
        assertTrue(clock.offsets.isEmpty())
    }

    @Test
    fun heldPieceOfAnotherReplyIsNotUsed() {
        fun piece(offset: Int, total: Int, byte: Byte) =
            Frame(flags = 1, id = 7, offset = offset, total = total, payload = byteArrayOf(byte, byte))
        val assembly = Reassembly()
        assembly.hold(piece(2, 8, 9))
        assembly.hold(piece(4, 6, 3))
        assembly.hold(Frame(flags = 0, id = 7, offset = 4, total = 6, payload = byteArrayOf(8, 8))) // Not a reply.
        assertFalse(assembly.append(piece(0, 6, 1), expectedId = 7))
        assertEquals(2, assembly.size)
        assertTrue(assembly.append(piece(2, 6, 2), expectedId = 7))
        assertArrayEquals(byteArrayOf(1, 1, 2, 2, 3, 3), assembly.bytes)
    }

    @Test
    fun pushingThatNeverWorksStopsAfterTwoReplies() = runTest {
        val clock = PushingClock()
        val client = ready(clock)
        var waits = 0
        clock.onStall = { waits += 1 }
        clock.deliver = { emptyList() }
        repeat(4) { assertEquals(77, brightness(client.request("settings.get"))) }
        assertEquals(2, waits) // Later replies are read without waiting for a push.
        assertEquals(listOf(null, true, true, null, null), clock.commands.map { it["stream"] })
        // A new connection tries again.
        clock.deliver = { it }
        val reconnected = ready(clock)
        reconnected.request("settings.get")
        assertEquals(true, clock.commands.last()["stream"])
        assertEquals(0, clock.reads)
        // A reply that starts arriving proves pushing works, so occasional silence keeps it on.
        val flaky = PushingClock()
        val other = ready(flaky)
        for (pieces in listOf(0, 2, 0, 2, 0, 2)) {
            flaky.deliver = { it.take(pieces) }
            other.save(mapOf("brightness" to 77))
        }
        assertEquals(6, flaky.saves)
        assertEquals(true, flaky.commands.last()["stream"])
        // So does a reply that loses only its first and last pieces.
        flaky.deliver = { it.drop(1).dropLast(1) }
        repeat(3) { other.save(mapOf("brightness" to 77)) }
        assertEquals(true, flaky.commands.last()["stream"])
    }

    @Test
    fun stallPastTheDeadlineStartsNoFurtherWork() = runTest {
        var now = 0L
        val clock = PushingClock()
        val client = ClockClient(transport = clock, requestTimeoutMs = 15_000L, nowMs = { now })
        client.request("hello")
        clock.reads = 0
        clock.offsets.clear()
        clock.deliver = { it.take(2) }
        clock.onStall = { now += 15_001L }
        assertTrue(runCatching { client.save(mapOf("brightness" to 77)) }.exceptionOrNull() is ClockError.Timeout)
        assertTrue(clock.closed)
        assertEquals(1, clock.saves)
        assertTrue(clock.offsets.isEmpty())
        assertEquals(0, clock.reads)
    }

    @Test
    fun repeatedAndPreviousPiecesAreHarmless() = runTest {
        val clock = PushingClock()
        val client = ready(clock)
        val previous = Frame(flags = 1, id = 1, offset = 0, total = 5, payload = byteArrayOf(1, 2)).toByteArray()
        clock.deliver = { listOf(previous, it[0], it[0]) + it.drop(1) }
        client.save(mapOf("brightness" to 77))
        assertEquals(1, clock.saves)
        assertEquals(0, clock.reads)
    }

    // The real transport, without a radio.
    private fun transportTest(body: suspend TestScope.(AndroidBluetoothTransport) -> Unit) = runTest {
        Dispatchers.setMain(StandardTestDispatcher(testScheduler))
        val transport = AndroidBluetoothTransport(context = null, enableRadio = false)
        transport.beginConnection("clock")
        body(transport)
        transport.close()
    }

    private suspend fun AndroidBluetoothTransport.answer(enabled: Boolean) = awaitSubscription {
        completeSubscription(enabled, sessionGeneration)
        true
    }

    @Test
    fun transportQueuesPushedPiecesInOrderAndTimesOut() = transportTest { transport ->
        assertTrue(transport.answer(true))
        val session = transport.sessionGeneration
        transport.receivePush(byteArrayOf(1), session)
        transport.receivePush(byteArrayOf(2), session)
        assertArrayEquals(byteArrayOf(1), transport.pushed(1_000))
        assertArrayEquals(byteArrayOf(2), transport.pushed(1_000))
        assertNull(transport.pushed(1_000))
        val waiting = async { transport.pushed(1_000) }
        runCurrent()
        transport.receivePush(byteArrayOf(3), session)
        assertArrayEquals(byteArrayOf(3), waiting.await())
        transport.receivePush(byteArrayOf(4), session)
        transport.discardPushed()
        assertNull(transport.pushed(1_000))
    }

    @Test
    fun strayCompletionsCannotStrandAWaitForAPush() = transportTest { transport ->
        assertTrue(transport.answer(true))
        val waiting = async { runCatching { transport.pushed(1_000) } }
        runCurrent()
        transport.completeWrite(0, transport.sessionGeneration)
        transport.completeRead(byteArrayOf(1), 0, transport.sessionGeneration)
        advanceTimeBy(1_001)
        runCurrent()
        assertTrue(waiting.isCompleted)
        assertNull(waiting.await().getOrThrow())
    }

    @Test
    fun unreadPushedPiecesDoNotSurviveADisconnect() = transportTest { transport ->
        assertTrue(transport.answer(true))
        transport.receivePush(byteArrayOf(1), transport.sessionGeneration)
        transport.close()
        transport.beginConnection("clock")
        assertTrue(transport.answer(true))
        assertNull(transport.pushed(1_000))
    }

    @Test
    fun refusedOrUnstartedSubscriptionNeverAcceptsPushes() = transportTest { transport ->
        assertFalse(transport.answer(false))
        assertFalse(transport.awaitSubscription { false }) // The GATT queue refused the write.
        transport.receivePush(byteArrayOf(1), transport.sessionGeneration)
        assertTrue(runCatching { transport.pushed(1_000) }.exceptionOrNull() is ClockError.Disconnected)
    }

    @Test
    fun unansweredSubscriptionGivesUpOnceForThisLaunch() = transportTest { transport ->
        var attempts = 0
        repeat(2) {
            transport.beginConnection("clock")
            assertFalse(transport.awaitSubscription { attempts += 1; true })
            // A very late answer cannot turn pushing on behind the client's back.
            transport.completeSubscription(true, transport.sessionGeneration)
            assertTrue(runCatching { transport.pushed(1_000) }.isFailure)
        }
        assertEquals(1, attempts)
    }

    @Test
    fun backgroundCloseAndCancellationMidReplyCannotReachTheNextSession() = transportTest { transport ->
        for (cancel in listOf(false, true)) {
            transport.beginConnection("clock")
            assertTrue(transport.answer(true))
            val old = transport.sessionGeneration
            val waiting = async { runCatching { transport.pushed(1_000) } }
            runCurrent()
            if (cancel) waiting.cancel() else transport.close() // Moving to the background closes.
            waiting.join()
            runCurrent()
            assertNotEquals(old, transport.sessionGeneration)
            transport.beginConnection("clock")
            val next = transport.sessionGeneration
            transport.completeSubscription(true, old)
            transport.receivePush(byteArrayOf(2), old)
            transport.receivePush(byteArrayOf(3), next) // Not subscribed yet.
            assertTrue(runCatching { transport.pushed(1_000) }.exceptionOrNull() is ClockError.Disconnected)
            assertTrue(transport.answer(true))
            assertNull(transport.pushed(1_000))
            transport.close()
        }
    }
}
