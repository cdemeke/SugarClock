"""Offline end-to-end tests for the 5-step SugarClock release & testing pipeline."""

import hashlib
import json
import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from hil import BenchError, evidence, flash, monitor, release_gate, scenario, stress
from hil.framebuffer import Frame
from hil.registry import Device, devices, resolve_device
from hil.restoration import Transaction
from hil.synthetic import Origin
from hil.tests.test_reliability import CONFIG, Lab, pixels

DEV_CLOCK = Device(
    "clock-a",
    "2-1.2",
    1234,
    "00:11:22:33:44:55",
    "192.168.0.5",
    10,
    "11111111-1111-4111-8111-111111111111",
    True,
    True,
    role="ai-dev",
)
STABLE_CLOCK = Device(
    "clock-b",
    "2-1.1",
    5678,
    "00:11:22:33:44:66",
    "192.168.0.6",
    12,
    "22222222-2222-4222-8222-222222222222",
    True,
    True,
    role="ai-stable",
)


def make_valid_esp32_app(payload_len: int = 256, *, append_sha: bool = True) -> bytes:
    """Build a minimal structurally valid ESP32 app image with esp_app_desc_t, checksum, and SHA-256."""
    assert payload_len >= 64
    header = bytearray(24)
    header[0] = 0xE9
    header[1] = 1  # 1 segment
    header[23] = 1 if append_sha else 0
    seg_data = bytearray(payload_len)
    struct.pack_into("<I", seg_data, 0, flash.ESP_APP_DESC_MAGIC)
    seg_header = struct.pack("<II", 0x3F400020, len(seg_data))
    body = bytes(header) + seg_header + bytes(seg_data)
    checksum = 0xEF
    for b in seg_data:
        checksum ^= b
    padded_end = ((len(body) + 16) // 16) * 16
    padded = bytearray(body) + bytearray(padded_end - len(body))
    padded[-1] = checksum
    if append_sha:
        return bytes(padded) + hashlib.sha256(padded).digest()
    return bytes(padded)


class StressFakeClock:
    ip = DEV_CLOCK.ip

    def __init__(self, firmware="0.3.13"):
        self.firmware = firmware
        self.config = {**CONFIG, "brightness": 40, "weather_enabled": False}
        self.state = "GLUCOSE"
        self.weather_temp = None
        self.weather_desc = None
        self.uptime_s = 100
        self.alarm_stopped = False
        self.identified = False
        self.restarted = False
        self.fail_on_alarm = False
        self.offline = False

    def identity(self, device):
        if self.offline:
            raise BenchError("offline")
        self.uptime_s += 1
        return {
            "installation_id": device.installation_id,
            "firmware_version": self.firmware,
            "hardware": "ulanzi-tc001-esp32-4mb",
            "wifi_ip": self.ip,
            "uptime_sec": self.uptime_s,
            "state": self.state,
            "valid": True,
        }

    def verified_debug(self, device, status):
        return {
            "mac": device.mac,
            "free_heap": 64000,
            "min_free_heap": 32000,
            "largest_free_block": 40000,
        }

    def ready(self, device):
        return self.identity(device)

    def get(self, path, *, provider=None, brightness=None):
        if self.offline:
            raise BenchError("offline")
        if path == "ota/status":
            return {
                "state": "idle",
                "current_version": self.firmware,
                "running_partition": "ota_1",
                "boot_partition": "ota_1",
                "pending_verification": False,
                "request_pending": False,
            }
        if path == "status":
            return {
                "state": self.state,
                "weather_temp": self.weather_temp,
                "weather_desc": self.weather_desc,
                "firmware_version": self.firmware,
                "uptime_sec": self.uptime_s,
            }
        if path == "config":
            if brightness is not None:
                self.config["brightness"] = brightness
                return {"status": "ok"}
            if provider is not None:
                self.config.update(
                    data_source=int(provider == "restore"),
                    has_server_url=provider != "restore",
                )
                return {"status": "ok"}
            return self.config.copy()
        raise AssertionError(f"Unexpected GET {path}")

    def brightness(self):
        return self.config["brightness"]

    def set_brightness(self, device, value):
        self.config["brightness"] = value

    def set_weather_enabled(self, device, enabled):
        self.config["weather_enabled"] = enabled

    def display_next(self, device):
        self.state = "TIME"
        return 200, {"status": "ok", "mode": "TIME"}

    def display_prev(self, device):
        self.state = "GLUCOSE"
        return 200, {"status": "ok", "mode": "GLUCOSE"}

    def weather_mock(self, device, *, temp=72.0, description="Clear", condition_id=800):
        # Mimics firmware: sets RAM weather_enabled=True and forces WEATHER state.
        self.config["weather_enabled"] = True
        self.state = "WEATHER"
        self.weather_temp = temp
        self.weather_desc = description
        return {"status": "ok", "temp": temp, "description": description}

    def restart(self, device):
        # Controlled restart clears RAM-only weather_enabled and forced state.
        self.restarted = True
        self.config["weather_enabled"] = False
        self.state = "GLUCOSE"
        return {"status": "restarting"}

    def alarm_test(self, device, *, kind="warning", seconds=2, style="chirp"):
        if kind not in ("urgent", "warning", "technical"):
            return 400, {"ok": False}
        if self.fail_on_alarm:
            self.offline = True
            raise BenchError("Clock crashed on alarm")
        return 200, {"ok": True, "duration_ms": seconds * 1000}

    def sound_stop(self, device):
        self.alarm_stopped = True
        return {"ok": True}

    def ble_identify(self, device):
        self.identified = True
        return {"ok": True}


class StressLab(Lab):
    def __init__(self, origin, firmware="0.3.13"):
        super().__init__(origin)
        self.device = DEV_CLOCK
        self.firmware = firmware
        self.clock = StressFakeClock(firmware=firmware)

    def visual(self):
        if self.clock.restarted:
            return Mock(capture=lambda: Frame(pixels(112), '"frame-bbbbbbbb-1"'))
        if self.clock.state == "WEATHER":
            return Mock(capture=lambda: Frame(pixels(111), '"frame-aaaaaaaa-9"'))
        return super().visual()


class PipelineTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for target in (
            "hil.evidence.RUNS",
            "hil.checks.LOCAL",
            "hil.flash.BACKUPS",
            "hil.flash.LOCAL",
            "hil.stress.LOCAL",
            "hil.monitor.LOCAL",
            "hil.release_gate.LOCAL",
            "hil.release_gate.RELEASES",
        ):
            sub = self.root / (
                "releases"
                if target.endswith("RELEASES")
                else "runs"
                if target.endswith("RUNS")
                else "backups"
                if target.endswith("BACKUPS")
                else ""
            )
            sub.mkdir(exist_ok=True)
            p = patch(target, sub)
            p.start()
            self.addCleanup(p.stop)

    def _write_stable_soak(
        self,
        run_id,
        *,
        device=STABLE_CLOCK,
        firmware="0.3.13",
        source=1,
        count=1440,
        interval=30,
        short_test=False,
        candidate_sha256=None,
        valid=True,
        scenario_name="ai-stable-soak",
        role="ai-stable",
    ):
        folder = self.root / "runs" / run_id
        folder.mkdir(parents=True, exist_ok=True)
        start_ts = 1798300000
        evidence.atomic(
            folder / "run.json",
            {
                "run": run_id,
                "scenario": scenario_name,
                "device": device.name,
                "role": role,
                "identity": flash.binding(device),
                "firmware": firmware,
                "candidate_sha256": candidate_sha256,
                "short_test": short_test,
                "parameters": {
                    "poll_s": 60,
                    "stale_min": 20,
                    "source": source,
                    "enabled": True,
                },
                "interval_s": interval,
                "start": evidence.stamp(start_ts),
                "deadline": start_ts + count * interval,
                "state": "complete",
                "heartbeat": start_ts + count * interval,
                "count": count,
                "restoration": "unchanged",
            },
        )
        with (folder / "samples.jsonl").open("w") as f:
            for i in range(count):
                row = {
                    "at": start_ts + i * interval,
                    "lan": "ok",
                    "uptime_s": 100 + i * interval,
                    "wifi": True,
                    "free_heap": 64000,
                    "min_heap": 31000,
                    "largest_block": 42000,
                    "failures": 0,
                    "valid": valid,
                    "stale": False,
                    "screen": "GLUCOSE",
                    "fleet_age_s": 60,
                    "fleet": "online",
                    "events": [],
                }
                if i % 4 == 0:
                    row["config_probe"] = "ok"
                    row["source"] = source
                    row["glucose_enabled"] = True
                f.write(json.dumps(row) + "\n")

    def test_role_registry_and_isolation_guards(self):
        reg_path = self.root / "devices.json"
        reg_path.write_text(json.dumps([vars(DEV_CLOCK), vars(STABLE_CLOCK)]))
        reg = devices(reg_path)
        self.assertEqual(resolve_device(reg, "ai-dev"), DEV_CLOCK)
        self.assertEqual(resolve_device(reg, "ai-stable"), STABLE_CLOCK)
        self.assertEqual(resolve_device(reg, "clock-a"), DEV_CLOCK)
        self.assertEqual(resolve_device(reg, "clock-b"), STABLE_CLOCK)

        with self.assertRaisesRegex(BenchError, "AI Stable"):
            stress.ensure_ai_dev(STABLE_CLOCK)
        with self.assertRaisesRegex(BenchError, "AI Dev"):
            release_gate.ensure_ai_stable(DEV_CLOCK)
        with self.assertRaisesRegex(BenchError, "AI Stable"):
            scenario.authorized(STABLE_CLOCK, STABLE_CLOCK.installation_id, "run")

    @patch("hil.restoration.port_for")
    def test_ai_dev_stress_suite_full_pass_and_scorecard_handoff(self, _port):
        origin = Origin()
        self.addCleanup(origin.close)
        lab = StressLab(origin, firmware="0.3.13")
        dev_run = "20261226T180000Z-aaaa1111"
        dev_folder = self.root / "runs" / dev_run
        dev_folder.mkdir(parents=True)
        tx = Transaction(lab, self.root / "clock-a-provider.json")
        cand_sha = "a" * 64
        meta = {
            "run": dev_run,
            "scenario": "ai-dev-stress",
            "device": DEV_CLOCK.name,
            "role": "ai-dev",
            "identity": flash.binding(DEV_CLOCK),
            "firmware": "0.3.13",
            "candidate_sha256": cand_sha,
            "start": evidence.stamp(0),
            "state": "running",
            "parameters": {**lab.cfg, "source": 0},
            "assertions": {},
            "restoration": "pending",
        }
        fleet_row = {
            "id": DEV_CLOCK.fleet_id,
            "connectivity": "online",
            "rollout_capable": True,
            "last_ota_result": "boot_validated",
        }
        fake_ble = lambda _dev: {
            "advertising_observed": True,
            "advertised_name": stress.expected_ble_name(DEV_CLOCK),
        }
        with patch("hil.stress.locate", return_value=lab.clock):
            result = stress.execute_stress(
                lab,
                fleet_row,
                origin,
                tx,
                dev_folder,
                meta,
                expect_version="0.3.13",
                ble_scanner=fake_ble,
                timer=lab,
            )
        self.assertEqual(result["state"], "passed")
        self.assertEqual(result["restoration"], "verified")
        self.assertTrue(lab.clock.alarm_stopped)
        self.assertTrue(lab.clock.identified)
        self.assertTrue(lab.clock.restarted)
        self.assertFalse(lab.clock.config["weather_enabled"])
        for key, _ in release_gate.DEV_REQUIRED_ASSERTIONS:
            if key != "no_observed_reset":
                self.assertTrue(result["assertions"].get(key), msg=f"assertion {key} failed")

        # Complete 12-hour AI Stable real-life soak on distinct clock with matching hash.
        stable_run = "20261226T183000Z-bbbb2222"
        self._write_stable_soak(stable_run, candidate_sha256=cand_sha)

        # Default software_checks is pending -> IN PROGRESS, never auto-PASS!
        pending_card = release_gate.build_scorecard(
            version="0.3.13", dev_run_id=dev_run, stable_run_id=stable_run
        )
        self.assertEqual(pending_card["verdict"], "IN PROGRESS")

        # Explicit software_checks="pass" -> PASS!
        card = release_gate.build_scorecard(
            version="0.3.13",
            software_checks="pass",
            dev_run_id=dev_run,
            stable_run_id=stable_run,
            candidate_sha256=cand_sha,
        )
        self.assertEqual(card["verdict"], "PASS")
        self.assertIn("10% for 2 days", release_gate.render_scorecard_markdown(card))

        # S1: Demo mode (source=2) MUST FAIL scorecard!
        demo_run = "20261226T183100Z-bbbb2223"
        self._write_stable_soak(demo_run, source=2, candidate_sha256=cand_sha)
        demo_card = release_gate.build_scorecard(
            version="0.3.13", software_checks="pass", dev_run_id=dev_run, stable_run_id=demo_run
        )
        self.assertEqual(demo_card["verdict"], "FAIL")

        # S3: Reusing AI Dev identity as AI Stable MUST FAIL!
        same_clock_run = "20261226T183200Z-bbbb2224"
        self._write_stable_soak(same_clock_run, device=DEV_CLOCK, candidate_sha256=cand_sha)
        same_card = release_gate.build_scorecard(
            version="0.3.13", software_checks="pass", dev_run_id=dev_run, stable_run_id=same_clock_run
        )
        self.assertEqual(same_card["verdict"], "FAIL")

        # S4: Short test run MUST NEVER earn PASS!
        short_run = "20261226T183300Z-bbbb2225"
        self._write_stable_soak(short_run, count=2, short_test=True, candidate_sha256=cand_sha)
        short_card = release_gate.build_scorecard(
            version="0.3.13", software_checks="pass", dev_run_id=dev_run, stable_run_id=short_run
        )
        self.assertEqual(short_card["verdict"], "FAIL")

        # S14: Invalid live readings MUST FAIL!
        invalid_run = "20261226T183400Z-bbbb2226"
        self._write_stable_soak(invalid_run, valid=False, candidate_sha256=cand_sha)
        invalid_card = release_gate.build_scorecard(
            version="0.3.13", software_checks="pass", dev_run_id=dev_run, stable_run_id=invalid_run
        )
        self.assertEqual(invalid_card["verdict"], "FAIL")

        # S24: Mismatched or missing candidate SHA-256 MUST FAIL!
        mismatch_run = "20261226T183500Z-bbbb2227"
        self._write_stable_soak(mismatch_run, candidate_sha256="b" * 64)
        mismatch_card = release_gate.build_scorecard(
            version="0.3.13", software_checks="pass", dev_run_id=dev_run, stable_run_id=mismatch_run
        )
        self.assertEqual(mismatch_card["verdict"], "FAIL")

        missing_hash_run = "20261226T183600Z-bbbb2228"
        self._write_stable_soak(missing_hash_run, candidate_sha256=None)
        missing_card = release_gate.build_scorecard(
            version="0.3.13", software_checks="pass", dev_run_id=dev_run, stable_run_id=missing_hash_run
        )
        self.assertEqual(missing_card["verdict"], "FAIL")

        # N2: min_heap=0 must NOT fall back to free_heap=64000!
        zero_heap_run = "20261226T183700Z-bbbb2229"
        self._write_stable_soak(zero_heap_run, candidate_sha256=cand_sha)
        zpath = self.root / "runs" / zero_heap_run / "samples.jsonl"
        zrows = [json.loads(line) for line in zpath.read_text().splitlines()]
        zrows[5]["min_heap"] = 0
        zpath.write_text("\n".join(json.dumps(r) for r in zrows) + "\n")
        zero_card = release_gate.build_scorecard(
            version="0.3.13", software_checks="pass", dev_run_id=dev_run, stable_run_id=zero_heap_run
        )
        self.assertEqual(zero_card["verdict"], "FAIL")

        # S1: Switching to demo mode mid-soak MUST FAIL scorecard!
        mid_demo_run = "20261226T183800Z-bbbb2230"
        self._write_stable_soak(mid_demo_run, candidate_sha256=cand_sha)
        mpath = self.root / "runs" / mid_demo_run / "samples.jsonl"
        mrows = [json.loads(line) for line in mpath.read_text().splitlines()]
        mrows[8]["source"] = 2
        mpath.write_text("\n".join(json.dumps(r) for r in mrows) + "\n")
        mid_demo_card = release_gate.build_scorecard(
            version="0.3.13", software_checks="pass", dev_run_id=dev_run, stable_run_id=mid_demo_run
        )
        self.assertEqual(mid_demo_card["verdict"], "FAIL")

        # M5: Wrong advertised BLE name in dev report MUST FAIL release evaluation!
        bad_ble_run = "20261226T183900Z-aaaa9999"
        bad_ble_folder = self.root / "runs" / bad_ble_run
        bad_ble_folder.mkdir(parents=True)
        dev_rep = evidence.load(dev_folder / "report.json")
        dev_rep["run"] = bad_ble_run
        dev_rep["details"]["bluetooth_check"]["advertised_name"] = "SugarClock-4455"
        evidence.atomic(bad_ble_folder / "report.json", dev_rep)
        bad_ble_eval = release_gate.evaluate_dev_run(bad_ble_run, expected_firmware="0.3.13")
        self.assertFalse(bad_ble_eval["passed"])

        # M2: Single config probe across 12h (or failed config probe) MUST FAIL soak!
        sparse_cfg_run = "20261226T184000Z-bbbb2231"
        self._write_stable_soak(sparse_cfg_run, candidate_sha256=cand_sha)
        spath = self.root / "runs" / sparse_cfg_run / "samples.jsonl"
        srows = [json.loads(line) for line in spath.read_text().splitlines()]
        for r in srows[1:]:
            r.pop("config_probe", None)
            r.pop("source", None)
            r.pop("glucose_enabled", None)
        spath.write_text("\n".join(json.dumps(r) for r in srows) + "\n")
        sparse_card = release_gate.build_scorecard(
            version="0.3.13", software_checks="pass", dev_run_id=dev_run, stable_run_id=sparse_cfg_run
        )
        self.assertEqual(sparse_card["verdict"], "FAIL")

        # Round 4 P1: Missing trailing config coverage before deadline_ts MUST FAIL even if recorded samples all probed ok!
        truncated_cfg_run = "20261226T184030Z-bbbb2232"
        self._write_stable_soak(truncated_cfg_run, candidate_sha256=cand_sha)
        tpath = self.root / "runs" / truncated_cfg_run / "samples.jsonl"
        trows = [json.loads(line) for line in tpath.read_text().splitlines()]
        # Drop the last 20 samples (600s; keeps observed_s within 600s tolerance while leaving >600s trailing config gap).
        tpath.write_text("\n".join(json.dumps(r) for r in trows[:-20]) + "\n")
        truncated_card = release_gate.build_scorecard(
            version="0.3.13", software_checks="pass", dev_run_id=dev_run, stable_run_id=truncated_cfg_run
        )
        self.assertEqual(truncated_card["verdict"], "FAIL")
        self.assertTrue(
            any("config" in r.lower() or "live" in r.lower() for r in truncated_card["stages"]["ai_stable_overnight"]["reasons"]),
            msg=truncated_card["stages"]["ai_stable_overnight"]["reasons"],
        )

        # M1: weather_mock() error must NEVER be swallowed AND must still trigger controlled restart!
        w_lab = StressLab(origin, firmware="0.3.13")
        w_lab.clock.weather_mock = Mock(side_effect=BenchError("HTTP 404"))
        w_tracker = {"weather_forced": False}
        w_folder = self.root / "runs" / "20261226T184100Z-wwww1111"
        w_folder.mkdir(parents=True)
        with (
            patch("hil.stress.locate", return_value=w_lab.clock),
            self.assertRaisesRegex(BenchError, "HTTP 404"),
        ):
            stress.check_weather(
                w_lab,
                w_folder,
                original_fingerprint=stress.fingerprint(w_lab.clock.get("config")),
                state_tracker=w_tracker,
                timer=w_lab,
            )
        self.assertTrue(w_lab.clock.restarted)
        self.assertFalse(w_tracker["weather_forced"])

        # S23: BLE advertising name must target the specific enrolled clock's eFuse ID!
        self.assertEqual(stress.expected_ble_name(DEV_CLOCK), f"SugarClock-{DEV_CLOCK.efuse_id[:6]}")
        self.assertNotEqual(stress.expected_ble_name(DEV_CLOCK), stress.expected_ble_name(STABLE_CLOCK))

        # S17: Unroled non-local-only clock-a is consistently eligible for recovery.
        named_dev = Device(
            "clock-a", "2-1.2", 1234, "00:11:22:33:44:55", "192.168.0.5",
            10, "11111111-1111-4111-8111-111111111111", True, False, role=None,
        )
        stress.ensure_ai_dev(named_dev)
        scenario.authorized(named_dev, named_dev.installation_id, "recover")

    @patch("hil.restoration.port_for")
    @patch("hil.stress.auto_restore_from_backup")
    def test_ai_dev_stress_triggers_auto_restore_when_clock_breaks(self, restore_fn, _port):
        restore_fn.return_value = {
            "status": "verified",
            "backup": "/fake/backup",
            "restored_firmware": "0.3.13",
            "reconciled_markers": [],
        }
        origin = Origin()
        self.addCleanup(origin.close)
        lab = StressLab(origin, firmware="0.3.13")
        lab.clock.fail_on_alarm = True
        dev_run = "20261226T180500Z-cccc3333"
        dev_folder = self.root / "runs" / dev_run
        dev_folder.mkdir(parents=True)
        tx = Transaction(lab, self.root / "clock-a-provider.json")
        meta = {
            "run": dev_run,
            "scenario": "ai-dev-stress",
            "device": DEV_CLOCK.name,
            "role": "ai-dev",
            "identity": flash.binding(DEV_CLOCK),
            "firmware": "0.3.13",
            "start": evidence.stamp(0),
            "state": "running",
            "parameters": {**lab.cfg, "source": 0},
            "assertions": {},
            "restoration": "pending",
        }
        fleet_row = {
            "id": DEV_CLOCK.fleet_id,
            "connectivity": "online",
            "rollout_capable": True,
            "last_ota_result": "boot_validated",
        }
        with self.assertRaisesRegex(BenchError, "crashed on alarm"):
            stress.execute_stress(
                lab,
                fleet_row,
                origin,
                tx,
                dev_folder,
                meta,
                auto_restore=True,
                confirm_mac=DEV_CLOCK.mac,
                backup_dir=Path("/fake/backup"),
                ble_scanner=lambda _d: {"advertising_observed": True},
                timer=lab,
            )
        restore_fn.assert_called_once()
        self.assertEqual(meta["auto_restore"], "verified")
        self.assertEqual(meta["state"], "failed")
        card = release_gate.build_scorecard(
            version="0.3.13", software_checks="pass", dev_run_id=dev_run
        )
        self.assertEqual(card["verdict"], "FAIL")

    def test_soak_start_requires_dev_run_and_blocks_demo_mode(self):
        fake_clock = Mock()
        fake_clock.ready.return_value = {"firmware_version": "0.3.13", "valid": True}
        fake_clock.get.return_value = {"data_source": 1, "glucose_enabled": True}
        # S2: Non-dry-run soak requires --after-dev-run.
        with self.assertRaisesRegex(BenchError, "--after-dev-run"):
            release_gate.start_soak(
                STABLE_CLOCK,
                SimpleNamespace(
                    duration=12 * 3600,
                    interval=30,
                    after_dev_run=None,
                    release="v0.3.13",
                    dry_run=False,
                    allow_short=False,
                ),
            )
        # S1: Demo mode (data_source=2) blocked even in dry-run.
        fake_clock.get.return_value = {"data_source": 2, "glucose_enabled": True}
        with (
            patch("hil.release_gate.verify_fleet", return_value={"connectivity": "online"}),
            patch("hil.release_gate.locate", return_value=fake_clock),
            self.assertRaisesRegex(BenchError, "demo"),
        ):
            release_gate.start_soak(
                STABLE_CLOCK,
                SimpleNamespace(
                    duration=12 * 3600,
                    interval=30,
                    after_dev_run=None,
                    release="v0.3.13",
                    dry_run=True,
                    allow_short=False,
                ),
            )

    def test_monitor_control_does_not_stop_wrong_clock(self):
        # S18: Stopping ai-stable must never touch clock-a's monitor via global fallback.
        dev_run = "20261226T184000Z-eeee5555"
        folder = self.root / "runs" / dev_run
        folder.mkdir(parents=True)
        evidence.atomic(
            folder / "run.json",
            {
                "run": dev_run,
                "scenario": "baseline",
                "device": "clock-a",
                "state": "running",
                "heartbeat": 0,
                "count": 1,
                "interval_s": 30,
                "deadline": 9999999999,
            },
        )
        evidence.atomic(self.root / "monitor.json", {"run": dev_run})
        with self.assertRaisesRegex(BenchError, "No monitor has run for clock-b"):
            monitor.control("stop", device_name="clock-b")
        self.assertFalse((folder / "stop").exists())

    def _make_verified_backup(self, device, firmware="0.3.13", *, corrupt_ota0_offset=None):
        data = bytearray(b"\xff" * flash.FLASH_SIZE)
        struct.pack_into(
            "<HBBII16sI", data, 0x8000, 0x50AA, 1, 2, flash.NVS, flash.NVS_SIZE, b"nvs", 0
        )
        struct.pack_into(
            "<HBBII16sI",
            data,
            0x8020,
            0x50AA,
            0,
            16,
            corrupt_ota0_offset if corrupt_ota0_offset is not None else 0x10000,
            0x1C0000,
            b"ota_0",
            0,
        )
        struct.pack_into(
            "<HBBII16sI", data, 0x8040, 0x50AA, 0, 17, 0x1D0000, 0x1C0000, b"ota_1", 0
        )
        data[0x1000] = data[0x10000] = data[0x1D0000] = 0xE9
        image = bytes(data)
        nvs = image[flash.NVS : flash.NVS + flash.NVS_SIZE]
        with (
            patch("hil.flash.BACKUPS", self.root / "backups"),
            patch("hil.flash.with_loader", return_value=(image, nvs)),
        ):
            return flash.backup(device, {"firmware_version": firmware})

    def test_usb_flash_app_validates_image_partitions_and_boot_slot(self):
        backup_dir = self._make_verified_backup(DEV_CLOCK, firmware="0.3.13")
        fw_path = self.root / "firmware.bin"
        app_bytes = make_valid_esp32_app()
        fw_path.write_bytes(app_bytes)
        app_sha = flash.digest(app_bytes)

        # S9: Rejects partition table where ota_0 overlaps NVS (0x9000).
        bad_backup = self._make_verified_backup(
            DEV_CLOCK, firmware="0.3.13", corrupt_ota0_offset=0x9000
        )
        with self.assertRaisesRegex(BenchError, "Unexpected 'ota_0' layout"):
            flash.flash_app(
                DEV_CLOCK,
                fw_path,
                slot_name="ota_0",
                backup_dir=bad_backup,
                current_firmware="0.3.13",
            )

        # S10: Rejects bootloader-like binary (0xE9 without esp_app_desc magic).
        bootloader_like = self.root / "bootloader.bin"
        bootloader_like.write_bytes(bytes([0xE9, 1]) + b"\x00" * 512)
        with self.assertRaisesRegex(BenchError, "esp_app_desc"):
            flash.flash_app(
                DEV_CLOCK,
                bootloader_like,
                slot_name="ota_1",
                backup_dir=backup_dir,
                current_firmware="0.3.13",
            )

        # Dry run passes on valid app image without opening USB.
        with patch("hil.flash.with_loader") as loader:
            dry = flash.flash_app(
                DEV_CLOCK,
                fw_path,
                slot_name="ota_1",
                backup_dir=backup_dir,
                current_firmware="0.3.13",
                expected_sha256=app_sha,
                write=False,
            )
            loader.assert_not_called()
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["offset"], 0x1D0000)

        # S20: Real write verifies live partition table AND requires booted slot == written slot!
        backup_image = (backup_dir / "flash.bin").read_bytes()
        live_table_bytes = backup_image[flash.PART_TABLE_OFFSET : flash.PART_TABLE_OFFSET + flash.PART_TABLE_SIZE]
        fake_esp = Mock()
        fake_esp.read_flash.return_value = live_table_bytes

        wrong_slot_clock = Mock()
        wrong_slot_clock.ready.return_value = {"firmware_version": "0.3.14"}
        wrong_slot_clock.get.return_value = {
            "running_partition": "ota_0",
            "boot_partition": "ota_0",
        }
        t_wrong = SimpleNamespace(_t=0.0, monotonic=lambda: t_wrong._t, sleep=lambda s: setattr(t_wrong, "_t", t_wrong._t + s))
        with (
            patch("hil.flash.with_loader", side_effect=lambda d, op, *, writing, validate=None: (validate(fake_esp) if validate else None, op(fake_esp))[1]),
            patch("hil.flash.write_region"),
            patch("hil.clock.locate", return_value=wrong_slot_clock),
            self.assertRaisesRegex(BenchError, "expected written slot ota_1"),
        ):
            flash.flash_app(
                DEV_CLOCK,
                fw_path,
                slot_name="ota_1",
                backup_dir=backup_dir,
                current_firmware="0.3.13",
                write=True,
                confirm_mac=DEV_CLOCK.mac,
                wait_timeout_s=6,
                timer=t_wrong,
            )

        # Matching booted slot succeeds cleanly and writes post-flash provenance marker (M3)!
        good_clock = Mock()
        good_clock.ready.return_value = {"firmware_version": "0.3.14"}
        good_clock.get.return_value = {
            "running_partition": "ota_1",
            "boot_partition": "ota_1",
        }
        t_good = SimpleNamespace(_t=0.0, monotonic=lambda: t_good._t, sleep=lambda s: setattr(t_good, "_t", t_good._t + s))
        written = {}
        with (
            patch("hil.flash.LOCAL", self.root),
            patch("hil.flash.with_loader", side_effect=lambda d, op, *, writing, validate=None: (validate(fake_esp) if validate else None, op(fake_esp))[1]),
            patch("hil.flash.write_region", side_effect=lambda esp, off, data, name="": written.update(offset=off, size=len(data))),
            patch("hil.clock.locate", return_value=good_clock),
        ):
            res = flash.flash_app(
                DEV_CLOCK,
                fw_path,
                slot_name="ota_1",
                backup_dir=backup_dir,
                current_firmware="0.3.13",
                write=True,
                confirm_mac=DEV_CLOCK.mac,
                expect_version="0.3.14",
                timer=t_good,
            )
            # M3: Stale pre-flash backup must now be rejected until a fresh backup is taken!
            with self.assertRaisesRegex(BenchError, "flashed after the latest backup"):
                flash.verify_current_app_backup(
                    DEV_CLOCK, backup_dir, firmware="0.3.13", active_slot="ota_1"
                )
        self.assertEqual(written, {"offset": 0x1D0000, "size": len(app_bytes)})
        self.assertEqual(res["running_partition"], "ota_1")

        # N1: Mismatched live partition table MUST hard-reset cleanly with NO partial-write warning!
        with (
            patch("hil.flash.open_port") as opening,
            patch("hil.flash.esptool.ESP32ROM") as esp32,
        ):
            rom = esp32.return_value
            rom.read_mac.return_value = bytes.fromhex(DEV_CLOCK.efuse_id)[::-1]
            stub = rom.run_stub.return_value
            stub.secure_download_mode = False
            stub.flash_id.return_value = 0x164000
            stub.read_flash.return_value = b"\x00" * flash.PART_TABLE_SIZE
            with self.assertRaisesRegex(BenchError, "Live partition table does not match") as ctx:
                flash.flash_app(
                    DEV_CLOCK,
                    fw_path,
                    slot_name="ota_1",
                    backup_dir=backup_dir,
                    current_firmware="0.3.13",
                    write=True,
                    confirm_mac=DEV_CLOCK.mac,
                )
            self.assertNotIn("partially written", str(ctx.exception))
            rom.hard_reset.assert_called_once()
            opening.return_value.close.assert_called_once()

        # Round 4 P1: Invalidation marker persists BEFORE write (including on reset error and full recover),
        # and fails closed if marker persistence raises OSError.
        marker = self.root / f"{DEV_CLOCK.name}-flashed.json"
        marker.unlink(missing_ok=True)
        with (
            patch("hil.flash.with_loader", side_effect=BenchError("Reset failed after write")),
            self.assertRaisesRegex(BenchError, "Reset failed"),
        ):
            flash.flash_app(
                DEV_CLOCK,
                fw_path,
                slot_name="ota_1",
                backup_dir=backup_dir,
                current_firmware="0.3.13",
                write=True,
                confirm_mac=DEV_CLOCK.mac,
            )
        self.assertTrue(marker.exists())
        with self.assertRaisesRegex(BenchError, "flashed after the latest backup"):
            flash.verify_current_app_backup(
                DEV_CLOCK, backup_dir, firmware="0.3.13", active_slot="ota_1"
            )

        # Full-image recover(write=True) also invalidates older backups before writing.
        marker.unlink(missing_ok=True)
        with patch("hil.flash.with_loader") as loader:
            flash.recover(DEV_CLOCK, backup_dir, write=True, confirm_mac=DEV_CLOCK.mac)
            loader.assert_called_once()
        self.assertTrue(marker.exists())

        # Marker persistence OSError MUST fail closed BEFORE calling with_loader!
        marker.unlink(missing_ok=True)
        with (
            patch("hil.flash.tempfile.NamedTemporaryFile", side_effect=OSError("disk full")),
            patch("hil.flash.with_loader") as loader,
            self.assertRaisesRegex(BenchError, "pre-write flash invalidation marker"),
        ):
            flash.flash_app(
                DEV_CLOCK,
                fw_path,
                slot_name="ota_1",
                backup_dir=backup_dir,
                current_firmware="0.3.13",
                write=True,
                confirm_mac=DEV_CLOCK.mac,
            )
        loader.assert_not_called()
