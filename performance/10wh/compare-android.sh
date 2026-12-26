#!/bin/bash
# Run with a local Android SDK and a JDK compatible with the app.
set -euo pipefail
cd "$(dirname "$0")/../.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
for revision in "${1:-72a761a9357b6cd59a65ee1af6df4e55e3f84a02}" "${2:-7353eac2470caee436f1b3ed25118a00a1e8aa65}"; do
    commit=$(git rev-parse --verify "${revision}^{commit}")
    echo "Testing $commit"
    dir=$(mktemp -d "$tmp/run.XXXXXX")
    git archive "$commit" android | tar -xf - -C "$dir"
    cp performance/10wh/AvailabilityBench.kt "$dir/android/app/src/test/java/com/sugarclock/companion/core/"
    (
        cd "$dir/android"
        ./gradlew --max-workers 2 :app:testDebugUnitTest --tests '*AvailabilityBench*'
        grep 'AVAIL ' app/build/test-results/testDebugUnitTest/*AvailabilityBench*.xml
    )
done
