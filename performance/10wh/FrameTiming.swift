
@main @MainActor enum FrameTiming {
    static func main() async {
        await withTaskGroup(of: Void.self) { group in
            for name in ["alt", "out", "healthy"] {
                group.addTask { await countRequests(name) }
            }
            for latency in [10, 30, 50, 300] {
                for loss in [true, false] {
                    group.addTask { await measure(latency, loss) }
                }
            }
        }
    }

    static func countRequests(_ name: String) async {
        let host = "rate-\(name).invalid"
        let poller = LiveDisplayPoller()
        defer { poller.stop() }
        let clock = FakeClock(mac: "48:9D:31:F8:20:DC", pixel: 1, delay: 0.03)
        ClockFixture.place(clock, at: host)
        poller.start(host: host, expectedIdentity: clock.identity)
        try? await Task.sleep(for: .seconds(30))
        precondition(poller.rgb.first == 1 || name == "out")
        print("30 seconds \(name) requests=\(ClockFixture.count(host))")
    }

    static func measure(_ ms: Int, _ loss: Bool) async {
        let host = "frame-\(ms)-\(loss).invalid"
        let poller = LiveDisplayPoller()
        defer { poller.stop() }
        var clock = FakeClock(mac: "48:9D:31:F8:20:DC", pixel: 1, delay: Double(ms) / 1000)
        ClockFixture.place(clock, at: host)
        poller.start(host: host, expectedIdentity: clock.identity)
        let limit = ContinuousClock.now + .seconds(8)
        while !poller.live && .now < limit { try? await Task.sleep(for: .milliseconds(1)) }
        precondition(poller.live && poller.rgb.first == 1)
        clock.pixel = 2
        clock.tag = "next"
        clock.drops = loss
        ClockFixture.place(clock, at: host)
        if loss {
            clock.drops = false
            ClockFixture.replace(at: host, with: clock)
        }
        // Exclude the regular wait for the next scheduled read.
        while ClockFixture.count(host) < 2 && .now < limit { try? await Task.sleep(for: .milliseconds(1)) }
        let start = ContinuousClock.now
        while poller.rgb.first != 2 && .now < limit { try? await Task.sleep(for: .milliseconds(1)) }
        precondition(poller.live && poller.rgb.first == 2)
        let elapsed = start.duration(to: .now) / .milliseconds(1)
        print(ms, "lost=\(loss) elapsed=\(Int(elapsed)) calls=\(ClockFixture.count(host))")
    }
}
