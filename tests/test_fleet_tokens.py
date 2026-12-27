"""Security and scope enforcement tests for scoped administrator API tokens."""

from pathlib import Path
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from fleet.sugarfleet import create_app
from fleet.sugarfleet.db import get_db
from fleet.sugarfleet import rollouts, tokens


DEV_CLOCK_UUID = "7d57f5b0-fbb3-4b10-9394-27373a233487"
OTHER_CLOCK_UUID = "11111111-2222-4333-8444-555555555555"


class FleetAdminTokenSecurityTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.db_path = Path(self.directory.name) / "fleet.db"
        self.app = self._make_app(admin_tokens_enabled=True)
        self.client = self.app.test_client()
        self._seed_clocks_and_releases()

    def tearDown(self):
        self.directory.cleanup()

    def _make_app(self, *, admin_tokens_enabled=True, allowlist="cdemeke", max_failures=10):
        return create_app(
            {
                "TESTING": True,
                "DATABASE": str(self.db_path),
                "SECRET_KEY": "test-secret-key-with-at-least-32-chars!!",
                "DEVICE_CREDENTIAL_PEPPER": "test-pepper-key-with-at-least-32-chars!!",
                "GITHUB_ALLOWLIST": allowlist,
                "SESSION_COOKIE_SECURE": False,
                "ADMIN_TOKENS_ENABLED": admin_tokens_enabled,
                "ADMIN_TOKEN_MAX_FAILURES": max_failures,
                "ADMIN_TOKEN_RATE_WINDOW_SECONDS": 300,
            }
        )

    def _seed_clocks_and_releases(self):
        now = 1_800_000_000
        with self.app.app_context():
            conn = get_db()
            for idx, (iid, name) in enumerate(
                [(DEV_CLOCK_UUID, "USB test clock"), (OTHER_CLOCK_UUID, "Public clock")],
                start=1,
            ):
                conn.execute(
                    "INSERT INTO devices(installation_id,credential_hash,hardware,management_protocol,"
                    "first_seen,last_seen,last_checkin_at,firmware_version,channel,timezone,"
                    "verification_state,friendly_name,capabilities_json) "
                    "VALUES(?,'hmac-sha256$x','ulanzi-tc001-esp32-4mb',1,?,?,?,'0.3.0','stable','UTC',"
                    "'verified',?,'[\"fleet_rollout_v1\"]')",
                    (iid, now - 1000, now - 10, now - 10, name),
                )
            for version, channel in (("0.4.0", "preview"), ("0.4.0", "stable")):
                conn.execute(
                    "INSERT INTO releases(version,channel,manifest_url,firmware_url,firmware_sha256,"
                    "firmware_size,published_at,imported_at,approved_by,hardware,minimum_ota_version,"
                    "metadata_complete) VALUES(?,?,?,?,?,1000000,'2026-10-01T00:00:00Z',?,'cdemeke',"
                    "'ulanzi-tc001-esp32-4mb','0.3.0',1)",
                    (
                        version,
                        channel,
                        f"https://github.com/cdemeke/SugarClock/releases/download/v{version}-{channel}/ota-manifest.json",
                        f"https://github.com/cdemeke/SugarClock/releases/download/v{version}-{channel}/firmware.bin",
                        "a" * 64,
                        now,
                    ),
                )
            conn.commit()

    def _login_session(self, client=None, login="cdemeke"):
        c = client or self.client
        with c.session_transaction() as sess:
            sess["github_login"] = login
            sess["csrf_token"] = "csrf-test-token"
        return {"X-CSRF-Token": "csrf-test-token"}

    def _mint(self, scopes, *, label="mcp-test", candidate_devices=None, expires_in_days=None, now=None):
        with self.app.app_context():
            return tokens.create_token(
                get_db(),
                owner="cdemeke",
                label=label,
                scopes=scopes,
                candidate_devices=candidate_devices,
                expires_in_days=expires_in_days,
                now=now,
            )

    def _bearer(self, plaintext):
        return {"Authorization": f"Bearer {plaintext}"}

    def test_disabled_by_default_blocks_creation_and_use(self):
        disabled_app = self._make_app(admin_tokens_enabled=False)
        client = disabled_app.test_client()
        csrf = self._login_session(client)

        create_resp = client.post(
            "/admin/api/tokens",
            json={"label": "laptop", "scopes": ["read"]},
            headers=csrf,
        )
        self.assertEqual(create_resp.status_code, 403)
        self.assertEqual(create_resp.get_json()["error"]["code"], "admin_tokens_disabled")

        # Even if a token already exists in SQLite, bearer auth is rejected when disabled.
        with disabled_app.app_context():
            _rec, secret = tokens.create_token(get_db(), owner="cdemeke", label="preexisting", scopes=["read"])
        resp = client.get("/admin/api/overview", headers=self._bearer(secret))
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.get_json()["error"]["code"], "admin_tokens_disabled")

        page = client.get("/admin/tokens")
        self.assertEqual(page.status_code, 200)
        self.assertIn("FLEET_ADMIN_TOKENS_ENABLED=1", page.text)

    def test_token_page_renders_and_script_parses(self):
        self._login_session()
        page = self.client.get("/admin/tokens")
        self.assertEqual(page.status_code, 200)
        self.assertIn("API Tokens", page.text)
        if shutil.which("node"):
            for script in re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", page.text, re.S):
                result = subprocess.run(["node", "--check"], input=script, text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_mint_stores_only_hash_and_never_exposes_secret_again(self):
        csrf = self._login_session()
        resp = self.client.post(
            "/admin/api/tokens",
            json={
                "label": "macbook-mcp",
                "scopes": ["read", "releases:sync", "rollouts:candidate"],
                "candidate_devices": [DEV_CLOCK_UUID],
                "expires_in_days": 90,
            },
            headers=csrf,
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        body = resp.get_json()
        secret = body["secret"]
        token_id = body["token"]["id"]
        self.assertTrue(secret.startswith(f"scfleet_{token_id}_"))

        # Secret must never appear in list endpoint, DB hash column, or audit log.
        listed = self.client.get("/admin/api/tokens")
        self.assertEqual(listed.status_code, 200)
        self.assertNotIn(secret, listed.text)
        self.assertNotIn("token_hash", listed.text)

        with self.app.app_context():
            conn = get_db()
            row = conn.execute("SELECT token_hash FROM admin_api_tokens WHERE id=?", (token_id,)).fetchone()
            self.assertTrue(row["token_hash"].startswith("sha256$"))
            self.assertNotIn(secret, row["token_hash"])
            audit = conn.execute(
                "SELECT summary_json FROM audit_events WHERE action='create_admin_token'"
            ).fetchone()
            self.assertIsNotNone(audit)
            self.assertNotIn(secret, audit["summary_json"])

    def test_validation_requires_candidate_devices_for_candidate_scope(self):
        csrf = self._login_session()
        missing = self.client.post(
            "/admin/api/tokens",
            json={"label": "bad-cand", "scopes": ["rollouts:candidate"]},
            headers=csrf,
        )
        self.assertEqual(missing.status_code, 400)
        self.assertEqual(missing.get_json()["error"]["code"], "candidate_devices_required")

        stray = self.client.post(
            "/admin/api/tokens",
            json={"label": "bad-read", "scopes": ["read"], "candidate_devices": [DEV_CLOCK_UUID]},
            headers=csrf,
        )
        self.assertEqual(stray.status_code, 400)
        self.assertEqual(stray.get_json()["error"]["code"], "invalid_candidate_devices")

    def test_bad_bearer_header_never_falls_back_to_cookie_session(self):
        self._login_session()
        # With valid cookie session active, an invalid Authorization header MUST fail with 401.
        resp = self.client.get(
            "/admin/api/overview",
            headers={"Authorization": "Bearer scfleet_000000000000_" + "A" * 43},
        )
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.get_json()["error"]["code"], "invalid_admin_token")

        # Valid bearer token is rejected on HTML pages.
        _rec, secret = self._mint(["read"])
        html_resp = self.client.get("/admin/overview", headers=self._bearer(secret))
        self.assertEqual(html_resp.status_code, 401)
        self.assertEqual(html_resp.get_json()["error"]["code"], "bearer_api_only")

    def test_cookie_sessions_still_require_csrf_when_tokens_enabled(self):
        self._login_session()
        denied = self.client.post(
            "/admin/api/rollouts",
            json={"release_id": 1, "kind": "candidate", "installation_ids": [DEV_CLOCK_UUID]},
        )
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.get_json()["error"]["code"], "csrf_failed")

    def test_read_scope_and_device_release_history(self):
        _rec, secret = self._mint(["read"], label="reader")
        headers = self._bearer(secret)
        self.assertEqual(self.client.get("/admin/api/overview", headers=headers).status_code, 200)
        self.assertEqual(self.client.get("/admin/api/devices", headers=headers).status_code, 200)
        detail = self.client.get("/admin/api/devices/1", headers=headers)
        self.assertEqual(detail.status_code, 200)
        self.assertIn("release_history", detail.get_json())
        self.assertEqual(self.client.get("/admin/api/releases", headers=headers).status_code, 200)
        self.assertEqual(self.client.get("/admin/api/rollouts", headers=headers).status_code, 200)
        self.assertEqual(self.client.get("/admin/api/rollouts/9999", headers=headers).status_code, 404)

        # Read-only token cannot mutate anything.
        for method, path, body in (
            ("POST", "/admin/api/releases/sync", {}),
            ("POST", "/admin/api/rollouts", {"release_id": 1, "kind": "candidate", "installation_ids": [DEV_CLOCK_UUID]}),
            ("POST", "/admin/api/rollouts", {"release_id": 2, "kind": "stable", "percentage": 10}),
            ("PATCH", "/admin/api/rollouts/1", {"paused": True}),
            ("POST", "/admin/api/rollouts/1/retry", {}),
            ("POST", "/admin/api/rollouts/1/finish-candidate", {}),
        ):
            resp = self.client.open(path, method=method, json=body, headers=headers)
            self.assertEqual(resp.status_code, 403, f"{method} {path}: {resp.text}")
            self.assertEqual(resp.get_json()["error"]["code"], "insufficient_scope")

    def test_recent_devices_preserve_order_count_and_full_inventory(self):
        _, secret = self._mint(["read"])
        headers = self._bearer(secret)
        path = "/admin/api/devices"
        full = self.client.get(path, headers=headers).json
        self.assertEqual(set(full), {"devices"})
        # Both seeded clocks have the same last_seen.
        self.assertEqual([row["id"] for row in full["devices"]], [1, 2])
        page = self.client.get(path + "?recent_limit=1", headers=headers).json
        self.assertEqual(page, {"devices": full["devices"][:1], "total_matching": 2})
        filtered = self.client.get(path + "?channel=stable&recent_limit=1", headers=headers)
        self.assertEqual(filtered.json, full)

        with self.app.app_context():
            get_db().execute("DELETE FROM devices")
            get_db().commit()
        empty = self.client.get(path + "?recent_limit=200", headers=headers)
        self.assertEqual(empty.json, {"devices": [], "total_matching": 0})

    def test_recent_devices_require_read_scope_and_valid_limit(self):
        path = "/admin/api/devices?recent_limit="
        self.assertEqual(self.client.get(path + "1").status_code, 401)
        _, denied = self._mint(["releases:sync"])
        self.assertEqual(self.client.get(path + "1", headers=self._bearer(denied)).status_code, 403)
        _, secret = self._mint(["read"])
        for limit in ("", "0", "-1", "201", "1.5", "bad"):
            with self.subTest(limit=limit):
                response = self.client.get(path + limit, headers=self._bearer(secret))
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json["error"]["code"], "invalid_limit")

    def test_search_matches_literal_python_lower_and_preserves_ties(self):
        _, secret = self._mint(["read"])
        headers = self._bearer(secret)
        with self.app.app_context():
            get_db().execute("UPDATE devices SET friendly_name='Étage 50%_Straße İ' WHERE id=1")
            get_db().commit()
        full = self.client.get("/admin/api/devices", headers=headers).json["devices"]
        for query, ids in (
            ("ÉTAGE", [1]), ("i\u0307", [1]), ("STRASSE", []), ("%", [1]), ("_", [1]),
            ("7D57F5B0", [1]), (OTHER_CLOCK_UUID, [2]), ("0.3.0", [1, 2]), ("absent", []),
        ):
            with self.subTest(query=query):
                response = self.client.post(
                    "/admin/api/devices/search", headers=headers, json={"query": query, "limit": 1}
                )
                expected = [row for row in full if row["id"] in ids]
                self.assertEqual(response.json, {"devices": expected[:1], "total_matching": len(ids)})

    def test_filtered_page_uses_one_timestamp_at_connectivity_boundaries(self):
        _, secret = self._mint(["read"])
        now = 1_800_000_000
        for age, retired, blocked, state in (
            (599, None, None, "online"), (600, None, None, "delayed"),
            (1799, None, None, "delayed"), (1800, None, None, "offline"),
            (2591999, None, None, "offline"), (2592000, None, None, "dormant"),
            (0, 0, None, "retired"), (0, 1, 1, "blocked"), (0, None, 0, "online"),
        ):
            with self.subTest(age=age, retired=retired, blocked=blocked):
                with self.app.app_context():
                    get_db().execute(
                        "UPDATE devices SET last_seen=?, retired_at=?, blocked_at=?",
                        (now - age, retired, blocked),
                    )
                    get_db().commit()
                # A fresh clock read while serializing would cross the boundary.
                with patch("fleet.sugarfleet.admin.now_epoch", side_effect=[now]), patch(
                    "fleet.sugarfleet.util.now_epoch", return_value=now + 1
                ):
                    response = self.client.post(
                        "/admin/api/devices/filtered", headers=self._bearer(secret),
                        json={"query": "", "state": state, "channel": "", "limit": 1},
                    )
                self.assertEqual(response.json["total_matching"], 2)
                self.assertEqual([(d["id"], d["connectivity"]) for d in response.json["devices"]], [(1, state)])

    def test_filtered_page_matches_legacy_get_with_literal_text(self):
        _, secret = self._mint(["read"])
        headers = self._bearer(secret)
        with self.app.app_context():
            get_db().execute("UPDATE devices SET friendly_name='Étage 50%_Straße İ', blocked_at=1")
            get_db().execute("UPDATE devices SET channel='preview' WHERE id=2")
            get_db().commit()
        for state, channel, query in (
            ("", "preview", ""), ("blocked", "preview", "ÉTAGE 50%_"),
            ("blocked", "preview", "STRASSE"), ("blocked", "", "i̇"),
            ("blocked", "stable", "7D57F5B0"), ("blocked", "stable", "0.3.0"),
            ("online", "stable", "0.3.0"), ("BLOCKED", "", ""), ("", "unknown", ""),
        ):
            with self.subTest(state=state, channel=channel, query=query):
                params = {"state": state, "channel": channel}
                rows = self.client.get("/admin/api/devices", headers=headers, query_string=params).json["devices"]
                expected = [row for row in rows if any(
                    query.lower() in row[key].lower() for key in ("friendly_name", "installation_id", "firmware_version")
                )]
                response = self.client.post(
                    "/admin/api/devices/filtered", headers=headers, json={**params, "query": query, "limit": 1}
                )
                self.assertEqual(response.json, {"devices": expected[:1], "total_matching": len(expected)})

    def test_filtered_page_requires_read_bearer_and_strict_body(self):
        path = "/admin/api/devices/filtered"
        body = {"query": "", "state": "online", "channel": "", "limit": 5}
        self.assertEqual(self.client.post(path, json=body).status_code, 401)
        csrf = self._login_session()
        self.assertEqual(self.client.post(path, json=body, headers=csrf).status_code, 403)
        _, denied = self._mint(["releases:sync"])
        self.assertEqual(self.client.post(path, json=body, headers=self._bearer(denied)).status_code, 403)
        _, secret = self._mint(["read"])
        for invalid in (
            {"query": None}, {"state": 1}, {"channel": []}, {"channel": "\ud800"},
            {"state": " "}, {"extra": 1},
            {"limit": True}, {"limit": "5"}, {"limit": 0}, {"limit": 201},
        ):
            with self.subTest(invalid=invalid):
                response = self.client.post(path, json={**body, **invalid}, headers=self._bearer(secret))
                self.assertEqual(response.status_code, 400)

    def test_search_counts_before_limiting_large_inventory(self):
        _, secret = self._mint(["read"])
        with self.app.app_context():
            conn = get_db()
            conn.executemany(
                "INSERT INTO devices(installation_id,credential_hash,hardware,management_protocol,"
                "first_seen,last_seen,firmware_version,timezone,friendly_name) "
                "VALUES(?,'synthetic','tc001',1,0,?,'1.0.0','UTC',?)",
                ((f"00000000-0000-4000-8000-{i:012}", i, f"Desk {i:05}") for i in range(9998)),
            )
            conn.commit()
        response = self.client.post(
            "/admin/api/devices/search", headers=self._bearer(secret), json={"query": "desk 0000", "limit": 5}
        )
        self.assertEqual(response.json["total_matching"], 10)
        self.assertEqual([d["id"] for d in response.json["devices"]], [12, 11, 10, 9, 8])
        self.assertNotIn("credential_hash", response.text)

        mixed = self.client.post(
            "/admin/api/devices/filtered", headers=self._bearer(secret),
            json={"query": "desk 0000", "state": "dormant", "channel": "stable", "limit": 5},
        )
        self.assertEqual(mixed.json, response.json)

    def test_search_requires_read_token_and_valid_body(self):
        path = "/admin/api/devices/search"
        body = {"query": "desk", "limit": 5}
        self.assertEqual(self.client.post(path, json=body).status_code, 401)
        csrf = self._login_session()
        self.assertEqual(self.client.post(path, json=body, headers=csrf).status_code, 403)
        self.assertEqual(self.client.post(path, json=body, headers=self._bearer("invalid")).status_code, 401)
        _, denied = self._mint(["releases:sync"])
        self.assertEqual(self.client.post(path, json=body, headers=self._bearer(denied)).status_code, 403)
        _, secret = self._mint(["read"])
        for invalid in (
            {"query": " "}, {"query": 42}, {"limit": True}, {"limit": "5"},
            {"limit": 0}, {"limit": 201}, {"channel": "stable"},
        ):
            with self.subTest(invalid=invalid):
                response = self.client.post(path, json={**body, **invalid}, headers=self._bearer(secret))
                self.assertEqual(response.status_code, 400)

    def test_candidate_scope_enforces_dev_clock_allowlist_and_blocks_stable(self):
        _rec, secret = self._mint(
            ["read", "rollouts:candidate"],
            label="dev-candidate",
            candidate_devices=[DEV_CLOCK_UUID],
        )
        headers = self._bearer(secret)

        # Non-allowlisted clock is rejected with 403.
        denied_clock = self.client.post(
            "/admin/api/rollouts",
            json={"release_id": 1, "kind": "candidate", "installation_ids": [OTHER_CLOCK_UUID]},
            headers=headers,
        )
        self.assertEqual(denied_clock.status_code, 403)
        self.assertEqual(denied_clock.get_json()["error"]["code"], "candidate_device_not_allowed")

        # Mixed allowlisted + non-allowlisted is also rejected.
        mixed = self.client.post(
            "/admin/api/rollouts",
            json={"release_id": 1, "kind": "candidate", "installation_ids": [DEV_CLOCK_UUID, OTHER_CLOCK_UUID]},
            headers=headers,
        )
        self.assertEqual(mixed.status_code, 403)

        # Stable rollout creation is rejected.
        denied_stable = self.client.post(
            "/admin/api/rollouts",
            json={"release_id": 2, "kind": "stable", "percentage": 10},
            headers=headers,
        )
        self.assertEqual(denied_stable.status_code, 403)
        self.assertEqual(denied_stable.get_json()["error"]["code"], "insufficient_scope")

        # Allowlisted dev clock succeeds and records token actor in audit log.
        created = self.client.post(
            "/admin/api/rollouts",
            json={"release_id": 1, "kind": "candidate", "installation_ids": [DEV_CLOCK_UUID]},
            headers=headers,
        )
        self.assertEqual(created.status_code, 201, created.text)
        rollout_id = created.get_json()["rollout"]["id"]
        self.assertEqual(created.get_json()["rollout"]["administrator"], "cdemeke:token:dev-candidate")

        # Can pause, resume, retry, and finish the allowlisted candidate rollout.
        self.assertEqual(
            self.client.patch(f"/admin/api/rollouts/{rollout_id}", json={"paused": True}, headers=headers).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(f"/admin/api/rollouts/{rollout_id}/finish-candidate", json={}, headers=headers).status_code,
            200,
        )

        # Create a candidate rollout on OTHER_CLOCK_UUID via interactive session; token cannot touch it.
        with self.app.app_context():
            other_rollout = rollouts.create(
                get_db(),
                {"release_id": 1, "kind": "candidate", "installation_ids": [OTHER_CLOCK_UUID]},
                "cdemeke",
            )
            stable_rollout = rollouts.create(
                get_db(),
                {"release_id": 2, "kind": "stable", "percentage": 10},
                "cdemeke",
            )
        self.assertEqual(
            self.client.post(
                f"/admin/api/rollouts/{other_rollout['id']}/finish-candidate", json={}, headers=headers
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.patch(
                f"/admin/api/rollouts/{stable_rollout['id']}", json={"percentage": 50}, headers=headers
            ).status_code,
            403,
        )

    def test_stable_scope_and_sync_scope(self):
        _rec, secret = self._mint(["read", "releases:sync", "rollouts:stable"], label="stable-ops")
        headers = self._bearer(secret)

        with patch("fleet.sugarfleet.admin.synchronize", return_value={"imported": 1, "unchanged": 0, "errors": []}) as mock_sync:
            sync_resp = self.client.post("/admin/api/releases/sync", json={}, headers=headers)
            self.assertEqual(sync_resp.status_code, 200)
            self.assertEqual(mock_sync.call_args[0][2], "cdemeke:token:stable-ops")

        created = self.client.post(
            "/admin/api/rollouts",
            json={"release_id": 2, "kind": "stable", "percentage": 10},
            headers=headers,
        )
        self.assertEqual(created.status_code, 201, created.text)
        rid = created.get_json()["rollout"]["id"]
        expanded = self.client.patch(
            f"/admin/api/rollouts/{rid}",
            json={"percentage": 100},
            headers=headers,
        )
        self.assertEqual(expanded.status_code, 200)
        self.assertEqual(expanded.get_json()["rollout"]["percentage"], 100)

        # Stable-only token still cannot create a candidate rollout.
        self.assertEqual(
            self.client.post(
                "/admin/api/rollouts",
                json={"release_id": 1, "kind": "candidate", "installation_ids": [DEV_CLOCK_UUID]},
                headers=headers,
            ).status_code,
            403,
        )

    def test_session_only_routes_always_reject_even_full_scope_bearer_token(self):
        _rec, secret = self._mint(
            ["read", "releases:sync", "rollouts:candidate", "rollouts:stable"],
            label="all-scopes",
            candidate_devices=[DEV_CLOCK_UUID],
        )
        headers = self._bearer(secret)
        for method, path, body in (
            ("PATCH", "/admin/api/devices/1", {"friendly_name": "Hacked"}),
            ("POST", "/admin/api/devices/1/commands", {"type": "config_patch", "payload": {"brightness": 100}}),
            ("POST", "/admin/api/devices/1/state", {"state": "blocked"}),
            ("POST", "/admin/api/releases/import", {"manifest": {}, "manifest_url": "https://example.invalid/m.json"}),
            ("POST", "/admin/api/cleanup", {}),
            ("GET", "/admin/api/tokens", None),
            ("POST", "/admin/api/tokens", {"label": "escalate", "scopes": ["read"]}),
            ("POST", "/admin/api/tokens/000000000000/revoke", {}),
        ):
            resp = self.client.open(path, method=method, json=body, headers=headers)
            self.assertEqual(resp.status_code, 403, f"{method} {path}: {resp.text}")
            self.assertEqual(resp.get_json()["error"]["code"], "session_auth_required")

    def test_revocation_expiration_allowlist_and_rate_limiting(self):
        rec, secret = self._mint(["read"], label="temp-token")
        headers = self._bearer(secret)
        self.assertEqual(self.client.get("/admin/api/overview", headers=headers).status_code, 200)

        # Revoke via interactive browser session.
        csrf = self._login_session()
        revoked = self.client.post(f"/admin/api/tokens/{rec['id']}/revoke", json={}, headers=csrf)
        self.assertEqual(revoked.status_code, 200)
        self.assertFalse(revoked.get_json()["token"]["active"])
        self.assertEqual(self.client.get("/admin/api/overview", headers=headers).status_code, 401)

        # Expired token is rejected.
        _exp_rec, exp_secret = self._mint(["read"], label="expired", expires_in_days=1, now=1_000_000)
        self.assertEqual(self.client.get("/admin/api/overview", headers=self._bearer(exp_secret)).status_code, 401)

        # Owner removed from allowlist invalidates active token immediately.
        _ok_rec, ok_secret = self._mint(["read"], label="owner-check")
        self.app.config["GITHUB_ALLOWLIST"] = "someone-else"
        self.assertEqual(self.client.get("/admin/api/overview", headers=self._bearer(ok_secret)).status_code, 401)

        # Rate limiter blocks repeated invalid attempts per IP.
        limited_app = self._make_app(admin_tokens_enabled=True, max_failures=3)
        limited_client = limited_app.test_client()
        bad_headers = {"Authorization": "Bearer scfleet_deadbeefcafe_" + "B" * 43}
        for _ in range(3):
            self.assertEqual(limited_client.get("/admin/api/overview", headers=bad_headers).status_code, 401)
        blocked = limited_client.get("/admin/api/overview", headers=bad_headers)
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(blocked.get_json()["error"]["code"], "admin_token_rate_limited")


if __name__ == "__main__":
    unittest.main()
