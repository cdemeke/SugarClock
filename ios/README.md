# SugarClock for iOS

Native SwiftUI + Core Bluetooth companion for firmware 0.3.0 and protocol 1. Minimum deployment target: **iOS 17**, chosen for modern SwiftUI navigation/accessibility without third-party dependencies. Foreground configuration only; the clock works independently when the app closes. No cloud account, subscription, backend, custom pairing cryptography, or background Bluetooth mode.

## Build and run

Open `ios/SugarClock.xcodeproj`, choose the SugarClock scheme and an iPhone. Select your own Apple development team and a bundle identifier you control in Signing & Capabilities. No team ID or credentials are committed. Enable Developer Mode on a development phone when iOS requests it, then build/run. Pair through the app; iOS shows the system passkey prompt on first authenticated GATT access.

```sh
swift test --package-path ios
xcodebuild -project ios/SugarClock.xcodeproj -scheme SugarClock \
  -destination 'generic/platform=iOS' -configuration Release \
  CODE_SIGNING_ALLOWED=NO build
xcodebuild -project ios/SugarClock.xcodeproj -target SugarClock \
  -sdk iphonesimulator -configuration Debug CODE_SIGNING_ALLOWED=NO build
```

The complete simulator build and signed Release archive for build 19 were verified with Xcode 27.0 on October 1, 2026. `generate_project.py` deterministically regenerates the checked-in project after adding Swift source files/assets; XcodeGen is not required.

`Core/Wire.swift` contains encoding, bounded reassembly, the transport contract, request sequencing and saved-ack validation. `Core/BluetoothTransport.swift` is the actual Core Bluetooth implementation. It never falls back to a mock. `MockClockTransport` is explicitly opt-in and compiled only for debug previews; `ProtocolPreview` is labeled as a mock. Swift Package tests exercise the protocol and transport contract without a radio. `Core/ClockModel.swift` coordinates the UI, identity checks and update reconnection. Credentials typed into editors stay in process memory only and are cleared from editor state after submission/disappearance. Preferences store clock IDs, nicknames, expected firmware versions and non-secret schema metadata keyed to a verified device boot. Configuration values and readings are not persisted on the phone. Platform bonding owns its keys; no app-owned secret currently needs Keychain.

The system Bluetooth usage explanation is generated into Info.plist. `PrivacyInfo.xcprivacy` declares app-local UserDefaults use with CA92.1, matching [Apple’s required-reason definition](https://developer.apple.com/documentation/bundleresources/app-privacy-configuration/nsprivacyaccessedapitypes/nsprivacyaccessedapitypereasons). The app uses native Forms, labels, navigation, progress/error text, flexible layout, SF Symbols and existing SugarClock branding. Dynamic Type, VoiceOver and dark-mode physical visual checks are listed in the acceptance document. Wi-Fi and glucose-provider statuses are deliberately separate from configuration persistence.

## Testing on a clock

Use [BLE_MIGRATION.md](../docs/BLE_MIGRATION.md) for fresh, configured-OTA, legacy-USB and broken-Wi-Fi paths. A configured clock requires holding only the middle button for three seconds then releasing to admit a new phone. When recovering a stale bond, forget the device in iOS Settings first, then pair again. The clock keeps up to four phone bonds; pairing a fifth replaces the phone that has gone longest without connecting.

After connecting, open Clock Settings. Existing values and secret-configured indicators are read from the clock. Each editor sends only the field being changed. Secrets have separate leave/replace/clear actions. Integer ranges come from firmware metadata. Glucose thresholds remain integer mg/dL in the protocol; mmol conversion occurs only on an explicit edit/save. Pairing and routine settings changes require neither a known IP address nor joining the temporary AP.

Enterprise PEAP/TTLS settings and an existing CA are preserved/supported. This protocol advertises certificate preservation/use, not CA upload: a new certificate is still uploaded through the existing web settings. That capability boundary is shown in the app.

## App Store and marketing preparation

The [launch kit](launch-kit/README.md) includes the [app companion page in the marketing site](../docs/app.html), support/privacy drafts, English App Store metadata, reviewer hardware instructions, and reproducible iPhone/iPad screenshots plus share artwork. The [submission packet](launch-kit/APP_STORE_SUBMISSION.md) separates completed materials from owner declarations, the missing in-app privacy link, and physical review checks. Public URLs and publication remain pending. The [privacy worksheet](launch-kit/PRIVACY_WORKSHEET.md) describes the current build 24 storage behavior and supersedes earlier in-memory-only statements below.

## TestFlight setup and distribution

1. Complete [physical acceptance](../docs/BLE_ACCEPTANCE.md), including real passkey security, memory pressure, reboot/reconnect, rollback and migration checks.
2. Use an Apple Developer Program account you control. Create the app identifier and App Store Connect app record with your chosen bundle ID, name and SKU. Configure a real development/distribution team in Xcode; do not reuse a placeholder team ID.
3. Review the reused app icon for App Store icon requirements, set the desired marketing version/build number, and prepare screenshots, support URL, privacy policy and reviewer instructions explaining the required TC001 hardware and pairing gesture.
4. Complete App Privacy and export-compliance answers based on the actual final build. The phone app uses only Apple's operating-system encryption through Core Bluetooth, without an embedded encryption implementation or third-party SDK. The generated Info.plist declares `ITSAppUsesNonExemptEncryption = false` for this implementation; revisit that declaration if encryption dependencies or behavior change. Firmware is a separate artifact. Do not invent regulatory or compliance answers.
5. Archive the Release scheme for a generic iOS device using your signing configuration. Validate the archive in Organizer. A successful unsigned SDK build is not a signed install/archive validation.
6. Only after explicit authorization, upload to App Store Connect, finish any required beta review, and add the intended testers. Upload success alone does not establish availability: resolve any **Missing Compliance** status, add the build to the intended group, confirm the tester's account belongs to that group, and verify **Testing**. Internal-only uploads can only be assigned to internal groups. Build **1.0.0 (19)** was uploaded with the owner's authorization and confirmed **Testing** in the existing Internal group on October 1, 2026. Availability in TestFlight does not confirm installation on the owner's phone; firmware releases remain unpromoted.

See [verification results](../docs/BLE_VERIFICATION.md) for exact local builds/tests and remaining environment requirements.

## Screenshots

![Dim greeting, waiting dashes and a sample reading in My Clocks](../docs/screenshots/my-clocks-previews.png)

These three My Clocks previews use synthetic data and the production SwiftUI view rendered on macOS. Run `ios/check_matrix_preview.sh` from the repository root to check colors and column contents and time the column builder. Set `MATRIX_PREVIEW_PNG` to an absolute output path to capture the strip. The timings exclude SwiftUI layout and drawing.

See the [screenshot gallery](../docs/screenshots/README.md) for real simulator captures of the production views with clearly labeled sample data. `capture_screenshots.py` and Debug-only `ScreenshotPreview.swift` provide reproducible captures with Bluetooth and interaction disabled. Screenshot mode requires the explicit `SUGARCLOCK_SCREENSHOT` environment variable; it is absent from Release and never substitutes for a failed connection.

The native [design system and asset provenance](DESIGN.md) follow web UI PR #30, with grouped settings cards, inline controls, and matching system light/dark appearance.

On the no-PSRAM TC001, firmware can briefly suspend Bluetooth to free memory for glucose or other scheduled TLS requests. The current app automatically attempts bounded foreground reconnection, verifies device identity and refreshes settings. It retains unsaved drafts and never replays a settings mutation automatically. Rebuild/run the current app source to include this behavior; older development app builds may require tapping the saved clock again.


### Connection timeout correction (2026-09-06)

Install a newly built iOS app as well as the latest companion firmware for this correction. The previous development app disconnected on `.inactive`, which can occur while iOS presents its Bluetooth pairing sheet. It now disconnects only on `.background`. Firmware also protects fragmented reads and initial authentication before a bounded network pause; it still suspends BLE for TLS/OTA memory and does not promise a continuous radio connection.

During reconnect, settings remain readable/editable, device commands wait for readiness, and Stop reconnecting / Reconnect controls remain accessible. An interrupted schema load is retried as a complete read; existing drafts are preserved. After installing, test pairing (or bond reconnection), full settings load, brightness save/readback, remaining foreground through at least two glucose polls, and a background/foreground round trip. No connected iPhone was available to the agent for signed installation or these checks.


### Reconnection and simpler navigation (build 6)

The home screen opens the last saved clock. My Clocks and Add clock live in a separate sheet, and discovery excludes saved peripheral IDs. Settings use short rows; firmware, diagnostics and advanced controls live under Clock settings. Cached in-memory settings are marked as last loaded while offline; they are never presented as a current glucose reading.

Backgrounding closes the radio session but retains selection and loaded settings. Foreground return reconnects automatically, verifies the bonded device identity and reloads settings before enabling saves. One connection task retries transient connection/read failures up to three times, with cancel and retry controls. Transport waits for Core Bluetooth cancellation before reusing a peripheral, scans during pending reconnection, and shortens post-pairing operation timeouts. A foreground status check every 20 seconds detects a stale link even if iOS still reports it connected. Failed saves are never replayed automatically.

ClockModel now lives in Core so session tests exercise the production coordinator with an injected transport. These cover background return, foreground radio loss, stale links, retry exhaustion, cancellation, identity mismatch, clock switching and lost save acknowledgments. Simulator captures verify presentation; real iPhone/TC001 testing across a five-minute idle interval and network polling remains necessary to establish physical radio reliability. This change does not modify or flash firmware.


### Save receipts and quiet recovery

Settings editors show Saving, Checking save, and Saved on clock beside the save button, with the last confirmation time. Receipts are held per clock in memory and are not erased by reconnect status messages. Settings are read back independently of general clock status, and changed non-secret values are compared before confirmation. Secret values are never retained in a receipt or read back; configured flags require the original save acknowledgment. A lost acknowledgment triggers read-only verification, never an automatic repeat of the write. Later edits are retained if verification finishes after editing resumes.

With previously loaded settings, reconnection uses a small status label and last-sync time. Settings navigation and drafts remain available; controls that send commands still wait for readiness. First-time loading retains its progress indicator. Firmware memory scheduling and radio interruption behavior are unchanged.

### Save confirmation corrections

A matching settings readback confirms a save only when the same response explicitly reports `saved: true`. False or missing durability leaves the operation unconfirmed; a later read-only refresh can finish verification without resending the patch. Secret changes still require the original acknowledgment as well as durable readback.

Delayed confirmation updates the editor's baseline to the confirmed clock settings and retains edits made after submission. Returning to an earlier value remains a change if it differs from the newly saved value. Confirmed fields become clean even while another field is being edited; unit changes retain threshold values, and confirmed secret text is cleared while a newer secret edit is preserved.

All 42 Swift tests pass, including acknowledgment loss, false/missing durability, eventual durable readback without replay, edits during confirmation, units and secret handling. The complete unsigned iPhone Debug build, including assets, passes. These tests do not establish the cause of the owner's later physical second-save failure; a recorded phone/clock retest remains outstanding. No new TestFlight build was uploaded for these corrections.

### Connection status presentation

Loading, Connected and reconnect/failure messages share one row with their status icon. The home header no longer duplicates connection text, initial settings pages avoid a second loading message, and the loading state has no Cancel button. Retry remains available after attempts stop. Loaded settings still use a quiet reconnect indicator and last-sync information. The Debug screenshot fixture covers loading, connected, quiet reconnect, failure and large-text loading; this presentation change does not alter retry limits or firmware radio scheduling.

### Faster foreground recovery (build 18)

Known clocks stay pending through short network pauses and transient failures keep retrying with capped backoff while the app is foreground. Completed schema metadata is reused across app launches only after verifying the same device boot; settings and status are always read fresh. Interrupted schema reads resume completed pages only on that same boot. Stop connecting, clock switching, security-error guidance, confirmed saves and OTA ownership remain available. See [implementation, results and phone test steps](../docs/IOS_CONNECTION_OPTIMIZATION.md). This section supersedes the historical three-/five-attempt limits above.

Build 18 also keeps rediscovery running when iOS no longer has a saved peripheral cached, and shows interrupted saves as unconfirmed while recovery continues. The production transport cancellation boundaries now have direct unit coverage.


### Less disruptive recovery and Add Clock (build 19)

On a previously loaded clock with the same verified boot, firmware and capabilities, reconnect now requires hello and fresh saved settings before enabling commands; it reuses schema metadata and leaves the timestamped status snapshot for the foreground health check or an explicit refresh. A reboot, firmware/capability change or missing boot identity refreshes status and schema. Settings and credentials are still not persisted on the phone, and a save is never replayed automatically. Editors retain unsaved drafts and explain that Save becomes available after reconnecting.

Add Clock stops an unrelated saved-clock connection attempt before discovery, offers **Stop connecting**, cancels an unfinished connection when leaving the screen, and returns control after three failed attempts to add a new clock. Saved-clock recovery continues while foreground, with the existing cancellation and backoff. Discovery prefers the clock's advertised local name so nearby clocks can be distinguished.

**89 Swift tests passed**, the complete simulator build passed, and the signed Release archive succeeded. **1.0.0 (19)** is confirmed **Testing** in the existing Internal TestFlight group as of October 1, 2026. Phone installation and physical iPhone UI/radio acceptance have not been confirmed for this build. See [connection verification](../docs/IOS_CONNECTION_OPTIMIZATION.md) and [the corresponding firmware 0.3.3 recovery changes](../docs/BLE_RECOVERY_2026-10-01.md). This section supersedes the build 18 requirement to fetch status on every reconnect and its unlimited new-clock retries; saved-clock recovery remains persistent.

### Reliable completion of Add Clock (build 21)

New clocks enter My Clocks only after all required initial reads succeed. A
failed setup stays bounded across Retry and app recreation, while existing
saved clocks keep recovering in the foreground. Replacing a cached Bluetooth
identifier preserves the nickname and saves the new identifier only after
completion, including when renamed during loading. This complements build 19's
shorter same-boot reconnect, preserved edits and explicit save confirmation.

**93 Swift tests passed**, along with the complete simulator build and signed
iPhone Release archive. Build 21 supersedes builds 19 and 20; firmware 0.3.4
contains the accompanying crash and glucose-display recovery. See
[verification and remaining phone checks](../docs/BLE_RECOVERY_2026-10-01.md).

App Store Connect confirmed **1.0.0 (21)** as **Testing** in the existing
**Internal** group on October 1, 2026. Test notes are saved. Install build 21
for the phone checks; its availability does not establish installation or
physical Bluetooth reliability.

### Offline edits and Update clock (build 22)

After loading a clock once, its settings and pending edits are available across
screens and app restarts. **Review changes** compares proposals with the last
clock values. **Update clock** captures all current edits and waits up to 90
seconds for a foreground connection before validating and sending one batch.
Cancel keeps edits; later edits remain pending; an attempted update is never
automatically resent. Wi-Fi retains its separate trial-connect action.

The entire workspace uses device-only, when-unlocked Keychain storage. Normal
responses contain configured indicators, and only explicit pending replacements
contain new secret values. The app clears those values on confirmation or
discard. **126 Swift tests passed**, and the real Keychain backend passed the
signed Simulator smoke check. See [behavior, privacy, tests and physical
acceptance](../docs/IOS_OFFLINE_SETTINGS.md). This supersedes earlier statements
that all settings/drafts exist only in memory. Existing firmware 0.3.4 works
with this app update; no new firmware flash is required.

## Build 24: quiet settings and visual Pixel Pets

Pending edits now appear in a floating bottom bar with **Update clock** and
**Review**. Review opens a sheet with an X beside each change and an **Update clock**
action. Cached settings remain editable through quiet automatic reconnections.
A single reserved line briefly confirms success or keeps actionable errors
visible; tap for details. Fresh durable reads remove ordinary edits already
satisfied by the clock without another write. Secret changes and uncertain attempts stay explicit.

The Pixel Pets grid uses production names and artwork for Pip, Boo, Mochi,
Sprout, Pebble, Inky and Maple. All seven require firmware 0.3.5 or compatible
`ambient_character` schema; older firmware keeps its two supported choices.
See [offline update verification](../docs/IOS_OFFLINE_SETTINGS.md) and
[pet compatibility and migration](../docs/PIXEL_PETS_BLE.md).

## Build 25: Wi-Fi first, Bluetooth as fallback

The app now reaches clocks through their local web API when the iPhone is on
the same Wi-Fi network, using any firmware, including mainline 0.2.x, which has
no Bluetooth. Saved clocks remember their address and are found again by
identity if it changes. Add clock lists clocks on your Wi-Fi and accepts a typed
IP address. Bluetooth runs alongside Wi-Fi as a fallback rather than after it,
so a clock that has stopped advertising no longer stalls reconnection. See
[the root cause, behavior, limits and real-clock verification](../docs/IOS_WIFI_CONNECTION.md).
