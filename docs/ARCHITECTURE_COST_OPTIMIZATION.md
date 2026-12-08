# SugarClock Architecture & Cost Optimization Blueprint

> **Status:** Production Architecture Blueprint (PR Stack `cost/1`–`cost/6`)  
> **Scope:** Full-stack topology, baseline scaling cliffs, hosting cost models (100–50,000 devices), implemented 6-PR optimization stack, Cloudflare Pages/R2 zero-egress runbooks, and Phase 2 roadmap.

---

## Executive Summary

SugarClock is engineered to run at hobbyist-grade fixed costs even at commercial IoT fleet scale—without compromising signed OTA security, glucose alert latency, or the zero-backend privacy posture of the iOS and Android companion apps.

Before optimization, SugarClock's Fleet server, firmware check-in cadence, and CI/CD pipelines hit multiple hard operational and billing cliffs between **2,300 and 10,000 devices**:
- Unoptimized 5-minute check-ins with a deferred-update POST storm generate **86.4M–432M requests/month** and **34.6–173 GB/day** of SQLite WAL writes at 10k–50k devices.
- Unbounded admin/MCP endpoints hit the **4 MB client cap** at ~3,000–3,900 devices and balloon to **~30 MB per request** at 10,000 devices.
- `ipwho.is` geolocation exhausts its 10,000/month free tier at **~2,300 devices**.
- `PRAGMA synchronous=FULL`, per-request connection churn, and inline hourly maintenance inside `POST /device/v1/check-in` create a severe write-lock wall under burst load.

With the **6-PR optimization stack (`cost/1` through `cost/6`)** paired with **Cloudflare Free (Edge Proxy + Pages + R2)** and a **single VPS**, SugarClock scales cleanly to **10,000+ active devices for ~$13/month amortized** (~$4.50–$5/mo VPS + $8.25/mo Apple Developer Program) and to **50,000 active devices for ~$20/month**—an **85–95%+ cost reduction** compared to vertically scaled unoptimized hosting, managed cloud stacks ($250–$900+/mo), or metered serverless edge stacks.

---

## 1. Full-Stack Architecture Topology

SugarClock splits responsibilities across six loosely coupled subsystems so high-frequency, privacy-sensitive data (blood glucose, local credentials, companion control) never transits SugarClock servers.

```mermaid
flowchart TB
    subgraph Devices["ESP32 Fleet (Ulanzi TC001, 4 MB Flash)"]
        FW["SugarClock Firmware\n(Arduino/ESP-IDF + NimBLE)\nPinned TLS Roots"]
    end

    subgraph Mobile["Companion Mobile Apps (Zero Backend)"]
        IOS["iOS App (SwiftUI)\nCoreBluetooth + LAN HTTP"]
        AND["Android App (Compose)\nAndroid BLE + LAN HTTP"]
    end

    subgraph BYOK["Direct External APIs ($0 SugarClock Cost)"]
        CGM["Dexcom Share / FreeStyle Libre\nNightscout (User BYOK)"]
        WX["OpenWeatherMap (User API Key)\n& pool.ntp.org (UDP:123)"]
    end

    subgraph Edge["Cloudflare Free Tier ($0/mo)"]
        CF_PROXY["Cloudflare Edge Proxy\nTLS 1.2/1.3, DDoS, Static Cache\nManaged Transform Geo Headers"]
        CF_PAGES["Cloudflare Pages (Target)\nsugarclock.com + device-locales\n$0 Unlimited Bandwidth"]
        CF_R2["Cloudflare R2 (Target)\nOTA .bin Mirror + SQLite Backups\n$0 Egress (10 GB Free)"]
    end

    subgraph VPS["Single VPS ($4.50-$12/mo, 20 TB Egress)"]
        NGINX["nginx Reverse Proxy\nHTTP/2, gzip, keepalive 32\nRate Limits, access_log off"]
        GUNI["Docker: SugarFleet\nPython 3.13 + Flask + Gunicorn\n1 worker x 8 threads"]
        SQLITE[("SQLite WAL (/data/sugarfleet.db)\nThread-local Pool + Write Coalescing\nBackground Maintenance Daemon")]
    end

    subgraph SaaS["Static / DevOps / Analytics ($0 Free Tiers)"]
        GH["GitHub Pages (Current Web)\nGitHub Releases (Signed OTA)\nGitHub Actions CI/CD"]
        PH["PostHog US Cloud\nperson_profiles: 'never'\n1M Free Events/mo (Site Only)"]
    end

    IOS <-->|"BLE GATT v1 + LAN HTTP\n(Zero Cloud Calls)"| FW
    AND <-->|"BLE GATT v1 + LAN HTTP\n(Zero Cloud Calls)"| FW

    FW -->|"Direct HTTPS/UDP"| CGM
    FW -->|"Direct HTTPS/UDP"| WX

    FW -->|"HTTPS /device/v1/*\nKeep-Alive + Adaptive Cadence"| CF_PROXY
    CF_PROXY -->|"Origin TLS + CF-IP* Headers"| NGINX
    NGINX -->|"HTTP/1.1 keepalive"| GUNI
    GUNI <--> SQLITE

    FW -->|"Signed Manifest & .bin\n(Zero Fleet Egress)"| GH
    FW -.->|"Zero-Egress Migration\n(No FW/CA Change)"| CF_R2
    FW -->|"Non-EN device-locales/*.json"| GH
    FW -.->|"Zero-Egress Migration"| CF_PAGES

    SQLITE -.->|"Daily WAL-Safe Backup\nfleet/backup-r2.sh.example"| CF_R2
    CF_PAGES -.->|"Marketing Site Only"| PH
    GH -->|"Marketing Site Only"| PH
```

### Subsystem Inventory & Codebase Anchors

| Subsystem | Stack / Runtime | Hosting & Key Codebase Paths | Running Cost Driver |
| --- | --- | --- | --- |
| **ESP32 Firmware** | Arduino/ESP-IDF + NimBLE, 4 MB flash (`1,835,008 B` OTA slot), mbedTLS pinned roots (`ISRG Root X1`, `Sectigo E46/R46`, `GTS Root R1/R4`) | `src/fleet_manager.cpp`, `src/fleet_policy.cpp`, `include/network_schedule.h`, `src/ota_manager.cpp`, `include/ota_trusted_roots.h`, `src/net_check.cpp` | Drives >99.9% of Fleet requests, TLS CPU, and OTA binary egress |
| **Fleet Backend** | Python 3.13-slim, Flask (`>=3.1,<4`), Gunicorn (`1 worker × 8 threads`), SQLite WAL (12 tables + 9 migrations), `openssl` CLI | `fleet/Dockerfile`, `fleet/compose.yaml`, `fleet/nginx.conf.example`, `fleet/sugarfleet/{db,device,rollouts,releases,telemetry,geolocation,admin}.py`, `fleet/mcp_server.py` | Single VPS compute/RAM/IOPS; zero OTA binary egress (clocks fetch `.bin` directly from Releases/R2) |
| **Marketing Site & Web Flasher** | Static HTML/CSS/JS + 7 static localized landings (`scripts/build_i18n.py`), self-hosted WOFF2 fonts, 19 `device-locales/*.json` catalogs, `esp-web-tools` USB flasher (`1.88 MiB` across 5 `.bin` parts) | `docs/` (`CNAME` → `sugarclock.com`, `index.html`, `manifest.json`, `installer-artifacts.json`, `js/device-locales/`, `fonts/`) | GitHub Pages today ($0, 100 GB/mo soft cap); Cloudflare Pages target ($0 unlimited bandwidth) |
| **OTA Binary & Manifest Hosting** | RSA-2048/SHA-256 signed `ota-manifest.json` + `sugarclock-v<ver>.bin` (~1.48–1.76 MB) | GitHub Releases (`scripts/ota_manifest.py`, `.github/workflows/{preview-release,release}.yml`) → Cloudflare R2 target | $0 today (per-IP 429 risk on burst); $0 egress on R2 (10 GB + 10M reads/mo free) |
| **Web Analytics** | PostHog US Cloud (Project `334814`), `person_profiles: "never"`, autocapture/replay/surveys/heatmaps all `false`, 16 explicit events (~3–6 events/visit) | `docs/ANALYTICS.md`, `docs/js/analytics-config.js`, `docs/js/analytics.js` | $0 up to 1M events/mo (~170k–330k site visits/mo); zero device/mobile telemetry |
| **Companion Apps (iOS / Android)** | Native SwiftUI + CoreBluetooth (`ios/`); Native Jetpack Compose + Android BLE (`android/`); shared codegen spec (`protocol/companion/*.json`); zero third-party SDKs | `ios/SugarClock/`, `android/app/`, `protocol/SUGARCLOCK_BLE_V1.md` | Fixed platform fees only ($99/yr Apple + $25 one-time Google Play); **$0/mo backend at any scale** |
| **CI/CD** | GitHub Actions (`ubuntu-latest` + `macos-latest` for iOS) | `.github/workflows/{ci,preview-release,release,promote-bridge}.yml` | Free on public repos; `macos-latest` carries a 10× Linux-minute multiplier on private/paid tiers |

---

## 2. Current Cost & Scaling Model (Before Optimization)

### Baseline Traffic & Storage Measurements (Codebase-Audited)

Every figure below is measured directly from the pre-optimization SugarClock codebase (`main` prior to `cost/1`–`cost/6`):

- **Fleet Check-In Payload & Wire Footprint (`POST /device/v1/check-in`)**:
  - Request JSON: **845 B** firmware compact / **967 B** fixture (+ ~280 B HTTP headers ≈ **~1,250 B** HTTP ingress).
  - Response JSON: **87 B** idle / **362–405 B** with update offer (+ ~180 B HTTP headers ≈ **~270 B** idle HTTP egress).
  - Full TLS 1.2 handshake on every call (stack-local `WiFiClientSecure`, 0% keep-alive/resumption): **~5.0 KB wire** (~1.2 KB in / ~3.8 KB out including certificate chain) → **~6.6 KB total wire per check-in** (~2.3 KB in / **~4.3 KB server egress**, of which **~75%** is repeated TLS certificate chains).
- **Fleet Request Cadence (Before Optimization)**:
  - **Idle fleet-aware clock (`300 s` default, clamped `300–600 s`)**: **288 check-ins/device/day** = **1.81 MB/day total wire** (**1.18 MB/day server egress**).
  - **Active rollout day (deferred-update POST storm)**: Outside the 1-hour maintenance window (23 h/day)—or 24 h/day when `auto_update_enabled=false`—every check-in triggers an immediate second HTTPS POST (`POST /device/v1/updates/{id}/result` with `deferred`, ~5.8 KB wire) with a fresh TLS handshake and SQLite write = **564 req/device/day** (**3.35 MB/day wire**, nearly **2× load**).
  - **Legacy pre-PR#37 clocks (clamped `150 s`)**: **576 req/device/day** (**3.63 MB/day wire**).
- **SQLite Storage & Write Amplification**:
  - Row + index size: **1,016 B/device** (`devices`), **373 B/device/rollout** (`rollout_cohort` + `rollout_targets`). Total DB size at 10k devices (12 rollouts/180d) is only **~55 MB** (~275 MB at 50k devices).
  - Per-check-in WAL write amplification: unconditional 21-column `UPDATE devices` (~700–900 B unchanged JSON + `devices_activity` B-tree update) + redundant `offered_at` writes + `UPDATE commands` expiry + `synchronous=FULL` `fsync()` = **~8–16 KB (avg ~12 KB) WAL disk write per check-in**.

### Pre-Optimization Scaling Table (100 → 50,000 Devices)

| Metric (Unoptimized @300s Fleet-Aware) | 100 Devices | 1,000 Devices | 10,000 Devices | 50,000 Devices |
| --- | ---: | ---: | ---: | ---: |
| Sustained Fleet RPS (Idle / Rollout) | 0.33 / 0.65 | 3.33 / 6.53 | **33.3 / 65.3** | **166.7 / 326.4** |
| Fleet Check-In Requests / Month (Idle) | 864 K | 8.64 M | **86.4 M** | **432 M** |
| HTTP App Ingress / Month (~1.25 KB/req) | 1.08 GB | 10.8 GB | **108 GB** | **540 GB** |
| Total Server Egress / Month (incl. TLS ~4.3 KB/req) | 3.5 GB | 35.4 GB | **354 GB** | **1,770 GB** |
| SQLite WAL Disk Writes / Day (~12 KB/req) | 0.35 GB/d | 3.46 GB/d | **34.6 GB/d** | **173 GB/d** |
| SQLite DB Footprint (active + 12 rollouts/180d) | ~0.6 MB | ~5.5 MB | ~55 MB | ~275 MB |
| `ipwho.is` Lookups / Month (4.33/dev/mo if enabled) | 433 | 4,330 | **43,300 (OVER CAP)** | **216,500 (PAID)** |
| OTA Binary Bandwidth / Full Release (~1.5–1.76 MB/dev) | ~0.16 GB | ~1.6 GB | **~16 GB** | **~80 GB** |
| Admin `/admin/api/rollouts` Payload (10 rollouts) | ~0.3 MB | ~3.0 MB | **~30 MB** | **~150 MB (OOM)** |

### Exact Failure Cliffs of the Unoptimized Stack

| Scale / Trigger | Component & Code Location | Failure Mode |
| --- | --- | --- |
| **~2,300 devices** | `fleet/sugarfleet/geolocation.py` (`ipwho.is`) | Exhausts `ipwho.is` 10,000 req/mo free non-commercial cap (4.33 lookups/dev/mo). Circuit breaker trips and suppresses retries for 7 days. |
| **~3,000–3,900 devices** | `fleet/client.py:22` (`MAX_RESPONSE_BYTES = 4 MB`), `fleet/mcp_server.py:443,480` | `GET /admin/api/rollouts` (298 B/target × 5 rollouts = 4.5 MB at 3k devices) and `GET /admin/api/devices` (1,033 B/dev = 4.0 MB at 3.9k devices) break the MCP client's 4 MB response cap. |
| **10,000 devices** | `fleet/sugarfleet/admin.py:521-529`, `templates/releases.html:58-59` | `/admin/api/rollouts` returns **~30 MB uncompressed JSON** (10 rollouts × 10k targets) on every `/admin/releases` page mount, triggering Gunicorn memory spikes and 30 s worker timeouts. |
| **10,000 devices** | `fleet/sugarfleet/__init__.py:45`, `device.py:151-157` | Hard `FLEET_MAX_RECORDS=10000` cap rejects newly enrolled clocks with HTTP `503`. |
| **10k–50k devices / bursts** | `fleet/sugarfleet/db.py:9-23`, `device.py:202-248`, `telemetry.py:215-238` | Per-request `sqlite3.connect()` + `PRAGMA journal_mode=WAL` + default `PRAGMA synchronous=FULL` (`fsync()` per commit) + inline hourly `telemetry.maintenance()` holding the global SQLite write lock across full table scans → stalls all 8 Gunicorn threads and hits 5 s `SQLITE_BUSY` 500s. |
| **03:00 AM Local (Rollouts)** | `src/config_manager.cpp:161`, `src/fleet_manager.cpp:553-577` | All clocks default to 03:00–04:00 local time with **0 stagger**. At 10k devices (~4k EST), all targeted clocks hammer `/authorize` (`BEGIN IMMEDIATE` lock) + GitHub `.bin` downloads within 5 minutes (**~40 Fleet req/s + ~6.3 GB/5 min burst**). |
| **Site & Locale Growth** | `docs/` on GitHub Pages | 100 GB/mo soft bandwidth cap (~51k USB web flashes at `1.88 MiB` each; 10k non-English clocks fetching `js/device-locales/*.json` avg `34.2 KiB` against GitHub Pages' fixed 10-min TTL = ~10.3 GB/mo). Published `docs/` is 27 MB, of which **17.1 MB (63%)** is internal `docs/pr/` (8.0 MB) + `docs/screenshots/` (9.1 MB). |
| **Synchronized OTA Rollouts** | GitHub Releases (`releases/download`) | Undocumented per-IP HTTP `429` rate limits on GitHub's redirector threaten multi-clock school/clinic NATs and large rollouts. |
| **Every PR / Push** | `.github/workflows/{ci,preview-release,release}.yml` | `macos-latest` (10× Linux-equiv multiplier, ~4–6 min = 40–60 equiv mins) ran unconditionally with zero `paths` filter or cache; `feature/**` push trigger doubled runs on PRs (**~100–190 Linux-equiv mins/PR**); 6 duplicate test runs + uncached PlatformIO/Playwright/Docker + unused `platformio` install in `release.yml`. |

### Mobile Companion Apps & External APIs (Baseline & Post-Optimization)

- **iOS & Android Companion Apps**:
  - **Fixed platform fees**: Apple Developer Program **$99/year ($8.25/mo amortized)** + Google Play Console **$25 one-time**. App Store / TestFlight / Play distribution bandwidth = **$0**.
  - **Backend cost at ANY scale (100 to 50,000+ devices)**: **$0/month**. Both apps have zero third-party SDKs (no Firebase, CloudKit, Push/APNs, Sentry, PostHog, or OkHttp), store offline drafts locally in hardware-backed non-synced Keychain/Keystore, and communicate strictly over BLE GATT v1 + local LAN HTTP (`http://<clock-ip>/api/*`).
  - **Architectural Rule**: **Preserve the 100% backend-free mobile design.** Routing OTA or Fleet traffic through phones would break the zero-data-collection privacy posture (`PrivacyInfo.xcprivacy`, Play Data Safety "No") and add cloud/maintenance complexity with negligible benefit over firmware-side cadence reduction.
- **External APIs (Zero Direct SugarClock Project Bill)**:
  - **Dexcom Share** (336 req/dev/day before fix; 1h re-auth), **FreeStyle Libre** (1,440 req/dev/day), **Nightscout** (1,440 req/dev/day), and **OpenWeatherMap** (96 req/dev/day, user's own API key) are user-authenticated BYOK endpoints called directly from the ESP32 = **$0 SugarClock infrastructure cost**.
  - **NTP & Diagnostics**: Before PR 4, `src/net_check.cpp` (96 UDP NTP probes/day) + `time_engine.cpp` (28 SNTP calls/day) sent **~124 NTP packets/device/day** (~1.24M/day at 10k devices, risking `pool.ntp.org` rate-limiting), and `resolve_data_host()` triggered **96 wasted TLS handshakes/day** to `share2.dexcom.com` on clocks with `glucose_enabled == false`.

---

## 3. Hosting Architecture Comparison (Why Optimized Single-VPS SQLite + Cloudflare Free Wins)

### Monthly Total Cost of Ownership (Infrastructure + $8.25/mo Amortized Apple Dev)

| Architecture Option | 100 Devices | 1,000 Devices | 10,000 Devices | 50,000 Devices | Key Failure / Cost Drivers |
| --- | ---: | ---: | ---: | ---: | --- |
| **1. Unoptimized VPS + Paid `ipwho.is` + Vertical Scaling** | ~$14/mo<br>*(VPS $6)* | ~$20/mo<br>*(VPS $12)* | **$88–$170+/mo**<br>*(4–8 vCPU NVMe + paid geo)* | **Fails / $250+/mo**<br>*(fsync wall + admin OOM)* | `synchronous=FULL` IOPS wall, 173 GB/d WAL churn, paid geolocation >2.3k devices, 30–150 MB admin payloads |
| **2. Managed Cloud (ECS/Fly.io + Managed Postgres + Redis + NAT/Egress)** | ~$58/mo<br>*(Infra ~$50)* | ~$98/mo<br>*(Infra ~$90)* | **~$258/mo**<br>*(Infra ~$250)* | **$908+/mo**<br>*(Infra $900+)* | Always-on multi-service floor (DB + cache + LB + compute) + cloud egress ($0.09/GB) + NAT gateway |
| **3. Serverless Edge (Cloudflare Workers + D1)** | ~$13/mo<br>*(Free/Base $5)* | ~$18/mo<br>*(~$10 infra)* | **$53–$120+/mo**<br>*(pre-cut 86M req/mo)* | **$258+/mo**<br>*(pre-cut 432M req/mo)* | Workers billed per request ($0.30–$0.50/M) + D1 row-write metering ($1.00/M writes); even after cadence cuts, linear per-request/write metering beats a fixed $5–$12 VPS only below ~500 devices |
| **4. Recommended: Optimized Single-VPS SQLite + Cloudflare Free (Edge + Pages + R2) + PostHog Free** | **~$13/mo**<br>*(VPS $4.50–$5)* | **~$13/mo**<br>*(VPS $4.50–$5)* | **~$13/mo**<br>*(VPS $4.50–$5)* | **~$20/mo**<br>*(VPS ~$12)* | **Fixed $4.50–$12/mo VPS (20 TB egress)** + **$0 Cloudflare Free/Pages/R2** + **$0 PostHog Free**. **85–95%+ savings at 10k–50k devices!** |

*(One-time Google Play Console registration is $25 and excluded from recurring monthly totals; Apple Developer Program $99/yr is amortized at $8.25/mo across every column.)*

### Why Single-VPS SQLite + Cloudflare Free Dominates This Workload

1. **Zero per-request or per-write cloud tax**: A $4.50/mo Hetzner CX22 (2 vCPU, 4 GB RAM, 40 GB NVMe, **20 TB egress**) or $6–$12/mo DigitalOcean Droplet includes massive headroom with flat billing. Cloudflare Free absorbs edge TLS termination, DDoS mitigation, `/static/` caching, and `$0` Managed Transform geolocation headers.
2. **The entire 50,000-device database fits in RAM**: At ~275 MB for 50k devices + 180 days of rollout history, SQLite with `mmap_size = 128–256 MB` and OS page cache serves reads at **sub-millisecond zero-network-RTT** latency—faster than any managed Postgres instance over a VPC hop.
3. **Write coalescing + adaptive cadence eliminate SQLite's single-writer ceiling**:
   - Unoptimized at 50k devices: `166.7` individual `fsync()` commits/sec (fails).
   - After PR 1 (SQLite connection pooling + hot-path indexes + `synchronous=FULL` durability preserved by default, optional `FLEET_SQLITE_SYNCHRONOUS=NORMAL`) + PR 3 (5 s `HeartbeatBuffer` batching) + PR 4 (1800–3600 s idle cadence): **~13.9–27.8 req/sec** of steady-state volatile heartbeats coalesce into **~0.2 batched SQLite commits/sec**—preserving full `synchronous=FULL` power-loss durability for credentials, rollouts, commands, and audit records (while buffered volatile heartbeats intentionally accept up to a 5 s window in RAM on sudden power loss).
4. **Zero-egress binary & web distribution**: Moving static `docs/` to **Cloudflare Pages** ($0 unlimited bandwidth) and OTA `.bin`s + daily SQLite backups to **Cloudflare R2** ($0 egress; 10 GB storage + 10M Class B reads/mo free) removes every bandwidth cliff at zero incremental cost.

---

## 4. Implemented Stack of 6 PRs (Summary & Quantified Savings)

The optimization work is delivered as a clean, independently verifiable 6-PR stack preserving 100% protocol backward compatibility and full rollout/OTA integrity:

| PR / Branch | Scope & Key Mechanisms | Quantified Impact & Verified Benchmarks |
| --- | --- | --- |
| **PR 1**<br>`cost/1-fleet-sqlite-hotpath` | **SQLite Engine, Indexes & Background Maintenance**: Thread-local connection pool (`db.py`); startup-only `WAL`, default `synchronous=FULL` (opt-in `FLEET_SQLITE_SYNCHRONOUS=NORMAL`), `temp_store=MEMORY`, 16 MB cache, 128 MB mmap; migration `0009_cost_and_scale_indexes.sql` (`rollouts_kind_id`, `devices_last_seen`, `devices_installation_id_lower`, `commands_created_at`, `audit_events_created_at`); write-locked unchanged-column check-in diff (refreshing `features_reported_at` without rewriting `features_json`), guarded `offered_at IS NULL` & command-expiry writes, in-process rollout cache (`rollouts.py`); background `MaintenanceWorker` daemon (`telemetry.py`). | **Verified `load_test` (1,000 devices)**:<br>• Paced `p95`: **12.9 ms → 6.18 ms (-52%)**<br>• Reconnect burst: **1,057 → 1,513 RPS (+43%)**<br>• Burst `max` latency: **882 ms → 210 ms (-76%)**<br>• **~80% reduction** in WAL byte churn; eliminates hourly inline write-lock stalls. |
| **PR 2**<br>`cost/2-fleet-infra-zero-api` | **Zero-Cost Geolocation, Release Sync & Proxy/Container Tuning**: Cloudflare Managed Transform headers (`CF-IPCountry`, `CF-Region`, `CF-Region-Code`, `CF-IPCity`) via `FLEET_GEOLOCATION_PROVIDER=cloudflare` + `FLEET_TRUST_PROXY_HEADERS=1` (explicit trust flag; requires firewalling origin to Cloudflare IPs only) with UTF-8 decoding (`geolocation.py`, `device.py`); skip already-verified `metadata_complete=1` manifests in GitHub release sync (`releases.py`, with validated `force=True` for upstream re-verification exposed on `/admin/api/releases/sync`, `FleetClient`, and MCP); `nginx.conf.example` `gzip`, upstream `keepalive 32`, HTTP/1.1, `/static/` `Cache-Control: public, no-cache`, and documented Cloudflare `real_ip` setup; Gunicorn `--keep-alive=75` (above nginx's 60 s upstream timeout) and Docker `HEALTHCHECK` interval `15s → 60s` with `--start-interval=2s`. | • Geolocation cost: **$0/mo at 50k+ devices** (eliminates `ipwho.is` 2.3k-device cliff)<br>• GitHub release sync: **~50× faster**, prevents 30 s Gunicorn timeouts<br>• Healthcheck CPU overhead: **-75%** (5,760 → 1,440 Python starts/day) |
| **PR 3**<br>`cost/3-fleet-scale-coalescing` | **Heartbeat Write-Coalescing, Admin/MCP Pagination & Overview Caching**: Thread-safe, rollback-safe `HeartbeatBuffer` batching unchanged check-ins into 1 `executemany` commit every `5s` or `500` rows with strict read-your-writes flush barriers (`device.py`); `/admin/api/rollouts?include_targets=0` + lazy target fetch in `releases.html` & `mcp_server.py`; case-insensitive indexed `/admin/api/devices?installation_id=&q=&limit=&offset=`; 30 s TTL-cached `/admin/api/overview` with mutation invalidation. | • SQLite commits/sec: **50×–200× fewer** (167 → **~0.2 commits/sec** at 50k devices)<br>• `/admin/api/rollouts` at 10k devices: **30 MB → 15 KB (2,000× smaller)**<br>• Fixes MCP 4 MB client cliff at ~3,000–3,900 devices |
| **PR 4**<br>`cost/4-adaptive-checkin-protocol` | **Adaptive Cadence & Firmware Network Efficiency**: Server returns `FLEET_DEVICE_IDLE_CHECKIN_SECONDS` (e.g., `1800–3600s`, capped at `43200s`) when idle and `300s` whenever a rollout offer or queued command is active; firmware `scnet::management_interval` clamp widened `300–600s → 300–43200s` (12 h cap keeps commands well inside 24 h default expiry); proportional (`±10%`), boot (`+0–60s`), retry (`±20%`), and scoped 24 h backoff for `device_blocked`/`device_retired` HTTP `403`; deferred-update POST dedup (`FleetDeferredState`, 6 h repeat cap); FNV-1a deterministic maintenance-window stagger (capped at 50 m, skipped for all-day windows); per-visit `FleetHttpSession` HTTP/1.1 keep-alive reuse (socket-error retry only, TLS freed before `config_patch` and before `ota_request_managed_install`); pre-manifest local OTA safety check; Wi-Fi-generation & epoch-guarded `net_check` NTP/Dexcom probe skip. | • **-83% to -92% Fleet requests & egress on idle days** (288 → 24–48/dev/day)<br>• **-49% rollout-day requests** (564 → ~288/dev/day: targets with active/deferred offers stay on 300 s cadence while duplicate deferred POSTs are suppressed)<br>• **~10× smaller** 03:00 AM rollout burst<br>• **-50%** multi-call TLS handshakes<br>• **-95% NTP packets** (124 → ~4–24/day) + fixes 96 wasted Dexcom TLS/day when glucose disabled |
| **PR 5**<br>`cost/5-ci-and-web-optimization` | **CI/CD & Web Asset Hygiene**: Pure `git diff` path-filtering `changes` gate job (including `onboarding/*` for localization mirror), `concurrency` cancel-in-progress, `timeout-minutes`; dropped `feature/**` push trigger (eliminating 2× PR runs); PlatformIO, npm, pip, Playwright, and Docker Buildx GHA caches; removed 6 duplicate unittest steps (keeping `esp32dev_ble_coexist_test` compile check); removed unused `platformio` from `release.yml`; removed external Google Fonts from `docs/privacy/index.html` and deleted dead `docs/js/particles.js`. | • **-60–80% total CI runner minutes**<br>• **~90% reduction** in `macos-latest` (10× multiplier) runner consumption<br>• Eliminates third-party Google Fonts privacy leak on `/privacy/` |
| **PR 6**<br>`cost/6-architecture-cost-blueprint` | **Architecture Blueprint & Zero-Egress Ops Templates**: This engineering blueprint (`docs/ARCHITECTURE_COST_OPTIMIZATION.md`), Cloudflare Pages caching/security header template (`docs/_headers.cloudflare.example`), and WAL-safe SQLite-to-R2 backup script (`fleet/backup-r2.sh.example`). | Enables $0 unlimited-bandwidth static hosting, $0-egress OTA distribution, and automated off-host DR backups |

### Post-Optimization Scaling Model (After PR 1–PR 6, with Recommended Production Overrides)

> **Required Production Environment Overrides**: Shipped defaults preserve 100% backward-compatible behavior (`FLEET_DEVICE_IDLE_CHECKIN_SECONDS=0` → 300 s, `FLEET_MAX_RECORDS=10000`). To achieve the modeled figures below (and enroll >10,000 devices), configure:
> - `FLEET_DEVICE_CHECKIN_SECONDS=300` (active rollout / command cadence)
> - `FLEET_DEVICE_IDLE_CHECKIN_SECONDS=1800` *(or `3600`; set `600` immediately for a 50% cut on pre-PR 4 firmware)*
> - `FLEET_MAX_RECORDS=60000` *(set above target fleet size + headroom)*
> - `FLEET_IP_GEOLOCATION_ENABLED=1`, `FLEET_GEOLOCATION_PROVIDER=cloudflare`, and `FLEET_TRUST_PROXY_HEADERS=1` *(when origin is restricted to Cloudflare; `FLEET_IP_GEOLOCATION_ENABLED` defaults to `0`)*
> - `FLEET_HEARTBEAT_COALESCE_SECONDS=5` *(production default)* and `FLEET_OVERVIEW_CACHE_SECONDS=30` *(production default)*

| Metric (Optimized Stack) | 100 Devices | 1,000 Devices | 10,000 Devices | 50,000 Devices | Reduction vs. Baseline |
| --- | ---: | ---: | ---: | ---: | --- |
| Sustained Fleet RPS (Idle @1800s) | 0.06 | 0.56 | **5.56** | **27.8** | **-83%** *(or -92% @3600s)* |
| Rollout-Day Fleet Req / Dev / Day *(active/deferred offer stays @300s)* | ~288 | ~288 | **~288** | **~288** | **-49%** *(from 564; deferred POST storm eliminated)* |
| SQLite Write Commits / Sec *(steady-state volatile heartbeats, 5s coalesce)* | ≤0.2 | ≤0.2 | **≤0.2** | **≤0.2** | **-99.9%** *(state/metric changes still commit immediately)* |
| Fleet Monthly Egress (incl. TLS @1800s idle) | 0.59 GB | 5.9 GB | **59 GB** | **295 GB** | **-83%** *(1.5% of 20 TB VPS cap)* |
| Geolocation API Spend / Month | $0 | $0 | **$0** | **$0** | **-100%** *(Cloudflare headers)* |
| Admin `/admin/api/rollouts` Payload | ~15 KB | ~15 KB | **~15 KB** | **~15 KB** | **-99.95%** *(2,000× smaller at 10k)* |
| Monthly Infrastructure Cost (excl. Apple Dev) | **$4.50–$5** | **$4.50–$5** | **$4.50–$5** | **~$12** | **-85% to -95%+ vs. cloud/unopt** |

---

## 5. Zero-Egress Migration Runbooks (Cloudflare Pages + R2 + Backups)

### Runbook A: Move `docs/` (`sugarclock.com` & `device-locales`) to Cloudflare Pages ($0 Unlimited Bandwidth)

Moving the static marketing site, web flasher, and `js/device-locales/*.json` catalogs from GitHub Pages to Cloudflare Pages eliminates GitHub Pages' 100 GB/month soft cap and replaces its fixed 10-minute `Cache-Control` TTL with long-lived edge caching.

1. **Activate the Cloudflare Pages header rules**:
   - Copy [`docs/_headers.cloudflare.example`](_headers.cloudflare.example) to `docs/_headers` (Cloudflare Pages automatically applies `_headers` at the root of the publish directory; keeping the repo template named `.example` ensures zero interference with GitHub Pages until cutover).
   - Key rules included:
     - `/fonts/*`: `Cache-Control: public, max-age=31536000, immutable` (self-hosted WOFF2).
     - `/js/device-locales/*`: `Cache-Control: public, max-age=86400, stale-while-revalidate=604800` + `Access-Control-Allow-Origin: *` (**required** so clocks serving `http://<clock-ip>/` can fetch cross-origin locale catalogs from `https://sugarclock.com/js/device-locales/<lang>.json`).
     - Global security headers (`X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options`, `Permissions-Policy` keeping Web Serial enabled for `esp-web-tools`).
2. **Create the Cloudflare Pages project**:
   - In Cloudflare Dashboard → **Workers & Pages → Create → Pages → Connect to Git** → select `cdemeke/SugarClock`.
   - **Production branch**: `main`
   - **Build command**: *(leave empty — `docs/` is pre-built static HTML)*
   - **Build output directory**: `docs`
3. **Verify the preview deployment** (`*.pages.dev`):
   - Confirm `curl -sI https://<preview>.pages.dev/fonts/source-sans-3-latin.woff2` returns `cache-control: public, max-age=31536000, immutable`.
   - Confirm `curl -sI https://<preview>.pages.dev/js/device-locales/es.json` returns both `cache-control: public, max-age=86400, stale-while-revalidate=604800` and `access-control-allow-origin: *`.
   - Smoke-test the USB Web Flasher (`#install`) and localized routes (`/es/`, `/de/`, `/ar/`).
4. **Cut over custom domain `sugarclock.com`**:
   - Add `sugarclock.com` (and `www.sugarclock.com` redirect) under **Pages → Custom domains**. Cloudflare automatically provisions Universal SSL and updates the zone's proxied `CNAME` record.
   - Once propagated and verified, disable GitHub Pages in **GitHub Repo → Settings → Pages** (keeping `docs/CNAME` or removing it after cutover).

### Runbook B: Mirror / Serve OTA Binaries & Manifests on Cloudflare R2 ($0 Egress)

**Zero-Firmware-Change Compatibility Verified:**
- `include/ota_trusted_roots.h` already embeds **5 root CAs**: `ISRG Root X1` (Let's Encrypt), `Sectigo Public Server Authentication Root E46` & `R46`, and `GTS Root R1` & `R4` (Google Trust Services, used by Cloudflare Universal SSL).
- Neither `src/ota_manifest.cpp` nor `fleet/sugarfleet/validation.py` (`immutable_https_url`) hardcodes `github.com`—both accept any immutable `https://` URL (without `/latest/`) and cryptographically enforce RSA-2048 signature verification over `canonical_payload` (`firmware_url`, `size`, `sha256`, `version`, `key_id`).
- Therefore, serving OTA manifests and `.bin` payloads from a Cloudflare R2 custom domain requires **zero firmware code changes, zero CA updates, and zero Fleet server changes**.

1. **Provision the R2 bucket & custom domain**:
   - Create an R2 bucket named `sugarclock-ota` (Free tier: **10 GB storage, 10M Class B reads/mo, $0 egress**).
   - Attach a custom domain `ota.sugarclock.com` in **R2 → Bucket Settings → Custom Domains** (Cloudflare proxies the bucket with edge caching and Universal SSL trusted by `OTA_TRUSTED_ROOTS_PEM`).
   - Add a Cloudflare **Cache Rule** for `http.host eq "ota.sugarclock.com" and starts_with(http.request.uri.path, "/releases/")`: set **Edge TTL = 1 year** and **Browser/Client Cache-Control = `public, max-age=31536000, immutable`**. Because every release path includes its immutable semver (`v0.3.8`), edge hits serve at **$0 R2 Class B operations** as well!
2. **Upload versioned binaries & sign manifests pointing to R2**:
   ```bash
   # Upload immutable firmware binary to R2
   aws s3 cp sugarclock-v0.3.8.bin \
     "s3://sugarclock-ota/releases/v0.3.8/sugarclock-v0.3.8.bin" \
     --endpoint-url "https://${R2_ACCOUNT_ID}.r2.cloudflarestorage.com" \
     --content-type "application/octet-stream" \
     --cache-control "public, max-age=31536000, immutable"

   # Sign manifest with the immutable R2 URL (RSA-2048, using existing release-2026-01 key)
   python3 scripts/ota_manifest.py generate \
     --firmware sugarclock-v0.3.8.bin \
     --version-file VERSION \
     --channel stable \
     --firmware-url "https://ota.sugarclock.com/releases/v0.3.8/sugarclock-v0.3.8.bin" \
     --private-key /secure/path/ota-release-2026-01-private.pem \
     --key-id release-2026-01 \
     --output ota-manifest-v0.3.8.json

   # Upload signed manifest to R2
   aws s3 cp ota-manifest-v0.3.8.json \
     "s3://sugarclock-ota/releases/v0.3.8/ota-manifest.json" \
     --endpoint-url "https://${R2_ACCOUNT_ID}.r2.cloudflarestorage.com" \
     --content-type "application/json" \
     --cache-control "public, max-age=31536000, immutable"
   ```
3. **Import into Fleet & validate on a canary clock**:
   - **Important restrictions**:
     - `POST /admin/api/releases/sync` discovers only GitHub Releases assets—it will not crawl R2.
     - `POST /admin/api/releases/import` is **browser-session-only** (`@session_only` + `@csrf_required`; bearer API tokens return `403 session_auth_required`) and requires **both** `manifest_url` and the parsed `manifest` JSON object in the request body (it does not fetch `manifest_url` for you).
     - Releases are immutable once imported: attempting to re-import an already-imported version with new R2 URLs returns `release_immutable_conflict`. Cut over on a **new** semver release from its very first import using your signed-in browser `session` cookie and `X-CSRF-Token` (available as `window.fleetCsrf` in browser devtools on any signed-in `/admin/*` page):
       ```bash
       curl -X POST https://fleet.sugarclock.com/admin/api/releases/import \
         -b "session=${FLEET_SESSION_COOKIE}" \
         -H "X-CSRF-Token: ${FLEET_CSRF_TOKEN}" \
         -H "Content-Type: application/json" \
         -d "$(jq -n --arg url 'https://ota.sugarclock.com/releases/v0.3.8/ota-manifest.json' \
               --slurpfile m ota-manifest-v0.3.8.json '{manifest_url: $url, manifest: $m[0]}')"
       ```
   - Keep uploading release artifacts to GitHub Releases as an archival copy (skip running `releases/sync` for versions already imported from R2), and validate an end-to-end candidate OTA rollout on a physical canary clock (verifying TLS chain handshake against `ota.sugarclock.com`, RSA-2048 signature verification, SHA-256 check, and A/B boot validation) before promoting to stable.
4. **Optional Git Bloat Elimination**:
   - Point `docs/manifest.json` web flasher `parts[].path` entries to versioned `https://ota.sugarclock.com/installer/v<ver>/*.bin` URLs (with CORS enabled on `ota.sugarclock.com`) so future 1.9 MB installer binaries no longer grow `.git/` (currently 111 MB).

### Runbook C: Automated Daily WAL-Safe SQLite Backups to Cloudflare R2

Raw `cp` on an active SQLite WAL database risks capturing an inconsistent snapshot across `.db`, `-wal`, and `-shm`. SugarClock provides [`fleet/backup-r2.sh.example`](../fleet/backup-r2.sh.example), which uses Python's standard-library `sqlite3.Connection.backup()` API (zero third-party dependencies, 100% online WAL-safe), validates `PRAGMA quick_check`, compresses with `gzip -9`, and uploads directly to Cloudflare R2.

1. **Create a private R2 backup bucket with 30-day lifecycle retention**:
   - Create private bucket `sugarclock-fleet-backups` (**do not** attach a public domain).
   - Under **R2 → Settings → Object Lifecycle Rules**, add a rule matching prefix `backups/` to **Delete objects after 30 days**. Enforcing retention server-side lets the VPS use a scoped token without needing delete permissions.
   - Create an R2 API token scoped **only** to `sugarclock-fleet-backups` (Object Read & Write).
2. **Install and configure the backup script on the Fleet VPS**:
   ```bash
   sudo install -m 0750 fleet/backup-r2.sh.example /usr/local/bin/sugarfleet-backup-r2.sh
   sudo mkdir -p /etc/sugarfleet && sudo chmod 0700 /etc/sugarfleet
   cat <<'EOF' | sudo tee /etc/sugarfleet/backup-r2.env >/dev/null
   # Either point directly at the SQLite file on the host OR set DOCKER_CONTAINER
   # (e.g. DOCKER_CONTAINER=fleet-sugarfleet-1 with DB_PATH=/data/sugarfleet.db).
   DOCKER_CONTAINER=fleet-sugarfleet-1
   DB_PATH=/data/sugarfleet.db

   UPLOAD_TOOL=aws
   R2_ACCOUNT_ID=your-cloudflare-account-id
   R2_BUCKET=sugarclock-fleet-backups
   R2_PREFIX=backups/prod
   AWS_ACCESS_KEY_ID=your-r2-access-key-id
   AWS_SECRET_ACCESS_KEY=your-r2-secret-access-key
   EOF
   sudo chmod 0600 /etc/sugarfleet/backup-r2.env
   ```
3. **Schedule daily at 04:30 UTC** (outside peak US 03:00 AM maintenance windows):
   ```cron
   30 4 * * * root set -a && . /etc/sugarfleet/backup-r2.env && set +a && /usr/local/bin/sugarfleet-backup-r2.sh >> /var/log/sugarfleet-backup.log 2>&1
   ```
4. **Verify restore quarterly** (critical DR check):
   ```bash
   aws s3 cp \
     "s3://sugarclock-fleet-backups/backups/prod/sugarfleet-YYYYMMDDTHHMMSSZ.db.gz" \
     /tmp/restore-test.db.gz \
     --endpoint-url "https://${R2_ACCOUNT_ID}.r2.cloudflarestorage.com"
   gunzip -f /tmp/restore-test.db.gz
   python3 -c '
   import sqlite3
   c = sqlite3.connect("/tmp/restore-test.db")
   print("integrity:", c.execute("PRAGMA integrity_check").fetchone()[0])
   print("devices:", c.execute("SELECT COUNT(*) FROM devices").fetchone()[0])
   '
   rm -f /tmp/restore-test.db
   ```
   *(At 10k devices, a compressed SQLite snapshot is ~10–15 MB → 30 daily snapshots consume ~0.4 GB, well inside R2's 10 GB free tier = **$0/month**.)*

---

## 6. Phase 2 Future Optimizations (Non-Urgent / Post-Launch)

These items are intentionally deferred from the initial 6-PR stack because they either require cross-component protocol negotiation, affect test/doc path references, or only matter beyond initial launch scale:

1. **Optional `fleet_delta_v1` State-Hash Check-Ins (-78% Ingress Bytes)**:
   - Advertise additive capability `"fleet_delta_v1"` in `src/fleet_manager.cpp` alongside a 32-bit FNV-1a/CRC32 `state_hash` covering static identity + `maintenance_window` + `features`.
   - Once the Fleet server echoes `state_hash` acknowledgment, subsequent check-ins omit unchanged static JSON fields (**845 B → ~185 B** request body, **-78% ingress bytes**), reducing ESP32 JSON serialization CPU and server parsing overhead while remaining 100% backward-compatible with older servers.
2. **Mobile Companion LAN Efficiency (Zero Cloud Cost, High ESP32/UX Win)**:
   - **Emit `X-Device-Id` on all ESP32 `/api/*` JSON responses** (already implemented on `/api/display/frame` at `src/web_server.cpp:370`): lets iOS (`LocalNetworkClient.swift`) and Android (`LocalNetworkClient.kt`) verify device identity from response headers instead of issuing a follow-up `GET /api/debug` after every `GET`—cutting companion LAN requests by **55–65%** (from 11 requests/20s down to 5; from 13 requests/2s during `monitorUpdate` down to 7).
   - **Adaptive `LiveDisplayPoller` backoff + Android Keep-Alive**: Back off `GET /api/display/frame` from `350 ms` to `1–2 s` on consecutive `304 Not Modified` responses (resetting to `350 ms` on `200` or user navigation), and allow HTTP/1.1 keep-alive on Android `LiveDisplayPoller` (`LocalNetworkClient.kt:54` currently forces `Connection: close`, opening ~3 TCP sockets/sec against ESP32 lwIP).
   - **mDNS Discovery (`_sugarclock._tcp`)**: Add ESP32 mDNS advertisement paired with iOS `NWBrowser` / Android `NsdManager` to replace brute-force 1,022-IP subnet scans with a single multicast query.
3. **Shrink Published `docs/` Footprint by 63% (27 MB → ~10 MB)**:
   - Move `docs/pr/` (8.0 MB) and `docs/screenshots/` (9.1 MB) out of the published `docs/` tree (e.g., to `assets/` or `artifacts/`) once references in `ios/launch-kit/verify.py`, `ios/README.md:49`, and `tests/browser/i18n.cjs:10,27` are updated, and keep future PR capture PNGs out of Git.
4. **Web Flasher & PostHog Scale Hardening**:
   - **Pin/self-host `esp-web-tools`** (`docs/index.html:695` + localized landings) to eliminate the unpinned third-party `unpkg.com/esp-web-tools@10` runtime dependency.
   - **Sample or drop `section_viewed` in `docs/js/analytics.js:206-221`** (~50–70% of PostHog event volume) if monthly marketing traffic approaches ~170k–200k visits/mo, extending PostHog's $0 1M events/mo free tier past **500k+ visits/mo**.
5. **External CGM Hygiene (FreeStyle Libre Timestamp Alignment)**:
   - Add timestamp-aligned polling to `src/libre_client.cpp` / `src/http_client.cpp:548-550` (mirroring `DexcomSchedule` in `include/network_schedule.h`) to drop LibreLinkUp polling from 1,440 GETs/day (fixed 60 s) to ~288–480 GETs/day, reducing Abbott HTTP `429` throttling and ESP32 BLE radio interruptions without hurting alert latency.
