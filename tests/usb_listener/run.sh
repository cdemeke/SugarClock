#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT

clang -c IOKitStub.c -o "$out/IOKitStub.o"
swiftc -swift-version 6 -parse-as-library -import-objc-header IOKitStub.h \
    "$out/IOKitStub.o" ListenerTests.swift ../../onboarding/TC001Setup/TC001Setup/Helpers/USBDetector.swift \
    -o "$out/test-listener"
(ulimit -n 24; "$out/test-listener")
