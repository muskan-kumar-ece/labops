"""HTTP API views for /api/v1/auth/ authentication, MFA, sessions & invitations."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from django.conf import settings
from django.core.mail import send_mail
from django.http import HttpRequest
from django.middleware.csrf import rotate_token
from django.utils import timezone
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.auth_crypto import (
    REFRESH_COOKIE_NAME,
    clear_auth_cookies,
    hash_token,
    issue_access_jwt,
    set_access_cookie,
    set_auth_cookies,
    set_csrf_cookie,
)
from apps.accounts.models import User, UserSession
from apps.accounts.password_reset import (
    consume_password_reset_token,
    create_password_reset_token,
)
from apps.accounts.rate_limit import (
    check_invitation_verify_rate_limit,
    check_login_rate_limit,
    check_mfa_rate_limit,
    check_password_reset_confirm_rate_limit,
    check_password_reset_rate_limit,
    extract_client_ip,
)
from apps.audit.services import AuditService
from apps.core.exceptions import (
    LabOpsAPIError,
    ResourceNotFoundDomainError,
    TenantAccessDeniedError,
    ValidationDomainError,
    labops_exception_handler,
)
from apps.core.middleware import (
    VerifiedRequestTenantContext,
    get_verified_request_context,
)
from apps.core.tenancy import tenant_context
from apps.organizations.auth import LabOpsCookieJWTAuthentication, _enforce_csrf
from apps.organizations.models import Tenant, TenantStatus
from apps.organizations.services import switch_session_tenant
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
from apps.permissions.evaluator import evaluate_membership_rbac
from apps.permissions.serializers import (
    AuthContextResponseSerializer,
    AuthMeUpdateRequestSerializer,
    InvitationAcceptRequestSerializer,
    InvitationVerifyRequestSerializer,
    LoginRequestSerializer,
    MFAEnrollRequestSerializer,
    MFAVerifyRequestSerializer,
    PasswordResetConfirmRequestSerializer,
    PasswordResetRequestSerializer,
    SwitchTenantRequestSerializer,
)

logger = logging.getLogger("labops.auth")


def _extract_user_agent(raw_req: HttpRequest) -> str:
    return str(raw_req.META.get("HTTP_USER_AGENT", "") or "")[:512]


def _assert_mfa_satisfied_for_sensitive_auth_action(
    ctx: VerifiedRequestTenantContext,
) -> None:
    """Block pre-MFA sessions from mutating other devices or switching workspaces."""
    user = ctx.user
    requires_mfa = bool(getattr(user, "is_platform_admin", False)) or bool(
        getattr(user, "mfa_enabled", False)
    )
    if not requires_mfa and ctx.membership is not None and ctx.tenant_id is not None:
        with tenant_context(ctx.tenant_id):
            requires_mfa = evaluate_membership_rbac(ctx.membership).requires_mfa
    if requires_mfa and not ctx.mfa_verified:
        raise LabOpsAPIError(
            "Complete multi-factor authentication before managing "
            "sessions or workspaces.",
            code="MFA_ENROLLMENT_REQUIRED",
            status_code=403,
            details={
                "mfa_enrollment_required": not bool(getattr(user, "mfa_enabled", False))
            },
        )


def _serialize_session_tokens_response(
    *,
    tokens: AuthSessionTokens,
    request: HttpRequest,
    extra: dict[str, Any] | None = None,
) -> Response:
    if tokens.mfa_required and not tokens.mfa_enrollment_required:
        payload: dict[str, Any] = {
            "authenticated": False,
            "mfa_required": True,
            "mfa_enrollment_required": False,
            "challenge_token": tokens.challenge_token,
        }
        if extra:
            payload.update(extra)
        resp = Response(payload, status=200)
        clear_auth_cookies(resp)
        set_csrf_cookie(resp, request)
        return resp

    ctx_payload = build_auth_context_payload(
        user=tokens.user,
        session=tokens.session,
        membership=tokens.membership,
        tenant_id=tokens.tenant_id,
    )
    ctx_payload.update(
        {
            "authenticated": not tokens.mfa_required,
            "mfa_required": tokens.mfa_required,
            "mfa_enrollment_required": tokens.mfa_enrollment_required,
            "challenge_token": tokens.challenge_token,
        }
    )
    if extra:
        ctx_payload.update(extra)
    resp = Response(ctx_payload, status=200)
    set_auth_cookies(
        resp,
        request,
        access_jwt=tokens.access_jwt,
        refresh_token=tokens.refresh_token,
    )
    return resp


class AuthCSRFView(APIView):
    """Issue fresh CSRF cookie token for cookie-based mutations."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        responses={200: OpenApiResponse(description="CSRF cookie initialized.")}
    )
    def get(self, request: Request) -> Response:
        resp = Response({"detail": "CSRF cookie set."}, status=200)
        csrf_token = set_csrf_cookie(resp, request._request)
        resp.data = {"detail": "CSRF cookie set.", "csrf_token": csrf_token}
        return resp


class LoginView(APIView):
    """Authenticate credentials and issue HttpOnly session cookies or MFA challenge."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        request=LoginRequestSerializer,
        responses={200: OpenApiResponse(description="Login result or MFA challenge.")},
    )
    def post(self, request: Request) -> Response:
        _enforce_csrf(request._request)
        serializer = LoginRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"]
        check_login_rate_limit(request._request, email)
        tokens = authenticate_with_password(
            email=email,
            password=serializer.validated_data["password"],
            requested_tenant_id=serializer.validated_data.get("tenant_id"),
            ip_address=extract_client_ip(request._request),
            user_agent=_extract_user_agent(request._request),
        )
        rotate_token(request._request)
        return _serialize_session_tokens_response(
            tokens=tokens, request=request._request
        )


class MFAEnrollView(APIView):
    """Generate encrypted TOTP provisioning URI for MFA setup."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        request=MFAEnrollRequestSerializer,
        responses={200: OpenApiResponse(description="TOTP secret and otpauth URI.")},
    )
    def post(self, request: Request) -> Response:
        serializer = MFAEnrollRequestSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        challenge_token = str(
            serializer.validated_data.get("challenge_token") or ""
        ).strip()
        ctx = get_verified_request_context(request._request)
        if (
            not challenge_token
            and ctx is not None
            and ctx.user is not None
            and ctx.user.is_authenticated
        ):
            _enforce_csrf(request._request)
        session_obj = ctx.session if ctx is not None else None
        user, session = resolve_challenge_or_session(
            session_from_auth=session_obj,
            challenge_token=challenge_token or None,
        )
        secret_b32, otpauth_uri = start_totp_enrollment(user=user, session=session)
        return Response(
            {
                "secret": secret_b32,
                "otpauth_uri": otpauth_uri,
                "issuer": "LabOps",
                "account_name": user.email,
            },
            status=200,
        )


class MFAVerifyView(APIView):
    """Verify 6-digit TOTP or recovery backup code and upgrade session to mfa=true."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        request=MFAVerifyRequestSerializer,
        responses={200: OpenApiResponse(description="Verified MFA session & cookies.")},
    )
    def post(self, request: Request) -> Response:
        serializer = MFAVerifyRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        challenge_token = str(
            serializer.validated_data.get("challenge_token") or ""
        ).strip()
        ctx = get_verified_request_context(request._request)
        if (
            not challenge_token
            and ctx is not None
            and ctx.user is not None
            and ctx.user.is_authenticated
        ):
            _enforce_csrf(request._request)
        session_obj = ctx.session if ctx is not None else None
        user, session = resolve_challenge_or_session(
            session_from_auth=session_obj,
            challenge_token=challenge_token or None,
        )
        check_mfa_rate_limit(request._request, str(user.id))
        tokens, recovery_codes = verify_totp_enrollment_or_challenge(
            user=user,
            session=session,
            code=str(serializer.validated_data.get("code") or ""),
            recovery_code=str(serializer.validated_data.get("recovery_code") or ""),
            ip_address=extract_client_ip(request._request),
            user_agent=_extract_user_agent(request._request),
        )
        extra = (
            {"recovery_codes": recovery_codes} if recovery_codes is not None else None
        )
        rotate_token(request._request)
        return _serialize_session_tokens_response(
            tokens=tokens,
            request=request._request,
            extra=extra,
        )


class RefreshTokenView(APIView):
    """Rotate HttpOnly refresh cookie atomically with token-family reuse revocation."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        request=None,
        responses={
            200: OpenApiResponse(description="Rotated access and refresh cookies.")
        },
    )
    def post(self, request: Request) -> Response:
        _enforce_csrf(request._request)
        raw_refresh = str(request._request.COOKIES.get(REFRESH_COOKIE_NAME) or "")
        try:
            tokens = rotate_refresh_session(
                raw_refresh_token=raw_refresh,
                ip_address=extract_client_ip(request._request),
                user_agent=_extract_user_agent(request._request),
            )
        except LabOpsAPIError as exc:
            err_resp = labops_exception_handler(exc, {"request": request})
            clear_auth_cookies(err_resp)
            return err_resp
        return _serialize_session_tokens_response(
            tokens=tokens, request=request._request
        )


class LogoutView(APIView):
    """Revoke current server session (via access or refresh cookie) & clear cookies."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        request=None,
        responses={200: OpenApiResponse(description="Session logged out.")},
    )
    def post(self, request: Request) -> Response:
        _enforce_csrf(request._request)
        ctx = get_verified_request_context(request._request)
        now = timezone.now()
        target_session: UserSession | None = ctx.session if ctx is not None else None
        if target_session is None:
            raw_refresh = str(request._request.COOKIES.get(REFRESH_COOKIE_NAME) or "")
            if len(raw_refresh) >= 20:
                target_session = (
                    UserSession.objects.select_related("user")
                    .filter(
                        refresh_token_hash=hash_token(raw_refresh),
                        revoked_at__isnull=True,
                    )
                    .first()
                )
        if target_session is not None:
            UserSession.objects.filter(
                token_family_id=target_session.token_family_id,
                revoked_at__isnull=True,
            ).update(revoked_at=now, revoked_reason="LOGOUT")
            tid = ctx.tenant_id if ctx is not None else target_session.active_tenant_id
            if tid is not None:
                with tenant_context(tid):
                    AuditService.log_tenant_event(
                        tenant_id=tid,
                        action="auth.logout",
                        resource_type="user_session",
                        resource_id=target_session.id,
                        actor_user_id=target_session.user_id,
                        actor_membership_id=(
                            ctx.membership.id
                            if ctx is not None and ctx.membership
                            else None
                        ),
                        ip_address=extract_client_ip(request._request),
                        user_agent=_extract_user_agent(request._request),
                    )
        resp = Response({"logged_out": True}, status=200)
        clear_auth_cookies(resp)
        return resp


class LogoutAllView(APIView):
    """Revoke all active sessions for current user across devices."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=None,
        responses={200: OpenApiResponse(description="All sessions revoked.")},
    )
    def post(self, request: Request) -> Response:
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.user is not None
        _assert_mfa_satisfied_for_sensitive_auth_action(ctx)
        now = timezone.now()
        revoked = UserSession.objects.filter(
            user_id=ctx.user.id, revoked_at__isnull=True
        ).update(revoked_at=now, revoked_reason="LOGOUT_ALL")
        if ctx.tenant_id is not None:
            with tenant_context(ctx.tenant_id):
                AuditService.log_tenant_event(
                    tenant_id=ctx.tenant_id,
                    action="auth.logout_all",
                    resource_type="user",
                    resource_id=ctx.user.id,
                    actor_user_id=ctx.user.id,
                    actor_membership_id=ctx.membership.id if ctx.membership else None,
                    changes={"revoked_sessions": revoked},
                    ip_address=extract_client_ip(request._request),
                    user_agent=_extract_user_agent(request._request),
                )
        resp = Response({"logged_out": True, "revoked_sessions": revoked}, status=200)
        clear_auth_cookies(resp)
        return resp


class AuthMeView(APIView):
    """Return or update active authenticated user & workspace context."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        responses={
            200: AuthContextResponseSerializer,
            401: OpenApiResponse(description="Authentication required"),
        }
    )
    def get(self, request: Request) -> Response:
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.user is not None
        payload = build_auth_context_payload(
            user=ctx.user,
            session=ctx.session,
            membership=ctx.membership,
            tenant_id=ctx.tenant_id,
        )
        return Response(payload, status=200)

    @extend_schema(
        request=AuthMeUpdateRequestSerializer,
        responses={
            200: AuthContextResponseSerializer,
            400: OpenApiResponse(description="Invalid profile update fields"),
            401: OpenApiResponse(description="Authentication required"),
        },
    )
    def patch(self, request: Request) -> Response:
        serializer = AuthMeUpdateRequestSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.user is not None
        updates: dict[str, Any] = {}
        data = serializer.validated_data
        if "full_name" in data:
            clean_name = str(data["full_name"] or "").strip()
            if not clean_name:
                raise ValidationDomainError("full_name cannot be blank.")
            updates["full_name"] = clean_name[:150]
        if "phone" in data:
            raw_phone = data["phone"]
            updates["phone"] = (
                str(raw_phone).strip()[:24] if raw_phone is not None else ""
            )
        if updates:
            updates["updated_at"] = timezone.now()
            User.objects.filter(id=ctx.user.id).update(**updates)
            for k, v in updates.items():
                setattr(ctx.user, k, v)
        payload = build_auth_context_payload(
            user=ctx.user,
            session=ctx.session,
            membership=ctx.membership,
            tenant_id=ctx.tenant_id,
        )
        return Response(payload, status=200)


class AuthMembershipsView(APIView):
    """List institutional workspaces eligible for switcher."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(responses={200: OpenApiResponse(description="User workspaces.")})
    def get(self, request: Request) -> Response:
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.user is not None
        rows = lookup_user_memberships(ctx.user.id)
        return Response(
            {
                "results": [
                    {
                        "membership_id": str(r["membership_id"]),
                        "tenant_id": str(r["tenant_id"]),
                        "tenant_name": r["tenant_name"],
                        "tenant_slug": r["tenant_slug"],
                        "tenant_status": r["tenant_status"],
                        "membership_status": r["membership_status"],
                    }
                    for r in rows
                ]
            },
            status=200,
        )


class SwitchTenantView(APIView):
    """Re-bind active session to another active workspace & rotate access JWT."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=SwitchTenantRequestSerializer,
        responses={
            200: OpenApiResponse(description="Updated active workspace context.")
        },
    )
    def post(self, request: Request) -> Response:
        serializer = SwitchTenantRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.user is not None and ctx.session is not None
        _assert_mfa_satisfied_for_sensitive_auth_action(ctx)
        target_tid: uuid.UUID = serializer.validated_data["tenant_id"]

        membership = switch_session_tenant(
            session=ctx.session,
            user=ctx.user,
            target_tenant_id=target_tid,
            ip_address=extract_client_ip(request._request),
            user_agent=_extract_user_agent(request._request),
        )
        mfa_ok = ctx.session.mfa_verified_at is not None
        new_access = issue_access_jwt(
            user_id=ctx.user.id,
            session_id=ctx.session.id,
            tenant_id=target_tid,
            membership_id=membership.id,
            mfa=mfa_ok,
        )
        payload = build_auth_context_payload(
            user=ctx.user,
            session=ctx.session,
            membership=membership,
            tenant_id=target_tid,
        )
        resp = Response(payload, status=200)
        set_access_cookie(resp, access_jwt=new_access)
        return resp


class InvitationVerifyView(APIView):
    """Verify raw invitation token status before showing onboarding form."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        request=InvitationVerifyRequestSerializer,
        responses={200: OpenApiResponse(description="Invitation preview metadata.")},
    )
    def post(self, request: Request) -> Response:
        check_invitation_verify_rate_limit(request._request)
        serializer = InvitationVerifyRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        info = lookup_invitation_by_raw_token(serializer.validated_data["token"])
        if info is None:
            raise ResourceNotFoundDomainError("Invitation token was not found.")
        now = timezone.now()
        if info["status"] == "ACCEPTED":
            raise LabOpsAPIError(
                "Invitation has already been accepted.",
                code="INVITATION_ALREADY_USED",
                status_code=409,
            )
        if info["status"] == "REVOKED":
            raise LabOpsAPIError(
                "Invitation has been revoked.",
                code="INVITATION_REVOKED",
                status_code=409,
            )
        if info["status"] == "EXPIRED" or info["expires_at"] <= now:
            raise LabOpsAPIError(
                "Invitation link has expired.",
                code="INVITATION_EXPIRED",
                status_code=400,
            )
        with tenant_context(info["tenant_id"]):
            tenant_active = (
                Tenant.objects.filter(id=info["tenant_id"])
                .exclude(status__in=[TenantStatus.SUSPENDED, TenantStatus.TERMINATED])
                .exists()
            )
        if not tenant_active:
            raise TenantAccessDeniedError(
                "Institutional workspace is currently suspended or unavailable."
            )
        existing_account = User.objects.filter(email__iexact=info["email"]).exists()
        return Response(
            {
                "valid": True,
                "tenant_id": str(info["tenant_id"]),
                "tenant_name": info["tenant_name"],
                "tenant_slug": info["tenant_slug"],
                "email": info["email"],
                "full_name": info["full_name"],
                "existing_account": existing_account,
                "expires_at": info["expires_at"].isoformat(),
            },
            status=200,
        )


class InvitationAcceptView(APIView):
    """Accept staff invitation, create/link user & membership, and authenticate."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        request=InvitationAcceptRequestSerializer,
        responses={
            200: OpenApiResponse(description="Invitation accepted & logged in.")
        },
    )
    def post(self, request: Request) -> Response:
        check_invitation_verify_rate_limit(request._request)
        serializer = InvitationAcceptRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        ctx = get_verified_request_context(request._request)
        auth_user: User | None = None
        if ctx is not None and ctx.user is not None and ctx.user.is_authenticated:
            _enforce_csrf(request._request)
            auth_user = ctx.user
        tokens = accept_invitation_and_login(
            raw_token=serializer.validated_data["token"],
            full_name=str(serializer.validated_data.get("full_name") or ""),
            password=str(serializer.validated_data.get("password") or ""),
            phone=str(serializer.validated_data.get("phone") or ""),
            authenticated_user=auth_user,
            http_request=request._request,
            ip_address=extract_client_ip(request._request),
            user_agent=_extract_user_agent(request._request),
        )
        rotate_token(request._request)
        return _serialize_session_tokens_response(
            tokens=tokens,
            request=request._request,
            extra={"invitation_accepted": True},
        )


class PasswordResetRequestView(APIView):
    """Request single-use password reset token without user enumeration."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        request=PasswordResetRequestSerializer,
        responses={200: OpenApiResponse(description="Generic reset acknowledgment.")},
    )
    def post(self, request: Request) -> Response:
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = User.objects.normalize_email(serializer.validated_data["email"])
        check_password_reset_rate_limit(request._request, email)
        user = User.objects.filter(email__iexact=email).first()
        if user is not None:
            raw_token = create_password_reset_token(user)
            if raw_token:
                frontend_origin = getattr(
                    settings, "FRONTEND_ORIGIN", "http://localhost:3000"
                ).rstrip("/")
                reset_url = f"{frontend_origin}/reset-password?token={raw_token}"
                send_mail(
                    subject="LabOps Password Reset Request",
                    message=(
                        "Use this single-use link within 30 minutes to reset your "
                        f"LabOps password:\n\n{reset_url}\n"
                    ),
                    from_email=getattr(
                        settings, "DEFAULT_FROM_EMAIL", "noreply@labops.internal"
                    ),
                    recipient_list=[user.email],
                    fail_silently=True,
                )
        return Response(
            {
                "detail": (
                    "If an active account exists for this email address, "
                    "password reset instructions have been issued."
                )
            },
            status=200,
        )


class PasswordResetConfirmView(APIView):
    """Consume single-use reset token, update password, and revoke active sessions."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        request=PasswordResetConfirmRequestSerializer,
        responses={
            200: OpenApiResponse(description="Password updated and sessions revoked.")
        },
    )
    def post(self, request: Request) -> Response:
        serializer = PasswordResetConfirmRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        check_password_reset_confirm_rate_limit(
            request._request, serializer.validated_data["token"]
        )
        new_password = serializer.validated_data["new_password"]

        user = consume_password_reset_token(
            raw_token=serializer.validated_data["token"],
            new_password=new_password,
        )
        if user is None:
            raise ValidationDomainError(
                "Password reset link is invalid or has expired.",
                field_errors={
                    "token": [
                        {
                            "code": "PASSWORD_RESET_INVALID",
                            "message": "Invalid or expired password reset token.",
                        }
                    ]
                },
            )
        resp = Response(
            {"detail": "Password has been reset cleanly. Please sign in again."},
            status=200,
        )
        clear_auth_cookies(resp)
        return resp


class SessionListView(APIView):
    """List user's active non-revoked sessions across devices."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        responses={200: OpenApiResponse(description="Active user sessions.")}
    )
    def get(self, request: Request) -> Response:
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.user is not None and ctx.session is not None
        _assert_mfa_satisfied_for_sensitive_auth_action(ctx)
        now = timezone.now()
        sessions = UserSession.objects.filter(
            user_id=ctx.user.id,
            revoked_at__isnull=True,
            expires_at__gt=now,
        ).order_by("-last_used_at")
        return Response(
            {
                "results": [
                    {
                        "id": str(s.id),
                        "active_tenant_id": (
                            str(s.active_tenant_id) if s.active_tenant_id else None
                        ),
                        "ip_address": s.ip_address,
                        "user_agent": s.user_agent,
                        "mfa_verified": s.mfa_verified_at is not None,
                        "last_used_at": s.last_used_at.isoformat(),
                        "expires_at": s.expires_at.isoformat(),
                        "created_at": s.created_at.isoformat(),
                        "is_current": s.id == ctx.session.id,
                    }
                    for s in sessions
                ]
            },
            status=200,
        )


class SessionRevokeView(APIView):
    """Revoke one active session owned by the authenticated user."""

    authentication_classes = [LabOpsCookieJWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(responses={200: OpenApiResponse(description="Session revoked.")})
    def delete(self, request: Request, session_id: uuid.UUID) -> Response:
        ctx = get_verified_request_context(request._request)
        assert ctx is not None and ctx.user is not None and ctx.session is not None
        _assert_mfa_satisfied_for_sensitive_auth_action(ctx)
        target = UserSession.objects.filter(
            id=session_id,
            user_id=ctx.user.id,
            revoked_at__isnull=True,
        ).first()
        if target is None:
            raise ResourceNotFoundDomainError("Active session was not found.")
        target.revoked_at = timezone.now()
        target.revoked_reason = "USER_REVOKED"
        target.save(update_fields=["revoked_at", "revoked_reason"])
        resp = Response({"revoked": True, "session_id": str(session_id)}, status=200)
        if session_id == ctx.session.id:
            clear_auth_cookies(resp)
        return resp
