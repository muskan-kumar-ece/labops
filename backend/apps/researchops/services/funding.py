"""Research grant funding allocation & immutable transaction ledger contracts."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final, cast

from django.conf import settings
from django.db import transaction
from django.db.models import BigIntegerField, Q, QuerySet, Sum
from django.db.models.functions import Coalesce

from apps.audit.services import AuditService
from apps.core.exceptions import (
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.organizations.models import Membership
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.enums import (
    FundingSourceType,
    FundingTransactionType,
    ResearchFundingStatus,
    ResearchProjectStatus,
)
from apps.researchops.exceptions import InvalidStateTransitionError
from apps.researchops.models import (
    FundingTransaction,
    ResearchFunding,
    ResearchProject,
)
from apps.researchops.services.access import (
    assert_has_any_permission,
    get_project_for_scope,
    normalize_pagination_window,
    require_active_membership,
    require_matching_tenant,
    require_writable_subscription,
)

FUNDING_MANAGE_PERMISSIONS: Final[tuple[str, ...]] = ("researchops.funding.manage",)
FUNDING_VIEW_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.projects.view",
    "researchops.funding.manage",
)
FUNDING_AUDIT_ACTION_CREATED: Final[str] = "researchops.funding_created"
FUNDING_AUDIT_ACTION_TRANSACTION_RECORDED: Final[str] = (
    "researchops.funding_transaction_recorded"
)
MAX_FUNDING_AGENCY_LENGTH: Final[int] = 180
MAX_FUNDING_REFERENCE_LENGTH: Final[int] = 100
MAX_FUNDING_BUDGET_HEAD_LENGTH: Final[int] = 64
MAX_BIGINT_PAISE: Final[int] = 9_223_372_036_854_775_807
_TERMINAL_PROJECT_LOCK_STATUSES: Final[frozenset[str]] = frozenset(
    {ResearchProjectStatus.CANCELLED, ResearchProjectStatus.REJECTED}
)

__all__ = [
    "FUNDING_AUDIT_ACTION_CREATED",
    "FUNDING_AUDIT_ACTION_TRANSACTION_RECORDED",
    "FUNDING_MANAGE_PERMISSIONS",
    "FUNDING_VIEW_PERMISSIONS",
    "MAX_BIGINT_PAISE",
    "MAX_FUNDING_AGENCY_LENGTH",
    "MAX_FUNDING_BUDGET_HEAD_LENGTH",
    "MAX_FUNDING_REFERENCE_LENGTH",
    "FundingBalanceSummary",
    "FundingTransactionDetail",
    "FundingTransactionResult",
    "ResearchFundingDetail",
    "assert_funding_in_scope",
    "compute_funding_balance_summary",
    "compute_funding_balances_map",
    "create_research_funding",
    "enrich_funding_transactions",
    "enrich_project_fundings",
    "get_funding_balance_summary",
    "get_research_funding",
    "list_funding_transactions",
    "list_funding_transactions_queryset",
    "list_project_fundings",
    "list_project_fundings_queryset",
    "record_funding_transaction",
]


@dataclass(frozen=True, slots=True)
class FundingBalanceSummary:
    """Integer-paise grant balance breakdown derived from FundingTransaction."""

    funding_id: uuid.UUID
    research_project_id: uuid.UUID
    allocated_amount_paise: int
    disbursed_paise: int
    spent_paise: int
    remaining_allocated_paise: int
    cash_in_hand_paise: int


@dataclass(frozen=True, slots=True)
class ResearchFundingDetail:
    """Scoped grant record enriched with integer-paise balance totals."""

    id: uuid.UUID
    research_project_id: uuid.UUID
    funding_agency: str
    source_type: str
    sanction_reference: str
    sanctioned_date: date | None
    allocated_amount_paise: int
    currency: str
    status: str
    created_at: datetime
    disbursed_paise: int
    spent_paise: int
    remaining_allocated_paise: int
    cash_in_hand_paise: int


@dataclass(frozen=True, slots=True)
class FundingTransactionDetail:
    """Immutable ledger entry enriched with recorder display name."""

    id: uuid.UUID
    research_funding_id: uuid.UUID
    transaction_type: str
    budget_head: str
    amount_paise: int
    transaction_date: date
    voucher_reference: str
    description: str
    recorded_by_membership_id: uuid.UUID
    recorded_by_name: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class FundingTransactionResult:
    """Atomic result pairing appended ledger entry with recomputed grant balance."""

    funding: ResearchFunding
    transaction: FundingTransaction
    balance: FundingBalanceSummary
    warnings: tuple[str, ...] = ()


def _resolve_strict_budget_enabled() -> bool:
    return bool(getattr(settings, "RESEARCHOPS_FUNDING_STRICT_BUDGET", True))


def _resolve_enforce_cash_in_hand() -> bool:
    return bool(getattr(settings, "RESEARCHOPS_FUNDING_ENFORCE_CASH_IN_HAND", False))


def _validate_paise_amount(
    value: object,
    *,
    field_name: str,
    allow_zero: bool,
) -> int:
    """Strictly validate non-boolean Python int paise amounts without int() casts."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationDomainError(f"{field_name} must be an integer in paise.")
    if value > MAX_BIGINT_PAISE:
        raise ValidationDomainError(
            f"{field_name} exceeds maximum supported integer paise range."
        )
    if allow_zero:
        if value < 0:
            raise ValidationDomainError(f"{field_name} must be a non-negative integer.")
    elif value <= 0:
        raise ValidationDomainError(f"{field_name} must be a positive integer.")
    return value


def _validate_iso_date(value: object, *, field_name: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValidationDomainError(f"{field_name} must be a valid calendar date.")
    return value


def _build_balance_summary(
    *,
    funding: ResearchFunding,
    disbursed_gross: int,
    refunded_total: int,
    spent_paise: int,
) -> FundingBalanceSummary:
    disbursed_paise = disbursed_gross - refunded_total
    remaining_allocated_paise = int(funding.allocated_amount_paise) - spent_paise
    cash_in_hand_paise = disbursed_paise - spent_paise
    return FundingBalanceSummary(
        funding_id=funding.id,
        research_project_id=funding.research_project_id,
        allocated_amount_paise=int(funding.allocated_amount_paise),
        disbursed_paise=disbursed_paise,
        spent_paise=spent_paise,
        remaining_allocated_paise=remaining_allocated_paise,
        cash_in_hand_paise=cash_in_hand_paise,
    )


def compute_funding_balances_map(
    *,
    tenant_id: uuid.UUID,
    fundings: Sequence[ResearchFunding],
) -> dict[uuid.UUID, FundingBalanceSummary]:
    """Compute integer-paise balances for a sequence of grants in one query."""
    validated_tenant = require_matching_tenant(tenant_id)
    grant_list = list(fundings)
    if not grant_list:
        return {}
    grant_ids = [grant.id for grant in grant_list]
    grouped = (
        FundingTransaction.objects.for_tenant(validated_tenant)
        .filter(research_funding_id__in=grant_ids)
        .values("research_funding_id")
        .annotate(
            disbursements=Coalesce(
                Sum(
                    "amount_paise",
                    filter=Q(transaction_type=FundingTransactionType.DISBURSEMENT),
                    output_field=BigIntegerField(),
                ),
                0,
                output_field=BigIntegerField(),
            ),
            expenditures=Coalesce(
                Sum(
                    "amount_paise",
                    filter=Q(transaction_type=FundingTransactionType.EXPENDITURE),
                    output_field=BigIntegerField(),
                ),
                0,
                output_field=BigIntegerField(),
            ),
            refunds=Coalesce(
                Sum(
                    "amount_paise",
                    filter=Q(transaction_type=FundingTransactionType.REFUND),
                    output_field=BigIntegerField(),
                ),
                0,
                output_field=BigIntegerField(),
            ),
        )
    )
    totals_by_id: dict[uuid.UUID, dict[str, int]] = {
        row["research_funding_id"]: {
            "disbursements": int(row["disbursements"] or 0),
            "expenditures": int(row["expenditures"] or 0),
            "refunds": int(row["refunds"] or 0),
        }
        for row in grouped
    }
    summaries: dict[uuid.UUID, FundingBalanceSummary] = {}
    for grant in grant_list:
        row_totals = totals_by_id.get(grant.id, {})
        summaries[grant.id] = _build_balance_summary(
            funding=grant,
            disbursed_gross=row_totals.get("disbursements", 0),
            refunded_total=row_totals.get("refunds", 0),
            spent_paise=row_totals.get("expenditures", 0),
        )
    return summaries


def compute_funding_balance_summary(
    *,
    tenant_id: uuid.UUID,
    funding: ResearchFunding,
) -> FundingBalanceSummary:
    """Aggregate immutable grant ledger totals cleanly inside tenant context."""
    validated_tenant = require_matching_tenant(tenant_id)
    aggregates = (
        FundingTransaction.objects.for_tenant(validated_tenant)
        .filter(research_funding_id=funding.id)
        .aggregate(
            disbursements=Coalesce(
                Sum(
                    "amount_paise",
                    filter=Q(transaction_type=FundingTransactionType.DISBURSEMENT),
                    output_field=BigIntegerField(),
                ),
                0,
                output_field=BigIntegerField(),
            ),
            expenditures=Coalesce(
                Sum(
                    "amount_paise",
                    filter=Q(transaction_type=FundingTransactionType.EXPENDITURE),
                    output_field=BigIntegerField(),
                ),
                0,
                output_field=BigIntegerField(),
            ),
            refunds=Coalesce(
                Sum(
                    "amount_paise",
                    filter=Q(transaction_type=FundingTransactionType.REFUND),
                    output_field=BigIntegerField(),
                ),
                0,
                output_field=BigIntegerField(),
            ),
        )
    )
    return _build_balance_summary(
        funding=funding,
        disbursed_gross=int(aggregates["disbursements"] or 0),
        refunded_total=int(aggregates["refunds"] or 0),
        spent_paise=int(aggregates["expenditures"] or 0),
    )


def enrich_project_fundings(
    *,
    tenant_id: uuid.UUID,
    fundings: Sequence[ResearchFunding],
) -> list[ResearchFundingDetail]:
    """Attach batch-aggregated balances to grant rows without N+1 queries."""
    validated_tenant = require_matching_tenant(tenant_id)
    grant_list = list(fundings)
    if not grant_list:
        return []
    balances = compute_funding_balances_map(
        tenant_id=validated_tenant, fundings=grant_list
    )
    enriched: list[ResearchFundingDetail] = []
    for grant in grant_list:
        bal = balances[grant.id]
        enriched.append(
            ResearchFundingDetail(
                id=grant.id,
                research_project_id=grant.research_project_id,
                funding_agency=grant.funding_agency,
                source_type=grant.source_type,
                sanction_reference=grant.sanction_reference,
                sanctioned_date=grant.sanctioned_date,
                allocated_amount_paise=int(grant.allocated_amount_paise),
                currency=grant.currency,
                status=grant.status,
                created_at=grant.created_at,
                disbursed_paise=bal.disbursed_paise,
                spent_paise=bal.spent_paise,
                remaining_allocated_paise=bal.remaining_allocated_paise,
                cash_in_hand_paise=bal.cash_in_hand_paise,
            )
        )
    return enriched


def enrich_funding_transactions(
    *,
    tenant_id: uuid.UUID,
    transactions: Sequence[FundingTransaction],
) -> list[FundingTransactionDetail]:
    """Attach recorder display names to ledger rows in a single Membership query."""
    validated_tenant = require_matching_tenant(tenant_id)
    tx_list = list(transactions)
    if not tx_list:
        return []
    member_ids = {tx.recorded_by_membership_id for tx in tx_list}
    members_by_id = {
        m.id: m
        for m in Membership.objects.for_tenant(validated_tenant)
        .select_related("user")
        .filter(id__in=member_ids)
    }
    enriched: list[FundingTransactionDetail] = []
    for tx in tx_list:
        member = members_by_id.get(tx.recorded_by_membership_id)
        user = getattr(member, "user", None) if member is not None else None
        enriched.append(
            FundingTransactionDetail(
                id=tx.id,
                research_funding_id=tx.research_funding_id,
                transaction_type=tx.transaction_type,
                budget_head=tx.budget_head,
                amount_paise=int(tx.amount_paise),
                transaction_date=tx.transaction_date,
                voucher_reference=tx.voucher_reference,
                description=tx.description,
                recorded_by_membership_id=tx.recorded_by_membership_id,
                recorded_by_name=str(getattr(user, "full_name", "") or ""),
                created_at=tx.created_at,
            )
        )
    return enriched


def list_project_fundings_queryset(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    status: str | None = None,
    source_type: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[ResearchFunding]:
    """Return filtered QuerySet of ResearchFunding rows on a scoped project."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        FUNDING_VIEW_PERMISSIONS,
        detail=(
            "Viewing project funding grants requires "
            "researchops.projects.view or researchops.funding.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    project = get_project_for_scope(
        tenant_id=validated_tenant,
        project_id=project_id,
        scope=scope,
        action_label="Viewing funding allocations for this research project",
        trusted_internal=trusted_internal,
    )
    qs = ResearchFunding.objects.for_tenant(validated_tenant).filter(
        research_project_id=project.id
    )
    if status is not None and status != "":
        if status not in ResearchFundingStatus.values:
            raise ValidationDomainError(f"Unsupported funding status '{status}'.")
        qs = qs.filter(status=status)
    if source_type is not None and source_type != "":
        if source_type not in FundingSourceType.values:
            raise ValidationDomainError(
                f"Unsupported funding source_type '{source_type}'."
            )
        qs = qs.filter(source_type=source_type)
    return qs.order_by("-created_at", "id")


def list_project_fundings(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    status: str | None = None,
    source_type: str | None = None,
    limit: int = 25,
    offset: int = 0,
    trusted_internal: bool = False,
) -> list[ResearchFundingDetail]:
    """Return bounded, balance-enriched funding allocations for a scoped project."""
    safe_limit, safe_offset = normalize_pagination_window(limit=limit, offset=offset)
    qs = list_project_fundings_queryset(
        tenant_id=tenant_id,
        project_id=project_id,
        scope=scope,
        caller_permissions=caller_permissions,
        status=status,
        source_type=source_type,
        trusted_internal=trusted_internal,
    )
    rows = list(qs[safe_offset : safe_offset + safe_limit])
    return enrich_project_fundings(tenant_id=tenant_id, fundings=rows)


def _resolve_funding_for_scope(
    *,
    tenant_id: uuid.UUID,
    funding_id: uuid.UUID,
    scope: ScopeResolver | None,
    action_label: str,
    lock_for_update: bool = False,
    trusted_internal: bool = False,
) -> tuple[ResearchProject, ResearchFunding]:
    """Resolve grant and parent project using global parent-first lock order.

    Global ResearchOps lock order across lifecycle and funding transactions:
        1. ``pg_advisory_xact_lock`` on HTTP idempotency key (when applicable)
        2. ``ResearchProject`` row lock via ``get_project_for_scope(FOR UPDATE)``
        3. ``ResearchFunding`` row lock scoped to ``(tenant_id, id, project_id)``

    This matches ``transition_research_project_status()`` and
    ``create_research_funding()``, preventing concurrent cancellation races and
    eliminating AB-BA deadlocks between project and grant locks.
    """
    validated_tenant = require_matching_tenant(tenant_id)
    funding_ref = (
        ResearchFunding.objects.for_tenant(validated_tenant)
        .filter(id=funding_id)
        .first()
    )
    if funding_ref is None:
        raise ResourceNotFoundDomainError("Referenced research funding was not found.")

    project = get_project_for_scope(
        tenant_id=validated_tenant,
        project_id=funding_ref.research_project_id,
        scope=scope,
        action_label=action_label,
        lock_for_update=lock_for_update,
        trusted_internal=trusted_internal,
    )

    if lock_for_update:
        funding = (
            ResearchFunding.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=funding_id, research_project_id=project.id)
            .first()
        )
        if funding is None:
            raise ResourceNotFoundDomainError(
                "Referenced research funding was not found."
            )
        return project, cast(ResearchFunding, funding)

    return project, cast(ResearchFunding, funding_ref)


def assert_funding_in_scope(
    *,
    tenant_id: uuid.UUID,
    funding_id: uuid.UUID,
    scope: ScopeResolver | None,
    action_label: str = "Accessing this research funding allocation",
    lock_for_update: bool = False,
    trusted_internal: bool = False,
) -> ResearchFunding:
    """Resolve a tenant-owned grant and enforce ScopeResolver on its parent project."""
    _, funding = _resolve_funding_for_scope(
        tenant_id=tenant_id,
        funding_id=funding_id,
        scope=scope,
        action_label=action_label,
        lock_for_update=lock_for_update,
        trusted_internal=trusted_internal,
    )
    return funding


def get_research_funding(
    *,
    tenant_id: uuid.UUID,
    funding_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    trusted_internal: bool = False,
) -> ResearchFundingDetail:
    """Retrieve a single scoped grant with computed paise balances."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        FUNDING_VIEW_PERMISSIONS,
        detail=(
            "Viewing research funding grants requires "
            "researchops.projects.view or researchops.funding.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    funding = assert_funding_in_scope(
        tenant_id=validated_tenant,
        funding_id=funding_id,
        scope=scope,
        action_label="Viewing this research funding allocation",
        trusted_internal=trusted_internal,
    )
    return enrich_project_fundings(tenant_id=validated_tenant, fundings=[funding])[0]


def list_funding_transactions_queryset(
    *,
    tenant_id: uuid.UUID,
    funding_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    transaction_type: str | None = None,
    budget_head: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    trusted_internal: bool = False,
) -> QuerySet[FundingTransaction]:
    """Return filtered QuerySet of immutable FundingTransaction rows for a grant."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        FUNDING_VIEW_PERMISSIONS,
        detail=(
            "Viewing funding ledger transactions requires "
            "researchops.projects.view or researchops.funding.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    if date_from is not None and date_to is not None and date_from > date_to:
        raise ValidationDomainError("date_from cannot be later than date_to.")
    funding = assert_funding_in_scope(
        tenant_id=validated_tenant,
        funding_id=funding_id,
        scope=scope,
        action_label="Viewing ledger transactions for this research grant",
        trusted_internal=trusted_internal,
    )
    qs = FundingTransaction.objects.for_tenant(validated_tenant).filter(
        research_funding_id=funding.id
    )
    if transaction_type is not None and transaction_type != "":
        if transaction_type not in FundingTransactionType.values:
            raise ValidationDomainError(
                f"Unsupported funding transaction_type '{transaction_type}'."
            )
        qs = qs.filter(transaction_type=transaction_type)
    if budget_head is not None and budget_head != "":
        clean_head = budget_head.strip()
        if not clean_head:
            raise ValidationDomainError("budget_head filter cannot be blank.")
        if len(clean_head) > MAX_FUNDING_BUDGET_HEAD_LENGTH:
            raise ValidationDomainError(
                "budget_head filter cannot exceed "
                f"{MAX_FUNDING_BUDGET_HEAD_LENGTH} characters."
            )
        qs = qs.filter(budget_head__iexact=clean_head)
    if date_from is not None:
        qs = qs.filter(transaction_date__gte=date_from)
    if date_to is not None:
        qs = qs.filter(transaction_date__lte=date_to)
    return qs.order_by("-transaction_date", "-created_at", "id")


def list_funding_transactions(
    *,
    tenant_id: uuid.UUID,
    funding_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    transaction_type: str | None = None,
    budget_head: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = 25,
    offset: int = 0,
    trusted_internal: bool = False,
) -> list[FundingTransactionDetail]:
    """Return bounded, enriched ledger entries for a scoped research grant."""
    safe_limit, safe_offset = normalize_pagination_window(limit=limit, offset=offset)
    qs = list_funding_transactions_queryset(
        tenant_id=tenant_id,
        funding_id=funding_id,
        scope=scope,
        caller_permissions=caller_permissions,
        transaction_type=transaction_type,
        budget_head=budget_head,
        date_from=date_from,
        date_to=date_to,
        trusted_internal=trusted_internal,
    )
    rows = list(qs[safe_offset : safe_offset + safe_limit])
    return enrich_funding_transactions(tenant_id=tenant_id, transactions=rows)


def create_research_funding(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    funding_agency: str,
    source_type: str,
    allocated_amount_paise: int,
    sanction_reference: str = "",
    sanctioned_date: date | None = None,
    currency: str = "INR",
    status: str = ResearchFundingStatus.SANCTIONED,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> ResearchFunding:
    """Create a sanctioned/proposed research funding allocation for a project."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        FUNDING_MANAGE_PERMISSIONS,
        detail=(
            "Creating research funding grants requires "
            "researchops.funding.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    clean_agency = (funding_agency or "").strip()
    if not clean_agency or len(clean_agency) > MAX_FUNDING_AGENCY_LENGTH:
        raise ValidationDomainError(
            f"funding_agency must be 1-{MAX_FUNDING_AGENCY_LENGTH} characters."
        )
    if source_type not in FundingSourceType.values:
        raise ValidationDomainError(f"Unsupported funding source_type '{source_type}'.")
    if status not in ResearchFundingStatus.values:
        raise ValidationDomainError(f"Unsupported funding status '{status}'.")
    validated_allocated_paise = _validate_paise_amount(
        allocated_amount_paise,
        field_name="allocated_amount_paise",
        allow_zero=True,
    )
    clean_sanction_ref = (sanction_reference or "").strip()
    if len(clean_sanction_ref) > MAX_FUNDING_REFERENCE_LENGTH:
        raise ValidationDomainError(
            "sanction_reference must be at most "
            f"{MAX_FUNDING_REFERENCE_LENGTH} characters."
        )
    if sanctioned_date is not None:
        _validate_iso_date(sanctioned_date, field_name="sanctioned_date")
    clean_currency = (currency or "").strip().upper()
    if (
        len(clean_currency) != 3
        or not clean_currency.isascii()
        or not clean_currency.isalpha()
    ):
        raise ValidationDomainError("currency must be a 3-letter ISO-4217 code.")

    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )

    with transaction.atomic():
        project = get_project_for_scope(
            tenant_id=validated_tenant,
            project_id=project_id,
            scope=scope,
            action_label="Creating funding on this research project",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        if project.status in _TERMINAL_PROJECT_LOCK_STATUSES:
            raise InvalidStateTransitionError(
                f"Cannot allocate funding to a {project.status} project."
            )
        funding = cast(
            ResearchFunding,
            ResearchFunding.objects.create(
                tenant_id=validated_tenant,
                research_project_id=project.id,
                funding_agency=clean_agency,
                source_type=source_type,
                sanction_reference=clean_sanction_ref,
                sanctioned_date=sanctioned_date,
                allocated_amount_paise=validated_allocated_paise,
                currency=clean_currency,
                status=status,
            ),
        )
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action=FUNDING_AUDIT_ACTION_CREATED,
            resource_type="research_funding",
            resource_id=funding.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "research_project_id": str(project.id),
                "funding_agency": funding.funding_agency,
                "source_type": funding.source_type,
                "allocated_amount_paise": funding.allocated_amount_paise,
                "currency": funding.currency,
                "status": funding.status,
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return funding


def get_funding_balance_summary(
    *,
    tenant_id: uuid.UUID,
    funding_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    lock_for_update: bool = False,
    trusted_internal: bool = False,
) -> FundingBalanceSummary:
    """Authorize scope/RBAC and compute live paise balances for a grant."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        FUNDING_VIEW_PERMISSIONS,
        detail=(
            "Viewing grant funding balances requires "
            "researchops.projects.view or researchops.funding.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    _, funding = _resolve_funding_for_scope(
        tenant_id=validated_tenant,
        funding_id=funding_id,
        scope=scope,
        action_label="Viewing grant funding balance",
        lock_for_update=lock_for_update,
        trusted_internal=trusted_internal,
    )
    return compute_funding_balance_summary(
        tenant_id=validated_tenant,
        funding=funding,
    )


def record_funding_transaction(
    *,
    tenant_id: uuid.UUID,
    funding_id: uuid.UUID,
    transaction_type: str,
    amount_paise: int,
    transaction_date: date,
    budget_head: str = "GENERAL",
    voucher_reference: str = "",
    description: str = "",
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    allow_over_allocation: bool | None = None,
    enforce_cash_in_hand: bool | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> FundingTransactionResult:
    """Append an immutable grant ledger transaction under SELECT FOR UPDATE lock."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        FUNDING_MANAGE_PERMISSIONS,
        detail=(
            "Recording research grant transactions requires "
            "researchops.funding.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    if transaction_type not in FundingTransactionType.values:
        raise ValidationDomainError(
            f"Unsupported funding transaction_type '{transaction_type}'."
        )
    validated_amount_paise = _validate_paise_amount(
        amount_paise,
        field_name="amount_paise",
        allow_zero=False,
    )
    _validate_iso_date(transaction_date, field_name="transaction_date")
    clean_budget_head = (budget_head or "").strip()
    if not clean_budget_head or len(clean_budget_head) > MAX_FUNDING_BUDGET_HEAD_LENGTH:
        raise ValidationDomainError(
            f"budget_head must be 1-{MAX_FUNDING_BUDGET_HEAD_LENGTH} characters."
        )
    clean_voucher_ref = (voucher_reference or "").strip()
    if len(clean_voucher_ref) > MAX_FUNDING_REFERENCE_LENGTH:
        raise ValidationDomainError(
            "voucher_reference must be at most "
            f"{MAX_FUNDING_REFERENCE_LENGTH} characters."
        )

    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Recorder membership",
    )

    effective_allow_over = (
        not _resolve_strict_budget_enabled()
        if allow_over_allocation is None
        else bool(allow_over_allocation)
    )
    effective_enforce_cash = (
        _resolve_enforce_cash_in_hand()
        if enforce_cash_in_hand is None
        else bool(enforce_cash_in_hand)
    )

    with transaction.atomic():
        # Acquire ResearchProject FOR UPDATE before ResearchFunding FOR UPDATE
        # so ledger writes serialize strictly with lifecycle transitions and
        # maintain parent-first lock order without deadlocks.
        project, funding = _resolve_funding_for_scope(
            tenant_id=validated_tenant,
            funding_id=funding_id,
            scope=scope,
            action_label="Recording ledger transactions for this research grant",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        if project.status in _TERMINAL_PROJECT_LOCK_STATUSES:
            raise InvalidStateTransitionError(
                f"Cannot record funding transactions on a {project.status} project."
            )

        if funding.status in {
            ResearchFundingStatus.PROPOSED,
            ResearchFundingStatus.CLOSED,
        }:
            raise InvalidStateTransitionError(
                f"Cannot record transactions when grant status is '{funding.status}'."
            )

        current = compute_funding_balance_summary(
            tenant_id=validated_tenant,
            funding=funding,
        )
        tx_amount = validated_amount_paise

        if transaction_type == FundingTransactionType.REFUND:
            if tx_amount > current.cash_in_hand_paise:
                raise ValidationDomainError(
                    "Refund amount exceeds available unspent cash in hand on grant."
                )
        elif transaction_type == FundingTransactionType.EXPENDITURE:
            if funding.status == ResearchFundingStatus.EXHAUSTED:
                raise InvalidStateTransitionError(
                    "Cannot record new expenditure on an EXHAUSTED grant."
                )
            if (
                not effective_allow_over
                and tx_amount > current.remaining_allocated_paise
            ):
                raise ValidationDomainError(
                    "Expenditure exceeds remaining allocated grant budget."
                )
            if effective_enforce_cash and tx_amount > current.cash_in_hand_paise:
                raise ValidationDomainError(
                    "Expenditure exceeds available disbursed cash in hand."
                )

        tx_row = cast(
            FundingTransaction,
            FundingTransaction.objects.create(
                tenant_id=validated_tenant,
                research_funding_id=funding.id,
                transaction_type=transaction_type,
                budget_head=clean_budget_head,
                amount_paise=tx_amount,
                transaction_date=transaction_date,
                voucher_reference=clean_voucher_ref,
                description=(description or "").strip(),
                recorded_by_membership_id=actor.id,
            ),
        )

        updated_balance = compute_funding_balance_summary(
            tenant_id=validated_tenant,
            funding=funding,
        )

        warnings: list[str] = []
        if (
            transaction_type == FundingTransactionType.EXPENDITURE
            and updated_balance.remaining_allocated_paise < 0
        ):
            warnings.append(
                "Expenditure exceeds allocated grant budget "
                "(strict budget enforcement disabled)."
            )

        new_status = funding.status
        if (
            transaction_type == FundingTransactionType.EXPENDITURE
            and funding.allocated_amount_paise > 0
            and updated_balance.spent_paise >= funding.allocated_amount_paise
        ):
            new_status = ResearchFundingStatus.EXHAUSTED
        elif funding.status == ResearchFundingStatus.SANCTIONED and (
            transaction_type
            in {
                FundingTransactionType.DISBURSEMENT,
                FundingTransactionType.EXPENDITURE,
            }
        ):
            new_status = ResearchFundingStatus.ACTIVE

        if new_status != funding.status:
            funding.status = new_status
            funding.save(update_fields=["status"])

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action=FUNDING_AUDIT_ACTION_TRANSACTION_RECORDED,
            resource_type="research_funding",
            resource_id=funding.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "transaction_id": str(tx_row.id),
                "transaction_type": tx_row.transaction_type,
                "budget_head": tx_row.budget_head,
                "amount_paise": tx_row.amount_paise,
                "remaining_allocated_paise": updated_balance.remaining_allocated_paise,
                "cash_in_hand_paise": updated_balance.cash_in_hand_paise,
                "grant_status": funding.status,
                "budget_exceeded": updated_balance.remaining_allocated_paise < 0,
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )

        return FundingTransactionResult(
            funding=funding,
            transaction=tx_row,
            balance=updated_balance,
            warnings=tuple(warnings),
        )
