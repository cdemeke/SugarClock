"""Offline end-to-end tests for the 5-step SugarClock release & testing pipeline."""

import json
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from hil import BenchError, evidence, flash, release_gate, stress
from hil.framebuffer import Frame
from hil.observations import settings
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
        self.config["weather_enabled"] = True
        self.state = "WEATHER"
        self.weather_temp = temp
        self.weather_desc = description
        return {"status": "ok", "temp": temp, "description": description}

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
        if self.clock.state == "WEATHER":
            return Mock(capture=lambda: Frame('"frame-aaaaaaaa-9"', pixels(111)))
        return super().visual()


class PipelineTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for target in (
            "hil.evidence.RUNS",
            "hil.checks.LOCAL",
            "hil.stress.LOCAL",
            "hil.release_gate.LOCAL",
            "hil.release_gate.RELEASES",
        ):
            sub = self.root / ("releases" if target.endswith("RELEASES") else "runs" if target.endswith("RUNS") else "")
            sub.mkdir(exist_ok=True)
            p = patch(target, sub)
            p.start()
            self.addCleanup(p.stop)

    def test_role_registry_and_isolation_guards(self):
        reg_path = self.root / "devices.json"
        reg_path.write_text(json.dumps([vars(DEV_CLOCK), vars(STABLE_CLOCK)]))
        reg = devices(reg_path)
        self.assertEqual(resolve_device(reg, "ai-dev"), DEV_CLOCK)
        self.assertEqual(resolve_device(reg, "ai-stable"), STABLE_CLOCK)
        self.assertEqual(resolve_device(reg, "clock-a"), DEV_CLOCK)
        self.assertEqual(resolve_device(reg, "clock-b"), STABLE_CLOCK)

        # AI Dev stress refuses AI Stable; AI Stable soak refuses AI Dev.
        with self.assertRaisesRegex(BenchError, "AI Stable"):
            stress.ensure_ai_dev(STABLE_CLOCK)
        with self.assertRaisesRegex(BenchError, "AI Dev"):
            release_gate.ensure_ai_stable(DEV_CLOCK)

    @patch("hil.restoration.port_for")
    def test_ai_dev_stress_suite_full_pass_and_scorecard_handoff(self, _port):
        origin = Origin()
        self.addCleanup(origin.close)
        lab = StressLab(origin, firmware="0.3.13")
        dev_run = "20261226T180000Z-aaaa1111"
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
        result = stress.execute_stress(
            lab, fleet_row, origin, tx, dev_folder, meta, expect_version="0.3.13", timer=lab
        )
        self.assertEqual(result["state"], "passed")
        self.assertEqual(result["restoration"], "verified")
        self.assertTrue(lab.clock.alarm_stopped)
        self.assertTrue(lab.clock.identified)
        self.assertFalse(lab.clock.config["weather_enabled"])
        for key, _ in release_gate.DEV_REQUIRED_ASSERTIONS:
            if key != "no_observed_reset":
                self.assertTrue(result["assertions"].get(key), msg=f"assertion {key} failed")

        # Simulate completed 12-hour AI Stable real-life overnight soak.
        stable_run = "20261226T183000Z-bbbb2222"
        stable_folder = self.root / "runs" / stable_run
        stable_folder.mkdir(parents=True)
        start_ts = 1798300000
        interval = 30
        count = 1440  # 12 hours at 30s intervals
        evidence.atomic(
            stable_folder / "run.json",
            {
                "run": stable_run,
                "scenario": "ai-stable-soak",
                "device": STABLE_CLOCK.name,
                "role": "ai-stable",
                "identity": flash.binding(STABLE_CLOCK),
                "firmware": "0.3.13",
                "parameters": {"poll_s": 60, "stale_min": 20, "source": 1, "enabled": True},
                "interval_s": interval,
                "start": evidence.stamp(start_ts),
                "deadline": start_ts + count * interval,
                "state": "complete",
                "heartbeat": start_ts + count * interval,
                "count": count,
                "restoration": "unchanged",
            },
        )
        with (stable_folder / "samples.jsonl").open("w") as f:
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
                    "valid": True,
                    "stale": False,
                    "screen": "GLUCOSE",
                    "fleet_age_s": 60,
                    "fleet": "online",
                    "events": [],
                }
                f.write(json.dumps(row) + "\n")

        # Build the single plain-English Pass/Fail scorecard!
        card = release_gate.build_scorecard(
            version="0.3.13",
            software_checks="pass",
            dev_run_id=dev_run,
            stable_run_id=stable_run,
        )
        self.assertEqual(card["verdict"], "PASS")
        md = release_gate.render_scorecard_markdown(card)
        self.assertIn("PASS", md)
        self.assertIn("10% for 2 days", md)
        html_doc = release_gate.render_scorecard_html(card)
        self.assertIn("v0.3.13", html_doc)

    @patch("hil.restoration.port_for")
    @patch("hil.stress.auto_restore_from_backup")
    def test_ai_dev_stress_triggers_auto_restore_when_clock_breaks(self, restore_fn, _port):
        restore_fn.return_value = {
            "status": "verified",
            "backup": "/fake/backup",
            "restored_firmware": "0.3.13",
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
                timer=lab,
            )
        restore_fn.assert_called_once()
        self.assertEqual(meta["auto_restore"], "verified")
        self.assertEqual(meta["state"], "failed")
        # Scorecard must FAIL and block release when AI Dev failed!
        card = release_gate.build_scorecard(
            version="0.3.13", software_checks="pass", dev_run_id=dev_run
        )
        self.assertEqual(card["verdict"], "FAIL")

    def test_soak_start_blocks_handoff_if_ai_dev_failed(self):
        dev_run = "20261226T181000Z-dddd4444"
        dev_folder = self.root / "runs" / dev_run
        dev_folder.mkdir(parents=True)
        evidence.atomic(
            dev_folder / "run.json",
            {
                "run": dev_run,
                "scenario": "ai-dev-stress",
                "firmware": "0.3.13",
                "state": "failed",
                "assertions": {"updates_health": False},
            },
        )
        evidence.report(dev_folder)
        fake_clock = Mock()
        fake_clock.ready.return_value = {"firmware_version": "0.3.13", "valid": True}
        fake_clock.get.return_value = {"data_source": 1, "glucose_enabled": True}
        with (
            patch("hil.release_gate.verify_fleet", return_value={"connectivity": "online"}),
            patch("hil.release_gate.locate", return_value=fake_clock),
            self.assertRaisesRegex(BenchError, "Cannot hand off to AI Stable"),
        ):
            release_gate.start_soak(
                STABLE_CLOCK,
                SimpleNamespace(
                    duration=12 * 3600,
                    interval=30,
                    after_dev_run=dev_run,
                    release="v0.3.13",
                    dry_run=True,
                    allow_short=False,
                ),
            )

    def _make_verified_backup(self, device, firmware="0.3.13"):
        import struct

        data = bytearray(b"\xff" * flash.FLASH_SIZE)
        struct.pack_into(
            "<HBBII16sI", data, 0x8000, 0x50AA, 1, 2, flash.NVS, flash.NVS_SIZE, b"nvs", 0
        )
        struct.pack_into(
            "<HBBII16sI", data, 0x8020, 0x50AA, 0, 16, 0x10000, 0x1C0000, b"ota_0", 0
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

    def test_usb_flash_app_dry_run_write_and_safety_gates(self):
        backup_dir = self._make_verified_backup(DEV_CLOCK, firmware="0.3.13")
        fw_path = self.root / "firmware.bin"
        app_bytes = bytes([0xE9]) + b"\x42" * 8191
        fw_path.write_bytes(app_bytes)
        app_sha = flash.digest(app_bytes)

        # Dry run validates binary & slot offset (ota_1 -> 0x1D0000) without touching USB.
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

        # Rejects wrong SHA-256, non-ESP32 header, oversized binary, and wrong confirm MAC.
        with self.assertRaisesRegex(BenchError, "SHA-256 mismatch"):
            flash.flash_app(
                DEV_CLOCK, fw_path, slot_name="ota_1", backup_dir=backup_dir,
                current_firmware="0.3.13", expected_sha256="0" * 64,
            )
        bad_path = self.root / "bad.bin"
        bad_path.write_bytes(b"\x00" * 8192)
        with self.assertRaisesRegex(BenchError, "0xE9"):
            flash.flash_app(
                DEV_CLOCK, bad_path, slot_name="ota_1", backup_dir=backup_dir,
                current_firmware="0.3.13",
            )
        big_path = self.root / "big.bin"
        big_path.write_bytes(bytes([0xE9]) + b"\x00" * 0x1C0000)
        with self.assertRaisesRegex(BenchError, "exceeds app slot"):
            flash.flash_app(
                DEV_CLOCK, big_path, slot_name="ota_1", backup_dir=backup_dir,
                current_firmware="0.3.13",
            )
        with self.assertRaisesRegex(BenchError, "--confirm-mac"):
            flash.flash_app(
                DEV_CLOCK, fw_path, slot_name="ota_1", backup_dir=backup_dir,
                current_firmware="0.3.13", write=True, confirm_mac=STABLE_CLOCK.mac,
            )

        # Real write targets ONLY 0x1D0000 (never NVS) and verifies booted version!
        fake_clock = Mock()
        fake_clock.ready.return_value = {
            "firmware_version": "0.3.14",
            "running_partition": "ota_1",
        }
        fake_timer = SimpleNamespace(
            _t=0.0,
            monotonic=lambda: fake_timer._t,
            sleep=lambda s: setattr(fake_timer, "_t", fake_timer._t + s),
        )
        written = {}

        def fake_write_region(esp, offset, data, name="firmware.bin"):
            written["offset"] = offset
            written["size"] = len(data)

        with (
            patch("hil.flash.with_loader", side_effect=lambda d, op, *, writing: op(Mock())),
            patch("hil.flash.write_region", side_effect=fake_write_region),
            patch("hil.clock.locate", return_value=fake_clock),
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
                timer=fake_timer,
            )
        self.assertFalse(res["dry_run"])
        self.assertEqual(written, {"offset": 0x1D0000, "size": len(app_bytes)})
        self.assertEqual(res["booted_version"], "0.3.14")

        # Boot timeout with --auto-restore-on-failure automatically invokes full USB recovery!
        timeout_timer = SimpleNamespace(
            _t=0.0,
            monotonic=lambda: timeout_timer._t,
            sleep=lambda s: setattr(timeout_timer, "_t", timeout_timer._t + s),
        )
        with (
            patch("hil.flash.BACKUPS", self.root / "backups"),
            patch("hil.flash.with_loader", side_effect=lambda d, op, *, writing: op(Mock())),
            patch("hil.flash.write_region"),
            patch("hil.clock.locate", side_effect=BenchError("offline")),
            patch("hil.flash.recover") as recover_mock,
            self.assertRaisesRegex(BenchError, "full backup restored"),
        ):
            flash.flash_app(
                DEV_CLOCK,
                fw_path,
                slot_name="ota_1",
                backup_dir=backup_dir,
                current_firmware="0.3.13",
                write=True,
                confirm_mac=DEV_CLOCK.mac,
                auto_restore=True,
                wait_timeout_s=6,
                timer=timeout_timer,
            )
        recover_mock.assert_called_once_with(
            DEV_CLOCK, backup_dir, write=True, confirm_mac=DEV_CLOCK.mac
        )
