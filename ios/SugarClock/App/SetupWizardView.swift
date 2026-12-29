import SwiftUI

struct PairingTarget:Identifiable,Hashable {
    let id:UUID
    let name:String
}

/// Guided setup wizard for a newly paired or unconfigured clock.
/// When launched with `pairingTarget`, opens with a calm Pairing screen before
/// transitioning seamlessly in-place into Steps 1–4:
/// 1) Confirm & Name  2) Join 2.4 GHz Wi-Fi  3) Blood Sugar Source  4) Smart Defaults & Done
struct SetupWizardView:View {
    @EnvironmentObject var model:ClockModel
    @Environment(\.dismiss) private var dismiss

    let pairingTarget:PairingTarget?
    var onPaired:(UUID)->Void = {_ in}
    #if DEBUG
    var previewInitialStep:Step?=nil
    var previewSelectedSSID:String?=nil
    var previewDataSource:Int?=nil
    var previewAlertEnabled:Bool?=nil
    var previewStatic:Bool=false
    #endif

    init(pairingTarget:PairingTarget?=nil,onPaired:@escaping (UUID)->Void = {_ in}) {
        self.pairingTarget=pairingTarget
        self.onPaired=onPaired
    }

    #if DEBUG
    init(previewStep:Step?=nil,pairingTarget:PairingTarget?=nil,selectedSSID:String?=nil,dataSource:Int?=nil,alertEnabled:Bool?=nil) {
        self.pairingTarget=pairingTarget
        self.onPaired={_ in}
        self.previewInitialStep=previewStep
        self.previewSelectedSSID=selectedSSID
        self.previewDataSource=dataSource
        self.previewAlertEnabled=alertEnabled
        self.previewStatic=true
    }
    #endif

    enum Step:Int,CaseIterable {
        case identify = 0
        case wifi = 1
        case glucose = 2
        case defaults = 3
    }

    private enum PairingPhase:Equatable {
        case connecting
        case failed(String)
        case connectedAlreadyConfigured
        case ready
    }

    @State private var pairingPhase:PairingPhase = .ready
    @State private var pairAttempt = 0
    @State private var step:Step = .identify
    @State private var nickname = ""
    @State private var identifiedOnce = false
    @State private var blinking = false

    // Step 2: Wi-Fi
    @State private var selectedSSID = ""
    @State private var manualSSID = false
    @State private var wifiPassword = ""
    @State private var wifiEnterprise = false
    @State private var wifiIdentity = ""
    @State private var wifiNetworks:[NearbyNetwork] = []
    @State private var showAllNetworks = false
    @State private var wifiFilter = ""
    @State private var wifiSearched = false
    @State private var wifiConnecting = false
    @State private var wifiStatusText = ""
    @State private var wifiError = ""
    @State private var changeExistingWiFi = false

    // Step 3: Blood sugar
    @State private var dataSource = 1 // 1 = Dexcom, 3 = Libre, 0 = Nightscout, 2 = Demo
    @State private var dexcomUser = ""
    @State private var dexcomPass = ""
    @State private var dexcomUS = true
    @State private var libreEmail = ""
    @State private var librePass = ""
    @State private var serverURL = ""
    @State private var authToken = ""
    @State private var savingSource = false
    @State private var verifyingReading = false
    @State private var sourceStatus = ""
    @State private var sourceError = ""
    @State private var verifiedReading:String?

    // Step 4: Smart defaults
    @State private var timezone = ClockTimeZone.forPhoneTimeZone()?.posix ?? ""
    @State private var useMMOL = false
    @State private var alertEnabled = false
    @State private var alertMode = 1 // Low only is a safe, popular default when turned on
    @State private var alarmStyle = 0
    @State private var alarmHz = 2800
    @State private var savingDefaults = false
    @State private var defaultsError = ""

    private let nameSuggestions = ["Desk", "Bedroom", "Kitchen", "Living Room"]
    private var wifiConnected:Bool {(model.status["wifi"] as? String)?.uppercased() == "CONNECTED"}
    private var currentSSID:String {model.settings["wifi_ssid"] as? String ?? ""}
    private var wifiPasswordSavedOnClock:Bool {
        let key = wifiEnterprise ? "wifi_eap_password_configured" : "wifi_password_configured"
        return !selectedSSID.isEmpty && selectedSSID == currentSSID && (model.settings[key] as? Bool == true)
    }
    private var clockIP:String? {
        if let ip=model.status["wifi_ip"] as? String,!ip.isEmpty {return ip}
        return model.activeLink?.host ?? model.selected?.host
    }
    private var filteredWiFiNetworks:[NearbyNetwork] {
        let q = wifiFilter.trimmingCharacters(in:.whitespacesAndNewlines)
        if q.isEmpty {return wifiNetworks}
        return wifiNetworks.filter {$0.ssid.localizedCaseInsensitiveContains(q)}
    }
    private var displayedWiFiNetworks:[NearbyNetwork] {
        let list = filteredWiFiNetworks
        return (showAllNetworks || !wifiFilter.isEmpty) ? list : Array(list.prefix(8))
    }

    var body:some View {
        NavigationStack {
            SugarScreen {
                if let target=pairingTarget,pairingPhase != .ready {
                    pairingStep(target:target)
                } else {
                    progressHeader
                    switch step {
                    case .identify: identifyStep
                    case .wifi: wifiStep
                    case .glucose: glucoseStep
                    case .defaults: defaultsStep
                    }
                }
            }
            .navigationTitle(pairingTarget != nil && pairingPhase != .ready ? "Pair Clock" : "Set Up Clock")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement:.cancellationAction) {
                    Button(pairingTarget != nil && pairingPhase != .ready ? "Cancel" : "Later") {
                        if pairingTarget != nil,pairingPhase != .ready,!model.sessionReady {
                            model.cancelConnection()
                        }
                        dismiss()
                    }
                }
            }
        }
        .tint(SugarTheme.accent)
        .onAppear {
            #if DEBUG
            if previewStatic {
                if pairingTarget != nil {
                    pairingPhase = .connecting
                } else {
                    pairingPhase = .ready
                    preloadFromClock()
                    if let s=previewInitialStep {step=s}
                    if let ssid=previewSelectedSSID {selectedSSID=ssid}
                    if let src=previewDataSource {dataSource=src}
                    if let alert=previewAlertEnabled {alertEnabled=alert}
                    wifiNetworks=NearbyNetwork.sorted(model.networks)
                    wifiSearched=true
                    identifiedOnce=true
                }
                return
            }
            #endif
            if pairingTarget != nil {
                pairingPhase = .connecting
            } else {
                pairingPhase = .ready
                preloadFromClock()
            }
        }
        .task(id:pairAttempt) {
            #if DEBUG
            if previewStatic {return}
            #endif
            guard let target=pairingTarget,pairingPhase == .connecting else {return}
            await runPairing(target:target)
        }
    }

    // MARK: - Step 0: Calm, Guided Bluetooth Pairing
    private func pairingStep(target:PairingTarget)->some View {
        VStack(alignment:.leading,spacing:18) {
            PageHeading(
                title:"Pair with \(target.name)",
                subtitle:"Watch your clock’s LED screen for a 6-digit code.",
                icon:"BrandLogo"
            )

            // Miniature LED matrix visual so the user knows exactly what to look for.
            VStack(spacing:10) {
                HStack(spacing:8) {
                    ForEach(0..<6,id:\.self) {index in
                        Text(String("482910"[String.Index(utf16Offset:index,in:"482910")]))
                            .font(.system(size:24,weight:.bold,design:.monospaced))
                            .foregroundStyle(Color(red:0.0,green:0.86,blue:0.86))
                            .frame(width:30,height:38)
                            .background(Color.white.opacity(0.06),in:RoundedRectangle(cornerRadius:6))
                    }
                }
                Text("Example 6-digit code on your clock")
                    .font(.caption)
                    .foregroundStyle(Color.white.opacity(0.65))
            }
            .frame(maxWidth:.infinity)
            .padding(.vertical,20).padding(.horizontal,16)
            .background(Color(red:0.07,green:0.09,blue:0.12),in:RoundedRectangle(cornerRadius:18))
            .overlay(RoundedRectangle(cornerRadius:18).strokeBorder(SugarTheme.border.opacity(0.5),lineWidth:1))

            SugarCard(spacing:14) {
                switch pairingPhase {
                case .connecting:
                    HStack(spacing:12) {
                        SugarSpinner()
                        VStack(alignment:.leading,spacing:3) {
                            Text(pairingHeadline).font(.subheadline.weight(.semibold))
                            Text("When iPhone shows a Bluetooth Pairing Request, enter the 6-digit code displayed on your clock.")
                                .font(.caption).foregroundStyle(SugarTheme.secondary)
                        }
                    }
                case .connectedAlreadyConfigured:
                    HStack(spacing:10) {
                        Image(systemName:"checkmark.circle.fill").font(.title3).foregroundStyle(SugarTheme.accent)
                        Text("Paired and ready!").font(.headline)
                    }
                case .failed(let reason):
                    VStack(alignment:.leading,spacing:10) {
                        HStack(spacing:8) {
                            Image(systemName:"exclamationmark.triangle.fill").foregroundStyle(.orange)
                            Text("Couldn’t finish pairing").font(.headline)
                        }
                        Text(reason).font(.subheadline).foregroundStyle(SugarTheme.secondary)
                        Text("Make sure your clock shows PAIR (or hold the middle button for 3 seconds and release), then try again.")
                            .font(.caption).foregroundStyle(SugarTheme.secondary)
                        Button("Try Again") {
                            pairingPhase = .connecting
                            pairAttempt += 1
                        }.buttonStyle(SugarButtonStyle())
                    }
                case .ready:
                    EmptyView()
                }
            }
        }
    }

    private var pairingHeadline:String {
        let state = model.connectionState
        if state.contains("Loading") {return "Loading clock settings…"}
        if state.contains("Verifying") {return "Enter the 6-digit code shown on your clock…"}
        return "Connecting to clock…"
    }

    private func runPairing(target:PairingTarget) async {
        // Give the sheet animation a moment to settle so the user reads the
        // instruction calmly before the system iOS pairing prompt appears.
        try? await Task.sleep(for:.milliseconds(450))
        guard !Task.isCancelled else {return}
        await model.connect(target.id)
        guard !Task.isCancelled else {return}
        if model.sessionReady,model.selected?.peripheral == target.id {
            onPaired(target.id)
            preloadFromClock()
            if model.needsSetup {
                withAnimation(.easeInOut(duration:0.25)) {
                    pairingPhase = .ready
                }
            } else {
                withAnimation(.easeInOut(duration:0.2)) {
                    pairingPhase = .connectedAlreadyConfigured
                }
                try? await Task.sleep(for:.milliseconds(550))
                if !Task.isCancelled {dismiss()}
            }
        } else {
            let detail = model.message.isEmpty
                ? "The pairing prompt was cancelled or timed out."
                : model.message
            pairingPhase = .failed(detail)
        }
    }

    private var progressHeader:some View {
        VStack(alignment:.leading,spacing:8) {
            HStack(spacing:6) {
                ForEach(Step.allCases,id:\.rawValue) {item in
                    Capsule()
                        .fill(item.rawValue <= step.rawValue ? SugarTheme.accent : SugarTheme.border)
                        .frame(height:5)
                }
            }
            Text("Step \(step.rawValue + 1) of \(Step.allCases.count)")
                .font(.caption.weight(.semibold)).foregroundStyle(SugarTheme.secondary)
        }
    }

    // MARK: - Step 1: Identify & Name
    private var identifyStep:some View {
        VStack(alignment:.leading,spacing:16) {
            PageHeading(title:"Name your clock",subtitle:"Tap Blink to confirm, then give it a name.",icon:"BrandLogo")

            SugarCard(spacing:14) {
                HStack(spacing:12) {
                    VStack(alignment:.leading,spacing:4) {
                        Text(model.selected?.nickname ?? "SugarClock").font(.headline)
                        Text(identifiedOnce ? "Clock flashed \"HI!\"." : "Flash \"HI!\" on the LEDs.")
                            .font(.subheadline).foregroundStyle(SugarTheme.secondary)
                    }
                    Spacer()
                    if model.supportsIdentify {
                        Button {
                            Task {await blinkClock()}
                        } label:{
                            HStack(spacing:6) {
                                if blinking {SugarSpinner()}
                                else {Image(systemName:"sparkles")}
                                Text("Blink")
                            }
                            .font(.subheadline.weight(.semibold))
                            .padding(.horizontal,12).padding(.vertical,8)
                            .background(SugarTheme.accent.opacity(0.14),in:RoundedRectangle(cornerRadius:10))
                            .foregroundStyle(SugarTheme.accent)
                        }.buttonStyle(.plain).disabled(!model.canSend || blinking)
                    }
                }
            }

            SugarCard(title:"Name",spacing:12) {
                TextField("e.g. Office Desk, Bedroom",text:$nickname).fieldSurface()
                ScrollView(.horizontal,showsIndicators:false) {
                    HStack(spacing:8) {
                        ForEach(nameSuggestions,id:\.self) {suggestion in
                            Button(suggestion) {nickname=suggestion}
                                .font(.caption.weight(.semibold))
                                .padding(.horizontal,12).padding(.vertical,7)
                                .background(nickname==suggestion ? SugarTheme.accent : SugarTheme.input,in:Capsule())
                                .foregroundStyle(nickname==suggestion ? SugarTheme.buttonText : SugarTheme.text)
                                .overlay(Capsule().strokeBorder(SugarTheme.border,lineWidth:nickname==suggestion ? 0:1))
                        }
                    }
                }
            }

            Button("Continue") {
                if !nickname.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty {
                    model.renameSelected(nickname)
                    Task { await model.syncSelectedDeviceName() }
                }
                step = .wifi
            }.buttonStyle(SugarButtonStyle())
        }
        .task {
            if !identifiedOnce,model.supportsIdentify,model.canSend {
                await blinkClock()
            }
        }
    }

    // MARK: - Step 2: Wi-Fi
    private var wifiStep:some View {
        VStack(alignment:.leading,spacing:16) {
            PageHeading(title:"Connect Wi-Fi",subtitle:"Pick a 2.4 GHz network.",icon:"DashboardIcon")

            if wifiConnected,!currentSSID.isEmpty,!changeExistingWiFi {
                SugarCard(spacing:12) {
                    HStack {
                        Label("Connected to \(currentSSID)",systemImage:"checkmark.circle.fill")
                            .font(.headline).foregroundStyle(SugarTheme.accent)
                        Spacer()
                    }
                    Button("Continue") {step = .glucose}
                        .buttonStyle(SugarButtonStyle())
                    Button("Change network") {
                        changeExistingWiFi=true
                        selectedSSID=""
                        manualSSID=false
                        Task {await scanNetworks()}
                    }.buttonStyle(SugarButtonStyle(prominent:false))
                }
            } else if manualSSID || !selectedSSID.isEmpty {
                // Collapse the network list once a network is chosen so the password
                // field and Connect button sit immediately in view.
                SugarCard(spacing:12) {
                    HStack(spacing:10) {
                        Image(systemName:"wifi").foregroundStyle(SugarTheme.accent)
                        Text(manualSSID ? "Other network" : selectedSSID).font(.headline)
                        Spacer()
                        Button("Change") {
                            withAnimation(.easeInOut(duration:0.2)) {
                                selectedSSID=""
                                manualSSID=false
                                wifiPassword=""
                                wifiError=""
                                wifiStatusText=""
                            }
                        }
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(SugarTheme.accent)
                    }
                    Divider()
                    if manualSSID {
                        TextField("2.4 GHz network name",text:$selectedSSID)
                            .textInputAutocapitalization(.never).autocorrectionDisabled().fieldSurface()
                        Toggle("WPA2 Enterprise",isOn:$wifiEnterprise).tint(SugarTheme.accent)
                    }
                    if wifiEnterprise {
                        TextField("Username / Identity",text:$wifiIdentity)
                            .textInputAutocapitalization(.never).autocorrectionDisabled().fieldSurface()
                    }
                    PasswordField(
                        placeholder:"Wi-Fi password",
                        text:$wifiPassword,
                        isSavedOnClock:wifiPasswordSavedOnClock
                    )

                    if !wifiConnecting, let reason = model.wifiJoinUnavailableReason {
                        Text(reason).font(.footnote).foregroundStyle(SugarTheme.secondary)
                    }
                    if !wifiStatusText.isEmpty {
                        HStack(spacing:8) {
                            if wifiConnecting {SugarSpinner()}
                            else {Image(systemName:"checkmark.circle.fill").foregroundStyle(SugarTheme.accent)}
                            Text(wifiStatusText).font(.footnote).foregroundStyle(SugarTheme.secondary)
                        }
                    }
                    if !wifiError.isEmpty {
                        Text(wifiError).font(.footnote).foregroundStyle(.red)
                    }

                    Button {Task {await connectWiFi()}} label:{
                        HStack(spacing:8) {
                            if wifiConnecting {SugarSpinner()}
                            Text(wifiConnecting ? "Connecting…" : "Connect")
                        }
                    }
                    .buttonStyle(SugarButtonStyle())
                    .disabled(!model.canSubmitWiFi(ssid:selectedSSID.trimmingCharacters(in:.whitespacesAndNewlines), joining:wifiConnecting))
                }
                .disabled(wifiConnecting)

                Button("Skip for now") {step = .glucose}
                    .font(.subheadline).foregroundStyle(SugarTheme.secondary).frame(maxWidth:.infinity)
            } else {
                SugarCard(title:"2.4 GHz networks",spacing:10) {
                    if wifiNetworks.count > 8 {
                        TextField("Filter networks",text:$wifiFilter)
                            .textInputAutocapitalization(.never).autocorrectionDisabled().fieldSurface()
                    }
                    if model.scanningWiFi,wifiNetworks.isEmpty {
                        HStack(spacing:10) {
                            SugarSpinner()
                            Text("Scanning…").font(.subheadline).foregroundStyle(SugarTheme.secondary)
                        }
                    } else {
                        if model.scanningWiFi {
                            HStack(spacing:8) {
                                SugarSpinner()
                                Text("Refreshing…").font(.caption).foregroundStyle(SugarTheme.secondary)
                            }
                        }
                        ForEach(displayedWiFiNetworks) {net in
                            Button {
                                withAnimation(.easeInOut(duration:0.2)) {
                                    selectedSSID=net.ssid;manualSSID=false;wifiEnterprise=net.enterprise
                                    if net.open {wifiPassword=""}
                                }
                            } label:{
                                HStack(spacing:10) {
                                    Image(systemName:"wifi").foregroundStyle(SugarTheme.accent)
                                    VStack(alignment:.leading,spacing:2) {
                                        Text(net.ssid).font(.subheadline.weight(.semibold)).foregroundStyle(SugarTheme.text)
                                        Text(net.signal).font(.caption).foregroundStyle(SugarTheme.secondary)
                                    }
                                    Spacer()
                                    if !net.open {
                                        Image(systemName:"lock.fill").font(.caption).foregroundStyle(SugarTheme.secondary)
                                    }
                                }
                                .padding(.vertical,4).contentShape(Rectangle())
                            }.buttonStyle(.plain)
                            if net.id != displayedWiFiNetworks.last?.id {Divider()}
                        }
                        if !showAllNetworks,wifiFilter.isEmpty,wifiNetworks.count > 8 {
                            Button("Show all \(wifiNetworks.count) networks") {showAllNetworks=true}
                                .font(.subheadline.weight(.medium)).foregroundStyle(SugarTheme.accent)
                        }
                        if wifiSearched,displayedWiFiNetworks.isEmpty {
                            Text(wifiNetworks.isEmpty ? "No networks found. Rescan or enter manually." : "No networks match \"\(wifiFilter)\".")
                                .font(.footnote).foregroundStyle(SugarTheme.secondary)
                        }
                        HStack(spacing:10) {
                            Button {Task {await scanNetworks()}} label:{Label("Rescan",systemImage:"arrow.clockwise")}
                                .buttonStyle(SugarButtonStyle(prominent:false)).disabled(!model.canSend || model.scanningWiFi)
                            Button("Enter manually") {
                                withAnimation(.easeInOut(duration:0.2)) {
                                    manualSSID=true;selectedSSID=""
                                }
                            }.buttonStyle(SugarButtonStyle(prominent:false))
                        }
                    }
                }

                Button("Skip for now") {step = .glucose}
                    .font(.subheadline).foregroundStyle(SugarTheme.secondary).frame(maxWidth:.infinity)
            }
        }
        .task {
            if !(wifiConnected && !currentSSID.isEmpty),!wifiSearched,model.canSend {
                await scanNetworks()
            }
        }
    }

    // MARK: - Step 3: Blood Sugar Source
    private var glucoseStep:some View {
        VStack(alignment:.leading,spacing:16) {
            PageHeading(title:"Blood sugar",subtitle:"Choose your data source.",icon:"ConfigurationIcon")

            LazyVGrid(columns:[GridItem(.flexible(),spacing:10),GridItem(.flexible(),spacing:10)],spacing:10) {
                sourceTile(tag:1,title:"Dexcom Share")
                sourceTile(tag:3,title:"FreeStyle Libre")
                sourceTile(tag:0,title:"Nightscout")
                sourceTile(tag:2,title:"Demo Mode")
            }

            SugarCard(spacing:12) {
                switch dataSource {
                case 1:
                    TextField("Dexcom Share username",text:$dexcomUser)
                        .textInputAutocapitalization(.never).autocorrectionDisabled().fieldSurface()
                    PasswordField(
                        placeholder:"Dexcom Share password",
                        text:$dexcomPass,
                        isSavedOnClock:model.settings["dexcom_password_configured"] as? Bool == true
                    )
                    Toggle("US Dexcom server",isOn:$dexcomUS).tint(SugarTheme.accent)
                case 3:
                    TextField(model.settings["libre_email_configured"] as? Bool == true ? "LibreLinkUp email (saved)" : "LibreLinkUp email",text:$libreEmail)
                        .keyboardType(.emailAddress).textInputAutocapitalization(.never).autocorrectionDisabled().fieldSurface()
                    PasswordField(
                        placeholder:"LibreLinkUp password",
                        text:$librePass,
                        isSavedOnClock:model.settings["libre_password_configured"] as? Bool == true
                    )
                case 0:
                    TextField("Nightscout URL",text:$serverURL)
                        .keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled().fieldSurface()
                    PasswordField(
                        placeholder:"API token (optional)",
                        text:$authToken,
                        isSavedOnClock:model.settings["auth_token_configured"] as? Bool == true
                    )
                default:
                    Text("Uses sample readings so you can preview the display.")
                        .font(.subheadline).foregroundStyle(SugarTheme.secondary)
                }

                if verifiedReading != nil {
                    HStack(spacing:8) {
                        Image(systemName:"checkmark.circle.fill").foregroundStyle(SugarTheme.accent)
                        Text("Verified").font(.subheadline.weight(.semibold))
                    }
                    .padding(10).frame(maxWidth:.infinity,alignment:.leading)
                    .background(SugarTheme.accent.opacity(0.12),in:RoundedRectangle(cornerRadius:10))
                } else if !sourceStatus.isEmpty {
                    HStack(spacing:8) {
                        if savingSource || verifyingReading {SugarSpinner()}
                        Text(sourceStatus).font(.footnote).foregroundStyle(SugarTheme.secondary)
                    }
                }
                if !sourceError.isEmpty {
                    Text(sourceError).font(.footnote).foregroundStyle(.red)
                }

                if verifiedReading == nil {
                    Button {Task {await saveGlucoseSource()}} label:{
                        HStack(spacing:8) {
                            if savingSource || verifyingReading {SugarSpinner()}
                            Text(savingSource ? "Saving…" : verifyingReading ? "Verifying…" : "Continue")
                        }
                    }
                    .buttonStyle(SugarButtonStyle())
                    .disabled(savingSource || verifyingReading || !canSubmitSource)
                }
            }

            Button("Skip blood sugar") {
                Task {
                    var patch:[String:Any]=["glucose_enabled":false]
                    if model.fields.contains(where:{$0["key"] as? String=="alert_enabled"}) {patch["alert_enabled"]=false}
                    _ = await model.save(patch)
                    step = .defaults
                }
            }.font(.subheadline).foregroundStyle(SugarTheme.secondary).frame(maxWidth:.infinity)
        }
    }

    private func sourceTile(tag:Int,title:String)->some View {
        let selected = dataSource == tag
        return Button {dataSource=tag;sourceError="";verifiedReading=nil} label:{
            VStack(alignment:.leading,spacing:10) {
                HStack {
                    SourceBrandMark(source:tag)
                    Spacer()
                    if selected {Image(systemName:"checkmark.circle.fill").foregroundStyle(SugarTheme.accent)}
                }
                Text(title).font(.subheadline.weight(.semibold)).foregroundStyle(SugarTheme.text)
            }
            .padding(14).frame(maxWidth:.infinity,alignment:.leading)
            .background(selected ? SugarTheme.accent.opacity(0.10) : SugarTheme.card,in:RoundedRectangle(cornerRadius:14))
            .overlay(RoundedRectangle(cornerRadius:14).strokeBorder(selected ? SugarTheme.accent : SugarTheme.border,lineWidth:selected ? 1.5 : 1))
        }.buttonStyle(.plain)
    }

    private var canSubmitSource:Bool {
        if verifiedReading != nil {return true}
        guard model.canSend else {return false}
        switch dataSource {
        case 1:
            let hasPass = !dexcomPass.isEmpty || (model.settings["dexcom_password_configured"] as? Bool == true)
            return !dexcomUser.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty && hasPass
        case 3:
            let hasEmail = !libreEmail.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty || (model.settings["libre_email_configured"] as? Bool == true)
            let hasPass = !librePass.isEmpty || (model.settings["libre_password_configured"] as? Bool == true)
            return hasEmail && hasPass
        case 0:
            return !serverURL.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty || (model.settings["server_url_configured"] as? Bool == true)
        default:
            return true
        }
    }

    // MARK: - Step 4: Smart Defaults & Finish
    private var defaultsStep:some View {
        VStack(alignment:.leading,spacing:16) {
            PageHeading(title:"Preferences",subtitle:"Time zone is pre-filled from your iPhone.",icon:"BrandLogo")

            SugarCard(title:"Time zone & units",spacing:14) {
                TimeZoneField(value:$timezone)
                Divider()
                HStack {
                    Text("Glucose units").font(.subheadline.weight(.medium))
                    Spacer()
                    Picker("Units",selection:$useMMOL) {
                        Text("mg/dL").tag(false)
                        Text("mmol/L").tag(true)
                    }.pickerStyle(.segmented).frame(width:160)
                }
            }

            if model.fields.contains(where:{$0["key"] as? String=="alert_enabled"}) {
                SugarCard(title:"Glucose alarm",spacing:12) {
                    Toggle("Enable glucose alarm",isOn:$alertEnabled).tint(SugarTheme.accent)
                    if alertEnabled {
                        if model.fields.contains(where:{$0["key"] as? String=="alert_mode"}) {
                            Picker("Alarm for",selection:$alertMode) {
                                Text("Low & High").tag(0)
                                Text("Low only").tag(1)
                                Text("High only").tag(2)
                            }.pickerStyle(.segmented)
                        }
                        if model.fields.contains(where:{$0["key"] as? String=="alarm_style"}) {
                            Picker("Sound",selection:$alarmStyle) {
                                Text("Steady beeps").tag(0)
                                Text("Rising chirp").tag(1)
                                Text("Warble").tag(2)
                                Text("Siren").tag(3)
                                Text("Mix").tag(4)
                            }.pickerStyle(.menu).frame(maxWidth:.infinity,alignment:.leading).fieldSurface()
                        }
                        if model.supportsAlarmTest {
                            HStack(spacing:10) {
                                Button {
                                    Task {await model.testAlarmSound(style:alarmStyle,hz:alarmHz)}
                                } label:{Label("Play sound",systemImage:"speaker.wave.2")}
                                    .buttonStyle(SugarButtonStyle(prominent:false)).disabled(!model.canSend)
                                Button("Stop") {
                                    Task {await model.stopAlarmSound()}
                                }.buttonStyle(SugarButtonStyle(prominent:false)).disabled(!model.canSend)
                            }
                        }
                        Text("Tap the middle button on the clock to silence a ringing alarm for the snooze period. All glucose alarms stay muted until the timer ends.")
                            .font(.caption).foregroundStyle(SugarTheme.secondary)
                    }
                }
            }

            if !defaultsError.isEmpty {
                Text(defaultsError).font(.footnote).foregroundStyle(.red)
            }

            Button {Task {await finishDefaults()}} label:{
                HStack(spacing:8) {
                    if savingDefaults {SugarSpinner()}
                    Text(savingDefaults ? "Saving…" : "Finish Setup")
                }
            }.buttonStyle(SugarButtonStyle()).disabled(savingDefaults || !model.canSend)
        }
    }

    // MARK: - Actions
    private func preloadFromClock() {
        nickname = model.selected?.nickname ?? ""
        if let src=model.settings["data_source"] as? Int {dataSource=src}
        dexcomUser = model.settings["dexcom_username"] as? String ?? ""
        dexcomUS = model.settings["dexcom_us"] as? Bool ?? true
        useMMOL = model.settings["use_mmol"] as? Bool ?? false
        alertEnabled = model.settings["alert_enabled"] as? Bool ?? false
        alertMode = model.settings["alert_mode"] as? Int ?? 1
        alarmStyle = model.settings["alarm_style"] as? Int ?? 0
        alarmHz = model.settings["alarm_hz"] as? Int ?? 2800
        if let tz=model.settings["timezone"] as? String,!tz.isEmpty,tz != "EST5EDT,M3.2.0,M11.1.0" {
            timezone = tz
        } else if let phoneTZ = ClockTimeZone.forPhoneTimeZone() {
            timezone = phoneTZ.posix
        } else if let existing = model.settings["timezone"] as? String, !existing.isEmpty {
            timezone = existing
        }
    }

    private func blinkClock() async {
        blinking=true;defer {blinking=false}
        if await model.identifyClock() {identifiedOnce=true}
    }

    private func scanNetworks() async {
        wifiError=""
        // Surface any networks the clock already found (e.g. boot scan) right away,
        // then merge with a fresh sweep and auto-retry once if the first sweep is empty.
        // Do not auto-select a network so the user sees the full list and picks theirs.
        let cachedRaw = await model.loadCachedWiFiNetworks()
        let cachedSorted = NearbyNetwork.sorted(cachedRaw)
        if !cachedSorted.isEmpty {wifiNetworks = cachedSorted}
        for attempt in 0..<2 {
            if await model.scanWiFi() {
                let mergedRaw = ClockModel.mergeWiFiNetworks(fresh:model.networks,cached:cachedRaw)
                model.networks = mergedRaw
                wifiNetworks = NearbyNetwork.sorted(mergedRaw)
                wifiSearched = true
                if !wifiNetworks.isEmpty || attempt == 1 {return}
            } else {
                if wifiNetworks.isEmpty {wifiError = model.wifiScanMessage}
                return
            }
        }
    }

    private func connectWiFi() async {
        let ssid = selectedSSID.trimmingCharacters(in:.whitespacesAndNewlines)
        guard model.canSubmitWiFi(ssid:ssid, joining:wifiConnecting) else {return}
        wifiConnecting=true;wifiError="";wifiStatusText="Sending Wi-Fi credentials…"
        defer {wifiConnecting=false;wifiStatusText=""}
        let submittedPassword=wifiPassword

        var patch:[String:Any]=["wifi_ssid":ssid,"wifi_security":wifiEnterprise ? 1:0]
        if wifiEnterprise {
            patch["wifi_eap_method"]=0
            patch["wifi_identity"]=wifiIdentity.trimmingCharacters(in:.whitespacesAndNewlines)
            if !wifiPassword.isEmpty {patch["wifi_eap_password"]=wifiPassword}
            else if !wifiPasswordSavedOnClock {patch["wifi_eap_password"]=NSNull()}
        } else {
            if !wifiPassword.isEmpty {patch["wifi_password"]=wifiPassword}
            else if !wifiPasswordSavedOnClock {patch["wifi_password"]=NSNull()}
        }
        let savedSameSSID = ssid == currentSSID
        await model.command("wifi.trial",fields:["patch":patch])
        wifiPassword=""
        guard model.wifiTrialAcknowledged, !Task.isCancelled else {
            wifiPassword=submittedPassword
            wifiError=model.message
            return
        }

        wifiStatusText="Connecting to \(ssid)…"
        var sawTrialInProgress = false
        for _ in 0..<16 {
            do {try await Task.sleep(for:.seconds(1.5))} catch {return}
            guard (try? await model.refresh()) != nil else { continue }
            guard !Task.isCancelled else {return}
            let trial=(model.status["trial"] as? String ?? "").lowercased()
            if trial.hasPrefix("failed") {
                let detail=model.status["trial_detail"] as? String ?? ""
                wifiError = detail.isEmpty ? "Couldn’t connect to \(ssid). Check the password and make sure it’s a 2.4 GHz network." : detail
                return
            }
            if trial == "associating" || trial == "authenticating" || trial == "trying" || trial == "connecting" || trial == "running" || trial == "pending" {
                sawTrialInProgress = true
                continue
            }
            let connected=(model.status["wifi"] as? String)?.uppercased() == "CONNECTED"
            let activeSSID = model.settings["wifi_ssid"] as? String ?? ""
            let trialConfirmed = (trial == "connected" || trial == "succeeded") && activeSSID == ssid
            let idleConfirmed = trial == "idle" && connected && activeSSID == ssid && (!savedSameSSID || sawTrialInProgress)
            if trialConfirmed || idleConfirmed {
                wifiStatusText="Connected! Upgrading link to local Wi-Fi…"
                await model.tryUpgradeToLocalWiFi()
                changeExistingWiFi=false
                step = .glucose
                return
            }
        }
        wifiError="Couldn't confirm that the clock joined \(ssid). Check the clock’s Wi-Fi before trying again."
    }

    private func saveGlucoseSource() async {
        if verifiedReading != nil {
            step = .defaults
            return
        }
        savingSource=true;sourceError="";sourceStatus="Saving source on clock…"
        var patch:[String:Any]=["data_source":dataSource]
        if model.fields.contains(where:{$0["key"] as? String=="glucose_enabled"}) {
            patch["glucose_enabled"]=true
        }
        switch dataSource {
        case 1:
            patch["dexcom_username"]=dexcomUser.trimmingCharacters(in:.whitespacesAndNewlines)
            if !dexcomPass.isEmpty {patch["dexcom_password"]=dexcomPass}
            patch["dexcom_us"]=dexcomUS
        case 3:
            let email=libreEmail.trimmingCharacters(in:.whitespacesAndNewlines)
            if !email.isEmpty {patch["libre_email"]=email}
            if !librePass.isEmpty {patch["libre_password"]=librePass}
        case 0:
            let url=serverURL.trimmingCharacters(in:.whitespacesAndNewlines)
            if !url.isEmpty {patch["server_url"]=url}
            if !authToken.isEmpty {patch["auth_token"]=authToken}
        default:
            break
        }
        let ok = await model.save(patch)
        dexcomPass="";librePass="";authToken=""
        savingSource=false
        guard ok else {
            sourceError = model.message.isEmpty ? "Couldn’t save blood sugar source. Check your entries and try again." : model.message
            sourceStatus=""
            return
        }

        if dataSource == 2 {
            verifiedReading = "Demo active"
            step = .defaults
            return
        }

        verifyingReading=true;sourceStatus="Verifying…"
        await model.triggerGlucoseTest()
        for _ in 0..<8 {
            try? await Task.sleep(for:.seconds(2))
            try? await model.refresh()
            if model.status["data_received"] as? Bool == true {
                verifyingReading=false;sourceStatus=""
                withAnimation(.easeInOut(duration:0.2)) {verifiedReading = "Verified"}
                try? await Task.sleep(for:.milliseconds(850))
                if !Task.isCancelled {
                    withAnimation(.easeInOut(duration:0.22)) {step = .defaults}
                }
                return
            }
        }
        verifyingReading=false
        sourceStatus="Saved."
        withAnimation(.easeInOut(duration:0.22)) {step = .defaults}
    }

    private func finishDefaults() async {
        savingDefaults=true;defaultsError=""
        defer {savingDefaults=false}
        let supported=Set(model.fields.compactMap {$0["key"] as? String})
        var patch:[String:Any]=[:]
        if supported.contains("timezone"),!timezone.isEmpty {patch["timezone"]=timezone}
        if supported.contains("use_mmol") {patch["use_mmol"]=useMMOL}
        if supported.contains("alert_enabled") {
            let glucoseOn = model.settings["glucose_enabled"] as? Bool ?? true
            patch["alert_enabled"] = glucoseOn && alertEnabled
            if alertEnabled {
                if supported.contains("alert_mode") {patch["alert_mode"]=alertMode}
                if supported.contains("alarm_style") {patch["alarm_style"]=alarmStyle}
                if supported.contains("alarm_hz") {patch["alarm_hz"]=alarmHz}
            }
        }
        if !patch.isEmpty {
            let ok = await model.save(patch)
            if !ok {
                defaultsError = model.message.isEmpty ? "Couldn’t save preferences. You can adjust them in settings anytime." : model.message
                return
            }
        }
        dismiss()
    }
}

/// Crisp brand emblems for Blood Sugar sources on the setup wizard tiles.
struct SourceBrandMark:View {
    let source:Int
    var size:CGFloat=32
    var body:some View {
        let radius = size * 0.25
        Group {
        switch source {
        case 1:
            // Dexcom: iconic green rounded badge with white lowercase geometric 'd'
            ZStack {
                RoundedRectangle(cornerRadius:radius)
                    .fill(Color(red:0.345,green:0.651,blue:0.094))
                Canvas { ctx, size in
                    let w = size.width, h = size.height
                    let bowlRect = CGRect(x:w*0.24,y:h*0.42,width:w*0.44,height:h*0.40)
                    ctx.stroke(Path(ellipseIn:bowlRect),with:.color(.white),lineWidth:w*0.115)
                    var stem = Path()
                    stem.move(to:CGPoint(x:w*0.68,y:h*0.18))
                    stem.addLine(to:CGPoint(x:w*0.68,y:h*0.80))
                    ctx.stroke(stem,with:.color(.white),style:StrokeStyle(lineWidth:w*0.115,lineCap:.round))
                }
            }
            .frame(width:size,height:size)
        case 3:
            // FreeStyle Libre: iconic yellow badge with charcoal butterfly/wing mark
            ZStack {
                RoundedRectangle(cornerRadius:radius)
                    .fill(Color(red:1.0,green:0.824,blue:0.0))
                Canvas { ctx, size in
                    let w = size.width, h = size.height
                    let ink = Color(red:0.12,green:0.13,blue:0.15)
                    var leftTop = Path()
                    leftTop.move(to:CGPoint(x:w*0.48,y:h*0.50))
                    leftTop.addCurve(to:CGPoint(x:w*0.20,y:h*0.26),control1:CGPoint(x:w*0.38,y:h*0.24),control2:CGPoint(x:w*0.24,y:h*0.22))
                    leftTop.addCurve(to:CGPoint(x:w*0.48,y:h*0.56),control1:CGPoint(x:w*0.16,y:h*0.42),control2:CGPoint(x:w*0.30,y:h*0.56))
                    leftTop.closeSubpath()
                    var rightTop = Path()
                    rightTop.move(to:CGPoint(x:w*0.52,y:h*0.50))
                    rightTop.addCurve(to:CGPoint(x:w*0.80,y:h*0.26),control1:CGPoint(x:w*0.62,y:h*0.24),control2:CGPoint(x:w*0.76,y:h*0.22))
                    rightTop.addCurve(to:CGPoint(x:w*0.52,y:h*0.56),control1:CGPoint(x:w*0.84,y:h*0.42),control2:CGPoint(x:w*0.70,y:h*0.56))
                    rightTop.closeSubpath()
                    var leftBot = Path()
                    leftBot.move(to:CGPoint(x:w*0.48,y:h*0.58))
                    leftBot.addCurve(to:CGPoint(x:w*0.28,y:h*0.76),control1:CGPoint(x:w*0.34,y:h*0.60),control2:CGPoint(x:w*0.26,y:h*0.68))
                    leftBot.addCurve(to:CGPoint(x:w*0.48,y:h*0.66),control1:CGPoint(x:w*0.34,y:h*0.80),control2:CGPoint(x:w*0.44,y:h*0.74))
                    leftBot.closeSubpath()
                    var rightBot = Path()
                    rightBot.move(to:CGPoint(x:w*0.52,y:h*0.58))
                    rightBot.addCurve(to:CGPoint(x:w*0.72,y:h*0.76),control1:CGPoint(x:w*0.66,y:h*0.60),control2:CGPoint(x:w*0.74,y:h*0.68))
                    rightBot.addCurve(to:CGPoint(x:w*0.52,y:h*0.66),control1:CGPoint(x:w*0.66,y:h*0.80),control2:CGPoint(x:w*0.56,y:h*0.74))
                    rightBot.closeSubpath()
                    ctx.fill(leftTop,with:.color(ink))
                    ctx.fill(rightTop,with:.color(ink))
                    ctx.fill(leftBot,with:.color(ink))
                    ctx.fill(rightBot,with:.color(ink))
                }
            }
            .frame(width:size,height:size)
        case 0:
            // Nightscout: iconic teal-green badge with owl silhouette
            ZStack {
                RoundedRectangle(cornerRadius:radius)
                    .fill(Color(red:0.11,green:0.54,blue:0.48))
                Canvas { ctx, size in
                    let w = size.width, h = size.height
                    let body = Path(roundedRect:CGRect(x:w*0.24,y:h*0.22,width:w*0.52,height:h*0.56),cornerRadius:w*0.24)
                    ctx.stroke(body,with:.color(.white),lineWidth:w*0.08)
                    ctx.fill(Path(ellipseIn:CGRect(x:w*0.33,y:h*0.38,width:w*0.13,height:h*0.13)),with:.color(.white))
                    ctx.fill(Path(ellipseIn:CGRect(x:w*0.54,y:h*0.38,width:w*0.13,height:h*0.13)),with:.color(.white))
                    var beak = Path()
                    beak.move(to:CGPoint(x:w*0.46,y:h*0.54))
                    beak.addLine(to:CGPoint(x:w*0.54,y:h*0.54))
                    beak.addLine(to:CGPoint(x:w*0.50,y:h*0.62))
                    beak.closeSubpath()
                    ctx.fill(beak,with:.color(.white))
                }
            }
            .frame(width:size,height:size)
        default:
            ZStack {
                RoundedRectangle(cornerRadius:radius)
                    .fill(SugarTheme.accent.opacity(0.16))
                Image(systemName:"play.fill")
                    .font(.system(size:size*0.44,weight:.bold))
                    .foregroundStyle(SugarTheme.accent)
            }
            .frame(width:size,height:size)
        }
        }
    }
}
