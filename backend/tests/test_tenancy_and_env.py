"""Phase-0 tests for tenancy guardrails, UUIDv7, DB router, logging redaction & env."""

from __future__ import annotations

import logging
import os
import uuid
from unittest.mock import MagicMock, patch

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.db import models
from django.test import RequestFactory, override_settings

from apps.core.env_validation import (
    assert_non_bypassrls_runtime_role,
    validate_environment,
)
from apps.core.logging import StructuredJSONFormatter, redact_value
from apps.core.middleware import ClientTenantHeaderRejectMiddleware
from apps.core.models import TenantScopedModel, generate_uuid7
from apps.core.tenancy import TenantContextMissingError, tenant_context
from config.db_routers import PlatformControlPlaneRouter, platform_admin_db_context

pytestmark = pytest.mark.unit


class _DummyTenantEntity(TenantScopedModel):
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


def test_tenant_scoped_manager_for_tenant_rejects_mismatched_context() -> None:
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tenant_a),
    ):
        qs = _DummyTenantEntity.objects.all()
        assert str(tenant_a) in str(qs.query)
        with pytest.raises(TenantContextMissingError):
            _DummyTenantEntity.objects.for_tenant(tenant_b)

    mock_cursor.execute.assert_called_once_with(
        "SELECT set_config('app.current_tenant_id', %s, true);",
        [str(tenant_a)],
    )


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


def test_assert_non_bypassrls_runtime_role_blocks_bypassrls() -> None:
    bad_cursor = MagicMock()
    bad_cursor.fetchone.return_value = (False, True)
    with pytest.raises(ImproperlyConfigured):
        assert_non_bypassrls_runtime_role(bad_cursor)

    good_cursor = MagicMock()
    good_cursor.fetchone.return_value = (False, False)
    assert assert_non_bypassrls_runtime_role(good_cursor) == (False, False)
