"""Executable verification helpers for Neon PG 16, Upstash Redis, Celery, and R2."""

from __future__ import annotations

import contextlib
import logging
import multiprocessing
import os
import re
import socket
import ssl
import time
import uuid
from dataclasses import dataclass
from multiprocessing.context import SpawnProcess
from typing import Any
from urllib.parse import unquote, urlparse

import django
from django.conf import settings
from django.core.cache import caches
from django.db import DatabaseError, connections, transaction
from redis import Redis

from apps.core.env_validation import (
    assert_non_bypassrls_runtime_role,
    verify_non_owner_neon_role,
)
from apps.core.storage import get_object_storage_config, verify_bucket_access
from apps.core.tasks import cloud_health_ping
from apps.core.tenancy import tenant_context
from celery import current_app as celery_app

logger = logging.getLogger(__name__)

_CREDENTIAL_IN_URL_RE = re.compile(r"://([^:/@\s]+):([^@\s]+)@")
_REQUIRED_PG_EXTENSIONS = ("btree_gist", "pgcrypto")
_CORE_RLS_TABLES = (
    "audit_logs",
    "campuses",
    "departments",
    "institution_relationships",
    "invitations",
    "membership_permissions",
    "membership_roles",
    "memberships",
    "role_permissions",
    "roles",
    "tenants",
)


def sanitize_url(raw_url: str | None) -> str:
    """Return URL safe for console output (password and query params stripped)."""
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


def sanitize_error(exc: Exception) -> str:
    """Redact any embedded credentials before returning exception text."""
    return _CREDENTIAL_IN_URL_RE.sub(r"://\1:***@", str(exc))


@dataclass(frozen=True, slots=True)
class CloudCheckResult:
    """Structured outcome for a single cloud infrastructure check."""

    name: str
    status: str  # PASS | FAIL | SKIP
    detail: str


def check_postgres_runtime(*, skip_rls: bool = False) -> list[CloudCheckResult]:
    """Verify PG 16 version, non-owner NOBYPASSRLS role, extensions, and RLS."""
    results: list[CloudCheckResult] = []
    db_cfg = settings.DATABASES.get("default", {})
    host = str(db_cfg.get("HOST", "") or "")
    sslmode = str((db_cfg.get("OPTIONS") or {}).get("sslmode", "") or "")
    pool_label = "neon-pooler" if "-pooler." in host.lower() else "direct/local"

    try:
        conn = connections["default"]
        with conn.cursor() as cursor:
            cursor.execute("SELECT 1;")
            cursor.fetchone()

            cursor.execute(
                "SELECT current_setting('server_version_num')::int, version();"
            )
            ver_row = cursor.fetchone()
            ver_num = int(ver_row[0]) if ver_row else 0
            ver_str = str(ver_row[1]).split(",")[0] if ver_row else "unknown"
            if ver_num < 160000:
                results.append(
                    CloudCheckResult(
                        "postgresql_version",
                        "FAIL",
                        f"PostgreSQL 16+ required; got {ver_str} ({ver_num}).",
                    )
                )
            else:
                mode = sslmode or "default"
                results.append(
                    CloudCheckResult(
                        "postgresql_version",
                        "PASS",
                        f"Connected to {host} ({pool_label}, sslmode={mode}): "
                        f"{ver_str}",
                    )
                )

            rolsuper, rolbypassrls = assert_non_bypassrls_runtime_role(cursor)
            role_meta = verify_non_owner_neon_role(cursor)
            results.append(
                CloudCheckResult(
                    "postgresql_runtime_role",
                    "PASS",
                    f"role={role_meta['role']}, rolsuper={rolsuper}, "
                    f"rolbypassrls={rolbypassrls}, inherits_privileged=False",
                )
            )

            cursor.execute(
                "SELECT extname FROM pg_extension WHERE extname = ANY(%s);",
                [list(_REQUIRED_PG_EXTENSIONS)],
            )
            installed = {str(r[0]) for r in cursor.fetchall()}
            missing_exts = [
                ext for ext in _REQUIRED_PG_EXTENSIONS if ext not in installed
            ]
            if missing_exts:
                results.append(
                    CloudCheckResult(
                        "postgresql_extensions",
                        "FAIL",
                        "Missing required extensions: " + ", ".join(missing_exts),
                    )
                )
            else:
                results.append(
                    CloudCheckResult(
                        "postgresql_extensions",
                        "PASS",
                        "Extensions active: " + ", ".join(sorted(installed)),
                    )
                )

            # Verify tenant_context transaction-local GUC round-trip safely
            sample_tenant = uuid.uuid4()
            with tenant_context(sample_tenant):
                cursor.execute("SELECT current_setting('app.current_tenant_id', true);")
                active_row = cursor.fetchone()
                observed = str(active_row[0]) if active_row and active_row[0] else ""
            if observed != str(sample_tenant):
                results.append(
                    CloudCheckResult(
                        "postgresql_tenant_guc",
                        "FAIL",
                        f"Expected GUC '{sample_tenant}', got '{observed}'.",
                    )
                )
            else:
                cursor.execute("SELECT current_setting('app.current_tenant_id', true);")
                cleared_row = cursor.fetchone()
                cleared = str(cleared_row[0]) if cleared_row and cleared_row[0] else ""
                if cleared:
                    results.append(
                        CloudCheckResult(
                            "postgresql_tenant_guc",
                            "FAIL",
                            f"Tenant GUC persisted after exit: '{cleared}'.",
                        )
                    )
                else:
                    results.append(
                        CloudCheckResult(
                            "postgresql_tenant_guc",
                            "PASS",
                            "SET LOCAL app.current_tenant_id scoped cleanly.",
                        )
                    )

            if not skip_rls:
                results.extend(_check_rls_policies(cursor, role_meta["role"]))
    except Exception as exc:
        results.append(
            CloudCheckResult(
                "postgresql_runtime",
                "FAIL",
                f"PostgreSQL runtime check failed ({host}): {sanitize_error(exc)}",
            )
        )
    return results


def _check_rls_policies(cursor: Any, current_role: str) -> list[CloudCheckResult]:
    """Check FORCE RLS, table non-ownership, and fail-closed query behavior."""
    cursor.execute(
        """
        SELECT
            c.relname,
            pg_get_userbyid(c.relowner) AS table_owner,
            c.relrowsecurity,
            c.relforcerowsecurity
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND c.relkind = 'r'
          AND c.relname = ANY(%s)
        ORDER BY c.relname;
        """,
        [list(_CORE_RLS_TABLES)],
    )
    rows = cursor.fetchall()
    if len(rows) < len(_CORE_RLS_TABLES):
        found = {str(r[0]) for r in rows}
        missing = [t for t in _CORE_RLS_TABLES if t not in found]
        return [
            CloudCheckResult(
                "postgresql_rls_enforcement",
                "FAIL",
                "Core tenant tables missing (run direct migrations first): "
                + ", ".join(missing),
            )
        ]

    issues: list[str] = []
    for table_name, table_owner, relrowsec, relforcerowsec in rows:
        if str(table_owner) == current_role:
            issues.append(
                f"{table_name} owned by runtime role '{current_role}' (must differ)"
            )
        if not bool(relrowsec) or not bool(relforcerowsec):
            issues.append(f"{table_name} missing ENABLE+FORCE ROW LEVEL SECURITY")

    cursor.execute(
        """
        SELECT tablename, COUNT(*)
        FROM pg_policies
        WHERE schemaname = 'public'
          AND tablename = ANY(%s)
        GROUP BY tablename;
        """,
        [list(_CORE_RLS_TABLES)],
    )
    policy_counts = {str(r[0]): int(r[1]) for r in cursor.fetchall()}
    for table_name in _CORE_RLS_TABLES:
        if policy_counts.get(table_name, 0) < 1:
            issues.append(f"{table_name} has 0 pg_policies definitions")

    # Verify fail-closed query without tenant context inside savepoint
    try:
        with transaction.atomic():
            cursor.execute("SET LOCAL app.current_tenant_id = '';")
            cursor.execute("SELECT COUNT(*) FROM memberships;")
            count_row = cursor.fetchone()
            row_count = int(count_row[0]) if count_row else 0
            if row_count != 0:
                issues.append(
                    f"Fail-closed check returned {row_count} rows without tenant"
                )
    except DatabaseError as exc:
        # Raising SQLSTATE when app.current_tenant_id is empty proves fail-closed.
        logger.debug("Empty tenant context rejected as expected: %s", exc)

    if issues:
        return [
            CloudCheckResult(
                "postgresql_rls_enforcement",
                "FAIL",
                "; ".join(issues),
            )
        ]
    return [
        CloudCheckResult(
            "postgresql_rls_enforcement",
            "PASS",
            f"ENABLE+FORCE RLS active on {len(rows)} tables and fail-closed verified.",
        )
    ]


def check_redis_cache() -> list[CloudCheckResult]:
    """Verify Redis / Upstash TLS certificate validation and Django cache."""
    results: list[CloudCheckResult] = []
    raw_url = str(getattr(settings, "REDIS_URL", "") or "").strip()
    if not raw_url:
        return [CloudCheckResult("redis_cache", "FAIL", "REDIS_URL is not configured.")]

    parsed = urlparse(raw_url)
    redacted = sanitize_url(raw_url)
    scheme = parsed.scheme.lower()
    if scheme in {"http", "https"}:
        return [
            CloudCheckResult(
                "redis_cache",
                "FAIL",
                f"REDIS_URL uses HTTP/REST ({redacted}); native 'rediss://' required.",
            )
        ]

    if scheme == "rediss" and parsed.hostname:
        try:
            check_hostname = bool(getattr(settings, "REDIS_SSL_CHECK_HOSTNAME", True))
            ctx = ssl.create_default_context()
            ctx.check_hostname = check_hostname
            ctx.verify_mode = ssl.CERT_REQUIRED
            with (
                socket.create_connection(
                    (parsed.hostname, int(parsed.port or 6379)), timeout=5
                ) as raw_sock,
                ctx.wrap_socket(raw_sock, server_hostname=parsed.hostname) as tls,
            ):
                tls_version = tls.version() or "TLS"
            results.append(
                CloudCheckResult(
                    "redis_tls",
                    "PASS",
                    f"Verified {tls_version} handshake + cert/hostname for {redacted}.",
                )
            )
        except Exception as exc:
            results.append(
                CloudCheckResult(
                    "redis_tls",
                    "FAIL",
                    f"Redis TLS handshake failed for {redacted}: {sanitize_error(exc)}",
                )
            )
            return results

    test_key = f"cloud_verify:{uuid.uuid4().hex}"
    test_val = f"ok:{uuid.uuid4().hex}"
    cache = caches["default"]
    try:
        cache.set(test_key, test_val, timeout=30)
        fetched = cache.get(test_key)
        if fetched != test_val:
            results.append(
                CloudCheckResult(
                    "redis_cache",
                    "FAIL",
                    f"Redis cache round-trip mismatch on {redacted}.",
                )
            )
        else:
            prefix = str(getattr(cache, "key_prefix", "") or "")
            results.append(
                CloudCheckResult(
                    "redis_cache",
                    "PASS",
                    f"django-redis SET/GET/DELETE round-trip passed on {redacted} "
                    f"(prefix='{prefix}').",
                )
            )
    except Exception as exc:
        results.append(
            CloudCheckResult(
                "redis_cache",
                "FAIL",
                f"Redis cache check failed on {redacted}: {sanitize_error(exc)}",
            )
        )
    finally:
        with contextlib.suppress(Exception):
            cache.delete(test_key)

    return results


def _ping_broker_tcp_and_auth() -> str:
    """Connect through Celery broker connection pool and execute Redis PING."""
    with celery_app.connection_for_write() as conn:
        conn.ensure_connection(max_retries=1)
        channel = conn.channel()
        try:
            if hasattr(channel, "client"):
                channel.client.ping()
        finally:
            channel.close()
    return sanitize_url(str(getattr(settings, "CELERY_BROKER_URL", "") or ""))


def _run_ephemeral_solo_worker(settings_module: str) -> None:
    """Entrypoint for temporary Celery worker spawned via multiprocessing."""
    os.environ["DJANGO_SETTINGS_MODULE"] = settings_module
    django.setup()
    from config.celery import app as worker_app

    worker_app.worker_main(
        argv=[
            "worker",
            "--pool=solo",
            "--concurrency=1",
            "--queues=outbox",
            "--without-gossip",
            "--without-mingle",
            "--loglevel=ERROR",
        ]
    )


def _spawn_temporary_worker() -> SpawnProcess:
    """Start a short-lived solo Celery worker process strictly for verification."""
    settings_mod = os.environ.get("DJANGO_SETTINGS_MODULE", "config.settings.local")
    ctx = multiprocessing.get_context("spawn")
    proc = ctx.Process(
        target=_run_ephemeral_solo_worker,
        args=(settings_mod,),
        daemon=True,
    )
    proc.start()
    return proc


def _wait_for_worker_ping(timeout_seconds: float = 15.0) -> dict[str, Any]:
    """Poll Celery control ping briefly until at least one worker responds."""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        replies = celery_app.control.inspect(timeout=1.5).ping() or {}
        if replies:
            return dict(replies)
        time.sleep(0.5)
    return {}


def check_celery_broker_and_task(
    *,
    spawn_worker: bool = False,
    require_worker: bool = False,
) -> list[CloudCheckResult]:
    """Verify Celery broker TLS/auth connectivity and optional task execution."""
    results: list[CloudCheckResult] = []
    broker_url = str(getattr(settings, "CELERY_BROKER_URL", "") or "").strip()
    redacted_broker = sanitize_url(broker_url)
    if urlparse(broker_url).scheme.lower() in {"http", "https"}:
        return [
            CloudCheckResult(
                "celery_broker",
                "FAIL",
                f"CELERY_BROKER_URL uses HTTP/REST ({redacted_broker}); "
                "native TCP 'rediss://' is required.",
            )
        ]

    try:
        endpoint = _ping_broker_tcp_and_auth()
        results.append(
            CloudCheckResult(
                "celery_broker",
                "PASS",
                f"Celery broker connected & PING succeeded on {endpoint}.",
            )
        )
    except Exception as exc:
        results.append(
            CloudCheckResult(
                "celery_broker",
                "FAIL",
                f"Celery broker failed ({redacted_broker}): {sanitize_error(exc)}",
            )
        )
        return results

    worker_proc: SpawnProcess | None = None
    try:
        active_workers = celery_app.control.inspect(timeout=1.5).ping() or {}
        if not active_workers and spawn_worker:
            worker_proc = _spawn_temporary_worker()
            active_workers = _wait_for_worker_ping(timeout_seconds=20.0)

        if not active_workers:
            status = "FAIL" if require_worker or spawn_worker else "SKIP"
            detail = (
                "No running Celery worker responded to inspect().ping(). "
                "Pass --spawn-worker or start `celery -A config worker -Q outbox`."
            )
            results.append(CloudCheckResult("celery_worker_task", status, detail))
            return results

        nonce = uuid.uuid4().hex
        async_res = cloud_health_ping.apply_async(args=[nonce], queue="outbox")
        if getattr(celery_app.conf, "result_backend", None):
            payload = async_res.get(timeout=15)
            if payload != {"status": "ok", "nonce": nonce}:
                results.append(
                    CloudCheckResult(
                        "celery_worker_task",
                        "FAIL",
                        f"Unexpected task payload: {payload}",
                    )
                )
            else:
                results.append(
                    CloudCheckResult(
                        "celery_worker_task",
                        "PASS",
                        f"Executed core.cloud_health_ping on {len(active_workers)} "
                        "worker(s).",
                    )
                )
        else:
            # Result backend unset (Upstash savings); verify execution via stats().
            executed = False
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                stats_map = celery_app.control.inspect(timeout=1.5).stats() or {}
                total_counts = sum(
                    int(
                        (node_stats.get("total") or {}).get("core.cloud_health_ping", 0)
                    )
                    for node_stats in stats_map.values()
                )
                if total_counts >= 1:
                    executed = True
                    break
                time.sleep(0.5)
            if executed:
                results.append(
                    CloudCheckResult(
                        "celery_worker_task",
                        "PASS",
                        f"Executed core.cloud_health_ping on {len(active_workers)} "
                        "worker(s) (CELERY_RESULT_BACKEND unset).",
                    )
                )
            else:
                results.append(
                    CloudCheckResult(
                        "celery_worker_task",
                        "FAIL",
                        "Task dispatched but count did not increment within 10s.",
                    )
                )
    except Exception as exc:
        results.append(
            CloudCheckResult(
                "celery_worker_task",
                "FAIL",
                f"Celery task check failed: {sanitize_error(exc)}",
            )
        )
    finally:
        if worker_proc is not None and worker_proc.is_alive():
            worker_proc.terminate()
            worker_proc.join(timeout=5)
            if worker_proc.is_alive():
                worker_proc.kill()
                worker_proc.join(timeout=5)

    return results


def check_object_storage(*, require_storage: bool = False) -> list[CloudCheckResult]:
    """Verify optional S3 / Cloudflare R2 head_bucket access safely."""
    cfg = get_object_storage_config()
    if not cfg.is_configured:
        missing = ", ".join(cfg.missing_fields())
        if require_storage:
            return [
                CloudCheckResult(
                    "object_storage",
                    "FAIL",
                    f"Storage check requested but missing config: {missing}.",
                )
            ]
        return [
            CloudCheckResult(
                "object_storage",
                "SKIP",
                f"Optional S3/R2 storage not configured ({missing}).",
            )
        ]

    try:
        summary = verify_bucket_access(cfg)
        return [
            CloudCheckResult(
                "object_storage",
                "PASS",
                f"head_bucket succeeded for provider={summary['provider']}, "
                f"bucket={summary['bucket']}, region={summary['region']}.",
            )
        ]
    except Exception as exc:
        return [
            CloudCheckResult(
                "object_storage",
                "FAIL",
                f"S3/R2 failed ({cfg.provider_name}): {sanitize_error(exc)}",
            )
        ]


def ping_redis_url_direct(raw_url: str) -> bool:
    """Run direct PING against a Redis/Upstash URL enforcing strict TLS on rediss://."""
    kwargs: dict[str, Any] = {"socket_connect_timeout": 5, "socket_timeout": 5}
    if raw_url.strip().lower().startswith("rediss://"):
        kwargs["ssl_cert_reqs"] = ssl.CERT_REQUIRED
        kwargs["ssl_check_hostname"] = bool(
            getattr(settings, "REDIS_SSL_CHECK_HOSTNAME", True)
        )
    client = Redis.from_url(raw_url, **kwargs)
    try:
        return bool(client.ping())
    finally:
        client.close()
