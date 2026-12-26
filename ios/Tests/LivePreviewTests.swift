import XCTest
@testable import SugarClockCore

/// Reports the live picture's permission at each request the session makes.
private final class ObservedServer: LocalHTTP, @unchecked Sendable {
    let server: FakeClockServer
    @MainActor var onRequest: () -> Void = {}
    init(_ server: FakeClockServer) { self.server = server }
    func send(_ request: URLRequest) async throws -> (Data, Int) {
        await MainActor.run { onRequest() }
        return try await server.send(request)
    }
}

/// `LivePreviewSource` and pacing. ios/check_live_preview.sh runs the poller itself.
@MainActor final class LivePreviewTests: XCTestCase {
    private let host = "192.168.1.81", identity = FakeClockServer.officeIdentity
    private var seen: [LivePreviewSource?] = []
    private var early: LivePreviewSource { .init(host: host, identity: identity, sessionReady: false) }
    private var ready: LivePreviewSource { .init(host: host, identity: identity, sessionReady: true) }

    private func fixture(host savedHost: String? = "192.168.1.81") -> (ClockModel, FakeClockServer, UUID) {
        let server = FakeClockServer([host: .init(mac: FakeClockServer.officeMAC)])
        server.mutateClock(at: host) { $0.config["configuration_saved"] = true }
        let http = ObservedServer(server), swept = [host]
        let model = ClockModel(enableBluetooth: false, loadSaved: false,
                               preferences: UserDefaults(suiteName: "SugarClockTests." + UUID().uuidString)!, retryDelay: 0,
                               localSettingsStore: MemoryLocalSettingsStore(),
                               localNetwork: LocalClockNetwork(http: http, probeHTTP: http, hosts: { swept }, minimumSweepInterval: 0))
        let id = UUID()
        model.clocks = [SavedClock(id: identity, peripheral: id, nickname: "Office", host: savedHost)]
        model.selected = model.clocks[0]
        http.onRequest = { [unowned self, unowned model] in seen.append(model.livePreviewSource) }
        return (model, server, id)
    }

    func testPictureMayStartWhileConnectingWithoutClaimingASession() async {
        let (model, _, id) = fixture()
        XCTAssertNil(model.livePreviewSource, "Nothing is polled before a connection starts")
        await model.connect(id)
        XCTAssertFalse(seen.isEmpty)
        XCTAssertTrue(seen.allSatisfy { $0 == early }, "Unverified for as long as the session is connecting")
        XCTAssertEqual(model.livePreviewSource, ready)
        model.suspend()
        XCTAssertNotEqual(model.livePreviewSource?.sessionReady, true)
    }

    func testNoSavedAddressWaitsForTheSearch() async {
        let (model, _, id) = fixture(host: nil)
        await model.connect(id)
        XCTAssertEqual(seen.first, .some(nil))
        XCTAssertEqual(model.livePreviewSource, ready)
        model.suspend()
    }

    func testOnlyTheHealthCheckKeepsThePictureRunning() async {
        let (model, server, id) = fixture()
        await model.connect(id)

        seen = []
        await model.checkConnection()
        XCTAssertFalse(seen.isEmpty)
        XCTAssertTrue(seen.allSatisfy { $0 == ready })

        seen = []
        let saved = await model.save(["brightness": 90])
        XCTAssertTrue(saved)
        XCTAssertFalse(seen.isEmpty)
        XCTAssertTrue(seen.allSatisfy { $0 == nil }, "A save stops the picture")

        seen = []
        await model.perform { try await model.refresh() }
        XCTAssertFalse(seen.isEmpty)
        XCTAssertTrue(seen.allSatisfy { $0 == nil }, "Other work stops the picture")

        seen = []
        var draft = model.settingsDraft
        draft.setText("61", key: "brightness")
        model.setDraft(draft)
        await model.updateSettings()
        XCTAssertFalse(seen.isEmpty)
        XCTAssertTrue(seen.allSatisfy { $0 == nil }, "A settings update stops the picture")
        XCTAssertEqual(server.config(host)["brightness"] as? Int, 61)
        XCTAssertEqual(model.livePreviewSource, ready)
        model.suspend()
    }

    func testFailedHealthCheckEndsTheVerifiedPicture() async {
        let (model, server, id) = fixture()
        await model.connect(id)
        server.offline = true
        await model.checkConnection()
        XCTAssertFalse(model.sessionReady)
        XCTAssertNotEqual(model.livePreviewSource?.sessionReady, true)
        model.suspend()
    }

    func testQuickRetriesAreBounded() {
        var pacing = LivePreviewPacing()
        XCTAssertEqual((0..<5).map { _ in pacing.wait(250, sessionReady: false) }, [50, 50, 250, 250, 250])
        XCTAssertEqual(pacing.wait(350, sessionReady: true), 350)
        XCTAssertEqual(pacing.wait(250, sessionReady: true), 250, "A picture does not renew the quick retries")
    }

    func testUnverifiedAddressIsAskedLessAndLess() {
        var pacing = LivePreviewPacing()
        XCTAssertEqual((0..<7).map { _ in pacing.wait(1500, sessionReady: false) }, [1500, 3000, 6000, 12000, 24000, 30000, 30000])
        XCTAssertEqual(pacing.wait(350, sessionReady: false), 350)
        XCTAssertEqual(pacing.wait(2000, sessionReady: false), 2000, "An answer from the right clock resets the back-off")
        XCTAssertEqual(pacing.wait(1500, sessionReady: true), 1500, "A ready session keeps today's pace")
    }
}
