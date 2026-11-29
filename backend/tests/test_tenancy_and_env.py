"""Phase-0/1 tests for tenancy guardrails, H-01/H-02 isolation, logging & env."""

from __future__ import annotations

import logging
import os
import sys
import uuid
from types import ModuleType
from unittest.mock import MagicMock, patch

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.db import DatabaseError, models, transaction
from django.test import RequestFactory, override_settings

from apps.core.env_validation import (
    assert_non_bypassrls_runtime_role,
    configure_sentry,
    validate_environment,
)
from apps.core.logging import StructuredJSONFormatter, redact_value
from apps.core.middleware import ClientTenantHeaderRejectMiddleware
from apps.core.models import TenantScopedModel, generate_uuid7
from apps.core.tenancy import (
    TenantContextMissingError,
    active_tenant_id,
    tenant_context,
)
from config.db_routers import PlatformControlPlaneRouter, platform_admin_db_context

pytestmark = pytest.mark.unit


class _DummyTenantEntity(TenantScopedModel):
    name = models.CharField(max_length=50)

    class Meta:
        app_label = "core"
        managed = False


class _DummyOptInAdminReadEntity(TenantScopedModel):
    allow_platform_admin_read = True
    name = models.CharField(max_length=50)

    class Meta:
        app_label = "core"
        managed = False


def test_uuid7_generates_valid_rfc9562_v7_uuid() -> None:
    first = generate_uuid7()
    second = generate_uuid7()
    assert isinstance(first, uuid.UUID)
    assert first.version == 7
    assert second.version == 7
    assert first != second


def test_tenant_scoped_manager_fails_closed_outside_context() -> None:
    with pytest.raises(TenantContextMissingError):
        _DummyTenantEntity.objects.all()
    # H-01: for_tenant() must fail closed when active_tenant_id is None
    with pytest.raises(TenantContextMissingError):
        _DummyTenantEntity.objects.for_tenant(uuid.uuid4())
    # H-02: platform_admin_db_context must NOT silence Tier 3 get_queryset() check
    with platform_admin_db_context():
        with pytest.raises(TenantContextMissingError):
            _DummyTenantEntity.objects.all()
        with pytest.raises(PermissionError):
            _DummyTenantEntity.objects.unscoped_for_admin()
        qs = _DummyOptInAdminReadEntity.objects.unscoped_for_admin()
        assert qs.db == "platform_admin"


def test_tenant_scoped_manager_for_tenant_rejects_mismatched_context() -> None:
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tenant_a),
    ):
        qs = _DummyTenantEntity.objects.all()
        assert str(tenant_a) in str(qs.query)
        matching_qs = _DummyTenantEntity.objects.for_tenant(tenant_a)
        assert str(tenant_a) in str(matching_qs.query)
        with pytest.raises(TenantContextMissingError):
            _DummyTenantEntity.objects.for_tenant(tenant_b)

    mock_cursor.execute.assert_called_once_with(
        "SELECT set_config('app.current_tenant_id', %s, true);",
        [str(tenant_a)],
    )


def test_h01_save_delete_and_bulk_create_fail_closed() -> None:
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()

    orphan = _DummyTenantEntity(tenant_id=tenant_a, name="outside")
    with pytest.raises(TenantContextMissingError):
        orphan.save()
    with pytest.raises(TenantContextMissingError):
        orphan.delete()
    with pytest.raises(TenantContextMissingError):
        _DummyTenantEntity.objects.bulk_create([orphan])

    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tenant_a),
    ):
        mismatch = _DummyTenantEntity(tenant_id=tenant_b, name="wrong-tenant")
        with pytest.raises(TenantContextMissingError):
            mismatch.save()
        with pytest.raises(TenantContextMissingError):
            mismatch.delete()
        with pytest.raises(TenantContextMissingError):
            _DummyTenantEntity.objects.bulk_create(
                [_DummyTenantEntity(tenant_id=tenant_a, name="ok"), mismatch]
            )

        unbound_obj = _DummyTenantEntity(name="auto-bind")
        unbound_obj.tenant_id = None  # type: ignore[assignment]
        with patch.object(models.Model, "save", autospec=True) as mock_super_save:
            unbound_obj.save()
            assert unbound_obj.tenant_id == tenant_a
            mock_super_save.assert_called_once()

        bulk_unbound = _DummyTenantEntity(name="bulk-bind")
        bulk_unbound.tenant_id = None  # type: ignore[assignment]
        with patch.object(
            models.Manager, "bulk_create", return_value=[bulk_unbound]
        ) as mock_bulk:
            created = _DummyTenantEntity.objects.bulk_create([bulk_unbound])
            assert bulk_unbound.tenant_id == tenant_a
            assert created == [bulk_unbound]
            mock_bulk.assert_called_once()


def test_m06_tenancy_cleanup_does_not_mask_body_exception() -> None:
    tenant_a = uuid.uuid4()
    mock_conn = MagicMock()
    mock_conn.in_atomic_block = True
    mock_conn.needs_rollback = False
    enter_cursor = MagicMock()
    exit_cursor = MagicMock()
    exit_cursor.execute.side_effect = OSError("db connection lost during cleanup")
    mock_conn.cursor.return_value.__enter__.side_effect = [enter_cursor, exit_cursor]

    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        pytest.raises(RuntimeError, match="primary domain failure"),
        tenant_context(tenant_a),
    ):
        raise RuntimeError("primary domain failure")


def test_client_tenant_header_middleware_ignores_spoofed_headers() -> None:
    factory = RequestFactory()
    spoofed = uuid.uuid4()
    request = factory.get(
        f"/api/v1/labops/assets/?tenant_id={spoofed}",
        HTTP_X_TENANT_ID=str(spoofed),
    )
    mw = ClientTenantHeaderRejectMiddleware(lambda req: MagicMock())
    mw(request)
    assert request.tenant_id is None  # type: ignore[attr-defined]
    assert request.ignored_client_tenant_override is True  # type: ignore[attr-defined]


def test_platform_control_plane_router_blocks_unscoped_writes() -> None:
    router = PlatformControlPlaneRouter()

    class _DummyAdminModel:
        class _meta:  # noqa: N801
            app_label = "platform_admin"

    assert router.db_for_read(_DummyAdminModel) == "default"
    with pytest.raises(PermissionError):
        router.db_for_write(_DummyAdminModel)

    with platform_admin_db_context():
        assert router.db_for_read(_DummyAdminModel) == "platform_admin"
        assert router.db_for_write(_DummyAdminModel) == "platform_admin"


def test_structured_logging_redacts_sensitive_fields() -> None:
    redacted = redact_value(
        {
            "password": "plain-password",
            "refresh_token": "jwt-value",
            "mfa_secret_encrypted": "totp-key",
            "tenant_id": "01937000-0001-7000-8000-000000000001",
        }
    )
    assert redacted["password"] == "[REDACTED]"
    assert redacted["refresh_token"] == "[REDACTED]"
    assert redacted["mfa_secret_encrypted"] == "[REDACTED]"
    assert redacted["tenant_id"] == "01937000-0001-7000-8000-000000000001"

    formatter = StructuredJSONFormatter()
    record = logging.LogRecord(
        "labops", logging.INFO, __file__, 1, "test msg", (), None
    )
    record.extra_data = {"cookie": "labops_access=abc"}  # type: ignore[attr-defined]
    rendered = formatter.format(record)
    assert "[REDACTED]" in rendered
    assert "labops_access=abc" not in rendered


def test_env_validation_fails_fast_on_strict_violations() -> None:
    with (
        override_settings(
            DEBUG=True,
            COOKIE_SECURE=False,
            SECRET_KEY="short",
            JWT_SIGNING_KEY="short",
            ALLOWED_HOSTS=["*"],
            REDIS_URL="redis://localhost:6379/0",
            CELERY_BROKER_URL="redis://localhost:6379/0",
            AUTH_ACCESS_TOKEN_TTL_MINUTES=99,
            AUTH_REFRESH_TOKEN_TTL_DAYS=90,
            DEFAULT_GRACE_PERIOD_DAYS=-1,
        ),
        patch.dict(os.environ, {"DATABASE_MIGRATOR_USER": "labops_migrator"}),
        pytest.raises(ImproperlyConfigured) as exc_info,
    ):
        validate_environment(strict=True)

    msg = str(exc_info.value)
    assert "DJANGO_DEBUG" in msg
    assert "COOKIE_SECURE" in msg
    assert "ALLOWED_HOSTS" in msg
    assert "DATABASE_MIGRATOR_USER" in msg
    assert "CELERY_BROKER_URL" in msg
    assert "AUTH_REFRESH_TOKEN_TTL_DAYS" in msg
    assert "DEFAULT_GRACE_PERIOD_DAYS" in msg


def test_configure_sentry_scrubs_headers_and_cookies() -> None:
    captured_init: dict[str, object] = {}

    fake_sentry = ModuleType("sentry_sdk")
    fake_integrations = ModuleType("sentry_sdk.integrations")
    fake_django_mod = ModuleType("sentry_sdk.integrations.django")
    fake_celery_mod = ModuleType("sentry_sdk.integrations.celery")

    def _fake_init(**kwargs: object) -> None:
        captured_init.update(kwargs)

    fake_sentry.init = _fake_init  # type: ignore[attr-defined]
    fake_django_mod.DjangoIntegration = MagicMock  # type: ignore[attr-defined]
    fake_celery_mod.CeleryIntegration = MagicMock  # type: ignore[attr-defined]

    with (
        patch.dict(
            os.environ, {"SENTRY_DSN": "https://public@example.ingest.sentry.io/1"}
        ),
        patch.dict(
            sys.modules,
            {
                "sentry_sdk": fake_sentry,
                "sentry_sdk.integrations": fake_integrations,
                "sentry_sdk.integrations.django": fake_django_mod,
                "sentry_sdk.integrations.celery": fake_celery_mod,
            },
        ),
    ):
        assert configure_sentry() is True

    before_send = captured_init["before_send"]
    assert callable(before_send)
    assert captured_init["send_default_pii"] is False
    scrubbed = before_send(
        {
            "request": {
                "headers": {"Authorization": "Bearer secret-jwt", "X-Request-ID": "r1"},
                "cookies": {"labops_access": "jwt"},
                "data": {"password": "pw"},
            }
        },
        {},
    )
    assert scrubbed["request"]["headers"]["Authorization"] == "[REDACTED]"
    assert scrubbed["request"]["headers"]["X-Request-ID"] == "r1"
    assert "cookies" not in scrubbed["request"]
    assert "data" not in scrubbed["request"]


def test_assert_non_bypassrls_runtime_role_blocks_bypassrls() -> None:
    bad_cursor = MagicMock()
    bad_cursor.fetchone.return_value = (False, True)
    with pytest.raises(ImproperlyConfigured):
        assert_non_bypassrls_runtime_role(bad_cursor)

    good_cursor = MagicMock()
    good_cursor.fetchone.return_value = (False, False)
    assert assert_non_bypassrls_runtime_role(good_cursor) == (False, False)


def test_preci01_nested_savepoint_rollback_preserves_tenant_context_and_tx() -> None:
    """PRECI-01 regression: failed nested atomic rolls back to savepoint cleanly."""

    class _FakeSavepointConnection:
        def __init__(self) -> None:
            self.in_atomic_block = False
            self.atomic_blocks: list[object] = []
            self.savepoint_ids: list[str | None] = []
            self.needs_rollback = False
            self.closed_in_transaction = False
            self.commit_on_exit = True
            self._autocommit = True
            self._sp_counter = 0
            self.events: list[tuple[object, ...]] = []
            self.executed: list[tuple[str, object]] = []

        def get_autocommit(self) -> bool:
            return self._autocommit

        def set_autocommit(
            self,
            autocommit: bool,
            *,
            force_begin_transaction_with_broken_autocommit: bool = False,
        ) -> None:
            del force_begin_transaction_with_broken_autocommit
            self._autocommit = autocommit
            self.events.append(("autocommit", autocommit))

        def savepoint(self) -> str:
            self._sp_counter += 1
            sid = f"sp_{self._sp_counter}"
            self.events.append(("savepoint", sid))
            return sid

        def savepoint_rollback(self, sid: str) -> None:
            self.events.append(("savepoint_rollback", sid))

        def savepoint_commit(self, sid: str) -> None:
            self.events.append(("savepoint_commit", sid))

        def commit(self) -> None:
            self.events.append(("commit",))

        def rollback(self) -> None:
            self.events.append(("rollback",))

        def close(self) -> None:
            self.events.append(("close",))

        def cursor(self) -> MagicMock:
            cur = MagicMock()
            cur.__enter__.return_value = cur

            def _record(sql: str, params: object = None) -> None:
                self.executed.append((sql, params))

            cur.execute.side_effect = _record
            return cur

    fake_conn = _FakeSavepointConnection()
    tenant_a = uuid.uuid4()

    with (
        patch("django.db.transaction.get_connection", return_value=fake_conn),
        patch("apps.core.tenancy.connection", fake_conn),
    ):
        with tenant_context(tenant_a):
            assert active_tenant_id() == tenant_a
            assert fake_conn.in_atomic_block is True

            with (
                pytest.raises(DatabaseError, match="simulated PG error"),
                transaction.atomic(),
            ):
                raise DatabaseError("simulated PG error")

            # Outer transaction remains usable and tenant context stays active
            assert fake_conn.needs_rollback is False
            assert fake_conn.in_atomic_block is True
            assert active_tenant_id() == tenant_a

            with fake_conn.cursor() as cur:
                cur.execute("SELECT 1;")

        assert active_tenant_id() is None
        assert fake_conn.in_atomic_block is False

    assert ("savepoint", "sp_1") in fake_conn.events
    assert ("savepoint_rollback", "sp_1") in fake_conn.events
    assert ("commit",) in fake_conn.events
    assert ("rollback",) not in fake_conn.events
    assert fake_conn.executed == [
        ("SELECT set_config('app.current_tenant_id', %s, true);", [str(tenant_a)]),
        ("SELECT 1;", None),
    ]
