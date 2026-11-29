"""Request-ID correlation, header spoof rejection & sealed tenant context binding."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.http import HttpRequest, HttpResponse

from apps.core.logging import clear_log_context, set_log_context
from apps.core.models import generate_uuid7
from apps.core.tenancy import active_tenant_id, coerce_uuid, tenant_context

_CONTEXT_SEAL = object()
_SEALED_ATTR = "_labops_verified_request_context"
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
# Cross-tenant auth & platform control-plane routes explicitly bind their own
# target tenant_context() (if any), avoiding nested TenantContextMissingError 500s.
_AMBIENT_TENANT_BYPASS_PREFIXES = (
    "/api/v1/auth/",
    "/api/v1/platform/",
    "/health/",
)


@dataclass(frozen=True, slots=True)
class VerifiedRequestTenantContext:
    """Opaque server-verified request auth/tenant binding (cannot be spoofed)."""

    tenant_id: uuid.UUID | None
    user: Any
    session: Any = None
    membership: Any = None
    auth_error: str | None = None
    mfa_verified: bool = False
    _seal: object = _CONTEXT_SEAL


def bind_verified_request_context(
    request: HttpRequest,
    *,
    tenant_id: uuid.UUID | str | None,
    user: Any,
    session: Any = None,
    membership: Any = None,
    auth_error: str | None = None,
    mfa_verified: bool = False,
) -> VerifiedRequestTenantContext:
    """Attach server-verified auth/tenant binding strictly via internal seal."""
    validated_tenant = coerce_uuid(tenant_id) if tenant_id is not None else None
    ctx = VerifiedRequestTenantContext(
        tenant_id=validated_tenant,
        user=user,
        session=session,
        membership=membership,
        auth_error=auth_error,
        mfa_verified=bool(mfa_verified),
    )
    setattr(request, _SEALED_ATTR, ctx)
    return ctx


def get_verified_request_context(
    request: HttpRequest,
) -> VerifiedRequestTenantContext | None:
    """Retrieve verified context only when sealed by trusted auth middleware."""
    raw = getattr(request, _SEALED_ATTR, None)
    if isinstance(raw, VerifiedRequestTenantContext) and raw._seal is _CONTEXT_SEAL:
        return raw
    return None


def clear_verified_request_context(request: HttpRequest) -> None:
    """Clear sealed request context cleanly."""
    if hasattr(request, _SEALED_ATTR):
        delattr(request, _SEALED_ATTR)
    request.tenant_id = None  # type: ignore[attr-defined]


class RequestIDMiddleware:
    """Attach X-Request-ID correlation header and clear log context on exit."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        incoming = request.META.get("HTTP_X_REQUEST_ID", "").strip()
        request_id = (
            incoming
            if incoming and _REQUEST_ID_PATTERN.match(incoming)
            else f"req_{generate_uuid7().hex}"
        )
        request.request_id = request_id  # type: ignore[attr-defined]
        set_log_context(request_id=request_id)
        try:
            response = self.get_response(request)
            response["X-Request-ID"] = request_id
            return response
        finally:
            clear_log_context()


class ClientTenantHeaderRejectMiddleware:
    """Explicitly ignore spoofed X-Tenant-ID or ?tenant_id= (MULTI_TENANCY §13)."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        # Wipe any prior public or sealed tenant attributes on request entry.
        clear_verified_request_context(request)
        request.ignored_client_tenant_override = bool(  # type: ignore[attr-defined]
            request.META.get("HTTP_X_TENANT_ID") or request.GET.get("tenant_id")
        )
        return self.get_response(request)


class TenantContextMiddleware:
    """Bind strictly server-sealed tenant context into PostgreSQL RLS fail-closed."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        # Never read or trust public request.tenant_id, headers, or query params.
        verified = get_verified_request_context(request)
        if (
            verified is None
            or verified.tenant_id is None
            or request.path.startswith(_AMBIENT_TENANT_BYPASS_PREFIXES)
        ):
            if active_tenant_id() is not None:
                raise RuntimeError(
                    "Unexpected stale tenant_context active on unbound request."
                )
            request.tenant_id = None  # type: ignore[attr-defined]
            user_id = (
                str(verified.user.pk)
                if verified is not None
                and verified.user is not None
                and getattr(verified.user, "pk", None) is not None
                else None
            )
            log_tid = (
                str(verified.tenant_id)
                if verified is not None
                and verified.tenant_id is not None
                and not request.path.startswith("/api/v1/platform/")
                else ""
            )
            set_log_context(tenant_id=log_tid, user_id=user_id)
            try:
                return self.get_response(request)
            finally:
                clear_verified_request_context(request)

        validated_tenant = verified.tenant_id
        user_id = (
            str(verified.user.pk)
            if verified.user is not None
            and getattr(verified.user, "pk", None) is not None
            else None
        )
        request.tenant_id = validated_tenant  # type: ignore[attr-defined]
        set_log_context(tenant_id=str(validated_tenant), user_id=user_id)
        try:
            with tenant_context(validated_tenant):
                return self.get_response(request)
        finally:
            clear_verified_request_context(request)
