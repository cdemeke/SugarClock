import SwiftUI

/// The inset reserves space for the final field and follows the keyboard.
/// Each settings screen owns its sheet; navigation never sends or drops edits.
struct ClockSettingsDock: ViewModifier {
    @EnvironmentObject var model: ClockModel
    let enabled: Bool
    @State private var reviewing = false
    private var needsAttention: Bool {
        if !model.draftStorageMessage.isEmpty { return true }
        guard let id = model.selected?.id, let receipt = model.saveReceipts[id] else { return false }
        switch receipt.phase { case .unconfirmed, .failed: return true; default: return false }
    }
    func body(content: Content) -> some View {
        content.safeAreaInset(edge: .bottom, spacing: 0) {
            if enabled, model.selected != nil,
               model.pendingChangeCount > 0 || model.settingsUpdatePhase != .idle || needsAttention {
                PendingSettingsBar(review: { reviewing = true })
                    .frame(maxWidth: 720)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 10)
            }
        }
        #if DEBUG
        .onAppear {
            if enabled, ScreenshotPreview.requestedScreen == "pending-sheet" { reviewing = true }
        }
        #endif
        .sheet(isPresented: $reviewing) {
            PendingSettingsReview()
                .presentationDetents([.medium, .large])
                .presentationDragIndicator(.visible)
                .presentationCornerRadius(30)
        }
    }
}

/// Sleek dark floating change bar matching `.changebar` in `app-redesign-v2`.
struct PendingSettingsBar: View {
    @EnvironmentObject var model: ClockModel
    @Environment(\.dynamicTypeSize) private var typeSize
    let review: () -> Void

    private var labelText: String {
        switch model.settingsUpdatePhase {
        case .waiting: return "Connecting to clock…"
        case .sending: return "Sending to clock…"
        case .idle:
            let n = model.pendingChangeCount
            if n == 0 { return "Update needs attention" }
            return n == 1 ? "1 change waiting" : "\(n) changes waiting"
        }
    }

    private var sendTitle: String {
        switch model.settingsUpdatePhase {
        case .waiting, .sending: return "Sending"
        case .idle: return model.pendingChangeCount > 0 ? "Send" : "Review"
        }
    }

    private var sendButton: some View {
        Button {
            if model.pendingChangeCount == 0 { review() }
            else { Task { await model.updateSettings() } }
        } label: {
            HStack(spacing: 6) {
                if model.settingsUpdatePhase != .idle {
                    ProgressView().tint(Color(red: 0.059, green: 0.102, blue: 0.078)).scaleEffect(0.8)
                }
                Text(sendTitle)
                    .font(.system(size: 16, weight: .bold))
                    .foregroundStyle(Color(red: 0.059, green: 0.102, blue: 0.078))
            }
            .frame(maxWidth: .infinity)
            .frame(minHeight: 46)
            .padding(.horizontal, 12)
            .background(SugarTheme.ledMint, in: RoundedRectangle(cornerRadius: 14))
        }
        .buttonStyle(.plain)
        .disabled(model.settingsUpdatePhase != .idle || (model.pendingChangeCount > 0 && !model.canRequestSettingsUpdate))
        .opacity((model.settingsUpdatePhase != .idle || (model.pendingChangeCount > 0 && !model.canRequestSettingsUpdate)) ? 0.55 : 1)
        .accessibilityLabel(sendTitle)
        .accessibilityValue(labelText)
        .accessibilityIdentifier("pending-update-button")
    }

    private var reviewButton: some View {
        Button {
            if model.settingsUpdatePhase == .waiting { model.cancelSettingsUpdate() }
            else { review() }
        } label: {
            Text(model.settingsUpdatePhase == .waiting ? "Cancel" : "Review")
                .font(.system(size: 15, weight: .semibold))
                .foregroundStyle(.white.opacity(0.9))
                .frame(maxWidth: .infinity)
                .frame(minHeight: 46)
                .padding(.horizontal, 12)
                .background(Color.white.opacity(0.14), in: RoundedRectangle(cornerRadius: 14))
        }
        .buttonStyle(.plain)
        .accessibilityLabel(model.settingsUpdatePhase == .waiting ? "Cancel update, keep changes" : "Review pending changes")
        .accessibilityIdentifier("pending-review-button")
    }

    var body: some View {
        VStack(spacing: 10) {
            Text(labelText)
                .font(.system(size: 14, weight: .semibold))
                .foregroundStyle(.white.opacity(0.92))
                .frame(maxWidth: .infinity, alignment: .center)
                .lineLimit(2)
                .multilineTextAlignment(.center)

            if model.pendingChangeCount == 0 && model.settingsUpdatePhase == .idle {
                sendButton
            } else if typeSize.isAccessibilitySize {
                VStack(spacing: 8) {
                    sendButton
                    reviewButton
                }
            } else {
                HStack(spacing: 10) {
                    reviewButton
                    sendButton
                }
            }
        }
        .padding(.horizontal, 14)
        .padding(.top, 12)
        .padding(.bottom, 14)
        .background(Color(red: 0.059, green: 0.102, blue: 0.078), in: RoundedRectangle(cornerRadius: 22))
        .shadow(color: .black.opacity(0.24), radius: 18, x: 0, y: 8)
    }
}

struct PendingSettingsFeedback: View {
    @EnvironmentObject var model: ClockModel
    @State private var showingDetails = false
    @State private var feedbackDate = Date()
    var includesConnection = false
    private var receipt: SavePhase? { model.selected.flatMap { model.saveReceipts[$0.id]?.phase } }
    var body: some View {
        let feedback = SettingsFeedback.resolve(
            phase: receipt,
            now: feedbackDate,
            storage: model.draftStorageMessage,
            update: model.settingsUpdatePhase == .idle ? model.settingsUpdateMessage : "",
            message: includesConnection ? model.message : "",
            updating: model.settingsUpdatePhase != .idle,
            loaded: model.hasLoadedSettings,
            ready: model.sessionReady,
            syncing: model.syncingSettings,
            includesConnection: includesConnection
        )
        Group {
            if let feedback {
                Button { showingDetails = true } label: {
                    HStack(spacing: 9) {
                        Image(systemName: feedback.attention ? "exclamationmark.circle.fill" : "checkmark.circle.fill")
                            .font(.system(size: 15, weight: .semibold))
                            .foregroundStyle(feedback.attention ? Color.orange : SugarTheme.accent)
                        Text(feedback.title)
                            .font(.system(size: 13.5, weight: .semibold))
                            .foregroundStyle(SugarTheme.text)
                            .lineLimit(1)
                            .truncationMode(.tail)
                        Spacer(minLength: 4)
                        Image(systemName: "info.circle")
                            .font(.system(size: 13))
                            .foregroundStyle(SugarTheme.secondary)
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 10)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(feedback.attention ? SugarTheme.warningTint : SugarTheme.accentTint, in: RoundedRectangle(cornerRadius: 14))
                }
                .buttonStyle(.plain)
                .accessibilityLabel(feedback.title)
                .accessibilityHint("Show details")
                .alert(feedback.title, isPresented: $showingDetails) {
                    if includesConnection, !model.sessionReady, !model.reconnecting, !model.updatingClock {
                        Button("Retry connection") { Task { await model.retrySelected() } }
                    }
                    Button("OK", role: .cancel) {}
                } message: {
                    Text(feedback.detail)
                }
            }
        }
        .task(id: receipt) {
            feedbackDate = Date()
            guard case .saved(let date) = receipt else { return }
            let remaining = date.addingTimeInterval(SettingsFeedback.successDuration).timeIntervalSinceNow
            guard remaining > 0 else { return }
            do { try await Task.sleep(for: .seconds(remaining)) } catch { return }
            feedbackDate = Date()
        }
    }
}

/// Changes waiting sheet matching `04-changes-waiting.png`.
struct PendingSettingsReview: View {
    @EnvironmentObject var model: ClockModel
    @Environment(\.dismiss) private var dismiss
    private var keys: [String] { model.settingsDraft.changed.sorted() }

    private var headlineText: String {
        let n = keys.count
        if n == 0 { return "No changes waiting" }
        return n == 1 ? "1 change waiting" : "\(n) changes waiting"
    }

    var body: some View {
        VStack(spacing: 0) {
            ScrollView(showsIndicators: false) {
                VStack(spacing: 18) {
                    VStack(spacing: 6) {
                        Text(headlineText)
                            .font(.system(size: 24, weight: .heavy, design: .rounded))
                            .multilineTextAlignment(.center)
                        Text("Send them when you’re near the clock.")
                            .font(.system(size: 16))
                            .foregroundStyle(SugarTheme.secondary)
                            .multilineTextAlignment(.center)
                    }
                    .padding(.top, 16)

                    PendingSettingsFeedback()

                    if !keys.isEmpty {
                        AppGroup {
                            ForEach(Array(keys.enumerated()), id: \.element) { idx, key in
                                HStack(spacing: 12) {
                                    VStack(alignment: .leading, spacing: 3) {
                                        Text(friendlyName(key))
                                            .font(.system(size: 16.5, weight: .regular))
                                            .foregroundStyle(SugarTheme.text)
                                        HStack(spacing: 6) {
                                            Text(clockValue(key))
                                                .foregroundStyle(SugarTheme.secondary)
                                            Image(systemName: "chevron.right")
                                                .font(.system(size: 11, weight: .bold))
                                                .foregroundStyle(SugarTheme.secondary.opacity(0.65))
                                            Text(draftValue(key))
                                                .fontWeight(.semibold)
                                                .foregroundStyle(SugarTheme.text)
                                        }
                                        .font(.system(size: 15).monospacedDigit())
                                    }
                                    Spacer(minLength: 8)
                                    Button(role: .destructive) {
                                        model.discardSettingChange(key)
                                    } label: {
                                        Image(systemName: "xmark")
                                            .font(.system(size: 12, weight: .bold))
                                            .foregroundStyle(SugarTheme.secondary)
                                            .frame(width: 32, height: 32)
                                            .background(SugarTheme.card, in: Circle())
                                    }
                                    .buttonStyle(.plain)
                                    .disabled(!model.canEditSettingsDraft || model.settingsUpdatePhase != .idle)
                                    .accessibilityLabel("Remove \(label(key)) change")
                                }
                                .padding(.horizontal, 16)
                                .padding(.vertical, 12)

                                if idx < keys.count - 1 {
                                    SugarDivider(inset: 16)
                                }
                            }
                        }
                    }
                }
                .padding(.horizontal, 24)
                .padding(.bottom, 16)
            }

            VStack(spacing: 4) {
                switch model.settingsUpdatePhase {
                case .waiting:
                    Button {
                        model.cancelSettingsUpdate()
                    } label: {
                        HStack(spacing: 8) {
                            ProgressView().tint(.white)
                            Text("Connecting…")
                        }
                    }
                    .buttonStyle(SugarButtonStyle(prominent: true))
                    Button("Cancel") { model.cancelSettingsUpdate() }
                        .buttonStyle(SugarTertiaryButtonStyle())
                case .sending:
                    Button {} label: {
                        HStack(spacing: 8) {
                            ProgressView().tint(.white)
                            Text("Sending")
                        }
                    }
                    .buttonStyle(SugarButtonStyle(prominent: true))
                    .disabled(true)
                case .idle:
                    if model.pendingChangeCount > 0 {
                        Button("Send to clock") {
                            Task {
                                await model.updateSettings()
                                if model.pendingChangeCount == 0 { dismiss() }
                            }
                        }
                        .buttonStyle(SugarButtonStyle(prominent: true))
                        .disabled(!model.canRequestSettingsUpdate)
                    }
                    Button("Keep for later") { dismiss() }
                        .buttonStyle(SugarTertiaryButtonStyle())
                }
            }
            .padding(.horizontal, 24)
            .padding(.top, 8)
            .padding(.bottom, 18)
            .background(SugarTheme.background)
        }
        .background(SugarTheme.background.ignoresSafeArea())
    }

    private func friendlyName(_ key: String) -> String {
        switch key {
        case "ambient_character", "ambient_creature": return "Pixel Pet"
        case "use_24h": return "Clock style"
        default: return label(key)
        }
    }
    private func secret(_ key: String) -> Bool {
        model.settingsDraft.secrets[key] != nil || model.fields.first { $0["key"] as? String == key }?["type"] as? String == "secret"
    }
    private func display(_ value: Any, key: String) -> String {
        if ["ambient_creature", "ambient_character"].contains(key),
           let id = Int(String(describing: value)),
           let pet = PixelPetArtwork(rawValue: id) { return pet.name }
        if key == "brightness", let raw = Int(String(describing: value)) {
            return "\(max(1, min(100, Int((Double(raw) / 255.0 * 100.0).rounded()))))%"
        }
        if key == "data_source", let id = Int(String(describing: value)) {
            return [0: "Nightscout", 1: "Dexcom", 2: "Demo", 3: "FreeStyle Libre"][id] ?? String(describing: value)
        }
        if key == "alert_mode", let id = Int(String(describing: value)) {
            return [0: "Low & High", 1: "Low only", 2: "High only"][id] ?? String(describing: value)
        }
        if SettingsDraft.threshold(key), let n = Int(String(describing: value)) {
            return model.settingsDraft.mmol(key) ? String(format: "%.1f mmol/L", Double(n) / 18) : "\(n) mg/dL"
        }
        return String(describing: value)
    }
    private func clockValue(_ key: String) -> String {
        if secret(key) { return model.settings[key + "_configured"] as? Bool == true ? "Saved" : "Not set" }
        guard let value = model.settings[key] else { return "—" }
        if key == "use_24h" { return (value as? Bool == true) ? "24-hour" : "12-hour" }
        if model.fields.first(where: { $0["key"] as? String == key })?["type"] as? String == "bool" {
            return value as? Bool == true ? "On" : "Off"
        }
        return display(value, key: key)
    }
    private func draftValue(_ key: String) -> String {
        if secret(key) { return model.settingsDraft.secrets[key] == 2 ? "Remove" : "Replace" }
        if key == "use_24h", let value = model.settingsDraft.booleans[key] { return value ? "24-hour" : "12-hour" }
        if let value = model.settingsDraft.booleans[key] { return value ? "On" : "Off" }
        let value = model.settingsDraft.text[key] ?? ""
        if SettingsDraft.threshold(key) { return value + (model.settingsDraft.mmol(key) ? " mmol/L" : " mg/dL") }
        return display(value, key: key)
    }
}
