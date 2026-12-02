"""Optimistic concurrency and tenant-context helpers for LabOps M4.3 services."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from apps.labops.exceptions import ConcurrentModificationError


def require_matching_tenant(tenant_id: uuid.UUID | str) -> uuid.UUID:
    """Verify active PostgreSQL/request tenant context matches target tenant_id."""
    validated = coerce_uuid(tenant_id)
    bound = active_tenant_id()
    if bound is None or bound != validated:
        raise TenantContextMissingError(
            "LabOps domain services require a matching active tenant_context()."
        )
    return validated


def _normalize_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def assert_expected_updated_at(
    *,
    current_updated_at: datetime,
    expected_updated_at: datetime,
    resource_type: str,
    resource_id: uuid.UUID,
) -> None:
    """Compare locked updated_at against caller-supplied timestamp (409 on skew)."""
    current_utc = _normalize_utc(current_updated_at)
    expected_utc = _normalize_utc(expected_updated_at)
    if current_utc != expected_utc:
        raise ConcurrentModificationError(
            f"{resource_type} was modified concurrently. Refresh and retry.",
            details={
                "resource_type": resource_type,
                "resource_id": str(resource_id),
                "current_updated_at": current_utc.isoformat(),
                "expected_updated_at": expected_utc.isoformat(),
            },
        )
