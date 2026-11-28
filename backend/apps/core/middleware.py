"""Correlation Request-ID and client-header spoof rejection middleware."""

from __future__ import annotations

from collections.abc import Callable

from django.http import HttpRequest, HttpResponse

from apps.core.logging import clear_log_context, set_log_context
from apps.core.models import generate_uuid7


class RequestIDMiddleware:
    """Attach X-Request-ID correlation header and clear log context on exit."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        incoming = request.META.get("HTTP_X_REQUEST_ID", "").strip()
        request_id = incoming[:64] if incoming else f"req_{generate_uuid7().hex}"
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
        # Phase 1/2 derives tenant_id only from verified server-signed JWT/session.
        request.tenant_id = None  # type: ignore[attr-defined]
        request.ignored_client_tenant_override = bool(  # type: ignore[attr-defined]
            request.META.get("HTTP_X_TENANT_ID") or request.GET.get("tenant_id")
        )
        return self.get_response(request)
