import XCTest
@testable import SugarClockCore

/// Simulate a response arriving even after cancellation.
@MainActor private final class DelayedLibraryHTTP: LocalHTTP {
    let server = FakeClockServer(["192.168.1.1": .init(mac: FakeClockServer.officeMAC),
                                  "192.168.1.2": .init(mac: "A0:B7:65:01:02:03")])
    var delayedPath: String?
    var pending: CheckedContinuation<Void, Never>?

    func send(_ request: URLRequest) async throws -> (Data, Int) {
        let reply = try await server.send(request)
        if let delayedPath, request.url?.host == "192.168.1.1", request.url?.path == delayedPath {
            self.delayedPath = nil
            await withCheckedContinuation { pending = $0 }
        }
        return reply
    }
}

@MainActor final class ClockLibraryPollingTests: XCTestCase {
    private let http = DelayedLibraryHTTP()
    private let office = SavedClock(id: FakeClockServer.officeIdentity, peripheral: UUID(), nickname: "Office", host: "192.168.1.1")
    private let kitchen = SavedClock(id: "03020165B7A0", peripheral: UUID(), nickname: "Kitchen", host: "192.168.1.2")

    private func mount(interval: Duration = .seconds(15), hosts: [String] = ["192.168.1.10"]) -> (ClockModel, Task<Void, Never>) {
        let network = LocalClockNetwork(http: http, probeHTTP: http, hosts: { hosts })
        let model = ClockModel(enableBluetooth: false, loadSaved: false, localNetwork: network)
        model.clocks = [office, kitchen]
        let loop = Task { await model.monitorAvailability(interval: interval) }
        addTeardownBlock { @MainActor in
            loop.cancel()
            self.http.pending?.resume()
            self.http.pending = nil
            await loop.value
            model.suspend()
        }
        return (model, loop)
    }

    private func mounted(interval: Duration = .seconds(15)) async throws -> (ClockModel, Task<Void, Never>) {
        let (model, loop) = mount(interval: interval)
        try await settle { model.availability[self.kitchen.id] == .onWiFi(self.kitchen.host!) }
        return (model, loop)
    }

    private func settle(_ ready: () -> Bool) async throws {
        for _ in 0..<500 {
            try await Task.sleep(for: .milliseconds(2))
            if ready() { return }
        }
        XCTFail("Library did not settle")
    }

    func testWakeRejectsWrongIdentityWithoutDiscoveryAndKeepsRegularPoll() async throws {
        let (model, _) = try await mounted(interval: .milliseconds(1400))
        http.server.place(.init(mac: "AA:BB:CC:DD:EE:FF"), at: office.host!)
        model.suspend(now: .now - .seconds(2))
        model.resume()
        try await settle { model.availability[self.office.id] == .notFound }
        XCTAssertEqual(http.server.requests.count, 8)
        XCTAssertEqual(model.clocks.first?.host, office.host)
        XCTAssertFalse(model.localNetwork!.searched)

        for _ in 0..<10 {
            model.suspend(now: .now - .seconds(2))
            model.resume()
            try await Task.sleep(for: .milliseconds(5))
        }
        XCTAssertEqual(http.server.requests.count, 8)
        try await Task.sleep(for: .seconds(1))
        try await settle { model.localNetwork!.searched }
        XCTAssertEqual(http.server.requests.filter { $0.contains("192.168.1.10") }.count, 1)
    }

    func testReturnRechecksSavedClockButIgnoresBriefOrOffscreenReturns() async throws {
        http.server.move(from: office.host!, to: "192.168.1.3")
        let (model, loop) = try await mounted()
        XCTAssertEqual(model.availability[office.id], .notFound)
        let before = http.server.requests.count
        http.server.move(from: "192.168.1.3", to: office.host!)
        model.resume()
        model.suspend()
        model.resume()
        try await Task.sleep(for: .milliseconds(30))
        XCTAssertEqual(http.server.requests.count, before)
        model.suspend(now: .now - .seconds(2))
        model.resume()
        try await settle { model.availability[self.office.id] == .onWiFi(self.office.host!) }
        loop.cancel()
        await loop.value
        model.suspend(now: .now - .seconds(2))
        model.resume()
        try await Task.sleep(for: .milliseconds(30))
        XCTAssertEqual(http.server.requests.count, before + 4)
    }

    func testInterruptedPollFinishesBeforeResume() async throws {
        try await interruptPoll(resumeFirst: false)
    }

    func testInterruptedPollFinishesAfterResume() async throws {
        try await interruptPoll(resumeFirst: true)
    }

    private func interruptPoll(resumeFirst: Bool) async throws {
        http.server.place(.init(mac: "AA:BB:CC:DD:EE:FF"), at: office.host!)
        http.delayedPath = "/api/debug"
        let (model, _) = mount()
        try await settle { self.http.pending != nil && self.http.server.requests.count == 4 }
        model.suspend()
        http.server.place(.init(mac: FakeClockServer.officeMAC), at: office.host!)
        if resumeFirst { model.resume() }
        http.pending?.resume()
        http.pending = nil
        if !resumeFirst {
            try await Task.sleep(for: .milliseconds(30))
            XCTAssertEqual(http.server.requests.count, 4)
            model.resume()
        }
        try await settle { model.availability[self.office.id] == .onWiFi(self.office.host!) }
        XCTAssertEqual(http.server.requests.count, 8)
        XCTAssertFalse(model.localNetwork!.searched, "The cancelled identity mismatch must not start discovery")
    }

    func testRepeatedInterruptionsWaitForStableForeground() async throws {
        http.delayedPath = "/api/debug"
        let (model, _) = mount()
        for count in [4, 8] {
            try await settle { self.http.pending != nil && self.http.server.requests.count == count }
            model.suspend()
            http.pending?.resume()
            http.pending = nil
            if count == 4 { http.delayedPath = "/api/debug" }
            model.resume()
        }
        for _ in 0..<10 {
            try await Task.sleep(for: .milliseconds(10))
            model.suspend()
            model.resume()
        }
        XCTAssertEqual(http.server.requests.count, 8)
        try await settle { model.availability[self.office.id] == .onWiFi(self.office.host!) }
        XCTAssertEqual(http.server.requests.count, 12)
        XCTAssertFalse(model.localNetwork!.searched)
    }

    func testRetryDoesNotRepeatCancelledDiscoveryOrSaveItsRoute() async throws {
        http.delayedPath = "/api/debug"
        let (model, _) = mount(hosts: [office.host!])
        model.clocks[0].host = "192.168.1.3"
        try await settle { self.http.pending != nil }
        XCTAssertTrue(model.localNetwork!.searching)
        model.suspend()
        model.resume()
        http.pending?.resume()
        http.pending = nil
        try await settle { model.availability[self.office.id] == .notFound }
        XCTAssertEqual(model.clocks[0].host, "192.168.1.3")
        XCTAssertEqual(http.server.requests.filter { $0.contains("192.168.1.1/") }.count, 2)
        XCTAssertEqual(http.server.requests.filter { $0.contains("192.168.1.3/") }.count, 2)
    }

    func testMissedDeadlineRunsOnceOnReturnAndNeverInBackground() async throws {
        let (model, _) = try await mounted(interval: .milliseconds(200))
        model.suspend()
        try await Task.sleep(for: .milliseconds(260))
        XCTAssertEqual(http.server.requests.count, 4)
        model.resume()
        try await Task.sleep(for: .milliseconds(60))
        XCTAssertEqual(http.server.requests.count, 8)
    }

    func testLargeLibraryKeepsNormalCadence() async throws {
        let (model, _) = try await mounted()
        model.clocks += (3...32).map { SavedClock(id: "clock-\($0)", peripheral: UUID(), nickname: "Clock", host: "192.168.1.\($0)") }
        model.suspend(now: .now - .seconds(2))
        model.resume()
        try await Task.sleep(for: .milliseconds(30))
        XCTAssertEqual(http.server.requests.count, 4)
    }

    func testCancelledViewCannotPublishOrClearReplacementWait() async throws {
        let (model, old) = try await mounted()
        http.delayedPath = "/api/status"
        model.suspend(now: .now - .seconds(2))
        model.resume()
        try await settle { self.http.pending != nil }
        old.cancel()
        http.server.offline = true
        let replacement = Task { await model.monitorAvailability(interval: .milliseconds(200)) }
        defer { replacement.cancel() }
        try await settle { model.availability[self.office.id] == .notFound }
        http.server.offline = false
        http.pending?.resume()
        http.pending = nil
        await old.value
        XCTAssertEqual(model.availability[office.id], .notFound)
        model.suspend()
        try await Task.sleep(for: .milliseconds(260))
        model.resume()
        try await Task.sleep(for: .milliseconds(60))
        XCTAssertEqual(model.availability[office.id], .onWiFi(office.host!))
    }

    func testSuspendCancelsWakeBeforeIdentityReadOrLatePublication() async throws {
        let (model, loop) = try await mounted()
        http.delayedPath = "/api/status"
        model.suspend(now: .now - .seconds(2))
        model.resume()
        try await settle { self.http.pending != nil }
        model.suspend()
        http.pending?.resume()
        http.pending = nil
        try await Task.sleep(for: .milliseconds(30))
        loop.cancel()
        await loop.value
        XCTAssertEqual(http.server.requests.filter { $0.contains("192.168.1.1/api/debug") }.count, 1)
        XCTAssertEqual(model.availability[office.id], .onWiFi(office.host!))
        XCTAssertFalse(model.localNetwork!.searched)
    }
}
