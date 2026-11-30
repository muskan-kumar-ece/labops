"""Offline Phase-2 unit tests for crypto, TOTP MFA, cookies, CSRF & rate limits."""

from __future__ import annotations

import uuid
from contextlib import nullcontext
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.core.cache import cache
from django.http import HttpResponse
from django.middleware.csrf import get_token
from django.test import RequestFactory, override_settings
from django.utils import timezone
from rest_framework.exceptions import Throttled
from rest_framework.request import Request

from apps.accounts.auth_crypto import (
    ACCESS_COOKIE_NAME,
    REFRESH_COOKIE_NAME,
    REFRESH_COOKIE_PATH,
    build_otpauth_uri,
    clear_auth_cookies,
    consume_backup_code,
    decode_mfa_challenge_token,
    decrypt_totp_secret,
    encrypt_totp_secret,
    generate_backup_codes,
    generate_totp_code,
    generate_totp_secret,
    hash_token,
    issue_access_jwt,
    issue_mfa_challenge_token,
    set_auth_cookies,
    verify_totp_code,
)
from apps.accounts.password_reset import (
    consume_password_reset_token,
    create_password_reset_token,
)
from apps.accounts.rate_limit import check_login_rate_limit
from apps.core.exceptions import LabOpsAPIError
from apps.core.middleware import bind_verified_request_context
from apps.organizations.auth import LabOpsCookieJWTAuthentication

pytestmark = pytest.mark.unit


def test_totp_encryption_and_rfc6238_verification() -> None:
    secret = generate_totp_secret()
    assert len(secret) == 32
    encrypted = encrypt_totp_secret(secret)
    assert secret not in encrypted
    assert decrypt_totp_secret(encrypted) == secret

    uri = build_otpauth_uri(secret_b32=secret, email="owner@iit.edu.in")
    assert uri.startswith("otpauth://totp/")
    assert "issuer=LabOps" in uri
    assert secret in uri

    fixed_ts = 1_764_300_000.0
    code_now = generate_totp_code(secret, for_time=fixed_ts)
    assert len(code_now) == 6
    assert verify_totp_code(secret, code_now, for_time=fixed_ts) is True
    # +-30s clock skew within valid_window=1
    assert verify_totp_code(secret, code_now, for_time=fixed_ts + 30.0) is True
    assert verify_totp_code(secret, "000000", for_time=fixed_ts) is (
        code_now == "000000"
    )
    assert verify_totp_code(secret, "123", for_time=fixed_ts) is False


def test_backup_codes_single_use_consumption() -> None:
    plain, hashed = generate_backup_codes(10)
    assert len(plain) == 10
    assert len(set(hashed)) == 10

    first = plain[0]
    matched, remaining = consume_backup_code(hashed, first.lower().replace("-", " "))
    assert matched is True
    assert len(remaining) == 9

    # Replaying consumed backup code fails cleanly
    matched_again, remaining_again = consume_backup_code(remaining, first)
    assert matched_again is False
    assert len(remaining_again) == 9


def test_mfa_challenge_and_access_jwt_cookies() -> None:
    uid = uuid.uuid4()
    sid = uuid.uuid4()
    tid = uuid.uuid4()
    mid = uuid.uuid4()

    challenge = issue_mfa_challenge_token(user_id=uid, session_id=sid)
    claims = decode_mfa_challenge_token(challenge)
    assert claims["sub"] == str(uid)
    assert claims["sid"] == str(sid)
    assert claims["purpose"] == "mfa_challenge"

    access = issue_access_jwt(
        user_id=uid,
        session_id=sid,
        tenant_id=tid,
        membership_id=mid,
        mfa=True,
    )
    assert len(access.split(".")) == 3

    rf = RequestFactory()
    req = rf.post("/api/v1/auth/login/")
    resp = HttpResponse()
    set_auth_cookies(resp, req, access_jwt=access, refresh_token="r" * 48)
    assert resp.cookies[ACCESS_COOKIE_NAME].value == access
    assert bool(resp.cookies[ACCESS_COOKIE_NAME]["httponly"]) is True
    assert resp.cookies[REFRESH_COOKIE_NAME]["path"] == REFRESH_COOKIE_PATH
    assert "csrftoken" in resp.cookies

    clear_auth_cookies(resp)
    assert resp.cookies[ACCESS_COOKIE_NAME]["max-age"] == 0
    assert resp.cookies[REFRESH_COOKIE_NAME]["max-age"] == 0


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    AUTH_LOGIN_RATE_LIMIT_MAX=3,
    AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS=60,
)
def test_login_rate_limiter_enforces_429_after_threshold() -> None:
    cache.clear()
    rf = RequestFactory()
    req = rf.post("/api/v1/auth/login/", REMOTE_ADDR="198.51.100.25")
    for _ in range(3):
        check_login_rate_limit(req, "alice@iit.edu.in")
    with pytest.raises(Throttled):
        check_login_rate_limit(req, "alice@iit.edu.in")


def test_csrf_enforced_for_unsafe_cookie_authenticated_requests() -> None:
    rf = RequestFactory()
    raw_req = rf.post("/api/v1/organization/campuses/")
    raw_req._dont_enforce_csrf_checks = False  # type: ignore[attr-defined]
    user = SimpleNamespace(id=uuid.uuid4(), is_authenticated=True, status="ACTIVE")
    session = SimpleNamespace(id=uuid.uuid4(), mfa_verified_at=timezone.now())
    bind_verified_request_context(
        raw_req,
        tenant_id=uuid.uuid4(),
        user=user,
        session=session,
        membership=None,
        mfa_verified=True,
    )
    auth = LabOpsCookieJWTAuthentication()
    drf_req = Request(raw_req)
    with pytest.raises(LabOpsAPIError) as exc_info:
        auth.authenticate(drf_req)
    assert exc_info.value.default_code == "CSRF_VALIDATION_FAILED" or (
        exc_info.value.get_codes() == "CSRF_VALIDATION_FAILED"
    )

    # Now supply matching CSRF cookie & X-CSRFToken header
    csrf_req = rf.post("/api/v1/organization/campuses/")
    csrf_req._dont_enforce_csrf_checks = False  # type: ignore[attr-defined]
    token = get_token(csrf_req)
    csrf_req.COOKIES["csrftoken"] = token
    csrf_req.META["HTTP_X_CSRFTOKEN"] = token
    bind_verified_request_context(
        csrf_req,
        tenant_id=uuid.uuid4(),
        user=user,
        session=session,
        membership=None,
        mfa_verified=True,
    )
    result = auth.authenticate(Request(csrf_req))
    assert result == (user, session)


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
def test_password_reset_token_single_use_and_active_only() -> None:
    cache.clear()
    disabled_user = SimpleNamespace(
        id=uuid.uuid4(),
        status="DISABLED",
        password_changed_at=timezone.now(),
    )
    assert create_password_reset_token(disabled_user) is None  # type: ignore[arg-type]

    changed_at = timezone.now() - timedelta(days=1)
    active_user = MagicMock()
    active_user.id = uuid.uuid4()
    active_user.email = "alice@iit.edu.in"
    active_user.full_name = "Alice Owner"
    active_user.phone = ""
    active_user.status = "ACTIVE"
    active_user.password_changed_at = changed_at

    raw_token = create_password_reset_token(active_user)
    assert raw_token is not None
    assert cache.get(f"auth:pwreset:{hash_token(raw_token)}") is not None

    with (
        patch("apps.accounts.password_reset.transaction.atomic"),
        patch(
            "apps.accounts.password_reset.transaction.on_commit",
            side_effect=lambda fn, *a, **kw: fn(),
        ),
        patch("apps.accounts.password_reset.User.objects.select_for_update") as m_sel,
        patch(
            "apps.accounts.password_reset.UserSession.objects.filter"
        ) as m_sess_filter,
    ):
        m_sel.return_value.filter.return_value.first.return_value = active_user
        # Weak password raises ValidationDomainError WITHOUT consuming reset token
        from apps.core.exceptions import ValidationDomainError

        with pytest.raises(ValidationDomainError):
            consume_password_reset_token(raw_token=raw_token, new_password="123")
        assert cache.get(f"auth:pwreset:{hash_token(raw_token)}") is not None

        consumed = consume_password_reset_token(
            raw_token=raw_token,
            new_password="NewStrongPassword!99",
        )
        assert consumed is active_user
        active_user.set_password.assert_called_once_with("NewStrongPassword!99")
        m_sess_filter.return_value.update.assert_called_once()

        # Replaying same reset token fails because cache key was burned
        assert (
            consume_password_reset_token(
                raw_token=raw_token,
                new_password="AnotherPassword!99",
            )
            is None
        )


def test_phase2_http_routes_resolve_and_fail_closed_unauthenticated() -> None:
    from rest_framework.test import APIClient

    client = APIClient()
    csrf_resp = client.get("/api/v1/auth/csrf/")
    assert csrf_resp.status_code == 200
    assert "csrftoken" in csrf_resp.cookies

    for protected in (
        "/api/v1/auth/me/",
        "/api/v1/auth/memberships/",
        "/api/v1/auth/sessions/",
        "/api/v1/organization/profile/",
        "/api/v1/organization/campuses/",
        "/api/v1/organization/roles/",
        "/api/v1/organization/memberships/",
        "/api/v1/platform/tenants/",
        "/api/v1/platform/audit-logs/",
    ):
        resp = client.get(protected)
        assert resp.status_code == 401
        assert resp.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"

    with patch("apps.permissions.auth_views.User.objects.filter") as m_ufilter:
        m_ufilter.return_value.first.return_value = None
        reset_req = client.post(
            "/api/v1/auth/password-reset/request/",
            {"email": "nonexistent@labops.edu.in"},
            format="json",
        )
        assert reset_req.status_code == 200


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    AUTH_MFA_RATE_LIMIT_MAX=2,
    AUTH_INVITATION_RATE_LIMIT_MAX=2,
    AUTH_PASSWORD_RESET_RATE_LIMIT_MAX=2,
)
def test_totp_replay_rate_limits_and_password_reset_edge_cases() -> None:
    from apps.accounts.auth_crypto import (
        SESSION_HINT_COOKIE_NAME,
        verify_and_consume_totp_code,
    )
    from apps.accounts.rate_limit import (
        check_invitation_verify_rate_limit,
        check_mfa_rate_limit,
        check_password_reset_rate_limit,
        extract_client_ip,
    )
    from apps.organizations.auth import _decode_access_jwt

    cache.clear()
    uid = uuid.uuid4()
    secret = generate_totp_secret()
    fixed_ts = 1_764_300_000.0
    code = generate_totp_code(secret, for_time=fixed_ts)

    assert (
        verify_and_consume_totp_code(
            user_id=uid, secret_b32=secret, code=code, for_time=fixed_ts
        )
        is True
    )
    # Replaying identical TOTP code within the 30s/90s window fails cleanly
    assert (
        verify_and_consume_totp_code(
            user_id=uid, secret_b32=secret, code=code, for_time=fixed_ts
        )
        is False
    )

    # Wrong JWT purpose is rejected
    import jwt

    challenge = issue_mfa_challenge_token(user_id=uid, session_id=uuid.uuid4())
    with pytest.raises(jwt.InvalidTokenError):
        _decode_access_jwt(challenge)
    with pytest.raises(jwt.InvalidTokenError):
        decode_mfa_challenge_token(
            issue_access_jwt(
                user_id=uid,
                session_id=uuid.uuid4(),
                tenant_id=None,
                membership_id=None,
                mfa=False,
            )
        )

    # SESSION_HINT_COOKIE_NAME cleared cleanly
    resp = HttpResponse()
    clear_auth_cookies(resp)
    assert resp.cookies[SESSION_HINT_COOKIE_NAME]["max-age"] == 0

    # Rate limiters & X-Forwarded-For IP extraction
    rf = RequestFactory()
    proxied = rf.post(
        "/api/v1/auth/invitations/verify/",
        HTTP_X_FORWARDED_FOR="203.0.113.10, 10.0.0.1",
    )
    with override_settings(TRUSTED_PROXY_IPS=[]):
        assert extract_client_ip(proxied) == "127.0.0.1"
    with override_settings(TRUSTED_PROXY_IPS=["127.0.0.1"]):
        assert extract_client_ip(proxied) == "10.0.0.1"
    with override_settings(TRUSTED_PROXY_IPS=["127.0.0.1", "10.0.0.1"]):
        assert extract_client_ip(proxied) == "203.0.113.10"

    check_mfa_rate_limit(proxied, uid)
    check_mfa_rate_limit(proxied, uid)
    with pytest.raises(Throttled):
        check_mfa_rate_limit(proxied, uid)

    check_invitation_verify_rate_limit(proxied)
    check_invitation_verify_rate_limit(proxied)
    with pytest.raises(Throttled):
        check_invitation_verify_rate_limit(proxied)

    check_password_reset_rate_limit(proxied, "bob@iit.edu.in")
    check_password_reset_rate_limit(proxied, "bob@iit.edu.in")
    with pytest.raises(Throttled):
        check_password_reset_rate_limit(proxied, "bob@iit.edu.in")

    # Password reset edge branches: short token, invalid uid, changed_at mismatch
    assert consume_password_reset_token(raw_token="short", new_password="x") is None
    bad_uid_tok = "b" * 32
    cache.set(
        f"auth:pwreset:{hash_token(bad_uid_tok)}",
        {"user_id": "not-a-uuid", "password_changed_at": "2026-01-01"},
        timeout=60,
    )
    assert (
        consume_password_reset_token(
            raw_token=bad_uid_tok, new_password="ValidPass!2026"
        )
        is None
    )


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
def test_auth_services_and_middleware_full_lifecycle_offline() -> None:
    from contextlib import contextmanager

    from django.http import HttpResponse as DjangoHttpResponse

    from apps.core.exceptions import (
        AuthenticationRequiredError,
        TenantAccessDeniedError,
        ValidationDomainError,
    )
    from apps.organizations.auth import VerifiedSessionTenantMiddleware
    from apps.permissions.auth_services import (
        AuthSessionTokens,
        accept_invitation_and_login,
        authenticate_with_password,
        build_auth_context_payload,
        lookup_invitation_by_raw_token,
        lookup_user_memberships,
        resolve_challenge_or_session,
        rotate_refresh_session,
        start_totp_enrollment,
        verify_totp_enrollment_or_challenge,
    )

    @contextmanager
    def _noop_cm(*args: object, **kwargs: object):
        yield

    cache.clear()
    uid = uuid.uuid4()
    sid = uuid.uuid4()
    tid = uuid.uuid4()
    mid = uuid.uuid4()
    rid = uuid.uuid4()
    secret = generate_totp_secret()
    plain_codes, hashed_codes = generate_backup_codes(4)

    user = MagicMock()
    user.id = uid
    user.email = "owner@iit.edu.in"
    user.full_name = "Owner User"
    user.phone = ""
    user.status = "ACTIVE"
    user.is_authenticated = True
    user.is_platform_admin = False
    user.mfa_enabled = True
    user.mfa_secret_encrypted = encrypt_totp_secret(secret)
    user.mfa_recovery_hashes = list(hashed_codes)
    user.check_password.return_value = True

    tenant = SimpleNamespace(
        id=tid,
        name="IIT Demo",
        slug="iit-demo",
        institution_type="UNIVERSITY",
        status="ACTIVE",
        timezone="Asia/Kolkata",
    )
    membership = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        user_id=uid,
        scope_level="TENANT",
        primary_campus_id=None,
        primary_department_id=None,
        scoped_campus_ids=[],
        scoped_department_ids=[],
        permission_version=1,
        status="ACTIVE",
    )
    session = MagicMock()
    session.id = sid
    session.user = user
    session.user_id = uid
    session.active_tenant_id = tid
    session.token_family_id = uuid.uuid4()
    session.mfa_verified_at = timezone.now()
    session.refresh_token_hash = hash_token("r" * 48)
    session.replaced_by_id = None
    session.revoked_at = None
    session.expires_at = timezone.now() + timedelta(days=5)
    session.ip_address = "127.0.0.1"
    session.user_agent = "pytest"

    # 1. VerifiedSessionTenantMiddleware valid, revoked, mismatch & suspended tenant
    mw = VerifiedSessionTenantMiddleware(lambda req: DjangoHttpResponse("ok"))
    rf = RequestFactory()
    access = issue_access_jwt(
        user_id=uid, session_id=sid, tenant_id=tid, membership_id=mid, mfa=True
    )
    with (
        patch("apps.core.middleware.tenant_context", _noop_cm),
        patch("apps.organizations.auth.tenant_context", _noop_cm),
        patch("apps.organizations.auth.UserSession.objects.select_related") as m_us,
        patch("apps.organizations.auth.Tenant.objects.filter") as m_tf,
        patch("apps.organizations.auth.Membership.objects.filter") as m_mf,
    ):
        m_us.return_value.filter.return_value.first.return_value = session
        m_tf.return_value.exclude.return_value.first.return_value = tenant
        m_mf.return_value.first.return_value = membership
        req_ok = rf.get("/api/v1/auth/me/")
        req_ok.COOKIES[ACCESS_COOKIE_NAME] = access
        assert mw(req_ok).status_code == 200
        from apps.core.middleware import get_verified_request_context

        v_ctx = get_verified_request_context(req_ok)
        assert v_ctx is not None and v_ctx.tenant_id == tid

        # Session mismatch fails closed
        session.active_tenant_id = uuid.uuid4()
        req_mis = rf.get("/api/v1/auth/me/")
        req_mis.COOKIES[ACCESS_COOKIE_NAME] = access
        mw(req_mis)
        assert req_mis.user.is_anonymous
        session.active_tenant_id = tid

        # Inactive tenant/membership fails closed
        m_tf.return_value.exclude.return_value.first.return_value = None
        req_susp = rf.get("/api/v1/auth/me/")
        req_susp.COOKIES[ACCESS_COOKIE_NAME] = access
        mw(req_susp)
        assert req_susp.user.is_anonymous

        # Bad JWT fails closed
        req_bad = rf.get("/api/v1/auth/me/")
        req_bad.COOKIES[ACCESS_COOKIE_NAME] = "not.a.jwt"
        mw(req_bad)
        assert req_bad.user.is_anonymous

    # 2. lookup_user_memberships & lookup_invitation_by_raw_token
    mock_cursor = MagicMock()
    mock_cursor.fetchall.return_value = [
        (str(mid), str(tid), "IIT", "iit", "ACTIVE", "ACTIVE"),
        (str(uuid.uuid4()), str(tid), "Dead", "dead", "TERMINATED", "ACTIVE"),
    ]
    mock_cursor.fetchone.return_value = (
        str(uuid.uuid4()),
        str(tid),
        "IIT",
        "iit",
        "new@iit.edu.in",
        "New User",
        [str(rid)],
        None,
        None,
        "PENDING",
        timezone.now() + timedelta(hours=24),
    )
    mock_cm = MagicMock()
    mock_cm.__enter__.return_value = mock_cursor
    with patch(
        "apps.permissions.auth_services.connection.cursor", return_value=mock_cm
    ):
        rows = lookup_user_memberships(uid)
        assert len(rows) == 1
        assert rows[0]["tenant_id"] == tid
        inv = lookup_invitation_by_raw_token("t" * 40)
        assert inv is not None and inv["email"] == "new@iit.edu.in"
        assert lookup_invitation_by_raw_token("short") is None

    # 3. authenticate_with_password & MFA challenge verify
    with (
        patch("apps.permissions.auth_services.User.objects.filter") as m_uf,
        patch(
            "apps.permissions.auth_services.lookup_user_memberships",
            return_value=[
                {
                    "membership_id": mid,
                    "tenant_id": tid,
                    "tenant_name": "IIT",
                    "tenant_slug": "iit",
                    "tenant_status": "ACTIVE",
                    "membership_status": "ACTIVE",
                }
            ],
        ),
        patch("apps.permissions.auth_services.tenant_context", _noop_cm),
        patch(
            "apps.permissions.auth_services._load_membership_if_active",
            return_value=(tenant, membership),
        ),
        patch(
            "apps.permissions.auth_services.evaluate_membership_rbac",
            return_value=SimpleNamespace(
                roles=("institution_owner",),
                permissions=frozenset({"organization.profile.manage"}),
                requires_mfa=True,
            ),
        ),
        patch(
            "apps.permissions.auth_services.UserSession.objects.create",
            return_value=session,
        ),
        patch("apps.permissions.auth_services.AuditService.log_tenant_event"),
    ):
        m_uf.return_value.first.return_value = user
        tokens = authenticate_with_password(
            email="owner@iit.edu.in",
            password="StrongPass!2026",
            ip_address="127.0.0.1",
            user_agent="pytest",
        )
        assert isinstance(tokens, AuthSessionTokens)
        assert tokens.mfa_required is True
        assert tokens.challenge_token is not None

        # Wrong password -> 401
        user.check_password.return_value = False
        with pytest.raises(LabOpsAPIError) as exc_bad:
            authenticate_with_password(email="owner@iit.edu.in", password="wrong")
        assert exc_bad.value.status_code == 401
        user.check_password.return_value = True

    # 4. start_totp_enrollment & verify_totp + replay + inactive tenant
    unmfa_user = MagicMock()
    unmfa_user.id = uid
    unmfa_user.email = "owner@iit.edu.in"
    unmfa_user.status = "ACTIVE"
    unmfa_user.is_platform_admin = False
    unmfa_user.mfa_enabled = False
    unmfa_user.mfa_secret_encrypted = None
    unmfa_user.mfa_recovery_hashes = []
    sess_unmfa = MagicMock()
    sess_unmfa.id = sid
    sess_unmfa.user = unmfa_user
    sess_unmfa.user_id = uid
    sess_unmfa.active_tenant_id = tid
    sess_unmfa.token_family_id = uuid.uuid4()
    sess_unmfa.mfa_verified_at = None
    sess_unmfa.revoked_at = None
    sess_unmfa.expires_at = timezone.now() + timedelta(days=1)
    sess_unmfa.ip_address = "127.0.0.1"
    sess_unmfa.user_agent = "pytest"
    enr_secret, enr_uri = start_totp_enrollment(user=unmfa_user, session=sess_unmfa)
    assert enr_uri.startswith("otpauth://totp/")
    totp_now = generate_totp_code(enr_secret)
    with (
        patch("apps.permissions.auth_services.transaction.atomic", _noop_cm),
        patch(
            "apps.permissions.auth_services.transaction.on_commit",
            side_effect=lambda fn, *a, **kw: fn(),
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
            return_value=(tenant, membership),
        ),
        patch("apps.permissions.auth_services.UserSession.objects.filter") as m_s_filt,
        patch(
            "apps.permissions.auth_services.UserSession.objects.create",
            return_value=session,
        ),
        patch("apps.permissions.auth_services.AuditService.log_tenant_event"),
    ):
        m_u_sel.return_value.filter.return_value.first.return_value = unmfa_user
        m_s_sel.return_value.filter.return_value.first.return_value = sess_unmfa
        m_s_filt.return_value.exclude.return_value.update.return_value = 0
        m_s_filt.return_value.update.return_value = 1
        verified_toks, backup_plain = verify_totp_enrollment_or_challenge(
            user=unmfa_user,
            session=sess_unmfa,
            code=totp_now,
        )
        assert len(backup_plain) == 10
        assert verified_toks.tenant_id == tid

        # Replaying same TOTP on existing MFA session fails cleanly
        user.mfa_enabled = True
        m_s_sel.return_value.filter.return_value.first.return_value = session
        with pytest.raises(LabOpsAPIError) as exc_replay:
            verify_totp_enrollment_or_challenge(
                user=user,
                session=session,
                code=totp_now,
            )
        assert exc_replay.value.status_code == 401

        # Inactive tenant during MFA challenge fails closed with TenantAccessDeniedError
        with patch(
            "apps.permissions.auth_services._load_membership_if_active",
            return_value=(None, None),
        ):
            fresh_code = generate_totp_code(secret, for_time=1_764_399_000.0)
            with (
                patch(
                    "apps.permissions.auth_services.verify_and_consume_totp_code",
                    return_value=True,
                ),
                pytest.raises(TenantAccessDeniedError),
            ):
                verify_totp_enrollment_or_challenge(
                    user=user,
                    session=session,
                    code=fresh_code,
                )

        # Recovery backup code consumes cleanly
        m_u_sel.return_value.filter.return_value.first.return_value = user
        out_rec, extra_rec = verify_totp_enrollment_or_challenge(
            user=user,
            session=session,
            recovery_code=plain_codes[0],
        )
        assert extra_rec is None
        assert len(user.mfa_recovery_hashes) == 3

    # 5. rotate_refresh_session: valid rotation + replay family revocation
    raw_ref = "r" * 48
    with (
        patch("apps.permissions.auth_services.transaction.atomic", _noop_cm),
        patch(
            "apps.permissions.auth_services.UserSession.objects.select_for_update"
        ) as m_s_sel,
        patch("apps.permissions.auth_services.UserSession.objects.filter") as m_s_filt,
        patch(
            "apps.permissions.auth_services.UserSession.objects.create",
            return_value=SimpleNamespace(
                id=uuid.uuid4(), mfa_verified_at=timezone.now()
            ),
        ),
        patch("apps.permissions.auth_services.tenant_context", _noop_cm),
        patch(
            "apps.permissions.auth_services._load_membership_if_active",
            return_value=(tenant, membership),
        ),
        patch(
            "apps.permissions.auth_services.evaluate_membership_rbac",
            return_value=SimpleNamespace(
                roles=("institution_owner",),
                permissions=frozenset(),
                requires_mfa=False,
            ),
        ),
    ):
        sess_obj = MagicMock()
        sess_obj.id = sid
        sess_obj.user = user
        sess_obj.user_id = uid
        sess_obj.active_tenant_id = tid
        sess_obj.token_family_id = uuid.uuid4()
        sess_obj.replaced_by_id = None
        sess_obj.revoked_at = None
        sess_obj.expires_at = timezone.now() + timedelta(days=3)
        sess_obj.mfa_verified_at = timezone.now()
        sel_q = m_s_sel.return_value.select_related.return_value
        sel_q.filter.return_value.first.return_value = sess_obj
        rotated = rotate_refresh_session(raw_refresh_token=raw_ref)
        assert rotated.access_jwt

        # Replay of replaced token triggers REFRESH_TOKEN_REUSED and revokes family
        sess_obj.revoked_at = timezone.now()
        sess_obj.revoked_reason = "ROTATED"
        with pytest.raises(LabOpsAPIError) as exc_reuse:
            rotate_refresh_session(raw_refresh_token=raw_ref)
        assert exc_reuse.value.status_code == 401
        m_s_filt.return_value.update.assert_called()

        with pytest.raises(AuthenticationRequiredError):
            rotate_refresh_session(raw_refresh_token="short")

        sess_obj.revoked_at = timezone.now()
        sess_obj.revoked_reason = "LOGOUT"
        with pytest.raises(AuthenticationRequiredError):
            rotate_refresh_session(raw_refresh_token=raw_ref)

        sess_obj.revoked_at = None
        sess_obj.revoked_reason = ""
        sess_obj.expires_at = timezone.now() - timedelta(minutes=1)
        with pytest.raises(AuthenticationRequiredError):
            rotate_refresh_session(raw_refresh_token=raw_ref)

    # 6. resolve_challenge_or_session & build_auth_context_payload & accept_invitation
    challenge_tok = issue_mfa_challenge_token(user_id=uid, session_id=sid)
    with patch(
        "apps.permissions.auth_services.UserSession.objects.select_related"
    ) as m_sr:
        m_sr.return_value.filter.return_value.first.return_value = session
        ru, rs = resolve_challenge_or_session(
            session_from_auth=None, challenge_token=challenge_tok
        )
        assert ru is user and rs is session
    with pytest.raises(AuthenticationRequiredError):
        resolve_challenge_or_session(
            session_from_auth=None, challenge_token="bad.tok.x"
        )

    with (
        patch(
            "apps.permissions.auth_services.lookup_user_memberships", return_value=[]
        ),
        patch("apps.permissions.auth_services.tenant_context", _noop_cm),
        patch("apps.permissions.auth_services.Tenant.objects.filter") as m_tf2,
        patch(
            "apps.permissions.auth_services.evaluate_membership_rbac",
            return_value=SimpleNamespace(
                roles=("faculty_member",),
                permissions=frozenset({"labops.assets.view"}),
                requires_mfa=False,
            ),
        ),
        patch(
            "apps.permissions.auth_services.resolve_subscription_state",
            return_value=SimpleNamespace(
                status="ACTIVE",
                is_write_restricted=False,
                grace_period_days=15,
                expires_at="2027-01-01T00:00:00+00:00",
                grace_ends_at="2027-01-16T00:00:00+00:00",
            ),
        ),
    ):
        m_tf2.return_value.first.return_value = tenant
        ctx_payload = build_auth_context_payload(
            user=user,
            session=session,
            membership=membership,
            tenant_id=tid,  # type: ignore[arg-type]
        )
        assert ctx_payload["active_tenant"]["slug"] == "iit-demo"
        assert ctx_payload["permissions"] == ["labops.assets.view"]
        assert ctx_payload["subscription"]["status"] == "ACTIVE"

    # 7. accept_invitation_and_login existing user + rate limit + weak pw on new user
    with (
        patch(
            "apps.permissions.auth_services.lookup_invitation_by_raw_token",
            return_value={
                "invitation_id": uuid.uuid4(),
                "tenant_id": tid,
                "tenant_name": "IIT",
                "tenant_slug": "iit",
                "email": "existing@iit.edu.in",
                "full_name": "Existing",
                "intended_role_ids": [str(rid)],
                "primary_campus_id": None,
                "primary_department_id": None,
                "status": "PENDING",
                "expires_at": timezone.now() + timedelta(days=2),
            },
        ),
        patch("apps.permissions.auth_services.User.objects.filter") as m_uf2,
    ):
        existing_u = MagicMock()
        existing_u.status = "ACTIVE"
        existing_u.check_password.return_value = False
        m_uf2.return_value.first.return_value = existing_u
        req_fake = rf.post("/api/v1/auth/invitations/accept/")
        with pytest.raises(LabOpsAPIError) as exc_bad_inv_pw:
            accept_invitation_and_login(
                raw_token="t" * 40,
                password="wrong",
                http_request=req_fake,
            )
        assert exc_bad_inv_pw.value.status_code == 401

        m_uf2.return_value.first.return_value = None
        with pytest.raises(ValidationDomainError):
            accept_invitation_and_login(raw_token="t" * 40, password="123")


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
)
def test_auth_http_views_complete_flows_offline() -> None:
    from contextlib import contextmanager

    from rest_framework.test import APIClient

    @contextmanager
    def _noop_cm(*args: object, **kwargs: object):
        yield

    cache.clear()
    client = APIClient()
    uid = uuid.uuid4()
    sid = uuid.uuid4()
    tid = uuid.uuid4()
    mid = uuid.uuid4()

    user = SimpleNamespace(
        id=uid,
        email="owner@iit.edu.in",
        full_name="Owner User",
        phone="",
        status="ACTIVE",
        is_authenticated=True,
        is_platform_admin=False,
        mfa_enabled=True,
    )
    session = MagicMock()
    session.id = sid
    session.user = user
    session.user_id = uid
    session.active_tenant_id = tid
    session.mfa_verified_at = timezone.now()
    session.last_used_at = timezone.now()
    session.expires_at = timezone.now() + timedelta(days=7)
    session.revoked_at = None
    session.ip_address = "127.0.0.1"
    session.user_agent = "pytest"
    session.created_at = timezone.now()
    membership = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        user_id=uid,
        scope_level="TENANT",
        primary_campus_id=None,
        primary_department_id=None,
        scoped_campus_ids=[],
        scoped_department_ids=[],
        permission_version=1,
        status="ACTIVE",
    )
    tenant = SimpleNamespace(
        id=tid,
        name="IIT Demo",
        slug="iit-demo",
        institution_type="UNIVERSITY",
        status="ACTIVE",
        timezone="Asia/Kolkata",
    )
    tokens_ns = SimpleNamespace(
        user=user,
        session=session,
        membership=membership,
        tenant_id=tid,
        access_jwt=issue_access_jwt(
            user_id=uid, session_id=sid, tenant_id=tid, membership_id=mid, mfa=True
        ),
        refresh_token="ref" * 16,
        mfa_required=True,
        mfa_enrollment_required=False,
        challenge_token=issue_mfa_challenge_token(user_id=uid, session_id=sid),
    )

    verified_tokens_ns = SimpleNamespace(
        user=user,
        session=session,
        membership=membership,
        tenant_id=tid,
        access_jwt=tokens_ns.access_jwt,
        refresh_token=tokens_ns.refresh_token,
        mfa_required=False,
        mfa_enrollment_required=False,
        challenge_token=None,
    )

    # 1. LoginView returns MFA challenge & CSRF cookie
    with patch(
        "apps.permissions.auth_views.authenticate_with_password", return_value=tokens_ns
    ):
        login_res = client.post(
            "/api/v1/auth/login/",
            {"email": "owner@iit.edu.in", "password": "Password!2026"},
            format="json",
        )
        assert login_res.status_code == 200
        assert login_res.json()["mfa_required"] is True
        assert "csrftoken" in login_res.cookies

    # 2. MFAEnrollView & MFAVerifyView work even with stale expired access cookie
    client.cookies[ACCESS_COOKIE_NAME] = "expired.stale.jwt"
    with (
        patch(
            "apps.permissions.auth_views.resolve_challenge_or_session",
            return_value=(user, session),
        ),
        patch(
            "apps.permissions.auth_views.start_totp_enrollment",
            return_value={
                "secret": "JBSWY3DPEHPK3PXP",
                "otpauth_uri": "otpauth://totp/x",
            },
        ),
        patch(
            "apps.permissions.auth_views.verify_totp_enrollment_or_challenge",
            return_value=(verified_tokens_ns, ["ABCD-EFGH"]),
        ),
        patch(
            "apps.permissions.auth_views.build_auth_context_payload",
            return_value={"user": {"email": "owner@iit.edu.in"}, "mfa_verified": True},
        ),
    ):
        enroll_res = client.post(
            "/api/v1/auth/mfa/enroll/",
            {"challenge_token": tokens_ns.challenge_token},
            format="json",
        )
        assert enroll_res.status_code == 200
        verify_res = client.post(
            "/api/v1/auth/mfa/verify/",
            {"challenge_token": tokens_ns.challenge_token, "code": "123456"},
            format="json",
        )
        assert verify_res.status_code == 200
        assert (
            verify_res.cookies[ACCESS_COOKIE_NAME].value
            == verified_tokens_ns.access_jwt
        )

    # 3. RefreshTokenView clears cookies on 401 failure & rotates on 200
    client.cookies[ACCESS_COOKIE_NAME] = ""
    client.cookies[REFRESH_COOKIE_NAME] = "ref" * 16
    with (
        patch(
            "apps.permissions.auth_views.rotate_refresh_session",
            return_value=verified_tokens_ns,
        ),
        patch(
            "apps.permissions.auth_views.build_auth_context_payload",
            return_value={"user": {"email": "owner@iit.edu.in"}, "mfa_verified": True},
        ),
    ):
        ok_ref = client.post("/api/v1/auth/refresh/", {}, format="json")
        assert ok_ref.status_code == 200
        assert ACCESS_COOKIE_NAME in ok_ref.cookies

    with patch(
        "apps.permissions.auth_views.rotate_refresh_session",
        side_effect=LabOpsAPIError("Expired", code="UNAUTHORIZED", status_code=401),
    ):
        client.cookies[ACCESS_COOKIE_NAME] = ""
        bad_ref = client.post("/api/v1/auth/refresh/", {}, format="json")
        assert bad_ref.status_code == 401
        assert bad_ref.cookies[ACCESS_COOKIE_NAME]["max-age"] == 0
        assert bad_ref.cookies[REFRESH_COOKIE_NAME]["max-age"] == 0

    # 4. LogoutView works even when access cookie is expired by matching refresh hash!
    client.cookies[ACCESS_COOKIE_NAME] = "expired.invalid.jwt"
    client.cookies[REFRESH_COOKIE_NAME] = "r" * 48
    with (
        patch("apps.permissions.auth_views.tenant_context", _noop_cm),
        patch("apps.permissions.auth_views.AuditService.log_tenant_event"),
        patch("apps.permissions.auth_views.UserSession.objects") as m_logout_us,
    ):
        sr_q = m_logout_us.select_related.return_value
        sr_q.filter.return_value.first.return_value = session
        m_logout_us.filter.return_value.update.return_value = 1
        logout_res = client.post("/api/v1/auth/logout/", {}, format="json")
        assert logout_res.status_code == 200
        m_logout_us.filter.return_value.update.assert_called_once()
        assert logout_res.cookies[REFRESH_COOKIE_NAME]["max-age"] == 0

    # 5. Authenticated /me/, /memberships/, /switch-tenant/, /sessions/, /logout-all/
    client.cookies[ACCESS_COOKIE_NAME] = tokens_ns.access_jwt
    with (
        patch("apps.core.middleware.tenant_context", _noop_cm),
        patch("apps.organizations.auth.tenant_context", _noop_cm),
        patch("apps.organizations.auth.UserSession.objects.select_related") as m_us,
        patch("apps.organizations.auth.Tenant.objects.filter") as m_tf,
        patch("apps.organizations.auth.Membership.objects.filter") as m_mf,
        patch("apps.permissions.auth_views.tenant_context", _noop_cm),
        patch(
            "apps.permissions.auth_views.build_auth_context_payload",
            return_value={
                "user": {"email": "owner@iit.edu.in"},
                "active_tenant": {"id": str(tid)},
            },
        ),
        patch(
            "apps.permissions.auth_views.lookup_user_memberships",
            return_value=[
                {
                    "tenant_id": tid,
                    "membership_id": mid,
                    "tenant_name": "IIT",
                    "tenant_slug": "iit",
                    "tenant_status": "ACTIVE",
                    "membership_status": "ACTIVE",
                }
            ],
        ),
    ):
        m_us.return_value.filter.return_value.first.return_value = session
        m_tf.return_value.exclude.return_value.first.return_value = tenant
        m_mf.return_value.first.return_value = membership

        assert client.get("/api/v1/auth/me/").status_code == 200
        mems = client.get("/api/v1/auth/memberships/")
        assert mems.status_code == 200 and len(mems.json()["results"]) == 1

        with (
            patch(
                "apps.permissions.auth_views.switch_session_tenant",
                return_value=membership,
            ),
            patch("apps.permissions.auth_views.AuditService.log_tenant_event"),
        ):
            sw_res = client.post(
                "/api/v1/auth/switch-tenant/", {"tenant_id": str(tid)}, format="json"
            )
            assert sw_res.status_code == 200
            assert ACCESS_COOKIE_NAME in sw_res.cookies

        with (
            patch("apps.permissions.auth_views.UserSession.objects.filter") as m_sf,
            patch("apps.permissions.auth_views.AuditService.log_tenant_event"),
        ):
            m_sf.return_value.order_by.return_value = [session]
            s_list = client.get("/api/v1/auth/sessions/")
            assert s_list.status_code == 200 and len(s_list.json()["results"]) == 1
            m_sf.return_value.first.return_value = session
            m_sf.return_value.update.return_value = 1
            s_rev = client.delete(f"/api/v1/auth/sessions/{sid}/")
            assert s_rev.status_code == 200
            client.cookies[ACCESS_COOKIE_NAME] = tokens_ns.access_jwt
            assert (
                client.post("/api/v1/auth/logout-all/", {}, format="json").status_code
                == 200
            )

    # 6. Invitation verify/accept & password reset confirm views
    client.cookies[ACCESS_COOKIE_NAME] = ""
    with (
        patch(
            "apps.permissions.auth_views.lookup_invitation_by_raw_token",
            return_value={
                "invitation_id": uuid.uuid4(),
                "tenant_id": tid,
                "tenant_name": "IIT",
                "tenant_slug": "iit",
                "email": "staff@iit.edu.in",
                "full_name": "Staff",
                "intended_role_ids": [],
                "primary_campus_id": None,
                "primary_department_id": None,
                "status": "PENDING",
                "expires_at": timezone.now() + timedelta(days=1),
            },
        ),
        patch("apps.permissions.auth_views.tenant_context", return_value=nullcontext()),
        patch("apps.permissions.auth_views.Tenant.objects.filter") as m_t_inv,
        patch("apps.permissions.auth_views.User.objects.filter") as m_u_inv,
    ):
        m_t_inv.return_value.exclude.return_value.exists.return_value = True
        m_u_inv.return_value.exists.return_value = False
        iv = client.post(
            "/api/v1/auth/invitations/verify/", {"token": "t" * 40}, format="json"
        )
        assert iv.status_code == 200 and iv.json()["existing_account"] is False

    with (
        patch(
            "apps.permissions.auth_views.accept_invitation_and_login",
            return_value=verified_tokens_ns,
        ),
        patch(
            "apps.permissions.auth_views.build_auth_context_payload",
            return_value={"user": {"email": "staff@iit.edu.in"}},
        ),
    ):
        ia = client.post(
            "/api/v1/auth/invitations/accept/",
            {"token": "t" * 40, "full_name": "Staff", "password": "StrongPass!2026"},
            format="json",
        )
        assert ia.status_code == 200
        assert ACCESS_COOKIE_NAME in ia.cookies

    client.cookies[ACCESS_COOKIE_NAME] = ""
    with patch(
        "apps.permissions.auth_views.consume_password_reset_token", return_value=user
    ):
        pr_ok = client.post(
            "/api/v1/auth/password-reset/confirm/",
            {"token": "p" * 32, "new_password": "StrongNewPassword!2026"},
            format="json",
        )
        assert pr_ok.status_code == 200
    with patch(
        "apps.permissions.auth_views.consume_password_reset_token", return_value=None
    ):
        pr_bad = client.post(
            "/api/v1/auth/password-reset/confirm/",
            {"token": "p" * 32, "new_password": "StrongNewPassword!2026"},
            format="json",
        )
        assert pr_bad.status_code == 400

    # Active user receives password reset link via mail.outbox; expired invite rejected
    from django.core import mail

    mail.outbox.clear()
    with (
        patch("apps.permissions.auth_views.User.objects.filter") as m_pr_u,
        patch(
            "apps.permissions.auth_views.create_password_reset_token",
            return_value="reset_raw_tok_" + "x" * 20,
        ),
    ):
        m_pr_u.return_value.first.return_value = user
        pr_email_res = client.post(
            "/api/v1/auth/password-reset/request/",
            {"email": "owner@iit.edu.in"},
            format="json",
        )
        assert pr_email_res.status_code == 200
        assert len(mail.outbox) == 1
        assert "reset_raw_tok_" in mail.outbox[0].body

    with patch(
        "apps.permissions.auth_views.lookup_invitation_by_raw_token",
        return_value={
            "invitation_id": uuid.uuid4(),
            "tenant_id": tid,
            "tenant_name": "IIT",
            "tenant_slug": "iit",
            "email": "staff@iit.edu.in",
            "full_name": "Staff",
            "intended_role_ids": [],
            "primary_campus_id": None,
            "primary_department_id": None,
            "status": "REVOKED",
            "expires_at": timezone.now() - timedelta(hours=1),
        },
    ):
        rev_inv_res = client.post(
            "/api/v1/auth/invitations/verify/", {"token": "t" * 40}, format="json"
        )
        assert rev_inv_res.status_code == 409

    # New-user invitation acceptance happy path inside auth_services
    from apps.permissions.auth_services import (
        accept_invitation_and_login as _accept_inv,
    )

    created_user = MagicMock()
    created_user.id = uuid.uuid4()
    created_user.email = "newstaff@iit.edu.in"
    created_user.full_name = "New Staff"
    created_user.phone = ""
    created_user.status = "ACTIVE"
    created_user.is_platform_admin = False
    created_user.mfa_enabled = False
    inv_row = MagicMock()
    inv_row.status = "PENDING"
    inv_row.expires_at = timezone.now() + timedelta(days=1)
    inv_row.intended_role_ids = [str(uuid.uuid4())]
    inv_row.primary_campus_id = None
    inv_row.primary_department_id = None
    inv_row.invited_by_membership_id = mid
    new_mem = MagicMock()
    new_mem.id = uuid.uuid4()
    new_mem.tenant_id = tid
    new_mem.scope_level = "DEPARTMENT"
    new_mem.permission_version = 1

    with (
        patch(
            "apps.permissions.auth_services.lookup_invitation_by_raw_token",
            return_value={
                "invitation_id": uuid.uuid4(),
                "tenant_id": tid,
                "tenant_name": "IIT",
                "tenant_slug": "iit",
                "email": "newstaff@iit.edu.in",
                "full_name": "New Staff",
                "intended_role_ids": inv_row.intended_role_ids,
                "primary_campus_id": None,
                "primary_department_id": None,
                "status": "PENDING",
                "expires_at": timezone.now() + timedelta(days=1),
            },
        ),
        patch("apps.permissions.auth_services.User.objects.filter") as m_au_f,
        patch(
            "apps.permissions.auth_services.User.objects.create_user",
            return_value=created_user,
        ),
        patch("apps.permissions.auth_services.tenant_context", _noop_cm),
        patch("apps.permissions.auth_services.transaction.atomic", _noop_cm),
        patch("apps.permissions.auth_services.Tenant.objects.filter") as m_itf,
        patch(
            "apps.permissions.auth_services.Invitation.objects.select_for_update"
        ) as m_is,
        patch("apps.permissions.auth_services.Role.objects.filter") as m_ir,
        patch("apps.permissions.auth_services.Membership.objects.filter") as m_imf,
        patch(
            "apps.permissions.auth_services.Membership.objects.create",
            return_value=new_mem,
        ),
        patch("apps.permissions.auth_services.MembershipPermission.objects.filter"),
        patch("apps.permissions.auth_services.MembershipRole.objects.filter"),
        patch("apps.permissions.auth_services.MembershipRole.objects.bulk_create"),
        patch("apps.permissions.auth_services.AuditService.log_tenant_event"),
        patch("apps.permissions.auth_services.assert_entitlement_quota"),
        patch(
            "apps.permissions.auth_services._create_session_for_user",
            return_value=verified_tokens_ns,
        ),
    ):
        m_itf.return_value.exclude.return_value.first.return_value = tenant
        m_au_f.return_value.first.return_value = None
        m_is.return_value.filter.return_value.first.return_value = inv_row
        m_ir.return_value = [
            SimpleNamespace(
                id=uuid.UUID(inv_row.intended_role_ids[0]),
                slug="faculty_member",
                default_scope="DEPARTMENT",
            )
        ]
        m_imf.return_value.first.return_value = None
        acc_toks = _accept_inv(
            raw_token="t" * 40,
            full_name="New Staff",
            password="BrandNewStrongPass!2026",
        )
        assert acc_toks is verified_tokens_ns
        assert inv_row.status == "ACCEPTED"

    # Extra auth_services direct coverage (None tenant & missing/denied login)
    from apps.core.exceptions import TenantAccessDeniedError
    from apps.permissions.auth_services import (
        _load_membership_if_active,
        authenticate_with_password,
        build_auth_context_payload,
    )

    with (
        patch("apps.permissions.auth_services.tenant_context", _noop_cm),
        patch("apps.permissions.auth_services.Tenant.objects.filter") as m_tf_lm,
        patch("apps.permissions.auth_services.Membership.objects.filter") as m_mf_lm,
    ):
        m_tf_lm.return_value.exclude.return_value.first.return_value = tenant
        m_mf_lm.return_value.first.return_value = membership
        assert _load_membership_if_active(user_id=uid, tenant_id=tid) == (
            tenant,
            membership,
        )

    with patch(
        "apps.permissions.auth_services.lookup_user_memberships", return_value=[]
    ):
        no_tenant_ctx = build_auth_context_payload(
            user=user,
            session=session,
            membership=None,
            tenant_id=None,  # type: ignore[arg-type]
        )
        assert no_tenant_ctx["active_tenant"] is None

    user.check_password = lambda _raw: True
    with patch("apps.permissions.auth_services.User.objects.filter") as m_u_miss:
        m_u_miss.return_value.first.return_value = None
        with pytest.raises(LabOpsAPIError) as exc_miss_u:
            authenticate_with_password(email="nobody@iit.edu.in", password="x")
        assert exc_miss_u.value.status_code == 401

        m_u_miss.return_value.first.return_value = user
        with (
            patch(
                "apps.permissions.auth_services.lookup_user_memberships",
                return_value=[
                    {
                        "membership_id": mid,
                        "tenant_id": tid,
                        "tenant_name": "X",
                        "tenant_slug": "x",
                        "tenant_status": "ACTIVE",
                        "membership_status": "ACTIVE",
                    }
                ],
            ),
            pytest.raises(TenantAccessDeniedError),
        ):
            authenticate_with_password(
                email="owner@iit.edu.in",
                password="StrongPass!2026",
                requested_tenant_id=uuid.uuid4(),
            )
