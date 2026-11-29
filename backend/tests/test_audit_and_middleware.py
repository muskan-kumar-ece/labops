"""Phase-1 tests: C-01 redaction, H-01..H-03 isolation/auth/middleware & audit."""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from unittest.mock import MagicMock, call, patch

import jwt
import pytest
from django.conf import settings
from django.http import HttpResponse
from django.test import RequestFactory
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory
from rest_framework.views import APIView

from apps.accounts.models import User, UserSession
from apps.audit.models import AppendOnlyViolationError, AuditLog, PlatformAuditLog
from apps.audit.services import AuditService, _normalize_ip
from apps.core.exceptions import AuthenticationRequiredError, TenantAccessDeniedError
from apps.core.logging import (
    SensitiveDataRedactionFilter,
    StructuredJSONFormatter,
    clear_log_context,
    get_current_request_id,
    is_sensitive_key,
    redact_value,
)
from apps.core.middleware import (
    ClientTenantHeaderRejectMiddleware,
    RequestIDMiddleware,
    TenantContextMiddleware,
    bind_verified_request_context,
    clear_verified_request_context,
)
from apps.core.tenancy import (
    TenantContextMissingError,
    active_tenant_id,
    tenant_context,
)
from apps.organizations.auth import (
    ACCESS_COOKIE_NAME,
    LabOpsCookieJWTAuthentication,
    VerifiedSessionTenantMiddleware,
)
from apps.organizations.models import Membership, MembershipStatus, Tenant, TenantStatus
from apps.organizations.services import switch_session_tenant
from config.db_routers import PlatformControlPlaneRouter, platform_admin_db_context

pytestmark = pytest.mark.unit


def _make_access_jwt(
    *,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    expired: bool = False,
    purpose: str | None = "access",
) -> str:
    now = timezone.now()
    exp = now - timedelta(minutes=1) if expired else now + timedelta(minutes=15)
    payload: dict[str, object] = {
        "sub": str(user_id),
        "sid": str(session_id),
        "tid": str(tenant_id) if tenant_id is not None else None,
        "exp": int(exp.timestamp()),
    }
    if purpose is not None:
        payload["purpose"] = purpose
    return jwt.encode(
        payload,
        settings.JWT_SIGNING_KEY,
        algorithm=settings.JWT_SIGNING_ALGORITHM,
    )


class _DummyProtectedView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request: Request) -> Response:
        return Response(
            {
                "user": str(request.user.pk),
                "active_tenant": str(active_tenant_id()),
            }
        )


def test_c01_sensitive_key_detection_and_benign_preservation() -> None:
    sensitive_samples = [
        "api_key",
        "x_api_key",
        "signing_key",
        "otp",
        "email_otp",
        "totp",
        "recovery_code",
        "recovery_codes",
        "backup_code",
        "backup_codes",
        "bearer",
        "session_id",
        "session_key",
        "password_hash",
        "mfa_secret_encrypted",
    ]
    for key in sensitive_samples:
        assert is_sensitive_key(key) is True, f"Expected sensitive key: {key}"

    benign_samples = [
        "footprint",
        "tenant_id",
        "user_id",
        "request_id",
        "status_code",
        "action",
        "resource_type",
        "timestamp",
        "campus_code",
    ]
    for key in benign_samples:
        assert is_sensitive_key(key) is False, f"Unexpected redaction of {key}"


def test_c01_logging_filter_and_formatter_scrub_messages_args_and_tracebacks() -> None:
    redaction_filter = SensitiveDataRedactionFilter()
    formatter = StructuredJSONFormatter()

    try:
        raise RuntimeError(
            "Upstream failure with Bearer super.secret.jwt and api_key=sk_live_999"
        )
    except RuntimeError:
        import sys

        exc_info = sys.exc_info()

    record = logging.LogRecord(
        "labops.security",
        logging.ERROR,
        __file__,
        42,
        "Auth token=%s url=https://svc:topsecret@db.local/app?otp=%s footprint=%s",
        ("raw_tok_123", "654321", "clean-footprint"),
        exc_info,
    )
    record.extra_data = {  # type: ignore[attr-defined]
        "api_key": "sk_test_leak",
        "totp": "112233",
        "backup_codes": ["AAA-BBB"],
        "nested": [{"session_id": "sess-xyz", "tenant_id": "tenant-ok"}],
    }
    assert redaction_filter.filter(record) is True
    rendered = formatter.format(record)

    for leaked in (
        "raw_tok_123",
        "topsecret",
        "654321",
        "super.secret.jwt",
        "sk_live_999",
        "sk_test_leak",
        "112233",
        "AAA-BBB",
        "sess-xyz",
    ):
        assert leaked not in rendered, f"Leaked secret in log output: {leaked}"

    assert "clean-footprint" in rendered
    assert "tenant-ok" in rendered
    assert "[REDACTED]" in rendered
    assert "[REDACTED]]" not in rendered


def test_tenant_context_middleware_rejects_unsealed_public_tenant_id() -> None:
    """H-03: Public request.tenant_id without server cryptographic seal is ignored."""
    factory = RequestFactory()
    victim_tenant = uuid.uuid4()
    observed: dict[str, object] = {}

    def inner_view(request: object) -> HttpResponse:
        observed["active"] = active_tenant_id()
        observed["req_tenant"] = getattr(request, "tenant_id", None)
        return HttpResponse("ok")

    request = factory.get("/api/v1/organizations/campuses/")
    request.tenant_id = victim_tenant  # type: ignore[attr-defined]

    mw = RequestIDMiddleware(TenantContextMiddleware(inner_view))
    response = mw(request)
    assert response.status_code == 200
    assert observed["active"] is None
    assert observed["req_tenant"] is None
    assert get_current_request_id() == ""


def test_sealed_verified_request_context_binds_and_clears() -> None:
    factory = RequestFactory()
    tenant_id = uuid.uuid4()
    user = MagicMock(is_authenticated=True, pk=uuid.uuid4())
    observed: dict[str, object] = {}

    def inner_view(request: object) -> HttpResponse:
        observed["active"] = active_tenant_id()
        return HttpResponse("ok")

    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

    request = factory.get("/api/v1/organizations/campuses/")
    bind_verified_request_context(request, tenant_id=tenant_id, user=user)

    mw = RequestIDMiddleware(TenantContextMiddleware(inner_view))
    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
    ):
        response = mw(request)

    assert response.status_code == 200
    assert observed["active"] == tenant_id
    assert active_tenant_id() is None
    clear_verified_request_context(request)


def test_h03_auth_middleware_and_drf_scenarios() -> None:
    """Test unauthenticated, valid, expired, revoked, and invalid-membership paths."""
    user_id = uuid.uuid4()
    sess_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    user = User(id=user_id, email="prof@iit.edu.in", full_name="Prof", status="ACTIVE")
    session = UserSession(
        id=sess_id,
        user=user,
        active_tenant_id=tenant_id,
        token_family_id=uuid.uuid4(),
        refresh_token_hash="h" * 64,
        expires_at=timezone.now() + timedelta(days=7),
    )
    tenant = Tenant(
        id=tenant_id,
        name="IIT",
        slug="iit",
        institution_type="ENGINEERING_COLLEGE",
        legal_name="IIT Trust",
        billing_email="b@iit.edu.in",
        status=TenantStatus.ACTIVE,
    )
    membership = Membership(
        tenant_id=tenant_id,
        user=user,
        status=MembershipStatus.ACTIVE,
    )

    api_factory = APIRequestFactory()
    drf_view = _DummyProtectedView.as_view()

    def _run_stack(raw_req: object) -> tuple[HttpResponse, object | None]:
        observed: dict[str, object | None] = {"active": None}

        def view_wrapper(req: object) -> HttpResponse:
            observed["active"] = active_tenant_id()
            return drf_view(req)

        chain = RequestIDMiddleware(
            ClientTenantHeaderRejectMiddleware(
                VerifiedSessionTenantMiddleware(TenantContextMiddleware(view_wrapper))
            )
        )
        resp = chain(raw_req)  # type: ignore[arg-type]
        return resp, observed["active"]

    # 1. Unauthenticated (no cookie, plus spoofed X-Tenant-ID) -> 401 & unbound
    unauth_req = api_factory.get("/api/v1/protected/", HTTP_X_TENANT_ID=str(tenant_id))
    resp_unauth, active_unauth = _run_stack(unauth_req)
    assert resp_unauth.status_code == 401
    assert active_unauth is None

    # 2. Expired token -> 401 & unbound
    expired_req = api_factory.get("/api/v1/protected/")
    expired_req.COOKIES[ACCESS_COOKIE_NAME] = _make_access_jwt(
        user_id=user_id, session_id=sess_id, tenant_id=tenant_id, expired=True
    )
    resp_exp, active_exp = _run_stack(expired_req)
    assert resp_exp.status_code == 401
    assert active_exp is None

    # 3. Valid token + session + active membership -> 200 & tenant_context active
    ok_req = api_factory.get("/api/v1/protected/", HTTP_X_TENANT_ID=str(uuid.uuid4()))
    ok_req.COOKIES[ACCESS_COOKIE_NAME] = _make_access_jwt(
        user_id=user_id, session_id=sess_id, tenant_id=tenant_id
    )
    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

    sess_qs = MagicMock()
    sess_qs.filter.return_value.first.return_value = session
    tenant_qs = MagicMock()
    tenant_qs.exclude.return_value.first.return_value = tenant
    memb_qs = MagicMock()
    memb_qs.first.return_value = membership

    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        patch(
            "apps.organizations.auth.UserSession.objects.select_related",
            return_value=sess_qs,
        ),
        patch("apps.organizations.auth.Tenant.objects.filter", return_value=tenant_qs),
        patch(
            "apps.organizations.auth.Membership.objects.filter", return_value=memb_qs
        ),
    ):
        resp_ok, active_ok = _run_stack(ok_req)

    assert resp_ok.status_code == 200
    assert active_ok == tenant_id
    assert active_tenant_id() is None

    # 4. Invalid membership (missing/revoked) -> 401 & tenant never bound
    bad_memb_req = api_factory.get("/api/v1/protected/")
    bad_memb_req.COOKIES[ACCESS_COOKIE_NAME] = _make_access_jwt(
        user_id=user_id, session_id=sess_id, tenant_id=tenant_id
    )
    no_memb_qs = MagicMock()
    no_memb_qs.first.return_value = None
    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        patch(
            "apps.organizations.auth.UserSession.objects.select_related",
            return_value=sess_qs,
        ),
        patch("apps.organizations.auth.Tenant.objects.filter", return_value=tenant_qs),
        patch(
            "apps.organizations.auth.Membership.objects.filter",
            return_value=no_memb_qs,
        ),
    ):
        resp_bad, active_bad = _run_stack(bad_memb_req)

    assert resp_bad.status_code == 401
    assert active_bad is None


def test_h03_switch_session_tenant_enforces_membership() -> None:
    user = User(id=uuid.uuid4(), email="u@iit.edu.in", full_name="U", status="ACTIVE")
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    session = UserSession(
        id=uuid.uuid4(),
        user=user,
        active_tenant_id=tenant_a,
        token_family_id=uuid.uuid4(),
        refresh_token_hash="k" * 64,
        expires_at=timezone.now() + timedelta(days=5),
    )

    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

    # Unauthenticated / inactive user rejected
    locked = User(id=user.id, email="u@iit.edu.in", full_name="U", status="LOCKED")
    with pytest.raises(AuthenticationRequiredError):
        switch_session_tenant(session=session, user=locked, target_tenant_id=tenant_b)

    # User lacks membership in Tenant B -> rejected without changing active_tenant_id
    t_obj = Tenant(
        id=tenant_b,
        name="B",
        slug="b",
        institution_type="ENGINEERING_COLLEGE",
        legal_name="B Trust",
        billing_email="b@b.edu",
        status=TenantStatus.ACTIVE,
    )
    t_qs = MagicMock()
    t_qs.exclude.return_value.first.return_value = t_obj
    m_missing = MagicMock()
    m_missing.first.return_value = None

    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        patch("apps.organizations.services.Tenant.objects.filter", return_value=t_qs),
        patch(
            "apps.organizations.services.Membership.objects.filter",
            return_value=m_missing,
        ),
        pytest.raises(TenantAccessDeniedError),
    ):
        switch_session_tenant(session=session, user=user, target_tenant_id=tenant_b)
    assert session.active_tenant_id == tenant_a

    # Authorized switch succeeds & audits cleanly
    memb_b = Membership(tenant_id=tenant_b, user=user, status=MembershipStatus.ACTIVE)
    m_ok = MagicMock()
    m_ok.first.return_value = memb_b
    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        patch("apps.organizations.services.Tenant.objects.filter", return_value=t_qs),
        patch(
            "apps.organizations.services.Membership.objects.filter", return_value=m_ok
        ),
        patch.object(UserSession, "save", autospec=True) as mock_sess_save,
        patch(
            "apps.organizations.services.AuditService.log_tenant_event"
        ) as mock_audit,
    ):
        result = switch_session_tenant(
            session=session,
            user=user,
            target_tenant_id=tenant_b,
            ip_address="203.0.113.5, 10.0.0.1",
        )

    assert result == memb_b
    assert session.active_tenant_id == tenant_b
    mock_sess_save.assert_called_once()
    mock_audit.assert_called_once()


def test_tenant_context_rejects_cross_tenant_nesting_and_restores_atomic() -> None:
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    mock_conn = MagicMock()
    mock_conn.in_atomic_block = True
    mock_conn.needs_rollback = False
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tenant_a),
    ):
        with pytest.raises(TenantContextMissingError), tenant_context(tenant_b):
            pass
        with tenant_context(tenant_a) as nested_id:
            assert nested_id == tenant_a

    assert mock_cursor.execute.call_args_list == [
        call("SELECT set_config('app.current_tenant_id', %s, true);", [str(tenant_a)]),
        call("SELECT set_config('app.current_tenant_id', %s, true);", [str(tenant_a)]),
        call("SELECT set_config('app.current_tenant_id', %s, true);", [str(tenant_a)]),
        call("SELECT set_config('app.current_tenant_id', %s, true);", [""]),
    ]
    clear_log_context()


def test_platform_control_plane_router_and_manager_guards() -> None:
    router = PlatformControlPlaneRouter()
    assert router.db_for_read(PlatformAuditLog) == "default"
    with pytest.raises(PermissionError):
        router.db_for_write(PlatformAuditLog)
    # H-02: PlatformAuditLog queries fail closed outside platform_admin_db_context()
    with pytest.raises(PermissionError):
        PlatformAuditLog.objects.all()

    with platform_admin_db_context():
        assert router.db_for_read(PlatformAuditLog) == "platform_admin"
        assert router.db_for_write(PlatformAuditLog) == "platform_admin"


def test_c01_direct_audit_save_and_bulk_create_enforce_redaction() -> None:
    tenant_a = uuid.uuid4()
    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        patch("django.db.models.Model.save", autospec=True),
        tenant_context(tenant_a),
    ):
        direct_audit = AuditLog(
            tenant_id=tenant_a,
            action="manual.test",
            resource_type="user",
            changes={"api_key": "raw-k", "otp": "999999", "label": "kept"},
        )
        direct_audit.save()
        assert direct_audit.changes == {
            "api_key": "[REDACTED]",
            "otp": "[REDACTED]",
            "label": "kept",
        }

        bulk_row = AuditLog(
            tenant_id=tenant_a,
            action="bulk.test",
            resource_type="user",
            changes={"signing_key": "raw-sign", "recovery_code": "R-1"},
        )
        with patch("django.db.models.Manager.bulk_create", return_value=[bulk_row]):
            AuditLog.objects.bulk_create([bulk_row])
        assert bulk_row.changes == {
            "signing_key": "[REDACTED]",
            "recovery_code": "[REDACTED]",
        }

    with (
        platform_admin_db_context(),
        patch("django.db.models.Model.save", autospec=True),
    ):
        direct_plat = PlatformAuditLog(
            actor_user_id=uuid.uuid4(),
            action="tenant.check",
            reason="INC-7",
            metadata={"api_key": "plat-leak", "totp": "123456", "ticket": "INC-7"},
        )
        direct_plat.save()
        assert direct_plat.metadata == {
            "api_key": "[REDACTED]",
            "totp": "[REDACTED]",
            "ticket": "INC-7",
        }

    # Uncontextualized direct PlatformAuditLog.save() rejected
    bad_plat = PlatformAuditLog(
        actor_user_id=uuid.uuid4(),
        action="tenant.check",
        reason="INC-8",
    )
    with pytest.raises(PermissionError):
        bad_plat.save()


def test_audit_service_redaction_ip_normalization_and_append_only_guards() -> None:
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    actor = uuid.uuid4()

    # M-06 IP sanitization cases
    assert _normalize_ip(None) is None
    assert _normalize_ip("  ") is None
    assert _normalize_ip("203.0.113.10, 10.0.0.1") == "203.0.113.10"
    assert _normalize_ip("203.0.113.10:50123") == "203.0.113.10"
    assert _normalize_ip("[2001:db8::1]:443") == "2001:db8::1"
    assert _normalize_ip("malformed-host") is None

    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        patch.object(AuditLog, "save", autospec=True) as mock_save,
        tenant_context(tenant_a),
    ):
        with pytest.raises(TenantContextMissingError):
            AuditService.log(
                tenant_id=tenant_b, action="role.updated", resource_type="role"
            )

        entry = AuditService.log(
            tenant_id=tenant_a,
            action="user.password_changed",
            resource_type="user",
            actor_user_id=actor,
            changes={
                "password_hash": "argon2id$leak",
                "api_key": "sk-123",
                "backup_code": "B-99",
                "nested": {"refresh_token": "jwt-leak", "display_name": "Dr. Rao"},
            },
            ip_address="203.0.113.10, 10.0.0.1",
            user_agent="pytest-agent",
            request_id="req_test_01",
        )
        with pytest.raises(AppendOnlyViolationError):
            AuditLog.objects.for_tenant(tenant_a).update(action="tamper")
        with pytest.raises(AppendOnlyViolationError):
            AuditLog.objects.for_tenant(tenant_a).delete()

    mock_save.assert_called_once()
    assert entry.changes == {
        "password_hash": "[REDACTED]",
        "api_key": "[REDACTED]",
        "backup_code": "[REDACTED]",
        "nested": {"refresh_token": "[REDACTED]", "display_name": "Dr. Rao"},
    }
    assert entry.ip_address == "203.0.113.10"

    with platform_admin_db_context():
        with pytest.raises(ValueError, match="reason"):
            AuditService.log_platform_event(
                actor_user_id=uuid.uuid4(),
                action="tenant.check",
                reason="  ",
            )
        with patch("django.db.models.Model.save", autospec=True) as mock_plat_save:
            svc_plat = AuditService.log_platform_event(
                actor_user_id=uuid.uuid4(),
                target_tenant_id=tenant_a,
                action="tenant.created",
                reason="INC-9 onboarding",
                metadata={"session_key": "raw-sess", "ticket": "INC-9"},
                ip_address="198.51.100.7",
            )
        mock_plat_save.assert_called_once()
        assert svc_plat.metadata == {
            "session_key": "[REDACTED]",
            "ticket": "INC-9",
        }

        with pytest.raises(AppendOnlyViolationError):
            PlatformAuditLog.objects.update(reason="tamper")
        with pytest.raises(AppendOnlyViolationError):
            PlatformAuditLog.objects.delete()

    # Keep LabOpsCookieJWTAuthentication direct coverage clean
    auth = LabOpsCookieJWTAuthentication()
    req_factory = RequestFactory()
    assert auth.authenticate(Request(req_factory.get("/"))) is None
    assert redact_value("Bearer abc.xyz.123") == "Bearer [REDACTED]"


def test_h07_jwt_requires_explicit_access_purpose_claim() -> None:
    """P2-PUSH-H07: missing or wrong purpose claim rejected even with valid HMAC."""
    user_id = uuid.uuid4()
    sess_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    user = User(id=user_id, email="u@iit.edu.in", full_name="User", status="ACTIVE")
    session = UserSession(
        id=sess_id,
        user=user,
        active_tenant_id=tenant_id,
        token_family_id=uuid.uuid4(),
        refresh_token_hash="r" * 64,
        expires_at=timezone.now() + timedelta(days=1),
    )
    tenant = Tenant(
        id=tenant_id,
        name="IIT",
        slug="iit",
        institution_type="UNIVERSITY",
        legal_name="IIT Trust",
        billing_email="b@iit.edu.in",
        status=TenantStatus.ACTIVE,
    )
    membership = Membership(
        tenant_id=tenant_id,
        user=user,
        status=MembershipStatus.ACTIVE,
    )

    api_factory = APIRequestFactory()
    drf_view = _DummyProtectedView.as_view()
    chain = RequestIDMiddleware(
        ClientTenantHeaderRejectMiddleware(
            VerifiedSessionTenantMiddleware(TenantContextMiddleware(drf_view))
        )
    )

    for bad_purpose in (None, "refresh", "mfa_challenge"):
        req = api_factory.get("/api/v1/organization/profile/")
        req.COOKIES[ACCESS_COOKIE_NAME] = _make_access_jwt(
            user_id=user_id,
            session_id=sess_id,
            tenant_id=tenant_id,
            purpose=bad_purpose,
        )
        with (
            patch("apps.organizations.auth.UserSession.objects.select_related") as m_us,
            patch("apps.organizations.auth.Tenant.objects.filter") as m_tf,
            patch("apps.organizations.auth.Membership.objects.filter") as m_mf,
        ):
            m_us.return_value.filter.return_value.first.return_value = session
            m_tf.return_value.exclude.return_value.first.return_value = tenant
            m_mf.return_value.first.return_value = membership
            res = chain(req)
        assert res.status_code == 401


def test_c01_tenant_context_middleware_skips_auth_and_platform_prefixes() -> None:
    """P2-PUSH-C01: middleware never binds stale tenant on auth/platform routes."""
    factory = RequestFactory()
    tenant_id = uuid.uuid4()
    user = MagicMock(is_authenticated=True, pk=uuid.uuid4())
    observed: list[tuple[str, object]] = []

    def inner_view(request: object) -> HttpResponse:
        path = getattr(request, "path", "")
        observed.append((path, active_tenant_id()))
        return HttpResponse("ok")

    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()

    mw = TenantContextMiddleware(inner_view)
    for path in (
        "/api/v1/auth/switch-tenant/",
        "/api/v1/auth/invitations/accept/",
        "/api/v1/platform/tenants/",
        "/health/",
        "/api/v1/organization/campuses/",
    ):
        req = factory.get(path)
        bind_verified_request_context(req, tenant_id=tenant_id, user=user)
        with (
            patch("apps.core.tenancy.connection", mock_conn),
            patch("apps.core.tenancy.transaction.atomic"),
        ):
            mw(req)
        clear_verified_request_context(req)
        assert active_tenant_id() is None

    assert observed == [
        ("/api/v1/auth/switch-tenant/", None),
        ("/api/v1/auth/invitations/accept/", None),
        ("/api/v1/platform/tenants/", None),
        ("/health/", None),
        ("/api/v1/organization/campuses/", tenant_id),
    ]
