#!/bin/bash
# Host-only. The clock store is in-memory, with no credentials or saved drafts.
set -eu
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cat > "$tmp/main.swift" <<'SWIFT'
import Foundation

@inline(never) func digest(_ colors: [UInt32]) -> Int {
    colors.reduce(0) { $0 &+ Int($1) }
}
func measure(_ label: String, _ body: () throws -> Int) rethrows {
    var times = [Double]()
    var checksum = 0
    for _ in 0..<8 {
        let start = DispatchTime.now().uptimeNanoseconds
        checksum &+= try body()
        times.append(Double(DispatchTime.now().uptimeNanoseconds - start) / 1e6)
    }
    print(label, "first ms", times[0], "warm median ms", times.dropFirst().sorted()[3], "sum", checksum)
}

let ids = (0..<1000).map { String(format: "DEVICE%06d", $0) }
let store = MemoryLocalSettingsStore()
try measure("1000 ID checks") {
    for id in ids { try LocalSettingsCodec.validateID(id) }
    return ids.count
}
try measure("1000 absent clocks") {
    var misses = 0
    for id in ids where try store.load(clockID: id) == nil { misses += 1 }
    precondition(misses == ids.count)
    return misses
}
measure("5047 poses") {
    var total = 0
    for pet in PixelPetArtwork.allCases {
        total &+= digest(pet.pixels(frame: nil))
        for tick in 0..<720 { total &+= digest(pet.pixels(frame: tick)) }
    }
    return total
}
SWIFT
for tree in "$@"; do
    echo "$tree"
    core="$tree/ios/SugarClock/Core"
    swiftc -O "$core"/{LocalSettingsStore,SettingsDraft,GeneratedCompanionSpec,PixelPetArtwork}.swift \
        "$tmp/main.swift" -o "$tmp/replay"
    "$tmp/replay"
done
