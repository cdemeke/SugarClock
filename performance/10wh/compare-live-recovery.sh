#!/usr/bin/env bash
# Feed one verified frame, then a reset or a healthy read and a changed frame.
# Usage: bash compare-live-recovery.sh ios|android BEFORE AFTER
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
platform=${1:?choose ios or android}
shift
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
for source in "${@:?provide source trees}"; do
    echo "$source"
    case $platform in
    ios)
        (
            cd "$source/ios"
            awk '
                { print }
                /let config = URLSessionConfiguration.ephemeral/ {
                    print "        config.protocolClasses = [ClockFixture.self]"
                    installed = 1
                }
                /^}/ { exit }
                END { if (!installed) exit 1 }
            ' SugarClock/App/LiveClockDisplayCard.swift > "$temp/Poller.swift"
            awk '
                /@main @MainActor enum LivePreviewCheck/ { exit }
                /guard let clock = clocks\[host\] else/ && !installed {
                    sub(/guard let clock/, "guard var clock")
                    print
                    print "            if host.hasPrefix(\"rate-\") {"
                    print "                let n = log.filter { $0 == host + url.path }.count"
                    print "                clock.drops = host == \"rate-alt.invalid\" ? n % 2 == 0 : (host == \"rate-out.invalid\" && n > 1)"
                    print "            }"
                    installed = 1
                    next
                }
                { print }
                END { if (!installed) exit 1 }
            ' LivePreviewCheck.swift > "$temp/Replay.swift"
            cat "$here/FrameTiming.swift" >> "$temp/Replay.swift"
            swiftc -whole-module-optimization SugarClock/Core/*.swift "$temp/Poller.swift" \
                "$temp/Replay.swift" -o "$temp/frames"
            "$temp/frames" | sort -n
        )
        ;;
    android)
        dest=$(mktemp -d "$temp/tree.XXXXXX")
        rsync -a --exclude=build --exclude=.gradle --exclude=.kotlin --exclude=keystore.properties \
            --exclude='*.jks' --exclude='*.keystore' "$source/VERSION" "$source/android" "$source/protocol" "$dest/"
        (
            cd "$dest/android"
            cp "$here/FrameBench.kt" app/src/test/java/com/sugarclock/companion/core/
            bash gradlew --offline --max-workers 2 :app:testDebugUnitTest --tests '*FrameBench'
            grep 'FRAME ms=' app/build/test-results/testDebugUnitTest/*FrameBench.xml
        )
        ;;
    *) echo "Expected ios or android" >&2; exit 2 ;;
    esac
done
