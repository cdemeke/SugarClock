import SwiftUI
import CoreBluetooth

/// Entry point into the redesigned SugarClock onboarding flow (`onboarding-redesign-v2`).
enum OnboardingEntry: Equatable {
    case welcome
    case plugIn
    case alreadySetUp
    case resumeSetup
}

/// Complete guided onboarding flow matching the v2 redesign:
/// Welcome -> Plug in (+ Help sheet) -> Found clock / Found Wi-Fi -> Enter code (+ Error)
/// -> Say hi -> Where will it live? -> Choose Wi-Fi (+ Password sheet)
/// -> Reading source -> Sign in -> Out of range alarms -> You're all set.
struct OnboardingFlowView: View {
    @EnvironmentObject var model: ClockModel
    @ObservedObject var bluetooth: BluetoothTransport

    let entry: OnboardingEntry
    let embeddedWelcome: Bool
    var onFinished: (UUID?) -> Void = { _ in }
    var onCancel: () -> Void = {}

    enum Screen: Equatable {
        case welcome
        case plugIn
        case foundBluetooth
        case foundWiFi
        case enterCode
        case failedPair
        case sayHi
        case room
        case wifi
        case source
        case signIn
        case alarms
        case done
    }

    // Navigation state
    @State private var screen: Screen = .welcome
    @State private var history: [Screen] = []
    @State private var showPlugHelp = false
    @State private var showWiFiPasswordSheet = false
    @State private var showManualIPSheet = false

    // Discovery & pairing
    @State private var selectedPeripheralID: UUID?
    @State private var selectedPeripheralName = "SugarClock"
    @State private var localCandidates: [LocalClockCandidate] = []
    @State private var selectedLocalID: String?
    @State private var searchingWiFiClocks = false
    @State private var manualHost = ""
    @State private var manualHostError = ""
    @State private var checkingManualHost = false
    @State private var addingExistingClock = false
    @State private var existingClockAdded = false
    @State private var pairError = ""
    @State private var pairAttempt = 0
    @State private var flashToken = 0

    // Room / naming (Step 2)
    @State private var selectedRoom = "Bedroom"
    @State private var customRoom = ""

    // Wi-Fi (Step 3)
    @State private var wifiNetworks: [NearbyNetwork] = []
    @State private var wifiSearched = false
    @State private var selectedSSID = ""
    @State private var selectedNetworkOpen = false
    @State private var selectedNetworkEnterprise = false
    @State private var chooseOtherNetwork = false
    @State private var manualSSID = ""
    @State private var wifiPassword = ""
    @State private var wifiIdentity = ""
    @State private var wifiEnterprise = false
    @State private var showWiFiPw = false
    @State private var joiningWiFi = false
    @State private var wifiError = ""

    private enum SourceSyncStatus: Equatable {
        case idle
        case syncing(title: String, detail: String)
        case failed(String)
    }

    // Blood sugar (Step 4)
    @State private var selectedSource = 1 // 1 = Dexcom, 3 = Libre, 0 = Nightscout, 2 = Demo
    @State private var dexcomUser = ""
    @State private var dexcomPass = ""
    @State private var dexcomUS = true
    @State private var libreEmail = ""
    @State private var librePass = ""
    @State private var nightscoutURL = ""
    @State private var nightscoutToken = ""
    @State private var showSourcePw = false
    @State private var connectingSource = false
    @State private var sourceConnectingLabel = "Connecting…"
    @State private var sourceError = ""
    @State private var sourceSyncStatus: SourceSyncStatus = .idle
    @State private var sourceNeedsSave = true
    @State private var sourceBackgroundTask: Task<Void, Never>?

    // Alarms (Step 5)
    @State private var selectedAlarm = "both" // "both", "low", "none"
    @State private var savingAlarms = false
    @State private var alarmError = ""
    @State private var playingAlarmSound = false
    @State private var alarmPreviewTask: Task<Void, Never>?

    // Floating toast
    @State private var toastText: String?

    #if DEBUG
    var previewScreen: Screen? = nil
    var previewPlugHelp: Bool = false
    var previewWiFiSheet: Bool = false
    var previewStatic: Bool = false
    #endif

    init(
        bluetooth: BluetoothTransport,
        entry: OnboardingEntry = .welcome,
        embeddedWelcome: Bool = false,
        onFinished: @escaping (UUID?) -> Void = { _ in },
        onCancel: @escaping () -> Void = {}
    ) {
        self.bluetooth = bluetooth
        self.entry = entry
        self.embeddedWelcome = embeddedWelcome
        self.onFinished = onFinished
        self.onCancel = onCancel
    }

    #if DEBUG
    init(
        bluetooth: BluetoothTransport,
        previewScreen: Screen,
        plugHelp: Bool = false,
        wifiSheet: Bool = false,
        source: Int = 1,
        room: String = "Bedroom",
        existing: Bool = false
    ) {
        self.bluetooth = bluetooth
        self.entry = .welcome
        self.embeddedWelcome = false
        self.previewScreen = previewScreen
        self.previewPlugHelp = plugHelp
        self.previewWiFiSheet = wifiSheet
        self.previewStatic = true
        self._selectedSource = State(initialValue: source)
        self._selectedRoom = State(initialValue: room)
        self._existingClockAdded = State(initialValue: existing)
    }
    #endif

    // MARK: - Palette
    private static let heroGreen = Color(red: 0.133, green: 0.643, blue: 0.365)      // #22A45D
    private static let heroGreenSoft = Color(red: 0.239, green: 0.718, blue: 0.443)  // #3DB771
    private static let heroNight = Color(red: 0.055, green: 0.153, blue: 0.106)      // #0E271B
    private static let heroNightSoft = Color(red: 0.086, green: 0.227, blue: 0.157)  // #163A28
    private static let brand = Color(red: 0.094, green: 0.541, blue: 0.290)          // #188A4A
    private static let brandTint = SugarTheme.adaptive(0xE4F4EA, 0x163222)
    private static let subtleFill = SugarTheme.adaptive(0xF2F6F3, 0x1A211D)
    private static let pageBackground = SugarTheme.adaptive(0xFFFFFF, 0x0F1117)
    private static let lineColor = SugarTheme.adaptive(0xDCE5DF, 0x2B332E)

    private let roomOptions: [(name: String, symbol: String)] = [
        ("Bedroom", "bed.double"),
        ("Kitchen", "fork.knife"),
        ("Desk", "desktopcomputer"),
        ("Living room", "sofa"),
        ("Somewhere else", "mappin.and.ellipse"),
    ]

    private var computedClockName: String {
        if existingClockAdded { return model.selected?.nickname ?? "SugarClock" }
        if selectedRoom == "Somewhere else" {
            let trimmed = customRoom.trimmingCharacters(in: .whitespacesAndNewlines)
            return trimmed.isEmpty ? "My Clock" : (trimmed.lowercased().hasSuffix("clock") ? trimmed : "\(trimmed) Clock")
        }
        return "\(selectedRoom.capitalized) Clock"
    }

    private var nearbyBLEDevices: [CBPeripheral] {
        bluetooth.sortedByProximity(bluetooth.devices)
    }

    private var activeSSIDLabel: String {
        if chooseOtherNetwork {
            let m = manualSSID.trimmingCharacters(in: .whitespacesAndNewlines)
            return m.isEmpty ? "Other network" : m
        }
        if !selectedSSID.isEmpty { return selectedSSID }
        return model.settings["wifi_ssid"] as? String ?? "Wi-Fi"
    }

    private var sourceRecapLabel: String {
        switch selectedSource {
        case 1: return "Dexcom"
        case 3: return "FreeStyle Libre"
        case 0: return "Nightscout"
        default: return "Sample readings"
        }
    }

    private var alarmRecapLabel: String {
        switch selectedAlarm {
        case "low": return "Lows only"
        case "none": return "No alarm"
        default: return "Lows and highs"
        }
    }

    // MARK: - Body
    var body: some View {
        ZStack(alignment: .top) {
            Self.pageBackground.ignoresSafeArea()

            VStack(spacing: 0) {
                heroSection
                ScrollView(showsIndicators: false) {
                    VStack(spacing: 20) {
                        contentSection
                    }
                    .padding(.horizontal, 24)
                    .padding(.top, 20)
                    .padding(.bottom, 16)
                }
                .scrollDismissesKeyboard(.interactively)

                actionsSection
                    .padding(.horizontal, 24)
                    .padding(.top, 8)
                    .padding(.bottom, 22)
            }
            .ignoresSafeArea(edges: .top)

            if let toast = toastText {
                HStack(spacing: 8) {
                    Image(systemName: "checkmark")
                        .font(.system(size: 14, weight: .bold))
                        .foregroundStyle(Self.brand)
                    Text(toast)
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(SugarTheme.text)
                }
                .padding(.vertical, 10)
                .padding(.horizontal, 16)
                .background(SugarTheme.card, in: Capsule())
                .shadow(color: Color.black.opacity(0.18), radius: 14, x: 0, y: 6)
                .padding(.top, 64)
                .transition(.move(edge: .top).combined(with: .opacity))
                .zIndex(20)
            }

            if showPlugHelp {
                plugHelpOverlay.zIndex(30)
            }
        }
        .toolbar(.hidden, for: .navigationBar)
        .sheet(isPresented: $showWiFiPasswordSheet) {
            wifiPasswordSheetContent
                .presentationDetents([.medium, .large])
                .presentationDragIndicator(.visible)
                .presentationCornerRadius(28)
                .interactiveDismissDisabled(joiningWiFi)
        }
        .sheet(isPresented: $showManualIPSheet) {
            manualIPSheetContent
                .presentationDetents([.medium])
                .presentationDragIndicator(.visible)
                .presentationCornerRadius(28)
                .interactiveDismissDisabled(checkingManualHost)
        }
        .onAppear { bootstrapOnAppear() }
        .onDisappear {
            stopAlarmPreview()
            stopBackgroundSourceSync()
            #if DEBUG
            if previewStatic { return }
            #endif
            if !model.reconnecting, !model.busy { bluetooth.stopScan() }
        }
        .onChange(of: dexcomUser) { _, _ in markSourceCredentialsEdited() }
        .onChange(of: dexcomPass) { _, _ in markSourceCredentialsEdited() }
        .onChange(of: dexcomUS) { _, _ in markSourceCredentialsEdited() }
        .onChange(of: libreEmail) { _, _ in markSourceCredentialsEdited() }
        .onChange(of: librePass) { _, _ in markSourceCredentialsEdited() }
        .onChange(of: nightscoutURL) { _, _ in markSourceCredentialsEdited() }
        .onChange(of: nightscoutToken) { _, _ in markSourceCredentialsEdited() }
        .onChange(of: bluetooth.devices.count) { _, _ in
            syncDefaultBluetoothSelection()
        }
        .task(id: pairAttempt) {
            #if DEBUG
            if previewStatic { return }
            #endif
            guard screen == .enterCode, let id = selectedPeripheralID else { return }
            await performBluetoothPairing(peripheralID: id)
        }
    }

    // MARK: - Hero Section
    private var heroToneIsNight: Bool {
        switch screen {
        case .plugIn, .foundBluetooth, .foundWiFi, .enterCode, .failedPair, .alarms: return true
        default: return false
        }
    }

    private var heroHeight: CGFloat {
        switch screen {
        case .welcome, .plugIn, .foundBluetooth, .foundWiFi, .failedPair, .sayHi: return 390
        case .enterCode, .done: return 340
        case .room, .wifi, .source, .signIn, .alarms: return 238
        }
    }

    private var stepNumber: Int? {
        switch screen {
        case .plugIn, .foundBluetooth, .enterCode, .failedPair, .sayHi: return 1
        case .room: return 2
        case .wifi: return 3
        case .source, .signIn: return 4
        case .alarms: return 5
        default: return nil
        }
    }

    private var showsBackButton: Bool {
        if screen == .done { return false }
        if screen == .welcome { return !embeddedWelcome }
        return true
    }

    private var leftButtonSymbol: String {
        (screen == .welcome && !embeddedWelcome) ? "xmark" : "chevron.left"
    }

    private var heroSection: some View {
        let baseColor = heroToneIsNight ? Self.heroNight : Self.heroGreen
        let softColor = heroToneIsNight ? Self.heroNightSoft : Self.heroGreenSoft

        return ZStack {
            CurvedHeroShape()
                .fill(baseColor)

            // Artwork centered below top bar
            ZStack {
                heroArtwork(softColor: softColor)
            }
            .padding(.top, 78)
            .padding(.bottom, 24)
            .frame(maxWidth: .infinity, maxHeight: .infinity)

            // Top bar overlay
            VStack {
                HStack {
                    if showsBackButton {
                        Button { goBack() } label: {
                            Image(systemName: leftButtonSymbol)
                                .font(.system(size: 17, weight: .semibold))
                                .foregroundStyle(.white)
                                .frame(width: 40, height: 40)
                                .background(Color.white.opacity(0.16), in: Circle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel(leftButtonSymbol == "xmark" ? "Close" : "Back")
                    } else {
                        Color.clear.frame(width: 40, height: 40)
                    }

                    Spacer()

                    if let step = stepNumber {
                        HStack(spacing: 5) {
                            ForEach(1...5, id: \.self) { idx in
                                Capsule()
                                    .fill(idx <= step ? Color.white : Color.white.opacity(0.30))
                                    .frame(width: 20, height: 4)
                            }
                        }
                        .accessibilityLabel("Step \(step) of 5")
                    }

                    Spacer()

                    topRightControl
                }
                .padding(.horizontal, 18)
                .padding(.top, 56)
                Spacer()
            }
        }
        .frame(height: heroHeight)
        .frame(maxWidth: .infinity)
        .clipped()
    }

    @ViewBuilder
    private var topRightControl: some View {
        switch screen {
        case .plugIn, .foundBluetooth, .enterCode, .failedPair:
            Button { withAnimation(.spring(response: 0.32, dampingFraction: 0.85)) { showPlugHelp = true } } label: {
                Image(systemName: "questionmark.circle")
                    .font(.system(size: 19, weight: .medium))
                    .foregroundStyle(.white)
                    .frame(width: 40, height: 40)
                    .background(Color.white.opacity(0.16), in: Circle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Help")
        case .room, .wifi, .source, .signIn, .alarms:
            Button("Later") {
                onFinished(model.selected?.peripheral)
            }
            .font(.system(size: 15, weight: .medium))
            .foregroundStyle(Color.white.opacity(0.88))
            .frame(minWidth: 40, minHeight: 40, alignment: .trailing)
        default:
            Color.clear.frame(width: 40, height: 40)
        }
    }

    @ViewBuilder
    private func heroArtwork(softColor: Color) -> some View {
        switch screen {
        case .welcome:
            ZStack {
                Circle().fill(softColor).frame(width: 264, height: 264)
                SparkleOverlay(dense: false)
                PixelClockArt(text: "118 >", tone: .normal, animation: .steady)
                    .frame(width: 274, height: 94)
            }
        case .plugIn:
            ZStack {
                Circle().stroke(Color.white.opacity(0.14), lineWidth: 1.5).frame(width: 280, height: 280)
                PowerCableShape()
                    .stroke(Color(red: 0.18, green: 0.318, blue: 0.255), style: StrokeStyle(lineWidth: 6, lineCap: .round))
                    .frame(width: 280, height: 150)
                    .offset(x: 68, y: 112)
                PixelClockArt(text: "PAIR", tone: .normal, animation: .blink)
                    .frame(width: 274, height: 94)
            }
        case .foundBluetooth:
            ZStack {
                RadarRingsView()
                PixelClockArt(text: "PAIR", tone: .normal, animation: .blink)
                    .frame(width: 274, height: 94)
            }
        case .foundWiFi:
            ZStack {
                RadarRingsView()
                PixelClockArt(text: "118 >", tone: .normal, animation: .steady)
                    .frame(width: 274, height: 94)
            }
        case .enterCode:
            ZStack {
                Circle().stroke(Color.white.opacity(0.15), lineWidth: 1.5).frame(width: 292, height: 292)
                PixelClockArt(text: "482910", tone: .normal, animation: .steady)
                    .frame(width: 298, height: 102)
            }
        case .failedPair:
            PixelClockArt(text: "PAIR", tone: .normal, animation: .dim)
                .frame(width: 274, height: 94)
        case .sayHi:
            ZStack {
                Circle().fill(softColor).frame(width: 264, height: 264)
                SparkleOverlay(dense: false)
                PixelClockArt(text: "HI!", tone: .normal, animation: .flash(flashToken))
                    .frame(width: 274, height: 94)
            }
        case .room:
            ZStack {
                Circle().fill(softColor).frame(width: 158, height: 158)
                VStack(spacing: 0) {
                    PixelClockArt(text: "HI!", tone: .normal, animation: .steady)
                        .frame(width: 196, height: 67)
                    RoundedRectangle(cornerRadius: 6)
                        .fill(Color.white.opacity(0.28))
                        .frame(width: 230, height: 10)
                        .offset(y: -2)
                    HStack {
                        Rectangle().fill(Color.white.opacity(0.18)).frame(width: 5, height: 15)
                        Spacer()
                        Rectangle().fill(Color.white.opacity(0.18)).frame(width: 5, height: 15)
                    }
                    .frame(width: 178)
                }
                .offset(y: 6)
            }
        case .wifi:
            ZStack {
                Circle().fill(softColor).frame(width: 158, height: 158)
                Circle().fill(Color.white).frame(width: 86, height: 86)
                    .shadow(color: Color.black.opacity(0.20), radius: 14, x: 0, y: 8)
                Image(systemName: "wifi")
                    .font(.system(size: 36, weight: .semibold))
                    .foregroundStyle(Self.brand)
            }
        case .source:
            ZStack {
                Circle().fill(softColor).frame(width: 158, height: 158)
                Circle().fill(Color.white).frame(width: 86, height: 86)
                    .shadow(color: Color.black.opacity(0.20), radius: 14, x: 0, y: 8)
                Image(systemName: "waveform.path.ecg")
                    .font(.system(size: 34, weight: .semibold))
                    .foregroundStyle(Self.brand)
            }
        case .signIn:
            ZStack {
                Circle().fill(softColor).frame(width: 158, height: 158)
                ZStack(alignment: .bottomTrailing) {
                    Circle().fill(Color.white).frame(width: 86, height: 86)
                        .shadow(color: Color.black.opacity(0.20), radius: 14, x: 0, y: 8)
                        .overlay {
                            SourceBrandMark(source: selectedSource, size: 50)
                        }
                    Circle().fill(Color(red: 0.06, green: 0.10, blue: 0.08))
                        .frame(width: 30, height: 30)
                        .overlay(Circle().stroke(Self.heroGreen, lineWidth: 3))
                        .overlay {
                            Image(systemName: "lock.fill")
                                .font(.system(size: 12, weight: .bold))
                                .foregroundStyle(.white)
                        }
                        .offset(x: 3, y: 2)
                }
            }
        case .alarms:
            let useMMOL = model.settings["use_mmol"] as? Bool == true
            ZStack {
                Circle().fill(softColor).frame(width: 158, height: 158)
                if playingAlarmSound {
                    RadarRingsView()
                }
                PixelClockArt(
                    text: useMMOL ? "3.1 v" : "55 v",
                    tone: .low,
                    animation: playingAlarmSound ? .flash(flashToken) : .blink
                )
                .frame(width: 224, height: 77)
            }
        case .done:
            ZStack {
                Circle().fill(softColor).frame(width: 236, height: 236)
                SparkleOverlay(dense: true)
                PixelClockArt(text: "118 >", tone: .normal, animation: .steady)
                    .frame(width: 266, height: 91)
            }
        }
    }

    // MARK: - Content Section
    @ViewBuilder
    private var contentSection: some View {
        switch screen {
        case .welcome:
            screenHeading(
                title: "Your glucose,\nat a glance",
                subtitle: "Set up your SugarClock in about two minutes."
            )
        case .plugIn:
            screenHeading(
                title: "Plug in your clock",
                subtitleAttributed: boldSubtitle("Wait until its screen shows ", bold: "PAIR", trailing: ".")
            )
        case .foundBluetooth:
            screenHeading(title: nearbyBLEDevices.isEmpty ? "Looking for your clock" : "Found your clock")
            if !bluetooth.poweredOn {
                statusChip(spinning: false, text: bluetooth.state)
            } else if nearbyBLEDevices.isEmpty {
                statusChip(spinning: true, text: "Scanning nearby clocks…")
            } else {
                VStack(spacing: 10) {
                    ForEach(nearbyBLEDevices, id: \.identifier) { device in
                        let rawName = bluetooth.displayName(for: device)
                        let suffix = rawName.replacingOccurrences(of: "SugarClock-", with: "")
                        let saved = model.clocks.first(where: { $0.peripheral == device.identifier })
                        let sub = saved != nil
                            ? "\(suffix) · Already in My Clocks (\(saved!.nickname))"
                            : "\(suffix) · \(proximityShortLabel(for: device))"
                        OnboardingOptionRow(
                            title: saved?.nickname ?? "SugarClock",
                            subtitle: sub,
                            selected: selectedPeripheralID == device.identifier,
                            leading: .symbol("dot.radiowaves.left.and.right")
                        ) {
                            selectedPeripheralID = device.identifier
                            selectedPeripheralName = rawName
                        }
                    }
                }
            }
        case .foundWiFi:
            screenHeading(title: localCandidates.isEmpty && searchingWiFiClocks ? "Searching your Wi-Fi" : "Found on your Wi-Fi")
            if searchingWiFiClocks && localCandidates.isEmpty {
                statusChip(spinning: true, text: "Looking for clocks on your Wi-Fi…")
            } else if localCandidates.isEmpty {
                VStack(spacing: 12) {
                    Text("No clocks found on this Wi-Fi yet.")
                        .font(.subheadline).foregroundStyle(SugarTheme.secondary)
                        .multilineTextAlignment(.center)
                    HStack(spacing: 10) {
                        Button("Search again") { Task { await searchLocalClocks() } }
                            .buttonStyle(OnboardingPillButtonStyle(variant: .secondary))
                        Button("Enter IP") { showManualIPSheet = true }
                            .buttonStyle(OnboardingPillButtonStyle(variant: .secondary))
                    }
                }
            } else {
                VStack(spacing: 10) {
                    ForEach(localCandidates) { candidate in
                        let saved = model.clocks.first(where: { $0.id == candidate.identity })
                        let row = candidate.displayRow(savedNickname: saved?.nickname)
                        OnboardingOptionRow(
                            title: row.title,
                            subtitle: row.subtitle,
                            selected: selectedLocalID == candidate.identity,
                            leading: .symbol("wifi")
                        ) {
                            selectedLocalID = candidate.identity
                        }
                    }
                }
            }
        case .enterCode:
            screenHeading(
                title: "Enter this code\non your iPhone",
                subtitle: "Type the 6-digit code shown on your clock when iPhone asks to pair."
            )
            statusChip(spinning: true, text: pairingChipText)
        case .failedPair:
            screenHeading(
                title: "That didn't connect",
                subtitleAttributed: boldSubtitle("Make sure the clock still shows ", bold: "PAIR", trailing: ", then try again.")
            )
            if !pairError.isEmpty {
                Text(pairError)
                    .font(.footnote)
                    .foregroundStyle(SugarTheme.secondary)
                    .multilineTextAlignment(.center)
                    .padding(.horizontal, 8)
            }
        case .sayHi:
            screenHeading(
                title: "Did your clock say hi?",
                subtitleAttributed: boldSubtitle("Its screen just flashed ", bold: "HI!", trailing: "")
            )
        case .room:
            screenHeading(title: "Where will it live?", compact: true)
            VStack(spacing: 10) {
                ForEach(roomOptions, id: \.name) { option in
                    OnboardingOptionRow(
                        title: option.name,
                        selected: selectedRoom == option.name,
                        leading: .symbol(option.symbol)
                    ) {
                        withAnimation(.easeInOut(duration: 0.18)) {
                            selectedRoom = option.name
                        }
                    }
                }
                if selectedRoom == "Somewhere else" {
                    TextField("Room name, like Office", text: $customRoom)
                        .textInputAutocapitalization(.words)
                        .padding(.horizontal, 18)
                        .frame(height: 56)
                        .background(SugarTheme.card, in: RoundedRectangle(cornerRadius: 16))
                        .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(Self.brand, lineWidth: 2))
                }
            }
        case .wifi:
            screenHeading(title: "Choose your Wi-Fi", compact: true)
            if model.scanningWiFi && wifiNetworks.isEmpty {
                statusChip(spinning: true, text: "Finding 2.4 GHz networks…")
            } else {
                VStack(spacing: 10) {
                    ForEach(wifiNetworks) { net in
                        OnboardingOptionRow(
                            title: net.ssid,
                            subtitle: net.open ? "Open network" : nil,
                            selected: !chooseOtherNetwork && selectedSSID == net.ssid,
                            leading: .symbol("wifi"),
                            trailingLock: !net.open
                        ) {
                            chooseOtherNetwork = false
                            selectedSSID = net.ssid
                            selectedNetworkOpen = net.open
                            selectedNetworkEnterprise = net.enterprise
                            wifiEnterprise = net.enterprise
                            wifiError = ""
                        }
                    }
                    OnboardingOptionRow(
                        title: "Other network",
                        selected: chooseOtherNetwork,
                        leading: .symbol("plus")
                    ) {
                        chooseOtherNetwork = true
                        wifiError = ""
                    }
                }
                .disabled(joiningWiFi)
                HStack(spacing: 6) {
                    Text("Don't see yours? SugarClock needs a 2.4 GHz network.")
                        .font(.footnote)
                        .foregroundStyle(SugarTheme.secondary)
                        .multilineTextAlignment(.center)
                }
                if model.canSend && !joiningWiFi {
                    Button {
                        Task { await loadWiFiNetworks() }
                    } label: {
                        Label("Rescan networks", systemImage: "arrow.clockwise")
                            .font(.footnote.weight(.medium))
                            .foregroundStyle(Self.brand)
                    }
                    .buttonStyle(.plain)
                }
            }
        case .source:
            screenHeading(title: "Where do your\nreadings come from?", compact: true)
            VStack(spacing: 10) {
                OnboardingOptionRow(
                    title: "Dexcom",
                    subtitle: "Through Dexcom Share",
                    selected: selectedSource == 1,
                    leading: .brand(1)
                ) { selectedSource = 1; sourceError = "" }

                OnboardingOptionRow(
                    title: "FreeStyle Libre",
                    subtitle: "Through LibreLinkUp",
                    selected: selectedSource == 3,
                    leading: .brand(3)
                ) { selectedSource = 3; sourceError = "" }

                OnboardingOptionRow(
                    title: "Nightscout",
                    subtitle: "Your own Nightscout site",
                    selected: selectedSource == 0,
                    leading: .brand(0)
                ) { selectedSource = 0; sourceError = "" }

                OnboardingOptionRow(
                    title: "I'm just exploring",
                    subtitle: "Show sample readings",
                    selected: selectedSource == 2,
                    leading: .symbol("play.fill")
                ) { selectedSource = 2; sourceError = "" }
            }
            if !sourceError.isEmpty {
                Text(sourceError)
                    .font(.footnote)
                    .foregroundStyle(.red)
                    .multilineTextAlignment(.center)
            }
        case .signIn:
            screenHeading(
                title: signInTitle,
                subtitle: signInSubtitle,
                compact: true
            )
            VStack(spacing: 12) {
                switch selectedSource {
                case 1:
                    OnboardingInputField(placeholder: "Username", text: $dexcomUser, keyboard: .default)
                    PasswordField(
                        placeholder: "Password",
                        text: $dexcomPass,
                        isSavedOnClock: model.settings["dexcom_password_configured"] as? Bool == true
                    )
                    Button {
                        dexcomUS.toggle()
                    } label: {
                        Text(dexcomUS ? "Outside the US? Switch to International" : "Using International server · Switch to US")
                            .font(.subheadline.weight(.medium))
                            .foregroundStyle(Self.brand)
                    }
                    .buttonStyle(.plain)
                    .padding(.top, 2)
                case 3:
                    OnboardingInputField(
                        placeholder: model.settings["libre_email_configured"] as? Bool == true ? "Email (saved)" : "Email",
                        text: $libreEmail,
                        keyboard: .emailAddress
                    )
                    PasswordField(
                        placeholder: "Password",
                        text: $librePass,
                        isSavedOnClock: model.settings["libre_password_configured"] as? Bool == true
                    )
                default:
                    OnboardingInputField(
                        placeholder: "https://your-site.herokuapp.com/api/v1/entries.json",
                        text: $nightscoutURL,
                        keyboard: .URL
                    )
                    PasswordField(
                        placeholder: "API token (if you use one)",
                        text: $nightscoutToken,
                        isSavedOnClock: model.settings["auth_token_configured"] as? Bool == true
                    )
                }

                switch sourceSyncStatus {
                case .idle:
                    EmptyView()
                case .syncing(let title, let detail):
                    HStack(alignment: .top, spacing: 10) {
                        Image(systemName: "checkmark.circle.fill")
                            .font(.system(size: 18))
                            .foregroundStyle(Self.brand)
                            .padding(.top, 1)
                        VStack(alignment: .leading, spacing: 3) {
                            Text(title)
                                .font(.subheadline.weight(.semibold))
                                .foregroundStyle(SugarTheme.text)
                            Text(detail)
                                .font(.footnote)
                                .foregroundStyle(SugarTheme.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        Spacer(minLength: 0)
                    }
                    .padding(14)
                    .background(Self.brandTint, in: RoundedRectangle(cornerRadius: 16))
                    .padding(.top, 2)
                case .failed(let message):
                    Text(message)
                        .font(.footnote)
                        .foregroundStyle(.red)
                        .multilineTextAlignment(.center)
                }

                HStack(spacing: 7) {
                    Image(systemName: "checkmark.shield")
                        .font(.subheadline)
                        .foregroundStyle(Self.brand)
                    Text("Saved only on your clock.")
                        .font(.footnote)
                        .foregroundStyle(SugarTheme.secondary)
                }
                .padding(.top, 4)
            }
        case .alarms:
            let supportsAlertMode = model.fields.contains(where: { $0["key"] as? String == "alert_mode" })
            let useMMOL = model.settings["use_mmol"] as? Bool == true
            let lowText = useMMOL ? String(format: "%.1f", Double(onboardingAlarmLow) / 18.0) : "\(onboardingAlarmLow)"
            let highText = useMMOL ? String(format: "%.1f", Double(onboardingAlarmHigh) / 18.0) : "\(onboardingAlarmHigh)"
            let unitLabel = useMMOL ? "mmol/L" : "mg/dL"

            screenHeading(title: "Want an alarm when\nyou're out of range?", compact: true)
            VStack(spacing: 10) {
                OnboardingOptionRow(
                    title: "Lows and highs",
                    subtitle: "Below \(lowText) or above \(highText) \(unitLabel)",
                    tag: "Suggested",
                    selected: selectedAlarm == "both" || (!supportsAlertMode && selectedAlarm == "low"),
                    leading: .symbol("arrow.up.arrow.down")
                ) { selectedAlarm = "both" }

                if supportsAlertMode {
                    OnboardingOptionRow(
                        title: "Lows only",
                        subtitle: "Below \(lowText) \(unitLabel)",
                        selected: selectedAlarm == "low",
                        leading: .symbol("arrow.down")
                    ) { selectedAlarm = "low" }
                }

                OnboardingOptionRow(
                    title: "No alarm",
                    subtitle: "Show readings only",
                    selected: selectedAlarm == "none",
                    leading: .symbol("bell.slash")
                ) {
                    selectedAlarm = "none"
                    stopAlarmPreview()
                }
            }

            if selectedAlarm != "none" {
                Button {
                    toggleAlarmPreview()
                } label: {
                    HStack(spacing: 8) {
                        Image(systemName: playingAlarmSound ? "stop.fill" : "speaker.wave.2.fill")
                            .font(.system(size: 14, weight: .bold))
                        Text(playingAlarmSound ? "Stop alarm sound" : "Play alarm sound")
                    }
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .secondary))
                .disabled(!model.canSend && !playingAlarmSound)
            }

            if !alarmError.isEmpty {
                Text(alarmError).font(.footnote).foregroundStyle(.red)
            }
            Text("Change levels and sounds anytime in Settings.")
                .font(.footnote)
                .foregroundStyle(SugarTheme.secondary)
                .multilineTextAlignment(.center)
        case .done:
            screenHeading(
                title: existingClockAdded ? "Clock added" : "You're all set",
                subtitleAttributed: boldSubtitle(
                    "",
                    bold: computedClockName,
                    trailing: selectedSource == 2 ? " is now showing sample readings." : " is now showing your readings."
                )
            )
            VStack(spacing: 0) {
                recapRow("Wi-Fi", value: activeSSIDLabel)
                Divider().background(Self.lineColor)
                recapRow("Readings", value: sourceRecapLabel)
                Divider().background(Self.lineColor)
                recapRow("Alarm", value: alarmRecapLabel)
            }
            .padding(.horizontal, 16)
            .background(Self.subtleFill, in: RoundedRectangle(cornerRadius: 18))
        }
    }

    // MARK: - Bottom Actions Section
    @ViewBuilder
    private var actionsSection: some View {
        VStack(spacing: 4) {
            switch screen {
            case .welcome:
                Button("Set up my clock") {
                    startBluetoothDiscoveryAndGo(to: .plugIn)
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .primary))

                Button("My clock is already set up") {
                    go(to: .foundWiFi)
                    Task { await searchLocalClocks() }
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .tertiary))

            case .plugIn:
                Button("I see PAIR") {
                    syncDefaultBluetoothSelection()
                    go(to: .foundBluetooth)
                    if nearbyBLEDevices.isEmpty { bluetooth.scan() }
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .primary))

                Button("It isn't showing PAIR") {
                    withAnimation(.spring(response: 0.32, dampingFraction: 0.85)) { showPlugHelp = true }
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .tertiary))

            case .foundBluetooth:
                Button("Pair") {
                    guard selectedPeripheralID != nil else { return }
                    pairError = ""
                    go(to: .enterCode)
                    pairAttempt += 1
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .primary))
                .disabled(selectedPeripheralID == nil)

                Button("This isn't my clock") {
                    bluetooth.scan()
                    go(to: .plugIn)
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .tertiary))

            case .foundWiFi:
                Button {
                    Task { await addSelectedLocalClock() }
                } label: {
                    HStack(spacing: 8) {
                        if addingExistingClock { ProgressView().tint(.white) }
                        Text(addingExistingClock ? "Adding…" : "Add this clock")
                    }
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .primary))
                .disabled(addingExistingClock || selectedLocalID == nil)

                Button("Set up a new clock instead") {
                    startBluetoothDiscoveryAndGo(to: .plugIn)
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .tertiary))

            case .enterCode:
                Button("Cancel") {
                    model.cancelConnection()
                    go(to: .plugIn)
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .tertiary))

            case .failedPair:
                Button("Try again") {
                    pairError = ""
                    go(to: .enterCode)
                    pairAttempt += 1
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .primary))

                Button("Show PAIR by hand") {
                    withAnimation(.spring(response: 0.32, dampingFraction: 0.85)) { showPlugHelp = true }
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .tertiary))

            case .sayHi:
                Button("Yes, it did") {
                    go(to: .room)
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .primary))

                Button("Flash it again") {
                    flashToken += 1
                    Task { _ = await model.identifyClock() }
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .tertiary))

            case .room:
                Button("Name it \(computedClockName)") {
                    model.renameSelected(computedClockName)
                    go(to: .wifi)
                    Task {
                        await model.syncSelectedDeviceName()
                        await loadWiFiNetworks()
                    }
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .primary))

            case .wifi:
                let opensSheet = chooseOtherNetwork || !selectedNetworkOpen
                if !opensSheet && !wifiError.isEmpty {
                    Text(wifiError).font(.footnote).foregroundStyle(.red).multilineTextAlignment(.center)
                }
                if !joiningWiFi, let reason = model.wifiJoinUnavailableReason,
                   !model.scanningWiFi || !wifiNetworks.isEmpty {
                    Text(reason).font(.footnote).foregroundStyle(SugarTheme.secondary)
                }
                Button(joiningWiFi && !opensSheet ? "Joining…" : "Continue") {
                    if opensSheet {
                        wifiError = ""
                        withAnimation(.spring(response: 0.32, dampingFraction: 0.85)) {
                            showWiFiPasswordSheet = true
                        }
                    } else {
                        Task { await joinSelectedWiFi() }
                    }
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .primary))
                .disabled(opensSheet ? joiningWiFi || (!chooseOtherNetwork && selectedSSID.isEmpty)
                                     : !model.canSubmitWiFi(ssid: selectedSSID, joining: joiningWiFi))

            case .source:
                Button {
                    if selectedSource == 2 {
                        Task { await connectDemoAndFinishSource() }
                    } else {
                        sourceError = ""
                        sourceSyncStatus = .idle
                        sourceNeedsSave = true
                        stopBackgroundSourceSync()
                        go(to: .signIn)
                    }
                } label: {
                    HStack(spacing: 8) {
                        if connectingSource { ProgressView().tint(.white) }
                        Text(connectingSource ? "Saving…" : "Continue")
                    }
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .primary))
                .disabled(connectingSource)

            case .signIn:
                if case .syncing = sourceSyncStatus, !connectingSource {
                    Button("Continue") {
                        stopBackgroundSourceSync()
                        sourceSyncStatus = .idle
                        go(to: .alarms)
                    }
                    .buttonStyle(OnboardingPillButtonStyle(variant: .primary))

                    Button("Check again") {
                        Task { await connectSelectedGlucoseSource() }
                    }
                    .buttonStyle(OnboardingPillButtonStyle(variant: .tertiary))
                } else {
                    let isRetry = if case .failed = sourceSyncStatus { !sourceNeedsSave } else { false }
                    Button {
                        Task { await connectSelectedGlucoseSource() }
                    } label: {
                        HStack(spacing: 8) {
                            if connectingSource { ProgressView().tint(.white) }
                            Text(connectingSource ? sourceConnectingLabel : (isRetry ? "Try again" : "Connect"))
                        }
                    }
                    .buttonStyle(OnboardingPillButtonStyle(variant: .primary))
                    .disabled(connectingSource || !canConnectSource)

                    if isRetry, !connectingSource {
                        Button("Continue anyway") {
                            stopBackgroundSourceSync()
                            sourceSyncStatus = .idle
                            go(to: .alarms)
                        }
                        .buttonStyle(OnboardingPillButtonStyle(variant: .tertiary))
                    }
                }

            case .alarms:
                Button {
                    Task { await saveAlarmsAndFinish() }
                } label: {
                    HStack(spacing: 8) {
                        if savingAlarms { ProgressView().tint(.white) }
                        Text(savingAlarms ? "Saving…" : "Continue")
                    }
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .primary))
                .disabled(savingAlarms)

            case .done:
                Button("Go to my clock") {
                    onFinished(model.selected?.peripheral)
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .primary))
            }
        }
    }

    // MARK: - Bottom Sheet Overlays
    private var plugHelpOverlay: some View {
        ZStack(alignment: .bottom) {
            Color.black.opacity(0.45)
                .ignoresSafeArea()
                .onTapGesture {
                    withAnimation(.easeOut(duration: 0.2)) { showPlugHelp = false }
                }

            VStack(spacing: 18) {
                Capsule().fill(Self.lineColor).frame(width: 36, height: 5)

                VStack(spacing: 6) {
                    Text("Show PAIR by hand")
                        .font(.system(size: 24, weight: .heavy, design: .rounded))
                    Text("Use the buttons on top of the clock.")
                        .font(.subheadline)
                        .foregroundStyle(SugarTheme.secondary)
                }

                // Three-button hardware top diagram with glowing middle button
                HStack(spacing: 14) {
                    Capsule().fill(Color(red: 0.22, green: 0.27, blue: 0.24)).frame(width: 40, height: 12)
                    Capsule()
                        .fill(Color(red: 0.424, green: 0.969, blue: 0.627))
                        .frame(width: 40, height: 12)
                        .shadow(color: Color(red: 0.424, green: 0.969, blue: 0.627).opacity(0.85), radius: 8)
                    Capsule().fill(Color(red: 0.22, green: 0.27, blue: 0.24)).frame(width: 40, height: 12)
                }
                .padding(.horizontal, 22)
                .padding(.vertical, 14)
                .background(Color(red: 0.067, green: 0.082, blue: 0.075), in: RoundedRectangle(cornerRadius: 16))

                VStack(spacing: 10) {
                    numberedStep(1, "Hold the middle button for 3 seconds")
                    numberedStep(2, "Let go when PAIR appears")
                }

                Button("Got it") {
                    withAnimation(.easeOut(duration: 0.2)) { showPlugHelp = false }
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .primary))
            }
            .padding(.horizontal, 24)
            .padding(.top, 12)
            .padding(.bottom, 32)
            .frame(maxWidth: .infinity)
            .background(SugarTheme.card, in: UnevenRoundedRectangle(topLeadingRadius: 28, topTrailingRadius: 28))
            .transition(.move(edge: .bottom))
        }
        .ignoresSafeArea(edges: .bottom)
    }

    private var targetSSID: String {
        chooseOtherNetwork ? manualSSID.trimmingCharacters(in: .whitespacesAndNewlines) : selectedSSID
    }

    private var wifiPasswordSheetContent: some View {
        ScrollView(showsIndicators: false) {
            VStack(spacing: 16) {
                VStack(spacing: 6) {
                    Text(chooseOtherNetwork ? "Join another network" : "Join \(selectedSSID)")
                        .font(.system(size: 24, weight: .heavy, design: .rounded))
                        .multilineTextAlignment(.center)
                    if chooseOtherNetwork {
                        Text("Type its name and password.")
                            .font(.subheadline)
                            .foregroundStyle(SugarTheme.secondary)
                    }
                }
                .padding(.top, 12)

                VStack(spacing: 10) {
                    if chooseOtherNetwork {
                        OnboardingInputField(placeholder: "Network name", text: $manualSSID, keyboard: .default)
                        Toggle("WPA2 Enterprise", isOn: $wifiEnterprise)
                            .tint(Self.brand)
                            .padding(.horizontal, 4)
                    }
                    if wifiEnterprise {
                        OnboardingInputField(placeholder: "Username / Identity", text: $wifiIdentity, keyboard: .default)
                    }
                    PasswordField(
                        placeholder: "Password",
                        text: $wifiPassword,
                        isSavedOnClock: !chooseOtherNetwork
                            && selectedSSID == (model.settings["wifi_ssid"] as? String)
                            && (model.settings[wifiEnterprise ? "wifi_eap_password_configured" : "wifi_password_configured"] as? Bool == true)
                    )
                }

                if !joiningWiFi, let reason = model.wifiJoinUnavailableReason {
                    Text(reason).font(.footnote).foregroundStyle(SugarTheme.secondary)
                }
                if !wifiError.isEmpty {
                    Text(wifiError)
                        .font(.footnote)
                        .foregroundStyle(.red)
                        .multilineTextAlignment(.center)
                }

                Button {
                    Task { await joinSelectedWiFi() }
                } label: {
                    HStack(spacing: 8) {
                        if joiningWiFi { ProgressView().tint(.white) }
                        Text(joiningWiFi ? "Joining…" : "Join network")
                    }
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .primary))
                .disabled(!model.canSubmitWiFi(ssid: targetSSID, joining: joiningWiFi))
                .padding(.top, 4)
            }
            .padding(.horizontal, 24)
            .padding(.top, 10)
            .padding(.bottom, 24)
            .frame(maxWidth: .infinity)
        }
        .scrollDismissesKeyboard(.interactively)
        .background(SugarTheme.background.ignoresSafeArea())
    }

    private var manualIPSheetContent: some View {
        ScrollView(showsIndicators: false) {
            VStack(spacing: 16) {
                Text("Enter clock IP address")
                    .font(.system(size: 22, weight: .heavy, design: .rounded))
                    .padding(.top, 12)
                OnboardingInputField(placeholder: "192.168.1.50", text: $manualHost, keyboard: .numbersAndPunctuation)
                if !manualHostError.isEmpty {
                    Text(manualHostError).font(.footnote).foregroundStyle(.red)
                }
                Button {
                    Task { await probeManualHost() }
                } label: {
                    HStack(spacing: 8) {
                        if checkingManualHost { ProgressView().tint(.white) }
                        Text(checkingManualHost ? "Checking…" : "Connect")
                    }
                }
                .buttonStyle(OnboardingPillButtonStyle(variant: .primary))
                .disabled(checkingManualHost || manualHost.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                .padding(.top, 4)
            }
            .padding(.horizontal, 24)
            .padding(.top, 10)
            .padding(.bottom, 24)
            .frame(maxWidth: .infinity)
        }
        .scrollDismissesKeyboard(.interactively)
        .background(SugarTheme.background.ignoresSafeArea())
    }

    // MARK: - Helpers & Subviews
    private func screenHeading(title: String, subtitle: String? = nil, subtitleAttributed: AttributedString? = nil, compact: Bool = false) -> some View {
        VStack(spacing: 8) {
            Text(title)
                .font(.system(size: compact ? 27 : 30, weight: .heavy, design: .rounded))
                .multilineTextAlignment(.center)
                .foregroundStyle(SugarTheme.text)
                .fixedSize(horizontal: false, vertical: true)
            if let subtitleAttributed {
                Text(subtitleAttributed)
                    .font(.system(size: 17))
                    .foregroundStyle(SugarTheme.secondary)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: 320)
            } else if let subtitle {
                Text(subtitle)
                    .font(.system(size: 17))
                    .foregroundStyle(SugarTheme.secondary)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: 320)
            }
        }
        .frame(maxWidth: .infinity)
    }

    private func boldSubtitle(_ prefix: String, bold: String, trailing: String) -> AttributedString {
        var result = AttributedString(prefix)
        var b = AttributedString(bold)
        b.font = .system(size: 17, weight: .semibold)
        b.foregroundColor = SugarTheme.text
        result.append(b)
        result.append(AttributedString(trailing))
        return result
    }

    private func statusChip(spinning: Bool, text: String) -> some View {
        HStack(spacing: 10) {
            if spinning {
                ProgressView().tint(Self.brand)
            }
            Text(text)
                .font(.system(size: 15, weight: .medium))
                .foregroundStyle(SugarTheme.secondary)
        }
        .padding(.vertical, 10)
        .padding(.horizontal, 18)
        .background(Self.subtleFill, in: Capsule())
    }

    private func numberedStep(_ num: Int, _ text: String) -> some View {
        HStack(spacing: 14) {
            Text("\(num)")
                .font(.system(size: 14, weight: .bold))
                .foregroundStyle(.white)
                .frame(width: 28, height: 28)
                .background(Self.brand, in: Circle())
            Text(text)
                .font(.system(size: 16, weight: .medium))
                .foregroundStyle(SugarTheme.text)
            Spacer()
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 13)
        .background(Self.subtleFill, in: RoundedRectangle(cornerRadius: 16))
    }

    private func recapRow(_ label: String, value: String) -> some View {
        HStack {
            Text(label)
                .font(.system(size: 15))
                .foregroundStyle(SugarTheme.secondary)
            Spacer()
            HStack(spacing: 6) {
                Text(value)
                    .font(.system(size: 15, weight: .medium))
                    .foregroundStyle(SugarTheme.text)
                Image(systemName: "checkmark")
                    .font(.system(size: 13, weight: .bold))
                    .foregroundStyle(Self.brand)
            }
        }
        .padding(.vertical, 13)
    }

    private var pairingChipText: String {
        let s = model.connectionState
        if s.contains("Loading") { return "Loading your clock…" }
        if s.contains("Verifying") { return "Waiting for your iPhone" }
        return "Connecting to \(selectedPeripheralName)…"
    }

    private var signInTitle: String {
        switch selectedSource {
        case 1: return "Sign in to Dexcom"
        case 3: return "Sign in to LibreLinkUp"
        default: return "Connect Nightscout"
        }
    }

    private var signInSubtitle: String {
        switch selectedSource {
        case 1: return "Use your Dexcom Share login."
        case 3: return "Use the login from the LibreLinkUp app."
        default: return "Paste your site address."
        }
    }

    private var canConnectSource: Bool {
        guard model.canSend else { return false }
        switch selectedSource {
        case 1:
            let hasPass = !dexcomPass.isEmpty || (model.settings["dexcom_password_configured"] as? Bool == true)
            return !dexcomUser.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && hasPass
        case 3:
            let hasEmail = !libreEmail.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || (model.settings["libre_email_configured"] as? Bool == true)
            let hasPass = !librePass.isEmpty || (model.settings["libre_password_configured"] as? Bool == true)
            return hasEmail && hasPass
        case 0:
            return !nightscoutURL.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || (model.settings["server_url_configured"] as? Bool == true)
        default:
            return true
        }
    }

    private func proximityShortLabel(for device: CBPeripheral) -> String {
        guard let rssi = bluetooth.rssiByDevice[device.identifier] else { return "Nearby" }
        if rssi >= -60 { return "Right next to you" }
        if rssi >= -75 { return "Nearby" }
        return "Further away"
    }

    // MARK: - Navigation & Actions
    private func go(to next: Screen, push: Bool = true) {
        if next != .signIn { stopBackgroundSourceSync() }
        if push, next != screen { history.append(screen) }
        withAnimation(.easeInOut(duration: 0.22)) {
            screen = next
        }
    }

    private func goBack() {
        stopAlarmPreview()
        stopBackgroundSourceSync()
        if let prev = history.popLast() {
            withAnimation(.easeInOut(duration: 0.22)) { screen = prev }
        } else if embeddedWelcome {
            withAnimation(.easeInOut(duration: 0.22)) { screen = .welcome }
        } else {
            onCancel()
        }
    }

    private func showToast(_ text: String) {
        withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) { toastText = text }
        Task {
            try? await Task.sleep(for: .seconds(2.4))
            await MainActor.run {
                withAnimation(.easeOut(duration: 0.2)) {
                    if toastText == text { toastText = nil }
                }
            }
        }
    }

    private func bootstrapOnAppear() {
        #if DEBUG
        if previewStatic, let ps = previewScreen {
            screen = ps
            showPlugHelp = previewPlugHelp
            showWiFiPasswordSheet = previewWiFiSheet
            wifiNetworks = NearbyNetwork.sorted(model.networks)
            wifiSearched = true
            selectedSSID = wifiNetworks.first?.ssid ?? "Home Wi-Fi"
            localCandidates = [
                LocalClockCandidate(host: "192.168.1.55", identity: "0C7917215788", firmware: "0.3.6")
            ]
            selectedLocalID = localCandidates.first?.identity
            if ps == .signIn && selectedSource == 1 { dexcomUser = "alex.follower" }
            if previewWiFiSheet { wifiPassword = "sunflower22" }
            return
        }
        #endif

        switch entry {
        case .welcome:
            screen = .welcome
        case .plugIn:
            screen = .plugIn
            Task {
                if await model.prepareToAddClock(), !Task.isCancelled {
                    bluetooth.scan()
                }
            }
        case .alreadySetUp:
            screen = .foundWiFi
            Task { await searchLocalClocks() }
        case .resumeSetup:
            preloadFromClock()
            if !model.isWiFiConfigured {
                screen = .wifi
                Task { await loadWiFiNetworks() }
            } else if !model.isGlucoseSourceConfigured {
                screen = .source
            } else {
                screen = .room
            }
        }
    }

    private func startBluetoothDiscoveryAndGo(to target: Screen) {
        go(to: target)
        Task {
            if await model.prepareToAddClock(), !Task.isCancelled {
                bluetooth.scan()
            }
        }
    }

    private func syncDefaultBluetoothSelection() {
        if let current = selectedPeripheralID, nearbyBLEDevices.contains(where: { $0.identifier == current }) {
            return
        }
        // Prefer the nearest unadded clock first, otherwise nearest discovered clock
        let preferred = nearbyBLEDevices.first(where: { d in !model.clocks.contains(where: { $0.peripheral == d.identifier }) }) ?? nearbyBLEDevices.first
        selectedPeripheralID = preferred?.identifier
        if let preferred { selectedPeripheralName = bluetooth.displayName(for: preferred) }
    }

    private func searchLocalClocks() async {
        guard let network = model.localNetwork else { return }
        searchingWiFiClocks = true
        let found = await network.discover()
        model.rememberLocalHosts(found)
        let unadded = found.filter { c in !model.clocks.contains(where: { $0.id == c.identity }) }
        localCandidates = unadded.isEmpty ? found : unadded
        if selectedLocalID == nil || !localCandidates.contains(where: { $0.identity == selectedLocalID }) {
            selectedLocalID = localCandidates.first?.identity
        }
        searchingWiFiClocks = false
    }

    private func probeManualHost() async {
        guard let network = model.localNetwork else { return }
        guard let host = LocalClockIdentity.normalizedHost(manualHost) else {
            manualHostError = "Enter an address like 192.168.1.50."
            return
        }
        checkingManualHost = true
        manualHostError = ""
        defer { checkingManualHost = false }
        guard let candidate = await network.probe(host: host) else {
            manualHostError = "No SugarClock answered at \(host)."
            return
        }
        showManualIPSheet = false
        localCandidates = [candidate]
        selectedLocalID = candidate.identity
        await addSelectedLocalClock()
    }

    private func addSelectedLocalClock() async {
        guard let id = selectedLocalID, let candidate = localCandidates.first(where: { $0.identity == id }) else { return }
        addingExistingClock = true
        await model.addLocalClock(candidate)
        addingExistingClock = false
        guard model.sessionReady, model.selected?.id == candidate.identity else { return }
        preloadFromClock()
        if model.needsSetup {
            go(to: .room)
        } else {
            existingClockAdded = true
            go(to: .done)
        }
    }

    private func performBluetoothPairing(peripheralID: UUID) async {
        try? await Task.sleep(for: .milliseconds(450))
        guard !Task.isCancelled else { return }
        await model.connect(peripheralID)
        guard !Task.isCancelled else { return }
        if model.sessionReady, model.selected?.peripheral == peripheralID {
            preloadFromClock()
            if !model.needsSetup {
                existingClockAdded = true
                go(to: .done)
            } else {
                if model.supportsIdentify {
                    _ = await model.identifyClock()
                }
                flashToken += 1
                go(to: .sayHi)
            }
        } else {
            pairError = model.message
            go(to: .failedPair)
        }
    }

    private func preloadFromClock() {
        dexcomUser = model.settings["dexcom_username"] as? String ?? ""
        dexcomUS = model.settings["dexcom_us"] as? Bool ?? true
        if let ssid = model.settings["wifi_ssid"] as? String, !ssid.isEmpty {
            selectedSSID = ssid
        }
        if let src = model.settings["data_source"] as? Int {
            selectedSource = src
        }
        let alertOn = model.settings["alert_enabled"] as? Bool ?? true
        let mode = model.settings["alert_mode"] as? Int ?? 0
        selectedAlarm = !alertOn ? "none" : (mode == 1 ? "low" : "both")
    }

    private func loadWiFiNetworks() async {
        wifiError = ""
        let cachedRaw = await model.loadCachedWiFiNetworks()
        let cachedSorted = NearbyNetwork.sorted(cachedRaw)
        if !cachedSorted.isEmpty {
            wifiNetworks = cachedSorted
            selectFirstNetworkIfNeeded(cachedSorted)
        }
        for attempt in 0..<2 {
            if await model.scanWiFi() {
                let mergedRaw = ClockModel.mergeWiFiNetworks(fresh: model.networks, cached: cachedRaw)
                model.networks = mergedRaw
                let sorted = NearbyNetwork.sorted(mergedRaw)
                wifiNetworks = sorted
                wifiSearched = true
                selectFirstNetworkIfNeeded(sorted)
                if !sorted.isEmpty || attempt == 1 { return }
            } else {
                wifiSearched = true
                return
            }
        }
    }

    private func selectFirstNetworkIfNeeded(_ sorted: [NearbyNetwork]) {
        guard !chooseOtherNetwork else { return }
        if selectedSSID.isEmpty || !sorted.contains(where: { $0.ssid == selectedSSID }) {
            if let first = sorted.first {
                selectedSSID = first.ssid
                selectedNetworkOpen = first.open
                selectedNetworkEnterprise = first.enterprise
                wifiEnterprise = first.enterprise
            }
        }
    }

    private var onboardingAlarmLow: Int {
        if model.settings["alert_enabled"] as? Bool == true, let saved = model.settings["alert_low"] as? Int {
            return saved
        }
        return 55
    }
    private var onboardingAlarmHigh: Int {
        if model.settings["alert_enabled"] as? Bool == true, let saved = model.settings["alert_high"] as? Int {
            return saved
        }
        return 320
    }

    private func joinSelectedWiFi() async {
        let targetSSID = self.targetSSID
        // Recheck on the main actor before dispatch. A scan can start after the tap.
        guard model.canSubmitWiFi(ssid: targetSSID, joining: joiningWiFi) else { return }
        joiningWiFi = true
        wifiError = ""
        defer { joiningWiFi = false }

        let savedSameSSID = targetSSID == (model.settings["wifi_ssid"] as? String)
        let savedPw = savedSameSSID && (model.settings[wifiEnterprise ? "wifi_eap_password_configured" : "wifi_password_configured"] as? Bool == true)

        var patch: [String: Any] = ["wifi_ssid": targetSSID, "wifi_security": wifiEnterprise ? 1 : 0]
        if wifiEnterprise {
            patch["wifi_eap_method"] = 0
            patch["wifi_identity"] = wifiIdentity.trimmingCharacters(in: .whitespacesAndNewlines)
            if !wifiPassword.isEmpty { patch["wifi_eap_password"] = wifiPassword }
            else if !savedPw { patch["wifi_eap_password"] = NSNull() }
        } else {
            if !wifiPassword.isEmpty { patch["wifi_password"] = wifiPassword }
            else if !savedPw { patch["wifi_password"] = NSNull() }
        }

        await model.command("wifi.trial", fields: ["patch": patch])
        if !model.message.isEmpty,
           !model.wifiTrialAcknowledged {
            wifiError = model.message
        }
        guard model.wifiTrialAcknowledged, !Task.isCancelled else { return }

        var sawTrialInProgress = false
        for _ in 0..<16 {
            do { try await Task.sleep(for: .seconds(1.5)) } catch { return }
            guard (try? await model.refresh()) != nil else { continue }
            guard !Task.isCancelled else { return }
            let trial = (model.status["trial"] as? String ?? "").lowercased()
            if trial.hasPrefix("failed") {
                let detail = model.status["trial_detail"] as? String ?? ""
                wifiError = detail.isEmpty ? "Couldn't join \(targetSSID). Check the password and make sure it's 2.4 GHz." : detail
                return
            }
            if trial == "associating" || trial == "authenticating" || trial == "trying" || trial == "connecting" || trial == "running" || trial == "pending" {
                sawTrialInProgress = true
                continue
            }
            let connected = (model.status["wifi"] as? String)?.uppercased() == "CONNECTED"
            let activeSSID = model.settings["wifi_ssid"] as? String ?? ""
            let trialConfirmed = (trial == "connected" || trial == "succeeded") && activeSSID == targetSSID
            let idleConfirmed = trial == "idle" && connected && activeSSID == targetSSID && (!savedSameSSID || sawTrialInProgress)
            if trialConfirmed || idleConfirmed {
                wifiPassword = ""
                selectedSSID = targetSSID
                await model.tryUpgradeToLocalWiFi()
                withAnimation(.easeOut(duration: 0.2)) { showWiFiPasswordSheet = false }
                showToast("Joined \(targetSSID)")
                go(to: .source)
                return
            }
        }
        wifiError = "Couldn't confirm that the clock joined \(targetSSID). Check the clock’s Wi-Fi before trying again."
    }

    private func connectDemoAndFinishSource() async {
        connectingSource = true
        sourceError = ""
        defer { connectingSource = false }
        var patch: [String: Any] = ["data_source": 2]
        let supported = Set(model.fields.compactMap { $0["key"] as? String })
        if supported.contains("glucose_enabled") { patch["glucose_enabled"] = true }
        if supported.contains("timezone"), let phoneTZ = ClockTimeZone.forPhoneTimeZone() {
            patch["timezone"] = phoneTZ.posix
        }
        let ok = await model.save(patch)
        guard ok else {
            sourceError = model.message.isEmpty ? "Couldn't switch to demo readings. Check the clock connection and try again." : model.message
            return
        }
        go(to: .alarms)
    }

    private func markSourceCredentialsEdited() {
        guard !connectingSource else { return }
        sourceNeedsSave = true
        stopBackgroundSourceSync()
        if sourceSyncStatus != .idle { sourceSyncStatus = .idle }
    }

    private func stopBackgroundSourceSync() {
        sourceBackgroundTask?.cancel()
        sourceBackgroundTask = nil
    }

    private func authRejectedMessage() -> String {
        switch selectedSource {
        case 1:
            return "Dexcom didn't accept that login. Check your username, password, and US/International server."
        case 3:
            return "LibreLinkUp didn't accept that login. Check your email and password."
        default:
            return "Nightscout rejected the connection. Check your URL and API token."
        }
    }

    private func evaluateSourceSyncSnapshot() -> SourceSyncStatus? {
        let received = model.status["data_received"] as? Bool == true
        let failures = model.status["provider_failures"] as? Int ?? 0
        let fetching = model.status["provider_fetching"] as? Bool ?? false
        let code = model.status["provider_http"] as? Int ?? 0

        if received && failures == 0 {
            return .idle // caller checks received directly for confirmation
        }
        guard failures > 0 && !fetching else { return nil }

        if code == 200 {
            let detail = selectedSource == 1
                ? "Make sure Share is turned on in the Dexcom app with at least one follower. You can continue while it syncs."
                : "Your clock is signed in, but no recent reading is available yet. You can continue while it syncs."
            return .syncing(title: "Signed in to \(sourceRecapLabel) — no reading yet", detail: detail)
        }
        if code == 401 || code == 403 || code == 500 {
            return .failed(authRejectedMessage())
        }
        if code > 0 {
            return .failed("Saved on your clock, but \(sourceRecapLabel) returned an error (HTTP \(code)). Check your details and try again.")
        }
        return nil
    }

    private func startBackgroundSourceSync() {
        stopBackgroundSourceSync()
        let isBLE = model.activeLink == .bluetooth
        sourceBackgroundTask = Task {
            for _ in 0..<8 {
                try? await Task.sleep(for: .seconds(isBLE ? 6 : 4))
                guard !Task.isCancelled else { return }
                let stillWaiting = await MainActor.run {
                    if screen != .signIn || connectingSource { return false }
                    if case .syncing = sourceSyncStatus { return true }
                    return false
                }
                guard stillWaiting else { return }
                guard (try? await model.refresh()) != nil else { continue }
                guard !Task.isCancelled else { return }
                let done = await MainActor.run { () -> Bool in
                    guard screen == .signIn, !connectingSource else { return true }
                    let received = model.status["data_received"] as? Bool == true
                    let failures = model.status["provider_failures"] as? Int ?? 0
                    if received && failures == 0 {
                        sourceSyncStatus = .idle
                        showToast("\(sourceRecapLabel) connected")
                        go(to: .alarms)
                        return true
                    }
                    if let outcome = evaluateSourceSyncSnapshot() {
                        if case .failed = outcome {
                            sourceSyncStatus = outcome
                            return true
                        }
                        if case .syncing = outcome {
                            sourceSyncStatus = outcome
                        }
                    }
                    return false
                }
                if done { return }
            }
        }
    }

    private func connectSelectedGlucoseSource() async {
        stopBackgroundSourceSync()
        connectingSource = true
        sourceSyncStatus = .idle
        defer { connectingSource = false }

        let savedJustNow = sourceNeedsSave
        if savedJustNow {
            sourceConnectingLabel = "Saving to clock…"
            var patch: [String: Any] = ["data_source": selectedSource]
            let supported = Set(model.fields.compactMap { $0["key"] as? String })
            if supported.contains("glucose_enabled") { patch["glucose_enabled"] = true }
            switch selectedSource {
            case 1:
                patch["dexcom_username"] = dexcomUser.trimmingCharacters(in: .whitespacesAndNewlines)
                if !dexcomPass.isEmpty { patch["dexcom_password"] = dexcomPass }
                patch["dexcom_us"] = dexcomUS
            case 3:
                let email = libreEmail.trimmingCharacters(in: .whitespacesAndNewlines)
                if !email.isEmpty { patch["libre_email"] = email }
                if !librePass.isEmpty { patch["libre_password"] = librePass }
            case 0:
                let url = nightscoutURL.trimmingCharacters(in: .whitespacesAndNewlines)
                if !url.isEmpty { patch["server_url"] = url }
                if !nightscoutToken.isEmpty { patch["auth_token"] = nightscoutToken }
            default:
                break
            }

            let ok = await model.save(patch)
            dexcomPass = ""; librePass = ""; nightscoutToken = ""
            guard ok else {
                sourceNeedsSave = true
                sourceSyncStatus = .failed(model.message.isEmpty ? "Couldn't save your account. Check your details and try again." : model.message)
                return
            }
            sourceNeedsSave = false
        }

        sourceConnectingLabel = savedJustNow ? "Connecting to \(sourceRecapLabel)…" : "Checking…"
        let overBLE = model.activeLink == .bluetooth

        // If re-checking without re-saving, check current status first in case a reading already arrived.
        if !savedJustNow, (try? await model.refresh()) != nil {
            let received = model.status["data_received"] as? Bool == true
            let failures = model.status["provider_failures"] as? Int ?? 0
            if received && failures == 0 {
                showToast("\(sourceRecapLabel) connected")
                go(to: .alarms)
                return
            }
        }

        // Over local Wi-Fi, explicitly queue an immediate fetch. Over Bluetooth,
        // saving already reset the provider schedule and leaving BLE idle lets
        // the clock acquire its network lease without starvation.
        if !overBLE {
            await model.triggerGlucoseTest()
        }

        let pollInterval: Double = overBLE ? 4.5 : 2.0
        let maxPolls = overBLE ? 4 : 10
        var confirmedReading = false
        for _ in 0..<maxPolls {
            try? await Task.sleep(for: .seconds(pollInterval))
            guard (try? await model.refresh()) != nil else { continue }
            let received = model.status["data_received"] as? Bool == true
            let failures = model.status["provider_failures"] as? Int ?? 0
            if received && failures == 0 {
                confirmedReading = true
                break
            }
            if let outcome = evaluateSourceSyncSnapshot(), outcome != .idle {
                sourceSyncStatus = outcome
                if case .syncing = outcome { startBackgroundSourceSync() }
                return
            }
        }

        if confirmedReading {
            sourceSyncStatus = .idle
            showToast("\(sourceRecapLabel) connected")
            go(to: .alarms)
        } else {
            sourceSyncStatus = .syncing(
                title: "Saved on your clock",
                detail: "Your clock is fetching your first \(sourceRecapLabel) reading in the background. It usually shows up within a minute."
            )
            startBackgroundSourceSync()
        }
    }

    private func toggleAlarmPreview() {
        if playingAlarmSound {
            stopAlarmPreview()
            return
        }
        alarmPreviewTask?.cancel()
        playingAlarmSound = true
        flashToken += 1
        let style = model.settings["alarm_style"] as? Int ?? 0
        let hz = model.settings["alarm_hz"] as? Int ?? 2800
        alarmPreviewTask = Task {
            let ok = await model.testAlarmSound(style: style, hz: hz)
            if !ok {
                await MainActor.run { playingAlarmSound = false }
                return
            }
            try? await Task.sleep(for: .seconds(4))
            guard !Task.isCancelled else { return }
            await MainActor.run { playingAlarmSound = false }
        }
    }

    private func stopAlarmPreview() {
        alarmPreviewTask?.cancel()
        alarmPreviewTask = nil
        if playingAlarmSound {
            playingAlarmSound = false
            Task { await model.stopAlarmSound() }
        }
    }

    private func saveAlarmsAndFinish() async {
        stopAlarmPreview()
        savingAlarms = true
        alarmError = ""
        defer { savingAlarms = false }

        let supported = Set(model.fields.compactMap { $0["key"] as? String })
        var patch: [String: Any] = [:]
        if supported.contains("timezone"), let phoneTZ = ClockTimeZone.forPhoneTimeZone() {
            patch["timezone"] = phoneTZ.posix
        }
        if supported.contains("alert_enabled") {
            let enabled = selectedAlarm != "none"
            patch["alert_enabled"] = enabled
            if enabled {
                let effectiveLowOnly = selectedAlarm == "low" && supported.contains("alert_mode")
                if supported.contains("alert_mode") {
                    patch["alert_mode"] = effectiveLowOnly ? 1 : 0
                }
                if supported.contains("alert_low") {
                    patch["alert_low"] = onboardingAlarmLow
                }
                if !effectiveLowOnly, supported.contains("alert_high") {
                    patch["alert_high"] = onboardingAlarmHigh
                }
            }
        }
        if !patch.isEmpty {
            let ok = await model.save(patch)
            if !ok {
                alarmError = model.message.isEmpty ? "Couldn't save preferences. You can change them in Settings anytime." : model.message
                return
            }
        }
        go(to: .done)
    }
}

// MARK: - Supporting Visual Primitives

private struct CurvedHeroShape: Shape {
    func path(in rect: CGRect) -> Path {
        let dip: CGFloat = 34
        var p = Path()
        p.move(to: .zero)
        p.addLine(to: CGPoint(x: rect.maxX, y: 0))
        p.addLine(to: CGPoint(x: rect.maxX, y: rect.maxY - dip))
        p.addQuadCurve(
            to: CGPoint(x: 0, y: rect.maxY - dip),
            control: CGPoint(x: rect.midX, y: rect.maxY + dip * 0.85)
        )
        p.closeSubpath()
        return p
    }
}

private struct PowerCableShape: Shape {
    func path(in rect: CGRect) -> Path {
        var p = Path()
        p.move(to: CGPoint(x: rect.midX, y: 0))
        p.addCurve(
            to: CGPoint(x: rect.midX - 24, y: rect.maxY * 0.65),
            control1: CGPoint(x: rect.midX + 6, y: rect.maxY * 0.36),
            control2: CGPoint(x: rect.midX - 42, y: rect.maxY * 0.36)
        )
        p.addCurve(
            to: CGPoint(x: rect.midX - 10, y: rect.maxY),
            control1: CGPoint(x: rect.midX - 10, y: rect.maxY * 0.85),
            control2: CGPoint(x: rect.midX - 10, y: rect.maxY * 0.92)
        )
        return p
    }
}

private struct RadarRingsView: View {
    @State private var animate = false
    var body: some View {
        ZStack {
            ForEach(0..<3, id: \.self) { index in
                Circle()
                    .stroke(Color.white.opacity(0.18), lineWidth: 1.5)
                    .frame(width: 210, height: 210)
                    .scaleEffect(animate ? 1.38 : 0.62)
                    .opacity(animate ? 0.0 : 0.85)
                    .animation(
                        .easeOut(duration: 2.6)
                            .repeatForever(autoreverses: false)
                            .delay(Double(index) * 0.85),
                        value: animate
                    )
            }
        }
        .onAppear { animate = true }
    }
}

private struct FourPointStar: Shape {
    func path(in rect: CGRect) -> Path {
        let w = rect.width, h = rect.height, cx = rect.midX, cy = rect.midY
        var p = Path()
        p.move(to: CGPoint(x: cx, y: 0))
        p.addQuadCurve(to: CGPoint(x: w, y: cy), control: CGPoint(x: cx + w * 0.08, y: cy - h * 0.08))
        p.addQuadCurve(to: CGPoint(x: cx, y: h), control: CGPoint(x: cx + w * 0.08, y: cy + h * 0.08))
        p.addQuadCurve(to: CGPoint(x: 0, y: cy), control: CGPoint(x: cx - w * 0.08, y: cy + h * 0.08))
        p.addQuadCurve(to: CGPoint(x: cx, y: 0), control: CGPoint(x: cx - w * 0.08, y: cy - h * 0.08))
        p.closeSubpath()
        return p
    }
}

private struct SparkleOverlay: View {
    let dense: Bool
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    private let sun = Color(red: 1.0, green: 0.784, blue: 0.341)
    private let mint = Color(red: 0.424, green: 0.969, blue: 0.627)

    private struct StarSpec {
        let x: CGFloat
        let y: CGFloat
        let size: CGFloat
        let isStar: Bool
        let isSun: Bool
        let isMint: Bool
        let alpha: Double
        let speed: Double
        let phase: Double
        let driftX: CGFloat
        let driftY: CGFloat
    }

    private var specs: [StarSpec] {
        var list: [StarSpec] = [
            .init(x: -124, y: -74, size: 20, isStar: true,  isSun: true,  isMint: false, alpha: 1.0,  speed: 1.15, phase: 0.0, driftX: 3.5, driftY: 5.5),
            .init(x:  122, y: -88, size: 15, isStar: true,  isSun: true,  isMint: false, alpha: 0.95, speed: 1.45, phase: 1.3, driftX: 4.0, driftY: 4.5),
            .init(x:  126, y:  72, size: 22, isStar: true,  isSun: true,  isMint: false, alpha: 1.0,  speed: 1.05, phase: 2.6, driftX: 3.0, driftY: 6.0),
            .init(x: -130, y:  80, size: 13, isStar: true,  isSun: true,  isMint: false, alpha: 0.92, speed: 1.60, phase: 3.9, driftX: 4.5, driftY: 4.0),
            .init(x:  -92, y: -42, size:  8, isStar: false, isSun: false, isMint: false, alpha: 0.50, speed: 1.35, phase: 0.8, driftX: 2.5, driftY: 5.0),
            .init(x:   96, y: -46, size:  7, isStar: false, isSun: true,  isMint: false, alpha: 0.95, speed: 1.75, phase: 2.1, driftX: 3.0, driftY: 4.5),
            .init(x:  -86, y:  66, size:  7, isStar: false, isSun: false, isMint: true,  alpha: 0.95, speed: 1.55, phase: 3.3, driftX: 3.5, driftY: 5.0),
            .init(x:   84, y:  74, size: 10, isStar: false, isSun: false, isMint: false, alpha: 0.42, speed: 1.20, phase: 4.7, driftX: 2.5, driftY: 4.5),
        ]
        if dense {
            list += [
                .init(x:  -4, y: -102, size: 12, isStar: true,  isSun: false, isMint: false, alpha: 1.0,  speed: 1.50, phase: 1.7, driftX: 3.0, driftY: 5.0),
                .init(x: -54, y:  -86, size:  6, isStar: false, isSun: true,  isMint: false, alpha: 0.95, speed: 1.85, phase: 4.2, driftX: 3.0, driftY: 4.0),
                .init(x:  56, y:  -84, size:  7, isStar: false, isSun: false, isMint: false, alpha: 0.55, speed: 1.40, phase: 5.3, driftX: 2.5, driftY: 5.0),
            ]
        }
        return list
    }

    var body: some View {
        TimelineView(.animation(minimumInterval: 1.0 / 30.0, paused: reduceMotion)) { timeline in
            let t = reduceMotion ? 0.0 : timeline.date.timeIntervalSinceReferenceDate
            ZStack {
                ForEach(Array(specs.enumerated()), id: \.offset) { _, s in
                    let wave = sin(t * s.speed + s.phase)
                    let cosWave = cos(t * s.speed * 0.72 + s.phase)
                    let twinkle = 0.5 + 0.5 * sin(t * (s.speed * 1.65) + s.phase * 1.4)
                    let scale = reduceMotion ? 1.0 : (0.76 + 0.40 * twinkle)
                    let opacity = s.alpha * (reduceMotion ? 1.0 : (0.55 + 0.45 * twinkle))
                    let color: Color = s.isSun ? sun : (s.isMint ? mint : Color.white)

                    Group {
                        if s.isStar {
                            FourPointStar()
                                .fill(color)
                                .frame(width: s.size, height: s.size)
                                .shadow(color: color.opacity(0.55 * twinkle), radius: 5)
                                .rotationEffect(.degrees(reduceMotion ? 0 : wave * 16))
                        } else {
                            RoundedRectangle(cornerRadius: 2)
                                .fill(color)
                                .frame(width: s.size, height: s.size)
                                .rotationEffect(.degrees(reduceMotion ? 0 : cosWave * 22))
                        }
                    }
                    .scaleEffect(scale)
                    .opacity(opacity)
                    .offset(
                        x: s.x + (reduceMotion ? 0 : cosWave * s.driftX),
                        y: s.y + (reduceMotion ? 0 : wave * s.driftY)
                    )
                }
            }
        }
        .accessibilityHidden(true)
    }
}

/// Interactive 32x8 pixel LED clock illustration matching the v2 redesign hero art.
struct PixelClockArt: View {
    enum Tone { case normal, low }
    enum Anim: Equatable { case steady, blink, dim, flash(Int) }

    let text: String
    var tone: Tone = .normal
    var animation: Anim = .steady

    @State private var litOpacity: Double = 1.0

    private static var glyphs: [Character: [String]] { CompanionSpec.ledGlyphs }

    private var litPixels: Set<Int> {
        var cols: [[Bool]] = []
        let chars = Array(text)
        for (idx, ch) in chars.enumerated() {
            guard let rows = Self.glyphs[ch], let width = rows.first?.count else { continue }
            for x in 0..<width {
                cols.append(rows.map { row in
                    let i = row.index(row.startIndex, offsetBy: x)
                    return row[i] == "#"
                })
            }
            if idx < chars.count - 1 { cols.append(Array(repeating: false, count: 7)) }
        }
        let sx = max(0, (32 - cols.count) / 2)
        var set = Set<Int>()
        for (x, col) in cols.enumerated() where sx + x < 32 {
            for (y, on) in col.enumerated() where on {
                set.insert(y * 32 + (sx + x))
            }
        }
        return set
    }

    var body: some View {
        let onColor = tone == .low
            ? Color(red: 1.0, green: 0.478, blue: 0.361)
            : Color(red: 0.424, green: 0.969, blue: 0.627)
        let lit = litPixels

        ZStack {
            RoundedRectangle(cornerRadius: 22)
                .fill(Color(red: 0.067, green: 0.082, blue: 0.075))
                .overlay(RoundedRectangle(cornerRadius: 22).strokeBorder(Color.white.opacity(0.09), lineWidth: 1.5))
                .shadow(color: Color.black.opacity(0.36), radius: 18, x: 0, y: 12)

            Canvas { ctx, size in
                let padX = size.width * 0.072
                let padY = size.height * 0.19
                let gridW = size.width - padX * 2
                let gridH = size.height - padY * 2
                let cellW = gridW / 32.0
                let cellH = gridH / 8.0
                let pw = cellW * 0.76
                let ph = cellH * 0.76
                let offColor = Color(red: 0.122, green: 0.157, blue: 0.137)

                for y in 0..<8 {
                    for x in 0..<32 {
                        let rect = CGRect(
                            x: padX + CGFloat(x) * cellW + (cellW - pw) / 2,
                            y: padY + CGFloat(y) * cellH + (cellH - ph) / 2,
                            width: pw,
                            height: ph
                        )
                        let path = Path(roundedRect: rect, cornerRadius: max(1, pw * 0.25))
                        if lit.contains(y * 32 + x) {
                            ctx.fill(path, with: .color(onColor.opacity(litOpacity)))
                        } else {
                            ctx.fill(path, with: .color(offColor))
                        }
                    }
                }
            }
            .shadow(color: onColor.opacity(0.45 * litOpacity), radius: 5)
        }
        .onAppear { applyAnimation() }
        .onChange(of: animation) { _, _ in applyAnimation() }
    }

    private func applyAnimation() {
        switch animation {
        case .steady:
            litOpacity = 1.0
        case .dim:
            litOpacity = 0.35
        case .blink:
            litOpacity = 1.0
            withAnimation(.easeInOut(duration: 0.75).repeatForever(autoreverses: true)) {
                litOpacity = 0.55
            }
        case .flash:
            Task {
                for _ in 0..<3 {
                    await MainActor.run { litOpacity = 0.15 }
                    try? await Task.sleep(for: .milliseconds(160))
                    await MainActor.run { litOpacity = 1.0 }
                    try? await Task.sleep(for: .milliseconds(200))
                }
            }
        }
    }
}

private enum OnboardingRowLeading {
    case symbol(String)
    case brand(Int)
}

private struct OnboardingOptionRow: View {
    let title: String
    var subtitle: String? = nil
    var tag: String? = nil
    let selected: Bool
    let leading: OnboardingRowLeading
    var trailingLock: Bool = false
    let action: () -> Void

    private let brand = Color(red: 0.094, green: 0.541, blue: 0.290)
    private let brandTint = SugarTheme.adaptive(0xE4F4EA, 0x163222)
    private let subtleFill = SugarTheme.adaptive(0xF2F6F3, 0x1A211D)
    private let lineColor = SugarTheme.adaptive(0xDCE5DF, 0x2B332E)

    var body: some View {
        Button(action: action) {
            HStack(spacing: 14) {
                ZStack {
                    RoundedRectangle(cornerRadius: 12)
                        .fill(SugarTheme.card)
                        .frame(width: 40, height: 40)
                    switch leading {
                    case .symbol(let name):
                        Image(systemName: name)
                            .font(.system(size: 18, weight: .medium))
                            .foregroundStyle(SugarTheme.text)
                    case .brand(let source):
                        SourceBrandMark(source: source, size: 28)
                    }
                }

                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 8) {
                        Text(title)
                            .font(.system(size: 17, weight: .medium))
                            .foregroundStyle(SugarTheme.text)
                        if let tag {
                            Text(tag)
                                .font(.system(size: 11, weight: .semibold))
                                .foregroundStyle(brand)
                                .padding(.horizontal, 6)
                                .padding(.vertical, 3)
                                .background(selected ? SugarTheme.card : brandTint, in: RoundedRectangle(cornerRadius: 6))
                        }
                    }
                    if let subtitle, !subtitle.isEmpty {
                        Text(subtitle)
                            .font(.system(size: 13))
                            .foregroundStyle(selected ? brand : SugarTheme.secondary)
                    }
                }

                Spacer(minLength: 4)

                if trailingLock {
                    Image(systemName: "lock")
                        .font(.system(size: 14, weight: .medium))
                        .foregroundStyle(SugarTheme.secondary)
                }

                ZStack {
                    Circle()
                        .fill(selected ? brand : SugarTheme.card)
                        .frame(width: 24, height: 24)
                        .overlay(Circle().strokeBorder(selected ? brand : lineColor, lineWidth: 2))
                    if selected {
                        Image(systemName: "checkmark")
                            .font(.system(size: 11, weight: .bold))
                            .foregroundStyle(.white)
                    }
                }
            }
            .padding(.leading, 10)
            .padding(.trailing, 16)
            .padding(.vertical, 10)
            .frame(minHeight: 62)
            .background(selected ? brandTint : subtleFill, in: RoundedRectangle(cornerRadius: 18))
            .overlay(RoundedRectangle(cornerRadius: 18).strokeBorder(selected ? brand : Color.clear, lineWidth: 2))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

private struct OnboardingInputField: View {
    let placeholder: String
    @Binding var text: String
    var keyboard: UIKeyboardType = .default

    var body: some View {
        TextField(placeholder, text: $text)
            .keyboardType(keyboard)
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled()
            .font(.system(size: 17))
            .padding(.horizontal, 18)
            .frame(height: 56)
            .background(SugarTheme.adaptive(0xF2F6F3, 0x1A211D), in: RoundedRectangle(cornerRadius: 16))
    }
}

private struct OnboardingPillButtonStyle: ButtonStyle {
    enum Variant { case primary, secondary, tertiary }
    let variant: Variant
    @Environment(\.isEnabled) private var enabled

    private let brand = Color(red: 0.094, green: 0.541, blue: 0.290)
    private let brandTint = SugarTheme.adaptive(0xE4F4EA, 0x163222)

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: variant == .tertiary ? 16 : 17, weight: variant == .tertiary ? .medium : .semibold))
            .frame(maxWidth: .infinity)
            .frame(height: variant == .tertiary ? 44 : 56)
            .foregroundStyle(foreground)
            .background(background, in: Capsule())
            .scaleEffect(configuration.isPressed ? 0.98 : 1.0)
            .opacity(enabled ? (configuration.isPressed ? 0.85 : 1.0) : 0.45)
            .animation(.easeOut(duration: 0.12), value: configuration.isPressed)
    }

    private var foreground: Color {
        switch variant {
        case .primary: return .white
        case .secondary: return brand
        case .tertiary: return SugarTheme.secondary
        }
    }

    private var background: Color {
        switch variant {
        case .primary: return brand
        case .secondary: return brandTint
        case .tertiary: return .clear
        }
    }
}
