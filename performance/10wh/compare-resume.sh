#!/bin/bash
# Use a Mac with Swift for iOS, or a JDK and the local Android SDK for Android.
set -euo pipefail
cd "$(dirname "$0")/../.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
platform=${1:?Pass ios or android, followed by one or more revisions}
shift
: "${1:?Pass at least one revision}"
for revision in "$@"; do
    commit=$(git rev-parse --verify "${revision}^{commit}")
    echo "Testing $commit"
    dir=$(mktemp -d "$tmp/run.XXXXXX")
    case "$platform" in
        ios)
            git archive "$commit" ios/SugarClock | tar -xf - -C "$dir"
            app="$dir/ios/SugarClock"
            # Run the list's task without rendering the SwiftUI view.
            python3 - "$app/App/MyClocksView.swift" > "$dir/Poll.swift" <<'PY'
import pathlib, re, sys
source = pathlib.Path(sys.argv[1]).read_text()
task = re.search(r'\.task \{(\s*(?:while !Task.isCancelled \{\s*await model\.refreshAvailability\(\).*?\n +\}|await model\.monitorAvailability\(\))\s*)\}', source, re.S)
assert task, "Unrecognized My Clocks task"
print('@MainActor func poll(_ model: ClockModel) async {', task[1], '}')
PY
            swiftc -whole-module-optimization "$app"/Core/*.swift "$dir/Poll.swift" \
                performance/10wh/ResumeBench.swift -o "$dir/measure"
            "$dir/measure"
            ;;
        android)
            git archive "$commit" android VERSION protocol | tar -xf - -C "$dir"
            package=com/sugarclock/companion
            python3 - "$dir/android/app/src/main/java/$package/ui/screens/MyClocksScreen.kt" \
                > "$dir/android/app/src/test/java/$package/core/ResumeBench.kt" <<'PY'
import pathlib, sys
source = pathlib.Path(sys.argv[1]).read_text()
# Expose the existing fake radio in this temporary test tree only.
stub = pathlib.Path(sys.argv[1]).parents[7] / 'test/java/com/sugarclock/companion/core/LocalNetworkAndCoordinatorTests.kt'
stub.write_text(stub.read_text().replace('private class StubConnectionTransport(', 'internal class StubConnectionTransport('))
loop = source.split('LaunchedEffect(previewMode) {', 1)[1].split('    val hasFreshLiveReading', 1)[0]
assert 'coordinator.' in loop and loop.strip().endswith('}')
template = pathlib.Path('performance/10wh/ResumeBench.kt.in').read_text()
print(template.replace('// INSERT EFFECT', loop.rstrip()[:-1].replace('return@LaunchedEffect', 'return')))
PY
            (
                cd "$dir/android"
                bash gradlew --max-workers 2 :app:testDebugUnitTest --tests '*ResumeBench*'
                grep -o 'RESUME .*' app/build/test-results/testDebugUnitTest/*ResumeBench.xml
            )
            ;;
        *) echo "Expected ios or android" >&2; exit 2 ;;
    esac
done
