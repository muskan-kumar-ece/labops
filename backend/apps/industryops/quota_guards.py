"""M6-PO-04 entitlement usage counters, quota guards, and read selectors (M6.1/M6.2)."""

from __future__ import annotations

import uuid
from typing import Any, Final

from apps.core.exceptions import ServiceUnavailableDomainError, ValidationDomainError
from apps.core.quotas import (
    assert_entitlement_quota,
    get_commercial_quota_provider,
    get_entitlement_usage_counter,
    resolve_subscription_state,
)
from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from apps.industryops.enums import BILLABLE_COMPANY_STATUSES
from apps.industryops.models import Company
from apps.subscriptions.models import (
    ACTIVE_LIKE_SUBSCRIPTION_STATUSES,
    Subscription,
    SubscriptionEntitlement,
)
from apps.subscriptions.services import validate_entitlement_record_fields

# Canonical SubscriptionEntitlement key (DATA_DICTIONARY.md §7.3, M6-PO-04).
COMPANY_QUOTA_KEY: Final[str] = "max_companies"

__all__ = [
    "COMPANY_QUOTA_KEY",
    "assert_company_quota",
    "count_billable_companies",
    "get_company_quota_status",
]


def _require_matching_tenant(tenant_id: uuid.UUID | str) -> uuid.UUID:
    validated = coerce_uuid(tenant_id)
    bound = active_tenant_id()
    if bound is None or bound != validated:
        raise TenantContextMissingError(
            "IndustryOps quota usage counts require a matching active tenant_context()."
        )
    return validated


def count_billable_companies(*, tenant_id: uuid.UUID) -> int:
    """Count PROSPECT and ACTIVE partner companies; exclude INACTIVE (M6-PO-04)."""
    validated = _require_matching_tenant(tenant_id)
    return int(
        Company.objects.for_tenant(validated)
        .filter(status__in=BILLABLE_COMPANY_STATUSES)
        .count()
    )


def assert_company_quota(
    *,
    tenant_id: uuid.UUID,
    requested_delta: int = 1,
    lock_for_update: bool = True,
) -> None:
    """Fail-closed M6-PO-04 entitlement check for PROSPECT/ACTIVE company writes."""
    validated = _require_matching_tenant(tenant_id)
    if get_commercial_quota_provider() is None:
        raise ServiceUnavailableDomainError(
            "Commercial quota provider is unavailable; IndustryOps write rejected."
        )
    if get_entitlement_usage_counter(COMPANY_QUOTA_KEY) is None:
        raise ServiceUnavailableDomainError(
            f"IndustryOps usage counter '{COMPANY_QUOTA_KEY}' is not registered."
        )
    assert_entitlement_quota(
        tenant_id=validated,
        entitlement_key=COMPANY_QUOTA_KEY,
        requested_delta=requested_delta,
        lock_for_update=lock_for_update,
        fail_closed=True,
    )


def get_company_quota_status(*, tenant_id: uuid.UUID) -> dict[str, Any]:
    """Return safe tenant max_companies usage vs entitlement without billing secrets."""
    validated = _require_matching_tenant(tenant_id)
    current_usage = count_billable_companies(tenant_id=validated)
    sub_state = resolve_subscription_state(tenant_id=validated)
    is_write_restricted = bool(sub_state.is_write_restricted) if sub_state else True

    sub_qs = Subscription.objects.for_tenant(validated)
    sub = (
        sub_qs.filter(status__in=ACTIVE_LIKE_SUBSCRIPTION_STATUSES)
        .order_by("-created_at")
        .first()
    )
    if sub is None:
        sub = sub_qs.order_by("-created_at").first()

    if sub is None:
        return {
            "entitlement_key": COMPANY_QUOTA_KEY,
            "current_usage": current_usage,
            "limit_value": 0,
            "is_unlimited": False,
            "remaining": 0,
            "is_configured": False,
            "is_write_restricted": is_write_restricted,
        }

    entitlement = (
        SubscriptionEntitlement.objects.for_tenant(validated)
        .filter(subscription_id=sub.id, entitlement_key=COMPANY_QUOTA_KEY)
        .first()
    )
    if entitlement is None:
        return {
            "entitlement_key": COMPANY_QUOTA_KEY,
            "current_usage": current_usage,
            "limit_value": 0,
            "is_unlimited": False,
            "remaining": 0,
            "is_configured": False,
            "is_write_restricted": is_write_restricted,
        }

    try:
        is_unlimited, validated_limit = validate_entitlement_record_fields(
            entitlement, expected_key=COMPANY_QUOTA_KEY
        )
    except ValidationDomainError:
        return {
            "entitlement_key": COMPANY_QUOTA_KEY,
            "current_usage": current_usage,
            "limit_value": 0,
            "is_unlimited": False,
            "remaining": 0,
            "is_configured": False,
            "is_write_restricted": is_write_restricted,
        }
    limit_value = None if is_unlimited else validated_limit
    remaining = None if is_unlimited else max(0, validated_limit - current_usage)
    return {
        "entitlement_key": COMPANY_QUOTA_KEY,
        "current_usage": current_usage,
        "limit_value": limit_value,
        "is_unlimited": is_unlimited,
        "remaining": remaining,
        "is_configured": True,
        "is_write_restricted": is_write_restricted,
    }
