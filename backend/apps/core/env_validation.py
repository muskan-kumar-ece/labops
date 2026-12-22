"""Fail-fast startup environment and PostgreSQL role security validation."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlparse

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

if TYPE_CHECKING:
    from sentry_sdk.types import Event, Hint

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "postgres", "pgbouncer"})
_PROHIBITED_RUNTIME_DB_ROLES = frozenset(
    {"postgres", "neondb_owner", "neon_superuser", "labops_migrator"}
)
_WEAK_SSL_CERT_REQS = frozenset({"none", "optional", "cert_none", "cert_optional"})
_TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})


def _is_local_host(host: str | None) -> bool:
    normalized = (host or "").strip().lower()
    return normalized in _LOCAL_HOSTS or normalized.endswith(".internal")


def _is_upstash_host(host: str | None) -> bool:
    normalized = (host or "").strip().lower()
    return normalized == "upstash.io" or normalized.endswith(".upstash.io")


def _parse_redis_endpoint(raw_url: str) -> tuple[str, str, int, int, str]:
    parsed = urlparse(raw_url.strip())
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").strip().lower()
    port = int(parsed.port or 6379)
    raw_db = (parsed.path or "").strip("/")
    db_num = int(raw_db) if raw_db.isdigit() else 0
    ssl_cert_reqs = (
        (parse_qs(parsed.query).get("ssl_cert_reqs") or [""])[0].strip().lower()
    )
    return scheme, host, port, db_num, ssl_cert_reqs


def _validate_database_settings(*, is_strict: bool) -> list[str]:
    """Check PostgreSQL engine, role isolation, pooler rules, and TLS posture."""
    errors: list[str] = []
    default_db = dict(settings.DATABASES.get("default", {}) or {})
    db_engine = str(default_db.get("ENGINE", "") or "")
    if "sqlite" in db_engine.lower():
        errors.append("SQLite is strictly prohibited; PostgreSQL 16+ is required.")

    conn_max_age = int(getattr(settings, "DATABASE_CONN_MAX_AGE", 0))
    if conn_max_age < 0:
        errors.append("DATABASE_CONN_MAX_AGE must be >= 0.")

    is_migration_job = (
        os.environ.get("LABOPS_MIGRATION_JOB", "").strip().lower() in _TRUTHY_VALUES
    )
    db_user = str(default_db.get("USER", "") or "").strip()
    db_host = str(default_db.get("HOST", "") or "").strip()
    db_options = dict(default_db.get("OPTIONS") or {})
    sslmode = str(db_options.get("sslmode", "") or "").strip().lower()

    if not is_migration_job and db_user.lower() in _PROHIBITED_RUNTIME_DB_ROLES:
        errors.append(
            f"Runtime DB user '{db_user}' is prohibited; use a non-owner, "
            "NOBYPASSRLS role (e.g., labops_app)."
        )

    if is_migration_job and "-pooler." in db_host.lower():
        errors.append(
            "Migration jobs must use a direct unpooled endpoint "
            "(DATABASE_URL_UNPOOLED), not a '-pooler.' host."
        )

    if db_host and not _is_local_host(db_host):
        if is_strict and sslmode not in {"require", "verify-ca", "verify-full"}:
            errors.append(
                "Remote PostgreSQL in staging/production requires "
                "sslmode='require', 'verify-ca', or 'verify-full'."
            )
        elif sslmode in {"disable", "allow"}:
            errors.append(
                f"Insecure sslmode='{sslmode}' is prohibited for remote "
                f"PostgreSQL host '{db_host}'."
            )

    if is_strict and not is_migration_job:
        if os.environ.get("DATABASE_MIGRATOR_USER"):
            errors.append(
                "DATABASE_MIGRATOR_USER must not be present in web/worker environments."
            )
        if os.environ.get("DATABASE_URL_UNPOOLED"):
            errors.append(
                "DATABASE_URL_UNPOOLED must not be present in web/worker environments."
            )

    return errors


def _validate_redis_settings(*, is_strict: bool) -> list[str]:
    """Validate Redis TLS transport, DB 0 rules, and cache/broker isolation."""
    errors: list[str] = []
    redis_url = str(getattr(settings, "REDIS_URL", "") or "").strip()
    broker_url = str(getattr(settings, "CELERY_BROKER_URL", "") or "").strip()
    result_backend = str(getattr(settings, "CELERY_RESULT_BACKEND", "") or "").strip()

    parsed_urls: dict[str, tuple[str, str, int, int, str]] = {}
    for label, raw_url in (
        ("REDIS_URL", redis_url),
        ("CELERY_BROKER_URL", broker_url),
        ("CELERY_RESULT_BACKEND", result_backend),
    ):
        if not raw_url:
            continue
        scheme, host, port, db_num, ssl_cert_reqs = _parse_redis_endpoint(raw_url)
        parsed_urls[label] = (scheme, host, port, db_num, ssl_cert_reqs)

        if scheme in {"http", "https"}:
            errors.append(
                f"{label} must use native Redis TCP ('rediss://' or 'redis://'), "
                f"not HTTP/REST '{scheme}://'."
            )
            continue
        if scheme not in {"redis", "rediss"}:
            errors.append(
                f"{label} has unsupported scheme '{scheme}'; "
                "expected 'rediss://' or 'redis://'."
            )
            continue

        if ssl_cert_reqs in _WEAK_SSL_CERT_REQS:
            errors.append(
                f"{label} must not disable TLS certificate verification "
                f"(ssl_cert_reqs={ssl_cert_reqs})."
            )

        if _is_upstash_host(host) and db_num != 0:
            errors.append(
                f"{label} targets Upstash host '{host}' with unsupported "
                f"DB '/{db_num}'; Upstash only supports logical database 0."
            )

        if (
            host
            and not _is_local_host(host)
            and scheme == "redis"
            and (is_strict or _is_upstash_host(host))
        ):
            errors.append(
                f"{label} must use 'rediss://' TLS for remote Redis host '{host}'."
            )

    cache_meta = parsed_urls.get("REDIS_URL")
    broker_meta = parsed_urls.get("CELERY_BROKER_URL")
    if (
        redis_url
        and broker_url
        and cache_meta is not None
        and broker_meta is not None
        and cache_meta[0] in {"redis", "rediss"}
        and broker_meta[0] in {"redis", "rediss"}
    ):
        same_exact = redis_url.rstrip("/") == broker_url.rstrip("/")
        same_endpoint_db = (
            bool(cache_meta[1])
            and cache_meta[1] == broker_meta[1]
            and cache_meta[2] == broker_meta[2]
            and cache_meta[3] == broker_meta[3]
        )
        if same_exact or same_endpoint_db:
            allow_shared_upstash_dev = (
                not is_strict and _is_upstash_host(cache_meta[1]) and cache_meta[3] == 0
            )
            if allow_shared_upstash_dev:
                caches_cfg = getattr(settings, "CACHES", {}) or {}
                cache_prefix = str(
                    (caches_cfg.get("default") or {}).get("KEY_PREFIX", "") or ""
                ).strip()
                broker_opts = (
                    getattr(settings, "CELERY_BROKER_TRANSPORT_OPTIONS", {}) or {}
                )
                broker_prefix = str(
                    broker_opts.get("global_keyprefix", "") or ""
                ).strip()
                if (
                    not cache_prefix
                    or not broker_prefix
                    or cache_prefix.rstrip(":") == broker_prefix.rstrip(":")
                ):
                    errors.append(
                        "Shared Upstash DB 0 requires distinct CACHES['default']"
                        "['KEY_PREFIX'] and CELERY_BROKER_TRANSPORT_OPTIONS"
                        "['global_keyprefix']."
                    )
            else:
                errors.append(
                    "CELERY_BROKER_URL must use a separate Redis DB/instance "
                    "from REDIS_URL."
                )

    return errors


def validate_environment(*, strict: bool | None = None) -> None:
    """Validate configuration invariants per ENVIRONMENT_CONFIGURATION.md §5."""
    is_strict = (
        bool(getattr(settings, "LABOPS_STRICT_ENV_VALIDATION", False))
        if strict is None
        else strict
    )

    errors: list[str] = []

    secret_key = str(getattr(settings, "SECRET_KEY", "") or "")
    jwt_key = str(getattr(settings, "JWT_SIGNING_KEY", "") or "")
    jwt_alg = str(getattr(settings, "JWT_SIGNING_ALGORITHM", "HS256") or "HS256")
    samesite = str(getattr(settings, "COOKIE_SAMESITE", "Lax") or "Lax").strip()
    frontend_origin = str(getattr(settings, "FRONTEND_ORIGIN", "") or "").strip()
    qr_public_url = str(getattr(settings, "LABOPS_PUBLIC_APP_URL", "") or "").strip()
    mfa_key = str(getattr(settings, "MFA_ENCRYPTION_KEY", "") or "").strip()

    if jwt_alg not in {"HS256", "HS384", "HS512", "RS256", "ES256"}:
        errors.append("JWT_SIGNING_ALGORITHM must be a supported signing algorithm.")
    if samesite not in {"Lax", "Strict", "None"}:
        errors.append("COOKIE_SAMESITE must be one of Lax, Strict, or None.")

    access_ttl = int(getattr(settings, "AUTH_ACCESS_TOKEN_TTL_MINUTES", 15))
    refresh_ttl = int(getattr(settings, "AUTH_REFRESH_TOKEN_TTL_DAYS", 7))
    grace_days = int(getattr(settings, "DEFAULT_GRACE_PERIOD_DAYS", 15))
    bookable_hours = int(getattr(settings, "LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY", 8))

    if not 5 <= access_ttl <= 60:
        errors.append("AUTH_ACCESS_TOKEN_TTL_MINUTES must be between 5 and 60.")
    if not 1 <= refresh_ttl <= 30:
        errors.append("AUTH_REFRESH_TOKEN_TTL_DAYS must be between 1 and 30.")
    if grace_days < 0:
        errors.append("DEFAULT_GRACE_PERIOD_DAYS must be >= 0.")
    if not 1 <= bookable_hours <= 24:
        errors.append("LABOPS_DEFAULT_BOOKABLE_HOURS_PER_DAY must be between 1 and 24.")

    errors.extend(_validate_database_settings(is_strict=is_strict))
    errors.extend(_validate_redis_settings(is_strict=is_strict))

    if is_strict:
        if bool(getattr(settings, "DEBUG", False)):
            errors.append("DJANGO_DEBUG must be False in staging/production.")
        if not bool(getattr(settings, "COOKIE_SECURE", False)):
            errors.append("COOKIE_SECURE must be True in staging/production.")
        if len(secret_key) < 50:
            errors.append("DJANGO_SECRET_KEY must be at least 50 characters.")
        if len(jwt_key) < 50:
            errors.append("JWT_SIGNING_KEY must be at least 50 characters.")
        if secret_key and jwt_key and secret_key == jwt_key:
            errors.append("JWT_SIGNING_KEY must differ from DJANGO_SECRET_KEY.")

        if not mfa_key or mfa_key == "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=":
            errors.append(
                "MFA_ENCRYPTION_KEY must be configured cleanly in staging/production."
            )
        else:
            try:
                from cryptography.fernet import Fernet

                Fernet(mfa_key.encode("ascii"))
            except Exception:
                errors.append(
                    "MFA_ENCRYPTION_KEY must be a valid URL-safe base64 Fernet key."
                )

        parsed_fe = urlparse(frontend_origin)
        fe_host = (parsed_fe.hostname or "").strip().lower()
        if (
            not frontend_origin
            or parsed_fe.scheme.lower() != "https"
            or not fe_host
            or _is_local_host(fe_host)
        ):
            errors.append(
                "FRONTEND_ORIGIN must be an HTTPS non-local origin in "
                "staging/production."
            )

        if qr_public_url:
            parsed_qr = urlparse(qr_public_url)
            qr_host = (parsed_qr.hostname or "").strip().lower()
            if (
                parsed_qr.scheme.lower() != "https"
                or not qr_host
                or _is_local_host(qr_host)
                or parsed_qr.username is not None
                or parsed_qr.password is not None
                or bool(parsed_qr.query)
                or bool(parsed_qr.fragment)
            ):
                errors.append(
                    "LABOPS_PUBLIC_APP_URL must be an HTTPS non-local URL without "
                    "credentials or query parameters in staging/production."
                )

        allowed_hosts = list(getattr(settings, "ALLOWED_HOSTS", []))
        if not allowed_hosts or "*" in allowed_hosts:
            errors.append(
                "ALLOWED_HOSTS must be explicitly set and must not contain '*'."
            )

    if errors:
        raise ImproperlyConfigured(" ".join(errors))


def assert_non_bypassrls_runtime_role(cursor: Any) -> tuple[bool, bool]:
    """Verify PostgreSQL runtime DB user lacks SUPERUSER and BYPASSRLS (PRC-04-01)."""
    cursor.execute(
        "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user;"
    )
    row = cursor.fetchone()
    if row is None:
        raise ImproperlyConfigured("Could not resolve current PostgreSQL role flags.")
    rolsuper, rolbypassrls = bool(row[0]), bool(row[1])
    if rolsuper or rolbypassrls:
        raise ImproperlyConfigured(
            "SECURITY_VIOLATION: Runtime DB role must have rolsuper=false "
            "and rolbypassrls=false."
        )
    return rolsuper, rolbypassrls


def verify_non_owner_neon_role(cursor: Any) -> dict[str, Any]:
    """Verify runtime DB role is non-owner, NOBYPASSRLS, and free of neon_superuser."""
    cursor.execute(
        """
        SELECT
            current_user,
            r.rolsuper,
            r.rolbypassrls,
            EXISTS (
                SELECT 1
                FROM pg_roles priv
                WHERE priv.rolname IN (
                    'neon_superuser',
                    'neondb_owner',
                    'labops_migrator'
                )
                  AND pg_has_role(r.oid, priv.oid, 'MEMBER')
            ) AS inherits_privileged_role
        FROM pg_roles r
        WHERE r.rolname = current_user;
        """
    )
    row = cursor.fetchone()
    if row is None:
        raise ImproperlyConfigured(
            "Could not resolve current PostgreSQL role metadata."
        )
    role_name = str(row[0])
    rolsuper = bool(row[1])
    rolbypassrls = bool(row[2])
    inherits_privileged = bool(row[3])
    if (
        rolsuper
        or rolbypassrls
        or inherits_privileged
        or role_name.lower() in _PROHIBITED_RUNTIME_DB_ROLES
    ):
        raise ImproperlyConfigured(
            f"SECURITY_VIOLATION: Runtime DB role '{role_name}' must be non-owner, "
            "rolsuper=false, rolbypassrls=false, and must not inherit neon_superuser."
        )
    return {
        "role": role_name,
        "rolsuper": rolsuper,
        "rolbypassrls": rolbypassrls,
        "inherits_privileged_role": inherits_privileged,
    }


def configure_sentry() -> bool:
    """Initialize Sentry safely when SENTRY_DSN is set without PII leakage."""
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if not dsn:
        return False

    import sentry_sdk
    from sentry_sdk.integrations.celery import CeleryIntegration
    from sentry_sdk.integrations.django import DjangoIntegration

    from apps.core.logging import redact_value

    def scrub_event(event: Event, hint: Hint) -> Event | None:
        del hint
        req = event.get("request")
        if isinstance(req, dict):
            headers = req.get("headers")
            if isinstance(headers, dict):
                req["headers"] = redact_value(headers)
            req.pop("cookies", None)
            req.pop("data", None)
        return event

    sentry_sdk.init(
        dsn=dsn,
        integrations=[DjangoIntegration(), CeleryIntegration()],
        send_default_pii=False,
        before_send=scrub_event,
    )
    return True
