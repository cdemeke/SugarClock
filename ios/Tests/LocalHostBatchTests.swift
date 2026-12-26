import Combine
import XCTest
@testable import SugarClockCore

private final class HostPreferences: UserDefaults {
    private(set) var libraryWrites = 0

    override func set(_ value: Any?, forKey key: String) {
        if key == "clocks.v1" { libraryWrites += 1 }
        super.set(value, forKey: key)
    }
}

@MainActor final class LocalHostBatchTests: XCTestCase {
    private func fixture() -> (ClockModel, HostPreferences) {
        let suite = "LocalHostBatchTests.\(UUID())"
        let preferences = HostPreferences(suiteName: suite)!
        addTeardownBlock { preferences.removePersistentDomain(forName: suite) }
        return (ClockModel(enableBluetooth: false, preferences: preferences), preferences)
    }

    func testExplicitDefaultCanSyncSelectionWithoutSavingOrReplacingItsRoute() {
        let (model, preferences) = fixture()
        let saved = SavedClock(id: "AABBCC112233", peripheral: UUID(), nickname: "SugarClock", host: "192.0.2.1")
        model.clocks = [saved]
        var active = SavedClock(id: saved.id, peripheral: UUID(), nickname: "Old", host: "192.0.2.2")
        model.selected = active
        var selections = 0
        let subscription = model.$selected.dropFirst().sink { _ in selections += 1 }
        defer { subscription.cancel() }

        let result = LocalClockCandidate(host: "192.0.2.1", identity: saved.id, firmware: "0.3.7", deviceName: "SugarClock")
        model.rememberLocalHosts([result])
        model.rememberLocalHosts([result])
        active.nickname = "SugarClock"
        XCTAssertEqual(model.selected, active)
        XCTAssertEqual(selections, 1)
        XCTAssertEqual(model.clocks, [saved])
        XCTAssertEqual(preferences.libraryWrites, 0)
    }

    func testFirstSavedMatchReceivesRepeatedResultsInOrder() {
        let (model, preferences) = fixture()
        let id = "AABBCC112233"
        var first = SavedClock(id: id, peripheral: UUID(), nickname: LocalClockIdentity.name(for: id))
        let duplicate = SavedClock(id: id, peripheral: UUID(), nickname: "SugarClock")
        var custom = SavedClock(id: "AABBCC445566", peripheral: UUID(), nickname: "Desk")
        model.clocks = [first, duplicate, custom]
        var active = SavedClock(id: id, peripheral: UUID(), nickname: "SugarClock")
        model.selected = active
        var selections = 0
        let subscription = model.$selected.dropFirst().sink { _ in selections += 1 }
        defer { subscription.cancel() }

        model.rememberLocalHosts([
            .init(host: "192.0.2.1", identity: id, firmware: "0.3.7", deviceName: "Kitchen"),
            .init(host: "192.0.2.2", identity: custom.id, firmware: "0.3.7", deviceName: "Office"),
            .init(host: "192.0.2.3", identity: id, firmware: "0.3.7", deviceName: "Ignored")
        ])
        first.host = "192.0.2.3"
        first.nickname = "Kitchen"
        custom.host = "192.0.2.2"
        active.host = first.host
        active.nickname = first.nickname
        XCTAssertEqual(model.selected, active)
        XCTAssertEqual(selections, 1)
        XCTAssertEqual(model.clocks, [first, duplicate, custom])
        XCTAssertEqual(preferences.libraryWrites, 1)
        XCTAssertEqual(ClockModel(enableBluetooth: false, preferences: preferences).clocks, model.clocks)
    }

    func testLargeBatchPublishesOnceAndSkipsUnchangedMissingAndRevertedResults() {
        let (model, preferences) = fixture()
        var expected = (1...10_000).map {
            SavedClock(id: String(format: "%012X", $0), peripheral: UUID(), nickname: "SugarClock")
        }
        model.clocks = expected
        model.selected = expected[0]
        var publications = 0
        let subscription = model.$clocks.dropFirst().sink { _ in publications += 1 }
        defer { subscription.cancel() }

        var results: [LocalClockCandidate] = []
        for offset in 1...253 {
            let index = expected.count - offset
            let host = "192.0.2.\(offset)"
            expected[index].host = host
            results.append(.init(host: host, identity: expected[index].id, firmware: "0.3.7", deviceName: "SugarClock"))
        }
        model.rememberLocalHosts(results)
        XCTAssertEqual(model.clocks, expected)
        XCTAssertEqual(publications, 1)
        XCTAssertEqual(preferences.libraryWrites, 1)

        model.rememberLocalHosts([])
        model.rememberLocalHosts(results)
        model.rememberLocalHosts([
            .init(host: "198.51.100.1", identity: results[0].identity, firmware: "0.3.7"),
            .init(host: "198.51.100.2", identity: "FFFFFFFFFFFF", firmware: "0.3.7"),
            results[0]
        ])
        XCTAssertEqual(model.clocks, expected)
        XCTAssertEqual(model.selected, expected[0])
        XCTAssertEqual(publications, 1)
        XCTAssertEqual(preferences.libraryWrites, 1)
    }
}
