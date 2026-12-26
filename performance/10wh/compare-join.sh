#!/bin/bash
# Requires Python 3, JDK 17 and the Android SDK. All clock traffic stays in the JVM.
set -euo pipefail
cd "$(dirname "$0")/../.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
for revision in "${1:-72a761a9357b6cd59a65ee1af6df4e55e3f84a02}" "${2:-c6bc8a86837e19acc22d680b113f7a38008cdf6c}"; do
    commit=$(git rev-parse --verify "${revision}^{commit}")
    echo "Testing $commit"
    dir=$(mktemp -d "$tmp/run.XXXXXX")
    git archive "$commit" android protocol VERSION | tar -xf - -C "$dir"
    python3 - "$dir/android/app/src" <<'PY'
from pathlib import Path
import sys

src = Path(sys.argv[1])
screen = (src / "main/java/com/sugarclock/companion/ui/screens/OnboardingScreen.kt").read_text()
# Compile the actual local function, with the Compose fields supplied by the fixture.
start = screen.index("    suspend fun joinSelectedWiFi()")
end = screen.index("\n    }", start) + len("\n    }")
fixture = Path("performance/10wh/JoinTiming.kt.in").read_text()
test = src / "test/java/com/sugarclock/companion/core/JoinTiming.kt"
test.write_text(fixture.replace("    // JOIN_ACTION", screen[start:end]))
PY
    (
        cd "$dir/android"
        ./gradlew --max-workers 2 :app:testDebugUnitTest --tests '*JoinTiming*'
        grep 'JOIN last' app/build/test-results/testDebugUnitTest/*JoinTiming*.xml
    )
done
