import Foundation

// Exercise the production extractor with local files only. No esptool or device.
@main
struct BackupTests {
    static func backup(offset: Int = 0x390000, size: Int = 0x70000) -> Data {
        var bytes = Data(repeating: 0xff, count: 0x400000)
        func entry(_ pos: Int, _ subtype: UInt8, _ address: Int, _ length: Int) {
            bytes[pos..<(pos + 4)] = Data([0xaa, 0x50, 1, subtype])
            for i in 0..<4 {
                bytes[pos + 4 + i] = UInt8(truncatingIfNeeded: address >> (8 * i))
                bytes[pos + 8 + i] = UInt8(truncatingIfNeeded: length >> (8 * i))
            }
        }
        entry(0x8000, 2, 0x9000, 0x5000)
        entry(0x8020, 0x82, offset, size)
        // Mark both sides of page boundaries so shifted or repeated chunks differ.
        for i in stride(from: 0x9000, to: bytes.count, by: 4096) {
            bytes[i] = UInt8(truncatingIfNeeded: i >> 12)
            bytes[i + 4095] = UInt8(truncatingIfNeeded: i >> 16)
        }
        return bytes
    }

    @MainActor
    static func checkUnpack(in dir: URL, backup: URL) async throws {
        let tool = URL(fileURLWithPath: "onboarding/TC001Setup/TC001Setup/Resources/Tools/mklittlefs").path
        let fm = FileManager.default
        for size in [0x70000, 0x1f0000] {
            let tree = dir.appendingPathComponent("files-\(size)")
            let image = dir.appendingPathComponent("fs-\(size).bin")
            try fm.createDirectory(at: tree, withIntermediateDirectories: false)
            func run(_ mode: String) async -> ProcessRunner.Result {
                await ProcessRunner.run(command: tool, arguments: [
                    mode, tree.path, "-s", String(size), "-b", "4096", "-p", "256", image.path
                ], environment: ["ZDOTDIR": dir.path])
            }

            let packed = await run("-c")
            precondition(packed.exitCode == 0, packed.output)
            let empty = await run("-u")
            try FirmwareManager.validateUnpack(empty, backup: backup)

            // Damage both root metadata blocks of the same formatted image.
            let writer = try FileHandle(forWritingTo: image)
            try writer.write(contentsOf: Data(repeating: 0, count: 2 * 4096))
            try writer.close()
            let corrupt = await run("-u")
            precondition(corrupt.exitCode == 0 && corrupt.output.contains("Corrupted dir pair"), corrupt.output)
            do {
                try FirmwareManager.validateUnpack(corrupt, backup: backup)
                fatalError("Accepted corrupt filesystem")
            } catch FirmwareManager.FirmwareError.buildFailed(let detail) {
                precondition(detail.contains(backup.path))
            }
        }
        // A file listing may contain the same text as a diagnostic.
        let listing = "//littlefs/lfs.c:1379:error: Corrupted dir pair at {0x0, 0x1}\t > /tmp/file"
        try FirmwareManager.validateUnpack(.init(exitCode: 0, output: listing), backup: backup)
    }

    @MainActor
    static func main() async throws {
        let fm = FileManager.default
        let dir = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try fm.createDirectory(at: dir, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        defer { try? fm.removeItem(at: dir) }
        let source = dir.appendingPathComponent("backup.bin")
        let image = dir.appendingPathComponent("old.bin")
        try await checkUnpack(in: dir, backup: source)

        for (offset, size) in [(0x390000, 0x70000), (0x210000, 0x1f0000), (0x15f001, 0x110077), (0x3fffff, 1)] {
            let bytes = backup(offset: offset, size: size)
            try bytes.write(to: source)
            let count = try FirmwareManager.extractFilesystem(from: source, to: image)
            let extracted = try Data(contentsOf: image)
            let original = try Data(contentsOf: source)
            let attrs = try fm.attributesOfItem(atPath: image.path)
            precondition(count == size && extracted == bytes[offset..<(offset + size)])
            precondition(original == bytes && attrs[.posixPermissions] as? Int == 0o600)
            try fm.removeItem(at: image)
        }

        func reject(_ bytes: Data, _ message: String) throws {
            try bytes.write(to: source)
            do {
                _ = try FirmwareManager.extractFilesystem(from: source, to: image)
                fatalError("Accepted invalid backup")
            } catch FirmwareManager.FirmwareError.flashFailed(let detail) {
                precondition(detail.hasPrefix(message), detail)
                precondition(!fm.fileExists(atPath: image.path))
            }
        }
        let valid = backup()
        try reject(valid.dropLast(), "Incomplete backup")
        try reject(valid + Data([0]), "Incomplete backup")
        try reject(backup(size: 0), "Invalid partition bounds")
        try reject(backup(size: 0x70001), "Invalid partition bounds")
        try reject(backup(offset: 0xffff0000), "Invalid partition bounds")
        for (index, value, reason) in [(0x8005, 0xa0, "This layout"), (0x8020, 0xff, "This layout"),
                                       (0x8040, 0x01, "Unknown partition table")] {
            var invalid = valid
            invalid[index] = UInt8(value)
            try reject(invalid, reason)
        }

        // An early filesystem must not hide truncation or a read error near EOF.
        for truncate in [true, false] {
            let bytes = backup(offset: 0x210000, size: 0x70000)
            try bytes.write(to: source)
            let reader = try FileHandle(forReadingFrom: source)
            defer { try? reader.close() }
            do {
                _ = try FirmwareManager.streamFilesystem(to: image) { count in
                    precondition(count <= 128 * 1024)
                    if try reader.offset() >= 0x380000 {
                        if !truncate { throw POSIXError(.EIO) }
                        let writer = try FileHandle(forWritingTo: source)
                        try writer.truncate(atOffset: 0x3fffff)
                        try writer.close()
                    }
                    return try reader.read(upToCount: count)
                }
                fatalError("Ignored late read failure")
            } catch FirmwareManager.FirmwareError.flashFailed(let detail) {
                precondition(truncate && detail.hasPrefix("Incomplete backup"))
            } catch let error as POSIXError {
                precondition(!truncate && error.code == .EIO)
            }
            try fm.removeItem(at: image)
        }

        // Do not overwrite an existing file, even through a symlink.
        try valid.write(to: source)
        try fm.createSymbolicLink(at: image, withDestinationURL: source)
        do {
            _ = try FirmwareManager.extractFilesystem(from: source, to: image)
            fatalError("Followed a symlink")
        } catch {
            let original = try Data(contentsOf: source)
            precondition(original == valid)
        }
        try fm.removeItem(at: image)

        // Limit only this test process to force an actual short write.
        signal(SIGXFSZ, SIG_IGN)
        var limit = rlimit(rlim_cur: 65536, rlim_max: 65536)
        precondition(setrlimit(RLIMIT_FSIZE, &limit) == 0)
        do {
            _ = try FirmwareManager.extractFilesystem(from: source, to: image)
            fatalError("Ignored partial write")
        } catch {
            let partial = try Data(contentsOf: image)
            precondition(partial.count == 65536)
        }
        print("Mac backup extraction checks passed")
    }
}
