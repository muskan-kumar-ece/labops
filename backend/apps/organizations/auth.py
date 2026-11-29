"""Server-verified cookie JWT session middleware & DRF authentication (H-03)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import jwt
from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.http import HttpRequest, HttpResponse
from django.utils import timezone
from drf_spectacular.extensions import OpenApiAuthenticationExtension
from rest_framework.authentication import BaseAuthentication, CSRFCheck
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.request import Request

from apps.accounts.models import UserSession, UserStatus
from apps.core.middleware import (
    bind_verified_request_context,
    clear_verified_request_context,
    get_verified_request_context,
)
from apps.core.tenancy import coerce_uuid, tenant_context
from apps.organizations.models import (
    Membership,
    MembershipStatus,
    Tenant,
    TenantStatus,
)

ACCESS_COOKIE_NAME = "labops_access"


def _parse_optional_uuid(raw: Any) -> uuid.UUID | None:
    if raw is None or raw == "":
        return None
    return coerce_uuid(raw)


def _decode_access_jwt(raw_token: str) -> dict[str, Any]:
    secret = str(getattr(settings, "JWT_SIGNING_KEY", "") or "")
    alg = str(getattr(settings, "JWT_SIGNING_ALGORITHM", "HS256") or "HS256")
    if not secret:
        raise jwt.InvalidTokenError("JWT signing key is unconfigured.")
    payload = jwt.decode(
        raw_token,
        secret,
        algorithms=[alg],
        options={"require": ["sub", "sid", "exp", "purpose"]},
    )
    if not isinstance(payload, dict):
        raise jwt.InvalidTokenError("Malformed JWT payload.")
    if payload.get("purpose") != "access":
        raise jwt.InvalidTokenError("Token purpose is not valid for session access.")
    return payload


class VerifiedSessionTenantMiddleware:
    """Resolve authenticated user, active session & membership prior to RLS bind."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        raw_token = request.COOKIES.get(ACCESS_COOKIE_NAME)
        if not raw_token:
            return self.get_response(request)

        try:
            claims = _decode_access_jwt(raw_token)
            user_id = coerce_uuid(claims["sub"])
            session_id = coerce_uuid(claims["sid"])
            token_tid = _parse_optional_uuid(claims.get("tid"))
        except (jwt.PyJWTError, ValueError, TypeError):
            clear_verified_request_context(request)
            request.user = AnonymousUser()
            bind_verified_request_context(
                request,
                tenant_id=None,
                user=AnonymousUser(),
                auth_error="Authentication token is invalid or expired.",
            )
            return self.get_response(request)

        session = (
            UserSession.objects.select_related("user")
            .filter(
                id=session_id,
                user_id=user_id,
                revoked_at__isnull=True,
                expires_at__gt=timezone.now(),
            )
            .first()
        )
        if session is None or session.user.status != UserStatus.ACTIVE:
            clear_verified_request_context(request)
            request.user = AnonymousUser()
            bind_verified_request_context(
                request,
                tenant_id=None,
                user=AnonymousUser(),
                auth_error="Session is inactive, expired, or revoked.",
            )
            return self.get_response(request)

        if session.active_tenant_id != token_tid:
            clear_verified_request_context(request)
            request.user = AnonymousUser()
            bind_verified_request_context(
                request,
                tenant_id=None,
                user=AnonymousUser(),
                auth_error="Session active workspace mismatch.",
            )
            return self.get_response(request)

        membership: Membership | None = None
        if token_tid is not None:
            with tenant_context(token_tid):
                tenant = (
                    Tenant.objects.filter(id=token_tid)
                    .exclude(
                        status__in=[TenantStatus.SUSPENDED, TenantStatus.TERMINATED]
                    )
                    .first()
                )
                membership = Membership.objects.filter(
                    tenant_id=token_tid,
                    user_id=user_id,
                    status=MembershipStatus.ACTIVE,
                ).first()
            if tenant is None or membership is None:
                clear_verified_request_context(request)
                request.user = AnonymousUser()
                bind_verified_request_context(
                    request,
                    tenant_id=None,
                    user=AnonymousUser(),
                    auth_error="Workspace membership or tenant status is inactive.",
                )
                return self.get_response(request)

        mfa_verified = bool(claims.get("mfa", False)) and (
            session.mfa_verified_at is not None
        )
        request.user = session.user
        bind_verified_request_context(
            request,
            tenant_id=token_tid,
            user=session.user,
            session=session,
            membership=membership,
            mfa_verified=mfa_verified,
        )
        return self.get_response(request)


def _enforce_csrf(raw_req: HttpRequest) -> None:
    if getattr(raw_req, "_dont_enforce_csrf_checks", False):
        return
    if raw_req.method in {"GET", "HEAD", "OPTIONS", "TRACE"}:
        return
    check = CSRFCheck(lambda _req: HttpResponse())
    check.process_request(raw_req)
    reason = check.process_view(raw_req, lambda _req: HttpResponse(), (), {})
    if reason:
        from apps.core.exceptions import LabOpsAPIError

        raise LabOpsAPIError(
            "CSRF token missing or invalid.",
            code="CSRF_VALIDATION_FAILED",
            status_code=403,
        )


class LabOpsCookieJWTAuthentication(BaseAuthentication):
    """DRF authenticator reading strictly server-sealed verified session context."""

    def authenticate(self, request: Request) -> tuple[Any, Any] | None:
        raw_req: HttpRequest = getattr(request, "_request", request)
        ctx = get_verified_request_context(raw_req)
        if ctx is None:
            return None
        if ctx.auth_error:
            raise AuthenticationFailed(ctx.auth_error)
        if ctx.user is None or not getattr(ctx.user, "is_authenticated", False):
            return None
        _enforce_csrf(raw_req)
        return (ctx.user, ctx.session)


class LabOpsCookieJWTAuthScheme(OpenApiAuthenticationExtension):  # type: ignore[no-untyped-call]
    """OpenAPI schema descriptor for LabOps HttpOnly access cookie authentication."""

    target_class = "apps.organizations.auth.LabOpsCookieJWTAuthentication"
    name = "labopsCookieAuth"

    def get_security_definition(self, auto_schema: Any) -> dict[str, Any]:
        del auto_schema
        return {
            "type": "apiKey",
            "in": "cookie",
            "name": ACCESS_COOKIE_NAME,
            "description": "Server-signed HttpOnly access JWT verified per session.",
        }
