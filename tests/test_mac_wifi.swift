// macOS only. Supply both reads so these tests never inspect the host network.
import Foundation

@main @MainActor
struct MacWiFiTests {
    static func start(_ scan: WiFiScan, _ state: SetupState, current: String? = "Home",
                      prefill: Bool = true) -> DispatchQueue {
        let queue = DispatchQueue(label: "fixture")
        queue.suspend()
        var reads = 0
        scan.start(for: state, prefill: prefill, queue: queue, currentSSID: {
            dispatchPrecondition(condition: .onQueue(queue))
            reads += 1
            return current
        }, scan: { ssid in
            dispatchPrecondition(condition: .onQueue(queue))
            precondition(reads == 1 && ssid == current)
            return [ssid, "Nearby"].compactMap { $0 }
        })
        return queue
    }

    // Run the worker and drain its main-queue callbacks in a deterministic order.
    static func finish(_ queue: DispatchQueue) async {
        await withCheckedContinuation { continuation in
            queue.async {
                DispatchQueue.main.async { continuation.resume() }
            }
            queue.resume()
        }
    }

    static func main() async {
        let scan = WiFiScan()
        let state = SetupState()
        state.currentStep = 2

        await finish(start(scan, state, current: nil))
        precondition(!state.canAdvance && scan.networks == ["Nearby"])
        await finish(start(scan, state, prefill: false))
        precondition(state.wifiSSID.isEmpty && scan.networks == ["Home", "Nearby"])

        let old = start(scan, state, current: "Old")
        let latest = start(scan, state)
        await finish(old)
        precondition(scan.isScanning && state.wifiSSID.isEmpty && scan.networks == ["Home", "Nearby"])
        await finish(latest)
        precondition(!scan.isScanning && state.wifiSSID == "Home" && state.canAdvance)

        state.wifiSSID = "Saved"
        await finish(start(scan, state))
        precondition(state.wifiSSID == "Saved")

        for name in ["Typed", ""] {
            let edited = SetupState()
            edited.currentStep = 2
            let pending = start(scan, edited)
            edited.wifiSSID = "Typing"
            edited.wifiSSID = name
            await finish(pending)
            precondition(edited.wifiSSID == name)
            await finish(start(WiFiScan(), edited))
            precondition(edited.wifiSSID == name)
        }

        let returning = SetupState()
        returning.currentStep = 2
        let leaving = start(scan, returning, current: "Stale")
        returning.goBack()
        scan.cancel()
        returning.goNext()
        await finish(start(scan, returning, current: "New"))
        await finish(leaving)
        precondition(returning.wifiSSID == "New" && scan.networks == ["New", "Nearby"])

        let skipped = SetupState()
        skipped.currentStep = 2
        let pending = start(scan, skipped)
        skipped.configureWiFiOnDevice = true
        scan.cancel()
        await finish(pending)
        precondition(skipped.wifiSSID.isEmpty && !scan.isScanning)
        scan.start(for: skipped, prefill: true, currentSSID: { fatalError("Unexpected lookup") },
                   scan: { _ in fatalError("Unexpected scan") })
        precondition(!scan.isScanning && skipped.canAdvance)
    }
}
