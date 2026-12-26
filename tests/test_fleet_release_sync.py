"""Release sync must never hold the SQLite write lock while it waits on GitHub."""

import base64
import io
import json
import os
import sqlite3
import subprocess
import tempfile
import threading
import unittest
import urllib.error
from unittest import mock

from fleet import create_app
from fleet.sugarfleet import releases

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, "fleet", "protocol", "v1", "fixtures")
CREDENTIAL = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY"
DOWNLOADS = "https://github.com/cdemeke/SugarClock/releases/download"
WAIT = 20


def fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as stream:
        return json.load(stream)


def manifest_url(version):
    return f"{DOWNLOADS}/v{version}/ota-manifest.json"


class Response(io.BytesIO):
    length = None


class FakeGitHub:
    """Stands in for urlopen. A handler may block, raise, or return a manifest."""

    def __init__(self, *assets):
        self.assets = assets

    def urlopen(self, request, timeout=None):
        url = request.full_url
        if url.startswith("https://api.github.com/"):
            return Response(
                json.dumps(
                    [
                        {"assets": [{"name": name, "browser_download_url": link}]}
                        for name, link, _handler in self.assets
                    ]
                ).encode()
            )
        for _name, link, handler in self.assets:
            if link == url:
                value = handler() if callable(handler) else handler
                return Response(json.dumps(value).encode())
        raise AssertionError(f"unexpected URL fetched: {url}")


class RacingConnection(sqlite3.Connection):
    """Lets another writer try to get in right after the immutable check reads."""

    race = None

    def execute(self, sql, *args):
        cursor = super().execute(sql, *args)
        if self.race and sql.startswith("SELECT * FROM releases"):
            race, self.race = self.race, None
            race()
        return cursor


class ReleaseSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        keys = tempfile.TemporaryDirectory()
        cls.addClassCleanup(keys.cleanup)
        cls.keys = keys.name
        cls.private = os.path.join(cls.keys, "private.pem")
        public = os.path.join(cls.keys, "ota-test-key-public.pem")
        for command in (
            ["openssl", "genrsa", "-out", cls.private, "2048"],
            ["openssl", "rsa", "-in", cls.private, "-pubout", "-out", public],
        ):
            subprocess.run(
                command,
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.database = os.path.join(self.temp.name, "fleet.db")
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": self.database,
                "SECRET_KEY": "test-secret-key-with-at-least-32-bytes",
                "DEVICE_CREDENTIAL_PEPPER": "test-device-pepper-with-at-least-32-bytes",
                "GITHUB_ALLOWLIST": ["admin"],
                "SESSION_COOKIE_SECURE": False,
                "OTA_PUBLIC_KEYS_DIR": self.keys,
                "ENROLLMENT_REQUIRED": False,
            }
        )

    def manifest(self, version, **changes):
        value = {
            "schema": 1,
            "product": "sugarclock",
            "hardware": "ulanzi-tc001-esp32-4mb",
            "channel": "stable",
            "version": version,
            "minimum_ota_version": "0.2.0",
            "size": 123456,
            "sha256": "a" * 64,
            "firmware_url": f"{DOWNLOADS}/v{version}/sugarclock-v{version}.bin",
            "key_id": "test-key",
            "published_at": "2026-08-25T12:00:00Z",
            **changes,
        }
        signature = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", self.private],
            input=releases.canonical_payload(value),
            stdout=subprocess.PIPE,
            check=True,
        ).stdout
        value["signature"] = base64.b64encode(signature).decode("ascii")
        return value

    def asset(self, version, handler=None):
        return (
            f"ota-manifest-{version}.json",
            manifest_url(version),
            handler or self.manifest(version),
        )

    def github(self, *assets):
        patcher = mock.patch(
            "fleet.sugarfleet.releases.urllib.request.urlopen",
            FakeGitHub(*assets).urlopen,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def connect(self, timeout=0, factory=sqlite3.Connection):
        connection = sqlite3.connect(self.database, timeout=timeout, factory=factory)
        connection.row_factory = sqlite3.Row
        self.addCleanup(connection.close)
        return connection

    def sync(self, connection):
        return releases.synchronize(
            connection, "cdemeke/SugarClock", "admin", self.keys
        )

    def start_sync_request(self):
        """POST the real admin endpoint on another thread."""
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["github_login"] = "admin"
            session["csrf_token"] = "csrf-test"
        outcome = {}

        def run():
            try:
                outcome["response"] = client.post(
                    "/admin/api/releases/sync",
                    json={},
                    headers={"X-CSRF-Token": "csrf-test"},
                )
            except Exception as error:  # surfaced by the asserting thread
                outcome["error"] = error

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread, outcome

    def finish(self, thread, outcome):
        thread.join(WAIT)
        self.assertFalse(thread.is_alive(), "sync did not finish")
        self.assertNotIn("error", outcome)
        self.assertEqual(outcome["response"].status_code, 200)
        return outcome["response"].json

    def rows(self):
        return {
            row["version"]: dict(row)
            for row in self.connect().execute("SELECT * FROM releases")
        }

    def seed(self, version, **changes):
        connection = self.connect()
        releases.import_manifest(
            connection,
            self.manifest(version, **changes),
            manifest_url(version),
            "admin",
            self.keys,
        )
        connection.commit()

    def forget_metadata(self, version):
        """Make a row look like one imported before migration 0006."""
        connection = self.connect()
        connection.execute(
            "UPDATE releases SET metadata_complete=0,minimum_ota_version='0.0.0' "
            "WHERE version=?",
            (version,),
        )
        connection.commit()

    def check_in_during_held_download(self, *first_assets):
        """Hold the last download open, check a clock in, then let sync finish."""
        clock = self.app.test_client()
        headers = {"Authorization": "Bearer " + CREDENTIAL}
        registered = clock.post(
            "/device/v1/register", json=fixture("register-request.json"), headers=headers
        )
        self.assertEqual(registered.status_code, 201)
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        held = self.manifest("0.2.9")

        def hold():
            started.set()
            release.wait(WAIT)
            return held

        self.github(*first_assets, self.asset("0.2.9", hold))
        before = self.rows()
        thread, outcome = self.start_sync_request()
        self.assertTrue(started.wait(WAIT), "sync never reached the held download")

        checked_in = clock.post(
            "/device/v1/check-in", json=fixture("check-in-request.json"), headers=headers
        )
        self.assertEqual(checked_in.status_code, 200)
        # The sync holds no read snapshot either, which would pin the write-ahead log.
        self.assertEqual(
            self.connect().execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0], 0
        )
        self.assertEqual(self.rows(), before)
        self.assertTrue(thread.is_alive())

        release.set()
        return self.finish(thread, outcome)

    def test_check_in_succeeds_while_a_download_is_held_after_a_new_release(self):
        result = self.check_in_during_held_download(self.asset("0.3.0"))
        self.assertEqual(result, {"imported": 2, "unchanged": 0, "errors": []})
        self.assertEqual(set(self.rows()), {"0.3.0", "0.2.9"})

    def test_check_in_succeeds_while_a_download_is_held_after_a_metadata_upgrade(self):
        self.seed("0.3.0")
        self.forget_metadata("0.3.0")
        result = self.check_in_during_held_download(self.asset("0.3.0"))
        self.assertEqual(result, {"imported": 1, "unchanged": 1, "errors": []})
        upgraded = self.rows()["0.3.0"]
        self.assertEqual(upgraded["metadata_complete"], 1)
        self.assertEqual(upgraded["minimum_ota_version"], "0.2.0")

    def test_signatures_are_checked_with_no_transaction_open(self):
        connection = self.connect()
        self.github(self.asset("0.3.0"), self.asset("0.2.9"))
        real_run, states = subprocess.run, []

        def run(*args, **kwargs):
            states.append(connection.in_transaction)
            return real_run(*args, **kwargs)

        with mock.patch("fleet.sugarfleet.releases.subprocess.run", run):
            self.sync(connection)
        self.assertEqual(states, [False, False])

    def test_failures_keep_their_order_and_the_other_manifests_import(self):
        self.seed("0.2.8", sha256="b" * 64)
        self.forget_metadata("0.2.8")
        self.seed("0.2.7")
        tampered = dict(self.manifest("0.2.9"), sha256="c" * 64)

        def missing():
            raise urllib.error.HTTPError("", 404, "missing", {}, io.BytesIO())

        def timeout():
            raise TimeoutError("timed out")

        self.github(
            self.asset("0.3.2"),
            self.asset("0.3.1", missing),
            self.asset("0.2.8"),
            self.asset("0.2.9", tampered),
            self.asset("0.2.7"),
            self.asset("0.3.0", timeout),
            self.asset("0.2.6"),
        )
        connection = self.connect()
        self.assertEqual(
            self.sync(connection),
            {
                "imported": 2,
                "unchanged": 1,
                "errors": [
                    {"asset": "ota-manifest-0.3.1.json", "code": 404},
                    {
                        "asset": "ota-manifest-0.2.8.json",
                        "code": "release_immutable_conflict",
                    },
                    {
                        "asset": "ota-manifest-0.2.9.json",
                        "code": "invalid_manifest_signature",
                    },
                    {"asset": "ota-manifest-0.3.0.json", "code": "github_unavailable"},
                ],
            },
        )
        self.assertFalse(connection.in_transaction)
        rows = self.rows()
        self.assertEqual(set(rows), {"0.3.2", "0.2.8", "0.2.7", "0.2.6"})
        self.assertEqual(rows["0.2.8"]["firmware_sha256"], "b" * 64)

    def test_store_failure_leaves_nothing_behind(self):
        # A second version published at an already imported manifest URL breaks
        # the UNIQUE constraint after the first new release has been inserted.
        self.seed("0.2.9")
        self.forget_metadata("0.2.9")
        self.github(self.asset("0.3.1"), self.asset("0.2.9", self.manifest("0.3.0")))
        connection = self.connect()
        with self.assertRaises(sqlite3.IntegrityError):
            self.sync(connection)
        self.assertFalse(connection.in_transaction)
        self.assertEqual(set(self.rows()), {"0.2.9"})

    def test_lock_timeout_leaves_nothing_behind_and_a_retry_works(self):
        self.github(self.asset("0.3.1"), self.asset("0.3.0"))
        blocker = self.connect()
        blocker.execute("BEGIN IMMEDIATE")
        connection = self.connect()
        with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
            self.sync(connection)
        self.assertFalse(connection.in_transaction)
        blocker.rollback()
        self.assertEqual(self.rows(), {})
        self.assertEqual(self.sync(connection)["imported"], 2)

    def test_two_syncs_at_once_import_each_release_once(self):
        both_downloaded = threading.Barrier(2)
        newest = self.manifest("0.3.0")

        def together():
            both_downloaded.wait(WAIT)
            return newest

        self.github(self.asset("0.3.1"), self.asset("0.3.0", together))
        runs = [self.start_sync_request() for _ in range(2)]
        results = [self.finish(*run) for run in runs]
        self.assertEqual(sorted(value["imported"] for value in results), [0, 2])
        self.assertEqual(sorted(value["unchanged"] for value in results), [0, 2])
        self.assertEqual([value["errors"] for value in results], [[], []])
        self.assertEqual(set(self.rows()), {"0.3.1", "0.3.0"})

    def test_no_other_writer_fits_between_the_immutable_check_and_the_write(self):
        incoming = self.manifest("0.3.0")
        self.github(self.asset("0.3.0", incoming))

        def by_sync(connection):
            self.sync(connection)

        def by_import(connection):
            releases.import_manifest(
                connection, incoming, manifest_url("0.3.0"), "admin", self.keys
            )
            connection.commit()

        def insert(rival):
            rival.execute(
                "INSERT INTO releases(version,channel,manifest_url,firmware_url,"
                "firmware_sha256,firmware_size,published_at,imported_at,approved_by) "
                "VALUES('0.3.0','stable','https://example.invalid/m','https://"
                "example.invalid/f',?,1,'2026-08-25T12:00:00Z',1,'rival')",
                ("d" * 64,),
            )

        def upgrade(rival):
            rival.execute(
                "UPDATE releases SET metadata_complete=1,minimum_ota_version='0.2.5'"
            )

        for write in (by_sync, by_import):
            for compete in (insert, upgrade):
                with self.subTest(write=write.__name__, compete=compete.__name__):
                    cleanup = self.connect()
                    cleanup.execute("DELETE FROM releases")
                    cleanup.commit()
                    if compete is upgrade:
                        self.seed("0.3.0")
                        self.forget_metadata("0.3.0")
                    refused = []

                    def race():
                        rival = self.connect()
                        try:
                            compete(rival)
                            rival.commit()
                        except sqlite3.OperationalError as error:
                            refused.append(str(error))

                    connection = self.connect(factory=RacingConnection)
                    connection.race = race
                    try:
                        write(connection)
                    finally:
                        connection.rollback()
                    self.assertEqual(refused, ["database is locked"])
                    stored = self.rows()["0.3.0"]
                    self.assertEqual(stored["firmware_sha256"], "a" * 64)
                    self.assertEqual(stored["minimum_ota_version"], "0.2.0")


if __name__ == "__main__":
    unittest.main()
