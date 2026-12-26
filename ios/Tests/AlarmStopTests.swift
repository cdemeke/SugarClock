import Combine
import XCTest
@testable import SugarClockCore

/// Hold the heartbeat and the Stop identity read independently. A held reply
/// can still succeed after cancellation, just like a late transport callback.
private actor PreviewHTTP: LocalHTTP {
    let server = FakeClockServer(["192.0.2.1": .init(mac: FakeClockServer.officeMAC)])
    private var pauses: [String: XCTestExpectation] = [:]
    private var pending: [String: CheckedContinuation<Void, Never>] = [:]

    func pause(_ path: String) -> XCTestExpectation {
        let reached = XCTestExpectation(description: path)
        pauses[path] = reached
        return reached
    }

    func release(_ path: String) {
        pending.removeValue(forKey: path)?.resume()
    }

    func send(_ request: URLRequest) async throws -> (Data, Int) {
        let path = request.url!.path
        if let reached = pauses.removeValue(forKey: path) {
            await withCheckedContinuation {
                pending[path] = $0
                reached.fulfill()
            }
        }
        let result = try await server.send(request)
        if path == "/api/test/tone" || path == "/api/test/sound/stop" { return (Data(), 200) }
        return result
    }
}

@MainActor final class AlarmStopTests: XCTestCase {
    private let http = PreviewHTTP()
    private let stop = "POST 192.0.2.1/api/test/sound/stop"
    private let identity = "GET 192.0.2.1/api/debug"

    private func playing() async -> ClockModel {
        let network = LocalClockNetwork(http: http, probeHTTP: http, hosts: { [] })
        let model = ClockModel(enableBluetooth: false, loadSaved: false,
                               preferences: UserDefaults(suiteName: UUID().uuidString)!, localNetwork: network)
        let clock = SavedClock(id: FakeClockServer.officeIdentity, peripheral: UUID(), nickname: "Test", host: "192.0.2.1")
        model.clocks = [clock]
        await model.connect(clock.peripheral)
        let played = await model.testAlarmSound(style: 4, hz: 2800)
        XCTAssertTrue(played)
        return model
    }

    private func startCheck(_ model: ClockModel) async -> Task<Void, Never> {
        let reached = await http.pause("/api/status")
        let check = Task { await model.checkConnection() }
        await fulfillment(of: [reached], timeout: 2)
        XCTAssertTrue(model.checkingConnection)
        XCTAssertFalse(model.canSend)
        return check
    }

    func testStopVerifiesAndPostsWhileStatusIsStillPending() async {
        let model = await playing()
        defer { model.suspend() }
        let check = await startCheck(model)
        let count = http.server.requests.count
        await model.stopAlarmSound()
        let replay = await model.testAlarmSound(style: 0, hz: 2800)
        XCTAssertFalse(replay)
        await model.triggerGlucoseTest()
        let saved = await model.save(["brightness": 51])
        XCTAssertFalse(saved)
        XCTAssertEqual(Array(http.server.requests.dropFirst(count)), [identity, stop])
        XCTAssertTrue(model.busy)
        await http.release("/api/status")
        await check.value
        XCTAssertTrue(model.canSend)
    }

    func testStopRejectsChangedIdentityOrLostVerification() async {
        let model = await playing()
        defer { model.suspend() }
        for offline in [false, true] {
            let check = await startCheck(model)
            let count = http.server.requests.count
            http.server.offline = offline
            if !offline { http.server.place(.init(mac: "00:11:22:33:44:55"), at: "192.0.2.1") }
            await model.stopAlarmSound()
            XCTAssertEqual(Array(http.server.requests.dropFirst(count)), [identity])
            http.server.offline = false
            http.server.place(.init(mac: FakeClockServer.officeMAC), at: "192.0.2.1")
            await http.release("/api/status")
            await check.value
        }
    }

    func testLostStopReplyIsNeverRetried() async {
        let model = await playing()
        defer { model.suspend() }
        let check = await startCheck(model)
        let posting = await http.pause("/api/test/sound/stop")
        let stopping = Task { await model.stopAlarmSound() }
        await fulfillment(of: [posting], timeout: 2)
        http.server.offline = true
        await http.release("/api/test/sound/stop")
        await stopping.value
        http.server.offline = false
        await http.release("/api/status")
        await check.value
        XCTAssertEqual(http.server.requests.filter { $0 == stop }.count, 1)
        XCTAssertTrue(model.canSend)
    }

    func testLostSessionOrCancelledStopCannotPostAfterLateIdentityReply() async {
        enum Interruption: CaseIterable { case disconnect, cancel, lostCheck }
        for interruption in Interruption.allCases {
            let model = await playing()
            defer { model.suspend() }
            let check = await startCheck(model)
            let verifying = await http.pause("/api/debug")
            let stopping = Task { await model.stopAlarmSound() }
            await fulfillment(of: [verifying], timeout: 2)
            switch interruption {
            case .disconnect: model.disconnect()
            case .cancel: stopping.cancel()
            case .lostCheck:
                http.server.offline = true
                await http.release("/api/status")
                await check.value
                http.server.offline = false
            }
            await http.release("/api/debug")
            await stopping.value
            await http.release("/api/status")
            await check.value
            XCTAssertFalse(http.server.requests.contains(stop))
        }
    }

    func testNoStopBypassWhileSettingsUpdateIsWaiting() async {
        let model = await playing()
        defer { model.suspend() }
        var draft = model.settingsDraft
        draft.setText("51", key: "brightness")
        model.setDraft(draft)
        let check = await startCheck(model)
        let waiting = expectation(description: "Settings waiting for check")
        let subscription = model.$settingsUpdatePhase.first { $0 == .waiting }.sink { _ in waiting.fulfill() }
        let update = Task { await model.updateSettings() }
        await fulfillment(of: [waiting], timeout: 2)
        subscription.cancel()
        let count = http.server.requests.count
        await model.stopAlarmSound()
        XCTAssertEqual(http.server.requests.count, count)
        model.cancelSettingsUpdate()
        await update.value
        await http.release("/api/status")
        await check.value
    }

    func testSlowStopRetainsExclusionAfterHeartbeatReply() async {
        let model = await playing()
        defer { model.suspend() }
        let refreshed = expectation(description: "Status reply received")
        let subscription = model.$lastStatusRefresh.dropFirst().first().sink { _ in refreshed.fulfill() }
        let check = await startCheck(model)
        let verifying = await http.pause("/api/debug")
        let stopping = Task { await model.stopAlarmSound() }
        await fulfillment(of: [verifying], timeout: 2)
        await http.release("/api/status")
        await fulfillment(of: [refreshed], timeout: 2)
        subscription.cancel()
        XCTAssertFalse(model.canSend)
        await model.stopAlarmSound()
        let saved = await model.save(["brightness": 51])
        XCTAssertFalse(saved)
        await http.release("/api/debug")
        await stopping.value
        await check.value
        XCTAssertEqual(http.server.requests.filter { $0 == stop }.count, 1)
        XCTAssertTrue(model.canSend)
    }
}
