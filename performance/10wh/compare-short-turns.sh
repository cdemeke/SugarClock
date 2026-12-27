#!/usr/bin/env bash
# Run against the integrated C++ host fixture, including its frame capture stubs.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
for source in "${@:?provide source trees}"; do
    echo "$source"
    c++ -std=c++11 -O2 -iquote "$source" -I"$source/tests/engine_stubs" -I"$source/include" \
        "$here/short-turns.cpp" "$source/src/weather_render.cpp" -o "$temp/turns"
    "$temp/turns"
done
