"""Research grant funding allocation & immutable transaction ledger contracts."""

from __future__ import annotations

import uuid
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date
from typing import Final, cast

from django.db import transaction
from django.db.models import BigIntegerField, Q, Sum
from django.db.models.functions import Coalesce

from apps.audit.services import AuditService
from apps.core.exceptions import (
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.enums import (
    FundingSourceType,
    FundingTransactionType,
    ResearchFundingStatus,
)
from apps.researchops.exceptions import InvalidStateTransitionError
from apps.researchops.models import FundingTransaction, ResearchFunding
from apps.researchops.services.access import (
    assert_has_any_permission,
    get_project_for_scope,
    require_active_membership,
    require_matching_tenant,
)

FUNDING_MANAGE_PERMISSIONS: Final[tuple[str, ...]] = ("researchops.funding.manage",)
FUNDING_VIEW_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.projects.view",
    "researchops.funding.manage",
)

__all__ = [
    "FUNDING_MANAGE_PERMISSIONS",
    "FUNDING_VIEW_PERMISSIONS",
    "FundingBalanceSummary",
    "FundingTransactionResult",
    "compute_funding_balance_summary",
    "create_research_funding",
    "get_funding_balance_summary",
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
class FundingTransactionResult:
    """Atomic result pairing appended ledger entry with recomputed grant balance."""

    funding: ResearchFunding
    transaction: FundingTransaction
    balance: FundingBalanceSummary


def _validate_paise_amount(
    value: object,
    *,
    field_name: str,
    allow_zero: bool,
) -> int:
    """Strictly validate non-boolean Python int paise amounts without int() casts."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationDomainError(f"{field_name} must be an integer in paise.")
    if allow_zero:
        if value < 0:
            raise ValidationDomainError(f"{field_name} must be a non-negative integer.")
    elif value <= 0:
        raise ValidationDomainError(f"{field_name} must be a positive integer.")
    return value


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
    disbursed_gross = int(aggregates["disbursements"] or 0)
    refunded_total = int(aggregates["refunds"] or 0)
    spent_paise = int(aggregates["expenditures"] or 0)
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
    if not clean_agency or len(clean_agency) > 180:
        raise ValidationDomainError("funding_agency must be 1-180 characters.")
    if source_type not in FundingSourceType.values:
        raise ValidationDomainError(f"Unsupported funding source_type '{source_type}'.")
    if status not in ResearchFundingStatus.values:
        raise ValidationDomainError(f"Unsupported funding status '{status}'.")
    validated_allocated_paise = _validate_paise_amount(
        allocated_amount_paise,
        field_name="allocated_amount_paise",
        allow_zero=True,
    )
    clean_currency = (currency or "").strip().upper()
    if len(clean_currency) != 3 or not clean_currency.isalpha():
        raise ValidationDomainError("currency must be a 3-letter ISO-4217 code.")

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
        funding = cast(
            ResearchFunding,
            ResearchFunding.objects.create(
                tenant_id=validated_tenant,
                research_project_id=project.id,
                funding_agency=clean_agency,
                source_type=source_type,
                sanction_reference=(sanction_reference or "").strip(),
                sanctioned_date=sanctioned_date,
                allocated_amount_paise=validated_allocated_paise,
                currency=clean_currency,
                status=status,
            ),
        )
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="researchops.funding_created",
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
    qs = ResearchFunding.objects.for_tenant(validated_tenant)
    if lock_for_update:
        qs = qs.select_for_update()
    funding = qs.filter(id=funding_id).first()
    if funding is None:
        raise ResourceNotFoundDomainError("Referenced research funding was not found.")
    get_project_for_scope(
        tenant_id=validated_tenant,
        project_id=funding.research_project_id,
        scope=scope,
        action_label="Viewing grant funding balance",
        trusted_internal=trusted_internal,
    )
    return compute_funding_balance_summary(
        tenant_id=validated_tenant,
        funding=cast(ResearchFunding, funding),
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
    allow_over_allocation: bool = False,
    enforce_cash_in_hand: bool = False,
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
    clean_budget_head = (budget_head or "").strip()
    if not clean_budget_head or len(clean_budget_head) > 64:
        raise ValidationDomainError("budget_head must be 1-64 characters.")

    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Recorder membership",
    )

    with transaction.atomic():
        funding = (
            ResearchFunding.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=funding_id)
            .first()
        )
        if funding is None:
            raise ResourceNotFoundDomainError(
                "Referenced research funding was not found."
            )
        get_project_for_scope(
            tenant_id=validated_tenant,
            project_id=funding.research_project_id,
            scope=scope,
            action_label="Recording ledger transactions for this research grant",
            trusted_internal=trusted_internal,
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
            funding=cast(ResearchFunding, funding),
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
                not allow_over_allocation
                and tx_amount > current.remaining_allocated_paise
            ):
                raise ValidationDomainError(
                    "Expenditure exceeds remaining allocated grant budget."
                )
            if enforce_cash_in_hand and tx_amount > current.cash_in_hand_paise:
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
                voucher_reference=(voucher_reference or "").strip(),
                description=(description or "").strip(),
                recorded_by_membership_id=actor.id,
            ),
        )

        updated_balance = compute_funding_balance_summary(
            tenant_id=validated_tenant,
            funding=cast(ResearchFunding, funding),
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
            action="researchops.funding_transaction_recorded",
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
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )

        return FundingTransactionResult(
            funding=cast(ResearchFunding, funding),
            transaction=tx_row,
            balance=updated_balance,
        )
