import Foundation

/// Device-compatible rules; named locations avoid ambiguous regional abbreviations.
/// Rules checked against IANA tzdb 2026c (https://data.iana.org/time-zones/tzdb/).
struct ClockTimeZone:Identifiable {
    let name:String
    let posix:String
    let observesDaylightSaving:Bool
    var id:String {posix}
    static let choices:[ClockTimeZone]=[
        .init(name:"Eastern · New York",posix:"EST5EDT,M3.2.0,M11.1.0",observesDaylightSaving:true),
        .init(name:"Central · Chicago",posix:"CST6CDT,M3.2.0,M11.1.0",observesDaylightSaving:true),
        .init(name:"Mountain · Denver",posix:"MST7MDT,M3.2.0,M11.1.0",observesDaylightSaving:true),
        .init(name:"Pacific · Los Angeles",posix:"PST8PDT,M3.2.0,M11.1.0",observesDaylightSaving:true),
        .init(name:"Alaska · Anchorage",posix:"AKST9AKDT,M3.2.0,M11.1.0",observesDaylightSaving:true),
        .init(name:"Hawaii · Honolulu",posix:"HST10",observesDaylightSaving:false),
        .init(name:"Arizona · Phoenix",posix:"MST7",observesDaylightSaving:false),
        .init(name:"Atlantic · Halifax",posix:"AST4ADT,M3.2.0,M11.1.0",observesDaylightSaving:true),
        .init(name:"Brazil · São Paulo",posix:"<-03>3",observesDaylightSaving:false),
        .init(name:"Greenwich Mean Time · GMT",posix:"GMT0",observesDaylightSaving:false),
        .init(name:"Coordinated Universal Time · UTC",posix:"UTC0",observesDaylightSaving:false),
        .init(name:"United Kingdom · London",posix:"GMT0BST,M3.5.0/1,M10.5.0",observesDaylightSaving:true),
        .init(name:"Central Europe · Paris",posix:"CET-1CEST,M3.5.0,M10.5.0/3",observesDaylightSaving:true),
        .init(name:"Eastern Europe · Athens",posix:"EET-2EEST,M3.5.0/3,M10.5.0/4",observesDaylightSaving:true),
        .init(name:"East Africa · Addis Ababa",posix:"EAT-3",observesDaylightSaving:false),
        .init(name:"Gulf · Dubai",posix:"<+04>-4",observesDaylightSaving:false),
        .init(name:"India · Kolkata",posix:"IST-5:30",observesDaylightSaving:false),
        .init(name:"China · Shanghai",posix:"CST-8",observesDaylightSaving:false),
        .init(name:"Japan · Tokyo",posix:"JST-9",observesDaylightSaving:false),
        .init(name:"Australia · Sydney",posix:"AEST-10AEDT,M10.1.0,M4.1.0/3",observesDaylightSaving:true),
        .init(name:"New Zealand · Auckland",posix:"NZST-12NZDT,M9.5.0,M4.1.0/3",observesDaylightSaving:true)
    ]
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
        let ianaToPosix:[String:String]=[
            "America/New_York":"EST5EDT,M3.2.0,M11.1.0","America/Detroit":"EST5EDT,M3.2.0,M11.1.0",
            "America/Toronto":"EST5EDT,M3.2.0,M11.1.0","America/Indiana/Indianapolis":"EST5EDT,M3.2.0,M11.1.0",
            "America/Chicago":"CST6CDT,M3.2.0,M11.1.0","America/Winnipeg":"CST6CDT,M3.2.0,M11.1.0",
            "America/Denver":"MST7MDT,M3.2.0,M11.1.0","America/Edmonton":"MST7MDT,M3.2.0,M11.1.0",
            "America/Phoenix":"MST7",
            "America/Los_Angeles":"PST8PDT,M3.2.0,M11.1.0","America/Vancouver":"PST8PDT,M3.2.0,M11.1.0",
            "America/Anchorage":"AKST9AKDT,M3.2.0,M11.1.0",
            "America/Halifax":"AST4ADT,M3.2.0,M11.1.0",
            "America/Sao_Paulo":"<-03>3","America/Argentina/Buenos_Aires":"<-03>3",
            "Pacific/Honolulu":"HST10",
            "Europe/London":"GMT0BST,M3.5.0/1,M10.5.0","Europe/Dublin":"GMT0BST,M3.5.0/1,M10.5.0",
            "Europe/Paris":"CET-1CEST,M3.5.0,M10.5.0/3","Europe/Berlin":"CET-1CEST,M3.5.0,M10.5.0/3",
            "Europe/Madrid":"CET-1CEST,M3.5.0,M10.5.0/3","Europe/Rome":"CET-1CEST,M3.5.0,M10.5.0/3",
            "Europe/Amsterdam":"CET-1CEST,M3.5.0,M10.5.0/3","Europe/Zurich":"CET-1CEST,M3.5.0,M10.5.0/3",
            "Europe/Brussels":"CET-1CEST,M3.5.0,M10.5.0/3","Europe/Vienna":"CET-1CEST,M3.5.0,M10.5.0/3",
            "Europe/Stockholm":"CET-1CEST,M3.5.0,M10.5.0/3","Europe/Warsaw":"CET-1CEST,M3.5.0,M10.5.0/3",
            "Europe/Athens":"EET-2EEST,M3.5.0/3,M10.5.0/4","Europe/Helsinki":"EET-2EEST,M3.5.0/3,M10.5.0/4",
            "Europe/Bucharest":"EET-2EEST,M3.5.0/3,M10.5.0/4","Europe/Sofia":"EET-2EEST,M3.5.0/3,M10.5.0/4",
            "Africa/Addis_Ababa":"EAT-3","Africa/Nairobi":"EAT-3",
            "Asia/Dubai":"<+04>-4","Asia/Muscat":"<+04>-4",
            "Asia/Kolkata":"IST-5:30","Asia/Calcutta":"IST-5:30",
            "Asia/Shanghai":"CST-8","Asia/Hong_Kong":"CST-8","Asia/Singapore":"CST-8","Asia/Taipei":"CST-8","Australia/Perth":"CST-8",
            "Asia/Tokyo":"JST-9","Asia/Seoul":"JST-9",
            "Australia/Sydney":"AEST-10AEDT,M10.1.0,M4.1.0/3","Australia/Melbourne":"AEST-10AEDT,M10.1.0,M4.1.0/3",
            "Australia/Hobart":"AEST-10AEDT,M10.1.0,M4.1.0/3","Australia/Canberra":"AEST-10AEDT,M10.1.0,M4.1.0/3",
            "Pacific/Auckland":"NZST-12NZDT,M9.5.0,M4.1.0/3",
            "UTC":"UTC0","GMT":"GMT0","Etc/UTC":"UTC0","Etc/GMT":"GMT0"
        ]
        if let posix=ianaToPosix[timeZone.identifier],let match=choices.first(where:{$0.posix==posix}) {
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
            let fixedByOffset:[Int:String]=[
                -36000:"HST10",-25200:"MST7",-10800:"<-03>3",0:"UTC0",
                10800:"EAT-3",14400:"<+04>-4",19800:"IST-5:30",28800:"CST-8",32400:"JST-9"
            ]
            if let posix=fixedByOffset[standardOffset],let match=choices.first(where:{$0.posix==posix}) {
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
        ["glucose":"glucose_enabled","time":"time_display_enabled","companions":"ambient_enabled","weather":"weather_enabled","pomodoro":"timer_enabled","stopwatch":"stopwatch_enabled","countdown":"countdown_enabled","system":"sysmon_enabled"][id]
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
            ("Countdown",["countdown_enabled","countdown_name","countdown_target"])]),
        .init(id:"system",title:"System Monitor",subtitle:"Requires an integration that sends system data to your clock.",symbol:"desktopcomputer",sections:[
            ("System monitor",["sysmon_enabled","sysmon_label","sysmon_display_mode","sysmon_warn_pct","sysmon_crit_pct"])])
    ]
}
