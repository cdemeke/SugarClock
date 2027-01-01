import XCTest
@testable import SugarClockCore

/// Clocks are listed as they answer. A silent address stays silent until a test
/// releases it, so anything that still waits for the whole sweep fails here.
@MainActor final class SearchAsFoundTests: XCTestCase {
    private static let kitchen = "88572117790C", kitchenMAC = "0C:79:17:21:57:88"
    private static let bedroom = "FFEEDDCCBBAA", bedroomMAC = "AA:BB:CC:DD:EE:FF"

    @MainActor private final class LAN: LocalHTTP {
        var macs: [String: String]
        var held: Set<String> = []
        var dropsIdentity: Set<String> = []
        var silent = true
        private(set) var asked: [String] = []
        init(_ macs: [String: String]) { self.macs = macs }
        func send(_ request: URLRequest) async throws -> (Data, Int) {
            let host = request.url!.host!, path = request.url!.path
            asked.append(host)
            // Throws when the search is cancelled, as URLSession does.
            while held.contains(host) || (macs[host] == nil && silent) { try await Task.sleep(nanoseconds: 1_000_000) }
            guard let mac = macs[host] else { throw URLError(.timedOut) }
            if path == "/api/debug" {
                if dropsIdentity.contains(host) { throw URLError(.networkConnectionLost) }
                return (Data(#"{"mac":"\#(mac)"}"#.utf8), 200)
            }
            return (Data(#"{"firmware_version":"0.3.9","glucose":118}"#.utf8), 200)
        }
    }
    private func quiet(_ count: Int) -> [String] { (1...count).map { "10.0.0.\($0)" } }
    private func network(_ lan: LAN, _ hosts: [String]) -> LocalClockNetwork {
        LocalClockNetwork(http: lan, probeHTTP: lan, hosts: { hosts })
    }
    private func eventually(_ condition: () -> Bool, file: StaticString = #filePath, line: UInt = #line) async {
        for _ in 0..<3_000 { if condition() { return }; try? await Task.sleep(nanoseconds: 1_000_000) }
        XCTFail("Condition not met", file: file, line: line)
    }
    private func settle() async { try? await Task.sleep(nanoseconds: 30_000_000) }

    func testRowsAppearBeforeSilentAddressesTimeOutAndTheHighlightStays() async {
        let lan = LAN(["10.0.1.9": Self.kitchenMAC, "10.0.1.10": Self.bedroomMAC])
        lan.held = ["10.0.1.9"]
        let net = network(lan, quiet(5) + ["10.0.1.9", "10.0.1.10"]), picker = LocalClockPicker()
        var heard: [String] = []
        let search = picker.search(net, savedIDs: []) { heard.append($0.identity) }
        XCTAssertTrue(picker.searching)

        // The later address answers first and is highlighted.
        await eventually { picker.rows.count == 1 }
        XCTAssertEqual(picker.selected?.identity, Self.bedroom)
        XCTAssertTrue(picker.searching)
        lan.held = []
        await eventually { picker.rows.count == 2 }
        XCTAssertEqual(picker.rows.map(\.host), ["10.0.1.9", "10.0.1.10"])
        XCTAssertEqual(picker.selectedID, Self.bedroom)
        XCTAssertEqual(heard, [Self.bedroom, Self.kitchen])
        XCTAssertTrue(picker.searching)

        let midSearch = picker.rows
        lan.silent = false
        await search.value
        XCTAssertEqual(picker.rows, midSearch)
        XCTAssertEqual(net.candidates, midSearch)
        XCTAssertEqual(picker.selectedID, Self.bedroom)
        XCTAssertFalse(picker.searching)
    }

    func testAClockThatDropsBeforeItsIdentityIsVerifiedIsNeverListed() async {
        let lan = LAN(["10.0.1.9": Self.kitchenMAC, "10.0.1.10": Self.bedroomMAC])
        lan.dropsIdentity = ["10.0.1.9"]
        let picker = LocalClockPicker()
        var heard: [String] = []
        let search = picker.search(network(lan, quiet(5) + ["10.0.1.9", "10.0.1.10"]), savedIDs: []) { heard.append($0.identity) }
        await eventually { !picker.rows.isEmpty }
        lan.silent = false
        await search.value
        XCTAssertEqual(picker.rows.map(\.identity), [Self.bedroom])
        XCTAssertEqual(heard, [Self.bedroom])
    }

    func testAnEmptyNetworkEndsWithNoRowsAndNothingToAdd() async {
        let lan = LAN([:]), picker = LocalClockPicker()
        let search = picker.search(network(lan, quiet(100)), savedIDs: []) { _ in XCTFail("Nothing should be found") }
        await eventually { !lan.asked.isEmpty }
        XCTAssertTrue(picker.searching)
        lan.silent = false
        await search.value
        XCTAssertTrue(picker.rows.isEmpty)
        XCTAssertNil(picker.selected)
        XCTAssertFalse(picker.searching)
    }

    func testSavedClocksAreListedOnlyWhenNothingNewIsFound() async {
        let lan = LAN(["10.0.1.9": Self.kitchenMAC, "10.0.1.10": Self.bedroomMAC])
        let net = network(lan, quiet(5) + ["10.0.1.9", "10.0.1.10"]), picker = LocalClockPicker()
        var heard: [String] = []
        // Kitchen was saved before the search. Bedroom may be saved while it
        // runs, which `savedIDs` deliberately does not see, so its row stays.
        var search = picker.search(net, savedIDs: [Self.kitchen]) { heard.append($0.identity) }
        await eventually { heard.count == 2 }
        XCTAssertEqual(picker.rows.map(\.identity), [Self.bedroom])
        lan.silent = false
        await search.value
        XCTAssertEqual(picker.rows.map(\.identity), [Self.bedroom])

        let allSaved = LocalClockPicker()
        lan.silent = true
        heard = []
        search = allSaved.search(net, savedIDs: [Self.kitchen, Self.bedroom]) { heard.append($0.identity) }
        await eventually { heard.count == 2 }
        XCTAssertTrue(allSaved.rows.isEmpty)
        lan.silent = false
        await search.value
        XCTAssertEqual(allSaved.rows.map(\.identity), [Self.kitchen, Self.bedroom])
        XCTAssertEqual(allSaved.selectedID, Self.kitchen)
    }

    func testANewerSearchReplacesTheOldOneWithoutLosingRowsOrSpinner() async {
        let old = LAN(["10.0.1.9": Self.kitchenMAC]), new = LAN(["10.0.1.10": Self.bedroomMAC])
        old.held = ["10.0.1.9"]
        let picker = LocalClockPicker()
        let first = picker.search(network(old, quiet(5) + ["10.0.1.9"]), savedIDs: []) { _ in XCTFail("The old search was replaced") }
        await eventually { old.asked.contains("10.0.1.9") }
        let second = picker.search(network(new, quiet(5) + ["10.0.1.10"]), savedIDs: []) { _ in }
        await eventually { picker.rows.count == 1 }
        old.held = []; old.silent = false
        await first.value
        XCTAssertEqual(picker.rows.map(\.identity), [Self.bedroom])
        XCTAssertTrue(picker.searching)
        new.silent = false
        await second.value
        XCTAssertEqual(picker.rows.map(\.identity), [Self.bedroom])
        XCTAssertFalse(picker.searching)
    }

    func testACancelledSearchReportsNothingMoreAndKeepsTheLastCompleteList() async {
        let lan = LAN(["10.0.1.9": Self.kitchenMAC, "10.0.1.10": Self.bedroomMAC])
        lan.silent = false
        let net = network(lan, quiet(5) + ["10.0.1.9", "10.0.1.10"])
        let complete = await net.discover()
        lan.silent = true; lan.held = ["10.0.1.9"]
        var heard: [String] = []
        let search = Task { await net.search { heard.append($0.identity) } }
        await eventually { heard.count == 1 }
        search.cancel()
        lan.held = []; lan.silent = false
        _ = await search.value
        await settle()
        XCTAssertEqual(heard, [Self.bedroom])
        XCTAssertEqual(net.candidates, complete)
        XCTAssertFalse(net.searching)
    }

    /// Add is enabled by `selected`, so a selection without a row can't be tapped.
    func testASelectionWithoutARowIsKeptButCannotBeAddedUntilItAnswers() async {
        let lan = LAN(["10.0.1.9": Self.kitchenMAC, "10.0.1.10": Self.bedroomMAC])
        lan.held = ["10.0.1.10"]
        let net = network(lan, quiet(5) + ["10.0.1.9", "10.0.1.10"]), picker = LocalClockPicker()
        picker.selectedID = Self.bedroom
        let search = picker.search(net, savedIDs: []) { _ in }
        await eventually { picker.rows.count == 1 }
        XCTAssertEqual(picker.selectedID, Self.bedroom)
        XCTAssertNil(picker.selected)
        lan.held = []
        await eventually { picker.rows.count == 2 }
        XCTAssertEqual(picker.selected?.identity, Self.bedroom)
        lan.silent = false
        await search.value
        XCTAssertEqual(picker.selected?.identity, Self.bedroom)

        // A chosen clock that never answers gives way to the first row at the end.
        lan.macs["10.0.1.10"] = nil
        lan.silent = true
        let another = LocalClockPicker()
        another.selectedID = Self.bedroom
        let last = another.search(net, savedIDs: []) { _ in }
        await eventually { another.rows.count == 1 }
        XCTAssertNil(another.selected)
        lan.silent = false
        await last.value
        XCTAssertEqual(another.selected?.identity, Self.kitchen)
    }

    private final class CountingDefaults: UserDefaults {
        private(set) var saves = 0
        override func set(_ value: Any?, forKey key: String) {
            if key == "clocks.v1" { saves += 1 }
            super.set(value, forKey: key)
        }
        var hosts: [String: String] {
            let clocks = data(forKey: "clocks.v1").flatMap { try? JSONDecoder().decode([SavedClock].self, from: $0) } ?? []
            return Dictionary(uniqueKeysWithValues: clocks.map { ($0.id, $0.host ?? "") })
        }
    }
    private func model(_ net: LocalClockNetwork, saved ids: [String]) -> (ClockModel, CountingDefaults) {
        let suite = "SearchAsFoundTests.\(UUID())", store = CountingDefaults(suiteName: suite)!
        addTeardownBlock { store.removePersistentDomain(forName: suite) }
        let model = ClockModel(enableBluetooth: false, loadSaved: false, preferences: store,
                               localSettingsStore: MemoryLocalSettingsStore(), localNetwork: net)
        model.clocks = ids.map { SavedClock(id: $0, peripheral: UUID(), nickname: "Saved", host: "10.0.3.1") }
        return (model, store)
    }

    func testASearchThatMovesManySavedClocksUpdatesThemAtOnceButSavesOnce() async {
        let macs = (1...40).map { String(format: "00:00:00:00:00:%02X", $0) }
        let ids = macs.map { LocalClockIdentity.identity(fromMAC: $0)! }, hosts = (1...40).map { "10.0.2.\($0)" }
        let lan = LAN(Dictionary(uniqueKeysWithValues: zip(hosts, macs)))
        let (model, store) = model(network(lan, quiet(1) + hosts), saved: ids)
        let search = model.searchLocalClocks(into: LocalClockPicker())
        await eventually { model.clocks.map(\.host) == hosts }
        XCTAssertEqual(store.saves, 0)
        lan.silent = false
        await search?.value
        XCTAssertEqual(store.saves, 1)
        XCTAssertEqual(store.hosts, Dictionary(uniqueKeysWithValues: zip(ids, hosts)))
        // Nothing moved, so there is nothing to write.
        await model.searchLocalClocks(into: LocalClockPicker())?.value
        XCTAssertEqual(store.saves, 1)
    }

    func testReplacingASearchSavesWhatItFound() async {
        let lan = LAN(["10.0.1.9": Self.kitchenMAC])
        let (model, store) = model(network(lan, quiet(5) + ["10.0.1.9"]), saved: [Self.kitchen])
        let picker = LocalClockPicker()
        let first = model.searchLocalClocks(into: picker)
        await eventually { model.clocks[0].host == "10.0.1.9" }
        lan.macs = [:]
        let second = model.searchLocalClocks(into: picker)
        await first?.value
        XCTAssertTrue(picker.searching)
        XCTAssertEqual(store.hosts, [Self.kitchen: "10.0.1.9"])
        lan.silent = false
        await second?.value
        XCTAssertEqual(store.hosts, [Self.kitchen: "10.0.1.9"])
    }

    func testLeavingTheAppSavesAtOnceAndTheSearchEndCannotUndoANewerAddress() async {
        let lan = LAN(["10.0.1.9": Self.kitchenMAC, "10.0.1.10": Self.bedroomMAC])
        lan.held = ["10.0.1.10"]
        let (model, store) = model(network(lan, quiet(5) + ["10.0.1.9", "10.0.1.10"]), saved: [Self.kitchen, Self.bedroom])
        var search: Task<Void, Never>?
        do {  // The screen, and its picker, go away while the search runs.
            let picker = LocalClockPicker()
            search = model.searchLocalClocks(into: picker)
        }
        await eventually { model.clocks[0].host == "10.0.1.9" }
        XCTAssertEqual(store.saves, 0)
        model.suspend()
        XCTAssertEqual(store.hosts, [Self.kitchen: "10.0.1.9", Self.bedroom: "10.0.3.1"])

        model.rememberLocalHosts([LocalClockCandidate(host: "10.0.1.30", identity: Self.kitchen, firmware: "0.3.9")])
        lan.held = []; lan.silent = false
        await search?.value
        XCTAssertEqual(store.hosts, [Self.kitchen: "10.0.1.30", Self.bedroom: "10.0.1.10"])
    }

    func testAddingAClockMidSearchUsesTheAddressJustFound() async throws {
        // Kitchen is saved at an old address; Bedroom is new.
        let lan = LAN(["10.0.1.9": Self.kitchenMAC, "10.0.1.10": Self.bedroomMAC])
        let (model, store) = model(network(lan, quiet(5) + ["10.0.1.9", "10.0.1.10"]), saved: [Self.kitchen])
        let picker = LocalClockPicker(), search = model.searchLocalClocks(into: picker)
        await eventually { model.clocks[0].host == "10.0.1.9" && picker.selected != nil }
        let bedroom = try XCTUnwrap(picker.selected), kitchen = model.clocks[0].peripheral
        for (host, add) in [("10.0.1.10", { await model.addLocalClock(bedroom) }), ("10.0.1.9", { await model.connect(kitchen) })] {
            let before = lan.asked.count
            let adding = Task { await add() }
            await eventually { lan.asked.count > before }
            XCTAssertEqual(lan.asked[before], host)
            model.cancelConnection()
            await adding.value
        }
        XCTAssertTrue(picker.searching)
        lan.silent = false
        await search?.value
        XCTAssertEqual(store.hosts[Self.kitchen], "10.0.1.9")
    }
}
