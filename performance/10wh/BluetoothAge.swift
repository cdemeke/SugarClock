// Compiled together with the selected revision's simulated radio.
@main struct BluetoothAge {
    @MainActor static func measure(_ delay: Int, active: Int, away: Int) async throws {
        let radio = SessionTransport(), id = UUID()
        radio.delayMs = delay
        let data = try Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))
        radio.payload = try JSONSerialization.jsonObject(with: data) as! [String: Any]
        let name = "BluetoothAge." + id.uuidString
        let defaults = UserDefaults(suiteName: name)!
        defer { defaults.removePersistentDomain(forName: name) }
        let model = ClockModel(enableBluetooth: false, loadSaved: false, transport: radio, preferences: defaults)
        model.clocks = [SavedClock(id: "clock-a", peripheral: id, nickname: "Desk")]
        model.selected = model.clocks[0]
        await model.connect(id)
        precondition(model.status["data_age_ms"] as? Int == 95000)
        try await Task.sleep(for: .seconds(active))
        model.suspend()
        radio.operations.removeAll()
        radio.payload["data_age_ms"] = 3000
        try await Task.sleep(for: .seconds(away))
        let start = DispatchTime.now().uptimeNanoseconds
        func elapsed() -> Int { Int((DispatchTime.now().uptimeNanoseconds - start) / 1_000_000) }
        model.resume()
        while !model.canSend && elapsed() < 10000 { try await Task.sleep(for: .milliseconds(2)) }
        let ready = elapsed()
        precondition(model.canSend)
        while model.status["data_age_ms"] as? Int != 3000 && elapsed() < 35000 {
            try await Task.sleep(for: .milliseconds(2))
        }
        precondition(model.status["data_age_ms"] as? Int == 3000)
        print("AGE", delay, active, away, "ready", ready, "status", elapsed(), radio.operations)
        model.suspend()
    }

    static func main() async throws {
        try await withThrowingTaskGroup(of: Void.self) { group in
            for delay in [10, 30, 100] {
                for (active, away) in [(14, 8), (1, 2), (0, 21)] {
                    group.addTask { try await measure(delay, active: active, away: away) }
                }
            }
            try await group.waitForAll()
        }
    }
}
