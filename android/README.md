# SugarClock for Android

Native Jetpack Compose + Bluetooth LE + Local Wi-Fi companion for SugarClock firmware (0.2.x Wi-Fi and 0.3.x BLE protocol 1). Minimum SDK: **Android 8.0 (API 26)**, Target SDK: **Android 16 (API 36)**.

## Shared Spec & Zero Duplication Architecture

Both the Swift (`ios/`) and Kotlin (`android/`) companions share a single canonical source of truth in [`protocol/companion/`](../protocol/companion/):

- `schema.json` — BLE UUIDs, protocol limits, all 60+ firmware field definitions, Wi-Fi metadata, colors, labels, choice maps, and friendly display modes
- `timezones.json` — Named POSIX time zones, IANA-to-POSIX rules, and fixed-offset mappings
- `design_tokens.json` — Adaptive Light & Dark v2 color tokens and hero/LED palette
- `led_glyphs.json` — 5×7 LED matrix bitmap font and sun sprite
- `companions.json` — All 7 Pixel Pet metadata, sprites, and palette (verified against `protocol/fixtures/companions.json`)
- `help_topics.json` — Help topics and troubleshooting steps

Regenerate or verify synchronization across JSON, Swift, and Kotlin:

```sh
python3 scripts/generate_companion_spec.py
python3 scripts/generate_companion_spec.py --check
```

## Build & Test

```sh
cd android
./gradlew testDebugUnitTest
./gradlew assembleDebug
./gradlew assembleRelease
./gradlew bundleRelease
```

### Play Store Release Signing

Create a local, gitignored `android/keystore.properties` (or set `SUGARCLOCK_UPLOAD_STORE_FILE`, `SUGARCLOCK_UPLOAD_STORE_PASSWORD`, `SUGARCLOCK_UPLOAD_KEY_ALIAS`, `SUGARCLOCK_UPLOAD_KEY_PASSWORD`):

```properties
storeFile=/path/to/sugarclock-play-upload.jks
storePassword=...
keyAlias=sugarclock-upload
keyPassword=...
```

Outputs:
- `android/app/build/outputs/bundle/release/app-release.aab` (signed Play Store bundle; requires release signing)
- `android/app/build/outputs/apk/release/app-release.apk` (minified & shrunk release APK)
- `android/app/build/outputs/apk/debug/app-debug.apk` (debug APK with preview harness)
