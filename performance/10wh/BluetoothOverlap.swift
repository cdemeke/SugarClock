// Compiled together with the selected revision's simulated radio.
@main struct BluetoothOverlap {
    @MainActor static func measure(_ delay: Int, lead: Int) async throws {
        let radio = SessionTransport(), id = UUID()
        radio.delayMs = delay
        radio.storedSettings["padding"] = String(repeating: "x", count: 1850)
        let data = try Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))
        radio.payload = try JSONSerialization.jsonObject(with: data) as! [String: Any]
        let name = "BluetoothOverlap." + id.uuidString
        let defaults = UserDefaults(suiteName: name)!
        defer { defaults.removePersistentDomain(forName: name) }
        let model = ClockModel(enableBluetooth: false, loadSaved: false, transport: radio, preferences: defaults)
        model.clocks = [SavedClock(id: "clock-a", peripheral: id, nickname: "Desk")]
        model.selected = model.clocks[0]
        await model.connect(id)
        precondition(model.status["data_age_ms"] as? Int == 95000)
        model.resume()
        let tick = ContinuousClock.now + .seconds(20)
        radio.operations.removeAll()
        try await Task.sleep(for: .seconds(18))
        while ContinuousClock.now < tick - .milliseconds(lead) {
            try await Task.sleep(for: .milliseconds(2))
        }
        radio.payload["data_age_ms"] = 3000
        let start = ContinuousClock.now
        func elapsed() -> Int { Int(start.duration(to: .now) / .milliseconds(1)) }
        let saved = await model.save(["brightness":66])
        let duration = elapsed()
        precondition(saved)
        while model.status["data_age_ms"] as? Int != 3000 && elapsed() < 35000 {
            try await Task.sleep(for: .milliseconds(2))
        }
        precondition(model.status["data_age_ms"] as? Int == 3000)
        print("AGE", delay, "lead", lead, "save", duration, "status", elapsed(), radio.operations)
        model.suspend()
    }

    static func main() async throws {
        try await withThrowingTaskGroup(of: Void.self) { group in
            for delay in [10, 30, 50, 100] {
                for lead in [80, 600] {
                    group.addTask { try await measure(delay, lead: lead) }
                }
            }
            try await group.waitForAll()
        }
    }
}
