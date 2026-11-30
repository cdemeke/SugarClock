import SwiftUI

// MARK: - 02. Clock Dashboard & 03. Needs Setup

struct DeviceView: View {
    @EnvironmentObject var model: ClockModel
    @State private var showingSetupWizard = false
    @State private var showingConnectionDetails = false

    private var clockName: String { model.selected?.nickname ?? "SugarClock" }
    private var useMMOL: Bool { model.settings["use_mmol"] as? Bool == true }

    private var statusChipInfo: (text: String, style: AppStatusChip.Style) {
        if model.needsSetup {
            return ("Not showing readings yet", .amber)
        }
        let conn = model.connectionStatus
        switch conn.level {
        case .connected:
            if let age = model.status["data_age_ms"] as? Double, age >= 0, age < 4_000_000_000 {
                let mins = max(1, Int((age / 60000.0).rounded()))
                return ("Live · updated \(mins) min ago", .green)
            }
            if let link = conn.link {
                return ("Live · \(link)", .green)
            }
            return ("Live · connected", .green)
        case .connecting:
            return ("Syncing with clock…", .amber)
        case .failed, .idle:
            if let synced = model.lastSettingsRefresh {
                return ("Offline · \(synced.formatted(.relative(presentation: .named)))", .grey)
            }
            return ("Offline", .grey)
        }
    }

    private func draftBool(_ key: String, fallback: Bool = false) -> Bool {
        model.settingsDraft.booleans[key] ?? (model.settings[key] as? Bool ?? fallback)
    }
    private func draftInt(_ key: String, fallback: Int) -> Int {
        if let s = model.settingsDraft.text[key], let n = Double(s) { return Int(n.rounded()) }
        return model.settings[key] as? Int ?? fallback
    }

    private var glucoseTileValue: String {
        guard draftBool("glucose_enabled", fallback: true) else { return "Off" }
        if let g = model.status["glucose"] as? Int, g > 0 {
            let formatted = useMMOL ? String(format: "%.1f mmol/L", Double(g) / 18.0) : "\(g) mg/dL"
            return "\(formatted) \(Self.trendArrow(model.status["trend"] as? String))"
        }
        let src = draftInt("data_source", fallback: 1)
        return [1: "Dexcom", 3: "Libre", 2: "Demo", 0: "Nightscout"][src] ?? "On"
    }

    private var timeTileValue: String {
        guard draftBool("time_display_enabled", fallback: true) else { return "Off" }
        let use24 = draftBool("use_24h", fallback: false)
        let f = DateFormatter()
        f.dateFormat = use24 ? "HH:mm" : "h:mm a"
        return f.string(from: Date())
    }

    private var petTileValue: String {
        guard draftBool("ambient_enabled", fallback: false) else { return "Off" }
        let id = draftInt("ambient_character", fallback: draftInt("ambient_creature", fallback: 0))
        return PixelPetArtwork(rawValue: id)?.name ?? "On"
    }

    private var weatherTileValue: String {
        guard draftBool("weather_enabled", fallback: false) else { return "Off" }
        let city = model.settingsDraft.text["weather_city"] ?? (model.settings["weather_city"] as? String ?? "")
        return city.isEmpty ? "On" : city.components(separatedBy: ",").first ?? "On"
    }

    private var pomoTileValue: String {
        guard draftBool("timer_enabled", fallback: false) else { return "Off" }
        let work = draftInt("timer_work_min", fallback: 25)
        if work == 15 { return "Quick" }
        if work == 50 { return "Deep work" }
        return "Classic"
    }

    private var countdownTileValue: String {
        guard draftBool("countdown_enabled", fallback: false) else { return "Off" }
        let raw = model.settingsDraft.text["countdown_target"] ?? String(describing: model.settings["countdown_target"] ?? 0)
        if let ts = Double(raw), ts > 0 {
            let days = max(0, Int(ceil(Date(timeIntervalSince1970: ts).timeIntervalSinceNow / 86400.0)))
            return days == 1 ? "1 day" : "\(days) days"
        }
        return "Ready"
    }

    private var stopwatchTileValue: String {
        draftBool("stopwatch_enabled", fallback: false) ? "Ready" : "Off"
    }

    private var sysmonTileValue: String {
        guard draftBool("sysmon_enabled", fallback: false) else { return "Off" }
        let lbl = model.settingsDraft.text["sysmon_label"] ?? (model.settings["sysmon_label"] as? String ?? "CPU")
        return lbl.isEmpty ? "On" : lbl
    }

    var body: some View {
        AppHeroShell(hero: .mid, tone: .night, showBack: true, settingsDock: true) {
            if model.needsSetup {
                PixelMatrixPreview(text: "HI!", tone: .on, dim: true)
                    .frame(width: 286)
            } else {
                LiveClockDisplayCard(embeddedInHero: true)
                    .frame(maxWidth: 320)
                    .padding(.horizontal, 12)
            }
        } topRight: {
            NavigationLink {
                ClockDetailsView()
            } label: {
                AppHeroIconButton(symbol: "gearshape", label: "Clock settings")
            }
            .buttonStyle(.plain)
        } content: {
            // Centered clock name + tappable status chip
            VStack(spacing: 8) {
                Text(clockName)
                    .font(.system(size: 28, weight: .heavy, design: .rounded))
                    .foregroundStyle(SugarTheme.text)
                    .multilineTextAlignment(.center)

                let chip = statusChipInfo
                Button { showingConnectionDetails = true } label: {
                    AppStatusChip(text: chip.text, style: chip.style)
                }
                .buttonStyle(.plain)
                .popover(isPresented: $showingConnectionDetails, arrowEdge: .top) {
                    ConnectionPopoverContent()
                        .environmentObject(model)
                        .presentationCompactAdaptation(.popover)
                }
            }
            .frame(maxWidth: .infinity)

            OperationFeedback(showsSettingsFeedback: true)

            if model.needsSetup {
                setupChecklistCard
            } else {
                VStack(alignment: .leading, spacing: 10) {
                    SugarSectionHeader(title: "On your clock")

                    LazyVGrid(
                        columns: [GridItem(.flexible(), spacing: 10), GridItem(.flexible(), spacing: 10)],
                        spacing: 10
                    ) {
                        serviceTile(
                            symbol: "drop.fill",
                            title: "Blood sugar",
                            value: glucoseTileValue,
                            on: draftBool("glucose_enabled", fallback: true)
                        ) { BloodSugarView() }

                        serviceTile(
                            symbol: "clock.fill",
                            title: "Time",
                            value: timeTileValue,
                            on: draftBool("time_display_enabled", fallback: true)
                        ) { TimeSettingsView() }

                        serviceTile(
                            symbol: "sparkles",
                            title: "Pixel Pets",
                            value: petTileValue,
                            on: draftBool("ambient_enabled", fallback: false)
                        ) { PixelPetsView() }

                        serviceTile(
                            symbol: "cloud.sun.fill",
                            title: "Weather",
                            value: weatherTileValue,
                            on: draftBool("weather_enabled", fallback: false)
                        ) { WeatherSettingsView() }

                        serviceTile(
                            symbol: "timer",
                            title: "Pomodoro",
                            value: pomoTileValue,
                            on: draftBool("timer_enabled", fallback: false)
                        ) { PomodoroSettingsView() }

                        serviceTile(
                            symbol: "flag.fill",
                            title: "Countdown",
                            value: countdownTileValue,
                            on: draftBool("countdown_enabled", fallback: false)
                        ) { CountdownSettingsView() }

                        serviceTile(
                            symbol: "stopwatch.fill",
                            title: "Stopwatch",
                            value: stopwatchTileValue,
                            on: draftBool("stopwatch_enabled", fallback: false)
                        ) { StopwatchSettingsView() }

                        serviceTile(
                            symbol: "cpu",
                            title: "System monitor",
                            value: sysmonTileValue,
                            on: draftBool("sysmon_enabled", fallback: false)
                        ) { SystemMonitorSettingsView() }
                    }
                }
            }
        } actions: {
            EmptyView()
        }
        .fullScreenCover(isPresented: $showingSetupWizard) {
            OnboardingFlowView(
                bluetooth: model.bluetooth,
                entry: .resumeSetup,
                onFinished: { _ in showingSetupWizard = false },
                onCancel: { showingSetupWizard = false }
            ).environmentObject(model)
        }
    }

    private func serviceTile<Dest: View>(
        symbol: String,
        title: String,
        value: String,
        on: Bool,
        @ViewBuilder destination: () -> Dest
    ) -> some View {
        NavigationLink {
            destination()
        } label: {
            HStack(spacing: 11) {
                ZStack {
                    RoundedRectangle(cornerRadius: 12)
                        .fill(SugarTheme.card)
                        .frame(width: 40, height: 40)
                    Image(systemName: symbol)
                        .font(.system(size: 17, weight: .semibold))
                        .foregroundStyle(on ? SugarTheme.accent : SugarTheme.secondary.opacity(0.65))
                }
                VStack(alignment: .leading, spacing: 2) {
                    Text(title)
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(on ? SugarTheme.text : SugarTheme.secondary)
                        .lineLimit(2)
                        .fixedSize(horizontal: false, vertical: true)
                    Text(value)
                        .font(.system(size: 13))
                        .foregroundStyle(SugarTheme.secondary)
                        .lineLimit(1)
                }
                Spacer(minLength: 0)
            }
            .padding(12)
            .frame(maxWidth: .infinity, minHeight: 68, alignment: .leading)
            .background(SugarTheme.surface, in: RoundedRectangle(cornerRadius: 18))
            .contentShape(RoundedRectangle(cornerRadius: 18))
        }
        .buttonStyle(.plain)
    }

    private var setupChecklistCard: some View {
        let wifiDone = model.isWiFiConfigured
        let sourceDone = !model.needsSetup || (wifiDone && !model.needsSetup)
        let stepsRemaining = (wifiDone ? 0 : 1) + (sourceDone ? 0 : 1)

        return VStack(alignment: .leading, spacing: 14) {
            Text(stepsRemaining == 1 ? "One step left" : "Two steps left")
                .font(.system(size: 20, weight: .bold, design: .rounded))
                .foregroundStyle(SugarTheme.text)

            VStack(alignment: .leading, spacing: 10) {
                setupStepRow("Paired with this iPhone", done: true)
                setupStepRow("Connect to Wi-Fi", done: wifiDone)
                setupStepRow("Choose where readings come from", done: sourceDone)
            }

            Button("Finish setup") { showingSetupWizard = true }
                .buttonStyle(SugarButtonStyle(prominent: true))
                .padding(.top, 2)
        }
        .padding(18)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(SugarTheme.accentTint, in: RoundedRectangle(cornerRadius: 22))
    }

    private func setupStepRow(_ title: String, done: Bool) -> some View {
        HStack(spacing: 10) {
            ZStack {
                Circle()
                    .fill(done ? SugarTheme.accent : Color.clear)
                    .frame(width: 24, height: 24)
                    .overlay(Circle().strokeBorder(done ? SugarTheme.accent : SugarTheme.border, lineWidth: 2))
                if done {
                    Image(systemName: "checkmark")
                        .font(.system(size: 11, weight: .bold))
                        .foregroundStyle(.white)
                }
            }
            Text(title)
                .font(.system(size: 16, weight: .medium))
                .foregroundStyle(done ? SugarTheme.text : SugarTheme.secondary)
        }
    }

    private static func trendArrow(_ trend: String?) -> String {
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

private struct ConnectionPopoverContent: View {
    @EnvironmentObject var model: ClockModel
    var body: some View {
        let status = model.connectionStatus
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Image(systemName: ConnectionBadge.symbol(status.level))
                    .foregroundStyle(ConnectionBadge.color(status.level))
                Text(status.title)
                    .font(.system(size: 16, weight: .bold, design: .rounded))
            }
            if let link = status.link {
                Label(link, systemImage: link.hasPrefix("Wi-Fi") ? "wifi" : "dot.radiowaves.left.and.right")
                    .font(.subheadline)
            }
            if !status.detail.isEmpty {
                Text(status.detail).font(.footnote).foregroundStyle(SugarTheme.secondary)
            }
            if model.supportsIdentify, model.canSend {
                Button {
                    Task { await model.identifyClock() }
                } label: {
                    Label("Blink clock to identify", systemImage: "sparkles")
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(SugarTheme.accent)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 8)
                        .background(SugarTheme.accentTint, in: Capsule())
                }
                .buttonStyle(.plain)
            }
            if status.level == .failed || status.level == .idle {
                Button("Retry connection") { Task { await model.retrySelected() } }
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(SugarTheme.accent)
                    .buttonStyle(.plain)
            }
        }
        .padding(18)
        .frame(minWidth: 230, maxWidth: 300, alignment: .leading)
    }
}

// MARK: - 18. Clock Settings

struct ClockDetailsView: View {
    @EnvironmentObject var model: ClockModel
    @Environment(\.dismiss) private var dismiss
    @State private var renaming = false
    @State private var nickname = ""
    @State private var confirmingRemove = false
    @FocusState private var renameFocused: Bool

    private var clockName: String { model.selected?.nickname ?? "SugarClock" }
    private var firmwareVersion: String { model.hello["firmware"] as? String ?? "—" }
    private var brightnessPct: String {
        let raw = Int(model.settingsDraft.text["brightness"] ?? "") ?? (model.settings["brightness"] as? Int ?? 100)
        return "\(max(5, min(100, Int((Double(raw) / 255.0 * 100.0).rounded()))))%"
    }
    private var wifiSSID: String { model.settings["wifi_ssid"] as? String ?? "Not set" }
    private var otaAvailable: Bool {
        let ota = model.status["ota"] as? [String: Any] ?? [:]
        return !(ota["available_version"] as? String ?? "").isEmpty
    }
    private var diagnosticsHealthy: Bool {
        let wifiOK = (model.status["wifi"] as? String)?.uppercased() == "CONNECTED"
        let dataOK = model.status["data_received"] as? Bool ?? true
        return wifiOK && dataOK
    }

    var body: some View {
        AppHeroShell(hero: .compact, tone: .night, showBack: true, settingsDock: true) {
            PixelMatrixPreview(text: "118 >", tone: .on)
                .frame(width: 236)
        } topRight: {
            if model.supportsIdentify, model.canSend {
                Button { Task { await model.identifyClock() } } label: {
                    AppHeroIconButton(symbol: "sparkles", label: "Blink clock")
                }
                .buttonStyle(.plain)
            }
        } content: {
            // Centered clock name with inline pencil rename (matches 18-clock-settings.png)
            if renaming {
                HStack(spacing: 10) {
                    TextField("Clock name", text: $nickname)
                        .font(.system(size: 17, weight: .medium))
                        .focused($renameFocused)
                        .submitLabel(.done)
                        .onSubmit { commitRename() }
                    Button { commitRename() } label: {
                        Image(systemName: "checkmark")
                            .font(.system(size: 13, weight: .bold))
                            .foregroundStyle(.white)
                            .frame(width: 34, height: 34)
                            .background(SugarTheme.accent, in: Circle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Save name")
                }
                .padding(.horizontal, 16)
                .frame(height: 56)
                .background(SugarTheme.card, in: RoundedRectangle(cornerRadius: 16))
                .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(SugarTheme.accent, lineWidth: 2))
            } else {
                VStack(spacing: 4) {
                    HStack(spacing: 8) {
                        Text(clockName)
                            .font(.system(size: 28, weight: .heavy, design: .rounded))
                        Button {
                            nickname = clockName
                            renaming = true
                            renameFocused = true
                        } label: {
                            Image(systemName: "pencil")
                                .font(.system(size: 14, weight: .semibold))
                                .foregroundStyle(SugarTheme.secondary)
                                .frame(width: 32, height: 32)
                                .background(SugarTheme.surface, in: Circle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("Rename clock")
                    }
                    Text("Firmware \(firmwareVersion)")
                        .font(.system(size: 15))
                        .foregroundStyle(SugarTheme.secondary)
                }
                .frame(maxWidth: .infinity)
            }

            AppGroup {
                NavigationLink { DisplaySettingsView() } label: {
                    AppListRow(symbol: "sun.max.fill", title: "Display", value: brightnessPct, showChevron: true)
                }.buttonStyle(.plain)
                SugarDivider(inset: 60)
                NavigationLink { WiFiView() } label: {
                    AppListRow(symbol: "wifi", title: "Wi-Fi", value: wifiSSID, showChevron: true)
                }.buttonStyle(.plain)
            }

            AppGroup {
                NavigationLink { FirmwareView() } label: {
                    AppListRow(
                        symbol: "arrow.down.circle.fill",
                        title: "Updates",
                        value: otaAvailable ? "Available" : "Up to date",
                        valueColor: SugarTheme.accent,
                        showChevron: true
                    )
                }.buttonStyle(.plain)
                SugarDivider(inset: 60)
                NavigationLink { DiagnosticsView() } label: {
                    AppListRow(
                        symbol: "heart.text.clipboard.fill",
                        title: "Check connection",
                        value: diagnosticsHealthy ? "All good" : "Check",
                        valueColor: diagnosticsHealthy ? SugarTheme.accent : Color(red: 0.788, green: 0.463, blue: 0.106),
                        showChevron: true
                    )
                }.buttonStyle(.plain)
                SugarDivider(inset: 60)
                NavigationLink { TroubleshootingView() } label: {
                    AppListRow(symbol: "questionmark.circle.fill", title: "Help", showChevron: true)
                }.buttonStyle(.plain)
            }

            AppGroup {
                NavigationLink { AllSettingsView() } label: {
                    AppListRow(symbol: "slider.horizontal.3", title: "All settings", showChevron: true)
                }.buttonStyle(.plain)
            }

            if let current = model.selected {
                AppGroup {
                    Button(role: .destructive) { confirmingRemove = true } label: {
                        AppListRow(symbol: "trash.fill", title: "Remove this clock", showChevron: false, destructive: true)
                    }
                    .buttonStyle(.plain)
                    .disabled(!model.canChooseAnotherClock)
                }
                .confirmationDialog("Remove \(current.nickname)?", isPresented: $confirmingRemove, titleVisibility: .visible) {
                    Button("Remove from this iPhone", role: .destructive) {
                        model.remove(current)
                        dismiss()
                    }
                    Button("Cancel", role: .cancel) {}
                } message: {
                    Text("Your clock’s Wi-Fi and blood sugar settings stay on the clock. You can add it again anytime.")
                }
            }
        } actions: {
            EmptyView()
        }
    }

    private func commitRename() {
        let trimmed = nickname.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty {
            model.renameSelected(trimmed)
        }
        renaming = false
        renameFocused = false
    }
}

// MARK: - Routing Bridge for ConfigurationView & SettingEditor

struct ConfigurationView: View {
    let category: SettingsCategory
    @ViewBuilder
    var body: some View {
        switch category.id {
        case "glucose":    BloodSugarView()
        case "time":       TimeSettingsView()
        case "companions": PixelPetsView()
        case "weather":    WeatherSettingsView()
        case "pomodoro":   PomodoroSettingsView()
        case "stopwatch":  StopwatchSettingsView()
        case "countdown":  CountdownSettingsView()
        case "system":     SystemMonitorSettingsView()
        case "display":    DisplaySettingsView()
        default:
            SettingsPage(
                title: category.title,
                subtitle: category.subtitle,
                sections: category.sections,
                headerToggleKey: category.enableKey
            )
            .navigationTitle(category.title)
        }
    }
}

struct SettingEditor: View {
    let field: [String: Any]
    var body: some View {
        SettingsPage(
            title: label(field["key"] as? String ?? "Setting"),
            subtitle: "",
            sections: [("Preference", [field["key"] as? String ?? ""])],
            overrideFields: [field]
        )
        .navigationTitle(label(field["key"] as? String ?? "Setting"))
    }
}

// MARK: - 19. All Settings (Searchable, Grouped, Live Current Values)

struct AllSettingsView: View {
    @EnvironmentObject var model: ClockModel
    @State private var query = ""

    private var allFields: [[String: Any]] {
        SettingsCategory.preferredFields(model.fields).filter {
            let key = $0["key"] as? String ?? ""
            return !key.hasPrefix("night_") && !key.hasPrefix("notify_")
        }
    }

    private var groupedSections: [(String, [[String: Any]])] {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let filtered = allFields.filter { field in
            guard let key = field["key"] as? String else { return false }
            return q.isEmpty || label(key).lowercased().contains(q) || key.lowercased().contains(q)
        }
        func pick(_ keys: [String]) -> [[String: Any]] {
            keys.compactMap { k in filtered.first(where: { $0["key"] as? String == k }) }
        }
        let readingKeys = ["glucose_enabled", "data_source", "dexcom_username", "dexcom_password", "dexcom_us", "server_url", "auth_token", "libre_email", "libre_password", "poll_interval", "stale_timeout_min", "use_mmol", "show_delta"]
        let alarmKeys = ["alert_enabled", "alert_mode", "alert_low", "alert_high", "alert_snooze_min", "alarm_style", "alarm_hz"]
        let displayKeys = ["brightness", "auto_brightness", "auto_cycle_enabled", "auto_cycle_sec", "default_mode", "ambient_enabled", "ambient_character", "ambient_creature", "ambient_seasonal"]
        let timeKeys = ["time_display_enabled", "timezone", "use_24h", "date_on_time_screen", "date_format"]
        let claimed = Set(readingKeys + alarmKeys + displayKeys + timeKeys)
        let other = filtered.filter { !claimed.contains($0["key"] as? String ?? "") }

        return [
            ("Readings", pick(readingKeys)),
            ("Alarms", pick(alarmKeys)),
            ("Display", pick(displayKeys)),
            ("Time", pick(timeKeys)),
            ("More", other),
        ].filter { !$0.1.isEmpty }
    }

    private func currentValueText(for field: [String: Any]) -> (String, Bool) {
        let key = field["key"] as? String ?? ""
        let type = field["type"] as? String ?? ""
        if type == "secret" {
            let saved = model.settings[key + "_configured"] as? Bool == true
            return (saved ? "Saved" : "Not set", !saved)
        }
        if type == "bool" {
            let on = model.settingsDraft.booleans[key] ?? (model.settings[key] as? Bool ?? false)
            return (on ? "On" : "Off", false)
        }
        if key == "data_source" {
            let v = Int(model.settingsDraft.text[key] ?? "") ?? (model.settings[key] as? Int ?? 0)
            return ([1: "Dexcom", 3: "Libre", 2: "Demo", 0: "Nightscout"][v] ?? "\(v)", false)
        }
        if key == "brightness" {
            let v = Int(model.settingsDraft.text[key] ?? "") ?? (model.settings[key] as? Int ?? 40)
            return ("\(max(1, min(100, Int((Double(v) / 255.0 * 100.0).rounded()))))%", false)
        }
        if key == "ambient_character" || key == "ambient_creature" {
            let v = Int(model.settingsDraft.text[key] ?? "") ?? (model.settings[key] as? Int ?? 0)
            return (PixelPetArtwork(rawValue: v)?.name ?? "\(v)", false)
        }
        if SettingsDraft.threshold(key) {
            let raw = model.settingsDraft.text[key] ?? String(describing: model.settings[key] ?? "")
            let unit = model.settingsDraft.mmol(key) ? "mmol/L" : "mg/dL"
            return (raw.isEmpty ? "Not set" : "\(raw) \(unit)", raw.isEmpty)
        }
        let txt = model.settingsDraft.text[key] ?? (model.settings[key].map { String(describing: $0) } ?? "")
        return (txt.isEmpty ? "Not set" : txt, txt.isEmpty)
    }

    var body: some View {
        AppHeroShell(hero: .none, showBack: true, settingsDock: true) {
            EmptyView()
        } topRight: {
            EmptyView()
        } content: {
            Text("All settings")
                .font(.system(size: 28, weight: .heavy, design: .rounded))
                .accessibilityAddTraits(.isHeader)

            HStack(spacing: 10) {
                Image(systemName: "magnifyingglass")
                    .font(.system(size: 16, weight: .medium))
                    .foregroundStyle(SugarTheme.secondary)
                TextField("Search settings", text: $query)
                    .font(.system(size: 16))
                    .autocorrectionDisabled()
                if !query.isEmpty {
                    Button { query = "" } label: {
                        Image(systemName: "xmark.circle.fill")
                            .foregroundStyle(SugarTheme.secondary)
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(.horizontal, 14)
            .frame(height: 48)
            .background(SugarTheme.surface, in: RoundedRectangle(cornerRadius: 14))

            if groupedSections.isEmpty {
                Text("No settings match “\(query)”.")
                    .font(.subheadline)
                    .foregroundStyle(SugarTheme.secondary)
                    .frame(maxWidth: .infinity)
                    .padding(.top, 12)
            } else {
                ForEach(groupedSections, id: \.0) { title, sectionFields in
                    AppGroup(title: title) {
                        ForEach(sectionFields.indices, id: \.self) { idx in
                            let field = sectionFields[idx]
                            let key = field["key"] as? String ?? ""
                            let (val, muted) = currentValueText(for: field)
                            NavigationLink { SettingEditor(field: field) } label: {
                                AppListRow(
                                    title: label(key),
                                    value: val,
                                    valueColor: muted ? SugarTheme.secondary.opacity(0.6) : SugarTheme.secondary,
                                    showChevron: true
                                )
                            }
                            .buttonStyle(.plain)
                            if idx < sectionFields.count - 1 {
                                SugarDivider(inset: 16)
                            }
                        }
                    }
                }
            }
        } actions: {
            EmptyView()
        }
    }
}

// MARK: - 15. Wi-Fi, 16. Work Wi-Fi & 17. Nearby Networks Sheet

struct WiFiView: View {
    @EnvironmentObject var model: ClockModel
    @State private var ssid = ""
    @State private var password = ""
    @State private var identity = ""
    @State private var anonymous = ""
    @State private var security = 0
    @State private var eap = 0
    @State private var secretAction = 0
    @State private var validateCA = false
    @State private var original: [String: Any] = [:]
    @State private var showingNetworks = false
    @State private var showingPasswordSheet = false
    @State private var showingManualSheet = false
    @State private var testing = false

    private var currentSSID: String { model.settings["wifi_ssid"] as? String ?? "" }
    private var wifiConnected: Bool { (model.status["wifi"] as? String)?.uppercased() == "CONNECTED" }
    private var pwSaved: Bool {
        model.settings[(security == 1 ? "wifi_eap_password" : "wifi_password") + "_configured"] as? Bool == true
    }

    private var signalSummary: String {
        guard wifiConnected else { return "Saved network" }
        if let rssi = model.status["wifi_rssi"] as? Int {
            if rssi >= -60 { return "Connected · strong signal" }
            if rssi >= -75 { return "Connected · good signal" }
            return "Connected · weak signal"
        }
        return "Connected"
    }

    var body: some View {
        AppHeroShell(hero: .compact, tone: .green, showBack: true) {
            AppHeroBadge(symbol: "wifi", color: SugarTheme.accent)
        } topRight: {
            EmptyView()
        } content: {
            Text("Wi-Fi")
                .font(.system(size: 28, weight: .heavy, design: .rounded))

            AppSegmentedControl(
                options: [(0, "Home"), (1, "Work or school")],
                selection: $security
            )

            if security == 0 {
                // 15. Home Wi-Fi
                AppGroup {
                    AppListRow(
                        symbol: "wifi",
                        title: ssid.isEmpty ? "No network saved" : ssid,
                        subtitle: ssid.isEmpty ? "Tap Change network below" : signalSummary,
                        subtitleColor: wifiConnected && ssid == currentSSID ? SugarTheme.accent : SugarTheme.secondary
                    )
                    SugarDivider(inset: 60)
                    Button { showingPasswordSheet = true } label: {
                        AppListRow(
                            symbol: "lock.fill",
                            title: "Password",
                            value: !password.isEmpty ? "Ready to join" : (pwSaved && ssid == currentSSID ? "Saved" : (secretAction == 2 ? "Open" : "Enter")),
                            showChevron: true
                        )
                    }
                    .buttonStyle(.plain)
                }

                if ssid != currentSSID || !password.isEmpty || secretAction == 2 {
                    Button {
                        join()
                    } label: {
                        HStack(spacing: 8) {
                            if testing { ProgressView().tint(.white) }
                            Text(testing ? "Testing…" : "Test and save")
                        }
                    }
                    .buttonStyle(SugarButtonStyle(prominent: true))
                    .disabled(!model.canSend || ssid.isEmpty || testing)
                }

                Text("SugarClock joins 2.4 GHz networks.")
                    .font(.system(size: 14))
                    .foregroundStyle(SugarTheme.secondary)
                    .frame(maxWidth: .infinity)
            } else {
                // 16. Work or school Wi-Fi (WPA2 Enterprise)
                AppGroup {
                    Button { showingNetworks = true } label: {
                        AppListRow(
                            symbol: "wifi",
                            title: ssid.isEmpty ? "Choose network" : ssid,
                            subtitle: "Needs your work or school login",
                            showChevron: true
                        )
                    }
                    .buttonStyle(.plain)
                }

                VStack(alignment: .leading, spacing: 8) {
                    SugarSectionHeader(title: "Sign-in method")
                    AppChipPicker(options: [(0, "PEAP"), (1, "TTLS")], selection: $eap)
                }

                VStack(spacing: 10) {
                    HStack(spacing: 10) {
                        Text("Username")
                            .font(.system(size: 15))
                            .foregroundStyle(SugarTheme.secondary)
                        TextField("name@school.edu", text: $identity)
                            .multilineTextAlignment(.trailing)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .font(.system(size: 16.5))
                    }
                    .padding(.horizontal, 16)
                    .frame(height: 56)
                    .background(SugarTheme.surface, in: RoundedRectangle(cornerRadius: 16))

                    AppGroup {
                        Button { showingPasswordSheet = true } label: {
                            AppListRow(
                                symbol: "lock.fill",
                                title: "Password",
                                value: !password.isEmpty ? "Entered" : (pwSaved ? "Saved" : "Enter"),
                                showChevron: true
                            )
                        }
                        .buttonStyle(.plain)
                        SugarDivider(inset: 60)
                        AppListRow(symbol: "checkmark.shield.fill", title: "Check server certificate") {
                            Toggle("", isOn: $validateCA)
                                .labelsHidden()
                                .tint(SugarTheme.accent)
                        }
                    }
                }
            }

            OperationFeedback()
        } actions: {
            if security == 0 {
                Button("Change network") { showingNetworks = true }
                    .buttonStyle(SugarButtonStyle(prominent: false))
            } else {
                Button {
                    join()
                } label: {
                    HStack(spacing: 8) {
                        if testing { ProgressView().tint(.white) }
                        Text(testing ? "Testing…" : "Test and save")
                    }
                }
                .buttonStyle(SugarButtonStyle(prominent: true))
                .disabled(!model.canSend || ssid.isEmpty || testing)
            }
        }
        .onAppear {
            original = model.settings
            ssid = original["wifi_ssid"] as? String ?? ""
            security = original["wifi_security"] as? Int ?? 0
            eap = original["wifi_eap_method"] as? Int ?? 0
            identity = original["wifi_identity"] as? String ?? ""
            anonymous = original["wifi_anon_identity"] as? String ?? ""
            validateCA = original["wifi_validate_ca"] as? Bool ?? false
        }
        .sheet(isPresented: $showingNetworks) {
            NearbyNetworksSheet(
                currentSSID: ssid,
                onSelect: { network in
                    selectNetwork(network)
                    showingNetworks = false
                    if !network.open && network.ssid != currentSSID {
                        showingPasswordSheet = true
                    }
                },
                onManual: {
                    showingNetworks = false
                    showingManualSheet = true
                }
            )
            .environmentObject(model)
        }
        .sheet(isPresented: $showingPasswordSheet) {
            SecretPasswordSheet(
                title: ssid.isEmpty ? "Wi-Fi password" : "\(ssid) password",
                isSaved: pwSaved && ssid == currentSSID && password.isEmpty,
                placeholder: "Wi-Fi password",
                onSave: { newPw in
                    password = newPw
                    secretAction = 1
                    if security == 0 && !ssid.isEmpty && model.canSend {
                        join()
                    }
                },
                onRemove: security == 0 ? {
                    password = ""
                    secretAction = 2
                } : nil
            )
        }
        .sheet(isPresented: $showingManualSheet) {
            ManualWiFiSheet { name, pw in
                ssid = name
                password = pw
                secretAction = pw.isEmpty ? 2 : 1
                showingManualSheet = false
                if model.canSend { join() }
            }
        }
        .onDisappear { password = "" }
    }

    private func selectNetwork(_ network: NearbyNetwork) {
        let changed = ssid != network.ssid || security != (network.enterprise ? 1 : 0)
        ssid = network.ssid
        security = network.enterprise ? 1 : 0
        if changed || network.open {
            password = ""
            let originalSecurity = original["wifi_security"] as? Int ?? 0
            secretAction = network.open ? 2 : (ssid == original["wifi_ssid"] as? String && security == originalSecurity ? 0 : 1)
        }
    }

    private func join() {
        var patch: [String: Any] = ["wifi_ssid": ssid, "wifi_security": security]
        if security == 1 {
            patch["wifi_eap_method"] = eap
            patch["wifi_identity"] = identity
            patch["wifi_anon_identity"] = anonymous
            patch["wifi_validate_ca"] = validateCA
        }
        let action: SecretChange = secretAction == 2 ? .clear : (!password.isEmpty || secretAction == 1 ? .replace(password) : .unchanged)
        action.apply(to: &patch, key: security == 1 ? "wifi_eap_password" : "wifi_password")
        testing = true
        Task {
            await model.command("wifi.trial", fields: ["patch": patch])
            password = ""
            secretAction = 0
            testing = false
        }
    }
}

/// 17. Nearby networks sheet — matches `17-nearby-networks.png`.
struct NearbyNetworksSheet: View {
    @EnvironmentObject var model: ClockModel
    @Environment(\.dismiss) private var dismiss
    let currentSSID: String
    let onSelect: (NearbyNetwork) -> Void
    var onManual: (() -> Void)? = nil

    @State private var results: [NearbyNetwork] = []
    @State private var searched = false
    @State private var message = ""
    @State private var searchID = 0

    var body: some View {
        ScrollView(showsIndicators: false) {
            VStack(spacing: 16) {
                Text("Nearby networks")
                    .font(.system(size: 24, weight: .heavy, design: .rounded))
                    .padding(.top, 16)

                if model.scanningWiFi && results.isEmpty {
                    HStack(spacing: 10) {
                        SugarSpinner()
                        Text("Searching for 2.4 GHz networks…")
                            .font(.subheadline.weight(.medium))
                            .foregroundStyle(SugarTheme.secondary)
                    }
                    .padding(18)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(SugarTheme.surface, in: RoundedRectangle(cornerRadius: 18))
                } else {
                    VStack(spacing: 10) {
                        ForEach(results) { network in
                            SugarOptionCard(
                                title: network.ssid,
                                subtitle: network.open ? "Open network" : (network.enterprise ? "Work or school" : nil),
                                selected: network.ssid == currentSSID,
                                trailingLock: !network.open
                            ) {
                                onSelect(network)
                            } leading: {
                                Image(systemName: "wifi")
                                    .font(.system(size: 17, weight: .semibold))
                                    .foregroundStyle(SugarTheme.text)
                            }
                        }
                    }

                    if !message.isEmpty {
                        Text(message).font(.footnote).foregroundStyle(SugarTheme.secondary)
                    } else if searched, results.isEmpty {
                        Text("No 2.4 GHz networks found nearby.")
                            .font(.subheadline).foregroundStyle(SugarTheme.secondary)
                    }
                }

                Button { searchID += 1 } label: {
                    HStack(spacing: 6) {
                        Image(systemName: "arrow.clockwise").font(.system(size: 14, weight: .bold))
                        Text("Search again")
                    }
                    .font(.system(size: 15, weight: .semibold))
                    .foregroundStyle(SugarTheme.accent)
                }
                .buttonStyle(.plain)
                .disabled(!model.canSend || model.scanningWiFi)

                if let onManual {
                    Button("Other network…", action: onManual)
                        .buttonStyle(SugarTertiaryButtonStyle())
                }
            }
            .padding(.horizontal, 24)
            .padding(.bottom, 24)
        }
        .background(SugarTheme.background.ignoresSafeArea())
        .presentationDetents([.medium, .large])
        .presentationDragIndicator(.visible)
        .presentationCornerRadius(30)
        .task(id: searchID) { await search() }
    }

    private func search() async {
        searched = false; message = ""
        guard model.canSend else { return }
        let cached = await model.loadCachedWiFiNetworks()
        if !cached.isEmpty { results = NearbyNetwork.sorted(cached) }
        if await model.scanWiFi() {
            let merged = ClockModel.mergeWiFiNetworks(fresh: model.networks, cached: cached)
            results = NearbyNetwork.sorted(merged)
            searched = true
        } else if !Task.isCancelled {
            message = model.wifiScanMessage
        }
    }
}

private struct ManualWiFiSheet: View {
    @Environment(\.dismiss) private var dismiss
    let onJoin: (String, String) -> Void
    @State private var ssid = ""
    @State private var password = ""

    var body: some View {
        ScrollView(showsIndicators: false) {
            VStack(spacing: 16) {
                VStack(spacing: 6) {
                    Text("Join another network")
                        .font(.system(size: 24, weight: .heavy, design: .rounded))
                    Text("Type its name and password.")
                        .font(.subheadline).foregroundStyle(SugarTheme.secondary)
                }
                .padding(.top, 14)

                TextField("Network name", text: $ssid)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .fieldSurface(elevated: false)
                PasswordField(placeholder: "Password (leave blank if open)", text: $password, elevated: false)

                Button("Join network") {
                    onJoin(ssid.trimmingCharacters(in: .whitespacesAndNewlines), password)
                }
                .buttonStyle(SugarButtonStyle(prominent: true))
                .disabled(ssid.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
            .padding(.horizontal, 24)
            .padding(.bottom, 24)
        }
        .scrollDismissesKeyboard(.interactively)
        .background(SugarTheme.background.ignoresSafeArea())
        .presentationDetents([.medium, .large])
        .presentationDragIndicator(.visible)
        .presentationCornerRadius(28)
    }
}

// MARK: - 21. Updates (Firmware)

struct FirmwareView: View {
    @EnvironmentObject var model: ClockModel
    @State private var checking = false

    private var ota: [String: Any] { model.status["ota"] as? [String: Any] ?? [:] }
    private var currentVersion: String {
        (ota["current_version"] as? String).flatMap { $0.isEmpty ? nil : $0 }
            ?? (model.hello["firmware"] as? String ?? "0.3.6")
    }
    private var availableVersion: String? {
        guard let v = ota["available_version"] as? String, !v.isEmpty, v != currentVersion else { return nil }
        return v
    }
    private var autoUpdate: Bool {
        model.settingsDraft.booleans["auto_update_enabled"] ?? (model.settings["auto_update_enabled"] as? Bool ?? true)
    }
    private var updateHour: Int {
        Int(model.settingsDraft.text["auto_update_hour"] ?? "") ?? (model.settings["auto_update_hour"] as? Int ?? 3)
    }

    private func formatHour(_ h: Int) -> String {
        let h12 = h % 12 == 0 ? 12 : h % 12
        return "\(h12) \(h < 12 ? "AM" : "PM")"
    }

    var body: some View {
        AppHeroShell(hero: .compact, tone: .night, showBack: true, settingsDock: true) {
            PixelMatrixPreview(text: currentVersion, tone: .on)
                .frame(width: 244)
        } topRight: {
            EmptyView()
        } content: {
            VStack(spacing: 6) {
                Text(availableVersion == nil ? "You’re up to date" : "Update available")
                    .font(.system(size: 28, weight: .heavy, design: .rounded))
                    .multilineTextAlignment(.center)
                Text(availableVersion == nil ? "Version \(currentVersion)" : "Version \(availableVersion!) ready to install")
                    .font(.system(size: 16))
                    .foregroundStyle(SugarTheme.secondary)
            }
            .frame(maxWidth: .infinity)

            if let progress = ota["progress"] as? Int, progress > 0 {
                ProgressView(value: Double(progress), total: 100)
                    .tint(SugarTheme.accent)
            }
            if let reason = ota["deferral"] as? String, !reason.isEmpty {
                Text(reason).font(.footnote).foregroundStyle(.orange).frame(maxWidth: .infinity)
            }
            if let error = ota["error"] as? String, !error.isEmpty {
                Text(error).font(.footnote).foregroundStyle(.red).frame(maxWidth: .infinity)
            }

            if model.fields.isEmpty || model.fields.contains(where: { $0["key"] as? String == "auto_update_enabled" }) {
                AppGroup {
                    AppListRow(symbol: "arrow.down.circle.fill", title: "Update automatically") {
                        Toggle("", isOn: Binding(
                            get: { autoUpdate },
                            set: { var d = model.settingsDraft; d.setBool($0, key: "auto_update_enabled"); model.setDraft(d) }
                        ))
                        .labelsHidden()
                        .tint(SugarTheme.accent)
                        .disabled(!model.canEditSettingsDraft)
                    }

                    if autoUpdate, model.fields.isEmpty || model.fields.contains(where: { $0["key"] as? String == "auto_update_hour" }) {
                        SugarDivider(inset: 60)
                        AppListRow(symbol: "clock.fill", title: "Install at") {
                            AppStepper(
                                valueText: formatHour(updateHour),
                                canDecrease: updateHour > 0 && model.canEditSettingsDraft,
                                canIncrease: updateHour < 23 && model.canEditSettingsDraft,
                                onDecrease: {
                                    var d = model.settingsDraft
                                    d.setText(String(max(0, updateHour - 1)), key: "auto_update_hour")
                                    model.setDraft(d)
                                },
                                onIncrease: {
                                    var d = model.settingsDraft
                                    d.setText(String(min(23, updateHour + 1)), key: "auto_update_hour")
                                    model.setDraft(d)
                                }
                            )
                        }
                    }
                }
            }

            HStack(spacing: 8) {
                Image(systemName: "checkmark.shield.fill")
                    .foregroundStyle(SugarTheme.accent)
                Text("Updates are signed and checked by the clock.")
                    .font(.system(size: 14))
                    .foregroundStyle(SugarTheme.secondary)
            }
            .frame(maxWidth: .infinity)

            OperationFeedback()
        } actions: {
            if availableVersion != nil {
                Button("Install update") {
                    Task { await model.command("ota.install") }
                }
                .buttonStyle(SugarButtonStyle(prominent: true))
                .disabled(!model.canSend)
            } else {
                Button {
                    checking = true
                    Task {
                        await model.command("ota.check")
                        checking = false
                    }
                } label: {
                    HStack(spacing: 8) {
                        if checking { ProgressView().tint(SugarTheme.accent) }
                        else { Image(systemName: "arrow.clockwise").font(.system(size: 15, weight: .bold)) }
                        Text(checking ? "Checking…" : "Check now")
                    }
                }
                .buttonStyle(SugarButtonStyle(prominent: false))
                .disabled(!model.canSend || checking)
            }
        }
    }
}

// MARK: - 22. Check Connection & 23. Problem Found (Diagnostics)

struct DiagnosticsView: View {
    @EnvironmentObject var model: ClockModel
    @State private var showTech = false
    @State private var checking = false

    private var ssid: String { model.settings["wifi_ssid"] as? String ?? "Wi-Fi" }
    private var wifiOK: Bool { (model.status["wifi"] as? String)?.uppercased() == "CONNECTED" }
    private var dnsOK: Bool { (model.status["internet_dns"] as? Int) == 1 }
    private var providerOK: Bool { (model.status["provider_reachable"] as? Int) == 1 || (model.status["data_received"] as? Bool == true) }
    private var dataOK: Bool { model.status["data_received"] as? Bool == true }
    private var hasProblem: Bool { !wifiOK || !dnsOK || !providerOK || !dataOK }

    private var sourceName: String {
        let src = model.settings["data_source"] as? Int ?? 1
        return [1: "Dexcom", 3: "FreeStyle Libre", 2: "Demo", 0: "Nightscout"][src] ?? "Provider"
    }

    private var readingAgeText: String {
        if let age = model.status["data_age_ms"] as? Double, age >= 0, age < 4_000_000_000 {
            let mins = max(1, Int((age / 60000.0).rounded()))
            return "\(mins) min ago"
        }
        return dataOK ? "Just now" : "No reading yet"
    }

    private var problemHeadline: (title: String, subtitle: String) {
        if !wifiOK { return ("Wi-Fi isn’t connected", "Your clock can’t reach \(ssid).") }
        if !dnsOK { return ("No internet connection", "Your clock is on Wi-Fi, but can’t reach the internet.") }
        return ("Readings stopped", "\(sourceName) isn’t returning a reading.")
    }

    var body: some View {
        AppHeroShell(
            hero: .compact,
            tone: hasProblem ? .night : .green,
            showBack: true
        ) {
            AppHeroBadge(
                symbol: hasProblem ? "exclamationmark.circle" : "checkmark",
                color: hasProblem ? Color(red: 0.816, green: 0.271, blue: 0.231) : SugarTheme.accent
            )
        } topRight: {
            EmptyView()
        } content: {
            VStack(spacing: 6) {
                Text(hasProblem ? problemHeadline.title : "Everything’s working")
                    .font(.system(size: 28, weight: .heavy, design: .rounded))
                    .multilineTextAlignment(.center)
                Text(hasProblem ? problemHeadline.subtitle : (model.lastStatusRefresh != nil ? "Checked \(model.lastStatusRefresh!.formatted(.relative(presentation: .named)))" : "Checked just now"))
                    .font(.system(size: 16))
                    .foregroundStyle(SugarTheme.secondary)
                    .multilineTextAlignment(.center)
            }
            .frame(maxWidth: .infinity)

            AppGroup {
                checkRow(
                    title: wifiOK ? "Clock is on \(ssid)" : "Wi-Fi disconnected",
                    subtitle: wifiOK ? "Connected" : "Check your Wi-Fi settings",
                    ok: wifiOK
                )
                SugarDivider(inset: 16)
                checkRow(
                    title: "Reaching the internet",
                    subtitle: dnsOK ? nil : "DNS check failed",
                    ok: dnsOK
                )
                SugarDivider(inset: 16)
                checkRow(
                    title: providerOK ? "\(sourceName) is responding" : "\(sourceName) login or server issue",
                    subtitle: nil,
                    ok: providerOK
                )
                SugarDivider(inset: 16)
                checkRow(
                    title: "Newest reading",
                    subtitle: readingAgeText,
                    ok: dataOK
                )
            }

            if !hasProblem {
                Button {
                    withAnimation(.easeInOut(duration: 0.2)) { showTech.toggle() }
                } label: {
                    HStack(spacing: 6) {
                        Text(showTech ? "Hide technical details" : "Technical details")
                        Image(systemName: "chevron.down")
                            .font(.system(size: 13, weight: .bold))
                            .rotationEffect(.degrees(showTech ? 180 : 0))
                    }
                    .font(.system(size: 15, weight: .semibold))
                    .foregroundStyle(SugarTheme.accent)
                    .frame(maxWidth: .infinity)
                }
                .buttonStyle(.plain)

                if showTech {
                    AppGroup {
                        AppListRow(title: "Wi-Fi / DHCP", value: model.status["wifi"] as? String ?? "Unknown")
                        SugarDivider(inset: 16)
                        AppListRow(title: "Internet DNS", value: dnsOK ? "Available" : "Failed")
                        SugarDivider(inset: 16)
                        AppListRow(title: "Provider HTTP", value: String(describing: model.status["provider_http"] ?? "—"))
                        SugarDivider(inset: 16)
                        AppListRow(title: "Settings saved on clock", value: model.status["configuration_saved"] as? Bool == true ? "Yes" : "Unconfirmed")
                        SugarDivider(inset: 16)
                        AppListRow(title: "Link", value: model.connectionStatus.link ?? "Disconnected")
                    }
                    .transition(.opacity.combined(with: .move(edge: .top)))
                }
            }

            OperationFeedback()
        } actions: {
            VStack(spacing: 4) {
                if hasProblem {
                    if !wifiOK {
                        NavigationLink("Check Wi-Fi settings") { WiFiView() }
                            .buttonStyle(SugarButtonStyle(prominent: true))
                    } else {
                        NavigationLink("Sign in to \(sourceName) again") { BloodSugarView() }
                            .buttonStyle(SugarButtonStyle(prominent: true))
                    }
                    Button(checking ? "Checking…" : "Run the check again") { runCheck() }
                        .buttonStyle(SugarTertiaryButtonStyle())
                        .disabled(!model.canSend || checking)
                } else {
                    Button(checking ? "Checking…" : "Run the check again") { runCheck() }
                        .buttonStyle(SugarButtonStyle(prominent: false))
                        .disabled(!model.canSend || checking)
                    NavigationLink("Something’s not right?") { TroubleshootingView() }
                        .font(.system(size: 15, weight: .medium))
                        .foregroundStyle(SugarTheme.secondary)
                        .frame(maxWidth: .infinity)
                        .frame(height: 42)
                }
            }
        }
    }

    private func runCheck() {
        checking = true
        Task {
            await model.perform { try await model.refresh() }
            checking = false
        }
    }

    private func checkRow(title: String, subtitle: String?, ok: Bool) -> some View {
        AppListRow(title: title, subtitle: subtitle) {
            Image(systemName: ok ? "checkmark" : "exclamationmark.circle")
                .font(.system(size: 17, weight: .bold))
                .foregroundStyle(ok ? SugarTheme.accent : Color(red: 0.816, green: 0.271, blue: 0.231))
        }
    }
}

// MARK: - Generic SettingsPage & DraftField (for SettingEditor from All Settings)

func label(_ key: String) -> String {
    [
        "weather_enabled": "Enabled",
        "weather_city": "Location",
        "weather_api_key": "OpenWeather API key",
        "weather_use_f": "Use Fahrenheit",
        "weather_poll_min": "Refresh interval (minutes)",
        "timer_enabled": "Enabled",
        "timer_work_min": "Focus (minutes)",
        "timer_break_min": "Short break (minutes)",
        "timer_long_break_min": "Long break (minutes)",
        "timer_sessions": "Sessions before a long break",
        "timer_buzzer": "Sound",
        "stopwatch_enabled": "Enabled",
        "countdown_enabled": "Enabled",
        "countdown_name": "Event name",
        "countdown_target": "Event date and time",
        "sysmon_enabled": "Enabled",
        "sysmon_label": "Label",
        "sysmon_display_mode": "Display style",
        "sysmon_warn_pct": "Warning (%)",
        "sysmon_crit_pct": "Critical (%)",
        "glucose_enabled": "Blood sugar readings",
        "timezone": "Time zone",
        "use_24h": "24-hour time",
        "date_on_time_screen": "Show date",
        "date_format": "Date format",
        "ambient_enabled": "Enabled",
        "ambient_seasonal": "Holiday outfits",
        "alert_enabled": "Enabled",
        "alert_mode": "Alarm for",
        "alarm_style": "Alarm sound",
        "alarm_hz": "Alarm pitch",
        "time_display_enabled": "Enabled",
        "auto_cycle_enabled": "Rotate between screens",
        "auto_cycle_sec": "Seconds per screen",
        "alert_low": "Low below",
        "alert_high": "High above",
        "alert_snooze_min": "Snooze (minutes)",
        "use_mmol": "Use mmol/L",
        "data_source": "Source",
        "auto_update_hour": "Install time",
        "auto_update_enabled": "Update automatically",
        "dexcom_us": "Dexcom US server",
        "libre_email": "LibreLinkUp email",
        "libre_password": "LibreLinkUp password",
        "server_url": "Nightscout address",
        "auth_token": "Nightscout token",
        "ambient_creature": "Pixel Pet",
        "ambient_character": "Pixel Pet",
        "default_mode": "Default view",
        "wifi_security": "Wi-Fi security",
        "poll_interval": "Check every (seconds)",
        "stale_timeout_min": "Stale timeout (minutes)",
        "show_delta": "Show change (delta)",
        "auto_brightness": "Auto brightness",
        "thresh_urgent_low": "Urgent low",
        "thresh_low": "Low",
        "thresh_high": "High",
        "thresh_urgent_high": "Urgent high"
    ][key] ?? key.replacingOccurrences(of: "_", with: " ").capitalized
}

struct SettingsPage: View {
    @EnvironmentObject var model: ClockModel
    let title: String
    let subtitle: String
    let sections: [(String, [String])]
    var overrideFields: [[String: Any]]? = nil
    var headerToggleKey: String? = nil

    private var draftBinding: Binding<SettingsDraft> {
        Binding(get: { model.settingsDraft }, set: { model.setDraft($0) })
    }
    var fields: [[String: Any]] {
        let keys = Set(sections.flatMap { $0.1 })
        return SettingsCategory.preferredFields(overrideFields ?? model.fields)
            .filter { keys.contains($0["key"] as? String ?? "") }
    }

    var body: some View {
        AppHeroShell(hero: .none, showBack: true, settingsDock: true) {
            EmptyView()
        } topRight: {
            EmptyView()
        } content: {
            PageHeading(title: title, subtitle: subtitle)
            OperationFeedback(showsSettingsFeedback: true)

            ForEach(sections, id: \.0) { section in
                let available = section.1.compactMap { key in fields.first(where: { $0["key"] as? String == key }) }
                if !available.isEmpty {
                    SugarCard(spacing: 14) {
                        ForEach(available.indices, id: \.self) { index in
                            DraftField(field: available[index], draft: draftBinding, settings: model.settings)
                                .disabled(!model.canEditSettingsDraft)
                            if index < available.count - 1 { SugarDivider() }
                        }
                    }
                }
            }
        } actions: {
            EmptyView()
        }
    }
}

struct DraftField: View {
    let field: [String: Any]
    @Binding var draft: SettingsDraft
    let settings: [String: Any]
    var key: String { field["key"] as? String ?? "" }
    var type: String { field["type"] as? String ?? "" }
    var text: Binding<String> { Binding(get: { draft.text[key] ?? "" }, set: { draft.setText($0, key: key) }) }

    var choices: [Int: String]? {
        switch key {
        case "data_source": return [1: "Dexcom Share", 3: "FreeStyle Libre", 0: "Nightscout", 2: "Demo mode"]
        case "alert_mode": return [0: "Low & High", 1: "Low only", 2: "High only"]
        case "alarm_style": return [0: "Steady beeps", 1: "Chirps", 2: "Warble", 3: "Siren", 4: "Mix"]
        case "alarm_hz": return [2000: "2000 Hz", 2500: "2500 Hz", 2800: "2800 Hz (default)", 3000: "3000 Hz"]
        case "default_mode": return [0: "Blood Sugar", 1: "Time", 2: "Weather", 3: "Pixel Pet"]
        case "sysmon_display_mode": return [0: "Number", 1: "Bar"]
        case "auto_update_hour": return ClockUpdateTime.choices
        case "date_format": return [0: "11/29", 1: "Nov 29", 2: "29/11"]
        default: return nil
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if type == "bool" {
                Toggle(label(key), isOn: Binding(get: { draft.booleans[key] ?? false }, set: { draft.setBool($0, key: key) }))
                    .font(.system(size: 16, weight: .medium))
                    .tint(SugarTheme.accent)
            } else if type == "secret" {
                let configured = settings[key + "_configured"] as? Bool == true
                let action = draft.secrets[key] ?? 0
                if configured, action == 0 {
                    HStack(spacing: 10) {
                        Text("••••••••••••").font(.body.monospaced())
                        Spacer(minLength: 4)
                        Text("Saved").font(.caption2.weight(.semibold)).foregroundStyle(SugarTheme.accent)
                            .padding(.horizontal, 8).padding(.vertical, 3).background(SugarTheme.accentTint, in: Capsule())
                        Button("Change") { draft.setSecretAction(1, key: key) }
                            .font(.caption.weight(.semibold)).foregroundStyle(SugarTheme.accent).buttonStyle(.plain)
                        Button("Remove", role: .destructive) { draft.setSecretAction(2, key: key) }
                            .font(.caption.weight(.medium)).foregroundStyle(SugarTheme.secondary).buttonStyle(.plain)
                    }.fieldSurface(elevated: true)
                } else if action == 2 {
                    HStack {
                        Text("Will be removed on update").font(.subheadline.weight(.medium)).foregroundStyle(.red)
                        Spacer()
                        Button("Undo") { draft.setSecretAction(0, key: key) }
                            .font(.caption.weight(.semibold)).foregroundStyle(SugarTheme.accent).buttonStyle(.plain)
                    }.padding(12).background(SugarTheme.dangerTint, in: RoundedRectangle(cornerRadius: 14))
                } else {
                    let binding = Binding<String>(
                        get: { draft.text[key] ?? "" },
                        set: { val in
                            var edited = draft
                            edited.setSecretAction(val.isEmpty && !configured ? 0 : 1, key: key)
                            edited.setText(val, key: key)
                            draft = edited
                        }
                    )
                    PasswordField(placeholder: "New \(label(key).lowercased())", text: binding, elevated: true)
                }
            } else if key == "timezone" {
                TimeZoneField(value: text)
            } else if let choices {
                Picker(label(key), selection: text) {
                    ForEach(choices.keys.sorted(), id: \.self) { v in Text(choices[v] ?? "").tag(String(v)) }
                }
                .labelsHidden().pickerStyle(.menu).frame(maxWidth: .infinity, alignment: .leading).fieldSurface(elevated: true)
            } else {
                TextField(label(key), text: text)
                    .keyboardType(type == "int" ? .decimalPad : .default)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .fieldSurface(elevated: true)
                if key == "brightness" {
                    Slider(
                        value: Binding(get: { Double(draft.text[key] ?? "") ?? 40 }, set: { draft.setText(String(Int($0)), key: key) }),
                        in: Double(field["min"] as? Int ?? 1)...Double(field["max"] as? Int ?? 255),
                        step: 1
                    ).tint(SugarTheme.accent)
                }
            }
        }
    }
}

struct TimeZoneField: View {
    @Binding var value: String
    private var selected: ClockTimeZone? { ClockTimeZone.matching(value) }
    var body: some View {
        Menu {
            ForEach(ClockTimeZone.choices) { zone in
                Button {
                    value = zone.posix
                } label: {
                    if zone.posix == value {
                        Label(zone.name, systemImage: "checkmark")
                    } else {
                        Text(zone.name)
                    }
                }
            }
        } label: {
            HStack {
                Text(selected?.name ?? "Custom time zone")
                    .font(.system(size: 16, weight: .medium))
                    .foregroundStyle(SugarTheme.text)
                Spacer()
                Image(systemName: "chevron.up.chevron.down")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(SugarTheme.secondary)
            }
            .fieldSurface(elevated: true)
        }
        .accessibilityLabel("Time zone")
    }
}
