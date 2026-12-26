#!/bin/sh
# SwiftPM excludes App. Compile the real poll loop with an in-memory transport.
set -eu
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
awk '
    /private let session: URLSession/ { print "    let session = ReadingClock()"; next }
    /^    init\(\) \{/ { skip=1 }
    skip && /^    }/ { skip=0; next }
    !skip { print }
    /^}/ { exit }
' SugarClock/App/LiveClockDisplayCard.swift > "$tmp/Poller.swift"
swiftc -whole-module-optimization SugarClock/Core/*.swift "$tmp/Poller.swift" ReadingReplay.swift -o "$tmp/replay"
"$tmp/replay"
