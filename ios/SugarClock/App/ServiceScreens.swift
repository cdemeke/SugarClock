import SwiftUI

// MARK: - Shared Helpers for Service Screens

private extension ClockModel {
    func draftBool(_ key: String, fallback: Bool = false) -> Bool {
        settingsDraft.booleans[key] ?? (settings[key] as? Bool ?? fallback)
    }
    func draftInt(_ key: String, fallback: Int) -> Int {
        if let s = settingsDraft.text[key], let n = Double(s.replacingOccurrences(of: ",", with: ".")) {
            return Int(n.rounded())
        }
        return settings[key] as? Int ?? fallback
    }
    func draftText(_ key: String, fallback: String = "") -> String {
        settingsDraft.text[key] ?? (settings[key] as? String ?? fallback)
    }
    func updateDraftBool(_ value: Bool, key: String) {
        var d = settingsDraft; d.setBool(value, key: key); setDraft(d)
    }
    func updateDraftInt(_ value: Int, key: String) {
        var d = settingsDraft; d.setText(String(value), key: key); setDraft(d)
    }
    func updateDraftText(_ value: String, key: String) {
        var d = settingsDraft; d.setText(value, key: key); setDraft(d)
    }
    func updateDraftSecret(_ value: String, key: String) {
        var d = settingsDraft
        d.setSecretAction(1, key: key)
        d.setText(value, key: key)
        setDraft(d)
    }
    func clearDraftSecret(key: String) {
        var d = settingsDraft
        d.setSecretAction(2, key: key)
        setDraft(d)
    }
    func secretIsSaved(_ key: String) -> Bool {
        let action = settingsDraft.secrets[key] ?? 0
        if action == 2 { return false }
        if action == 1 { return true }
        return settings[key + "_configured"] as? Bool == true
    }
    func hasField(_ key: String) -> Bool {
        fields.isEmpty || fields.contains(where: { $0["key"] as? String == key })
    }
}

private struct ServiceHeadRow: View {
    let title: String
    var subtitle: String? = nil
    var toggle: Binding<Bool>? = nil
    var disabled: Bool = false

    var body: some View {
        HStack(alignment: .center, spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                Text(title)
                    .font(.system(size: 28, weight: .heavy, design: .rounded))
                    .foregroundStyle(SugarTheme.text)
                if let subtitle, !subtitle.isEmpty {
                    Text(subtitle)
                        .font(.system(size: 15))
                        .foregroundStyle(SugarTheme.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer(minLength: 8)
            if let toggle {
                Toggle("", isOn: toggle)
                    .labelsHidden()
                    .tint(SugarTheme.accent)
                    .disabled(disabled)
            }
        }
    }
}

private struct ServiceOffEmptyState: View {
    let pitch: String
    let buttonTitle: String
    let canEdit: Bool
    let onTurnOn: () -> Void

    var body: some View {
        VStack(spacing: 16) {
            Text(pitch)
                .font(.system(size: 15))
                .foregroundStyle(SugarTheme.secondary)
                .multilineTextAlignment(.center)
                .frame(maxWidth: .infinity)
                .padding(.top, 8)
        }
    }
}

// MARK: - 05. Blood Sugar View

struct BloodSugarView: View {
    @EnvironmentObject var model: ClockModel
    @State private var showMore = false
    @State private var showSourceSheet = false
    @State private var showPasswordSheet = false

    private var enabled: Bool { model.draftBool("glucose_enabled", fallback: true) }
    private var source: Int { model.draftInt("data_source", fallback: 1) }
    private var alertsOn: Bool { model.draftBool("alert_enabled", fallback: false) }
    private var useMMOL: Bool { model.draftBool("use_mmol", fallback: false) }

    private var sourceTitle: String {
        switch source {
        case 1: return "Dexcom"
        case 3: return "FreeStyle Libre"
        case 2: return "Demo mode"
        default: return "Nightscout"
        }
    }

    private var sourceAccountSubtitle: String {
        switch source {
        case 1:
            let u = model.draftText("dexcom_username")
            return u.isEmpty ? "Tap to sign in" : u
        case 3:
            return model.secretIsSaved("libre_email") ? "Account saved" : "Tap to sign in"
        case 2:
            return "Synthetic readings"
        default:
            return model.secretIsSaved("server_url") ? "Server URL saved" : "Tap to configure"
        }
    }

    private var hasReading: Bool {
        model.status["data_received"] as? Bool != false && (model.status["glucose"] as? Int ?? 0) > 0
    }

    private var liveReadingText: String {
        if hasReading, let g = model.status["glucose"] as? Int {
            let val = useMMOL ? String(format: "%.1f", Double(g) / 18.0) : "\(g)"
            return "\(val) >"
        }
        return "---"
    }

    private var statusSubtitle: String {
        if !enabled { return "Off. Alarms are paused too." }
        if hasReading, let age = model.status["data_age_ms"] as? Double, age >= 0, age < 4_000_000_000 {
            let mins = max(1, Int((age / 60000.0).rounded()))
            return "Live from \(sourceTitle) · \(mins) min ago"
        }
        if !hasReading {
            return "No reading yet from \(sourceTitle)"
        }
        return "Connected to \(sourceTitle)"
    }

    private var alarmSummary: String {
        guard alertsOn else { return "Off" }
        let mode = model.draftInt("alert_mode", fallback: 0)
        let lo = model.draftText("alert_low", fallback: "70")
        let hi = model.draftText("alert_high", fallback: "250")
        if mode == 1 { return "Low · \(lo)" }
        if mode == 2 { return "High · \(hi)" }
        return "\(lo) · \(hi)"
    }

    var body: some View {
        AppHeroShell(hero: .compact, tone: .night, showBack: true, settingsDock: true) {
            PixelMatrixPreview(text: liveReadingText, tone: .on, dim: !enabled || !hasReading)
                .frame(width: 244)
        } topRight: {
            EmptyView()
        } content: {
            OperationFeedback(showsSettingsFeedback: true)

            ServiceHeadRow(
                title: "Blood sugar",
                subtitle: statusSubtitle,
                toggle: model.hasField("glucose_enabled")
                    ? Binding(get: { enabled }, set: { model.updateDraftBool($0, key: "glucose_enabled") })
                    : nil,
                disabled: !model.canEditSettingsDraft
            )

            if enabled {
                AppGroup {
                    Button { showSourceSheet = true } label: {
                        AppListRow(
                            sourceBrand: source,
                            title: sourceTitle,
                            subtitle: sourceAccountSubtitle,
                            showChevron: true
                        )
                    }
                    .buttonStyle(.plain)

                    if source == 1 {
                        SugarDivider(inset: 60)
                        Button {
                            model.updateDraftBool(!model.draftBool("dexcom_us", fallback: true), key: "dexcom_us")
                        } label: {
                            AppListRow(
                                symbol: "globe",
                                title: "Region",
                                value: model.draftBool("dexcom_us", fallback: true) ? "United States" : "Outside US",
                                showChevron: false
                            )
                        }
                        .buttonStyle(.plain)
                        .disabled(!model.canEditSettingsDraft)

                        SugarDivider(inset: 60)
                        Button { showPasswordSheet = true } label: {
                            AppListRow(
                                symbol: "lock.fill",
                                title: "Dexcom password",
                                value: model.secretIsSaved("dexcom_password") ? "Saved" : "Not set",
                                showChevron: true
                            )
                        }
                        .buttonStyle(.plain)
                    } else if source == 3 {
                        SugarDivider(inset: 60)
                        Button { showPasswordSheet = true } label: {
                            AppListRow(
                                symbol: "lock.fill",
                                title: "Libre password",
                                value: model.secretIsSaved("libre_password") ? "Saved" : "Not set",
                                showChevron: true
                            )
                        }
                        .buttonStyle(.plain)
                    } else if source == 0 {
                        SugarDivider(inset: 60)
                        Button { showPasswordSheet = true } label: {
                            AppListRow(
                                symbol: "key.fill",
                                title: "API token",
                                value: model.secretIsSaved("auth_token") ? "Saved" : "Not set",
                                showChevron: true
                            )
                        }
                        .buttonStyle(.plain)
                    }
                }

                AppGroup {
                    NavigationLink {
                        AlarmsView()
                    } label: {
                        AppListRow(
                            symbol: "bell.fill",
                            title: "Alarms",
                            value: alarmSummary,
                            showChevron: true
                        )
                    }
                    .buttonStyle(.plain)
                }

                Button {
                    withAnimation(.easeInOut(duration: 0.2)) { showMore.toggle() }
                } label: {
                    HStack(spacing: 6) {
                        Text(showMore ? "Fewer options" : "More options")
                        Image(systemName: "chevron.down")
                            .font(.system(size: 13, weight: .bold))
                            .rotationEffect(.degrees(showMore ? 180 : 0))
                    }
                    .font(.system(size: 15, weight: .semibold))
                    .foregroundStyle(SugarTheme.accent)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 4)
                }
                .buttonStyle(.plain)

                if showMore {
                    VStack(alignment: .leading, spacing: 14) {
                        VStack(alignment: .leading, spacing: 8) {
                            SugarSectionHeader(title: "Check for new readings")
                            AppSegmentedControl(
                                options: [(60, "Every min"), (300, "Every 5 min")],
                                selection: Binding(
                                    get: { model.draftInt("poll_interval", fallback: 60) >= 180 ? 300 : 60 },
                                    set: { model.updateDraftInt($0, key: "poll_interval") }
                                )
                            )
                            .disabled(!model.canEditSettingsDraft)
                        }

                        VStack(alignment: .leading, spacing: 8) {
                            SugarSectionHeader(title: "Units")
                            AppSegmentedControl(
                                options: [(false, "mg/dL"), (true, "mmol/L")],
                                selection: Binding(
                                    get: { useMMOL },
                                    set: { model.updateDraftBool($0, key: "use_mmol") }
                                )
                            )
                            .disabled(!model.canEditSettingsDraft)
                        }

                        AppGroup {
                            AppListRow(symbol: "arrow.up.right", title: "Show change (delta)") {
                                Toggle("", isOn: Binding(
                                    get: { model.draftBool("show_delta", fallback: false) },
                                    set: { model.updateDraftBool($0, key: "show_delta") }
                                ))
                                .labelsHidden()
                                .tint(SugarTheme.accent)
                                .disabled(!model.canEditSettingsDraft)
                            }
                            SugarDivider(inset: 60)
                            AppListRow(symbol: "clock.badge.exclamationmark", title: "Stale after") {
                                let stale = model.draftInt("stale_timeout_min", fallback: 20)
                                AppStepper(
                                    valueText: "\(stale)m",
                                    canDecrease: stale > 5 && model.canEditSettingsDraft,
                                    canIncrease: stale < 60 && model.canEditSettingsDraft,
                                    onDecrease: { model.updateDraftInt(max(5, stale - 5), key: "stale_timeout_min") },
                                    onIncrease: { model.updateDraftInt(min(60, stale + 5), key: "stale_timeout_min") }
                                )
                            }
                        }
                    }
                    .transition(.opacity.combined(with: .move(edge: .top)))
                }
            } else {
                Text("Shows your latest reading and sounds alarms.")
                    .font(.system(size: 15))
                    .foregroundStyle(SugarTheme.secondary)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: .infinity)
                    .padding(.top, 8)
            }
        } actions: {
            if !enabled, model.hasField("glucose_enabled") {
                Button("Turn on Blood sugar") {
                    model.updateDraftBool(true, key: "glucose_enabled")
                }
                .buttonStyle(SugarButtonStyle(prominent: true))
                .disabled(!model.canEditSettingsDraft)
            }
        }
        .sheet(isPresented: $showSourceSheet) {
            ReadingSourceSheet()
                .environmentObject(model)
        }
        .sheet(isPresented: $showPasswordSheet) {
            let key = source == 1 ? "dexcom_password" : (source == 3 ? "libre_password" : "auth_token")
            let title = source == 1 ? "Dexcom password" : (source == 3 ? "LibreLinkUp password" : "Nightscout token")
            SecretPasswordSheet(
                title: title,
                isSaved: model.secretIsSaved(key),
                placeholder: "New \(title.lowercased())",
                onSave: { model.updateDraftSecret($0, key: key) },
                onRemove: { model.clearDraftSecret(key: key) }
            )
        }
    }
}

private struct ReadingSourceSheet: View {
    @EnvironmentObject var model: ClockModel
    @Environment(\.dismiss) private var dismiss

    @State private var selectedSource = 1
    @State private var dexcomUser = ""
    @State private var libreEmail = ""
    @State private var serverURL = ""

    var body: some View {
        ScrollView(showsIndicators: false) {
            VStack(spacing: 16) {
                Text("Reading source")
                    .font(.system(size: 24, weight: .heavy, design: .rounded))
                    .padding(.top, 14)

                VStack(spacing: 10) {
                    ForEach([(1, "Dexcom Share"), (3, "FreeStyle Libre"), (0, "Nightscout"), (2, "Demo mode")], id: \.0) { item in
                        SugarOptionCard(title: item.1, selected: selectedSource == item.0) {
                            selectedSource = item.0
                        } leading: {
                            SourceBrandMark(source: item.0, size: 26)
                        }
                    }
                }

                if selectedSource == 1 {
                    TextField("Dexcom username", text: $dexcomUser)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .fieldSurface(elevated: false)
                } else if selectedSource == 3 {
                    TextField("LibreLinkUp email (leave blank to keep saved)", text: $libreEmail)
                        .keyboardType(.emailAddress)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .fieldSurface(elevated: false)
                } else if selectedSource == 0 {
                    TextField("https://your-site.herokuapp.com/api/v1/entries.json", text: $serverURL)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .fieldSurface(elevated: false)
                }

                Button("Apply") {
                    model.updateDraftInt(selectedSource, key: "data_source")
                    if selectedSource == 1 {
                        model.updateDraftText(dexcomUser.trimmingCharacters(in: .whitespacesAndNewlines), key: "dexcom_username")
                    } else if selectedSource == 3, !libreEmail.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        model.updateDraftSecret(libreEmail.trimmingCharacters(in: .whitespacesAndNewlines), key: "libre_email")
                    } else if selectedSource == 0, !serverURL.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        model.updateDraftSecret(serverURL.trimmingCharacters(in: .whitespacesAndNewlines), key: "server_url")
                    }
                    dismiss()
                }
                .buttonStyle(SugarButtonStyle(prominent: true))
                .disabled(!model.canEditSettingsDraft)
            }
            .padding(.horizontal, 24)
            .padding(.bottom, 24)
        }
        .scrollDismissesKeyboard(.interactively)
        .background(SugarTheme.background.ignoresSafeArea())
        .presentationDetents([.large])
        .presentationDragIndicator(.visible)
        .presentationCornerRadius(28)
        .onAppear {
            selectedSource = model.draftInt("data_source", fallback: 1)
            dexcomUser = model.draftText("dexcom_username")
        }
    }
}

// MARK: - 06. Alarms View

struct AlarmsView: View {
    @EnvironmentObject var model: ClockModel
    @State private var playingTest = false
    @State private var testTask: Task<Void, Never>?

    private var enabled: Bool { model.draftBool("alert_enabled", fallback: false) }
    private var alertMode: Int { model.draftInt("alert_mode", fallback: 0) }
    private var useMMOL: Bool { model.draftBool("use_mmol", fallback: false) }

    private var lowMGDL: Int {
        if useMMOL {
            let d = Double((model.settingsDraft.text["alert_low"] ?? "").replacingOccurrences(of: ",", with: ".")) ?? 3.9
            return Int((d * 18.0).rounded())
        }
        return model.draftInt("alert_low", fallback: 70)
    }

    private var highMGDL: Int {
        if useMMOL {
            let d = Double((model.settingsDraft.text["alert_high"] ?? "").replacingOccurrences(of: ",", with: ".")) ?? 13.9
            return Int((d * 18.0).rounded())
        }
        return model.draftInt("alert_high", fallback: 250)
    }

    private func setThreshold(_ mgdl: Int, key: String) {
        if useMMOL {
            model.updateDraftText(String(format: "%.1f", Double(mgdl) / 18.0), key: key)
        } else {
            model.updateDraftInt(mgdl, key: key)
        }
    }

    private func displayVal(_ mgdl: Int) -> String {
        useMMOL ? String(format: "%.1f", Double(mgdl) / 18.0) : "\(mgdl)"
    }

    var body: some View {
        AppHeroShell(hero: .compact, tone: .night, showBack: true, settingsDock: true) {
            PixelMatrixPreview(
                text: useMMOL ? "3.1 v" : "55 v",
                tone: .low,
                dim: !enabled,
                blink: enabled
            )
            .frame(width: 244)
        } topRight: {
            EmptyView()
        } content: {
            OperationFeedback(showsSettingsFeedback: true)

            ServiceHeadRow(
                title: "Alarms",
                subtitle: "Sounds on the clock when you’re out of range.",
                toggle: Binding(get: { enabled }, set: { model.updateDraftBool($0, key: "alert_enabled") }),
                disabled: !model.canEditSettingsDraft || !model.draftBool("glucose_enabled", fallback: true)
            )

            if enabled {
                // Visual 3-zone range bar + Low/High steppers
                AppGroup {
                    GlucoseRangeBar(low: lowMGDL, high: highMGDL, showLow: alertMode != 2, showHigh: alertMode != 1, useMMOL: useMMOL)
                        .padding(.horizontal, 16)
                        .padding(.top, 16)
                        .padding(.bottom, 10)

                    if model.hasField("alert_mode") {
                        AppSegmentedControl(
                            options: [(0, "Low & High"), (1, "Low only"), (2, "High only")],
                            selection: Binding(
                                get: { alertMode },
                                set: { model.updateDraftInt($0, key: "alert_mode") }
                            )
                        )
                        .padding(.horizontal, 16)
                        .padding(.bottom, 12)
                        .disabled(!model.canEditSettingsDraft)
                    }

                    if alertMode != 2 {
                        SugarDivider(inset: 16)
                        AppListRow(title: "Low below") {
                            AppStepper(
                                valueText: displayVal(lowMGDL),
                                canDecrease: lowMGDL > 50 && model.canEditSettingsDraft,
                                canIncrease: lowMGDL + 5 < highMGDL && lowMGDL < 140 && model.canEditSettingsDraft,
                                onDecrease: { setThreshold(max(50, lowMGDL - 5), key: "alert_low") },
                                onIncrease: { setThreshold(min(highMGDL - 10, lowMGDL + 5), key: "alert_low") }
                            )
                        }
                    }

                    if alertMode != 1 {
                        SugarDivider(inset: 16)
                        AppListRow(title: "High above") {
                            AppStepper(
                                valueText: displayVal(highMGDL),
                                canDecrease: highMGDL - 10 > lowMGDL && highMGDL > 120 && model.canEditSettingsDraft,
                                canIncrease: highMGDL < 400 && model.canEditSettingsDraft,
                                onDecrease: { setThreshold(max(lowMGDL + 10, highMGDL - 10), key: "alert_high") },
                                onIncrease: { setThreshold(min(400, highMGDL + 10), key: "alert_high") }
                            )
                        }
                    }
                }

                if model.hasField("alarm_style") {
                    VStack(alignment: .leading, spacing: 8) {
                        SugarSectionHeader(title: "Sound")
                        AppChipPicker(
                            options: [(0, "Steady beeps"), (1, "Chirps"), (2, "Warble"), (3, "Siren"), (4, "Mix")],
                            selection: Binding(
                                get: { model.draftInt("alarm_style", fallback: 0) },
                                set: { model.updateDraftInt($0, key: "alarm_style") }
                            )
                        )
                        .disabled(!model.canEditSettingsDraft)
                    }
                }

                if model.hasField("alert_snooze_min") {
                    VStack(alignment: .leading, spacing: 8) {
                        SugarSectionHeader(title: "Snooze with the middle button for")
                        let snooze = model.draftInt("alert_snooze_min", fallback: 15)
                        let normalized = [5, 15, 30, 60].min(by: { abs($0 - snooze) < abs($1 - snooze) }) ?? 15
                        AppSegmentedControl(
                            options: [(5, "5 min"), (15, "15 min"), (30, "30 min"), (60, "1 hr")],
                            selection: Binding(
                                get: { normalized },
                                set: { model.updateDraftInt($0, key: "alert_snooze_min") }
                            )
                        )
                        .disabled(!model.canEditSettingsDraft)
                    }
                }
            } else {
                Text("The clock sounds when you go out of range.")
                    .font(.system(size: 15))
                    .foregroundStyle(SugarTheme.secondary)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: .infinity)
                    .padding(.top, 8)
            }
        } actions: {
            if !enabled {
                Button("Turn on alarms") {
                    model.updateDraftBool(true, key: "alert_enabled")
                }
                .buttonStyle(SugarButtonStyle(prominent: true))
                .disabled(!model.canEditSettingsDraft || !model.draftBool("glucose_enabled", fallback: true))
            } else if model.supportsAlarmTest {
                Button {
                    toggleTestAlarm()
                } label: {
                    HStack(spacing: 8) {
                        Image(systemName: playingTest ? "stop.fill" : "speaker.wave.2.fill")
                            .font(.system(size: 14, weight: .bold))
                        Text(playingTest ? "Stop test alarm" : "Play a test alarm")
                    }
                }
                .buttonStyle(SugarButtonStyle(prominent: false))
                .disabled(!model.canSend && !playingTest)
            }
        }
        .onDisappear { stopTestAlarm() }
    }

    private func toggleTestAlarm() {
        if playingTest { stopTestAlarm(); return }
        testTask?.cancel()
        playingTest = true
        let style = model.draftInt("alarm_style", fallback: 0)
        let hz = model.draftInt("alarm_hz", fallback: 2800)
        testTask = Task {
            let ok = await model.testAlarmSound(style: style, hz: hz)
            if !ok { await MainActor.run { playingTest = false }; return }
            try? await Task.sleep(for: .seconds(4))
            guard !Task.isCancelled else { return }
            await MainActor.run { playingTest = false }
        }
    }

    private func stopTestAlarm() {
        testTask?.cancel(); testTask = nil
        if playingTest {
            playingTest = false
            Task { await model.stopAlarmSound() }
        }
    }
}

private struct GlucoseRangeBar: View {
    let low: Int
    let high: Int
    let showLow: Bool
    let showHigh: Bool
    let useMMOL: Bool

    private func frac(_ v: Int) -> CGFloat {
        CGFloat(max(0, min(1, Double(v - 40) / 360.0)))
    }
    private func formatted(_ v: Int) -> String {
        useMMOL ? String(format: "%.1f", Double(v) / 18.0) : "\(v)"
    }

    var body: some View {
        let loF = showLow ? frac(low) : 0.0
        let hiF = showHigh ? max(loF + 0.05, frac(high)) : 1.0

        VStack(spacing: 6) {
            GeometryReader { geo in
                let w = geo.size.width
                HStack(spacing: 0) {
                    if loF > 0 {
                        Color(red: 1.0, green: 0.478, blue: 0.361)
                            .frame(width: w * loF)
                    }
                    SugarTheme.accent
                        .frame(width: max(4, w * (hiF - loF)))
                    if hiF < 1.0 {
                        Color(red: 1.0, green: 0.698, blue: 0.247)
                            .frame(maxWidth: .infinity)
                    }
                }
                .clipShape(Capsule())
            }
            .frame(height: 12)

            GeometryReader { geo in
                let w = geo.size.width
                ZStack(alignment: .leading) {
                    if showLow {
                        Text(formatted(low))
                            .font(.system(size: 13, weight: .bold).monospacedDigit())
                            .foregroundStyle(Color(red: 0.816, green: 0.271, blue: 0.231))
                            .position(x: max(18, min(w - 18, w * loF)), y: 9)
                    }
                    if showHigh {
                        Text(formatted(high))
                            .font(.system(size: 13, weight: .bold).monospacedDigit())
                            .foregroundStyle(Color(red: 0.788, green: 0.463, blue: 0.106))
                            .position(x: max(48, min(w - 20, w * hiF)), y: 9)
                    }
                }
            }
            .frame(height: 18)
        }
    }
}

// MARK: - 07. Time View

struct TimeSettingsView: View {
    @EnvironmentObject var model: ClockModel
    @State private var showTimeZoneSheet = false

    private var enabled: Bool { model.draftBool("time_display_enabled", fallback: true) }
    private var use24h: Bool { model.draftBool("use_24h", fallback: false) }
    private var showDate: Bool { model.draftBool("date_on_time_screen", fallback: false) }
    private var tzPosix: String { model.draftText("timezone") }
    private var tzName: String {
        guard let full = ClockTimeZone.matching(tzPosix)?.name else {
            return tzPosix.isEmpty ? "iPhone" : "Custom"
        }
        return full.components(separatedBy: " · ").last ?? full
    }

    var body: some View {
        AppHeroShell(hero: .compact, tone: .night, showBack: true, settingsDock: true) {
            PixelMatrixPreview(text: use24h ? "09:41" : "9:41", tone: .on, dim: !enabled)
                .frame(width: 244)
        } topRight: {
            EmptyView()
        } content: {
            OperationFeedback(showsSettingsFeedback: true)

            ServiceHeadRow(
                title: "Time",
                toggle: Binding(get: { enabled }, set: { model.updateDraftBool($0, key: "time_display_enabled") }),
                disabled: !model.canEditSettingsDraft
            )

            if enabled {
                AppSegmentedControl(
                    options: [(false, "12-hour"), (true, "24-hour")],
                    selection: Binding(get: { use24h }, set: { model.updateDraftBool($0, key: "use_24h") })
                )
                .disabled(!model.canEditSettingsDraft)

                AppGroup {
                    Button { showTimeZoneSheet = true } label: {
                        AppListRow(
                            symbol: "globe",
                            title: "Time zone",
                            subtitle: ClockTimeZone.forPhoneTimeZone().map { tzPosix == $0.posix } == true ? "Follows your iPhone" : nil,
                            value: tzName,
                            showChevron: true
                        )
                    }
                    .buttonStyle(.plain)

                    SugarDivider(inset: 60)

                    AppListRow(symbol: "calendar", title: "Show the date") {
                        Toggle("", isOn: Binding(get: { showDate }, set: { model.updateDraftBool($0, key: "date_on_time_screen") }))
                            .labelsHidden()
                            .tint(SugarTheme.accent)
                            .disabled(!model.canEditSettingsDraft)
                    }
                }

                if showDate, model.hasField("date_format") {
                    VStack(alignment: .leading, spacing: 8) {
                        SugarSectionHeader(title: "Date style")
                        AppChipPicker(
                            options: [(0, "11/29"), (2, "29/11"), (1, "Nov 29")],
                            selection: Binding(
                                get: { model.draftInt("date_format", fallback: 0) },
                                set: { model.updateDraftInt($0, key: "date_format") }
                            )
                        )
                        .disabled(!model.canEditSettingsDraft)
                    }
                }
            } else {
                Text("Shows the time between your other screens.")
                    .font(.system(size: 15))
                    .foregroundStyle(SugarTheme.secondary)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: .infinity)
                    .padding(.top, 8)
            }
        } actions: {
            if !enabled {
                Button("Turn on Time") {
                    model.updateDraftBool(true, key: "time_display_enabled")
                }
                .buttonStyle(SugarButtonStyle(prominent: true))
                .disabled(!model.canEditSettingsDraft)
            }
        }
        .sheet(isPresented: $showTimeZoneSheet) {
            TimeZonePickerSheet(selectedPosix: Binding(
                get: { tzPosix },
                set: { model.updateDraftText($0, key: "timezone") }
            ))
        }
    }
}

private struct TimeZonePickerSheet: View {
    @Environment(\.dismiss) private var dismiss
    @Binding var selectedPosix: String

    var body: some View {
        NavigationStack {
            ScrollView(showsIndicators: false) {
                VStack(spacing: 10) {
                    if let phoneTZ = ClockTimeZone.forPhoneTimeZone() {
                        SugarOptionCard(
                            title: "Use iPhone time zone",
                            subtitle: phoneTZ.name,
                            selected: selectedPosix == phoneTZ.posix
                        ) {
                            selectedPosix = phoneTZ.posix
                            dismiss()
                        } leading: {
                            Image(systemName: "iphone")
                                .font(.system(size: 17, weight: .semibold))
                                .foregroundStyle(SugarTheme.accent)
                        }
                    }

                    ForEach(ClockTimeZone.choices) { zone in
                        SugarOptionCard(
                            title: zone.name,
                            subtitle: zone.observesDaylightSaving ? "Auto DST" : "Fixed offset",
                            selected: selectedPosix == zone.posix
                        ) {
                            selectedPosix = zone.posix
                            dismiss()
                        } leading: {
                            Image(systemName: "globe")
                                .font(.system(size: 16, weight: .semibold))
                                .foregroundStyle(SugarTheme.accent)
                        }
                    }
                }
                .padding(.horizontal, 20)
                .padding(.vertical, 12)
            }
            .background(SugarTheme.background.ignoresSafeArea())
            .navigationTitle("Time zone")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }.fontWeight(.semibold)
                }
            }
        }
        .tint(SugarTheme.accent)
        .presentationDetents([.medium, .large])
        .presentationDragIndicator(.visible)
        .presentationCornerRadius(28)
    }
}

// MARK: - 08. Pixel Pets View

struct PixelPetsView: View {
    @EnvironmentObject var model: ClockModel

    private var enabled: Bool { model.draftBool("ambient_enabled", fallback: false) }
    private var petKey: String {
        model.fields.contains(where: { $0["key"] as? String == "ambient_character" }) ? "ambient_character" : "ambient_creature"
    }
    private var maxPet: Int {
        model.fields.first(where: { $0["key"] as? String == petKey })?["max"] as? Int ?? 6
    }
    private var selectedPetID: Int { model.draftInt(petKey, fallback: 0) }
    private var selectedArtwork: PixelPetArtwork { PixelPetArtwork(rawValue: selectedPetID) ?? .fish }
    private var choices: [PixelPetArtwork] {
        PixelPetArtwork.allCases.filter { $0.rawValue <= maxPet }
    }

    var body: some View {
        AppHeroShell(hero: .compact, tone: .night, showBack: true, settingsDock: true) {
            PixelMatrixPreview(segments: [.pet(selectedArtwork)], dim: !enabled)
                .frame(width: 244)
        } topRight: {
            EmptyView()
        } content: {
            OperationFeedback(showsSettingsFeedback: true)

            ServiceHeadRow(
                title: "Pixel Pets",
                toggle: Binding(get: { enabled }, set: { model.updateDraftBool($0, key: "ambient_enabled") }),
                disabled: !model.canEditSettingsDraft
            )

            if enabled {
                LazyVGrid(
                    columns: Array(repeating: GridItem(.flexible(), spacing: 10), count: 3),
                    spacing: 10
                ) {
                    ForEach(choices) { pet in
                        let isSelected = pet.rawValue == selectedPetID
                        Button {
                            model.updateDraftInt(pet.rawValue, key: petKey)
                        } label: {
                            VStack(spacing: 6) {
                                PixelMatrixPreview(
                                    segments: [.pet(pet)],
                                    columns: 12,
                                    cornerRadius: 12
                                )
                                Text(pet.name)
                                    .font(.system(size: 15, weight: .semibold))
                                    .foregroundStyle(SugarTheme.text)
                                    .lineLimit(1)
                                Text(pet.species)
                                    .font(.system(size: 12))
                                    .foregroundStyle(isSelected ? SugarTheme.accent : SugarTheme.secondary)
                                    .lineLimit(1)
                            }
                            .padding(.horizontal, 8)
                            .padding(.vertical, 9)
                            .frame(maxWidth: .infinity)
                            .background(isSelected ? SugarTheme.accentTint : SugarTheme.surface, in: RoundedRectangle(cornerRadius: 18))
                            .overlay(
                                RoundedRectangle(cornerRadius: 18)
                                    .strokeBorder(isSelected ? SugarTheme.accent : Color.clear, lineWidth: 2)
                            )
                        }
                        .buttonStyle(.plain)
                        .disabled(!model.canEditSettingsDraft)
                    }
                }

                if model.hasField("ambient_seasonal") {
                    AppGroup {
                        AppListRow(
                            symbol: "sparkles",
                            title: "Holiday outfits",
                            subtitle: "Pets dress up on special days"
                        ) {
                            Toggle("", isOn: Binding(
                                get: { model.draftBool("ambient_seasonal", fallback: true) },
                                set: { model.updateDraftBool($0, key: "ambient_seasonal") }
                            ))
                            .labelsHidden()
                            .tint(SugarTheme.accent)
                            .disabled(!model.canEditSettingsDraft)
                        }
                    }
                }
            } else {
                Text("A tiny companion that lives on your clock.")
                    .font(.system(size: 15))
                    .foregroundStyle(SugarTheme.secondary)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: .infinity)
                    .padding(.top, 8)
            }
        } actions: {
            if !enabled {
                Button("Turn on Pixel Pets") {
                    model.updateDraftBool(true, key: "ambient_enabled")
                }
                .buttonStyle(SugarButtonStyle(prominent: true))
                .disabled(!model.canEditSettingsDraft)
            }
        }
    }
}

// MARK: - 09. Weather View

struct WeatherSettingsView: View {
    @EnvironmentObject var model: ClockModel
    @State private var showKeySheet = false
    @State private var showCitySheet = false

    private var enabled: Bool { model.draftBool("weather_enabled", fallback: false) }
    private var hasKey: Bool { model.secretIsSaved("weather_api_key") }
    private var useF: Bool { model.draftBool("weather_use_f", fallback: true) }
    private var city: String { model.draftText("weather_city", fallback: "New York,US") }
    private var pollMin: Int { model.draftInt("weather_poll_min", fallback: 30) }

    var body: some View {
        AppHeroShell(hero: .compact, tone: .night, showBack: true, settingsDock: true) {
            PixelMatrixPreview(
                segments: [.text(useF ? "72°F" : "22°C", .on), .sun],
                dim: !enabled
            )
            .frame(width: 244)
        } topRight: {
            EmptyView()
        } content: {
            OperationFeedback(showsSettingsFeedback: true)

            ServiceHeadRow(
                title: "Weather",
                subtitle: enabled ? "Updates every \(pollMin) min" : nil,
                toggle: hasKey ? Binding(get: { enabled }, set: { model.updateDraftBool($0, key: "weather_enabled") }) : nil,
                disabled: !model.canEditSettingsDraft
            )

            if !hasKey {
                VStack(alignment: .leading, spacing: 12) {
                    Text("Add a weather key to turn this on")
                        .font(.system(size: 19, weight: .bold, design: .rounded))
                    Text("Weather comes from OpenWeather. Their free key works.")
                        .font(.system(size: 15))
                        .foregroundStyle(SugarTheme.secondary)
                    Button { showKeySheet = true } label: {
                        Label("Add key", systemImage: "key.fill")
                    }
                    .buttonStyle(SugarButtonStyle(prominent: true))
                    .disabled(!model.canEditSettingsDraft)
                }
                .padding(18)
                .background(SugarTheme.accentTint, in: RoundedRectangle(cornerRadius: 22))
            }

            AppGroup {
                Button { showCitySheet = true } label: {
                    AppListRow(
                        symbol: "mappin.and.ellipse",
                        title: "Location",
                        value: city.isEmpty ? "Set city" : city,
                        showChevron: true
                    )
                }
                .buttonStyle(.plain)

                if hasKey {
                    SugarDivider(inset: 60)
                    Button { showKeySheet = true } label: {
                        AppListRow(
                            symbol: "key.fill",
                            title: "OpenWeather key",
                            value: "Saved",
                            showChevron: true
                        )
                    }
                    .buttonStyle(.plain)
                }
            }

            AppSegmentedControl(
                options: [(true, "Fahrenheit"), (false, "Celsius")],
                selection: Binding(get: { useF }, set: { model.updateDraftBool($0, key: "weather_use_f") })
            )
            .disabled(!model.canEditSettingsDraft)
        } actions: {
            EmptyView()
        }
        .sheet(isPresented: $showKeySheet) {
            SecretPasswordSheet(
                title: "OpenWeather API key",
                isSaved: hasKey,
                subtitle: "Saved on your clock. It’s never shown again.",
                placeholder: "Paste OpenWeather API key",
                onSave: {
                    model.updateDraftSecret($0, key: "weather_api_key")
                    if !enabled { model.updateDraftBool(true, key: "weather_enabled") }
                },
                onRemove: { model.clearDraftSecret(key: "weather_api_key") }
            )
        }
        .sheet(isPresented: $showCitySheet) {
            TextEditSheet(
                title: "Weather location",
                subtitle: "City and country (e.g. New York,US) or a ZIP code.",
                placeholder: "New York,US",
                initialValue: city
            ) { newCity in
                model.updateDraftText(newCity, key: "weather_city")
            }
        }
    }
}

// MARK: - 10. Pomodoro View

struct PomodoroSettingsView: View {
    @EnvironmentObject var model: ClockModel

    private var enabled: Bool { model.draftBool("timer_enabled", fallback: false) }
    private var workMin: Int { model.draftInt("timer_work_min", fallback: 25) }
    private var breakMin: Int { model.draftInt("timer_break_min", fallback: 5) }
    private var sessions: Int { model.draftInt("timer_sessions", fallback: 4) }

    private var activePreset: String {
        if workMin == 15 && breakMin == 3 { return "short" }
        if workMin == 50 && breakMin == 10 { return "deep" }
        return "classic"
    }

    private func applyPreset(_ id: String) {
        switch id {
        case "short":
            model.updateDraftInt(15, key: "timer_work_min")
            model.updateDraftInt(3, key: "timer_break_min")
            model.updateDraftInt(10, key: "timer_long_break_min")
        case "deep":
            model.updateDraftInt(50, key: "timer_work_min")
            model.updateDraftInt(10, key: "timer_break_min")
            model.updateDraftInt(20, key: "timer_long_break_min")
        default:
            model.updateDraftInt(25, key: "timer_work_min")
            model.updateDraftInt(5, key: "timer_break_min")
            model.updateDraftInt(15, key: "timer_long_break_min")
        }
    }

    var body: some View {
        AppHeroShell(hero: .compact, tone: .night, showBack: true, settingsDock: true) {
            PixelMatrixPreview(text: "\(workMin):00", dim: !enabled)
                .frame(width: 244)
        } topRight: {
            EmptyView()
        } content: {
            OperationFeedback(showsSettingsFeedback: true)

            ServiceHeadRow(
                title: "Pomodoro",
                toggle: Binding(get: { enabled }, set: { model.updateDraftBool($0, key: "timer_enabled") }),
                disabled: !model.canEditSettingsDraft
            )

            if enabled {
                VStack(spacing: 10) {
                    SugarOptionCard(
                        title: "Classic",
                        subtitle: "25 min focus · 5 min break",
                        badge: "Popular",
                        selected: activePreset == "classic"
                    ) { applyPreset("classic") } leading: {
                        Image(systemName: "timer").font(.system(size: 17, weight: .semibold)).foregroundStyle(SugarTheme.accent)
                    }

                    SugarOptionCard(
                        title: "Quick",
                        subtitle: "15 min focus · 3 min break",
                        selected: activePreset == "short"
                    ) { applyPreset("short") } leading: {
                        Image(systemName: "bolt.fill").font(.system(size: 17, weight: .semibold)).foregroundStyle(SugarTheme.accent)
                    }

                    SugarOptionCard(
                        title: "Deep work",
                        subtitle: "50 min focus · 10 min break",
                        selected: activePreset == "deep"
                    ) { applyPreset("deep") } leading: {
                        Image(systemName: "brain.head.profile").font(.system(size: 17, weight: .semibold)).foregroundStyle(SugarTheme.accent)
                    }
                }
                .disabled(!model.canEditSettingsDraft)

                AppGroup {
                    AppListRow(title: "Long break after") {
                        AppStepper(
                            valueText: "\(sessions) rounds",
                            canDecrease: sessions > 2 && model.canEditSettingsDraft,
                            canIncrease: sessions < 8 && model.canEditSettingsDraft,
                            onDecrease: { model.updateDraftInt(max(2, sessions - 1), key: "timer_sessions") },
                            onIncrease: { model.updateDraftInt(min(8, sessions + 1), key: "timer_sessions") }
                        )
                    }
                    if model.hasField("timer_buzzer") {
                        SugarDivider(inset: 16)
                        AppListRow(title: "Sound") {
                            Toggle("", isOn: Binding(
                                get: { model.draftBool("timer_buzzer", fallback: true) },
                                set: { model.updateDraftBool($0, key: "timer_buzzer") }
                            ))
                            .labelsHidden()
                            .tint(SugarTheme.accent)
                            .disabled(!model.canEditSettingsDraft)
                        }
                    }
                }

                Text("Start and pause with the clock’s middle button.")
                    .font(.system(size: 14))
                    .foregroundStyle(SugarTheme.secondary)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: .infinity)
            } else {
                Text("A focus timer you run from the clock’s buttons.")
                    .font(.system(size: 15))
                    .foregroundStyle(SugarTheme.secondary)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: .infinity)
                    .padding(.top, 8)
            }
        } actions: {
            if !enabled {
                Button("Turn on Pomodoro") {
                    model.updateDraftBool(true, key: "timer_enabled")
                }
                .buttonStyle(SugarButtonStyle(prominent: true))
                .disabled(!model.canEditSettingsDraft)
            }
        }
    }
}

// MARK: - 11. Stopwatch View

struct StopwatchSettingsView: View {
    @EnvironmentObject var model: ClockModel
    private var enabled: Bool { model.draftBool("stopwatch_enabled", fallback: false) }

    var body: some View {
        AppHeroShell(hero: .compact, tone: .night, showBack: true, settingsDock: true) {
            PixelMatrixPreview(text: "00:00", dim: !enabled)
                .frame(width: 244)
        } topRight: {
            EmptyView()
        } content: {
            OperationFeedback(showsSettingsFeedback: true)

            ServiceHeadRow(
                title: "Stopwatch",
                toggle: Binding(get: { enabled }, set: { model.updateDraftBool($0, key: "stopwatch_enabled") }),
                disabled: !model.canEditSettingsDraft
            )

            if enabled {
                HStack {
                    Spacer()
                    HardwareButtonsDiagram()
                    Spacer()
                }
                .padding(.vertical, 6)

                VStack(spacing: 10) {
                    NumberedStepRow(number: 1, text: "Press the middle button to start or stop")
                    NumberedStepRow(number: 2, text: "Hold it for 2 seconds to reset")
                }
            } else {
                Text("Start, stop and reset from the clock’s buttons.")
                    .font(.system(size: 15))
                    .foregroundStyle(SugarTheme.secondary)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: .infinity)
                    .padding(.top, 8)
            }
        } actions: {
            if !enabled {
                Button("Turn on Stopwatch") {
                    model.updateDraftBool(true, key: "stopwatch_enabled")
                }
                .buttonStyle(SugarButtonStyle(prominent: true))
                .disabled(!model.canEditSettingsDraft)
            }
        }
    }
}

// MARK: - 12. Countdown View

struct CountdownSettingsView: View {
    @EnvironmentObject var model: ClockModel

    private var enabled: Bool { model.draftBool("countdown_enabled", fallback: false) }
    private var eventName: String { model.draftText("countdown_name") }
    private var timestamp: Double { Double(model.draftText("countdown_target", fallback: "0")) ?? 0 }
    private var targetDate: Date {
        timestamp > 0 ? Date(timeIntervalSince1970: timestamp) : Date().addingTimeInterval(86400 * 47)
    }

    private var daysPreview: String {
        let secs = max(0, targetDate.timeIntervalSinceNow)
        let days = Int(ceil(secs / 86400.0))
        if days >= 1 { return "\(min(999, days))d" }
        let hours = max(1, Int(ceil(secs / 3600.0)))
        return "\(hours)h"
    }

    var body: some View {
        AppHeroShell(hero: .compact, tone: .night, showBack: true, settingsDock: true) {
            PixelMatrixPreview(text: daysPreview, dim: !enabled)
                .frame(width: 244)
        } topRight: {
            EmptyView()
        } content: {
            OperationFeedback(showsSettingsFeedback: true)

            ServiceHeadRow(
                title: "Countdown",
                toggle: Binding(get: { enabled }, set: {
                    model.updateDraftBool($0, key: "countdown_enabled")
                    if $0 && timestamp <= 0 {
                        model.updateDraftText(String(Int(Date().addingTimeInterval(86400 * 30).timeIntervalSince1970)), key: "countdown_target")
                    }
                }),
                disabled: !model.canEditSettingsDraft
            )

            if enabled {
                HStack(spacing: 10) {
                    Text("Counting down to")
                        .font(.system(size: 15))
                        .foregroundStyle(SugarTheme.secondary)
                    TextField("Vacation", text: Binding(
                        get: { eventName },
                        set: { model.updateDraftText($0, key: "countdown_name") }
                    ))
                    .multilineTextAlignment(.trailing)
                    .font(.system(size: 16.5, weight: .medium))
                    .disabled(!model.canEditSettingsDraft)
                }
                .padding(.horizontal, 16)
                .frame(height: 56)
                .background(SugarTheme.surface, in: RoundedRectangle(cornerRadius: 16))

                AppGroup {
                    AppListRow(symbol: "calendar", title: "Date") {
                        DatePicker(
                            "",
                            selection: Binding(
                                get: { targetDate },
                                set: { model.updateDraftText(String(Int($0.timeIntervalSince1970)), key: "countdown_target") }
                            ),
                            displayedComponents: .date
                        )
                        .labelsHidden()
                        .tint(SugarTheme.accent)
                        .disabled(!model.canEditSettingsDraft)
                    }
                    SugarDivider(inset: 60)
                    AppListRow(symbol: "clock.fill", title: "Time") {
                        DatePicker(
                            "",
                            selection: Binding(
                                get: { targetDate },
                                set: { model.updateDraftText(String(Int($0.timeIntervalSince1970)), key: "countdown_target") }
                            ),
                            displayedComponents: .hourAndMinute
                        )
                        .labelsHidden()
                        .tint(SugarTheme.accent)
                        .disabled(!model.canEditSettingsDraft)
                    }
                }

                Text("Shows days left, then hours on the last day.")
                    .font(.system(size: 14))
                    .foregroundStyle(SugarTheme.secondary)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: .infinity)
            } else {
                Text("Counts the days to something you’re looking forward to.")
                    .font(.system(size: 15))
                    .foregroundStyle(SugarTheme.secondary)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: .infinity)
                    .padding(.top, 8)
            }
        } actions: {
            if !enabled {
                Button("Turn on Countdown") {
                    model.updateDraftBool(true, key: "countdown_enabled")
                    if timestamp <= 0 {
                        model.updateDraftText(String(Int(Date().addingTimeInterval(86400 * 30).timeIntervalSince1970)), key: "countdown_target")
                    }
                }
                .buttonStyle(SugarButtonStyle(prominent: true))
                .disabled(!model.canEditSettingsDraft)
            } else {
                Button("Clear countdown", role: .destructive) {
                    model.updateDraftBool(false, key: "countdown_enabled")
                    model.updateDraftText("", key: "countdown_name")
                    model.updateDraftText("0", key: "countdown_target")
                }
                .buttonStyle(SugarTertiaryButtonStyle(destructive: true))
                .disabled(!model.canEditSettingsDraft)
            }
        }
    }
}

// MARK: - 13. System Monitor View

struct SystemMonitorSettingsView: View {
    @EnvironmentObject var model: ClockModel

    private var enabled: Bool { model.draftBool("sysmon_enabled", fallback: false) }
    private var style: Int { model.draftInt("sysmon_display_mode", fallback: 0) }
    private var warnPct: Int { model.draftInt("sysmon_warn_pct", fallback: 70) }
    private var critPct: Int { model.draftInt("sysmon_crit_pct", fallback: 90) }
    private var labelText: String {
        let raw = model.draftText("sysmon_label", fallback: "CPU").trimmingCharacters(in: .whitespacesAndNewlines)
        return raw.isEmpty ? "CPU" : String(raw.prefix(4)).uppercased()
    }

    private var previewTone: LEDTone {
        if 42 >= critPct { return .low }
        if 42 >= warnPct { return .amber }
        return .on
    }

    var body: some View {
        AppHeroShell(hero: .compact, tone: .night, showBack: true, settingsDock: true) {
            if style == 1 {
                PixelMatrixPreview(
                    segments: [.text(labelText, previewTone), .bar(42, previewTone)],
                    tone: previewTone,
                    dim: !enabled
                )
                .frame(width: 244)
            } else {
                PixelMatrixPreview(
                    text: "\(labelText) 42%",
                    tone: previewTone,
                    dim: !enabled
                )
                .frame(width: 244)
            }
        } topRight: {
            EmptyView()
        } content: {
            OperationFeedback(showsSettingsFeedback: true)

            ServiceHeadRow(
                title: "System monitor",
                toggle: enabled ? Binding(get: { enabled }, set: { model.updateDraftBool($0, key: "sysmon_enabled") }) : nil,
                disabled: !model.canEditSettingsDraft
            )

            if !enabled {
                VStack(alignment: .leading, spacing: 12) {
                    Text("Needs the SugarClock helper")
                        .font(.system(size: 19, weight: .bold, design: .rounded))
                    Text("A small app on your computer sends its stats to the clock.")
                        .font(.system(size: 15))
                        .foregroundStyle(SugarTheme.secondary)
                    Button("Turn on System monitor") {
                        model.updateDraftBool(true, key: "sysmon_enabled")
                    }
                    .buttonStyle(SugarButtonStyle(prominent: true))
                    .disabled(!model.canEditSettingsDraft)
                }
                .padding(18)
                .background(SugarTheme.accentTint, in: RoundedRectangle(cornerRadius: 22))
            }

            AppSegmentedControl(
                options: [(0, "Number"), (1, "Bar")],
                selection: Binding(get: { style }, set: { model.updateDraftInt($0, key: "sysmon_display_mode") })
            )
            .disabled(!model.canEditSettingsDraft)

            AppGroup {
                AppListRow(title: "Turn amber at") {
                    AppStepper(
                        valueText: "\(warnPct)%",
                        canDecrease: warnPct > 10 && model.canEditSettingsDraft,
                        canIncrease: warnPct + 5 < critPct && model.canEditSettingsDraft,
                        onDecrease: { model.updateDraftInt(max(10, warnPct - 5), key: "sysmon_warn_pct") },
                        onIncrease: { model.updateDraftInt(min(critPct - 5, warnPct + 5), key: "sysmon_warn_pct") }
                    )
                }
                SugarDivider(inset: 16)
                AppListRow(title: "Turn red at") {
                    AppStepper(
                        valueText: "\(critPct)%",
                        canDecrease: critPct - 5 > warnPct && model.canEditSettingsDraft,
                        canIncrease: critPct < 100 && model.canEditSettingsDraft,
                        onDecrease: { model.updateDraftInt(max(warnPct + 5, critPct - 5), key: "sysmon_crit_pct") },
                        onIncrease: { model.updateDraftInt(min(100, critPct + 5), key: "sysmon_crit_pct") }
                    )
                }
            }
        } actions: {
            EmptyView()
        }
    }
}

// MARK: - 14. Display View

struct DisplaySettingsView: View {
    @EnvironmentObject var model: ClockModel

    private var rawBrightness: Int { model.draftInt("brightness", fallback: 100) }
    private var brightnessPct: Int {
        max(5, min(100, Int((Double(rawBrightness) / 255.0 * 100.0).rounded())))
    }
    private var autoBright: Bool { model.draftBool("auto_brightness", fallback: true) }
    private var rotate: Bool { model.draftBool("auto_cycle_enabled", fallback: true) }
    private var rotateSec: Int { model.draftInt("auto_cycle_sec", fallback: 10) }
    private var defaultMode: Int { model.draftInt("default_mode", fallback: 0) }

    var body: some View {
        AppHeroShell(hero: .compact, tone: .night, showBack: true, settingsDock: true) {
            PixelMatrixPreview(
                text: "118 >",
                tone: .on,
                brightnessOpacity: 0.35 + Double(brightnessPct) / 100.0 * 0.65
            )
            .frame(width: 244)
        } topRight: {
            EmptyView()
        } content: {
            OperationFeedback(showsSettingsFeedback: true)

            ServiceHeadRow(title: "Display")

            if model.hasField("brightness") || model.hasField("auto_brightness") {
                AppGroup {
                    if model.hasField("brightness") {
                        AppListRow(title: "Brightness", value: "\(brightnessPct)%")
                        HStack(spacing: 12) {
                            Image(systemName: "sun.min")
                                .font(.system(size: 15))
                                .foregroundStyle(SugarTheme.secondary)
                            Slider(
                                value: Binding(
                                    get: { Double(brightnessPct) },
                                    set: { pct in
                                        let raw = max(1, min(255, Int((pct / 100.0 * 255.0).rounded())))
                                        model.updateDraftInt(raw, key: "brightness")
                                    }
                                ),
                                in: 5...100,
                                step: 1
                            )
                            .tint(SugarTheme.accent)
                            .disabled(!model.canEditSettingsDraft)
                            Image(systemName: "sun.max")
                                .font(.system(size: 19))
                                .foregroundStyle(SugarTheme.secondary)
                        }
                        .padding(.horizontal, 16)
                        .padding(.bottom, 12)
                    }

                    if model.hasField("auto_brightness") {
                        SugarDivider(inset: 16)
                        AppListRow(
                            title: "Auto brightness",
                            subtitle: "Adjusts automatically to room lighting"
                        ) {
                            Toggle("", isOn: Binding(
                                get: { autoBright },
                                set: { model.updateDraftBool($0, key: "auto_brightness") }
                            ))
                            .labelsHidden()
                            .tint(SugarTheme.accent)
                            .disabled(!model.canEditSettingsDraft)
                        }
                    }
                }
            }

            if model.hasField("auto_cycle_enabled") {
                AppGroup {
                    AppListRow(title: "Rotate between screens") {
                        Toggle("", isOn: Binding(
                            get: { rotate },
                            set: { model.updateDraftBool($0, key: "auto_cycle_enabled") }
                        ))
                        .labelsHidden()
                        .tint(SugarTheme.accent)
                        .disabled(!model.canEditSettingsDraft)
                    }
                }

                if rotate {
                    VStack(alignment: .leading, spacing: 8) {
                        SugarSectionHeader(title: "Change screens every")
                        let snapped = [5, 10, 30, 60].min(by: { abs($0 - rotateSec) < abs($1 - rotateSec) }) ?? 10
                        AppSegmentedControl(
                            options: [(5, "5 sec"), (10, "10 sec"), (30, "30 sec"), (60, "1 min")],
                            selection: Binding(
                                get: { snapped },
                                set: { model.updateDraftInt($0, key: "auto_cycle_sec") }
                            )
                        )
                        .disabled(!model.canEditSettingsDraft)
                    }
                } else if model.hasField("default_mode") {
                    VStack(alignment: .leading, spacing: 8) {
                        SugarSectionHeader(title: "Always show")
                        AppChipPicker(
                            options: [(0, "Blood sugar"), (1, "Time"), (2, "Weather"), (3, "Pet")],
                            selection: Binding(
                                get: { defaultMode },
                                set: { model.updateDraftInt($0, key: "default_mode") }
                            )
                        )
                        .disabled(!model.canEditSettingsDraft)
                    }
                }
            }
        } actions: {
            EmptyView()
        }
    }
}

// MARK: - Small Reusable Text Edit Sheet

private struct TextEditSheet: View {
    @Environment(\.dismiss) private var dismiss
    let title: String
    let subtitle: String
    let placeholder: String
    let initialValue: String
    let onSave: (String) -> Void
    @State private var text = ""

    var body: some View {
        ScrollView(showsIndicators: false) {
            VStack(spacing: 16) {
                VStack(spacing: 6) {
                    Text(title).font(.system(size: 24, weight: .heavy, design: .rounded))
                    Text(subtitle).font(.subheadline).foregroundStyle(SugarTheme.secondary).multilineTextAlignment(.center)
                }
                .padding(.top, 14)

                TextField(placeholder, text: $text)
                    .autocorrectionDisabled()
                    .fieldSurface(elevated: false)

                Button("Save") {
                    onSave(text.trimmingCharacters(in: .whitespacesAndNewlines))
                    dismiss()
                }
                .buttonStyle(SugarButtonStyle(prominent: true))
            }
            .padding(.horizontal, 24)
            .padding(.bottom, 24)
        }
        .scrollDismissesKeyboard(.interactively)
        .background(SugarTheme.background.ignoresSafeArea())
        .presentationDetents([.medium])
        .presentationDragIndicator(.visible)
        .presentationCornerRadius(28)
        .onAppear { text = initialValue }
    }
}
