#!/bin/sh
# SwiftPM tests only Core. Compile the actual preview and its fixed color on
# macOS without the iOS-only controls that follow it in the same file.
set -eu
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
{
    awk '{ print } /^struct PixelMatrixPreview: View/ { preview=1 } preview && /^}/ { exit }' SugarClock/App/PixelMatrixPreview.swift
    echo 'enum SugarTheme {'
    sed -n '/static func fixed(/,/^    }/p; /static let ledBody =/p' SugarClock/App/DesignSystem.swift
    echo '}'
    cat MatrixPreviewCheck.swift
} > "$tmp/Check.swift"
swiftc -O -parse-as-library SugarClock/Core/GeneratedCompanionSpec.swift \
    SugarClock/Core/PixelPetArtwork.swift "$tmp/Check.swift" -o "$tmp/check"
"$tmp/check" "$@"
