// Run with check_reading.sh. No network, Bluetooth, or device required.
import Foundation

@MainActor final class ReadingClock: LocalHTTP {
    let id = "ABCDEF123456"
    let host = "192.0.2.1"
    var capable = true, unchanged = false, foreign = false
    var revision = "00000001", glucose = 112, delay = 0
    var frames = 0, drop = false
    var losses = 0, lossDelay = 0
    var readFrames: [Int] = []
    var reads: Int { readFrames.count }
    let fixture = try! String(contentsOfFile: "../protocol/fixtures/companion-status.json", encoding: .utf8)

    func data(for request: URLRequest) async throws -> (Data, URLResponse) {
        frames += 1
        var headers = ["X-Device-Id": id, "ETag": String(frames)]
        if request.value(forHTTPHeaderField: "X-R") == "1" {
            precondition(capable)
            headers["X-R"] = revision
        }
        var data = Data(repeating: UInt8(glucose), count: 768)
        data[1] = UInt8(truncatingIfNeeded: frames)
        return (unchanged ? Data() : data, HTTPURLResponse(url: request.url!, statusCode: unchanged ? 304 : 200,
                                                          httpVersion: nil, headerFields: headers)!)
    }

    func send(_ request: URLRequest) async throws -> (Data, Int) {
        let body: String
        switch request.url!.path {
        case "/api/status":
            readFrames.append(frames)
            if drop { throw URLError(.timedOut) }
            if reads <= losses {
                // A cancelled transport can still report connection loss.
                if lossDelay > 0 { try? await Task.sleep(for: .milliseconds(lossDelay)) }
                throw URLError(.networkConnectionLost)
            }
            body = fixture.replacingOccurrences(of: "112", with: String(glucose))
                .replacingOccurrences(of: "56:34:12:EF:CD:AB", with: foreign ? "00:00:00:00:00:01" : "56:34:12:EF:CD:AB")
                .replacingOccurrences(of: "\"v\": 1", with: capable ? "\"v\": 1, \"reading_revision\": \"\(revision)\"" : "\"v\": 1")
            if delay > 0 { try? await Task.sleep(for: .milliseconds(delay)) }
        case "/api/debug": body = #"{"mac":"56:34:12:EF:CD:AB"}"#
        case "/api/config": body = #"{"brightness":77,"configuration_saved":true}"#
        default: body = "{}"
        }
        return (Data(body.utf8), 200)
    }
}

@main @MainActor enum ReadingReplay {
    static func run(_ scenario: String) async {
        let poller = LiveDisplayPoller(), clock = poller.session
        clock.capable = scenario != "legacy"
        let network = LocalClockNetwork(http: clock, probeHTTP: clock, hosts: { [] })
        let model = ClockModel(enableBluetooth: false, loadSaved: false,
                               preferences: UserDefaults(suiteName: "ReadingReplay." + UUID().uuidString)!,
                               localSettingsStore: MemoryLocalSettingsStore(), localNetwork: network)
        let saved = SavedClock(id: clock.id, peripheral: LocalClockIdentity.peripheralID(for: clock.id)!,
                               nickname: "Office", host: clock.host)
        model.clocks = [saved]
        model.selected = saved
        await model.connect(saved.peripheral)
        precondition(model.sessionReady && model.status["glucose"] as? Int == 112)
        clock.readFrames = []
        let start = ContinuousClock.now
        model.resume()
        poller.dashboard = model
        poller.start(host: clock.host, expectedIdentity: clock.id)
        try! await Task.sleep(for: .milliseconds(400))
        let sent = ContinuousClock.now
        clock.glucose = 133
        clock.revision = "0123abcd"
        clock.unchanged = scenario == "304"
        clock.foreign = scenario == "foreign"
        clock.drop = scenario == "drop"
        if scenario.hasPrefix("loss") { clock.losses = 1 }
        if scenario == "loss" { clock.delay = 50 }
        if scenario == "lossLate" { clock.lossDelay = 1_100 }
        if scenario == "lossControl" { clock.lossDelay = 500 }
        let interruptRetry = ["lossStale", "lossHeartbeat"].contains(scenario)
        if interruptRetry { clock.delay = 850 }
        if scenario == "lossConstant" { clock.losses = .max }
        if ["stop", "control", "background"].contains(scenario) { clock.delay = 1_000 }
        if scenario == "superseded" { clock.delay = 850 }
        if scenario == "slow" { clock.delay = 3_200 }
        let benchmark = ["legacy", "changed"].contains(scenario)
        var picture: Duration?, tile: Duration?
        var interrupted = false
        let duration = benchmark ? 21 : (scenario == "lossConstant" ? 12 : 5)
        while start.duration(to: .now) < .seconds(duration) {
            let elapsed = sent.duration(to: .now)
            if picture == nil && poller.rgb[0] == 133 { picture = elapsed }
            if tile == nil && model.status["glucose"] as? Int == 133 { tile = elapsed }
            if clock.reads == (interruptRetry ? 2 : 1) && !interrupted {
                interrupted = true
                switch scenario {
                case "superseded", "lossStale": clock.revision = "0123abce"
                case "stop": poller.stop()
                case "background", "lossBackground": model.suspend()
                case "control", "lossControl": _ = await model.stepDisplay("next")
                case "lossHeartbeat":
                    let retry = model.dashboardSession(host: clock.host, identity: clock.id)?.readingTask
                    clock.delay = 0
                    clock.glucose = 144
                    clock.revision = "0123abce"
                    await model.checkConnection()
                    precondition(retry?.isCancelled == true)
                case "lossConstant":
                    // Unchanged hints cannot spend the retry. Delaying it by 2 s
                    // must not move the start of the next 10 s window.
                    clock.revision = "00000001"
                    try! await Task.sleep(for: .seconds(2))
                    precondition(clock.reads == 1)
                    clock.revision = "0123abcd"
                default: break
                }
            }
            try! await Task.sleep(for: .milliseconds(5))
        }
        precondition((model.sessionReady || ["background", "lossBackground"].contains(scenario)) && !model.busy)
        poller.stop()
        model.suspend()
        print(scenario, "picture", picture as Any, "tile", tile as Any, "frames", clock.frames, "status", clock.reads)
        let expectedReads = ["changed": 2, "loss": 2, "lossStale": 2, "lossHeartbeat": 3, "lossConstant": 4]
        precondition(clock.reads == expectedReads[scenario, default: 1])
        if scenario.hasPrefix("loss") {
            let advisory = clock.readFrames.dropLast(scenario == "lossHeartbeat" ? 1 : 0)
            precondition(Set(advisory).count == advisory.count, "Each attempt needs a new frame")
        }
        switch scenario {
        case "legacy": precondition(tile! > .seconds(19))
        case "lossHeartbeat": precondition(tile == nil && model.status["glucose"] as? Int == 144)
        case "lossStale", "lossConstant", "lossLate", "lossControl", "lossBackground": precondition(tile == nil)
        case "superseded", "foreign", "stop", "background", "control", "drop", "slow": precondition(tile == nil)
        case "304": precondition(picture == nil && tile! < .seconds(1))
        default: precondition(picture! < .seconds(1) && tile! < .seconds(1))
        }
    }

    static func main() async {
        await withTaskGroup(of: Void.self) { group in
            for scenario in ["legacy", "changed", "304", "superseded", "foreign", "stop", "background", "control", "drop", "slow",
                             "loss", "lossStale", "lossConstant", "lossLate", "lossControl", "lossBackground", "lossHeartbeat"] {
                group.addTask { await run(scenario) }
            }
        }
    }
}
