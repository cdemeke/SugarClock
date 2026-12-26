import Foundation

/// Keep one native pending connection through typical network pauses. Each
/// attempt remains bounded; foreground recovery is cancellable and backs off.
enum SessionPolicy {
    static let connectionTimeout: UInt64 = 60_000_000_000
    static let discoveryTimeout: UInt64 = 15_000_000_000
    static let newClockMaximumAttempts = 3
    static func retryDelay(afterFailures count: Int, base: UInt64 = 2_000_000_000) -> UInt64 {
        let multiplier = UInt64(1 << min(max(count - 1, 0), 4))
        return min(base, 30_000_000_000 / multiplier) * multiplier
    }
    static func mailboxDelay(emptyReads: Int, maximum: UInt64) -> UInt64 {
        min(maximum, UInt64(20_000_000) << min(max(emptyReads - 1, 0), 4))
    }
}

/// Where the live picture may be read right now.
struct LivePreviewSource: Equatable {
    /// Nil while the session runs over Bluetooth: there is no address to read.
    let host: String?
    let identity: String
    /// False while the session is still connecting. `host` is then only the
    /// saved address, which DHCP may have given to another clock.
    let sessionReady: Bool
}

extension ClockModel {
    /// Nil when polling must stop. While a session connects, the saved address
    /// may be polled early because the poller checks the clock's identity on
    /// every reply. The periodic health check only reads, so polling continues
    /// through it; saves, commands and updates still stop it.
    var livePreviewSource: LivePreviewSource? {
        guard let selected, settingsUpdatePhase == .idle else { return nil }
        if sessionReady {
            guard !busy || checkingConnection else { return nil }
            return LivePreviewSource(host: activeLink?.host, identity: selected.id, sessionReady: true)
        }
        guard reconnecting, let host = selected.host else { return nil }
        return LivePreviewSource(host: host, identity: selected.id, sessionReady: false)
    }
}

/// Adjusts the wait the poller chose after a reply, once per polling run.
struct LivePreviewPacing {
    static let notReady = 250, missed = 1500, quickRetry = 50, longestWait = 30_000
    /// The clock answers "not ready" until its next drawn frame, usually within
    /// one retry. Two quick ones, then the ordinary pace.
    private var quickRetries = 2
    private var misses = 0

    mutating func wait(_ milliseconds: Int, sessionReady: Bool) -> Int {
        guard milliseconds >= Self.missed else {
            misses = 0
            guard milliseconds == Self.notReady, quickRetries > 0 else { return milliseconds }
            quickRetries -= 1
            return Self.quickRetry
        }
        // A saved address that is dead or belongs to another clock stays that
        // way until the session finds the right one, so ask it less and less.
        guard !sessionReady else { return milliseconds }
        misses = min(misses + 1, 6)
        return min(milliseconds << (misses - 1), Self.longestWait)
    }
}

/// Only schema metadata is cached, never settings, status or credentials. A
/// verified hello must match the same device, boot and firmware before reuse.
/// Older firmware without a boot identity simply reloads its schema.
struct SchemaIdentity: Codable, Equatable {
    let device: String
    let boot: UInt32
    let firmware: String
    let hardware: String
    let capabilities: [String]
    let protocolVersion: Int

    init?(_ hello: [String: Any]) {
        guard let device = hello["device_id"] as? String, !device.isEmpty,
              let boot = hello["boot_id"] as? UInt32,
              let firmware = hello["firmware"] as? String, !firmware.isEmpty,
              let hardware = hello["hardware"] as? String,
              let capabilities = hello["capabilities"] as? [String],
              hello["v"] as? Int == 1 else { return nil }
        self.device = device; self.boot = boot; self.firmware = firmware
        self.hardware = hardware; self.capabilities = capabilities.sorted(); protocolVersion = 1
    }
}

struct SchemaCache {
    private static let metadata: Set<String> = ["key", "type", "min", "max", "max_length"]
    private let preferences: UserDefaults
    init(preferences: UserDefaults) { self.preferences = preferences }
    private func key(_ device: String) -> String { "schema.v1." + device }

    func read(_ identity: SchemaIdentity) -> [[String: Any]]? {
        guard let data = preferences.data(forKey: key(identity.device)), data.count <= 65_536,
              let entry = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let header = entry["identity"] as? [String: Any],
              let encoded = try? JSONSerialization.data(withJSONObject: header),
              let saved = try? JSONDecoder().decode(SchemaIdentity.self, from: encoded), saved == identity,
              let fields = entry["fields"] as? [[String: Any]], Self.valid(fields) else { return nil }
        return fields
    }
    func store(_ fields: [[String: Any]], identity: SchemaIdentity) {
        // Unknown schema extensions stay in memory but are not persisted: a
        // future firmware may give them semantics this client cannot validate.
        guard Self.valid(fields),
              let header = try? JSONEncoder().encode(identity),
              let object = try? JSONSerialization.jsonObject(with: header),
              let data = try? JSONSerialization.data(withJSONObject: ["identity": object, "fields": fields]),
              data.count <= 65_536 else { return }
        preferences.set(data, forKey: key(identity.device))
    }
    func remove(_ device: String) { preferences.removeObject(forKey: key(device)) }
    private static func valid(_ fields: [[String: Any]]) -> Bool {
        guard !fields.isEmpty, fields.count <= 176 else { return false }
        var keys = Set<String>()
        return fields.allSatisfy { field in
            guard Set(field.keys).isSubset(of: metadata),
                  let key = field["key"] as? String, !key.isEmpty, key.utf8.count <= 128,
                  keys.insert(key).inserted,
                  let type = field["type"] as? String, ["bool", "int", "text", "secret"].contains(type) else { return false }
            return ["min", "max", "max_length"].allSatisfy { field[$0] == nil || field[$0] is NSNumber }
        }
    }
}

/// Keep scanning until the requested identifier actually arrives, rather than
/// throwing immediately and having coordinator cleanup cancel the scan.
@MainActor enum PeripheralDiscovery {
    static func resolve<T>(lookup:()->T?,start:()->Void,stop:()->Void,available:()->Bool,
                           timeout:TimeInterval=20,poll:UInt64=100_000_000) async throws -> T {
        try Task.checkCancellation()
        if let known=lookup() {return known}
        start();defer {stop()}
        let deadline=Date().addingTimeInterval(timeout)
        while Date()<deadline {
            try Task.checkCancellation()
            guard available() else {throw ClockError.disconnected}
            if let found=lookup() {return found}
            try await Task.sleep(nanoseconds:poll)
        }
        throw ClockError.timeout
    }
}
