#!/bin/sh
# Run on macOS. The Swift package excludes App, so compile the poller without
# the SwiftUI card and install a local URLProtocol in its ephemeral session.
set -eu
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
awk '
    { print }
    /let config = URLSessionConfiguration.ephemeral/ {
        print "        config.protocolClasses = [FrameFixture.self]"
        installed = 1
    }
    /^}/ { exit }
    END { if (!installed) exit 1 }
' SugarClock/App/LiveClockDisplayCard.swift > "$tmp/Poller.swift"
# A same-file extension can exercise private fetchOnce without a production test hook.
cat LiveDisplayReplay.swift >> "$tmp/Poller.swift"
swiftc -whole-module-optimization SugarClock/Core/*.swift "$tmp/Poller.swift" -o "$tmp/replay"
"$tmp/replay"
