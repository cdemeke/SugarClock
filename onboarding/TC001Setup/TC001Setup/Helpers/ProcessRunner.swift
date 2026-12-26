import Foundation

/// Runs shell commands (pio, esptool, git, etc.) asynchronously and streams
/// stdout / stderr output back to callers via a callback.
final class ProcessRunner {

    struct Result {
        let exitCode: Int32
        let output: String
    }

    /// Run a shell command asynchronously.
    ///
    /// - Parameters:
    ///   - command: The executable path or name (resolved via PATH).
    ///   - arguments: Arguments to pass.
    ///   - workingDirectory: Optional working directory.
    ///   - environment: Additional environment variables merged with the current env.
    ///   - onOutput: Called on the main actor with each chunk of stdout/stderr text.
    /// - Returns: A `Result` with the exit code and the full combined output.
    @MainActor
    static func run(
        command: String,
        arguments: [String] = [],
        workingDirectory: String? = nil,
        environment: [String: String]? = nil,
        onOutput: (@MainActor (String) -> Void)? = nil
    ) async -> Result {
        let process = Process()
        let pipe = Pipe()

        // Only the bundled, self-contained packer can skip login shell setup.
        // Even absolute script paths may depend on PATH for /usr/bin/env.
        if command == Bundle.main.path(forResource: "mklittlefs", ofType: nil, inDirectory: "Tools") {
            process.executableURL = URL(fileURLWithPath: command)
            process.arguments = arguments
        } else {
            process.executableURL = URL(fileURLWithPath: "/bin/zsh")
            // Keep paths and arguments out of the shell source. The first
            // argument after the source is $0, so "$@" starts with command.
            process.arguments = ["-l", "-c", #""$@""#, "ProcessRunner", command] + arguments
        }

        if let wd = workingDirectory {
            process.currentDirectoryURL = URL(fileURLWithPath: wd)
        }
        if let environment {
            process.environment = ProcessInfo.processInfo.environment.merging(environment) { _, new in new }
        }
        process.standardOutput = pipe
        process.standardError = pipe

        let exited = DispatchGroup()
        exited.enter()
        process.terminationHandler = { _ in exited.leave() }
        do {
            try process.run()
        } catch {
            exited.leave()
            let message = "Failed to launch process: \(error.localizedDescription)"
            onOutput?(message)
            return Result(exitCode: -1, output: message)
        }

        return await withCheckedContinuation { continuation in
            // One reader drains both streams off the main actor, even if the
            // child fills the pipe or closes its descriptors before exiting.
            DispatchQueue.global(qos: .userInitiated).async {
                var output = ""
                func emit(_ text: String) {
                    guard !text.isEmpty else { return }
                    output += text
                    if let onOutput {
                        DispatchQueue.main.async { onOutput(text) }
                    }
                }

                let reader = pipe.fileHandleForReading
                let readFailed: Bool
                do {
                    try drain(reader, emit: emit)
                    readFailed = false
                } catch {
                    readFailed = true
                    try? reader.close()
                    emit("Failed to read process output: \(error.localizedDescription)")
                }
                // Register only after EOF, on the same FIFO queue as the callbacks.
                exited.notify(queue: .main) { [output] in
                    let status = process.terminationStatus
                    let code = readFailed && status == 0 ? -1 : status
                    continuation.resume(returning: Result(exitCode: code, output: output))
                }
            }
        }
    }

    private static func drain(_ reader: FileHandle, emit: (String) -> Void) throws {
        var buffer = [UInt8](repeating: 0, count: 64 * 1024)
        var pending = Data()
        while true {
            // A single read returns as soon as bytes arrive. Foundation's
            // read(upToCount:) can wait for a full buffer or EOF on macOS.
            let count = Darwin.read(reader.fileDescriptor, &buffer, buffer.count)
            if count == 0 { break }
            if count < 0 {
                if errno == EINTR { continue }
                throw NSError(domain: NSPOSIXErrorDomain, code: Int(errno))
            }
            pending.append(contentsOf: buffer.prefix(count))
            let end = completeUTF8End(in: pending)
            emit(String(decoding: pending[..<end], as: UTF8.self))
            pending.removeSubrange(..<end)
        }
        emit(String(decoding: pending, as: UTF8.self))
    }

    /// Keep an unfinished scalar (up to three bytes) for the next read.
    private static func completeUTF8End(in data: Data) -> Data.Index {
        guard let start = data.suffix(3).lastIndex(where: { $0 & 0xC0 != 0x80 }) else {
            return data.endIndex
        }
        let length: Int
        switch data[start] {
        case 0xC2...0xDF: length = 2
        case 0xE0...0xEF: length = 3
        case 0xF0...0xF4: length = 4
        default: return data.endIndex
        }
        return data.endIndex - start < length ? start : data.endIndex
    }

    /// Convenience: check whether a command exists on the system.
    @MainActor
    static func commandExists(_ command: String) async -> Bool {
        let result = await run(command: "which", arguments: [command])
        return result.exitCode == 0
    }

    /// Convenience: run a command and just return success/failure.
    @MainActor
    static func runSimple(
        command: String,
        arguments: [String] = [],
        workingDirectory: String? = nil
    ) async -> Bool {
        let result = await run(
            command: command,
            arguments: arguments,
            workingDirectory: workingDirectory
        )
        return result.exitCode == 0
    }
}
