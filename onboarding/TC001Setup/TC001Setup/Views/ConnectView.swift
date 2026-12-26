import SwiftUI

/// Step 2: USB device detection.
///
/// Scans for a SugarClock device connected via USB serial and lets the user
/// select the correct port.
struct ConnectView: View {

    @EnvironmentObject var state: SetupState
    @StateObject private var usbDetector = USBDetector()

    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            // Header
            VStack(alignment: .leading, spacing: 8) {
                Text("Connect Your Device")
                    .font(.largeTitle.bold())

                Text("Plug your SugarClock into your Mac using a USB-C cable. Select its port below.")
                    .font(.body)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            Divider()

            // Connection status
            VStack(alignment: .leading, spacing: 16) {
                if usbDetector.detectedPorts.isEmpty {
                    HStack(spacing: 12) {
                        if usbDetector.isScanning {
                            ProgressView()
                                .controlSize(.small)
                            Text("Looking for your device...")
                                .foregroundStyle(.secondary)
                        } else {
                            Image(systemName: "cable.connector")
                                .font(.title2)
                                .foregroundStyle(.secondary)
                            Text("No device found. Make sure it's plugged in.")
                                .foregroundStyle(.secondary)
                        }
                    }
                }

                if !usbDetector.detectedPorts.isEmpty {
                    Text("Available Ports")
                        .font(.headline)

                    ForEach(usbDetector.detectedPorts, id: \.self) { port in
                        deviceRow(port: port)
                    }
                }
            }

            Divider()

            // Manual port entry
            VStack(alignment: .leading, spacing: 8) {
                Text("Don't see your device?")
                    .font(.headline)

                Text("You can enter the port path manually if automatic detection doesn't find it.")
                    .font(.caption)
                    .foregroundStyle(.tertiary)

                HStack {
                    TextField("/dev/cu.usbserial-...", text: Binding(
                        get: { state.detectedPort ?? "" },
                        set: { state.detectedPort = $0.isEmpty ? nil : $0 }
                    ))
                    .textFieldStyle(.roundedBorder)
                    .font(.system(.body, design: .monospaced))
                }
            }

            Spacer()

            // Tips
            GroupBox {
                VStack(alignment: .leading, spacing: 6) {
                    Label("Troubleshooting", systemImage: "lightbulb")
                        .font(.subheadline.bold())

                    Text("Make sure you are using a data-capable USB cable (not charge-only).")
                        .font(.caption)
                    Text("Try a different USB port on your Mac.")
                        .font(.caption)
                    Text("You may need to install the CH340 USB driver for your device.")
                        .font(.caption)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .onAppear {
            usbDetector.startScanning()
            state.updateDetectedPorts(usbDetector.detectedPorts)
        }
        .onDisappear {
            usbDetector.stopScanning()
        }
        .onChange(of: usbDetector.detectedPorts) { newPorts in
            state.updateDetectedPorts(newPorts)
        }
    }

    private func deviceRow(port: String) -> some View {
        HStack(spacing: 12) {
            Image(systemName: state.detectedPort == port
                ? "checkmark.circle.fill"
                : "circle")
                .foregroundColor(state.detectedPort == port ? .accentColor : .secondary)
                .font(.title3)

            VStack(alignment: .leading, spacing: 2) {
                Text(port)
                    .font(.system(size: 13, design: .monospaced))
                Text("USB serial port")
                    .font(.caption)
                    .foregroundStyle(.tertiary)
            }

            Spacer()
        }
        .padding(10)
        .background(
            RoundedRectangle(cornerRadius: 8)
                .fill(state.detectedPort == port
                    ? Color.accentColor.opacity(0.08)
                    : Color.clear)
        )
        .contentShape(Rectangle())
        .onTapGesture {
            state.selectDetectedPort(port)
        }
    }
}

#Preview {
    ConnectView()
        .environmentObject(SetupState())
        .frame(width: 560, height: 480)
}
