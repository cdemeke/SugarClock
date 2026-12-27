import XCTest
@testable import SugarClockCore

private actor StatusHTTP: LocalHTTP {
    private(set) var paths: [String] = []
    let replies: [Data]
    let error: URLError.Code?
    let statusCode: Int
    let slow: Bool

    init(_ replies: [String], error: URLError.Code? = nil, statusCode: Int = 200, slow: Bool = false) {
        self.replies = replies.map { Data($0.utf8) }
        self.error = error
        self.statusCode = statusCode
        self.slow = slow
    }

    func send(_ request: URLRequest) async throws -> (Data, Int) {
        let url = try XCTUnwrap(request.url)
        XCTAssertEqual(request.httpMethod, "GET")
        XCTAssertNil(url.query)
        if url.path == "/api/status" {
            XCTAssertEqual(request.value(forHTTPHeaderField: "X-SugarClock-Status"), "1")
            XCTAssertEqual(request.value(forHTTPHeaderField: "Cache-Control"), "no-cache")
        } else {
            XCTAssertNil(request.value(forHTTPHeaderField: "X-SugarClock-Status"))
        }
        let index = paths.count
        paths.append(url.path)
        if let error { throw URLError(error) }
        if slow { try? await Task.sleep(nanoseconds: 2_000_000_000) } // Even a late success must be discarded.
        return (try XCTUnwrap(replies.indices.contains(index) ? replies[index] : nil), statusCode)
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

    func testOnlyExplicitConnectionLossAllowsAnotherAdvisoryRead() async throws {
        let body = try fixture.replacingOccurrences(of: "\"v\": 1", with: "\"v\": 1, \"reading_revision\": \"0123abcd\"")
        for http in [
            StatusHTTP([], error: .timedOut), StatusHTTP([], error: .cancelled),
            StatusHTTP([], error: .notConnectedToInternet), StatusHTTP([body], statusCode: 503),
            StatusHTTP(["{"]), StatusHTTP(["{}"]), StatusHTTP([try fixture]),
            StatusHTTP([body.replacingOccurrences(of: mac, with: other)]),
            StatusHTTP([body.replacingOccurrences(of: "0123abcd", with: "00000002")])
        ] {
            let c = client(http)
            let task = try XCTUnwrap(c.readChangedStatus("0123abcd") { _ in XCTFail("Published invalid status") })
            await task.value
            XCTAssertNil(c.readChangedStatus("0123abcd") { _ in XCTFail("Unexpected retry") })
            let paths = await http.paths
            XCTAssertEqual(paths, ["/api/status"])
        }

        let http = StatusHTTP([], error: .networkConnectionLost)
        let c = client(http)
        for revision in ["0123abcd", "0123abce"] {
            let task = try XCTUnwrap(c.readChangedStatus(revision) { _ in XCTFail("Published after loss") })
            await task.value
        }
        XCTAssertNil(c.readChangedStatus("0123abcf") { _ in XCTFail("Third attempt") })
        let paths = await http.paths
        XCTAssertEqual(paths, ["/api/status", "/api/status"])
    }

    func testTimeoutDropAndLateResponseAfterCancellation() async throws {
        for (code, expected) in [(URLError.Code.timedOut, ClockError.timeout), (.networkConnectionLost, .disconnected)] {
            let http = StatusHTTP([], error: code)
            try await expect(expected, client(http))
            let calls = await http.paths
            XCTAssertEqual(calls.count, 1)
        }
        let http = StatusHTTP([try fixture], slow: true)
        let task = Task { _ = try await client(http).request("status.get") }
        while await http.paths.isEmpty { await Task.yield() }
        task.cancel()
        do { try await task.value; XCTFail("Published after cancellation") } catch is CancellationError {}
        let calls = await http.paths
        XCTAssertEqual(calls.count, 1)
    }
}
