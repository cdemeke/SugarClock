// macOS only. Inject notifications and directory contents, never enumerate the host.
import Combine
import Foundation

@MainActor
private final class Ports {
    var paths: [String] = []
    var names: [String] = []
    var registrations = 0
    var cancellations = 0
    var scans = 0
    var changed: (@MainActor () -> Void)?
    var unavailable = false

    func detector() -> USBDetector {
        USBDetector(observe: { callback in
            self.registrations += 1
            guard !self.unavailable else { return nil }
            self.changed = callback
            return AnyCancellable { self.cancellations += 1 }
        }, serialPaths: {
            self.scans += 1
            return self.paths
        }, deviceNames: { self.names })
    }
}

@main @MainActor
struct USBDetectorTests {
    static let first = "/dev/cu.usbserial-test"
    static let second = "/dev/cu.usbmodem456"

    static func wait(_ seconds: Double) {
        RunLoop.main.run(until: Date().addingTimeInterval(seconds))
    }

    static func main() {
        let ports = Ports()
        ports.names = ["tty.usbmodem456", "cu.other", "cu.wchusbserial1", "cu.SLAB_USBtoUART"]
        ports.paths = ["/dev/cu.Bluetooth-Incoming-Port", "/dev/tty.usbserial-test"]
        let detector = ports.detector()
        let state = SetupState()
        state.currentStep = 1
        var publications = 0
        let subscription = detector.$detectedPorts.dropFirst().sink {
            publications += 1
            state.updateDetectedPorts($0)
        }
        defer { subscription.cancel() }

        detector.startScanning()
        detector.startScanning()
        precondition(ports.registrations == 1 && ports.scans == 1)
        precondition(detector.detectedPorts == ["/dev/cu.SLAB_USBtoUART", "/dev/cu.wchusbserial1"])
        precondition(!state.canAdvance)

        ports.paths = [first, second]
        let notify = ports.changed!
        for _ in 0..<10_000 { notify() }
        wait(0.15)
        precondition(ports.scans == 2 && detector.detectedPorts == [first, second])
        precondition(!state.canAdvance)
        notify()
        wait(0.15)
        precondition(ports.scans == 3 && publications == 2)
        state.selectDetectedPort(second)
        ports.paths = [second, first]
        notify()
        wait(0.15)
        precondition(state.detectedPort == second && state.canAdvance)

        ports.paths = [first]
        notify()
        wait(0.15)
        precondition(detector.detectedPorts == [first] && !state.canAdvance)
        ports.names = []
        ports.paths = []
        notify()
        wait(0.15)
        precondition(detector.detectedPorts.isEmpty)
        ports.paths = ["/dev/cu.usbserial-renamed"]
        notify()
        wait(0.15)
        precondition(detector.detectedPorts == ports.paths && !state.canAdvance)
        state.selectDetectedPort(ports.paths[0])
        state.detectedPort = "/dev/custom"
        ports.paths = []
        notify()
        wait(0.15)
        precondition(state.detectedPort == "/dev/custom")

        notify() // scheduled scan, followed by callbacks delivered after teardown
        detector.stopScanning()
        detector.stopScanning()
        notify()
        let before = ports.scans
        wait(0.1)
        precondition(ports.scans == before && ports.cancellations == 1)
        detector.startScanning()
        ports.paths = [first]
        notify()
        wait(0.1)
        precondition(ports.scans == before + 1 && detector.detectedPorts.isEmpty)

        // A dropped notification, registration failure and idle listener share
        // the same real two-second polling period.
        let failed = Ports(), idle = Ports()
        failed.unavailable = true
        let fallback = failed.detector(), quiet = idle.detector()
        fallback.startScanning()
        quiet.startScanning()
        failed.paths = [second]
        let prior = publications
        wait(2.3)
        precondition(detector.detectedPorts == [first] && publications == prior + 1)
        precondition(fallback.detectedPorts == [second] && failed.scans == 2)
        precondition(idle.scans == 2 && ports.scans == before + 2)
        quiet.stopScanning()
        fallback.stopScanning()
        detector.stopScanning()
        precondition(ports.registrations == ports.cancellations)

        let churn = Ports()
        for _ in 0..<1_000 {
            let ephemeral = churn.detector()
            ephemeral.startScanning()
            churn.changed!()
        }
        wait(0.1)
        precondition(churn.scans == 1_000 && churn.cancellations == 1_000)
        print("USB detector tests passed")
        if CommandLine.arguments.contains("--measure") { measure() }
    }

    // Replay the same 40 attachment phases for polling alone and for two
    // assumed delivery delays. Record first publication, including coalescing.
    static func measure() {
        func schedule(after ms: Int, _ action: @escaping @MainActor () -> Void) {
            _ = Timer.scheduledTimer(withTimeInterval: Double(ms) / 1000, repeats: false) { _ in
                MainActor.assumeIsolated { action() }
            }
        }

        for delay in [-1, 50, 150] {
            var samples = [Double]()
            var observers = [AnyCancellable]()
            var detectors = [USBDetector]()
            var inputs = [Ports]()
            for phase in stride(from: 25, to: 2_000, by: 50) {
                let input = Ports()
                inputs.append(input)
                let detector = input.detector()
                detectors.append(detector)
                var start = 0.0
                observers.append(detector.$detectedPorts.dropFirst().sink { paths in
                    precondition(paths == [first])
                    samples.append((ProcessInfo.processInfo.systemUptime - start) * 1_000)
                })
                detector.startScanning()
                schedule(after: phase) {
                    start = ProcessInfo.processInfo.systemUptime
                    input.paths = [first]
                    if delay >= 0 { schedule(after: delay) { input.changed!() } }
                }
            }
            wait(2.5)
            detectors.forEach { $0.stopScanning() }
            withExtendedLifetime(observers) {}
            precondition(samples.count == 40 && detectors.allSatisfy { $0.detectedPorts == [first] })
            samples.sort()
            let scans = inputs.reduce(0) { $0 + $1.scans }
            print(delay < 0 ? "poll" : "event + \(delay) ms",
                  String(format: "median %.2f ms p95 %.2f ms scans %d",
                         (samples[19] + samples[20]) / 2, samples[37], scans))
        }
    }
}
