#!/bin/bash
# Compare integrated trees. These probes use the 20 fps host engine fixtures.
set -eu
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
here=$(cd "$(dirname "$0")" && pwd)
for tree in "$@"; do
    echo "$tree"
    # Supply the same address and server controls to the older host fixture.
    fixture="$tree/tests/test_low_glucose.cpp"
    sed 's|../src/glucose_engine.cpp|glucose_engine.cpp|;s/bool config_has_server() { return true; }/static bool has_server = true; bool config_has_server() { return has_server; }/' \
        "$fixture" > "$tmp/fixture.cpp"
    if ! grep -q 'IPAddress ip;' "$tree/tests/engine_stubs/WiFi.h"; then
        cat > "$tmp/WiFi.h" <<'HEADER'
#pragma once
struct IPAddress {
    int bytes[4];
    IPAddress(int a, int b, int c, int d) : bytes{a,b,c,d} {}
    int operator[](int i) const { return bytes[i]; }
};
struct TestWiFi {
    IPAddress ip{1,1,1,1};
    IPAddress localIP() const { return ip; }
};
static TestWiFi WiFi;
HEADER
    else
        cp "$tree/tests/engine_stubs/WiFi.h" "$tmp/WiFi.h"
    fi
    c++ -O2 -std=c++17 -I"$tmp" -I"$tree/src" -I"$tree/tests" -I"$tree/tests/engine_stubs" \
        -I"$tree/include" "$here/clock-pages.cpp" "$tree/src/weather_render.cpp" -o "$tmp/replay"
    "$tmp/replay"
done
