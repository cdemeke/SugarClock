# Reliability bench for stock v0.3.10

## What we are testing

One reported failure paired a local NO DATA display with missing Fleet
check-ins while other clocks remained online. A separate incident involved
a setup prompt. Earlier stale-screen work on older firmware needed a restore
retry and a restart to clear a diagnostic. None proves a particular cause.
Watch for coincident loss, stalled provider progress despite HTTP 200, resets,
or falling contiguous heap. Fleet counts alone cannot prove a failure mode.
A provider-only 503 exercise cannot reproduce a radio or BLE fault by itself.

Use the deployed sources. In this investigation both v0.3.10 tags resolved to
`ca6fb0c`. Main at `141c4ab` differs in BLE and Wi-Fi lifecycle code. The
development-only 0.3.11 experiment started from 0.2.15. It is outside this test.

- [HTTP worker](https://github.com/cdemeke/SugarClock/blob/v0.3.10/src/http_client.cpp)
  and [freshness](https://github.com/cdemeke/SugarClock/blob/v0.3.10/include/glucose_freshness.h)
  use source 0, WiFiClientSecure with certificate verification already disabled
  for this provider, GET and a 10 s HTTP timeout. Even though config accepts
  http URLs, use HTTPS. The client honors explicit ports. The independent
  [reachability probe](https://github.com/cdemeke/SugarClock/blob/v0.3.10/src/net_check.cpp)
  always tries 443, so `hil scenario run` defaults to 443 and fails before
  changing settings if it is occupied. When another local service owns port 443
  (such as Tailscale Serve), pass `--port <port>` (for example `8443`); any
  HTTP 200 or 503 response from the configured port still satisfies the
  firmware's reachability check. No trust store or firmware changes.
- Send a JSON object like `{"glucose":111,"timestamp":1767225600,"trend":"Flat"}`.
  A positive glucose value is required. Trend defaults to Unknown. The sensor
  timestamp is Unix **seconds**. Missing or zero dates fall back to receipt
  time. Repeated nonzero dates preserve age even before NTP sync. With NTP,
  existing sensor age counts too. The simulation adds `force_mode: 1` to select
  glucose without persisting display preferences. The generic client sends a
  bearer header if auth_token exists. The runner refuses that configuration.
- Generic polling uses max(15 s, configured interval) between starts. Workers
  serialize and compete for radio access. Dexcom uses a separate sensor schedule
  with 60/120/300 s failure retries. Fleet normally requests 300–600 s intervals
  with grouping and retries at 60/300/3600 s. A single delayed check-in can be
  normal. See [scheduling](../include/network_schedule.h) and
  [Fleet policy](../src/fleet_policy.cpp).
- [Display logic](../src/glucose_engine.cpp) colors readings stale after
  max(420 s, 360 s + poll interval), at the configured timeout (default 20 min)
  or at five consecutive failures. The STALE state uses the latter two
  conditions for glucose or ambient user mode. After the five-second boot
  guard, ten failures or never having received data can select NO_DATA.
  Loading appears before the second initial failure. Setup, Wi-Fi loss,
  notifications and NET_LIMITED can take precedence. A failed DNS or data probe
  cannot hide usable fresh readings. An HTTP error may still prove reachability.
- [Release Wi-Fi recovery](https://github.com/cdemeke/SugarClock/blob/v0.3.10/include/wifi_recovery_policy.h)
  can reset the stack every third failed reconnect and reboot after 15, 30
  or 60 minutes, subject to activity guards. Connected with an IP bypasses
  that path. The main-loop watchdog does not prove worker progress.
  Heap fragmentation, association stalls and BLE contention remain hypotheses.

## Parked Mac

Keep one owner-only, unsynced home on encrypted storage. Use the same home
for every worktree and command. Do not run a second copy from a different home.
Keep the original backup. For an already enrolled bench, copy rather than move
its devices.json, backups and frames into a **new empty** state directory.
Check for unresolved restoration markers first. Never overlay an existing
registry or snapshot. Use the [pairing instructions](README.md) for a new bench.

```sh
umask 077
base="$HOME/Library/Application Support/SugarClock/HIL"
export HIL_HOME="$base/state"
mkdir -p -m 700 "$HIL_HOME"
# Once, with OLD set to the original private directory and HIL_HOME empty
# cp -Rp "$OLD/devices.json" "$OLD/backups" "$OLD/frames" "$HIL_HOME/"
# diff -qr "$OLD/backups" "$HIL_HOME/backups"
python3 -m venv "$base/venv"  # Python 3.11+
"$base/venv/bin/python" -m pip install -r hil/requirements.txt
export PATH="$base/venv/bin:$PATH"
python -m unittest discover -s hil/tests -b
python -m hil inventory
python -m hil doctor --device clock-a
python -m hil recover --device clock-a
python -m hil monitor --device clock-a --duration 24h --interval 30s --supervise
python -m hil monitor status
python -m hil report --run "$RUN_ID"
# To finish early
python -m hil monitor stop
```

Run from the checkout root. The original `hil/bin/hil` wrapper also works with
a worktree venv. HIL_HOME defaults to the checkout's private .hil-local.
The durable venv must outlive the job. Keep the Mac logged in and powered.
The detached supervisor snapshots Python sources under jobs, uses caffeinate
to inhibit idle sleep and retries a crashed worker after 30 s. No system
service or auto-login. A logout, reboot, loss of Keychain access or supervisor
death can interrupt observation. Check the run ID and heartbeat, including
after submission. To resume manually after verifying the same pairing use
`python -m hil monitor --device clock-a --resume "$RUN_ID"`. Reuses the absolute
deadline. No new backup or serial session is opened by the monitor.
Without --supervise the monitor runs in the foreground. SIGINT, SIGTERM
and stop finish the current sample. Each run is bounded to 48 hours,
17,280 samples and 120 private PNGs. Archive old runs separately. No automatic
deletion of evidence, journals or backups.

The preflight checks the CH340 socket and session, verified Fleet identity,
LAN MAC, installation, hardware, idle OTA, version agreement and a matching
hashed full image with independent NVS. It cannot hash the currently running
app through these GETs. The observer checks LAN identity on each sample,
records latency for GET status, reads debug, OTA and cached Wi-Fi status,
and refreshes the Fleet record separately every two minutes. Failure to query
Fleet is distinct from an old check-in. Age between queries is an estimate.
No subnet scans, refresh requests, provisioning or Fleet mutations.

JSON null and HTML Unavailable indicate missing measurements. A timed-out
LAN request does not establish the radio state. After a request fails,
the monitor retries cached addresses for the enrolled MAC and the
registered IP, checking LAN identity before resuming observations. Failure counts can include
invalid responses or worker allocation failure. HTTP 200 is the last status,
not proof of a new reading. Uptime discontinuities and sampled framebuffer
epochs indicate possible resets, without assigning a cause. A clock adjustment
or millis rollover may look like a reset. Epoch is sampled with frames only.
Automatic screen cycling is recorded without requesting every frame. Frames
show logical pixels, not actual LEDs. Treat them as sensitive. Never publish
a live report. Run directories contain run.json, samples.jsonl, report.json,
report.html and relative PNGs. Reports refresh every 30 samples, at completion
and on demand. Inspect gaps, missing data and open incidents before interpreting
a pass. Durations are between observations, with polling and network uncertainty.

## Synthetic scenarios

```sh
python -m hil serve --scenario frozen --port 8443
# Separate terminal, synthetic loopback only
curl -ksS https://127.0.0.1:8443/glucose
# Recreate the example without reading any local registry or evidence
python -m hil.tests.example > /tmp/sugarclock-example.html
```

[Definitions](scenarios.json) are request-ordered repeating steps. Select
healthy, rising-falling, frozen, stale, unauthorized, forbidden, rate-limit,
error, outage, malformed, missing, slow, timeout, drop, unavailable, recovered
or intermittent. Frozen uses the selection instant. Stale subtracts 3900 s.
Drop closes a connection, unavailable removes the listener, and timeout
delays longer than firmware's read timeout. Ctrl-C stops serving. The CLI
only listens on loopback. Only the gated exercise binds a single private
interface, restricts peers to the validated IP and uses a random URL.
On macOS, if direct binding to the private address on port 443 is denied,
the fallback scopes the socket to that interface with IP_BOUND_IF, verifies
the index and binds INADDR_ANY on that interface only. Both peer and local
addresses must match before TLS. The fallback requires the interface’s
primary IPv4 address. No privilege escalation.
The self-signed certificate is ephemeral. No upstream proxy or request logs.
Keep future provider adapters separate from the generic response builder.
The [synthetic scorecard](example.html) uses simulated time and loopback
TLS. Its timings say nothing about physical recovery.

## Active exercise requires separate approval

**Do not run on a clock anyone relies on for alerts.** A dedicated lab
clock may have Dexcom configured, but its display and alerts will be synthetic
or unavailable during testing. Review the completed baseline first. The gate
requires a 24-hour window and at least 23 h 50 min of verified LAN samples
with uptime and provider counters. Review gaps, incidents and resets yourself.
Require explicit owner approval for settings saves, exclusive access
through restoration and a confirmed local-only clock-a. Stock
[settings_apply](../src/settings_apply.cpp) saves to NVS. If no persistent
writes are allowed, remain passive. No command schedules the next phase.

```sh
# Only with separate approval for this exact installation
python -m hil scenario run --device clock-a --scenario provider-outage --approve-installation "$UUID"
# Or bind an alternate port (e.g. 8443) when another local service owns port 443
python -m hil scenario run --device clock-a --scenario provider-outage --port 8443 --approve-installation "$UUID"
# After an interrupted test, under the same exclusive access and approval
python -m hil scenario recover --device clock-a --approve-installation "$UUID"
```

The [config API](../src/web_server.cpp) redacts secrets. The runner only
supports a saved Dexcom config, mg/dL and in-range synthetic values with
**both** has_server_url and has_auth_token explicitly false. It refuses
modes that [config_patch](../src/config_patch.cpp) would normalize. It
journals the device binding, run, visible-config fingerprints and the exact
two-field inverse before POST. Only data_source and server_url change.
The inverse sets source 1 and URL to JSON null. Empty text would leave
the secret unchanged. No credentials are copied into patches or the journal.
A nonempty hidden URL or bearer token cannot safely be round-tripped.
Use an isolated, credential-free lab clock or a future volatile lab override
when these preconditions fail. No flash restore is part of this workflow.

An exception, timeout or Ctrl-C attempts verified restoration. The CLI
ignores SIGINT, SIGTERM and SIGHUP during rollback. It retries LAN
verification with backoff for up to 330 s of waits plus network time, with
at most three inverse POSTs. If DHCP moves the device, rollback retries
discovery and checks identity, OTA and the fingerprint at the new address. A lost USB session does not block this inverse.
The separate recovery command requires the same explicit approval and
device lock, a matching interrupted run and journal, verified backup,
live LAN identity, firmware, idle OTA and matching config fingerprint.
It can only reverse that pending transaction. A stale monitor pointer or
unavailable Fleet cannot block this inverse. Starting a new exercise
always requires the baseline, live Fleet verification and USB pairing.
Preserve the journal if readback fails. If another editor changed settings,
stop and reconcile with the owner. The API cannot compare-and-swap,
distinguish two different nonempty hidden URLs or prove byte equality of
unmodified secrets. Exact restoration applies to the two changed settings
under exclusive access. A reboot or forced kill can leave synthetic settings
active until recovery. Verify live data separately after restoration.

The runner checks fresh API data and the expected digit pixels, observes
five-failure stale handling and ten 503s with NO_DATA or NET_LIMITED,
then verifies a different synthetic value and frame after recovery. It
allows two polls plus 30 s for health and recovery, twelve polls plus 30 s
for the fault, and waits five seconds between samples. Fleet is checked
during preflight and excluded from the timed exercise so Keychain or cloud
latency cannot contaminate recovery timing. Times are first observations
since restoring service. The listener stays bound across the 503 and
recovery phases. Slow configuration saves are reported separately as
configuration waits. Reset detection spans those waits. Resets, gaps in
the timed exercise, missing transitions, stuck
pixels and unverified restoration fail the exercise. No forced polling,
manual restart or settings edits are part of the recovery interval.
