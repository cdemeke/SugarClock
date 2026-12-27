"""HTTPS client and local credential storage for SugarClock Fleet API tokens."""

from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import re
import ssl
import stat
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_BASE_URL = "https://fleet.sugarclock.com"
DEFAULT_PROFILE = "prod"
KEYCHAIN_SERVICE = "sugarclock-fleet-mcp"
PROFILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
TOKEN_FORMAT_RE = re.compile(r"^scfleet_[a-f0-9]{12}_[A-Za-z0-9_-]{43}$")
MAX_RESPONSE_BYTES = 4 * 1024 * 1024


class FleetClientError(RuntimeError):
    """Error raised when communicating with SugarClock Fleet or loading credentials."""

    def __init__(self, message: str, *, status_code: int | None = None, code: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code


def validate_device_rows(
    devices: object, *, state: str | None = None, channel: str | None = None
) -> None:
    """Reject malformed rows before summarizing or matching a legacy response."""
    if not isinstance(devices, list):
        raise FleetClientError("Invalid Fleet device list")
    seen = set()
    for item in devices:
        if (
            not isinstance(item, dict)
            or type(item.get("id")) is not int
            or item["id"] <= 0
            or item["id"] in seen
            or (state and item.get("connectivity") != state)
            or (channel and item.get("channel") != channel)
            or any(
                item.get(field) is not None and not isinstance(item[field], str)
                for field in ("friendly_name", "installation_id", "firmware_version")
            )
        ):
            raise FleetClientError("Invalid Fleet device search response")
        seen.add(item["id"])


def validate_profile(profile: str) -> str:
    if not isinstance(profile, str) or not PROFILE_RE.fullmatch(profile):
        raise FleetClientError(
            "Profile name must be 1-64 characters (letters, numbers, dots, hyphens, underscores)."
        )
    return profile


def validate_token_format(token: str) -> str:
    cleaned = token.strip() if isinstance(token, str) else ""
    if not TOKEN_FORMAT_RE.fullmatch(cleaned):
        raise FleetClientError(
            "Invalid Fleet API token format (expected scfleet_<12-hex-id>_<secret>)."
        )
    return cleaned


def validate_base_url(base_url: str) -> str:
    if not isinstance(base_url, str) or not base_url.strip():
        raise FleetClientError("Fleet base URL is required.")
    parsed = urllib.parse.urlparse(base_url.strip())
    if parsed.username is not None or parsed.password is not None:
        raise FleetClientError("Fleet base URL must not contain embedded credentials.")
    host = (parsed.hostname or "").lower()
    if not host:
        raise FleetClientError("Fleet base URL must include a hostname.")
    if parsed.scheme == "https":
        pass
    elif parsed.scheme == "http" and host in {"127.0.0.1", "localhost", "::1"}:
        pass
    else:
        raise FleetClientError(
            "Fleet base URL must use https:// (plain http:// is only allowed for localhost/127.0.0.1)."
        )
    if parsed.query or parsed.fragment:
        raise FleetClientError("Fleet base URL must not contain query or fragment components.")
    return base_url.strip().rstrip("/")


def default_token_file(profile: str = DEFAULT_PROFILE) -> Path:
    validate_profile(profile)
    return Path.home() / ".config" / "sugarclock-fleet" / f"{profile}.token"


def _read_private_token_file(path: Path) -> str:
    if not path.is_file():
        raise FleetClientError(
            f"Fleet API token file not found: {path}. "
            f"Run 'python3 -m fleet.mcp_server login' to store a token."
        )
    if os.name == "posix":
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & 0o077:
            raise FleetClientError(
                f"Refusing to read token file {path} with permissions {oct(mode)}; "
                f"run 'chmod 600 {path}'."
            )
    return validate_token_format(path.read_text(encoding="utf-8"))


def _write_private_token_file(
    path: Path, token: str, *, restrict_parent: bool = False
) -> None:
    parent_existed = path.parent.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "posix" and restrict_parent and not parent_existed:
        try:
            path.parent.chmod(0o700)
        except OSError:
            pass
    if os.name == "posix":
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(token + "\n")
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
    else:
        path.write_text(token + "\n", encoding="utf-8")


def _keychain_quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def load_token(
    *,
    profile: str = DEFAULT_PROFILE,
    token_file: str | Path | None = None,
    keychain_service: str = KEYCHAIN_SERVICE,
) -> str:
    validate_profile(profile)
    explicit_file = token_file or os.environ.get("FLEET_API_TOKEN_FILE")
    if explicit_file:
        return _read_private_token_file(Path(explicit_file).expanduser())

    if sys.platform == "darwin":
        result = subprocess.run(
            [
                "security",
                "find-generic-password",
                "-s",
                keychain_service,
                "-a",
                profile,
                "-w",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if result.returncode == 0 and result.stdout.strip():
            return validate_token_format(result.stdout)
        fallback = default_token_file(profile)
        if fallback.is_file():
            return _read_private_token_file(fallback)
        raise FleetClientError(
            f"No Fleet API token found in macOS Keychain for profile '{profile}'. "
            f"Run: python3 -m fleet.mcp_server login --profile {profile}"
        )

    return _read_private_token_file(default_token_file(profile))


def save_token(
    token: str,
    *,
    profile: str = DEFAULT_PROFILE,
    token_file: str | Path | None = None,
    keychain_service: str = KEYCHAIN_SERVICE,
) -> str:
    validate_profile(profile)
    cleaned = validate_token_format(token)
    explicit_file = token_file or os.environ.get("FLEET_API_TOKEN_FILE")
    if explicit_file:
        target = Path(explicit_file).expanduser()
        _write_private_token_file(target, cleaned, restrict_parent=False)
        return str(target)

    if sys.platform == "darwin":
        # Use `security -i` so the secret token is passed via stdin rather than argv.
        command = (
            f"add-generic-password -U "
            f"-s {_keychain_quote(keychain_service)} "
            f"-a {_keychain_quote(profile)} "
            f"-w {_keychain_quote(cleaned)}\n"
        )
        result = subprocess.run(
            ["security", "-i"],
            input=command,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if result.returncode != 0:
            raise FleetClientError(
                f"Failed to save token to macOS Keychain: {(result.stderr or '').strip() or 'unknown error'}"
            )
        return f"macOS Keychain (service={keychain_service}, account={profile})"

    target = default_token_file(profile)
    _write_private_token_file(target, cleaned, restrict_parent=True)
    return str(target)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url, code, "Unexpected redirect from Fleet API", headers, fp
        )


class FleetClient:
    """Thin HTTPS JSON client for SugarClock Fleet's /admin/api/* endpoints."""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: float = 20.0,
        ssl_context: ssl.SSLContext | None = None,
    ):
        self.base_url = validate_base_url(base_url)
        self._token = validate_token_format(token)
        self.timeout = timeout
        context = ssl_context or ssl.create_default_context()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=context),
            _NoRedirectHandler(),
        )

    def _scrub(self, text: str) -> str:
        return text.replace(self._token, "[REDACTED]") if self._token in text else text

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        body: dict | None = None,
    ) -> dict:
        if not path.startswith("/admin/api/"):
            raise FleetClientError(f"Refusing non-API path: {path}")
        url = self.base_url + path
        if params:
            filtered = {k: v for k, v in params.items() if v is not None and v != ""}
            if filtered:
                url += "?" + urllib.parse.urlencode(filtered)
        headers = {
            "Accept": "application/json",
            "User-Agent": "SugarClock-Fleet-MCP/1",
            "Authorization": f"Bearer {self._token}",
        }
        data = None
        if body is not None:
            data = json.dumps(body, separators=(",", ":")).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read(MAX_RESPONSE_BYTES + 1)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise FleetClientError("Fleet API response exceeded size limit")
                return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail_code = None
            detail_msg = f"HTTP {exc.code}"
            try:
                raw_err = exc.read(65536).decode("utf-8", errors="replace")
                parsed = json.loads(raw_err)
                if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict):
                    detail_code = parsed["error"].get("code")
                    detail_msg = parsed["error"].get("message") or detail_msg
            except (OSError, http.client.HTTPException):
                # An interrupted error body is not a missing-route signal.
                detail_code = "incomplete_error_response"
            except Exception:
                pass
            raise FleetClientError(
                self._scrub(f"Fleet API error ({exc.code}): {detail_msg}"),
                status_code=exc.code,
                code=detail_code,
            ) from None
        except urllib.error.URLError as exc:
            raise FleetClientError(
                self._scrub(f"Failed to connect to Fleet API at {self.base_url}: {exc.reason}")
            ) from None
        except (OSError, ValueError, http.client.HTTPException) as exc:
            raise FleetClientError(
                self._scrub(f"Fleet API request failed: {exc}")
            ) from None

    def overview(self) -> dict:
        return self.request("GET", "/admin/api/overview")

    def list_recent_devices(self, limit: int) -> dict:
        return self.request(
            "GET", "/admin/api/devices", params={"recent_limit": str(limit)}
        )

    def search_devices(
        self, query: str, limit: int, *, state: str | None = None, channel: str | None = None
    ) -> dict | None:
        """Return a matching page, or None when the server lacks the search route."""
        path = "/admin/api/devices/search"
        body = {"query": query, "limit": limit}
        if state or channel:
            # Query-only servers reject extra fields, so use a distinct route
            # that they can signal as missing without masking a validation error.
            path = "/admin/api/devices/filtered"
            body.update(state=state or "", channel=channel or "")
        try:
            page = self.request("POST", path, body=body)
        except FleetClientError as exc:
            if exc.status_code == 404 and exc.code is None:
                return None
            raise
        # A partial or malformed page must not quietly undercount the fleet.
        if (
            not isinstance(page, dict)
            or type(page.get("total_matching")) is not int
            or page["total_matching"] < 0
            or not isinstance(page.get("devices"), list)
            or len(page["devices"]) != min(limit, page["total_matching"])
        ):
            raise FleetClientError("Invalid Fleet device search response")
        validate_device_rows(page["devices"], state=state, channel=channel)
        return page

    def list_devices(
        self, *, state: str | None = None, channel: str | None = None
    ) -> dict:
        return self.request(
            "GET", "/admin/api/devices", params={"state": state or "", "channel": channel or ""}
        )

    def get_device(self, device_id: int) -> dict:
        if type(device_id) is not int or device_id <= 0:
            raise FleetClientError("device_id must be a positive integer")
        return self.request("GET", f"/admin/api/devices/{device_id}")

    def list_releases(self) -> dict:
        return self.request("GET", "/admin/api/releases")

    def list_rollouts(self) -> dict:
        return self.request("GET", "/admin/api/rollouts")

    def get_rollout(self, rollout_id: int) -> dict:
        if type(rollout_id) is not int or rollout_id <= 0:
            raise FleetClientError("rollout_id must be a positive integer")
        return self.request("GET", f"/admin/api/rollouts/{rollout_id}")

    def sync_releases(self) -> dict:
        return self.request("POST", "/admin/api/releases/sync", body={})

    def create_rollout(
        self,
        *,
        release_id: int,
        kind: str,
        installation_ids: list[str] | None = None,
        percentage: int | None = None,
    ) -> dict:
        payload: dict = {"release_id": release_id, "kind": kind}
        if installation_ids is not None:
            payload["installation_ids"] = installation_ids
        if percentage is not None:
            payload["percentage"] = percentage
        return self.request("POST", "/admin/api/rollouts", body=payload)

    def update_rollout(
        self,
        rollout_id: int,
        *,
        percentage: int | None = None,
        paused: bool | None = None,
    ) -> dict:
        if type(rollout_id) is not int or rollout_id <= 0:
            raise FleetClientError("rollout_id must be a positive integer")
        payload: dict = {}
        if percentage is not None:
            payload["percentage"] = percentage
        if paused is not None:
            payload["paused"] = paused
        if not payload:
            raise FleetClientError("Provide percentage and/or paused to update a rollout")
        return self.request("PATCH", f"/admin/api/rollouts/{rollout_id}", body=payload)

    def retry_rollout(self, rollout_id: int, *, candidate_only: bool = False) -> dict:
        if type(rollout_id) is not int or rollout_id <= 0:
            raise FleetClientError("rollout_id must be a positive integer")
        payload = {"candidate_only": True} if candidate_only else {}
        return self.request("POST", f"/admin/api/rollouts/{rollout_id}/retry", body=payload)

    def finish_candidate(self, rollout_id: int) -> dict:
        if type(rollout_id) is not int or rollout_id <= 0:
            raise FleetClientError("rollout_id must be a positive integer")
        return self.request(
            "POST", f"/admin/api/rollouts/{rollout_id}/finish-candidate", body={}
        )
