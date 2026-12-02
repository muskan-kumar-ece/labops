"""Fail-closed LabOps quota counters and reservation guards (GOV-003, M4.3)."""

from __future__ import annotations

import uuid

from apps.core.exceptions import ServiceUnavailableDomainError
from apps.core.quotas import (
    assert_entitlement_quota,
    get_commercial_quota_provider,
    get_entitlement_usage_counter,
)
from apps.labops.concurrency import require_matching_tenant
from apps.labops.enums import RETIRED_ASSET_STATUSES, LaboratoryStatus
from apps.labops.models import Asset, Laboratory
from apps.subscriptions.models import EntitlementKey


def count_billable_laboratories(*, tenant_id: uuid.UUID) -> int:
    """Count ACTIVE and UNDER_MAINTENANCE labs; exclude INACTIVE labs."""
    validated = require_matching_tenant(tenant_id)
    return int(
        Laboratory.objects.for_tenant(validated)
        .filter(
            status__in=[
                LaboratoryStatus.ACTIVE,
                LaboratoryStatus.UNDER_MAINTENANCE,
            ]
        )
        .count()
    )


def count_non_retired_assets(*, tenant_id: uuid.UUID) -> int:
    """Count operational assets excluding DECOMMISSIONED and DISPOSED."""
    validated = require_matching_tenant(tenant_id)
    return int(
        Asset.objects.for_tenant(validated)
        .exclude(operational_status__in=RETIRED_ASSET_STATUSES)
        .count()
    )


def assert_labops_quota(
    *,
    tenant_id: uuid.UUID,
    entitlement_key: str,
    requested_delta: int = 1,
    lock_for_update: bool = True,
) -> None:
    """Fail-closed entitlement check requiring registered provider and counter."""
    validated = require_matching_tenant(tenant_id)
    if get_commercial_quota_provider() is None:
        raise ServiceUnavailableDomainError(
            "Commercial quota provider is unavailable; LabOps write rejected."
        )
    if get_entitlement_usage_counter(entitlement_key) is None:
        raise ServiceUnavailableDomainError(
            f"LabOps usage counter '{entitlement_key}' is not registered."
        )
    assert_entitlement_quota(
        tenant_id=validated,
        entitlement_key=entitlement_key,
        requested_delta=requested_delta,
        lock_for_update=lock_for_update,
        fail_closed=True,
    )


LABORATORY_QUOTA_KEY = EntitlementKey.MAX_LABORATORIES
ASSET_QUOTA_KEY = EntitlementKey.MAX_ASSETS
