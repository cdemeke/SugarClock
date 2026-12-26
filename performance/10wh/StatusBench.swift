import Foundation

@main struct StatusBench {
    @MainActor static func main() async throws {
        let client = LocalNetworkClockClient(
            host: "127.0.0.1:\(CommandLine.arguments[1])",
            http: URLSessionLocalHTTP(),
            expecting: "ABCDEF123456"
        )
        for _ in 0..<Int(CommandLine.arguments[2])! {
            let start = DispatchTime.now().uptimeNanoseconds
            let result: [String: Any]
            do {
                result = try await client.request("status.get")
            } catch {
                print("rejected", error)
                continue
            }
            let ms = Double(DispatchTime.now().uptimeNanoseconds - start) / 1e6
            let status = result["status"] as! [String: Any]
            let bytes = try JSONSerialization.data(withJSONObject: status, options: [.sortedKeys])
            print(ms, String(decoding: bytes, as: UTF8.self))
        }
    }
}
