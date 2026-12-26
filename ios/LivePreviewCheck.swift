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
    var identity: String { LocalClockIdentity.identity(fromMAC: mac)! }
}

/// Answers both the poller (URLProtocol) and the session (LocalHTTP).
final class ClockFixture: URLProtocol, LocalHTTP, @unchecked Sendable {
    private static let lock = NSLock()
    nonisolated(unsafe) private static var clocks: [String: FakeClock] = [:]
    nonisolated(unsafe) private static var log: [String] = []
    nonisolated(unsafe) private static var successors: [String: FakeClock] = [:]
    static func place(_ clock: FakeClock?, at host: String) { lock.withLock { clocks[host] = clock } }
    /// The address changes hands as soon as it has answered one more picture request.
    static func replace(at host: String, with clock: FakeClock) { lock.withLock { successors[host] = clock } }
    /// While held, the session's requests wait and only the poller is answered.
    nonisolated(unsafe) private static var held: Set<String> = []
    static func hold(_ host: String, _ on: Bool) { lock.withLock { if on { held.insert(host) } else { held.remove(host) } } }
    static func count(_ host: String, _ path: String = "/api/display/frame") -> Int {
        lock.withLock { log.filter { $0 == host + path }.count }
    }

    /// Nil when nothing answers at the address.
    private static func answer(_ request: URLRequest) -> (HTTPURLResponse, Data, Double, Bool)? {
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
                if let next = successors.removeValue(forKey: host) { clocks[host] = next }
                if code == 200 { body = Data(repeating: clock.pixel, count: 768) }
            case "/api/debug": body = Data(clock.readableIdentity ? "{\"mac\":\"\(clock.mac)\"}".utf8 : "{}".utf8)
            case "/api/status":
                body = Data(#"{"firmware_version":"0.3.9","hardware":"ulanzi-tc001-esp32-4mb","glucose":112,"valid":true}"#.utf8)
            case "/api/config": body = Data(#"{"brightness":40,"wifi_ssid":"Home","configuration_saved":true}"#.utf8)
            default: body = Data("{}".utf8)
            }
            return (HTTPURLResponse(url: url, statusCode: code, httpVersion: "HTTP/1.1", headerFields: headers)!, body, clock.delay, clock.drops)
        }
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    private var reply: Timer?
    override func stopLoading() { reply?.invalidate() }
    override func startLoading() {
        guard let (response, body, delay, drops) = Self.answer(request) else {
            client?.urlProtocol(self, didFailWithError: URLError(.cannotConnectToHost))
            return
        }
        // All requests share one loading thread, so wait on its run loop.
        reply = .scheduledTimer(withTimeInterval: delay, repeats: false) { [self] _ in
            if drops { client?.urlProtocol(self, didFailWithError: URLError(.networkConnectionLost)); return }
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
        for _ in 0..<1000 where !condition() { await pause(5) }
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
    static func lateReply(_ host: String, drops: Bool) async {
        var clock = mine
        clock.tag = "\"first\""
        ClockFixture.place(clock, at: host)
        let poller = LiveDisplayPoller()
        let model = ClockModel(enableBluetooth: false, loadSaved: false)
        poller.start(host: host, expectedIdentity: mine.identity)
        await until("first picture") { poller.live }
        clock.tag = "\"second\""; clock.pixel = 5; clock.delay = 0.6; clock.drops = drops
        ClockFixture.place(clock, at: host)
        let asked = ClockFixture.count(host)
        await until("slow request") { ClockFixture.count(host) > asked }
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
                group.addTask { await replacedAfterPicture("handover-late-\(header)", header: header) }
                group.addTask { await switchedDuringStepRequest("\(header)", header: header) }
                group.addTask { await clockReplaced("replaced-\(header)", header: header) }
                group.addTask { await switchedMidRequest("\(header)", header: header) }
            }
            for status in [200, 204] {
                group.addTask { await replacedBeforeIdentityCheck("handover-\(status)", status: status) }
            }
            group.addTask { await lateReply("late-reply", drops: false) }
            group.addTask { await lateReply("late-loss", drops: true) }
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
