import XCTest
@testable import SugarClockCore

private actor StatusHTTP: LocalHTTP {
    private(set) var hosts: [String] = []
    private(set) var paths: [String] = []
    private(set) var timeouts: [TimeInterval] = []
    private var losses: Set<Int> = []
    private var lossDelay: Duration = .zero
    func drop(_ indices: Set<Int>, after delay: Duration = .zero) {
        losses = indices
        lossDelay = delay
    }

    let replies: [Data]
    let error: URLError.Code?
    let slowAt: Int?
    let greetings: Set<Int>
    let partialAt: Int?

    init(_ replies: [String], error: URLError.Code? = nil, greetings: Set<Int> = [], slowAt: Int? = nil, partialAt: Int? = nil) {
        self.replies = replies.map { Data($0.utf8) }
        self.error = error
        self.partialAt = partialAt
        self.slowAt = slowAt
        self.greetings = greetings
    }

    func send(_ request: URLRequest) async throws -> (Data, Int) {
        let url = try XCTUnwrap(request.url)
        XCTAssertEqual(request.httpMethod, "GET")
        XCTAssertNil(url.query)
        if url.path == "/api/status" && !greetings.contains(paths.count) {
            XCTAssertEqual(request.value(forHTTPHeaderField: "X-SugarClock-Status"), "1")
            XCTAssertEqual(request.value(forHTTPHeaderField: "Cache-Control"), "no-cache")
        } else {
            XCTAssertNil(request.value(forHTTPHeaderField: "X-SugarClock-Status"))
        }
        let index = paths.count
        hosts.append(try XCTUnwrap(url.host))
        paths.append(url.path)
        timeouts.append(request.timeoutInterval)
        if let error { throw URLError(error) }
        if index == slowAt { try? await Task.sleep(nanoseconds: 2_000_000_000) } // Even a late success must be discarded.
        if losses.contains(index) {
            if lossDelay > .zero { try await Task.sleep(for: lossDelay) }
            throw URLError(.networkConnectionLost)
        }
        return (try XCTUnwrap(replies.indices.contains(index) ? replies[index] : nil), index == partialAt ? 206 : 200)
    }
}

@MainActor final class CompanionStatusTests: XCTestCase {
    private let mac = "56:34:12:EF:CD:AB"
    private let other = "00:00:00:00:00:01"
    private var fixture: String {
        get throws {
            let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            return try String(contentsOf: root.appendingPathComponent("protocol/fixtures/companion-status.json"), encoding: .utf8)
        }
    }

    private func client(_ http: StatusHTTP) -> LocalNetworkClockClient {
        LocalNetworkClockClient(host: "192.0.2.1", http: http, expecting: "ABCDEF123456")
    }

    private func expect(_ error: ClockError, _ client: LocalNetworkClockClient) async throws {
        do { _ = try await client.request("status.get"); XCTFail("Expected \(error)") }
        catch let actual as ClockError { XCTAssertEqual(actual, error) }
    }

    private var debug: String { #"{"mac":"\#(mac)"}"# }
    private let hello = #"{"firmware_version":"0.3.6","hardware":"test","device_name":"Desk","glucose":90}"#
    private let config = #"{"brightness":42,"configuration_saved":true}"#

    private let wifiID = LocalClockIdentity.peripheralID(for: "ABCDEF123456")!

    private func savedModel(_ http: StatusHTTP, retryDelay: UInt64 = 2_000_000_000,
                            peripheral: UUID = UUID(), hosts: [String] = []) -> ClockModel {
        let model = ClockModel(enableBluetooth: false, loadSaved: false,
                               preferences: UserDefaults(suiteName: "Reconnect." + UUID().uuidString)!,
                               retryDelay: retryDelay, localNetwork: LocalClockNetwork(http: http, probeHTTP: http, hosts: { hosts }))
        let clock = SavedClock(id: "ABCDEF123456", peripheral: peripheral, nickname: "Desk", host: "192.0.2.1")
        model.clocks = [clock]
        model.selected = clock
        return model
    }

    func testReconnectUsesPostConfigReadingAndRebuildsFieldsOnEverySession() async throws {
        let body = try fixture
        let changed = body.replacingOccurrences(of: "112", with: "133")
        let http = StatusHTTP([debug, hello, debug, config, body,
                               debug, hello, debug, #"{"use_mmol":true}"#, changed],
                              greetings: [1, 6])
        let model = savedModel(http)
        defer { model.suspend() }
        let route = ["/api/debug", "/api/status", "/api/debug", "/api/config", "/api/status"]
        for (key, glucose) in [("brightness", 112), ("use_mmol", 133)] {
            await model.connect(model.clocks[0].peripheral)
            XCTAssertTrue(model.sessionReady)
            XCTAssertEqual(model.status["glucose"] as? Int, glucose)
            XCTAssertEqual(model.status["configuration_saved"] as? Bool, false)
            XCTAssertEqual(model.hello["hardware"] as? String, "test")
            XCTAssertEqual(model.fields.compactMap { $0["key"] as? String }, [key])
            XCTAssertEqual(Array(model.settings.keys), [key])
            model.stopReconnecting()
        }
        let calls = await http.paths
        XCTAssertEqual(calls, route + route)
    }

    // Saved connections retry indefinitely. Bound a broken script so it fails
    // the assertion instead of waiting forever on the coordinator.
    private func openSavedWiFi(_ model: ClockModel) async {
        let deadline = Task {
            try await Task.sleep(for: .seconds(2))
            model.suspend()
        }
        defer { deadline.cancel() }
        await model.connect(wifiID)
        XCTAssertTrue(model.canSend)
    }

    func testSavedWiFiGreetingRecoversWithoutDiscovery() async throws {
        for drop in [false, true] {
            let http = StatusHTTP((drop ? [""] : []) + [debug, hello, debug, config, try fixture],
                                  greetings: [drop ? 2 : 1])
            if drop { await http.drop([0]) }
            let model = savedModel(http, peripheral: wifiID)
            defer { model.suspend() }
            await openSavedWiFi(model)
            XCTAssertEqual(model.settings["brightness"] as? Int, 42)
            XCTAssertEqual(model.localNetwork?.searched, false)
            let paths = await http.paths, timeouts = await http.timeouts
            XCTAssertEqual(paths, (drop ? ["/api/debug"] : []) +
                           ["/api/debug", "/api/status", "/api/debug", "/api/config", "/api/status"])
            XCTAssertEqual(timeouts, [2.5] + (drop ? [1] : []) + [2.5, 2.5, 6, 6])
        }
    }

    func testGreetingRetryRejectsWrongMACAndSharesBudgetAcrossRediscovery() async throws {
        let wrong = debug.replacingOccurrences(of: mac, with: other)
        // Retry hits another clock. Discover the saved MAC at .2, then lose
        // config. The next request must be a new greeting after backoff.
        let http = StatusHTTP(["", wrong, hello, debug, debug, hello, debug, "",
                               debug, hello, debug, config, try fixture], greetings: [2, 5, 9])
        await http.drop([0, 7])
        let model = savedModel(http, retryDelay: 1_000_000, peripheral: wifiID, hosts: ["192.0.2.2"])
        defer { model.suspend() }
        await openSavedWiFi(model)
        XCTAssertEqual(model.selected?.host, "192.0.2.2")
        let paths = await http.paths, hosts = await http.hosts
        XCTAssertEqual(hosts, ["192.0.2.1", "192.0.2.1"] + Array(repeating: "192.0.2.2", count: 11))
        XCTAssertEqual(paths, ["/api/debug", "/api/debug", "/api/status", "/api/debug",
                               "/api/debug", "/api/status", "/api/debug", "/api/config",
                               "/api/debug", "/api/status", "/api/debug", "/api/config", "/api/status"])
    }

    func testOnlyFirstSavedWiFiGreetingRetriesWithoutLANResults() async throws {
        let http = StatusHTTP(["", "", "", debug, hello, debug, config, try fixture], greetings: [4])
        await http.drop([0, 1, 2])
        let model = savedModel(http, retryDelay: 1_000_000, peripheral: wifiID)
        defer { model.suspend() }
        await openSavedWiFi(model)
        XCTAssertEqual(model.localNetwork?.searched, true)
        let timeouts = await http.timeouts
        XCTAssertEqual(timeouts, [2.5, 1, 2.5, 2.5, 2.5, 2.5, 6, 6])
    }

    func testGreetingExcludesUnmatchedPeripheralsAndPendingAdditions() async throws {
        let mismatched = try XCTUnwrap(LocalClockIdentity.peripheralID(for: "010000000000"))
        for peripheral in [UUID(), mismatched, wifiID] {
            let http = StatusHTTP([], error: .networkConnectionLost)
            let model = savedModel(http, peripheral: peripheral)
            let adding = peripheral == wifiID
            if adding { model.clocks = []; model.selected = nil }
            let task = Task {
                if adding {
                    await model.addLocalClock(LocalClockCandidate(host: "192.0.2.1", identity: "ABCDEF123456", firmware: "0.3.6"))
                } else { await model.connect(peripheral) }
            }
            for _ in 0..<500 {
                if model.localNetwork?.searched == true { break }
                try await Task.sleep(for: .milliseconds(1))
            }
            XCTAssertEqual(model.localNetwork?.searched, true)
            model.suspend()
            await task.value
            let paths = await http.paths
            XCTAssertEqual(paths, ["/api/debug"])
        }
    }

    func testGreetingDoesNotRetryLateLossTimeoutOrSubsequentChecks() async throws {
        for lost in 0...2 {
            let http = StatusHTTP([debug, hello, debug], greetings: [1])
            await http.drop([lost], after: lost == 0 ? .milliseconds(550) : .zero)
            let net = LocalClockNetwork(http: http)
            let found = await net.connect(host: "192.0.2.1", expecting: "ABCDEF123456", greetingRetry: OpeningRetry())
            XCTAssertNil(found)
            let paths = await http.paths
            XCTAssertEqual(paths, Array(["/api/debug", "/api/status", "/api/debug"].prefix(lost + 1)))
        }
        let http = StatusHTTP([], error: .timedOut)
        let net = LocalClockNetwork(http: http)
        let found = await net.connect(host: "192.0.2.1", expecting: "ABCDEF123456", greetingRetry: OpeningRetry())
        XCTAssertNil(found)
        let paths = await http.paths
        XCTAssertEqual(paths, ["/api/debug"])
    }

    func testCancelledGreetingCannotRetryDiscoverOrPublish() async throws {
        for slow in [0, 1] {
            let http = StatusHTTP(["", debug], slowAt: slow)
            await http.drop([0])
            let model = savedModel(http, peripheral: wifiID)
            let task = Task { await model.connect(wifiID) }
            for _ in 0..<500 {
                if await http.paths.count > slow { break }
                try await Task.sleep(for: .milliseconds(1))
            }
            model.suspend()
            await task.value
            let paths = await http.paths
            XCTAssertEqual(paths, Array(repeating: "/api/debug", count: slow + 1))
            XCTAssertEqual(model.localNetwork?.searched, false)
            XCTAssertFalse(model.canSend)
            XCTAssertTrue(model.hello.isEmpty)
        }
    }

    func testCoordinatorBackoffDoesNotRenewOpeningRetry() async throws {
        let body = try fixture
        // Two dropped statuses on the first attempt. The next loss after
        // backoff must go straight to another greeting, even on a new client.
        let http = StatusHTTP([debug, hello, debug, config, "", config, "",
                               debug, hello, debug, config, "",
                               debug, hello, debug, config, body,
                               debug, hello, debug, "", config, body],
                              greetings: [1, 8, 13, 18])
        await http.drop([4, 6, 11, 20])
        let model = savedModel(http, retryDelay: 1_000_000)
        defer { model.suspend() }
        let route = ["/api/debug", "/api/status", "/api/debug", "/api/config", "/api/status"]
        await model.connect(model.clocks[0].peripheral)
        XCTAssertTrue(model.canSend)
        let first = await http.paths
        XCTAssertEqual(first, route + ["/api/config", "/api/status"] + route + route)

        // A new connection gets a fresh budget.
        model.stopReconnecting()
        await model.connect(model.clocks[0].peripheral)
        XCTAssertTrue(model.canSend)
        let all = await http.paths
        XCTAssertEqual(all, first + Array(route.prefix(4)) + ["/api/config", "/api/status"])
    }

    func testOpeningLossRestartsWithFreshSettingsAndSchema() async throws {
        let fresh = #"{"use_mmol":true}"#
        for lost in [0, 1] {
            let http = StatusHTTP((lost == 0 ? [""] : [config, ""]) + [fresh, try fixture])
            await http.drop([lost])
            var published = 0
            let read = try await client(http).reconnect(firmware: "0.3.6") { settings in
                published += 1
                XCTAssertNil(settings.values["brightness"])
                XCTAssertEqual(settings.values["use_mmol"] as? Bool, true)
                XCTAssertFalse(settings.durabilityReported)
            }
            XCTAssertEqual(published, 1)
            XCTAssertEqual(read.fields.compactMap { $0["key"] as? String }, ["use_mmol"])
            let pair = ["/api/config", "/api/status"]
            let paths = await http.paths, timeouts = await http.timeouts
            XCTAssertEqual(paths, Array(pair.prefix(lost + 1)) + pair)
            XCTAssertEqual(timeouts, Array(repeating: 6, count: lost + 1) + [1, 1])
        }
    }

    func testOpeningRetryIsSharedAndStillRequiresVerifiedIdentity() async throws {
        let swapped = try fixture.replacingOccurrences(of: mac, with: other)
        let cases: [([String], Set<Int>)] = [
            (["", ""], [0, 1]), (["", config, ""], [0, 2]),
            ([config, "", config, ""], [1, 3]),
            ([config, "", config, swapped], [1]),
            (["", config, hello, debug.replacingOccurrences(of: mac, with: other)], [0]),
            ([config, hello, ""], [2])
        ]
        for (replies, losses) in cases {
            let http = StatusHTTP(replies)
            await http.drop(losses)
            do {
                _ = try await client(http).reconnect(firmware: "0.3.6") { _ in XCTFail("Published unverified settings") }
                XCTFail("Unexpected reconnect")
            } catch let error as ClockError { XCTAssertEqual(error, .disconnected) }
            let count = await http.paths.count
            XCTAssertEqual(count, replies.count)
        }
    }

    func testLateOpeningLossReturnsToCoordinatorWithoutRetry() async throws {
        for lost in [0, 1] {
            let http = StatusHTTP([config, ""])
            await http.drop([lost], after: .milliseconds(550))
            do {
                _ = try await client(http).reconnect(firmware: "0.3.6") { _ in XCTFail("Published after loss") }
                XCTFail("Accepted late loss")
            } catch let error as ClockError { XCTAssertEqual(error, .disconnected) }
            let paths = await http.paths
            XCTAssertEqual(paths, Array(["/api/config", "/api/status"].prefix(lost + 1)))
        }
    }

    func testOpeningRetryExcludesOtherNetworkErrorsAndOrdinaryReads() async throws {
        for (code, expected) in [(URLError.Code.timedOut, ClockError.timeout), (.notConnectedToInternet, .disconnected)] {
            let http = StatusHTTP([], error: code)
            do {
                _ = try await client(http).reconnect(firmware: "0.3.6") { _ in XCTFail("Unexpected settings") }
                XCTFail("Unexpected reconnect")
            } catch let error as ClockError { XCTAssertEqual(error, expected) }
            let paths = await http.paths
            XCTAssertEqual(paths, ["/api/config"])
        }
        let http = StatusHTTP([], error: .networkConnectionLost)
        do { _ = try await client(http).request("settings.get"); XCTFail("Unexpected settings") }
        catch let error as ClockError { XCTAssertEqual(error, .disconnected) }
        let paths = await http.paths
        XCTAssertEqual(paths, ["/api/config"])
    }

    func testCancelledOpeningDoesNotRetryOrPublishALateSuccess() async throws {
        for slow in [0, 1, 2] {
            let http = StatusHTTP(["", config, try fixture], slowAt: slow)
            await http.drop(slow == 1 ? [0, 1] : [0])
            let task = Task {
                _ = try await client(http).reconnect(firmware: "0.3.6") { _ in XCTFail("Published after cancellation") }
            }
            for _ in 0..<500 {
                if await http.paths.count > slow { break }
                try await Task.sleep(nanoseconds: 1_000_000)
            }
            task.cancel()
            do { try await task.value; XCTFail("Ignored cancellation") } catch is CancellationError {}
            let count = await http.paths.count
            XCTAssertEqual(count, slow + 1)
        }
    }

    func testLateReconnectCannotPublishAfterBackgroundOrSelection() async throws {
        for switchClock in [false, true] {
            let body = try fixture
            let second = debug.replacingOccurrences(of: mac, with: other)
            let http = StatusHTTP([debug, hello, debug, config, body,
                                   second, hello, second, #"{"use_mmol":true}"#, second,
                                   body.replacingOccurrences(of: mac, with: other), second],
                                  greetings: [1, 6], slowAt: 4)
            let model = savedModel(http)
            let task = Task { await model.connect(model.clocks[0].peripheral) }
            for _ in 0..<500 {
                if await http.paths.count == 5 { break }
                try await Task.sleep(nanoseconds: 1_000_000)
            }
            let waiting = await http.paths.count
            XCTAssertEqual(waiting, 5)
            XCTAssertNil(model.lastSettingsRefresh)
            XCTAssertFalse(model.sessionReady)
            if switchClock {
                let next = SavedClock(id: "010000000000", peripheral: UUID(), nickname: "Other", host: "192.0.2.2")
                model.clocks.append(next)
                await model.connect(next.peripheral)
                XCTAssertEqual(model.selected?.id, next.id)
                XCTAssertEqual(model.settings["use_mmol"] as? Bool, true)
                XCTAssertTrue(model.sessionReady)
            } else {
                model.suspend()
                XCTAssertNil(model.lastStatusRefresh)
            }
            await task.value
            XCTAssertNil(model.settings["brightness"])
            model.suspend()
        }
    }

    func testReconnectRejectsChangedIdentityVersionAndPartialTransfers() async throws {
        let body = try fixture
        for index in [0, 1] {
            let http = StatusHTTP([config, body], partialAt: index)
            do { _ = try await client(http).reconnect(firmware: "0.3.6") { _ in XCTFail("Published invalid settings") }; XCTFail("Accepted HTTP 206") }
            catch let error as ClockError { XCTAssertEqual(error, .disconnected) }
            let calls = await http.paths.count
            XCTAssertEqual(calls, index + 1)
        }
        for (replies, expected) in [
            ([config, body.replacingOccurrences(of: mac, with: other)], ClockError.disconnected),
            ([config, body.replacingOccurrences(of: "0.3.6", with: "0.3.7")], .disconnected),
            ([config, String(body.prefix(60))], .malformed),
            ([config, #"{"companion":null}"#], .malformed),
            ([String(config.dropLast())], .malformed), (["{}"], .malformed)
        ] {
            let http = StatusHTTP(replies)
            do { _ = try await client(http).reconnect(firmware: "0.3.6") { _ in XCTFail("Published invalid settings") }; XCTFail("Accepted invalid reconnect") }
            catch let error as ClockError { XCTAssertEqual(error, expected) }
            let count = await http.paths.count
            XCTAssertEqual(count, replies.count)
        }
    }

    func testReconnectWithoutCompanionKeepsLegacyChecksAndRejectsTransientSwap() async throws {
        let replies = [config, hello, debug, "{}", debug, #"{"configuration_saved":false}"#, debug,
                       "{}", debug, "{}", debug, debug]
        let http = StatusHTTP(replies)
        var saved: Bool?
        let read = try await client(http).reconnect(firmware: "0.3.6") { saved = $0.saved }
        XCTAssertEqual(saved, true)
        XCTAssertEqual(read.status["configuration_saved"] as? Bool, false)
        let calls = await http.paths
        XCTAssertEqual(calls, ["/api/config", "/api/status", "/api/debug", "/api/wifi/status", "/api/debug",
                               "/api/config", "/api/debug", "/api/ota/status", "/api/debug",
                               "/api/test/glucose/result", "/api/debug", "/api/debug"])
        var old = replies
        old[0] = #"{"brightness":35}"#
        old[1] = #"{"firmware_version":"0.2.18"}"#
        old[5] = old[0]
        let legacy = try await client(StatusHTTP(old)).reconnect(firmware: "0.2.18") {
            XCTAssertFalse($0.durabilityReported)
            XCTAssertFalse($0.saved)
        }
        XCTAssertEqual(legacy.status["configuration_saved"] as? Bool, false)
        for index in [2, 4, 11] {
            var swapped = replies
            swapped[index] = debug.replacingOccurrences(of: mac, with: other)
            do {
                _ = try await client(StatusHTTP(swapped)).reconnect(firmware: "0.3.6") { _ in
                    XCTAssertNotEqual(index, 2, "Published before the first legacy MAC check")
                }
                XCTFail("Accepted a swap")
            }
            catch let error as ClockError { XCTAssertEqual(error, .disconnected) }
        }
    }

    func testSameStatusAsAllElevenLegacyReads() async throws {
        let body = try fixture
        var clock = try JSONSerialization.jsonObject(with: Data(body.utf8)) as! [String: Any]
        let snapshot = clock.removeValue(forKey: "companion") as! [String: Any]
        var wifi = snapshot["wifi"] as! [String: Any]
        wifi.removeValue(forKey: "network_saved")
        wifi["ssid"] = "lab"
        func json(_ object: Any) throws -> String {
            String(decoding: try JSONSerialization.data(withJSONObject: object), as: UTF8.self)
        }
        let debug = try json(["mac": mac])
        var replies = try [json(clock), debug, json(wifi), debug, json(["configuration_saved": false]), debug,
                           json(snapshot["ota"]!), debug, json(snapshot["glucose_result"]!), debug, debug]
        let legacy = StatusHTTP(replies), fast = StatusHTTP([body])
        let old = try await client(legacy).request("status.get")
        let new = try await client(fast).request("status.get")
        XCTAssertEqual(old as NSDictionary, new as NSDictionary)
        let status = new["status"] as! [String: Any]
        XCTAssertEqual(status["data_age_ms"] as? Double, 3000)
        XCTAssertEqual(status["trial"] as? String, "failed_save")
        XCTAssertEqual(status["configuration_saved"] as? Bool, false)
        XCTAssertEqual((status["ota"] as? [String: Any])?["request_pending"] as? Bool, true)
        let fastPaths = await fast.paths, oldPaths = await legacy.paths
        XCTAssertEqual(fastPaths, ["/api/status"])
        XCTAssertEqual(oldPaths, ["/api/status", "/api/debug", "/api/wifi/status", "/api/debug", "/api/config", "/api/debug",
                                  "/api/ota/status", "/api/debug", "/api/test/glucose/result", "/api/debug", "/api/debug"])
        replies[10] = try json(["mac": other])
        try await expect(.disconnected, client(StatusHTTP(replies)))
        replies[10] = debug
        replies[4] = "{}"
        replies[6] = "{}"
        let unknown = try await client(StatusHTTP(replies)).request("status.get")["status"] as! [String: Any]
        XCTAssertEqual(unknown["configuration_saved"] as? Bool, false)
        XCTAssertEqual((unknown["ota"] as? [String: Any])?["request_pending"] as? Bool, true)
    }

    func testFreshEvidenceAndPinnedIdentityOnEveryRead() async throws {
        let body = try fixture
        let changed = body.replacingOccurrences(of: "\"configuration_saved\": false", with: "\"configuration_saved\": true")
        let http = StatusHTTP([body, changed, body.replacingOccurrences(of: mac, with: other), body])
        let c = LocalNetworkClockClient(host: "192.0.2.1", http: http)
        for saved in [false, true] {
            let response = try await c.request("status.get")
            XCTAssertEqual((response["status"] as? [String: Any])?["configuration_saved"] as? Bool, saved)
        }
        try await expect(.disconnected, c)
        _ = try await c.request("status.get")
        let paths = await http.paths
        XCTAssertEqual(paths, Array(repeating: "/api/status", count: 4))
    }

    func testInvalidSnapshotsNeverDowngrade() async throws {
        let body = try fixture
        for bad in [other, ":" + mac, "+6:34:12:EF:CD:AB"] {
            let http = StatusHTTP([body.replacingOccurrences(of: mac, with: bad)])
            try await expect(.disconnected, client(http))
            let calls = await http.paths
            XCTAssertEqual(calls.count, 1)
        }
        for (key, replacement) in [("\"v\": 1", "\"v\": true"), ("configuration_saved", "missing"),
                                   ("request_pending", "missing"), ("request_failed", "missing"),
                                   ("failed_save", "bad"), ("glucose_result", "missing"), ("wifi_rssi", "missing"),
                                   ("\"valid\": true", "\"valid\": 1"), ("data_age_sec", "missing"), ("dns", "missing"),
                                   ("network_saved", "missing"), ("pending_verification", "missing")] {
            let http = StatusHTTP([body.replacingOccurrences(of: key, with: replacement)])
            try await expect(.malformed, client(http))
            let calls = await http.paths
            XCTAssertEqual(calls.count, 1)
        }
        try await expect(.malformed, client(StatusHTTP(["{\"companion\":null}"])))
        for invalid in ["", String(body.prefix(60)), body + "{}"] {
            try await expect(.malformed, client(StatusHTTP([invalid])))
        }
    }

    func testTimeoutDropAndLateResponseAfterCancellation() async throws {
        for (code, expected) in [(URLError.Code.timedOut, ClockError.timeout), (.networkConnectionLost, .disconnected)] {
            let http = StatusHTTP([], error: code)
            try await expect(expected, client(http))
            let calls = await http.paths
            XCTAssertEqual(calls.count, 1)
        }
        let http = StatusHTTP([try fixture], slowAt: 0)
        let task = Task { _ = try await client(http).request("status.get") }
        while await http.paths.isEmpty { await Task.yield() }
        task.cancel()
        do { try await task.value; XCTFail("Published after cancellation") } catch is CancellationError {}
        let calls = await http.paths
        XCTAssertEqual(calls.count, 1)
    }
}
