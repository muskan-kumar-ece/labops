"""Layer-3 read-only cross-module orchestration selectors (P7.1)."""

from __future__ import annotations

import uuid
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from apps.core.exceptions import PermissionDeniedDomainError
from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from apps.industryops.selectors import (
    ResearchProjectSponsorshipIndicator,
    get_research_project_sponsorship_indicator,
    list_collaboration_outcomes_queryset,
)
from apps.industryops.services.access import has_outcome_read_permission
from apps.labops.enums import BookingStatus, StockTransactionType
from apps.labops.selectors import list_bookings, list_stock_transactions
from apps.organizations.models import ScopeLevel
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.services import get_project_for_scope

BOOKING_READ_PERMISSIONS: Final[frozenset[str]] = frozenset(
    {
        "labops.bookings.request",
        "labops.bookings.approve",
        "labops.laboratories.view",
        "labops.assets.view",
    }
)
INVENTORY_READ_PERMISSIONS: Final[frozenset[str]] = frozenset(
    {
        "labops.inventory.view",
    }
)
ACTIVE_BOOKING_STATUSES: Final[frozenset[str]] = frozenset(
    {
        BookingStatus.PENDING,
        BookingStatus.APPROVED,
        BookingStatus.CHECKED_IN,
    }
)


@dataclass(frozen=True, slots=True)
class IntegrationBookingSummary:
    """Scoped read-only LabOps booking summary for a ResearchProject."""

    total_bookings: int
    active_bookings: int
    completed_bookings: int
    impact_flagged_bookings: int


@dataclass(frozen=True, slots=True)
class IntegrationConsumableUsageSummary:
    """Scoped read-only LabOps stock attribution summary for a ResearchProject."""

    total_stock_transactions: int
    issue_transactions_count: int
    return_transactions_count: int
    total_issued_quantity: Decimal
    total_returned_quantity: Decimal


@dataclass(frozen=True, slots=True)
class IntegrationOutcomeSummary:
    """Scoped non-financial CollaborationOutcome count summary for a ResearchProject."""

    total_outcomes: int
    by_type: dict[str, int]


@dataclass(frozen=True, slots=True)
class ResearchProjectIntegrationSummary:
    """Unified Layer-3 non-financial cross-module summary for one ResearchProject."""

    research_project_id: uuid.UUID
    tenant_id: uuid.UUID
    campus_id: uuid.UUID
    department_id: uuid.UUID
    project_code: str
    title: str
    project_type: str
    status: str
    sponsorship: ResearchProjectSponsorshipIndicator
    bookings_permitted: bool
    bookings: IntegrationBookingSummary | None
    inventory_permitted: bool
    inventory: IntegrationConsumableUsageSummary | None
    outcomes_permitted: bool
    outcomes: IntegrationOutcomeSummary | None


def _require_matching_tenant(tenant_id: uuid.UUID | str) -> uuid.UUID:
    validated = coerce_uuid(tenant_id)
    bound = active_tenant_id()
    if bound is None or bound != validated:
        raise TenantContextMissingError(
            "Integrations selectors require a matching active tenant_context()."
        )
    return validated


def get_research_project_integration_summary(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
) -> ResearchProjectIntegrationSummary:
    """Compose strictly scoped non-financial project summary via Layer-2 contracts."""
    validated_tenant = _require_matching_tenant(tenant_id)
    validated_project = coerce_uuid(project_id)
    perms = frozenset(caller_permissions or ())
    if scope is None or "researchops.projects.view" not in perms:
        raise PermissionDeniedDomainError(
            "Viewing integrated research project summary requires active scope and "
            "researchops.projects.view permission."
        )

    project = get_project_for_scope(
        tenant_id=validated_tenant,
        project_id=validated_project,
        scope=scope,
        action_label="viewing integrated research project summary",
    )

    sponsorship = get_research_project_sponsorship_indicator(
        tenant_id=validated_tenant,
        project_id=validated_project,
    )

    bookings_permitted = bool(perms & BOOKING_READ_PERMISSIONS)
    bookings_summary: IntegrationBookingSummary | None = None
    if bookings_permitted:
        rows = list(
            list_bookings(
                tenant_id=validated_tenant,
                scope=scope,
                research_project_id=validated_project,
            ).values_list("status", "impact_flagged")
        )
        total = len(rows)
        active_count = sum(1 for st, _ in rows if st in ACTIVE_BOOKING_STATUSES)
        completed_count = sum(1 for st, _ in rows if st == BookingStatus.COMPLETED)
        impact_count = sum(1 for _, flagged in rows if bool(flagged))
        bookings_summary = IntegrationBookingSummary(
            total_bookings=total,
            active_bookings=active_count,
            completed_bookings=completed_count,
            impact_flagged_bookings=impact_count,
        )

    inventory_permitted = bool(perms & INVENTORY_READ_PERMISSIONS)
    inventory_summary: IntegrationConsumableUsageSummary | None = None
    if inventory_permitted:
        tx_rows = list(
            list_stock_transactions(
                tenant_id=validated_tenant,
                scope=scope,
                research_project_id=validated_project,
            ).values_list("transaction_type", "delta_quantity")
        )
        issue_count = 0
        return_count = 0
        issued_qty = Decimal("0.000")
        returned_qty = Decimal("0.000")
        for tx_type, delta in tx_rows:
            if tx_type == StockTransactionType.ISSUE:
                issue_count += 1
                issued_qty += abs(Decimal(delta))
            elif tx_type == StockTransactionType.RETURN:
                return_count += 1
                returned_qty += abs(Decimal(delta))
        inventory_summary = IntegrationConsumableUsageSummary(
            total_stock_transactions=len(tx_rows),
            issue_transactions_count=issue_count,
            return_transactions_count=return_count,
            total_issued_quantity=issued_qty,
            total_returned_quantity=returned_qty,
        )

    outcomes_permitted = (
        has_outcome_read_permission(perms)
        and scope.scope_level != ScopeLevel.OWNED_ONLY
    )
    outcomes_summary: IntegrationOutcomeSummary | None = None
    if outcomes_permitted:
        outcome_types = list(
            list_collaboration_outcomes_queryset(
                tenant_id=validated_tenant,
                scope=scope,
                caller_permissions=perms,
                research_project_id=validated_project,
            ).values_list("outcome_type", flat=True)
        )
        by_type: dict[str, int] = {}
        for otype in outcome_types:
            key = str(otype)
            by_type[key] = by_type.get(key, 0) + 1
        outcomes_summary = IntegrationOutcomeSummary(
            total_outcomes=len(outcome_types),
            by_type=dict(sorted(by_type.items())),
        )

    return ResearchProjectIntegrationSummary(
        research_project_id=project.id,
        tenant_id=project.tenant_id,
        campus_id=project.campus_id,
        department_id=project.department_id,
        project_code=project.project_code,
        title=project.title,
        project_type=project.project_type,
        status=project.status,
        sponsorship=sponsorship,
        bookings_permitted=bookings_permitted,
        bookings=bookings_summary,
        inventory_permitted=inventory_permitted,
        inventory=inventory_summary,
        outcomes_permitted=outcomes_permitted,
        outcomes=outcomes_summary,
    )
