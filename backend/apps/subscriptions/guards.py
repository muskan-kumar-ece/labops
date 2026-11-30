"""DRF SubscriptionGuard enforcing active subscription for mutations (ADR-012)."""

from __future__ import annotations

from rest_framework.permissions import SAFE_METHODS, BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

from apps.core.exceptions import SubscriptionExpiredError
from apps.core.middleware import get_verified_request_context
from apps.core.quotas import resolve_subscription_state


class SubscriptionActiveWriteRequired(BasePermission):
    """Block operational writes (403 SUBSCRIPTION_EXPIRED) when expired/grace."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        del view
        if request.method in SAFE_METHODS:
            return True
        raw_req = getattr(request, "_request", request)
        ctx = get_verified_request_context(raw_req)
        if ctx is None or ctx.tenant_id is None:
            return False
        state = resolve_subscription_state(tenant_id=ctx.tenant_id)
        if state is not None and state.is_write_restricted:
            raise SubscriptionExpiredError(
                "Institutional subscription has expired or entered renewal grace; "
                "read access, billing, and data exports remain enabled."
            )
        return True
