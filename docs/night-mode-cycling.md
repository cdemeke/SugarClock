# Night-mode screen cycling

“Pause cycling during night mode” defaults off. When enabled, scheduled Night Mode holds the selected screen while manual next/previous navigation remains available. Dawn or disabling the pause resumes automatic cycling with a full interval on the selected screen. Existing low-glucose locks, urgent/stale display priority, night brightness, and alarm behavior still apply.

Show Delta controls both delta rendering and inclusion of the trend screen in automatic and manual navigation. Disabling it removes the trend screen and cancels a delta flash on the next rendered frame. A directly forced trend screen falls back to the trend arrow without a delta.

The setting uses the validated local web/BLE schema and the fleet cosmetic patch allowlist. Partial settings updates preserve it; persistence uses the existing transaction and rollback rules.

## Journal compatibility

The pause flag is aligned to start after the entire current main AppConfig record, including trailing padding. Recovery accepts all previously supported released-main prefixes (before glucose enablement, companion style, alert mode, and device name), the complete current-main record, and the new record. Missing fields retain values loaded from NVS. Host regressions use production fields with ESP32 32-bit unsigned long, exercise both journal keys and both loaded pause values, and fill the old Libre record's trailing padding with nonzero bytes.

The old, unmerged version of PR #34 put its pause flag where released main later added alert_mode. Its interrupted pending_v2 journal has the same byte length as main's record before device_name; values 0 and 1 are valid in both layouts. There is no record marker that distinguishes them. Recovery therefore retains released-main semantics rather than guessing from those bytes. Cross-upgrading an interrupted journal from that old experimental PR build is unsupported; clean saves through the existing NVS keys preserve the pause preference. This limitation does not affect migration from released main.

## Physical qualification

Host tests do not qualify a physical TC001. Before a hardware release, verify daytime cycling, an overnight pause and full-interval dawn resume, manual navigation during the pause, reboot persistence, both Show Delta states including disabling mid-flash, and low/urgent/stale matrix priority. No clock was flashed or firmware deployed while preparing this PR.
