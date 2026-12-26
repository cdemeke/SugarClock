#!/bin/sh
# Run on macOS. The Swift package excludes App, so compile the real poller
# without the SwiftUI card and answer its requests from LivePreviewCheck.swift.
set -eu
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
awk '
    { print }
    /let config = URLSessionConfiguration.ephemeral/ {
        print "        config.protocolClasses = [ClockFixture.self]"
        installed = 1
    }
    /^}/ { exit }
    END { if (!installed) exit 1 }
' SugarClock/App/LiveClockDisplayCard.swift > "$tmp/Poller.swift"
swiftc SugarClock/Core/*.swift "$tmp/Poller.swift" LivePreviewCheck.swift -o "$tmp/check"
"$tmp/check"
