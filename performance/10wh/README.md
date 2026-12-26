# SugarClock runtime win hunt

All twelve changes were measured against 72a761a. Each PR has its own branch and tests. Two pairs overlap. Review #144 before #147 and #143 before #148.

The ranking favors shorter waits for a person using the clock, then recurring work, then rarer operations. High wins remove seconds of waiting or more than 90% of a substantial measured cost. Medium wins reduce a smaller part of the workload. Medium risk means hardware timing, output recovery or concurrent discovery deserves a real-device check. Low risk means the change has a narrow scope and regression coverage.

| Rank | Pull request | Win | Risk | Measured effect | Limits and remaining work |
| --- | --- | --- | --- | --- | --- |
| 1 | [#147 · iOS Wi-Fi recovery](https://github.com/cdemeke/SugarClock/pull/147) | High | Medium | Early match after an address change · 6,429 → 235 ms, 218 ms stacked rerun | Based on #144. Missing clocks require a full sweep. Real cancellation latency depends on the network and device. |
| 2 | [#149 · Clock time synchronization](https://github.com/cdemeke/SugarClock/pull/149) | High | Medium | Dropped time sync · 5,010 → 0 ms requested foreground sleep | SNTP still needs a network reply. Physical startup and concurrent network load have yet to be validated. |
| 3 | [#146 · UDP diagnostic](https://github.com/cdemeke/SugarClock/pull/146) | High | Medium | Dropped reply · 3,000 → 0 ms foreground sleep | DNS and TLS can still block. The socket stays open while checks are gated and late packets are rejected. Physical timing is unverified. |
| 4 | [#143 · Web matrix rendering](https://github.com/cdemeke/SugarClock/pull/143) | High | Low | 600 awake ticks · 661 → 21 ms, 207 pixel comparisons matched | Node and Skia measure renderer work. Browser frame rate and battery impact remain unmeasured. |
| 5 | [#150 · Steady LED transfers](https://github.com/cdemeke/SugarClock/pull/150) | High | Medium | 1,200 → 60 transfers/min, RGB and brightness matched 300k ticks | A lost transfer can persist until the next changed frame or periodic refresh. Hardware recovery and CPU savings remain unmeasured. |
| 6 | [#142 · Candidate creation](https://github.com/cdemeke/SugarClock/pull/142) | High | Low | 1 of 10k clocks · 44.71 → 1.36 ms, 14.237 → 0.009 MiB peak | Greatest benefit for small selections in large fleets. HTTP request limits stay unchanged. |
| 7 | [#144 · iOS availability refresh](https://github.com/cdemeke/SugarClock/pull/144) | High | Low | 10k saved clocks, no hosts · 1,611 → 3.97 ms initial, 864 → 3.13 ms warm | Synthetic large library. Small lists and network-bound retries see little benefit. Physical iPhone timing remains unmeasured. |
| 8 | [#151 · ESP32 scheduler stack](https://github.com/cdemeke/SugarClock/pull/151) | Medium | Low | HTTP frame 2,048 → 48 B, weather 2,368 → 400 B | Static stack frames exclude callees. This does not measure total device RAM or a whole-loop speedup. Firmware grows 272 B. |
| 9 | [#141 · Rollout pause and resume](https://github.com/cdemeke/SugarClock/pull/141) | Medium | Low | 10k clocks at 100% · writer held 34.0 → 0.187 ms, total 56.7 → 21.2 ms | Full responses still serialize every target. A pause no longer incidentally reconstructs manually deleted records. |
| 10 | [#148 · Wi-Fi settings retries](https://github.com/cdemeke/SugarClock/pull/148) | Medium | Low | 40 → 0 extra scans per hidden minute, 12 → 1 concurrent status requests | Based on #143. Includes queued-join tracking. Older firmware lacks the queue flag. Timers and networking were simulated. |
| 11 | [#145 · iOS live frame updates](https://github.com/cdemeke/SugarClock/pull/145) | Medium | Low | 180 unchanged 304s · 360 → 0 notifications | Measured Combine events only. Request count is unchanged. CPU and battery savings are unmeasured. |
| 12 | [#152 · Fleet history pruning](https://github.com/cdemeke/SugarClock/pull/152) | Medium | Low | 600,120 targets · hourly check-in 83.3 → 13.5 ms, prune 62.1 → 0.006 ms | Only the hourly maintenance request benefits. Large stable deletions still pay for cascading cleanup. |

## What was tested together

The combined source passed 225 host tests. The Swift suite passed 219 tests and skipped three that require a live clock. The unsigned iOS Release build, ESP32 build, OTA layout checks and LittleFS round trip passed. Firmware occupied 1,757,760 of 1,835,008 bytes in one OTA slot. The repository's ARM64 filesystem tool replaced an incompatible Intel binary for local checks.

These results use synthetic accounts and controlled transport, including timeouts, stale addresses and dropped connections. The web renderer was checked against 207 full RGBA buffers. Constrained checks used Node 16 with a 32 MiB heap and JIT disabled, SQLite limited to 999 variables, and the 4 MB ESP32 build. The numbers describe specific operations on a host or compiler, with no physical phone or clock timing. Entries with zero remaining sleeps, requests or notifications report work removed. They do not imply a zero-duration operation.

## Related PRs tested with the twelve above

These four PRs are ranked separately because the timings come from their own benchmarks. The combined run checked compatibility. It did not measure a cumulative speedup.

| Rank | Pull request and tested revision | Win | Risk | Measured effect | Limits |
| --- | --- | --- | --- | --- | --- |
| 1 | [#153 · Wi-Fi reconnect](https://github.com/cdemeke/SugarClock/pull/153) · 3ba33d6c | High | Low | First retry after a stable connection dropped in simulation took 10 ms instead of 30,020 ms | The router must already be reachable for an immediate recovery. Longer outages still back off. |
| 2 | [#155 · DNS and TLS diagnostics](https://github.com/cdemeke/SugarClock/pull/155) · cc1dd57d | High | Medium | Longest simulated loop pass fell from 14,010 to 10 ms with a 14 s DNS timeout | Based on #146. The worker still waits for DNS. Its RAM use and scheduling need a hardware check. |
| 3 | [#157 · Mac installer](https://github.com/cdemeke/SugarClock/pull/157) · 2ac43a69 | High | Low | Post-write wait fell from 40 s to 0.02 s in the installer harness | One-time setup only. No physical flash or whole-install timing. |
| 4 | [#154 · Manual navigation](https://github.com/cdemeke/SugarClock/pull/154) · bf9cbdfc | Medium | Low | Median time to first lit frame fell from 733 to 83 ms in virtual time | Manual changes skip the fade. LED transfer duration was estimated. |

With #151 at 27369cc, Git merged the scheduler tests cleanly with #155. Both network schedule tests, including the C++ loop checks, passed on #151 alone and in the combined tree. All 242 combined host tests passed. The ESP32 build and layout checks passed with a size warning. Firmware used 1,759,584 of 1,835,008 bytes (95.9%), leaving 75,424 bytes in the OTA slot.

## Reproduction

From this branch on macOS, run `performance/10wh/compare-ios.sh`. It compiles the baseline and the combined #144 and #147 revisions with the same optimized Swift harness. Both commits must be present locally. Pass two Git revisions as arguments to compare another pair. The benchmark injects all HTTP replies, disables Bluetooth and uses ephemeral test settings. It checks that the recovered session received the expected settings and synthetic status. The address printed as host 224 uses a shorter 150 ms timeout for absent addresses.

| Area | How to check |
| --- | --- |
| iOS | Run `swift test --package-path ios` and `ios/check_live_display.sh` on macOS with the corresponding branches. For recovery, use the injected 253-host fixture with a wrong device at the previous address, up to 64 simultaneous probes and 1.5 s timeouts. |
| Matrix | Follow the install and baseline extraction instructions in `tests/benchmark_matrix_display.cjs` on #143. Run `node --test tests/test_wifi_polling.cjs` on #148. |
| Firmware | Run the host tests in `tests`, then `pio run` and `python scripts/check_layout.py`. Compare scheduler frames in the generated Xtensa `.su` files. Transfer and delay counts are measured with simulated time and recording drivers. |
| Fleet | Run `PYTHONPATH=. python scripts/benchmark_candidate_rollouts.py` on #142. For the other tests use 10,000 synthetic devices, keep the response serialization in the pause measurement and reset the hourly maintenance marker between check-in samples. |
