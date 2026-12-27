import Foundation

// The first two reads may finish after the app has already returned.
private actor SavedLAN: LocalHTTP {
    let latency: Int
    let drain: Int
    var count = 0
    var mode = "offline"

    init(_ latency: Int, _ drain: Int) {
        self.latency = latency
        self.drain = drain
    }

    func set(_ value: String) { mode = value }

    func send(_ request: URLRequest) async throws -> (Data, Int) {
        count += 1
        let state = mode
        if drain > 0 && count <= 2 {
            let ms = drain
            await Task.detached { try? await Task.sleep(for: .milliseconds(ms)) }.value
        } else {
            try await Task.sleep(for: .milliseconds(latency))
        }
        let desk = request.url?.host == "10.1.1.4"
        if desk && state == "offline" { throw URLError(.notConnectedToInternet) }
        let mac = desk && state == "online" ? "56:34:12:EF:CD:AB" : "AA:BB:CC:DD:EE:FF"
        let data = request.url?.path == "/api/status"
            ? ["hardware": "ulanzi-tc001", "firmware_version": "0.3.6"] : ["mac": mac]
        return (try JSONSerialization.data(withJSONObject: data), 200)
    }
}

@main struct ResumeBench {
    @MainActor static func run(_ latency: Int, _ away: Int, _ mode: String, _ drain: Int) async throws {
        let lan = SavedLAN(latency, drain)
        if mode == "swapped" { await lan.set("online") }
        let net = LocalClockNetwork(http: lan, probeHTTP: lan, hosts: { [] })
        let suite = "Replay." + UUID().uuidString
        let prefs = UserDefaults(suiteName: suite)!
        defer { prefs.removePersistentDomain(forName: suite) }
        let model = ClockModel(enableBluetooth: false, loadSaved: false, preferences: prefs, localNetwork: net)
        let desk = SavedClock(id: "ABCDEF123456", peripheral: UUID(), nickname: "Desk", host: "10.1.1.4")
        let sibling = SavedClock(id: "FFEEDDCCBBAA", peripheral: UUID(), nickname: "Office", host: "10.1.1.7")
        model.clocks = [desk, sibling]
        model.resume()
        let loop = Task { await poll(model) }
        defer { loop.cancel(); model.suspend() }
        let deadline = ContinuousClock.now + .seconds(6)
        while true {
            if drain > 0 {
                if await lan.count >= 2 { break }
            } else if model.clocks.allSatisfy({
                model.availability[$0.id] != nil && model.availability[$0.id] != .checking
            }) { break }
            precondition(ContinuousClock.now < deadline, "Initial pass never ran")
            try await Task.sleep(for: .milliseconds(1))
        }
        if drain == 0 { try await Task.sleep(for: .milliseconds(100)) }
        let initial = model.listStatus(for: desk)!.text
        model.suspend()
        await lan.set(mode)
        try await Task.sleep(for: .milliseconds(away))
        let before = await lan.count
        let start = ContinuousClock.now
        model.resume()
        let expected = mode == "swapped" ? "Not connected" : "Connected"
        while true {
            if await lan.count > before, model.listStatus(for: desk)!.text == expected { break }
            precondition(ContinuousClock.now - start < .seconds(32), "Label did not update")
            try await Task.sleep(for: .milliseconds(5))
        }
        let elapsed = (ContinuousClock.now - start).components
        let ms = elapsed.seconds * 1_000 + elapsed.attoseconds / 1_000_000_000_000_000
        try await Task.sleep(for: .milliseconds(300))
        print("latency", latency, "away", away, "mode", mode, "initialRead", drain,
              "from", initial, "to", expected, "afterMs", ms, "requests", await lan.count)
    }

    static func main() async throws {
        try await withThrowingTaskGroup(of: Void.self) { group in
            for latency in [20, 100, 300] {
                for mode in ["online", "swapped"] {
                    group.addTask { try await run(latency, 2000, mode, 0) }
                }
            }
            for away in [100, 7000, 14400, 16000] {
                group.addTask { try await run(20, away, "online", 0) }
            }
            for drain in [300, 2100] {
                group.addTask { try await run(20, 2000, "online", drain) }
            }
            try await group.waitForAll()
        }
    }
}
