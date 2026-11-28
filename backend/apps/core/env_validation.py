"""Fail-fast startup environment and PostgreSQL role security validation."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

if TYPE_CHECKING:
    from sentry_sdk.types import Event, Hint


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

    access_ttl = int(getattr(settings, "AUTH_ACCESS_TOKEN_TTL_MINUTES", 15))
    refresh_ttl = int(getattr(settings, "AUTH_REFRESH_TOKEN_TTL_DAYS", 7))
    grace_days = int(getattr(settings, "DEFAULT_GRACE_PERIOD_DAYS", 15))
    conn_max_age = int(getattr(settings, "DATABASE_CONN_MAX_AGE", 0))

    if not 5 <= access_ttl <= 60:
        errors.append("AUTH_ACCESS_TOKEN_TTL_MINUTES must be between 5 and 60.")
    if not 1 <= refresh_ttl <= 30:
        errors.append("AUTH_REFRESH_TOKEN_TTL_DAYS must be between 1 and 30.")
    if grace_days < 0:
        errors.append("DEFAULT_GRACE_PERIOD_DAYS must be >= 0.")
    if conn_max_age < 0:
        errors.append("DATABASE_CONN_MAX_AGE must be >= 0.")

    redis_url = str(getattr(settings, "REDIS_URL", "") or "")
    broker_url = str(getattr(settings, "CELERY_BROKER_URL", "") or "")
    if redis_url and broker_url and redis_url.rstrip("/") == broker_url.rstrip("/"):
        errors.append(
            "CELERY_BROKER_URL must use a separate Redis DB/instance from REDIS_URL."
        )

    db_engine = str(settings.DATABASES["default"].get("ENGINE", ""))
    if "sqlite" in db_engine.lower():
        errors.append("SQLite is strictly prohibited; PostgreSQL 16+ is required.")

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

        allowed_hosts = list(getattr(settings, "ALLOWED_HOSTS", []))
        if not allowed_hosts or "*" in allowed_hosts:
            errors.append(
                "ALLOWED_HOSTS must be explicitly set and must not contain '*'."
            )

        is_migration_job = os.environ.get("LABOPS_MIGRATION_JOB", "").lower() == "true"
        if not is_migration_job and os.environ.get("DATABASE_MIGRATOR_USER"):
            errors.append(
                "DATABASE_MIGRATOR_USER must not be present in web/worker environments."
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
