"""All clocks, observations and identifiers are synthetic. TLS stays on loopback."""

import io
import json
import os
import signal
import ssl
import unittest
from contextlib import redirect_stderr
from dataclasses import replace
from http.client import HTTPConnection, HTTPSConnection, RemoteDisconnected
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from hil import (
    HARDWARE,
    BenchError,
    evidence,
    flash,
    monitor,
    scenario,
    supervise,
    synthetic,
)
from hil import __main__ as cli
from hil.clock import Clock
from hil.framebuffer import Frame
from hil.observations import Observer, Timeline, metrics, settings
from hil.registry import Device
from hil.restoration import Transaction, eligible
from hil.synthetic import Origin, definitions, response

DEVICE = Device(
    "clock-a",
    "2-1",
    123,
    "00:11:22:33:44:55",
    "192.168.0.5",
    10,
    "11111111-1111-4111-8111-111111111111",
    True,
    True,
)
CONFIG = {
    "data_source": 1,
    "configuration_saved": True,
    "glucose_enabled": True,
    "has_auth_token": False,
    "has_server_url": False,
    "has_dexcom_password": True,
    "dexcom_username": "SENSITIVE",
    "poll_interval": 15,
    "stale_timeout_min": 20,
    "use_mmol": False,
    "default_mode": 0,
    "thresh_low": 75,
    "thresh_high": 160,
    "alert_enabled": False,
}
RUN = "20260101T000000Z-12345678"


def fetch(origin, timeout=2, headers=None):
    if origin.context is None:
        client = HTTPConnection(
            origin.host,
            origin.port,
            timeout=timeout,
        )
    else:
        client = HTTPSConnection(
            origin.host,
            origin.port,
            timeout=timeout,
            context=ssl._create_unverified_context(),
        )
    try:
        client.request("GET", origin.path, headers=headers or {})
        r = client.getresponse()
        return r.status, r.read()
    finally:
        client.close()


class SyntheticTests(unittest.TestCase):
    def setUp(self):
        self.origin = Origin()
        self.addCleanup(self.origin.close)

    def test_scoped_darwin_bind_and_peer_filter(self):
        sock = Mock()
        with (
            patch("hil.synthetic.socket.if_nameindex", return_value=[(5, "en1")]),
            patch(
                "hil.synthetic.subprocess.run",
                return_value=Mock(returncode=0, stdout=DEVICE.ip),
            ),
        ):
            sock.getsockopt.return_value = 0
            with self.assertRaises(BenchError):
                synthetic.bind_interface(sock, DEVICE.ip)
            sock.bind.assert_not_called()
            sock.getsockopt.return_value = 5
            synthetic.bind_interface(sock, DEVICE.ip)
            sock.bind.assert_called_once_with(("", 443))
        listener = Mock(origin=Mock(host=DEVICE.ip, peer="192.168.0.4"))
        sock.getsockname.return_value = (DEVICE.ip, 443)
        check = synthetic.Listener.verify_request
        self.assertTrue(check(listener, sock, ("192.168.0.4", 123)))
        self.assertFalse(check(listener, sock, ("192.168.0.3", 123)))
        sock.getsockname.return_value = ("192.168.0.1", 443)
        self.assertFalse(check(listener, sock, ("192.168.0.4", 123)))

    def test_phase_changes_keep_the_same_listener(self):
        self.origin.select("healthy")
        server = self.origin.server
        for name, code in (("healthy", 200), ("outage", 503), ("recovered", 200)):
            self.origin.select(name)
            self.assertIs(server, self.origin.server)
            self.assertEqual(fetch(self.origin)[0], code)
            self.assertEqual(self.origin.requests, 1)

    def test_timing(self):
        plans = definitions()

        def data(name, t=4000):
            return json.loads(response(plans[name][0], t, 100)[1])

        self.assertEqual(data("frozen", 200), data("frozen", 400))
        self.assertEqual(data("healthy")["timestamp"], 4000)
        self.assertEqual(data("stale")["timestamp"], 100)
        self.assertNotIn("glucose", data("missing"))
        self.assertEqual(plans["slow"], [{"delay": 4}])
        self.assertGreater(plans["timeout"][0]["delay"], 10)
        with self.assertRaises(ValueError):
            data("malformed")
        with (
            patch("pathlib.Path.read_text", return_value='{"a":[{"token":"no"}]}'),
            self.assertRaises(BenchError),
        ):
            definitions()

    def test_real_tls(self):
        self.assertTrue(self.origin.url.startswith("http://"))
        tls_origin = Origin(tls=True)
        self.addCleanup(tls_origin.close)
        self.assertTrue(tls_origin.url.startswith("https://"))
        for o in (self.origin, tls_origin):
            for name, code in zip(
                ("unauthorized", "forbidden", "rate-limit", "error", "outage"),
                (401, 403, 429, 500, 503),
                strict=True,
            ):
                o.select(name)
                self.assertEqual(fetch(o)[0], code)
        o = self.origin
        o.select("rising-falling")
        self.assertEqual(
            [json.loads(fetch(o)[1])["glucose"] for _ in range(6)],
            [111, 121, 131, 121, 111, 111],
        )

    def test_intermittent_drop_and_timeout(self):
        o = self.origin
        o.select("intermittent")
        for _ in range(2):
            self.assertEqual(fetch(o)[0], 503)
            self.assertEqual(fetch(o)[0], 200)
            with self.assertRaises(RemoteDisconnected):
                fetch(o)
            self.assertEqual(fetch(o)[0], 200)
        o.select("timeout")
        with self.assertRaises(TimeoutError):
            fetch(o, 0.2)
        o.select("unavailable")
        with self.assertRaises(ConnectionRefusedError):
            fetch(o)
        o.select("recovered")
        self.assertEqual(fetch(o)[0], 200)

    def test_reject_credentials_and_wildcards(self):
        o = self.origin
        for host in ("0.0.0.0", "8.8.8.8"):
            with self.assertRaises(BenchError):
                Origin(host, DEVICE.ip)
        o.select("healthy")
        with redirect_stderr(io.StringIO()) as output:
            self.assertEqual(fetch(o, headers={"Authorization": "SENSITIVE"})[0], 403)
        self.assertNotIn("SENSITIVE", output.getvalue())
        self.assertEqual(o.requests, 0)


def sample(t, **changes):
    row = {
        "at": t,
        "boot": None,
        "lan": "ok",
        "fleet": "online",
        "uptime_s": 100 + t,
        "valid": True,
        "age_s": 1,
        "failures": 0,
        "stale": False,
        "http": 200,
        "wifi": True,
        "ota": "idle",
        "screen": "GLUCOSE",
        "free_heap": 60000 - t,
        "largest_block": 23000,
    }
    return {**row, **changes}


class PrivateTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)


class MonitoringTests(PrivateTest):
    def test_supervisor_retry_and_clean_exit(self):
        with (
            patch(
                "hil.supervise.subprocess.run",
                side_effect=[Mock(returncode=1), Mock(returncode=0)],
            ) as run,
            patch("hil.supervise.time.sleep"),
            patch("hil.supervise.Path.cwd", return_value=self.root),
        ):
            supervise.supervise(DEVICE.name, RUN, "86400", "30")
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args.args[0][-2:], ["--resume", RUN])
        self.assertEqual(evidence.load(self.root / "failure.json")["exit"], 1)

    def test_supervisor_snapshots_sources(self):
        with (
            patch.object(supervise, "LOCAL", self.root),
            patch.object(supervise, "reserve") as reserve,
            patch.object(supervise, "preflight", return_value=(Mock(), {})),
            patch.object(supervise, "new_run", return_value=RUN),
            patch.object(supervise.sys, "platform", "darwin"),
            patch.object(supervise.subprocess, "Popen") as process,
        ):
            supervise.launch(DEVICE, Mock(resume=None, duration=86400, interval=30))
        reserve.assert_called_once()
        runtime = process.call_args.kwargs["cwd"]
        self.assertTrue(process.call_args.kwargs["start_new_session"])
        self.assertTrue((runtime / "hil/monitor.py").is_file())
        self.assertTrue((runtime / "fleet/client.py").is_file())
        self.assertFalse((runtime / "devices.json").exists())

    def test_reserved_run_is_stoppable_before_worker_launch(self):
        args = Mock(interval=30, duration=86400, resume=RUN)
        with (
            patch.object(monitor, "LOCAL", self.root),
            patch.object(monitor, "RUNS", self.root),
            patch.object(evidence, "RUNS", self.root),
            patch.object(monitor, "preflight") as preflight,
        ):
            with self.assertRaisesRegex(BenchError, "unknown"):
                monitor.monitor(DEVICE, args)
            observer = Mock(firmware="0.3.10", cfg=settings(CONFIG))
            monitor.reserve(DEVICE, args, RUN, observer)
            with self.assertRaisesRegex(BenchError, "pending"):
                monitor.reserve(DEVICE, args, monitor.new_run(), observer)
            monitor.control("stop")
            self.assertEqual(
                evidence.load(self.root / RUN / "run.json")["state"], "stopped"
            )
            monitor.monitor(DEVICE, args)
            self.assertEqual(
                evidence.load(self.root / RUN / "report.json")["state"], "stopped"
            )
            preflight.assert_not_called()

    def test_changed_firmware_or_settings_end_resume(self):
        for state in ("firmware_changed", "settings_changed", "identity_mismatch"):
            root = self.root / state
            root.mkdir()
            args = Mock(interval=30, duration=86400, resume=RUN)
            observer = Mock(firmware="0.3.10", cfg=settings(CONFIG))
            with (
                self.subTest(state=state),
                patch.object(monitor, "LOCAL", root),
                patch.object(monitor, "RUNS", root),
                patch.object(evidence, "RUNS", root),
                patch.object(
                    monitor, "preflight", return_value=(observer, {})
                ) as preflight,
            ):
                monitor.reserve(DEVICE, args, RUN, observer)
                if state == "firmware_changed":
                    preflight.side_effect = monitor.FirmwareChanged("changed")
                observer.cfg = {**observer.cfg, "poll_s": 120}
                device = (
                    replace(DEVICE, fleet_id=999)
                    if state == "identity_mismatch"
                    else DEVICE
                )
                monitor.monitor(device, args)
                self.assertEqual(
                    evidence.load(root / RUN / "report.json")["state"], state
                )
                observer.sample.assert_not_called()

    def test_worker_resume_preserves_gap_and_deadline(self):
        args = Mock(interval=30, duration=86400, resume=RUN)
        observer = Mock(firmware="0.3.10", cfg=settings(CONFIG))
        folder = self.root / RUN

        def final_sample(t):
            (folder / "stop").touch()
            return sample(t, lan="unreachable", uptime_s=None)

        observer.sample.side_effect = final_sample
        with (
            patch.object(monitor, "LOCAL", self.root),
            patch.object(monitor, "RUNS", self.root),
            patch.object(evidence, "RUNS", self.root),
            patch.object(monitor, "signal"),
            patch.object(monitor, "preflight", return_value=(observer, {})),
        ):
            meta = monitor.reserve(DEVICE, args, RUN, observer)
            evidence.append(folder, sample(meta["heartbeat"] - 100, events=[]))
            monitor.monitor(DEVICE, args)
            result = evidence.load(folder / "report.json")
            self.assertEqual(result["deadline"], meta["deadline"])
            self.assertFalse(result["assertions"]["no_monitor_gap_incident"])
            self.assertFalse(result["assertions"]["no_monitor_restart_incident"])
            self.assertEqual(result["samples"], 2)

    def test_real_thresholds(self):
        for age, count, stale in [
            (420, 0, False),
            (421, 0, True),
            (1, 4, False),
            (1, 5, True),
        ]:
            self.assertIs(
                metrics(
                    {"valid": True, "data_age_sec": age},
                    {"failure_count": count},
                    {},
                    {},
                    settings(CONFIG),
                )["stale"],
                stale,
            )
        for cfg, age, stale in [
            ({"poll_interval": 120}, 480, False),
            ({"stale_timeout_min": 5}, 300, True),
        ]:
            self.assertIs(
                metrics(
                    {"valid": True, "data_age_sec": age},
                    {"failure_count": 0},
                    {},
                    {},
                    settings({**CONFIG, **cfg}),
                )["stale"],
                stale,
            )

    @patch("hil.observations.verify_fleet")
    def test_whitelist_and_unavailable(self, fleet):
        fleet.return_value = {"last_seen": 10}
        c = Clock(DEVICE.ip)
        status = {
            "installation_id": DEVICE.installation_id,
            "hardware": HARDWARE,
            "wifi_ip": DEVICE.ip,
            "firmware_version": "0.3.10",
            "glucose": 12345,
            "state": "SENSITIVE",
            "wifi_rssi": "SENSITIVE",
        }
        debug = {
            "mac": DEVICE.mac,
            "last_http_body": "SENSITIVE",
            "raw_glucose": 12345,
            "free_heap": False,
        }
        obs = Observer(DEVICE, c, "0.3.10", settings(CONFIG))
        with patch.object(
            c, "get", side_effect=[status, debug, {}, {"checks": {"host": "SENSITIVE"}}]
        ):
            row = obs.sample(2000)
        self.assertEqual(row["fleet"], "offline")
        self.assertIsNone(row["free_heap"])
        self.assertIsNone(row["screen"])
        self.assertNotIn("SENSITIVE", json.dumps(row))
        self.assertNotIn("12345", json.dumps(row))
        fleet.side_effect = BenchError("offline")
        with patch.object(c, "get", side_effect=BenchError("LAN")):
            row = obs.sample(2200)
        self.assertEqual((row["lan"], row["fleet"]), ("unreachable", "unavailable"))

    @patch("hil.observations.verify_fleet", return_value={})
    def test_identity_mismatch_no_frame(self, fleet):
        c = Clock(DEVICE.ip)
        obs = Observer(DEVICE, c, "0.3.10", settings(CONFIG))
        with patch.object(c, "get", return_value={"installation_id": "other"}) as get:
            self.assertEqual(obs.sample(0)["lan"], "identity_mismatch")
        get.assert_called_once_with("status")

    def test_rediscovery_tries_all_verified_addresses(self):
        observer = Observer(DEVICE, Clock(DEVICE.ip), "0.3.10", settings(CONFIG))
        observer.poll_fleet = False
        observer.rediscover = True
        stale = "192.168.0.2"
        wrong = "192.168.0.3"

        def request(clock, path):
            if clock.ip == stale:
                raise BenchError("dead lease")
            if clock.ip == wrong:
                return {"installation_id": "other"}
            if path == "status":
                return {
                    "installation_id": DEVICE.installation_id,
                    "hardware": HARDWARE,
                    "wifi_ip": clock.ip,
                    "firmware_version": "0.3.10",
                }
            return {"mac": DEVICE.mac} if path == "debug" else {}

        with (
            patch("hil.clock.cached_ips", return_value=[stale, stale, wrong]),
            patch.object(Clock, "get", autospec=True, side_effect=request) as get,
        ):
            self.assertEqual(observer.sample(0)["lan"], "ok")
            self.assertEqual(observer.clock.ip, DEVICE.ip)
            self.assertEqual(
                [call.args[0].ip for call in get.call_args_list[:3]],
                [stale, wrong, DEVICE.ip],
            )

    def test_independent_incidents_and_recovery(self):
        timeline = Timeline(30)
        timeline.observe(sample(0, failures=2, http=503))
        timeline.observe(sample(30, lan="unreachable", uptime_s=None, fleet="offline"))
        events = timeline.observe(sample(60, stale=True))
        self.assertIn({"event": "provider_recovered", "seconds": 60}, events)
        self.assertIn({"event": "stale_http_200"}, events)
        self.assertIn({"event": "fleet_recovered", "seconds": 30}, events)
        self.assertIn({"event": "lan_recovered", "seconds": 30}, events)
        self.assertIn(
            {"event": "stale_recovered", "seconds": 30}, timeline.observe(sample(90))
        )

    def test_gap_epoch_and_uptime(self):
        t = Timeline(30)
        t.observe(sample(0, boot="a"))
        self.assertEqual(
            t.observe(sample(100, boot="a")), [{"event": "monitor_gap", "seconds": 100}]
        )
        self.assertEqual(t.observe(sample(130, boot="b")), [{"event": "reset"}])
        self.assertEqual(
            t.observe(sample(160, boot="c", uptime_s=4)), [{"event": "reset"}]
        )

    def test_capture_bound_and_restart(self):
        visual = Mock()
        visual.capture.return_value = Frame(bytes(768), '"frame-12345678-1"')
        t = Timeline(30)
        for i, state in enumerate(("GLUCOSE", "TIME", "STALE", "GLUCOSE")):
            monitor.record(
                None,
                self.root,
                sample(30 * i, screen=state),
                t,
                i,
                visual=visual,
                restart=i == 0,
            )
        self.assertEqual(visual.capture.call_count, 3)
        monitor.record(None, self.root, sample(120, failures=1), t, 120, visual=visual)
        self.assertEqual(visual.capture.call_count, 3)
        with (self.root / "samples.jsonl").open("a") as f:
            f.write('{"at":')
        monitor.repair_tail(self.root)
        self.assertEqual(len(list(evidence.samples(self.root))), 5)
        self.assertEqual(
            next(evidence.samples(self.root))["events"][0]["event"], "monitor_restart"
        )

    def test_report(self):
        meta = {"scenario": "baseline", "run": RUN, "state": "<unsafe>"}
        evidence.atomic(self.root / "run.json", meta)
        for t in (0, 30):
            evidence.append(self.root, sample(t, events=[]))
        html = evidence.report(self.root).read_text()
        self.assertNotIn("<unsafe>", html)
        self.assertIn("&lt;unsafe&gt;", html)
        result = evidence.load(self.root / "report.json")
        self.assertEqual(result["memory_bytes"]["free_heap"]["change"], -30)
        with self.assertRaises(BenchError):
            evidence.directory("../devices")
        self.assertEqual(monitor.duration("24h"), 86400)

    @patch("hil.monitor.port_for")
    @patch("hil.monitor.verify_fleet", return_value={"firmware_version": "0.3.10"})
    @patch("hil.monitor.locate")
    @patch("hil.monitor.flash.latest", return_value="snapshot")
    @patch("hil.monitor.flash.verify_backup", side_effect=BenchError("bad backup"))
    def test_backup_failure_precedes_config(self, verify, latest, locate, fleet, port):
        c = locate.return_value
        c.ready.return_value = {"firmware_version": "0.3.10"}
        with self.assertRaisesRegex(BenchError, "bad backup"):
            monitor.preflight(DEVICE)
        verify.assert_called_once_with(DEVICE, "snapshot", firmware="0.3.10")
        c.get.assert_not_called()


class FakeClock:
    ip = DEVICE.ip

    def __init__(self):
        self.config = CONFIG.copy()
        self.offline = False
        self.lost = False
        self.writes = []

    def ready(self, device):
        if self.offline:
            raise BenchError("offline")
        return {"firmware_version": "0.3.10"}

    def get(self, path, *, provider=None):
        assert path == "config"
        if provider is None:
            return self.config.copy()
        self.writes.append(provider)
        self.config.update(
            data_source=int(provider == "restore"), has_server_url=provider != "restore"
        )
        if self.lost:
            raise BenchError("lost response")
        return {"status": "ok"}


def pixels(value):
    rgb = bytearray(768)
    for i, ch in enumerate(str(value)):
        mask = [0, 66, 127, 64, 0] if ch == "1" else [114, 73, 73, 73, 70]
        for x, col in enumerate(mask):
            for y in range(8):
                if (col >> y) & 1:
                    rgb[(32 * y + 4 + 6 * i + x) * 3 + 1] = 255
    return bytes(rgb)


class Lab:
    """Same TLS handler as the real exercise, driven by a virtual TC001."""

    device = DEVICE
    cfg = settings(CONFIG)

    def __init__(self, origin):
        self.origin = origin
        self.clock = FakeClock()
        self.now = 0
        self.next = 0
        self.failures = 0
        self.value = 111
        self.mode = "GLUCOSE"
        self.code = 200
        self.frozen = self.reset = self.limited = False

    def visual(self):
        return self

    def capture(self):
        epoch = "12345678" if self.reset and self.now > 50 else "abcdef12"
        data = pixels(111 if self.frozen else self.value)
        return Frame(
            data if self.mode == "GLUCOSE" else bytes([1]) * 768, f'"frame-{epoch}-1"'
        )

    def time(self):
        return 1767225600 + self.now

    def monotonic(self):
        return self.now

    def sleep(self, n):
        self.now += n

    def sample(self, t, expected=None):
        if self.clock.config["data_source"] == 0 and self.now >= self.next:
            self.code, body = fetch(self.origin)
            self.next = self.now + 15
            if self.code == 200:
                self.value = json.loads(body)["glucose"]
                self.failures = 0
            else:
                self.failures += 1
        n = self.failures
        self.mode = (
            "NET_LIMITED"
            if self.limited and n >= 5
            else "NO_DATA"
            if n >= 10
            else "STALE"
            if n >= 5
            else "GLUCOSE"
        )
        return sample(
            t,
            uptime_s=1000 + self.now,
            free_heap=60000 - self.now,
            failures=n,
            screen=self.mode,
            http=self.code,
            stale=n >= 5,
            synthetic_match=self.value == expected,
        )


def simulate(root, **options):
    origin = Origin()
    lab = Lab(origin)
    vars(lab).update(options)
    tx = Transaction(lab, root / "journal.json")
    meta = {
        "run": RUN,
        "state": "running",
        "scenario": "provider-outage",
        "assertions": {},
        "start": evidence.stamp(lab.time()),
        "device": "Synthetic TC001",
        "firmware": "0.3.10 (simulation)",
        "parameters": {"poll_s": 15, "fault": 503, "failure_target": 10},
    }
    with (
        patch("hil.restoration.port_for"),
        patch("hil.restoration.locate", side_effect=BenchError("offline")),
        patch("hil.restoration.time.sleep"),
    ):
        scenario.execute(lab, origin, tx, root, meta, lab)
    return lab


class SafetyTests(PrivateTest):
    def setUp(self):
        super().setUp()
        for target in ("hil.restoration.time.sleep", "hil.restoration.port_for"):
            replace_call = patch(target)
            replace_call.start()
            self.addCleanup(replace_call.stop)
        locate = patch("hil.restoration.locate", side_effect=BenchError("offline"))
        self.locate = locate.start()
        self.addCleanup(locate.stop)
        self.lab = Lab(Mock(url="lab"))
        self.tx = Transaction(self.lab, self.root / "journal")

    def test_approval_and_baseline_gates(self):
        with (
            patch.object(scenario, "LOCAL", self.root),
            patch.object(evidence, "RUNS", self.root),
        ):
            d = DEVICE
            for dev, confirm in (
                (d, None),
                (replace(d, local_only=False), d.installation_id),
                (d, d.installation_id),
            ):
                with self.assertRaises(BenchError):
                    scenario.authorized(dev, confirm, "run")
            evidence.atomic(self.root / "monitor.json", {"run": RUN})
            folder = self.root / RUN
            folder.mkdir()
            meta = {
                "scenario": "baseline",
                "state": "running",
                "identity": flash.binding(d),
                "firmware": "0.3.10",
                "count": 2880,
                "deadline": 86400,
                "start": evidence.stamp(0),
                "interval_s": 30,
            }
            evidence.atomic(folder / "run.json", meta)
            with self.assertRaisesRegex(BenchError, "running"):
                scenario.authorized(d, d.installation_id, "run")
            with self.assertRaisesRegex(BenchError, "approval"):
                scenario.authorized(d, None, "recover")
            scenario.authorized(d, d.installation_id, "recover")
            evidence.atomic(folder / "run.json", {**meta, "state": "complete"})
            with self.assertRaisesRegex(BenchError, "Insufficient"):
                scenario.authorized(d, d.installation_id, "run")
            with patch.object(scenario, "samples", return_value=[sample(0)] * 2880):
                scenario.authorized(d, d.installation_id, "run")

    def test_secret_and_config_gates(self):
        eligible(CONFIG)
        for key, value in [
            ("has_server_url", True),
            ("has_auth_token", True),
            ("configuration_saved", False),
            ("has_auth_token", None),
            ("data_source", 0),
            ("default_mode", 3),
            ("glucose_enabled", False),
            ("thresh_high", 112),
            ("use_mmol", True),
        ]:
            self.lab.clock.config = {**CONFIG, key: value}
            with (
                self.subTest(key=key),
                self.assertRaises(BenchError),
                self.tx.switch(self.lab.origin, RUN),
            ):
                self.fail()
        self.assertEqual(self.lab.clock.writes, [])

    @patch("hil.clock.HTTPConnection")
    def test_only_two_fields_on_wire(self, conn):
        c = Clock(DEVICE.ip)
        r = conn.return_value.getresponse.return_value
        r.read.return_value = b'{"status":"ok"}'
        r.status = 200
        for url in (
            "http://192.168.1.1",
            "https://8.8.8.8:443/hil/" + "a" * 32,
            "https://192.168.1.1:0/hil/" + "a" * 32,
            "https://192.168.1.1:0443/hil/" + "a" * 32,
            "https://192.168.1.1:65536/hil/" + "a" * 32,
            "SENSITIVE",
        ):
            with self.assertRaises(BenchError):
                c.get("config", provider=url)
        conn.assert_not_called()
        for url in (
            "https://192.168.1.1:443/hil/" + "b" * 32,
            "https://192.168.1.1:8443/hil/" + "c" * 32,
            "http://192.168.1.1:8443/hil/" + "d" * 32,
            "restore",
        ):
            c.get("config", provider=url)
            payload = json.loads(conn.return_value.request.call_args.args[2])
            self.assertEqual(
                payload,
                {
                    "data_source": int(url == "restore"),
                    "server_url": None if url == "restore" else url,
                },
            )

    def test_scenario_port_validation_and_override(self):
        args = Mock(
            action="run",
            scenario="provider-outage",
            approve_installation=DEVICE.installation_id,
            port=0,
        )
        for invalid_port in (0, 65536, True):
            args.port = invalid_port
            with (
                patch.object(scenario, "LOCAL", self.root),
                patch.object(scenario, "authorized"),
                self.assertRaisesRegex(BenchError, "Invalid port"),
            ):
                scenario.scenario(DEVICE, args)

        args.port = 8443
        self.lab.firmware = "0.3.10"
        origin = Mock()
        with (
            patch.object(scenario, "LOCAL", self.root),
            patch.object(scenario, "authorized"),
            patch.object(scenario, "preflight", return_value=(self.lab, CONFIG)),
            patch.object(scenario, "local_address", return_value="192.168.1.75"),
            patch.object(scenario, "directory", return_value=self.root / RUN),
            patch.object(scenario, "Origin", return_value=origin) as origin_cls,
            patch.object(scenario, "execute") as run_exec,
        ):
            scenario.scenario(DEVICE, args)
        self.assertEqual(origin_cls.call_args.args[:3], ("192.168.1.75", DEVICE.ip, 8443))
        self.assertEqual(run_exec.call_args.args[4]["parameters"]["port"], 8443)

    def test_restore_moves_to_verified_dhcp_address(self):
        first = self.lab.clock
        replacement = FakeClock()
        replacement.ip = "192.168.0.9"
        self.locate.side_effect = None
        self.locate.return_value = replacement
        with self.tx.switch(self.lab.origin, RUN):
            replacement.config = first.config.copy()
            first.offline = True
        self.assertIs(self.lab.clock, replacement)
        self.assertEqual(first.writes, ["lab"])
        self.assertEqual(replacement.writes, ["restore"])
        self.assertEqual(replacement.config, CONFIG)

    def test_roam_and_second_interrupt_during_restore(self):
        clock = self.lab.clock
        old = signal.getsignal(signal.SIGINT)

        def retry(device):
            self.assertEqual(signal.getsignal(signal.SIGINT), signal.SIG_IGN)
            self.assertEqual(signal.getsignal(signal.SIGTERM), signal.SIG_IGN)
            self.assertEqual(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)
            if ready.call_count < 7:
                raise BenchError("OTA busy")
            return {"firmware_version": "0.3.10"}

        with self.tx.switch(self.lab.origin, RUN):
            ready = clock.ready = Mock(side_effect=retry)
        self.assertGreater(ready.call_count, 7)
        self.assertEqual(signal.getsignal(signal.SIGINT), old)
        self.assertFalse(self.tx.path.exists())
        self.assertEqual(clock.config, CONFIG)

    def test_recover_action_and_journal_gate(self):
        journal = self.root / "clock-a-provider.json"
        tx = Transaction(self.lab, journal)
        folder = self.root / RUN
        folder.mkdir()
        evidence.atomic(
            folder / "run.json",
            {
                "identity": flash.binding(DEVICE),
                "scenario": "provider-outage",
                "firmware": "0.3.10",
                "run": RUN,
                "state": "running",
                "assertions": {},
            },
        )
        with (
            self.assertRaisesRegex(BenchError, "UNVERIFIED"),
            tx.switch(self.lab.origin, RUN),
        ):
            self.lab.clock.offline = True
        self.lab.clock.offline = False
        old = os.umask(0o077)
        self.addCleanup(os.umask, old)
        with (
            patch.object(cli, "LOCAL", self.root),
            patch.object(scenario, "LOCAL", self.root),
            patch.object(evidence, "RUNS", self.root),
            patch.object(cli, "devices", return_value={"clock-a": DEVICE}),
            patch.object(
                monitor, "verify_fleet", side_effect=BenchError("unavailable")
            ) as fleet,
            patch.object(
                monitor, "port_for", side_effect=BenchError("unpaired")
            ) as port,
            patch.object(monitor, "locate", return_value=self.lab.clock),
            patch.object(flash, "latest", return_value="snapshot"),
            patch.object(flash, "verify_backup") as check,
        ):
            for command in (["recover", "--write"], ["monitor"], ["config-roundtrip"]):
                with (
                    patch("sys.argv", ["hil", *command, "--device", "clock-a"]),
                    self.assertRaisesRegex(BenchError, "journal"),
                ):
                    cli.main()
            with patch(
                "sys.argv",
                [
                    "hil",
                    "scenario",
                    "recover",
                    "--device",
                    "clock-a",
                    "--approve-installation",
                    DEVICE.installation_id,
                ],
            ):
                cli.main()
            check.assert_called_once_with(DEVICE, "snapshot", firmware="0.3.10")
            fleet.assert_not_called()
            port.assert_not_called()
            result = evidence.load(folder / "report.json")
            self.assertEqual(result["restoration"], "verified")
            self.assertEqual(result["state"], "interrupted")
            self.assertFalse(journal.exists())

    def test_interrupt_and_lost_response(self):
        for error in (KeyboardInterrupt, TimeoutError):
            with self.assertRaises(error), self.tx.switch(self.lab.origin, RUN):
                self.assertNotIn("SENSITIVE", self.tx.path.read_text())
                raise error
            self.assertEqual(self.lab.clock.config, CONFIG)
            self.assertFalse(self.tx.path.exists())
        self.lab.clock.lost = True
        with self.assertRaises(BenchError), self.tx.switch(self.lab.origin, RUN):
            self.fail()
        self.assertEqual(self.lab.clock.config, CONFIG)
        self.assertFalse(self.tx.path.exists())

    def test_interrupted_restore_restarts_and_rejects_foreign_device(self):
        with (
            self.assertRaisesRegex(BenchError, "UNVERIFIED"),
            self.tx.switch(self.lab.origin, RUN),
        ):
            self.lab.clock.offline = True
        self.assertTrue(self.tx.path.exists())
        self.lab.clock.offline = False
        with (
            self.assertRaisesRegex(BenchError, "Pending"),
            self.tx.switch(self.lab.origin, RUN),
        ):
            self.fail()
        restarted = Transaction(self.lab, self.tx.path)
        restarted.device = replace(DEVICE, fleet_id=4)
        with self.assertRaisesRegex(BenchError, "Wrong"):
            restarted.restore()
        restarted.device = DEVICE
        restarted.restore()
        self.assertEqual(self.lab.clock.config, CONFIG)

    def test_concurrent_changes_are_not_overwritten(self):
        with (
            self.assertRaisesRegex(BenchError, "UNVERIFIED"),
            self.tx.switch(self.lab.origin, RUN),
        ):
            self.lab.clock.config["has_auth_token"] = True
        self.assertEqual(self.lab.clock.writes, ["lab"])
        self.assertTrue(self.tx.path.exists())


class ExerciseTests(PrivateTest):
    def test_setup_and_rollback_are_not_sampling_gaps(self):
        old = FakeClock.get
        original = Lab.__init__

        def init(lab, origin):
            original(lab, origin)
            lab.clock.timer = lab

        def slow(clock, path, *, provider=None):
            if provider is not None:
                clock.timer.sleep(45)
            return old(clock, path, provider=provider)

        with patch.object(Lab, "__init__", init), patch.object(FakeClock, "get", slow):
            simulate(self.root)
        result = evidence.load(self.root / "report.json")
        self.assertEqual(result["state"], "passed")
        self.assertEqual(
            sum(e["event"] == "configuration_wait" for e in result["timeline"]), 2
        )
        self.assertEqual(result["fresh_recovery_s"], 15)

    def test_boundary_does_not_hide_restart_or_gap_during_exercise(self):
        for phase, epoch in (("healthy", "a"), ("restored", "b")):
            run = scenario.Exercise(Lab(Mock()), Mock(), self.root, {"assertions": {}})
            run.log(sample(0, phase="recovered", boot="a"))
            with self.assertRaisesRegex(BenchError, "Reset or monitoring gap"):
                run.log(sample(60, phase=phase, boot=epoch))

    def test_auto_recovery(self):
        lab = simulate(self.root)
        self.assertEqual(lab.clock.config, CONFIG)
        data = evidence.load(self.root / "report.json")
        self.assertTrue(all(data["assertions"].values()))
        self.assertEqual(data["fresh_recovery_s"], 15)
        self.assertEqual(data["display_recovery_s"], 15)
        self.assertEqual(data["resets"], 0)
        self.assertGreaterEqual(len(data["frames"]), 6)
        for filename in ("report.json", "report.html", "samples.jsonl"):
            value = (self.root / filename).read_text()
            self.assertNotIn("SENSITIVE", value)
            self.assertNotIn('"glucose":', value)

    def test_limited_precedence(self):
        simulate(self.root, limited=True)
        self.assertIn("NET_LIMITED", (self.root / "report.json").read_text())

    def test_frozen_display(self):
        with self.assertRaisesRegex(BenchError, "Timed out verifying recovered"):
            simulate(self.root, frozen=True)
        self.assertFalse((self.root / "journal.json").exists())
        self.assertEqual(evidence.load(self.root / "report.json")["state"], "failed")

    def test_silent_reboot(self):
        with self.assertRaisesRegex(BenchError, "Reset"):
            simulate(self.root, reset=True)
        self.assertEqual(evidence.load(self.root / "report.json")["resets"], 1)
