import SwiftUI
import CoreBluetooth

private enum ClockRoute: Hashable {
    case add
    case settings(UUID)
}

private enum WizardSheetRequest: Identifiable {
    case pair(PairingTarget)
    case configure(UUID)
    var id: String {
        switch self {
        case .pair(let target): return "pair-\(target.id.uuidString)"
        case .configure(let id): return "cfg-\(id.uuidString)"
        }
    }
}

struct MyClocksView: View {
    @EnvironmentObject var model: ClockModel
    @State private var path: [ClockRoute] = []
    @State private var inInitialOnboarding = false
    @State private var showingOnboarding = false
    @State private var onboardingEntry: OnboardingEntry = .welcome

    var body: some View {
        Group {
            if inInitialOnboarding || (model.clocks.isEmpty && path.isEmpty) {
                OnboardingFlowView(
                    bluetooth: model.bluetooth,
                    entry: .welcome,
                    embeddedWelcome: true,
                    onFinished: { id in
                        inInitialOnboarding = false
                        if let id { path = [.settings(id)] }
                    }
                )
            } else {
                NavigationStack(path: $path) {
                    ClockLibraryView(
                        openClock: { clock in
                            path = [.settings(clock.peripheral)]
                            Task { await model.connect(clock.peripheral) }
                        },
                        addClock: {
                            onboardingEntry = .welcome
                            showingOnboarding = true
                        }
                    )
                    .navigationDestination(for: ClockRoute.self) { route in
                        switch route {
                        case .add:
                            OnboardingFlowView(
                                bluetooth: model.bluetooth,
                                entry: .welcome,
                                onFinished: { id in
                                    if let id { path = [.settings(id)] } else { path = [] }
                                },
                                onCancel: { path = [] }
                            )
                        case .settings(let id):
                            // A clock switch starts asynchronously; never show the previous clock's settings.
                            if model.selected?.peripheral == id {
                                DeviceView()
                            } else {
                                AppHeroShell(hero: .compact, tone: .night, showBack: true) {
                                    PixelMatrixPreview(text: "HI!", dim: true)
                                        .frame(width: 244)
                                } topRight: {
                                    EmptyView()
                                } content: {
                                    HStack(spacing: 10) {
                                        SugarSpinner()
                                        Text("Connecting to your clock…")
                                            .font(.subheadline.weight(.medium))
                                            .foregroundStyle(SugarTheme.secondary)
                                    }
                                    .padding(18)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .background(SugarTheme.surface, in: RoundedRectangle(cornerRadius: 18))
                                } actions: {
                                    EmptyView()
                                }
                            }
                        }
                    }
                }
                .fullScreenCover(isPresented: $showingOnboarding) {
                    OnboardingFlowView(
                        bluetooth: model.bluetooth,
                        entry: onboardingEntry,
                        onFinished: { id in
                            showingOnboarding = false
                            if let id { path = [.settings(id)] }
                        },
                        onCancel: {
                            showingOnboarding = false
                        }
                    ).environmentObject(model)
                }
            }
        }
        .tint(SugarTheme.accent)
        .onAppear {
            if model.clocks.isEmpty { inInitialOnboarding = true }
        }
    }
}

/// 01. My clocks — matches `01-my-clocks.png` with green curved hero, LED mini-displays, and secondary Add button.
struct ClockLibraryView: View {
    @EnvironmentObject var model: ClockModel
    let openClock: (SavedClock) -> Void
    var addClock: () -> Void = {}

    private var hasFreshLiveReading: Bool {
        guard model.sessionReady,
              model.status["data_received"] as? Bool != false,
              let g = model.status["glucose"] as? Int, g > 0 else { return false }
        if (model.status["display_state"] as? String) == "STALE" { return false }
        let staleTimeoutMs = Double(model.settings["stale_timeout_min"] as? Int ?? 20) * 60_000
        if let ageMs = (model.status["data_age_ms"] as? NSNumber)?.doubleValue, ageMs > staleTimeoutMs {
            return false
        }
        return true
    }

    private var heroReadingText: String {
        if hasFreshLiveReading, let g = model.status["glucose"] as? Int {
            let useMMOL = model.settings["use_mmol"] as? Bool == true
            return useMMOL ? String(format: "%.1f >", Double(g) / 18.0) : "\(g) >"
        }
        return "HI!"
    }

    private func miniClockInfo(for clock: SavedClock) -> (text: String, dim: Bool, statusText: String, dotColor: Color) {
        let isSelected = clock.id == model.selected?.id
        let listStatus = model.listStatus(for: clock)
        if isSelected, model.needsSetup {
            return ("HI!", true, "Finish setup", Color(red: 0.788, green: 0.463, blue: 0.106))
        }
        if isSelected, let g = model.status["glucose"] as? Int, g > 0, model.status["data_received"] as? Bool != false {
            let useMMOL = model.settings["use_mmol"] as? Bool == true
            let val = useMMOL ? String(format: "%.1f", Double(g) / 18.0) : "\(g)"
            let unit = useMMOL ? "mmol/L" : "mg/dL"
            if hasFreshLiveReading {
                return ("\(val) >", false, "Live · \(val) \(unit)", SugarTheme.accent)
            }
            if model.sessionReady {
                return ("\(val)", true, "Old reading · \(val) \(unit)", Color(red: 0.788, green: 0.463, blue: 0.106))
            }
            let offlineLabel = listStatus?.text ?? "Not connected"
            return ("\(val)", true, "\(offlineLabel) · Last \(val) \(unit)", SugarTheme.secondary)
        }
        if let listStatus {
            let color: Color = {
                switch listStatus.level {
                case .connected: return SugarTheme.accent
                case .connecting: return Color(red: 0.788, green: 0.463, blue: 0.106)
                case .failed, .idle: return SugarTheme.secondary
                }
            }()
            return (listStatus.level == .connected ? "---" : "HI!", listStatus.level != .connected, listStatus.text, color)
        }
        return ("HI!", true, "Tap to open", SugarTheme.secondary)
    }

    var body: some View {
        AppHeroShell(hero: .compact, tone: .green, showBack: false) {
            PixelMatrixPreview(text: heroReadingText, tone: .on)
                .frame(width: 222)
        } topRight: {
            NavigationLink {
                TroubleshootingView()
            } label: {
                AppHeroIconButton(symbol: "questionmark", label: "Help")
            }
            .buttonStyle(.plain)
        } content: {
            Text("My clocks")
                .font(.system(size: 28, weight: .heavy, design: .rounded))
                .frame(maxWidth: .infinity, alignment: .center)
                .accessibilityAddTraits(.isHeader)

            VStack(spacing: 12) {
                ForEach(model.clocks) { clock in
                    let info = miniClockInfo(for: clock)
                    let isLoading = clock.id == model.selected?.id && (model.syncingSettings || (model.updatingClock && !model.sessionReady))
                    Button { openClock(clock) } label: {
                        HStack(spacing: 14) {
                            PixelMatrixPreview(
                                text: info.text,
                                tone: .on,
                                dim: info.dim,
                                cornerRadius: 11
                            )
                            .frame(width: 116)

                            VStack(alignment: .leading, spacing: 4) {
                                Text(clock.nickname)
                                    .font(.system(size: 18, weight: .semibold))
                                    .foregroundStyle(SugarTheme.text)
                                    .lineLimit(1)
                                HStack(spacing: 6) {
                                    if isLoading {
                                        SugarSpinner().scaleEffect(0.75)
                                    } else {
                                        Circle()
                                            .fill(info.dotColor)
                                            .frame(width: 8, height: 8)
                                    }
                                    Text(info.statusText)
                                        .font(.system(size: 14, weight: .medium))
                                        .foregroundStyle(info.dotColor)
                                        .lineLimit(1)
                                }
                            }

                            Spacer(minLength: 4)

                            Image(systemName: "chevron.right")
                                .font(.system(size: 13, weight: .semibold))
                                .foregroundStyle(SugarTheme.secondary.opacity(0.6))
                        }
                        .padding(.leading, 12)
                        .padding(.trailing, 16)
                        .padding(.vertical, 12)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(SugarTheme.surface, in: RoundedRectangle(cornerRadius: 22))
                        .contentShape(RoundedRectangle(cornerRadius: 22))
                    }
                    .buttonStyle(.plain)
                    .disabled(!model.canChooseAnotherClock && model.selected?.peripheral != clock.peripheral)
                    .contextMenu {
                        Button("Remove clock", role: .destructive) {
                            model.remove(clock)
                        }
                        .disabled(!model.canChooseAnotherClock)
                    }
                }

                if model.reconnecting, !model.updatingClock {
                    Button("Stop syncing") { model.cancelConnection() }
                        .buttonStyle(SugarButtonStyle(prominent: false))
                }
            }
        } actions: {
            Button { addClock() } label: {
                Label("Add a clock", systemImage: "plus")
            }
            .buttonStyle(SugarButtonStyle(prominent: false))
            .disabled(!model.canChooseAnotherClock)
        }
        .task {
            while !Task.isCancelled {
                await model.refreshAvailability()
                try? await Task.sleep(for: .seconds(15))
            }
        }
    }
}

/// Clocks already on this iPhone's Wi-Fi can be added without pairing.
struct LocalDiscoveryView: View {
    @EnvironmentObject var model: ClockModel
    @ObservedObject var network: LocalClockNetwork
    var onConnected: (UUID) -> Void = { _ in }
    @State private var address = ""
    @State private var addressMessage = ""
    @State private var checkingAddress = false
    private var newClocks: [LocalClockCandidate] {
        network.candidates.filter { candidate in !model.clocks.contains(where: { $0.id == candidate.identity }) }
    }
    private func add(_ candidate: LocalClockCandidate) async {
        await model.addLocalClock(candidate)
        if model.sessionReady, model.selected?.id == candidate.identity, let id = model.selected?.peripheral { onConnected(id) }
    }
    private func search() async {
        let found = await network.discover()
        model.rememberLocalHosts(found)
    }
    var body: some View {
        SugarCard(title: "On your Wi-Fi") {
            Text("Clocks on the same Wi-Fi as this iPhone connect instantly, without pairing.")
                .font(.subheadline).foregroundStyle(SugarTheme.secondary)
            ForEach(newClocks) { candidate in
                Button { Task { await add(candidate) } } label: {
                    DestinationRow(title: candidate.name, subtitle: "\(candidate.host) · Firmware \(candidate.firmware)", symbol: "wifi")
                }.buttonStyle(.plain).disabled(model.busy || model.updatingClock)
            }
            if network.searching {
                HStack(spacing: 8) { SugarSpinner(); Text("Searching…").font(.subheadline).foregroundStyle(SugarTheme.secondary) }
            } else if network.searched, newClocks.isEmpty {
                Text(network.candidates.isEmpty ? "No clocks found on this Wi-Fi." : "Every clock on this Wi-Fi is already in My Clocks.")
                    .font(.subheadline).foregroundStyle(SugarTheme.secondary)
            }
            Button { Task { await search() } } label: { Label("Search Wi-Fi", systemImage: "magnifyingglass") }
                .buttonStyle(SugarButtonStyle(prominent: false)).disabled(network.searching || model.busy || model.updatingClock)
            DisclosureGroup("Enter the clock’s address") {
                VStack(alignment: .leading, spacing: 10) {
                    TextField("192.168.1.50", text: $address).fieldSurface()
                        .keyboardType(.numbersAndPunctuation).textInputAutocapitalization(.never).autocorrectionDisabled()
                        .accessibilityLabel("Clock IP address")
                    Button {
                        Task {
                            guard let host = LocalClockIdentity.normalizedHost(address) else {
                                addressMessage = "Enter an address like 192.168.1.50."
                                return
                            }
                            checkingAddress = true; addressMessage = ""
                            defer { checkingAddress = false }
                            guard let candidate = await network.probe(host: host) else {
                                addressMessage = "No SugarClock answered at \(host)."
                                return
                            }
                            await add(candidate)
                        }
                    } label: {
                        HStack(spacing: 8) { if checkingAddress { SugarSpinner() }; Text("Connect") }
                    }.buttonStyle(SugarButtonStyle()).disabled(checkingAddress || address.isEmpty || model.busy || model.updatingClock)
                    if !addressMessage.isEmpty { Text(addressMessage).font(.footnote).foregroundStyle(SugarTheme.secondary) }
                }.padding(.top, 8)
            }.font(.subheadline).tint(SugarTheme.accent)
        }.task {
            if !Task.isCancelled { await search() }
        }
    }
}

struct DiscoveryView: View {
    @EnvironmentObject var model: ClockModel
    @ObservedObject var bluetooth: BluetoothTransport
    var onSelectBluetooth: (PairingTarget) -> Void = { _ in }
    var onOpenSaved: (SavedClock) -> Void = { _ in }
    private var newDevices: [CBPeripheral] {
        bluetooth.sortedByProximity(bluetooth.devices.filter { device in !model.clocks.contains(where: { $0.peripheral == device.identifier }) })
    }
    private var savedDevices: [(CBPeripheral, SavedClock)] {
        bluetooth.sortedByProximity(bluetooth.devices).compactMap { device in
            guard let saved = model.clocks.first(where: { $0.peripheral == device.identifier }) else { return nil }
            return (device, saved)
        }
    }
    var body: some View {
        SugarCard(title: "Nearby with Bluetooth") {
            ForEach(newDevices, id: \.identifier) { device in
                let name = bluetooth.displayName(for: device)
                Button {
                    onSelectBluetooth(PairingTarget(id: device.identifier, name: name))
                } label: { DestinationRow(title: name, subtitle: bluetooth.proximityLabel(for: device), symbol: "plus.circle") }
                    .buttonStyle(.plain).disabled(model.busy || model.updatingClock)
            }
            if !savedDevices.isEmpty {
                if !newDevices.isEmpty { SugarDivider(inset: 53) }
                ForEach(savedDevices, id: \.0.identifier) { device, saved in
                    Button { onOpenSaved(saved) } label: {
                        DestinationRow(title: bluetooth.displayName(for: device), subtitle: "Already in My Clocks (\(saved.nickname))", symbol: "checkmark.circle", status: .connected)
                    }.buttonStyle(.plain).disabled(model.busy || model.updatingClock)
                }
            }
            Button { bluetooth.scan() } label: { Label("Search nearby", systemImage: "magnifyingglass") }
                .buttonStyle(SugarButtonStyle(prominent: false)).disabled(model.busy || model.updatingClock)
        }.task {
            if await model.prepareToAddClock(), !Task.isCancelled { bluetooth.scan() }
        }.onDisappear {
            if !model.reconnecting, !model.busy { bluetooth.stopScan() }
            if !model.sessionReady { model.cancelConnection() }
        }
    }
}

/// 24. Help & 25. Help topic sheet — matches `24-help.png` and `25-help-topic.png`.
private struct HelpTopic: Identifiable {
    let id: String
    let symbol: String
    let title: String
    let subtitle: String
    let steps: [String]
    let showHardwareButtons: Bool
}

struct TroubleshootingView: View {
    @EnvironmentObject var model: ClockModel
    @State private var activeTopic: HelpTopic?

    private let topics: [HelpTopic] = [
        HelpTopic(
            id: "not-found",
            symbol: "powerplug",
            title: "Clock not found",
            subtitle: "Try these in order.",
            steps: [
                "Check that the clock is plugged in and showing the time",
                "Put your iPhone on the same Wi-Fi as the clock",
                "Keep your iPhone within a few steps of the clock"
            ],
            showHardwareButtons: false
        ),
        HelpTopic(
            id: "readings",
            symbol: "drop.fill",
            title: "Readings stopped",
            subtitle: "Check your connection and sign-in.",
            steps: [
                "Open Check connection in Clock settings to see which step failed",
                "Make sure your Dexcom, Libre, or Nightscout login is still active",
                "Check that your Wi-Fi network has internet access"
            ],
            showHardwareButtons: false
        ),
        HelpTopic(
            id: "wifi",
            symbol: "wifi",
            title: "Wi-Fi won’t connect",
            subtitle: "SugarClock uses 2.4 GHz Wi-Fi.",
            steps: [
                "Choose a 2.4 GHz network (5 GHz-only networks won’t appear)",
                "Double-check the Wi-Fi password for typos",
                "If a test fails, your clock automatically keeps its previous network"
            ],
            showHardwareButtons: false
        ),
        HelpTopic(
            id: "pair",
            symbol: "dot.radiowaves.left.and.right",
            title: "Pair or replace a phone",
            subtitle: "Use the buttons on top of the clock.",
            steps: [
                "Hold the middle button for 3 seconds, then let go when PAIR appears",
                "Enter the 6-digit code shown on the display",
                "If re-pairing the same phone, forget SugarClock in iPhone Bluetooth Settings first"
            ],
            showHardwareButtons: true
        ),
        HelpTopic(
            id: "offline",
            symbol: "pencil",
            title: "Changing settings offline",
            subtitle: "Edit anytime, send when nearby.",
            steps: [
                "Make changes across any screen — they wait safely on your iPhone",
                "Tap the bottom bar to review or drop individual edits",
                "Tap Send to clock when you’re back on the same Wi-Fi or near the clock"
            ],
            showHardwareButtons: false
        ),
        HelpTopic(
            id: "about",
            symbol: "book.fill",
            title: "What SugarClock can do",
            subtitle: "Your glucose and more, at a glance.",
            steps: [
                "Live blood sugar from Dexcom Share, FreeStyle Libre, or Nightscout",
                "Audible low & high alarms with one-tap middle-button snooze",
                "Time, Weather, Pixel Pets, Pomodoro, Countdown, Stopwatch, and System Monitor"
            ],
            showHardwareButtons: false
        ),
    ]

    var body: some View {
        AppHeroShell(hero: .compact, tone: .green, showBack: true) {
            AppHeroBadge(symbol: "questionmark", color: SugarTheme.accent)
        } topRight: {
            EmptyView()
        } content: {
            Text("How can we help?")
                .font(.system(size: 28, weight: .heavy, design: .rounded))
                .frame(maxWidth: .infinity, alignment: .center)
                .accessibilityAddTraits(.isHeader)

            AppGroup {
                ForEach(Array(topics.enumerated()), id: \.element.id) { idx, topic in
                    Button { activeTopic = topic } label: {
                        AppListRow(symbol: topic.symbol, title: topic.title, showChevron: true)
                    }
                    .buttonStyle(.plain)
                    if idx < topics.count - 1 {
                        SugarDivider(inset: 60)
                    }
                }
            }
        } actions: {
            Link("Visit SugarClock.com", destination: URL(string: "https://sugarclock.com")!)
                .font(.system(size: 16, weight: .medium))
                .foregroundStyle(SugarTheme.secondary)
                .frame(maxWidth: .infinity)
                .frame(height: 44)
        }
        .sheet(item: $activeTopic) { topic in
            ScrollView(showsIndicators: false) {
                VStack(spacing: 18) {
                    VStack(spacing: 6) {
                        Text(topic.title)
                            .font(.system(size: 24, weight: .heavy, design: .rounded))
                            .multilineTextAlignment(.center)
                        Text(topic.subtitle)
                            .font(.system(size: 16))
                            .foregroundStyle(SugarTheme.secondary)
                            .multilineTextAlignment(.center)
                    }
                    .padding(.top, 16)

                    if topic.showHardwareButtons {
                        HardwareButtonsDiagram()
                    }

                    VStack(spacing: 10) {
                        ForEach(Array(topic.steps.enumerated()), id: \.offset) { idx, step in
                            NumberedStepRow(number: idx + 1, text: step)
                        }
                    }

                    Button("Got it") { activeTopic = nil }
                        .buttonStyle(SugarButtonStyle(prominent: true))
                        .padding(.top, 4)
                }
                .padding(.horizontal, 24)
                .padding(.bottom, 24)
            }
            .background(SugarTheme.background.ignoresSafeArea())
            .presentationDetents([.medium, .large])
            .presentationDragIndicator(.visible)
            .presentationCornerRadius(30)
        }
    }
}
