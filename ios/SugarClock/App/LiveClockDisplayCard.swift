import SwiftUI

/// Fetches live 32x8 RGB pixel frames from a SugarClock on the local Wi-Fi
/// (`GET /api/display/frame` with ETag caching) without blocking `ClockModel`.
@MainActor final class LiveDisplayPoller: ObservableObject {
    static let columns = 32
    static let rows = 8
    static let byteCount = columns * rows * 3

    @Published private(set) var rgb: [UInt8] = Array(repeating: 0, count: byteCount)
    @Published private(set) var hasFrame = false
    @Published private(set) var modeName = ""
    @Published private(set) var live = false
    @Published private(set) var switching = false

    private let session: URLSession
    private var pollTask: Task<Void, Never>?
    private var activeHost: String?
    private var activeIdentity: String?
    /// The clock `rgb` belongs to. Kept after `stop()`, unlike `activeIdentity`.
    private var pictureIdentity: String?
    private var sessionReady = false
    /// Changes whenever polling stops, so a late reply cannot touch the next target.
    private var generation = 0
    /// Orders replies, so a slow one cannot undo a newer one from the same clock.
    private var lastRequest = 0
    private var lastReply = 0
    /// Older firmware only: the previous identity check at this address passed.
    private var addressVerified = false
    private var consecutiveFailures = 0
    private var etag: String?
    /// After the first retry, require both a cooldown and two consecutive
    /// verified polls. Alternating drops and replies never establish a streak.
    private var nextLossRetry: ContinuousClock.Instant?
    private var healthyPolls = 0

    init() {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 3
        config.timeoutIntervalForResource = 5
        config.waitsForConnectivity = false
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.urlCache = nil
        session = URLSession(configuration: config)
    }

    /// False for one update after a switch, until the old picture is cleared.
    func hasPicture(of clockID: String?) -> Bool {
        hasFrame && clockID != nil && pictureIdentity == clockID
    }

    /// Follow the session: start, keep or stop polling as `ClockModel` allows.
    func sync(with model: ClockModel, sceneActive: Bool) {
        guard sceneActive, let source = model.livePreviewSource else {
            stop(clearFrame: !model.sessionReady)
            return
        }
        start(host: source.host, expectedIdentity: source.identity, sessionReady: source.sessionReady)
    }

    func start(host: String?, expectedIdentity: String?, sessionReady: Bool = true) {
        #if DEBUG
        if ScreenshotPreview.requestedScreen != nil {
            pictureIdentity = expectedIdentity
            if sessionReady { loadSamplePreviewFrame() } else { stop(clearFrame: true) }
            return
        }
        #endif
        guard let host, !host.isEmpty, let expectedIdentity, !expectedIdentity.isEmpty else {
            stop(clearFrame: true)
            return
        }
        // Keep an early picture when its session becomes ready. Otherwise a new
        // session starts over at once instead of waiting out an early back-off,
        // and a lost one clears the picture.
        if activeHost == host, activeIdentity == expectedIdentity, pollTask != nil,
           self.sessionReady == sessionReady || (sessionReady && live) {
            self.sessionReady = sessionReady
            return
        }
        let changedTarget = activeHost != host || activeIdentity != expectedIdentity
        stop(clearFrame: changedTarget || !sessionReady)
        activeHost = host
        activeIdentity = expectedIdentity
        pictureIdentity = expectedIdentity
        self.sessionReady = sessionReady
        pollTask = Task { [weak self] in
            guard let self else { return }
            var pacing = LivePreviewPacing()
            while !Task.isCancelled {
                let reply = await self.fetchOnce(host: host, expectedIdentity: expectedIdentity, polling: true)
                let delayMs = pacing.wait(reply, sessionReady: self.sessionReady)
                try? await Task.sleep(for: .milliseconds(delayMs))
            }
        }
    }

    func stop(clearFrame: Bool = false) {
        pollTask?.cancel()
        pollTask = nil
        generation += 1
        addressVerified = false
        healthyPolls = 0
        activeHost = nil
        activeIdentity = nil
        consecutiveFailures = 0
        etag = nil
        live = false
        if clearFrame {
            hasFrame = false
            modeName = ""
        }
    }

    #if DEBUG
    private func loadSamplePreviewFrame() {
        var frame = Array(repeating: UInt8(0), count: Self.byteCount)
        let glyphs: [Character: [UInt8]] = [
            "1": [0b010, 0b110, 0b010, 0b010, 0b010, 0b010, 0b111],
            "8": [0b01110, 0b10001, 0b10001, 0b01110, 0b10001, 0b10001, 0b01110],
        ]
        func plot(_ x: Int, _ y: Int, _ r: UInt8, _ g: UInt8, _ b: UInt8) {
            guard x >= 0, x < Self.columns, y >= 0, y < Self.rows else { return }
            let i = (y * Self.columns + x) * 3
            frame[i] = r; frame[i + 1] = g; frame[i + 2] = b
        }
        let r: UInt8 = 108, g: UInt8 = 247, b: UInt8 = 160
        let text: [(Character, Int, Int)] = [("1", 5, 3), ("1", 10, 3), ("8", 15, 5)]
        for (ch, ox, w) in text {
            guard let rows = glyphs[ch] else { continue }
            for (dy, bits) in rows.enumerated() {
                for dx in 0..<w {
                    if (bits & (1 << (w - 1 - dx))) != 0 { plot(ox + dx, dy, r, g, b) }
                }
            }
        }
        for x in 22...26 { plot(x, 3, r, g, b) }
        plot(24, 1, r, g, b); plot(25, 2, r, g, b); plot(25, 4, r, g, b); plot(24, 5, r, g, b)
        rgb = frame
        hasFrame = true
        live = true
        modeName = "Blood Sugar"
    }
    #endif

    /// Route screen-change commands through `ClockModel.stepDisplay` so the
    /// identity-checked `LocalNetworkClockClient` verifies the clock's MAC
    /// immediately before sending any mutating `POST /api/display/*`.
    func step(_ direction: String, using model: ClockModel) async {
        guard let host = activeHost, let expectedIdentity = activeIdentity, !switching else { return }
        let started = generation
        switching = true
        defer { switching = false }
        let mode = await model.stepDisplay(direction)
        guard generation == started else { return }
        if let mode {
            modeName = Self.friendlyMode(mode)
        }
        try? await Task.sleep(for: .milliseconds(160))
        guard generation == started else { return }
        _ = await fetchOnce(host: host, expectedIdentity: expectedIdentity)
    }

    /// Pin the clock's eFuse identity via `/api/debug` for legacy firmware that
    /// does not include `X-Device-Id` on `/api/display/frame`.
    private func verifyIdentity(host: String, expectedIdentity: String) async -> Bool {
        guard let url = URL(string: "http://\(host)/api/debug") else { return false }
        var req = URLRequest(url: url)
        req.cachePolicy = .reloadIgnoringLocalCacheData
        req.timeoutInterval = 3
        guard let (data, response) = try? await session.data(for: req),
              !Task.isCancelled,
              let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode),
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let mac = json["mac"] as? String,
              LocalClockIdentity.identity(fromMAC: mac) == expectedIdentity.uppercased() else {
            return false
        }
        return true
    }

    private func verifyFrameIdentity(host: String, expectedIdentity: String, response: HTTPURLResponse) async -> Bool {
        Self.headerIdentity(response) == expectedIdentity.uppercased()
    }

    private static func headerIdentity(_ response: HTTPURLResponse) -> String? {
        let id = response.value(forHTTPHeaderField: "X-Device-Id")?
            .trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
        return id?.isEmpty == false ? id : nil
    }

    /// A picture reply that names its clock. Older firmware leaves that out, and
    /// `/api/debug` is a separate request: the address could change hands in
    /// between. So its picture counts only between two passing checks, and the
    /// first one is asked for again. Unnamed replies are treated as another clock's.
    private func namedReply(for req: URLRequest, host: String, expectedIdentity: String, request: Int) async throws -> (Data, URLResponse) {
        let checkedBefore = addressVerified, started = generation
        let (data, response) = try await session.data(for: req)
        guard !Task.isCancelled, generation == started, request > lastReply else { throw CancellationError() }
        guard let http = response as? HTTPURLResponse, [200, 204, 304].contains(http.statusCode),
              Self.headerIdentity(http) == nil else {
            addressVerified = false
            return (data, response)
        }
        let matches = await verifyIdentity(host: host, expectedIdentity: expectedIdentity)
        guard !Task.isCancelled, generation == started, request > lastReply else { throw CancellationError() }
        addressVerified = matches
        guard matches else { return (data, response) }
        guard checkedBefore else {
            return try await namedReply(for: req, host: host, expectedIdentity: expectedIdentity, request: request)
        }
        var headers = http.allHeaderFields as? [String: String] ?? [:]
        headers["X-Device-Id"] = expectedIdentity
        return (data, HTTPURLResponse(url: http.url ?? req.url!, statusCode: http.statusCode,
                                      httpVersion: nil, headerFields: headers) ?? response)
    }

    private func fetchOnce(host: String, expectedIdentity: String, polling: Bool = false) async -> Int {
        guard let url = URL(string: "http://\(host)/api/display/frame") else { return 1500 }
        var req = URLRequest(url: url)
        req.cachePolicy = .reloadIgnoringLocalCacheData
        if let etag { req.setValue(etag, forHTTPHeaderField: "If-None-Match") }
        let started = generation
        lastRequest += 1
        let request = lastRequest
        let mayRetry = polling && sessionReady && live && hasFrame && !switching
        let sent = ContinuousClock.now
        do {
            let (data, response) = try await namedReply(for: req, host: host, expectedIdentity: expectedIdentity, request: request)
            guard !Task.isCancelled, generation == started, request > lastReply,
                  let http = response as? HTTPURLResponse else { return 500 }
            lastReply = request
            defer {
                // Count only ordinary polls that left a verified picture live.
                let healthy = polling && sessionReady && !switching && live && hasFrame && http.statusCode != 204
                healthyPolls = healthy ? min(healthyPolls + 1, 2) : 0
            }
            let validStatus = http.statusCode == 204 || http.statusCode == 304 ||
                (http.statusCode == 200 && data.count == Self.byteCount)
            guard validStatus else {
                recordFailure()
                return 1500
            }
            guard await verifyFrameIdentity(host: host, expectedIdentity: expectedIdentity, response: http) else {
                live = false
                hasFrame = false
                etag = nil
                consecutiveFailures = 0
                return 2000
            }
            if let mode = http.value(forHTTPHeaderField: "X-Display-Mode"), !mode.isEmpty {
                modeName = Self.friendlyMode(mode)
            }
            switch http.statusCode {
            case 204:
                consecutiveFailures = 0
                return 250
            case 304:
                consecutiveFailures = 0
                live = true
                return 350
            default:
                consecutiveFailures = 0
                rgb = [UInt8](data)
                etag = http.value(forHTTPHeaderField: "ETag")
                hasFrame = true
                live = true
                return 350
            }
        } catch {
            guard !Task.isCancelled, generation == started, request > lastReply else { return 500 }
            lastReply = request
            addressVerified = false
            let now = ContinuousClock.now
            let retryReady = nextLossRetry.map { now >= $0 && healthyPolls >= 2 } ?? true
            healthyPolls = 0
            if mayRetry, retryReady, !switching, request == lastRequest, live,
               (error as? URLError)?.code == .networkConnectionLost,
               sent.duration(to: now) <= .milliseconds(150) {
                // Treat the pair as one poll for failure accounting. Start over
                // with fresh identity checks, including both checks on older clocks.
                nextLossRetry = now.advanced(by: .seconds(5))
                live = false
                return await fetchOnce(host: host, expectedIdentity: expectedIdentity)
            }
            recordFailure()
            return 1500
        }
    }

    private func recordFailure() {
        live = false
        consecutiveFailures += 1
        if consecutiveFailures >= 2 {
            hasFrame = false
            etag = nil
        }
    }

    static func friendlyMode(_ raw: String) -> String {
        CompanionSpec.friendlyDisplayModes[raw] ?? raw.replacingOccurrences(of: "_", with: " ").capitalized
    }
}

/// Real-time 32x8 LED matrix mirror shown inside the night hero at the top of `DeviceView`
/// (or standalone inside a `SugarCard`).
struct LiveClockDisplayCard: View {
    @EnvironmentObject var model: ClockModel
    @Environment(\.scenePhase) private var scenePhase
    @StateObject private var poller = LiveDisplayPoller()
    var embeddedInHero: Bool = false

    /// Controls only trust the actively verified local-network session host
    /// (never an unverified cached IP that DHCP may have reassigned to another
    /// clock). The picture may start earlier: see `ClockModel.livePreviewSource`.
    private var clockHost: String? {
        guard model.sessionReady else { return nil }
        return model.activeLink?.host
    }

    var body: some View {
        Group {
            if embeddedInHero {
                displayContent
            } else {
                SugarCard(spacing: 12) {
                    displayContent
                }
            }
        }
        .onAppear { syncPolling() }
        .onDisappear { poller.stop(clearFrame: false) }
        .onChange(of: model.livePreviewSource) { _, _ in syncPolling() }
        .onChange(of: model.selected?.id) { _, _ in syncPolling() }
        .onChange(of: model.sessionReady) { _, _ in syncPolling() }
        .onChange(of: model.busy) { _, _ in syncPolling() }
        .onChange(of: model.settingsUpdatePhase) { _, _ in syncPolling() }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { syncPolling() } else { poller.stop(clearFrame: false) }
        }
    }

    private var displayContent: some View {
        VStack(spacing: 14) {
            // Sleek TC001 dark chassis + 32x8 pixel matrix
            ZStack(alignment: .topTrailing) {
                if poller.hasPicture(of: model.selected?.id) {
                    MatrixPixelCanvas(rgb: poller.rgb)
                        .aspectRatio(4, contentMode: .fit)
                        .opacity(poller.live ? 1 : 0.45)
                        .clipShape(RoundedRectangle(cornerRadius: 10))
                        .accessibilityLabel(
                            poller.live
                                ? (poller.modeName.isEmpty ? "Live clock display" : "Live clock display: \(poller.modeName)")
                                : "Old clock display frame (reconnecting)"
                        )
                    if !poller.live {
                        Text("Last frame")
                            .font(.system(size: 10, weight: .bold))
                            .foregroundStyle(.white.opacity(0.9))
                            .padding(.horizontal, 7)
                            .padding(.vertical, 3)
                            .background(Color.black.opacity(0.72), in: Capsule())
                            .padding(6)
                    }
                } else {
                    fallbackMatrixPlaceholder
                        .aspectRatio(4, contentMode: .fit)
                        .clipShape(RoundedRectangle(cornerRadius: 10))
                }
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 12)
            .background(SugarTheme.ledBody, in: RoundedRectangle(cornerRadius: 22))
            .overlay(RoundedRectangle(cornerRadius: 22).strokeBorder(Color.white.opacity(0.09), lineWidth: 1.4))
            .shadow(color: Color.black.opacity(embeddedInHero ? 0.38 : 0.14), radius: embeddedInHero ? 18 : 8, x: 0, y: embeddedInHero ? 12 : 4)

            if embeddedInHero {
                HStack(spacing: 14) {
                    if clockHost != nil {
                        stepButton(direction: "prev", symbol: "chevron.left", label: "Previous clock screen")
                    }
                    HStack(spacing: 6) {
                        Capsule().fill(Color.white).frame(width: 18, height: 6)
                        Circle().fill(Color.white.opacity(0.3)).frame(width: 6, height: 6)
                        Circle().fill(Color.white.opacity(0.3)).frame(width: 6, height: 6)
                        Circle().fill(Color.white.opacity(0.3)).frame(width: 6, height: 6)
                    }
                    .accessibilityHidden(true)
                    if clockHost != nil {
                        stepButton(direction: "next", symbol: "chevron.right", label: "Next clock screen")
                    }
                }
            } else {
                HStack(spacing: 10) {
                    HStack(spacing: 7) {
                        Circle()
                            .fill(poller.live && clockHost != nil ? SugarTheme.accent : SugarTheme.secondary.opacity(0.45))
                            .frame(width: 7, height: 7)
                        Text(statusCaption)
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(SugarTheme.secondary)
                            .lineLimit(1)
                    }
                    Spacer()
                    if clockHost != nil {
                        HStack(spacing: 8) {
                            stepButton(direction: "prev", symbol: "chevron.left", label: "Previous clock screen")
                            stepButton(direction: "next", symbol: "chevron.right", label: "Next clock screen")
                        }
                    }
                }
                .padding(.horizontal, 2)
            }
        }
    }

    private func stepButton(direction: String, symbol: String, label: String) -> some View {
        Button {
            Task { await poller.step(direction, using: model) }
        } label: {
            Image(systemName: symbol)
                .font(.system(size: 12, weight: .bold))
                .foregroundStyle(embeddedInHero ? Color.white : SugarTheme.text)
                .frame(width: 34, height: 30)
                .background(
                    embeddedInHero ? Color.white.opacity(0.15) : SugarTheme.card,
                    in: Capsule()
                )
        }
        .buttonStyle(.plain)
        .disabled(poller.switching)
        .accessibilityLabel(label)
    }

    private var statusCaption: String {
        if poller.live, clockHost == nil { return "Connecting…" }
        if poller.live {
            return poller.modeName.isEmpty ? "Live display" : "Live · \(poller.modeName)"
        }
        if clockHost != nil {
            return "Connecting to live display…"
        }
        return "Live mirror requires same Wi-Fi"
    }

    @ViewBuilder
    private var fallbackMatrixPlaceholder: some View {
        ZStack {
            Color(red: 0.03, green: 0.035, blue: 0.04)
            if let g = model.status["glucose"] as? Int, g > 0, model.status["data_received"] as? Bool != false {
                let staleTimeoutMs = Double(model.settings["stale_timeout_min"] as? Int ?? 20) * 60_000
                let ageMs = (model.status["data_age_ms"] as? NSNumber)?.doubleValue
                let isStale = (model.status["display_state"] as? String) == "STALE" || (ageMs.map { $0 > staleTimeoutMs } ?? false)
                let isFreshLive = model.sessionReady && !isStale
                let useMMOL = model.settings["use_mmol"] as? Bool == true
                let formatted = useMMOL ? String(format: "%.1f", Double(g) / 18.0) : "\(g)"
                VStack(spacing: 2) {
                    HStack(spacing: 6) {
                        Text(formatted)
                            .font(.system(size: 28, weight: .bold, design: .monospaced))
                            .foregroundStyle(isFreshLive ? SugarTheme.ledMint : Color.white.opacity(0.45))
                        if let trend = model.status["trend"] as? String {
                            Text(Self.trendSymbol(trend))
                                .font(.system(size: 22, weight: .bold))
                                .foregroundStyle(isFreshLive ? SugarTheme.ledMint : Color.white.opacity(0.45))
                        }
                    }
                    if !isFreshLive {
                        Text(model.sessionReady ? "Old reading" : "Offline · Last reading")
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundStyle(Color.white.opacity(0.5))
                    }
                }
            } else {
                HStack(spacing: 8) {
                    if clockHost != nil { ProgressView().tint(.white.opacity(0.6)).scaleEffect(0.8) }
                    Text(clockHost != nil ? "Loading display…" : (model.sessionReady ? "Connected via Bluetooth" : "Not connected"))
                        .font(.caption.monospaced())
                        .foregroundStyle(Color.white.opacity(0.55))
                }
            }
        }
    }

    private func syncPolling() {
        poller.sync(with: model, sceneActive: scenePhase == .active)
    }

    private static func trendSymbol(_ trend: String) -> String {
        switch trend {
        case "RisingFast": return "↑↑"
        case "Rising": return "↑"
        case "FortyFiveUp": return "↗"
        case "Flat": return "→"
        case "FortyFiveDown": return "↘"
        case "Falling": return "↓"
        case "FallingFast": return "↓↓"
        default: return ""
        }
    }
}

private struct MatrixPixelCanvas: View {
    let rgb: [UInt8]
    var body: some View {
        Canvas(rendersAsynchronously: true) { context, size in
            context.fill(Path(CGRect(origin: .zero, size: size)), with: .color(Color(red: 0.03, green: 0.04, blue: 0.038)))
            guard rgb.count == LiveDisplayPoller.byteCount else { return }
            let cols = CGFloat(LiveDisplayPoller.columns)
            let rows = CGFloat(LiveDisplayPoller.rows)
            let cellW = size.width / cols
            let cellH = size.height / rows
            let insetX = cellW * 0.11
            let insetY = cellH * 0.11
            let pixelW = max(1, cellW - insetX * 2)
            let pixelH = max(1, cellH - insetY * 2)
            let corner = min(pixelW, pixelH) * 0.24
            let offColor = Color(red: 0.085, green: 0.11, blue: 0.098)

            for y in 0..<LiveDisplayPoller.rows {
                for x in 0..<LiveDisplayPoller.columns {
                    let base = (y * LiveDisplayPoller.columns + x) * 3
                    let r = rgb[base], g = rgb[base + 1], b = rgb[base + 2]
                    let rect = CGRect(x: CGFloat(x) * cellW + insetX, y: CGFloat(y) * cellH + insetY, width: pixelW, height: pixelH)
                    let path = Path(roundedRect: rect, cornerRadius: corner)
                    if r == 0 && g == 0 && b == 0 {
                        context.fill(path, with: .color(offColor))
                    } else {
                        let color = Color(red: Double(r) / 255.0, green: Double(g) / 255.0, blue: Double(b) / 255.0)
                        context.fill(path, with: .color(color))
                    }
                }
            }
        }
    }
}
