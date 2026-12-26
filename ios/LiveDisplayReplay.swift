// Compiled with LiveDisplayPoller by check_live_display.sh. Requests run serially.
private final class FrameFixture: URLProtocol, @unchecked Sendable {
    static var status = 200, mode = "GLUCOSE", identity = "ABCDEF123456", tag = "a"
    static var pixels = Data(repeating: 0, count: 768)
    static var sentTag: String?

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        Self.sentTag = request.value(forHTTPHeaderField: "If-None-Match")
        guard Self.status != -1 else {
            client?.urlProtocol(self, didFailWithError: URLError(.networkConnectionLost))
            return
        }
        let headers = ["X-Device-Id": Self.identity, "X-Display-Mode": Self.mode, "ETag": Self.tag]
        let response = HTTPURLResponse(url: request.url!, statusCode: Self.status,
                                       httpVersion: "HTTP/1.1", headerFields: headers)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        if Self.status == 200 { client?.urlProtocol(self, didLoad: Self.pixels) }
        client?.urlProtocolDidFinishLoading(self)
    }
}

@main extension LiveDisplayPoller {
    static func main() async {
        let poller = LiveDisplayPoller()
        var events = 0
        let subscription = poller.objectWillChange.sink { events += 1 }
        defer { subscription.cancel() }

        func check(_ status: Int, count: Int = 1, events expected: Int, delay: Int = 350,
                   line: UInt = #line) async {
            FrameFixture.status = status
            events = 0
            for _ in 0..<count {
                let actual = await poller.fetchOnce(host: "fixture.invalid", expectedIdentity: "ABCDEF123456")
                precondition(actual == delay, "Unexpected delay \(actual)", line: line)
            }
            let response = status == -1 ? "drop" : "HTTP \(status)"
            print("\(count) × \(response): \(events) changes")
            precondition(events == expected, "Expected \(expected) changes", line: line)
        }

        await check(200, events: 3) // An all-black first frame still becomes visible.
        precondition(poller.live && poller.hasFrame && poller.modeName == "Blood Sugar")
        await check(304, count: 180, events: 0)
        precondition(FrameFixture.sentTag == "a")
        FrameFixture.tag = "b"
        await check(200, count: 30, events: 0)
        precondition(FrameFixture.sentTag == "b")
        FrameFixture.pixels[767] = 42
        await check(200, events: 1)
        precondition(poller.rgb.last == 42)
        FrameFixture.mode = "WEATHER"
        await check(304, events: 1)
        precondition(poller.modeName == "Weather")

        await check(-1, events: 1, delay: 1500)
        precondition(!poller.live && poller.hasFrame)
        await check(204, events: 0, delay: 250)
        await check(-1, events: 0, delay: 1500) // 204 reset the failure count without going live.
        precondition(!poller.live && poller.hasFrame)
        await check(304, events: 1)
        precondition(poller.live && FrameFixture.sentTag == "b")
        await check(-1, events: 1, delay: 1500)
        await check(-1, count: 10, events: 1, delay: 1500)
        precondition(!poller.live && !poller.hasFrame)
        await check(200, events: 2)
        precondition(poller.live && poller.hasFrame && FrameFixture.sentTag == nil)

        FrameFixture.identity = "123456ABCDEF"
        FrameFixture.mode = "TIME"
        await check(304, events: 2, delay: 2000)
        precondition(!poller.live && !poller.hasFrame && poller.modeName == "Weather")
        await check(200, events: 0, delay: 2000)
        precondition(FrameFixture.sentTag == nil)
        FrameFixture.identity = "ABCDEF123456"
        await check(200, events: 3)
        precondition(poller.live && poller.hasFrame && poller.modeName == "Clock")
    }
}
