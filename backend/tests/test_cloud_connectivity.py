"""Live managed cloud connectivity tests (Neon PG 16, Upstash Redis, Celery, R2).

Skips cleanly with WAITING_FOR_CREDENTIALS when cloud credentials are not configured.
Execute explicitly with:
    LABOPS_RUN_CLOUD_TESTS=true python -m pytest -m cloud_live -rs
"""

from __future__ import annotations

import os
import uuid
from typing import Any
from urllib.parse import urlparse

import pytest
from django.conf import settings
from django.db import connections
from django.db.migrations.executor import MigrationExecutor

from apps.core.cloud_checks import (
    _check_rls_policies,
    check_celery_broker_and_task,
    check_redis_cache,
    sanitize_error,
)
from apps.core.env_validation import (
    assert_non_bypassrls_runtime_role,
    verify_non_owner_neon_role,
)
from apps.core.storage import get_object_storage_config, verify_bucket_access
from apps.core.tenancy import tenant_context
from config.settings._env import get_env_bool, is_local_host


def _require_live_cloud_flag() -> None:
    if not get_env_bool("LABOPS_RUN_CLOUD_TESTS", default=False):
        pytest.skip(
            "WAITING_FOR_CREDENTIALS: Set LABOPS_RUN_CLOUD_TESTS=true with managed "
            "backend/.env (or exported DATABASE_URL / REDIS_URL) for cloud_live."
        )


def _require_remote_postgres() -> None:
    _require_live_cloud_flag()
    db_cfg = settings.DATABASES.get("default", {})
    host = str(db_cfg.get("HOST", "") or "").strip()
    if not host or is_local_host(host):
        pytest.skip(
            "WAITING_FOR_CREDENTIALS: Remote Neon DATABASE_URL not configured cleanly."
        )


def _require_remote_redis() -> str:
    _require_live_cloud_flag()
    redis_url = str(getattr(settings, "REDIS_URL", "") or "").strip()
    host = urlparse(redis_url).hostname or ""
    if not redis_url or is_local_host(host):
        pytest.skip(
            "WAITING_FOR_CREDENTIALS: Remote Upstash rediss:// REDIS_URL absent."
        )
    return redis_url


@pytest.mark.cloud_live
def test_live_neon_postgres_version_extensions_and_non_owner_role(
    django_db_blocker: Any,
) -> None:
    _require_remote_postgres()
    with django_db_blocker.unblock():
        conn = connections["default"]
        with conn.cursor() as cursor:
            cursor.execute("SELECT current_setting('server_version_num')::int;")
            ver_row = cursor.fetchone()
            assert ver_row is not None and int(ver_row[0]) >= 160000

            rolsuper, rolbypassrls = assert_non_bypassrls_runtime_role(cursor)
            assert rolsuper is False
            assert rolbypassrls is False
            role_meta = verify_non_owner_neon_role(cursor)
            assert role_meta["inherits_privileged_role"] is False

            cursor.execute(
                "SELECT extname FROM pg_extension "
                "WHERE extname IN ('btree_gist', 'pgcrypto');"
            )
            exts = {str(r[0]) for r in cursor.fetchall()}
            assert exts == {"btree_gist", "pgcrypto"}


@pytest.mark.cloud_live
def test_live_neon_rls_and_tenant_context_isolation(
    django_db_blocker: Any,
) -> None:
    _require_remote_postgres()
    sample_tenant = uuid.uuid4()
    with django_db_blocker.unblock():
        conn = connections["default"]
        with conn.cursor() as cursor:
            with tenant_context(sample_tenant):
                cursor.execute("SELECT current_setting('app.current_tenant_id', true);")
                active = cursor.fetchone()
                assert active is not None and active[0] == str(sample_tenant)

            cursor.execute("SELECT current_setting('app.current_tenant_id', true);")
            cleared = cursor.fetchone()
            assert not (cleared and cleared[0])

            role_meta = verify_non_owner_neon_role(cursor)
            rls_results = _check_rls_policies(cursor, role_meta["role"])
            assert len(rls_results) == 1
            assert rls_results[0].status == "PASS", rls_results[0].detail


@pytest.mark.cloud_live
def test_live_neon_migrations_applied(
    django_db_blocker: Any,
) -> None:
    _require_remote_postgres()
    with django_db_blocker.unblock():
        executor = MigrationExecutor(connections["default"])
        plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
        assert plan == [], f"Unapplied migrations detected on Neon DB: {plan}"


@pytest.mark.cloud_live
def test_live_upstash_redis_tls_and_django_cache_roundtrip() -> None:
    _require_remote_redis()
    results = check_redis_cache()
    assert results, "Expected Redis/TLS check output."
    for res in results:
        assert res.status == "PASS", f"{res.name}: {res.detail}"


@pytest.mark.cloud_live
def test_live_celery_broker_ping_and_optional_worker() -> None:
    _require_live_cloud_flag()
    broker_url = str(getattr(settings, "CELERY_BROKER_URL", "") or "").strip()
    host = urlparse(broker_url).hostname or ""
    if not broker_url or is_local_host(host):
        pytest.skip(
            "WAITING_FOR_CREDENTIALS: Remote Upstash CELERY_BROKER_URL not configured."
        )

    spawn_worker = get_env_bool("LABOPS_CLOUD_TEST_SPAWN_WORKER", default=False)
    results = check_celery_broker_and_task(
        spawn_worker=spawn_worker,
        require_worker=spawn_worker,
    )
    assert results and results[0].status == "PASS", results[0].detail
    if spawn_worker:
        worker_res = [r for r in results if r.name == "celery_worker_task"]
        assert worker_res and worker_res[0].status == "PASS", worker_res[0].detail


@pytest.mark.cloud_live
def test_live_object_storage_head_bucket() -> None:
    _require_live_cloud_flag()
    cfg = get_object_storage_config()
    if not cfg.is_configured:
        missing = ", ".join(cfg.missing_fields())
        pytest.skip(
            f"WAITING_FOR_CREDENTIALS: Optional S3/R2 not configured ({missing})."
        )
    try:
        summary = verify_bucket_access(cfg)
    except Exception as exc:
        pytest.fail(f"S3/R2 head_bucket failed: {sanitize_error(exc)}")
    assert summary["configured"] == "yes"
    assert summary["bucket"] == os.environ.get("S3_BUCKET_NAME", "").strip()
