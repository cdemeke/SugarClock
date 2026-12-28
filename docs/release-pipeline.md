# SugarClock 5-Step Release & Testing Pipeline

This guide describes how every SugarClock firmware update moves safely from code to customers using the two physical USB clocks connected to Chris's Mac (**AI Dev** and **AI Stable**) and SugarClock Fleet.

## Bench Clocks

Both clocks are enrolled in `$HIL_HOME/devices.json` with separate roles so test commands can never mix them up:

| Role | Alias | Purpose | Rules |
| --- | --- | --- | --- |
| **AI Dev** | `clock-a` (`ai-dev`) | Fast ~15-minute stress test | Runs synthetic blood sugar, outages, weather, alarms, Bluetooth, and display checks. Auto-restores from USB backup if anything breaks. |
| **AI Stable** | `clock-b` (`ai-stable`) | Overnight 12–24 hour real-life test | Runs strictly on real Wi-Fi and live blood sugar readings. Synthetic/fake data and stress tests are blocked on this clock. |

Before Fleet can send preview updates to both clocks, make sure both installation IDs are checked off on the Fleet API token allowlist at `https://fleet.sugarclock.com/admin/tokens`.

## Deploying Builds to Your Desk Clocks (USB or Fleet Wi-Fi)

You can install a build onto **AI Dev** or **AI Stable** two ways:

| Method | When to use | Command |
| --- | --- | --- |
| **USB cable (default for fast testing)** | Fast everyday testing directly from this Mac — no Fleet allowlist needed. Preserves Wi-Fi, blood sugar credentials, Bluetooth bonds, and all settings (only writes the active app slot, never NVS), verifies the written bytes, checks boot, and can auto-restore from backup if the build fails to boot. | `hil flash --device ai-dev --firmware <path.bin> --expect-version <ver> --write --confirm-mac <mac> --backup-first --auto-restore-on-failure` |
| **Fleet Wi-Fi update (recommended before customer rollout)** | Verifies the exact over-the-air Wi-Fi download, signature check, reboot, and Fleet confirmation path customers use. Requires the clock to be checked off on the Fleet API token allowlist at `https://fleet.sugarclock.com/admin/tokens`. | `fleet_deploy_candidate` to AI Dev / AI Stable |

## The 5-Step Flow

| Step | What happens | Command |
| --- | --- | --- |
| **1. Build & Software Checks** | Automatic firmware build, software unit tests, signed preview publication, and Fleet release sync. | CI (`preview-release.yml`) + `fleet_sync_releases` |
| **2. AI Dev Fast Stress Test (~15 min)** | Install on AI Dev (via USB `hil flash --backup-first` — note the saved pre-upgrade backup path — or Fleet candidate), capture the post-upgrade snapshot (`--backup-first`), and test updates/Fleet health, display & brightness, blood sugar + 503 outages + automatic recovery, alarms/buzzer, over-the-air Bluetooth advertising, and weather display (cleared via controlled restart). Auto-restores the pre-upgrade rollback backup over USB if anything breaks. | `hil stress --device ai-dev --expect-version <ver> --approve-installation <uuid> --backup-first --rollback-backup <pre_upgrade_backup_dir> --auto-restore-on-failure --confirm-mac <mac>` |
| **3. AI Stable Overnight Real-Life Test (12–24h)** | Hands off only after AI Dev passes (`--after-dev-run` required). Install the same build on AI Stable (via Fleet Wi-Fi candidate to also verify customer OTA, or via USB `hil flash`) and monitor passively over real Wi-Fi and live Dexcom/Libre readings for 12–24 hours (no fake data, no demo mode, no resets, keeps Mac awake). | `hil soak start --device ai-stable --duration 12h --after-dev-run <dev_run_id> --release v<ver> --software-checks pass` |
| **4. Single Pass/Fail Scorecard** | Produces one plain-English **PASS / FAIL** scorecard summarizing Steps 1–3 for Chris's approval before any customer clock gets the update. Short test runs (`--allow-short`) are never eligible for release PASS. | `hil scorecard --release v<ver> --software-checks pass` |
| **5. Gradual Customer Rollout** | Promotes the exact tested candidate bytes to stable and rolls out gradually: **10% (2 days) -> 50% (2 days) -> 100% (3 days)**. | `release.yml` + Fleet gradual rollout |

## Smart Customer Rollout Rules

To avoid false alarms while still catching real problems immediately, Fleet enforces three automatic rules on customer (stable) waves:

| Situation | What Fleet does |
| --- | --- |
| Unplugged/offline clocks, auto-updates turned off, daytime maintenance windows, or pre-download Wi-Fi hiccups | **Keeps rolling** — these are normal daily conditions, not failures. |
| A single clock loses power or Wi-Fi mid-install or hits a one-off install snag | **Auto-retries once and notes it** — does not pause the wave for everyone else. |
| Even **1** clock crashes on startup and reverts to the old version, **2+** clocks fail to install (or **>5%** of the wave), or **3+** clocks go silent right after starting install (>30 min without check-in, or **>10%** of the wave) | **Auto-pauses immediately and flags an alert** so no more clocks start updating until investigated. |

## Safe Dry Run

You can verify both clocks, backups, Fleet connectivity, and preflight checks anytime without changing settings or rebooting either clock:

```sh
export HIL_HOME="$HOME/Library/Application Support/SugarClock/HIL/state"
python -m hil inventory
python -m hil stress --device ai-dev --dry-run
python -m hil soak start --device ai-stable --duration 12h --dry-run
```
