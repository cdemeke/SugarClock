#!/bin/bash
# Run from this checkout with the two revisions available locally.
set -euo pipefail
cd "$(dirname "$0")/../.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
fixture=ClockBenchmarks.swift
mode=""
after=4a122b6b19a6b612e05561571568e6259e3b6f2e
if [[ ${1:-} == --opening ]]; then
    mode=$1
    shift
    : "${2:?Supply the base and candidate revisions for --opening}"
elif [[ ${1:-} == --hosts ]]; then
    shift
    fixture=HostBench.swift
    after=0019f72f15c20f21f062db279067d83a01655709
fi
for revision in "${1:-72a761a9357b6cd59a65ee1af6df4e55e3f84a02}" "${2:-$after}"; do
    commit=$(git rev-parse --verify "${revision}^{commit}")
    echo "Testing $commit"
    dir=$(mktemp -d "$tmp/run.XXXXXX")
    git archive "$commit" ios/SugarClock/Core | tar -xf - -C "$dir"
    swiftc -O -whole-module-optimization "$dir"/ios/SugarClock/Core/*.swift \
        "performance/10wh/$fixture" -o "$dir/measure"
    "$dir/measure" ${mode:+"$mode"}
done
