import Combine
import Foundation

final class Prefs: UserDefaults, @unchecked Sendable {
  var writes = 0
  override func set(_ value: Any?, forKey key: String) {
    if key == "clocks.v1" { writes += 1 }
    super.set(value, forKey: key)
  }
}
@main struct HostBench {
  @MainActor static func main() throws {
    for (n, k) in [(1, 1), (10, 10), (1000, 1), (1000, 50), (10000, 1), (10000, 50), (10000, 253)] {
      let name = "test-" + UUID().uuidString
      let prefs = Prefs(suiteName: name)!
      defer { prefs.removePersistentDomain(forName: name) }
      let m = ClockModel(
        enableBluetooth: false, loadSaved: false, preferences: prefs,
        localSettingsStore: MemoryLocalSettingsStore())
      let clocks = (1...n).map { i in
        SavedClock(
          id: String(format: "%012X", i), peripheral: UUID(), nickname: "SugarClock",
          host: i <= n - k ? nil : "192.0.2.\(n-i+1)")
      }
      let found = clocks.suffix(k).map {
        LocalClockCandidate(
          host: $0.host!, identity: $0.id, firmware: "0.3.7", deviceName: "SugarClock")
      }
      var events = 0
      let s = m.$clocks.dropFirst().sink { _ in events += 1 }
      for scenario in ["unnamed", "moved", "absent", "renamed", "namedSugarClock"] {
        let results = found.map { c in
          LocalClockCandidate(
            host: scenario == "moved"
              ? c.host.replacingOccurrences(of: "192.0.2", with: "198.51.100") : c.host,
            identity: scenario == "absent" ? String("AA" + c.identity.suffix(10)) : c.identity,
            firmware: c.firmware,
            deviceName: scenario == "renamed"
              ? "Room" : (scenario == "namedSugarClock" ? "SugarClock" : nil))
        }
        var samples = [Double]()
        for _ in 0..<7 {
          m.clocks = clocks
          events = 0
          prefs.writes = 0
          let start = DispatchTime.now().uptimeNanoseconds
          m.rememberLocalHosts(results)
          let ms = Double(DispatchTime.now().uptimeNanoseconds - start) / 1e6
          samples.append(ms)
          precondition(m.clocks.count == n)
          if scenario == "moved" { precondition(m.clocks.last?.host == "198.51.100.1") }
        }
        print(
          n, k, scenario, "med ms", samples.sorted()[3], "updates", events, "writes", prefs.writes)
      }
      s.cancel()
    }
  }
}
