import Combine
// Synthetic transports only. Compile with SugarClock Core in release mode.
import Foundation

struct Failed: LocalHTTP {
  var delay: UInt64 = 0
  func send(_ request: URLRequest) async throws -> (Data, Int) {
    if delay != 0 { try await Task.sleep(nanoseconds: delay) }
    throw URLError(.networkConnectionLost)
  }
}
func start() -> UInt64 { DispatchTime.now().uptimeNanoseconds }
func elapsed(_ t: UInt64) -> Double { Double(start() - t) / 1e6 }
func stat(_ x: [Double]) -> String {
  let y = x.sorted()
  return String(format: "p50 %.3f p95 %.3f ms", y[y.count / 2], y[y.count * 95 / 100])
}
struct Availability {
  @MainActor static func run() async throws {
    for n in [1, 10, 100, 1000, 3000, 10000] {
      let clocks = (0..<n).map {
        SavedClock(id: String(format: "%012X", $0), peripheral: UUID(), nickname: "Clock \($0)")
      }
      let data = try JSONEncoder().encode(clocks)
      var startup: [Double] = []
      for _ in 0..<10 {
        let t = start()
        let decoded = try JSONDecoder().decode([SavedClock].self, from: data)
        startup.append(elapsed(t))
        precondition(decoded.count == n)
      }
      let network = LocalClockNetwork(http: Failed(), probeHTTP: Failed(), hosts: { [] })
      let m = ClockModel(
        enableBluetooth: false, loadSaved: false, localSettingsStore: MemoryLocalSettingsStore(),
        localNetwork: network)
      m.clocks = clocks
      var events = 0
      let s = m.$availability.dropFirst().sink { _ in events += 1 }
      let t = start()
      await m.refreshAvailability()
      let first = elapsed(t)
      let updates = events
      var warm: [Double] = []
      for _ in 0..<5 {
        let t = start()
        await m.refreshAvailability()
        warm.append(elapsed(t))
      }
      print(
        "n", n, "decode", stat(startup), "initial", first, "events", updates, "repeat", stat(warm),
        "totalEvents", events, "count", m.availability.count)
      precondition(m.availability.count == n)
      s.cancel()
    }
    for delay in [0, 20, 150] {
      let http = Failed(delay: UInt64(delay) * 1_000_000)
      let network = LocalClockNetwork(
        http: http, probeHTTP: http, hosts: { (1...253).map { "192.0.2.\($0)" } })
      let m = ClockModel(
        enableBluetooth: false, loadSaved: false, localSettingsStore: MemoryLocalSettingsStore(),
        localNetwork: network)
      m.clocks = [
        SavedClock(id: "123456ABCDEF", peripheral: UUID(), nickname: "Clock", host: "192.0.2.1")
      ]
      let t = start()
      await m.refreshAvailability()
      print(
        "dropped connection delay ms", delay, "sweep 253 hosts", elapsed(t), "ms", m.availability)
    }
  }
}

actor Fixture: LocalHTTP {
  let target: String
  let timeout: Int
  let link: Int
  let start = DispatchTime.now().uptimeNanoseconds
  var first: Double?
  var counts = [String: Int]()
  init(target: String, timeout: Int, link: Int) {
    self.target = target
    self.timeout = timeout
    self.link = link
  }
  func send(_ request: URLRequest) async throws -> (Data, Int) {
    let url = request.url!
    if url.host == "192.0.2.254" {
      counts["staleWrongDevice", default: 0] += 1
      try await Task.sleep(nanoseconds: UInt64(link) * 1_000_000)
      return (Data(#"{"mac":"00:01:02:03:04:05"}"#.utf8), 200)
    }
    if url.host != target {
      counts["absentHostStarted", default: 0] += 1
      try await Task.sleep(nanoseconds: UInt64(timeout) * 1_000_000)
      throw URLError(.timedOut)
    }
    try await Task.sleep(nanoseconds: UInt64(link) * 1_000_000)
    counts[url.path, default: 0] += 1
    if url.path == "/api/debug", first == nil {
      first = Double(DispatchTime.now().uptimeNanoseconds - start) / 1e6
    }
    switch url.path {
    case "/api/status":
      return (Data(#"{"firmware_version":"1.0","glucose":123,"valid":true}"#.utf8), 200)
    case "/api/debug": return (Data(#"{"mac":"56:34:12:EF:CD:AB"}"#.utf8), 200)
    case "/api/config": return (Data(#"{"brightness":44,"configuration_saved":true}"#.utf8), 200)
    default: return (Data("{}".utf8), 200)
    }
  }
}
@main struct ClockBenchmarks {
  @MainActor static func main() async throws {
    try await Availability.run()
    for (index, timeout, delay, saved) in [
      (1, 1500, 10, true), (1, 1500, 10, false), (224, 150, 10, false), (1, 1500, 100, false),
    ] {
      let target = "192.0.2.\(index)"
      let prefsName = "bench-" + UUID().uuidString
      let prefs = UserDefaults(suiteName: prefsName)!
      let clock = SavedClock(
        id: "ABCDEF123456", peripheral: LocalClockIdentity.peripheralID(for: "ABCDEF123456")!,
        nickname: "Test", host: saved ? target : "192.0.2.254")
      let http = Fixture(target: target, timeout: timeout, link: delay)
      let net = LocalClockNetwork(
        http: http, probeHTTP: http, hosts: { (1...253).map { "192.0.2.\($0)" } })
      let model = ClockModel(
        enableBluetooth: false, loadSaved: false, preferences: prefs,
        localSettingsStore: MemoryLocalSettingsStore(), localNetwork: net)
      model.clocks = [clock]
      let t = DispatchTime.now().uptimeNanoseconds
      await model.connect(clock.peripheral)
      let elapsed = Double(DispatchTime.now().uptimeNanoseconds - t) / 1e6
      print(
        "savedhost", saved, "index", index, "timeout", timeout, "link", delay, "first ID (ms)",
        await http.first ?? -1, "session ready (ms)", elapsed, "status", model.sessionReady,
        await http.counts)
      precondition(
        model.sessionReady && model.settings["brightness"] as? Int == 44
          && model.status["glucose"] as? Int == 123)
      model.suspend()
      prefs.removePersistentDomain(forName: prefsName)
    }
  }
}
