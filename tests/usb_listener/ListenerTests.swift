import Foundation

@main @MainActor
struct ListenerTests {
    static let initial = ["/dev/cu.usbserial-initial"]

    static func startAndRelease(_ failure: FailurePoint, stop: Bool) {
        let detector = USBDetector()
        detector.startScanning()
        detector.startScanning()
        precondition(detector.detectedPorts == initial)
        if failure == noFailure {
            deliverAttachment(true) // Tear down with a scan still scheduled.
        }
        if stop {
            detector.stopScanning()
            detector.stopScanning()
        }
    }

    static func expect(_ detector: USBDetector, _ paths: [String]) {
        // Allow scheduler jitter, but fail before the two-second poll can hide a broken callback.
        let deadline = Date().addingTimeInterval(1)
        while detector.detectedPorts != paths && Date() < deadline {
            RunLoop.main.run(until: Date().addingTimeInterval(0.005))
        }
        precondition(detector.detectedPorts == paths, "Listener did not publish \(paths)")
    }

    static func main() {
        for cycle in 0..<200 {
            for failure in [noFailure, createPort, getSource, registerArrival, registerRemoval] {
                beginListeningTest(failure)
                startAndRelease(failure, stop: cycle.isMultiple(of: 2))
                precondition(finishListeningTest() == 1)
            }
        }

        beginListeningTest(noFailure)
        let detector = USBDetector()
        let start = ProcessInfo.processInfo.systemUptime
        detector.startScanning()
        for _ in 0..<40 {
            for _ in 0..<250 { deliverAttachment(true) }
            expect(detector, ["/dev/cu.usbmodem-attach"] + initial)
            deliverAttachment(false)
            expect(detector, initial)
        }
        detector.stopScanning()
        let scans = Int(finishListeningTest())
        let polls = Int((ProcessInfo.processInfo.systemUptime - start) / 2)
        // A poll that lands inside a burst can satisfy that refresh itself.
        precondition((81...(81 + polls)).contains(scans), "Unexpected scan count \(scans)")
        print("USB listener passed 1,000 starts, four failure points and 40 attach/remove cycles (\(scans) scans)")
    }
}
