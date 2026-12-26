#!/bin/bash
# Run from this checkout with the two revisions available locally.
set -euo pipefail
cd "$(dirname "$0")/../.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
for revision in "${1:-72a761a9357b6cd59a65ee1af6df4e55e3f84a02}" "${2:-281c4a3026780cd318d9546873e00adac2d94e8b}"; do
    commit=$(git rev-parse --verify "${revision}^{commit}")
    echo "Testing $commit"
    dir=$(mktemp -d "$tmp/run.XXXXXX")
    git archive "$commit" ios/SugarClock/Core | tar -xf - -C "$dir"
    swiftc -O -whole-module-optimization "$dir"/ios/SugarClock/Core/*.swift \
        performance/10wh/ClockBenchmarks.swift -o "$dir/measure"
    "$dir/measure"
done
