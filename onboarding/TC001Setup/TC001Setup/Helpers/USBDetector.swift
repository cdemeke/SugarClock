import Foundation
import Combine
import IOKit
import IOKit.serial

/// Monitors serial callout paths used by common ESP32 USB bridges.
@MainActor
final class USBDetector: ObservableObject {
    @Published private(set) var detectedPorts: [String] = []
    @Published private(set) var isScanning = false

    typealias Observe = (@escaping @MainActor () -> Void) -> AnyCancellable?
    private let observe: Observe
    private let serialPaths: () -> [String]
    private let deviceNames: () -> [String]
    private var observation: AnyCancellable?
    private var timer: Timer?
    private var pendingScan: Timer?

    convenience init() {
        self.init(observe: SerialPortEvents.observe, serialPaths: Self.calloutPaths,
                  deviceNames: { (try? FileManager.default.contentsOfDirectory(atPath: "/dev")) ?? [] })
    }

    init(observe: @escaping Observe, serialPaths: @escaping () -> [String],
         deviceNames: @escaping () -> [String]) {
        self.observe = observe
        self.serialPaths = serialPaths
        self.deviceNames = deviceNames
    }

    func startScanning() {
        guard !isScanning else { return }
        isScanning = true
        // Keep polling even when registration succeeds. A driver can publish
        // the service before the callout path becomes visible.
        let poll = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.scan() }
        }
        timer = poll
        observation = observe { [weak self, weak poll] in
            // Ignore callbacks from an earlier visit to Connect, even after restart.
            guard let self, let poll, self.timer === poll, self.pendingScan == nil else { return }
            // One fixed window per burst. Further notifications cannot postpone the scan.
            self.pendingScan = Timer.scheduledTimer(withTimeInterval: 0.025, repeats: false) { [weak self] _ in
                MainActor.assumeIsolated { self?.scan() }
            }
        }
        scan()
    }

    func stopScanning() {
        guard isScanning else { return }
        timer?.invalidate()
        timer = nil
        pendingScan?.invalidate()
        pendingScan = nil
        observation = nil
        isScanning = false
    }

    isolated deinit {
        timer?.invalidate()
        pendingScan?.invalidate()
        observation?.cancel()
    }

    private func scan() {
        pendingScan?.invalidate()
        pendingScan = nil
        var ports = serialPaths().filter(isESP32Port)
        if ports.isEmpty {
            ports = deviceNames().map { "/dev/" + $0 }.filter(isESP32Port).sorted()
        }
        if detectedPorts != ports {
            detectedPorts = ports
        }
    }

    private func isESP32Port(_ path: String) -> Bool {
        path.hasPrefix("/dev/cu.usbserial-") || path.hasPrefix("/dev/cu.wchusbserial")
            || path.hasPrefix("/dev/cu.SLAB_USBtoUART") || path.hasPrefix("/dev/cu.usbmodem")
    }

    private static func calloutPaths() -> [String] {
        var iterator: io_iterator_t = 0
        guard let matching = serialServices(),
              IOServiceGetMatchingServices(kIOMainPortDefault, matching, &iterator) == KERN_SUCCESS,
              iterator != 0 else { return [] }
        defer { IOObjectRelease(iterator) }

        var paths: [String] = []
        while case let service = IOIteratorNext(iterator), service != 0 {
            defer { IOObjectRelease(service) }
            if let path = IORegistryEntryCreateCFProperty(
                service, kIOCalloutDeviceKey as CFString, kCFAllocatorDefault, 0
            )?.takeRetainedValue() as? String {
                paths.append(path)
            }
        }
        return paths
    }
}

// IOKit consumes a separate matching dictionary for each request.
private func serialServices() -> CFMutableDictionary? {
    guard let matching = IOServiceMatching(kIOSerialBSDServiceValue) else { return nil }
    (matching as NSMutableDictionary)[kIOSerialBSDTypeKey] = kIOSerialBSDAllTypes
    return matching
}

/// Both delivery and cancellation run on the main run loop. Notifications are
/// hints only. The detector always enumerates again before publishing a list.
@MainActor
private final class SerialPortEvents {
    let changed: @MainActor () -> Void

    init(_ changed: @escaping @MainActor () -> Void) {
        self.changed = changed
    }

    static func observe(_ changed: @escaping @MainActor () -> Void) -> AnyCancellable? {
        guard let port = IONotificationPortCreate(kIOMainPortDefault) else { return nil }
        let events = SerialPortEvents(changed)
        let context = Unmanaged.passUnretained(events).toOpaque()
        var iterators: [io_iterator_t] = []
        // Retain the callback context until the run loop source is invalidated.
        // This also unwinds partial registration if either notification fails.
        let subscription = AnyCancellable {
            withExtendedLifetime(events) {
                IONotificationPortDestroy(port)
                for iterator in iterators { IOObjectRelease(iterator) }
            }
        }
        guard let source = IONotificationPortGetRunLoopSource(port)?.takeUnretainedValue() else { return nil }
        for kind in [kIOFirstMatchNotification, kIOTerminatedNotification] {
            var iterator: io_iterator_t = 0
            guard let matching = serialServices(),
                  IOServiceAddMatchingNotification(port, kind, matching, receive, context, &iterator) == KERN_SUCCESS,
                  iterator != 0 else { return nil }
            iterators.append(iterator)
            drain(iterator)
        }
        CFRunLoopAddSource(CFRunLoopGetMain(), source, .commonModes)
        return subscription
    }

    private nonisolated static let receive: IOServiceMatchingCallback = { context, iterator in
        drain(iterator)
        guard let context else { return }
        let events = Unmanaged<SerialPortEvents>.fromOpaque(context).takeUnretainedValue()
        MainActor.assumeIsolated { events.changed() }
    }

    // Exhaust each iterator to arm it initially and rearm it after delivery.
    private nonisolated static func drain(_ iterator: io_iterator_t) {
        while case let service = IOIteratorNext(iterator), service != 0 {
            IOObjectRelease(service)
        }
    }
}
