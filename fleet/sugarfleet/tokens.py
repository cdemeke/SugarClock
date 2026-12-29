"""Scoped administrator API tokens (hashed in SQLite) and failed-auth throttling."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import json
import re
import secrets
import threading

from .security import valid_device_credential
from .util import ApiError, json_text, now_epoch

TOKEN_PREFIX = "scfleet"
HASH_DOMAIN = b"sugarclock-admin-token-v1\0"
VALID_SCOPES = (
    "read",
    "releases:sync",
    "releases:report",
    "rollouts:candidate",
    "rollouts:stable",
)
VALID_SCOPE_SET = frozenset(VALID_SCOPES)
TOKEN_ID_RE = re.compile(r"^[a-f0-9]{12}$")
LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,63}$")
UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


@dataclass(frozen=True)
class AuthenticatedToken:
    id: str
    label: str
    owner: str
    scopes: frozenset[str]
    candidate_devices: frozenset[str]

    @property
    def actor(self) -> str:
        return f"{self.owner}:token:{self.label}"


def hash_token_secret(secret: str) -> str:
    digest = hashlib.sha256(HASH_DOMAIN + secret.encode("ascii")).hexdigest()
    return f"sha256${digest}"


def verify_token_secret(secret: str, stored_hash: str) -> bool:
    if not isinstance(secret, str) or not isinstance(stored_hash, str):
        return False
    if not stored_hash.startswith("sha256$") or len(stored_hash) != 7 + 64:
        return False
    try:
        actual = hash_token_secret(secret)
    except UnicodeEncodeError:
        return False
    return hmac.compare_digest(actual, stored_hash)


def generate_token() -> tuple[str, str, str]:
    """Return (token_id, plaintext_token, token_hash)."""
    token_id = secrets.token_hex(6)
    secret = secrets.token_urlsafe(32)
    plaintext = f"{TOKEN_PREFIX}_{token_id}_{secret}"
    return token_id, plaintext, hash_token_secret(secret)


def parse_bearer_token(value: str) -> tuple[str, str] | None:
    if not isinstance(value, str) or not value or len(value) > 128:
        return None
    parts = value.split("_", 2)
    if len(parts) != 3 or parts[0] != TOKEN_PREFIX:
        return None
    token_id, secret = parts[1], parts[2]
    if not TOKEN_ID_RE.fullmatch(token_id):
        return None
    if not valid_device_credential(secret):
        return None
    return token_id, secret


def serialize_token(row, *, now: int | None = None) -> dict:
    current = now_epoch() if now is None else now
    expires_at = row["expires_at"]
    revoked_at = row["revoked_at"]
    expired = expires_at is not None and expires_at <= current
    active = revoked_at is None and not expired
    return {
        "id": row["id"],
        "label": row["label"],
        "owner": row["owner"],
        "scopes": json.loads(row["scopes_json"]),
        "candidate_devices": json.loads(row["candidate_devices_json"]),
        "created_at": row["created_at"],
        "expires_at": expires_at,
        "last_used_at": row["last_used_at"],
        "revoked_at": revoked_at,
        "expired": expired,
        "active": active,
    }


def _normalize_scopes(raw_scopes) -> list[str]:
    if not isinstance(raw_scopes, list) or not raw_scopes:
        raise ApiError("invalid_scopes", "Select at least one valid token scope")
    cleaned = []
    seen = set()
    for item in raw_scopes:
        if not isinstance(item, str) or item not in VALID_SCOPE_SET:
            raise ApiError("invalid_scopes", f"Unsupported token scope: {item!r}")
        if item not in seen:
            seen.add(item)
            cleaned.append(item)
    return cleaned


def _normalize_candidate_devices(raw_devices, scopes: list[str]) -> list[str]:
    if raw_devices is None:
        raw_devices = []
    if not isinstance(raw_devices, list) or len(raw_devices) > 100:
        raise ApiError(
            "invalid_candidate_devices",
            "candidate_devices must be a list of at most 100 installation UUIDs",
        )
    cleaned = []
    seen = set()
    for item in raw_devices:
        if not isinstance(item, str) or not UUID_RE.fullmatch(item.strip()):
            raise ApiError(
                "invalid_candidate_devices",
                "Each candidate device must be a valid installation UUID",
            )
        normalized = item.strip().lower()
        if normalized not in seen:
            seen.add(normalized)
            cleaned.append(normalized)
    if "rollouts:candidate" in scopes and not cleaned:
        raise ApiError(
            "candidate_devices_required",
            "Select at least one allowed test clock for rollouts:candidate",
        )
    if "rollouts:candidate" not in scopes and cleaned:
        raise ApiError(
            "invalid_candidate_devices",
            "candidate_devices may only be set when rollouts:candidate scope is granted",
        )
    return cleaned


def create_token(
    connection,
    *,
    owner: str,
    label: str,
    scopes: list[str],
    candidate_devices: list[str] | None = None,
    expires_in_days: int | None = None,
    now: int | None = None,
) -> tuple[dict, str]:
    if not isinstance(label, str) or not LABEL_RE.fullmatch(label.strip()):
        raise ApiError(
            "invalid_label",
            "label must be 1-64 characters (letters, numbers, spaces, dots, hyphens, underscores)",
        )
    clean_label = label.strip()
    clean_scopes = _normalize_scopes(scopes)
    clean_devices = _normalize_candidate_devices(candidate_devices, clean_scopes)

    current = now_epoch() if now is None else now
    expires_at = None
    if expires_in_days is not None:
        if (
            type(expires_in_days) is not int
            or not 1 <= expires_in_days <= 3650
        ):
            raise ApiError(
                "invalid_expiration",
                "expires_in_days must be an integer between 1 and 3650",
            )
        expires_at = current + expires_in_days * 86400

    token_id, plaintext, token_hash = generate_token()
    connection.execute(
        "INSERT INTO admin_api_tokens "
        "(id, label, owner, token_hash, scopes_json, candidate_devices_json, created_at, expires_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            token_id,
            clean_label,
            owner,
            token_hash,
            json_text(clean_scopes),
            json_text(clean_devices),
            current,
            expires_at,
        ),
    )
    connection.execute(
        "INSERT INTO audit_events (administrator, action, target_device_id, summary_json, created_at, result) "
        "VALUES (?, 'create_admin_token', NULL, ?, ?, 'succeeded')",
        (
            owner,
            json_text(
                {
                    "token_id": token_id,
                    "label": clean_label,
                    "scopes": clean_scopes,
                    "candidate_devices": clean_devices,
                    "expires_at": expires_at,
                }
            ),
            current,
        ),
    )
    connection.commit()
    row = connection.execute(
        "SELECT * FROM admin_api_tokens WHERE id=?", (token_id,)
    ).fetchone()
    return serialize_token(row, now=current), plaintext


def list_tokens(connection, *, now: int | None = None) -> list[dict]:
    current = now_epoch() if now is None else now
    rows = connection.execute(
        "SELECT * FROM admin_api_tokens ORDER BY created_at DESC, id DESC"
    ).fetchall()
    return [serialize_token(row, now=current) for row in rows]


def revoke_token(
    connection, token_id: str, administrator: str, *, now: int | None = None
) -> dict:
    if not isinstance(token_id, str) or not TOKEN_ID_RE.fullmatch(token_id):
        raise ApiError("token_not_found", "API token not found", 404)
    row = connection.execute(
        "SELECT * FROM admin_api_tokens WHERE id=?", (token_id,)
    ).fetchone()
    if not row:
        raise ApiError("token_not_found", "API token not found", 404)
    current = now_epoch() if now is None else now
    if row["revoked_at"] is None:
        connection.execute(
            "UPDATE admin_api_tokens SET revoked_at=? WHERE id=?",
            (current, token_id),
        )
        connection.execute(
            "INSERT INTO audit_events (administrator, action, target_device_id, summary_json, created_at, result) "
            "VALUES (?, 'revoke_admin_token', NULL, ?, ?, 'succeeded')",
            (
                administrator,
                json_text({"token_id": token_id, "label": row["label"]}),
                current,
            ),
        )
        connection.commit()
        row = connection.execute(
            "SELECT * FROM admin_api_tokens WHERE id=?", (token_id,)
        ).fetchone()
    return serialize_token(row, now=current)


def authenticate_token(
    connection, plaintext: str, allowed_owners: set[str], *, now: int | None = None
) -> AuthenticatedToken | None:
    parsed = parse_bearer_token(plaintext)
    if parsed is None:
        return None
    token_id, secret = parsed
    row = connection.execute(
        "SELECT * FROM admin_api_tokens WHERE id=?", (token_id,)
    ).fetchone()
    if not row:
        return None
    current = now_epoch() if now is None else now
    if row["revoked_at"] is not None:
        return None
    if row["expires_at"] is not None and row["expires_at"] <= current:
        return None
    if row["owner"].lower() not in allowed_owners:
        return None
    if not verify_token_secret(secret, row["token_hash"]):
        return None
    if row["last_used_at"] is None or current - row["last_used_at"] >= 60:
        connection.execute(
            "UPDATE admin_api_tokens SET last_used_at=? WHERE id=?",
            (current, token_id),
        )
        connection.commit()
    return AuthenticatedToken(
        id=row["id"],
        label=row["label"],
        owner=row["owner"],
        scopes=frozenset(json.loads(row["scopes_json"])),
        candidate_devices=frozenset(
            item.lower() for item in json.loads(row["candidate_devices_json"])
        ),
    )


class AuthRateLimiter:
    """Bounded per-source sliding-window limiter for failed bearer auth attempts."""

    MAX_SOURCES = 4096

    def __init__(self, *, max_failures: int = 10, window_seconds: int = 300):
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._failures: dict[str, list[int]] = {}

    def _prune_locked(self, source: str, cutoff: int) -> list[int]:
        entries = self._failures.get(source)
        if not entries:
            return []
        recent = [ts for ts in entries if ts > cutoff]
        if recent:
            self._failures[source] = recent
        else:
            self._failures.pop(source, None)
        return recent

    def is_limited(self, source: str, *, now: int | None = None) -> bool:
        current = now_epoch() if now is None else now
        cutoff = current - self.window_seconds
        with self._lock:
            recent = self._prune_locked(source, cutoff)
            return len(recent) >= self.max_failures

    def record_failure(self, source: str, *, now: int | None = None) -> None:
        current = now_epoch() if now is None else now
        cutoff = current - self.window_seconds
        with self._lock:
            recent = self._prune_locked(source, cutoff)
            if source not in self._failures and len(self._failures) >= self.MAX_SOURCES:
                # Evict stale sources first, then oldest entry.
                for key in list(self._failures):
                    self._prune_locked(key, cutoff)
                if len(self._failures) >= self.MAX_SOURCES:
                    oldest_key = min(
                        self._failures, key=lambda key: self._failures[key][-1]
                    )
                    self._failures.pop(oldest_key, None)
            recent.append(current)
            self._failures[source] = recent
