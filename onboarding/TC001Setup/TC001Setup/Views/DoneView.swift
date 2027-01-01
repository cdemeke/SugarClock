import SwiftUI

/// Step 7: Success screen with next steps.
struct DoneView: View {

    @EnvironmentObject var state: SetupState

    var body: some View {
        VStack(spacing: 24) {
            Spacer()

            // Success icon with logo
            ZStack(alignment: .bottomTrailing) {
                Image("AppLogo")
                    .resizable()
                    .aspectRatio(contentMode: .fit)
                    .frame(width: 80, height: 80)
                    .clipShape(RoundedRectangle(cornerRadius: 16))
                    .shadow(color: .black.opacity(0.15), radius: 6, x: 0, y: 3)
                Image(systemName: "checkmark.circle.fill")
                    .font(.system(size: 28))
                    .foregroundColor(.green)
                    .background(Circle().fill(.white).frame(width: 24, height: 24))
                    .offset(x: 6, y: 6)
            }

            VStack(spacing: 8) {
                Text("You're All Set!")
                    .font(.largeTitle.bold())

                Text(state.configureWiFiOnDevice
                     ? "SugarClock is installed and ready for WiFi setup."
                     : "SugarClock is installed. The clock is restarting.")
                    .font(.body)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
            }

            Divider()
                .frame(maxWidth: 300)

            // Device info
            VStack(spacing: 12) {
                infoRow(label: "WiFi Network", value: state.configureWiFiOnDevice ? "Set up on device" : state.wifiSSID)
                infoRow(label: "Data Source", value: state.glucoseSource.rawValue)
                infoRow(label: "Units", value: state.glucoseUnit.rawValue)
            }
            .padding()
            .background(
                RoundedRectangle(cornerRadius: 10)
                    .fill(Color(nsColor: .controlBackgroundColor))
            )
            .frame(maxWidth: 400)

            Spacer()

            // Next steps
            GroupBox {
                VStack(alignment: .leading, spacing: 8) {
                    Text("What's next")
                        .font(.subheadline.bold())

                    if state.configureWiFiOnDevice {
                        bulletPoint("On your phone, join the open SugarClock-Setup network.")
                        bulletPoint("Open http://192.168.4.1 in Safari or Chrome and choose the on-site network.")
                    } else {
                        bulletPoint("If the clock shows NO WIFI, hold the middle button for 3 seconds to open its SugarClock-Setup network.")
                        bulletPoint("Join it on your phone, open http://192.168.4.1 and choose a 2.4 GHz network.")
                    }
                    bulletPoint("Place your SugarClock where you can easily see the display.")
                    bulletPoint("It will automatically fetch your glucose data at regular intervals.")
                    bulletPoint(state.configureWiFiOnDevice
                                ? "Use the web dashboard to adjust settings at any time."
                                : "To adjust settings, double-press the clock's middle button to see its web address.")
                    bulletPoint("If it loses WiFi, it will reconnect automatically.")
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(maxWidth: 500)
        }
    }

    private func infoRow(label: String, value: String) -> some View {
        HStack {
            Text(label)
                .font(.system(size: 13, weight: .medium))
                .foregroundStyle(.secondary)
                .frame(width: 120, alignment: .trailing)
            Text(value)
                .font(.system(size: 13, design: .monospaced))
                .textSelection(.enabled)
        }
    }

    private func bulletPoint(_ text: String) -> some View {
        HStack(alignment: .top, spacing: 6) {
            Text("\u{2022}")
                .font(.caption)
            Text(text)
                .font(.caption)
        }
    }
}

#Preview {
    DoneView()
        .environmentObject({
            let s = SetupState()
            s.wifiSSID = "MyNetwork"
            s.glucoseSource = .dexcom
            return s
        }())
        .frame(width: 560, height: 520)
}
