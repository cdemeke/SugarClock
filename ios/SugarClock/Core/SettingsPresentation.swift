import Foundation
import Combine

/// Device-compatible rules; named locations avoid ambiguous regional abbreviations.
/// Rules checked against IANA tzdb 2026c (https://data.iana.org/time-zones/tzdb/).
struct ClockTimeZone:Identifiable {
    let name:String
    let posix:String
    let observesDaylightSaving:Bool
    var id:String {posix}
    static let choices:[ClockTimeZone]=CompanionSpec.timeZones.map {
        .init(name:$0.name,posix:$0.posix,observesDaylightSaving:$0.observesDaylightSaving)
    }
    static func matching(_ value:String)->ClockTimeZone? {
        if let exact=choices.first(where:{$0.posix==value}) {return exact}
        // Explicit 02:00 transition times and an optional positive offset sign
        // outside quoted <...> abbreviations (e.g. EST+5 -> EST5) are equivalent.
        let normalized=value
            .replacingOccurrences(of:"/0?2(?::00)?(?=,|$)",with:"",options:.regularExpression)
            .replacingOccurrences(of:"(?<![<0-9])\\+(?=[0-9])",with:"",options:.regularExpression)
        return choices.first {$0.posix==normalized}
    }
    /// Best-match POSIX rule for the iPhone's current IANA time zone.
    /// Returns an exact IANA rule when known, synthesizes a fixed-offset POSIX
    /// rule for non-DST zones (so no location is silently mapped to UTC or given
    /// bogus DST rules), and returns `nil` for unknown DST-observing zones so
    /// callers can preserve the clock's existing setting instead of guessing.
    static func forPhoneTimeZone(_ timeZone:TimeZone = .current)->ClockTimeZone? {
        if let posix=CompanionSpec.ianaToPosix[timeZone.identifier],let match=choices.first(where:{$0.posix==posix}) {
            return match
        }
        // Determine standard (non-DST) UTC offset reliably across both hemispheres.
        var calendar=Calendar(identifier:.gregorian)
        calendar.timeZone=TimeZone(secondsFromGMT:0)!
        let year=calendar.component(.year,from:Date())
        let jan=calendar.date(from:DateComponents(year:year,month:1,day:1)) ?? Date()
        let jul=calendar.date(from:DateComponents(year:year,month:7,day:1)) ?? Date()
        let standardOffset=min(timeZone.secondsFromGMT(for:jan),timeZone.secondsFromGMT(for:jul))
        let hasDST=timeZone.nextDaylightSavingTimeTransition != nil
        if !hasDST {
            // Prefer a named non-DST choice when the offset matches exactly.
            if let posix=CompanionSpec.fixedOffsetToPosix[standardOffset],let match=choices.first(where:{$0.posix==posix}) {
                return match
            }
            return fixedOffsetRule(secondsFromGMT:standardOffset,identifier:timeZone.identifier)
        }
        // Only apply regional DST rules when the IANA region matches; never guess
        // US/EU daylight saving transitions for unrelated countries.
        if timeZone.identifier.hasPrefix("Europe/") {
            switch standardOffset {
            case 0:    return choices.first {$0.posix=="GMT0BST,M3.5.0/1,M10.5.0"}
            case 3600: return choices.first {$0.posix=="CET-1CEST,M3.5.0,M10.5.0/3"}
            case 7200: return choices.first {$0.posix=="EET-2EEST,M3.5.0/3,M10.5.0/4"}
            default:   return nil
            }
        }
        return nil
    }
    /// Synthesizes a POSIX TZ string for a fixed-offset (non-DST) zone.
    /// POSIX offsets invert the ISO sign: UTC+4 is `<+04>-4`, UTC-5 is `<-05>5`.
    private static func fixedOffsetRule(secondsFromGMT:Int,identifier:String)->ClockTimeZone? {
        guard secondsFromGMT % 60 == 0 else {return nil}
        let totalMinutes=secondsFromGMT / 60
        let absMinutes=abs(totalMinutes)
        let hours=absMinutes / 60
        let minutes=absMinutes % 60
        guard hours <= 14 else {return nil}
        let isoSign=totalMinutes >= 0 ? "+":"-"
        let posixSign=totalMinutes > 0 ? "-":""
        let label=minutes == 0
            ? String(format:"<%@%02d>",isoSign,hours)
            : String(format:"<%@%02d%02d>",isoSign,hours,minutes)
        let offset=minutes == 0 ? "\(posixSign)\(hours)" : String(format:"%@%d:%02d",posixSign,hours,minutes)
        let posix=label + offset
        guard posix.utf8.count <= 63 else {return nil}
        let city=identifier.split(separator:"/").last.map {String($0).replacingOccurrences(of:"_",with:" ")} ?? "Local"
        let displayOffset=minutes == 0
            ? String(format:"UTC%@%d",isoSign,hours)
            : String(format:"UTC%@%d:%02d",isoSign,hours,minutes)
        return ClockTimeZone(name:"\(displayOffset) · \(city)",posix:posix,observesDaylightSaving:false)
    }
}

struct NearbyNetwork:Identifiable,Equatable {
    let ssid:String
    let rssi:Int
    let enterprise:Bool
    let open:Bool
    var id:String {ssid}
    var signal:String {rssi >= -60 ? "Strong signal":rssi >= -75 ? "Good signal":"Weak signal"}
    static func sorted(_ results:[[String:Any]])->[NearbyNetwork] {
        var unique:[String:NearbyNetwork]=[:]
        for result in results {
            guard let ssid=result["ssid"] as? String,!ssid.isEmpty else {continue}
            let network=NearbyNetwork(ssid:ssid,rssi:result["rssi"] as? Int ?? -100,enterprise:result["enterprise"] as? Bool ?? false,open:result["auth"] as? Int == 0)
            if unique[ssid]==nil || network.rssi>unique[ssid]!.rssi {unique[ssid]=network}
        }
        return unique.values.sorted {$0.rssi == $1.rssi ? $0.ssid<$1.ssid:$0.rssi>$1.rssi}
    }
}

/// The firmware schedules updates at a whole hour in the clock's configured time zone.
enum ClockUpdateTime {
    static let choices:[Int:String]=Dictionary(uniqueKeysWithValues:(0..<24).map {hour in
        (hour,"\(hour % 12 == 0 ? 12:hour % 12):00 \(hour<12 ? "AM":"PM")")
    })
}

struct SettingsCategory:Identifiable {
    let id:String
    let title:String
    let subtitle:String
    let symbol:String
    let sections:[(String,[String])]
    /// The legacy field is a lossy fish/ghost alias. Never offer both selectors.
    static func preferredFields(_ fields:[[String:Any]])->[[String:Any]] {
        guard fields.contains(where:{$0["key"] as? String=="ambient_character"}) else {return fields}
        return fields.filter {$0["key"] as? String != "ambient_creature"}
    }
    var enableKey:String? {
        ["glucose":"glucose_enabled","time":"time_display_enabled","companions":"ambient_enabled","weather":"weather_enabled","pomodoro":"timer_enabled","stopwatch":"stopwatch_enabled","countdown":"countdown_enabled"][id]
    }
    func supported(by fields:[[String:Any]])->Bool {
        let keys=Set(fields.compactMap {$0["key"] as? String})
        if id=="glucose",keys.contains("data_source") {return true} // Legacy firmware has no master switch.
        return enableKey.map {keys.contains($0)} ?? false
    }
    func enabled(in settings:[String:Any])->Bool? {
        if id=="glucose",settings["glucose_enabled"]==nil,settings["data_source"] != nil {return true}
        return enableKey.flatMap {settings[$0] as? Bool}
    }
    static let all:[SettingsCategory]=[
        .init(id:"glucose",title:"Blood Sugar",subtitle:"Source, credentials and glucose ranges",symbol:"drop",sections:[
            ("Blood sugar readings",["glucose_enabled","data_source","dexcom_username","dexcom_password","dexcom_us","libre_email","libre_password","server_url","auth_token","poll_interval","stale_timeout_min"]),
            ("Reading display",["show_delta"]),
            ("Units and ranges",["use_mmol","thresh_urgent_low","thresh_low","thresh_high","thresh_urgent_high"]),
            ("Glucose alerts",["alert_enabled","alert_mode","alert_low","alert_high","alert_snooze_min","alarm_style","alarm_hz"])]),
        .init(id:"display",title:"Display",subtitle:"Choose how screens cycle",symbol:"sun.max",sections:[
            ("Screen rotation",["auto_cycle_enabled","auto_cycle_sec"])]),
        .init(id:"time",title:"Time",subtitle:"Time zone and clock format",symbol:"moon.stars",sections:[
            ("Time display",["time_display_enabled","timezone","use_24h","date_on_time_screen","date_format"])]),
        .init(id:"companions",title:"Pixel Pets",subtitle:"A little company on your display",symbol:"sparkles",sections:[
            ("Pixel Pets",["ambient_enabled","ambient_character","ambient_creature","ambient_seasonal"])]),
        .init(id:"weather",title:"Weather",subtitle:"Requires an OpenWeather API key and a location.",symbol:"cloud.sun",sections:[
            ("Weather",["weather_enabled","weather_city","weather_api_key","weather_use_f","weather_poll_min"])]),
        .init(id:"pomodoro",title:"Pomodoro",subtitle:"Set your focus and break periods. Use the clock’s buttons to control the timer.",symbol:"timer",sections:[
            ("Pomodoro",["timer_enabled","timer_work_min","timer_break_min","timer_long_break_min","timer_sessions","timer_buzzer"])]),
        .init(id:"stopwatch",title:"Stopwatch",subtitle:"Use the clock’s buttons to control the stopwatch.",symbol:"stopwatch",sections:[
            ("Stopwatch",["stopwatch_enabled"])]),
        .init(id:"countdown",title:"Countdown",subtitle:"Count down to an event.",symbol:"calendar.badge.clock",sections:[
            ("Countdown",["countdown_enabled","countdown_name","countdown_target"])])
    ]
}

extension ClockModel {
    func draftInt(_ key: String, fallback: Int) -> Int {
        if let s = settingsDraft.text[key], let n = Double(s.replacingOccurrences(of: ",", with: ".")) {
            return Int(n.rounded())
        }
        return settings[key] as? Int ?? fallback
    }
    func updateDraftInt(_ value: Int, key: String) {
        var d = settingsDraft; d.setText(String(value), key: key); setDraft(d)
    }
}

/// The slider publishes only to its own controls. Never hold a copy of the
/// draft across a drag, since other fields can change before release.
@MainActor final class BrightnessSliderEdit: ObservableObject {
    enum Scale { case percent, raw }
    private let scale: Scale
    private struct Drag {
        let session: UUID
        let initialText: String?
        var value: Int?
        var cancelled = false
    }
    @Published private var drag: Drag?

    init(scale: Scale = .percent) { self.scale = scale }

    private func preview(in model: ClockModel) -> Int? {
        guard let drag, drag.session == model.draftSessionID,
              drag.initialText == model.settingsDraft.text["brightness"] else { return nil }
        return drag.value
    }

    func percent(in model: ClockModel) -> Int {
        if let value = preview(in: model) { return value }
        let raw = model.draftInt("brightness", fallback: 100)
        return max(5, min(100, Int((Double(raw) / 255.0 * 100.0).rounded())))
    }

    func rawText(in model: ClockModel) -> String {
        if let value = preview(in: model) { return String(value) }
        return model.settingsDraft.text["brightness"] ?? ""
    }

    func setRawText(_ text: String, session: UUID, model: ClockModel) {
        guard session == model.draftSessionID, model.canEditSettingsDraft,
              brightnessField(in: model) != nil else { return }
        cancel()
        var draft = model.settingsDraft
        draft.setText(text, key: "brightness")
        model.setDraft(draft)
    }

    func editingChanged(_ editing: Bool, session: UUID, model: ClockModel) {
        if editing {
            guard session == model.draftSessionID, model.canEditSettingsDraft else { return }
            if drag?.session != session {
                drag = Drag(session: session, initialText: model.settingsDraft.text["brightness"])
            }
        } else {
            finish(session: session, model: model)
        }
    }

    func set(_ value: Double, session: UUID, model: ClockModel) {
        guard session == model.draftSessionID, model.canEditSettingsDraft else { return }
        let step = scale == .raw ? Int(max(1, min(255, value)).rounded())
                                 : Int(max(5, min(100, value)).rounded())
        if drag?.session == session {
            guard drag?.cancelled == false else { return }
            drag?.value = step
        } else {
            // Accessibility adjustments can arrive without a drag.
            commit(step, model: model)
        }
    }

    // Ignore remaining samples from the same gesture after typing or discard.
    func cancel() {
        guard let current = drag else { return }
        drag = Drag(session: current.session, initialText: current.initialText, cancelled: true)
    }

    // Send takes a snapshot. Keep buffering any further movement until release.
    func flushForSend(in model: ClockModel) {
        guard preview(in: model) != nil else { return }
        let session = model.draftSessionID
        finish(session: session, model: model)
        editingChanged(true, session: session, model: model)
    }

    func finish(session: UUID, model: ClockModel) {
        guard drag?.session == session else { return }
        let value = preview(in: model)
        drag = nil
        guard let value else { return }
        commit(value, model: model)
    }

    private func brightnessField(in model: ClockModel) -> [String: Any]? {
        model.fields.first {
            $0["key"] as? String == "brightness" && (scale == .percent || $0["type"] as? String == "int")
        }
    }

    private func commit(_ step: Int, model: ClockModel) {
        guard model.canEditSettingsDraft, let field = brightnessField(in: model) else { return }
        let raw: Int
        switch scale {
        case .raw:
            guard step >= (field["min"] as? Int ?? 1), step <= (field["max"] as? Int ?? 255) else { return }
            raw = step
        case .percent:
            // Several raw values display as the same percentage. Returning to
            // it should preserve the exact value, even on a failed save retry.
            if step == percent(in: model) {
                if !model.draftStorageMessage.isEmpty { model.setDraft(model.settingsDraft) }
                return
            }
            raw = Int((Double(step) / 100.0 * 255.0).rounded())
        }
        if String(raw) != model.settingsDraft.text["brightness"] || !model.draftStorageMessage.isEmpty {
            model.updateDraftInt(raw, key: "brightness")
        }
    }
}
