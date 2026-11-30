import SwiftUI

/// A glanceable connection indicator beside the clock's name. Tap for the
/// link in use, the current step or failure reason, and Retry when stopped.
struct ConnectionBadge: View {
    enum Style {
        case compact
        case heroPill
    }

    @EnvironmentObject var model: ClockModel
    @State private var showingDetails = false
    @ScaledMetric(relativeTo: .title2) private var size: CGFloat = 22
    var style: Style = .compact

    static func color(_ level: ConnectionStatus.Level) -> Color {
        switch level {
        case .connected: return SugarTheme.accent
        case .connecting: return .orange
        case .failed: return .red
        case .idle: return SugarTheme.secondary
        }
    }

    static func heroDotColor(_ level: ConnectionStatus.Level) -> Color {
        switch level {
        case .connected: return SugarTheme.ledMint
        case .connecting: return Color(red: 1.0, green: 0.78, blue: 0.34)
        case .failed: return Color(red: 1.0, green: 0.48, blue: 0.36)
        case .idle: return Color.white.opacity(0.45)
        }
    }

    static func symbol(_ level: ConnectionStatus.Level) -> String {
        switch level {
        case .connected: return "checkmark.circle.fill"
        case .connecting: return "ellipsis.circle.fill"
        case .failed: return "exclamationmark.circle.fill"
        case .idle: return "circle"
        }
    }

    private func heroShortLabel(_ status: ConnectionStatus) -> String {
        switch status.level {
        case .connected:
            if let link = status.link {
                return link.hasPrefix("Wi-Fi") ? "Wi-Fi" : "Bluetooth"
            }
            return "Connected"
        case .connecting:
            return "Syncing…"
        case .failed:
            return "Offline"
        case .idle:
            return "Offline"
        }
    }

    var body: some View {
        let status = model.connectionStatus
        Button { showingDetails = true } label: {
            if style == .heroPill {
                HStack(spacing: 6) {
                    Circle()
                        .fill(Self.heroDotColor(status.level))
                        .frame(width: 7, height: 7)
                    Text(heroShortLabel(status))
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(.white.opacity(0.92))
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .background(Color.white.opacity(0.14), in: Capsule())
                .contentShape(Capsule())
            } else {
                Image(systemName: Self.symbol(status.level))
                    .font(.system(size: size))
                    .foregroundStyle(Self.color(status.level))
                    .symbolEffect(.pulse, isActive: status.level == .connecting)
                    .frame(minWidth: 40, minHeight: 40)
                    .contentShape(Rectangle())
            }
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Connection: \(status.title)\(status.link.map { " over " + $0 } ?? "")")
        .accessibilityHint("Shows connection details")
        .popover(isPresented: $showingDetails, arrowEdge: .top) {
            ConnectionDetails(status: status)
                .presentationCompactAdaptation(.popover)
        }
    }
}

private struct ConnectionDetails: View {
    @EnvironmentObject var model: ClockModel
    let status: ConnectionStatus
    var body: some View {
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
                Text(status.detail)
                    .font(.footnote)
                    .foregroundStyle(SugarTheme.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let synced = model.lastSettingsRefresh {
                Text("Last synced \(synced.formatted(.relative(presentation: .named)))")
                    .font(.footnote)
                    .foregroundStyle(SugarTheme.secondary)
            }
            if status.level == .failed || status.level == .idle {
                Button("Retry connection") { Task { await model.retrySelected() } }
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(SugarTheme.accent)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .background(SugarTheme.accentTint, in: Capsule())
                    .buttonStyle(.plain)
                    .padding(.top, 2)
            }
        }
        .padding(18)
        .frame(minWidth: 230, maxWidth: 300, alignment: .leading)
        .foregroundStyle(SugarTheme.text)
        .tint(SugarTheme.accent)
    }
}
