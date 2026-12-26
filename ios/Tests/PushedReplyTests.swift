import XCTest
@testable import SugarClockCore

/// Holds one reply like the clock's mailbox: it can be pushed, and read from any
/// offset. `deliver` changes which pushed pieces reach the app.
@MainActor private final class PushingClock:ClockTransport {
    var packetLimit=20
    var canSubscribe=true,pushes=true
    var capabilities=["settings.patch","response.stream"]
    var deliver:([Data])->[Data]={$0}
    /// Pushed pieces Core Bluetooth hands to a read that is already waiting.
    var straysAnsweringReads=0
    var commands:[[String:Any]]=[]
    var subscriptions=0,reads=0,saves=0,offsets:[Int]=[]
    private var incoming=Data(),reply=Data(),replyID:UInt16=0,offset=0,queue:[Data]=[],strays:[Data]=[]
    func write(_ packet:Data) async throws {
        let frame=try Frame(data:packet)
        if frame.flags==2 {offsets.append(frame.offset);offset=frame.offset;return}
        if frame.offset==0 {incoming=Data()}
        incoming.append(frame.payload)
        guard incoming.count==frame.total else {return}
        let command=try XCTUnwrap(JSONSerialization.jsonObject(with:incoming) as? [String:Any]);commands.append(command)
        var response:[String:Any]=["v":1,"id":Int(frame.id),"state":"applied"]
        switch command["op"] as? String {
        case "hello":response["capabilities"]=capabilities
        case "settings.patch":saves+=1;response["saved"]=true
        default:response["settings"]=["brightness":77,"name":String(repeating:"x",count:90)]
        }
        reply=try JSONSerialization.data(withJSONObject:response,options:.sortedKeys);replyID=frame.id;offset=0
        guard command["stream"] as? Bool==true,pushes else {return}
        let pieces=try Frame.split(reply,id:replyID,packetLimit:packetLimit).map {Frame(flags:1,id:$0.id,offset:$0.offset,total:$0.total,payload:$0.payload).data}
        queue+=deliver(pieces);strays=Array(pieces.dropFirst(3).prefix(straysAnsweringReads))
    }
    func read() async throws -> Data {
        reads+=1
        if !strays.isEmpty {return strays.removeFirst()}
        return Frame(flags:1,id:replyID,offset:offset,total:reply.count,payload:reply.dropFirst(offset).prefix(packetLimit-8)).data
    }
    var lastPiece:Int {(reply.count-1)/(packetLimit-8)*(packetLimit-8)}
    func subscribe() async throws -> Bool {subscriptions+=1;return canSubscribe}
    func discardPushed() {queue=[]}
    var stall:TimeInterval=0,waits=0
    func pushed(within seconds:TimeInterval) async throws -> Data? {
        if queue.isEmpty {waits+=1;try await Task.sleep(nanoseconds:UInt64(stall*1e9));return nil}
        return queue.removeFirst()
    }
    var closed=false
    func close() {closed=true}
}

@MainActor final class PushedReplyTests:XCTestCase {
    private func ready(_ clock:PushingClock) async throws -> ClockClient {
        let client=ClockClient(transport:clock,pollDelay:0)
        _=try await client.request("hello")
        clock.reads=0;clock.offsets=[]
        return client
    }
    private func brightness(_ response:[String:Any]) -> Int? {(response["settings"] as? [String:Any])?["brightness"] as? Int}

    func testPushedReplyNeedsNoReadsOrOffsets() async throws {
        let clock=PushingClock();let client=try await ready(clock)
        XCTAssertNil(clock.commands[0]["stream"]) // hello is always read.
        let settings=try await client.request("settings.get")
        XCTAssertEqual(brightness(settings),77)
        XCTAssertEqual(clock.commands[1]["stream"] as? Bool,true)
        XCTAssertEqual(clock.reads,0);XCTAssertEqual(clock.offsets,[]);XCTAssertEqual(clock.subscriptions,1)
    }
    func testOlderClockAndRefusedSubscriptionKeepReading() async throws {
        let old=PushingClock();old.capabilities=["settings.patch"]
        let refused=PushingClock();refused.canSubscribe=false
        for (clock,subscriptions) in [(old,0),(refused,1)] {
            let client=try await ready(clock)
            let settings=try await client.request("settings.get")
            XCTAssertEqual(brightness(settings),77)
            XCTAssertEqual(clock.subscriptions,subscriptions)
            XCTAssertNil(clock.commands[1]["stream"]);XCTAssertGreaterThan(clock.reads,1)
        }
    }
    func testDamagedPushFallsBackToReadingWithoutRepeatingTheSave() async throws {
        let damage:[(String,Int,([Data])->[Data])]=[
            ("nothing arrives",12,{_ in []}),
            ("stops part-way",24,{Array($0.prefix(2))}),
            ("one missing",24,{var p=$0;p.remove(at:2);return p}),
            ("first missing",36,{Array($0.dropFirst())}),
            ("unreadable",12,{var p=$0;p[1]=Data([9]);return p})]
        for (name,resume,deliver) in damage {
            let clock=PushingClock();let client=try await ready(clock)
            clock.deliver=deliver
            try await client.save(["brightness":77])
            XCTAssertEqual(clock.saves,1,name)
            XCTAssertEqual(clock.commands.count,2,name)
            XCTAssertGreaterThan(clock.reads,0,name)
            XCTAssertEqual(clock.offsets.first,resume,name) // Continues; keeps pieces already received.
            // The next request pushes again and ignores anything left over.
            clock.deliver={$0};clock.reads=0
            let settings=try await client.request("settings.get")
            XCTAssertEqual(brightness(settings),77,name);XCTAssertEqual(clock.reads,0,name)
        }
    }
    func testOnlyMissingPiecesAndTheLastOneAreRead() async throws {
        let cases:[(String,[Int],([Data])->[Data])]=[
            ("one lost",[36],{var p=$0;p.remove(at:3);return p}),
            ("two lost",[12,60],{var p=$0;p.remove(at:5);p.remove(at:1);return p}),
            ("lost, then the end never comes",[36],{var p=$0;p.removeLast();p.remove(at:3);return p})]
        for (name,missing,deliver) in cases {
            let clock=PushingClock();let client=try await ready(clock);clock.deliver=deliver
            let settings=try await client.request("settings.get")
            XCTAssertEqual(brightness(settings),77,name)
            // Reading the last piece is how the clock learns the reply is finished.
            XCTAssertEqual(clock.offsets,missing+[clock.lastPiece],name)
            XCTAssertEqual(clock.reads,missing.count+2,name)
        }
    }
    func testPiecesOutOfOrderNeedNoReads() async throws {
        let clock=PushingClock();let client=try await ready(clock)
        clock.deliver={var p=$0;p.swapAt(1,2);p.swapAt(4,6);return p}
        let settings=try await client.request("settings.get")
        XCTAssertEqual(brightness(settings),77);XCTAssertEqual(clock.reads,0);XCTAssertEqual(clock.offsets,[])
    }
    func testHeldPieceOfAnotherReplyIsNotUsed() throws {
        func piece(_ offset:Int,_ total:Int,_ byte:UInt8)->Frame {Frame(flags:1,id:7,offset:offset,total:total,payload:Data([byte,byte]))}
        var assembly=Reassembly()
        assembly.hold(piece(2,8,9));assembly.hold(piece(4,6,3))
        assembly.hold(Frame(flags:0,id:7,offset:4,total:6,payload:Data([8,8]))) // Not a reply.
        XCTAssertFalse(try assembly.append(piece(0,6,1),expectedID:7));XCTAssertEqual(assembly.bytes.count,2)
        XCTAssertTrue(try assembly.append(piece(2,6,2),expectedID:7));XCTAssertEqual(assembly.bytes,Data([1,1,2,2,3,3]))
    }
    func testPushingThatNeverWorksStopsAfterTwoReplies() async throws {
        let clock=PushingClock();let client=try await ready(clock)
        clock.deliver={_ in []}
        for _ in 0..<4 {let settings=try await client.request("settings.get");XCTAssertEqual(brightness(settings),77)}
        XCTAssertEqual(clock.waits,2) // Later replies are read without waiting for a push.
        XCTAssertEqual(clock.commands.map {$0["stream"] as? Bool},[nil,true,true,nil,nil])
        // A new connection tries again.
        clock.deliver={$0};let reconnected=try await ready(clock)
        _=try await reconnected.request("settings.get")
        XCTAssertEqual(clock.commands.last?["stream"] as? Bool,true);XCTAssertEqual(clock.reads,0)
        // A reply that starts arriving proves pushing works, so occasional silence keeps it on.
        let flaky=PushingClock();let other=try await ready(flaky)
        for pieces in [0,2,0,2,0,2] {
            flaky.deliver={Array($0.prefix(pieces))}
            try await other.save(["brightness":77])
        }
        XCTAssertEqual(flaky.saves,6);XCTAssertEqual(flaky.commands.last?["stream"] as? Bool,true)
        // So does a reply that loses only its first and last pieces.
        flaky.deliver={Array($0.dropFirst().dropLast())}
        for _ in 0..<3 {try await other.save(["brightness":77])}
        XCTAssertEqual(flaky.commands.last?["stream"] as? Bool,true)
    }
    func testStallPastTheDeadlineStartsNoFurtherWork() async throws {
        let clock=PushingClock();let client=try await ready(clock)
        clock.deliver={Array($0.prefix(2))};clock.stall=0.3;client.requestTimeout=0.2
        do {try await client.save(["brightness":77]);XCTFail("Late reply reported as saved")}
        catch {XCTAssertEqual(error as? ClockError,.timeout)}
        XCTAssertTrue(clock.closed);XCTAssertEqual(clock.saves,1)
        XCTAssertEqual(clock.offsets,[]);XCTAssertEqual(clock.reads,0)
    }
    func testRepeatedAndPreviousPiecesAreHarmless() async throws {
        let clock=PushingClock();let client=try await ready(clock)
        let previous=Frame(flags:1,id:1,offset:0,total:5,payload:Data([1,2])).data
        clock.deliver={[previous,$0[0],$0[0]]+$0.dropFirst()}
        try await client.save(["brightness":77])
        XCTAssertEqual(clock.saves,1);XCTAssertEqual(clock.reads,0)
    }
    func testLatePushedPieceAnsweringAReadIsAskedForAgain() async throws {
        let clock=PushingClock();let client=try await ready(clock)
        clock.deliver={Array($0.prefix(2))};clock.straysAnsweringReads=1
        try await client.save(["brightness":77])
        XCTAssertEqual(clock.saves,1);XCTAssertEqual(clock.offsets,[24,36])
    }

    // The real transport, without a radio.
    private func settle(_ condition:()->Bool) async {
        for _ in 0..<200 {if condition() {return};try? await Task.sleep(nanoseconds:1_000_000)}
        XCTFail("Transport did not settle")
    }
    private func subscribed() async throws -> BluetoothTransport {
        let transport=BluetoothTransport(enableRadio:false);transport.beginConnection(UUID())
        let enabled=try await transport.awaitSubscription {transport.completeSubscription(enabled:true,generation:transport.sessionGeneration)}
        XCTAssertTrue(enabled)
        return transport
    }
    func testTransportQueuesPushedPiecesInOrderAndTimesOut() async throws {
        let transport=try await subscribed();let session=transport.sessionGeneration
        transport.completeRead(data:Data([1]),error:nil,generation:session)
        transport.completeRead(data:Data([2]),error:nil,generation:session)
        for expected in [Data([1]),Data([2]),nil] {
            let value=try await transport.pushed(within:0.01);XCTAssertEqual(value,expected)
        }
        let waiting=Task {try await transport.pushed(within:5)}
        await Task.yield();await Task.yield()
        transport.completeRead(data:Data([3]),error:nil,generation:session)
        let value=try await waiting.value;XCTAssertEqual(value,Data([3]))
        transport.completeRead(data:Data([4]),error:nil,generation:session);transport.discardPushed()
        let discarded=try await transport.pushed(within:0.01);XCTAssertNil(discarded)
        transport.close()
    }
    func testStrayWriteCompletionCannotStrandAWaitForAPush() async throws {
        let transport=try await subscribed();var finished=false
        let waiting=Task {let value=try await transport.pushed(within:0.05);finished=true;return value}
        await Task.yield();await Task.yield()
        transport.completeWrite(error:nil,generation:transport.sessionGeneration)
        await settle {finished}
        transport.close() // Ends the wait if it was stranded.
        let value=try await waiting.value;XCTAssertNil(value)
    }
    func testUnreadPushedPiecesDoNotSurviveADisconnect() async throws {
        let transport=try await subscribed()
        transport.completeRead(data:Data([1]),error:nil,generation:transport.sessionGeneration)
        transport.close();transport.beginConnection(UUID())
        _=try await transport.awaitSubscription {transport.completeSubscription(enabled:true,generation:transport.sessionGeneration)}
        let value=try await transport.pushed(within:0.01);XCTAssertNil(value)
        transport.close()
    }
    func testTransportIgnoresPushesWithoutASubscriptionAndRefusal() async throws {
        let transport=BluetoothTransport(enableRadio:false);transport.beginConnection(UUID())
        let session=transport.sessionGeneration
        let enabled=try await transport.awaitSubscription {transport.completeSubscription(enabled:false,generation:session)}
        XCTAssertFalse(enabled)
        transport.completeRead(data:Data([1]),error:nil,generation:session)
        do {_=try await transport.pushed(within:0.01);XCTFail("Unsubscribed push accepted")}
        catch {XCTAssertEqual(error as? ClockError,.disconnected)}
        transport.close()
    }
    func testUnansweredSubscriptionGivesUpOnceForThisLaunch() async throws {
        let transport=BluetoothTransport(enableRadio:false)
        var attempts=0
        for _ in 0..<2 {
            transport.beginConnection(UUID())
            let enabled=try await transport.awaitSubscription(timeout:0.01) {attempts+=1}
            XCTAssertFalse(enabled)
            // A very late answer cannot turn pushing on behind the client's back.
            transport.completeSubscription(enabled:true,generation:transport.sessionGeneration)
            do {_=try await transport.pushed(within:0.01);XCTFail()} catch {}
        }
        XCTAssertEqual(attempts,1)
        transport.close()
    }
    func testBackgroundCloseAndCancellationMidReplyCannotReachTheNextSession() async throws {
        for cancel in [false,true] {
            let transport=try await subscribed();let old=transport.sessionGeneration
            transport.completeRead(data:Data([1]),error:nil,generation:old)
            _=try await transport.pushed(within:1)
            let waiting=Task {try await transport.pushed(within:5)}
            await Task.yield();await Task.yield()
            if cancel {waiting.cancel()} else {transport.close()} // Moving to the background closes.
            do {_=try await waiting.value;XCTFail("Interrupted push succeeded")} catch {}
            await settle {transport.sessionGeneration != old}
            transport.beginConnection(UUID());let next=transport.sessionGeneration
            transport.completeSubscription(enabled:true,generation:old)
            transport.completeRead(data:Data([2]),error:nil,generation:old)
            transport.completeRead(data:Data([3]),error:nil,generation:next) // Not subscribed yet.
            do {_=try await transport.pushed(within:0.01);XCTFail("Old subscription survived")}
            catch {XCTAssertEqual(error as? ClockError,.disconnected)}
            let enabled=try await transport.awaitSubscription {transport.completeSubscription(enabled:true,generation:next)}
            XCTAssertTrue(enabled)
            let value=try await transport.pushed(within:0.01);XCTAssertNil(value)
            transport.close()
        }
    }
}
