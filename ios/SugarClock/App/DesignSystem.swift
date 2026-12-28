import SwiftUI

// Unified v2 minimalist design system across onboarding and the entire SugarClock app.
enum SugarTheme {
    static func adaptive(_ light: UInt32, _ dark: UInt32) -> Color {
        Color(uiColor: UIColor { traits in
            let hex = traits.userInterfaceStyle == .dark ? dark : light
            return UIColor(
                red: CGFloat((hex >> 16) & 255) / 255,
                green: CGFloat((hex >> 8) & 255) / 255,
                blue: CGFloat(hex & 255) / 255,
                alpha: 1
            )
        })
    }

    // Core canvas & surface palette (generated from protocol/companion/design_tokens.json)
    static let background = adaptive(CompanionSpec.DesignTokens.background.light, CompanionSpec.DesignTokens.background.dark)
    static let surface = adaptive(CompanionSpec.DesignTokens.surface.light, CompanionSpec.DesignTokens.surface.dark)
    static let card = adaptive(CompanionSpec.DesignTokens.card.light, CompanionSpec.DesignTokens.card.dark)
    static let input = adaptive(CompanionSpec.DesignTokens.input.light, CompanionSpec.DesignTokens.input.dark)
    static let border = adaptive(CompanionSpec.DesignTokens.border.light, CompanionSpec.DesignTokens.border.dark)
    static let accent = adaptive(CompanionSpec.DesignTokens.accent.light, CompanionSpec.DesignTokens.accent.dark)
    static let accentTint = adaptive(CompanionSpec.DesignTokens.accentTint.light, CompanionSpec.DesignTokens.accentTint.dark)
    static let text = adaptive(CompanionSpec.DesignTokens.text.light, CompanionSpec.DesignTokens.text.dark)
    static let secondary = adaptive(CompanionSpec.DesignTokens.secondary.light, CompanionSpec.DesignTokens.secondary.dark)
    static let buttonText = adaptive(CompanionSpec.DesignTokens.buttonText.light, CompanionSpec.DesignTokens.buttonText.dark)

    // Hero & hardware accent colors
    static func fixed(_ hex: UInt32) -> Color {
        Color(red: Double((hex >> 16) & 255) / 255, green: Double((hex >> 8) & 255) / 255, blue: Double(hex & 255) / 255)
    }
    static let heroGreen = fixed(CompanionSpec.DesignTokens.heroGreen)
    static let heroGreenSoft = fixed(CompanionSpec.DesignTokens.heroGreenSoft)
    static let heroNight = fixed(CompanionSpec.DesignTokens.heroNight)
    static let heroNightSoft = fixed(CompanionSpec.DesignTokens.heroNightSoft)
    static let ledBody = fixed(CompanionSpec.DesignTokens.ledBody)
    static let ledMint = fixed(CompanionSpec.DesignTokens.ledMint)
    static let dangerTint = adaptive(CompanionSpec.DesignTokens.dangerTint.light, CompanionSpec.DesignTokens.dangerTint.dark)
    static let warningTint = adaptive(CompanionSpec.DesignTokens.warningTint.light, CompanionSpec.DesignTokens.warningTint.dark)
}

/// Shared curved bottom arc matching the v2 onboarding hero headers.
struct SugarHeroCurve: Shape {
    var dip: CGFloat = 26
    func path(in rect: CGRect) -> Path {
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

struct BrandIcon: View {
    let name: String
    var size: CGFloat = 48
    private var artwork: Image {
        #if DEBUG
        if ProcessInfo.processInfo.environment["SUGARCLOCK_SCREENSHOT"] != nil,
           let path = Bundle.main.path(forResource: name, ofType: "png"),
           let image = UIImage(contentsOfFile: path) {
            return Image(uiImage: image)
        }
        #endif
        return Image(name)
    }
    var body: some View {
        artwork.resizable().scaledToFit().frame(width: size, height: size).accessibilityHidden(true)
    }
}

struct SugarScreen<Content: View>: View {
    var settingsDock = false
    @ViewBuilder let content: Content
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) { content }
                .frame(maxWidth: 760)
                .padding(.horizontal, 20)
                .padding(.top, 14)
                .padding(.bottom, 36)
                .frame(maxWidth: .infinity)
        }
        #if DEBUG
        .defaultScrollAnchor(ProcessInfo.processInfo.environment["SUGARCLOCK_SCREENSHOT"]?.hasPrefix("alerts") == true ? .bottom : nil)
        #endif
        .background(SugarTheme.background.ignoresSafeArea())
        .foregroundStyle(SugarTheme.text)
        .tint(SugarTheme.accent)
        .navigationBarTitleDisplayMode(.inline)
        .toolbarBackground(SugarTheme.background, for: .navigationBar)
        .scrollDismissesKeyboard(.interactively)
        .modifier(ClockSettingsDock(enabled: settingsDock))
    }
}

/// Clean minimalist section kicker placed gently above grouped cards.
struct SugarSectionHeader: View {
    let title: String
    var body: some View {
        Text(title)
            .font(.system(size: 13, weight: .semibold))
            .foregroundStyle(SugarTheme.secondary)
            .textCase(nil)
            .padding(.leading, 6)
            .accessibilityAddTraits(.isHeader)
    }
}

/// Minimalist v2 page heading with bold rounded display typography.
struct PageHeading: View {
    let title: String
    let subtitle: String
    var icon: String = "ConfigurationIcon"
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title)
                .font(.system(size: 26, weight: .heavy, design: .rounded))
                .foregroundStyle(SugarTheme.text)
                .accessibilityAddTraits(.isHeader)
            if !subtitle.isEmpty {
                Text(subtitle)
                    .font(.system(size: 15))
                    .foregroundStyle(SugarTheme.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.top, 2)
        .padding(.bottom, 2)
    }
}

/// Soft mint-tinted borderless grouped container (`#F2F6F3` light / `#1A211D` dark).
struct SugarCard<Content: View>: View {
    var title: String? = nil
    var spacing: CGFloat = 14
    var padding: CGFloat = 16
    @ViewBuilder let content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let title {
                SugarSectionHeader(title: title)
            }
            VStack(alignment: .leading, spacing: spacing) {
                content
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(padding)
            .background(SugarTheme.surface, in: RoundedRectangle(cornerRadius: 20))
        }
    }
}

/// Crisp hairline divider tinted to the v2 sage palette.
struct SugarDivider: View {
    var inset: CGFloat = 0
    var body: some View {
        Rectangle()
            .fill(SugarTheme.border.opacity(0.75))
            .frame(height: 1)
            .padding(.leading, inset)
    }
}

/// Full-width pill CTA button matching the v2 onboarding buttons.
struct SugarButtonStyle: ButtonStyle {
    var prominent = true
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 16, weight: .semibold))
            .frame(maxWidth: .infinity)
            .frame(minHeight: 52)
            .padding(.horizontal, 18)
            .foregroundStyle(prominent ? SugarTheme.buttonText : SugarTheme.accent)
            .background(prominent ? SugarTheme.accent : SugarTheme.accentTint, in: Capsule())
            .scaleEffect(configuration.isPressed ? 0.98 : 1.0)
            .opacity(enabled ? (configuration.isPressed ? 0.85 : 1.0) : 0.42)
            .animation(.easeOut(duration: 0.12), value: configuration.isPressed)
    }
}

/// Quiet tertiary button for secondary links (`Other network`, `Help`, `Clear`).
struct SugarTertiaryButtonStyle: ButtonStyle {
    var destructive = false
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 15, weight: .medium))
            .frame(maxWidth: .infinity)
            .frame(minHeight: 42)
            .foregroundStyle(destructive ? Color.red : SugarTheme.secondary)
            .opacity(enabled ? (configuration.isPressed ? 0.65 : 1.0) : 0.4)
    }
}

/// Soft borderless input surface (`#F2F6F3`, cornerRadius 16, 52pt height).
/// When placed inside a `#F2F6F3` card, `elevated: true` uses crisp white (`SugarTheme.card`) so fields stand out cleanly.
struct FieldSurface: ViewModifier {
    var elevated: Bool = true
    func body(content: Content) -> some View {
        content
            .font(.system(size: 16))
            .padding(.horizontal, 14)
            .padding(.vertical, 12)
            .frame(minHeight: 50)
            .background(elevated ? SugarTheme.card : SugarTheme.input, in: RoundedRectangle(cornerRadius: 14))
            .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(SugarTheme.border.opacity(elevated ? 0.6 : 0), lineWidth: 1))
    }
}
extension View {
    func fieldSurface(elevated: Bool = true) -> some View { modifier(FieldSurface(elevated: elevated)) }
}

/// Reusable password/secret field with a native SF Symbol show/hide icon (never an emoji)
/// and non-blank masked representation (`••••••••••••`) whenever a password is already saved on the clock.
struct PasswordField: View {
    let placeholder: String
    @Binding var text: String
    var isSavedOnClock: Bool = false
    var elevated: Bool = false
    var onClearSaved: (() -> Void)? = nil
    @State private var revealed = false
    @State private var editingSaved = false
    @FocusState private var focused: Bool
    private var showingSavedMask: Bool { isSavedOnClock && !editingSaved && text.isEmpty }

    var body: some View {
        HStack(spacing: 10) {
            if showingSavedMask {
                Text("••••••••••••")
                    .font(.body.monospaced())
                    .foregroundStyle(SugarTheme.text)
                    .lineLimit(1)
                    .accessibilityLabel("Password saved")
                Spacer(minLength: 4)
                Text("Saved")
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(SugarTheme.accent)
                    .padding(.horizontal, 8).padding(.vertical, 3)
                    .background(SugarTheme.accentTint, in: Capsule())
                Button("Change") {
                    editingSaved = true
                    focused = true
                }
                .font(.caption.weight(.semibold))
                .foregroundStyle(SugarTheme.accent)
                .buttonStyle(.plain)
                if let onClearSaved {
                    Button("Clear", role: .destructive) {
                        onClearSaved()
                    }
                    .font(.caption.weight(.medium))
                    .foregroundStyle(SugarTheme.secondary)
                    .buttonStyle(.plain)
                }
            } else {
                Group {
                    if revealed {
                        TextField(placeholder, text: $text)
                    } else {
                        SecureField(placeholder, text: $text)
                    }
                }
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .focused($focused)
                Button {
                    revealed.toggle()
                } label: {
                    Image(systemName: revealed ? "eye.slash" : "eye")
                        .font(.subheadline.weight(.medium))
                        .foregroundStyle(SugarTheme.secondary)
                        .frame(width: 28, height: 28)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(revealed ? "Hide password" : "Show password")
            }
        }
        .fieldSurface(elevated: elevated)
        .overlay(
            RoundedRectangle(cornerRadius: 14)
                .strokeBorder(focused ? SugarTheme.accent : Color.clear, lineWidth: 1.5)
        )
        .contentShape(Rectangle())
        .onTapGesture {
            if showingSavedMask {
                editingSaved = true
                focused = true
            }
        }
        .onChange(of: focused) { _, isFocused in
            if !isFocused, text.isEmpty, isSavedOnClock {
                editingSaved = false
                revealed = false
            }
        }
    }
}

/// Reusable v2 radio-selectable option card with 40x40 white icon tile and circular checkmark.
struct SugarOptionCard<Leading: View>: View {
    let title: String
    var subtitle: String? = nil
    var badge: String? = nil
    let selected: Bool
    var trailingLock: Bool = false
    let action: () -> Void
    @ViewBuilder let leading: Leading

    var body: some View {
        Button(action: action) {
            HStack(spacing: 13) {
                ZStack {
                    RoundedRectangle(cornerRadius: 12)
                        .fill(SugarTheme.card)
                        .frame(width: 40, height: 40)
                    leading
                }

                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 7) {
                        Text(title)
                            .font(.system(size: 16, weight: .semibold))
                            .foregroundStyle(SugarTheme.text)
                        if let badge {
                            Text(badge)
                                .font(.system(size: 11, weight: .semibold))
                                .foregroundStyle(SugarTheme.accent)
                                .padding(.horizontal, 7).padding(.vertical, 2)
                                .background(selected ? SugarTheme.card : SugarTheme.accentTint, in: Capsule())
                        }
                    }
                    if let subtitle, !subtitle.isEmpty {
                        Text(subtitle)
                            .font(.system(size: 13))
                            .foregroundStyle(selected ? SugarTheme.accent : SugarTheme.secondary)
                    }
                }

                Spacer(minLength: 4)

                if trailingLock {
                    Image(systemName: "lock")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(SugarTheme.secondary)
                }

                ZStack {
                    Circle()
                        .fill(selected ? SugarTheme.accent : SugarTheme.card)
                        .frame(width: 24, height: 24)
                        .overlay(Circle().strokeBorder(selected ? SugarTheme.accent : SugarTheme.border, lineWidth: 2))
                    if selected {
                        Image(systemName: "checkmark")
                            .font(.system(size: 11, weight: .bold))
                            .foregroundStyle(SugarTheme.buttonText)
                    }
                }
            }
            .padding(.leading, 10)
            .padding(.trailing, 14)
            .padding(.vertical, 10)
            .frame(minHeight: 60)
            .background(selected ? SugarTheme.accentTint : SugarTheme.surface, in: RoundedRectangle(cornerRadius: 18))
            .overlay(RoundedRectangle(cornerRadius: 18).strokeBorder(selected ? SugarTheme.accent : Color.clear, lineWidth: 2))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

struct StatusPill: View {
    let text: String
    var active = true
    var tone: Color? = nil
    private var tint: Color { tone ?? (active ? SugarTheme.accent : SugarTheme.secondary) }
    var body: some View {
        HStack(spacing: 6) {
            Circle().frame(width: 6, height: 6)
            Text(text).font(.caption.weight(.semibold))
        }
        .foregroundStyle(tint)
        .padding(.horizontal, 10).padding(.vertical, 6)
        .background(tint.opacity(0.13), in: Capsule())
        .fixedSize(horizontal: false, vertical: true)
    }
}

struct DetailRow: View {
    let title: String
    let value: String
    var valueColor: Color? = nil
    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(alignment: .firstTextBaseline) {
                Text(title).foregroundStyle(SugarTheme.text)
                Spacer(minLength: 16)
                Text(value).fontWeight(.medium).foregroundStyle(valueColor ?? SugarTheme.secondary)
            }
            VStack(alignment: .leading, spacing: 4) {
                Text(title).foregroundStyle(SugarTheme.text)
                Text(value).fontWeight(.medium).foregroundStyle(valueColor ?? SugarTheme.secondary)
            }
        }
        .font(.subheadline)
        .accessibilityElement(children: .combine)
    }
}

/// Clean navigation row with 40x40 crisp white icon tile, concise copy, optional status, and quiet chevron.
struct DestinationRow: View {
    let title: String
    let subtitle: String
    let symbol: String
    var loading = false
    /// Shown as the connection badge's icon, left of the subtitle.
    var status: ConnectionStatus.Level? = nil
    var trailingValue: String? = nil
    var accentIcon: Bool = true
    var body: some View {
        HStack(spacing: 13) {
            ZStack {
                RoundedRectangle(cornerRadius: 12)
                    .fill(SugarTheme.card)
                    .frame(width: 40, height: 40)
                Image(systemName: symbol)
                    .font(.system(size: 17, weight: .semibold))
                    .foregroundStyle(accentIcon ? SugarTheme.accent : SugarTheme.text)
            }
            .accessibilityHidden(true)

            VStack(alignment: .leading, spacing: 3) {
                Text(title)
                    .font(.system(size: 16, weight: .semibold))
                    .foregroundStyle(SugarTheme.text)
                if !subtitle.isEmpty {
                    HStack(spacing: 6) {
                        if loading {
                            SugarSpinner().scaleEffect(0.75)
                        } else if let status {
                            Image(systemName: ConnectionBadge.symbol(status))
                                .font(.caption2)
                                .foregroundStyle(ConnectionBadge.color(status))
                                .symbolEffect(.pulse, isActive: status == .connecting)
                                .accessibilityHidden(true)
                        }
                        Text(subtitle)
                            .font(.system(size: 13))
                            .foregroundStyle(SugarTheme.secondary)
                            .lineLimit(1)
                    }
                }
            }
            Spacer(minLength: 8)
            if let trailingValue, !trailingValue.isEmpty {
                Text(trailingValue)
                    .font(.system(size: 14, weight: .medium))
                    .foregroundStyle(SugarTheme.secondary)
                    .lineLimit(1)
            }
            Image(systemName: "chevron.right")
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(SugarTheme.secondary.opacity(0.65))
                .accessibilityHidden(true)
        }
        .frame(minHeight: 46)
        .contentShape(Rectangle())
    }
}

struct SugarSpinner: View {
    var body: some View {
        ProgressView().progressViewStyle(.circular).tint(SugarTheme.accent)
    }
}

struct OperationFeedback: View {
    @EnvironmentObject var model: ClockModel
    var showsSettingsFeedback = false
    @ScaledMetric(relativeTo: .subheadline) private var statusIconSize: CGFloat = 18
    var body: some View {
        if showsSettingsFeedback {
            PendingSettingsFeedback(includesConnection: true)
        } else {
            let showConnection = (model.selected != nil || model.reconnecting) && (!model.sessionReady || model.syncingSettings || model.updatingClock)
            let showBusy = model.busy && !model.reconnecting && !model.checkingConnection && !model.scanningWiFi && model.settingsUpdatePhase == .idle && model.operationTitle != "Saving…"
            let showMessage = !model.message.isEmpty
            if showConnection || showBusy || showMessage {
                VStack(alignment: .leading, spacing: 8) {
                    if showConnection {
                        HStack(spacing: 8) {
                            Group {
                                if model.syncingSettings || (model.updatingClock && !model.sessionReady) || model.reconnecting {
                                    SugarSpinner().scaleEffect(0.8)
                                } else {
                                    Image(systemName: model.sessionReady ? "checkmark.circle.fill" : "exclamationmark.circle.fill")
                                        .foregroundStyle(model.sessionReady ? SugarTheme.accent : .orange)
                                }
                            }
                            .frame(width: statusIconSize, height: statusIconSize).accessibilityHidden(true)
                            Text(model.connectionSummary)
                                .font(.footnote.weight(.medium))
                                .foregroundStyle(SugarTheme.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                            Spacer()
                            if !model.sessionReady, !model.reconnecting, !model.updatingClock {
                                Button("Retry") { Task { await model.retrySelected() } }
                                    .font(.footnote.weight(.semibold))
                                    .foregroundStyle(SugarTheme.accent)
                            }
                        }
                    }
                    if showBusy {
                        HStack(spacing: 8) {
                            SugarSpinner().scaleEffect(0.8)
                                .frame(width: statusIconSize, height: statusIconSize).accessibilityHidden(true)
                            Text(model.operationTitle)
                                .font(.footnote.weight(.medium))
                                .foregroundStyle(SugarTheme.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    if showMessage {
                        Text(model.message)
                            .font(.footnote)
                            .foregroundStyle(SugarTheme.secondary)
                            .accessibilityLabel("Operation result: \(model.message)")
                    }
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(SugarTheme.surface, in: RoundedRectangle(cornerRadius: 14))
            }
        }
    }
}
