import Foundation
import CoreBluetooth
import Combine

@MainActor protocol ClockConnectionTransport:ClockTransport {
    var operationTimeout:TimeInterval {get set}
    var connected:Bool {get}
    var isPoweredOn:Bool {get}
    var availabilityMessage:String {get}
    var powerPublisher:AnyPublisher<Bool,Never> {get}
    var connectionPublisher:AnyPublisher<Bool,Never> {get}
    func connect(id:UUID) async throws
}

@MainActor public final class BluetoothTransport: NSObject, ObservableObject, ClockConnectionTransport, @preconcurrency CBCentralManagerDelegate, @preconcurrency CBPeripheralDelegate {
    public static let service=CBUUID(string:"ca7c0001-63a2-4b7c-9a5b-763e4e0c1000")
    private let requestUUID=CBUUID(string:"ca7c0002-63a2-4b7c-9a5b-763e4e0c1000")
    private let responseUUID=CBUUID(string:"ca7c0003-63a2-4b7c-9a5b-763e4e0c1000")
    @Published public private(set) var devices:[CBPeripheral]=[]
    @Published public private(set) var advertisedNames:[UUID:String]=[:]
    @Published public private(set) var rssiByDevice:[UUID:Int]=[:]
    @Published public private(set) var state="Starting Bluetooth"
    @Published public private(set) var connected=false
    @Published public private(set) var poweredOn=false
    @Published public private(set) var scanning=false
    var isPoweredOn:Bool {poweredOn}
    var availabilityMessage:String {state}
    var connectionPublisher:AnyPublisher<Bool,Never> {$connected.eraseToAnyPublisher()}
    var powerPublisher:AnyPublisher<Bool,Never> {$poweredOn.eraseToAnyPublisher()}
    var operationTimeout:TimeInterval=45
    private var preparing=false
    private var lifecycle=ConnectionLifecycle()
    private var central:CBCentralManager!
    private var peripheral:CBPeripheral?
    private var rx:CBCharacteristic?,tx:CBCharacteristic?
    private var connecting:CheckedContinuation<Void,Error>?
    private var writing:CheckedContinuation<Void,Error>?
    private var reading:CheckedContinuation<Data,Error>?
    private var subscribing:CheckedContinuation<Bool,Error>?
    private var awaitingPush:CheckedContinuation<Data?,Error>?
    private var pushes:[Data]=[]
    private var subscribed=false
    // An unanswered subscription blocks later operations, so do not repeat it after reconnecting.
    private var subscriptionStalled=false
    private var operationTimer:Task<Void,Never>?
    private var connectionTimer:Task<Void,Never>?
    public override convenience init() {self.init(enableRadio:true)}
    public init(enableRadio:Bool) {super.init();if enableRadio {central=CBCentralManager(delegate:self,queue:.main)} else {state="Screenshot preview · Bluetooth disabled"}}
    public var packetLimit:Int {min(180,peripheral?.maximumWriteValueLength(for:.withResponse) ?? 20)}
    public func scan() {
        guard central?.state == .poweredOn else { scanning=false; return }
        devices=[];advertisedNames=[:];rssiByDevice=[:]
        state="Looking for nearby clocks"
        scanning=true
        // Allow duplicates so scan-response names (SugarClock-XXXXXX) and live RSSI
        // still arrive even if an initial ADV_IND packet lacked the local name.
        central.scanForPeripherals(withServices:[Self.service],options:[CBCentralManagerScanOptionAllowDuplicatesKey:true])
    }
    public func stopScan() {
        central?.stopScan()
        scanning=false
    }
    public func centralManagerDidUpdateState(_ central:CBCentralManager) {
        poweredOn=central.state == .poweredOn
        switch central.state {
        case .poweredOn:scan()
        case .poweredOff:scanning=false;state="Bluetooth is off. Turn it on in Settings.";fail(ClockError.disconnected)
        case .unauthorized:scanning=false;state="Bluetooth access denied. Allow SugarClock in Settings → Privacy & Security → Bluetooth.";fail(ClockError.disconnected)
        case .unsupported:scanning=false;state="Bluetooth is unavailable on this device. Use a physical iPhone.";fail(ClockError.disconnected)
        default:scanning=false;state="Bluetooth is temporarily unavailable.";fail(ClockError.disconnected)
        }
    }
    @discardableResult func recordDiscoveryMetadata(id:UUID,advertisedName:String?,rssi:Int)->Bool {
        var changed=false
        if let raw=advertisedName,!raw.isEmpty {
            let trimmed=String(raw.prefix(64))
            if advertisedNames[id] != trimmed {
                advertisedNames[id]=trimmed
                changed=true
            }
        }
        if rssi != 127 {
            let previous=rssiByDevice[id]
            if previous == nil || abs(previous! - rssi) >= 4 {
                rssiByDevice[id]=rssi
                changed=true
            }
        }
        return changed
    }
    public func centralManager(_ central:CBCentralManager,didDiscover peripheral:CBPeripheral,advertisementData:[String:Any],rssi RSSI:NSNumber) {
        let changed=recordDiscoveryMetadata(
            id:peripheral.identifier,
            advertisedName:advertisementData[CBAdvertisementDataLocalNameKey] as? String,
            rssi:RSSI.intValue)
        if let index=devices.firstIndex(where:{$0.identifier==peripheral.identifier}) {
            if changed {devices[index]=peripheral}
        } else {
            devices.append(peripheral)
        }
    }
    public func displayName(for device:CBPeripheral)->String {
        advertisedNames[device.identifier] ?? device.name ?? "SugarClock"
    }
    public func sortedByProximity(_ peripherals:[CBPeripheral])->[CBPeripheral] {
        peripherals.sorted {a,b in
            let ra=rssiByDevice[a.identifier] ?? -120, rb=rssiByDevice[b.identifier] ?? -120
            return ra == rb ? displayName(for:a) < displayName(for:b) : ra > rb
        }
    }
    public func proximityLabel(for device:CBPeripheral)->String {
        guard let rssi=rssiByDevice[device.identifier] else {return "Tap to pair"}
        if rssi >= -60 {return "Right next to you · Tap to pair"}
        if rssi >= -75 {return "Nearby · Tap to pair"}
        return "Further away · Tap to pair"
    }
    public func connect(id:UUID) async throws {
        guard central?.state == .poweredOn else {throw ClockError.unavailable(state)}
        guard !preparing,connecting==nil else {throw ClockError.busy}
        preparing=true;defer {preparing=false}
        let previous=peripheral
        close()
        let p=try await PeripheralDiscovery.resolve(
            lookup:{self.central.retrievePeripherals(withIdentifiers:[id]).first ?? self.devices.first(where:{$0.identifier==id})},
            start:{self.scan()}, stop:{self.stopScan()},
            available:{self.central.state == .poweredOn})
        // Core Bluetooth cancels asynchronously. Do not connect the same peripheral
        // until cancellation finishes, or a late callback can strand the new attempt.
        for old in [previous,p].compactMap({$0}) {
            let deadline=Date().addingTimeInterval(5)
            if old.state != .disconnected {central.cancelPeripheralConnection(old)}
            while old.state != .disconnected,Date()<deadline {
                try await Task.sleep(nanoseconds:100_000_000)
            }
            guard old.state == .disconnected else {throw ClockError.timeout}
        }
        try Task.checkCancellation()
        peripheral=p;p.delegate=self;beginConnection(id);state="Connecting…"
        // Core Bluetooth already watches for this known peripheral while connect
        // is pending. Avoid a second discovery scan and cancellation every 20 s.
        stopScan()
        let generation=lifecycle.generation
        try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                connecting=continuation;central.connect(p)
                startConnectionTimer(SessionPolicy.connectionTimeout)
            }
        } onCancel: {
            Task { @MainActor [weak self] in
                guard let self,self.lifecycle.generation==generation else {return}
                self.close()
            }
        }
        try Task.checkCancellation()
    }
    // These operation boundaries are shared with transport-level tests. Radio
    // objects stay private; tests drive the same continuation/cancellation path.
    func beginConnection(_ id:UUID) {lifecycle.begin(id)}
    var sessionGeneration:UInt64 {lifecycle.generation}
    private func startConnectionTimer(_ duration:UInt64) {
        connectionTimer?.cancel()
        let generation=lifecycle.generation
        connectionTimer=Task {
            do {try await Task.sleep(nanoseconds:duration)} catch {return}
            guard self.lifecycle.generation==generation else {return}
            self.fail(ClockError.timeout);self.close()
        }
    }
    public func centralManager(_ central:CBCentralManager,didConnect peripheral:CBPeripheral) {
        guard self.peripheral === peripheral,lifecycle.didConnect(peripheral.identifier) else {return}
        stopScan()
        // Discovery gets its own budget even if the clock only just reappeared.
        startConnectionTimer(SessionPolicy.discoveryTimeout)
        peripheral.discoverServices([Self.service])
    }
    public func peripheral(_ peripheral:CBPeripheral,didDiscoverServices error:Error?) {
        guard self.peripheral === peripheral, lifecycle.phase == .discovering else {return}
        if let error {fail(error);return}
        guard let service=peripheral.services?.first(where:{$0.uuid==Self.service}) else {fail(ClockError.unavailable("Unsupported firmware. Install Bluetooth-capable SugarClock firmware by USB or the existing Wi-Fi updater."));return}
        peripheral.discoverCharacteristics([requestUUID,responseUUID],for:service)
    }
    public func peripheral(_ peripheral:CBPeripheral,didDiscoverCharacteristicsFor service:CBService,error:Error?) {
        guard self.peripheral === peripheral, lifecycle.phase == .discovering else {return}
        if let error {fail(error);return}
        rx=service.characteristics?.first(where:{$0.uuid==requestUUID});tx=service.characteristics?.first(where:{$0.uuid==responseUUID})
        guard rx != nil, tx != nil else {fail(ClockError.malformed);return}
        guard lifecycle.didDiscover(peripheral.identifier) else {return}
        connected=true;state="Connected · Pairing may be requested on first access"
        connectionTimer?.cancel();let c=connecting;connecting=nil;c?.resume()
    }
    private func startOperationTimer() {
        startTimer(operationTimeout) {self.fail(ClockError.timeout);self.close()}
    }
    private func startTimer(_ seconds:TimeInterval,expired:@escaping @MainActor ()->Void) {
        operationTimer?.cancel()
        let duration=UInt64(seconds * 1_000_000_000)
        operationTimer=Task {try? await Task.sleep(nanoseconds:duration);if !Task.isCancelled {expired()} }
    }
    public func write(_ packet:Data) async throws {
        guard let peripheral,let rx,connected else {throw ClockError.disconnected}
        guard writing==nil,reading==nil else {throw ClockError.busy}
        try await awaitWrite {peripheral.writeValue(packet,for:rx,type:.withResponse)}
    }
    func awaitWrite(start:()->Void) async throws {
        guard writing==nil,reading==nil else {throw ClockError.busy}
        try Task.checkCancellation()
        let generation=lifecycle.generation
        try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { writing=$0;startOperationTimer();start() }
        } onCancel: { self.cancelOperation(generation:generation) }
        try Task.checkCancellation()
    }
    public func read() async throws -> Data {
        guard let peripheral,let tx,connected else {throw ClockError.disconnected}
        guard writing==nil,reading==nil else {throw ClockError.busy}
        return try await awaitRead {peripheral.readValue(for:tx)}
    }
    func awaitRead(start:()->Void) async throws -> Data {
        guard writing==nil,reading==nil else {throw ClockError.busy}
        try Task.checkCancellation()
        let generation=lifecycle.generation
        let data=try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation {reading=$0;startOperationTimer();start()}
        } onCancel: { self.cancelOperation(generation:generation) }
        try Task.checkCancellation()
        return data
    }
    public func subscribe() async throws -> Bool {
        guard let peripheral,let tx,connected else {throw ClockError.disconnected}
        guard tx.properties.contains(.notify) else {return false}
        return try await awaitSubscription {peripheral.setNotifyValue(true,for:tx)}
    }
    func awaitSubscription(timeout:TimeInterval=SessionPolicy.subscriptionTimeout,start:()->Void) async throws -> Bool {
        guard writing==nil,reading==nil,subscribing==nil else {throw ClockError.busy}
        guard !subscriptionStalled else {return false}
        try Task.checkCancellation()
        let generation=lifecycle.generation
        let enabled=try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation {
                subscribing=$0
                startTimer(timeout) {self.subscriptionStalled=true;let c=self.subscribing;self.subscribing=nil;c?.resume(returning:false)}
                start()
            }
        } onCancel: { self.cancelOperation(generation:generation) }
        try Task.checkCancellation()
        return enabled
    }
    public func discardPushed() {pushes=[]}
    public func pushed(within seconds:TimeInterval) async throws -> Data? {
        guard writing==nil,reading==nil,awaitingPush==nil else {throw ClockError.busy}
        try Task.checkCancellation()
        if !pushes.isEmpty {return pushes.removeFirst()}
        guard subscribed else {throw ClockError.disconnected}
        let generation=lifecycle.generation
        let data=try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation {
                awaitingPush=$0
                startTimer(seconds) {let c=self.awaitingPush;self.awaitingPush=nil;c?.resume(returning:nil)}
            }
        } onCancel: { self.cancelOperation(generation:generation) }
        try Task.checkCancellation()
        return data
    }
    nonisolated func cancelOperation(generation:UInt64) {
        Task { @MainActor [weak self] in
            guard let self,self.lifecycle.generation==generation else {return}
            // Draining the connection prevents a late GATT callback from being
            // mistaken for the next operation. It cannot close a newer session.
            self.close()
        }
    }
    public func peripheral(_ peripheral:CBPeripheral,didWriteValueFor characteristic:CBCharacteristic,error:Error?) {
        guard self.peripheral === peripheral, lifecycle.phase == .ready, characteristic === rx else {return}
        completeWrite(error:error,generation:lifecycle.generation)
    }
    func completeWrite(error:Error?,generation:UInt64) {
        // The timer belongs to whichever operation is waiting; leave another one's running.
        guard generation==lifecycle.generation,let c=writing else {return}
        operationTimer?.cancel();writing=nil
        if let error {c.resume(throwing:error)} else {c.resume()}
    }
    public func peripheral(_ peripheral:CBPeripheral,didUpdateValueFor characteristic:CBCharacteristic,error:Error?) {
        guard self.peripheral === peripheral, lifecycle.phase == .ready, characteristic === tx else {return}
        completeRead(data:characteristic.value,error:error,generation:lifecycle.generation)
    }
    func completeRead(data:Data?,error:Error?,generation:UInt64) {
        guard generation==lifecycle.generation else {return}
        guard let c=reading else {if error==nil,let data {receivePush(data)};return}
        operationTimer?.cancel();reading=nil
        if let error {c.resume(throwing:error)} else if let data {c.resume(returning:data)} else {c.resume(throwing:ClockError.malformed)}
    }
    private func receivePush(_ data:Data) {
        guard subscribed else {return}
        if let c=awaitingPush {operationTimer?.cancel();awaitingPush=nil;c.resume(returning:data)}
        else if pushes.count<Frame.maximum {pushes.append(data)} // One reply never needs more pieces than bytes.
    }
    public func peripheral(_ peripheral:CBPeripheral,didUpdateNotificationStateFor characteristic:CBCharacteristic,error:Error?) {
        guard self.peripheral === peripheral, lifecycle.phase == .ready, characteristic === tx else {return}
        completeSubscription(enabled:error==nil && characteristic.isNotifying,generation:lifecycle.generation)
    }
    func completeSubscription(enabled:Bool,generation:UInt64) {
        guard generation==lifecycle.generation,let c=subscribing else {return}
        operationTimer?.cancel();subscribing=nil
        subscribed=enabled;c.resume(returning:enabled)
    }
    public func centralManager(_ central:CBCentralManager,didFailToConnect peripheral:CBPeripheral,error:Error?) {
        guard self.peripheral === peripheral, lifecycle.phase == .connecting else {return}
        fail(error ?? ClockError.disconnected)
    }
    public func centralManager(_ central:CBCentralManager,didDisconnectPeripheral peripheral:CBPeripheral,error:Error?) {
        guard self.peripheral === peripheral,peripheral.state == .disconnected, lifecycle.acceptsDisconnect(peripheral.identifier) else {return}
        state="Disconnected · Tap your clock to reconnect";fail(error ?? ClockError.disconnected)
    }
    private func fail(_ error:Error) {
        connected=false;operationTimer?.cancel();connectionTimer?.cancel()
        let a=connecting;connecting=nil;let b=writing;writing=nil;let c=reading;reading=nil
        let d=subscribing;subscribing=nil;let e=awaitingPush;awaitingPush=nil
        subscribed=false;pushes=[]
        a?.resume(throwing:error);b?.resume(throwing:error);c?.resume(throwing:error)
        d?.resume(throwing:error);e?.resume(throwing:error)
    }
    public func close() {
        stopScan()
        lifecycle.reset()
        fail(ClockError.disconnected)
        if let peripheral {peripheral.delegate=nil;central.cancelPeripheralConnection(peripheral)}
        peripheral=nil;rx=nil;tx=nil
    }
}
