"""Offline unit tests for managed cloud config parsers, TLS/roles, and commands."""

from __future__ import annotations

import ssl
import uuid
from io import StringIO
from unittest.mock import MagicMock, patch

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from rest_framework.test import APIClient

from apps.core.cloud_checks import (
    _CORE_RLS_TABLES,
    CloudCheckResult,
    _check_rls_policies,
    check_celery_broker_and_task,
    check_object_storage,
    check_postgres_runtime,
    check_redis_cache,
    ping_redis_url_direct,
    sanitize_error,
    sanitize_url,
)
from apps.core.env_validation import validate_environment, verify_non_owner_neon_role
from apps.core.storage import (
    ObjectStorageConfig,
    create_s3_client,
    get_object_storage_config,
    verify_bucket_access,
)
from apps.core.tasks import cloud_health_ping
from config.settings._env import (
    build_databases_config,
    build_redis_cache_config,
    is_local_host,
    is_neon_pooler_host,
    is_upstash_host,
    parse_database_url,
    parse_redis_url,
    redact_url,
)


@pytest.mark.unit
def test_parse_database_url_neon_pooler_ssl_and_channel_binding() -> None:
    parsed = parse_database_url(
        "postgresql://labops_app:Sec%40ret123@ep-cool-pooler.us-east-1.aws.neon.tech/neondb"
        "?sslmode=require&channel_binding=require"
    )
    assert parsed.user == "labops_app"
    assert parsed.password == "Sec@ret123"
    assert parsed.host == "ep-cool-pooler.us-east-1.aws.neon.tech"
    assert parsed.port == "5432"
    assert parsed.name == "neondb"
    assert parsed.sslmode == "require"
    assert parsed.channel_binding == "require"
    assert is_neon_pooler_host(parsed.host) is True
    assert is_local_host(parsed.host) is False

    auto_tls = parse_database_url(
        "postgresql://labops_app:pw@ep-direct.us-east-1.aws.neon.tech/neondb",
        default_ssl_mode="prefer",
    )
    assert auto_tls.sslmode == "require"
    assert is_neon_pooler_host(auto_tls.host) is False

    with pytest.raises(ValueError, match="PostgreSQL"):
        parse_database_url("sqlite:///db.sqlite3")


@pytest.mark.unit
def test_build_databases_config_pooled_runtime_vs_unpooled_migrator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in (
        "DATABASE_URL",
        "DATABASE_URL_UNPOOLED",
        "DATABASE_ADMIN_URL",
        "DATABASE_APP_USER",
        "DATABASE_APP_PASSWORD",
        "DATABASE_MIGRATOR_USER",
        "DATABASE_MIGRATOR_PASSWORD",
        "DATABASE_ADMIN_USER",
        "DATABASE_ADMIN_PASSWORD",
        "DATABASE_HOST",
        "DATABASE_NAME",
        "DATABASE_SSL_MODE",
        "DATABASE_CONN_MAX_AGE",
        "LABOPS_MIGRATION_JOB",
    ):
        monkeypatch.delenv(var, raising=False)

    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://labops_app:runtimepw@ep-test-pooler.us-east-1.aws.neon.tech/neondb?sslmode=require",
    )
    monkeypatch.setenv(
        "DATABASE_URL_UNPOOLED",
        "postgresql://labops_migrator:migpw@ep-test.us-east-1.aws.neon.tech/neondb?sslmode=require",
    )

    runtime_dbs, is_mig = build_databases_config()
    assert is_mig is False
    default_db = runtime_dbs["default"]
    assert default_db["HOST"] == "ep-test-pooler.us-east-1.aws.neon.tech"
    assert default_db["USER"] == "labops_app"
    assert default_db["CONN_MAX_AGE"] == 0
    assert default_db["CONN_HEALTH_CHECKS"] is True
    assert default_db["DISABLE_SERVER_SIDE_CURSORS"] is True
    assert default_db["OPTIONS"]["prepare_threshold"] is None
    assert default_db["OPTIONS"]["sslmode"] == "require"

    # Explicit different DATABASE_APP_USER never inherits password from another user
    monkeypatch.setenv("DATABASE_APP_USER", "labops_custom_app")
    overridden_dbs, _ = build_databases_config()
    assert overridden_dbs["default"]["USER"] == "labops_custom_app"
    assert overridden_dbs["default"]["PASSWORD"] == ""

    monkeypatch.delenv("DATABASE_APP_USER")
    monkeypatch.setenv("LABOPS_MIGRATION_JOB", "true")
    monkeypatch.setenv("DATABASE_MIGRATOR_USER", "labops_migrator")
    mig_dbs, is_mig_true = build_databases_config()
    assert is_mig_true is True
    assert mig_dbs["default"]["HOST"] == "ep-test.us-east-1.aws.neon.tech"
    assert mig_dbs["default"]["USER"] == "labops_migrator"


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_user", ["postgres", "neondb_owner", "neon_superuser", "labops_migrator"]
)
def test_validate_environment_blocks_prohibited_runtime_db_roles(
    monkeypatch: pytest.MonkeyPatch,
    bad_user: str,
) -> None:
    monkeypatch.delenv("LABOPS_MIGRATION_JOB", raising=False)
    bad_databases = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": "neondb",
            "USER": bad_user,
            "PASSWORD": "pw",
            "HOST": "ep-demo-pooler.us-east-1.aws.neon.tech",
            "PORT": "5432",
            "OPTIONS": {"sslmode": "require"},
        }
    }
    with (
        override_settings(
            DATABASES=bad_databases,
            REDIS_URL="redis://localhost:6379/0",
            CELERY_BROKER_URL="redis://localhost:6379/1",
        ),
        pytest.raises(ImproperlyConfigured, match="prohibited"),
    ):
        validate_environment(strict=False)


@pytest.mark.unit
def test_validate_environment_blocks_pooler_for_migrations_and_insecure_tls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LABOPS_MIGRATION_JOB", "true")
    pooler_databases = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": "neondb",
            "USER": "labops_migrator",
            "PASSWORD": "pw",
            "HOST": "ep-demo-pooler.us-east-1.aws.neon.tech",
            "PORT": "5432",
            "OPTIONS": {"sslmode": "disable"},
        }
    }
    with override_settings(
        DATABASES=pooler_databases,
        REDIS_URL="redis://localhost:6379/0",
        CELERY_BROKER_URL="redis://localhost:6379/1",
    ):
        with pytest.raises(ImproperlyConfigured) as exc_info:
            validate_environment(strict=False)
        msg = str(exc_info.value)
        assert "DATABASE_URL_UNPOOLED" in msg
        assert "sslmode='disable'" in msg

    monkeypatch.delenv("LABOPS_MIGRATION_JOB")
    monkeypatch.setenv(
        "DATABASE_URL_UNPOOLED", "postgresql://labops_migrator:x@direct/db"
    )
    strict_dbs = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": "neondb",
            "USER": "labops_app",
            "PASSWORD": "pw",
            "HOST": "ep-demo-pooler.us-east-1.aws.neon.tech",
            "PORT": "5432",
            "OPTIONS": {"sslmode": "prefer"},
        }
    }
    with override_settings(
        DEBUG=False,
        COOKIE_SECURE=True,
        SECRET_KEY="a" * 55,
        JWT_SIGNING_KEY="b" * 55,
        ALLOWED_HOSTS=["api.labops.example"],
        DATABASES=strict_dbs,
        REDIS_URL="redis://localhost:6379/0",
        CELERY_BROKER_URL="redis://localhost:6379/1",
    ):
        with pytest.raises(ImproperlyConfigured) as strict_exc:
            validate_environment(strict=True)
        strict_msg = str(strict_exc.value)
        assert "DATABASE_URL_UNPOOLED" in strict_msg
        assert "sslmode='require'" in strict_msg


@pytest.mark.unit
def test_validate_environment_upstash_redis_rules() -> None:
    pg_ok = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": "neondb",
            "USER": "labops_app",
            "PASSWORD": "pw",
            "HOST": "ep-demo-pooler.us-east-1.aws.neon.tech",
            "PORT": "5432",
            "OPTIONS": {"sslmode": "require"},
        }
    }
    upstash_url = "rediss://default:tok@quiet-elk-12345.upstash.io:6379/0"

    # REST URL, weak TLS cert_reqs, non-zero DB, and plain redis:// on Upstash fail
    with override_settings(
        DATABASES=pg_ok,
        REDIS_URL="https://quiet-elk-12345.upstash.io",
        CELERY_BROKER_URL="redis://default:tok@quiet-elk-12345.upstash.io:6379/1?ssl_cert_reqs=none",
    ):
        with pytest.raises(ImproperlyConfigured) as exc_info:
            validate_environment(strict=False)
        msg = str(exc_info.value)
        assert "HTTP/REST" in msg
        assert "ssl_cert_reqs=none" in msg
        assert "logical database 0" in msg
        assert "rediss://" in msg

    # Single shared Upstash DB /0 allowed in non-strict dev when prefixes are distinct
    with override_settings(
        DATABASES=pg_ok,
        REDIS_URL=upstash_url,
        CELERY_BROKER_URL=upstash_url,
        CACHES=build_redis_cache_config(upstash_url, key_prefix="labops:v1:cache"),
        CELERY_BROKER_TRANSPORT_OPTIONS={"global_keyprefix": "labops:v1:celery:"},
    ):
        validate_environment(strict=False)

        # Colliding prefixes on shared DB /0 fail cleanly
        with (
            override_settings(
                CACHES=build_redis_cache_config(upstash_url, key_prefix="same:"),
                CELERY_BROKER_TRANSPORT_OPTIONS={"global_keyprefix": "same:"},
            ),
            pytest.raises(ImproperlyConfigured, match="distinct"),
        ):
            validate_environment(strict=False)

        # Production/staging strict mode requires separate Redis instances
        with (
            override_settings(
                DEBUG=False,
                COOKIE_SECURE=True,
                SECRET_KEY="a" * 55,
                JWT_SIGNING_KEY="b" * 55,
                ALLOWED_HOSTS=["api.labops.example"],
            ),
            pytest.raises(ImproperlyConfigured, match="separate Redis DB/instance"),
        ):
            validate_environment(strict=True)


@pytest.mark.unit
def test_build_redis_cache_and_parse_redis_url() -> None:
    parsed = parse_redis_url("rediss://default:secret@db.upstash.io:6379/0")
    assert parsed.scheme == "rediss"
    assert parsed.host == "db.upstash.io"
    assert parsed.db == 0
    assert is_upstash_host(parsed.host) is True

    tls_cache = build_redis_cache_config("rediss://default:secret@db.upstash.io:6379/0")
    pool_kwargs = tls_cache["default"]["OPTIONS"]["CONNECTION_POOL_KWARGS"]
    assert pool_kwargs["ssl_cert_reqs"] == ssl.CERT_REQUIRED
    assert pool_kwargs["ssl_check_hostname"] is True

    local_cache = build_redis_cache_config("redis://localhost:6379/0")
    assert "CONNECTION_POOL_KWARGS" not in local_cache["default"]["OPTIONS"]


@pytest.mark.unit
def test_object_storage_r2_and_optional_dev_behavior() -> None:
    with override_settings(
        S3_BUCKET_NAME="",
        S3_ENDPOINT_URL="",
        S3_REGION="ap-south-1",
        S3_ACCESS_KEY_ID="",
        S3_SECRET_ACCESS_KEY="",
        S3_ADDRESSING_STYLE="",
        _S3_REGION_EXPLICIT=False,
    ):
        cfg = get_object_storage_config()
        assert cfg.is_configured is False
        assert cfg.missing_fields() == [
            "S3_BUCKET_NAME",
            "S3_ACCESS_KEY_ID",
            "S3_SECRET_ACCESS_KEY",
        ]
        with pytest.raises(
            ImproperlyConfigured, match="Object storage is not configured"
        ):
            create_s3_client(cfg)

    with override_settings(
        S3_BUCKET_NAME="labops-dev-docs",
        S3_ENDPOINT_URL="https://acct123.r2.cloudflarestorage.com",
        S3_REGION="ap-south-1",
        S3_ACCESS_KEY_ID="AKIAEXAMPLE",
        S3_SECRET_ACCESS_KEY="super-secret-value",
        S3_ADDRESSING_STYLE="",
        _S3_REGION_EXPLICIT=False,
    ):
        r2_cfg = get_object_storage_config()
        assert r2_cfg.is_cloudflare_r2 is True
        assert r2_cfg.provider_name == "cloudflare_r2"
        assert r2_cfg.region == "auto"
        assert r2_cfg.addressing_style == "virtual"
        assert r2_cfg.signature_version == "s3v4"
        summary = r2_cfg.redacted_summary()
        assert "super-secret-value" not in str(summary)
        assert "AKIAEXAMPLE" not in str(summary)

        mock_client = MagicMock()
        with patch("apps.core.storage.boto3.client", return_value=mock_client):
            verified = verify_bucket_access(r2_cfg)
        mock_client.head_bucket.assert_called_once_with(Bucket="labops-dev-docs")
        assert verified["provider"] == "cloudflare_r2"

    bad_r2 = ObjectStorageConfig(
        bucket_name="b",
        region="us-east-1",
        endpoint_url="https://acct123.r2.cloudflarestorage.com",
        access_key_id="k",
        secret_access_key="s",
    )
    with pytest.raises(ImproperlyConfigured, match="S3_REGION='auto'"):
        create_s3_client(bad_r2)

    http_r2 = ObjectStorageConfig(
        bucket_name="b",
        region="auto",
        endpoint_url="http://acct123.r2.cloudflarestorage.com",
        access_key_id="k",
        secret_access_key="s",
    )
    with pytest.raises(ImproperlyConfigured, match="HTTPS"):
        create_s3_client(http_r2)


@pytest.mark.unit
def test_redaction_and_verify_non_owner_neon_role() -> None:
    secret_url = "postgresql://labops_app:MegaSecretPassword99@ep-pooler.neon.tech/neondb?sslmode=require&token=abc"
    for fn in (redact_url, sanitize_url):
        out = fn(secret_url)
        assert "MegaSecretPassword99" not in out
        assert "token=abc" not in out
        assert "labops_app:***@" in out

    err_out = sanitize_error(
        RuntimeError(
            "connect failed for rediss://default:TopSecretRedis@x.upstash.io:6379"
        )
    )
    assert "TopSecretRedis" not in err_out
    assert "default:***@" in err_out

    ok_cursor = MagicMock()
    ok_cursor.fetchone.return_value = ("labops_app", False, False, False)
    assert verify_non_owner_neon_role(ok_cursor) == {
        "role": "labops_app",
        "rolsuper": False,
        "rolbypassrls": False,
        "inherits_privileged_role": False,
    }

    bad_cursor = MagicMock()
    bad_cursor.fetchone.return_value = ("labops_app", False, False, True)
    with pytest.raises(ImproperlyConfigured, match="neon_superuser"):
        verify_non_owner_neon_role(bad_cursor)


@pytest.mark.unit
def test_verify_cloud_connections_command_handles_failures_and_success() -> None:
    out = StringIO()
    err = StringIO()
    with (
        patch(
            "apps.core.management.commands.verify_cloud_connections.check_postgres_runtime",
            return_value=[CloudCheckResult("postgresql_version", "PASS", "PG 16.4")],
        ),
        patch(
            "apps.core.management.commands.verify_cloud_connections.check_redis_cache",
            return_value=[CloudCheckResult("redis_cache", "PASS", "OK")],
        ),
        patch(
            "apps.core.management.commands.verify_cloud_connections.check_celery_broker_and_task",
            return_value=[CloudCheckResult("celery_broker", "PASS", "OK")],
        ),
        patch(
            "apps.core.management.commands.verify_cloud_connections.check_object_storage",
            return_value=[CloudCheckResult("object_storage", "SKIP", "Optional")],
        ),
    ):
        call_command("verify_cloud_connections", stdout=out, stderr=err)
    assert "[PASS] postgresql_version" in out.getvalue()
    assert "[SKIP] object_storage" in out.getvalue()

    out_fail = StringIO()
    err_fail = StringIO()
    with (
        patch(
            "apps.core.management.commands.verify_cloud_connections.check_postgres_runtime",
            return_value=[
                CloudCheckResult("postgresql_runtime", "FAIL", "unreachable")
            ],
        ),
        patch(
            "apps.core.management.commands.verify_cloud_connections.check_redis_cache",
            return_value=[],
        ),
        patch(
            "apps.core.management.commands.verify_cloud_connections.check_celery_broker_and_task",
            return_value=[],
        ),
        patch(
            "apps.core.management.commands.verify_cloud_connections.check_object_storage",
            return_value=[],
        ),
        pytest.raises(CommandError, match="1 failed"),
    ):
        call_command("verify_cloud_connections", stdout=out_fail, stderr=err_fail)
    assert "[FAIL] postgresql_runtime" in err_fail.getvalue()

    with override_settings(REDIS_URL="https://default:SecretToken@demo.upstash.io"):
        rest_res = check_redis_cache()
        assert rest_res[0].status == "FAIL"
        assert "SecretToken" not in rest_res[0].detail


@pytest.mark.unit
def test_cloud_checks_postgres_redis_celery_and_storage_mocked() -> None:
    fake_cursor = MagicMock()
    # Queries in check_postgres_runtime + _check_rls_policies:
    # 1. SELECT 1;
    # 2. server_version_num, version
    # 3. assert_non_bypassrls_runtime_role
    # 4. verify_non_owner_neon_role
    # 5. pg_extension
    # 6. tenant_context active GUC
    # 7. cleared GUC
    # 8. pg_class FORCE RLS rows
    # 9. pg_policies counts
    # 10. fail-closed COUNT(*) -> 0
    fixed_uuid = uuid.UUID("11111111-1111-1111-1111-111111111111")
    fake_cursor.fetchone.side_effect = [
        (1,),
        (160004, "PostgreSQL 16.4 on x86_64-pc-linux-gnu"),
        (False, False),
        ("labops_app", False, False, False),
        (str(fixed_uuid),),
        ("",),
        (0,),
    ]
    fake_cursor.fetchall.side_effect = [
        [("btree_gist",), ("pgcrypto",)],
        [(t, "labops_migrator", True, True) for t in _CORE_RLS_TABLES],
        [(t, 2) for t in _CORE_RLS_TABLES],
    ]
    fake_conn = MagicMock()
    fake_conn.cursor.return_value.__enter__.return_value = fake_cursor

    with (
        patch("apps.core.cloud_checks.connections", {"default": fake_conn}),
        patch("apps.core.cloud_checks.uuid.uuid4", return_value=fixed_uuid),
        patch("apps.core.cloud_checks.tenant_context") as mock_ctx,
        patch("apps.core.cloud_checks.transaction.atomic"),
    ):
        mock_ctx.return_value.__enter__.return_value = fixed_uuid
        mock_ctx.return_value.__exit__.return_value = False
        pg_results = check_postgres_runtime(skip_rls=False)

    assert len(pg_results) == 5
    assert all(r.status == "PASS" for r in pg_results)

    # RLS failure when table is missing FORCE RLS or owned by runtime role
    bad_cursor = MagicMock()
    bad_rows = [(t, "labops_migrator", True, True) for t in _CORE_RLS_TABLES]
    bad_rows[0] = (_CORE_RLS_TABLES[0], "labops_app", True, False)
    bad_cursor.fetchall.side_effect = [
        bad_rows,
        [(_CORE_RLS_TABLES[0], 1)],
    ]
    bad_cursor.fetchone.return_value = (2,)
    with patch("apps.core.cloud_checks.transaction.atomic"):
        rls_fail = _check_rls_policies(bad_cursor, "labops_app")
    assert rls_fail[0].status == "FAIL"
    assert "owned by runtime role" in rls_fail[0].detail
    assert "missing ENABLE+FORCE ROW LEVEL SECURITY" in rls_fail[0].detail
    assert "0 pg_policies definitions" in rls_fail[0].detail

    # Redis rediss:// TLS + django-redis roundtrip mocked
    mock_tls_sock = MagicMock()
    mock_tls_sock.version.return_value = "TLSv1.3"
    mock_ctx_obj = MagicMock()
    mock_ctx_obj.wrap_socket.return_value.__enter__.return_value = mock_tls_sock
    store: dict[str, str] = {}
    mock_cache = MagicMock()
    mock_cache.key_prefix = "labops:v1:cache"
    mock_cache.set.side_effect = lambda k, v, timeout=30: store.__setitem__(k, v)
    mock_cache.get.side_effect = lambda k: store.get(k)

    with (
        override_settings(REDIS_URL="rediss://default:pw@demo.upstash.io:6379/0"),
        patch(
            "apps.core.cloud_checks.ssl.create_default_context",
            return_value=mock_ctx_obj,
        ),
        patch("apps.core.cloud_checks.socket.create_connection"),
        patch("apps.core.cloud_checks.caches", {"default": mock_cache}),
    ):
        redis_res = check_redis_cache()
    assert [r.status for r in redis_res] == ["PASS", "PASS"]

    mock_direct_redis = MagicMock()
    mock_direct_redis.ping.return_value = True
    with patch(
        "apps.core.cloud_checks.Redis.from_url", return_value=mock_direct_redis
    ) as m_from:
        assert (
            ping_redis_url_direct("rediss://default:pw@demo.upstash.io:6379/0") is True
        )
    assert m_from.call_args.kwargs["ssl_cert_reqs"] == ssl.CERT_REQUIRED
    assert m_from.call_args.kwargs["ssl_check_hostname"] is True

    # Celery broker + ping task mocked + local task return check
    assert cloud_health_ping("abc") == {"status": "ok", "nonce": "abc"}
    mock_inspect = MagicMock()
    mock_inspect.ping.return_value = {"celery@worker": {"ok": "pong"}}
    mock_inspect.stats.return_value = {
        "celery@worker": {"total": {"core.cloud_health_ping": 1}}
    }
    mock_broker_conn = MagicMock()
    mock_broker_conn.__enter__.return_value = mock_broker_conn
    with (
        override_settings(
            CELERY_BROKER_URL="rediss://default:pw@demo.upstash.io:6379/0"
        ),
        patch(
            "apps.core.cloud_checks.celery_app.connection_for_write",
            return_value=mock_broker_conn,
        ),
        patch(
            "apps.core.cloud_checks.celery_app.control.inspect",
            return_value=mock_inspect,
        ),
        patch("apps.core.cloud_checks.cloud_health_ping.apply_async"),
    ):
        celery_res = check_celery_broker_and_task(
            spawn_worker=False, require_worker=False
        )
    assert [r.status for r in celery_res] == ["PASS", "PASS"]

    # Object storage check skip/fail when unconfigured
    with override_settings(
        S3_BUCKET_NAME="", S3_ACCESS_KEY_ID="", S3_SECRET_ACCESS_KEY=""
    ):
        assert check_object_storage(require_storage=False)[0].status == "SKIP"
        assert check_object_storage(require_storage=True)[0].status == "FAIL"


@pytest.mark.unit
def test_readiness_probe_passes_tls_kwargs_for_rediss_url() -> None:
    db_cursor = MagicMock()
    db_cursor.fetchone.side_effect = [(1,), (False, False)]
    fake_conn = MagicMock()
    fake_conn.cursor.return_value.__enter__.return_value = db_cursor
    redis_client = MagicMock()
    client = APIClient()

    with (
        override_settings(
            REDIS_URL="rediss://default:pw@demo.upstash.io:6379/0",
            REDIS_SSL_CHECK_HOSTNAME=True,
            LABOPS_VERIFY_DB_ROLE_ON_STARTUP=True,
        ),
        patch("apps.core.health.connection", fake_conn),
        patch(
            "apps.core.health.Redis.from_url", return_value=redis_client
        ) as mock_from_url,
    ):
        response = client.get("/health/ready/")

    assert response.status_code == 200
    assert mock_from_url.call_args.kwargs["ssl_cert_reqs"] == ssl.CERT_REQUIRED
    assert mock_from_url.call_args.kwargs["ssl_check_hostname"] is True
