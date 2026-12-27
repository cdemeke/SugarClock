import Foundation

/// Keep the saved address realistic while confining every HTTP exchange to the fixture.
private struct LoopbackClock: LocalHTTP {
    let port: Int
    let client = URLSessionLocalHTTP()

    func send(_ request: URLRequest) async throws -> (Data, Int) {
        precondition(request.httpMethod == "GET" && request.url?.host == "192.0.2.1")
        var local = request
        local.url = URL(string: "http://127.0.0.1:\(port)\(request.url!.path)")!
        return try await client.send(local)
    }
}

@main struct OpenBench {
    @MainActor static func main() async {
        let http = LoopbackClock(port: Int(CommandLine.arguments[1])!)
        let network = LocalClockNetwork(http: http, probeHTTP: http, hosts: { [] })
        let suite = "OpenBench." + UUID().uuidString
        let prefs = UserDefaults(suiteName: suite)!
        defer { prefs.removePersistentDomain(forName: suite) }
        let model = ClockModel(enableBluetooth: false, loadSaved: false,
                               preferences: prefs, localNetwork: network)
        let id = CommandLine.arguments.contains("--hello")
            ? LocalClockIdentity.peripheralID(for: "ABCDEF123456")! : UUID()
        model.clocks = [SavedClock(id: "ABCDEF123456", peripheral: id, nickname: "Desk", host: "192.0.2.1")]
        let start = DispatchTime.now().uptimeNanoseconds
        await model.connect(id)
        let elapsed = DispatchTime.now().uptimeNanoseconds - start
        precondition(model.canSend && model.settings["brightness"] as? Int == 77 &&
                     model.selected?.id == "ABCDEF123456")
        print(Double(elapsed) / 1e6)
        model.suspend()
    }
}
