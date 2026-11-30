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
    private var etag: String?

    init() {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 3
        config.timeoutIntervalForResource = 5
        config.waitsForConnectivity = false
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.urlCache = nil
        session = URLSession(configuration: config)
    }

    func start(host: String?) {
        #if DEBUG
        if ScreenshotPreview.requestedScreen != nil {
            loadSamplePreviewFrame()
            return
        }
        #endif
        guard let host, !host.isEmpty else {
            stop()
            return
        }
        if activeHost == host, pollTask != nil { return }
        stop()
        activeHost = host
        pollTask = Task { [weak self] in
            guard let self else { return }
            while !Task.isCancelled {
                let delayMs = await self.fetchOnce(host: host)
                try? await Task.sleep(for: .milliseconds(delayMs))
            }
        }
    }

    func stop() {
        pollTask?.cancel()
        pollTask = nil
        activeHost = nil
        etag = nil
        live = false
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

    func step(_ direction: String) async {
        guard let host = activeHost, !switching else { return }
        guard let url = URL(string: "http://\(host)/api/display/\(direction)") else { return }
        switching = true
        defer { switching = false }
        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.timeoutInterval = 3
        if let (data, resp) = try? await session.data(for: req),
           let http = resp as? HTTPURLResponse, (200..<300).contains(http.statusCode),
           let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
           let mode = json["mode"] as? String {
            modeName = Self.friendlyMode(mode)
        }
        try? await Task.sleep(for: .milliseconds(160))
        _ = await fetchOnce(host: host)
    }

    private func fetchOnce(host: String) async -> Int {
        guard let url = URL(string: "http://\(host)/api/display/frame") else { return 1500 }
        var req = URLRequest(url: url)
        req.cachePolicy = .reloadIgnoringLocalCacheData
        if let etag { req.setValue(etag, forHTTPHeaderField: "If-None-Match") }
        do {
            let (data, response) = try await session.data(for: req)
            guard !Task.isCancelled, let http = response as? HTTPURLResponse else { return 500 }
            if let mode = http.value(forHTTPHeaderField: "X-Display-Mode"), !mode.isEmpty {
                modeName = Self.friendlyMode(mode)
            }
            switch http.statusCode {
            case 204:
                return 250
            case 304:
                live = true
                return 350
            case 200 where data.count == Self.byteCount:
                rgb = [UInt8](data)
                etag = http.value(forHTTPHeaderField: "ETag")
                hasFrame = true
                live = true
                return 350
            default:
                live = false
                return 1500
            }
        } catch {
            live = false
            return 1500
        }
    }

    static func friendlyMode(_ raw: String) -> String {
        let map: [String: String] = [
            "GLUCOSE": "Blood Sugar",
            "TREND": "Trend",
            "TIME": "Clock",
            "DATE": "Date",
            "WEATHER": "Weather",
            "AMBIENT_CREATURE": "Display Pet",
            "AMBIENT_FISH": "Display Pet",
            "TIMER": "Pomodoro",
            "STOPWATCH": "Stopwatch",
            "SYSMON": "System Monitor",
            "COUNTDOWN": "Countdown",
            "NOTIFY": "Notification",
            "MESSAGE": "Message",
            "CONNECTION_INFO": "Connection",
            "STALE": "Stale Reading",
            "NO_DATA": "Waiting for Data",
            "NO_WIFI": "No Wi-Fi",
            "NO_CFG": "Setup Needed",
            "NET_LIMITED": "Limited Network",
            "SETUP_AP": "Setup Mode",
            "BOOT": "Starting Up",
        ]
        return map[raw] ?? raw.replacingOccurrences(of: "_", with: " ").capitalized
    }
}

/// Real-time 32x8 LED matrix mirror shown inside the night hero at the top of `DeviceView`
/// (or standalone inside a `SugarCard`).
struct LiveClockDisplayCard: View {
    @EnvironmentObject var model: ClockModel
    @Environment(\.scenePhase) private var scenePhase
    @StateObject private var poller = LiveDisplayPoller()
    var embeddedInHero: Bool = false

    private var clockHost: String? {
        model.activeLink?.host ?? model.selected?.host ?? (model.status["wifi_ip"] as? String).flatMap { $0.isEmpty ? nil : $0 }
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
        .onDisappear { poller.stop() }
        .onChange(of: clockHost) { _, _ in syncPolling() }
        .onChange(of: model.busy) { _, _ in syncPolling() }
        .onChange(of: model.settingsUpdatePhase) { _, _ in syncPolling() }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { syncPolling() } else { poller.stop() }
        }
    }

    private var displayContent: some View {
        VStack(spacing: 14) {
            // Sleek TC001 dark chassis + 32x8 pixel matrix
            ZStack {
                if poller.hasFrame {
                    MatrixPixelCanvas(rgb: poller.rgb)
                        .aspectRatio(4, contentMode: .fit)
                        .clipShape(RoundedRectangle(cornerRadius: 10))
                        .accessibilityLabel(poller.modeName.isEmpty ? "Live clock display" : "Live clock display: \(poller.modeName)")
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
                            .fill(poller.live ? SugarTheme.accent : SugarTheme.secondary.opacity(0.45))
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
            Task { await poller.step(direction) }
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
            if let g = model.status["glucose"] as? Int, g > 0 {
                let useMMOL = model.settings["use_mmol"] as? Bool == true
                let formatted = useMMOL ? String(format: "%.1f", Double(g) / 18.0) : "\(g)"
                HStack(spacing: 6) {
                    Text(formatted)
                        .font(.system(size: 28, weight: .bold, design: .monospaced))
                        .foregroundStyle(SugarTheme.ledMint)
                    if let trend = model.status["trend"] as? String {
                        Text(Self.trendSymbol(trend))
                            .font(.system(size: 22, weight: .bold))
                            .foregroundStyle(SugarTheme.ledMint)
                    }
                }
            } else {
                HStack(spacing: 8) {
                    if clockHost != nil { ProgressView().tint(.white.opacity(0.6)).scaleEffect(0.8) }
                    Text(clockHost != nil ? "Loading display…" : "Connected via Bluetooth")
                        .font(.caption.monospaced())
                        .foregroundStyle(Color.white.opacity(0.55))
                }
            }
        }
    }

    private func syncPolling() {
        guard scenePhase == .active, !model.busy, model.settingsUpdatePhase == .idle else {
            poller.stop()
            return
        }
        poller.start(host: clockHost)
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
