// Compile with swiftc -O -whole-module-optimization ios/SugarClock/Core/*.swift
// and this file. Each case has its own model and simulated HTTP transport.
import Foundation

func start() -> UInt64 { DispatchTime.now().uptimeNanoseconds }
func elapsed(_ t: UInt64) -> Double { Double(start() - t) / 1e6 }
actor Fixture: LocalHTTP {
  let target: String
  let timeout: Int
  let link: Int
  var absentStarts = 0
  init(target: String, timeout: Int, link: Int) {
    self.target = target
    self.timeout = timeout
    self.link = link
  }
  func send(_ request: URLRequest) async throws -> (Data, Int) {
    let url = request.url!
    if url.host == "192.0.2.254" {
      try await Task.sleep(nanoseconds: UInt64(link) * 1_000_000)
      return (Data(#"{"mac":"00:01:02:03:04:05"}"#.utf8), 200)
    }
    if url.host != target {
      absentStarts += 1
      try await Task.sleep(nanoseconds: UInt64(timeout) * 1_000_000)
      throw URLError(.timedOut)
    }
    try await Task.sleep(nanoseconds: UInt64(link) * 1_000_000)
    switch url.path {
    case "/api/status":
      return (Data(#"{"firmware_version":"1.0","glucose":123,"valid":true}"#.utf8), 200)
    case "/api/debug": return (Data(#"{"mac":"56:34:12:EF:CD:AB"}"#.utf8), 200)
    case "/api/config": return (Data(#"{"brightness":44,"configuration_saved":true}"#.utf8), 200)
    default: return (Data("{}".utf8), 200)
    }
  }
}
final class VolatilePrefs: UserDefaults {
  override func set(_ value: Any?, forKey key: String) {}
  override func removeObject(forKey key: String) {}
  override func data(forKey key: String) -> Data? { nil }
}
@main struct OpeningBenchmark {
  @MainActor static func run(_ index: Int, _ mode: String, _ wait: Int, _ link: Int) async throws {
    let http = Fixture(target: "192.0.2.\(index)", timeout: 1500, link: link)
    var hostLists = 0
    let net = LocalClockNetwork(
      http: http, probeHTTP: http,
      hosts: {
        hostLists += 1
        return (1...253).map { "192.0.2.\($0)" }
      })
    let model = ClockModel(
      enableBluetooth: false, loadSaved: false, preferences: VolatilePrefs(),
      localSettingsStore: MemoryLocalSettingsStore(), localNetwork: net)
    let id = "ABCDEF123456"
    let clock = SavedClock(
      id: id, peripheral: LocalClockIdentity.peripheralID(for: id)!, nickname: "Test",
      host: mode == "known" ? http.target : "192.0.2.254")
    model.clocks = [
      clock,
      SavedClock(
        id: "000000000001", peripheral: LocalClockIdentity.peripheralID(for: "000000000001")!,
        nickname: "Other", host: nil),
    ]
    let refresh = mode != "control" && mode != "known"
    let availability = Task { if refresh { await model.refreshAvailability() } }
    if refresh {
      for _ in 0..<5000 {
        if net.searching { break }
        try await Task.sleep(nanoseconds: 500_000)
      }
      precondition(net.searching)
      try await Task.sleep(nanoseconds: 300_000_000)
    }
    if mode == "cancelled" {
      availability.cancel()
      await availability.value
    }
    let started = start()
    let deadline = Task {
      try await Task.sleep(nanoseconds: 65_000_000_000)
      fatalError("Connection timed out")
    }
    defer { deadline.cancel() }
    let opening = Task { await model.connect(clock.peripheral) }
    if mode == "delayed" {
      try await Task.sleep(nanoseconds: UInt64(wait) * 1_000_000)
      availability.cancel()
    }
    await opening.value
    let ms = elapsed(started)
    precondition(
      model.sessionReady && model.hello["device_id"] as? String == id
        && model.clocks.first?.host == http.target && model.settings["brightness"] as? Int == 44
        && model.status["glucose"] as? Int == 123)
    model.suspend()
    await availability.value
    print(mode, "host", index, "cancelAfterMs", wait, "linkMs", link,
          "readyMs", Int(ms), "hostLists", hostLists, "absentStarts", await http.absentStarts)
  }
  @MainActor static func main() async throws {
    try await withThrowingTaskGroup(of: Void.self) { group in
      for (mode, index, wait, link) in [
        ("known", 1, 0, 10), ("control", 224, 0, 10), ("complete", 224, 0, 10),
        ("cancelled", 224, 0, 10), ("delayed", 224, 0, 10), ("delayed", 224, 350, 10),
        ("delayed", 1, 350, 10), ("delayed", 1, 350, 100), ("delayed", 224, 1700, 10),
      ] {
        group.addTask { try await run(index, mode, wait, link) }
      }
      try await group.waitForAll()
    }
  }
}
