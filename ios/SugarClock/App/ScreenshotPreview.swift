#if DEBUG
import SwiftUI

/// Explicit simulator screenshot fixture. Uses the production views, never a radio,
/// credentials, saved user preferences or an automatic fallback from a connection.
struct ScreenshotPreview:View {
    static var requestedScreen:String? {
        ProcessInfo.processInfo.environment["SUGARCLOCK_SCREENSHOT"] ??
            ProcessInfo.processInfo.arguments.first(where:{$0.hasPrefix("--sugarclock-screenshot=")})?
                .replacingOccurrences(of:"--sugarclock-screenshot=",with:"")
    }
    @EnvironmentObject var model:ClockModel
    let screen:String
    private var cleanCapture:Bool {
        ProcessInfo.processInfo.environment["SUGARCLOCK_SCREENSHOT_CLEAN"] == "1"
    }
    var body:some View {
        Group {
            if ["clocks","clocks-empty","clocks-connecting","clocks-offline","clocks-searching","clocks-syncing"].contains(screen) {MyClocksView()}
            else if screen=="v2-welcome" {OnboardingFlowView(bluetooth:model.bluetooth,previewScreen:.welcome)}
            else if screen=="v2-plug" {OnboardingFlowView(bluetooth:model.bluetooth,previewScreen:.plugIn)}
            else if screen=="v2-plug-help" {OnboardingFlowView(bluetooth:model.bluetooth,previewScreen:.plugIn,plugHelp:true)}
            else if screen=="v2-found-wifi" {OnboardingFlowView(bluetooth:model.bluetooth,previewScreen:.foundWiFi)}
            else if screen=="v2-enter-code" {OnboardingFlowView(bluetooth:model.bluetooth,previewScreen:.enterCode)}
            else if screen=="v2-failed" {OnboardingFlowView(bluetooth:model.bluetooth,previewScreen:.failedPair)}
            else if screen=="v2-say-hi" {OnboardingFlowView(bluetooth:model.bluetooth,previewScreen:.sayHi)}
            else if screen=="v2-room" {OnboardingFlowView(bluetooth:model.bluetooth,previewScreen:.room)}
            else if screen=="v2-wifi" {OnboardingFlowView(bluetooth:model.bluetooth,previewScreen:.wifi)}
            else if screen=="v2-wifi-pw" {OnboardingFlowView(bluetooth:model.bluetooth,previewScreen:.wifi,wifiSheet:true)}
            else if screen=="v2-source" {OnboardingFlowView(bluetooth:model.bluetooth,previewScreen:.source)}
            else if screen=="v2-signin" {OnboardingFlowView(bluetooth:model.bluetooth,previewScreen:.signIn,source:1)}
            else if screen=="v2-alarms" {OnboardingFlowView(bluetooth:model.bluetooth,previewScreen:.alarms)}
            else if screen=="v2-done" {OnboardingFlowView(bluetooth:model.bluetooth,previewScreen:.done)}
            else if screen=="wizard-pair" {
                SetupWizardView(previewStep:nil,pairingTarget:PairingTarget(id:UUID(),name:"SugarClock-DC20F8"))
            } else if screen=="wizard-step1" {
                SetupWizardView(previewStep:.identify)
            } else if screen=="wizard-step2-list" {
                SetupWizardView(previewStep:.wifi)
            } else if screen=="wizard-step2-password" {
                SetupWizardView(previewStep:.wifi,selectedSSID:"Home Wi-Fi")
            } else if screen=="wizard-step3-dexcom" {
                SetupWizardView(previewStep:.glucose,dataSource:1)
            } else if screen=="wizard-step3-libre" {
                SetupWizardView(previewStep:.glucose,dataSource:3)
            } else if screen=="wizard-step3-nightscout" {
                SetupWizardView(previewStep:.glucose,dataSource:0)
            } else if screen=="wizard-step3-demo" {
                SetupWizardView(previewStep:.glucose,dataSource:2)
            } else if screen=="wizard-step4" {
                SetupWizardView(previewStep:.defaults,alertEnabled:true)
            } else {
                NavigationStack {
                    switch screen {
                    case "add-clock":
                        SugarScreen {
                            SugarCard(title:"Nearby with Bluetooth") {
                                Text("Tap your clock below to pair and set it up.")
                                    .font(.subheadline).foregroundStyle(SugarTheme.secondary)
                                DestinationRow(title:"SugarClock-DC20F8",subtitle:"Right next to you · Tap to pair",symbol:"plus.circle")
                                Divider()
                                DestinationRow(title:"SugarClock-00C32D",subtitle:"Already in My Clocks (Bedside Clock) · Tap to open",symbol:"checkmark.circle",status:.connected)
                                Button {} label:{Label("Search nearby",systemImage:"magnifyingglass")}
                                    .buttonStyle(SugarButtonStyle(prominent:false))
                            }
                            SugarCard(title:"On your Wi-Fi") {
                                Text("Clocks on the same Wi-Fi as this iPhone connect instantly, without pairing.")
                                    .font(.subheadline).foregroundStyle(SugarTheme.secondary)
                                DestinationRow(title:"SugarClock-0C7917",subtitle:"192.168.1.55 · Firmware 0.3.6",symbol:"wifi")
                                Button {} label:{Label("Search Wi-Fi",systemImage:"magnifyingglass")}
                                    .buttonStyle(SugarButtonStyle(prominent:false))
                                DisclosureGroup("Enter the clock’s address") { EmptyView() }.font(.subheadline).tint(SugarTheme.accent)
                            }
                        }.navigationTitle("Add clock")
                    case "nearby-networks":
                        SugarScreen {
                            Text("Choose a 2.4 GHz network for your clock.").font(.subheadline).foregroundStyle(SugarTheme.secondary)
                            SugarCard {
                                ForEach(NearbyNetwork.sorted(model.networks)) {network in
                                    HStack(spacing:12) {
                                        Image(systemName:"wifi").foregroundStyle(SugarTheme.accent)
                                        VStack(alignment:.leading,spacing:4) {
                                            Text(network.ssid).foregroundStyle(SugarTheme.text)
                                            Text(network.signal).font(.caption).foregroundStyle(SugarTheme.secondary)
                                        }
                                        Spacer()
                                        if !network.open {Image(systemName:"lock.fill").foregroundStyle(SugarTheme.secondary)}
                                    }.frame(minHeight:44)
                                    Divider()
                                }
                                Button {} label:{Label("Search again",systemImage:"arrow.clockwise")}
                                    .buttonStyle(SugarButtonStyle(prominent:false))
                            }
                        }.navigationTitle("Nearby networks")
                    case "all-settings":AllSettingsView()
                    case "keychain-smoke":SugarScreen {Text(KeychainSmokeCheck.run()).accessibilityIdentifier("keychain-check-result")}
                    case "pending-review":PendingSettingsReview()
                    case "pending-sheet", "offline-edit", "offline-edit-large", "syncing-edit", "waiting-update", "waiting-update-large":SettingEditor(field:["key":"brightness","type":"int","min":1,"max":255])
                    case "display", "display-accessibility":ConfigurationView(category:SettingsCategory.all.first {$0.id=="display"}!)
                    case "time", "time-off", "time-large":ConfigurationView(category:SettingsCategory.all.first {$0.id=="time"}!)
                    case "companions", "companions-off", "companions-ghost", "companions-large", "companions-maple", "companions-legacy":ConfigurationView(category:SettingsCategory.all.first {$0.id=="companions"}!)
                    case "glucose", "glucose-off":BloodSugarView()
                    case "alerts", "alerts-off", "alerts-blocked":AlarmsView()
                    case "weather", "pomodoro", "stopwatch", "countdown", "system":ConfigurationView(category:SettingsCategory.all.first {$0.id==screen}!)
                    case "clock-settings":ClockDetailsView()
                    case "wifi", "wifi-enterprise":WiFiView()
                    case "diagnostics":DiagnosticsView()
                    case "firmware":FirmwareView()
                    case "update-time":SettingEditor(field:["key":"auto_update_hour","type":"int","min":0,"max":23])
                    case "brightness", "saved", "saved-large", "saved-expired", "save-unconfirmed", "checking":SettingEditor(field:["key":"brightness","type":"int","min":1,"max":255])
                    case "secret":SettingEditor(field:["key":"dexcom_password","type":"secret","max_length":63])
                    case "troubleshooting":TroubleshootingView()
                    default:DeviceView()
                    }
                }
            }
        }
        .tint(SugarTheme.accent)
        .dynamicTypeSize(["time-large","display-accessibility","saved-large","loading-large","companions-large","waiting-update-large","offline-edit-large"].contains(screen) ? .accessibility3:.large)
        .safeAreaInset(edge:.top) {
            if !cleanCapture {
                Label("SCREENSHOT PREVIEW · SAMPLE DATA",systemImage:"photo")
                    .font(.system(size:10,weight:.semibold)).frame(maxWidth:.infinity).padding(10)
                    .background(Color(uiColor:.secondarySystemBackground))
                    .overlay(alignment:.bottom) {Divider()}
            }
        }
        .allowsHitTesting(false)
    }
    @MainActor static func makeModel()->ClockModel {
        let model=ClockModel(enableBluetooth:false,loadSaved:false)
        let clock=SavedClock(id:"AABBCC123456",peripheral:UUID(uuidString:"11111111-1111-1111-1111-111111111111")!,nickname:"Bedside Clock",host:"192.168.1.82")
        model.clocks=[clock,SavedClock(id:"AABBCC654321",peripheral:UUID(uuidString:"22222222-2222-2222-2222-222222222222")!,nickname:"Kitchen Clock",host:"192.168.1.55")]
        model.selected=clock
        model.hello=["firmware":"0.3.6","device_id":clock.id,"capabilities":["settings.patch","schema","wifi.trial","ota.signed_wifi","identify","alarm.test"]]
        model.settings=["wifi_ssid":"Home Wi-Fi","wifi_security":0,"wifi_password_configured":true,"data_source":1,"dexcom_username":"alex.follower","server_url_configured":true,"auth_token_configured":true,"libre_email_configured":false,"libre_password_configured":false,"poll_interval":60,"stale_timeout_min":20,"default_mode":0,"show_delta":true,"time_display_enabled":true,"auto_cycle_enabled":false,"auto_cycle_sec":10,"thresh_urgent_low":55,"thresh_low":70,"thresh_high":180,"thresh_urgent_high":250,"dexcom_password_configured":true,"dexcom_us":true,"brightness":77,"auto_brightness":false,"use_mmol":false,"alert_enabled":true,"alert_mode":0,"alarm_style":0,"alarm_hz":2800,"ambient_character":0]
        model.status=["wifi":"Connected","wifi_ip":"192.168.1.82","glucose":150,"trend":"Falling","delta":-50,"delta_valid":true,"trial":"idle","configuration_saved":true,"network_saved":true,"internet_dns":1,"provider_reachable":1,"data_received":true,"provider_http":200,"data_age_ms":42000,
                      "ota":["current_version":"0.3.6","state":"idle","progress":0,"pending_verification":false]]
        model.fields=[
            ["key":"data_source","type":"int","min":0,"max":3],
            ["key":"server_url","type":"secret","max_length":255],
            ["key":"auth_token","type":"secret","max_length":255],
            ["key":"dexcom_username","type":"text","max_length":63],
            ["key":"dexcom_us","type":"bool"],
            ["key":"libre_email","type":"secret","max_length":63],
            ["key":"libre_password","type":"secret","max_length":63],
            ["key":"poll_interval","type":"int","min":15,"max":3600],
            ["key":"stale_timeout_min","type":"int","min":5,"max":60],
            ["key":"default_mode","type":"int","min":0,"max":3],
            ["key":"show_delta","type":"bool"],
            ["key":"time_display_enabled","type":"bool"],
            ["key":"auto_cycle_enabled","type":"bool"],
            ["key":"auto_cycle_sec","type":"int","min":3,"max":300],
            ["key":"thresh_urgent_low","type":"int","min":20,"max":600],
            ["key":"thresh_low","type":"int","min":20,"max":600],
            ["key":"thresh_high","type":"int","min":20,"max":600],
            ["key":"thresh_urgent_high","type":"int","min":20,"max":600],
            ["key":"dexcom_password","type":"secret"],
            ["key":"brightness","type":"int","min":1,"max":255],
            ["key":"auto_brightness","type":"bool"],
            ["key":"use_mmol","type":"bool"],
            ["key":"alert_enabled","type":"bool"],
            ["key":"alert_mode","type":"int","min":0,"max":2],
            ["key":"alarm_style","type":"int","min":0,"max":4],
            ["key":"alarm_hz","type":"int","min":200,"max":8000],
            ["key":"auto_update_enabled","type":"bool"],
            ["key":"auto_update_hour","type":"int","min":0,"max":23]
        ]
        model.settings.merge(["glucose_enabled":true,"timezone":"EST5EDT,M3.2.0,M11.1.0","use_24h":false,"date_on_time_screen":true,"date_format":0,"ambient_enabled":true,"ambient_character":0,"ambient_seasonal":true,"alert_low":70,"alert_high":250,"alert_snooze_min":15,"auto_cycle_enabled":true,"auto_update_enabled":true,"auto_update_hour":3]) {_,new in new}
        model.fields += [
            ["key":"glucose_enabled","type":"bool"],
            ["key":"timezone","type":"text","max_length":63],
            ["key":"use_24h","type":"bool"],
            ["key":"date_on_time_screen","type":"bool"],
            ["key":"date_format","type":"int","min":0,"max":2],
            ["key":"ambient_enabled","type":"bool"],
            ["key":"ambient_character","type":"int","min":0,"max":6],
            ["key":"ambient_seasonal","type":"bool"],
            ["key":"alert_low","type":"int","min":20,"max":600],
            ["key":"alert_high","type":"int","min":20,"max":600],
            ["key":"alert_snooze_min","type":"int","min":1,"max":120]
        ]
        model.settings.merge(["weather_enabled":false,"weather_city":"New York,US","weather_api_key_configured":false,"weather_use_f":true,"weather_poll_min":30,"timer_enabled":false,"timer_work_min":25,"timer_break_min":5,"timer_long_break_min":15,"timer_sessions":4,"timer_buzzer":true,"stopwatch_enabled":false,"countdown_enabled":false,"countdown_name":"Vacation","countdown_target":1800000000,"sysmon_enabled":false,"sysmon_label":"CPU","sysmon_display_mode":0,"sysmon_warn_pct":70,"sysmon_crit_pct":90]) {_,new in new}
        model.fields += [
            ["key":"weather_enabled","type":"bool"],["key":"weather_city","type":"text","max_length":63],
            ["key":"weather_api_key","type":"secret","max_length":63],["key":"weather_use_f","type":"bool"],["key":"weather_poll_min","type":"int","min":5,"max":60],
            ["key":"timer_enabled","type":"bool"],["key":"timer_work_min","type":"int","min":1,"max":120],
            ["key":"timer_break_min","type":"int","min":1,"max":60],["key":"timer_long_break_min","type":"int","min":1,"max":60],
            ["key":"timer_sessions","type":"int","min":1,"max":12],["key":"timer_buzzer","type":"bool"],
            ["key":"stopwatch_enabled","type":"bool"],["key":"countdown_enabled","type":"bool"],
            ["key":"countdown_name","type":"text","max_length":31],["key":"countdown_target","type":"int","min":0,"max":2147483647],
            ["key":"sysmon_enabled","type":"bool"],["key":"sysmon_label","type":"text","max_length":15],
            ["key":"sysmon_display_mode","type":"int","min":0,"max":1],["key":"sysmon_warn_pct","type":"int","min":0,"max":100],["key":"sysmon_crit_pct","type":"int","min":0,"max":100]
        ]
        model.networks=[
            ["ssid":"Home Wi-Fi","rssi":-42,"auth":3,"enterprise":false],
            ["ssid":"Studio_2.4G","rssi":-56,"auth":3,"enterprise":false],
            ["ssid":"Guest Network","rssi":-67,"auth":0,"enterprise":false],
            ["ssid":"Office-Corp","rssi":-74,"auth":5,"enterprise":true]
        ]
        let screen=ScreenshotPreview.requestedScreen ?? ""
        if screen=="clocks-empty" {
            model.clocks=[]
            model.selected=nil
        }
        if ["device-needs-setup","wizard-step1","wizard-step2-list","wizard-step2-password","wizard-step3-dexcom","wizard-step3-libre","wizard-step3-nightscout","wizard-step3-demo","wizard-step4"].contains(screen) {
            if screen=="device-needs-setup" || screen.hasPrefix("wizard-step2") {
                model.settings["wifi_ssid"]=""
                model.settings["wifi_password_configured"]=false
                model.status["wifi"]="SETUP AP"
                model.status["network_saved"]=false
            }
            if screen=="device-needs-setup" || screen.hasPrefix("wizard-step3") {
                model.settings["dexcom_username"]=""
                model.settings["dexcom_password_configured"]=false
                model.settings["server_url_configured"]=false
                model.settings["auth_token_configured"]=false
                model.status["data_received"]=false
            }
        }
        if ["wifi", "wifi-enterprise"].contains(screen) {
            let enterprise=screen=="wifi-enterprise"
            let readback:[String:Any]=["wifi_ssid":enterprise ? "Office Wi-Fi":"Home Wi-Fi",
                "wifi_security":enterprise ? 1:0,"wifi_eap_method":1,"wifi_identity":"owner@example.test",
                "wifi_anon_identity":"anonymous@example.test","wifi_validate_ca":true,
                "has_wifi_password":true,"has_wifi_eap_password":true]
            model.settings.merge(LocalClockSchema.settings(fromHTTP:readback)) {$1}
        }
        if let key=SettingsCategory.all.first(where:{$0.id==screen})?.enableKey {model.settings[key]=true}
        if ["glucose-off","alerts-blocked"].contains(screen) {model.settings["glucose_enabled"]=false;model.settings["alert_enabled"]=false}
        if screen=="time-off" {model.settings["time_display_enabled"]=false}
        if screen=="alerts-off" {model.settings["alert_enabled"]=false}
        if screen=="companions-off" {model.settings["ambient_enabled"]=false}
        if screen=="companions-ghost" {model.settings["ambient_character"]=1}
        if screen=="companions-maple" {model.settings["ambient_character"]=6}
        if screen=="companions-legacy" {
            model.settings["ambient_creature"]=model.settings.removeValue(forKey:"ambient_character")
            if let i=model.fields.firstIndex(where:{$0["key"] as? String=="ambient_character"}) {
                model.fields[i]=["key":"ambient_creature","type":"int","min":0,"max":1]
            }
        }
        model.previewConnection(ready:!["checking","quiet","loading","loading-large","offline"].contains(screen))
        if ["saved","saved-large"].contains(screen) {model.previewSave(.saved(Date()))}
        if screen=="saved-expired" {model.previewSave(.saved(Date().addingTimeInterval(-60)))}
        if screen=="save-unconfirmed" {model.previewSave(.unconfirmed)}
        if screen=="checking" {model.previewSave(.checking)}
        if ["checking","quiet","loading","loading-large"].contains(screen) {model.reconnecting=true;model.connectionState="Loading settings…"}
        if ["loading","loading-large"].contains(screen) {model.settings=[:];model.fields=[]}
        if screen=="clocks-connecting" {model.previewConnection(ready:false);model.busy=true;model.reconnecting=true;model.connectionState="Connecting…"}
        if screen=="offline" {model.message="Move closer and try again."}
        if screen=="clocks-offline" {model.previewConnection(ready:false)}
        if screen=="clocks-searching" {model.previewConnection(ready:false);model.reconnecting=true;model.connectionState="Looking for your clock on Wi-Fi…"}
        if screen=="clocks-syncing" {model.previewConnection(ready:false);model.reconnecting=true;model.connectionState="Loading settings…"}
        if screen=="operation" {model.busy=true;model.operationTitle="Refreshing settings…"}
        model.previewSettingsUpdate(.idle)
        model.setDraft(SettingsDraft(settings:model.settings,fields:model.fields))
        if ["pending-review","pending-sheet","pending-home","offline-edit","offline-edit-large","syncing-edit","waiting-update","waiting-update-large"].contains(screen) {
            var draft=model.settingsDraft
            draft.setText("120",key:"brightness")
            draft.setBool(true,key:"use_24h")
            draft.setText("1",key:"ambient_character")
            model.setDraft(draft)
            model.previewConnection(ready:false)
            model.connectionState="Not connected"
        }
        if screen=="syncing-edit" {model.reconnecting=true;model.connectionState="Loading settings…"}
        if ["waiting-update","waiting-update-large"].contains(screen) {model.previewSettingsUpdate(.waiting)}
        model.updateMessage="Sample state: firmware is up to date."
        return model
    }
}
#endif
