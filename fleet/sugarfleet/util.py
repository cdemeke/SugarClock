import json
import re
import time
import uuid

from flask import jsonify, request

SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class ApiError(ValueError):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def error_response(error):
    response = jsonify(error={"code": error.code, "message": error.message})
    if error.status in (429, 503):
        response.headers["Retry-After"] = "60"
    return response, error.status


def json_body():
    if not request.is_json:
        raise ApiError("json_required", "content type must be application/json", 415)
    value = request.get_json(silent=True)
    if not isinstance(value, dict):
        raise ApiError("invalid_json", "request body must be a JSON object")
    return value


def require_fields(value, fields):
    missing = sorted(set(fields) - set(value))
    if missing:
        raise ApiError("missing_field", "missing required field: " + missing[0])


def valid_uuid(value):
    try:
        return str(uuid.UUID(value)) == value.lower()
    except (AttributeError, ValueError):
        return False


def json_text(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


def now_epoch():
    return int(time.time())


def effective_idle_checkin_seconds(config):
    active = int(config["DEVICE_CHECKIN_SECONDS"])
    idle = int(config.get("DEVICE_IDLE_CHECKIN_SECONDS", 0) or 0)
    return max(active, idle)


def online_window_seconds(expected_checkin_seconds=300):
    return max(10 * 60, int(expected_checkin_seconds) * 2)


def delayed_window_seconds(expected_checkin_seconds=300):
    return max(30 * 60, int(expected_checkin_seconds) * 4)


def connectivity_state(
    last_seen, retired_at=None, now=None, expected_checkin_seconds=300
):
    if retired_at is not None:
        return "retired"
    age = (now if now is not None else now_epoch()) - last_seen
    if age < online_window_seconds(expected_checkin_seconds):
        return "online"
    if age < delayed_window_seconds(expected_checkin_seconds):
        return "delayed"
    if age < 30 * 24 * 60 * 60:
        return "offline"
    return "dormant"
