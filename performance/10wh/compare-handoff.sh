#!/bin/bash
# Requires JDK 17, Android SDK and a populated Gradle cache. All peers are synthetic.
set -euo pipefail
cd "$(dirname "$0")/../.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
for revision in 9a31fa73 8302528c; do
    dir="$tmp/$revision"
    mkdir "$dir"
    git archive "$revision" android protocol VERSION | tar -xf - -C "$dir"
    cat >> "$dir/android/app/build.gradle.kts" <<'GRADLE'

tasks.withType<org.gradle.api.tasks.testing.Test>().configureEach {
    maxHeapSize = "128m"
    jvmArgs("-XX:ActiveProcessorCount=2", "-XX:+UseSerialGC")
}
GRADLE
    testfile="$dir/android/app/src/test/java/com/sugarclock/companion/core/HandoffTiming.kt"
    cat performance/10wh/HandoffTiming.kt.in > "$testfile"
    echo >> "$testfile"
    sed -n '/^private class TimingRadio/,$p' performance/10wh/JoinTiming.kt.in >> "$testfile"
    (
        cd "$dir/android"
        echo "Testing $revision"
        ./gradlew --offline --max-workers 2 :app:testDebugUnitTest --tests '*HandoffTiming*'
        grep 'HANDOFF saved' app/build/test-results/testDebugUnitTest/*HandoffTiming*.xml
    )
done
