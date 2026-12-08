"""Application factory for the SugarClock fleet service."""

import os
import secrets

from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

from . import admin, auth, db, device, location_worker, telemetry, tokens


def create_app(test_config=None):
    insecure_mode = os.environ.get("FLEET_INSECURE_COOKIES", "") == "1"
    configured_secret = os.environ.get("FLEET_SECRET_KEY")
    supplied_test_secret = bool(test_config and test_config.get("SECRET_KEY"))
    if not configured_secret and not insecure_mode and not supplied_test_secret:
        raise RuntimeError(
            "FLEET_SECRET_KEY is required unless FLEET_INSECURE_COOKIES=1"
        )
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        DATABASE=os.environ.get("FLEET_DATABASE", "/data/sugarfleet.db"),
        SECRET_KEY=configured_secret or secrets.token_hex(32),
        DEVICE_CREDENTIAL_PEPPER=os.environ.get("FLEET_DEVICE_CREDENTIAL_PEPPER", ""),
        GITHUB_CLIENT_ID=os.environ.get("FLEET_GITHUB_CLIENT_ID", ""),
        GITHUB_CLIENT_SECRET=os.environ.get("FLEET_GITHUB_CLIENT_SECRET", ""),
        GITHUB_ALLOWLIST=os.environ.get("FLEET_GITHUB_ALLOWLIST", ""),
        GITHUB_REPOSITORY=os.environ.get(
            "FLEET_GITHUB_REPOSITORY", "cdemeke/SugarClock"
        ),
        GITHUB_API_TOKEN=os.environ.get("FLEET_GITHUB_API_TOKEN", ""),
        PUBLIC_BASE_URL=os.environ.get("FLEET_PUBLIC_BASE_URL", ""),
        DEVICE_CHECKIN_SECONDS=int(
            os.environ.get("FLEET_DEVICE_CHECKIN_SECONDS", "300")
        ),
        DEVICE_IDLE_CHECKIN_SECONDS=int(
            os.environ.get("FLEET_DEVICE_IDLE_CHECKIN_SECONDS", "0")
        ),
        IP_GEOLOCATION_ENABLED=os.environ.get("FLEET_IP_GEOLOCATION_ENABLED", "")
        == "1",
        GEOLOCATION_PROVIDER=os.environ.get("FLEET_GEOLOCATION_PROVIDER", "auto"),
        TRUST_PROXY_HEADERS=os.environ.get("FLEET_TRUST_PROXY_HEADERS", "") == "1",
        IP_GEOLOCATION_REFRESH_SECONDS=int(
            os.environ.get("FLEET_IP_GEOLOCATION_REFRESH_SECONDS", str(7 * 86400))
        ),
        IP_GEOLOCATION_QUEUE_SIZE=int(
            os.environ.get("FLEET_IP_GEOLOCATION_QUEUE_SIZE", "128")
        ),
        TRUSTED_PROXY_HOPS=int(os.environ.get("FLEET_TRUSTED_PROXY_HOPS", "0")),
        ENROLLMENT_MAX_DEVICES=int(os.environ.get("FLEET_MAX_RECORDS", "10000")),
        ENROLLMENT_GLOBAL_RATE_LIMIT=int(
            os.environ.get("FLEET_ENROLLMENT_GLOBAL_RATE_LIMIT", "100")
        ),
        ENROLLMENT_RATE_LIMIT=int(os.environ.get("FLEET_ENROLLMENT_RATE_LIMIT", "10")),
        ENROLLMENT_RATE_WINDOW_SECONDS=int(
            os.environ.get("FLEET_ENROLLMENT_RATE_WINDOW_SECONDS", "60")
        ),
        OTA_PUBLIC_KEYS_DIR=os.environ.get(
            "FLEET_OTA_PUBLIC_KEYS_DIR",
            os.path.abspath(
                os.path.join(os.path.dirname(__file__), "..", "..", "keys")
            ),
        ),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("FLEET_INSECURE_COOKIES", "") != "1",
        MAX_CONTENT_LENGTH=32 * 1024,
        ADMIN_TOKENS_ENABLED=os.environ.get("FLEET_ADMIN_TOKENS_ENABLED", "") == "1",
        ADMIN_TOKEN_MAX_FAILURES=int(
            os.environ.get("FLEET_ADMIN_TOKEN_MAX_FAILURES", "10")
        ),
        ADMIN_TOKEN_RATE_WINDOW_SECONDS=int(
            os.environ.get("FLEET_ADMIN_TOKEN_RATE_WINDOW_SECONDS", "300")
        ),
        MAINTENANCE_WORKER_ENABLED=(
            None
            if "FLEET_MAINTENANCE_WORKER_ENABLED" not in os.environ
            else os.environ["FLEET_MAINTENANCE_WORKER_ENABLED"].strip().lower()
            in {"1", "true", "yes", "on"}
        ),
        MAINTENANCE_INTERVAL_SECONDS=int(
            os.environ.get("FLEET_MAINTENANCE_INTERVAL_SECONDS", "3600")
        ),
        MAINTENANCE_INITIAL_DELAY_SECONDS=float(
            os.environ.get("FLEET_MAINTENANCE_INITIAL_DELAY_SECONDS", "5")
        ),
        HEARTBEAT_COALESCE_SECONDS=(
            None
            if "FLEET_HEARTBEAT_COALESCE_SECONDS" not in os.environ
            else float(os.environ["FLEET_HEARTBEAT_COALESCE_SECONDS"])
        ),
        HEARTBEAT_COALESCE_MAX_BATCH=int(
            os.environ.get("FLEET_HEARTBEAT_COALESCE_MAX_BATCH", "500")
        ),
        OVERVIEW_CACHE_SECONDS=(
            None
            if "FLEET_OVERVIEW_CACHE_SECONDS" not in os.environ
            else float(os.environ["FLEET_OVERVIEW_CACHE_SECONDS"])
        ),
    )
    if test_config:
        app.config.update(test_config)
    if app.config["HEARTBEAT_COALESCE_SECONDS"] is None:
        app.config["HEARTBEAT_COALESCE_SECONDS"] = (
            0.0 if app.config.get("TESTING") else 5.0
        )
    if app.config["OVERVIEW_CACHE_SECONDS"] is None:
        app.config["OVERVIEW_CACHE_SECONDS"] = (
            0.0 if app.config.get("TESTING") else 30.0
        )
    if not app.config["DEVICE_CREDENTIAL_PEPPER"]:
        app.config["DEVICE_CREDENTIAL_PEPPER"] = app.config["SECRET_KEY"]
    if len(app.config["SECRET_KEY"]) < 32:
        raise ValueError("FLEET_SECRET_KEY must contain at least 32 characters")
    if len(app.config["DEVICE_CREDENTIAL_PEPPER"]) < 32:
        raise ValueError(
            "FLEET_DEVICE_CREDENTIAL_PEPPER must contain at least 32 characters"
        )
    for name in (
        "ENROLLMENT_MAX_DEVICES",
        "ENROLLMENT_GLOBAL_RATE_LIMIT",
        "ENROLLMENT_RATE_LIMIT",
        "ENROLLMENT_RATE_WINDOW_SECONDS",
        "ADMIN_TOKEN_MAX_FAILURES",
        "ADMIN_TOKEN_RATE_WINDOW_SECONDS",
    ):
        if app.config[name] <= 0:
            raise ValueError(f"{name} must be positive")
    if not (60 <= int(app.config["DEVICE_CHECKIN_SECONDS"]) <= 43200):
        raise ValueError(
            "FLEET_DEVICE_CHECKIN_SECONDS must be between 60 and 43200"
        )
    if not (0 <= int(app.config["DEVICE_IDLE_CHECKIN_SECONDS"]) <= 43200):
        raise ValueError(
            "FLEET_DEVICE_IDLE_CHECKIN_SECONDS must be between 0 and 43200"
        )
    if app.config["IP_GEOLOCATION_QUEUE_SIZE"] <= 0:
        raise ValueError("FLEET_IP_GEOLOCATION_QUEUE_SIZE must be positive")
    if float(app.config["HEARTBEAT_COALESCE_SECONDS"]) < 0:
        raise ValueError("FLEET_HEARTBEAT_COALESCE_SECONDS must be non-negative")
    if int(app.config["HEARTBEAT_COALESCE_MAX_BATCH"]) <= 0:
        raise ValueError("FLEET_HEARTBEAT_COALESCE_MAX_BATCH must be positive")
    if float(app.config["OVERVIEW_CACHE_SECONDS"]) < 0:
        raise ValueError("FLEET_OVERVIEW_CACHE_SECONDS must be non-negative")
    geolocation_provider = (app.config.get("GEOLOCATION_PROVIDER") or "auto").strip().lower()
    if geolocation_provider not in {"auto", "cloudflare", "ipwho", "off"}:
        raise ValueError(
            "FLEET_GEOLOCATION_PROVIDER must be one of: auto, cloudflare, ipwho, off"
        )
    app.config["GEOLOCATION_PROVIDER"] = geolocation_provider

    trusted_proxy_hops = app.config["TRUSTED_PROXY_HOPS"]
    if trusted_proxy_hops < 0 or trusted_proxy_hops > 3:
        raise ValueError("FLEET_TRUSTED_PROXY_HOPS must be between 0 and 3")
    if trusted_proxy_hops:
        # Trust only the configured number of right-most X-Forwarded-For hops.
        # Never enable this for a service directly reachable without that proxy.
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=trusted_proxy_hops,
            x_proto=trusted_proxy_hops,
            x_host=trusted_proxy_hops,
        )
    if (
        app.config["IP_GEOLOCATION_ENABLED"]
        and geolocation_provider != "off"
        and not app.config.get("TESTING")
    ):
        if geolocation_provider == "cloudflare":
            if not app.config["TRUST_PROXY_HEADERS"]:
                raise ValueError(
                    "Cloudflare geolocation requires FLEET_TRUST_PROXY_HEADERS=1 behind a trusted proxy"
                )
        elif geolocation_provider == "ipwho":
            if not trusted_proxy_hops:
                raise ValueError(
                    "IP geolocation requires FLEET_TRUSTED_PROXY_HOPS behind the production proxy"
                )
        elif not trusted_proxy_hops and not app.config["TRUST_PROXY_HEADERS"]:
            raise ValueError(
                "IP geolocation requires FLEET_TRUSTED_PROXY_HOPS or FLEET_TRUST_PROXY_HEADERS behind the production proxy"
            )

    os.makedirs(os.path.dirname(os.path.abspath(app.config["DATABASE"])), exist_ok=True)
    app.extensions["admin_token_limiter"] = tokens.AuthRateLimiter(
        max_failures=app.config["ADMIN_TOKEN_MAX_FAILURES"],
        window_seconds=app.config["ADMIN_TOKEN_RATE_WINDOW_SECONDS"],
    )
    db.init_app(app)
    auth.init_app(app)
    app.register_blueprint(device.bp)
    app.register_blueprint(admin.bp)

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    @app.errorhandler(413)
    def request_too_large(_error):
        return {
            "error": {
                "code": "request_too_large",
                "message": "request body is too large",
            }
        }, 413

    with app.app_context():
        db.migrate()
    db.init_heartbeat_buffer(app)
    location_worker.init_app(app)
    telemetry.init_maintenance_worker(app)
    return app
