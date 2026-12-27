import XCTest
import Combine
@testable import SugarClockCore

/// Hold one completed identity read, even if its caller is cancelled.
@MainActor private final class HeldIdentity: LocalHTTP {
    let server: FakeClockServer
    let waiting = XCTestExpectation(description: "Identity read pending")
    private var held: CheckedContinuation<Void, Never>?
    private var released = false

    init(_ server: FakeClockServer) { self.server = server }

    func send(_ request: URLRequest) async throws -> (Data, Int) {
        let reply = try await server.send(request)
        if request.url?.host == "192.168.1.2", request.url?.path == "/api/debug", !released, held == nil {
            await withCheckedContinuation {
                held = $0
                waiting.fulfill()
            }
        }
        return reply
    }

    func release() {
        released = true
        held?.resume()
        held = nil
    }
}

@MainActor final class ClockAvailabilityTests: XCTestCase {
    private let office = SavedClock(id: FakeClockServer.officeIdentity, peripheral: UUID(), nickname: "Office", host: "192.168.1.1")
    private let kitchen = SavedClock(id: "03020165B7A0", peripheral: UUID(), nickname: "Kitchen", host: "192.168.1.2")
    private let server = FakeClockServer(["192.168.1.1": .init(mac: FakeClockServer.officeMAC),
                                          "192.168.1.2": .init(mac: "A0:B7:65:01:02:03")])

    private func fixture(_ http: LocalHTTP, hosts: [String] = []) -> ClockModel {
        let network = LocalClockNetwork(http: http, probeHTTP: http, hosts: { hosts })
        let suite = "ClockAvailability." + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        addTeardownBlock { defaults.removePersistentDomain(forName: suite) }
        let model = ClockModel(enableBluetooth: false, loadSaved: false, preferences: defaults, localNetwork: network)
        model.clocks = [office, kitchen]
        return model
    }

    func testVerifiedClockDoesNotWaitForSlowSavedSibling() async {
        let http = HeldIdentity(server)
        let model = fixture(http)
        let connected = expectation(description: "Office verified")
        let token = model.$availability.filter { $0[self.office.id] == .onWiFi(self.office.host!) }
            .first().sink { _ in connected.fulfill() }
        defer { token.cancel() }
        let refresh = Task { await model.refreshAvailability() }
        await fulfillment(of: [http.waiting, connected], timeout: 2)
        XCTAssertEqual(model.listStatus(for: office)?.text, "Connected")
        XCTAssertEqual(model.listStatus(for: kitchen)?.text, "Searching…")
        XCTAssertFalse(model.sessionReady)
        http.release()
        await refresh.value
        XCTAssertEqual(model.listStatus(for: kitchen)?.text, "Connected")
        XCTAssertEqual(server.requests.count, 4)
    }

    func testOnlyVerifiedSavedAddressesPublishBeforeDiscovery() async throws {
        var moved = kitchen
        moved.host = "192.168.1.3"
        server.place(.init(mac: "AA:BB:CC:DD:EE:FF"), at: moved.host!)
        let model = fixture(server, hosts: [kitchen.host!])
        model.clocks = [office, moved, SavedClock(id: "away", peripheral: UUID(), nickname: "Away")]
        let network = try XCTUnwrap(model.localNetwork)
        var beforeSweep: [String: ClockAvailability] = [:]
        let token = network.$searching.filter { $0 }.sink { _ in beforeSweep = model.availability }
        defer { token.cancel() }
        await model.refreshAvailability()
        XCTAssertEqual(beforeSweep, [office.id: .onWiFi(office.host!), kitchen.id: .checking, "away": .checking])
        XCTAssertEqual(model.clocks[1].host, kitchen.host)
        XCTAssertEqual(model.availability, [office.id: .onWiFi(office.host!), kitchen.id: .onWiFi(kitchen.host!), "away": .notFound])
        XCTAssertEqual(server.requests.count, 6)
    }

    func testMovedLabelPrecedesSlowProbeButOnlySortedSweepSavesRoute() async throws {
        let old = "192.168.1.3", higher = "192.168.1.11"
        server.place(.init(mac: "AA:BB:CC:DD:EE:FF"), at: old)
        // Two addresses answer for Kitchen. The lower one finishes last.
        server.place(.init(mac: "A0:B7:65:01:02:03"), at: higher)
        let http = HeldIdentity(server)
        let model = fixture(http, hosts: [higher, old, kitchen.host!])
        model.clocks[1].host = old
        let network = try XCTUnwrap(model.localNetwork)
        let connected = expectation(description: "Kitchen verified before discovery ends")
        var labels: [String] = []
        let token = model.$availability.sink { states in
            guard case let .onWiFi(host) = states[self.kitchen.id] else { return }
            labels.append(host)
            if labels.count == 1 { connected.fulfill() }
        }
        defer { token.cancel() }
        let refresh = Task { await model.refreshAvailability() }
        await fulfillment(of: [http.waiting, connected], timeout: 2)
        XCTAssertEqual(model.listStatus(for: kitchen)?.text, "Connected")
        XCTAssertEqual(labels, [higher])
        XCTAssertEqual(model.clocks[1].host, old)
        XCTAssertNil(model.selected)
        XCTAssertFalse(model.sessionReady)
        XCTAssertTrue(network.candidates.isEmpty)
        XCTAssertTrue(network.searching)
        http.release()
        await refresh.value
        XCTAssertEqual(network.candidates.map(\.host), [kitchen.host!, old, higher])
        XCTAssertEqual(model.clocks[1].host, higher)
        XCTAssertEqual(labels, [higher], "A later reply cannot flicker the label or change the sorted winner")
        XCTAssertEqual(server.requests.count, 10)
    }

    func testDiscoveryRejectsReassignmentBetweenStatusAndIdentity() async {
        let model = fixture(server, hosts: [kitchen.host!])
        model.clocks[1].host = nil
        server.replace(after: "GET 192.168.1.2/api/status", with: .init(mac: "AA:BB:CC:DD:EE:FF"))
        let token = model.$availability.sink {
            if case .onWiFi = $0[self.kitchen.id] { XCTFail("A different clock answered the identity request") }
        }
        defer { token.cancel() }
        await model.refreshAvailability()
        XCTAssertEqual(model.availability[kitchen.id], .notFound)
        XCTAssertNil(model.clocks[1].host)
    }

    func testLateDiscoveryCannotPublishOrSaveAfterOwnershipChanges() async throws {
        for change in ["remove", "open", "replace", "move", "cancel", "suspend", "refresh", "search"] {
            let server = FakeClockServer([office.host!: .init(mac: FakeClockServer.officeMAC),
                                          kitchen.host!: .init(mac: "A0:B7:65:01:02:03")])
            let http = HeldIdentity(server)
            let model = fixture(http, hosts: [kitchen.host!])
            model.clocks[1].host = nil
            let network = try XCTUnwrap(model.localNetwork)
            var published = false
            let token = model.$availability.sink { if case .onWiFi = $0[self.kitchen.id] { published = true } }
            defer { token.cancel() }
            let refresh = Task { await model.refreshAvailability() }
            await fulfillment(of: [http.waiting], timeout: 2)
            XCTAssertFalse(published, "Status alone cannot confirm identity")
            switch change {
            case "remove": model.remove(kitchen)
            case "open": model.selected = model.clocks[1]
            case "replace": model.clocks[1].peripheral = UUID()
            case "move": model.clocks[1].host = "192.168.1.4"
            case "cancel": refresh.cancel()
            case "suspend": model.suspend(); model.resume()
            case "refresh": await model.refreshAvailability()
            default:
                server.place(.init(mac: "AA:BB:CC:DD:EE:FF"), at: kitchen.host!)
                await network.discover()
            }
            http.release()
            await refresh.value
            XCTAssertFalse(published, change)
            XCTAssertNil(model.selected?.host, change)
            XCTAssertEqual(model.clocks.first { $0.id == kitchen.id }?.host, change == "move" ? "192.168.1.4" : nil, change)
            if change == "search" {
                XCTAssertEqual(model.availability[kitchen.id], .checking)
                XCTAssertNotEqual(network.candidates.first?.identity, kitchen.id)
            }
            model.suspend()
        }
    }

    func testPendingDiscoveryCannotUndoRemovalOrSaveOverANewerRoute() async {
        for cancel in [false, true] {
            let http = HeldIdentity(server)
            let model = fixture(http, hosts: [kitchen.host!])
            model.clocks[1].host = nil
            let refresh = Task { await model.refreshAvailability() }
            await fulfillment(of: [http.waiting], timeout: 2)
            XCTAssertEqual(model.listStatus(for: office)?.text, "Connected")
            model.remove(office)
            if cancel { refresh.cancel() }
            else { model.clocks[0].host = "192.168.1.4" }
            http.release()
            await refresh.value
            XCTAssertNil(model.availability[office.id])
            XCTAssertEqual(model.clocks.first?.host, cancel ? nil : "192.168.1.4")
            XCTAssertEqual(model.availability[kitchen.id], cancel ? .checking : nil)
        }
    }

    func testLateIdentityCannotPublishAfterLibraryOrSessionChanges() async {
        for change in ["remove", "open", "replace", "move", "cancel", "suspend", "supersede"] {
            let http = HeldIdentity(server)
            let model = fixture(http, hosts: [kitchen.host!])
            var published = false
            let token = model.$availability.sink { if case .onWiFi = $0[self.kitchen.id] { published = true } }
            defer { token.cancel() }
            let refresh = Task { await model.refreshAvailability() }
            await fulfillment(of: [http.waiting], timeout: 2)
            switch change {
            case "remove": model.remove(kitchen)
            case "open": model.selected = kitchen
            case "replace": model.clocks[1].peripheral = UUID()
            case "move": model.clocks[1].host = "192.168.1.4"
            case "cancel": refresh.cancel()
            case "suspend": model.suspend(); model.resume()
            default:
                server.place(.init(mac: "AA:BB:CC:DD:EE:FF"), at: kitchen.host!)
                await model.refreshAvailability()
                XCTAssertEqual(model.availability[kitchen.id], .notFound)
            }
            http.release()
            await refresh.value
            XCTAssertFalse(published, change)
            model.suspend()
        }
    }

    func testDuplicateAndLargeLibrariesKeepResultsBatched() async throws {
        for extra in [[office], (0..<1_000).map { SavedClock(id: "clock-\($0)", peripheral: UUID(), nickname: "Away") }] {
            let model = fixture(server, hosts: [kitchen.host!])
            model.clocks[1].host = nil
            model.clocks += extra + [SavedClock(id: "away", peripheral: UUID(), nickname: "Away")]
            let network = try XCTUnwrap(model.localNetwork)
            var beforeSweep: ClockAvailability?
            let token = network.$searching.filter { $0 }.sink { _ in beforeSweep = model.availability[self.office.id] }
            var beforeReconciliation: ClockAvailability?
            let finished = network.$searching.dropFirst().filter { !$0 }.sink { _ in
                beforeReconciliation = model.availability[self.kitchen.id]
            }
            defer { token.cancel(); finished.cancel() }
            await model.refreshAvailability()
            XCTAssertEqual(beforeSweep, .checking)
            XCTAssertEqual(beforeReconciliation, .checking)
            XCTAssertEqual(model.availability[kitchen.id], .onWiFi(kitchen.host!))
            XCTAssertEqual(model.availability[office.id], .onWiFi(office.host!))
            XCTAssertEqual(model.availability["away"], .notFound)
        }
    }
}
