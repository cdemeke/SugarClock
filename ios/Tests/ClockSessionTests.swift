import XCTest
import Combine
import CoreBluetooth
@testable import SugarClockCore

@MainActor private final class SessionTransport:ClockConnectionTransport {
    @Published var connected=false
    var connectionPublisher:AnyPublisher<Bool,Never> {$connected.eraseToAnyPublisher()}
    @Published var isPoweredOn=true
    var powerPublisher:AnyPublisher<Bool,Never> {$isPoweredOn.eraseToAnyPublisher()}
    var availabilityMessage="Bluetooth is off"
    var operationTimeout:TimeInterval=45
    var packetLimit=180
    var attempts=0
    var failures=0
    var connectionError:Error?
    var firmware="1"
    var bootID:UInt32=1
    var schemaRequests:[Int]=[]
    var schemaPages=1
    var failSchemaPage:Int?
    var schemaFailuresRemaining=0
    var rebootOnSchemaFailure=false
    var failNextRead=false
    var failSave=false
    var failStatus=false
    var failSettings=false
    var settingsFailuresRemaining=0
    var failPersistence=false
    var maximumMessage=4096
    var extraSchemaFields:[[String:Any]]=[]
    var failSettingsAfterSave=false
    var loseSaveAck=false
    var ignorePatch=false
    var durable:Bool?=true
    var storedSettings:[String:Any]=["brightness":77,"dexcom_password_configured":true]

    var scanStartFails=false
    var scanResultsFail=false
    var scanNeverFinishes=false
    var scanResultsReads=0
    var holdSave=false
    var holdHello=false
    var holdSchema=false
    var holdSettings=false
    var holdConnection=false
    var waiting:CheckedContinuation<Void,Error>?
    var identity="clock-a"
    var operations:[String]=[]
    var customReply:(([String:Any],inout [String:Any])->Void)?
    private var incoming=Data()
    private var response=Data()
    private var responseID:UInt16=0
    private var offset=0
    private func pauseUntilReleased() async throws {
        try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation {waiting=$0}
        } onCancel: {Task { @MainActor in self.close() }}
    }
    func connect(id:UUID) async throws {
        attempts+=1
        if let connectionError {throw connectionError}
        if holdConnection {try await pauseUntilReleased()}
        if failures>0 {failures-=1;throw ClockError.timeout}
        connected=true
    }
    func close() {
        connected=false
        let pending=waiting;waiting=nil;pending?.resume(throwing:ClockError.disconnected)
    }
    func write(_ packet:Data) async throws {
        guard connected else {throw ClockError.disconnected}
        let frame=try Frame(data:packet)
        if frame.flags==2 {offset=frame.offset;return}
        if frame.offset==0 {incoming=Data()}
        incoming.append(frame.payload)
        guard incoming.count==frame.total else {return}
        let request=try JSONSerialization.jsonObject(with:incoming) as! [String:Any]
        let op=request["op"] as! String;operations.append(op)
        if op=="settings.patch",holdSave {try await pauseUntilReleased()}
        if op=="settings.patch",failSave {throw ClockError.timeout}
        var reply:[String:Any]=["v":1,"id":Int(frame.id),"state":"applied"]
        switch op {
        case "hello":reply["max_message"]=maximumMessage;reply["device_id"]=identity;reply["name"]="Bedside Clock";reply["firmware"]=firmware;reply["boot_id"]=bootID;reply["hardware"]="tc001";reply["capabilities"]=["settings.patch","schema"]
        case "settings.get":
            if holdSettings {try await pauseUntilReleased()}
            if failSettings {throw ClockError.timeout}
            if settingsFailuresRemaining>0 {settingsFailuresRemaining-=1;throw ClockError.timeout}
            if failSettingsAfterSave,operations.contains("settings.patch") {failSettingsAfterSave=false;throw ClockError.timeout}
            reply["settings"]=storedSettings
            if let durable {reply["saved"]=durable}
        case "status.get":if failStatus {throw ClockError.timeout};reply["status"]=["data_received":true,"ota":["state":"idle"]]
        case "schema.get":
            let page=request["page"] as! Int;schemaRequests.append(page)
            if page==failSchemaPage,schemaFailuresRemaining>0 {schemaFailuresRemaining-=1;if rebootOnSchemaFailure {bootID+=1};throw ClockError.timeout}
            reply["fields"]=page==0 ? [["key":"brightness","type":"int"],["key":"dexcom_password","type":"secret"]]:[["key":"page_\(page)","type":"bool"]]
            if page==0 {reply["fields"]=(reply["fields"] as! [[String:Any]])+extraSchemaFields}
            reply["more"]=page+1<schemaPages
        case "wifi.scan":if scanStartFails {reply["error"]="scan_failed"}
        case "wifi.results":
            if scanResultsFail {reply["error"]="scan_failed"}
            scanResultsReads+=1
            reply["scanning"]=scanNeverFinishes || scanResultsReads<2
            reply["networks"]=[["ssid":"Home","rssi":-40,"auth":3]]
        case "settings.patch":
            if !ignorePatch,let patch=request["patch"] as? [String:Any] {
                for (key,value) in patch {
                    if key=="dexcom_password" {storedSettings[key+"_configured"] = !(value is NSNull) && value as? String != ""}
                    else {storedSettings[key]=value}
                }
            }
            if loseSaveAck {throw ClockError.timeout}
            if failPersistence {reply["error"]="persistence_failed";reply["state"]="failed"}
            else {reply["saved"]=true}
        default:break
        }
        customReply?(request,&reply)
        response=try JSONSerialization.data(withJSONObject:reply);responseID=frame.id;offset=0
    }
    func read() async throws -> Data {
        if holdHello,operations.last=="hello" {try await pauseUntilReleased()}
        if holdSchema,operations.last=="schema.get" {try await pauseUntilReleased()}
        if failNextRead {failNextRead=false;throw ClockError.timeout}
        guard connected else {throw ClockError.disconnected}
        let end=min(offset+packetLimit-8,response.count)
        return Frame(flags:1,id:responseID,offset:offset,total:response.count,payload:response.subdata(in:offset..<end)).data
    }
}

private final class FailingLocalSettingsStore:LocalSettingsStore {
    let memory=MemoryLocalSettingsStore()
    var failLoad=false,failSave=false,failRemove=false
    var saveCount=0
    func load(clockID:String)throws->LocalSettingsSnapshot? {
        if failLoad {throw LocalSettingsStoreError.unavailable(-1)}
        return try memory.load(clockID:clockID)
    }
    func save(_ snapshot:LocalSettingsSnapshot,clockID:String)throws {
        if failSave {throw LocalSettingsStoreError.unavailable(-1)}
        saveCount+=1;try memory.save(snapshot,clockID:clockID)
    }
    func remove(clockID:String)throws {
        if failRemove {throw LocalSettingsStoreError.unavailable(-1)}
        try memory.remove(clockID:clockID)
    }
}

@MainActor final class ClockSessionTests:XCTestCase {
    private func fixture(store:LocalSettingsStore?=nil)->(ClockModel,SessionTransport,UserDefaults,UUID) {
        let radio=SessionTransport(),id=UUID()
        let defaults=UserDefaults(suiteName:"SugarClockTests."+UUID().uuidString)!
        let model=ClockModel(enableBluetooth:false,loadSaved:false,transport:radio,preferences:defaults,retryDelay:0,localSettingsStore:store)
        model.clocks=[SavedClock(id:"clock-a",peripheral:id,nickname:"Bedside Clock")]
        model.selected=model.clocks[0]
        return (model,radio,defaults,id)
    }
    func testSingleSavedClockStartsConnectingOnLaunchAndOpeningReusesAttempt() async throws {
        let (_,radio,defaults,id)=fixture()
        defaults.set(try JSONEncoder().encode([SavedClock(id:"clock-a",peripheral:id,nickname:"Bedside Clock")]),forKey:"clocks.v1")
        radio.holdConnection=true
        let model=ClockModel(enableBluetooth:false,transport:radio,preferences:defaults,retryDelay:0)
        model.resume()
        await settle {radio.waiting != nil}
        XCTAssertEqual(model.selected?.peripheral,id)
        let opening=Task {await model.connect(id)}
        await Task.yield()
        radio.holdConnection=false
        let pending=radio.waiting;radio.waiting=nil;pending?.resume()
        await opening.value
        XCTAssertEqual(radio.attempts,1)
        XCTAssertTrue(model.sessionReady)
        await model.connect(id)
        XCTAssertEqual(radio.attempts,1)
        model.suspend()
    }
    func testMultipleSavedClocksWaitForSelectionDespiteRememberedClock() async throws {
        let (_,radio,defaults,id)=fixture()
        let clocks=[SavedClock(id:"clock-a",peripheral:id,nickname:"Bedside"),SavedClock(id:"clock-b",peripheral:UUID(),nickname:"Kitchen")]
        defaults.set(try JSONEncoder().encode(clocks),forKey:"clocks.v1")
        defaults.set("clock-b",forKey:"clock.selected")
        let model=ClockModel(enableBluetooth:false,transport:radio,preferences:defaults,retryDelay:0)
        model.resume()
        await Task.yield()
        XCTAssertNil(model.selected)
        XCTAssertFalse(model.reconnecting)
        XCTAssertEqual(radio.attempts,0)
        await model.connect(id)
        XCTAssertTrue(model.sessionReady)
        model.suspend();model.resume()
        await settle {model.sessionReady}
        XCTAssertEqual(radio.attempts,2)
        model.suspend()
    }
    func testNoSavedClocksDoesNotStartConnectionOnLaunch() async {
        let (_,radio,defaults,_)=fixture()
        let model=ClockModel(enableBluetooth:false,transport:radio,preferences:defaults,retryDelay:0)
        model.resume()
        await Task.yield()
        XCTAssertNil(model.selected)
        XCTAssertEqual(radio.attempts,0)
        model.suspend()
    }
    func testReconnectingPreservesClockOrderAndRetiresOldSelectionPreference() async {
        let (model,radio,defaults,id)=fixture()
        model.clocks.append(SavedClock(id:"clock-b",peripheral:UUID(),nickname:"Kitchen"))
        defaults.set("clock-a",forKey:"clock.selected")
        await model.connect(id)
        XCTAssertEqual(model.clocks.map(\.id),["clock-a","clock-b"])
        radio.close();await settle {radio.attempts==2 && model.sessionReady}
        XCTAssertEqual(model.clocks.map(\.id),["clock-a","clock-b"])
        XCTAssertNil(defaults.string(forKey:"clock.selected"))
        let saved=try? JSONDecoder().decode([SavedClock].self,from:defaults.data(forKey:"clocks.v1")!)
        XCTAssertEqual(saved?.map(\.id),["clock-a","clock-b"])
        model.suspend()
    }
    func testUpdateMonitorOwnsReconnectAcrossRadioResumeAndExplicitSelection() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id)
        await model.command("ota.check")
        XCTAssertTrue(model.updatingClock)
        radio.isPoweredOn=false;radio.close()
        await settle {!model.sessionReady}
        radio.isPoweredOn=true
        model.resume()
        await model.retrySelected()
        await model.connect(UUID())
        try? await Task.sleep(nanoseconds:30_000_000)
        XCTAssertEqual(radio.attempts,1)
        XCTAssertEqual(model.selected?.peripheral,id)
        XCTAssertFalse(model.reconnecting)
        try? await Task.sleep(nanoseconds:2_100_000_000)
        await settle {!model.updatingClock}
        XCTAssertEqual(radio.attempts,2)
        XCTAssertTrue(model.sessionReady)
        XCTAssertTrue(model.canSend)
        model.suspend()
    }
    func testFirmwareWatchDeadlineCancelsAStalledSettingsRead() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id)
        model.updatePollInterval=1_000_000;model.updateWatchTimeout=50_000_000
        radio.holdSettings=true
        await model.command("ota.check")
        await settle {radio.waiting != nil}
        // Clearing this flag permits later recovery; the existing read stays
        // suspended until the watch's cancellation closes the transport.
        radio.holdSettings=false
        await settle {!model.updatingClock && model.sessionReady}
        XCTAssertNil(radio.waiting)
        XCTAssertTrue(model.canSend)
        XCTAssertTrue(model.updateMessage.contains("timed out"))
        XCTAssertEqual(radio.operations.filter {$0=="ota.check"}.count,1)
        model.suspend()
    }
    func testFirmwareWatchDeadlineIncludesItsPollingDelay() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id)
        model.updatePollInterval=1_000_000_000;model.updateWatchTimeout=20_000_000
        await model.command("ota.check")
        await settle {!model.updatingClock}
        XCTAssertTrue(model.updateMessage.contains("timed out"))
        XCTAssertTrue(model.sessionReady);XCTAssertTrue(model.canSend)
        XCTAssertFalse(model.busy)
        XCTAssertEqual(radio.attempts,1,"A healthy session is retained when the watch expires between polls")
        model.suspend()
    }
    func testWiFiStartAndCompletionFailuresKeepPreviousResultsWithoutReconnecting() async {
        for failAtStart in [true,false] {
            let (model,radio,_,id)=fixture()
            await model.connect(id)
            model.networks=[["ssid":"Previous"]]
            radio.scanStartFails=failAtStart;radio.scanResultsFail = !failAtStart
            let succeeded=await model.scanWiFi(pollDelay:0)
            XCTAssertFalse(succeeded)
            XCTAssertEqual(model.networks.first?["ssid"] as? String,"Previous")
            XCTAssertFalse(model.wifiScanMessage.isEmpty)
            XCTAssertEqual(radio.scanResultsReads,failAtStart ? 0:1)
            XCTAssertEqual(radio.attempts,1)
            XCTAssertTrue(model.canSend)
            model.suspend()
        }
    }
    func testWiFiScanWaitsForCompletedResultsWithoutSavingSettings() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id)
        let result=await model.scanWiFi(pollDelay:0)
        XCTAssertTrue(result)
        XCTAssertEqual(model.networks.first?["ssid"] as? String,"Home")
        XCTAssertEqual(radio.scanResultsReads,2)
        XCTAssertFalse(model.scanningWiFi)
        XCTAssertTrue(model.wifiScanMessage.isEmpty)
        XCTAssertFalse(radio.operations.contains("settings.patch"))
        model.suspend()
    }
    func testWiFiScanStopsPollingAndRetainsPreviousResultsOnTimeout() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id)
        model.networks=[["ssid":"Previous"]]
        radio.scanNeverFinishes=true
        let result=await model.scanWiFi(pollDelay:0)
        XCTAssertFalse(result)
        XCTAssertEqual(radio.scanResultsReads,15)
        XCTAssertEqual(model.networks.first?["ssid"] as? String,"Previous")
        XCTAssertFalse(model.scanningWiFi)
        XCTAssertFalse(model.busy)
        XCTAssertTrue(model.wifiScanMessage.contains("too long"))
        XCTAssertTrue(model.canSend)
        model.suspend()
    }
    private func settle(_ condition:()->Bool) async {
        for _ in 0..<200 {
            if condition() {return}
            try? await Task.sleep(nanoseconds:1_000_000)
        }
        XCTFail("Session did not settle")
    }
    func testBackgroundReturnPreservesClockAndReconnectsWithoutPairing() async {
        let (model,radio,defaults,id)=fixture()
        await model.connect(id)
        XCTAssertTrue(model.sessionReady)
        model.suspend()
        XCTAssertEqual(model.selected?.id,"clock-a")
        XCTAssertEqual(model.settings["brightness"] as? Int,77)
        XCTAssertFalse(model.canSend)
        model.resume()
        await settle {model.sessionReady}
        XCTAssertEqual(radio.attempts,2)
        let restored=ClockModel(enableBluetooth:false,transport:SessionTransport(),preferences:defaults)
        XCTAssertEqual(restored.selected?.peripheral,id)
        model.suspend()
    }
    func testTransientTimeoutRetriesAndLoadsSettingsBeforeReady() async {
        let (model,radio,_,id)=fixture();radio.failures=1
        await model.connect(id)
        XCTAssertEqual(radio.attempts,2)
        XCTAssertTrue(model.canSend)
        XCTAssertEqual(model.fields.count,2)
        model.suspend()
    }
    func testFifthConnectionAttemptCanRecoverWithoutReplayingSaves() async {
        let (model,radio,_,id)=fixture();radio.failures=4
        await model.connect(id)
        XCTAssertEqual(radio.attempts,5)
        XCTAssertTrue(model.canSend)
        XCTAssertEqual(model.settings["brightness"] as? Int,77)
        XCTAssertFalse(radio.operations.contains("settings.patch"))
        model.suspend()
    }
    func testRecoveryContinuesPastFiveAttemptsWithoutResendingMutations() async {
        let (model,radio,_,id)=fixture();radio.failures=10
        await model.connect(id)
        XCTAssertEqual(radio.attempts,11)
        XCTAssertTrue(model.canSend)
        XCTAssertEqual(model.clocks.count,1)
        XCTAssertFalse(radio.operations.contains("settings.patch"))
        model.suspend()
    }
    func testPermanentPairingErrorStopsInsteadOfPromptingForever() async {
        let (model,radio,_,id)=fixture()
        radio.connectionError=NSError(domain:CBErrorDomain,code:CBError.peerRemovedPairingInformation.rawValue)
        await model.connect(id)
        XCTAssertEqual(radio.attempts,1)
        XCTAssertFalse(model.reconnecting)
        XCTAssertFalse(model.canSend)
        XCTAssertTrue(model.message.contains("Forget SugarClock"))
        model.suspend()
    }
    func testCompletedSchemaSurvivesAppRecreationButSettingsAreAlwaysFresh() async {
        let (model,radio,defaults,id)=fixture()
        radio.schemaPages=5
        await model.connect(id)
        XCTAssertEqual(radio.schemaRequests,[0,1,2,3,4])
        XCTAssertEqual(radio.operations.count,8)
        model.suspend()
        radio.storedSettings["brightness"]=91
        let restored=ClockModel(enableBluetooth:false,transport:radio,preferences:defaults,retryDelay:0)
        XCTAssertTrue(restored.settings.isEmpty)
        await restored.connect(id)
        XCTAssertEqual(radio.schemaRequests,[0,1,2,3,4])
        XCTAssertEqual(restored.settings["brightness"] as? Int,91)
        XCTAssertTrue(restored.canSend)
        XCTAssertEqual(Array(radio.operations.dropFirst(8)),["hello","settings.get","status.get"])
        restored.suspend()
    }
    func testRebootAndFirmwareChangeInvalidateSchemaEvenWithoutVersionBump() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id)
        model.suspend();radio.bootID=2
        await model.connect(id) // Suspended sessions must not initiate work.
        XCTAssertEqual(radio.schemaRequests,[0])
        model.resume();await settle {model.canSend}
        XCTAssertEqual(radio.schemaRequests,[0,0])
        model.suspend();radio.firmware="2";model.resume();await settle {model.canSend}
        XCTAssertEqual(radio.schemaRequests,[0,0,0])
        model.suspend()
    }
    func testInterruptedSchemaResumesOnlyAfterVerifyingSameBoot() async {
        let (model,radio,_,id)=fixture()
        radio.schemaPages=3;radio.failSchemaPage=1;radio.schemaFailuresRemaining=1
        await model.connect(id)
        XCTAssertEqual(radio.attempts,2)
        XCTAssertEqual(radio.schemaRequests,[0,1,1,2])
        XCTAssertEqual(model.fields.count,4)
        XCTAssertTrue(model.canSend)
        model.suspend()
    }
    func testInterruptedSchemaRestartsAfterClockReboots() async {
        let (model,radio,_,id)=fixture()
        radio.schemaPages=3;radio.failSchemaPage=1;radio.schemaFailuresRemaining=1;radio.rebootOnSchemaFailure=true
        await model.connect(id)
        XCTAssertEqual(radio.schemaRequests,[0,1,0,1,2])
        XCTAssertEqual(model.fields.count,4)
        XCTAssertTrue(model.canSend)
        model.suspend()
    }
    func testCancelDuringBackoffStopsAllLaterAttemptsAndAllowsRetry() async {
        let (_,radio,defaults,id)=fixture()
        let model=ClockModel(enableBluetooth:false,loadSaved:false,transport:radio,preferences:defaults,retryDelay:100_000_000)
        model.clocks=[SavedClock(id:"clock-a",peripheral:id,nickname:"Bedside")];model.selected=model.clocks[0]
        radio.failures=100
        let attempt=Task {await model.connect(id)}
        await settle {model.connectionState=="Waiting for clock…"}
        model.cancelConnection();await attempt.value
        try? await Task.sleep(nanoseconds:120_000_000)
        XCTAssertEqual(radio.attempts,1)
        XCTAssertFalse(model.busy)
        radio.failures=0
        await model.retrySelected()
        XCTAssertTrue(model.canSend)
        model.suspend()
    }
    func testCorruptSchemaCacheFallsBackToDevice() async {
        let (model,radio,defaults,id)=fixture()
        defaults.set(Data("not JSON".utf8),forKey:"schema.v1.clock-a")
        await model.connect(id)
        XCTAssertEqual(radio.schemaRequests,[0])
        XCTAssertTrue(model.canSend)
        model.suspend()
    }
    func testRemovingClockDeletesSchemaCache() async {
        let (model,radio,defaults,id)=fixture()
        await model.connect(id)
        XCTAssertNotNil(defaults.data(forKey:"schema.v1.clock-a"))
        model.remove(model.clocks[0])
        XCTAssertNil(defaults.data(forKey:"schema.v1.clock-a"))
        XCTAssertTrue(model.fields.isEmpty)
        XCTAssertFalse(radio.connected)
        model.suspend()
    }
    func testStaleConnectedLinkIsReplacedByHealthCheck() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id)
        radio.failNextRead=true // Simulate a stale link still reported as connected by iOS.
        await model.checkConnection()
        await settle {model.sessionReady}
        XCTAssertEqual(radio.attempts,2)
        model.suspend()
    }
    func testForegroundRadioDropAutomaticallyReconnectsSavedClock() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id)
        radio.close()
        await settle {radio.attempts==2 && model.sessionReady}
        XCTAssertEqual(model.selected?.peripheral,id)
        XCTAssertEqual(model.clocks.count,1)
        model.suspend()
    }
    func testCancelStopsRetriesAndKeepsSavedClock() async {
        let (model,radio,_,_)=fixture();radio.holdConnection=true
        model.resume()
        await settle {radio.waiting != nil}
        XCTAssertFalse(model.canSend)
        model.stopReconnecting()
        await settle {!model.busy}
        XCTAssertEqual(radio.attempts,1)
        XCTAssertFalse(model.sessionReady)
        XCTAssertEqual(model.clocks.count,1)
        model.suspend()
    }
    func testLostSaveIsNeverReplayedDuringRecovery() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id);radio.failSave=true
        let saved=await model.save(["brightness":99])
        XCTAssertFalse(saved)
        await settle {model.sessionReady}
        XCTAssertEqual(radio.operations.filter{$0=="settings.patch"}.count,1)
        XCTAssertEqual(model.saveReceipt(for:["brightness"])?.phase,.unconfirmed)
        model.suspend()
    }
    func testInterruptedSaveIsUnconfirmedWhileRecoveryWaitsForMissingClock() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id)
        radio.failSave=true;radio.holdConnection=true
        let saved=await model.save(["brightness":99])
        XCTAssertFalse(saved)
        await settle {radio.waiting != nil}
        XCTAssertTrue(model.reconnecting)
        XCTAssertEqual(model.saveReceipt(for:["brightness"])?.phase,.unconfirmed)
        XCTAssertEqual(radio.operations.filter {$0=="settings.patch"}.count,1)
        model.suspend()
        await settle {!model.busy}
    }
    func testSaveConfirmationDoesNotDependOnStatusAndSurvivesReconnect() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id);radio.failStatus=true
        let before=radio.operations.filter{$0=="status.get"}.count
        let saved=await model.save(["brightness":99])
        XCTAssertTrue(saved)
        XCTAssertEqual(model.settings["brightness"] as? Int,99)
        XCTAssertEqual(radio.operations.filter{$0=="status.get"}.count,before)
        let receipt=model.saveReceipt(for:["brightness"])!
        guard case .saved = receipt.phase else {return XCTFail("Save not confirmed")}
        radio.failStatus=false;radio.close()
        await settle {radio.attempts==2 && model.sessionReady}
        XCTAssertEqual(model.saveReceipt(for:["brightness"])?.phase,receipt.phase)
        model.suspend()
    }
    func testReadbackAfterDisconnectConfirmsWithoutResendingSave() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id);radio.failSettingsAfterSave=true
        let saved=await model.save(["brightness":99])
        XCTAssertFalse(saved)
        await settle {model.sessionReady}
        guard case .saved = model.saveReceipt(for:["brightness"])?.phase else {return XCTFail("Readback not confirmed")}
        XCTAssertEqual(radio.operations.filter{$0=="settings.patch"}.count,1)
        model.suspend()
    }
    func testReadbackMismatchNeverClaimsSuccess() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id);radio.ignorePatch=true
        let saved=await model.save(["brightness":99])
        XCTAssertFalse(saved)
        guard case .failed = model.saveReceipt(for:["brightness"])?.phase else {return XCTFail("Mismatch not surfaced")}
        model.suspend()
    }
    func testMatchingReadbackRequiresDurableStorageEvenWithAcknowledgment() async throws {
        for acknowledgmentLost in [false,true] {
            for durability:Bool? in [false,nil] {
                let (model,radio,_,id)=fixture()
                await model.connect(id)
                radio.durable=durability;radio.loseSaveAck=acknowledgmentLost
                let saved=await model.save(["brightness":99])
                XCTAssertFalse(saved)
                await settle {model.canSend}
                XCTAssertEqual(model.saveReceipt(for:["brightness"])?.phase,.unconfirmed)
                XCTAssertEqual(model.settings["brightness"] as? Int,99)
                // A later durable readback may confirm the original write, but
                // recovery must never issue another settings.patch.
                radio.durable=true
                try await model.refresh()
                guard case .saved = model.saveReceipt(for:["brightness"])?.phase else {
                    model.suspend();return XCTFail("Durable readback did not confirm save")
                }
                XCTAssertEqual(radio.operations.filter{$0=="settings.patch"}.count,1)
                model.suspend()
            }
        }
    }
    func testMissingSecretAcknowledgmentCannotBeConfirmedByConfiguredFlag() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id);radio.loseSaveAck=true
        let saved=await model.save(["dexcom_password":"test-replacement"])
        XCTAssertFalse(saved)
        await settle {model.sessionReady}
        XCTAssertEqual(model.saveReceipt(for:["dexcom_password"])?.phase,.unconfirmed)
        XCTAssertEqual(radio.operations.filter{$0=="settings.patch"}.count,1)
        model.suspend()
    }
    func testReceiptsDoNotAppearOnUnrelatedPageOrClock() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id)
        _=await model.save(["brightness":99])
        XCTAssertNil(model.saveReceipt(for:["alert_enabled"]))
        let second=UUID();radio.identity="clock-b"
        model.clocks.append(SavedClock(id:"clock-b",peripheral:second,nickname:"Kitchen"))
        await model.connect(second)
        XCTAssertNil(model.saveReceipt(for:["brightness"]))
        model.suspend()
    }
    func testLoadedSettingsStayAvailableDuringQuietReconnect() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id);radio.holdConnection=true;radio.close()
        await settle {radio.waiting != nil}
        XCTAssertTrue(model.quietReconnect)
        XCTAssertEqual(model.settings["brightness"] as? Int,77)
        XCTAssertEqual(model.fields.count,2)
        XCTAssertFalse(model.canSend)
        model.suspend()
    }
    func testNewEditsSurviveDelayedSaveVerification() {
        let fields:[[String:Any]]=[["key":"brightness","type":"int"]]
        var draft=SettingsDraft(settings:["brightness":77],fields:fields)
        draft.setText("99",key:"brightness")
        let submitted=draft
        draft.setText("120",key:"brightness")
        draft.confirm(submitted:submitted,settings:["brightness":99],fields:fields)
        XCTAssertEqual(draft.text["brightness"],"120")
        XCTAssertEqual(draft.changed,["brightness"])
        var unchanged=submitted
        unchanged.confirm(submitted:submitted,settings:["brightness":99],fields:fields)
        XCTAssertTrue(unchanged.changed.isEmpty)
        XCTAssertEqual(unchanged.text["brightness"],"99")
    }
    func testWrongIdentityNeverLoadsSettingsOrRetries() async {
        let (model,radio,_,id)=fixture();radio.identity="different-clock"
        await model.connect(id)
        XCTAssertFalse(model.sessionReady)
        XCTAssertEqual(radio.attempts,1)
        XCTAssertFalse(radio.operations.contains("settings.get"))
        model.suspend()
    }
    func testCancelPendingConnectAndResumeDoesNotStrandBusyState() async {
        let (model,radio,_,_)=fixture();radio.holdConnection=true
        model.resume()
        await settle {radio.waiting != nil}
        model.suspend();radio.holdConnection=false;model.resume()
        await settle {model.sessionReady}
        XCTAssertFalse(model.busy)
        XCTAssertEqual(radio.attempts,2)
        model.suspend()
    }
    func testCanSwitchAwayFromPendingConnectOrStalledHello() async {
        for helloStalled in [false,true] {
            let (model,radio,_,id)=fixture()
            let second=UUID()
            model.clocks.append(SavedClock(id:"clock-b",peripheral:second,nickname:"Kitchen"))
            radio.holdConnection = !helloStalled;radio.holdHello=helloStalled
            let first=Task {await model.connect(id)}
            await settle {radio.waiting != nil}
            XCTAssertTrue(model.reconnecting)
            XCTAssertTrue(model.canChooseAnotherClock)
            radio.holdConnection=false;radio.holdHello=false;radio.identity="clock-b"
            await model.connect(second)
            await first.value
            XCTAssertTrue(model.sessionReady)
            XCTAssertTrue(model.canSend)
            XCTAssertEqual(model.selected?.peripheral,second)
            XCTAssertEqual(radio.attempts,2)
            XCTAssertFalse(radio.operations.contains("settings.patch"))
            model.suspend()
        }
    }
    func testStopConnectingStaysStoppedUntilExplicitRetry() async {
        let (model,radio,_,id)=fixture();radio.holdConnection=true
        let first=Task {await model.connect(id)}
        await settle {radio.waiting != nil}
        model.cancelConnection()
        await first.value
        XCTAssertFalse(model.busy)
        XCTAssertFalse(model.reconnecting)
        XCTAssertEqual(model.connectionState,"Not connected")
        radio.isPoweredOn=false;radio.isPoweredOn=true
        await Task.yield();await Task.yield()
        XCTAssertEqual(radio.attempts,1)
        radio.holdConnection=false
        await model.retrySelected()
        XCTAssertTrue(model.sessionReady)
        XCTAssertEqual(radio.attempts,2)
        model.suspend()
    }
    func testLatestClockSelectionWinsWhileOldAttemptDrains() async {
        let (model,radio,_,id)=fixture();radio.holdConnection=true
        let second=UUID(),third=UUID()
        model.clocks += [SavedClock(id:"clock-b",peripheral:second,nickname:"Kitchen"),SavedClock(id:"clock-c",peripheral:third,nickname:"Office")]
        let first=Task {await model.connect(id)}
        await settle {radio.waiting != nil}
        let next=Task {await model.connect(second)}
        let last=Task {await model.connect(third)}
        await settle {radio.waiting != nil && radio.attempts>1}
        radio.holdConnection=false;radio.identity="clock-c"
        let pending=radio.waiting;radio.waiting=nil;pending?.resume()
        await first.value;await next.value;await last.value
        XCTAssertEqual(model.selected?.peripheral,third)
        XCTAssertTrue(model.canSend)
        XCTAssertFalse(radio.operations.contains("settings.patch"))
        model.suspend()
    }
    func testConnectionControlsCannotInterruptWritesOrUpdates() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id)
        radio.holdSave=true
        let saving=Task {await model.save(["brightness":99])}
        await settle {radio.waiting != nil}
        XCTAssertFalse(model.canChooseAnotherClock)
        model.cancelConnection();await model.connect(UUID())
        XCTAssertTrue(model.sessionReady)
        XCTAssertEqual(radio.attempts,1)
        radio.holdSave=false
        let pending=radio.waiting;radio.waiting=nil;pending?.resume()
        let saved=await saving.value
        XCTAssertTrue(saved)
        XCTAssertEqual(radio.operations.filter {$0=="settings.patch"}.count,1)
        await model.command("ota.check")
        XCTAssertFalse(model.canChooseAnotherClock)
        model.cancelConnection();await model.connect(UUID())
        XCTAssertTrue(model.updatingClock)
        XCTAssertEqual(model.selected?.peripheral,id)
        model.suspend()
    }
    func testNewClockRetriesAreBoundedWithoutSavingOrBlockingDiscovery() async {
        let (model,radio,_,_)=fixture()
        model.disconnect();model.clocks=[]
        radio.failures=100
        await model.connect(UUID())
        XCTAssertEqual(radio.attempts,SessionPolicy.newClockMaximumAttempts)
        XCTAssertFalse(model.busy)
        XCTAssertFalse(model.reconnecting)
        XCTAssertFalse(model.sessionReady)
        XCTAssertTrue(model.canChooseAnotherClock)
        XCTAssertTrue(model.message.contains("middle button"))
        XCTAssertTrue(model.clocks.isEmpty)
        radio.isPoweredOn=false;radio.isPoweredOn=true
        await Task.yield();await Task.yield()
        XCTAssertEqual(radio.attempts,SessionPolicy.newClockMaximumAttempts)
        model.suspend()
    }
    func testPartialAdditionStaysBoundedAcrossRetryAndAppRecreation() async throws {
        for failsDuringSchema in [false,true] {
            let (model,radio,defaults,_)=fixture()
            model.clocks=[];model.disconnect()
            let newID=UUID()
            radio.failSettings = !failsDuringSchema
            radio.failSchemaPage=failsDuringSchema ? 0:nil
            radio.schemaFailuresRemaining=100
            await model.connect(newID)
            XCTAssertEqual(radio.attempts,3)
            XCTAssertEqual(radio.operations.filter {$0=="hello"}.count,3)
            XCTAssertEqual(model.selected?.peripheral,newID) // Verified, not added yet.
            XCTAssertFalse(model.sessionReady)
            XCTAssertFalse(model.busy)
            XCTAssertTrue(model.clocks.isEmpty)
            let firstSaved=try JSONDecoder().decode([SavedClock].self,from:try XCTUnwrap(defaults.data(forKey:"clocks.v1")))
            XCTAssertTrue(firstSaved.isEmpty)

            await model.retrySelected()
            XCTAssertEqual(radio.attempts,6)
            XCTAssertFalse(model.busy)
            XCTAssertTrue(model.clocks.isEmpty)
            model.suspend()

            let restored=ClockModel(enableBluetooth:false,transport:radio,preferences:defaults,retryDelay:0)
            restored.resume()
            await Task.yield();await Task.yield()
            XCTAssertEqual(radio.attempts,6)
            XCTAssertNil(restored.selected)
            XCTAssertTrue(restored.clocks.isEmpty)
            await restored.connect(newID)
            XCTAssertEqual(radio.attempts,9)
            XCTAssertFalse(restored.busy)
            XCTAssertTrue(restored.clocks.isEmpty)

            radio.failSettings=false;radio.schemaFailuresRemaining=0
            await restored.retrySelected()
            XCTAssertTrue(restored.sessionReady)
            XCTAssertEqual(restored.clocks.count,1)
            XCTAssertEqual(restored.clocks[0].peripheral,newID)
            let completed=try JSONDecoder().decode([SavedClock].self,from:try XCTUnwrap(defaults.data(forKey:"clocks.v1")))
            XCTAssertEqual(completed.map(\.peripheral),[newID])
            XCTAssertEqual(completed.map(\.nickname),["Bedside Clock"])
            restored.suspend()
        }
    }
    func testFailedPeripheralReplacementPreservesExistingNicknameAndIdentifier() async throws {
        let (model,radio,defaults,oldID)=fixture()
        model.clocks[0].nickname="My custom bedside name";model.selected=model.clocks[0];model.remember()
        let replacementID=UUID()
        radio.failSchemaPage=0;radio.schemaFailuresRemaining=100
        await model.connect(replacementID)
        XCTAssertEqual(radio.attempts,3)
        XCTAssertEqual(model.clocks.map(\.peripheral),[oldID])
        XCTAssertEqual(model.clocks.map(\.nickname),["My custom bedside name"])
        let saved=try JSONDecoder().decode([SavedClock].self,from:try XCTUnwrap(defaults.data(forKey:"clocks.v1")))
        XCTAssertEqual(saved.map(\.peripheral),[oldID])
        XCTAssertEqual(saved.map(\.nickname),["My custom bedside name"])
        radio.schemaFailuresRemaining=0
        await model.retrySelected()
        XCTAssertTrue(model.sessionReady)
        XCTAssertEqual(model.clocks.map(\.peripheral),[replacementID])
        XCTAssertEqual(model.clocks.map(\.nickname),["My custom bedside name"])
        XCTAssertEqual(model.clocks.map(\.id),["clock-a"])
        model.suspend()
    }
    func testReplacementPeripheralRestoresPendingWorkspaceBeforePersisting() async throws {
        let store=MemoryLocalSettingsStore()
        let (model,radio,defaults,id)=fixture(store:store)
        await model.connect(id);editBrightness(model,"99")
        let submitted=model.settingsDraft
        let cached=try LocalSettingsSnapshot(settings:radio.storedSettings,fields:model.fields,draft:submitted,submittedDraft:submitted)
        try store.save(cached,clockID:"clock-a");model.remember();model.suspend()
        let restored=ClockModel(enableBluetooth:false,loadSaved:false,transport:radio,preferences:defaults,retryDelay:0,localSettingsStore:store)
        restored.clocks=model.clocks
        await restored.connect(UUID())
        XCTAssertTrue(restored.sessionReady)
        XCTAssertEqual(restored.selected?.id,"clock-a")
        XCTAssertEqual(restored.pendingChangeCount,1)
        XCTAssertEqual(try store.load(clockID:"clock-a")?.draft,submitted)
        XCTAssertNotNil(try store.load(clockID:"clock-a")?.submittedDraft)
        restored.suspend()
    }
    func testRenameDuringReplacementSchemaLoadKeepsVerifiedPeripheralAndLatestName() async throws {
        let (model,radio,defaults,oldID)=fixture()
        model.remember()
        let replacementID=UUID()
        radio.holdSchema=true
        let replacing=Task {await model.connect(replacementID)}
        await settle {radio.waiting != nil && radio.operations.last=="schema.get"}
        XCTAssertEqual(model.selected?.peripheral,replacementID)
        XCTAssertEqual(model.clocks[0].peripheral,oldID)
        // Match Save name in ClockDetailsView while a read-only session is loading.
        model.clocks[0].nickname="Renamed during connection"
        model.selected=model.clocks[0]
        model.remember()
        radio.holdSchema=false
        let pending=radio.waiting;radio.waiting=nil;pending?.resume()
        await replacing.value
        XCTAssertTrue(model.canSend)
        XCTAssertEqual(model.selected?.id,"clock-a")
        XCTAssertEqual(model.selected?.peripheral,replacementID)
        XCTAssertEqual(model.selected?.nickname,"Renamed during connection")
        XCTAssertEqual(model.clocks.map(\.peripheral),[replacementID])
        XCTAssertEqual(model.clocks.map(\.nickname),["Renamed during connection"])
        let saved=try JSONDecoder().decode([SavedClock].self,from:try XCTUnwrap(defaults.data(forKey:"clocks.v1")))
        XCTAssertEqual(saved.map(\.peripheral),[replacementID])
        XCTAssertEqual(saved.map(\.nickname),["Renamed during connection"])
        model.suspend()
    }
    func testSavedClockKeepsRecoveringAfterRepeatedPostHelloSchemaFailures() async {
        let (model,radio,_,id)=fixture()
        radio.failSchemaPage=0;radio.schemaFailuresRemaining=4
        await model.connect(id)
        XCTAssertEqual(radio.attempts,5)
        XCTAssertEqual(radio.operations.filter {$0=="hello"}.count,5)
        XCTAssertTrue(model.sessionReady)
        XCTAssertEqual(model.clocks.count,1)
        XCTAssertEqual(model.clocks[0].peripheral,id)
        model.suspend()
    }
    func testAddClockDrainsSavedClockRecoveryAndDoesNotReconnectIt() async {
        let (model,radio,_,_)=fixture()
        radio.holdConnection=true
        model.resume()
        await settle {radio.waiting != nil}
        let prepared=await model.prepareToAddClock()
        XCTAssertTrue(prepared)
        XCTAssertNil(model.selected)
        XCTAssertFalse(model.busy)
        XCTAssertFalse(model.reconnecting)
        XCTAssertTrue(model.settings.isEmpty)
        XCTAssertEqual(model.clocks.count,1)
        radio.isPoweredOn=false;radio.isPoweredOn=true
        await Task.yield();await Task.yield()
        XCTAssertEqual(radio.attempts,1)
        radio.holdConnection=false;radio.identity="clock-b"
        let second=UUID()
        await model.connect(second)
        XCTAssertTrue(model.canSend)
        XCTAssertEqual(model.selected?.peripheral,second)
        XCTAssertEqual(model.clocks.map(\.id),["clock-a","clock-b"])
        model.suspend()
    }
    func testAddClockCannotInterruptSettingsWriteOrUpdate() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id)
        radio.holdSave=true
        let saving=Task {await model.save(["brightness":99])}
        await settle {radio.waiting != nil}
        let duringSave=await model.prepareToAddClock()
        XCTAssertFalse(duringSave)
        XCTAssertTrue(radio.connected)
        radio.holdSave=false
        let pending=radio.waiting;radio.waiting=nil;pending?.resume()
        let saved=await saving.value
        XCTAssertTrue(saved)
        await model.command("ota.check")
        let duringUpdate=await model.prepareToAddClock()
        XCTAssertFalse(duringUpdate)
        XCTAssertTrue(model.updatingClock)
        model.suspend()
    }
    func testWarmReconnectLoadsActualSettingsWithoutWaitingForStatus() async throws {
        let (model,radio,_,id)=fixture()
        await model.connect(id)
        let previousStatusRefresh=try XCTUnwrap(model.lastStatusRefresh)
        let before=radio.operations.count
        radio.storedSettings["brightness"]=93
        radio.failStatus=true
        radio.close()
        await settle {radio.attempts==2 && model.sessionReady}
        XCTAssertEqual(Array(radio.operations.dropFirst(before)),["hello","settings.get"])
        XCTAssertEqual(model.settings["brightness"] as? Int,93)
        XCTAssertEqual(model.lastStatusRefresh,previousStatusRefresh)
        XCTAssertTrue(model.canSend)
        XCTAssertFalse(radio.operations.contains("settings.patch"))
        radio.failStatus=false
        await model.checkConnection()
        XCTAssertGreaterThan(try XCTUnwrap(model.lastStatusRefresh),previousStatusRefresh)
        model.suspend()
    }
    func testClockRebootRefreshesStatusAlongsideInvalidatedSchema() async throws {
        let (model,radio,_,id)=fixture()
        await model.connect(id)
        let before=radio.operations.count
        let previousStatus=try XCTUnwrap(model.lastStatusRefresh)
        radio.bootID+=1;radio.close()
        await settle {radio.attempts==2 && model.sessionReady}
        XCTAssertEqual(Array(radio.operations.dropFirst(before)),["hello","settings.get","status.get","schema.get"])
        XCTAssertGreaterThan(try XCTUnwrap(model.lastStatusRefresh),previousStatus)
        model.suspend()
    }
    func testStopAddingUnpairedClockReturnsControlWithoutSelectingSavedClock() async {
        let (model,radio,_,_)=fixture()
        _=await model.prepareToAddClock()
        radio.holdConnection=true
        let adding=Task {await model.connect(UUID())}
        await settle {radio.waiting != nil}
        model.cancelConnection()
        await adding.value
        XCTAssertNil(model.selected)
        XCTAssertFalse(model.busy)
        XCTAssertFalse(model.reconnecting)
        XCTAssertEqual(model.clocks.count,1)
        model.suspend()
    }
    private func editBrightness(_ model:ClockModel,_ value:String) {
        var draft=model.settingsDraft;draft.setText(value,key:"brightness");model.setDraft(draft)
    }
    func testOfflineDraftSurvivesRecreationWithoutSendingOrPretendingConnected() async throws {
        let store=MemoryLocalSettingsStore()
        let (model,radio,defaults,id)=fixture(store:store)
        await model.connect(id)
        var draft=model.settingsDraft
        draft.setText("99",key:"brightness")
        draft.setSecretAction(1,key:"dexcom_password");draft.setText("pending-secret",key:"dexcom_password")
        model.setDraft(draft);model.suspend()
        let restored=ClockModel(enableBluetooth:false,transport:radio,preferences:defaults,retryDelay:0,localSettingsStore:store)
        XCTAssertTrue(restored.hasLoadedSettings)
        XCTAssertFalse(restored.sessionReady)
        XCTAssertEqual(restored.settings["brightness"] as? Int,77)
        XCTAssertEqual(restored.pendingChangeCount,2)
        XCTAssertEqual(restored.settingsDraft.text["dexcom_password"],"pending-secret")
        XCTAssertNotNil(restored.lastSettingsRefresh)
        XCTAssertFalse(radio.operations.contains("settings.patch"))
        radio.holdConnection=true;restored.resume()
        await settle {radio.waiting != nil}
        XCTAssertFalse(radio.operations.contains("settings.patch"))
        restored.suspend()
    }
    func testExplicitOfflineUpdateWaitsAndPreservesEditsMadeWhileWaitingAndSending() async throws {
        for editDuringWrite in [false,true] {
            let store=MemoryLocalSettingsStore()
            let (model,radio,_,id)=fixture(store:store)
            await model.connect(id);editBrightness(model,"99")
            radio.holdConnection = !editDuringWrite;radio.holdSave=editDuringWrite
            if !editDuringWrite {radio.close();await settle {radio.waiting != nil}}
            let update=Task {await model.updateSettings(pollDelay:1_000_000)}
            await settle {editDuringWrite ? model.settingsUpdatePhase == .sending && radio.waiting != nil:model.settingsUpdatePhase == .waiting}
            editBrightness(model,"120")
            radio.holdConnection=false;radio.holdSave=false
            let pending=radio.waiting;radio.waiting=nil;pending?.resume()
            await update.value
            XCTAssertEqual(radio.operations.filter {$0=="settings.patch"}.count,1)
            XCTAssertEqual(model.settings["brightness"] as? Int,99)
            XCTAssertEqual(model.settingsDraft.text["brightness"],"120")
            XCTAssertEqual(model.settingsDraft.changed,["brightness"])
            XCTAssertNil(try store.load(clockID:"clock-a")?.submittedDraft)
            XCTAssertEqual(try store.load(clockID:"clock-a")?.draft.text["brightness"],"120")
            model.suspend()
        }
    }
    func testUpdateReadOnlyPreflightRetriesWithoutReplayingMutation() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id);editBrightness(model,"99")
        radio.settingsFailuresRemaining=1
        await model.updateSettings(pollDelay:1_000_000)
        XCTAssertEqual(radio.attempts,2)
        XCTAssertEqual(radio.operations.filter {$0=="settings.patch"}.count,1)
        XCTAssertEqual(model.settings["brightness"] as? Int,99)
        XCTAssertEqual(model.pendingChangeCount,0)
        model.suspend()
    }
    func testUpdateTimeoutAndExplicitCancellationKeepDraftWithoutMutation() async {
        for timedOut in [false,true] {
            let (model,radio,_,id)=fixture()
            await model.connect(id);editBrightness(model,"99")
            radio.holdConnection=true;radio.close();await settle {radio.waiting != nil}
            let update=Task {await model.updateSettings(timeout:timedOut ? 0.02:90,pollDelay:1_000_000)}
            await settle {model.settingsUpdatePhase == .waiting}
            if !timedOut {model.cancelSettingsUpdate()}
            await update.value
            XCTAssertEqual(model.settingsUpdatePhase,.idle)
            XCTAssertEqual(model.pendingChangeCount,1)
            XCTAssertFalse(radio.operations.contains("settings.patch"))
            XCTAssertTrue(model.settingsUpdateMessage.contains(timedOut ? "time":"cancelled"))
            model.suspend()
        }
    }
    func testCancellingOrTimingOutFreshReadNeverAttemptsMutation() async {
        for timeout in [false,true] {
            let (model,radio,_,id)=fixture()
            await model.connect(id);editBrightness(model,"99");radio.holdSettings=true
            let update=Task {await model.updateSettings(timeout:timeout ? 0.02:90,pollDelay:1_000_000)}
            await settle {radio.waiting != nil && model.settingsUpdatePhase == .waiting}
            if !timeout {model.cancelSettingsUpdate()}
            await update.value
            XCTAssertFalse(radio.operations.contains("settings.patch"))
            XCTAssertEqual(model.pendingChangeCount,1)
            radio.holdSettings=false;model.suspend()
        }
    }
    func testBackgroundSwitchAndRemovalCancelOnlyUnsentUpdate() async {
        for action in ["background","switch","remove"] {
            let store=MemoryLocalSettingsStore()
            let (model,radio,_,id)=fixture(store:store)
            await model.connect(id);editBrightness(model,"99")
            radio.holdConnection=true;radio.close();await settle {radio.waiting != nil}
            let update=Task {await model.updateSettings(pollDelay:1_000_000)}
            await settle {model.settingsUpdatePhase == .waiting}
            if action=="background" {model.suspend()}
            else if action=="remove" {model.remove(model.clocks[0])}
            else {
                let second=UUID();radio.holdConnection=false;radio.identity="clock-b"
                await model.connect(second)
                XCTAssertEqual(model.selected?.id,"clock-b")
            }
            await update.value
            XCTAssertFalse(radio.operations.contains("settings.patch"))
            if action=="remove" {XCTAssertNil(try? store.load(clockID:"clock-a"))}
            else {XCTAssertEqual(try? store.load(clockID:"clock-a")?.draft.text["brightness"],"99")}
            model.suspend()
        }
    }
    func testConflictingAndUnsupportedDraftChangesNeverTransmit() async {
        for externalConflict in [false,true] {
            let (model,radio,_,id)=fixture()
            await model.connect(id);editBrightness(model,"99")
            if externalConflict {radio.storedSettings["brightness"]=88}
            else {model.fields.removeAll {$0["key"] as? String=="brightness"}}
            await model.updateSettings(pollDelay:1_000_000)
            XCTAssertFalse(radio.operations.contains("settings.patch"))
            XCTAssertEqual(model.pendingChangeCount,1)
            XCTAssertFalse(model.settingsUpdateMessage.isEmpty)
            model.suspend()
        }
    }
    func testOversizedUpdateKeepsReplacementSecretWithoutSplittingRequests() async {
        let (model,radio,_,id)=fixture()
        radio.maximumMessage=150
        await model.connect(id)
        var draft=model.settingsDraft;draft.setSecretAction(1,key:"dexcom_password");draft.setText(String(repeating:"é",count:100),key:"dexcom_password");model.setDraft(draft)
        await model.updateSettings(pollDelay:1_000_000)
        XCTAssertFalse(radio.operations.contains("settings.patch"))
        XCTAssertEqual(model.pendingChangeCount,1)
        XCTAssertTrue(model.settingsUpdateMessage.contains("message size"))
        model.suspend()
    }
    func testUnconfirmedSecretUpdatePersistsButNeverReplaysAcrossRecoveryOrRelaunch() async throws {
        let store=MemoryLocalSettingsStore()
        let (model,radio,defaults,id)=fixture(store:store)
        await model.connect(id)
        var draft=model.settingsDraft;draft.setSecretAction(1,key:"dexcom_password");draft.setText("replacement",key:"dexcom_password");model.setDraft(draft)
        radio.loseSaveAck=true
        await model.updateSettings(pollDelay:1_000_000)
        await settle {model.sessionReady}
        XCTAssertEqual(radio.operations.filter {$0=="settings.patch"}.count,1)
        XCTAssertEqual(model.pendingChangeCount,1)
        XCTAssertNotNil(try store.load(clockID:"clock-a")?.submittedDraft)
        XCTAssertEqual(model.saveReceipt(for:["dexcom_password"])?.phase,.unconfirmed)
        model.suspend()
        let restored=ClockModel(enableBluetooth:false,transport:radio,preferences:defaults,retryDelay:0,localSettingsStore:store)
        XCTAssertEqual(restored.saveReceipt(for:["dexcom_password"])?.phase,.unconfirmed)
        await restored.connect(id)
        XCTAssertEqual(radio.operations.filter {$0=="settings.patch"}.count,1)
        XCTAssertEqual(restored.pendingChangeCount,1)
        restored.suspend()
    }
    func testDiscardedUnconfirmedSecretIsRemovedFromEveryStoredDraft() async throws {
        let store=MemoryLocalSettingsStore()
        let (model,radio,defaults,id)=fixture(store:store)
        await model.connect(id)
        var draft=model.settingsDraft
        draft.setSecretAction(1,key:"dexcom_password")
        draft.setText("discarded-test-replacement",key:"dexcom_password")
        draft.setText("99",key:"brightness");model.setDraft(draft)
        radio.loseSaveAck=true
        await model.updateSettings(pollDelay:1_000_000)
        await settle {model.sessionReady}
        model.discardSettingChange("dexcom_password")
        let snapshot=try XCTUnwrap(store.load(clockID:"clock-a"))
        XCTAssertNil(snapshot.draft.text["dexcom_password"])
        XCTAssertNil(snapshot.submittedDraft?.text["dexcom_password"])
        XCTAssertTrue(snapshot.submittedDraft?.changed.contains("dexcom_password")==true,
                      "Keep the uncertainty marker without the replacement value")
        XCTAssertEqual(snapshot.submittedDraft?.text["brightness"],"99")
        XCTAssertFalse(String(decoding:try JSONEncoder().encode(snapshot),as:UTF8.self).contains("discarded-test-replacement"))
        model.suspend()
        let restored=ClockModel(enableBluetooth:false,transport:radio,preferences:defaults,retryDelay:0,localSettingsStore:store)
        XCTAssertEqual(restored.saveReceipt(for:["dexcom_password"])?.phase,.unconfirmed)
        await restored.connect(id)
        XCTAssertEqual(radio.operations.filter {$0=="settings.patch"}.count,1)
        XCTAssertNil(try store.load(clockID:"clock-a")?.submittedDraft?.text["dexcom_password"])
        restored.suspend()
    }
    func testSingleSecretDiscardCanRetryAfterSecureStorageFailure() async throws {
        let store=FailingLocalSettingsStore()
        let (model,radio,_,id)=fixture(store:store)
        await model.connect(id)
        var draft=model.settingsDraft
        draft.setSecretAction(1,key:"dexcom_password");draft.setText("retry-discard-test",key:"dexcom_password");model.setDraft(draft)
        radio.loseSaveAck=true;await model.updateSettings(pollDelay:1_000_000)
        await settle {model.sessionReady}
        store.failSave=true;model.discardSettingChange("dexcom_password")
        XCTAssertEqual(model.settingsDraft.text["dexcom_password"],"retry-discard-test")
        XCTAssertTrue(model.settingsUpdateMessage.contains("Couldn’t discard"))
        XCTAssertFalse(model.canChooseAnotherClock)
        store.failSave=false;model.discardSettingChange("dexcom_password")
        let saved=try XCTUnwrap(store.memory.load(clockID:"clock-a"))
        XCTAssertNil(saved.draft.text["dexcom_password"])
        XCTAssertNil(saved.submittedDraft?.text["dexcom_password"])
        XCTAssertTrue(model.canChooseAnotherClock)
        XCTAssertEqual(model.settingsUpdateMessage,"Local changes discarded.")
        model.suspend()
    }
    func testPersistenceFailedRemainsUnconfirmedUntilDurableReadbackWithoutReplay() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id);editBrightness(model,"99")
        radio.failPersistence=true;radio.durable=false
        await model.updateSettings(pollDelay:1_000_000)
        await settle {model.sessionReady}
        XCTAssertEqual(model.saveReceipt(for:["brightness"])?.phase,.unconfirmed)
        XCTAssertEqual(model.pendingChangeCount,1)
        radio.durable=true
        try? await model.refresh()
        XCTAssertEqual(model.pendingChangeCount,0)
        XCTAssertEqual(radio.operations.filter {$0=="settings.patch"}.count,1)
        model.suspend()
    }
    func testSecureStoreFailurePreventsSendingAndLosingDraftOnSwitch() async {
        let store=FailingLocalSettingsStore()
        let (model,radio,_,id)=fixture(store:store)
        await model.connect(id);store.failSave=true;editBrightness(model,"99")
        XCTAssertFalse(model.canChooseAnotherClock)
        await model.connect(UUID())
        XCTAssertEqual(model.selected?.peripheral,id)
        await model.updateSettings(pollDelay:1_000_000)
        XCTAssertFalse(radio.operations.contains("settings.patch"))
        XCTAssertEqual(model.pendingChangeCount,1)
        XCTAssertFalse(model.draftStorageMessage.isEmpty)
        store.failSave=false;editBrightness(model,"120")
        XCTAssertNil(try? store.memory.load(clockID:"clock-a")?.submittedDraft)
        XCTAssertTrue(model.canChooseAnotherClock)
        model.suspend()
    }
    func testFailedSecureLoadCannotOverwritePriorDraftAndRemovalFailureKeepsEntry() async throws {
        let store=FailingLocalSettingsStore()
        let (model,radio,defaults,id)=fixture(store:store)
        await model.connect(id);editBrightness(model,"99");model.suspend()
        let prior=store.saveCount;store.failLoad=true
        let restored=ClockModel(enableBluetooth:false,transport:radio,preferences:defaults,retryDelay:0,localSettingsStore:store)
        await restored.connect(id)
        XCTAssertEqual(store.saveCount,prior)
        XCTAssertFalse(restored.canEditSettingsDraft)
        editBrightness(restored,"140")
        XCTAssertEqual(restored.pendingChangeCount,0)
        XCTAssertEqual(try store.memory.load(clockID:"clock-a")?.draft.text["brightness"],"99")
        store.failLoad=false
        try await restored.refresh()
        XCTAssertTrue(restored.canEditSettingsDraft)
        XCTAssertEqual(restored.settingsDraft.text["brightness"],"99")
        store.failRemove=true
        restored.remove(restored.clocks[0])
        XCTAssertEqual(restored.clocks.count,1)
        XCTAssertNotNil(try store.memory.load(clockID:"clock-a"))
        XCTAssertTrue(restored.canChooseAnotherClock)
        store.failRemove=false;restored.remove(restored.clocks[0])
        XCTAssertTrue(restored.clocks.isEmpty)
        XCTAssertNil(try store.memory.load(clockID:"clock-a"))
        restored.suspend()
    }
    func testUpdateFeedbackDoesNotFollowSelectionToAnotherClock() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id);editBrightness(model,"99")
        await model.updateSettings(pollDelay:1_000_000)
        XCTAssertEqual(model.settingsUpdateMessage,"Updated on clock.")
        radio.identity="clock-b"
        await model.connect(UUID())
        XCTAssertEqual(model.selected?.id,"clock-b")
        XCTAssertTrue(model.settingsUpdateMessage.isEmpty)
        XCTAssertTrue(model.draftStorageMessage.isEmpty)
        XCTAssertEqual(model.pendingChangeCount,0)
        model.suspend()
    }
    func testFailedSecureDiscardRetainsWorkspaceUntilRetrySucceeds() async throws {
        let store=FailingLocalSettingsStore()
        let (model,radio,_,id)=fixture(store:store)
        await model.connect(id);editBrightness(model,"99")
        store.failSave=true;model.discardSettingsChanges()
        XCTAssertEqual(model.settingsDraft.text["brightness"],"99")
        XCTAssertEqual(model.pendingChangeCount,1)
        XCTAssertFalse(model.canChooseAnotherClock)
        XCTAssertEqual(try store.memory.load(clockID:"clock-a")?.draft.text["brightness"],"99")
        XCTAssertTrue(model.settingsUpdateMessage.contains("Couldn’t discard"))
        store.failSave=false;model.discardSettingsChanges()
        XCTAssertEqual(model.pendingChangeCount,0)
        XCTAssertTrue(model.canChooseAnotherClock)
        XCTAssertEqual(try store.memory.load(clockID:"clock-a")?.draft.changed,[])
        model.suspend()
    }
    func testRemovalAndOtherCommandsCannotInterruptAttemptedUpdate() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id);editBrightness(model,"99");radio.holdSave=true
        let update=Task {await model.updateSettings(pollDelay:1_000_000)}
        await settle {radio.waiting != nil && model.settingsUpdatePhase == .sending}
        model.remove(model.clocks[0]);await model.command("ota.check")
        XCTAssertEqual(model.clocks.count,1)
        XCTAssertFalse(model.updatingClock)
        XCTAssertFalse(radio.operations.contains("ota.check"))
        radio.holdSave=false
        let pending=radio.waiting;radio.waiting=nil;pending?.resume()
        await update.value
        XCTAssertEqual(model.pendingChangeCount,0)
        model.suspend()
    }
    func testFreshDurableSyncReconcilesMatchingEditAndPersistsItWithoutAWrite() async throws {
        let store=MemoryLocalSettingsStore()
        let (model,radio,_,id)=fixture(store:store)
        radio.extraSchemaFields=[["key":"ambient_enabled","type":"bool"]]
        radio.storedSettings["ambient_enabled"]=false
        await model.connect(id);editBrightness(model,"99")
        radio.storedSettings["brightness"]=99;radio.storedSettings["ambient_enabled"]=true
        try await model.refresh()
        XCTAssertEqual(model.pendingChangeCount,0)
        XCTAssertEqual(model.settingsDraft.booleans["ambient_enabled"],true)
        XCTAssertEqual(model.settingsDraft.text["brightness"],"99")
        XCTAssertTrue(try XCTUnwrap(store.load(clockID:"clock-a")).draft.changed.isEmpty)
        XCTAssertFalse(radio.operations.contains("settings.patch"))
        XCTAssertNil(model.saveReceipt(for:["brightness"]))
        model.suspend()
    }
    func testNonDurableReadbackDoesNotReconcileEvenWhenValuesMatch() async throws {
        let (model,radio,_,id)=fixture()
        await model.connect(id);editBrightness(model,"99")
        radio.storedSettings["brightness"]=99;radio.durable=false
        try await model.refresh()
        XCTAssertEqual(model.pendingChangeCount,1)
        radio.durable=nil;try await model.refresh()
        XCTAssertEqual(model.pendingChangeCount,1)
        radio.durable=true;try await model.refresh()
        XCTAssertEqual(model.pendingChangeCount,0)
        XCTAssertFalse(radio.operations.contains("settings.patch"))
        model.suspend()
    }
    func testUpdatePreflightSkipsAlreadySatisfiedSnapshotWithoutResending() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id);editBrightness(model,"99")
        radio.storedSettings["brightness"]=99
        await model.updateSettings(pollDelay:1_000_000)
        XCTAssertEqual(model.pendingChangeCount,0)
        XCTAssertFalse(radio.operations.contains("settings.patch"))
        XCTAssertTrue(model.settingsUpdateMessage.contains("already match"))
        model.suspend()
    }
    func testCachedSnapshotCannotClearEditsAndFreshSyncRetainsUncertainEvidence() async throws {
        let store=MemoryLocalSettingsStore()
        let (model,radio,defaults,id)=fixture(store:store)
        await model.connect(id);editBrightness(model,"99")
        let submitted=model.settingsDraft
        let cached=try LocalSettingsSnapshot(settings:["brightness":99,"dexcom_password_configured":true],fields:model.fields,draft:submitted,submittedDraft:submitted)
        try store.save(cached,clockID:"clock-a");model.suspend()
        let restored=ClockModel(enableBluetooth:false,transport:radio,preferences:defaults,retryDelay:0,localSettingsStore:store)
        XCTAssertEqual(restored.pendingChangeCount,1)
        XCTAssertEqual(restored.saveReceipt(for:["brightness"])?.phase,.unconfirmed)
        radio.storedSettings["brightness"]=99
        await restored.connect(id)
        XCTAssertEqual(restored.pendingChangeCount,0)
        XCTAssertEqual(restored.saveReceipt(for:["brightness"])?.phase,.unconfirmed)
        XCTAssertNotNil(try store.load(clockID:"clock-a")?.submittedDraft)
        XCTAssertFalse(radio.operations.contains("settings.patch"))
        restored.suspend()
    }
    func testLaterEditDuringSyncIsNotClearedByEarlierMatchingClockValue() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id);editBrightness(model,"99")
        radio.storedSettings["brightness"]=99;radio.holdSettings=true
        let refreshing=Task {try? await model.refresh()}
        await settle {radio.waiting != nil}
        XCTAssertTrue(model.syncingSettings)
        XCTAssertEqual(model.connectionSummary,"Updating settings…")
        XCTAssertTrue(model.canEditSettingsDraft)
        editBrightness(model,"120")
        radio.holdSettings=false
        let pending=radio.waiting;radio.waiting=nil;pending?.resume()
        await refreshing.value
        XCTAssertEqual(model.settingsDraft.text["brightness"],"120")
        XCTAssertEqual(model.pendingChangeCount,1)
        XCTAssertFalse(model.syncingSettings)
        model.suspend()
    }
    func testCachedEditorsStayAvailableWhileRefreshedSchemaLoads() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id)
        radio.bootID+=1;radio.holdSchema=true;radio.close()
        await settle {radio.waiting != nil && radio.operations.last=="schema.get"}
        XCTAssertTrue(model.hasLoadedSettings)
        XCTAssertTrue(model.canEditSettingsDraft)
        XCTAssertTrue(model.syncingSettings)
        XCTAssertEqual(model.connectionSummary,"Updating settings…")
        XCTAssertFalse(model.canSend)
        editBrightness(model,"120")
        radio.holdSchema=false
        let pending=radio.waiting;radio.waiting=nil;pending?.resume()
        await settle {model.sessionReady}
        XCTAssertEqual(model.settingsDraft.text["brightness"],"120")
        XCTAssertEqual(model.pendingChangeCount,1)
        XCTAssertFalse(radio.operations.contains("settings.patch"))
        model.suspend()
        XCTAssertFalse(model.syncingSettings)
    }
    func testSwitchingClockCannotReusePreviousSettings() async {
        let (model,radio,_,id)=fixture()
        await model.connect(id)
        let second=UUID();radio.identity="clock-b"
        model.clocks.append(SavedClock(id:"clock-b",peripheral:second,nickname:"Kitchen"))
        await model.connect(second)
        XCTAssertEqual(radio.attempts,2)
        XCTAssertEqual(model.selected?.id,"clock-b")
        XCTAssertEqual(radio.operations.filter{$0=="schema.get"}.count,2)
        model.suspend()
    }
}

/// The coordinator prefers the clock's Wi-Fi web API and falls back to Bluetooth.
@MainActor final class LocalNetworkSessionTests:XCTestCase {
    private let office=FakeClockServer.officeIdentity
    private func settle(_ condition:()->Bool) async {
        for _ in 0..<400 {
            if condition() {return}
            try? await Task.sleep(nanoseconds:1_000_000)
        }
        XCTFail("Session did not settle")
    }
    private func fixture(server:FakeClockServer,hosts:[String]=["192.168.1.10","192.168.1.81","192.168.1.99"],
                         clock:SavedClock?=nil,includeNetwork:Bool=true)->(ClockModel,SessionTransport,UserDefaults,UUID) {
        let radio=SessionTransport(),id=clock?.peripheral ?? UUID()
        radio.identity=clock?.id ?? office
        let defaults=UserDefaults(suiteName:"SugarClockTests."+UUID().uuidString)!
        let network=LocalClockNetwork(http:server,probeHTTP:server,hosts:{hosts},minimumSweepInterval:0)
        let model=ClockModel(enableBluetooth:false,loadSaved:false,transport:radio,preferences:defaults,retryDelay:0,
                             localSettingsStore:MemoryLocalSettingsStore(),localNetwork:includeNetwork ? network:nil)
        model.localWatchInterval=5_000_000
        let saved=clock ?? SavedClock(id:office,peripheral:id,nickname:"Office")
        model.clocks=[saved];model.selected=saved
        return (model,radio,defaults,id)
    }
    private func officeServer()->FakeClockServer {FakeClockServer(["192.168.1.81":.init(mac:FakeClockServer.officeMAC)])}

    func testBluetoothSavedClockWithoutBluetoothFirmwareConnectsOverWiFi() async throws {
        let server=officeServer()
        let (model,radio,defaults,id)=fixture(server:server)
        radio.holdConnection=true // mainline firmware: the clock never answers Bluetooth
        await model.connect(id)
        XCTAssertTrue(model.sessionReady)
        XCTAssertEqual(model.activeLink,.localNetwork("192.168.1.81"))
        XCTAssertNil(radio.waiting,"The pending Bluetooth attempt was abandoned for Wi-Fi")
        XCTAssertEqual(model.connectionSummary,"Connected via Wi-Fi")
        XCTAssertEqual(model.hello["firmware"] as? String,"0.2.18")
        XCTAssertEqual(model.settings["brightness"] as? Int,40)
        XCTAssertTrue(model.canSend)
        XCTAssertEqual(model.clocks.first?.host,"192.168.1.81")
        XCTAssertEqual(model.clocks.first?.peripheral,id,"The Bluetooth identity is kept for later fallback")
        let stored=try JSONDecoder().decode([SavedClock].self,from:XCTUnwrap(defaults.data(forKey:"clocks.v1")))
        XCTAssertEqual(stored.first?.host,"192.168.1.81")
        // The next connection goes straight to the saved address without a
        // sweep or a Bluetooth attempt.
        model.suspend();let before=server.requests.count,attempts=radio.attempts;model.resume()
        await settle {model.sessionReady}
        XCTAssertFalse(server.requests.dropFirst(before).contains {$0.contains("192.168.1.10")})
        XCTAssertEqual(radio.attempts,attempts)
        model.suspend()
    }
    func testClockReachableBothWaysMovesFromBluetoothToWiFi() async {
        let server=officeServer()
        let (model,_,_,id)=fixture(server:server)
        await model.connect(id)
        XCTAssertTrue(model.sessionReady)
        await settle {model.activeLink == .localNetwork("192.168.1.81") && model.sessionReady}
        XCTAssertEqual(model.clocks.first?.host,"192.168.1.81")
        XCTAssertEqual(model.connectionSummary,"Connected via Wi-Fi")
        model.suspend()
    }
    func testSavesOverWiFiAreConfirmedByReadback() async throws {
        let server=officeServer()
        server.mutateClock(at:"192.168.1.81") {$0.config["configuration_saved"]=true}
        let (model,radio,_,id)=fixture(server:server)
        radio.holdConnection=true
        await model.connect(id)
        XCTAssertEqual(model.activeLink,.localNetwork("192.168.1.81"))
        let saved=await model.save(["brightness":120,"color_in_range":0xFF0000])
        XCTAssertTrue(saved)
        guard case .saved = model.saveReceipts[office]?.phase else {return XCTFail("\(String(describing:model.saveReceipts[office]?.phase))")}
        XCTAssertEqual(server.config("192.168.1.81")["brightness"] as? Int,120)
        XCTAssertEqual(server.config("192.168.1.81")["color_in_range"] as? String,"#ff0000")
        XCTAssertEqual(model.settings["color_in_range"] as? Int,0xFF0000)
        XCTAssertEqual(model.status["configuration_saved"] as? Bool,true)
        XCTAssertEqual(model.settings["wifi_ssid"] as? String,"Home")
        XCTAssertEqual(model.settings["wifi_password_configured"] as? Bool,true)
        XCTAssertTrue(model.sessionReady)
        model.suspend()
    }
    func testReassignedWiFiAddressRecoversOriginalClockWithoutSendingOrReplayingChange() async throws {
        let server=officeServer()
        server.mutateClock(at:"192.168.1.81") {$0.config["configuration_saved"]=true}
        let (model,radio,_,id)=fixture(server:server)
        radio.holdConnection=true
        await model.connect(id)
        XCTAssertEqual(model.activeLink,.localNetwork("192.168.1.81"))
        server.move(from:"192.168.1.81",to:"192.168.1.99")
        server.place(.init(mac:"88:57:21:17:79:0C"),at:"192.168.1.81")
        let saved=await model.save(["brightness":120])
        XCTAssertFalse(saved)
        await settle {model.sessionReady && model.activeLink == .localNetwork("192.168.1.99")}
        XCTAssertEqual(model.selected?.id,office)
        XCTAssertEqual(model.selected?.host,"192.168.1.99")
        XCTAssertEqual(model.settings["brightness"] as? Int,40)
        XCTAssertEqual(server.config("192.168.1.81")["brightness"] as? Int,40)
        XCTAssertEqual(server.config("192.168.1.99")["brightness"] as? Int,40)
        XCTAssertFalse(server.requests.contains {$0.hasPrefix("POST ")},"Recovery must never replay the blocked mutation")
        if case .saved = model.saveReceipts[office]?.phase {
            XCTFail("A blocked save must not be confirmed by another clock's readback")
        }
        model.suspend()
    }
    func testFailedWiFiScanShowsErrorAndKeepsPreviousResultsUntilRetrySucceeds() async {
        let server=officeServer()
        let (model,radio,_,id)=fixture(server:server)
        radio.holdConnection=true
        await model.connect(id)
        let first=await model.scanWiFi(pollDelay:0)
        XCTAssertTrue(first)
        XCTAssertEqual(model.networks.first?["ssid"] as? String,"Home")
        server.mutateClock(at:"192.168.1.81") {$0.scanError="Wi-Fi search failed. Previous results may be out of date."}
        let failed=await model.scanWiFi(pollDelay:0)
        XCTAssertFalse(failed)
        XCTAssertFalse(model.wifiScanMessage.isEmpty)
        XCTAssertEqual(model.networks.first?["ssid"] as? String,"Home","Failed cached results are not shown as a fresh scan")
        XCTAssertFalse(model.scanningWiFi)
        server.mutateClock(at:"192.168.1.81") {$0.scanError=nil}
        let retry=await model.scanWiFi(pollDelay:0)
        XCTAssertTrue(retry)
        XCTAssertTrue(model.wifiScanMessage.isEmpty)
        model.suspend()
    }
    func testWiFiPersistenceFailureRetainsDraftUntilDurableReadbackWithoutReplay() async throws {
        let server=officeServer()
        server.mutateClock(at:"192.168.1.81") {
            $0.config["configuration_saved"]=false;$0.failPersistence=true
        }
        let (model,radio,_,id)=fixture(server:server)
        radio.holdConnection=true
        await model.connect(id)
        var draft=model.settingsDraft;draft.setText("120",key:"brightness");model.setDraft(draft)
        await model.updateSettings(pollDelay:1_000_000)
        await settle {model.sessionReady}
        XCTAssertEqual(model.settings["brightness"] as? Int,120,"The new value is live, but not durable")
        XCTAssertEqual(model.pendingChangeCount,1)
        XCTAssertEqual(model.saveReceipt(for:["brightness"])?.phase,.unconfirmed)
        let posts=server.requests.filter {$0=="POST 192.168.1.81/api/config"}.count
        XCTAssertEqual(posts,1)
        try await model.refresh()
        XCTAssertEqual(model.pendingChangeCount,1)
        XCTAssertEqual(model.saveReceipt(for:["brightness"])?.phase,.unconfirmed)
        XCTAssertEqual(model.status["configuration_saved"] as? Bool,false)
        server.mutateClock(at:"192.168.1.81") {$0.config["configuration_saved"]=true}
        try await model.refresh()
        XCTAssertEqual(model.pendingChangeCount,0)
        XCTAssertEqual(model.status["configuration_saved"] as? Bool,true)
        guard case .saved=model.saveReceipt(for:["brightness"])?.phase else {return XCTFail("Durable readback did not finish verification")}
        XCTAssertEqual(server.requests.filter {$0=="POST 192.168.1.81/api/config"}.count,posts)
        model.suspend()
    }
    func testLegacyWiFiAcknowledgedSaveConfirmsMatchingReadback() async throws {
        let server=officeServer()
        let (model,radio,_,id)=fixture(server:server)
        radio.holdConnection=true
        await model.connect(id)
        var draft=model.settingsDraft;draft.setText("120",key:"brightness");model.setDraft(draft)
        await model.updateSettings(pollDelay:1_000_000)
        XCTAssertEqual(model.settings["brightness"] as? Int,120)
        XCTAssertEqual(model.pendingChangeCount,0)
        guard case .saved=model.saveReceipt(for:["brightness"])?.phase else {
            model.suspend();return XCTFail("Acknowledged legacy Wi-Fi save should confirm on matching readback")
        }
        XCTAssertEqual(server.requests.filter {$0=="POST 192.168.1.81/api/config"}.count,1)
        model.suspend()
    }
    func testLegacyWiFiUnacknowledgedOrMalformedMarkerRemainsUnconfirmed() async throws {
        // Explicit malformed durability marker must still stay unconfirmed even after 200 OK.
        let server=officeServer()
        server.mutateClock(at:"192.168.1.81") {$0.config["configuration_saved"]="true"}
        let (model,radio,_,id)=fixture(server:server)
        radio.holdConnection=true
        await model.connect(id)
        var draft=model.settingsDraft;draft.setText("120",key:"brightness");model.setDraft(draft)
        await model.updateSettings(pollDelay:1_000_000)
        XCTAssertEqual(model.settings["brightness"] as? Int,120)
        XCTAssertEqual(model.pendingChangeCount,1)
        XCTAssertEqual(model.saveReceipt(for:["brightness"])?.phase,.unconfirmed)
        XCTAssertEqual(server.requests.filter {$0=="POST 192.168.1.81/api/config"}.count,1)
        model.suspend()
    }
    func testWiFiUpdateMonitorKeepsOwnershipUntilQueuedRequestFinishes() async throws {
        for failure in [false,true] {
            let server=officeServer()
            server.mutateClock(at:"192.168.1.81") {
                $0.queueOTARequests=true
                $0.otaStatus=["state":"idle","request_pending":false,"request_failed":false]
            }
            let (model,radio,_,id)=fixture(server:server)
            radio.holdConnection=true;model.updatePollInterval=1_000_000
            await model.connect(id)
            let before=server.requests.filter {$0.hasSuffix("/api/ota/status")}.count
            await model.command("ota.check")
            await settle {server.requests.filter {$0.hasSuffix("/api/ota/status")}.count>before+2}
            XCTAssertTrue(model.updatingClock)
            XCTAssertFalse(model.canChooseAnotherClock)
            server.mutateClock(at:"192.168.1.81") {
                $0.otaStatus["request_pending"]=false;$0.otaStatus["request_failed"]=failure
            }
            await settle {!model.updatingClock}
            XCTAssertTrue(model.canChooseAnotherClock)
            XCTAssertEqual(model.updateMessage.contains("couldn’t reach the update service"),failure)
            XCTAssertEqual(server.requests.filter {$0=="POST 192.168.1.81/api/ota/check"}.count,1)
            model.suspend()
        }
    }
    func testSavedClockOffWiFiFallsBackToBluetooth() async {
        let (model,radio,_,id)=fixture(server:FakeClockServer(),hosts:[])
        await model.connect(id)
        XCTAssertTrue(model.sessionReady)
        XCTAssertEqual(model.activeLink,.bluetooth)
        XCTAssertEqual(radio.attempts,1)
        XCTAssertEqual(model.connectionSummary,"Connected via Bluetooth")
        XCTAssertNil(model.clocks.first?.host)
        model.suspend()
    }
    func testFirmwareWatchDeadlineCancelsUnreachableDualLinkRecoveryWithoutReplayingInstall() async {
        for permanent in [false,true] {
            let server=officeServer()
            server.mutateClock(at:"192.168.1.81") {
                $0.queueOTARequests=true
                $0.otaStatus=["state":"update_available","available_version":"0.3.1",
                              "request_pending":false,"request_failed":false]
            }
            let (model,radio,defaults,id)=fixture(server:server)
            radio.holdConnection=true
            await model.connect(id)
            radio.holdConnection=false
            radio.connectionError=permanent
                ? NSError(domain:CBErrorDomain,code:CBError.peerRemovedPairingInformation.rawValue)
                : ClockError.timeout
            model.updatePollInterval=1_000_000;model.updateWatchTimeout=50_000_000
            let attempts=radio.attempts
            await model.command("ota.install")
            server.offline=true
            await settle {radio.attempts>attempts}
            await settle {!model.updatingClock}
            XCTAssertTrue(model.updateMessage.contains("timed out"))
            XCTAssertTrue(model.canChooseAnotherClock)
            XCTAssertTrue(model.canEditSettingsDraft)
            XCTAssertEqual(defaults.string(forKey:"update.expected."+office),"0.3.1")
            XCTAssertEqual(server.requests.filter {$0=="POST 192.168.1.81/api/ota/install"}.count,1)
            // Ordinary foreground recovery can continue, but the watch no
            // longer owns controls. Stop and explicit Retry work again.
            model.stopReconnecting();await settle {!model.busy && !model.updatingClock}
            server.offline=false
            await model.retrySelected()
            XCTAssertTrue(model.sessionReady)
            XCTAssertEqual(model.activeLink,.localNetwork("192.168.1.81"))
            XCTAssertEqual(server.requests.filter {$0.hasPrefix("POST ") && $0.contains("/api/ota/")}.count,1)
            model.suspend()
        }
    }
    func testCompletedFirmwareWatchCannotExpireANewerWatch() async {
        let server=officeServer()
        server.mutateClock(at:"192.168.1.81") {
            $0.queueOTARequests=true
            $0.otaStatus=["state":"update_available","available_version":"0.3.1",
                          "request_pending":false,"request_failed":false]
        }
        let (model,radio,defaults,id)=fixture(server:server)
        radio.holdConnection=true
        await model.connect(id)
        model.updatePollInterval=1_000_000;model.updateWatchTimeout=60_000_000
        await model.command("ota.install")
        server.mutateClock(at:"192.168.1.81") {
            $0.firmware="0.3.1";$0.otaStatus["request_pending"]=false
        }
        await settle {!model.updatingClock}
        XCTAssertTrue(model.updateMessage.contains("passed startup validation"))
        XCTAssertNil(defaults.string(forKey:"update.expected."+office))
        model.updateWatchTimeout=500_000_000
        await model.command("ota.check")
        try? await Task.sleep(nanoseconds:90_000_000)
        XCTAssertTrue(model.updatingClock,"The completed watch's old deadline cannot cancel a later request")
        XCTAssertFalse(model.updateMessage.contains("timed out"))
        server.mutateClock(at:"192.168.1.81") {$0.otaStatus["request_pending"]=false}
        await settle {!model.updatingClock}
        XCTAssertTrue(model.canSend)
        XCTAssertEqual(server.requests.filter {$0.hasPrefix("POST ") && $0.contains("/api/ota/")}.count,2)
        model.suspend()
    }
    func testBackgroundCancellationOfFirmwareWatchDoesNotReportTimeoutLater() async {
        let server=officeServer()
        server.mutateClock(at:"192.168.1.81") {
            $0.queueOTARequests=true;$0.otaStatus=["request_pending":false,"request_failed":false]
        }
        let (model,radio,_,id)=fixture(server:server)
        radio.holdConnection=true
        await model.connect(id)
        model.updatePollInterval=1_000_000;model.updateWatchTimeout=80_000_000
        await model.command("ota.check")
        server.offline=true
        await settle {radio.waiting != nil}
        model.suspend()
        await settle {!model.updatingClock && !model.busy}
        let message=model.updateMessage
        try? await Task.sleep(nanoseconds:100_000_000)
        XCTAssertEqual(model.updateMessage,message)
        XCTAssertFalse(model.updateMessage.contains("timed out"))
        XCTAssertFalse(model.sessionReady);XCTAssertFalse(model.reconnecting)
        XCTAssertTrue(model.canChooseAnotherClock)
    }
    func testClockThatMovedAddressIsFoundAgainByIdentity() async {
        let server=officeServer()
        // DHCP handed the old address to another clock.
        server.place(.init(mac:"88:57:21:17:79:0C"),at:"192.168.1.50")
        let id=UUID()
        let (model,radio,_,_)=fixture(server:server,clock:SavedClock(id:office,peripheral:id,nickname:"Office",host:"192.168.1.50"))
        radio.holdConnection=true
        await model.connect(id)
        XCTAssertTrue(model.sessionReady)
        XCTAssertEqual(model.activeLink,.localNetwork("192.168.1.81"))
        XCTAssertEqual(model.clocks.first?.host,"192.168.1.81")
        XCTAssertEqual(model.hello["device_id"] as? String,office)
        XCTAssertNil(radio.waiting)
        model.suspend()
    }
    func testBluetoothEventsDoNotEndAWiFiSession() async {
        let (model,radio,_,id)=fixture(server:officeServer())
        radio.holdConnection=true
        await model.connect(id)
        XCTAssertEqual(model.activeLink,.localNetwork("192.168.1.81"))
        radio.connected=true;radio.connected=false
        for _ in 0..<5 {await Task.yield()}
        XCTAssertTrue(model.sessionReady)
        XCTAssertEqual(model.activeLink,.localNetwork("192.168.1.81"))
        model.suspend()
    }
    func testAddingAClockFoundOnWiFiNeedsNoBluetooth() async throws {
        let server=officeServer()
        let (model,radio,defaults,_)=fixture(server:server)
        model.clocks=[];model.selected=nil
        let network=try XCTUnwrap(model.localNetwork)
        let found=await network.discover()
        let candidate=try XCTUnwrap(found.first)
        await model.addLocalClock(candidate)
        XCTAssertTrue(model.sessionReady)
        XCTAssertEqual(radio.attempts,0)
        let added=try XCTUnwrap(model.clocks.first)
        XCTAssertEqual(added.id,office)
        XCTAssertEqual(added.host,"192.168.1.81")
        XCTAssertEqual(added.nickname,"SugarClock-DC20F8")
        XCTAssertTrue(LocalClockIdentity.isLocalOnly(added.peripheral))
        XCTAssertNotNil(defaults.data(forKey:"clocks.v1"))
        // Adding the same clock again opens the saved one instead of duplicating it.
        await model.addLocalClock(candidate)
        XCTAssertEqual(model.clocks.count,1)
        model.suspend()
    }
    func testWiFiOnlyClockKeepsRetryingThroughAnOutage() async throws {
        let server=officeServer()
        let id=try XCTUnwrap(LocalClockIdentity.peripheralID(for:office))
        let (model,radio,_,_)=fixture(server:server,clock:SavedClock(id:office,peripheral:id,nickname:"Office",host:"192.168.1.81"))
        await model.connect(id)
        XCTAssertTrue(model.sessionReady)
        server.offline=true
        await model.checkConnection()
        XCTAssertFalse(model.sessionReady)
        await settle {model.reconnecting}
        server.offline=false
        await settle {model.sessionReady}
        XCTAssertEqual(model.activeLink,.localNetwork("192.168.1.81"))
        XCTAssertEqual(radio.attempts,0,"A Wi-Fi-only clock never waits on Bluetooth")
        model.suspend()
    }
    func testPendingBluetoothYieldsToWiFiWhenTheClockReturns() async throws {
        let server=officeServer();server.offline=true
        let id=UUID()
        let (model,radio,_,_)=fixture(server:server,clock:SavedClock(id:office,peripheral:id,nickname:"Office",host:"192.168.1.81"))
        radio.holdConnection=true // a clock that is not advertising: connect stays pending
        let opening=Task {await model.connect(id)}
        await settle {radio.waiting != nil}
        server.offline=false
        await opening.value
        XCTAssertTrue(model.sessionReady)
        XCTAssertEqual(model.activeLink,.localNetwork("192.168.1.81"))
        XCTAssertNil(radio.waiting,"The pending Bluetooth attempt was cancelled")
        model.suspend()
    }
    func testBluetoothPairingFailureDoesNotCancelSavedClockWiFiRecovery() async {
        for oldHost in [nil, "192.168.1.50"] as [String?] {
            let server=officeServer();server.offline=true
            // A DHCP address can now belong to a different clock.
            server.place(.init(mac:"88:57:21:17:79:0C"),at:"192.168.1.50")
            let id=UUID()
            let (model,radio,_,_)=fixture(server:server,hosts:["192.168.1.50","192.168.1.81"],
                clock:SavedClock(id:office,peripheral:id,nickname:"Office",host:oldHost))
            radio.connectionError=NSError(domain:CBErrorDomain,code:CBError.peerRemovedPairingInformation.rawValue)
            let opening=Task {await model.connect(id)}
            await settle {radio.attempts==1 && !server.requests.isEmpty}
            // Let Bluetooth report its error before Wi-Fi becomes available.
            try? await Task.sleep(nanoseconds:20_000_000)
            XCTAssertTrue(model.reconnecting)
            XCTAssertEqual(model.connectionSummary,"Searching…")
            server.offline=false
            await settle {model.sessionReady}
            XCTAssertEqual(model.activeLink,.localNetwork("192.168.1.81"))
            XCTAssertEqual(model.hello["device_id"] as? String,office)
            XCTAssertEqual(model.clocks.first?.host,"192.168.1.81")
            XCTAssertEqual(radio.attempts,1,"Wi-Fi recovery does not repeat failed Bluetooth pairing")
            XCTAssertTrue(model.message.isEmpty)
            model.suspend();await opening.value
        }
    }
    func testWiFiRecoveryAfterBluetoothFailureRemainsCancellable() async {
        for background in [false,true] {
            let server=officeServer();server.offline=true
            let (model,radio,_,id)=fixture(server:server)
            radio.connectionError=NSError(domain:CBErrorDomain,code:CBError.peerRemovedPairingInformation.rawValue)
            let opening=Task {await model.connect(id)}
            await settle {radio.attempts==1 && !server.requests.isEmpty}
            try? await Task.sleep(nanoseconds:20_000_000)
            XCTAssertTrue(model.reconnecting)
            if background {model.suspend()} else {model.stopReconnecting()}
            await opening.value
            XCTAssertFalse(model.busy);XCTAssertFalse(model.reconnecting)
            XCTAssertFalse(model.sessionReady)
            server.offline=false
            try? await Task.sleep(nanoseconds:20_000_000)
            XCTAssertFalse(model.sessionReady,"Cancellation cannot be undone by late discovery")
            if background {model.resume();await settle {model.sessionReady}}
            else {await model.retrySelected()}
            XCTAssertEqual(model.activeLink,.localNetwork("192.168.1.81"))
            model.suspend()
        }
    }
    func testTransientBluetoothFailuresStillRecoverWhileWiFiIsUnavailable() async {
        let (model,radio,_,id)=fixture(server:FakeClockServer(),hosts:[])
        radio.failures=2
        let opening=Task {await model.connect(id)}
        await settle {model.sessionReady}
        XCTAssertEqual(model.activeLink,.bluetooth)
        XCTAssertEqual(radio.attempts,3)
        XCTAssertFalse(radio.operations.contains("settings.patch"))
        model.suspend();await opening.value
    }
    func testBluetoothPowerCycleDuringRecoveryDoesNotRetireTheRadio() async {
        let (model,radio,_,id)=fixture(server:FakeClockServer(),hosts:[])
        radio.holdConnection=true
        let opening=Task {await model.connect(id)}
        await settle {radio.waiting != nil}
        radio.isPoweredOn=false
        radio.connectionError=ClockError.unavailable("Bluetooth is off")
        radio.close()
        await settle {radio.attempts>=2}
        try? await Task.sleep(nanoseconds:20_000_000)
        radio.connectionError=nil;radio.holdConnection=false;radio.isPoweredOn=true
        await settle {model.sessionReady}
        XCTAssertEqual(model.activeLink,.bluetooth)
        model.suspend();await opening.value
    }
    func testSwitchingClockCancelsWiFiRecoveryAfterBluetoothFailure() async {
        let server=officeServer();server.offline=true
        let (model,radio,_,id)=fixture(server:server)
        let second=UUID()
        model.clocks.append(SavedClock(id:"clock-b",peripheral:second,nickname:"Kitchen"))
        radio.connectionError=NSError(domain:CBErrorDomain,code:CBError.peerRemovedPairingInformation.rawValue)
        let opening=Task {await model.connect(id)}
        await settle {radio.attempts==1 && !server.requests.isEmpty}
        try? await Task.sleep(nanoseconds:20_000_000)
        XCTAssertTrue(model.reconnecting);XCTAssertTrue(model.canChooseAnotherClock)
        radio.connectionError=nil;radio.identity="clock-b"
        await model.connect(second);await opening.value
        server.offline=false
        try? await Task.sleep(nanoseconds:20_000_000)
        XCTAssertEqual(model.selected?.id,"clock-b")
        XCTAssertTrue(model.sessionReady)
        XCTAssertEqual(model.activeLink,.bluetooth)
        model.suspend()
    }
    func testUnknownBluetoothClockDoesNotWaitForUnidentifiableWiFiRoute() async {
        for permanent in [false,true] {
            let (model,radio,_,_)=fixture(server:officeServer())
            model.clocks=[];model.selected=nil
            radio.connectionError=permanent
                ? NSError(domain:CBErrorDomain,code:CBError.peerRemovedPairingInformation.rawValue)
                : ClockError.timeout
            await model.connect(UUID())
            XCTAssertFalse(model.sessionReady);XCTAssertFalse(model.reconnecting)
            XCTAssertEqual(radio.attempts,permanent ? 1:SessionPolicy.newClockMaximumAttempts)
            XCTAssertTrue(model.clocks.isEmpty)
            if permanent {XCTAssertTrue(model.message.contains("Pairing has changed"))}
            model.suspend()
        }
    }
    func testStatusBadgeShowsEachConnectionState() async throws {
        let server=officeServer();server.offline=true
        let (model,radio,_,id)=fixture(server:server)
        radio.holdConnection=true
        XCTAssertEqual(model.connectionStatus.level,.idle)
        let opening=Task {await model.connect(id)}
        await settle {radio.waiting != nil}
        XCTAssertEqual(model.connectionStatus.level,.connecting)
        XCTAssertEqual(model.connectionStatus.title,"Connecting")
        XCTAssertNil(model.connectionStatus.link)
        XCTAssertFalse(model.connectionStatus.detail.isEmpty)
        server.offline=false
        await opening.value
        XCTAssertEqual(model.connectionStatus,ConnectionStatus(level:.connected,title:"Connected",link:"Wi-Fi · 192.168.1.81",detail:""))
        model.stopReconnecting()
        XCTAssertEqual(model.connectionStatus.level,.idle)
        XCTAssertEqual(model.connectionStatus.title,"Not connected")
    }
    func testStatusBadgeShowsBluetoothAndPermanentFailures() async {
        let (model,radio,_,id)=fixture(server:FakeClockServer(),hosts:[],includeNetwork:false)
        await model.connect(id)
        XCTAssertEqual(model.connectionStatus.level,.connected)
        XCTAssertEqual(model.connectionStatus.link,"Bluetooth")
        model.stopReconnecting()
        radio.connectionError=NSError(domain:CBErrorDomain,code:CBError.peerRemovedPairingInformation.rawValue)
        await model.retrySelected()
        XCTAssertEqual(model.connectionStatus.level,.failed)
        XCTAssertEqual(model.connectionStatus.title,"Not connected")
        XCTAssertTrue(model.connectionStatus.detail.contains("Pairing has changed"))
        model.suspend()
    }
    func testStatusBadgeExplainsBluetoothOffWithoutWiFiDiscovery() async {
        let radio=SessionTransport();radio.isPoweredOn=false
        let defaults=UserDefaults(suiteName:"SugarClockTests."+UUID().uuidString)!
        let model=ClockModel(enableBluetooth:false,loadSaved:false,transport:radio,preferences:defaults,retryDelay:0)
        model.clocks=[SavedClock(id:"clock-a",peripheral:UUID(),nickname:"Bedside")];model.selected=model.clocks[0]
        XCTAssertEqual(model.connectionStatus,ConnectionStatus(level:.failed,title:"Not connected",link:nil,detail:"Bluetooth is off"))
    }
    func testBluetoothOffStillReachesTheClockOverWiFi() async {
        let (model,radio,_,id)=fixture(server:officeServer())
        radio.isPoweredOn=false
        model.resume()
        await settle {model.sessionReady}
        XCTAssertEqual(model.activeLink,.localNetwork("192.168.1.81"))
        model.suspend()
    }
    func testClockListShowsEveryClocksWiFiStatusAtOnce() async throws {
        let kitchenMAC="88:57:21:17:79:0C",bedroomMAC="A0:B7:65:01:02:03"
        let kitchen=try XCTUnwrap(LocalClockIdentity.identity(fromMAC:kitchenMAC))
        let bedroom=try XCTUnwrap(LocalClockIdentity.identity(fromMAC:bedroomMAC))
        let server=officeServer()
        server.place(.init(mac:kitchenMAC),at:"192.168.1.87")
        server.place(.init(mac:bedroomMAC),at:"192.168.1.60") // DHCP moved it from .55
        let (model,radio,_,id)=fixture(server:server,hosts:["192.168.1.10","192.168.1.60","192.168.1.81","192.168.1.87"])
        radio.holdConnection=true
        model.clocks+=[SavedClock(id:kitchen,peripheral:UUID(),nickname:"Kitchen",host:"192.168.1.87"),
                       SavedClock(id:bedroom,peripheral:UUID(),nickname:"Bedroom",host:"192.168.1.55"),
                       SavedClock(id:"0000000000AA",peripheral:UUID(),nickname:"Garage")]
        await model.connect(id)
        XCTAssertEqual(model.activeLink,.localNetwork("192.168.1.81"))
        let before=server.requests.count
        await model.refreshAvailability()
        func status(_ name:String)->String? {model.listStatus(for:model.clocks.first {$0.nickname==name}!)?.text}
        XCTAssertEqual(status("Office"),"Connected")
        XCTAssertEqual(model.connectionSummary,"Connected via Wi-Fi")
        XCTAssertEqual(model.listStatus(for:model.clocks[0])?.level,.connected)
        XCTAssertEqual(status("Kitchen"),"Connected")
        XCTAssertEqual(status("Bedroom"),"Connected","The search found it at its new address")
        XCTAssertEqual(model.clocks.first {$0.nickname=="Bedroom"}?.host,"192.168.1.60")
        XCTAssertEqual(status("Garage"),"Not connected")
        XCTAssertEqual(model.listStatus(for:model.clocks.first {$0.nickname=="Garage"}!)?.level,.idle)
        XCTAssertTrue(model.sessionReady,"Checking other clocks leaves the open session alone")
        XCTAssertFalse(server.requests.dropFirst(before).contains {$0.contains("192.168.1.81/api/config")})
        // A kitchen outage shows on the next check; the search is not repeated
        // within two minutes.
        server.place(.init(mac:"00:00:00:00:00:01"),at:"192.168.1.87")
        let sweeps=server.requests.filter {$0.contains("192.168.1.10")}.count
        await model.refreshAvailability()
        XCTAssertEqual(status("Kitchen"),"Not connected","A different device at the address is not the kitchen clock")
        XCTAssertEqual(server.requests.filter {$0.contains("192.168.1.10")}.count,sweeps)
        model.suspend()
    }
}

/// Interpose on the first request only. Subsequent attempts (including a full
/// discovery retry at the same address) reach the ordinary fake clock.
private actor TrialHTTP: LocalHTTP {
    let server:FakeClockServer
    private var first:(@Sendable () async throws -> Void)?
    init(_ server:FakeClockServer,first:@escaping @Sendable () async throws -> Void) {
        self.server=server
        self.first=first
    }
    func send(_ request:URLRequest) async throws -> (Data,Int) {
        if let first {
            self.first=nil
            try await first()
        }
        return try await server.send(request)
    }
}

extension LocalNetworkSessionTests {
    private func trialFixture(_ http:LocalHTTP,probeHTTP:LocalHTTP?=nil,hosts:[String]=["192.168.1.10","192.168.1.81","192.168.1.99"])
        async throws -> (ClockModel,UUID) {
        let radio=SessionTransport()
        radio.identity=office
        radio.storedSettings["wifi_ssid"]="Home"
        let network=LocalClockNetwork(http:http,probeHTTP:probeHTTP ?? http,hosts:{hosts})
        let model=ClockModel(enableBluetooth:false,loadSaved:false,transport:radio,
                             preferences:UserDefaults(suiteName:"SugarClockTests."+UUID().uuidString)!,
                             localNetwork:network)
        await model.connect(UUID())
        radio.customReply={request,reply in
            if request["op"] as? String=="status.get" {
                reply["status"]=["trial":"connected","wifi":"CONNECTED","network_saved":true,
                                 "trial_detail":"Connected. IP 192.168.1.81","ota":["state":"idle"]] as [String:Any]
            }
        }
        let accepted=await model.startWiFiTrial(["wifi_ssid":"Home","wifi_password":"private"])
        let id=try XCTUnwrap(accepted)
        let result=await model.waitForWiFiTrial(id) {_ in}
        XCTAssertEqual(result,.joined)
        XCTAssertEqual(model.activeLink,.bluetooth)
        return (model,id)
    }

    func testTrialRequiresExactFirmwareDetailAndCurrentSubnetMembership() {
        let network=LocalClockNetwork(hosts:{["192.168.1.81","192.168.1.081","192.168.1.256","clock.local"]})
        XCTAssertEqual(network.trialHost(detail:"Connected. IP 192.168.1.81"),"192.168.1.81")
        for detail in ["192.168.1.81","connected. IP 192.168.1.81","Connected. IP 192.168.1.81\n",
                       "Connected. IP 192.168.1.81:80","Connected. IP 192.168.1.81@other","Connected. IP 192.168.1.81/",
                       "Connected. IP 192.168.1.081","Connected. IP 192.168.1.256","Connected. IP clock.local",
                       "Connected. IP 127.0.0.1","Connected. IP 192.168.1.82","Connected. IP 192.168.1.81\0"] {
            XCTAssertNil(network.trialHost(detail:detail),detail)
        }
    }

    func testSuccessfulTrialSkipsSweepButStillVerifiesAndLoadsWiFiSession() async throws {
        let server=officeServer()
        let (model,id)=try await trialFixture(server)
        defer {model.suspend()}
        await model.finishWiFiTrial(id)
        await settle {model.sessionReady && model.activeLink == .localNetwork("192.168.1.81")}
        XCTAssertFalse(model.localNetwork!.searched)
        XCTAssertTrue(model.localNetwork!.shouldSweep())
        XCTAssertTrue(server.requests.allSatisfy {$0.hasPrefix("GET 192.168.1.81/")})
        XCTAssertEqual(Array(server.requests.prefix(3)),["GET 192.168.1.81/api/debug","GET 192.168.1.81/api/status","GET 192.168.1.81/api/debug"])
        XCTAssertGreaterThan(server.requests.filter {$0.hasSuffix("/api/debug")}.count,2)
        XCTAssertEqual(model.settings["brightness"] as? Int,40)
        XCTAssertTrue(model.fields.contains {$0["key"] as? String=="brightness"})
        XCTAssertEqual(model.clocks.first?.host,"192.168.1.81")
    }

    func testLegacyStaleAndUnconfirmedTrialsUseFullDiscovery() async throws {
        for key in ["trial_detail","trial","wifi","network_saved","ssid","numeric","offSubnet"] {
            let server=officeServer()
            let (model,id)=try await trialFixture(server)
            defer {model.suspend()}
            switch key {
            case "trial":model.status[key]="idle"
            case "ssid":model.settings["wifi_ssid"]="Other"
            case "offSubnet":model.status["trial_detail"]="Connected. IP 10.0.0.1"
            case "numeric":model.status["network_saved"]=NSNumber(value:1)
            default:model.status[key]=nil
            }
            await model.finishWiFiTrial(id)
            await settle {model.sessionReady && model.activeLink == .localNetwork("192.168.1.81")}
            XCTAssertTrue(server.requests.contains("GET 192.168.1.10/api/status"),key)
            XCTAssertFalse(server.requests.contains {$0.contains("10.0.0.1/")})
        }
    }

    func testOldPollCannotUpgradeNewTrialOrReusePreviousSuccess() async throws {
        let server=officeServer()
        let (model,oldID)=try await trialFixture(server)
        defer {model.suspend()}
        let accepted=await model.startWiFiTrial(["wifi_ssid":"Home"])
        let newID=try XCTUnwrap(accepted)
        let stale=await model.finishWiFiTrial(oldID)
        XCTAssertFalse(stale)
        XCTAssertTrue(server.requests.isEmpty)
        let premature=await model.finishWiFiTrial(newID)
        XCTAssertFalse(premature)
        let result=await model.waitForWiFiTrial(newID) {_ in}
        XCTAssertEqual(result,.joined)
        let current=await model.finishWiFiTrial(newID)
        XCTAssertTrue(current)
        XCTAssertTrue(model.localNetwork!.searched)
        await settle {model.sessionReady && model.activeLink == .localNetwork("192.168.1.81")}
    }

    private func delayedTrialRequest(_ server:FakeClockServer) -> (TrialHTTP,XCTestExpectation,XCTestExpectation) {
        let started=expectation(description:"Checking the previous network")
        let stopped=expectation(description:"Previous check cancelled")
        let http=TrialHTTP(server) {
            started.fulfill()
            // Deliver a late response even if the underlying request was cancelled.
            try? await Task.sleep(for:.seconds(5))
            XCTAssertTrue(Task.isCancelled)
            stopped.fulfill()
        }
        return (http,started,stopped)
    }

    func testJoinCancelsBackgroundSearchFromBluetoothConnection() async throws {
        let server=officeServer()
        let (probe,started,stopped)=delayedTrialRequest(server)
        let network=LocalClockNetwork(http:server,probeHTTP:probe,hosts:{["192.168.1.81"]})
        let radio=SessionTransport()
        radio.identity=office
        let model=ClockModel(enableBluetooth:false,loadSaved:false,transport:radio,
                             preferences:UserDefaults(suiteName:UUID().uuidString)!,localNetwork:network)
        defer {model.suspend()}
        let saved=SavedClock(id:office,peripheral:UUID(),nickname:"Office")
        model.clocks=[saved]
        await model.connect(saved.peripheral)
        await fulfillment(of:[started],timeout:1)
        let accepted=await model.startWiFiTrial(["wifi_ssid":"Home"])
        XCTAssertNotNil(accepted)
        await fulfillment(of:[stopped],timeout:1)
        XCTAssertEqual(model.activeLink,.bluetooth)
        XCTAssertNil(model.selected?.host)
    }

    func testNewTrialRetiresPendingUpgradeFromPreviousSearch() async throws {
        let server=officeServer()
        let (http,started,stopped)=delayedTrialRequest(server)
        let (model,first)=try await trialFixture(http,probeHTTP:server)
        defer {model.suspend()}
        model.status["trial_detail"]=nil
        let initial=await model.finishWiFiTrial(first)
        XCTAssertTrue(initial)
        await fulfillment(of:[started],timeout:1)

        let accepted=await model.startWiFiTrial(["wifi_ssid":"Home"])
        let second=try XCTUnwrap(accepted)
        await fulfillment(of:[stopped],timeout:1)
        let result=await model.waitForWiFiTrial(second) {_ in}
        XCTAssertEqual(result,.joined)
        server.move(from:"192.168.1.81",to:"192.168.1.99")
        let current=await model.finishWiFiTrial(second)
        XCTAssertTrue(current)
        await settle {model.sessionReady && model.activeLink == .localNetwork("192.168.1.99")}
    }

    func testMalformedIdentityCannotVerifyTrial() async throws {
        let server=officeServer()
        server.mutateClock(at:"192.168.1.81") {$0.mac="48::9D:31:F8:20:DC"}
        let (model,id)=try await trialFixture(server)
        defer {model.suspend()}
        await model.finishWiFiTrial(id)
        XCTAssertTrue(model.localNetwork!.searched)
        XCTAssertNil(model.clocks.first?.host)
        XCTAssertEqual(model.activeLink,.bluetooth)
        XCTAssertFalse(server.requests.contains {$0.hasPrefix("POST ") || $0.contains("/api/config")})
    }

    func testWrongOrReassignedTrialHostCannotReceiveSettingsOrBecomeSaved() async throws {
        for reassigned in [false,true] {
            let server=officeServer()
            let other=FakeClockServer.Clock(mac:"88:57:21:17:79:0C")
            if reassigned {server.replace(after:"GET 192.168.1.81/api/status",with:other)}
            else {server.place(other,at:"192.168.1.81")}
            server.place(.init(mac:FakeClockServer.officeMAC),at:"192.168.1.99")
            let (model,id)=try await trialFixture(server)
            defer {model.suspend()}
            await model.finishWiFiTrial(id)
            await settle {model.sessionReady && model.activeLink == .localNetwork("192.168.1.99")}
            XCTAssertEqual(model.clocks.first?.host,"192.168.1.99")
            XCTAssertFalse(server.requests.contains {$0.hasPrefix("POST ") || $0.contains("192.168.1.81/api/config")})
        }
    }

    func testDroppedOrSilentTrialHostIsRetriedDuringDiscovery() async throws {
        for silent in [false,true] {
            let server=officeServer()
            let http=TrialHTTP(server) {
                if silent {try await Task.sleep(for:.seconds(10))}
                throw URLError(.networkConnectionLost)
            }
            let (model,id)=try await trialFixture(http)
            defer {model.suspend()}
            let start=ContinuousClock.now
            await model.finishWiFiTrial(id)
            XCTAssertLessThan(start.duration(to:.now),.seconds(2))
            await settle {model.sessionReady && model.activeLink == .localNetwork("192.168.1.81")}
            XCTAssertTrue(model.localNetwork!.searched)
        }
    }

    func testTrialCannotUpdateLibraryAfterCancellationDisconnectOrNewTrial() async throws {
        for action in ["cancel","disconnect","newTrial"] {
            let server=officeServer()
            let (started,signal)=AsyncStream<Void>.makeStream()
            let (release,resume)=AsyncStream<Void>.makeStream()
            let http=TrialHTTP(server) {
                signal.finish()
                for await _ in release {}
            }
            let (model,id)=try await trialFixture(http)
            defer {model.suspend()}
            let task=Task {await model.finishWiFiTrial(id)}
            for await _ in started {}
            switch action {
            case "cancel":task.cancel()
            case "disconnect":model.disconnect()
            default:await model.startWiFiTrial(["wifi_ssid":"Home"])
            }
            resume.finish()
            let shouldAdvance=await task.value
            XCTAssertFalse(shouldAdvance,action)
            XCTAssertNil(model.clocks.first?.host,action)
            XCTAssertFalse(model.localNetwork!.searched,action)
            XCTAssertFalse(server.requests.contains {$0.contains("/api/config")})
        }
    }

    func testNoEligibleHostsKeepsBluetoothAndSendsNothing() async throws {
        let server=officeServer()
        let (model,id)=try await trialFixture(server,hosts:[])
        defer {model.suspend()}
        let canAdvance=await model.finishWiFiTrial(id)
        XCTAssertTrue(canAdvance)
        XCTAssertEqual(model.activeLink,.bluetooth)
        XCTAssertTrue(model.sessionReady)
        XCTAssertNil(model.selected?.host)
        XCTAssertTrue(server.requests.isEmpty)
    }
}

extension ClockSessionTests {
    private func joinedStatus(_ state:String="connected",generation:Int?=7) -> [String:Any] {
        var reply:[String:Any]=["trial":state,"trial_detail":"Connected. IP 192.0.2.42","wifi":"CONNECTED",
                               "network_saved":true,"configuration_saved":true,"data_received":true,"ota":["state":"idle"]]
        reply["trial_id"]=generation
        return reply
    }

    func testSupersededTrialStopsAtProbeOrFullReadback() async throws {
        for phase in ["probe","readback","lostReadback","wrap"] {
            let (model,radio,_,id)=fixture()
            radio.storedSettings["wifi_ssid"]="Home"
            await model.connect(id)
            defer {model.suspend()}
            radio.operations=[]
            let generation:UInt32=phase=="wrap" ? .max:7
            let full=joinedStatus(generation:Int(generation))
            var probes=0
            radio.customReply={ [weak radio] request,reply in
                if request["op"] as? String=="wifi.trial" {reply["trial_id"]=generation}
                if request["op"] as? String=="status.get" {
                    let probe=request["trial_only"] as? Bool==true
                    if probe {probes+=1}
                    var status=full
                    // A different setup client starts a new trial on the same SSID.
                    if phase=="probe" || !probe || probes>1 {status["trial_id"]=generation &+ 1}
                    if phase=="lostReadback" && !probe {radio?.failNextRead=true}
                    reply["status"]=status
                }
            }
            let accepted=await model.startWiFiTrial(["wifi_ssid":"Home"])
            let trial=try XCTUnwrap(accepted)
            let result=await model.waitForWiFiTrial(trial) {_ in}
            XCTAssertEqual(result,.unconfirmed)
            XCTAssertEqual(probes,phase=="lostReadback" ? 2:1,phase)
            XCTAssertNil(model.status["trial_id"])
            let canAdvance=await model.finishWiFiTrial(trial)
            XCTAssertFalse(canAdvance)
            XCTAssertEqual(radio.operations.filter {$0=="wifi.trial"}.count,1)
            XCTAssertTrue(model.canSend)
        }
    }

    func testDroppedTrialAcknowledgementCannotAuthorizeRejoinAfterReconnect() async throws {
        for compact in [true,false] {
            let (model,radio,_,id)=fixture()
            radio.storedSettings["wifi_ssid"]="Home"
            await model.connect(id)
            defer {model.suspend()}
            radio.operations=[]
            var submissions=0,readbacks=0
            let connected=joinedStatus(generation:nil)
            radio.customReply={ [weak radio] request,reply in
                if request["op"] as? String=="wifi.trial" {
                    submissions+=1
                    reply["state"]="queued"
                    // The second acknowledgement is lost and the clock reboots.
                    // The next explicit join will reuse the first trial number.
                    if submissions==2 {radio?.bootID+=1}
                    if compact {reply["trial_id"]=submissions==2 ? 2:1}
                }
                if request["op"] as? String=="status.get" {
                    var status=connected
                    if request["trial_only"] != nil {status["trial_id"]=1}
                    if submissions==3,request["trial_only"] as? Bool==false {
                        readbacks+=1
                        if readbacks==1 {radio?.failNextRead=true}
                    }
                    reply["status"]=status
                }
            }
            let patch:[String:Any]=["wifi_ssid":"Home"]
            let first=await model.startWiFiTrial(patch)
            let oldID=try XCTUnwrap(first)
            let initial=await model.waitForWiFiTrial(oldID) {_ in}
            XCTAssertEqual(initial,.joined)
            radio.failNextRead=true
            let lost=await model.startWiFiTrial(patch)
            XCTAssertNil(lost)
            await settle {model.sessionReady && model.canSend}
            XCTAssertEqual(radio.attempts,2)
            XCTAssertEqual(submissions,2)
            let oldResult=await model.waitForWiFiTrial(oldID) {_ in XCTFail("Old session polled")}
            XCTAssertEqual(oldResult,.unconfirmed)
            let stale=await model.finishWiFiTrial(oldID)
            XCTAssertFalse(stale)
            let fresh=await model.startWiFiTrial(patch)
            let newID=try XCTUnwrap(fresh)
            XCTAssertNotEqual(newID,oldID)
            let result=await model.waitForWiFiTrial(newID) {_ in}
            XCTAssertEqual(result,.joined)
            let canAdvance=await model.finishWiFiTrial(newID)
            XCTAssertTrue(canAdvance)
            let duplicate=await model.finishWiFiTrial(newID)
            XCTAssertFalse(duplicate)
            XCTAssertEqual(submissions,3)
            XCTAssertEqual(readbacks,compact ? 2:0)
            XCTAssertEqual(model.status["trial_id"] as? Int,compact ? 1:nil)
        }
    }

    func testJoinPollsPrivatelyAndVerifiesOnceEvenAtMinimumMTU() async throws {
        for size in [20,180] {
            let (model,radio,_,id)=fixture()
            radio.packetLimit=size
            radio.storedSettings["wifi_ssid"]="Home"
            await model.connect(id)
            defer {model.suspend()}
            let previous=model.lastStatusRefresh
            radio.operations=[]
            var probes=0
            let full=joinedStatus()
            radio.customReply={request,reply in
                switch request["op"] as? String {
                case "wifi.trial":
                    XCTAssertEqual(request["trial_only"] as? Bool,true)
                    reply["state"]="queued";reply["trial_id"]=7
                case "status.get":
                    if request["trial_only"] as? Bool==true {
                        probes+=1
                        // Same SSID, first a stale success, then progress and a fresh success.
                        reply["status"]=["trial_id":probes==1 ? 6:7,"trial":probes==2 ? "associating":"connected"] as [String:Any]
                    } else {
                        XCTAssertEqual(request["trial_only"] as? Bool,false)
                        reply["status"]=full
                    }
                default:break
                }
            }
            let accepted=await model.startWiFiTrial(["wifi_ssid":"Home"])
            let trial=try XCTUnwrap(accepted)
            XCTAssertEqual(radio.operations,["wifi.trial"])
            radio.failNextRead=true
            let result=await model.waitForWiFiTrial(trial) { delay in
                XCTAssertEqual(delay,.milliseconds(500))
                XCTAssertTrue(model.busy)
                XCTAssertNil(model.status["trial"])
                XCTAssertEqual(model.lastStatusRefresh,previous)
                let duplicate=await model.startWiFiTrial(["wifi_ssid":"Other"])
                XCTAssertNil(duplicate)
            }
            XCTAssertEqual(result,.joined)
            XCTAssertEqual(radio.operations,["wifi.trial","status.get","status.get","status.get","settings.get","status.get"])
            XCTAssertEqual(model.status["trial_detail"] as? String,"Connected. IP 192.0.2.42")
            XCTAssertTrue(model.canSend)
        }
    }

    func testJoinRejectsStalePartialOrUnsavedVerification() async throws {
        for fault in ["settings","schema","status","stale","ssid","security","saved","numeric","failed"] {
            let (model,radio,_,id)=fixture()
            await model.connect(id)
            defer {model.suspend()}
            if fault=="schema" {model.fields.append(["key":"extra","type":"secret"])}
            let before=model.lastSettingsRefresh
            let full=joinedStatus()
            radio.customReply={request,reply in
                switch request["op"] as? String {
                case "wifi.trial":reply["trial_id"]=7
                case "settings.get":
                    if fault=="saved" {reply["saved"]=false}
                    if fault=="settings" {reply["settings"]=["wifi_ssid":"Home","wifi_security":0] as [String:Any]}
                case "status.get":
                    var status=full
                    if request["trial_only"] as? Bool==false {
                        switch fault {
                        case "stale":status["trial_id"]=8
                        case "status":status.removeValue(forKey:"ota")
                        case "numeric":status["network_saved"]=1
                        case "failed":status["trial"]="failed_save";status["trial_detail"]="persistence_failed"
                        default:break
                        }
                    }
                    reply["status"]=status
                default:break
                }
            }
            let accepted=await model.startWiFiTrial(["wifi_ssid":"Home","wifi_security":0])
            let trial=try XCTUnwrap(accepted)
            radio.storedSettings["wifi_ssid"]=fault=="ssid" ? "Other":"Home"
            radio.storedSettings["wifi_security"]=fault=="security" ? 1:0
            var polls=0
            let result=await model.waitForWiFiTrial(trial) { _ in
                polls+=1
                if polls>1 {throw CancellationError()}
            }
            XCTAssertEqual(result,fault=="failed" ? .failed("persistence_failed"):.unconfirmed,fault)
            XCTAssertNil(model.settings["wifi_ssid"],fault)
            XCTAssertEqual(model.lastSettingsRefresh,before)
            XCTAssertNil(model.status["trial"])
        }
    }

    func testJoinCannotUseCachedSettingsWhenReadbackDropsOrSessionEnds() async throws {
        let (model,radio,_,id)=fixture()
        radio.storedSettings["wifi_ssid"]="Home"
        await model.connect(id)
        defer {model.suspend()}
        radio.operations=[]
        let full=joinedStatus()
        radio.customReply={request,reply in
            if request["op"] as? String=="wifi.trial" {reply["trial_id"]=7}
            else if request["op"] as? String=="status.get" {reply["status"]=full}
        }
        let accepted=await model.startWiFiTrial(["wifi_ssid":"Home"])
        let trial=try XCTUnwrap(accepted)
        radio.settingsFailuresRemaining=1
        var sleeps=0
        let task=Task {
            await model.waitForWiFiTrial(trial) { _ in
                sleeps+=1
                if sleeps==2 {radio.holdSettings=true}
            }
        }
        await settle {radio.waiting != nil}
        model.suspend()
        let result=await task.value
        XCTAssertEqual(result,.unconfirmed)
        XCTAssertNil(model.status["trial"])
        XCTAssertFalse(model.busy)
        XCTAssertEqual(radio.operations,["wifi.trial","status.get","settings.get","status.get","settings.get"])
    }

    func testLegacyRejoinAcceptsFastSuccessButRequiresProgressForIdle() async throws {
        for (states,expected) in [
            (["connected","connected"],ClockModel.WiFiTrialResult.joined),
            (["succeeded","succeeded"],.joined),
            (["connected","idle","failed_auth"],.failed("Denied")),
            (["connected","idle","authenticating","idle"],.joined),
            (["connected","failed_auth"],.failed("Denied"))
        ] {
            let (model,radio,_,id)=fixture()
            radio.storedSettings["wifi_ssid"]="Home"
            await model.connect(id)
            defer {model.suspend()}
            let legacy:[String:Any]=["trial":"connected","wifi":"CONNECTED","trial_detail":"","data_received":true,"ota":["state":"idle"]]
            model.status=legacy
            radio.operations=[]
            var remaining=states
            radio.customReply={request,reply in
                if request["op"] as? String=="status.get" {
                    XCTAssertNil(request["trial_only"])
                    let state=remaining.isEmpty ? "idle":remaining.removeFirst()
                    var status=legacy
                    status["trial"]=state
                    if state=="failed_auth" {status["trial_detail"]="Denied"}
                    reply["status"]=status
                }
            }
            let accepted=await model.startWiFiTrial(["wifi_ssid":"Home"])
            let trial=try XCTUnwrap(accepted)
            XCTAssertEqual(radio.operations,["wifi.trial","settings.get","status.get"])
            let result=await model.waitForWiFiTrial(trial) {XCTAssertEqual($0,.milliseconds(1500))}
            XCTAssertEqual(result,expected)
            XCTAssertTrue(remaining.isEmpty)
            XCTAssertEqual(radio.operations,["wifi.trial"]+states.flatMap {_ in ["settings.get","status.get"]})
        }
    }

    func testLegacyRejoinSkipsIncompleteRefreshAndStopsAfterSixteenPolls() async throws {
        let (model,radio,_,id)=fixture()
        radio.storedSettings["wifi_ssid"]="Home"
        await model.connect(id)
        defer {model.suspend()}
        let accepted=await model.startWiFiTrial(["wifi_ssid":"Home"])
        let trial=try XCTUnwrap(accepted)
        let initialRefresh=model.lastSettingsRefresh
        radio.operations=[]
        var reads=0
        radio.customReply={request,reply in
            if request["op"] as? String=="settings.get" {
                reads+=1
                if reads==1 {reply["settings"]=["wifi_ssid":"Home"]}
            } else {
                reply["status"]=["trial":"connected"]
            }
        }
        let result=await model.waitForWiFiTrial(trial) {XCTAssertEqual($0,.milliseconds(1500))}
        XCTAssertEqual(result,.unconfirmed)
        XCTAssertEqual(reads,16)
        XCTAssertFalse(radio.operations.contains("wifi.trial"))
        XCTAssertEqual(model.lastSettingsRefresh,initialRefresh)
        XCTAssertNil(model.status["trial"])
    }

    func testJoinStopsOnBusyRejectionCancellationReplacementOrDisconnect() async throws {
        let (model,radio,_,id)=fixture()
        await model.connect(id)
        defer {model.suspend()}
        radio.operations=[]
        model.busy=true
        let skipped=await model.startWiFiTrial(["wifi_ssid":"Home"])
        XCTAssertNil(skipped)
        XCTAssertTrue(radio.operations.isEmpty)
        model.busy=false
        radio.customReply={_,reply in reply["state"]="failed"}
        let rejected=await model.startWiFiTrial(["wifi_ssid":"Home"])
        XCTAssertNil(rejected)
        radio.customReply={request,reply in
            if request["op"] as? String=="wifi.trial" {reply["trial_id"]=7}
            else {reply["status"]=["trial_id":7,"trial":"failed_auth","trial_detail":"Denied"] as [String:Any]}
        }
        let first=await model.startWiFiTrial(["wifi_ssid":"Home"])
        let second=await model.startWiFiTrial(["wifi_ssid":"Home"])
        let stale=await model.waitForWiFiTrial(try XCTUnwrap(first)) {_ in XCTFail("Old poll started")}
        XCTAssertEqual(stale,.unconfirmed)
        let failure=await model.waitForWiFiTrial(try XCTUnwrap(second)) {_ in}
        XCTAssertEqual(failure,.failed("Denied"))
        XCTAssertNil(model.status["trial"])
        for disconnect in [false,true] {
            let accepted=await model.startWiFiTrial(["wifi_ssid":"Home"])
            let trial=try XCTUnwrap(accepted)
            let task=Task {
                await model.waitForWiFiTrial(trial) { _ in
                    if disconnect {model.disconnect()} else {withUnsafeCurrentTask {$0?.cancel()}}
                }
            }
            let result=await task.value
            XCTAssertEqual(result,.unconfirmed)
            XCTAssertFalse(model.busy)
        }
        XCTAssertEqual(radio.operations,["wifi.trial","wifi.trial","wifi.trial","status.get","wifi.trial","wifi.trial"])
    }
}

extension LocalNetworkSessionTests {
    func testLANJoinKeepsOneFullRefreshPerPoll() async throws {
        let server=officeServer()
        let (model,radio,_,id)=fixture(server:server)
        radio.holdConnection=true
        await model.connect(id)
        defer {model.suspend()}
        XCTAssertEqual(model.activeLink,.localNetwork("192.168.1.81"))
        let count=server.requests.count
        let accepted=await model.startWiFiTrial(["wifi_ssid":"Cafe","wifi_security":0,"wifi_password":NSNull()])
        let trial=try XCTUnwrap(accepted)
        server.mutateClock(at:"192.168.1.81") {$0.config["wifi_ssid"]="Cafe"}
        let result=await model.waitForWiFiTrial(trial) {XCTAssertEqual($0,.milliseconds(1500))}
        XCTAssertEqual(result,.joined)
        let canAdvance=await model.finishWiFiTrial(trial)
        XCTAssertTrue(canAdvance)
        let calls=server.requests.dropFirst(count)
        XCTAssertEqual(calls.filter {$0.hasSuffix("/api/wifi/connect")}.count,1)
        XCTAssertEqual(calls.filter {$0.hasSuffix("/api/wifi/status")}.count,2)
        XCTAssertEqual(calls.filter {$0.hasSuffix("/api/config")}.count,4)
    }
}

/// A request already on the wire can deliver its response after suspension.
@MainActor private final class DelayedJoinHTTP:LocalHTTP {
    let server=FakeClockServer(["192.0.2.1":.init(mac:FakeClockServer.officeMAC)])
    var hold:String?
    var pending:CheckedContinuation<Void,Never>?
    var posts:Int {server.requests.filter {$0.hasSuffix("/api/wifi/connect")}.count}
    func send(_ request:URLRequest) async throws -> (Data,Int) {
        let response=try await server.send(request)
        if request.url?.path==hold {
            hold=nil
            await withCheckedContinuation {pending=$0}
        }
        return response
    }
}

extension LocalNetworkSessionTests {
    func testSuspendedLANJoinDiscardsLateIdentityAndReadbackBeforeSameSSIDRetry() async throws {
        for (path,polling) in [("/api/debug",false),("/api/wifi/connect",false),
                               ("/api/config",false),("/api/status",false),
                               ("/api/config",true),("/api/status",true)] {
            let http=DelayedJoinHTTP()
            let network=LocalClockNetwork(http:http,probeHTTP:http,hosts:{[]})
            let model=ClockModel(enableBluetooth:false,loadSaved:false,
                                 preferences:UserDefaults(suiteName:UUID().uuidString)!,localNetwork:network)
            let clock=SavedClock(id:office,peripheral:UUID(),nickname:"Office",host:"192.0.2.1")
            model.clocks=[clock]
            await model.connect(clock.peripheral)
            defer {model.suspend()}
            let patch:[String:Any]=["wifi_ssid":"Home","wifi_password":"fixture"]
            let initial=polling ? await model.startWiFiTrial(patch):nil
            if polling {XCTAssertNotNil(initial)}
            http.hold=path
            let old=Task {
                if let initial {return await model.waitForWiFiTrial(initial) {_ in} == .joined}
                return await model.startWiFiTrial(patch) != nil
            }
            await settle {http.pending != nil}
            let posts=http.posts
            let settings=model.lastSettingsRefresh,status=model.lastStatusRefresh
            model.suspend()
            // Cover both late delivery while backgrounded and immediate foregrounding.
            if path=="/api/debug" {model.resume()}
            http.pending?.resume()
            let stale=await old.value
            XCTAssertFalse(stale,path)
            XCTAssertEqual(http.posts,posts,path)
            if path != "/api/debug" {
                XCTAssertEqual(model.lastSettingsRefresh,settings,path)
                XCTAssertEqual(model.lastStatusRefresh,status,path)
                model.resume()
            }
            await settle {model.canSend}
            let fresh=await model.startWiFiTrial(patch)
            XCTAssertNotNil(fresh,path)
            XCTAssertEqual(http.posts,posts+1,path)
        }
    }
}
