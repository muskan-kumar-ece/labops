"""Fail-closed safety guards ensuring destructive PG tests never hit Neon or prod."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlparse

DISPOSABLE_TEST_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "postgres"})
REQUIRED_TEST_ALIASES = ("default", "platform_admin")
_PROHIBITED_TEST_RUNTIME_USERS = frozenset(
    {"postgres", "neondb_owner", "neon_superuser", "labops_migrator"}
)
_CLOUD_HOST_MARKERS = (
    "neon.tech",
    ".neon.",
    "-pooler.",
    ".rds.amazonaws.com",
    ".supabase.",
    ".render.com",
    ".azure.com",
    ".upstash.io",
)


def _extract_host(raw_url: str) -> str:
    """Return lowercase hostname from database URL, handling invalid input cleanly."""
    cleaned = raw_url.strip()
    if not cleaned:
        return ""
    try:
        return (urlparse(cleaned).hostname or "").strip().lower()
    except ValueError:
        return ""


def _validate_disposable_host(host: str, *, context_label: str) -> None:
    """Fail closed unless hostname strictly matches an approved local test host."""
    normalized = host.strip().lower()
    if not normalized:
        raise RuntimeError(
            f"TEST_DB_SAFETY_VIOLATION: Missing database host for {context_label}."
        )
    if any(marker in normalized for marker in _CLOUD_HOST_MARKERS):
        raise RuntimeError(
            f"TEST_DB_SAFETY_VIOLATION: Managed cloud/Neon host '{normalized}' in "
            f"{context_label} is strictly prohibited for PostgreSQL test suites."
        )
    if "prod" in normalized or "staging" in normalized:
        raise RuntimeError(
            f"TEST_DB_SAFETY_VIOLATION: Staging/production host '{normalized}' in "
            f"{context_label} is strictly prohibited."
        )
    if normalized not in DISPOSABLE_TEST_HOSTS:
        raise RuntimeError(
            f"TEST_DB_SAFETY_VIOLATION: Unapproved host '{normalized}' in "
            f"{context_label}; expected local disposable host in "
            f"{sorted(DISPOSABLE_TEST_HOSTS)}."
        )


def assert_disposable_postgres_test_environment(
    databases: Mapping[str, Mapping[str, Any]] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    check_live_db_name: bool = True,
) -> str:
    """Validate that both test aliases target one local disposable `test_` DB."""
    if databases is None:
        from django.conf import settings

        databases = settings.DATABASES
    env_map = os.environ if env is None else env

    for alias in REQUIRED_TEST_ALIASES:
        if alias not in databases:
            raise RuntimeError(
                f"TEST_DB_SAFETY_VIOLATION: Missing required database alias '{alias}'."
            )

    for env_key in ("DATABASE_URL", "DATABASE_URL_UNPOOLED", "DATABASE_ADMIN_URL"):
        raw_val = str(env_map.get(env_key, "") or "").strip()
        if raw_val:
            env_host = _extract_host(raw_val)
            _validate_disposable_host(env_host, context_label=f"env:{env_key}")

    resolved_test_names: dict[str, str] = {}
    resolved_live_names: dict[str, str] = {}
    hosts_ports: dict[str, tuple[str, str]] = {}
    users: dict[str, str] = {}

    for alias in REQUIRED_TEST_ALIASES:
        cfg = databases[alias]
        engine = str(cfg.get("ENGINE", "") or "").lower()
        if "postgresql" not in engine or "sqlite" in engine:
            raise RuntimeError(
                f"TEST_DB_SAFETY_VIOLATION: Alias '{alias}' must use PostgreSQL "
                f"(got '{engine or '<empty>'}')."
            )

        host = str(cfg.get("HOST", "") or "").strip().lower()
        _validate_disposable_host(host, context_label=f"DATABASES['{alias}']['HOST']")
        port = str(cfg.get("PORT", "") or "5432").strip() or "5432"
        hosts_ports[alias] = (host, port)

        test_cfg = dict(cfg.get("TEST") or {})
        test_name = str(test_cfg.get("NAME", "") or "").strip()
        if not test_name.startswith("test_"):
            raise RuntimeError(
                f"TEST_DB_SAFETY_VIOLATION: DATABASES['{alias}']['TEST']['NAME'] "
                f"must start with 'test_' (got '{test_name or '<empty>'}')."
            )
        resolved_test_names[alias] = test_name

        live_name = str(cfg.get("NAME", "") or "").strip()
        if check_live_db_name:
            if not live_name.startswith("test_"):
                raise RuntimeError(
                    f"TEST_DB_SAFETY_VIOLATION: Active DATABASES['{alias}']['NAME'] "
                    f"must resolve to a 'test_' disposable DB before mutation "
                    f"(got '{live_name or '<empty>'}')."
                )
            resolved_live_names[alias] = live_name

        user = str(cfg.get("USER", "") or "").strip()
        if not user or user.lower() in _PROHIBITED_TEST_RUNTIME_USERS:
            raise RuntimeError(
                f"TEST_DB_SAFETY_VIOLATION: Alias '{alias}' uses prohibited runtime "
                f"user '{user or '<empty>'}'."
            )
        users[alias] = user

    if hosts_ports["default"] != hosts_ports["platform_admin"]:
        raise RuntimeError(
            "TEST_DB_SAFETY_VIOLATION: default and platform_admin must point to the "
            f"same PostgreSQL server ({hosts_ports['default']} != "
            f"{hosts_ports['platform_admin']})."
        )

    if resolved_test_names["default"] != resolved_test_names["platform_admin"]:
        raise RuntimeError(
            "TEST_DB_SAFETY_VIOLATION: default TEST.NAME "
            f"('{resolved_test_names['default']}') != platform_admin TEST.NAME "
            f"('{resolved_test_names['platform_admin']}')."
        )

    if (
        check_live_db_name
        and resolved_live_names["default"] != resolved_live_names["platform_admin"]
    ):
        raise RuntimeError(
            "TEST_DB_SAFETY_VIOLATION: Active DB mismatch between default "
            f"('{resolved_live_names['default']}') and platform_admin "
            f"('{resolved_live_names['platform_admin']}')."
        )

    if users["default"] == users["platform_admin"]:
        raise RuntimeError(
            "TEST_DB_SAFETY_VIOLATION: default and platform_admin must retain "
            f"distinct DB roles (both resolved to '{users['default']}')."
        )

    return resolved_test_names["default"]


def assert_live_connections_are_disposable_test_db(
    conn_map: Mapping[str, Any],
    *,
    expected_test_db_name: str,
) -> tuple[str, str]:
    """Query active DB name and SQL roles on both aliases before any test writes."""
    if not expected_test_db_name.startswith("test_"):
        raise RuntimeError(
            f"TEST_DB_SAFETY_VIOLATION: Expected 'test_' DB, got "
            f"'{expected_test_db_name}'."
        )
    observed_dbs: dict[str, str] = {}
    observed_users: dict[str, str] = {}

    for alias in REQUIRED_TEST_ALIASES:
        with conn_map[alias].cursor() as cursor:
            cursor.execute("SELECT current_database(), current_user;")
            row = cursor.fetchone()
        if row is None:
            raise RuntimeError(
                f"TEST_DB_SAFETY_VIOLATION: Could not resolve live metadata for "
                f"alias '{alias}'."
            )
        db_name, role_name = str(row[0]), str(row[1])
        if not db_name.startswith("test_") or db_name != expected_test_db_name:
            raise RuntimeError(
                f"TEST_DB_SAFETY_VIOLATION: Live connection '{alias}' targets "
                f"'{db_name}' (expected '{expected_test_db_name}')."
            )
        if role_name.lower() in _PROHIBITED_TEST_RUNTIME_USERS:
            raise RuntimeError(
                f"TEST_DB_SAFETY_VIOLATION: Live connection '{alias}' uses "
                f"prohibited SQL role '{role_name}'."
            )
        observed_dbs[alias] = db_name
        observed_users[alias] = role_name

    if observed_dbs["default"] != observed_dbs["platform_admin"]:
        raise RuntimeError(
            "TEST_DB_SAFETY_VIOLATION: Live connections do not share one DB: "
            f"{observed_dbs}."
        )
    if observed_users["default"] == observed_users["platform_admin"]:
        raise RuntimeError(
            "TEST_DB_SAFETY_VIOLATION: Live aliases share SQL role "
            f"'{observed_users['default']}'."
        )
    return observed_users["default"], observed_users["platform_admin"]
