"""M6-PO-04 entitlement usage counter registration hook for IndustryOps (M6.1)."""

from __future__ import annotations

import uuid
from typing import Final

from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from apps.industryops.enums import BILLABLE_COMPANY_STATUSES
from apps.industryops.models import Company

# Canonical SubscriptionEntitlement key (DATA_DICTIONARY.md §7.3, M6-PO-04).
COMPANY_QUOTA_KEY: Final[str] = "max_companies"

__all__ = [
    "COMPANY_QUOTA_KEY",
    "count_billable_companies",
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
