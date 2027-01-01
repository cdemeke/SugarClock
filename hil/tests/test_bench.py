import json
import struct
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import serial
from PIL import Image

from hil import HARDWARE, BenchError, checks, flash, improv, usb
from hil.clock import Clock, locate
from hil.framebuffer import Framebuffer
from hil.registry import Device, devices, verify_fleet

A = Device(
    "clock-a",
    "2-1",
    123,
    "00:11:22:33:44:55",
    "192.168.0.5",
    10,
    "11111111-1111-4111-8111-111111111111",
    True,
)
B = Device(
    "clock-b",
    "2-2.3",
    456,
    "00:11:22:33:44:66",
    "192.168.0.6",
    12,
    "22222222-2222-4222-8222-222222222222",
    True,
)
TAG = '"frame-abcdef12-7"'
HEADERS = {"ETag": TAG, "X-Device-Id": "554433221100"}


class LocalTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for target in ("hil.flash.BACKUPS", "hil.flash.LOCAL", "hil.checks.LOCAL"):
            swap = patch(target, self.root)
            swap.start()
            self.addCleanup(swap.stop)


class IdentityTest(LocalTest):
    @patch("hil.registry.load_token", side_effect=subprocess.TimeoutExpired("security", 5))
    @patch("hil.registry.FleetClient")
    def test_keychain_timeout_stops_before_fleet_request(self, client, token):
        with self.assertRaisesRegex(BenchError, "Keychain"):
            verify_fleet(A)
        client.assert_not_called()

    def test_registry(self):
        path = self.root / "devices.json"
        path.write_text(json.dumps([vars(A), vars(B)]))
        self.assertEqual(devices(path), {"clock-a": A, "clock-b": B})
        for field, value in [
            ("name", "../clock"),
            ("ip", "example.com"),
            ("dev_test_confirmed", 1),
            ("local_only", 1),
            ("usb_session", None),
            ("ip", "127.0.0.1"),
            ("installation_id", "bad"),
            ("role", "invalid-role"),
            *[
                (k, v)
                for k, v in vars(A).items()
                if k not in ("dev_test_confirmed", "local_only") and v is not None
            ],
        ]:
            path.write_text(json.dumps([vars(A), dict(vars(B), **{field: value})]))
            with self.subTest(field=field), self.assertRaises(BenchError):
                devices(path)

    @patch("hil.registry.load_token")
    @patch("hil.registry.FleetClient")
    def test_fleet_is_get_only_and_fails_closed(self, client, token):
        row = {
            "id": A.fleet_id,
            "installation_id": A.installation_id,
            "hardware": HARDWARE,
            "friendly_name": "Dev Test",
            "verification_state": "verified",
            "blocked_at": None,
            "retired_at": None,
        }
        request = client.return_value.request
        request.return_value = {"device": row}
        self.assertEqual(verify_fleet(A), row)
        request.assert_called_once_with("GET", "/admin/api/devices/10")
        for change in (
            {"id": 99},
            {"installation_id": B.installation_id},
            {"friendly_name": "Office"},
            {"friendly_name": ""},
            {"verification_state": "pending"},
            {"blocked_at": 1},
            {"retired_at": 1},
            {"hardware": "other"},
        ):
            request.return_value = {"device": {**row, **change}}
            with self.assertRaises(BenchError):
                verify_fleet(A)

    @patch("hil.registry.load_token")
    @patch("hil.registry.FleetClient")
    def test_local_only_requires_confirmed_usb_and_exact_unnamed_installation(self, client, token):
        from dataclasses import replace

        with self.assertRaises(BenchError):
            replace(A, local_only=True, usb_location=None, usb_session=None)
        with self.assertRaises(BenchError):
            replace(A, local_only=True, dev_test_confirmed=False)
        device = replace(A, local_only=True)
        row = {
            "id": A.fleet_id,
            "installation_id": A.installation_id,
            "hardware": HARDWARE,
            "friendly_name": "",
            "verification_state": "verified",
            "blocked_at": None,
            "retired_at": None,
        }
        request = client.return_value.request
        request.return_value = {"device": row}
        self.assertEqual(verify_fleet(device), row)
        for change in (
            {"friendly_name": "Office"},
            {"installation_id": B.installation_id},
            {"blocked_at": 1},
            {"id": B.fleet_id},
            {"friendly_name": None},
        ):
            request.return_value = {"device": {**row, **change}}
            with self.assertRaises(BenchError):
                verify_fleet(device)

    def test_arp_mac_and_lan_identity(self):
        status = {
            "installation_id": A.installation_id,
            "wifi_ip": A.ip,
            "firmware_version": "1",
            "hardware": HARDWARE,
        }
        clock = Clock(A.ip)
        with (
            patch.object(clock, "get", side_effect=[status, {"mac": B.mac}]),
            self.assertRaises(BenchError),
        ):
            clock.identity(A)
        with patch("hil.clock.subprocess.run") as arp:
            from hil.clock import cached_ips

            arp.return_value.stdout = "? (192.168.0.2) at 0:11:22:33:44:55 on en0"
            self.assertEqual(cached_ips(A.mac), ["192.168.0.2"])

    def test_busy_ota_blocks(self):
        clock = Clock(A.ip)
        with (
            patch.object(clock, "identity"),
            patch.object(clock, "get", return_value={"state": "busy"}),
            self.assertRaises(BenchError),
        ):
            clock.ready(A)

    @patch("hil.clock.cached_ips", return_value=[B.ip, B.ip])
    @patch.object(Clock, "identity", autospec=True, side_effect=[BenchError("stale"), {}])
    def test_locate_rejects_stale_arp_then_validates_registered_ip(self, identity, cached):
        self.assertEqual(locate(A).ip, A.ip)
        self.assertEqual([call.args[0].ip for call in identity.call_args_list], [B.ip, A.ip])

    @patch("hil.clock.cached_ips", return_value=["192.168.0.999"])
    @patch.object(Clock, "identity")
    def test_malformed_arp_candidate_is_skipped(self, identity, cached):
        from dataclasses import replace

        self.assertEqual(locate(A).ip, A.ip)
        identity.assert_called_once_with(A)
        with self.assertRaisesRegex(BenchError, "UUID"):
            replace(A, installation_id="bad")

    @patch("hil.clock.HTTPConnection")
    def test_lan_request_limits_response_size(self, connection):
        response = connection.return_value.getresponse.return_value
        response.read.return_value = bytes(65537)
        with self.assertRaisesRegex(BenchError, "Oversized"):
            Clock(A.ip).get("debug")
        response.read.assert_called_once_with(65537)
        connection.return_value.close.assert_called_once()

    @patch(
        "hil.__main__.verify_fleet", return_value={"connectivity": "online", "channel": "stable"}
    )
    @patch("hil.__main__.locate")
    @patch("hil.__main__.adapters", return_value=[])
    @patch("hil.__main__.port_for", side_effect=BenchError("missing"))
    @patch("builtins.print")
    def test_inventory_keeps_untethered_clock_unpaired(self, output, port, adapters, find, fleet):
        from hil.__main__ import inventory

        find.return_value.ip = A.ip
        find.return_value.identity.return_value = {"firmware_version": "1"}
        self.assertEqual(inventory({A.name: A}), 0)
        self.assertIn("USB unpaired", output.call_args.args[0])
        self.assertIn(A.installation_id, output.call_args.args[0])


class SerialTest(unittest.TestCase):
    @patch("hil.usb.subprocess.check_output")
    @patch("hil.usb.ClockSerial.open")
    def test_duplicate_usb_locations_never_open_serial(self, opening, output):
        import plistlib

        nodes = [
            {"idVendor": 0x1A86, "idProduct": 0x7523, "locationID": 0x02100000, "sessionID": s}
            for s in (456, A.usb_session)
        ]
        output.return_value = plistlib.dumps({"IORegistryEntryChildren": nodes})
        with self.assertRaisesRegex(BenchError, "Ambiguous CH340 location"):
            usb.open_port(A)
        opening.assert_not_called()

    @patch("hil.usb.subprocess.check_output")
    def test_invalid_ioreg_fails_closed(self, output):
        import plistlib

        for data in (b"broken", plistlib.dumps({"idVendor": 0x1A86, "idProduct": 0x7523})):
            output.return_value = data
            with self.assertRaisesRegex(BenchError, "ioreg"):
                usb.adapters()
        output.return_value = plistlib.dumps(
            {"idVendor": 0x1A86, "idProduct": 0x7523, "locationID": 1}
        )
        with self.assertRaisesRegex(BenchError, "session"):
            usb.adapters()

    @patch("hil.usb.adapters")
    def test_topology_and_session(self, adapters):
        node = {"idVendor": 0x1A86, "idProduct": 0x7523, "locationID": 0x02230000, "sessionID": 456}
        self.assertEqual(dict(usb.sessions({"IORegistryEntryChildren": [node]})), {"2-2.3": 456})
        a = SimpleNamespace(device="second", location=A.usb_location)
        b = SimpleNamespace(device="first", location=B.usb_location)
        adapters.return_value = [(b, 456), (a, 123)]
        self.assertEqual(usb.port_for(A), "second")
        for values in ([(a, 123)] * 2, [(a, 999)], []):
            adapters.return_value = values
            with self.assertRaises(BenchError):
                usb.port_for(A)

    @patch("hil.usb.port_for", return_value="/dev/fake")
    def test_lines_deasserted_before_open(self, resolve):
        with patch.object(usb.ClockSerial, "open", autospec=True) as opening:
            port = usb.open_port(A)
            opening.assert_called_once_with(port)
            self.assertFalse(port.dtr or port.rts or port.is_open)
            self.assertEqual(port.baudrate, 115200)
            port.fd = 44
            with patch("hil.usb.fcntl.ioctl") as ioctl:
                port._update_dtr_state()
                ioctl.assert_called_once_with(44, usb.termios.TIOCMBIC, struct.pack("I", 6))

    @patch("hil.checks.open_port")
    @patch("hil.checks.time")
    def test_uptime_and_epoch(self, timer, opening):
        port = opening.return_value.__enter__.return_value
        port.read.return_value = b"ready"
        for values, new_epoch, ok in [
            ([40, 43, 44], "a", True),
            ([40, 0, 1], "a", False),
            ([40, 43, 0], "a", False),
            ([1, 2, 3], "b", False),
        ]:
            timer.monotonic.side_effect = [0, 1, 4]
            clock, visual = Mock(), Mock()
            clock.identity.side_effect = [{"uptime_sec": s} for s in values]
            visual.capture.side_effect = [Mock(epoch="a"), Mock(epoch=new_epoch)]
            if ok:
                checks.observe(clock, A, visual)
            else:
                with self.assertRaises(BenchError):
                    checks.observe(clock, A, visual)
        port.write.assert_not_called()


class FrameTest(LocalTest):
    @patch("hil.framebuffer.time.sleep")
    def test_lazy_capture_etag_and_png(self, sleep):
        clock = Mock()
        rgb = bytearray(768)
        rgb[96:99] = b"\x01\x02\xff"
        clock.request.side_effect = [
            (204, HEADERS, b""),
            (200, HEADERS, bytes(rgb)),
            (304, HEADERS, b""),
        ]
        camera = Framebuffer(clock, A)
        first = camera.capture()
        self.assertIs(camera.capture(), first)
        clock.request.assert_called_with("display/frame", etag=TAG)
        path = self.root / "preview.png"
        first.render(path)
        with Image.open(path) as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.size, (768, 192))
            self.assertEqual(image.getpixel((12, 36)), (1, 2, 255))

    def test_corrupt_foreign_or_unexpected_frame(self):
        for code, headers, data in [
            (304, HEADERS, b""),
            (200, HEADERS, b""),
            (200, {}, bytes(768)),
            (200, {"X-Device-Id": A.efuse_id}, bytes(768)),
        ]:
            clock = Mock()
            clock.request.return_value = code, headers, data
            with self.assertRaises(BenchError):
                Framebuffer(clock, A).capture()


class ImprovTest(unittest.TestCase):
    def test_golden_framing_and_noisy_stream(self):
        wifi = bytes.fromhex("494d50524f5601030601040141014294")
        self.assertEqual(improv.wifi_settings("A", "B"), wifi)
        ready = bytes.fromhex("494d50524f560101010205")
        decoder = improv.Decoder()
        frames = []
        for b in b"root\r\n" + wifi[:-1] + b"\x00" + ready + wifi:
            frames.extend(decoder.feed(bytes([b])))
        self.assertEqual(frames, [(1, b"\x02"), (3, b"\x01\x04\x01A\x01B")])

    def test_wifi_limits(self):
        for name, key in [("", ""), ("é" * 17, ""), ("x", "x" * 64), ("x\0", "y")]:
            with self.assertRaises(BenchError):
                improv.wifi_settings(name, key)
        self.assertIn(b"\x20", improv.wifi_settings("é" * 16, ""))

    def test_trial(self):
        stream = Mock()
        stream.write.side_effect = len
        ready = improv.packet(1, b"\x02")
        url = b"http://192.168.0.5"
        stream.read.side_effect = [ready, ready, improv.packet(4, bytes([1, 1, len(url)]) + url)]
        self.assertEqual(improv.provision(stream, "A", "B"), url.decode())
        stream.write.assert_called_once()
        stream.read.side_effect = [ready, improv.packet(2, b"\x03")]
        with self.assertRaises(BenchError):
            improv.provision(stream, "A", "B")

    def test_timeout_and_malformed_rpc_result(self):
        stream = Mock()
        with self.assertRaisesRegex(BenchError, "timed out"):
            improv.provision(stream, "A", "B", timeout=0)
        stream.write.assert_not_called()
        stream.write.side_effect = len
        stream.read.side_effect = [improv.packet(1, b"\x02"), improv.packet(4, b"\x01\x01\x08bad")]
        with self.assertRaisesRegex(BenchError, "Invalid Improv"):
            improv.provision(stream, "A", "B")


class FlashTest(LocalTest):
    def setUp(self):
        super().setUp()
        data = bytearray(b"\xff" * flash.FLASH_SIZE)
        struct.pack_into(
            "<HBBII16sI", data, 0x8000, 0x50AA, 1, 2, flash.NVS, flash.NVS_SIZE, b"nvs", 0
        )
        struct.pack_into("<HBBII16sI", data, 0x8020, 0x50AA, 0, 16, 0x10000, 0x1C0000, b"ota_0", 0)
        data[0x1000] = data[0x10000] = 0xE9
        self.image = bytes(data)
        self.nvs = self.image[flash.NVS : flash.NVS + flash.NVS_SIZE]

    def save(self):
        with patch("hil.flash.with_loader", return_value=(self.image, self.nvs)):
            return flash.backup(A, {"firmware_version": "1"})

    def test_required_image_headers_and_firmware(self):
        for offset in (0x1000, 0x10000):
            image = bytearray(self.image)
            image[offset] = 0
            with self.assertRaisesRegex(BenchError, "header"):
                flash.check_images(image, self.nvs)
        directory = self.save()
        with self.assertRaisesRegex(BenchError, "Firmware changed"):
            flash.verify_backup(A, directory, firmware="2")
        self.assertEqual(flash.verify_backup(A, directory, firmware="1"), self.image)

    def test_unverified_snapshot_does_not_replace_latest(self):
        previous = self.save()
        with (
            patch("hil.flash.verify_backup", side_effect=BenchError("verification failed")),
            self.assertRaises(BenchError),
        ):
            self.save()
        self.assertEqual(flash.latest(A), previous)
        self.assertEqual(list(previous.parent.iterdir()), [previous])

    def test_snapshot_matches_independent_read_and_digest(self):
        loader = Mock()
        loader.flash_md5sum.return_value = flash.hashlib.md5(self.image).hexdigest()
        loader.read_flash.side_effect = [self.image, self.nvs, self.image, b"wrong"]
        self.assertEqual(flash.read_images(loader), (self.image, self.nvs))
        with self.assertRaises(BenchError):
            flash.read_images(loader)
        loader.read_flash.side_effect = [self.image, self.nvs]
        loader.flash_md5sum.return_value = "bad"
        with self.assertRaises(BenchError):
            flash.read_images(loader)

    @patch("hil.flash.open_port")
    @patch("hil.flash.esptool.ESP32ROM")
    def test_wrong_efuse_never_reaches_stub(self, esp32, opening):
        rom = esp32.return_value
        rom.read_mac.return_value = bytes.fromhex(B.efuse_id)[::-1]
        operation = Mock()
        rom.hard_reset.side_effect = serial.SerialException()
        opening.return_value.close.side_effect = OSError()
        with self.assertRaisesRegex(BenchError, "eFuse MAC mismatch"):
            flash.with_loader(A, operation)
        opening.assert_called_once_with(A)
        rom.run_stub.assert_not_called()
        operation.assert_not_called()
        rom.hard_reset.assert_called_once()

    @patch("hil.flash.open_port")
    @patch("hil.flash.esptool.ESP32ROM")
    def test_fallback_rechecks_mac(self, esp32, opening):
        rom = esp32.return_value
        rom.read_mac.return_value = bytes.fromhex(A.efuse_id)[::-1]
        stub = rom.run_stub.return_value
        stub.secure_download_mode = False
        stub.flash_id.return_value = 0x164000
        work = Mock(side_effect=[serial.SerialException(), "ok"])
        self.assertEqual(flash.with_loader(A, work), "ok")
        self.assertEqual(rom.read_mac.call_count, 2)
        self.assertEqual(rom.hard_reset.call_count, 2)
        stub.change_baud.assert_called_once_with(460800)
        self.assertEqual(stub.WRITE_FLASH_ATTEMPTS, 1)

    @patch("hil.flash.open_port")
    @patch("hil.flash.esptool.ESP32ROM")
    def test_partial_write_then_wrong_mac_reports_both_failures(self, esp32, opening):
        rom = esp32.return_value
        rom.read_mac.side_effect = [bytes.fromhex(d.efuse_id)[::-1] for d in (A, B)]
        stub = rom.run_stub.return_value
        stub.secure_download_mode = False
        stub.flash_id.return_value = 0x164000
        write = Mock(side_effect=serial.SerialException())
        with self.assertRaisesRegex(BenchError, "eFuse MAC mismatch.*partially written"):
            flash.with_loader(A, write, writing=True)
        write.assert_called_once_with(stub)
        rom.run_stub.assert_called_once()
        rom.hard_reset.assert_not_called()

    @patch("hil.flash.open_port")
    @patch("hil.flash.esptool.ESP32ROM")
    def test_incomplete_writes_warn_and_never_force_boot(self, esp32, opening):
        rom = esp32.return_value
        rom.read_mac.return_value = bytes.fromhex(A.efuse_id)[::-1]
        stub = rom.run_stub.return_value
        stub.secure_download_mode = False
        stub.flash_id.return_value = 0x164000
        for failure, calls in [(serial.SerialException(), 2), (KeyboardInterrupt(), 1)]:
            write = Mock(side_effect=failure)
            with self.assertRaisesRegex(BenchError, "partially written"):
                flash.with_loader(A, write, writing=True)
            self.assertEqual(write.call_count, calls)
            rom.hard_reset.assert_not_called()

        rom.hard_reset.side_effect = serial.SerialException()
        write = Mock()
        with self.assertRaisesRegex(BenchError, "reset or close failed"):
            flash.with_loader(A, write, writing=True)
        write.assert_called_once()
        read = Mock(return_value=self.image)
        self.assertEqual(flash.with_loader(A, read), self.image)
        read.assert_called_once()

    @patch("hil.flash.with_loader")
    def test_recovery_gates(self, loader):
        path = self.save()
        flash.recover(A, path)
        with self.assertRaises(BenchError):
            flash.recover(A, path, True, B.mac)
        with self.assertRaises(BenchError):
            flash.verify_backup(B, path)
        with self.assertRaisesRegex(BenchError, "directory for this clock"):
            flash.recover(A, self.root, True, A.mac)
        (path / "nvs.bin").write_bytes(b"bad")
        with self.assertRaises(BenchError):
            flash.recover(A, path, True, A.mac)
        loader.assert_not_called()

    def test_real_esptool_write_to_simulated_stub(self):
        import zlib

        path = self.save()
        stub = Mock(
            CHIP_NAME="ESP32",
            secure_download_mode=False,
            IS_STUB=True,
            FLASH_SECTOR_SIZE=4096,
            FLASH_WRITE_SIZE=16384,
            WRITE_FLASH_ATTEMPTS=1,
        )
        stub.get_secure_boot_enabled.return_value = False
        stub.get_encrypted_download_disabled.return_value = False
        stub.flash_id.return_value = 0x164000
        stub.flash_defl_begin.return_value = 1
        stub.flash_md5sum.return_value = flash.hashlib.md5(self.image).hexdigest()
        with patch("hil.flash.with_loader", side_effect=lambda d, op, *, writing: op(stub)):
            flash.recover(A, path, True, A.mac)
        stub.flash_defl_begin.assert_called_once_with(flash.FLASH_SIZE, unittest.mock.ANY, 0)
        sent = b"".join(c.args[0] for c in stub.flash_defl_block.call_args_list)
        self.assertEqual(zlib.decompress(sent), self.image)
        stub.erase_flash.assert_not_called()


class ConfigTest(LocalTest):
    def test_roundtrip_and_lost_response(self):
        for start, temp in [(40, 41), (255, 254)]:
            for timeout in (False, True):
                clock = Mock()
                clock.brightness.side_effect = [start, temp]
                if timeout:
                    clock.set_brightness.side_effect = [BenchError("timeout"), None]
                    with self.assertRaises(BenchError):
                        checks.roundtrip(clock, A)
                else:
                    checks.roundtrip(clock, A)
                self.assertEqual(
                    [c.args[1] for c in clock.set_brightness.call_args_list], [temp, start]
                )
                self.assertEqual(list(self.root.iterdir()), [])

    @patch("hil.checks.time.sleep")
    def test_failed_restore_leaves_original_value_and_blocks_retry(self, sleep):
        clock = Mock()
        clock.brightness.return_value = 42
        clock.identity.side_effect = BenchError("offline")
        with self.assertRaisesRegex(BenchError, "RESTORE UNVERIFIED"):
            checks.roundtrip(clock, A)
        with self.assertRaisesRegex(BenchError, "prior restoration"):
            checks.roundtrip(clock, A)
        self.assertIn("42", (self.root / "clock-a-restore.txt").read_text())


class CliSafetyTest(LocalTest):
    def run_cli(self, device, *args):
        import os

        from hil import __main__ as cli

        old = os.umask(0o077)
        try:
            with (
                patch.object(cli, "LOCAL", self.root),
                patch.object(cli, "devices", return_value={device.name: device}),
                patch.object(cli, "verify_fleet"),
                patch("sys.argv", ["hil", *args, "--device", device.name]),
            ):
                cli.main()
        finally:
            os.umask(old)

    def test_busy_lock_and_public_state_directory(self):
        import fcntl

        with (self.root / "clock-a.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaisesRegex(BenchError, "Another hil command"):
                self.run_cli(A, "recover")
        self.root.chmod(0o755)
        with self.assertRaisesRegex(BenchError, "0700"):
            self.run_cli(A, "recover")

    @patch("hil.__main__.roundtrip")
    @patch("hil.flash.open_port")
    @patch("hil.usb.adapters")
    def test_unpaired_commands_cannot_touch_hardware(self, adapters, opening, configure):
        from dataclasses import replace

        device = replace(A, usb_location=None, usb_session=None)
        for args in [
            ("backup",),
            ("recover", "--write", "--confirm-mac", A.mac),
            ("config-roundtrip",),
        ]:
            with self.assertRaisesRegex(BenchError, "No confirmed USB"):
                self.run_cli(device, *args)
        adapters.assert_not_called()
        opening.assert_not_called()
        configure.assert_not_called()

    @patch("hil.__main__.roundtrip")
    @patch("hil.__main__.locate")
    @patch("hil.__main__.port_for")
    def test_no_change_without_backup(self, connected, locate, configure):
        with self.assertRaisesRegex(BenchError, "No backup"):
            self.run_cli(A, "config-roundtrip")
        configure.assert_not_called()

    @patch("hil.checks.open_port")
    def test_partial_doctor_produces_evidence_and_fails(self, opening):
        from dataclasses import replace

        clock = Mock()
        clock.request.side_effect = [(200, HEADERS, bytes(768)), (304, HEADERS, b"")]
        with self.assertRaisesRegex(BenchError, "Serial check blocked"):
            checks.doctor(clock, replace(A, usb_location=None, usb_session=None))
        self.assertEqual(len(list(self.root.glob("frames/*.png"))), 1)
        opening.assert_not_called()

    @patch("hil.checks.port_for", return_value="/dev/fake")
    @patch("hil.checks.open_port")
    @patch("hil.checks.time")
    @patch("hil.__main__.locate")
    def test_paired_doctor_reads_and_saves_frame(self, find, timer, opening, port):
        timer.monotonic.side_effect = [0, 1, 4]
        stream = opening.return_value.__enter__.return_value
        stream.read.return_value = b"ready"
        clock = find.return_value
        clock.identity.side_effect = [{"uptime_sec": s} for s in (42, 45, 46)]
        clock.request.side_effect = [(200, HEADERS, bytes(768)), (304, HEADERS, b"")]
        self.run_cli(A, "doctor")
        clock.ready.assert_called_once_with(A)
        stream.write.assert_not_called()
        self.assertEqual(len(list(self.root.glob("frames/*.png"))), 1)
