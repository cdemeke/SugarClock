import Foundation
import CoreFoundation
#if canImport(Darwin)
import Darwin
#endif

/// Requests the clock understands, independent of the link carrying them.
/// Bluetooth frames them over GATT; the local network maps them onto the
/// clock's existing web API. ClockModel never needs to know which is in use.
@MainActor public protocol ClockRequesting: AnyObject {
    var requestTimeout: TimeInterval { get set }
    func request(_ operation: String, fields: [String: Any]) async throws -> [String: Any]
    func schema(progress: SchemaProgress?) async throws -> [[String: Any]]
    func save(_ patch: [String: Any]) async throws
}
public extension ClockRequesting {
    func request(_ operation: String) async throws -> [String: Any] { try await request(operation, fields: [:]) }
}
extension ClockClient: ClockRequesting {}

public protocol LocalHTTP: Sendable {
    func send(_ request: URLRequest) async throws -> (Data, Int)
}

public struct URLSessionLocalHTTP: LocalHTTP {
    private let session: URLSession
    public init(requestTimeout: TimeInterval = 6) {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = requestTimeout
        configuration.timeoutIntervalForResource = requestTimeout * 2
        configuration.waitsForConnectivity = false
        configuration.httpMaximumConnectionsPerHost = 2
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        configuration.urlCache = nil
        session = URLSession(configuration: configuration)
    }
    public func send(_ request: URLRequest) async throws -> (Data, Int) {
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw ClockError.malformed }
        return (data, http.statusCode)
    }
}

/// The clock's eFuse identity, derived the same way the firmware's Bluetooth
/// hello derives it, so one saved clock can be reached over either link.
public enum LocalClockIdentity {
    private static let localOnlyPrefix = CompanionSpec.ProtocolConstants.localOnlyUUIDPrefix

    /// `ESP.getEfuseMac()` holds the MAC little-endian; `%012llX` therefore
    /// prints its bytes in reverse order of the colon-separated station MAC.
    public static func identity(fromMAC mac: String) -> String? {
        let parts = mac.split(separator: ":", omittingEmptySubsequences: false)
        guard parts.count == 6, parts.allSatisfy({ $0.utf8.count == 2 && $0.allSatisfy(\.isHexDigit) }) else { return nil }
        return parts.reversed().joined().uppercased()
    }
    public static func name(for identity: String) -> String { "SugarClock-" + identity.prefix(6) }
    /// Trims whitespace and clips on a character boundary so UTF-8 length fits firmware NVS storage.
    public static func normalizedDeviceName(_ raw: String?, maxBytes: Int = 47) -> String? {
        guard let raw else { return nil }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, maxBytes > 0 else { return nil }
        if trimmed.utf8.count <= maxBytes { return trimmed }
        var clipped = ""
        var bytes = 0
        for ch in trimmed {
            let count = String(ch).utf8.count
            if bytes + count > maxBytes { break }
            clipped.append(ch)
            bytes += count
        }
        let result = clipped.trimmingCharacters(in: .whitespacesAndNewlines)
        return result.isEmpty ? nil : result
    }
    /// Clocks added over Wi-Fi have no Core Bluetooth identifier. A stable
    /// synthetic one keeps navigation and saved-clock storage unchanged.
    public static func peripheralID(for identity: String) -> UUID? {
        guard identity.count == 12, identity.allSatisfy(\.isHexDigit) else { return nil }
        return UUID(uuidString: localOnlyPrefix + identity.uppercased())
    }
    public static func isLocalOnly(_ id: UUID) -> Bool { id.uuidString.hasPrefix(localOnlyPrefix) }
    /// Accepts what people type: "192.168.1.81", "http://clock.local/", "10.0.0.5:8080".
    public static func normalizedHost(_ text: String) -> String? {
        var host = text.trimmingCharacters(in: .whitespacesAndNewlines)
        for scheme in ["http://", "https://"] where host.lowercased().hasPrefix(scheme) { host.removeFirst(scheme.count) }
        while host.hasSuffix("/") { host.removeLast() }
        let allowed = CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-:")
        guard !host.isEmpty, host.count <= 253, host.unicodeScalars.allSatisfy(allowed.contains) else { return nil }
        return host
    }
}

public struct LocalClockCandidate: Identifiable, Equatable, Sendable {
    public let host: String
    public let identity: String
    public let firmware: String
    public let deviceName: String?
    public init(host: String, identity: String, firmware: String, deviceName: String? = nil) {
        self.host = host
        self.identity = identity
        self.firmware = firmware
        self.deviceName = LocalClockIdentity.normalizedDeviceName(deviceName)
    }
    public var id: String { identity }
    public var name: String { LocalClockIdentity.name(for: identity) }
    public var displayName: String { deviceName ?? name }
    public var peripheralID: UUID? { LocalClockIdentity.peripheralID(for: identity) }
    public func displayRow(savedNickname: String? = nil) -> (title: String, subtitle: String) {
        let localName = LocalClockIdentity.normalizedDeviceName(savedNickname)
        let title = deviceName ?? localName ?? name
        let detail = savedNickname != nil ? "Already in My Clocks" : "Firmware \(firmware)"
        let subtitle = title != name ? "\(name) · \(host) · \(detail)" : "\(host) · \(detail)"
        return (title, subtitle)
    }
}

/// Settings metadata for clocks reached over the local network. Mainline
/// firmware has no schema endpoint, so this mirrors the firmware's own field
/// table (config_patch.cpp) and is filtered to keys the clock actually returns.
public enum LocalClockSchema {
    typealias Field = CompanionSpec.FieldSpec
    private static let colors = CompanionSpec.colorKeys

    // Wi-Fi uses its own trial flow and libre_patient_id requires the web
    // page's person picker, so neither is offered as an ordinary setting.
    static let all: [Field] = CompanionSpec.fields
    private static let byKey = Dictionary(uniqueKeysWithValues: all.map { ($0.key, $0) })
    // The dedicated Wi-Fi trial editor needs these readback values, but they
    // must never enter the ordinary settings schema or settings.patch route.
    private static let wifiMetadata: [Field] = CompanionSpec.wifiMetadata

    private static func supported(_ field: Field, by config: [String: Any]) -> Bool {
        config[field.key] != nil || config["has_" + field.key] != nil
    }
    public static func fields(supportedBy config: [String: Any]) -> [[String: Any]] {
        all.filter { supported($0, by: config) }.map { field in
            var entry: [String: Any] = ["key": field.key, "type": field.type]
            if let min = field.min { entry["min"] = min }
            if let max = field.max { entry["max"] = max }
            if let length = field.maxLength { entry["max_length"] = length }
            return entry
        }
    }
    /// Web GET → Bluetooth `settings.get` shape: secrets become configured
    /// flags only, and hex colors become the integers the schema describes.
    public static func settings(fromHTTP config: [String: Any]) -> [String: Any] {
        var settings: [String: Any] = [:]
        for field in all + wifiMetadata where supported(field, by: config) {
            if field.type == "secret" {
                let configured = config["has_" + field.key] as? Bool ?? !((config[field.key] as? String) ?? "").isEmpty
                settings[field.key + "_configured"] = configured
            } else if colors.contains(field.key), let hex = config[field.key] as? String {
                if let value = color(hex) { settings[field.key] = value }
            } else if let value = config[field.key] {
                settings[field.key] = value
            }
        }
        return settings
    }
    /// Bluetooth patch → web POST body. Mainline web firmware treats an empty
    /// secret as "leave unchanged", so clearing one cannot be honoured here.
    public static func httpBody(forPatch patch: [String: Any]) throws -> [String: Any] {
        var body: [String: Any] = [:]
        for (key, value) in patch {
            guard let field = byKey[key] else { throw ClockError.rejected("unsupported_field: \(key)") }
            if field.type == "secret" {
                guard let text = value as? String, !text.isEmpty else {
                    throw ClockError.unavailable("Removing a saved password or key isn’t available over Wi-Fi. Enter a replacement, or use the clock’s web page.")
                }
                body[key] = text
            } else if colors.contains(key), let number = value as? Int {
                body[key] = String(format: "#%06x", number & 0xFFFFFF)
            } else {
                body[key] = value
            }
        }
        return body
    }
    static func color(_ hex: String) -> Int? {
        guard hex.count == 7, hex.hasPrefix("#") else { return nil }
        return Int(hex.dropFirst(), radix: 16)
    }
}

/// Shared across the saved address and rediscovery for one coordinator attempt.
final class OpeningRetry {
    @MainActor fileprivate var available = true
}

/// Speaks the clock's web API on the local network. The clock keeps this
/// server running alongside glucose updates, so there is no pairing, idle
/// timeout or radio pause to recover from between requests.
@MainActor public final class LocalNetworkClockClient: ClockRequesting {
    public let host: String
    public var requestTimeout: TimeInterval = 6
    private let http: LocalHTTP
    private var nextID = 1
    private var lastConfig: [String: Any]?
    private var expectedIdentity: String?
    private var identityRejected = false
    static let capabilities = ["settings.patch", "schema", "wifi.trial", "ota.signed_wifi", "identify", "alarm.test"]

    public init(host: String, http: LocalHTTP, expecting identity: String? = nil) {
        self.host = host; self.http = http; self.expectedIdentity = identity
    }

    public func request(_ operation: String, fields: [String: Any]) async throws -> [String: Any] {
        try await request(operation, fields: fields, greetingRetry: nil)
    }

    fileprivate func request(_ operation: String, fields: [String: Any], greetingRetry: OpeningRetry?) async throws -> [String: Any] {
        let id = nextID
        nextID = nextID >= Int(UInt16.max) ? 1 : nextID + 1
        var response: [String: Any] = ["v": 1, "id": id, "state": "applied"]
        switch operation {
        case "hello":
            response.merge(try await hello(retry: greetingRetry)) { $1 }
        case "settings.get":
            let read = try await settings()
            response["settings"] = read.values
            response["saved"] = read.saved
            response["durability_reported"] = read.durabilityReported
        case "schema.get":
            let page = fields["page"] as? Int ?? 0
            response["fields"] = page == 0 ? try await schema(progress: nil) : []
            response["more"] = false
        case "status.get":
            response["status"] = try await status()
        case "settings.patch":
            try await save(fields["patch"] as? [String: Any] ?? [:])
            response["saved"] = try await settings().saved
        case "wifi.scan":
            let (code, body) = try await send("POST", "/api/wifi/scan/refresh")
            guard (200..<300).contains(code), body["started"] as? Bool == true || body["scanning"] as? Bool == true else {
                throw ClockError.rejected("scan_failed")
            }
            response["state"] = "queued"
        case "wifi.results":
            let body = try await get("/api/wifi/scan")
            if let error = body["error"] as? String, !error.isEmpty { throw ClockError.rejected("scan_failed") }
            response["scanning"] = body["scanning"] as? Bool ?? false
            response["networks"] = (body["networks"] as? [[String: Any]] ?? []).map { network in
                ["ssid": network["ssid"] ?? "", "rssi": network["rssi"] ?? -100,
                 "enterprise": network["enterprise"] ?? false, "auth": network["enc"] ?? 0]
            }
        case "wifi.trial":
            try await startWiFiTrial(fields["patch"] as? [String: Any] ?? [:]); response["state"] = "queued"
        case "identify":
            let (code, _) = try await send("POST", "/api/identify")
            guard (200..<300).contains(code) else { throw ClockError.rejected("unsupported_operation") }
        case "alarm.test":
            let styleNames = ["steady", "chirp", "warble", "siren", "mix"]
            let rawStyle = fields["style"] as? Int ?? 0
            let styleName = (0..<styleNames.count).contains(rawStyle) ? styleNames[rawStyle] : "steady"
            let hz = min(8000, max(200, fields["hz"] as? Int ?? 2800))
            let ms = rawStyle == 4 ? 6000 : 3000
            let (code, _) = try await send("POST", "/api/test/tone?style=\(styleName)&freq=\(hz)&ms=\(ms)")
            guard (200..<300).contains(code) else { throw ClockError.rejected("unsupported_operation") }
        case "alarm.stop":
            let (code, _) = try await send("POST", "/api/test/sound/stop")
            guard (200..<300).contains(code) else { throw ClockError.rejected("unsupported_operation") }
        case "glucose.test":
            let (code, _) = try await send("POST", "/api/test/glucose")
            guard (200..<300).contains(code) else { throw ClockError.rejected("unsupported_operation") }
            response["state"] = "queued"
        case "display.prev", "display.next":
            let (code, body) = try await send("POST", operation == "display.prev" ? "/api/display/prev" : "/api/display/next")
            guard (200..<300).contains(code) else {
                throw ClockError.rejected(body["error"] as? String ?? "unsupported_operation")
            }
            if let mode = body["mode"] as? String { response["mode"] = mode }
        case "ota.check", "ota.install":
            // Legacy web firmware cannot distinguish a queued fleet visit from
            // an old idle result. Do not submit a request we cannot monitor.
            let ota = try await get("/api/ota/status")
            guard Self.reportedBool(ota["request_pending"]) != nil,
                  Self.reportedBool(ota["request_failed"]) != nil else {
                throw ClockError.unavailable("This clock’s firmware can’t confirm update requests over Wi-Fi. Use its web page to check or install firmware updates.")
            }
            let (code, body) = try await send("POST", operation == "ota.check" ? "/api/ota/check" : "/api/ota/install")
            guard (200..<300).contains(code) else {
                let error = body["error"] as? String ?? "internal"
                throw ClockError.rejected(code == 412 ? "deferred" : error == "no_update_available" ? "no_update" : error == "ota_busy" ? "busy" : error)
            }
            response["state"] = "queued"
        default:
            throw ClockError.rejected("unsupported_operation")
        }
        return response
    }
    public func schema(progress: SchemaProgress? = nil) async throws -> [[String: Any]] {
        let config: [String: Any]
        if let lastConfig {
            _ = try await verifyIdentity()
            config = lastConfig
        } else { config = try await get("/api/config"); lastConfig = config }
        return LocalClockSchema.fields(supportedBy: config)
    }
    public func save(_ patch: [String: Any]) async throws {
        let body = try LocalClockSchema.httpBody(forPatch: patch)
        let (code, response) = try await send("POST", "/api/config", body: body)
        guard (200..<300).contains(code) else {
            throw ClockError.rejected(response["error"] as? String ?? "http_\(code)")
        }
    }
    private func hello(retry: OpeningRetry?) async throws -> [String: Any] {
        let identity = try await withOpeningRetry(retry) { attempt in
            try await verifyIdentity(opening: attempt)
        }
        let status = try await get("/api/status")
        guard let firmware = status["firmware_version"] as? String, !firmware.isEmpty else { throw ClockError.malformed }
        var greeting: [String: Any] = ["device_id": identity, "name": LocalClockIdentity.name(for: identity), "firmware": firmware,
                                       "hardware": status["hardware"] as? String ?? "ulanzi-tc001-esp32-4mb",
                                       "capabilities": Self.capabilities, "max_message": Frame.maximum, "transport": "wifi", "host": host]
        if let deviceName = LocalClockIdentity.normalizedDeviceName(status["device_name"] as? String) {
            greeting["device_name"] = deviceName
        }
        return greeting
    }
    typealias SettingsRead = (values: [String: Any], saved: Bool, durabilityReported: Bool)

    // The greeting has already pinned the host. Keep config private until the
    // very next read verifies it (in-band MAC, or debug on legacy firmware).
    // Derive both outputs from this response, never a previous lastConfig.
    func reconnect(firmware: String, retry: OpeningRetry? = OpeningRetry(), onSettings: (SettingsRead) throws -> Void) async throws
        -> (status: [String: Any], fields: [[String: Any]]) {
        // A lost status leaves config unverified. Always restart the pair.
        try await withOpeningRetry(retry) { attempt in
            try await readOpening(attempt, firmware: firmware, onSettings: onSettings)
        }
    }

    private func withOpeningRetry<T>(_ retry: OpeningRetry?, read: (OpeningAttempt) async throws -> T) async throws -> T {
        let start = ContinuousClock.now
        do {
            return try await read(.first)
        } catch is OpeningLoss {
            try Task.checkCancellation()
            guard let retry, retry.available, expectedIdentity != nil,
                  start.duration(to: .now) < .milliseconds(500) else { throw ClockError.disconnected }
            retry.available = false
            return try await read(.retry)
        }
    }

    private enum OpeningAttempt { case first, retry }
    private struct OpeningLoss: Error {}

    private func readOpening(_ attempt: OpeningAttempt, firmware: String, onSettings: (SettingsRead) throws -> Void) async throws
        -> (status: [String: Any], fields: [[String: Any]]) {
        try Task.checkCancellation()
        guard expectedIdentity != nil, !identityRejected else { throw ClockError.disconnected }
        let (code, config) = try await send("GET", "/api/config", opening: attempt)
        guard code == 200 else { throw ClockError.disconnected }
        let fields = LocalClockSchema.fields(supportedBy: config)
        guard !fields.isEmpty else { throw ClockError.malformed }
        let current = try await status(expectedFirmware: firmware, opening: attempt) {
            try Task.checkCancellation()
            guard !identityRejected else { throw ClockError.disconnected }
            try onSettings(settings(from: config))
        }
        try Task.checkCancellation()
        // Legacy diagnostics tolerate missing endpoints, never a different MAC.
        guard !identityRejected else { throw ClockError.disconnected }
        return (current, fields)
    }

    private func settings() async throws -> SettingsRead {
        let config = try await get("/api/config")
        lastConfig = config
        return settings(from: config)
    }

    private func settings(from config: [String: Any]) -> SettingsRead {
        let durabilityReported = config.keys.contains("configuration_saved")
        return (LocalClockSchema.settings(fromHTTP: config), Self.reportedBool(config["configuration_saved"]) == true, durabilityReported)
    }
    /// Only an actual JSON Boolean is evidence; numeric/string lookalikes and
    /// absent legacy metadata must not establish durability or request completion.
    private static func reportedBool(_ value: Any?) -> Bool? {
        guard let number = value as? NSNumber, CFGetTypeID(number) == CFBooleanGetTypeID() else { return nil }
        return number.boolValue
    }
    /// The Bluetooth status shape the diagnostics and firmware screens read.
    private func status(expectedFirmware: String? = nil, opening: OpeningAttempt? = nil,
                        verified: () throws -> Void = {}) async throws -> [String: Any] {
        let (code, clock) = try await send("GET", "/api/status", opening: opening, companionStatus: true)
        guard code == 200 else { throw ClockError.disconnected }
        if let expectedFirmware, let version = clock["firmware_version"] as? String, version != expectedFirmware {
            throw ClockError.disconnected
        }
        if let snapshot = clock["companion"] {
            let current = try companionStatus(snapshot, clock: clock)
            try verified()
            return current
        }
        // Old firmware ignored the header. Finish the ordinary verified GET
        // without repeating it, then retain every legacy readback check.
        _ = try await verifyIdentity()
        guard let version = clock["firmware_version"] as? String, !version.isEmpty else { throw ClockError.malformed }
        // Release verified settings before waiting on optional legacy diagnostics.
        try verified()
        let wifi = (try? await get("/api/wifi/status")) ?? [:]
        // The web API reports durability in /api/config. Read it afresh:
        // cached evidence could outlive a later failed write or Wi-Fi trial.
        // Missing/unreadable evidence stays unconfirmed without hiding OTA status.
        let config = (try? await get("/api/config")) ?? [:]
        let ota = (try? await get("/api/ota/status")) ?? [:]
        let glucoseResult = (try? await get("/api/test/glucose/result")) ?? [:]
        // Optional diagnostic failures must not hide an address reassignment.
        _ = try await verifyIdentity()
        return statusFields(clock, wifi, config, ota, glucoseResult, networkSaved: !(wifi["ssid"] as? String ?? "").isEmpty)
    }

    // Only a missing extension selects legacy reads. A partial v1 must never
    // turn missing evidence into an idle trial, saved configuration or settled OTA.
    private func companionStatus(_ value: Any, clock: [String: Any]) throws -> [String: Any] {
        func integer(_ value: Any?) -> Int? {
            Self.reportedBool(value) == nil ? value as? Int : nil
        }
        let trials = ["idle", "associating", "authenticating", "connected", "failed_auth",
                      "failed_no_ap", "failed_save", "failed_timeout"]
        let states = ["idle", "checking", "update_available", "deferred", "downloading", "verifying", "pending_reboot", "error"]
        guard let snapshot = value as? [String: Any], integer(snapshot["v"]) == 1,
              let version = clock["firmware_version"] as? String, !version.isEmpty,
              Self.reportedBool(clock["valid"]) != nil, Self.reportedBool(clock["wifi_connected"]) != nil,
              clock["wifi_ip"] is String, clock["state"] is String, clock["trend"] is String,
              ["glucose", "delta", "wifi_rssi"].allSatisfy({ integer(clock[$0]).flatMap(Int32.init(exactly:)) != nil }),
              let failures = integer(clock["failure_count"]), (0...Int(Int32.max)).contains(failures),
              let age = integer(clock["data_age_sec"]), (-1...Int(UInt32.max)).contains(age),
              Self.reportedBool(snapshot["configuration_saved"]) != nil,
              let wifi = snapshot["wifi"] as? [String: Any], let saved = Self.reportedBool(wifi["network_saved"]),
              let state = wifi["state"] as? String, ["idle", "connecting", "connected", "retry_wait", "setup_ap"].contains(state),
              let trial = wifi["trial"] as? String, trials.contains(trial), wifi["detail"] is String,
              let checks = wifi["checks"] as? [String: Any],
              ["dns", "data"].allSatisfy({ ["ok", "fail", "unknown"].contains(checks[$0] as? String ?? "") }),
              let ota = snapshot["ota"] as? [String: Any], let otaState = ota["state"] as? String, states.contains(otaState),
              let progress = integer(ota["progress"]), (0...100).contains(progress),
              ota["current_version"] as? String == version, ota["available_version"] is String,
              ota["last_error"] is String, ota["safety_reason"] is String,
              Self.reportedBool(ota["pending_verification"]) != nil, Self.reportedBool(ota["request_pending"]) != nil,
              Self.reportedBool(ota["request_failed"]) != nil,
              let result = snapshot["glucose_result"] as? [String: Any],
              Self.reportedBool(result["pending"]) != nil, integer(result["http_code"]) != nil
        else { throw ClockError.malformed }
        _ = try verifyIdentity(mac: snapshot["mac"] as? String)
        return statusFields(clock, wifi, snapshot, ota, result, networkSaved: saved)
    }

    private func statusFields(_ clock: [String: Any], _ wifi: [String: Any], _ config: [String: Any],
                              _ ota: [String: Any], _ glucoseResult: [String: Any], networkSaved: Bool) -> [String: Any] {
        let pending = Self.reportedBool(ota["request_pending"])
        let failed = Self.reportedBool(ota["request_failed"])
        func probe(_ value: Any?) -> Int { value as? String == "ok" ? 1 : value as? String == "fail" ? 2 : 0 }
        let checks = wifi["checks"] as? [String: Any] ?? [:]
        var status: [String: Any] = [
            "wifi": clock["wifi_connected"] as? Bool == true ? "CONNECTED" : (wifi["state"] as? String ?? "unknown").uppercased(),
            "trial": wifi["trial"] as? String ?? "idle", "trial_detail": wifi["detail"] as? String ?? "",
            "network_saved": networkSaved,
            "configuration_saved": Self.reportedBool(config["configuration_saved"]) == true,
            "internet_dns": probe(checks["dns"]), "provider_reachable": probe(checks["data"]),
            "data_received": clock["valid"] as? Bool ?? false,
            "provider_failures": clock["failure_count"] as? Int ?? 0,
            "ota": ["state": ota["state"] as? String ?? "unknown", "progress": ota["progress"] as? Int ?? 0,
                    "current_version": ota["current_version"] as? String ?? clock["firmware_version"] as? String ?? "",
                    "available_version": ota["available_version"] as? String ?? "", "error": ota["last_error"] as? String ?? "",
                    "deferral": ota["safety_reason"] as? String ?? "", "pending_verification": ota["pending_verification"] as? Bool ?? false,
                    "request_pending": pending == nil || failed == nil ? true : pending!,
                    "request_failed": pending == false ? failed ?? false : false] as [String: Any],
        ]
        if let fetching = Self.reportedBool(glucoseResult["pending"]) { status["provider_fetching"] = fetching }
        if let code = glucoseResult["http_code"] as? Int { status["provider_http"] = code }
        if let age = clock["data_age_sec"] as? NSNumber, age.doubleValue >= 0 { status["data_age_ms"] = age.doubleValue * 1000 }
        if let rssi = clock["wifi_rssi"] as? Int { status["wifi_rssi"] = rssi }
        if let glucose = clock["glucose"] as? Int { status["glucose"] = glucose }
        if let delta = clock["delta"] as? Int { status["delta"] = delta }
        if let trend = clock["trend"] as? String { status["trend"] = trend }
        if let displayState = clock["state"] as? String { status["display_state"] = displayState }
        if let ip = clock["wifi_ip"] as? String, !ip.isEmpty { status["wifi_ip"] = ip }
        return status
    }
    private func startWiFiTrial(_ patch: [String: Any]) async throws {
        let security = patch["wifi_security"] as? Int ?? 0
        let passwordKey = security == 1 ? "wifi_eap_password" : "wifi_password"
        let password: String
        switch patch[passwordKey] {
        case let text as String: password = text
        case is NSNull: password = ""
        default:
            // The web trial cannot reuse the stored password the way Bluetooth can.
            throw ClockError.unavailable("Enter the network password to change Wi-Fi from this iPhone.")
        }
        let body: [String: Any] = [
            "ssid": patch["wifi_ssid"] as? String ?? "", "security": security, "eap_method": patch["wifi_eap_method"] as? Int ?? 0,
            "identity": patch["wifi_identity"] as? String ?? "", "anon_identity": patch["wifi_anon_identity"] as? String ?? "",
            "validate_ca": patch["wifi_validate_ca"] as? Bool ?? false, "password": password,
        ]
        let (code, response) = try await send("POST", "/api/wifi/connect", body: body)
        guard (200..<300).contains(code) else { throw ClockError.rejected(response["error"] as? String ?? "http_\(code)") }
    }
    private func get(_ path: String, opening: OpeningAttempt? = nil) async throws -> [String: Any] {
        let (code, body) = try await send("GET", path, opening: opening)
        // A clock mid-restart can briefly answer with errors; retrying is safe for reads.
        guard (200..<300).contains(code) else { throw ClockError.disconnected }
        // Validate after readback so a network/address change during the read
        // cannot confirm another clock's settings under the saved identity.
        if path != "/api/debug" { _ = try await verifyIdentity() }
        return body
    }
    /// An address is only a route, never a clock identity. Pin the first valid
    /// greeting (or the saved identity) and never rebind this client on DHCP or
    /// network changes. A retryable disconnect makes the coordinator rediscover
    /// the saved clock without replaying an uncertain mutation.
    @discardableResult private func verifyIdentity(opening: OpeningAttempt? = nil) async throws -> String {
        let debug = try await get("/api/debug", opening: opening)
        return try verifyIdentity(mac: debug["mac"] as? String)
    }
    private func verifyIdentity(mac: String?) throws -> String {
        guard let mac, let identity = LocalClockIdentity.identity(fromMAC: mac),
              expectedIdentity == nil || expectedIdentity == identity else {
            lastConfig = nil
            identityRejected = true
            throw ClockError.disconnected
        }
        expectedIdentity = identity
        return identity
    }
    private func send(_ method: String, _ path: String, body: [String: Any]? = nil, opening: OpeningAttempt? = nil,
                      companionStatus: Bool = false) async throws -> (Int, [String: Any]) {
        // Every mutating route, including direct save(), checks the pinned
        // identity immediately before transmitting settings, secrets or commands.
        if method != "GET" { _ = try await verifyIdentity() }
        guard let url = URL(string: "http://\(host)\(path)") else { throw ClockError.unavailable("This clock address isn’t valid.") }
        let timeout = opening == .retry ? min(1, requestTimeout) : requestTimeout
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
        request.httpMethod = method
        if companionStatus {
            request.setValue("1", forHTTPHeaderField: "X-SugarClock-Status")
            request.setValue("no-cache", forHTTPHeaderField: "Cache-Control")
        }
        if let body {
            request.httpBody = try JSONSerialization.data(withJSONObject: body)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let data: Data, code: Int
        do { (data, code) = try await http.send(request) } catch {
            if opening != nil { try Task.checkCancellation() }
            // Preserve only this transport failure before linkError maps it
            // to the same disconnect used for HTTP failures and MAC changes.
            if opening == .first, method == "GET", (error as? URLError)?.code == .networkConnectionLost {
                throw OpeningLoss()
            }
            throw Self.linkError(error)
        }
        try Task.checkCancellation()
        if data.isEmpty && !companionStatus { return (code, [:]) }
        guard let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            if (200..<300).contains(code) { throw ClockError.malformed }
            return (code, [:])
        }
        return (code, object)
    }
    /// Network failures are connection problems the coordinator may retry.
    static func linkError(_ error: Error) -> Error {
        if error is CancellationError || error is ClockError { return error }
        guard let url = error as? URLError else { return ClockError.disconnected }
        switch url.code {
        case .cancelled: return CancellationError()
        case .timedOut: return ClockError.timeout
        default: return ClockError.disconnected
        }
    }
}

/// Finds clocks on the phone's Wi-Fi network. The firmware does not advertise
/// a Bonjour service, so this probes the local subnet's web API and identifies
/// clocks by the same eFuse identity Bluetooth reports.
@MainActor public final class LocalClockNetwork: ObservableObject {
    @Published public private(set) var candidates: [LocalClockCandidate] = []
    @Published public private(set) var searching = false
    @Published public private(set) var searched = false
    private let http: LocalHTTP
    private let probeHTTP: LocalHTTP
    private let hosts: () -> [String]
    private let minimumSweepInterval: TimeInterval
    private var lastSweep: Date?
    private var activeSearches = 0

    public init(http: LocalHTTP = URLSessionLocalHTTP(), probeHTTP: LocalHTTP = URLSessionLocalHTTP(requestTimeout: 1.5),
                hosts: @escaping () -> [String] = { LocalSubnet.candidateHosts() }, minimumSweepInterval: TimeInterval = 30) {
        self.http = http; self.probeHTTP = probeHTTP; self.hosts = hosts; self.minimumSweepInterval = minimumSweepInterval
    }
    public func client(host: String, expecting identity: String? = nil) -> LocalNetworkClockClient {
        LocalNetworkClockClient(host: host, http: http, expecting: identity)
    }

    /// Greets a clock at a known address. Nil when it is unreachable or is a
    /// different clock (for example after a DHCP address change).
    public func connect(host: String, expecting identity: String?) async -> (LocalNetworkClockClient, [String: Any])? {
        await connect(host: host, expecting: identity, greetingRetry: nil)
    }

    func connect(host: String, expecting identity: String?, greetingRetry: OpeningRetry?) async -> (LocalNetworkClockClient, [String: Any])? {
        let client = client(host: host, expecting: identity)
        client.requestTimeout = 2.5
        guard let greeting = try? await client.request("hello", fields: [:], greetingRetry: greetingRetry),
              let found = greeting["device_id"] as? String, identity == nil || found == identity else { return nil }
        client.requestTimeout = 6
        return (client, greeting)
    }
    /// Background recovery sweeps at most once per interval; a person tapping
    /// Search always gets a fresh one.
    public func shouldSweep(now: Date = Date()) -> Bool {
        guard let lastSweep else { return true }
        return now.timeIntervalSince(lastSweep) >= minimumSweepInterval
    }
    @discardableResult public func discover() async -> [LocalClockCandidate] {
        lastSweep = Date()
        activeSearches += 1; searching = true
        defer { activeSearches -= 1; searching = activeSearches > 0; searched = true }
        let addresses = hosts()
        let http = probeHTTP
        var found: [LocalClockCandidate] = []
        await withTaskGroup(of: LocalClockCandidate?.self) { group in
            var next = 0
            // Absent addresses cost a full timeout, so breadth decides sweep time.
            let width = min(64, addresses.count)
            while next < width { let host = addresses[next]; group.addTask { await Self.probe(host: host, http: http) }; next += 1 }
            while let result = await group.next() {
                if let result { found.append(result) }
                if Task.isCancelled { group.cancelAll(); continue }
                if next < addresses.count { let host = addresses[next]; group.addTask { await Self.probe(host: host, http: http) }; next += 1 }
            }
        }
        found.sort { $0.host.compare($1.host, options: .numeric) == .orderedAscending }
        if !Task.isCancelled { candidates = found }
        return found
    }
    /// Checks a typed address. Uses the normal timeout: a person is waiting on it.
    public func probe(host: String) async -> LocalClockCandidate? { await Self.probe(host: host, http: http) }
    /// Background availability check for a saved clock: short timeouts, and
    /// only an answer with the expected identity counts.
    public func isAvailable(host: String, identity: String) async -> Bool {
        await Self.probe(host: host, http: probeHTTP)?.identity == identity
    }

    nonisolated static func probe(host: String, http: LocalHTTP) async -> LocalClockCandidate? {
        func get(_ path: String, timeout: TimeInterval) async -> [String: Any]? {
            guard let url = URL(string: "http://\(host)\(path)") else { return nil }
            var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
            request.httpMethod = "GET"
            guard let (data, code) = try? await http.send(request), (200..<300).contains(code) else { return nil }
            return try? JSONSerialization.jsonObject(with: data) as? [String: Any]
        }
        // A clock answers on the LAN in tens of milliseconds; once it has, give
        // the identity read more time in case it is busy with a glucose fetch.
        guard let status = await get("/api/status", timeout: 1.5), let firmware = status["firmware_version"] as? String,
              status["glucose"] != nil || (status["hardware"] as? String)?.hasPrefix("ulanzi-tc001") == true,
              let debug = await get("/api/debug", timeout: 4), let mac = debug["mac"] as? String,
              let identity = LocalClockIdentity.identity(fromMAC: mac) else { return nil }
        let deviceName = LocalClockIdentity.normalizedDeviceName(status["device_name"] as? String)
        return LocalClockCandidate(host: host, identity: identity, firmware: firmware, deviceName: deviceName)
    }
}

public enum LocalSubnet {
    /// IPv4 hosts on the phone's Wi-Fi (or wired) subnets, never cellular or VPN.
    public static func candidateHosts(limit: Int = 1022) -> [String] {
        var result: [String] = []
        var pointer: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&pointer) == 0, let first = pointer else { return [] }
        defer { freeifaddrs(pointer) }
        for entry in sequence(first: first, next: { $0.pointee.ifa_next }) {
            let flags = Int32(entry.pointee.ifa_flags)
            guard flags & IFF_UP != 0, flags & IFF_RUNNING != 0, flags & IFF_LOOPBACK == 0,
                  String(cString: entry.pointee.ifa_name).hasPrefix("en"),
                  let address = entry.pointee.ifa_addr, address.pointee.sa_family == UInt8(AF_INET),
                  let netmask = entry.pointee.ifa_netmask else { continue }
            let own = address.withMemoryRebound(to: sockaddr_in.self, capacity: 1) { UInt32(bigEndian: $0.pointee.sin_addr.s_addr) }
            let mask = netmask.withMemoryRebound(to: sockaddr_in.self, capacity: 1) { UInt32(bigEndian: $0.pointee.sin_addr.s_addr) }
            result += hosts(own: own, mask: mask, limit: limit).filter { !result.contains($0) }
        }
        return result
    }
    /// Nearest addresses first, so a small home network is covered quickly.
    /// Subnets larger than the limit fall back to the phone's own /24.
    static func hosts(own: UInt32, mask: UInt32, limit: Int) -> [String] {
        let effective = (~mask) > UInt32(limit + 1) ? UInt32(0xFFFF_FF00) : mask
        let network = own & effective, broadcast = network | ~effective
        guard broadcast > network + 1 else { return [] }
        let addresses = (network + 1..<broadcast).filter { $0 != own }
        return addresses.sorted { (Int64($0) - Int64(own)).magnitude < (Int64($1) - Int64(own)).magnitude }.map { value in
            "\(value >> 24 & 255).\(value >> 16 & 255).\(value >> 8 & 255).\(value & 255)"
        }
    }
}
