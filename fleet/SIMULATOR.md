# Disposable fleet simulator

Run only against an isolated development fleet database. The simulator creates
real installation records with private credentials in `simulator-state.json`
(mode 0600); keep that file out of source control and never share it. It prints
counts and error types, never credentials.

```sh
python -m fleet.simulator --server http://127.0.0.1:8080 --count 3 --features
```

Clocks report `fleet_rollout_v1` by default. `--features` adds a fixed demo feature
snapshot. `--legacy` omits both and uses legacy polling cadence; use a separate
`--state legacy-state.json` when comparing legacy with fleet-aware installations.
The simulator respects server intervals with firmware-like clamps and jitter,
backs off failed visits per clock, and retries registration with the existing
identity after authentication loss. `--once` performs one visit per selected clock.

### Optional local workers

Visits run one at a time by default. For an already registered disposable fleet
on this machine, try `python -m fleet.simulator --once --count 3 --workers 2`.
Use 1–16 workers. Each pass stays serial unless **all selected clocks** are
registered with distinct installation IDs and distinct credentials, and the
server is a bare HTTP or HTTPS origin on `127.0.0.1` or `[::1]` (optional port
and trailing slash). Hostnames, including `localhost`, stay serial. Workers
connect directly without proxies and treat redirects as errors. Use a direct
local service and avoid forwarded ports. Registration and re-registration
always run serially.

Workers overlap waits for replies in bounded batches. A slow visit delays the
next batch, and interrupting a pass can take time while active visits finish.
Each visit still writes a private, atomic snapshot, including partial failures.
Completion order can change, but state slots stay fixed. Use one simulator per
state file. Extra workers can increase local server load and may add overhead
when replies are fast or large snapshots dominate.

### Simulated updates

By default update offers produce a deferred outcome. **`--simulate-updates`
explicitly enables fake successful updates**, gated by a fresh matching, unexpired
server authorization. It neither downloads nor verifies firmware and never
flashes or tests a bootloader. Its `boot_validated` result is synthetic and is
unsuitable for bridge readiness or production deployment decisions. Lost result
acknowledgments are retained for retry. Legacy JSON `ota_install` commands cannot
change the simulated version.

### Capacity

Up to 1,000 identities may be selected, but public registration limits still
apply; this is an interaction simulator, not a capacity harness. For 1,000-clock
transition sizing, use `python -m fleet.load_test --devices 1000 --seconds 10 --rate 12`,
which creates a disposable mixed population without flooding public enrollment.
