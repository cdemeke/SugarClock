// Standalone macOS regression tests. Only local commands and temporary files are used.
// Put Resources/Tools/mklittlefs under Tools/ next to the test binary, as in ci.yml.
import Foundation

@main
struct ProcessRunnerTests {
    @MainActor
    static func main() async throws {
        let fm = FileManager.default
        let root = fm.temporaryDirectory.appendingPathComponent("Runner's test \(UUID())")
        try fm.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: root) }

        // A login-only PATH must work for named commands and absolute scripts alike.
        try #"export PATH="$ZDOTDIR:$PATH""#.write(
            to: root.appendingPathComponent(".zprofile"), atomically: true, encoding: .utf8)
        try fm.createSymbolicLink(atPath: root.appendingPathComponent("test-interpreter").path,
                                  withDestinationPath: "/bin/sh")
        let script = root.appendingPathComponent("tool's name 🕒")
        try """
        #!/usr/bin/env test-interpreter
        test -f .zprofile && test -n "$HOME" || exit 3
        printf '%s|%s|%s' "$1" "$2" "$TEST_VALUE"
        """.write(to: script, atomically: true, encoding: .utf8)
        try fm.setAttributes([.posixPermissions: 0o755], ofItemAtPath: script.path)
        let literal = #"it's "quoted" $(echo oops) * 🕒"#
        let env = ["ZDOTDIR": root.path, "TEST_VALUE": literal]
        for command in [script.lastPathComponent, script.path] {
            let result = await ProcessRunner.run(command: command, arguments: [literal, ""],
                                                 workingDirectory: root.path, environment: env)
            precondition(result.exitCode == 0 && result.output == "\(literal)||\(literal)", result.output)
        }

        // The script will only finish writing a split scalar once the first callback runs.
        var streamed = ""
        let slow = await ProcessRunner.run(command: "/bin/sh", arguments: ["-c", #"""
            printf 'ready\360\237'
            i=0
            while [ ! -e seen ]; do
                i=$((i+1))
                [ "$i" -lt 200 ] || exit 2
                sleep 0.01
            done
            printf '\225\222end' >&2
            exit 17
            """#], workingDirectory: root.path, environment: env) { text in
            MainActor.preconditionIsolated()
            streamed += text
            if streamed == "ready" {
                precondition(fm.createFile(atPath: root.appendingPathComponent("seen").path, contents: nil))
            }
        }
        precondition(slow.exitCode == 17 && streamed == "ready🕒end" && slow.output == streamed, slow.output)

        // Exceed the pipe buffer repeatedly, alternating stdout and stderr with no newline.
        let block = String(repeating: "0123456789", count: 100)
        streamed = ""
        let large = await ProcessRunner.run(command: "/bin/sh", arguments: ["-c", #"""
            i=0
            while [ "$i" -lt 2048 ]; do
                printf '%s' "$1"
                printf '.%s' "$i" >&2
                i=$((i+1))
            done
            """#, "test", block], environment: env) { streamed += $0 }
        let expected = (0..<2048).map { block + ".\($0)" }.joined()
        precondition(large.exitCode == 0 && streamed == expected && large.output == streamed)

        let incomplete = await ProcessRunner.run(command: "/bin/sh", arguments: [
            "-c", #"printf 'ok\342\202'"#
        ], environment: env)
        precondition(incomplete.exitCode == 0 && incomplete.output == "ok\u{FFFD}")

        // EOF and process termination can arrive in either order.
        let early = await ProcessRunner.run(command: "/bin/sh", arguments: [
            "-c", "exec 1>&- 2>&-; sleep 0.05; exit 23"
        ], environment: env)
        precondition(early.exitCode == 23 && early.output.isEmpty)
        let late = await ProcessRunner.run(command: "/bin/sh", arguments: [
            "-c", "(sleep 0.15; printf tail) & exit 19"
        ], environment: env)
        precondition(late.exitCode == 19 && late.output == "tail")

        streamed = ""
        let failed = await ProcessRunner.run(command: "true", workingDirectory: root.path + "/missing") {
            streamed += $0
        }
        precondition(failed.exitCode == -1 && streamed.hasPrefix("Failed to launch process: ")
                     && failed.output == streamed)
        // CI stages the real packer beside the test executable, as in Setup.
        // A failing login profile makes an accidental shell launch observable.
        try "exit 53".write(to: root.appendingPathComponent(".zprofile"), atomically: true, encoding: .utf8)
        let control = await ProcessRunner.run(command: "/usr/bin/true", environment: env)
        precondition(control.exitCode == 53)
        guard let packer = Bundle.main.path(forResource: "mklittlefs", ofType: nil, inDirectory: "Tools") else {
            fatalError("Stage Tools/mklittlefs next to the test executable")
        }
        let tree = root.appendingPathComponent("staging")
        try fm.createDirectory(at: tree, withIntermediateDirectories: true)
        try "{}".write(to: tree.appendingPathComponent("config.json"), atomically: true, encoding: .utf8)
        let image = root.appendingPathComponent("packed.bin")
        let packed = await ProcessRunner.run(command: packer, arguments: [
            "-c", tree.path, "-s", "458752", "-b", "4096", "-p", "256", image.path
        ], environment: env)
        precondition(packed.exitCode == 0, packed.output)
        let size = try image.resourceValues(forKeys: [.fileSizeKey]).fileSize
        precondition(size == 458752)
        print("ProcessRunner tests passed")
    }
}
