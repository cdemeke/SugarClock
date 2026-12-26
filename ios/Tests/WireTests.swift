import XCTest
@testable import SugarClockCore

@MainActor final class MockTransport: ClockTransport {
    var packetLimit=20
    var writes:[Data]=[]
    var replies:[Data]=[]
    var closed=false
    var time:TimeInterval=0
    var readTimes:[TimeInterval]=[]
    var writeTimes:[TimeInterval]=[]
    var readCount=0
    var readError:Error=ClockError.disconnected
    func write(_ packet:Data) async throws {
        writes.append(packet)
        if !writeTimes.isEmpty {time=writeTimes.removeFirst()}
    }
    func read() async throws -> Data {
        readCount+=1
        guard !replies.isEmpty else {throw readError}
        if !readTimes.isEmpty {time=readTimes.removeFirst()}
        return replies.removeFirst()
    }
    func close() {closed=true}
    func response(_ object:[String:Any],id:UInt16=1,replyLimit:Int?=nil) throws {
        let data=try JSONSerialization.data(withJSONObject:object,options:.sortedKeys)
        replies=try Frame.split(data,id:id,packetLimit:replyLimit ?? packetLimit).map {Frame(flags:1,id:id,offset:$0.offset,total:$0.total,payload:$0.payload).data}
    }
}
final class WireTests:XCTestCase {
    func testPairingSheetDoesNotEndForegroundSession() {
        for phase:ForegroundSessionPhase in [.active,.inactive,.active,.inactive,.active] {
            XCTAssertFalse(phase.mustDisconnect)
        }
        XCTAssertTrue(ForegroundSessionPhase.background.mustDisconnect)
    }
    func testDefaultMTUAndLargeMessage() throws {
        let message=Data(repeating:0x5a,count:4096)
        let frames=try Frame.split(message,id:65534,packetLimit:20)
        XCTAssertEqual(frames.count,342)
        var assembly=Reassembly()
        for f in frames {
            let read=try Frame(data:Frame(flags:1,id:f.id,offset:f.offset,total:f.total,payload:f.payload).data)
            _=try assembly.append(read,expectedID:65534)
        }
        XCTAssertEqual(assembly.bytes,message)
        XCTAssertThrowsError(try Frame.split(Data(repeating:0,count:4097),id:1,packetLimit:20))
        XCTAssertThrowsError(try Frame.split(message,id:1,packetLimit:8))
    }
    func testOutOfOrderAndChangedDuplicatesRejected() throws {
        var a=Reassembly()
        XCTAssertThrowsError(try a.append(Frame(flags:1,id:1,offset:1,total:3,payload:Data([2])),expectedID:1))
        a=Reassembly()
        XCTAssertFalse(try a.append(Frame(flags:1,id:1,offset:0,total:3,payload:Data([1,2])),expectedID:1))
        XCTAssertFalse(try a.append(Frame(flags:1,id:1,offset:0,total:3,payload:Data([1,2])),expectedID:1))
        XCTAssertThrowsError(try a.append(Frame(flags:1,id:1,offset:0,total:3,payload:Data([9,2])),expectedID:1))
        XCTAssertThrowsError(try a.append(Frame(flags:1,id:2,offset:2,total:3,payload:Data([3])),expectedID:1))
    }
    func testVersionBoundsAndFixtures() throws {
        XCTAssertThrowsError(try Frame(data:Data([2,0,1,0,0,0,1,0,65])))
        XCTAssertThrowsError(try Frame(data:Data([1,1,1,0,0,0,1,16])))
        let root=URL(fileURLWithPath:#filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let fixtures=try JSONSerialization.jsonObject(with:Data(contentsOf:root.appendingPathComponent("protocol/fixtures/frames.json"))) as! [[String:Any]]
        for fixture in fixtures {
            let hex=fixture["hex"] as! String
            let bytes=Data(stride(from:0,to:hex.count,by:2).map {i in UInt8(String(hex.dropFirst(i).prefix(2)),radix:16)!})
            if fixture["valid"] as! Bool {XCTAssertNoThrow(try Frame(data:bytes))} else {XCTAssertThrowsError(try Frame(data:bytes))}
        }
    }
    @MainActor func testSavedAckAndReadbackWithFragmentation() async throws {
        let transport=MockTransport()
        try transport.response(["v":1,"id":1,"state":"applied","saved":true])
        let client=ClockClient(transport:transport)
        try await client.save(["brightness":77])
        XCTAssertGreaterThan(transport.writes.count,1)
        try transport.response(["v":1,"id":2,"state":"applied","settings":["brightness":77]],id:2)
        let response=try await client.request("settings.get")
        XCTAssertEqual((response["settings"] as? [String:Int])?["brightness"],77)
    }
    @MainActor func testOnlyProgressingSmallSettingsReadsGetMoreTime() async throws {
        for (op,timeout,packet) in [("settings.get",15,20),("settings.get",14,20),("settings.get",15,180),
                                    ("settings.patch",15,20),("status.get",15,20),("schema.get",15,20),("hello",45,20)] {
            let t=MockTransport()
            t.packetLimit=packet
            try t.response(["v":1,"id":1,"state":"applied","value":String(repeating:"a",count:packet*3)])
            let count=t.replies.count
            t.readTimes=(1...count).map {21 * Double($0)/Double(count)}
            let client=ClockClient(transport:t,timeout:Double(timeout),now:{t.time})
            do {
                let response=try await client.request(op)
                XCTAssertEqual(response["state"] as? String,"applied")
            } catch {XCTAssertEqual(error as? ClockError,.timeout)}
            let succeeds=op=="hello" || (op=="settings.get" && timeout==15 && packet==20)
            XCTAssertEqual(t.closed,!succeeds,op)
            XCTAssertEqual(t.replies.isEmpty,succeeds,op)
        }
    }
    @MainActor func testSmallSettingsReplyRecoversWithLargeWriteLimit() async throws {
        let t=MockTransport()
        t.packetLimit=180
        try t.response(["v":1,"id":1,"state":"applied","value":42],replyLimit:20)
        t.readTimes=[5,10,18,21]
        let client=ClockClient(transport:t,timeout:15,now:{t.time})
        let response=try await client.request("settings.get")
        XCTAssertEqual(response["value"] as? Int,42)
        XCTAssertEqual(t.time,21)
        XCTAssertEqual(try t.writes.map(Frame.init(data:)).map(\.flags),[0,2,2,2])
        XCTAssertFalse(t.closed)
    }
    @MainActor func testRequestWritesCountTowardSettingsCutoff() async throws {
        // The third write crosses 30 s, both with and without a fourth fragment waiting.
        for fields in [[:],["extra":true]] {
            let t=MockTransport()
            t.writeTimes=[11,22,33]
            let client=ClockClient(transport:t,timeout:15,now:{t.time})
            do {_=try await client.request("settings.get",fields:fields);XCTFail()}
            catch {XCTAssertEqual(error as? ClockError,.timeout)}
            XCTAssertEqual(t.time,33)
            XCTAssertEqual(t.writes.count,3)
            XCTAssertEqual(t.readCount,0)
            XCTAssertTrue(t.closed)
        }
    }
    @MainActor func testSlowSettingsAckCannotStartReadPastCutoff() async throws {
        let t=MockTransport()
        t.packetLimit=180
        try t.response(["v":1,"id":1,"state":"applied","value":42],replyLimit:20)
        t.readTimes=[5,10,21]
        // One request write and three ACKs. The last ACK takes 12 s.
        t.writeTimes=[0,5,10,33]
        let client=ClockClient(transport:t,timeout:15,now:{t.time})
        do {_=try await client.request("settings.get");XCTFail()}
        catch {XCTAssertEqual(error as? ClockError,.timeout)}
        XCTAssertEqual(t.time,33)
        XCTAssertEqual(try t.writes.map(Frame.init(data:)).map(\.flags),[0,2,2,2])
        XCTAssertEqual(t.readCount,3)
        XCTAssertEqual(t.replies.count,1)
        XCTAssertTrue(t.closed)
    }
    @MainActor func testOnlyNewBytesRenewSettingsDeadline() async throws {
        let first=Frame(flags:1,id:1,offset:0,total:48,payload:Data(repeating:1,count:12)).data
        let second=Frame(flags:1,id:1,offset:12,total:48,payload:Data(repeating:2,count:12)).data
        let empty=Frame(flags:1,id:0,offset:0,total:0).data
        let stale=Frame(flags:1,id:2,offset:0,total:48,payload:Data([1])).data
        for (frames,times):([Data],[TimeInterval]) in [
            ([empty,stale,empty],[5,10,15]), ([first,first,first],[5,10,15]),
            ([first,second,second,empty,stale],[5,10,16,20,25]),
            ([first,second],[5,16])
        ] {
            let t=MockTransport()
            t.replies=frames;t.readTimes=times
            let client=ClockClient(transport:t,timeout:15,pollDelay:0,now:{t.time})
            do {_=try await client.request("settings.get");XCTFail()}
            catch {XCTAssertEqual(error as? ClockError,.timeout)}
            XCTAssertTrue(t.closed)
            XCTAssertEqual(t.time,times.last)
        }
    }
    @MainActor func testInterruptedSlowSettingsReadPropagatesWithoutReplay() async throws {
        for cancel in [false,true] {
            let t=MockTransport()
            if cancel {t.readError=CancellationError()}
            t.readTimes=[5,10,18]
            t.replies=(0..<3).map {Frame(flags:1,id:1,offset:12*$0,total:48,payload:Data(repeating:1,count:12)).data}
            let client=ClockClient(transport:t,timeout:15,now:{t.time})
            do {_=try await client.request("settings.get");XCTFail()}
            catch {
                if cancel {XCTAssertTrue(error is CancellationError)}
                else {XCTAssertEqual(error as? ClockError,.disconnected)}
            }
            XCTAssertEqual(t.time,18)
            XCTAssertEqual(try t.writes.map(Frame.init(data:)).filter{$0.flags==0 && $0.offset==0}.count,1)
        }
    }
    @MainActor func testSlowSettingsCannotStartAnotherWaitAfterThirtySeconds() async throws {
        for last in [30.0,44.0] {
            let t=MockTransport()
            t.readTimes=[2,6,11,24,29,last]
            t.replies=(0..<6).map {Frame(flags:1,id:1,offset:12*$0,total:72,payload:Data(repeating:1,count:12)).data}
            let client=ClockClient(transport:t,timeout:15,now:{t.time})
            do {_=try await client.request("settings.get");XCTFail()}
            catch {XCTAssertEqual(error as? ClockError,.timeout)}
            XCTAssertTrue(t.closed)
            XCTAssertEqual(t.time,last)
            XCTAssertEqual(try t.writes.map(Frame.init(data:)).filter{$0.flags==2}.count,5)
        }
    }
    @MainActor func testQueuedDoesNotMeanSaved() async throws {
        let transport=MockTransport();try transport.response(["v":1,"id":1,"state":"queued"])
        do {try await ClockClient(transport:transport).save(["brightness":88]);XCTFail("Must reject queued save")} catch {}
    }
    @MainActor func testFailureAndDisconnectNeverBecomeSuccess() async throws {
        let transport=MockTransport();try transport.response(["v":1,"id":1,"state":"failed","error":"persistence_failed"])
        let client=ClockClient(transport:transport)
        do {try await client.save(["brightness":88]);XCTFail()} catch {XCTAssertEqual(error as? ClockError,.rejected("persistence_failed"))}
        do {_=try await client.request("ota.install");XCTFail()} catch {XCTAssertEqual(error as? ClockError,.disconnected)}
        // No automatic replay of a non-idempotent command after a lost reply.
        let messages=try transport.writes.map {try Frame(data:$0)}.filter{$0.flags==0 && $0.offset==0}
        XCTAssertEqual(messages.count,2)
    }
    func testConnectionLifecycleRejectsLateAndWrongDeviceCallbacks() {
        let first=UUID(),second=UUID();var session=ConnectionLifecycle()
        session.begin(first);XCTAssertFalse(session.didDiscover(first));XCTAssertFalse(session.didConnect(second))
        XCTAssertTrue(session.didConnect(first));XCTAssertTrue(session.didDiscover(first));XCTAssertTrue(session.acceptsDisconnect(first))
        let oldGeneration=session.generation;session.reset();session.begin(second)
        XCTAssertGreaterThan(session.generation,oldGeneration);XCTAssertFalse(session.acceptsDisconnect(first));XCTAssertFalse(session.didDiscover(first))
        // A previous connection's delayed disconnect cannot cancel a new connect.
        XCTAssertFalse(session.acceptsDisconnect(second));XCTAssertTrue(session.didConnect(second))
    }
    @MainActor func testTimeoutClosesAndDoesNotReplay() async throws {
        let transport=MockTransport();let client=ClockClient(transport:transport,timeout:0)
        do {_=try await client.request("ota.install");XCTFail()} catch {XCTAssertEqual(error as? ClockError,.timeout)}
        XCTAssertTrue(transport.closed)
        let starts=try transport.writes.map {try Frame(data:$0)}.filter{$0.flags==0 && $0.offset==0}
        XCTAssertEqual(starts.count,1)
    }
    @MainActor func testMailboxPollingDoesNotResendCommand() async throws {
        let transport=MockTransport();try transport.response(["v":1,"id":1,"state":"queued"])
        transport.replies.insert(Frame(flags:1,id:0,offset:0,total:0).data,at:0)
        _=try await ClockClient(transport:transport,pollDelay:0).request("wifi.scan")
        let starts=try transport.writes.map {try Frame(data:$0)}.filter{$0.flags==0 && $0.offset==0}
        XCTAssertEqual(starts.count,1)
    }
    @MainActor func testInterruptedSchemaNeverReturnsPartialFieldsAndCanReload() async throws {
        let interrupted=MockTransport()
        try interrupted.response(["v":1,"id":1,"state":"applied","fields":[["key":"brightness"]],"more":true])
        do {_=try await ClockClient(transport:interrupted).schema();XCTFail("Partial schema must not appear complete")}
        catch {XCTAssertEqual(error as? ClockError,.disconnected)}
        let recovered=MockTransport()
        try recovered.response(["v":1,"id":1,"state":"applied","fields":[["key":"brightness"]],"more":true])
        let pageOne=recovered.replies
        try recovered.response(["v":1,"id":2,"state":"applied","fields":[["key":"use_mmol"]],"more":false],id:2)
        recovered.replies=pageOne+recovered.replies
        let fields=try await ClockClient(transport:recovered).schema()
        XCTAssertEqual(fields.compactMap{$0["key"] as? String},["brightness","use_mmol"])
    }
    @MainActor func testMalformedSchemaCompletionIsRejected() async throws {
        let transport=MockTransport()
        try transport.response(["v":1,"id":1,"state":"applied","fields":[["key":"brightness"]]])
        do {_=try await ClockClient(transport:transport).schema();XCTFail()}
        catch {XCTAssertEqual(error as? ClockError,.malformed)}
    }
    func testSecretsHaveThreeDistinctActions() {
        var patch:[String:Any]=["brightness":55]
        SecretChange.unchanged.apply(to:&patch,key:"dexcom_password");XCTAssertNil(patch["dexcom_password"])
        SecretChange.replace("test-only").apply(to:&patch,key:"dexcom_password");XCTAssertEqual(patch["dexcom_password"] as? String,"test-only")
        SecretChange.clear.apply(to:&patch,key:"dexcom_password");XCTAssertTrue(patch["dexcom_password"] is NSNull)
    }
}
