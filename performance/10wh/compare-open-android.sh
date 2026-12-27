#!/bin/bash
# Uses the host JDK's HttpURLConnection and HTTP server, with no emulator or clock.
set -euo pipefail
cd "$(dirname "$0")/../.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
if [[ "${1:-}" == --hello ]]; then
    export SUGARCLOCK_BENCH_HELLO=1
    shift
fi
: "${1:?Pass one or more revisions or fixture directories}"
for revision in "$@"; do
    echo "Testing $revision"
    dir=$(mktemp -d "$tmp/run.XXXXXX")
    if [[ -d "$revision" ]]; then
        rsync -a --exclude=build --exclude=.gradle --exclude=.kotlin "$revision"/{VERSION,android,protocol} "$dir/"
    else
        commit=$(git rev-parse --verify "${revision}^{commit}")
        git archive "$commit" VERSION android protocol | tar -xf - -C "$dir"
    fi
    test_dir="$dir/android/app/src/test"
    pkg="$test_dir/java/com/sugarclock/companion/core"
    mkdir -p "$test_dir/resources"
    cp "$dir/protocol/fixtures/companion-status.json" "$test_dir/resources/open-status.json"
    cp performance/10wh/OpenBench.kt.in "$pkg/OpenBench.kt"
    # Expose the existing fake radio only inside this temporary test directory.
    sed -i.bak 's/private class StubConnectionTransport(/internal class StubConnectionTransport(/' "$pkg/LocalNetworkAndCoordinatorTests.kt"
    (
        cd "$dir/android"
        bash gradlew --max-workers 2 :app:testDebugUnitTest --tests '*OpenBench'
        grep -oE 'OPEN [^]]+\]' app/build/test-results/testDebugUnitTest/*OpenBench.xml
    )
done
