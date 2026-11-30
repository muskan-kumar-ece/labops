"""Comprehensive offline security, concurrency & regression tests for Phase-2 fixes."""

from __future__ import annotations

import importlib
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.test import RequestFactory, override_settings
from django.utils import timezone
from rest_framework.exceptions import Throttled
from rest_framework.test import APIClient

from apps.accounts.auth_crypto import (
    ACCESS_COOKIE_NAME,
    REFRESH_COOKIE_NAME,
    generate_totp_code,
    generate_totp_secret,
    issue_access_jwt,
    match_totp_step,
    verify_and_consume_totp_code,
)
from apps.accounts.rate_limit import (
    check_login_rate_limit,
    check_mfa_rate_limit,
    check_password_reset_confirm_rate_limit,
    check_password_reset_rate_limit,
    enforce_rate_limit,
    extract_client_ip,
)
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    TenantAccessDeniedError,
    ValidationDomainError,
)
from apps.organizations.models import ScopeLevel, TenantStatus
from apps.organizations.org_services import (
    create_campus,
    delete_campus,
    delete_department,
    update_campus,
)
from apps.permissions.auth_services import (
    accept_invitation_and_login,
    verify_totp_enrollment_or_challenge,
)
from apps.permissions.evaluator import (
    ScopeResolver,
    check_mfa_gate_for_context,
)
from apps.permissions.role_services import (
    _resolve_assignable_permissions,
    delete_custom_role,
    replace_membership_overrides,
    update_custom_or_system_role,
    update_membership_access,
)
from apps.platform_admin.services import admin_reset_user_mfa, update_tenant_status

pytestmark = pytest.mark.unit


def _noop_cm(*_args: object, **_kwargs: object) -> nullcontext[None]:
    return nullcontext()


def test_h08_strict_environment_and_openapi_permissions() -> None:
    """P2-PUSH-H08 & Medium: strict FRONTEND_ORIGIN, MFA key, alg, samesite & schema."""
    from apps.core.env_validation import validate_environment

    valid_overrides = {
        "DEBUG": False,
        "LABOPS_ENVIRONMENT": "production",
        "LABOPS_STRICT_ENV_VALIDATION": True,
        "COOKIE_SECURE": True,
        "COOKIE_SAMESITE": "Lax",
        "SECRET_KEY": "S" * 64,
        "JWT_SIGNING_KEY": "J" * 64,
        "JWT_SIGNING_ALGORITHM": "HS256",
        "MFA_ENCRYPTION_KEY": "B" * 43 + "=",
        "FRONTEND_ORIGIN": "https://app.labops.edu.in",
        "ALLOWED_HOSTS": ["api.labops.edu.in"],
        "REDIS_URL": "rediss://default:secret@redis.upstash.io:6379",
        "CELERY_BROKER_URL": "rediss://default:secret@broker.upstash.io:6379",
        "DATABASES": {
            "default": {
                "ENGINE": "django.db.backends.postgresql",
                "HOST": "ep-app.ap-southeast-1.aws.neon.tech",
                "USER": "labops_app",
                "OPTIONS": {"sslmode": "require"},
            },
            "migrator": {
                "ENGINE": "django.db.backends.postgresql",
                "HOST": "ep-direct.ap-southeast-1.aws.neon.tech",
                "USER": "labops_migrator",
                "OPTIONS": {"sslmode": "require"},
            },
        },
    }

    with override_settings(**valid_overrides):
        validate_environment(strict=True)

    for bad_key, bad_val in (
        ("FRONTEND_ORIGIN", "http://app.labops.edu.in"),
        ("FRONTEND_ORIGIN", "https://localhost:3000"),
        ("MFA_ENCRYPTION_KEY", ""),
        ("MFA_ENCRYPTION_KEY", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="),
        ("JWT_SIGNING_ALGORITHM", "none"),
        ("COOKIE_SAMESITE", "InvalidMode"),
    ):
        broken = dict(valid_overrides)
        broken[bad_key] = bad_val
        with override_settings(**broken), pytest.raises(ImproperlyConfigured):
            validate_environment(strict=True)

    staging_settings = importlib.import_module("config.settings.staging")
    prod_settings = importlib.import_module("config.settings.production")
    assert staging_settings.SPECTACULAR_SETTINGS["SERVE_PERMISSIONS"] == [
        "apps.permissions.evaluator.PlatformAdminMFARequired"
    ]
    assert prod_settings.SPECTACULAR_SETTINGS["SERVE_PERMISSIONS"] == [
        "apps.permissions.evaluator.PlatformAdminMFARequired"
    ]
    assert settings.SPECTACULAR_SETTINGS["SERVE_PERMISSIONS"]


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
def test_h04_rate_limit_expiry_retry_fail_closed_ip_and_totp_guards() -> None:
    """P2-PUSH-H04: XFF spoofing, expiry race retry, strict 503, TOTP step/cache."""
    cache.clear()
    rf = RequestFactory()

    # Trusted proxy right-to-left skipping proxy hop vs ignoring spoofed headers
    spoof_req = rf.post(
        "/api/v1/auth/login/",
        REMOTE_ADDR="198.51.100.4",
        HTTP_X_FORWARDED_FOR="203.0.113.99",
    )
    with override_settings(TRUSTED_PROXY_IPS=[]):
        assert extract_client_ip(spoof_req) == "198.51.100.4"

    multi_hop = rf.post(
        "/api/v1/auth/login/",
        REMOTE_ADDR="10.0.1.5",
        HTTP_X_FORWARDED_FOR="198.51.100.55, 10.0.1.2",
    )
    with override_settings(TRUSTED_PROXY_IPS=["10.0.1.0/24"]):
        assert extract_client_ip(multi_hop) == "198.51.100.55"

    # Expiry ValueError race on incr() retries add() instead of bypassing limit
    with (
        patch("apps.accounts.rate_limit.cache.add", side_effect=[False, True]),
        patch("apps.accounts.rate_limit.cache.incr", side_effect=ValueError("expired")),
    ):
        enforce_rate_limit(scope="t", identifier="x", max_attempts=1, window_seconds=10)

    # Strict staging/production cache failure fails closed with HTTP 503
    with (
        override_settings(LABOPS_ENVIRONMENT="production"),
        patch("apps.accounts.rate_limit.cache.add", side_effect=RuntimeError("down")),
        pytest.raises(LabOpsAPIError) as exc_503,
    ):
        enforce_rate_limit(scope="t", identifier="x", max_attempts=1, window_seconds=10)
    assert exc_503.value.status_code == 503

    # IP-independent account/user buckets survive IP rotation
    with (
        override_settings(AUTH_LOGIN_RATE_LIMIT_MAX=1, AUTH_MFA_RATE_LIMIT_MAX=1),
        override_settings(
            AUTH_PASSWORD_RESET_RATE_LIMIT_MAX=1,
            AUTH_PASSWORD_RESET_CONFIRM_RATE_LIMIT_MAX=1,
        ),
    ):
        check_login_rate_limit(
            rf.post("/", REMOTE_ADDR="192.0.2.1"), "victim@alpha.edu"
        )
        # Same IP hits login_account_ip immediately
        with pytest.raises(Throttled):
            check_login_rate_limit(
                rf.post("/", REMOTE_ADDR="192.0.2.1"), "victim@alpha.edu"
            )
        # Rotating to second IP still fills login_account on 3rd attempt (max=2)
        check_login_rate_limit(
            rf.post("/", REMOTE_ADDR="192.0.2.2"), "victim@alpha.edu"
        )
        with pytest.raises(Throttled):
            check_login_rate_limit(
                rf.post("/", REMOTE_ADDR="192.0.2.3"), "victim@alpha.edu"
            )

        uid_str = str(uuid.uuid4())
        check_mfa_rate_limit(rf.post("/", REMOTE_ADDR="192.0.2.10"), uid_str)
        with pytest.raises(Throttled):
            check_mfa_rate_limit(rf.post("/", REMOTE_ADDR="192.0.2.11"), uid_str)

        check_password_reset_rate_limit(
            rf.post("/", REMOTE_ADDR="192.0.2.20"), "pw@alpha.edu"
        )
        with pytest.raises(Throttled):
            check_password_reset_rate_limit(
                rf.post("/", REMOTE_ADDR="192.0.2.21"), "pw@alpha.edu"
            )

        check_password_reset_confirm_rate_limit(
            rf.post("/", REMOTE_ADDR="192.0.2.30"), "tok_" * 8
        )
        with pytest.raises(Throttled):
            check_password_reset_confirm_rate_limit(
                rf.post("/", REMOTE_ADDR="192.0.2.30"), "tok_" * 8
            )

    # TOTP negative step & bad base32 & replay-cache outage fail closed
    assert match_totp_step(generate_totp_secret(), "000000", for_time=-100.0) is None
    assert (
        match_totp_step("!!!NOT-BASE32!!!", "123456", for_time=1_700_000_000.0) is None
    )
    sec = generate_totp_secret()
    code = generate_totp_code(sec)
    with patch("apps.accounts.auth_crypto.cache.add", side_effect=RuntimeError("down")):
        assert (
            verify_and_consume_totp_code(
                user_id=uuid.uuid4(), secret_b32=sec, code=code
            )
            is False
        )


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
def test_h05_totp_concurrency_rollback_device_revocation_and_mfa_gates() -> None:
    """P2-PUSH-H05: TOTP lock race, late rollback, Device A revoke, MFA gates."""
    cache.clear()
    sec = generate_totp_secret()
    code = generate_totp_code(sec)
    uid = uuid.uuid4()

    # Two concurrent threads cannot both consume the same TOTP step
    barrier = threading.Barrier(2)

    def _try_verify() -> bool:
        barrier.wait()
        return verify_and_consume_totp_code(
            user_id=uid, secret_b32=sec, code=code, valid_window=1
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: _try_verify(), range(2)))
    assert sorted(results) == [False, True]

    # Pre-MFA enrollment revokes Device A and only deletes pending cache on commit
    uid2 = uuid.uuid4()
    tid = uuid.uuid4()
    sid = uuid.uuid4()
    new_sid = uuid.uuid4()
    enrolling_user = MagicMock()
    enrolling_user.id = uid2
    enrolling_user.email = "admin@alpha.edu"
    enrolling_user.mfa_enabled = False
    enrolling_user.status = "ACTIVE"
    enrolling_user.is_platform_admin = False

    pending_sess = MagicMock()
    pending_sess.id = sid
    pending_sess.user_id = uid2
    pending_sess.active_tenant_id = tid
    pending_sess.token_family_id = uuid.uuid4()
    pending_sess.revoked_at = None
    pending_sess.expires_at = timezone.now() + timedelta(days=1)

    upgraded_sess = MagicMock()
    upgraded_sess.id = new_sid

    from apps.accounts.auth_crypto import encrypt_totp_secret

    sec2 = generate_totp_secret()
    code2 = generate_totp_code(sec2)
    pending_key = f"auth:mfa_pending:{uid2}:{sid}"
    cache.set(pending_key, encrypt_totp_secret(sec2), timeout=300)

    on_commit_callbacks: list[object] = []
    with (
        patch("apps.permissions.auth_services.transaction.atomic", _noop_cm),
        patch(
            "apps.permissions.auth_services.transaction.on_commit",
            side_effect=lambda fn, *a, **kw: on_commit_callbacks.append(fn),
        ),
        patch("apps.permissions.auth_services.tenant_context", _noop_cm),
        patch(
            "apps.permissions.auth_services.User.objects.select_for_update"
        ) as m_u_sel,
        patch(
            "apps.permissions.auth_services.UserSession.objects.select_for_update"
        ) as m_s_sel,
        patch(
            "apps.permissions.auth_services._load_membership_if_active",
            return_value=(MagicMock(id=tid), MagicMock(id=uuid.uuid4())),
        ),
        patch("apps.permissions.auth_services.UserSession.objects.filter") as m_s_flt,
        patch(
            "apps.permissions.auth_services.UserSession.objects.create",
            return_value=upgraded_sess,
        ),
        patch("apps.permissions.auth_services.AuditService.log_tenant_event"),
    ):
        m_u_sel.return_value.filter.return_value.first.return_value = enrolling_user
        m_s_sel.return_value.filter.return_value.first.return_value = pending_sess

        verify_totp_enrollment_or_challenge(
            user=enrolling_user, session=pending_sess, code=code2
        )
        m_s_flt.return_value.exclude.assert_called_once_with(id=new_sid)
        revoke_kw = m_s_flt.return_value.exclude.return_value.update.call_args.kwargs
        assert revoke_kw["revoked_reason"] == "MFA_ENROLLED"
        # Pending key stays intact until transaction commits
        assert cache.get(pending_key) is not None
        assert len(on_commit_callbacks) == 1
        on_commit_callbacks[0]()  # type: ignore[operator]
        assert cache.get(pending_key) is None

    # Late TenantAccessDeniedError does not register pending-key deletion on commit
    uid3 = uuid.uuid4()
    sec3 = generate_totp_secret()
    pending_key3 = f"auth:mfa_pending:{uid3}:{sid}"
    cache.set(pending_key3, encrypt_totp_secret(sec3), timeout=300)
    enrolling_user.id = uid3
    enrolling_user.mfa_enabled = False
    pending_sess.user_id = uid3
    pending_sess.revoked_at = None
    callbacks_fail: list[object] = []
    with (
        patch("apps.permissions.auth_services.transaction.atomic", _noop_cm),
        patch(
            "apps.permissions.auth_services.transaction.on_commit",
            side_effect=lambda fn, *a, **kw: callbacks_fail.append(fn),
        ),
        patch(
            "apps.permissions.auth_services.User.objects.select_for_update"
        ) as m_u_sel,
        patch(
            "apps.permissions.auth_services.UserSession.objects.select_for_update"
        ) as m_s_sel,
        patch(
            "apps.permissions.auth_services._load_membership_if_active",
            return_value=(None, None),
        ),
        pytest.raises(TenantAccessDeniedError),
    ):
        m_u_sel.return_value.filter.return_value.first.return_value = enrolling_user
        m_s_sel.return_value.filter.return_value.first.return_value = pending_sess
        verify_totp_enrollment_or_challenge(
            user=enrolling_user,
            session=pending_sess,
            code=generate_totp_code(sec3),
        )
    assert callbacks_fail == []
    assert cache.get(pending_key3) is not None

    # check_mfa_gate_for_context enforces MFA whenever mfa_enabled is True
    rbac_no_mfa = SimpleNamespace(requires_mfa=False)
    pre_mfa_ctx = SimpleNamespace(
        membership=SimpleNamespace(status="ACTIVE"),
        user=SimpleNamespace(mfa_enabled=True, is_platform_admin=False),
        mfa_verified=False,
    )
    with (
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=rbac_no_mfa,
        ),
        pytest.raises(LabOpsAPIError) as exc_gate,
    ):
        check_mfa_gate_for_context(pre_mfa_ctx)  # type: ignore[arg-type]
    assert exc_gate.value.status_code == 403
    assert exc_gate.value.error_code == "MFA_ENROLLMENT_REQUIRED"

    # HTTP pre-MFA blocking on /sessions/, /logout-all/, /switch-tenant/
    client = APIClient(enforce_csrf_checks=True)
    client.get("/api/v1/auth/csrf/")
    csrf_tok = client.cookies["csrftoken"].value
    client.cookies[ACCESS_COOKIE_NAME] = issue_access_jwt(
        user_id=uid, session_id=sid, tenant_id=tid, membership_id=None, mfa=False
    )
    pre_mfa_user = SimpleNamespace(
        id=uid,
        email="mfauser@alpha.edu",
        status="ACTIVE",
        is_authenticated=True,
        is_platform_admin=False,
        mfa_enabled=True,
    )
    pre_mfa_sess = SimpleNamespace(
        id=sid,
        user=pre_mfa_user,
        user_id=uid,
        active_tenant_id=tid,
        token_family_id=uuid.uuid4(),
        mfa_verified_at=None,
        revoked_at=None,
        expires_at=timezone.now() + timedelta(days=1),
    )
    active_tenant = SimpleNamespace(id=tid, name="Alpha", slug="alpha", status="ACTIVE")
    active_mem = SimpleNamespace(id=uuid.uuid4(), tenant_id=tid, status="ACTIVE")
    with (
        patch("apps.organizations.auth.tenant_context", _noop_cm),
        patch("apps.permissions.auth_views.tenant_context", _noop_cm),
        patch(
            "apps.permissions.auth_views.evaluate_membership_rbac",
            return_value=SimpleNamespace(requires_mfa=False),
        ),
        patch("apps.organizations.auth.UserSession.objects.select_related") as m_mw_s,
        patch("apps.organizations.auth.Tenant.objects.filter") as m_mw_t,
        patch("apps.organizations.auth.Membership.objects.filter") as m_mw_m,
    ):
        m_mw_s.return_value.filter.return_value.first.return_value = pre_mfa_sess
        m_mw_t.return_value.exclude.return_value.first.return_value = active_tenant
        m_mw_m.return_value.first.return_value = active_mem

        assert client.get("/api/v1/auth/sessions/").status_code == 403
        assert (
            client.post(
                "/api/v1/auth/logout-all/",
                {},
                format="json",
                HTTP_X_CSRFTOKEN=csrf_tok,
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/auth/switch-tenant/",
                {"tenant_id": str(tid)},
                format="json",
                HTTP_X_CSRFTOKEN=csrf_tok,
            ).status_code
            == 403
        )


def test_h06_invite_reinvite_login_csrf_and_logout_family_revocation() -> None:
    """Invite guards, re-invite scope cleanup, Login CSRF, and Logout family revoke."""
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    existing_mem = MagicMock()
    existing_mem.id = uuid.uuid4()
    existing_mem.status = "SUSPENDED"

    # Suspended membership cannot be reactivated via invitation
    with (
        patch(
            "apps.permissions.auth_services.lookup_invitation_by_raw_token",
            return_value={
                "invitation_id": uuid.uuid4(),
                "tenant_id": tid,
                "email": "user@alpha.edu",
                "full_name": "User",
                "intended_role_ids": [str(uuid.uuid4())],
                "primary_campus_id": None,
                "primary_department_id": None,
                "status": "PENDING",
                "expires_at": timezone.now() + timedelta(days=1),
            },
        ),
        patch("apps.permissions.auth_services.User.objects.filter") as m_u_f,
        patch("apps.permissions.auth_services.tenant_context", _noop_cm),
        patch("apps.permissions.auth_services.transaction.atomic", _noop_cm),
        patch("apps.permissions.auth_services.Tenant.objects.filter") as m_t_f,
        patch(
            "apps.permissions.auth_services.Invitation.objects.select_for_update"
        ) as m_i_sfu,
        patch("apps.permissions.auth_services.Role.objects.filter") as m_r_f,
        patch("apps.permissions.auth_services.Membership.objects.filter") as m_m_f,
        patch("apps.permissions.auth_services.assert_entitlement_quota"),
        pytest.raises(TenantAccessDeniedError),
    ):
        existing_u = SimpleNamespace(
            id=uid, email="user@alpha.edu", status="ACTIVE", mfa_enabled=False
        )
        m_u_f.return_value.first.return_value = existing_u
        m_t_f.return_value.exclude.return_value.first.return_value = SimpleNamespace(
            id=tid, status="ACTIVE"
        )
        m_i_sfu.return_value.filter.return_value.first.return_value = SimpleNamespace(
            id=uuid.uuid4(),
            status="PENDING",
            expires_at=timezone.now() + timedelta(days=1),
            intended_role_ids=[str(uuid.uuid4())],
            primary_campus_id=None,
            primary_department_id=None,
            invited_by_membership_id=None,
        )
        m_r_f.return_value = [
            SimpleNamespace(id=uuid.uuid4(), default_scope="DEPARTMENT")
        ]
        m_m_f.return_value.first.return_value = existing_mem
        accept_invitation_and_login(raw_token="t" * 40, authenticated_user=existing_u)

    # Re-inviting an inactive member resets scoped arrays & clears old overrides
    revoked_mem = MagicMock()
    revoked_mem.id = uuid.uuid4()
    revoked_mem.status = "REVOKED"
    revoked_mem.scoped_campus_ids = [str(uuid.uuid4())]
    revoked_mem.scoped_department_ids = [str(uuid.uuid4())]
    revoked_mem.permission_version = 2
    revoked_mem.joined_at = timezone.now()
    new_campus = uuid.uuid4()
    inv_row = MagicMock()
    inv_row.status = "PENDING"
    inv_row.expires_at = timezone.now() + timedelta(days=1)
    inv_row.intended_role_ids = [str(uuid.uuid4())]
    inv_row.primary_campus_id = new_campus
    inv_row.primary_department_id = None
    inv_row.invited_by_membership_id = None

    with (
        patch(
            "apps.permissions.auth_services.lookup_invitation_by_raw_token",
            return_value={
                "invitation_id": uuid.uuid4(),
                "tenant_id": tid,
                "email": "user@alpha.edu",
                "full_name": "User",
                "intended_role_ids": inv_row.intended_role_ids,
                "primary_campus_id": new_campus,
                "primary_department_id": None,
                "status": "PENDING",
                "expires_at": timezone.now() + timedelta(days=1),
            },
        ),
        patch("apps.permissions.auth_services.User.objects.filter") as m_u_f2,
        patch("apps.permissions.auth_services.tenant_context", _noop_cm),
        patch("apps.permissions.auth_services.transaction.atomic", _noop_cm),
        patch("apps.permissions.auth_services.Tenant.objects.filter") as m_t_f2,
        patch(
            "apps.permissions.auth_services.Invitation.objects.select_for_update"
        ) as m_i_sfu2,
        patch("apps.permissions.auth_services.Role.objects.filter") as m_r_f2,
        patch("apps.permissions.auth_services.Membership.objects.filter") as m_m_f2,
        patch(
            "apps.permissions.auth_services.MembershipPermission.objects.filter"
        ) as m_mp_f,
        patch("apps.permissions.auth_services.MembershipRole.objects.filter"),
        patch("apps.permissions.auth_services.MembershipRole.objects.bulk_create"),
        patch("apps.permissions.auth_services.AuditService.log_tenant_event"),
        patch("apps.permissions.auth_services.assert_entitlement_quota"),
        patch(
            "apps.permissions.auth_services._create_session_for_user",
            return_value=MagicMock(),
        ),
    ):
        existing_u2 = SimpleNamespace(
            id=uid, email="user@alpha.edu", status="ACTIVE", mfa_enabled=False
        )
        m_u_f2.return_value.first.return_value = existing_u2
        m_t_f2.return_value.exclude.return_value.first.return_value = SimpleNamespace(
            id=tid, status="ACTIVE"
        )
        m_i_sfu2.return_value.filter.return_value.first.return_value = inv_row
        m_r_f2.return_value = [
            SimpleNamespace(
                id=uuid.uuid4(), slug="campus_admin", default_scope="CAMPUS"
            )
        ]
        m_m_f2.return_value.first.return_value = revoked_mem
        accept_invitation_and_login(raw_token="t" * 40, authenticated_user=existing_u2)
        assert revoked_mem.scoped_campus_ids == [str(new_campus)]
        assert revoked_mem.scoped_department_ids == []
        m_mp_f.return_value.delete.assert_called_once()

    # LoginView CSRF check & token rotation + LogoutView family revocation
    client = APIClient(enforce_csrf_checks=True)
    # Missing CSRF rejected 403
    no_csrf = client.post(
        "/api/v1/auth/login/",
        {"email": "u@alpha.edu", "password": "Password!123"},
        format="json",
    )
    assert no_csrf.status_code == 403

    client.get("/api/v1/auth/csrf/")
    old_csrf = client.cookies["csrftoken"].value
    tok_ns = SimpleNamespace(
        user=SimpleNamespace(
            id=uid,
            email="u@alpha.edu",
            full_name="User",
            phone="",
            status="ACTIVE",
            is_platform_admin=False,
            mfa_enabled=False,
        ),
        session=SimpleNamespace(id=uuid.uuid4()),
        membership=None,
        tenant_id=None,
        access_jwt="jwt_tok",
        refresh_token="ref_tok" * 6,
        mfa_required=False,
        mfa_enrollment_required=False,
        challenge_token=None,
    )
    with (
        patch("apps.permissions.auth_views.check_login_rate_limit"),
        patch(
            "apps.permissions.auth_views.authenticate_with_password",
            return_value=tok_ns,
        ),
        patch(
            "apps.permissions.auth_views.build_auth_context_payload",
            return_value={"user": {"email": "u@alpha.edu"}},
        ),
    ):
        ok_login = client.post(
            "/api/v1/auth/login/",
            {"email": "u@alpha.edu", "password": "Password!123"},
            format="json",
            HTTP_X_CSRFTOKEN=old_csrf,
        )
        assert ok_login.status_code == 200
        assert ok_login.cookies["csrftoken"].value != old_csrf

    fam_id = uuid.uuid4()
    logout_sess = SimpleNamespace(
        id=uuid.uuid4(), user_id=uid, active_tenant_id=None, token_family_id=fam_id
    )
    new_csrf = client.cookies["csrftoken"].value
    client.cookies[REFRESH_COOKIE_NAME] = "refresh_secret_" * 4
    with (
        patch("apps.permissions.auth_views.UserSession.objects.select_related") as m_sr,
        patch("apps.permissions.auth_views.UserSession.objects.filter") as m_lflt,
    ):
        m_sr.return_value.filter.return_value.first.return_value = logout_sess
        res_out = client.post(
            "/api/v1/auth/logout/",
            {},
            format="json",
            HTTP_X_CSRFTOKEN=new_csrf,
        )
        assert res_out.status_code == 200
        m_lflt.assert_called_once_with(token_family_id=fam_id, revoked_at__isnull=True)
        assert m_lflt.return_value.update.call_args.kwargs["revoked_reason"] == "LOGOUT"


def test_c04_h01_h03_rbac_campus_scope_and_platform_guards() -> None:
    """C04 campus_admin, H01 overrides without role__slug, H03, C05 & evaluator."""
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    mid = uuid.uuid4()
    campus_scope = ScopeResolver(
        SimpleNamespace(
            id=mid,
            scope_level=ScopeLevel.CAMPUS,
            scoped_campus_ids=[str(uuid.uuid4())],
            scoped_department_ids=[],
            primary_campus_id=None,
            primary_department_id=None,
        )  # type: ignore[arg-type]
    )

    # C04: campus_admin cannot mutate protected or TENANT-scoped system roles
    auditor_role = SimpleNamespace(
        id=uuid.uuid4(),
        slug="auditor",
        default_scope=ScopeLevel.TENANT,
        is_system_role=True,
        is_portal_role=False,
        is_active=True,
        permission_codes=["organization.audit.view"],
    )
    with pytest.raises(PermissionDeniedDomainError):
        update_custom_or_system_role(
            tenant_id=tid,
            role=auditor_role,  # type: ignore[arg-type]
            is_active=False,
            actor_user_id=uid,
            actor_membership_id=mid,
            caller_roles={"campus_admin"},
            caller_permissions={"organization.roles.manage"},
            caller_scope=campus_scope,
        )

    # C04: campus_admin cannot delete TENANT-scoped custom role
    tenant_custom = SimpleNamespace(
        id=uuid.uuid4(),
        slug="tenant_custom",
        default_scope=ScopeLevel.TENANT,
        is_system_role=False,
        is_portal_role=False,
    )
    with pytest.raises(PermissionDeniedDomainError):
        delete_custom_role(
            tenant_id=tid,
            role=tenant_custom,  # type: ignore[arg-type]
            actor_user_id=uid,
            actor_membership_id=mid,
            caller_roles={"campus_admin"},
            caller_scope=campus_scope,
        )

    # H01: replace_membership_overrides queries MembershipRole+Role (no role__slug)
    perm_ok = MagicMock(
        code="labops.assets.view", is_platform_only=False, module_namespace="labops"
    )
    target_member = SimpleNamespace(
        id=uuid.uuid4(), scope_level=ScopeLevel.CAMPUS, permission_version=1
    )
    rid = uuid.uuid4()
    with (
        patch("apps.permissions.role_services.MembershipRole.objects.filter") as m_mr,
        patch("apps.permissions.role_services.Role.objects.filter") as m_r,
        patch(
            "apps.permissions.role_services.Permission.objects.filter",
            return_value=[perm_ok],
        ),
        patch("apps.permissions.role_services.transaction.atomic", _noop_cm),
        patch("apps.permissions.role_services.MembershipPermission.objects.filter"),
        patch(
            "apps.permissions.role_services.assign_membership_permission_override",
            return_value=SimpleNamespace(permission=perm_ok, effect="GRANT"),
        ),
        patch("apps.permissions.role_services.Membership.objects.filter") as m_mf,
        patch("apps.permissions.role_services.AuditService.log_tenant_event"),
    ):
        m_mr.return_value.values_list.return_value = [rid]
        m_r.return_value.values_list.return_value = ["faculty_member"]
        ov = replace_membership_overrides(
            tenant_id=tid,
            membership=target_member,  # type: ignore[arg-type]
            overrides=[
                {
                    "permission_code": "labops.assets.view",
                    "effect": "GRANT",
                    "reason": "ok",
                }
            ],
            actor_user_id=uid,
            actor_membership_id=mid,
            caller_roles={"institution_admin"},
            caller_permissions={"organization.roles.manage", "labops.assets.view"},
            caller_scope=campus_scope,
        )
        assert len(ov) == 1
        assert "id__in" in m_r.call_args.kwargs
        m_mf.return_value.update.assert_called_once()

        # Non-owner cannot GRANT permission they do not hold
        with pytest.raises(PermissionDeniedDomainError):
            replace_membership_overrides(
                tenant_id=tid,
                membership=target_member,  # type: ignore[arg-type]
                overrides=[
                    {
                        "permission_code": "labops.assets.view",
                        "effect": "GRANT",
                        "reason": "esc",
                    }
                ],
                actor_user_id=uid,
                actor_membership_id=mid,
                caller_roles={"institution_admin"},
                caller_permissions={"organization.roles.manage"},
                caller_scope=campus_scope,
            )

    # H03 & campus/dept guards: sole-default scope & scoped deletion conflict
    c_id = uuid.uuid4()
    d_id = uuid.uuid4()
    with patch("apps.organizations.org_services.active_tenant_id", return_value=tid):
        with pytest.raises(PermissionDeniedDomainError):
            update_campus(
                tenant_id=tid,
                campus=SimpleNamespace(id=c_id, is_default=False, code="C2"),  # type: ignore[arg-type]
                is_default=True,
                actor_user_id=uid,
                actor_membership_id=mid,
                caller_scope=campus_scope,
            )

        with (
            patch("apps.organizations.org_services.Department.objects.filter") as m_df,
            patch("apps.organizations.org_services.Membership.objects.filter") as m_mf,
            pytest.raises(LabOpsAPIError) as exc_cdel,
        ):
            m_df.return_value.exists.return_value = False
            m_mf.return_value.exists.return_value = False
            m_mf.return_value.__iter__.return_value = iter(
                [SimpleNamespace(scoped_campus_ids=[str(c_id)])]
            )
            delete_campus(
                tenant_id=tid,
                campus=SimpleNamespace(id=c_id, is_default=False, code="C2"),  # type: ignore[arg-type]
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        assert exc_cdel.value.status_code == 409

        with (
            patch("apps.organizations.org_services.Membership.objects.filter") as m_mf2,
            pytest.raises(LabOpsAPIError) as exc_ddel,
        ):
            m_mf2.return_value.exists.return_value = False
            m_mf2.return_value.__iter__.return_value = iter(
                [SimpleNamespace(scoped_department_ids=[str(d_id)])]
            )
            delete_department(
                tenant_id=tid,
                department=SimpleNamespace(id=d_id, code="D2"),  # type: ignore[arg-type]
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        assert exc_ddel.value.status_code == 409

        with (
            patch("apps.organizations.org_services.transaction.atomic", _noop_cm),
            patch("apps.organizations.org_services.Campus.objects.filter") as m_cf,
            pytest.raises(ValidationDomainError),
        ):
            m_cf.return_value.filter.return_value = []
            create_campus(
                tenant_id=tid,
                name="   ",
                code="BLK",
                actor_user_id=uid,
                actor_membership_id=mid,
            )

    # C05 / platform_admin: TERMINATED reactivate (409), bad target_tenant_id (400)
    term_tenant = SimpleNamespace(
        id=tid,
        status=TenantStatus.TERMINATED,
        name="Dead Uni",
        billing_email="a@b.c",
        timezone="UTC",
    )
    with (
        patch("apps.platform_admin.services.platform_admin_db_context", _noop_cm),
        patch("apps.platform_admin.services.transaction.atomic", _noop_cm),
        patch("apps.platform_admin.services.assert_platform_permission"),
        patch("apps.platform_admin.services.Tenant.objects.select_for_update") as m_ts,
        pytest.raises(LabOpsAPIError) as exc_term,
    ):
        m_ts.return_value.filter.return_value.first.return_value = term_tenant
        update_tenant_status(
            actor_user_id=uid,
            tenant_id=tid,
            new_status=TenantStatus.ACTIVE,
            reason="Attempt reactivate",
        )
    assert exc_term.value.status_code == 409

    with (
        patch("apps.platform_admin.services.platform_admin_db_context", _noop_cm),
        patch("apps.platform_admin.services.transaction.atomic", _noop_cm),
        patch("apps.platform_admin.services.assert_platform_permission"),
        patch("apps.platform_admin.services.Tenant.objects.filter") as m_tf_mfa,
        pytest.raises(ValidationDomainError),
    ):
        m_tf_mfa.return_value.exists.return_value = False
        admin_reset_user_mfa(
            actor_user_id=uid,
            target_user_id=uuid.uuid4(),
            reason="Bad target tenant check",
            target_tenant_id=uuid.uuid4(),
        )

    # Evaluator ScopeResolver.allows_object inspects secondary owner attributes
    owned_scope = ScopeResolver(
        SimpleNamespace(
            id=mid,
            scope_level=ScopeLevel.OWNED_ONLY,
            scoped_campus_ids=[],
            scoped_department_ids=[],
            primary_campus_id=None,
            primary_department_id=None,
        )  # type: ignore[arg-type]
    )
    multi_owner_obj = SimpleNamespace(
        campus_id=None,
        department_id=None,
        created_by_membership_id=uuid.uuid4(),
        assigned_to_membership_id=mid,
    )
    assert (
        owned_scope.allows_object(
            multi_owner_obj,  # type: ignore[arg-type]
            owner_attrs=("created_by_membership_id", "assigned_to_membership_id"),
        )
        is True
    )
    # Non-owned across all attributes still denied
    foreign_obj = SimpleNamespace(
        campus_id=None,
        department_id=None,
        created_by_membership_id=uuid.uuid4(),
        assigned_to_membership_id=uuid.uuid4(),
    )
    assert (
        owned_scope.allows_object(
            foreign_obj,  # type: ignore[arg-type]
            owner_attrs=("created_by_membership_id", "assigned_to_membership_id"),
        )
        is False
    )


def test_h02_phase2_migrations_reversible_and_snapshot_isolated() -> None:
    """P2-PUSH-H02: accounts/0003 & permissions/0005 reversibility + snapshot check."""
    acc_0003 = importlib.import_module(
        "apps.accounts.migrations.0003_phase2_admin_user_mfa_grants"
    )
    perm_0005 = importlib.import_module(
        "apps.permissions.migrations.0005_seed_canonical_permissions"
    )

    assert len(acc_0003.Migration.operations) == 1
    run_sql = acc_0003.Migration.operations[0]
    assert run_sql.reversible is True
    assert "GRANT UPDATE (" in run_sql.sql
    assert "REVOKE UPDATE ON users FROM labops_platform_admin" in run_sql.reverse_sql

    assert len(perm_0005._PHASE2_SEEDED_PERMISSIONS) == 52
    run_py = perm_0005.Migration.operations[0]
    assert run_py.reversible is True
    assert perm_0005.__file__ is not None
    with open(perm_0005.__file__, encoding="utf-8") as fh:
        assert "apps.permissions.catalog" not in fh.read()


def test_role_services_hardened_branches_and_coverage() -> None:
    """Cover GOV-015 gating, system-role protection & scoped dept/role checks."""
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    mid = uuid.uuid4()
    c1 = uuid.uuid4()
    c2 = uuid.uuid4()
    d1 = uuid.uuid4()
    d2 = uuid.uuid4()

    # 1. _resolve_assignable_permissions blocks proposed GOV-015 codes by default
    with (
        override_settings(LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False),
        pytest.raises(PermissionDeniedDomainError),
    ):
        _resolve_assignable_permissions(["organization.users.view"])

    # Invalid/missing codes & platform-only codes rejected
    with (
        patch("apps.permissions.role_services.Permission.objects.filter") as m_pf,
        pytest.raises(ValidationDomainError),
    ):
        m_pf.return_value = []
        _resolve_assignable_permissions(["missing.perm.code"])

    plat_perm = SimpleNamespace(
        code="platform.tenants.manage",
        is_platform_only=True,
        module_namespace="platform",
    )
    with (
        patch("apps.permissions.role_services.Permission.objects.filter") as m_pf2,
        pytest.raises(PermissionDenied),
    ):
        m_pf2.return_value = [plat_perm]
        _resolve_assignable_permissions(["platform.tenants.manage"])

    # 2. update_custom_or_system_role: non-owner cannot deactivate system role/broaden
    dept_scope = ScopeResolver(
        SimpleNamespace(
            id=mid,
            scope_level=ScopeLevel.DEPARTMENT,
            scoped_campus_ids=[str(c1)],
            scoped_department_ids=[str(d1)],
            primary_campus_id=c1,
            primary_department_id=d1,
        )  # type: ignore[arg-type]
    )
    campus_scope = ScopeResolver(
        SimpleNamespace(
            id=mid,
            scope_level=ScopeLevel.CAMPUS,
            scoped_campus_ids=[str(c1)],
            scoped_department_ids=[],
            primary_campus_id=c1,
            primary_department_id=None,
        )  # type: ignore[arg-type]
    )
    sys_dept_role = SimpleNamespace(
        id=uuid.uuid4(),
        slug="lab_manager",
        default_scope=ScopeLevel.DEPARTMENT,
        is_system_role=True,
        is_portal_role=False,
        is_active=True,
    )
    with pytest.raises(PermissionDeniedDomainError):
        update_custom_or_system_role(
            tenant_id=tid,
            role=sys_dept_role,  # type: ignore[arg-type]
            is_active=False,
            actor_user_id=uid,
            actor_membership_id=mid,
            caller_roles={"campus_admin"},
            caller_permissions={"organization.roles.manage"},
            caller_scope=campus_scope,
        )

    custom_dept_role = SimpleNamespace(
        id=uuid.uuid4(),
        slug="custom_dept",
        default_scope=ScopeLevel.DEPARTMENT,
        is_system_role=False,
        is_portal_role=False,
        is_active=True,
    )
    with (
        patch("apps.permissions.role_services.RolePermission.objects.filter") as m_rpf,
        pytest.raises(PermissionDeniedDomainError),
    ):
        m_rpf.return_value.values_list.return_value = ["labops.secret.perm"]
        update_custom_or_system_role(
            tenant_id=tid,
            role=custom_dept_role,  # type: ignore[arg-type]
            name="Renamed",
            actor_user_id=uid,
            actor_membership_id=mid,
            caller_roles={"campus_admin"},
            caller_permissions={"organization.roles.manage"},
            caller_scope=campus_scope,
        )

    # 3. update_membership_access: foreign campus dept, dept scope & unheld role perms
    target_mem = MagicMock(
        id=uuid.uuid4(),
        scope_level=ScopeLevel.DEPARTMENT,
        status="ACTIVE",
        permission_version=1,
    )
    with (
        patch("apps.permissions.role_services.Department.objects.filter") as m_df,
        pytest.raises(PermissionDeniedDomainError),
    ):
        m_df.return_value.values_list.return_value = [(d2, c2)]
        update_membership_access(
            tenant_id=tid,
            membership=target_mem,
            scoped_department_ids=[str(d2)],
            actor_user_id=uid,
            actor_membership_id=mid,
            caller_roles={"campus_admin"},
            caller_scope=campus_scope,
        )

    with (
        patch("apps.permissions.role_services.Department.objects.filter") as m_df2,
        pytest.raises(PermissionDeniedDomainError),
    ):
        m_df2.return_value.values_list.return_value = [(d2, c1)]
        update_membership_access(
            tenant_id=tid,
            membership=target_mem,
            scoped_department_ids=[str(d2)],
            actor_user_id=uid,
            actor_membership_id=mid,
            caller_roles={"department_head"},
            caller_scope=dept_scope,
        )

    foreign_role_id = uuid.uuid4()
    with (
        patch("apps.permissions.role_services.Role.objects.filter") as m_rf,
        patch("apps.permissions.role_services.RolePermission.objects.filter") as m_rpf2,
        pytest.raises(PermissionDeniedDomainError),
    ):
        m_rf.return_value = [
            SimpleNamespace(
                id=foreign_role_id,
                slug="auditor",
                default_scope=ScopeLevel.DEPARTMENT,
            )
        ]
        m_rpf2.return_value.values_list.return_value = ["organization.audit.view"]
        update_membership_access(
            tenant_id=tid,
            membership=target_mem,
            role_ids=[foreign_role_id],
            actor_user_id=uid,
            actor_membership_id=mid,
            caller_roles={"campus_admin"},
            caller_permissions={"organization.roles.manage"},
            caller_scope=campus_scope,
        )

    with (
        patch("apps.permissions.role_services.Role.objects.filter") as m_rf2,
        pytest.raises(ValidationDomainError),
    ):
        m_rf2.return_value = []
        update_membership_access(
            tenant_id=tid,
            membership=target_mem,
            role_ids=[foreign_role_id],
            actor_user_id=uid,
            actor_membership_id=mid,
            caller_roles={"institution_owner"},
        )

    with (
        patch("apps.permissions.role_services.transaction.atomic", _noop_cm),
        patch("apps.permissions.role_services.Membership.objects.filter") as m_mf_l,
        patch("apps.permissions.role_services.Role.objects.filter") as m_rf_l,
        patch(
            "apps.permissions.role_services.MembershipRole.objects.filter"
        ) as m_mrf_l,
        pytest.raises(PermissionDeniedDomainError),
    ):
        m_mf_l.return_value.select_for_update.return_value.first.return_value = (
            target_mem
        )
        m_rf_l.return_value.first.return_value = SimpleNamespace(
            id=uuid.uuid4(), slug="institution_owner"
        )
        m_mrf_l.return_value.exists.return_value = True
        update_membership_access(
            tenant_id=tid,
            membership=target_mem,
            status_value="SUSPENDED",
            actor_user_id=uid,
            actor_membership_id=mid,
            caller_roles={"institution_admin"},
        )
