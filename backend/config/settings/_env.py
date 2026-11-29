"""Managed cloud URL/env parsers and Django config builders (Neon/Upstash/R2)."""

from __future__ import annotations

import copy
import os
import ssl
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from dotenv import load_dotenv

_LOCAL_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "::1", "postgres", "pgbouncer"})


def get_env_bool(name: str, default: bool = False) -> bool:
    """Parse boolean environment variable safely."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def get_env_int(name: str, default: int) -> int:
    """Parse integer environment variable cleanly."""
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return int(raw.strip())


def get_env_list(name: str, default: list[str] | None = None) -> list[str]:
    """Parse comma-separated environment list cleanly."""
    raw = os.environ.get(name)
    if raw is None:
        return list(default or [])
    return [item.strip() for item in raw.split(",") if item.strip()]


def load_project_dotenv(base_dir: Path) -> bool:
    """Load backend/.env without overriding OS env or polluting offline unit tests."""
    dotenv_path = base_dir / ".env"
    if not dotenv_path.is_file():
        return False
    settings_mod = os.environ.get("DJANGO_SETTINGS_MODULE", "")
    running_cloud_tests = get_env_bool("LABOPS_RUN_CLOUD_TESTS", default=False)
    is_test_run = settings_mod == "config.settings.test" or "pytest" in sys.modules
    if is_test_run and not running_cloud_tests:
        return False
    return bool(load_dotenv(dotenv_path=dotenv_path, override=False))


def is_local_host(host: str | None) -> bool:
    """Return True when hostname resolves strictly to local dev/CI containers."""
    normalized = (host or "").strip().lower()
    return normalized in _LOCAL_HOSTNAMES or normalized.endswith(".internal")


def is_neon_pooler_host(host: str | None) -> bool:
    """Detect Neon transaction-mode PgBouncer endpoint (`-pooler.`)."""
    return "-pooler." in (host or "").strip().lower()


def is_upstash_host(host: str | None) -> bool:
    """Detect Upstash managed Redis hostnames (single logical DB 0 only)."""
    normalized = (host or "").strip().lower()
    return normalized == "upstash.io" or normalized.endswith(".upstash.io")


def redact_url(raw_url: str | None) -> str:
    """Strip password and sensitive query params before diagnostics or logging."""
    if not raw_url:
        return "<unset>"
    try:
        parsed = urlparse(raw_url.strip())
    except ValueError:
        return "<invalid-url>"
    host = parsed.hostname or ""
    port = f":{parsed.port}" if parsed.port else ""
    user = unquote(parsed.username) if parsed.username else ""
    auth = f"{user}:***@" if user or parsed.password is not None else ""
    path = parsed.path or ""
    return f"{parsed.scheme}://{auth}{host}{port}{path}"


@dataclass(frozen=True, slots=True)
class ParsedDatabaseURL:
    """Normalized PostgreSQL connection components parsed from DATABASE_URL."""

    name: str
    user: str
    password: str
    host: str
    port: str
    sslmode: str
    channel_binding: str | None = None


def parse_database_url(
    raw_url: str,
    *,
    default_ssl_mode: str = "prefer",
) -> ParsedDatabaseURL:
    """Parse postgres:// / postgresql:// connection URI into Django DB parameters."""
    cleaned = raw_url.strip()
    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in {"postgres", "postgresql"}:
        raise ValueError(
            f"Unsupported DATABASE_URL scheme '{parsed.scheme}'; "
            "PostgreSQL ('postgresql://') is required."
        )
    host = parsed.hostname or "localhost"
    port = str(parsed.port or 5432)
    name = unquote(parsed.path.lstrip("/")) or "labops_dev"
    user = unquote(parsed.username) if parsed.username else ""
    password = unquote(parsed.password) if parsed.password else ""
    query = parse_qs(parsed.query)
    raw_sslmode = (query.get("sslmode") or [""])[0]
    if raw_sslmode:
        sslmode = raw_sslmode.strip()
    elif not is_local_host(host) and default_ssl_mode in {"", "prefer", "allow"}:
        sslmode = "require"
    else:
        sslmode = default_ssl_mode or "prefer"
    channel_binding = (query.get("channel_binding") or [""])[0]
    return ParsedDatabaseURL(
        name=name,
        user=user,
        password=password,
        host=host,
        port=port,
        sslmode=sslmode,
        channel_binding=channel_binding.strip() if channel_binding else None,
    )


def build_databases_config() -> tuple[dict[str, dict[str, Any]], bool]:
    """Construct separated default (app/migrator) and platform_admin DB configs."""
    is_migration_job = get_env_bool("LABOPS_MIGRATION_JOB", default=False)
    conn_max_age = get_env_int("DATABASE_CONN_MAX_AGE", 0)
    connect_timeout = get_env_int("DATABASE_CONNECT_TIMEOUT", 10)
    default_ssl_mode = os.environ.get("DATABASE_SSL_MODE", "prefer").strip() or "prefer"
    disable_server_cursors = get_env_bool(
        "DATABASE_DISABLE_SERVER_SIDE_CURSORS", default=True
    )

    pooled_url = os.environ.get("DATABASE_URL", "").strip()
    unpooled_url = os.environ.get("DATABASE_URL_UNPOOLED", "").strip()
    admin_url = os.environ.get("DATABASE_ADMIN_URL", "").strip()

    fallback_host = os.environ.get("DATABASE_HOST", "localhost").strip() or "localhost"
    fallback_port = os.environ.get("DATABASE_PORT", "5432").strip() or "5432"
    fallback_name = (
        os.environ.get("DATABASE_NAME", "labops_dev").strip() or "labops_dev"
    )

    app_user_env = os.environ.get("DATABASE_APP_USER", "").strip()
    app_password_env = os.environ.get("DATABASE_APP_PASSWORD", "")
    migrator_user_env = os.environ.get("DATABASE_MIGRATOR_USER", "").strip()
    migrator_password_env = os.environ.get("DATABASE_MIGRATOR_PASSWORD", "")
    admin_user_env = (
        os.environ.get("DATABASE_ADMIN_USER", "").strip() or "labops_platform_admin"
    )
    admin_password_env = os.environ.get("DATABASE_ADMIN_PASSWORD", "")

    def _pg_options(sslmode: str, channel_binding: str | None) -> dict[str, Any]:
        opts: dict[str, Any] = {
            "sslmode": sslmode,
            "connect_timeout": connect_timeout,
            # Keep psycopg3 prepared statements disabled for transaction poolers.
            "prepare_threshold": None,
        }
        if channel_binding:
            opts["channel_binding"] = channel_binding
        return opts

    # 1. Runtime / pooled base coordinates (NEVER falls back to DATABASE_URL_UNPOOLED)
    if pooled_url:
        parsed_runtime = parse_database_url(
            pooled_url, default_ssl_mode=default_ssl_mode
        )
        runtime_name = (
            os.environ.get("DATABASE_NAME", "").strip() or parsed_runtime.name
        )
        runtime_host = parsed_runtime.host
        runtime_port = parsed_runtime.port
        runtime_ssl = (
            os.environ.get("DATABASE_SSL_MODE", "").strip() or parsed_runtime.sslmode
        )
        runtime_cb = parsed_runtime.channel_binding
        runtime_user = app_user_env or parsed_runtime.user or "labops_app"
        runtime_password = (
            app_password_env
            if app_password_env
            else (
                parsed_runtime.password
                if not app_user_env or app_user_env == parsed_runtime.user
                else ""
            )
        )
    else:
        runtime_name = fallback_name
        runtime_host = fallback_host
        runtime_port = fallback_port
        runtime_ssl = (
            "require"
            if not is_local_host(fallback_host)
            and default_ssl_mode in {"prefer", "allow"}
            else default_ssl_mode
        )
        runtime_cb = None
        runtime_user = app_user_env or "labops_app"
        runtime_password = app_password_env

    # 2. Default alias: selects direct migrator strictly when LABOPS_MIGRATION_JOB=true
    if is_migration_job:
        mig_raw_url = unpooled_url or pooled_url
        if mig_raw_url:
            parsed_mig = parse_database_url(
                mig_raw_url, default_ssl_mode=default_ssl_mode
            )
            default_name = (
                os.environ.get("DATABASE_NAME", "").strip() or parsed_mig.name
            )
            default_host = parsed_mig.host
            default_port = parsed_mig.port
            default_ssl = (
                os.environ.get("DATABASE_SSL_MODE", "").strip() or parsed_mig.sslmode
            )
            default_cb = parsed_mig.channel_binding
            default_user = migrator_user_env or parsed_mig.user or runtime_user
            default_password = (
                migrator_password_env
                if migrator_password_env
                else (
                    parsed_mig.password
                    if not migrator_user_env or migrator_user_env == parsed_mig.user
                    else ""
                )
            )
        else:
            default_name = runtime_name
            default_host = runtime_host
            default_port = runtime_port
            default_ssl = runtime_ssl
            default_cb = runtime_cb
            default_user = migrator_user_env or runtime_user
            default_password = (
                migrator_password_env if migrator_user_env else runtime_password
            )
    else:
        default_name = runtime_name
        default_host = runtime_host
        default_port = runtime_port
        default_ssl = runtime_ssl
        default_cb = runtime_cb
        default_user = runtime_user
        default_password = runtime_password

    # 3. Control-plane platform_admin alias (reuses managed host/DB unless overridden)
    if admin_url:
        parsed_admin = parse_database_url(admin_url, default_ssl_mode=default_ssl_mode)
        admin_name = os.environ.get("DATABASE_NAME", "").strip() or parsed_admin.name
        admin_host = parsed_admin.host
        admin_port = parsed_admin.port
        admin_ssl = (
            os.environ.get("DATABASE_SSL_MODE", "").strip() or parsed_admin.sslmode
        )
        admin_cb = parsed_admin.channel_binding
        admin_user = (
            os.environ.get("DATABASE_ADMIN_USER", "").strip()
            or parsed_admin.user
            or "labops_platform_admin"
        )
        admin_password = (
            admin_password_env if admin_password_env else parsed_admin.password
        )
    else:
        admin_name = runtime_name
        admin_host = runtime_host
        admin_port = runtime_port
        admin_ssl = runtime_ssl
        admin_cb = runtime_cb
        admin_user = admin_user_env
        admin_password = admin_password_env

    databases: dict[str, dict[str, Any]] = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": default_name,
            "USER": default_user,
            "PASSWORD": default_password,
            "HOST": default_host,
            "PORT": default_port,
            "CONN_MAX_AGE": conn_max_age,
            "CONN_HEALTH_CHECKS": True,
            "DISABLE_SERVER_SIDE_CURSORS": disable_server_cursors,
            "OPTIONS": _pg_options(default_ssl, default_cb),
        },
        "platform_admin": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": admin_name,
            "USER": admin_user,
            "PASSWORD": admin_password,
            "HOST": admin_host,
            "PORT": admin_port,
            "CONN_MAX_AGE": conn_max_age,
            "CONN_HEALTH_CHECKS": True,
            "DISABLE_SERVER_SIDE_CURSORS": disable_server_cursors,
            "OPTIONS": _pg_options(admin_ssl, admin_cb),
        },
    }
    return databases, is_migration_job


@dataclass(frozen=True, slots=True)
class ParsedRedisURL:
    """Normalized Redis / Upstash TLS endpoint metadata."""

    scheme: str
    host: str
    port: int
    db: int
    ssl_cert_reqs: str | None


def parse_redis_url(raw_url: str) -> ParsedRedisURL:
    """Parse redis:// or rediss:// endpoint details cleanly."""
    parsed = urlparse(raw_url.strip())
    scheme = parsed.scheme.lower()
    host = parsed.hostname or ""
    port = int(parsed.port or 6379)
    raw_db = (parsed.path or "").strip("/")
    db = int(raw_db) if raw_db.isdigit() else 0
    query = parse_qs(parsed.query)
    ssl_cert_reqs = (query.get("ssl_cert_reqs") or [""])[0]
    return ParsedRedisURL(
        scheme=scheme,
        host=host,
        port=port,
        db=db,
        ssl_cert_reqs=ssl_cert_reqs.strip() if ssl_cert_reqs else None,
    )


def build_redis_tls_kwargs(*, check_hostname: bool = True) -> dict[str, Any]:
    """Return strict TLS certificate validation parameters for Upstash/managed Redis."""
    return {
        "ssl_cert_reqs": ssl.CERT_REQUIRED,
        "ssl_check_hostname": check_hostname,
    }


def build_redis_cache_config(
    redis_url: str,
    *,
    key_prefix: str = "labops:v1:cache",
    socket_connect_timeout: int = 5,
    socket_timeout: int = 5,
    check_hostname: bool = True,
) -> dict[str, dict[str, Any]]:
    """Build Django CACHES['default'] using django-redis with optional rediss:// TLS."""
    options: dict[str, Any] = {
        "CLIENT_CLASS": "django_redis.client.DefaultClient",
        "SOCKET_CONNECT_TIMEOUT": socket_connect_timeout,
        "SOCKET_TIMEOUT": socket_timeout,
        "RETRY_ON_TIMEOUT": True,
    }
    if redis_url.strip().lower().startswith("rediss://"):
        options["CONNECTION_POOL_KWARGS"] = build_redis_tls_kwargs(
            check_hostname=check_hostname
        )
    return {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": redis_url,
            "KEY_PREFIX": key_prefix,
            "TIMEOUT": 300,
            "OPTIONS": options,
        }
    }


def configure_shared_test_databases(
    databases: dict[str, dict[str, Any]],
    *,
    test_db_name: str | None = None,
) -> str:
    """Point default and platform_admin at one shared test_ DB preserving roles."""
    default_db = databases["default"]
    admin_db = databases["platform_admin"]

    base_name = str(default_db.get("NAME") or "labops_dev").strip() or "labops_dev"
    resolved_test_name = (
        (test_db_name or "").strip()
        or os.environ.get("DATABASE_TEST_NAME", "").strip()
        or (base_name if base_name.startswith("test_") else f"test_{base_name}")
    )
    if not resolved_test_name.startswith("test_"):
        resolved_test_name = f"test_{resolved_test_name}"

    # Align server coordinates cleanly without modifying separate USER/PASSWORD.
    admin_db["ENGINE"] = default_db["ENGINE"]
    admin_db["NAME"] = base_name
    admin_db["HOST"] = default_db.get("HOST", "localhost")
    admin_db["PORT"] = default_db.get("PORT", "5432")
    admin_db["OPTIONS"] = copy.deepcopy(default_db.get("OPTIONS") or {})

    default_test = {
        "CHARSET": None,
        "COLLATION": None,
        "MIGRATE": True,
        "MIRROR": None,
        **dict(default_db.get("TEST") or {}),
        "NAME": resolved_test_name,
    }
    default_db["TEST"] = default_test

    admin_test = {
        "CHARSET": None,
        "COLLATION": None,
        "MIGRATE": True,
        **dict(admin_db.get("TEST") or {}),
        "MIRROR": None,
        "NAME": resolved_test_name,
    }
    admin_db["TEST"] = admin_test

    return resolved_test_name
