# SugarClock HIL · single-clock bring-up

This macOS bench uses the stock TC001 firmware, a CH340 data cable and the
clock's LAN API. Run it from the checkout root with Python 3.11 or newer.
All samples below are synthetic.

```sh
mkdir -p -m 700 .hil-local
python3 -m venv .hil-local/venv
.hil-local/venv/bin/python -m pip install -r hil/requirements.txt
export PATH="$PWD/hil/bin:$PATH"
.hil-local/venv/bin/python -m unittest discover -s hil/tests -b
hil inventory
```

Use the existing Fleet client and macOS Keychain profile `prod` or set
`FLEET_API_TOKEN_FILE` to a private file as described in
[the Fleet instructions](../fleet/README.md). Only `read` is needed. Keep any
local credential files, captures, registry and snapshots under `.hil-local/`
with directory mode 0700 and file mode 0600. Backups contain plaintext secrets
and frames can show private readings. Never publish them, attach them to a PR
or force-add them to Git. Use a checkout outside cloud-synced locations,
including Desktop and Documents when iCloud sync is enabled. Removing a
worktree also removes its ignored backups. Keep a private copy of the complete
snapshot directory on encrypted, unsynced storage before worktree cleanup.

## Pairing

1. Run `hil inventory` with the data cable unplugged, then plugged in. Compare
   the new physical location and session with the cable you traced to the clock.
   Inventory never opens a port. A CH340 identifies the bridge, so seeing one
   bridge and one online dev clock does **not** establish a match.
2. Check the physical clock's IP and local installation ID against Fleet.
   On a known dev IP, the relevant GET fields are `/api/status` installation_id,
   firmware_version, hardware and wifi_ip, `/api/debug` mac and
   `/api/ota/status` state and partitions. Avoid printing raw bodies.
   The frame header X-Device-Id is ESP.getEfuseMac() in reversed byte order
   relative to the station MAC. Direct USB eFuse verification requires a reset.
3. Obtain human confirmation of the physical clock, installation and USB socket
   **before** enabling USB, rebooting or changing anything. Record only confirmed
   development installations in `.hil-local/devices.json`. Set both USB fields
   to null during LAN-only bring-up. Never guess them from a port suffix.
   After replugging, changing hubs or rebooting the Mac, reconfirm the connection
   and update the USB fields. Add a distinct entry for each further clock.

```json
[
  {
    "name": "clock-a",
    "usb_location": "2-1",
    "usb_session": 123,
    "mac": "00:11:22:33:44:55",
    "ip": "192.168.0.5",
    "fleet_id": 10,
    "installation_id": "11111111-1111-4111-8111-111111111111",
    "dev_test_confirmed": true,
    "local_only": false
  }
]
```

The registry is the local allowlist. For each new live operation the CLI also
requires a verified, unblocked, non-retired Fleet record matching the numeric
ID, installation UUID and TC001 hardware. The usual Fleet nicknames are
`Dev Test`, `AI Dev Test` or `Dev Test A` (for clock-a). A nickname alone
cannot authorize a clock. Version and channel can change during testing.
The sole exception for interrupted work is the journal-bound two-field
provider rollback in [the reliability guide](RELIABILITY.md).

For an **unnamed** installation that the owner explicitly designates for
local AI testing, record `"local_only": true` in that confirmed entry.
This requires both USB fields, a matching installation and an empty Fleet
nickname. A different or missing nickname fails the check. If the owner later
names the installation in Fleet, recheck the binding and remove the local-only
flag. Neither form of enrollment changes Fleet rollout eligibility.

The CLI checks
cached ARP entries for the enrolled MAC and the configured IP, then validates
the LAN identity. It never scans a subnet. Update the IP hint if DHCP changed
and ARP has no match.

**Fleet boundary.** Only GET /admin/api/devices/{id} is used. The bearer
read API does not expose the token's candidate UUID allowlist. Check that
separately in the signed-in Fleet Tokens dashboard before any future deployment.
A passing doctor check grants no deployment permission. There is no Fleet
write path here. Pilot and Stable always require explicit human approval.

## Bring-up sequence

```sh
hil inventory
hil backup --device clock-a
# Wait for the normal boot and Wi-Fi reconnection.
hil doctor --device clock-a
hil config-roundtrip --device clock-a
hil recover --device clock-a
```

- **Backup** deliberately resets into the ROM loader and back. Each attempt
  compares the eFuse MAC before loading the RAM stub. A mismatch stops the
  transfer. Unpair the socket and identify the attached unit before retrying.
  The CLI checks for 4 MiB flash, verifies the transfer against an on-device MD5,
  parses the partition table and compares an independent NVS read at 0x9000
  (0x5000 bytes) with the full image. It reads back the saved files and checks
  SHA-256 against `manifest.json` in `.hil-local/backups/clock-a/<UTC stamp>/`.
- **Doctor** checks four GET endpoints and idle OTA. It sets DTR and RTS
  false before opening at 115200, clears both control bits together on macOS,
  counts received bytes without logging them, and checks advancing uptime
  before, during and after opening as well as an unchanged framebuffer boot
  epoch. Zero bytes means the UART was quiet. Run shortly after normal boot
  to see Improv announcements. Missing USB pairing still allows a LAN preview
  but results in a nonzero exit.
- **Display** uses a separate `Framebuffer.capture()` adapter. A 204 starts
  demand, which expires after five seconds. A matching 304 reuses the cached
  frame. A 200 must contain 768 logical row-major RGB bytes. PNGs under
  `.hil-local/frames/` show the 32×8 drawing buffer before LED brightness
  correction. They cannot establish physical LED output.
- **Config roundtrip** requires a verified backup of the current firmware
  version. Take a fresh backup after settings changes. Only the brightness
  field is patched, by one step. GET /api/config verifies the change and the
  restored value even when automatic brightness is enabled. Avoid concurrent
  settings edits. If interrupted, check `.hil-local/clock-a-restore.txt`,
  restore that original value on the verified clock, verify the readback and
  remove the marker before retrying.
- **Recover** defaults to a local dry run on the latest snapshot. Select a
  specific snapshot directory with `--backup`. Only after explicit authorization
  to replace the entire flash, including NVS, OTA slots and LittleFS, add
  `--write --confirm-mac <enrolled-MAC>`. The Mac needs Fleet access but the
  clock may be offline. USB recovery uses a full, identity-bound backup.
  It checks the hashes before opening serial and verifies the device digest
  after writing. Keep power connected. Both loader commands try 460800 and
  fall back to 115200 on transfer errors, rechecking the socket and MAC.
  If a write is interrupted, the image may be incomplete. Keep USB connected,
  confirm the device identity and retry with the same verified source. After a
  restore, verify normal boot and rerun doctor.
- **Improv** is a library only. `improv.provision` takes an authorized stream
  with a short read timeout and in-memory credentials. The firmware announces
  READY when unconfigured or during the first two minutes after boot. Test
  this only in a separately approved clean-slate flow after verified backup.
  The unit tests use synthetic streams. No bring-up command provisions Wi-Fi.

## Milestone 1.2 · Reliability bench

Use the [reliability guide](RELIABILITY.md) for **read-only observation**,
a private home outside worktrees, the offline HTTPS server and scorecards.
The bring-up sequence above includes resetting and state-changing operations.
Do not run that sequence on a live baseline. No provider switch is scheduled
when monitoring ends. [Synthetic report](example.html) · download and open locally.

## 5-Step Release Pipeline (`ai-dev` + `ai-stable`)

See [docs/release-pipeline.md](../docs/release-pipeline.md) for the dual-clock
workflow (`hil stress`, `hil soak`, and `hil scorecard`) using enrolled
`role: "ai-dev"` (`clock-a`) and `role: "ai-stable"` (`clock-b`) entries.
