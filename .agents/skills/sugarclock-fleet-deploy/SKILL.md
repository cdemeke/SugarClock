---
name: sugarclock-fleet-deploy
description: Build signed SugarClock firmware candidates, deploy through Fleet Manager, promote tested candidates to stable, expand rollouts, and report live device update status. Use for SugarClock firmware delivery rather than deployment of the Fleet web service.
---

# SugarClock Fleet deployment

Use https://fleet.sugarclock.com/admin/releases for deployment and
`/admin/devices` and `/admin/overview` for device health. Repository:
`cdemeke/SugarClock`.

## Scope and source of truth

Identify whether the request is to build a candidate, target a test clock,
promote to stable, expand an existing rollout, or read status. A status request
is read-only. Authorization to deploy to a dev clock does not authorize a stable
fleet rollout. Carry explicit rollout authorization forward within the session.

Read the current workflow and implementation before publishing or changing a
rollout; this skill describes operational intent, not a frozen API contract:

- `.github/workflows/preview-release.yml`: signed candidate build.
- `.github/workflows/release.yml`: promotion of tested candidate bytes.
- `docs/fleet-release-migration.md`: Latest pinning and legacy bridge invariants.
- `fleet/README.md`, `fleet/sugarfleet/admin.py`, and
  `fleet/sugarfleet/rollouts.py`: dashboard, APIs, eligibility, and rollout counts.

Use the local SugarClock Fleet MCP server (`fleet_*` tools: `fleet_overview`,
`fleet_list_devices`, `fleet_get_device`, `fleet_list_releases`,
`fleet_list_rollouts`, `fleet_sync_releases`, `fleet_deploy_candidate`,
`fleet_finish_candidate`, `fleet_retry_rollout`, and opt-in stable tools) as the
primary interface whenever it is configured and connected. It returns live
structured JSON directly from `/admin/api/*` with server-enforced scopes and
test-clock allowlists.

When the Fleet MCP server is unavailable (or for session-only UI actions such as
minting/revoking API tokens or editing device state/nicknames), fall back to
Google Chrome with the existing signed-in profile, per the repo owner's
preference. Use available supported browser tools; native Chrome accessibility
control can be a fallback when the browser connection fails.
Do not silently switch to an in-app browser. If neither MCP nor Chrome works,
report the exact blocker and label any historical counts with their observation
date. An unavailable preview alone does not establish that Chrome is unavailable.
Never present cached counts as a live check. Do not copy cookies or credentials
out of Chrome to work around authentication.

## Build and test a candidate

1. Inspect git status, the intended source commit, `VERSION`, existing tags and
   GitHub releases. Preserve unrelated work. Confirm the requested feature is in
   the selected commit. The device needs a strictly newer firmware semver;
   another preview suffix for the same version does not make it upgradeable.
2. If needed, make a focused VERSION bump, record its commit, and create an
   unused immutable `preview-v<version>-<positive integer>` tag. Push only the
   intended ref. A local version bump is not automatically merged into main.
3. Let `preview-release.yml` perform its tests, production firmware/filesystem
   builds, layout checks, signing, and publication. Verify the workflow succeeded.
   Inspect partial publication before retrying a failed run; never overwrite
   published candidate tags or binaries.
4. Verify the signed `ota-manifest.json` using `scripts/ota_manifest.py` and the
   repository public key. Download the firmware and compare its size and SHA256
   with the signed manifest. Record tag, source SHA, workflow URL, release URL,
   version, binary size, and hash. Never expose signing secrets.
5. Synchronize/import the immutable release in Fleet Manager. Review errors for
   the intended release rather than assuming an unrelated import error invalidates it.

## 5-step release & testing pipeline

Every SugarClock firmware release follows this 5-step flow on the Mac bench
(see [docs/release-pipeline.md](../../docs/release-pipeline.md)):

1. **Automatic build and software checks:** Run local/CI firmware builds and
   software tests, publish the signed preview candidate via
   `.github/workflows/preview-release.yml`, verify `ota-manifest.json` and
   firmware SHA-256, and sync into Fleet.
2. **AI Dev fast stress test (~15 min):** Install the candidate on **AI Dev**
   (`clock-a`, role `ai-dev`, from your private local bench registry) — either
   directly over USB via `hil flash --device ai-dev --firmware <bin> --expect-version <ver> --write --confirm-mac <mac> --backup-first --auto-restore-on-failure`
   (fast everyday path; preserves NVS/Wi-Fi/credentials and saves a fresh
   pre-upgrade rollback backup) or via Fleet candidate deployment
   (`fleet_deploy_candidate`). Then run
   `hil stress --device ai-dev --expect-version <ver> --approve-installation <uuid> --backup-first --rollback-backup <pre_upgrade_backup_dir> --auto-restore-on-failure --confirm-mac <mac>`
   so a post-upgrade snapshot is verified for preflight/binary-hash extraction
   while the known-good pre-upgrade backup stays pinned for USB auto-restore.
   This verifies updates/Fleet health, display checks, blood sugar outages &
   autonomous recovery, alarms, over-the-air Bluetooth advertising, and weather
   display (with controlled reset cleanup).
3. **AI Stable overnight real-life test (12–24 hrs):** Only after AI Dev passes,
   install the same candidate on **AI Stable** (`clock-b`, role `ai-stable`,
   from your private local bench registry) — preferring Fleet Wi-Fi candidate
   deployment when allowlisted so the customer OTA path is also exercised
   (or `hil flash --device ai-stable ...` over USB when iterating locally).
   Take a fresh backup (`hil backup --device ai-stable`) so AI Stable's
   installed binary SHA-256 is independently verified, then run
   `hil soak start --device ai-stable --duration 12h --after-dev-run <dev_run_id> --release v<ver> --software-checks pass`
   (12 to 24 hours on real Wi-Fi and live Dexcom/Libre readings — **never** run
   synthetic fake data, demo mode, or stress tests on AI Stable).
4. **One pass/fail scorecard for owner approval:** Generate the single
   plain-English scorecard via `hil scorecard --release v<ver> --software-checks pass`
   and present it to Chris. Wait for explicit approval before promoting to
   stable or touching any customer clock.
5. **Gradual customer rollout with smart guardrails:** Promote the exact tested
   candidate bytes via `release.yml`, sync releases, and roll out across:
   - **10% Canary:** soak 2 days
   - **50% Expanded:** soak 2 days
   - **100% Full Rollout:** monitor 3 days

   Fleet enforces smart pause and auto-retry rules automatically on stable waves:
   - **Keep rolling** for offline/unplugged clocks, auto-updates turned off,
     daytime maintenance windows, or pre-download Wi-Fi hiccups.
   - **Auto-retry once and note it** (without pausing the wave) if a single
     isolated clock loses power or Wi-Fi mid-install or hits a one-off install
     snag.
   - **Auto-pause and alert immediately** if even **1** clock crashes on startup
     and reverts (`rolled_back`), if **2+** clocks fail to install (or >5% of
     the wave), or if **3+** clocks go silent right after starting install
     (>30 min without check-in, or >10% of the wave).

## Target and validate a physical clock

Match the selected clock using its permanent installation UUID, role
(`ai-dev` vs `ai-stable`), hardware, current firmware, and local/USB identity
(`hil inventory`). Do not infer that every connected clock is the dev device.
Keep concrete Fleet IDs, installation UUIDs, MAC addresses, and LAN IPs in the
private local bench registry (`$HIL_HOME/devices.json`), never in tracked repo
files. IP addresses and USB paths are transient and must be rediscovered via
`hil inventory`. Both test clocks must be checked off on the Fleet API token's
test-clock allowlist (`/admin/tokens`) before Fleet will allow over-the-air
candidate deployments to them.

Create a candidate deployment for the selected installation only. Read back the
assignment. Prefer normal Fleet delivery. A user-requested immediate manual
install on the test clock may use the clock's supported install action, after
verifying assignment; do not force public clocks or bypass their auto-update
preferences or maintenance windows. Serial inspection can reset the device.

Installation success requires **boot validation reported to Fleet**, not merely
a download, reboot, or version string. Check device health and last error after
reconnection. Confirm the requested UI feature on the physical device when
possible. Record limitations if functional validation needs user observation.

## Promote and expand

Promote the exact tested preview using the current `release.yml` workflow's
`candidate_tag` input (for example, `gh workflow run release.yml --ref main -f
candidate_tag=<tested-tag>`). Verify stable firmware hash and size match the
candidate and verify its stable signed manifest. Do not rebuild for promotion.

Publishing stable and authorizing Fleet rollout are separate steps. Ordinary
candidate/stable publication must preserve GitHub Latest and the legacy update
offer. Never run the explicit legacy bridge promotion merely to release stable
or reach 100%; it has broader consequences described in the migration document.

In Fleet, follow the **4-stage gradual rollout ladder** unless the user
explicitly authorizes skipping a stage:

1. **Stage 1/4 · Candidate (Dev test clock):** Target the allowlisted dev clock
   only and require `boot_validated` + physical check before promotion (no
   multi-day soak needed).
2. **Stage 2/4 · Stable Canary (10%):** Start new stable rollouts at `10%` (the
   MCP server blocks starting above `25%` unless `allow_skip_canary=true` is
   explicitly authorized). **Soak 2 days** so canary clocks pass through
   nightly maintenance windows.
3. **Stage 3/4 · Expanded Stable (50%):** Expand only after targeted canary
   clocks report `boot_validated` with zero uninvestigated failures/rollbacks.
   **Soak 2 days** before full rollout.
4. **Stage 4/4 · Full Stable (100%):** Expand to `100%` after a healthy
   observation window and **monitor for 3 days**.

Check current failures, rollbacks, deferred devices, and contact status before
expanding. The MCP server blocks percentage expansion whenever `failed > 0` or
`rolled_back > 0` unless explicitly overridden. Investigate new failures rather
than automatically retrying or broadening delivery. Pause or rollback only
within the user's authorized incident scope.

Read back the saved percentage, release, and target count after mutation. If an
action times out, refresh and inspect before repeating it. At 100%, new eligible
clocks can increase the target count beyond the original cohort. Preserve
candidate overrides and device update preferences. 100% authorization does not
mean 100% installation completion.

## Report status

Refresh live results and report the observation time, release/version,
percentage, current targets, boot-validated installs, deferred, pending/waiting
for contact, installing, failed, and rolled back. Waiting for contact is a subset
of pending targets, not an additional count. Distinguish stable rollout results
from the dev candidate; include both only when clearly labeled and unique.
Use the device inventory for the number currently reporting a version; that is
a different measure from historical successful rollout acknowledgments.

Every deployment or rollout status reply MUST use a concise, glanceable
Markdown format populated from `stage_summary` (avoid dense prose paragraphs):

```markdown
**v<version> Rollout (#<id>)** · Observed `<YYYY-MM-DD HH:MM UTC>`

| Stage | Status | Devices | % of Fleet | Wait / Target Date |
| --- | --- | --- | --- | --- |
| 1. Dev Candidate | ✅ Done / 🔵 Current | 1 clock | Dev only | — |
| 2. Canary | 🔵 Current / ✅ Done / ⏭️ Next | <n> clocks | 10% | <wait & YYYY-MM-DD> |
| 3. Expanded | ⏭️ Next / 🔵 Current / ✅ Done / ⬜ Pending | <n> clocks (+<delta>) | 50% | <wait & YYYY-MM-DD> |
| 4. Full Rollout | ⬜ Pending / 🔵 Current / ✅ Done | <n> clocks (+<delta>) | 100% | Monitor 3 days |

**Health Gate:** `<stage_summary.gate_label, e.g. ⏳ Soaking Canary / 🟢 Ready to expand Canary / 🔴 Blocked on Canary>` — `<boot_validated>/<targeted>` boot-validated · `<installing>` installing · `<deferred>` deferred · `<waiting_for_contact>` waiting · `<failed>` failed · `<rolled_back>` rolled back
**Next Action (<YYYY-MM-DD>):** <one crisp sentence + exact command to advance or pause>
```

Bold the active row in the table so the current stage stands out immediately. Keep
any extra notes (such as deferral causes or auto-update settings) to 1–3 short
bullets below the table.

Inspect Clock results or device detail when explaining deferrals; do not guess
that all deferrals have the same cause. Auto-update preference is in device
detail telemetry (`maintenance_window.automatic_install`); count disabled,
enabled, and unknown separately, and state that these are last-reported values.
Offline/dormant devices can retain old firmware without an installation failure.

For a comparison with a previous check, use a small chart when supported by the
host and name both observation dates. Keep the final report concise, link the
Fleet page and release when useful, and describe any remaining uncertainty.
Do not embed this thread's changing rollout counts as permanent skill facts.
