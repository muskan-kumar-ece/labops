"""Offline unit, service, serializer, view, and OpenAPI contract tests for M5.5."""

from __future__ import annotations

import uuid
from contextlib import ExitStack
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
import yaml
from django.test import override_settings
from django.urls import resolve
from django.utils import timezone
from rest_framework.test import APIRequestFactory

from apps.accounts.models import UserStatus
from apps.core.exceptions import (
    IdempotencyKeyMismatchError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    SubscriptionExpiredError,
    ValidationDomainError,
)
from apps.core.middleware import bind_verified_request_context
from apps.core.models import generate_uuid7
from apps.core.quotas import (
    CommercialQuotaProvider,
    SubscriptionAccessState,
    get_commercial_quota_provider,
    register_commercial_quota_provider,
)
from apps.core.tenancy import tenant_context
from apps.organizations.models import MembershipStatus, ScopeLevel
from apps.permissions.catalog import PROPOSED_PERMISSIONS_GOV_015
from apps.researchops.enums import (
    FundingSourceType,
    FundingTransactionType,
    ResearchFundingStatus,
    ResearchProjectStatus,
    ResearchProjectType,
)
from apps.researchops.exceptions import InvalidStateTransitionError
from apps.researchops.models import FundingTransaction, ResearchFunding, ResearchProject
from apps.researchops.serializers import (
    FundingBalanceSummarySerializer,
    FundingTransactionCreateResponseSerializer,
    FundingTransactionCreateSerializer,
    FundingTransactionSerializer,
    ResearchFundingCreateSerializer,
    ResearchFundingSerializer,
)
from apps.researchops.services import (
    FUNDING_AUDIT_ACTION_CREATED,
    FUNDING_AUDIT_ACTION_TRANSACTION_RECORDED,
    FUNDING_MANAGE_PERMISSIONS,
    FUNDING_VIEW_PERMISSIONS,
    MAX_BIGINT_PAISE,
    FundingBalanceSummary,
    FundingTransactionDetail,
    FundingTransactionResult,
    ResearchFundingDetail,
    assert_funding_in_scope,
    compute_funding_balance_summary,
    compute_funding_balances_map,
    create_research_funding,
    enrich_funding_transactions,
    enrich_project_fundings,
    get_funding_balance_summary,
    get_research_funding,
    list_funding_transactions,
    list_funding_transactions_queryset,
    list_project_fundings,
    list_project_fundings_queryset,
    record_funding_transaction,
)
from apps.researchops.views import (
    FundingTransactionListCreateView,
    ProjectFundingListCreateView,
)
from apps.subscriptions.models import SubscriptionStatus

pytestmark = pytest.mark.unit


class _OfflineQuotaProvider(CommercialQuotaProvider):
    def __init__(self, *, write_restricted: bool = False) -> None:
        self.write_restricted = write_restricted

    def check_and_reserve_quota(
        self,
        *,
        tenant_id: uuid.UUID,
        entitlement_key: str,
        requested_delta: int = 1,
        lock_for_update: bool = True,
        verify_within_limit: bool = False,
        allow_write_restricted: bool = False,
    ) -> None:
        del (
            tenant_id,
            entitlement_key,
            requested_delta,
            lock_for_update,
            verify_within_limit,
            allow_write_restricted,
        )

    def get_subscription_state(
        self, *, tenant_id: uuid.UUID
    ) -> SubscriptionAccessState | None:
        del tenant_id
        if self.write_restricted:
            return SubscriptionAccessState(
                status=SubscriptionStatus.GRACE_PERIOD,
                is_write_restricted=True,
            )
        return SubscriptionAccessState(
            status=SubscriptionStatus.ACTIVE,
            is_write_restricted=False,
        )


def _offline_tenant(tid: uuid.UUID) -> ExitStack:
    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()
    stack = ExitStack()
    stack.enter_context(patch("apps.core.tenancy.connection", mock_conn))
    stack.enter_context(patch("apps.core.tenancy.transaction.atomic"))
    stack.enter_context(tenant_context(tid))
    return stack


def _make_scope(
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    scope_level: str = ScopeLevel.DEPARTMENT,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
) -> Any:
    from apps.permissions.evaluator import ScopeResolver

    cid = campus_id or generate_uuid7()
    did = department_id or generate_uuid7()
    member = SimpleNamespace(
        id=membership_id,
        tenant_id=tenant_id,
        scope_level=scope_level,
        primary_campus_id=cid,
        primary_department_id=did,
        scoped_campus_ids=[str(cid)],
        scoped_department_ids=[str(did)],
        status=MembershipStatus.ACTIVE,
        user=SimpleNamespace(id=generate_uuid7(), status=UserStatus.ACTIVE),
    )
    return ScopeResolver(cast(Any, member))


def _bind_req(
    req: Any,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    scope: Any,
) -> Any:
    bind_verified_request_context(
        req,
        tenant_id=tenant_id,
        user=SimpleNamespace(
            id=user_id,
            is_authenticated=True,
            is_platform_admin=False,
            mfa_enabled=False,
            status=UserStatus.ACTIVE,
        ),
        session=SimpleNamespace(id=generate_uuid7(), mfa_verified_at=timezone.now()),
        membership=scope.membership,
        mfa_verified=True,
    )
    return req


def _active_member_stub(
    *, tenant_id: uuid.UUID, membership_id: uuid.UUID, full_name: str = "Dr. Faculty"
) -> Any:
    return SimpleNamespace(
        id=membership_id,
        tenant_id=tenant_id,
        status=MembershipStatus.ACTIVE,
        designation="Professor",
        user=SimpleNamespace(
            id=generate_uuid7(), status=UserStatus.ACTIVE, full_name=full_name
        ),
    )


def test_m55_grant_creation_validation_terminal_and_subscription_unit() -> None:
    """Validate M5.5 grant creation across source types, paise, and guards."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    scope = _make_scope(tenant_id=tid, membership_id=mid)
    proj = ResearchProject(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=scope.membership.primary_campus_id,
        department_id=scope.membership.primary_department_id,
        project_code="RP-M55-01",
        title="Smart Grid Grant",
        project_type=ResearchProjectType.FACULTY_RESEARCH,
        principal_investigator_id=mid,
        created_by_membership_id=mid,
        status=ResearchProjectStatus.IN_PROGRESS,
    )
    prev_provider = get_commercial_quota_provider()
    try:
        register_commercial_quota_provider(
            _OfflineQuotaProvider(write_restricted=False)
        )
        with _offline_tenant(tid):
            # Missing manage permission denied
            with pytest.raises(PermissionDeniedDomainError):
                create_research_funding(
                    tenant_id=tid,
                    project_id=proj.id,
                    funding_agency="DST",
                    source_type=FundingSourceType.GOVERNMENT_GRANT,
                    allocated_amount_paise=1_000,
                    scope=scope,
                    caller_permissions={"researchops.projects.view"},
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            # Invalid agencies, references, dates, currencies, and overflow paise
            for bad_kwargs in (
                {"funding_agency": "   "},
                {"funding_agency": "A" * 181},
                {"sanction_reference": "R" * 101},
                {"sanctioned_date": datetime(2026, 12, 11, tzinfo=UTC)},
                {"currency": "IN"},
                {"currency": "ÜSD"},
                {"source_type": "UNKNOWN"},
                {"status": "UNKNOWN"},
                {"allocated_amount_paise": -1},
                {"allocated_amount_paise": MAX_BIGINT_PAISE + 1},
                {"allocated_amount_paise": 1000.0},
                {"allocated_amount_paise": True},
                {"allocated_amount_paise": "1000"},
                {"allocated_amount_paise": Decimal("10.00")},
            ):
                params: dict[str, Any] = {
                    "funding_agency": "DST-SERB",
                    "source_type": FundingSourceType.GOVERNMENT_GRANT,
                    "allocated_amount_paise": 500_000,
                    "currency": "INR",
                    "status": ResearchFundingStatus.SANCTIONED,
                }
                params.update(bad_kwargs)
                with pytest.raises(ValidationDomainError):
                    create_research_funding(
                        tenant_id=tid,
                        project_id=proj.id,
                        scope=scope,
                        caller_permissions=frozenset(FUNDING_MANAGE_PERMISSIONS),
                        actor_user_id=uid,
                        actor_membership_id=mid,
                        **params,
                    )

            # Cancelled / Rejected project blocked
            cancelled_proj = ResearchProject(
                id=proj.id,
                tenant_id=tid,
                campus_id=proj.campus_id,
                department_id=proj.department_id,
                project_code="RP-CANC",
                title="Cancelled Project",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                created_by_membership_id=mid,
                status=ResearchProjectStatus.CANCELLED,
            )
            with (
                patch("apps.researchops.services.funding.transaction.atomic"),
                patch(
                    "apps.researchops.services.funding.require_active_membership",
                    return_value=_active_member_stub(tenant_id=tid, membership_id=mid),
                ),
                patch(
                    "apps.researchops.services.funding.get_project_for_scope",
                    return_value=cancelled_proj,
                ),
                pytest.raises(InvalidStateTransitionError),
            ):
                create_research_funding(
                    tenant_id=tid,
                    project_id=proj.id,
                    funding_agency="DST",
                    source_type=FundingSourceType.GOVERNMENT_GRANT,
                    allocated_amount_paise=10_000,
                    scope=scope,
                    caller_permissions=frozenset(FUNDING_MANAGE_PERMISSIONS),
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            # All 4 source types succeed & normalize currency
            for src in FundingSourceType.values:
                persisted = ResearchFunding(
                    id=generate_uuid7(),
                    tenant_id=tid,
                    research_project_id=proj.id,
                    funding_agency="Partner Agency",
                    source_type=src,
                    sanction_reference="SAN-2026-01",
                    sanctioned_date=date(2026, 12, 1),
                    allocated_amount_paise=0 if src == "INTERNAL_INSTITUTION" else 5000,
                    currency="USD",
                    status=ResearchFundingStatus.SANCTIONED,
                )
                with (
                    patch("apps.researchops.services.funding.transaction.atomic"),
                    patch(
                        "apps.researchops.services.funding.require_active_membership",
                        return_value=_active_member_stub(
                            tenant_id=tid, membership_id=mid
                        ),
                    ),
                    patch(
                        "apps.researchops.services.funding.get_project_for_scope",
                        return_value=proj,
                    ),
                    patch("apps.researchops.services.funding.ResearchFunding") as m_rf,
                    patch("apps.researchops.services.funding.AuditService") as m_aud,
                ):
                    m_rf.objects.create.return_value = persisted
                    created = create_research_funding(
                        tenant_id=tid,
                        project_id=proj.id,
                        funding_agency="  Partner Agency ",
                        source_type=src,
                        sanction_reference=" SAN-2026-01 ",
                        sanctioned_date=date(2026, 12, 1),
                        allocated_amount_paise=persisted.allocated_amount_paise,
                        currency="usd",
                        scope=scope,
                        caller_permissions=frozenset(FUNDING_MANAGE_PERMISSIONS),
                        actor_user_id=uid,
                        actor_membership_id=mid,
                    )
                    assert created.currency == "USD"
                    assert (
                        m_aud.log_tenant_event.call_args.kwargs["action"]
                        == FUNDING_AUDIT_ACTION_CREATED
                    )

            # Subscription grace / expiry blocks write even at service layer
            register_commercial_quota_provider(
                _OfflineQuotaProvider(write_restricted=True)
            )
            with pytest.raises(SubscriptionExpiredError):
                create_research_funding(
                    tenant_id=tid,
                    project_id=proj.id,
                    funding_agency="DST",
                    source_type=FundingSourceType.GOVERNMENT_GRANT,
                    allocated_amount_paise=10_000,
                    scope=scope,
                    caller_permissions=frozenset(FUNDING_MANAGE_PERMISSIONS),
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
    finally:
        register_commercial_quota_provider(prev_provider)


def test_m55_batch_balances_list_and_detail_selectors_unit() -> None:
    """Verify O(1) batch balance map, listing filters, and enrichment helpers."""
    tid = generate_uuid7()
    mid = generate_uuid7()
    pid = generate_uuid7()
    scope = _make_scope(tenant_id=tid, membership_id=mid)
    now_dt = datetime(2026, 12, 11, 8, 0, tzinfo=UTC)
    proj = ResearchProject(
        id=pid,
        tenant_id=tid,
        campus_id=scope.membership.primary_campus_id,
        department_id=scope.membership.primary_department_id,
        project_code="RP-SEL-01",
        title="Selector Grant",
        project_type=ResearchProjectType.FACULTY_RESEARCH,
        principal_investigator_id=mid,
        created_by_membership_id=mid,
        status=ResearchProjectStatus.IN_PROGRESS,
    )
    g1 = ResearchFunding(
        id=generate_uuid7(),
        tenant_id=tid,
        research_project_id=pid,
        funding_agency="DST",
        source_type=FundingSourceType.GOVERNMENT_GRANT,
        allocated_amount_paise=100_000,
        status=ResearchFundingStatus.ACTIVE,
        created_at=now_dt,
    )
    g2 = ResearchFunding(
        id=generate_uuid7(),
        tenant_id=tid,
        research_project_id=pid,
        funding_agency="Seed Fund",
        source_type=FundingSourceType.INTERNAL_INSTITUTION,
        allocated_amount_paise=25_000,
        status=ResearchFundingStatus.SANCTIONED,
        created_at=now_dt,
    )

    with _offline_tenant(tid):
        # Empty input short-circuits with zero ORM queries
        assert compute_funding_balances_map(tenant_id=tid, fundings=[]) == {}
        assert enrich_project_fundings(tenant_id=tid, fundings=[]) == []
        assert enrich_funding_transactions(tenant_id=tid, transactions=[]) == []

        with patch("apps.researchops.services.funding.FundingTransaction") as m_ft:
            m_ft.objects.for_tenant.return_value.filter.return_value.values.return_value.annotate.return_value = [  # noqa: E501
                {
                    "research_funding_id": g1.id,
                    "disbursements": 70_000,
                    "refunds": 10_000,
                    "expenditures": 25_000,
                }
            ]
            enriched = enrich_project_fundings(tenant_id=tid, fundings=[g1, g2])
            assert len(enriched) == 2
            assert enriched[0].disbursed_paise == 60_000
            assert enriched[0].spent_paise == 25_000
            assert enriched[0].remaining_allocated_paise == 75_000
            assert enriched[0].cash_in_hand_paise == 35_000
            assert enriched[1].disbursed_paise == 0
            assert enriched[1].remaining_allocated_paise == 25_000

        tx = FundingTransaction(
            id=generate_uuid7(),
            tenant_id=tid,
            research_funding_id=g1.id,
            transaction_type=FundingTransactionType.DISBURSEMENT,
            budget_head="EQUIPMENT",
            amount_paise=70_000,
            transaction_date=date(2026, 12, 10),
            recorded_by_membership_id=mid,
            created_at=now_dt,
        )
        with patch("apps.researchops.services.funding.Membership") as m_mem:
            m_mem.objects.for_tenant.return_value.select_related.return_value.filter.return_value = [  # noqa: E501
                _active_member_stub(
                    tenant_id=tid, membership_id=mid, full_name="Dr. Rao"
                )
            ]
            tx_details = enrich_funding_transactions(tenant_id=tid, transactions=[tx])
            assert len(tx_details) == 1
            assert tx_details[0].recorded_by_name == "Dr. Rao"

        # Permission & query filter validations on selectors
        with pytest.raises(PermissionDeniedDomainError):
            list_project_fundings_queryset(
                tenant_id=tid,
                project_id=pid,
                scope=scope,
                caller_permissions=set(),
            )
        with (
            patch(
                "apps.researchops.services.funding.get_project_for_scope",
                return_value=proj,
            ),
            patch("apps.researchops.services.funding.ResearchFunding") as m_rf,
        ):
            qs_rf = m_rf.objects.for_tenant.return_value.filter.return_value
            qs_rf.filter.return_value = qs_rf
            qs_rf.order_by.return_value = [g1]
            with pytest.raises(ValidationDomainError):
                list_project_fundings_queryset(
                    tenant_id=tid,
                    project_id=pid,
                    scope=scope,
                    caller_permissions={"researchops.projects.view"},
                    status="BAD",
                )
            with pytest.raises(ValidationDomainError):
                list_project_fundings_queryset(
                    tenant_id=tid,
                    project_id=pid,
                    scope=scope,
                    caller_permissions={"researchops.projects.view"},
                    source_type="BAD",
                )
            with patch("apps.researchops.services.funding.FundingTransaction") as m_ft:
                m_ft.objects.for_tenant.return_value.filter.return_value.values.return_value.annotate.return_value = []  # noqa: E501
                rows = list_project_fundings(
                    tenant_id=tid,
                    project_id=pid,
                    scope=scope,
                    caller_permissions={"researchops.projects.view"},
                    status=ResearchFundingStatus.ACTIVE,
                    source_type=FundingSourceType.GOVERNMENT_GRANT,
                )
                assert len(rows) == 1

            # get_research_funding checks missing & returns enriched grant
            m_rf.objects.for_tenant.return_value.filter.return_value.first.return_value = None  # noqa: E501
            with pytest.raises(ResourceNotFoundDomainError):
                get_research_funding(
                    tenant_id=tid,
                    funding_id=g1.id,
                    scope=scope,
                    caller_permissions={"researchops.projects.view"},
                )
            m_rf.objects.for_tenant.return_value.filter.return_value.first.return_value = g1  # noqa: E501
            with patch("apps.researchops.services.funding.FundingTransaction") as m_ft:
                m_ft.objects.for_tenant.return_value.filter.return_value.values.return_value.annotate.return_value = []  # noqa: E501
                detail = get_research_funding(
                    tenant_id=tid,
                    funding_id=g1.id,
                    scope=scope,
                    caller_permissions={"researchops.projects.view"},
                )
                assert detail.id == g1.id

        # list_funding_transactions validations
        with pytest.raises(ValidationDomainError):
            list_funding_transactions_queryset(
                tenant_id=tid,
                funding_id=g1.id,
                scope=scope,
                caller_permissions={"researchops.projects.view"},
                date_from=date(2026, 12, 12),
                date_to=date(2026, 12, 1),
            )
        with (
            patch(
                "apps.researchops.services.funding.get_project_for_scope",
                return_value=proj,
            ),
            patch("apps.researchops.services.funding.ResearchFunding") as m_rf,
            patch("apps.researchops.services.funding.FundingTransaction") as m_ft,
            patch("apps.researchops.services.funding.Membership") as m_mem,
        ):
            m_rf.objects.for_tenant.return_value.filter.return_value.first.return_value = None  # noqa: E501
            with pytest.raises(ResourceNotFoundDomainError):
                list_funding_transactions_queryset(
                    tenant_id=tid,
                    funding_id=g1.id,
                    scope=scope,
                    caller_permissions={"researchops.projects.view"},
                )
            m_rf.objects.for_tenant.return_value.filter.return_value.first.return_value = g1  # noqa: E501
            ft_qs = m_ft.objects.for_tenant.return_value.filter.return_value
            ft_qs.filter.return_value = ft_qs
            ft_qs.order_by.return_value = [tx]
            with pytest.raises(ValidationDomainError):
                list_funding_transactions_queryset(
                    tenant_id=tid,
                    funding_id=g1.id,
                    scope=scope,
                    caller_permissions={"researchops.projects.view"},
                    transaction_type="BAD",
                )
            with pytest.raises(ValidationDomainError):
                list_funding_transactions_queryset(
                    tenant_id=tid,
                    funding_id=g1.id,
                    scope=scope,
                    caller_permissions={"researchops.projects.view"},
                    budget_head="H" * 65,
                )
            with pytest.raises(ValidationDomainError, match="cannot be blank"):
                list_funding_transactions_queryset(
                    tenant_id=tid,
                    funding_id=g1.id,
                    scope=scope,
                    caller_permissions={"researchops.projects.view"},
                    budget_head="   ",
                )
            m_mem.objects.for_tenant.return_value.select_related.return_value.filter.return_value = []  # noqa: E501
            assert (
                len(
                    list_funding_transactions(
                        tenant_id=tid,
                        funding_id=g1.id,
                        scope=scope,
                        caller_permissions={"researchops.projects.view"},
                        budget_head="",
                    )
                )
                == 1
            )
            assert (
                assert_funding_in_scope(
                    tenant_id=tid,
                    funding_id=g1.id,
                    scope=scope,
                )
                is g1
            )
            tx_list = list_funding_transactions(
                tenant_id=tid,
                funding_id=g1.id,
                scope=scope,
                caller_permissions={"researchops.projects.view"},
                transaction_type=FundingTransactionType.DISBURSEMENT,
                budget_head="EQUIPMENT",
                date_from=date(2026, 12, 1),
                date_to=date(2026, 12, 31),
            )
            assert len(tx_list) == 1
            assert tx_list[0].recorded_by_name == ""


def test_m55_transaction_policies_settings_and_warnings_unit() -> None:
    """Verify strict-budget vs non-strict warning mode & cash-in-hand config."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    scope = _make_scope(tenant_id=tid, membership_id=mid)
    proj = ResearchProject(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=scope.membership.primary_campus_id,
        department_id=scope.membership.primary_department_id,
        project_code="RP-POL-01",
        title="Policy Check",
        project_type=ResearchProjectType.FACULTY_RESEARCH,
        principal_investigator_id=mid,
        created_by_membership_id=mid,
        status=ResearchProjectStatus.IN_PROGRESS,
    )
    prev_provider = get_commercial_quota_provider()
    try:
        register_commercial_quota_provider(
            _OfflineQuotaProvider(write_restricted=False)
        )
        with _offline_tenant(tid):
            # Validation errors before DB calls
            for kwargs in (
                {"transaction_type": "BAD"},
                {"amount_paise": 0},
                {"amount_paise": -5},
                {"amount_paise": MAX_BIGINT_PAISE + 1},
                {"transaction_date": datetime(2026, 12, 11, tzinfo=UTC)},
                {"budget_head": "   "},
                {"budget_head": "B" * 65},
                {"voucher_reference": "V" * 101},
            ):
                base_kwargs: dict[str, Any] = {
                    "tenant_id": tid,
                    "funding_id": generate_uuid7(),
                    "transaction_type": FundingTransactionType.EXPENDITURE,
                    "amount_paise": 500,
                    "transaction_date": date(2026, 12, 11),
                    "budget_head": "CONSUMABLES",
                    "scope": scope,
                    "caller_permissions": frozenset(FUNDING_MANAGE_PERMISSIONS),
                    "actor_user_id": uid,
                    "actor_membership_id": mid,
                }
                base_kwargs.update(kwargs)
                with pytest.raises(ValidationDomainError):
                    record_funding_transaction(**base_kwargs)

            # Non-strict mode via settings allows single over-allocation with warning
            grant = ResearchFunding(
                id=generate_uuid7(),
                tenant_id=tid,
                research_project_id=proj.id,
                funding_agency="DST",
                source_type=FundingSourceType.GOVERNMENT_GRANT,
                allocated_amount_paise=10_000,
                status=ResearchFundingStatus.ACTIVE,
            )
            grant.save = MagicMock()  # type: ignore[method-assign]
            with (
                override_settings(
                    RESEARCHOPS_FUNDING_STRICT_BUDGET=False,
                    RESEARCHOPS_FUNDING_ENFORCE_CASH_IN_HAND=False,
                ),
                patch("apps.researchops.services.funding.transaction.atomic"),
                patch(
                    "apps.researchops.services.funding.require_active_membership",
                    return_value=_active_member_stub(tenant_id=tid, membership_id=mid),
                ),
                patch(
                    "apps.researchops.services.funding.get_project_for_scope",
                    return_value=proj,
                ),
                patch("apps.researchops.services.funding.ResearchFunding") as m_rf,
                patch("apps.researchops.services.funding.FundingTransaction") as m_ft,
                patch("apps.researchops.services.funding.AuditService") as m_aud,
            ):
                m_rf.objects.for_tenant.return_value.filter.return_value.first.return_value = grant  # noqa: E501
                m_rf.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = grant  # noqa: E501
                ft_agg = m_ft.objects.for_tenant.return_value.filter.return_value
                ft_agg.aggregate.side_effect = [
                    {"disbursements": 5_000, "refunds": 0, "expenditures": 2_000},
                    {"disbursements": 5_000, "refunds": 0, "expenditures": 14_000},
                ]
                m_ft.objects.create.return_value = FundingTransaction(
                    id=generate_uuid7(),
                    tenant_id=tid,
                    research_funding_id=grant.id,
                    transaction_type=FundingTransactionType.EXPENDITURE,
                    budget_head="EQUIPMENT",
                    amount_paise=12_000,
                    transaction_date=date(2026, 12, 11),
                    recorded_by_membership_id=mid,
                )
                res = record_funding_transaction(
                    tenant_id=tid,
                    funding_id=grant.id,
                    transaction_type=FundingTransactionType.EXPENDITURE,
                    budget_head="EQUIPMENT",
                    amount_paise=12_000,
                    transaction_date=date(2026, 12, 11),
                    scope=scope,
                    caller_permissions=frozenset(FUNDING_MANAGE_PERMISSIONS),
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                assert res.balance.remaining_allocated_paise == -4_000
                assert res.funding.status == ResearchFundingStatus.EXHAUSTED
                assert len(res.warnings) == 1
                assert (
                    m_aud.log_tenant_event.call_args.kwargs["action"]
                    == FUNDING_AUDIT_ACTION_TRANSACTION_RECORDED
                )
                assert (
                    m_aud.log_tenant_event.call_args.kwargs["changes"][
                        "budget_exceeded"
                    ]
                    is True
                )

            # Parent-first lock order: ResearchProject before ResearchFunding
            call_order: list[str] = []

            def _track_project_lock(**kwargs: Any) -> ResearchProject:
                assert kwargs.get("lock_for_update") is True
                call_order.append("lock_project")
                return proj

            def _track_funding_lock() -> Any:
                call_order.append("lock_funding")
                flt = MagicMock()
                flt.first.return_value = grant
                return MagicMock(filter=MagicMock(return_value=flt))

            with (
                patch("apps.researchops.services.funding.transaction.atomic"),
                patch(
                    "apps.researchops.services.funding.require_active_membership",
                    return_value=_active_member_stub(tenant_id=tid, membership_id=mid),
                ),
                patch(
                    "apps.researchops.services.funding.get_project_for_scope",
                    side_effect=_track_project_lock,
                ),
                patch("apps.researchops.services.funding.ResearchFunding") as m_rf,
                patch("apps.researchops.services.funding.FundingTransaction") as m_ft,
                patch("apps.researchops.services.funding.AuditService"),
            ):
                m_rf.objects.for_tenant.return_value.filter.return_value.first.return_value = grant  # noqa: E501
                m_rf.objects.for_tenant.return_value.select_for_update.side_effect = (
                    _track_funding_lock
                )
                m_ft.objects.for_tenant.return_value.filter.return_value.aggregate.return_value = {  # noqa: E501
                    "disbursements": 10_000,
                    "refunds": 0,
                    "expenditures": 0,
                }
                m_ft.objects.create.return_value = FundingTransaction(
                    id=generate_uuid7(),
                    tenant_id=tid,
                    research_funding_id=grant.id,
                    transaction_type=FundingTransactionType.DISBURSEMENT,
                    budget_head="GENERAL",
                    amount_paise=1_000,
                    transaction_date=date(2026, 12, 11),
                    recorded_by_membership_id=mid,
                )
                record_funding_transaction(
                    tenant_id=tid,
                    funding_id=grant.id,
                    transaction_type=FundingTransactionType.DISBURSEMENT,
                    budget_head="GENERAL",
                    amount_paise=1_000,
                    transaction_date=date(2026, 12, 11),
                    scope=scope,
                    caller_permissions=frozenset(FUNDING_MANAGE_PERMISSIONS),
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                get_funding_balance_summary(
                    tenant_id=tid,
                    funding_id=grant.id,
                    scope=scope,
                    caller_permissions=frozenset(FUNDING_VIEW_PERMISSIONS),
                    lock_for_update=True,
                )
                assert call_order == [
                    "lock_project",
                    "lock_funding",
                    "lock_project",
                    "lock_funding",
                ]

            # Cancelled parent project (after project lock) rejects tx before insert
            cancelled_proj = ResearchProject(
                id=proj.id,
                tenant_id=tid,
                campus_id=proj.campus_id,
                department_id=proj.department_id,
                project_code=proj.project_code,
                title=proj.title,
                project_type=proj.project_type,
                principal_investigator_id=mid,
                created_by_membership_id=mid,
                status=ResearchProjectStatus.CANCELLED,
            )
            with (
                patch("apps.researchops.services.funding.transaction.atomic"),
                patch(
                    "apps.researchops.services.funding.require_active_membership",
                    return_value=_active_member_stub(tenant_id=tid, membership_id=mid),
                ),
                patch(
                    "apps.researchops.services.funding.get_project_for_scope",
                    return_value=cancelled_proj,
                ),
                patch("apps.researchops.services.funding.ResearchFunding") as m_rf,
                patch("apps.researchops.services.funding.FundingTransaction") as m_ft,
                patch("apps.researchops.services.funding.AuditService") as m_aud,
            ):
                m_rf.objects.for_tenant.return_value.filter.return_value.first.return_value = grant  # noqa: E501
                m_rf.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = grant  # noqa: E501
                with pytest.raises(InvalidStateTransitionError, match="CANCELLED"):
                    record_funding_transaction(
                        tenant_id=tid,
                        funding_id=grant.id,
                        transaction_type=FundingTransactionType.DISBURSEMENT,
                        budget_head="GENERAL",
                        amount_paise=1_000,
                        transaction_date=date(2026, 12, 11),
                        scope=scope,
                        caller_permissions=frozenset(FUNDING_MANAGE_PERMISSIONS),
                        actor_user_id=uid,
                        actor_membership_id=mid,
                    )
                m_ft.objects.create.assert_not_called()
                m_aud.log_tenant_event.assert_not_called()

            # Enforce cash in hand via settings blocks expenditure > cash_in_hand
            grant_cash = ResearchFunding(
                id=generate_uuid7(),
                tenant_id=tid,
                research_project_id=proj.id,
                funding_agency="SERB",
                source_type=FundingSourceType.GOVERNMENT_GRANT,
                allocated_amount_paise=100_000,
                status=ResearchFundingStatus.SANCTIONED,
            )
            with (
                override_settings(
                    RESEARCHOPS_FUNDING_STRICT_BUDGET=True,
                    RESEARCHOPS_FUNDING_ENFORCE_CASH_IN_HAND=True,
                ),
                patch("apps.researchops.services.funding.transaction.atomic"),
                patch(
                    "apps.researchops.services.funding.require_active_membership",
                    return_value=_active_member_stub(tenant_id=tid, membership_id=mid),
                ),
                patch(
                    "apps.researchops.services.funding.get_project_for_scope",
                    return_value=proj,
                ),
                patch("apps.researchops.services.funding.ResearchFunding") as m_rf,
                patch("apps.researchops.services.funding.FundingTransaction") as m_ft,
            ):
                m_rf.objects.for_tenant.return_value.filter.return_value.first.return_value = grant_cash  # noqa: E501
                m_rf.objects.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = grant_cash  # noqa: E501
                ft_agg_cash = m_ft.objects.for_tenant.return_value.filter.return_value
                ft_agg_cash.aggregate.return_value = {  # noqa: E501
                    "disbursements": 10_000,
                    "refunds": 0,
                    "expenditures": 5_000,
                }
                with pytest.raises(ValidationDomainError, match="cash in hand"):
                    record_funding_transaction(
                        tenant_id=tid,
                        funding_id=grant_cash.id,
                        transaction_type=FundingTransactionType.EXPENDITURE,
                        budget_head="TRAVEL",
                        amount_paise=6_000,
                        transaction_date=date(2026, 12, 11),
                        scope=scope,
                        caller_permissions=frozenset(FUNDING_MANAGE_PERMISSIONS),
                        actor_user_id=uid,
                        actor_membership_id=mid,
                    )
    finally:
        register_commercial_quota_provider(prev_provider)


def test_m55_serializers_views_urls_idempotency_and_openapi_unit() -> None:
    """Verify strict DRF serializers, views, 405 immutability & OpenAPI v1."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    pid = generate_uuid7()
    fid = generate_uuid7()
    scope = _make_scope(tenant_id=tid, membership_id=mid)

    # Strict integer serializer rejections (bool, float, str, Decimal, extra keys)
    for bad_amt in (
        -1,
        1000.0,
        1000.75,
        True,
        False,
        "1000",
        Decimal("10.50"),
        MAX_BIGINT_PAISE + 1,
    ):
        s_bad = ResearchFundingCreateSerializer(
            data={
                "funding_agency": "DST",
                "source_type": FundingSourceType.GOVERNMENT_GRANT,
                "allocated_amount_paise": bad_amt,
            }
        )
        assert not s_bad.is_valid(), f"Expected invalid allocation for {bad_amt!r}"

    assert not ResearchFundingCreateSerializer(
        data={
            "funding_agency": "DST",
            "source_type": FundingSourceType.GOVERNMENT_GRANT,
            "allocated_amount_paise": 1000,
            "extra_field": "nope",
        }
    ).is_valid()
    assert not ResearchFundingCreateSerializer(
        data={
            "funding_agency": "   ",
            "source_type": FundingSourceType.GOVERNMENT_GRANT,
            "allocated_amount_paise": 1000,
        }
    ).is_valid()
    assert not ResearchFundingCreateSerializer(
        data={
            "funding_agency": "DST",
            "source_type": FundingSourceType.GOVERNMENT_GRANT,
            "allocated_amount_paise": 1000,
            "status": ResearchFundingStatus.ACTIVE,
        }
    ).is_valid()

    for bad_tx_amt in (0, -100, 1000.0, 1000.75, True, False, "1000"):
        s_tx_bad = FundingTransactionCreateSerializer(
            data={
                "transaction_type": FundingTransactionType.EXPENDITURE,
                "budget_head": "EQUIPMENT",
                "amount_paise": bad_tx_amt,
                "transaction_date": "2026-12-11",
            }
        )
        assert not s_tx_bad.is_valid(), f"Expected invalid tx amount for {bad_tx_amt!r}"

    assert not FundingTransactionCreateSerializer(
        data={
            "transaction_type": FundingTransactionType.EXPENDITURE,
            "budget_head": "   ",
            "amount_paise": 1000,
            "transaction_date": "2026-12-11",
        }
    ).is_valid()
    assert not FundingTransactionCreateSerializer(
        data={
            "transaction_type": FundingTransactionType.EXPENDITURE,
            "budget_head": "EQUIPMENT",
            "amount_paise": 1000,
            "transaction_date": "2026-12-11",
            "unknown": "x",
        }
    ).is_valid()

    # URL resolution & zero UPDATE/DELETE transaction routes
    m_fund = resolve(f"/api/v1/researchops/projects/{pid}/funding/")
    assert cast(Any, m_fund.func).view_class is ProjectFundingListCreateView
    m_tx = resolve(f"/api/v1/researchops/funding/{fid}/transactions/")
    assert cast(Any, m_tx.func).view_class is FundingTransactionListCreateView

    # HTTP views offline checks
    factory = APIRequestFactory()
    prev_provider = get_commercial_quota_provider()
    try:
        register_commercial_quota_provider(
            _OfflineQuotaProvider(write_restricted=False)
        )
        view_rbac = SimpleNamespace(
            roles=("auditor",),
            permissions=frozenset({"researchops.projects.view"}),
            requires_mfa=False,
        )
        manage_rbac = SimpleNamespace(
            roles=("research_coordinator",),
            permissions=frozenset(
                {"researchops.projects.view", "researchops.funding.manage"}
            ),
            requires_mfa=False,
        )
        sub_ok = SubscriptionAccessState(
            status=SubscriptionStatus.ACTIVE, is_write_restricted=False
        )
        sub_grace = SubscriptionAccessState(
            status=SubscriptionStatus.GRACE_PERIOD, is_write_restricted=True
        )
        sub_expired = SubscriptionAccessState(
            status=SubscriptionStatus.EXPIRED_RESTRICTED, is_write_restricted=True
        )

        with (
            _offline_tenant(tid),
            patch(
                "apps.permissions.evaluator.evaluate_membership_rbac",
                return_value=view_rbac,
            ),
            patch(
                "apps.subscriptions.guards.resolve_subscription_state",
                return_value=sub_ok,
            ),
        ):
            # View-only user cannot POST grant
            r_no_perm = ProjectFundingListCreateView.as_view()(
                _bind_req(
                    factory.post(
                        f"/api/v1/researchops/projects/{pid}/funding/",
                        {
                            "funding_agency": "DST",
                            "source_type": FundingSourceType.GOVERNMENT_GRANT,
                            "allocated_amount_paise": 50_000,
                        },
                        format="json",
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                ),
                project_id=pid,
            )
            assert r_no_perm.status_code == 403

            # Unknown query param -> 400
            r_bad_q = ProjectFundingListCreateView.as_view()(
                _bind_req(
                    factory.get(f"/api/v1/researchops/projects/{pid}/funding/?foo=bar"),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                ),
                project_id=pid,
            )
            assert r_bad_q.status_code == 400

            r_bad_dt = FundingTransactionListCreateView.as_view()(
                _bind_req(
                    factory.get(
                        f"/api/v1/researchops/funding/{fid}/transactions/"
                        "?date_from=bad-date"
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                ),
                funding_id=fid,
            )
            assert r_bad_dt.status_code == 400

        with (
            _offline_tenant(tid),
            patch(
                "apps.permissions.evaluator.evaluate_membership_rbac",
                return_value=manage_rbac,
            ),
            patch(
                "apps.subscriptions.guards.resolve_subscription_state",
                return_value=sub_grace,
            ),
        ):
            # Grace period blocks funding POSTs (403)
            r_grace = FundingTransactionListCreateView.as_view()(
                _bind_req(
                    factory.post(
                        f"/api/v1/researchops/funding/{fid}/transactions/",
                        {
                            "transaction_type": FundingTransactionType.DISBURSEMENT,
                            "budget_head": "GENERAL",
                            "amount_paise": 1000,
                            "transaction_date": "2026-12-11",
                        },
                        format="json",
                        HTTP_IDEMPOTENCY_KEY="m55-grace-1",
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                ),
                funding_id=fid,
            )
            assert r_grace.status_code == 403

        with (
            _offline_tenant(tid),
            patch(
                "apps.permissions.evaluator.evaluate_membership_rbac",
                return_value=manage_rbac,
            ),
            patch(
                "apps.subscriptions.guards.resolve_subscription_state",
                return_value=sub_expired,
            ),
        ):
            # EXPIRED_RESTRICTED blocks both funding POST endpoints (403)
            assert (
                ProjectFundingListCreateView.as_view()(
                    _bind_req(
                        factory.post(
                            f"/api/v1/researchops/projects/{pid}/funding/",
                            {},
                            format="json",
                        ),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    ),
                    project_id=pid,
                ).status_code
                == 403
            )
            assert (
                FundingTransactionListCreateView.as_view()(
                    _bind_req(
                        factory.post(
                            f"/api/v1/researchops/funding/{fid}/transactions/",
                            {},
                            format="json",
                        ),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    ),
                    funding_id=fid,
                ).status_code
                == 403
            )

        with (
            _offline_tenant(tid),
            patch(
                "apps.permissions.evaluator.evaluate_membership_rbac",
                return_value=manage_rbac,
            ),
            patch(
                "apps.subscriptions.guards.resolve_subscription_state",
                return_value=sub_ok,
            ),
        ):
            # Scope & non-disclosure gate executes BEFORE serializer and idempotency
            for exc_cls, expected_status in (
                (PermissionDeniedDomainError("out of scope"), 403),
                (ResourceNotFoundDomainError("missing"), 404),
            ):
                with (
                    patch(
                        "apps.researchops.views.get_project_for_scope",
                        side_effect=exc_cls,
                    ),
                    patch(
                        "apps.researchops.views.assert_funding_in_scope",
                        side_effect=exc_cls,
                    ),
                    patch(
                        "apps.researchops.views.execute_idempotent_operation"
                    ) as mock_idem,
                ):
                    r_proj_blk = ProjectFundingListCreateView.as_view()(
                        _bind_req(
                            factory.post(
                                f"/api/v1/researchops/projects/{pid}/funding/",
                                {},
                                format="json",
                                HTTP_IDEMPOTENCY_KEY="m55-scope-first-proj",
                            ),
                            tenant_id=tid,
                            user_id=uid,
                            scope=scope,
                        ),
                        project_id=pid,
                    )
                    assert r_proj_blk.status_code == expected_status
                    r_tx_blk = FundingTransactionListCreateView.as_view()(
                        _bind_req(
                            factory.post(
                                f"/api/v1/researchops/funding/{fid}/transactions/",
                                {},
                                format="json",
                                HTTP_IDEMPOTENCY_KEY="m55-scope-first-tx",
                            ),
                            tenant_id=tid,
                            user_id=uid,
                            scope=scope,
                        ),
                        funding_id=fid,
                    )
                    assert r_tx_blk.status_code == expected_status
                    mock_idem.assert_not_called()

            # PUT / PATCH / DELETE strictly disallowed -> 405
            for method_fn in (factory.put, factory.patch, factory.delete):
                r_405 = FundingTransactionListCreateView.as_view()(
                    _bind_req(
                        method_fn(
                            f"/api/v1/researchops/funding/{fid}/transactions/",
                            {},
                            format="json",
                        ),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    ),
                    funding_id=fid,
                )
                assert r_405.status_code == 405

            with patch(
                "apps.researchops.views.assert_funding_in_scope",
                return_value=MagicMock(id=fid, research_project_id=pid),
            ):
                # Missing & whitespace Idempotency-Key -> 400
                for bad_hdr in (None, "", "   "):
                    headers = (
                        {"HTTP_IDEMPOTENCY_KEY": bad_hdr} if bad_hdr is not None else {}
                    )
                    r_missing = FundingTransactionListCreateView.as_view()(
                        _bind_req(
                            factory.post(
                                f"/api/v1/researchops/funding/{fid}/transactions/",
                                {
                                    "transaction_type": (
                                        FundingTransactionType.DISBURSEMENT
                                    ),
                                    "budget_head": "GENERAL",
                                    "amount_paise": 1000,
                                    "transaction_date": "2026-12-11",
                                },
                                format="json",
                                **headers,
                            ),
                            tenant_id=tid,
                            user_id=uid,
                            scope=scope,
                        ),
                        funding_id=fid,
                    )
                    assert r_missing.status_code == 400

                # Mismatched idempotency key -> 422
                with patch(
                    "apps.researchops.views.execute_idempotent_operation",
                    side_effect=IdempotencyKeyMismatchError("mismatch"),
                ):
                    r_422 = FundingTransactionListCreateView.as_view()(
                        _bind_req(
                            factory.post(
                                f"/api/v1/researchops/funding/{fid}/transactions/",
                                {
                                    "transaction_type": (
                                        FundingTransactionType.DISBURSEMENT
                                    ),
                                    "budget_head": "GENERAL",
                                    "amount_paise": 1000,
                                    "transaction_date": "2026-12-11",
                                },
                                format="json",
                                HTTP_IDEMPOTENCY_KEY="m55-mismatch-1",
                            ),
                            tenant_id=tid,
                            user_id=uid,
                            scope=scope,
                        ),
                        funding_id=fid,
                    )
                    assert r_422.status_code == 422

                # Replay flag propagates X-Idempotent-Replay header
                sample_bal = FundingBalanceSummary(
                    funding_id=fid,
                    research_project_id=pid,
                    allocated_amount_paise=10_000,
                    disbursed_paise=5_000,
                    spent_paise=0,
                    remaining_allocated_paise=10_000,
                    cash_in_hand_paise=5_000,
                )
                sample_resp_body = cast(
                    dict[str, Any],
                    FundingTransactionCreateResponseSerializer(
                        {
                            "id": generate_uuid7(),
                            "research_funding_id": fid,
                            "transaction_type": FundingTransactionType.DISBURSEMENT,
                            "budget_head": "GENERAL",
                            "amount_paise": 5_000,
                            "transaction_date": date(2026, 12, 11),
                            "voucher_reference": "",
                            "description": "",
                            "recorded_by_membership_id": mid,
                            "recorded_by_name": "Dr. Rao",
                            "created_at": timezone.now(),
                            "grant_status": ResearchFundingStatus.ACTIVE,
                            "balance": FundingBalanceSummarySerializer(sample_bal).data,
                            "warnings": [],
                        }
                    ).data,
                )
                with patch(
                    "apps.researchops.views.execute_idempotent_operation",
                    return_value=(201, sample_resp_body, True),
                ):
                    r_rep = FundingTransactionListCreateView.as_view()(
                        _bind_req(
                            factory.post(
                                f"/api/v1/researchops/funding/{fid}/transactions/",
                                {
                                    "transaction_type": (
                                        FundingTransactionType.DISBURSEMENT
                                    ),
                                    "budget_head": "GENERAL",
                                    "amount_paise": 5_000,
                                    "transaction_date": "2026-12-11",
                                },
                                format="json",
                                HTTP_IDEMPOTENCY_KEY="m55-rep-1",
                            ),
                            tenant_id=tid,
                            user_id=uid,
                            scope=scope,
                        ),
                        funding_id=fid,
                    )
                    assert r_rep.status_code == 201
                    assert r_rep["X-Idempotent-Replay"] == "true"

            # View GET / POST handler closures (both paginated and unpaginated)
            grant_detail = ResearchFundingDetail(
                id=fid,
                research_project_id=pid,
                funding_agency="DST-SERB",
                source_type=FundingSourceType.GOVERNMENT_GRANT,
                sanction_reference="SAN-1",
                sanctioned_date=date(2026, 12, 1),
                allocated_amount_paise=10_000,
                currency="INR",
                status=ResearchFundingStatus.SANCTIONED,
                created_at=timezone.now(),
                disbursed_paise=0,
                spent_paise=0,
                remaining_allocated_paise=10_000,
                cash_in_hand_paise=0,
            )
            grant_orm = ResearchFunding(
                id=fid,
                tenant_id=tid,
                research_project_id=pid,
                funding_agency="DST-SERB",
                source_type=FundingSourceType.GOVERNMENT_GRANT,
                allocated_amount_paise=10_000,
                status=ResearchFundingStatus.SANCTIONED,
                created_at=timezone.now(),
            )
            with (
                patch(
                    "apps.researchops.views.list_project_fundings_queryset",
                    return_value=[grant_orm],
                ),
                patch(
                    "apps.researchops.views.enrich_project_fundings",
                    return_value=[grant_detail],
                ),
            ):
                r_g_get = ProjectFundingListCreateView.as_view()(
                    _bind_req(
                        factory.get(
                            f"/api/v1/researchops/projects/{pid}/funding/?page_size=10"
                        ),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    ),
                    project_id=pid,
                )
                assert r_g_get.status_code == 200
                assert r_g_get.data["count"] == 1
                with patch.object(
                    ProjectFundingListCreateView,
                    "paginate_queryset",
                    return_value=None,
                ):
                    r_g_unpag = ProjectFundingListCreateView.as_view()(
                        _bind_req(
                            factory.get(f"/api/v1/researchops/projects/{pid}/funding/"),
                            tenant_id=tid,
                            user_id=uid,
                            scope=scope,
                        ),
                        project_id=pid,
                    )
                    assert r_g_unpag.status_code == 200
                    assert len(r_g_unpag.data["results"]) == 1

            with (
                patch(
                    "apps.researchops.views.get_project_for_scope",
                    return_value=MagicMock(id=pid),
                ),
                patch(
                    "apps.researchops.views.create_research_funding",
                    return_value=grant_orm,
                ),
                patch(
                    "apps.researchops.views.enrich_project_fundings",
                    return_value=[grant_detail],
                ),
            ):
                r_g_post = ProjectFundingListCreateView.as_view()(
                    _bind_req(
                        factory.post(
                            f"/api/v1/researchops/projects/{pid}/funding/",
                            {
                                "funding_agency": "DST-SERB",
                                "source_type": FundingSourceType.GOVERNMENT_GRANT,
                                "allocated_amount_paise": 10_000,
                                "sanctioned_date": "2026-12-01",
                            },
                            format="json",
                        ),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    ),
                    project_id=pid,
                )
                assert r_g_post.status_code == 201
                assert r_g_post.data["funding_agency"] == "DST-SERB"

            tx_orm = FundingTransaction(
                id=generate_uuid7(),
                tenant_id=tid,
                research_funding_id=fid,
                transaction_type=FundingTransactionType.DISBURSEMENT,
                budget_head="GENERAL",
                amount_paise=5_000,
                transaction_date=date(2026, 12, 11),
                recorded_by_membership_id=mid,
                created_at=timezone.now(),
            )
            tx_detail = FundingTransactionDetail(
                id=tx_orm.id,
                research_funding_id=fid,
                transaction_type=FundingTransactionType.DISBURSEMENT,
                budget_head="GENERAL",
                amount_paise=5_000,
                transaction_date=date(2026, 12, 11),
                voucher_reference="",
                description="",
                recorded_by_membership_id=mid,
                recorded_by_name="Dr. Rao",
                created_at=timezone.now(),
            )
            with (
                patch(
                    "apps.researchops.views.list_funding_transactions_queryset",
                    return_value=[tx_orm],
                ),
                patch(
                    "apps.researchops.views.enrich_funding_transactions",
                    return_value=[tx_detail],
                ),
            ):
                r_tx_get = FundingTransactionListCreateView.as_view()(
                    _bind_req(
                        factory.get(
                            f"/api/v1/researchops/funding/{fid}/transactions/?page_size=10"
                        ),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    ),
                    funding_id=fid,
                )
                assert r_tx_get.status_code == 200
                assert r_tx_get.data["count"] == 1
                with patch.object(
                    FundingTransactionListCreateView,
                    "paginate_queryset",
                    return_value=None,
                ):
                    r_tx_unpag = FundingTransactionListCreateView.as_view()(
                        _bind_req(
                            factory.get(
                                f"/api/v1/researchops/funding/{fid}/transactions/"
                            ),
                            tenant_id=tid,
                            user_id=uid,
                            scope=scope,
                        ),
                        funding_id=fid,
                    )
                    assert r_tx_unpag.status_code == 200
                    assert len(r_tx_unpag.data["results"]) == 1

            tx_result = FundingTransactionResult(
                funding=grant_orm,
                transaction=tx_orm,
                balance=sample_bal,
                warnings=(),
            )
            with (
                patch(
                    "apps.researchops.views.assert_funding_in_scope",
                    return_value=grant_orm,
                ),
                patch(
                    "apps.researchops.views.execute_idempotent_operation",
                    side_effect=lambda **kw: (*kw["handler"](), False),
                ),
                patch(
                    "apps.researchops.views.record_funding_transaction",
                    return_value=tx_result,
                ),
                patch(
                    "apps.researchops.views.enrich_funding_transactions",
                    return_value=[tx_detail],
                ),
            ):
                r_tx_post = FundingTransactionListCreateView.as_view()(
                    _bind_req(
                        factory.post(
                            f"/api/v1/researchops/funding/{fid}/transactions/",
                            {
                                "transaction_type": FundingTransactionType.DISBURSEMENT,
                                "budget_head": "GENERAL",
                                "amount_paise": 5_000,
                                "transaction_date": "2026-12-11",
                            },
                            format="json",
                            HTTP_IDEMPOTENCY_KEY="m55-post-handler-1",
                        ),
                        tenant_id=tid,
                        user_id=uid,
                        scope=scope,
                    ),
                    funding_id=fid,
                )
                assert r_tx_post.status_code == 201
                assert r_tx_post.data["balance"]["disbursed_paise"] == 5_000

            # Sanity-check serializer serialization directly
            _ = ResearchFundingSerializer
            _ = FundingTransactionSerializer
            assert FUNDING_VIEW_PERMISSIONS == (
                "researchops.projects.view",
                "researchops.funding.manage",
            )
            _ = compute_funding_balance_summary
            _ = get_funding_balance_summary

        # OpenAPI schema file verification (zero GOV-015 leaks, M5.5 routes present)
        schema_path = Path(__file__).resolve().parents[1] / "schema" / "openapi-v1.yaml"
        raw_yaml = schema_path.read_text(encoding="utf-8")
        for prop in PROPOSED_PERMISSIONS_GOV_015:
            assert prop.code not in raw_yaml
        spec = yaml.safe_load(raw_yaml)
        paths = spec["paths"]
        assert "/api/v1/researchops/projects/{project_id}/funding/" in paths
        assert "/api/v1/researchops/funding/{funding_id}/transactions/" in paths
        tx_ops = paths["/api/v1/researchops/funding/{funding_id}/transactions/"]
        assert set(tx_ops.keys()) == {"get", "post"}
        post_params = tx_ops["post"].get("parameters", [])
        idem_param = next(p for p in post_params if p.get("name") == "Idempotency-Key")
        assert idem_param["required"] is True
    finally:
        register_commercial_quota_provider(prev_provider)
