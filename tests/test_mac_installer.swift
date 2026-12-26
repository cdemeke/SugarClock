// Drives the installer's real install flow; test_mac_installer.py supplies fake hardware tools.
import Combine
import Foundation
import SwiftUI

// macOS ignores TMPDIR here; shadow Foundation's version so parallel runs do not share an image.
func NSTemporaryDirectory() -> String { ProcessInfo.processInfo.environment["FAKE_DIR"]! + "/tmp/" }

@main struct InstallerHarness {
    @MainActor static func main() async throws {
        let mode = CommandLine.arguments[1]
        let state = SetupState()
        state.detectedPort = "/dev/null"
        state.wifiSSID = "Synthetic Network"
        state.wifiPassword = "synthetic-password"
        state.configureWiFiOnDevice = mode == "on-device"
        switch CommandLine.arguments[2] {
        case "dexcom":
            state.glucoseSource = .dexcom
            state.dexcomUsername = "synthetic-user"; state.dexcomPassword = "synthetic-secret"; state.dexcomServer = "OUS"
        case "libre":
            state.glucoseSource = .libre
            state.libreEmail = "person@example.com"; state.librePassword = "synthetic-secret"
        case "nightscout":
            state.glucoseSource = .nightscout
            state.nightscoutURL = "https://example.com"; state.nightscoutToken = "synthetic-token"
        default:
            state.glucoseSource = .customURL
            state.customURL = "https://example.com/glucose"
        }

        var stages: [String] = [], progress: [Double] = [], written: Date?
        let watching = [
            state.$flashStage.removeDuplicates().sink { stages.append($0.rawValue) },
            state.$flashProgress.removeDuplicates().sink { progress.append($0) },
            state.$flashLog.sink { if written == nil && $0.contains("Installation complete.") { written = Date() } },
        ]
        let started = Date()
        FlashView(state: state, preserveSettings: .constant(mode == "preserve")).startInstall()
        // The removed wait took at least 40 s, so 20 s fails it without slowing the suite further.
        while state.isFlashing && Date().timeIntervalSince(started) < 20 {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        let result: [String: Any] = [
            "finished": state.flashStage == .complete,
            "error": state.flashError ?? "",
            "seconds_after_write": written.map { Date().timeIntervalSince($0) } ?? -1,
            "stages": stages, "progress": progress, "log": state.flashLog,
            "config": state.buildConfigDictionary(),
        ]
        withExtendedLifetime(watching) {}
        FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: result))
    }
}
