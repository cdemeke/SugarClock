import Foundation
import CoreBluetooth
import Combine

struct SavedClock: Codable, Identifiable {
    var id: String
    var peripheral: UUID
    var nickname: String
    /// Last local-network address that answered with this clock's identity.
    var host: String?=nil
}
/// How the current session reaches the clock. Wi-Fi is preferred: the clock
/// serves it continuously, while Bluetooth pauses for every secure fetch.
enum ClockLink:Equatable {
    case bluetooth, localNetwork(String)
    var host:String? {if case .localNetwork(let host)=self {return host};return nil}
}
/// What the clock screen's status badge shows: one glanceable level plus the
/// link in use and the current step or failure reason.
struct ConnectionStatus:Equatable {
    enum Level:Equatable {case connected,connecting,failed,idle}
    let level:Level
    let title:String
    /// "Wi-Fi · 192.168.1.81" or "Bluetooth" once a link is up.
    let link:String?
    let detail:String
}
/// Whether a clock other than the open one answers on this Wi-Fi. Web requests
/// are stateless, so an available clock opens in well under a second.
enum ClockAvailability:Equatable {case checking,onWiFi(String),notFound}
enum SettingsUpdatePhase:Equatable {case idle,waiting,sending}
enum SavePhase:Equatable {
    case saving, checking, saved(Date), unconfirmed, failed(String)
}
struct SaveReceipt:Identifiable {
    let id:UUID
    let clockID:String
    let keys:Set<String>
    var phase:SavePhase
}
private struct PendingSave {
    let receiptID:UUID
    let clockID:String
    let expected:[String:Any]
    let acknowledged:Bool
    let containsSecrets:Bool
}

/// A greeted clock and the link that reached it, handed from a connection race.
private struct EstablishedRoute:@unchecked Sendable {
    let client:ClockRequesting
    let greeting:[String:Any]
    let link:ClockLink
}

@MainActor final class ClockModel: ObservableObject {
    let bluetooth:BluetoothTransport
    @Published var clocks:[SavedClock]=[]
    @Published var selected:SavedClock?
    @Published var settings:[String:Any]=[:]
    @Published var status:[String:Any]=[:]
    @Published var hello:[String:Any]=[:]
    @Published var fields:[[String:Any]]=[]
    @Published var networks:[[String:Any]]=[]
    @Published private(set) var scanningWiFi=false
    @Published private(set) var wifiScanMessage=""
    @Published var message=""
    @Published private(set) var saveReceipts:[String:SaveReceipt]=[:]
    @Published private(set) var lastSettingsRefresh:Date?
    @Published private(set) var lastStatusRefresh:Date?
    @Published private var refreshingSettings=false
    private var settingsDurable=false
    private var settingsDurabilityReported=true
    private var pendingSave:PendingSave?
    @Published private(set) var settingsDraft=SettingsDraft()
    @Published private(set) var settingsUpdatePhase:SettingsUpdatePhase = .idle
    @Published private(set) var settingsUpdateMessage=""
    @Published private(set) var draftStorageMessage=""
    private var draftClockID:String?
    private var localRestoreFailed=false
    private var localPersistenceFailed=false
    var canEditSettingsDraft:Bool {selected != nil && hasLoadedSettings && !localRestoreFailed}
    private var submittedSettingsDraft:SettingsDraft?
    private let localSettingsStore:LocalSettingsStore
    private var settingsUpdateTask:Task<Void,Never>?
    private var settingsUpdateID=UUID()
    var pendingChangeCount:Int {settingsDraft.changed.count}
    var canRequestSettingsUpdate:Bool {
        foreground && canEditSettingsDraft && pendingChangeCount>0 &&
        settingsUpdatePhase == .idle && updateMonitor==nil && !updatingClock && (!busy || reconnecting || checkingConnection)
    }

    var hasLoadedSettings:Bool {!settings.isEmpty && !fields.isEmpty}
    var isWiFiConfigured:Bool {
        !(settings["wifi_ssid"] as? String ?? "").isEmpty ||
        status["network_saved"] as? Bool == true ||
        (status["wifi"] as? String)?.uppercased() == "CONNECTED"
    }
    var isGlucoseSourceConfigured:Bool {
        if settings["glucose_enabled"] as? Bool == false {return true}
        if status["data_received"] as? Bool == true {return true}
        let source=settings["data_source"] as? Int ?? 0
        switch source {
        case 0: return settings["server_url_configured"] as? Bool == true
        case 1: return settings["dexcom_password_configured"] as? Bool == true && !(settings["dexcom_username"] as? String ?? "").isEmpty
        case 2: return true
        case 3: return settings["libre_email_configured"] as? Bool == true && settings["libre_password_configured"] as? Bool == true
        default: return false
        }
    }
    var needsSetup:Bool {selected != nil && hasLoadedSettings && (!isWiFiConfigured || !isGlucoseSourceConfigured)}
    var supportsIdentify:Bool {(hello["capabilities"] as? [String] ?? []).contains("identify")}
    var supportsAlarmTest:Bool {(hello["capabilities"] as? [String] ?? []).contains("alarm.test")}
    var quietReconnect:Bool {reconnecting && hasLoadedSettings}
    var syncingSettings:Bool {!updatingClock && (reconnecting || checkingConnection || refreshingSettings)}
    var connectionStatus:ConnectionStatus {
        let link=activeLink.map {$0.host.map {"Wi-Fi · "+$0} ?? "Bluetooth"}
        if sessionReady {return ConnectionStatus(level:.connected,title:"Connected",link:link,detail:"")}
        if reconnecting || updatingClock {
            let step=updatingClock ? updateMessage:connectionState
            return ConnectionStatus(level:.connecting,title:"Connecting",link:nil,detail:message.isEmpty ? step:message)
        }
        // Recovery stopped on an error, Bluetooth being off with no other route,
        // or a new clock that never answered. "Not connected" is a deliberate stop.
        if selected != nil,connectionState.hasPrefix("Couldn") {
            return ConnectionStatus(level:.failed,title:"Not connected",link:nil,detail:message.isEmpty ? connectionState:message)
        }
        if selected != nil,!canAttemptConnection {
            return ConnectionStatus(level:.failed,title:"Not connected",link:nil,detail:transport.availabilityMessage)
        }
        return ConnectionStatus(level:.idle,title:"Not connected",link:nil,detail:"Tap Retry to connect.")
    }
    /// The clock list's status line: the open clock's session, or whether any
    /// other clock answers on Wi-Fi. Nil before the first check.
    func listStatus(for clock:SavedClock)->(level:ConnectionStatus.Level,text:String)? {
        if clock.id==selected?.id {
            let text=(sessionReady && !updatingClock && !syncingSettings) ? "Connected" : connectionSummary
            return (connectionStatus.level, text)
        }
        switch availability[clock.id] {
        case .checking?:return (.connecting,"Searching…")
        case .onWiFi?:return (.connected,"Connected")
        case .notFound?:return (.idle,"Not connected")
        case nil:return nil
        }
    }
    var connectionSummary:String {
        if updatingClock {return "Updating clock…"}
        if reconnecting {
            if connectionState=="Loading settings…" {return "Updating settings…"}
            if connectionState.hasPrefix("Looking") || connectionState.hasPrefix("Waiting") {return "Searching…"}
            return "Connecting…"
        }
        if syncingSettings {return "Updating settings…"}
        if sessionReady {return activeLink?.host != nil ? "Connected via Wi-Fi":"Connected via Bluetooth"}
        return "Not connected"
    }
    #if DEBUG
    func previewSettingsUpdate(_ phase:SettingsUpdatePhase) {
        guard ProcessInfo.processInfo.environment["SUGARCLOCK_SCREENSHOT"] != nil || ProcessInfo.processInfo.arguments.contains(where:{$0.hasPrefix("--sugarclock-screenshot=")}) else {return}
        settingsUpdatePhase=phase
        if lastSettingsRefresh==nil {lastSettingsRefresh=Date().addingTimeInterval(-120)}
        settingsUpdateMessage=phase == .waiting ? "Waiting for your clock. You can keep editing.":""
    }
    func previewConnection(ready:Bool) {
        guard ProcessInfo.processInfo.environment["SUGARCLOCK_SCREENSHOT"] != nil || ProcessInfo.processInfo.arguments.contains(where:{$0.hasPrefix("--sugarclock-screenshot=")}) else {return}
        sessionReady=ready
        connectionState=ready ? "Connected":"Couldn't connect"
    }
    func previewSave(_ phase:SavePhase) {
        guard ProcessInfo.processInfo.environment["SUGARCLOCK_SCREENSHOT"] != nil || ProcessInfo.processInfo.arguments.contains(where:{$0.hasPrefix("--sugarclock-screenshot=")}),let selected else {return}
        saveReceipts[selected.id]=SaveReceipt(id:UUID(),clockID:selected.id,keys:["brightness"],phase:phase)
    }
    #endif
    func saveReceipt(for keys:Set<String>)->SaveReceipt? {
        guard let id=selected?.id,let receipt=saveReceipts[id],!receipt.keys.isDisjoint(with:keys) else {return nil}
        return receipt
    }

    @Published var busy=false
    @Published var checkingConnection=false
    @Published var reconnecting=false
    @Published var connectionState = "Not connected"
    @Published private(set) var sessionReady=false
    @Published private(set) var activeLink:ClockLink?
    let localNetwork:LocalClockNetwork?
    @Published private(set) var availability:[String:ClockAvailability]=[:]
    private var lastAvailabilitySweep:Date?
    var availabilitySweepInterval:TimeInterval=120
    /// Clocks found on Wi-Fi that are being added, keyed by synthetic peripheral ID.
    private var pendingLocalClocks:[UUID:LocalClockCandidate]=[:]
    /// How often a saved Wi-Fi address is rechecked while Bluetooth is pending.
    var localWatchInterval:UInt64=4_000_000_000
    var updatePollInterval:UInt64=2_000_000_000
    /// Whole firmware-watch lifetime, including connection recovery and reads.
    var updateWatchTimeout:UInt64=180_000_000_000
    @Published var operationTitle="Saving…"
    private var unconfirmedChange=false
    private var foreground=true
    private var automaticReconnect=true
    private var schemaIdentity:SchemaIdentity?
    private var schemaProgressIdentity:SchemaIdentity?
    private var schemaProgress=SchemaProgress()
    private struct WiFiTrial {
        let id:UUID
        let clockID:String
        let ssid:String
        let security:Int?
        let previousDetail:String?
        let sameSSID:Bool
        let generation:UInt32?
        var confirmed=false

        struct Superseded:Error {}
        func matches(_ reply:[String:Any]) throws -> Bool {
            guard let generation else {return reply["trial_id"]==nil}
            guard let value=reply["trial_id"] as? NSNumber, CFGetTypeID(value) != CFBooleanGetTypeID(),
                  let observed=value as? UInt32 else {return false}
            // A queued trial can still see its predecessor. A newer trial from
            // another setup client permanently replaces ours, even across wrap.
            if Int32(bitPattern:observed &- generation)>0 {throw Superseded()}
            return observed==generation
        }
    }
    private var wifiTrial:WiFiTrial?
    private var client:ClockRequesting? {
        didSet {lanTrialRequest?.cancel();wifiTrial=nil}
    }
    private var lanTrialRequest:Task<Void,Error>?
    private let transport:ClockConnectionTransport
    private let preferences:UserDefaults
    private let retryDelay:UInt64
    private var updateMonitor:Task<Void,Never>?
    private var updateWatchID:UUID?
    private var reconnectTask:Task<Void,Never>?
    private var hostSearch:Task<Void,Never>?
    private var upgradeCheck:Task<Void,Never>?
    private var lastUpgrade:Date?
    private var selectionRequest=UUID()
    private var healthTask:Task<Void,Never>?
    private var connectionSubscription:AnyCancellable?
    private var radioSubscription:AnyCancellable?
    @Published var updateMessage=""
    @Published private(set) var updatingClock=false
    init(enableBluetooth:Bool=true,loadSaved:Bool=true,transport:ClockConnectionTransport?=nil,
         preferences:UserDefaults = .standard,retryDelay:UInt64=2_000_000_000,localSettingsStore:LocalSettingsStore?=nil,
         localNetwork:LocalClockNetwork?=nil) {
        bluetooth=BluetoothTransport(enableRadio:enableBluetooth)
        self.localNetwork=localNetwork ?? (enableBluetooth ? LocalClockNetwork():nil)
        self.transport=transport ?? bluetooth
        self.preferences=preferences;self.retryDelay=retryDelay
        if let localSettingsStore {self.localSettingsStore=localSettingsStore}
        else if enableBluetooth {self.localSettingsStore=KeychainLocalSettingsStore()}
        else {self.localSettingsStore=MemoryLocalSettingsStore()}

        if loadSaved,let data=preferences.data(forKey:"clocks.v1"),let saved=try? JSONDecoder().decode([SavedClock].self,from:data) {
            clocks=saved
            // Warm up the only saved clock without choosing for a multi-clock household.
            selected=saved.count==1 ? saved.first:nil
        }
        if let selected {restoreLocalSettings(for:selected)}
        connectionSubscription=self.transport.connectionPublisher.dropFirst().removeDuplicates().sink { [weak self] connected in
            Task { @MainActor [weak self] in
                // A Bluetooth event says nothing about a session carried over Wi-Fi.
                guard let self,!connected,!self.transport.connected,self.activeLink?.host==nil else {return}
                self.sessionReady=false;self.client=nil;self.activeLink=nil
                if self.foreground,self.automaticReconnect,self.reconnectTask==nil,!self.busy,self.updateMonitor==nil {
                    self.startReconnect()
                }
            }
        }
        radioSubscription=self.transport.powerPublisher.dropFirst().removeDuplicates().sink { [weak self] powered in
            Task { @MainActor [weak self] in
                guard powered,let self,self.foreground,self.automaticReconnect else {return}
                self.startReconnect()
            }
        }
    }
    func setDraft(_ draft:SettingsDraft) {
        guard let selected,canEditSettingsDraft else {return}
        settingsDraft=draft;draftClockID=selected.id
        persistLocalSettings()
    }
    func discardSettingChange(_ key:String) {
        guard canEditSettingsDraft,settingsUpdatePhase == .idle else {return}
        let previous=settingsDraft,previousSubmission=submittedSettingsDraft
        settingsDraft.discardChange(key,settings:settings,fields:fields)
        // An uncertain submission stays as evidence, but an explicitly discarded
        // replacement must leave every persisted copy of that secret.
        if submittedSettingsDraft?.secrets[key] != nil {
            submittedSettingsDraft?.redactSubmittedSecret(key)
        }
        if persistLocalSettings() {settingsUpdateMessage="Local changes discarded."}
        else {
            settingsDraft=previous;submittedSettingsDraft=previousSubmission
            settingsUpdateMessage="Couldn’t discard the saved local change securely. Unlock your iPhone and try again."
        }
    }
    func discardSettingsChanges() {
        guard settingsUpdatePhase != .sending else {return}
        cancelSettingsUpdate()
        let previous=settingsDraft,previousSubmission=submittedSettingsDraft,previousRestoreFailure=localRestoreFailed
        settingsDraft=SettingsDraft(settings:settings,fields:fields)
        submittedSettingsDraft=nil;localRestoreFailed=false
        if persistLocalSettings() {settingsUpdateMessage="Local changes discarded."}
        else {
            settingsDraft=previous;submittedSettingsDraft=previousSubmission;localRestoreFailed=previousRestoreFailure
            settingsUpdateMessage="Couldn’t discard the saved local changes securely. Unlock your iPhone and try again."
        }
    }
    private func restoreLocalSettings(for clock:SavedClock) {
        settingsUpdateMessage="";draftStorageMessage=""
        settingsDurable=false;settingsDurabilityReported=true
        draftClockID=clock.id;settingsDraft=SettingsDraft();submittedSettingsDraft=nil;localRestoreFailed=false;localPersistenceFailed=false
        do {
            guard let snapshot=try localSettingsStore.load(clockID:clock.id) else {return}
            settings=try snapshot.settings();fields=try snapshot.fields()
            settingsDraft=snapshot.draft;lastSettingsRefresh=snapshot.lastSynced
            submittedSettingsDraft=snapshot.submittedDraft
            if let submitted=snapshot.submittedDraft {
                saveReceipts[clock.id]=SaveReceipt(id:UUID(),clockID:clock.id,keys:submitted.changed,phase:.unconfirmed)
                settingsUpdateMessage="An earlier update was not confirmed. Review the clock’s settings before updating again."
            }
            draftStorageMessage=""
        } catch {localRestoreFailed=true;draftStorageMessage="Couldn’t unlock this clock’s saved local changes. Unlock your iPhone and reopen the app."}
    }
    private func refreshLocalDraft() {
        guard let selected,hasLoadedSettings else {return}
        if localRestoreFailed,draftClockID==selected.id {
            do {
                if let snapshot=try localSettingsStore.load(clockID:selected.id) {
                    settingsDraft=snapshot.draft;submittedSettingsDraft=snapshot.submittedDraft
                }
                localRestoreFailed=false
            } catch {return} // Never overwrite a workspace we could not decrypt/read.
        }
        if draftClockID != selected.id {
            localRestoreFailed=false;draftClockID=selected.id;settingsDraft=SettingsDraft(settings:settings,fields:fields);submittedSettingsDraft=nil
        } else if settingsDraft.changed.isEmpty {
            settingsDraft=SettingsDraft(settings:settings,fields:fields)
        } else if settingsDurable {
            settingsDraft.reconcileConfirmedValues(settings:settings,fields:fields)
        }
        persistLocalSettings()
    }
    @discardableResult private func persistLocalSettings() -> Bool {
        guard let selected,draftClockID==selected.id,!localRestoreFailed,hasLoadedSettings,let synced=lastSettingsRefresh else {return false}
        do {
            let snapshot=try LocalSettingsSnapshot(settings:settings,fields:fields,draft:settingsDraft,lastSynced:synced,submittedDraft:submittedSettingsDraft)
            try localSettingsStore.save(snapshot,clockID:selected.id)
            draftStorageMessage="";localPersistenceFailed=false;return true
        } catch {
            localPersistenceFailed=true
            draftStorageMessage="Couldn’t save local changes securely. Keep this screen open and try again after unlocking your iPhone."
            return false
        }
    }
    func cancelSettingsUpdate() {
        guard settingsUpdatePhase == .waiting else {return}
        settingsUpdateTask?.cancel()
        settingsUpdateMessage="Update cancelled. Your local changes are kept."
    }
    func updateSettings(timeout:TimeInterval=90,pollDelay:UInt64=100_000_000) async {
        guard canRequestSettingsUpdate,let clock=selected else {return}
        let submitted=settingsDraft,requestID=UUID()
        settingsUpdateID=requestID;settingsUpdatePhase = .waiting
        settingsUpdateMessage="Waiting for your clock. You can keep editing."
        automaticReconnect=true;startReconnect()
        let task=Task { [self] in
            var ownsBusy=false
            let deadline=Task { @MainActor [weak self] in
                do {try await Task.sleep(nanoseconds:UInt64(max(0,min(timeout,90))*1_000_000_000))} catch {return}
                guard let self,self.settingsUpdateID==requestID,self.settingsUpdatePhase == .waiting else {return}
                self.settingsUpdateMessage="The clock didn’t reconnect in time. Your local changes are kept; tap Update clock to try again."
                self.settingsUpdateTask?.cancel()
            }
            defer {
                deadline.cancel()
                if ownsBusy {busy=false}
                settingsUpdatePhase = .idle;settingsUpdateTask=nil
                if !sessionReady {startReconnect()}
            }
            do {
                var preparedPatch:[String:Any]?
                while preparedPatch==nil {
                    while !readyForOperation {
                        try Task.checkCancellation()
                        guard foreground,selected?.id==clock.id,selected?.peripheral==clock.peripheral,updateMonitor==nil else {throw CancellationError()}
                        if !automaticReconnect,!reconnecting {throw ClockError.unavailable("Reconnect to the clock, then tap Update clock again.")}
                        try await Task.sleep(nanoseconds:pollDelay)
                    }
                    try Task.checkCancellation()
                    guard foreground,selected?.id==clock.id,selected?.peripheral==clock.peripheral else {throw CancellationError()}
                    busy=true;ownsBusy=true
                    settingsUpdateMessage="Checking the clock’s current settings…"
                    do {
                        try await refreshSettings()
                        try Task.checkCancellation()
                        guard foreground,selected?.id==clock.id,selected?.peripheral==clock.peripheral,
                              (hello["capabilities"] as? [String] ?? []).contains("settings.patch") else {throw ClockError.unavailable("Reconnect to compatible firmware before updating.")}
                        var remaining=submitted
                        if settingsDurable {remaining.reconcileConfirmedValues(settings:settings,fields:fields)}
                        let patch:[String:Any]=remaining.changed.isEmpty ? [:]:try remaining.validatedPatch(settings:settings,fields:fields)
                        let envelope=try JSONSerialization.data(withJSONObject:["v":1,"id":65535,"op":"settings.patch","patch":patch])
                        guard envelope.count<=min(Frame.maximum,hello["max_message"] as? Int ?? Frame.maximum) else {throw ClockError.oversized}
                        preparedPatch=patch
                    } catch {
                        try Task.checkCancellation()
                        guard Self.canRetryConnection(error) else {throw error}
                        // Read-only preparation can reconnect within the same
                        // deadline. This loop ends permanently before any write.
                        busy=false;ownsBusy=false;sessionReady=false;client=nil;closeLink()
                        settingsUpdateMessage="Waiting for your clock. Your update has not been sent."
                        startReconnect()
                    }
                }
                let patch=preparedPatch!
                guard !patch.isEmpty else {settingsUpdateMessage="These settings already match your clock.";return}
                let previousSubmission=submittedSettingsDraft
                submittedSettingsDraft=submitted
                guard persistLocalSettings() else {
                    submittedSettingsDraft=previousSubmission
                    throw ClockError.unavailable("Update not sent because your local changes could not be saved securely.")
                }
                try Task.checkCancellation()
                settingsUpdatePhase = .sending;deadline.cancel()
                settingsUpdateMessage="Updating clock…"
                busy=false;ownsBusy=false
                let saved=await save(patch,fromSettingsUpdate:true)
                if saved {settingsUpdateMessage="Updated on clock."}
                else if case .failed(let detail)=saveReceipts[clock.id]?.phase {
                    submittedSettingsDraft=nil;persistLocalSettings();settingsUpdateMessage=detail
                } else {settingsUpdateMessage="Update not confirmed. Your local changes are kept; check the saved settings before trying again."}
            } catch {
                if !(error is CancellationError) {
                    settingsUpdateMessage=error.localizedDescription
                    if Self.canRetryConnection(error) {sessionReady=false;client=nil;closeLink()}
                }
            }
        }
        settingsUpdateTask=task
        await task.value
    }
    static func isUncertainPersistence(_ error:Error)->Bool {
        if case ClockError.rejected(let detail)=error {return detail=="persistence_failed" || detail.hasPrefix("persistence_failed:")}
        return false
    }
    func remember() {
        if let data=try? JSONEncoder().encode(clocks) {preferences.set(data,forKey:"clocks.v1")}
        preferences.removeObject(forKey:"clock.selected") // Retire the old auto-open preference.
    }
    func resume() {
        foreground=true;automaticReconnect=true
        startReconnect()
        healthTask?.cancel()
        healthTask=Task { [weak self] in
            while !Task.isCancelled {
                do {try await Task.sleep(nanoseconds:20_000_000_000)} catch {return}
                guard let self,self.foreground else {return}
                await self.checkConnection()
            }
        }
    }
    func suspend() {
        foreground=false;automaticReconnect=false
        healthTask?.cancel();healthTask=nil
        stopReconnecting()
        // Keep the selected device and in-memory drafts when leaving the app.
        connectionState="Not connected"
    }
    private func startReconnect() {
        guard foreground,automaticReconnect,updateMonitor==nil,!busy,reconnectTask==nil,!sessionReady,
              let selected,canAttemptConnection else {return}
        launchConnection(selected.peripheral)
    }
    private func launchConnection(_ id:UUID) {
        // Saved clocks recover for as long as the app is in the foreground. A new
        // clock must return control if its pairing window closes or it goes away.
        let addingNewClock = !clocks.contains(where:{$0.peripheral==id})
        reconnecting=true;busy=true;message="";sessionReady=false
        connectionState="Connecting…"
        reconnectTask=Task {
            defer {
                self.busy=false;self.reconnecting=false;self.reconnectTask=nil
                if Task.isCancelled {self.startReconnect()}
            }
            var failures=0
            while !Task.isCancelled {
                do {
                    try Task.checkCancellation()
                    guard self.foreground else {throw CancellationError()}
                    if failures>0 {
                        self.connectionState=self.transport.isPoweredOn || self.localNetwork==nil ? "Waiting for clock…":"Waiting for clock on Wi-Fi…"
                        try await Task.sleep(nanoseconds:SessionPolicy.retryDelay(afterFailures:failures,base:self.retryDelay))
                    }
                    try await self.establish(id)
                    self.connectionState="Connected";self.sessionReady=true
                    self.message=self.unconfirmedChange ? "Reconnected. Review the saved settings before retrying your change." : ""
                    self.preferLocalNetwork()
                    return
                } catch {
                    self.closeLink();self.client=nil;self.sessionReady=false
                    if Task.isCancelled || !self.foreground {return}
                    if !self.canAttemptConnection {
                        self.finishPendingAsUnconfirmed()
                        self.connectionState=self.transport.availabilityMessage
                        return
                    }
                    // Only connection/read operations are retried, never a save or command.
                    if !Self.canRetryConnection(error) {
                        self.automaticReconnect=false
                        self.finishPendingAsUnconfirmed()
                        self.connectionState="Couldn't connect"
                        self.message=Self.connectionErrorMessage(error)
                        return
                    }
                    failures=min(failures+1,5)
                    if addingNewClock,failures>=SessionPolicy.newClockMaximumAttempts {
                        self.automaticReconnect=false
                        self.pendingLocalClocks[id]=nil
                        self.connectionState="Couldn’t finish adding clock"
                        self.message=LocalClockIdentity.isLocalOnly(id)
                            ? "Couldn’t reach this clock on Wi-Fi. Check that your iPhone is on the same network as the clock, then try again."
                            : "Move closer, hold the clock’s middle button for 3 seconds, then release and tap it to try again. If it was already added, open it from My Clocks."
                        return
                    }
                    if failures==3,self.localNetwork != nil {
                        self.message="Still looking for your clock. Check that it’s powered on and that your iPhone is on the same Wi-Fi, or nearby with Bluetooth on."
                    }
                }
            }
        }
    }
    static func canRetryConnection(_ error:Error)->Bool {
        if let error=error as? ClockError {
            switch error {
            case .disconnected,.timeout: return true
            default:return false
            }
        }
        let native=error as NSError
        guard native.domain == CBErrorDomain else {return false}
        return [CBError.connectionTimeout, .peripheralDisconnected, .connectionFailed, .connectionLimitReached, .unknown]
            .contains { $0.rawValue==native.code }
    }
    static func connectionErrorMessage(_ error:Error)->String {
        let native=error as NSError
        if native.domain==CBErrorDomain {
            switch native.code {
            case CBError.peerRemovedPairingInformation.rawValue:
                return "Pairing has changed. Forget SugarClock in iPhone Bluetooth Settings, then hold the clock’s middle button for 3 seconds and pair again."
            case CBError.encryptionTimedOut.rawValue:
                return "Pairing timed out. Open the clock’s pairing window and retry with its displayed code."
            case CBError.tooManyLEPairedDevices.rawValue:
                return "Bluetooth pairing storage is full. See Help for replacing a phone."
            default:break
            }
        }
        return error.localizedDescription
    }
    func connect(_ id:UUID) async {
        guard updateMonitor==nil,settingsUpdatePhase != .sending else {return}
        if selected?.peripheral != id,let pending=settingsUpdateTask {
            cancelSettingsUpdate();await pending.value
        }
        if selected?.peripheral==id,let task=reconnectTask,!task.isCancelled {await task.value;return}
        guard canChooseAnotherClock else {return}
        let request=UUID();selectionRequest=request
        if let task=reconnectTask {
            // Drain the old read-only session before giving the shared transport
            // to the next clock. Its cleanup must not close the new connection.
            automaticReconnect=false;task.cancel();closeLink()
            await task.value
            guard selectionRequest==request,foreground,updateMonitor==nil else {return}
        }
        guard !busy else {return}
        automaticReconnect=true
        if selected?.peripheral != id {
            finishPendingAsUnconfirmed();pendingSave=nil;lastSettingsRefresh=nil;lastStatusRefresh=nil
            sessionReady=false;unconfirmedChange=false;settingsDurable=false;settingsDurabilityReported=true
            selected=clocks.first(where:{$0.peripheral==id})
            settings=[:];status=[:];hello=[:];fields=[];schemaIdentity=nil;networks=[];wifiScanMessage=""
            settingsDraft=SettingsDraft();draftClockID=nil;submittedSettingsDraft=nil;localRestoreFailed=false;localPersistenceFailed=false
            settingsUpdateMessage="";draftStorageMessage=""
            if let selected {restoreLocalSettings(for:selected)}
        }
        if sessionReady,linkConnected,selected?.peripheral==id {return}
        launchConnection(id)
        await reconnectTask?.value
    }
    private func establish(_ id:UUID) async throws {
        if let (local,greeting)=try await connectToKnownLocalHost(id) {
            try await adopt(local,greeting:greeting,peripheral:id,link:.localNetwork(local.host))
            return
        }
        // A clock added over Wi-Fi has no Bluetooth identity to connect to.
        let bluetoothPossible = !LocalClockIdentity.isLocalOnly(id) && transport.isPoweredOn
        // A new Bluetooth clock has no verified identity to search for on the
        // LAN yet. Its pairing errors and bounded setup retries still apply.
        let hasLocalIdentity=clocks.contains(where:{$0.peripheral==id}) || pendingLocalClocks[id] != nil
        guard let localNetwork,hasLocalIdentity else {
            guard bluetoothPossible else {throw ClockError.timeout}
            let route=try await connectBluetooth(id)
            try await adopt(route.client,greeting:route.greeting,peripheral:id,link:route.link)
            return
        }
        guard bluetoothPossible else {
            connectionState="Looking for your clock on Wi-Fi…"
            guard let (local,greeting)=try await searchLocalNetwork(id,network:localNetwork) else {throw ClockError.timeout}
            try await adopt(local,greeting:greeting,peripheral:id,link:.localNetwork(local.host))
            return
        }
        // A pending Bluetooth connection can wait up to a minute for a clock that
        // is not advertising, so search Wi-Fi alongside it rather than before it.
        // The search outlives this attempt: if Bluetooth answers first, a clock
        // found on Wi-Fi afterwards still moves to the better link.
        searchForLocalHost(id,network:localNetwork)
        let interval=localWatchInterval
        let route=try await withThrowingTaskGroup(of:EstablishedRoute?.self) {group in
            group.addTask { @MainActor in
                var failures=0
                while true {
                    do {return try await self.connectBluetooth(id)} catch {
                        try Task.checkCancellation()
                        // Failure of this radio says nothing about Wi-Fi. Keep
                        // identity-checked LAN recovery alive after pairing errors,
                        // and retry transient Bluetooth failures independently.
                        self.transport.close()
                        self.connectionState="Looking for your clock on Wi-Fi…"
                        // A powered-off radio reports unavailable on its next
                        // attempt; it must still recover when Bluetooth returns.
                        guard Self.canRetryConnection(error) || !self.transport.isPoweredOn else {return nil}
                        failures=min(failures+1,5)
                        try await Task.sleep(nanoseconds:SessionPolicy.retryDelay(afterFailures:failures,base:self.retryDelay))
                    }
                }
            }
            group.addTask {
                while true {
                    try await Task.sleep(nanoseconds:interval)
                    if let (client,greeting)=try await self.connectToKnownLocalHost(id,quiet:true) {
                        return EstablishedRoute(client:client,greeting:greeting,link:.localNetwork(client.host))
                    }
                    // Still no address: search again (rate-limited) in case the
                    // clock joined Wi-Fi after this attempt began.
                    await self.searchForLocalHost(id,network:localNetwork)
                }
            }
            defer {group.cancelAll()}
            while let result=try await group.next() {
                if let route=result {return route}
            }
            throw ClockError.timeout
        }
        try Task.checkCancellation()
        if route.link.host != nil {transport.close()}
        try await adopt(route.client,greeting:route.greeting,peripheral:id,link:route.link)
    }
    private func connectBluetooth(_ id:UUID) async throws -> EstablishedRoute {
        connectionState="Connecting over Bluetooth…"
        transport.operationTimeout=45
        try await transport.connect(id:id)
        try Task.checkCancellation()
        connectionState="Verifying clock…"
        let next=ClockClient(transport:transport)
        let greeting=try await next.request("hello")
        try Task.checkCancellation()
        // Pairing may need 45 seconds; subsequent reads fail promptly on a stale link.
        next.requestTimeout=15;transport.operationTimeout=15
        return EstablishedRoute(client:next,greeting:greeting,link:.bluetooth)
    }
    /// The saved (or just-discovered) address answers within a second when the
    /// iPhone shares the clock's network, and fails fast otherwise.
    private func connectToKnownLocalHost(_ id:UUID,quiet:Bool=false) async throws -> (LocalNetworkClockClient,[String:Any])? {
        guard let localNetwork else {return nil}
        let saved=clocks.first(where:{$0.peripheral==id}),pending=pendingLocalClocks[id]
        var tried:Set<String>=[]
        for host in [saved?.host,pending?.host].compactMap({$0}) where tried.insert(host).inserted {
            try Task.checkCancellation()
            if !quiet {connectionState="Connecting over Wi-Fi…"}
            if let found=await localNetwork.connect(host:host,expecting:saved?.id ?? pending?.identity) {return found}
        }
        return nil
    }
    private func searchForLocalHost(_ id:UUID,network:LocalClockNetwork) {
        guard hostSearch==nil,network.shouldSweep(),
              let expected=clocks.first(where:{$0.peripheral==id})?.id ?? pendingLocalClocks[id]?.identity else {return}
        hostSearch=Task { [weak self] in
            let found=await network.discover()
            guard let self,!Task.isCancelled else {return}
            self.hostSearch=nil
            self.rememberLocalHosts(found)
            if found.contains(where:{$0.identity==expected}) {self.preferLocalNetwork()}
        }
    }
    /// Move an idle Bluetooth session to Wi-Fi once the clock's address is known
    /// and answering: a quiet reconnect, never during a save, command or update.
    private func preferLocalNetwork() {
        guard let localNetwork,upgradeCheck==nil,activeLink == .bluetooth,let clock=selected,let host=clock.host,
              lastUpgrade.map({Date().timeIntervalSince($0)>=60}) ?? true else {return}
        upgradeCheck=Task { [weak self] in
            let reachable=await localNetwork.connect(host:host,expecting:clock.id) != nil
            guard let self,!Task.isCancelled else {return}
            self.upgradeCheck=nil
            if reachable {self.upgradeIfIdle(clock:clock,host:host)}
        }
    }
    private func upgradeIfIdle(clock:SavedClock,host:String) {
        guard selected?.id==clock.id,selected?.host==host,activeLink == .bluetooth,sessionReady,!busy,
              pendingSave==nil,settingsUpdateTask==nil,updateMonitor==nil else {return}
        // At most once a minute, so a flapping Wi-Fi cannot bounce the session.
        lastUpgrade=Date()
        sessionReady=false;client=nil;closeLink()
        startReconnect()
    }
    /// Rate-limited subnet search for this clock's identity, covering a first
    /// Wi-Fi connection and DHCP address changes.
    private func searchLocalNetwork(_ id:UUID,network:LocalClockNetwork) async throws -> (LocalNetworkClockClient,[String:Any])? {
        guard let expected=clocks.first(where:{$0.peripheral==id})?.id ?? pendingLocalClocks[id]?.identity,
              network.shouldSweep() else {return nil}
        let found=await network.discover()
        try Task.checkCancellation()
        rememberLocalHosts(found)
        guard let match=found.first(where:{$0.identity==expected}) else {return nil}
        return await network.connect(host:match.host,expecting:expected)
    }
    private func adopt(_ next:ClockRequesting,greeting:[String:Any],peripheral id:UUID,link:ClockLink) async throws {
        guard let identity=greeting["device_id"] as? String,
              let caps=greeting["capabilities"] as? [String],caps.contains("settings.patch") else {
            throw ClockError.unavailable("This clock needs companion-compatible firmware.")
        }
        if let known=clocks.first(where:{$0.peripheral==id}),known.id != identity {
            throw ClockError.unavailable("This clock's identity changed. Remove it from My Clocks and add it again.")
        }
        let greetedIdentity=SchemaIdentity(greeting)
        let needsStatus=status.isEmpty || greetedIdentity==nil || SchemaIdentity(hello) != greetedIdentity
        if selected?.id != identity {settings=[:];status=[:];fields=[];schemaIdentity=nil;lastSettingsRefresh=nil;lastStatusRefresh=nil}
        let clockDeviceName=LocalClockIdentity.normalizedDeviceName(greeting["device_name"] as? String)
        let saved=clocks.first(where:{$0.id==identity}) ?? SavedClock(id:identity,peripheral:id,nickname:clockDeviceName ?? (greeting["name"] as? String) ?? "SugarClock")
        let host=link.host ?? saved.host
        selected=SavedClock(id:identity,peripheral:id,nickname:saved.nickname,host:host)
        // A saved clock found under a new peripheral ID keeps its workspace.
        if draftClockID != identity,let selected {restoreLocalSettings(for:selected)}
        client=next;hello=greeting;activeLink=link
        connectionState="Loading settings…"
        try await refreshSettings()
        // Reconnection needs current configuration and bounds, not a second
        // status snapshot. Keep the last timestamped status until the health
        // check (or an explicit refresh), leaving more of each BLE window usable.
        if needsStatus {try await refreshStatus()}
        try await loadSchema(greeting,client:next)
        try Task.checkCancellation()
        // Hello proves identity, not a completed addition. Keep an incomplete
        // clock out of the durable library so retry or app relaunch cannot turn
        // its bounded setup into endless saved-clock recovery. Existing entries
        // (including nickname and old peripheral ID) survive failed reconnects.
        // A local rename can replace selected with the older library record
        // while reads await. Commit the identity/peripheral verified by this
        // attempt, retaining the latest user-chosen name without that old ID.
        let existingNickname=clocks.first(where:{$0.id==identity})?.nickname
            ?? (selected?.id==identity ? selected?.nickname:nil) ?? saved.nickname
        let reportedName=LocalClockIdentity.normalizedDeviceName(settings["device_name"] as? String) ?? clockDeviceName
        let hasPendingRename=draftClockID==identity && settingsDraft.changed.contains("device_name")
        let renamedDuringAdopt=existingNickname != saved.nickname
        let nickname=(!hasPendingRename && !renamedDuringAdopt ? reportedName:nil) ?? existingNickname
        let confirmed=SavedClock(id:identity,peripheral:id,nickname:nickname,host:host)
        selected=confirmed
        if let index=clocks.firstIndex(where:{$0.id==identity}) {clocks[index]=confirmed}
        else {clocks.append(confirmed)}
        pendingLocalClocks[id]=nil
        remember()
        refreshLocalDraft()
    }
    /// Keep saved clocks' Wi-Fi addresses (and default nicknames) current whenever a search sees them.
    func rememberLocalHosts(_ found:[LocalClockCandidate]) {
        var changed=false
        for candidate in found {
            guard let index=clocks.firstIndex(where:{$0.id==candidate.identity}) else {continue}
            if clocks[index].host != candidate.host {
                clocks[index].host=candidate.host;changed=true
                if selected?.id==candidate.identity {selected?.host=candidate.host}
            }
            if let deviceName=candidate.deviceName,
               clocks[index].nickname==candidate.name || clocks[index].nickname=="SugarClock" {
                clocks[index].nickname=deviceName;changed=true
                if selected?.id==candidate.identity {selected?.nickname=deviceName}
            }
        }
        if changed {remember()}
    }
    /// Checks every clock except the open one at its saved Wi-Fi address. A
    /// clock missing from its address (new, or moved by DHCP) gets a subnet
    /// search at most every two minutes. The open clock's session is untouched.
    func refreshAvailability() async {
        guard foreground,let localNetwork else {return}
        let others=clocks.filter {$0.id != selected?.id}
        for clock in others where availability[clock.id]==nil {availability[clock.id] = .checking}
        func check(_ clocks:[SavedClock]) async -> [String:String] {
            await withTaskGroup(of:(String,String?).self) {group in
                for clock in clocks {
                    group.addTask {
                        guard let host=clock.host,await localNetwork.isAvailable(host:host,identity:clock.id) else {return (clock.id,nil)}
                        return (clock.id,host)
                    }
                }
                var found:[String:String]=[:]
                for await (id,host) in group {if let host {found[id]=host}}
                return found
            }
        }
        var found=await check(others)
        let missing=others.filter {found[$0.id]==nil}
        if !missing.isEmpty,hostSearch==nil,localNetwork.shouldSweep(),
           lastAvailabilitySweep.map({Date().timeIntervalSince($0)>=availabilitySweepInterval}) ?? true {
            lastAvailabilitySweep=Date()
            let candidates=await localNetwork.discover()
            rememberLocalHosts(candidates)
            for candidate in candidates where missing.contains(where:{$0.id==candidate.identity}) {found[candidate.identity]=candidate.host}
        }
        guard !Task.isCancelled else {return}
        var next:[String:ClockAvailability]=[:]
        for clock in clocks where clock.id != selected?.id {
            // A clock added or closed during the check waits for the next one.
            next[clock.id]=others.contains(where:{$0.id==clock.id}) ? found[clock.id].map {.onWiFi($0)} ?? .notFound:availability[clock.id]
        }
        availability=next
    }
    /// Adds a clock found on Wi-Fi. No pairing: the clock's web API is already
    /// open to devices on its network, the same access its admin page uses.
    func addLocalClock(_ candidate:LocalClockCandidate) async {
        if let existing=clocks.first(where:{$0.id==candidate.identity}) {
            rememberLocalHosts([candidate]);await connect(existing.peripheral);return
        }
        guard let id=candidate.peripheralID else {return}
        pendingLocalClocks[id]=candidate
        await connect(id)
    }
    func checkConnection() async {
        guard foreground,!busy,settingsUpdateTask==nil,reconnectTask==nil,updateMonitor==nil,sessionReady,client != nil else {return}
        busy=true;checkingConnection=true
        defer {busy=false;checkingConnection=false;if !sessionReady {startReconnect()}}
        do {
            try await refreshStatus()
        } catch {
            sessionReady=false;self.client=nil;closeLink()
        }
    }
    private func loadSchema(_ hello:[String:Any],client:ClockRequesting) async throws {
        let identity=SchemaIdentity(hello)
        guard (hello["capabilities"] as? [String] ?? []).contains("schema") else {fields=[];schemaIdentity=nil;return}
        if let identity,!fields.isEmpty,schemaIdentity==identity {return}
        let cache=SchemaCache(preferences:preferences)
        if let identity,let cached=cache.read(identity) {
            fields=cached;schemaIdentity=identity;return
        }
        // Keep complete cached fields available for local editing while fresh
        // bounds load. The session cannot send until the new schema completes;
        // partially loaded pages are never exposed or treated as verified.
        schemaIdentity=nil
        if identity==nil || schemaProgressIdentity != identity {
            schemaProgress=SchemaProgress();schemaProgressIdentity=identity
        }
        let loaded=try await client.schema(progress:schemaProgress)
        try Task.checkCancellation()
        fields=loaded;schemaIdentity=identity
        if let identity {cache.store(loaded,identity:identity)}
    }
    private func refreshSettings() async throws {
        guard let client else {throw ClockError.disconnected}
        refreshingSettings=true;defer {refreshingSettings=false}
        let response=try await client.request("settings.get")
        guard let loaded=response["settings"] as? [String:Any] else {throw ClockError.malformed}
        try Task.checkCancellation()
        publishSettings(loaded,response:response)
    }
    private func publishSettings(_ loaded:[String:Any],response:[String:Any]) {
        settings=loaded;lastSettingsRefresh=Date();settingsDurable=response["saved"] as? Bool == true
        settingsDurabilityReported=response["durability_reported"] as? Bool ?? true
        verifyPendingSave(loaded,durable:settingsDurable,durabilityReported:settingsDurabilityReported)
        if !reconnecting {
            refreshLocalDraft()
            if let clockID=selected?.id,
               let reportedName=LocalClockIdentity.normalizedDeviceName(loaded["device_name"] as? String),
               !(draftClockID==clockID && settingsDraft.changed.contains("device_name")),
               let index=clocks.firstIndex(where:{$0.id==clockID}),clocks[index].nickname != reportedName {
                clocks[index].nickname=reportedName;selected=clocks[index];remember()
            }
        }
    }
    func refresh() async throws {
        try await refreshSettings()
        try await refreshStatus()
    }
    private func refreshStatus() async throws {
        guard let client else {throw ClockError.disconnected}
        let loadedStatus=try await client.request("status.get")["status"] as? [String:Any] ?? [:]
        try Task.checkCancellation()
        status=loadedStatus;lastStatusRefresh=Date()
    }
    private func verifyPendingSave(_ loaded:[String:Any],durable:Bool,durabilityReported:Bool=true) {
        guard let pending=pendingSave,pending.clockID==selected?.id,
              saveReceipts[pending.clockID]?.id==pending.receiptID else {return}
        // Matching live values alone do not prove that the clock committed them.
        // Keep read-only verification possible if its storage recovery is pending.
        // Legacy Wi-Fi firmware (e.g., 0.2.18) predates `configuration_saved` in
        // GET /api/config; confirm only when POST /api/config returned 200 OK
        // (`acknowledged`) and the immediate readback matches every written key.
        let legacyAcknowledged = !durabilityReported && pending.acknowledged
        guard durable || legacyAcknowledged else {
            saveReceipts[pending.clockID]?.phase = .unconfirmed
            return
        }
        let matches=pending.expected.allSatisfy {key,value in
            guard let actual=loaded[key] else {return false}
            return (value as? NSObject)?.isEqual(actual) == true
        }
        // Secret values are never read back. Their configured flags only establish
        // success when the clock also acknowledged the original mutation.
        if matches, pending.acknowledged || !pending.containsSecrets {
            saveReceipts[pending.clockID]?.phase = .saved(Date())
            if settingsUpdatePhase == .idle, !settingsUpdateMessage.isEmpty {
                settingsUpdateMessage = "Updated on clock."
            }
            if draftClockID==pending.clockID,let submitted=submittedSettingsDraft {
                settingsDraft.confirm(submitted:submitted,settings:loaded,fields:fields)
                submittedSettingsDraft=nil
                persistLocalSettings()
            }
            pendingSave=nil
        } else {
            saveReceipts[pending.clockID]?.phase = pending.acknowledged
                ? .failed("The clock's saved values differ. Review your changes.") : .unconfirmed
            pendingSave=nil
        }
    }
    private func finishPendingAsUnconfirmed() {
        guard let pending=pendingSave else {return}
        if saveReceipts[pending.clockID]?.id==pending.receiptID {
            saveReceipts[pending.clockID]?.phase = .unconfirmed
        }
    }
    private var readyForOperation:Bool {sessionReady && linkConnected && !busy && updateMonitor==nil}
    /// Wi-Fi requests are independent; the session is up while they succeed.
    private var linkConnected:Bool {activeLink?.host != nil || transport.connected}
    /// Both radios are candidates whenever local-network discovery is available.
    private var canAttemptConnection:Bool {transport.isPoweredOn || localNetwork != nil}
    private func closeLink() {transport.close();activeLink=nil}
    var canSend:Bool {readyForOperation && settingsUpdatePhase == .idle}
    var canChooseAnotherClock:Bool {updateMonitor==nil && !updatingClock && settingsUpdatePhase != .sending && !localPersistenceFailed && (!busy || reconnecting || settingsUpdatePhase == .waiting)}
    /// Add Clock owns discovery; an unrelated saved clock must not monopolize it.
    func prepareToAddClock() async -> Bool {
        guard canChooseAnotherClock else {return false}
        if let updating=settingsUpdateTask {cancelSettingsUpdate();await updating.value}
        let pending=reconnectTask
        stopReconnecting()
        let request=selectionRequest
        await pending?.value
        guard selectionRequest==request,foreground,!Task.isCancelled,!busy,updateMonitor==nil else {return false}
        disconnect()
        return true
    }
    func cancelConnection() {
        guard updateMonitor==nil,reconnectTask != nil else {return}
        stopReconnecting()
    }
    private func cancelLocalUpgrade() {
        hostSearch?.cancel();hostSearch=nil
        upgradeCheck?.cancel();upgradeCheck=nil
    }
    func stopReconnecting() {
        cancelSettingsUpdate()
        selectionRequest=UUID()
        automaticReconnect=false;reconnectTask?.cancel();updateMonitor?.cancel()
        cancelLocalUpgrade()
        finishPendingAsUnconfirmed()
        closeLink();client=nil;sessionReady=false
        connectionState="Not connected";message=""
    }
    func retrySelected() async {
        guard updateMonitor==nil else {return}
        if let task=reconnectTask {task.cancel();closeLink();await task.value}
        if let selected {await connect(selected.peripheral)}
    }
    func perform(_ action: @escaping () async throws -> Void) async {
        guard canSend else {return};busy=true;message="";unconfirmedChange=false
        defer {busy=false;if !sessionReady {startReconnect()}}
        do {try await action()} catch {
            if !foreground || Task.isCancelled {return}
            message=error.localizedDescription
            if Self.canRetryConnection(error) {
                unconfirmedChange=true
                message="Connection interrupted. Check saved settings before trying your change again."
                sessionReady=false;client=nil;closeLink()
            }
        }
    }
    @discardableResult func save(_ patch:[String:Any],fromSettingsUpdate:Bool=false) async -> Bool {
        guard let clock=selected,!patch.isEmpty,readyForOperation,(settingsUpdatePhase == .idle || fromSettingsUpdate),let client else {return false}
        let receipt=SaveReceipt(id:UUID(),clockID:clock.id,keys:Set(patch.keys),phase:.saving)
        saveReceipts[clock.id]=receipt
        pendingSave=nil;busy=true;operationTitle="Saving…";message=""
        defer {busy=false;if !sessionReady {startReconnect()}}
        let secretKeys=Set(fields.filter {$0["type"] as? String=="secret"}.compactMap {$0["key"] as? String})
        var expected:[String:Any]=[:]
        for (key,value) in patch {
            if secretKeys.contains(key) {expected[key+"_configured"] = !(value is NSNull) && (value as? String != "")}
            else {expected[key]=value}
        }
        var acknowledged=false
        do {
            try await client.save(patch)
            acknowledged=true
            pendingSave=PendingSave(receiptID:receipt.id,clockID:clock.id,expected:expected,acknowledged:true,containsSecrets:!secretKeys.isDisjoint(with:patch.keys))
            saveReceipts[clock.id]?.phase = .checking
            // A status/glucose refresh is unrelated to whether settings were saved.
            // Over local Wi-Fi, retry a transient read-only readback drop before
            // treating an already-acknowledged save as unconfirmed.
            let readbackAttempts = activeLink?.host != nil ? 3 : 1
            for attempt in 1...readbackAttempts {
                do {
                    try await refreshSettings()
                    break
                } catch {
                    if attempt < readbackAttempts, Self.canRetryConnection(error), foreground, !Task.isCancelled {
                        try? await Task.sleep(for: .milliseconds(350))
                        continue
                    }
                    throw error
                }
            }
            if case .saved = saveReceipts[clock.id]?.phase {return true}
            return false
        } catch {
            if Self.canRetryConnection(error) || Self.isUncertainPersistence(error) || !foreground || error is CancellationError {
                pendingSave=PendingSave(receiptID:receipt.id,clockID:clock.id,expected:expected,acknowledged:acknowledged,containsSecrets:!secretKeys.isDisjoint(with:patch.keys))
                // Recovery may continue while the clock is out of range. The save's
                // outcome is already unknown; do not leave a checking spinner up.
                saveReceipts[clock.id]?.phase = .unconfirmed
                sessionReady=false;self.client=nil;closeLink()
            } else {
                saveReceipts[clock.id]?.phase = .failed(error.localizedDescription)
            }
            return false
        }
    }
    // Closing Bluetooth interrupts its requests. LAN requests are independent:
    // cancel the in-flight Join on session loss, even during the identity GET
    // that precedes the credential POST. The caller still owns the busy flag.
    private func runTrialRequest(on client:ClockRequesting,
                                 _ action:@escaping @MainActor () async throws -> Void) async throws {
        try Task.checkCancellation()
        guard self.client === client else {return}
        guard activeLink?.host != nil else {try await action();return}
        let request=Task {
            try Task.checkCancellation()
            try await action()
        }
        lanTrialRequest=request
        defer {lanTrialRequest=nil}
        let result=await withTaskCancellationHandler {
            await request.result
        } onCancel: {request.cancel()}
        // A disconnected session no longer owns error reporting or reconnects.
        if self.client === client {try result.get()}
    }

    /// Bind onboarding to a fresh acknowledgement on this client. Never keep the credential patch.
    @discardableResult func startWiFiTrial(_ patch:[String:Any]) async -> UUID? {
        guard canSend, !Task.isCancelled, let client, let clock=selected, let ssid=patch["wifi_ssid"] as? String, !ssid.isEmpty else {return nil}
        let id=UUID()
        let previousDetail=status["trial"] as? String=="connected" ? status["trial_detail"] as? String:nil
        let sameSSID=settings["wifi_ssid"] as? String==ssid
        let bluetooth=activeLink == .bluetooth
        // A late search or greeting from the previous network could replace
        // this trial's Bluetooth client while it verifies its new address.
        if bluetooth {cancelLocalUpgrade()}
        wifiTrial=nil
        operationTitle="Updating clock…"
        let submit:@MainActor () async throws -> Void = {
            try Task.checkCancellation()
            var fields:[String:Any]=["patch":patch]
            if bluetooth {fields["trial_only"]=true}
            let result=try await client.request("wifi.trial",fields:fields)
            guard let state=result["state"] as? String, state=="queued" || state=="applied" else {
                throw ClockError.rejected("The clock rejected the Wi-Fi request.")
            }
            guard !Task.isCancelled, self.client === client else {return}
            let trial=WiFiTrial(id:id,clockID:clock.id,ssid:ssid,security:patch["wifi_security"] as? Int,
                                previousDetail:previousDetail,sameSSID:sameSSID,generation:result["trial_id"] as? UInt32)
            guard try trial.matches(result), self.selected?.id==clock.id else {throw ClockError.malformed}
            // Older firmware ignores trial_only. Keep its initial refresh, but
            // never use that first snapshot as confirmation of a fresh trial.
            if trial.generation==nil {try await self.refreshLegacyTrial(trial,client:client)}
            guard !Task.isCancelled, self.client === client, self.sessionReady, self.linkConnected else {return}
            self.wifiTrial=trial
        }
        await perform {try await self.runTrialRequest(on:client,submit)}
        return wifiTrial?.id==id && !Task.isCancelled ? id:nil
    }

    enum WiFiTrialResult:Equatable {case joined, failed(String), unconfirmed}

    private func currentTrial(_ trial:WiFiTrial) -> Bool {
        !Task.isCancelled && wifiTrial?.id==trial.id && selected?.id==trial.clockID && sessionReady && linkConnected
    }

    // Stage both BLE replies on the original connection. A dropped status read
    // must not leave half a refresh in the model or local draft.
    private func readTrialSnapshot(_ trial:WiFiTrial,client:ClockRequesting) async throws
        -> (read:[String:Any],loaded:[String:Any],snapshot:[String:Any]) {
        let read=try await client.request("settings.get")
        try Task.checkCancellation()
        guard self.client === client, selected?.id==trial.clockID, sessionReady, linkConnected,
              read["state"] as? String=="applied", let loaded=read["settings"] as? [String:Any] else {throw ClockError.malformed}
        // Wi-Fi metadata isn't in the editable schema. Require both the original
        // settings keys and all advertised fields, including secret presence flags.
        let required=fields.compactMap { field -> String? in
            guard let key=field["key"] as? String else {return nil}
            return field["type"] as? String=="secret" ? key+"_configured":key
        }
        guard Set(settings.keys).union(required).allSatisfy({loaded[$0] != nil && !(loaded[$0] is NSNull)}) else {throw ClockError.malformed}
        let full=try await client.request("status.get",fields:trial.generation==nil ? [:]:["trial_only":false])
        try Task.checkCancellation()
        guard self.client === client, selected?.id==trial.clockID, sessionReady, linkConnected,
              full["state"] as? String=="applied", let snapshot=full["status"] as? [String:Any],
              try trial.matches(snapshot) else {throw ClockError.malformed}
        // Older clocks can omit optional diagnostics. A trial-only reply must
        // never replace the full status snapshot.
        if status["ota"] != nil, !(snapshot["ota"] is [String:Any]) {throw ClockError.malformed}
        return (read,loaded,snapshot)
    }

    private func refreshLegacyTrial(_ trial:WiFiTrial,client:ClockRequesting) async throws {
        guard activeLink == .bluetooth else {try await refresh();return}
        let (read,loaded,snapshot)=try await readTrialSnapshot(trial,client:client)
        publishSettings(loaded,response:read)
        status=snapshot;lastStatusRefresh=Date()
    }

    private func readJoinedWiFi(_ trial:WiFiTrial,client:ClockRequesting) async throws -> WiFiTrialResult? {
        let (read,loaded,snapshot)=try await readTrialSnapshot(trial,client:client)
        guard currentTrial(trial), let state=snapshot["trial"] as? String else {return nil}
        if state.hasPrefix("failed") {return .failed(snapshot["trial_detail"] as? String ?? "")}
        func confirmed(_ value:Any?) -> Bool {
            guard let flag=value as? NSNumber, CFGetTypeID(flag)==CFBooleanGetTypeID() else {return false}
            return flag.boolValue
        }
        guard state=="connected" || state=="succeeded", snapshot["wifi"] as? String=="CONNECTED",
              confirmed(read["saved"]), confirmed(snapshot["network_saved"]), confirmed(snapshot["configuration_saved"]),
              let ssid=loaded["wifi_ssid"] as? String, ssid.utf8.elementsEqual(trial.ssid.utf8),
              trial.security==nil || loaded["wifi_security"] as? Int==trial.security,
              status.keys.allSatisfy({snapshot[$0] != nil}), snapshot["ota"] is [String:Any] else {return nil}
        publishSettings(loaded,response:read)
        status=snapshot;lastStatusRefresh=Date()
        return .joined
    }

    func waitForWiFiTrial(_ id:UUID, sleep:(Duration) async throws -> Void = {try await Task.sleep(for:$0)}) async -> WiFiTrialResult {
        guard let trial=wifiTrial, trial.id==id, !trial.confirmed, let client, canSend else {return .unconfirmed}
        busy=true
        defer {busy=false;if !sessionReady {startReconnect()}}
        let result=await pollWiFiTrial(trial,client:client,sleep:sleep)
        guard wifiTrial?.id==id else {return .unconfirmed}
        guard currentTrial(trial) else {wifiTrial=nil;return .unconfirmed}
        if result == .joined {wifiTrial?.confirmed=true}
        else {wifiTrial=nil}
        return result
    }

    private func pollWiFiTrial(_ trial:WiFiTrial,client:ClockRequesting,
                               sleep:(Duration) async throws -> Void) async -> WiFiTrialResult {
        let compact=trial.generation != nil
        var sawProgress=false
        // Compact polls cover the firmware's 25 s timeout. Preserve the legacy
        // 16 full refreshes even when a slow link takes longer than 30 s.
        let deadline=ContinuousClock.now + .seconds(30)
        for _ in 0..<(compact ? 54:16) {
            guard currentTrial(trial), !compact || ContinuousClock.now < deadline else {break}
            do {
                try await sleep(.milliseconds(compact ? 500:1500))
                guard currentTrial(trial) else {break}
                if compact {
                    let probe=try await client.request("status.get",fields:["trial_only":true])
                    guard currentTrial(trial), probe["state"] as? String=="applied",
                          let sample=probe["status"] as? [String:Any], try trial.matches(sample),
                          let state=sample["trial"] as? String else {continue}
                    if state.hasPrefix("failed") {return .failed(sample["trial_detail"] as? String ?? "")}
                    guard state=="connected" || state=="succeeded" else {continue}
                    if let result=try await readJoinedWiFi(trial,client:client) {return result}
                    continue
                }

                // Legacy BLE and LAN may finish before we ever see association.
                // Only an idle result on the same SSID needs observed progress.
                try await runTrialRequest(on:client) {try await self.refreshLegacyTrial(trial,client:client)}
                guard currentTrial(trial) else {break}
                let state=(status["trial"] as? String ?? "").lowercased()
                if state.hasPrefix("failed") {return .failed(status["trial_detail"] as? String ?? "")}
                if ["associating","authenticating","trying","connecting","running","pending"].contains(state) {
                    sawProgress=true
                    continue
                }
                guard settings["wifi_ssid"] as? String==trial.ssid else {continue}
                if state=="connected" || state=="succeeded" {return .joined}
                if state=="idle", (status["wifi"] as? String)?.uppercased()=="CONNECTED",
                   !trial.sameSSID || sawProgress {return .joined}
            } catch is WiFiTrial.Superseded {
                return .unconfirmed
            } catch {
                // Retry only reads on this session. Never resend credentials.
                if !currentTrial(trial) || error is CancellationError {break}
            }
        }
        return .unconfirmed
    }
    func command(_ op:String,fields:[String:Any]=[:]) async {
        operationTitle="Updating clock…"
        await perform {
            guard let client=self.client else {throw ClockError.disconnected}
            if op=="wifi.trial" {self.wifiTrial=nil}
            let result=try await client.request(op,fields:fields)
            self.message=result["state"] as? String=="queued" ? "Request queued. The clock is completing the operation." : "Request applied."
            if op.hasPrefix("ota."),let clock=self.selected {
                let ota=self.status["ota"] as? [String:Any] ?? [:]
                let expected=op=="ota.install" ? ota["available_version"] as? String:nil
                self.monitorUpdate(clock:clock,expected:expected)
            } else {try await self.refresh()}
        }
    }
    // A queued request leaves OTA state unchanged until its fleet visit runs;
    // only a state reported after that visit belongs to the submitted request.
    static func updateRequestSettled(_ ota:[String:Any])->Bool {
        if ota["request_pending"] as? Bool==true {return false}
        if ota["request_failed"] as? Bool==true {return true}
        return ["error","deferred","update_available","idle"].contains(ota["state"] as? String ?? "")
    }
    private func monitorUpdate(clock:SavedClock,expected:String?) {
        updateMonitor?.cancel()
        let watchID=UUID(),timeout=updateWatchTimeout
        updateWatchID=watchID
        if let expected {preferences.set(expected,forKey:"update.expected."+clock.id)}
        updateMessage="Update request accepted. Waiting for the clock; Bluetooth may temporarily disconnect."
        updatingClock=true
        updateMonitor=Task {
            // Connection recovery can intentionally wait for as long as a saved
            // clock is missing. This watch has its own deadline, including time
            // spent inside recovery, reads, or the polling delay.
            let deadline=Task { @MainActor [weak self] in
                do {try await Task.sleep(nanoseconds:timeout)} catch {return}
                guard let self,self.updateWatchID==watchID,self.updateMonitor?.isCancelled==false else {return}
                self.updateMessage="Automatic reconnection timed out. Reconnect from My Clocks and check the current version and update status."
                self.updateMonitor?.cancel()
            }
            var ownsBusy=false
            defer {
                deadline.cancel()
                if ownsBusy {self.busy=false}
                if self.updateWatchID==watchID {
                    self.updateWatchID=nil;self.updateMonitor=nil;self.updatingClock=false
                    self.startReconnect()
                }
            }
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds:self.updatePollInterval)
                if Task.isCancelled {return}
                if self.busy {continue}
                self.busy=true;ownsBusy=true
                do {
                    if !self.linkConnected {try await self.establish(clock.peripheral)}
                    try await self.refresh()
                    try Task.checkCancellation()
                    let ota=self.status["ota"] as? [String:Any] ?? [:]
                    let state=ota["state"] as? String ?? ""
                    self.updateMessage="Clock update: \(state) · \(ota["progress"] as? Int ?? 0)%"
                    if let expected,ota["current_version"] as? String==expected,ota["pending_verification"] as? Bool==false {
                        self.updateMessage="Reconnected. Firmware \(expected) passed startup validation."
                        preferences.removeObject(forKey:"update.expected."+clock.id)
                        self.sessionReady=true;self.connectionState="Connected"
                        self.busy=false;ownsBusy=false;return
                    }
                    if Self.updateRequestSettled(ota) {
                        self.updateMessage=ota["request_failed"] as? Bool==true ?
                            "Reconnected. The clock couldn’t reach the update service; try again later." :
                            "Reconnected · \(state). \(ota["error"] as? String ?? "") \(ota["deferral"] as? String ?? "")"
                        self.sessionReady=true;self.connectionState="Connected"
                        self.busy=false;ownsBusy=false;return
                    }
                } catch {
                    self.sessionReady=false;self.closeLink();self.client=nil
                    if !Task.isCancelled {self.updateMessage="Waiting to reconnect. The clock may be updating or rebooting."}
                }
                self.busy=false;ownsBusy=false
            }
        }
    }
    /// Reads whatever networks the clock already has cached (for example from its boot scan)
    /// without starting a new radio sweep.
    @discardableResult func loadCachedWiFiNetworks() async -> [[String:Any]] {
        guard canSend,let client else {return networks}
        guard let response=try? await client.request("wifi.results"),
              let found=response["networks"] as? [[String:Any]],!found.isEmpty else {return networks}
        let merged=Self.mergeWiFiNetworks(fresh:found,cached:networks)
        networks=merged
        return merged
    }
    @discardableResult func scanWiFi(pollDelay:UInt64=1_500_000_000) async -> Bool {
        guard canSend,let client else {return false}
        busy=true;scanningWiFi=true;wifiScanMessage="";operationTitle="Finding networks…"
        defer {busy=false;scanningWiFi=false;if !sessionReady {startReconnect()}}
        do {
            _=try await client.request("wifi.scan")
            for poll in 0..<15 {
                // Give the first poll a slightly longer beat so the ESP32 2.4 GHz radio can
                // sweep channels with fewer BLE interruptions; unit tests pass pollDelay == 0.
                let wait = (poll == 0 && pollDelay >= 500_000_000) ? min(pollDelay * 2, 2_500_000_000) : pollDelay
                try await Task.sleep(nanoseconds:wait)
                let response=try await client.request("wifi.results")
                guard let scanning=response["scanning"] as? Bool,
                      let networks=response["networks"] as? [[String:Any]] else {throw ClockError.malformed}
                if !scanning {
                    self.networks=networks
                    wifiScanMessage=NearbyNetwork.sorted(networks).isEmpty ? "No networks found. Try again or enter a hidden network.":""
                    return true
                }
            }
            wifiScanMessage="The search took too long. Try again."
        } catch {
            wifiScanMessage="Couldn’t finish the search. Reconnect and try again."
            if Self.canRetryConnection(error) {
                sessionReady=false;self.client=nil;closeLink()
            }
        }
        return false
    }
    /// Merge freshly scanned Wi-Fi networks with previously cached networks (deduped by SSID,
    /// preferring fresh RSSI) so a transient channel miss during BLE coexistence never hides an AP.
    static func mergeWiFiNetworks(fresh:[[String:Any]],cached:[[String:Any]])->[[String:Any]] {
        var bySSID:[String:[String:Any]]=[:]
        for entry in cached {
            if let ssid=entry["ssid"] as? String,!ssid.isEmpty {bySSID[ssid]=entry}
        }
        for entry in fresh {
            if let ssid=entry["ssid"] as? String,!ssid.isEmpty {bySSID[ssid]=entry}
        }
        return Array(bySSID.values)
    }
    func renameSelected(_ rawName:String) {
        guard let name=LocalClockIdentity.normalizedDeviceName(rawName),
              let index=clocks.firstIndex(where:{$0.id==selected?.id}) else {return}
        clocks[index].nickname=name;selected=clocks[index];remember()
    }
    /// Persists the selected clock's nickname onto the clock when supported by firmware
    /// so other devices discovering it over Wi-Fi display the same label.
    @discardableResult func syncSelectedDeviceName() async -> Bool {
        guard let clock=selected,
              let name=LocalClockIdentity.normalizedDeviceName(clock.nickname),
              fields.contains(where:{$0["key"] as? String=="device_name"}) else {return false}
        if LocalClockIdentity.normalizedDeviceName(settings["device_name"] as? String)==name {
            if draftClockID==clock.id,settingsDraft.changed.contains("device_name"),canEditSettingsDraft {
                var next=settingsDraft
                next.discardChange("device_name",settings:settings,fields:fields)
                setDraft(next)
            }
            return true
        }
        if canSend {
            let draftBeforeSave=settingsDraft.text["device_name"]
            let saved=await save(["device_name":name])
            let currentNickname=LocalClockIdentity.normalizedDeviceName(selected?.nickname)
            let currentDraft=settingsDraft.text["device_name"]
            let draftStillCovered=currentDraft==draftBeforeSave ||
                LocalClockIdentity.normalizedDeviceName(currentDraft)==name
            if saved,selected?.id==clock.id,draftClockID==clock.id,
               currentNickname==name,draftStillCovered,
               settingsDraft.changed.contains("device_name"),canEditSettingsDraft {
                var next=settingsDraft
                next.discardChange("device_name",settings:settings,fields:fields)
                setDraft(next)
            }
            return saved
        }
        if canEditSettingsDraft {
            var next=settingsDraft
            next.setText(name,key:"device_name")
            setDraft(next)
        }
        return false
    }
    @discardableResult func identifyClock() async -> Bool {
        guard canSend,let client else {return false}
        do { _=try await client.request("identify"); return true }
        catch { return false }
    }
    @discardableResult func testAlarmSound(style:Int,hz:Int) async -> Bool {
        guard canSend,let client else {return false}
        do { _=try await client.request("alarm.test",fields:["style":style,"hz":hz]); return true }
        catch { return false }
    }
    func stopAlarmSound() async {
        guard canSend,let client else {return}
        _ = try? await client.request("alarm.stop")
    }
    func triggerGlucoseTest() async {
        guard canSend,let client else {return}
        _ = try? await client.request("glucose.test")
    }
    /// Sends an identity-verified display screen step (`prev` / `next`) through
    /// the active client so a DHCP address reassignment cannot control another clock.
    func stepDisplay(_ direction:String) async -> String? {
        guard canSend,activeLink?.host != nil,let client else {return nil}
        let op = direction == "prev" ? "display.prev" : "display.next"
        guard let response = try? await client.request(op) else {return nil}
        return response["mode"] as? String
    }
    /// A confirmed join can proceed without a LAN route. A different trial
    /// or session taking over during discovery must not advance the old setup.
    @discardableResult func finishWiFiTrial(_ id:UUID) async -> Bool {
        guard let trial=wifiTrial, trial.id==id, trial.confirmed, currentTrial(trial), let clock=selected else {return false}
        defer {if wifiTrial?.id==id {wifiTrial=nil}}
        guard let localNetwork,activeLink == .bluetooth else {return true}
        func trialHost() -> String? {
            guard settings["wifi_ssid"] as? String==trial.ssid,
                  status["trial"] as? String=="connected",status["wifi"] as? String=="CONNECTED",
                  let saved=status["network_saved"] as? NSNumber,CFGetTypeID(saved)==CFBooleanGetTypeID(),saved.boolValue,
                  let detail=status["trial_detail"] as? String,detail != trial.previousDetail else {return nil}
            return localNetwork.trialHost(detail:detail)
        }
        if let host=trialHost() {
            let verified=await localNetwork.verifyTrialHost(host,expecting:clock.id)
            guard currentTrial(trial) else {return false}
            if let verified,trialHost()==host {
                rememberLocalHosts([verified])
                upgradeIfIdle(clock:clock,host:host)
                return true
            }
        }
        let found=await localNetwork.discover()
        guard currentTrial(trial) else {return false}
        if let match=found.first(where:{$0.identity==clock.id}) {
            rememberLocalHosts([match])
            lastUpgrade=nil
            preferLocalNetwork()
        }
        return true
    }
    func disconnect() {
        stopReconnecting();pendingSave=nil;lastSettingsRefresh=nil;lastStatusRefresh=nil;settingsDurable=false;settingsDurabilityReported=true;selected=nil;settings=[:];status=[:];fields=[];hello=[:];schemaIdentity=nil;networks=[];wifiScanMessage=""
        settingsDraft=SettingsDraft();draftClockID=nil;submittedSettingsDraft=nil;localRestoreFailed=false;localPersistenceFailed=false
        settingsUpdateMessage="";draftStorageMessage=""
        remember()
    }
    func remove(_ clock:SavedClock) {
        guard canChooseAnotherClock else {return}
        // Keep the library entry available for retry if secure deletion fails.
        do {try localSettingsStore.remove(clockID:clock.id)} catch {
            draftStorageMessage="Couldn’t remove this clock’s encrypted local changes. Unlock your iPhone and try again."
            return
        }
        if selected?.id==clock.id {disconnect()}
        clocks.removeAll(where:{$0.id==clock.id});saveReceipts.removeValue(forKey:clock.id)
        SchemaCache(preferences:preferences).remove(clock.id);remember()
    }
}
