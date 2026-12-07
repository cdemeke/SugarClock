import base64
import json
import os
import pathlib
import subprocess
import tempfile
import unittest
from unittest import mock

from fleet import create_app
from fleet.sugarfleet.db import get_db
from fleet.sugarfleet.geolocation import (
    MAX_LOCATION_PART_LENGTH,
    geolocation_from_headers,
    location_label,
    location_summary,
)
from fleet.sugarfleet.releases import canonical_payload, synchronize

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, "fleet", "protocol", "v1", "fixtures")
CREDENTIAL = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY"


def fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as stream:
        return json.load(stream)


class CloudflareGeolocationHeaderTests(unittest.TestCase):
    def test_parses_full_and_fallback_cloudflare_headers(self):
        # WSGI decodes raw UTF-8 header bytes as Latin-1; verify recovery (e.g. Zürich).
        zurich_latin1 = "Zürich".encode("utf-8").decode("latin-1")
        self.assertEqual(
            geolocation_from_headers({"CF-IPCity": zurich_latin1, "CF-IPCountry": "CH"}),
            {"city": "Zürich", "region": "", "country_code": "CH"},
        )
        full = geolocation_from_headers(
            {
                "CF-IPCountry": "us",
                "CF-Region": "Oregon",
                "CF-Region-Code": "OR",
                "CF-IPCity": " Portland ",
            }
        )
        self.assertEqual(
            full, {"city": "Portland", "region": "Oregon", "country_code": "US"}
        )
        self.assertEqual(
            location_summary(full["city"], full["region"], full["country_code"]),
            "Portland, OR, US",
        )
        self.assertEqual(
            location_label(full["city"], full["region"], full["country_code"]),
            "Portland, Oregon, US",
        )

        # Falls back to CF-Region-Code when CF-Region is absent.
        code_only = geolocation_from_headers(
            {
                "cf-ipcountry": "US",
                "cf-region-code": "MA",
                "cf-ipcity": "Boston",
            }
        )
        self.assertEqual(
            code_only, {"city": "Boston", "region": "MA", "country_code": "US"}
        )
        self.assertEqual(
            location_summary(
                code_only["city"], code_only["region"], code_only["country_code"]
            ),
            "Boston, MA, US",
        )

        # Country-only header is valid.
        self.assertEqual(
            geolocation_from_headers({"CF-IPCountry": "DE"}),
            {"city": "", "region": "", "country_code": "DE"},
        )

    def test_ignores_empty_unknown_tor_invalid_and_oversized_values(self):
        for headers in (
            None,
            {},
            {"CF-IPCountry": ""},
            {"CF-IPCountry": "XX"},
            {"CF-IPCountry": "xx"},
            {"CF-IPCountry": "T1"},
            {"CF-IPCountry": "t1"},
            {"CF-IPCountry": "USA"},
            {"CF-IPCountry": "12"},
            {"CF-IPCountry": "U\n"},
            {"CF-IPCity": "x" * (MAX_LOCATION_PART_LENGTH + 1)},
            {"CF-IPCity": "Boston\r\nX-Injected: 1", "CF-Region": "MA\x00"},
        ):
            with self.subTest(headers=headers):
                self.assertIsNone(geolocation_from_headers(headers))

        # Oversized city is safely dropped while valid region/country remain.
        bounded = geolocation_from_headers(
            {
                "CF-IPCountry": "US",
                "CF-Region": "Massachusetts",
                "CF-IPCity": "a" * (MAX_LOCATION_PART_LENGTH + 10),
            }
        )
        self.assertEqual(
            bounded, {"city": "", "region": "Massachusetts", "country_code": "US"}
        )

        # Exact max length is allowed.
        exact_city = "a" * MAX_LOCATION_PART_LENGTH
        self.assertEqual(
            geolocation_from_headers({"CF-IPCountry": "US", "CF-IPCity": exact_city}),
            {"city": exact_city, "region": "", "country_code": "US"},
        )


class GeolocationProviderBehaviorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.temp.cleanup()

    def _make_app(self, name="fleet.db", **overrides):
        config = {
            "TESTING": True,
            "DATABASE": os.path.join(self.temp.name, name),
            "SECRET_KEY": "test-secret-key-with-at-least-32-bytes",
            "DEVICE_CREDENTIAL_PEPPER": "test-device-pepper-with-at-least-32-bytes",
            "GITHUB_ALLOWLIST": ["admin"],
            "SESSION_COOKIE_SECURE": False,
            "OTA_PUBLIC_KEYS_DIR": self.temp.name,
            "IP_GEOLOCATION_SYNCHRONOUS": True,
        }
        config.update(overrides)
        return create_app(config)

    def _auth_headers(self, extra=None):
        headers = {"Authorization": "Bearer " + CREDENTIAL}
        if extra:
            headers.update(extra)
        return headers

    def _admin_session(self, client):
        with client.session_transaction() as session:
            session["github_login"] = "admin"
            session["csrf_token"] = "csrf-test"

    def test_checkin_populates_cloudflare_location_with_zero_worker_or_http_calls(self):
        app = self._make_app(
            IP_GEOLOCATION_ENABLED=True,
            GEOLOCATION_PROVIDER="cloudflare",
            TRUST_PROXY_HEADERS=True,
        )
        client = app.test_client()
        worker = app.extensions["location_worker"]

        with mock.patch.object(worker, "submit") as submit_mock, mock.patch(
            "fleet.sugarfleet.geolocation.urlopen"
        ) as urlopen_mock:
            # Register without CF headers first so check-in is what populates location.
            reg = client.post(
                "/device/v1/register",
                json=fixture("register-request.json"),
                headers=self._auth_headers(),
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )
            self.assertEqual(reg.status_code, 201)
            submit_mock.assert_not_called()
            urlopen_mock.assert_not_called()

            # Check-in with Cloudflare headers populates location immediately.
            checkin = client.post(
                "/device/v1/check-in",
                json=fixture("check-in-request.json"),
                headers=self._auth_headers(
                    {
                        "CF-IPCountry": "US",
                        "CF-Region": "Oregon",
                        "CF-Region-Code": "OR",
                        "CF-IPCity": "Portland",
                    }
                ),
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )
            self.assertEqual(checkin.status_code, 200)
            submit_mock.assert_not_called()
            urlopen_mock.assert_not_called()

            # A second check-in within refresh window does not overwrite location.
            second = client.post(
                "/device/v1/check-in",
                json=fixture("check-in-request.json"),
                headers=self._auth_headers(
                    {
                        "CF-IPCountry": "US",
                        "CF-Region": "Maine",
                        "CF-IPCity": "Portland",
                    }
                ),
                environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
            )
            self.assertEqual(second.status_code, 200)
            submit_mock.assert_not_called()
            urlopen_mock.assert_not_called()

        self._admin_session(client)
        device = client.get("/admin/api/devices/1").json["device"]
        self.assertEqual(
            device["detected_location"]["label"], "Portland, Oregon, US"
        )
        self.assertEqual(device["detected_location"]["summary"], "Portland, OR, US")

    def test_untrusted_proxy_ignores_spoofed_cloudflare_headers(self):
        app = self._make_app(
            IP_GEOLOCATION_ENABLED=True,
            GEOLOCATION_PROVIDER="auto",
            TRUST_PROXY_HEADERS=False,
        )
        client = app.test_client()
        worker = app.extensions["location_worker"]

        with mock.patch.object(worker, "submit") as submit_mock:
            reg = client.post(
                "/device/v1/register",
                json=fixture("register-request.json"),
                headers=self._auth_headers(
                    {
                        "CF-IPCountry": "US",
                        "CF-Region": "California",
                        "CF-IPCity": "San Francisco",
                    }
                ),
                environ_overrides={"REMOTE_ADDR": "192.168.1.50"},
            )
            self.assertEqual(reg.status_code, 201)
            submit_mock.assert_not_called()

        self._admin_session(client)
        self.assertIsNone(
            client.get("/admin/api/devices/1").json["device"]["detected_location"]
        )

    def test_cloudflare_location_db_error_does_not_fail_checkin(self):
        import sqlite3
        from fleet.sugarfleet import device as device_mod

        app = self._make_app(
            name="cf_err.db",
            IP_GEOLOCATION_ENABLED=True,
            GEOLOCATION_PROVIDER="cloudflare",
            TRUST_PROXY_HEADERS=True,
        )
        client = app.test_client()
        reg = client.post(
            "/device/v1/register",
            json=fixture("register-request.json"),
            headers=self._auth_headers(),
        )
        self.assertEqual(reg.status_code, 201)

        class _FailingLocationConn:
            in_transaction = True
            rolled_back = False

            def execute(self, *_args, **_kwargs):
                raise sqlite3.OperationalError("database is locked")

            def rollback(self):
                self.rolled_back = True
                self.in_transaction = False

        failing_conn = _FailingLocationConn()
        orig_get_db = device_mod.get_db
        call_count = {"n": 0}

        def get_db_with_failing_location():
            call_count["n"] += 1
            if call_count["n"] >= 3:
                return failing_conn
            return orig_get_db()

        with mock.patch.object(device_mod, "get_db", side_effect=get_db_with_failing_location):
            resp = client.post(
                "/device/v1/check-in",
                json=fixture("fleet-check-in-request.json"),
                headers=self._auth_headers(
                    {"CF-IPCountry": "US", "CF-IPCity": "Portland", "CF-Region": "Oregon"}
                ),
            )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(failing_conn.rolled_back)

    def test_auto_provider_prefers_cloudflare_and_falls_back_to_ipwho(self):
        app = self._make_app(
            IP_GEOLOCATION_ENABLED=True,
            GEOLOCATION_PROVIDER="auto",
            TRUST_PROXY_HEADERS=True,
        )
        client = app.test_client()

        with mock.patch(
            "fleet.sugarfleet.location_worker.lookup_approximate_location"
        ) as lookup_mock:
            lookup_mock.return_value = {
                "city": "Boston",
                "region": "Massachusetts",
                "country_code": "US",
            }
            # Device 1: CF headers present -> zero ipwho.is calls.
            r1 = fixture("register-request.json")
            r1["installation_id"] = r1["installation_id"][:-1] + "1"
            resp1 = client.post(
                "/device/v1/register",
                json=r1,
                headers=self._auth_headers(
                    {
                        "CF-IPCountry": "GB",
                        "CF-Region": "England",
                        "CF-IPCity": "London",
                    }
                ),
                environ_overrides={"REMOTE_ADDR": "8.8.8.8"},
            )
            self.assertEqual(resp1.status_code, 201)
            lookup_mock.assert_not_called()

            # Device 2: CF header is Tor ("T1") -> falls back to ipwho.is.
            r2 = fixture("register-request.json")
            r2["installation_id"] = r2["installation_id"][:-1] + "2"
            resp2 = client.post(
                "/device/v1/register",
                json=r2,
                headers=self._auth_headers({"CF-IPCountry": "T1"}),
                environ_overrides={"REMOTE_ADDR": "8.8.8.8"},
            )
            self.assertEqual(resp2.status_code, 201)
            lookup_mock.assert_called_once_with("8.8.8.8")

        self._admin_session(client)
        dev1 = client.get("/admin/api/devices/1").json["device"]
        dev2 = client.get("/admin/api/devices/2").json["device"]
        self.assertEqual(dev1["detected_location"]["summary"], "London, England, GB")
        self.assertEqual(dev2["detected_location"]["summary"], "Boston, MA, US")

    def test_cloudflare_only_ipwho_only_and_off_providers(self):
        # cloudflare-only never calls ipwho.is even with public IP and missing CF headers.
        app_cf = self._make_app(
            name="cf.db",
            IP_GEOLOCATION_ENABLED=True,
            GEOLOCATION_PROVIDER="cloudflare",
            TRUST_PROXY_HEADERS=True,
        )
        with mock.patch(
            "fleet.sugarfleet.location_worker.lookup_approximate_location"
        ) as lookup_mock:
            resp = app_cf.test_client().post(
                "/device/v1/register",
                json=fixture("register-request.json"),
                headers=self._auth_headers({"CF-IPCountry": "XX"}),
                environ_overrides={"REMOTE_ADDR": "8.8.8.8"},
            )
            self.assertEqual(resp.status_code, 201)
            lookup_mock.assert_not_called()

        # ipwho ignores CF headers even when TRUST_PROXY_HEADERS=True.
        app_ipwho = self._make_app(
            name="ipwho.db",
            IP_GEOLOCATION_ENABLED=True,
            GEOLOCATION_PROVIDER="ipwho",
            TRUST_PROXY_HEADERS=True,
        )
        with mock.patch(
            "fleet.sugarfleet.location_worker.lookup_approximate_location"
        ) as lookup_mock:
            lookup_mock.return_value = {
                "city": "Austin",
                "region": "Texas",
                "country_code": "US",
            }
            resp = app_ipwho.test_client().post(
                "/device/v1/register",
                json=fixture("register-request.json"),
                headers=self._auth_headers(
                    {"CF-IPCountry": "FR", "CF-IPCity": "Paris"}
                ),
                environ_overrides={"REMOTE_ADDR": "8.8.8.8"},
            )
            self.assertEqual(resp.status_code, 201)
            lookup_mock.assert_called_once_with("8.8.8.8")

        # off skips both CF headers and ipwho.is.
        app_off = self._make_app(
            name="off.db",
            IP_GEOLOCATION_ENABLED=True,
            GEOLOCATION_PROVIDER="off",
            TRUST_PROXY_HEADERS=True,
        )
        with mock.patch(
            "fleet.sugarfleet.location_worker.lookup_approximate_location"
        ) as lookup_mock:
            client = app_off.test_client()
            resp = client.post(
                "/device/v1/register",
                json=fixture("register-request.json"),
                headers=self._auth_headers(
                    {"CF-IPCountry": "US", "CF-IPCity": "Seattle"}
                ),
                environ_overrides={"REMOTE_ADDR": "8.8.8.8"},
            )
            self.assertEqual(resp.status_code, 201)
            lookup_mock.assert_not_called()
            self._admin_session(client)
            self.assertIsNone(
                client.get("/admin/api/devices/1").json["device"]["detected_location"]
            )

    def test_provider_configuration_validation(self):
        with self.assertRaisesRegex(ValueError, "FLEET_GEOLOCATION_PROVIDER"):
            self._make_app(GEOLOCATION_PROVIDER="invalid-provider")

        # Production cloudflare mode requires TRUST_PROXY_HEADERS=True.
        with self.assertRaisesRegex(ValueError, "FLEET_TRUST_PROXY_HEADERS"):
            self._make_app(
                name="prod-cf-bad.db",
                TESTING=False,
                IP_GEOLOCATION_ENABLED=True,
                GEOLOCATION_PROVIDER="cloudflare",
                TRUST_PROXY_HEADERS=False,
                TRUSTED_PROXY_HOPS=0,
            )

        # Production cloudflare mode with TRUST_PROXY_HEADERS=True is valid.
        app = self._make_app(
            name="prod-cf-ok.db",
            TESTING=False,
            IP_GEOLOCATION_ENABLED=True,
            GEOLOCATION_PROVIDER="cloudflare",
            TRUST_PROXY_HEADERS=True,
            TRUSTED_PROXY_HOPS=0,
        )
        self.assertEqual(app.config["GEOLOCATION_PROVIDER"], "cloudflare")


class GitHubReleaseSyncSkipTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.private_key = os.path.join(self.temp.name, "private.pem")
        self.public_key = os.path.join(self.temp.name, "ota-test-key-public.pem")
        subprocess.run(
            ["openssl", "genrsa", "-out", self.private_key, "2048"],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        subprocess.run(
            ["openssl", "rsa", "-in", self.private_key, "-pubout", "-out", self.public_key],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": os.path.join(self.temp.name, "releases.db"),
                "SECRET_KEY": "test-secret-key-with-at-least-32-bytes",
                "DEVICE_CREDENTIAL_PEPPER": "test-device-pepper-with-at-least-32-bytes",
                "GITHUB_ALLOWLIST": ["admin"],
                "SESSION_COOKIE_SECURE": False,
                "OTA_PUBLIC_KEYS_DIR": self.temp.name,
            }
        )

    def tearDown(self):
        self.temp.cleanup()

    def _signed_manifest(self, version="0.4.0", firmware_url=None):
        manifest_url = f"https://github.com/cdemeke/SugarClock/releases/download/v{version}/ota-manifest.json"
        manifest = {
            "schema": 1,
            "product": "sugarclock",
            "hardware": "ulanzi-tc001-esp32-4mb",
            "channel": "stable",
            "version": version,
            "minimum_ota_version": "0.2.0",
            "size": 123456,
            "sha256": "b" * 64,
            "firmware_url": firmware_url
            or f"https://github.com/cdemeke/SugarClock/releases/download/v{version}/sugarclock-v{version}.bin",
            "key_id": "test-key",
            "signature": "",
            "published_at": "2026-09-01T12:00:00Z",
        }
        signature = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", self.private_key],
            input=canonical_payload(manifest),
            stdout=subprocess.PIPE,
            check=True,
        ).stdout
        manifest["signature"] = base64.b64encode(signature).decode("ascii")
        return manifest_url, manifest

    def test_sync_skips_complete_manifests_unless_forced_and_backfills_incomplete(self):
        manifest_url, manifest = self._signed_manifest("0.4.0")
        releases_payload = [
            {
                "assets": [
                    {
                        "name": "ota-manifest.json",
                        "browser_download_url": manifest_url,
                    },
                    {
                        "name": "sugarclock-v0.4.0.bin",
                        "browser_download_url": manifest["firmware_url"],
                    },
                ]
            }
        ]
        fetched_urls = []

        def fake_read_json(url, token=None, maximum=512 * 1024):
            fetched_urls.append(url)
            if "api.github.com/repos/" in url:
                return releases_payload
            if url == manifest_url:
                return manifest
            raise AssertionError(f"unexpected URL fetched: {url}")

        real_run = subprocess.run
        with self.app.app_context():
            connection = get_db()
            with mock.patch(
                "fleet.sugarfleet.releases._read_json", side_effect=fake_read_json
            ), mock.patch(
                "fleet.sugarfleet.releases.subprocess.run", wraps=real_run
            ) as openssl_spy:
                # First sync imports and verifies via openssl.
                first = synchronize(
                    connection, "cdemeke/SugarClock", "admin", self.temp.name
                )
                self.assertEqual(first, {"imported": 1, "unchanged": 0, "errors": []})
                self.assertEqual(fetched_urls.count(manifest_url), 1)
                self.assertEqual(openssl_spy.call_count, 1)

                # Second sync skips manifest HTTP fetch and openssl completely.
                fetched_urls.clear()
                openssl_spy.reset_mock()
                second = synchronize(
                    connection, "cdemeke/SugarClock", "admin", self.temp.name
                )
                self.assertEqual(second, {"imported": 0, "unchanged": 1, "errors": []})
                self.assertNotIn(manifest_url, fetched_urls)
                self.assertEqual(len(fetched_urls), 1)  # releases list only
                openssl_spy.assert_not_called()

                # force=True re-downloads and re-verifies via openssl.
                fetched_urls.clear()
                openssl_spy.reset_mock()
                forced = synchronize(
                    connection,
                    "cdemeke/SugarClock",
                    "admin",
                    self.temp.name,
                    force=True,
                )
                self.assertEqual(forced, {"imported": 0, "unchanged": 1, "errors": []})
                self.assertEqual(fetched_urls.count(manifest_url), 1)
                self.assertEqual(openssl_spy.call_count, 1)

                # Legacy metadata_complete=0 row is NOT skipped; it is re-verified and backfilled.
                connection.execute(
                    "UPDATE releases SET metadata_complete=0 WHERE manifest_url=?",
                    (manifest_url,),
                )
                connection.commit()
                fetched_urls.clear()
                openssl_spy.reset_mock()
                backfill = synchronize(
                    connection, "cdemeke/SugarClock", "admin", self.temp.name
                )
                self.assertEqual(
                    backfill, {"imported": 0, "unchanged": 1, "errors": []}
                )
                self.assertEqual(fetched_urls.count(manifest_url), 1)
                self.assertEqual(openssl_spy.call_count, 1)
                complete = connection.execute(
                    "SELECT metadata_complete FROM releases WHERE manifest_url=?",
                    (manifest_url,),
                ).fetchone()[0]
                self.assertEqual(complete, 1)

    def test_admin_sync_endpoint_forwards_validated_force_flag(self):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["github_login"] = "admin"
            session["csrf_token"] = "csrf-sync"
        headers = {"X-CSRF-Token": "csrf-sync"}
        with mock.patch(
            "fleet.sugarfleet.admin.synchronize",
            return_value={"imported": 0, "unchanged": 1, "errors": []},
        ) as sync_mock:
            res_default = client.post("/admin/api/releases/sync", headers=headers)
            self.assertEqual(res_default.status_code, 200)
            self.assertIs(sync_mock.call_args.kwargs["force"], False)

            res_force = client.post(
                "/admin/api/releases/sync", json={"force": True}, headers=headers
            )
            self.assertEqual(res_force.status_code, 200)
            self.assertIs(sync_mock.call_args.kwargs["force"], True)

            res_bad = client.post(
                "/admin/api/releases/sync", json={"force": "yes"}, headers=headers
            )
            self.assertEqual(res_bad.status_code, 400)


class FleetInfraConfigTests(unittest.TestCase):
    def test_dockerfile_healthcheck_uses_60s_interval_and_fast_start_interval(self):
        dockerfile = pathlib.Path(ROOT, "fleet", "Dockerfile").read_text(
            encoding="utf-8"
        )
        self.assertIn("--interval=60s", dockerfile)
        self.assertIn("--start-period=10s", dockerfile)
        self.assertIn("--start-interval=2s", dockerfile)

    def test_nginx_example_enables_keepalive_gzip_static_cache_and_cf_headers(self):
        nginx_conf = pathlib.Path(ROOT, "fleet", "nginx.conf.example").read_text(
            encoding="utf-8"
        )
        for expected in (
            "upstream sugarfleet",
            "keepalive 32;",
            "gzip on;",
            "gzip_vary on;",
            "gzip_min_length 256;",
            "proxy_http_version 1.1;",
            'proxy_set_header Connection "";',
            "location ^~ /static/",
            'Cache-Control "public, no-cache"',
            "proxy_set_header CF-IPCountry $http_cf_ipcountry;",
            "proxy_set_header CF-Region $http_cf_region;",
            "proxy_set_header CF-Region-Code $http_cf_region_code;",
            "proxy_set_header CF-IPCity $http_cf_ipcity;",
        ):
            self.assertIn(expected, nginx_conf)


if __name__ == "__main__":
    unittest.main()
