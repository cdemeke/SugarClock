// Compiled with the real LiveDisplayPoller and ClockModel by check_live_preview.sh.
import Foundation

struct FakeClock {
    var mac: String
    /// Older firmware has no X-Device-Id, so the poller asks /api/debug.
    var identityHeader = true
    var readableIdentity = true
    var status = 200
    var pixel: UInt8
    var mode = "GLUCOSE"
    var tag = "\"same\""
    var delay = 0.0
    /// The connection is lost after `delay` instead of answering.
    var drops = false
    var dropCode: URLError.Code = .networkConnectionLost
    var identity: String { LocalClockIdentity.identity(fromMAC: mac)! }
}

/// Answers both the poller (URLProtocol) and the session (LocalHTTP).
final class ClockFixture: URLProtocol, LocalHTTP, @unchecked Sendable {
    private static let lock = NSLock()
    nonisolated(unsafe) private static var clocks: [String: FakeClock] = [:]
    nonisolated(unsafe) private static var log: [String] = []
    nonisolated(unsafe) private static var successors: [String: [FakeClock]] = [:]
    static func place(_ clock: FakeClock?, at host: String) { lock.withLock { clocks[host] = clock } }
    /// Queue a change of address owner after each successive picture request.
    static func replace(at host: String, with clock: FakeClock) { lock.withLock { successors[host, default: []].append(clock) } }
    /// While held, the session's requests wait and only the poller is answered.
    nonisolated(unsafe) private static var held: Set<String> = []
    static func hold(_ host: String, _ on: Bool) { lock.withLock { if on { held.insert(host) } else { held.remove(host) } } }
    static func count(_ host: String, _ path: String = "/api/display/frame") -> Int {
        lock.withLock { log.filter { $0 == host + path }.count }
    }

    /// Nil when nothing answers at the address.
    private static func answer(_ request: URLRequest) -> (HTTPURLResponse, Data, Double, URLError.Code?)? {
        lock.withLock {
            let url = request.url!, host = url.host!
            log.append(host + url.path)
            guard let clock = clocks[host] else { return nil }
            var headers = ["ETag": clock.tag, "X-Display-Mode": clock.mode], code = 200, body = Data()
            switch url.path {
            case "/api/display/frame":
                if clock.identityHeader { headers["X-Device-Id"] = clock.identity }
                code = clock.status
                if code == 200, request.value(forHTTPHeaderField: "If-None-Match") == clock.tag { code = 304 }
                if let next = successors[host]?.first { clocks[host] = next; successors[host]?.removeFirst() }
                if code == 200 { body = Data(repeating: clock.pixel, count: 768) }
            case "/api/debug": body = Data(clock.readableIdentity ? "{\"mac\":\"\(clock.mac)\"}".utf8 : "{}".utf8)
            case "/api/status":
                body = Data(#"{"firmware_version":"0.3.9","hardware":"ulanzi-tc001-esp32-4mb","glucose":112,"valid":true}"#.utf8)
            case "/api/config": body = Data(#"{"brightness":40,"wifi_ssid":"Home","configuration_saved":true}"#.utf8)
            default: body = Data("{}".utf8)
            }
            return (HTTPURLResponse(url: url, statusCode: code, httpVersion: "HTTP/1.1", headerFields: headers)!, body, clock.delay, clock.drops ? clock.dropCode : nil)
        }
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    private var reply: Timer?
    override func stopLoading() { reply?.invalidate() }
    override func startLoading() {
        guard let (response, body, delay, failure) = Self.answer(request) else {
            client?.urlProtocol(self, didFailWithError: URLError(.cannotConnectToHost))
            return
        }
        // All requests share one loading thread, so wait on its run loop.
        reply = .scheduledTimer(withTimeInterval: delay, repeats: false) { [self] _ in
            if let failure { client?.urlProtocol(self, didFailWithError: URLError(failure)); return }
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: body)
            client?.urlProtocolDidFinishLoading(self)
        }
    }

    func send(_ request: URLRequest) async throws -> (Data, Int) {
        while Self.lock.withLock({ Self.held.contains(request.url!.host!) }) { try await Task.sleep(nanoseconds: 2_000_000) }
        guard let (response, body, delay, _) = Self.answer(request) else { throw URLError(.cannotConnectToHost) }
        try await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000))
        return (body, response.statusCode)
    }
}

@main @MainActor enum LivePreviewCheck {
    static let mine = FakeClock(mac: "48:9D:31:F8:20:DC", pixel: 7)
    static let other = FakeClock(mac: "48:9D:31:F8:20:DD", pixel: 9, mode: "WEATHER")

    static func expect(_ condition: Bool, _ message: String, line: UInt = #line) {
        precondition(condition, message, line: line)
    }
    static func pause(_ milliseconds: Int) async { try? await Task.sleep(for: .milliseconds(milliseconds)) }
    static func until(_ what: String, line: UInt = #line, _ condition: () -> Bool) async {
        for _ in 0..<1000 {
            if condition() { return }
            await pause(5)
        }
        expect(condition(), "Timed out: \(what)", line: line)
    }
    static func blank(_ poller: LiveDisplayPoller) -> Bool { !poller.hasFrame && !poller.live && poller.modeName.isEmpty }

    /// Another clock at the saved address: no picture, no mode name, fewer and fewer requests.
    static func wrongClock(_ host: String, status: Int, header: Bool) async {
        var clock = other
        clock.status = status; clock.identityHeader = header
        ClockFixture.place(clock, at: host)
        let poller = LiveDisplayPoller()
        var leaked = false
        let watch = poller.objectWillChange.sink { Task { @MainActor in leaked = leaked || !blank(poller) } }
        poller.start(host: host, expectedIdentity: mine.identity, sessionReady: false)
        await pause(3000)
        expect(!leaked && blank(poller), "Another clock was shown (HTTP \(status), header \(header))")
        expect(ClockFixture.count(host) == 2, "Expected back-off, saw \(ClockFixture.count(host)) requests")
        watch.cancel(); poller.stop()
    }

    /// The saved address changes hands after a good picture, with an ETag that still matches.
    static func clockReplaced(_ host: String, header: Bool) async {
        var clock = mine, next = other
        clock.identityHeader = header; next.identityHeader = header
        ClockFixture.place(clock, at: host)
        let poller = LiveDisplayPoller()
        poller.start(host: host, expectedIdentity: mine.identity, sessionReady: false)
        await until("first picture") { poller.live }
        expect(poller.rgb.allSatisfy { $0 == 7 } && poller.modeName == "Blood Sugar", "The right clock is shown")
        ClockFixture.place(next, at: host)
        await until("another clock's 304 hides the picture") { !poller.hasFrame && !poller.live }
        expect(poller.modeName == "Blood Sugar", "Another clock's mode was published")
        poller.stop()
    }

    /// Older firmware: another clock sends the picture, then the right clock
    /// takes the address and answers the identity check.
    static func replacedBeforeIdentityCheck(_ host: String, status: Int) async {
        var before = other, after = mine
        before.identityHeader = false; before.status = status; after.identityHeader = false
        ClockFixture.place(before, at: host); ClockFixture.replace(at: host, with: after)
        let poller = LiveDisplayPoller()
        poller.start(host: host, expectedIdentity: mine.identity, sessionReady: false)
        for _ in 0..<300 where !poller.live {
            expect(poller.modeName != "Weather", "The previous clock's mode was shown (HTTP \(status))")
            await pause(2)
        }
        expect(poller.live && poller.rgb[0] == 7 && poller.modeName == "Blood Sugar",
               "The previous clock's picture was shown (HTTP \(status))")
        poller.stop()
    }

    /// The reverse: the right clock's picture is held when the address changes hands.
    static func replacedAfterPicture(_ host: String, header: Bool) async {
        var before = mine, after = other
        before.identityHeader = false; after.identityHeader = header
        ClockFixture.place(before, at: host)
        let poller = LiveDisplayPoller()
        poller.start(host: host, expectedIdentity: mine.identity)
        await until("first picture") { poller.live }
        if header { ClockFixture.place(after, at: host) } else { ClockFixture.replace(at: host, with: after) }
        await until("the new clock's identity hides the picture") { !poller.hasFrame && !poller.live }
        // And back again: the last good check no longer vouches for a picture.
        after.identityHeader = false
        ClockFixture.place(after, at: host); ClockFixture.replace(at: host, with: before)
        for _ in 0..<600 where !poller.live { await pause(5) }
        expect(poller.live && poller.rgb[0] == 7 && poller.modeName == "Blood Sugar", "The other clock's picture was shown")
        poller.stop()
    }

    /// Older firmware: the connection is lost, and the address changes hands before it returns.
    static func replacedAfterLoss(_ host: String) async {
        var before = mine, after = other
        before.identityHeader = false; after.identityHeader = false
        ClockFixture.place(before, at: host)
        let poller = LiveDisplayPoller()
        poller.start(host: host, expectedIdentity: mine.identity)
        await until("first picture") { poller.live }
        ClockFixture.place(nil, at: host)
        await until("lost connection") { !poller.live }
        ClockFixture.place(after, at: host); ClockFixture.replace(at: host, with: before)
        await until("picture after the loss") { poller.live }
        expect(poller.rgb[0] == 7 && poller.modeName == "Blood Sugar", "The other clock's picture was shown after a loss")
        poller.stop()
    }

    /// Even two good polls cannot renew the allowance during the cooldown.
    static func quickLoss() async {
        let host = "quick-loss", poller = LiveDisplayPoller()
        defer { poller.stop() }
        var drop = mine, next = mine
        drop.delay = 0.03; drop.drops = true
        next.delay = 0.03; next.tag = "new"; next.pixel = 8
        ClockFixture.place(mine, at: host)
        poller.start(host: host, expectedIdentity: mine.identity)
        await until("verified picture") { poller.live }
        ClockFixture.place(drop, at: host); ClockFixture.replace(at: host, with: next)
        await until("dropped GET") { ClockFixture.count(host) >= 2 }
        let start = ContinuousClock.now
        await until("fresh picture") { poller.live && poller.rgb[0] == 8 }
        let elapsed = start.duration(to: .now)
        expect(elapsed < .seconds(1) && ClockFixture.count(host) == 3,
               "Expected one fast retry, saw \(ClockFixture.count(host)) GETs in \(elapsed)")

        await until("two normal polls") { ClockFixture.count(host) >= 5 }
        ClockFixture.place(drop, at: host)
        await until("another loss") { !poller.live }
        await pause(800)
        expect(ClockFixture.count(host) == 6 && poller.hasFrame, "Good polls bypassed the cooldown")
    }

    /// Alternate past the five-second cooldown, then send two verified 304s.
    static func alternatingLoss() async {
        let host = "alternating-loss", poller = LiveDisplayPoller()
        defer { poller.stop() }
        var drop = mine
        drop.drops = true
        ClockFixture.place(mine, at: host)
        for _ in 0..<5 {
            ClockFixture.replace(at: host, with: drop)
            ClockFixture.replace(at: host, with: mine)
        }
        ClockFixture.replace(at: host, with: mine)
        ClockFixture.replace(at: host, with: drop)
        ClockFixture.replace(at: host, with: mine)

        poller.start(host: host, expectedIdentity: mine.identity)
        await until("third loss") { ClockFixture.count(host) >= 6 }
        await until("fifth loss") { ClockFixture.count(host) >= 10 }
        await pause(700)
        expect(ClockFixture.count(host) == 10 && !poller.live, "Alternating replies renewed the fast retry")
        await until("loss after two good polls") { ClockFixture.count(host) >= 13 }
        let start = ContinuousClock.now
        await until("fast retry after recovery") { ClockFixture.count(host) >= 14 && poller.live }
        expect(start.duration(to: .now) < .seconds(1), "Healthy polling failed to renew the fast retry")
    }

    static func persistentLoss() async {
        let host = "persistent-loss", poller = LiveDisplayPoller()
        defer { poller.stop() }
        var drop = mine
        drop.drops = true
        ClockFixture.place(mine, at: host)
        poller.start(host: host, expectedIdentity: mine.identity)
        await until("verified picture") { poller.live }
        ClockFixture.place(drop, at: host)
        await until("loss") { !poller.live }
        await pause(800)
        expect(ClockFixture.count(host) == 3 && poller.hasFrame, "Lost poll and retry count as one miss")
        await until("second missed poll") { !poller.hasFrame }
        await pause(400)
        expect(ClockFixture.count(host) == 4, "A persistent outage kept retrying")
    }

    enum FailureCase: CaseIterable { case cold, connecting, timeout, slow, httpError, stopped, stepping }
    static func ordinaryBackoff(_ scenario: FailureCase) async {
        let host = "ordinary-\(scenario)".lowercased(), poller = LiveDisplayPoller()
        defer { poller.stop() }
        var drop = mine
        drop.delay = scenario == .slow ? 0.3 : 0.08
        drop.drops = scenario != .httpError
        if scenario == .httpError { drop.status = 503 }
        if scenario == .timeout { drop.dropCode = .timedOut }
        ClockFixture.place(scenario == .cold ? drop : mine, at: host)
        poller.start(host: host, expectedIdentity: mine.identity, sessionReady: scenario != .connecting)
        if scenario != .cold {
            await until("verified picture") { poller.live }
            ClockFixture.place(drop, at: host)
        }
        let count = scenario == .cold ? 1 : 2
        await until("failed request") { ClockFixture.count(host) >= count }
        if scenario == .stopped { poller.stop() }
        if scenario == .stepping {
            await poller.step("next", using: ClockModel(enableBluetooth: false, loadSaved: false))
        }
        await pause(800)
        expect(ClockFixture.count(host) == count + (scenario == .stepping ? 1 : 0), "Unexpected retry for \(scenario)")
    }

    /// The retry hits another clock. Even a matching ETag or a passing legacy
    /// check after the wrong clock's picture cannot authorize its mode or bytes.
    static func retryAfterHandover(header: Bool) async {
        let host = "retry-handover-\(header)", poller = LiveDisplayPoller()
        defer { poller.stop() }
        var before = mine, after = other
        before.identityHeader = header; after.identityHeader = header
        ClockFixture.place(before, at: host)
        poller.start(host: host, expectedIdentity: mine.identity)
        await until("verified picture") { poller.live }
        var drop = before
        drop.drops = true
        if !header { after.tag = "other" }
        ClockFixture.place(drop, at: host); ClockFixture.replace(at: host, with: after)
        if !header { ClockFixture.replace(at: host, with: before) }
        let first = ClockFixture.count(host)
        await until("retry") { ClockFixture.count(host) >= first + 2 }
        if header {
            await until("wrong clock's 304") { !poller.hasFrame }
        } else {
            await until("rechecked picture") { poller.live }
            expect(ClockFixture.count(host, "/api/debug") == 4, "Legacy retry reused a pre-loss check")
        }
        expect(poller.rgb[0] == 7 && poller.modeName == "Blood Sugar", "A retry published the wrong clock")
    }

    /// The address changes hands while the picture is stopped, for example in the background.
    static func replacedWhileStopped(_ host: String) async {
        var before = mine, after = other
        before.identityHeader = false; after.identityHeader = false
        ClockFixture.place(before, at: host)
        let poller = LiveDisplayPoller()
        poller.start(host: host, expectedIdentity: mine.identity)
        await until("first picture") { poller.live }
        poller.stop()
        ClockFixture.place(after, at: host); ClockFixture.replace(at: host, with: before)
        poller.start(host: host, expectedIdentity: mine.identity)
        await until("picture after restarting") { poller.live }
        expect(poller.rgb[0] == 7 && poller.modeName == "Blood Sugar", "The other clock's picture was shown after a restart")
        poller.stop()
    }

    /// A slow picture request must not undo a newer one from the same clock,
    /// whether it is answered or lost.
    static func lateReply(_ host: String, drops: Bool, duringRetry: Bool = false) async {
        var clock = mine
        clock.tag = "\"first\""
        ClockFixture.place(clock, at: host)
        let poller = LiveDisplayPoller()
        let model = ClockModel(enableBluetooth: false, loadSaved: false)
        poller.start(host: host, expectedIdentity: mine.identity)
        await until("first picture") { poller.live }
        clock.tag = "\"second\""; clock.pixel = 5; clock.delay = 0.6; clock.drops = drops
        let asked = ClockFixture.count(host)
        if duringRetry {
            var drop = mine
            drop.drops = true
            ClockFixture.place(drop, at: host); ClockFixture.replace(at: host, with: clock)
        } else {
            ClockFixture.place(clock, at: host)
        }
        await until("slow request") { ClockFixture.count(host) >= asked + (duringRetry ? 2 : 1) }
        clock.tag = "\"third\""; clock.pixel = 6; clock.delay = 0; clock.drops = false
        ClockFixture.place(clock, at: host)
        await poller.step("next", using: model)
        expect(poller.rgb[0] == 6, "The press shows the newest picture")
        for _ in 0..<150 {
            expect(poller.rgb[0] == 6 && poller.live, "A late reply brought back an older picture")
            await pause(5)
        }
        poller.stop()
    }

    /// Older firmware whose identity cannot be read shows nothing.
    static func unreadableIdentity(_ host: String) async {
        var clock = mine
        clock.identityHeader = false; clock.readableIdentity = false
        ClockFixture.place(clock, at: host)
        let poller = LiveDisplayPoller()
        poller.start(host: host, expectedIdentity: mine.identity, sessionReady: false)
        await until("identity check") { ClockFixture.count(host, "/api/debug") == 1 }
        await pause(300)
        expect(blank(poller), "Shown without a matching identity")
        poller.stop()
    }

    /// A slow reply from the first clock arrives after the person opens the second.
    static func switchedMidRequest(_ tag: String, header: Bool) async {
        let first = "first-\(tag)", second = "second-\(tag)"
        var slow = mine, next = other
        slow.delay = 0.3; slow.identityHeader = header
        next.delay = 0.6
        ClockFixture.place(slow, at: first); ClockFixture.place(next, at: second)
        let poller = LiveDisplayPoller()
        poller.start(host: first, expectedIdentity: mine.identity, sessionReady: false)
        await pause(header ? 100 : 400) // Older firmware: during the /api/debug check.
        poller.start(host: second, expectedIdentity: other.identity, sessionReady: false)
        for _ in 0..<40 {
            expect(poller.hasFrame ? poller.rgb[0] == 9 : poller.modeName.isEmpty, "The first clock was shown as the second")
            await pause(10)
        }
        await until("second clock") { poller.live }
        expect(poller.rgb[0] == 9 && poller.modeName == "Weather", "The second clock is shown")
        poller.stop()
    }

    /// A previous/next press still in flight must not show the old clock after a switch.
    static func switchedDuringStep() async {
        ClockFixture.place(mine, at: "step-first"); ClockFixture.place(nil, at: "step-second")
        let poller = LiveDisplayPoller()
        let model = ClockModel(enableBluetooth: false, loadSaved: false)
        poller.start(host: "step-first", expectedIdentity: mine.identity)
        await until("first clock") { poller.live }
        let press = Task { await poller.step("next", using: model) }
        await pause(50)
        poller.start(host: "step-second", expectedIdentity: other.identity, sessionReady: false)
        await press.value
        expect(blank(poller), "The old clock came back after the switch")
        poller.stop()
    }

    /// The press's own picture request, which switching does not cancel, is
    /// answered before the second clock's first reply.
    static func switchedDuringStepRequest(_ tag: String, header: Bool) async {
        let first = "press-first-\(tag)", second = "press-second-\(tag)"
        var clock = mine, next = other
        clock.identityHeader = header; next.delay = 1.5
        ClockFixture.place(clock, at: first); ClockFixture.place(next, at: second)
        let poller = LiveDisplayPoller()
        let model = ClockModel(enableBluetooth: false, loadSaved: false)
        poller.start(host: first, expectedIdentity: mine.identity)
        await until("first clock") { poller.live }
        clock.tag = "\"newer\""; clock.delay = 0.6
        ClockFixture.place(clock, at: first)
        let asked = ClockFixture.count(first)
        let press = Task { await poller.step("next", using: model) }
        await until("the poll and the press are both waiting") { ClockFixture.count(first) >= asked + 2 }
        poller.start(host: second, expectedIdentity: other.identity, sessionReady: false)
        var pressed = false
        Task { await press.value; pressed = true }
        while !pressed {
            expect(!poller.hasFrame || poller.rgb[0] == 9, "A press showed the first clock as the second")
            await pause(2)
        }
        expect(!poller.hasFrame || poller.rgb[0] == 9, "A press showed the first clock as the second")
        await until("second clock") { poller.live }
        expect(poller.rgb[0] == 9 && poller.modeName == "Weather", "The second clock is shown")
        poller.stop()
    }

    static func neverReady() async {
        var clock = mine
        clock.status = 204
        ClockFixture.place(clock, at: "never-ready")
        let poller = LiveDisplayPoller()
        poller.start(host: "never-ready", expectedIdentity: mine.identity, sessionReady: false)
        await pause(1500)
        let count = ClockFixture.count("never-ready")
        expect((3...9).contains(count), "Two quick retries, then four a second: \(count)")
        expect(!poller.live && !poller.hasFrame, "Not ready is not a picture")
        poller.stop()
    }

    static func saved(_ host: String, _ clock: FakeClock, id: UUID = UUID()) -> SavedClock {
        SavedClock(id: clock.identity, peripheral: id, nickname: "Clock", host: host)
    }
    static func makeModel(_ clocks: [SavedClock], sweep: [String] = []) -> ClockModel {
        let http = ClockFixture()
        let model = ClockModel(enableBluetooth: false, loadSaved: false,
                               preferences: UserDefaults(suiteName: "LivePreviewCheck." + UUID().uuidString)!, retryDelay: 50_000_000,
                               localSettingsStore: MemoryLocalSettingsStore(),
                               localNetwork: LocalClockNetwork(http: http, probeHTTP: http, hosts: { sweep }, minimumSweepInterval: 0))
        model.clocks = clocks; model.selected = clocks[0]
        return model
    }
    /// Stands in for the card's onChange handlers.
    static func follow(_ poller: LiveDisplayPoller, _ model: ClockModel) -> Task<Void, Never> {
        Task { while !Task.isCancelled { poller.sync(with: model, sceneActive: true); await pause(2) } }
    }

    /// Early picture, health check, save, background and drop with the real session.
    static func session() async {
        let host = "session"
        var clock = mine
        clock.delay = 0.03
        ClockFixture.place(clock, at: host)
        let poller = LiveDisplayPoller(), model = makeModel([saved(host, mine)])
        var view = follow(poller, model)
        ClockFixture.hold(host, true)
        model.resume()
        await until("early picture") { poller.live }
        expect(!model.sessionReady && model.activeLink == nil, "The picture came before the session")
        expect(model.connectionStatus.level == .connecting, "An early picture is not a connection")
        ClockFixture.hold(host, false)
        while !model.sessionReady { expect(poller.live, "The picture dimmed as the session became ready"); await pause(5) }

        let check = Task { await model.checkConnection() }
        await until("health check") { model.checkingConnection }
        let before = ClockFixture.count(host)
        while model.busy { expect(poller.live, "The health check dimmed the picture"); await pause(5) }
        await check.value
        expect(ClockFixture.count(host) > before, "Polling stopped during the health check")

        let save = Task { await model.save(["brightness": 41]) }
        await until("save") { model.busy }
        poller.sync(with: model, sceneActive: true)
        expect(!poller.live, "A save must stop the picture")
        _ = await save.value
        await until("picture after the save") { poller.live }

        view.cancel(); await view.value
        poller.sync(with: model, sceneActive: false); model.suspend()
        let paused = ClockFixture.count(host)
        await pause(500)
        expect(!poller.live && ClockFixture.count(host) == paused, "Polling continued in the background")
        view = follow(poller, model); model.resume()
        await until("picture after resuming") { poller.live }
        await until("session after resuming") { model.sessionReady && !model.busy }

        // The poller has to have seen the session ready. Otherwise the picture
        // still counts as early, and goes with its own next failed request.
        poller.sync(with: model, sceneActive: true)
        ClockFixture.place(nil, at: host)
        await model.checkConnection()
        poller.sync(with: model, sceneActive: true)
        expect(!model.sessionReady && !poller.hasFrame && !poller.live, "A lost session kept its picture")
        view.cancel(); await view.value; poller.stop(); model.suspend()
    }

    /// The saved address is dead, then the clock is found elsewhere.
    static func deadThenFound() async {
        ClockFixture.place(mine, at: "moved")
        let poller = LiveDisplayPoller(), model = makeModel([saved("dead", mine)], sweep: ["moved"])
        let view = follow(poller, model)
        model.resume()
        await until("session at the new address") { model.sessionReady }
        await until("picture at the new address") { poller.live }
        expect(ClockFixture.count("dead") <= 1, "The dead address was asked again")
        view.cancel(); await view.value; poller.stop(); model.suspend()
    }

    /// An early back-off must not delay the picture once the session is ready.
    static func backOffEndsWithTheSession() async {
        ClockFixture.place(nil, at: "late")
        let poller = LiveDisplayPoller()
        poller.start(host: "late", expectedIdentity: mine.identity, sessionReady: false)
        await pause(3300)
        expect(ClockFixture.count("late") == 2, "Two tries, then a three-second wait")
        ClockFixture.place(mine, at: "late")
        poller.start(host: "late", expectedIdentity: mine.identity, sessionReady: true)
        await pause(600)
        expect(poller.live, "The picture waited for the early back-off")
        poller.stop()
    }

    static func switchClocksQuickly() async {
        var a = mine, b = other
        a.delay = 0.02; b.delay = 0.02
        ClockFixture.place(a, at: "quick-a"); ClockFixture.place(b, at: "quick-b")
        let clocks = [saved("quick-a", mine), saved("quick-b", other)]
        let poller = LiveDisplayPoller(), model = makeModel(clocks)
        let view = follow(poller, model)
        for round in 0..<8 {
            let target = clocks[round % 2]
            Task { await model.connect(target.peripheral) }
            for _ in 0..<(20 + round * 7) {
                if let id = model.selected?.id, poller.hasPicture(of: id) {
                    expect(poller.rgb[0] == (id == mine.identity ? 7 : 9), "A switch showed the other clock")
                }
                await pause(3)
            }
        }
        await until("last clock") { model.sessionReady && poller.live }
        expect(model.selected?.id == other.identity && poller.rgb[0] == 9, "The last clock is shown")
        view.cancel(); await view.value; poller.stop(); model.suspend()
    }

    static func main() async {
        await withTaskGroup(of: Void.self) { group in
            for status in [200, 204, 304] {
                for header in [true, false] {
                    group.addTask { await wrongClock("wrong-\(status)-\(header)", status: status, header: header) }
                }
            }
            for header in [true, false] {
                group.addTask { await retryAfterHandover(header: header) }
                group.addTask { await replacedAfterPicture("handover-late-\(header)", header: header) }
                group.addTask { await switchedDuringStepRequest("\(header)", header: header) }
                group.addTask { await clockReplaced("replaced-\(header)", header: header) }
                group.addTask { await switchedMidRequest("\(header)", header: header) }
            }
            for status in [200, 204] {
                group.addTask { await replacedBeforeIdentityCheck("handover-\(status)", status: status) }
            }
            group.addTask { await quickLoss() }
            group.addTask { await alternatingLoss() }
            group.addTask { await persistentLoss() }
            for scenario in FailureCase.allCases { group.addTask { await ordinaryBackoff(scenario) } }
            group.addTask { await lateReply("late-reply", drops: false) }
            group.addTask { await lateReply("late-loss", drops: true) }
            group.addTask { await lateReply("late-retry", drops: false, duringRetry: true) }
            group.addTask { await lateReply("late-retry-loss", drops: true, duringRetry: true) }
            group.addTask { await replacedAfterLoss("handover-loss") }
            group.addTask { await replacedWhileStopped("handover-stopped") }
            group.addTask { await unreadableIdentity("unreadable") }
            group.addTask { await switchedDuringStep() }
            group.addTask { await neverReady() }
            group.addTask { await session() }
            group.addTask { await deadThenFound() }
            group.addTask { await backOffEndsWithTheSession() }
            group.addTask { await switchClocksQuickly() }
        }
        print("Live preview checks passed")
    }
}
