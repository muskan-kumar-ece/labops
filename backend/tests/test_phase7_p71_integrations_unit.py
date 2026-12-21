"""Offline unit, boundary, fail-closed ScopeResolver & contract tests for P7.1."""

from __future__ import annotations

import ast
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
import yaml
from django.apps import apps as django_apps
from django.conf import settings
from django.db import IntegrityError
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.accounts.models import UserStatus
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ValidationDomainError,
)
from apps.core.middleware import bind_verified_request_context
from apps.core.models import generate_uuid7
from apps.core.tenancy import _CURRENT_TENANT_ID, TenantContextMissingError
from apps.industryops.enums import (
    CollaborationOutcomeType,
    SponsoredProjectStatus,
)
from apps.industryops.selectors import (
    ResearchProjectSponsorshipIndicator,
    get_research_project_sponsorship_indicator,
)
from apps.integrations.consumers import (
    INTEGRATION_DISPATCH_CONSUMER_NAME,
    get_registered_integration_consumers,
    handle_integration_outbox_event,
    register_default_consumers,
)
from apps.integrations.selectors import get_research_project_integration_summary
from apps.integrations.services import (
    get_research_project_integration_overview,
    list_integration_contract_catalog,
    publish_integration_event,
)
from apps.integrations.views import (
    IntegrationContractCatalogView,
    ResearchProjectIntegrationSummaryView,
)
from apps.labops.enums import BookingStatus, StockTransactionType
from apps.labops.models import StockTransaction
from apps.labops.selectors import build_stock_transaction_context
from apps.labops.serializers import StockTransactionSerializer
from apps.organizations.models import MembershipStatus, ScopeLevel
from apps.outbox.models import (
    OutboxEvent,
    OutboxProcessedConsumer,
    OutboxProcessingStatus,
)
from apps.outbox.registry import OutboxConsumerRegistry, outbox_registry
from apps.outbox.services import _execute_event_inside_context
from apps.permissions.evaluator import EvaluatedRBAC, ScopeResolver
from apps.researchops.selectors import ResearchProjectSummary
from config.db_routers import platform_admin_db_context


@contextmanager
def _fake_tenant_ctx(tenant_id: uuid.UUID) -> Iterator[uuid.UUID]:
    token = _CURRENT_TENANT_ID.set(tenant_id)
    try:
        yield tenant_id
    finally:
        _CURRENT_TENANT_ID.reset(token)


def _fake_scope(
    *,
    scope_level: str = ScopeLevel.TENANT,
    membership_id: uuid.UUID | None = None,
    campus_ids: tuple[uuid.UUID, ...] = (),
    department_ids: tuple[uuid.UUID, ...] = (),
    primary_campus_id: uuid.UUID | None = None,
    primary_department_id: uuid.UUID | None = None,
) -> ScopeResolver:
    mid = membership_id or generate_uuid7()
    member = SimpleNamespace(
        id=mid,
        scope_level=scope_level,
        status=MembershipStatus.ACTIVE,
        scoped_campus_ids=[str(cid) for cid in campus_ids],
        scoped_department_ids=[str(did) for did in department_ids],
        primary_campus_id=primary_campus_id,
        primary_department_id=primary_department_id,
    )
    return ScopeResolver(cast(Any, member))


def _bind_authenticated_request(
    request: Any,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    scope: ScopeResolver,
    permissions: frozenset[str],
    roles: tuple[str, ...] = ("research_coordinator",),
) -> Any:
    user = SimpleNamespace(
        id=user_id,
        is_authenticated=True,
        status=UserStatus.ACTIVE,
        is_platform_admin=False,
        mfa_enabled=False,
    )
    bind_verified_request_context(
        request,
        tenant_id=tenant_id,
        user=user,
        membership=scope.membership,
        mfa_verified=True,
    )
    force_authenticate(request, user=user)
    request.labops_scope = scope
    request.labops_rbac = EvaluatedRBAC(
        roles=roles,
        permissions=permissions,
        requires_mfa=False,
    )
    return request


@pytest.mark.unit
def test_p71_module_model_boundaries_ast_zero_cross_module_orm_imports() -> None:
    """FND-P7-02 & Layer 3: forbid direct cross-module domain ORM imports via AST."""
    apps_dir = Path(settings.BASE_DIR) / "apps"
    forbidden_by_app: dict[str, set[str]] = {
        "labops": {"apps.researchops.models", "apps.industryops.models"},
        "industryops": {"apps.researchops.models", "apps.labops.models"},
        "researchops": {
            "apps.labops.models",
            "apps.industryops.models",
            "apps.integrations",
        },
        "integrations": {
            "apps.researchops.models",
            "apps.labops.models",
            "apps.industryops.models",
        },
    }

    violations: list[str] = []
    for app_name, forbidden_targets in forbidden_by_app.items():
        for py_file in sorted((apps_dir / app_name).rglob("*.py")):
            tree = ast.parse(
                py_file.read_text(encoding="utf-8"),
                filename=str(py_file),
            )
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    if node.module in forbidden_targets:
                        violations.append(f"{py_file}: from {node.module} import ...")
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name in forbidden_targets:
                            violations.append(f"{py_file}: import {alias.name}")

    assert violations == [], f"Forbidden cross-module model imports found: {violations}"


@pytest.mark.unit
def test_p71_labops_stock_selector_uses_researchops_summary_contract() -> None:
    """FND-P7-02: build_stock_transaction_context uses public selector, not ORM."""
    tid = generate_uuid7()
    pid = generate_uuid7()
    cid = generate_uuid7()
    lid = generate_uuid7()
    mid = generate_uuid7()

    with _fake_tenant_ctx(tid):
        empty_ctx = build_stock_transaction_context(tenant_id=tid, transactions=[])
    assert empty_ctx == {
        "consumables": {},
        "locations": {},
        "memberships": {},
        "projects": {},
        "purchases": {},
    }

    tx = StockTransaction(
        id=generate_uuid7(),
        tenant_id=tid,
        consumable_id=cid,
        location_id=lid,
        transaction_type=StockTransactionType.ISSUE,
        delta_quantity=Decimal("-2.500"),
        balance_after=Decimal("7.500"),
        research_project_id=pid,
        purchase_record_id=None,
        performed_by_membership_id=mid,
        reference_note="Assay run #1",
    )
    summary = ResearchProjectSummary(
        id=pid,
        tenant_id=tid,
        campus_id=generate_uuid7(),
        department_id=generate_uuid7(),
        project_code="RP-2026-P71",
        title="Cross-Module Sensor Calibration",
        project_type="FACULTY_RESEARCH",
        status="IN_PROGRESS",
    )
    consumable = SimpleNamespace(
        id=cid,
        sku="SKU-71",
        name="Silver Nitrate",
        unit_of_measure="GRAM",
    )
    location = SimpleNamespace(id=lid, code="STORE-A", name="Central Chem Store")
    member = SimpleNamespace(id=mid, user=SimpleNamespace(full_name="Dr. Lab Tech"))

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.selectors.Consumable.objects") as m_cons,
        patch("apps.labops.selectors.InventoryLocation.objects") as m_loc,
        patch("apps.labops.selectors.Membership.objects") as m_mem,
        patch(
            "apps.labops.selectors.get_research_project_summaries_by_ids",
            return_value={pid: summary},
        ) as m_proj_sel,
        patch("apps.researchops.models.ResearchProject.objects.for_tenant") as m_rp_orm,
    ):
        m_cons.for_tenant.return_value.filter.return_value = [consumable]
        m_loc.for_tenant.return_value.filter.return_value = [location]
        m_mem.filter.return_value.select_related.return_value = [member]
        ctx = build_stock_transaction_context(tenant_id=tid, transactions=[tx])

    m_proj_sel.assert_called_once_with(tenant_id=tid, project_ids={pid})
    m_rp_orm.assert_not_called()
    assert ctx["projects"] == {pid: summary}

    payload = StockTransactionSerializer(tx, context=ctx).data
    assert payload["research_project_code"] == "RP-2026-P71"
    assert payload["research_project_title"] == "Cross-Module Sensor Calibration"


@pytest.mark.unit
def test_p71_scope_resolver_filter_queryset_fails_closed_on_missing_fields() -> None:
    """FND-P7-10: non-TENANT scopes must return qs.none() if scope fields omitted."""
    c1 = generate_uuid7()
    d1 = generate_uuid7()
    mid = generate_uuid7()

    tenant_scope = _fake_scope(scope_level=ScopeLevel.TENANT, membership_id=mid)
    qs_t = MagicMock()
    assert (
        tenant_scope.filter_queryset(qs_t, campus_field=None, department_field="")
        is qs_t
    )
    qs_t.none.assert_not_called()

    campus_scope = _fake_scope(
        scope_level=ScopeLevel.CAMPUS, membership_id=mid, campus_ids=(c1,)
    )
    for bad_campus_field in (None, "", "   "):
        qs_bad = MagicMock()
        campus_scope.filter_queryset(qs_bad, campus_field=bad_campus_field)
        qs_bad.none.assert_called_once()
        qs_bad.filter.assert_not_called()

    qs_valid_campus = MagicMock()
    campus_scope.filter_queryset(qs_valid_campus, campus_field=" campus_id ")
    qs_valid_campus.filter.assert_called_once_with(campus_id__in=(str(c1),))

    empty_campus_scope = _fake_scope(
        scope_level=ScopeLevel.CAMPUS, membership_id=mid, campus_ids=()
    )
    qs_empty_c = MagicMock()
    empty_campus_scope.filter_queryset(qs_empty_c, campus_field="campus_id")
    qs_empty_c.none.assert_called_once()

    dept_scope = _fake_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        membership_id=mid,
        campus_ids=(c1,),
        department_ids=(d1,),
    )
    for bad_dept_field in (None, "", "  "):
        qs_bad_d = MagicMock()
        dept_scope.filter_queryset(qs_bad_d, department_field=bad_dept_field)
        qs_bad_d.none.assert_called_once()
        qs_bad_d.filter.assert_not_called()

    qs_valid_dept = MagicMock()
    dept_scope.filter_queryset(qs_valid_dept, department_field=" department_id ")
    qs_valid_dept.filter.assert_called_once_with(department_id__in=(str(d1),))

    empty_dept_scope = _fake_scope(
        scope_level=ScopeLevel.DEPARTMENT, membership_id=mid, department_ids=()
    )
    qs_empty_d = MagicMock()
    empty_dept_scope.filter_queryset(qs_empty_d, department_field="department_id")
    qs_empty_d.none.assert_called_once()

    owned_scope = _fake_scope(scope_level=ScopeLevel.OWNED_ONLY, membership_id=mid)
    for bad_owner_fields in ((), ("", "   ")):
        qs_bad_o = MagicMock()
        owned_scope.filter_queryset(qs_bad_o, owner_fields=bad_owner_fields)
        qs_bad_o.none.assert_called_once()
        qs_bad_o.filter.assert_not_called()

    unknown_scope = _fake_scope(scope_level="INVALID_SCOPE", membership_id=mid)
    qs_unknown = MagicMock()
    unknown_scope.filter_queryset(qs_unknown)
    qs_unknown.none.assert_called_once()
    qs_unknown.filter.assert_not_called()


@pytest.mark.unit
def test_p71_outbox_integration_consumers_idempotency_and_failure_isolation() -> None:
    """Layer-3 consumer registration, fail-closed context, & recovery."""
    # Startup wiring idempotency
    app_cfg = django_apps.get_app_config("integrations")
    app_cfg.ready()
    local_reg = OutboxConsumerRegistry()
    assert get_registered_integration_consumers(registry=local_reg) == []
    specs = register_default_consumers(registry=local_reg)
    register_default_consumers(registry=local_reg)

    assert len(specs) == 1
    assert specs[0].consumer_name == INTEGRATION_DISPATCH_CONSUMER_NAME
    handlers = local_reg.get_handlers("integrations.workflow.contract_ping")
    assert [h.consumer_name for h in handlers] == [INTEGRATION_DISPATCH_CONSUMER_NAME]
    assert local_reg.get_handlers("labops.booking.impact_flagged") == []

    registered = get_registered_integration_consumers(registry=local_reg)
    assert len(registered) == 1
    assert registered[0]["consumer_name"] == INTEGRATION_DISPATCH_CONSUMER_NAME

    # Default global registry preserves notifications_v1 & adds integrations_dispatch_v1
    global_int_names = {
        h.consumer_name
        for h in outbox_registry.get_handlers("integrations.contract.ping")
    }
    assert INTEGRATION_DISPATCH_CONSUMER_NAME in global_int_names
    assert "integrations_dispatch_v1" not in {
        h.consumer_name for h in outbox_registry.get_handlers("billing.invoice.issued")
    }

    tid = generate_uuid7()
    ev = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=tid,
        event_type="integrations.research_project.synced",
        aggregate_type="research_project",
        aggregate_id=generate_uuid7(),
        payload={"schema_version": 1, "correlation_id": "req-p71", "data": {}},
        idempotency_key="int:1",
    )
    with pytest.raises(TenantContextMissingError):
        handle_integration_outbox_event(ev)
    with (
        pytest.raises(TenantContextMissingError),
        _fake_tenant_ctx(generate_uuid7()),
    ):
        handle_integration_outbox_event(ev)
    with _fake_tenant_ctx(tid):
        handle_integration_outbox_event(ev)

    global_ev = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=None,
        event_type="integrations.platform.heartbeat",
        aggregate_type="system",
        aggregate_id=generate_uuid7(),
        payload={"schema_version": 1, "correlation_id": "req-plat", "data": {}},
        idempotency_key="int:global:1",
    )
    with pytest.raises(TenantContextMissingError):
        handle_integration_outbox_event(global_ev)
    with platform_admin_db_context():
        handle_integration_outbox_event(global_ev)

    # Multi-consumer partial failure savepoint isolation & retry deduplication
    multi_reg = OutboxConsumerRegistry()
    invoked: list[str] = []
    should_crash = {"flag": True}

    def consumer_a(event: OutboxEvent) -> None:
        invoked.append(f"a:{event.id}")

    def consumer_b(event: OutboxEvent) -> None:
        if should_crash["flag"]:
            raise RuntimeError("Downstream timeout for secret=abc123")
        invoked.append(f"b:{event.id}")

    multi_reg.register(
        consumer_name="consumer_a", pattern="integrations.*", handler=consumer_a
    )
    multi_reg.register(
        consumer_name="consumer_b", pattern="integrations.*", handler=consumer_b
    )

    atomic_cm = MagicMock()
    atomic_cm.__enter__ = MagicMock(return_value=atomic_cm)
    atomic_cm.__exit__ = MagicMock(return_value=False)

    with (
        patch("apps.outbox.services.transaction.atomic", return_value=atomic_cm),
        patch.object(OutboxProcessedConsumer.objects, "using") as m_proc,
        patch.object(OutboxEvent, "save"),
    ):
        # Attempt 1: consumer_a ok, consumer_b crashes -> FAILED, partial progress kept
        m_proc.return_value.create.side_effect = [None, None]
        status_1, ran_1, skip_1 = _execute_event_inside_context(
            ev, registry=multi_reg, db_alias="default", jitter=False
        )
        assert status_1 == OutboxProcessingStatus.FAILED
        assert ran_1 == 1
        assert skip_1 == 0
        assert invoked == [f"a:{ev.id}"]
        assert "[REDACTED]" in ev.last_error
        assert "abc123" not in ev.last_error

        # Attempt 2: consumer_a deduplicated cleanly, consumer_b succeeds -> PROCESSED
        should_crash["flag"] = False
        m_proc.return_value.create.side_effect = [
            IntegrityError("uq_outbox_consumer_event"),
            None,
        ]
        status_2, ran_2, skip_2 = _execute_event_inside_context(
            ev, registry=multi_reg, db_alias="default", jitter=False
        )
        assert status_2 == OutboxProcessingStatus.PROCESSED
        assert ran_2 == 1
        assert skip_2 == 1
        assert invoked == [f"a:{ev.id}", f"b:{ev.id}"]

    # publish_integration_event enforces namespace & active tenant_context()
    with pytest.raises(TenantContextMissingError):
        publish_integration_event(
            tenant_id=tid,
            event_type="integrations.test.ping",
            aggregate_type="research_project",
            aggregate_id=ev.aggregate_id,
            data={"ok": True},
            idempotency_key="pub-1",
        )
    with _fake_tenant_ctx(tid):
        with pytest.raises(ValidationDomainError, match="integrations."):
            publish_integration_event(
                tenant_id=tid,
                event_type="labops.wrong.prefix",
                aggregate_type="research_project",
                aggregate_id=ev.aggregate_id,
                data={"ok": True},
                idempotency_key="pub-2",
            )
        with patch(
            "apps.integrations.services.OutboxService.publish", return_value=ev
        ) as m_pub:
            published = publish_integration_event(
                tenant_id=tid,
                event_type="integrations.test.ping",
                aggregate_type="research_project",
                aggregate_id=ev.aggregate_id,
                data={"ok": True},
                idempotency_key="pub-3",
                schedule_kick=False,
            )
        assert published is ev
        m_pub.assert_called_once()


@pytest.mark.unit
def test_p71_sponsorship_indicator_and_read_composition_rbac_confidentiality() -> None:
    """Verify M6-PO-10-A6 indicator, M6-PO-10-A4, RBAC, views & OpenAPI."""
    tid = generate_uuid7()
    c1 = generate_uuid7()
    d1 = generate_uuid7()
    pid = generate_uuid7()
    sp_id = generate_uuid7()
    comp_id = generate_uuid7()
    mou_id = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()

    # 1. get_research_project_sponsorship_indicator unit checks
    with (
        _fake_tenant_ctx(tid),
        patch("apps.industryops.selectors.SponsoredProject.objects") as m_sp,
        patch("apps.industryops.selectors.Company.objects") as m_comp,
        patch("apps.industryops.selectors.MouAgreement.objects") as m_mou,
    ):
        sp_first = m_sp.for_tenant.return_value.filter.return_value.only.return_value
        sp_first.first.return_value = None
        unsponsored = get_research_project_sponsorship_indicator(
            tenant_id=tid, project_id=pid
        )
        assert unsponsored.is_sponsored is False
        assert unsponsored.sponsored_project_id is None

        sp_first.first.return_value = SimpleNamespace(
            id=sp_id,
            company_id=comp_id,
            mou_id=mou_id,
            title="Photonics Collaboration",
            status=SponsoredProjectStatus.ACTIVE,
            start_date=date(2026, 2, 1),
            end_date=date(2026, 12, 31),
        )
        m_comp_q = m_comp.for_tenant.return_value.filter.return_value
        m_comp_q.values_list.return_value.first.return_value = "VoltEdge Robotics"
        m_mou_q = m_mou.for_tenant.return_value.filter.return_value
        m_mou_q.values_list.return_value.first.return_value = "MOU-2026-099"
        sponsored = get_research_project_sponsorship_indicator(
            tenant_id=tid, project_id=pid
        )
        assert sponsored.is_sponsored is True
        assert sponsored.company_name == "VoltEdge Robotics"
        assert sponsored.mou_reference_number == "MOU-2026-099"
        assert not hasattr(sponsored, "sponsorship_amount_paise")

    # 2. get_research_project_integration_summary permission & tenant guards
    dept_scope = _fake_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        membership_id=mid,
        campus_ids=(c1,),
        department_ids=(d1,),
    )
    with pytest.raises(TenantContextMissingError):
        get_research_project_integration_summary(
            tenant_id=tid,
            project_id=pid,
            scope=dept_scope,
            caller_permissions=frozenset({"researchops.projects.view"}),
        )

    with _fake_tenant_ctx(tid):
        with pytest.raises(
            PermissionDeniedDomainError, match="researchops.projects.view"
        ):
            get_research_project_integration_summary(
                tenant_id=tid,
                project_id=pid,
                scope=dept_scope,
                caller_permissions=frozenset({"labops.bookings.request"}),
            )
        with pytest.raises(PermissionDeniedDomainError):
            get_research_project_integration_summary(
                tenant_id=tid,
                project_id=pid,
                scope=None,
                caller_permissions=frozenset({"researchops.projects.view"}),
            )

    fake_project = SimpleNamespace(
        id=pid,
        tenant_id=tid,
        campus_id=c1,
        department_id=d1,
        project_code="RP-2026-INT-01",
        title="Integrated Photonics Testbed",
        project_type="FACULTY_RESEARCH",
        status="IN_PROGRESS",
    )
    indicator = ResearchProjectSponsorshipIndicator(
        is_sponsored=True,
        sponsored_project_id=sp_id,
        title="Photonics Grant",
        status=SponsoredProjectStatus.ACTIVE,
        company_id=comp_id,
        company_name="VoltEdge Robotics",
        mou_id=mou_id,
        mou_reference_number="MOU-2026-099",
        start_date=date(2026, 2, 1),
        end_date=date(2026, 12, 31),
    )

    with (
        _fake_tenant_ctx(tid),
        patch(
            "apps.integrations.selectors.get_project_for_scope",
            return_value=fake_project,
        ),
        patch(
            "apps.integrations.selectors.get_research_project_sponsorship_indicator",
            return_value=indicator,
        ),
        patch("apps.integrations.selectors.list_bookings") as m_bookings,
        patch("apps.integrations.selectors.list_stock_transactions") as m_stock,
        patch(
            "apps.integrations.selectors.list_collaboration_outcomes_queryset"
        ) as m_out,
    ):
        # Research-only caller: non-financial sponsorship shown, Lab & Outcomes masked
        research_only = get_research_project_integration_summary(
            tenant_id=tid,
            project_id=pid,
            scope=dept_scope,
            caller_permissions=frozenset({"researchops.projects.view"}),
        )
        assert research_only.sponsorship.is_sponsored is True
        assert research_only.bookings_permitted is False
        assert research_only.bookings is None
        assert research_only.inventory_permitted is False
        assert research_only.inventory is None
        assert research_only.outcomes_permitted is False
        assert research_only.outcomes is None
        m_bookings.assert_not_called()
        m_stock.assert_not_called()
        m_out.assert_not_called()

        # OWNED_ONLY caller with analytics/audit perms gets NO outcomes (M6-PO-10-B2)
        owned_scope = _fake_scope(scope_level=ScopeLevel.OWNED_ONLY, membership_id=mid)
        owned_summary = get_research_project_integration_summary(
            tenant_id=tid,
            project_id=pid,
            scope=owned_scope,
            caller_permissions=frozenset(
                {
                    "researchops.projects.view",
                    "analytics.dashboard.view",
                    "organization.audit.view",
                }
            ),
        )
        assert owned_summary.outcomes_permitted is False
        assert owned_summary.outcomes is None

        # Full cross-module reader (non-OWNED_ONLY)
        m_bookings.return_value.values_list.return_value = [
            (BookingStatus.PENDING, False),
            (BookingStatus.APPROVED, True),
            (BookingStatus.COMPLETED, False),
        ]
        m_stock.return_value.values_list.return_value = [
            (StockTransactionType.OPENING, Decimal("10.000")),
            (StockTransactionType.ISSUE, Decimal("-3.500")),
            (StockTransactionType.RETURN, Decimal("0.500")),
        ]
        m_out.return_value.values_list.return_value = [
            CollaborationOutcomeType.JOINT_PUBLICATION,
            CollaborationOutcomeType.JOINT_PUBLICATION,
            CollaborationOutcomeType.JOINT_PATENT,
        ]
        full_perms = frozenset(
            {
                "researchops.projects.view",
                "labops.bookings.request",
                "labops.inventory.view",
                "analytics.dashboard.view",
                "organization.audit.view",
                "industryops.sponsored_projects.manage",
            }
        )
        full_summary = get_research_project_integration_overview(
            tenant_id=tid,
            project_id=pid,
            scope=dept_scope,
            caller_permissions=full_perms,
        )
        assert full_summary.bookings_permitted is True
        assert full_summary.bookings is not None
        assert full_summary.bookings.total_bookings == 3
        assert full_summary.bookings.active_bookings == 2
        assert full_summary.bookings.completed_bookings == 1
        assert full_summary.bookings.impact_flagged_bookings == 1
        assert full_summary.inventory_permitted is True
        assert full_summary.inventory is not None
        assert full_summary.inventory.total_stock_transactions == 3
        assert full_summary.inventory.issue_transactions_count == 1
        assert full_summary.inventory.return_transactions_count == 1
        assert full_summary.inventory.total_issued_quantity == Decimal("3.500")
        assert full_summary.inventory.total_returned_quantity == Decimal("0.500")
        assert full_summary.outcomes_permitted is True
        assert full_summary.outcomes is not None
        assert full_summary.outcomes.total_outcomes == 3
        assert full_summary.outcomes.by_type == {
            CollaborationOutcomeType.JOINT_PUBLICATION: 2,
            CollaborationOutcomeType.JOINT_PATENT: 1,
        }

        # DRF views & serialized HTTP payloads never expose sponsorship_amount_paise
        factory = APIRequestFactory()
        summary_view = ResearchProjectIntegrationSummaryView.as_view()
        contracts_view = IntegrationContractCatalogView.as_view()

        req_summary = _bind_authenticated_request(
            factory.get(f"/api/v1/integrations/research-projects/{pid}/summary/"),
            tenant_id=tid,
            user_id=uid,
            scope=dept_scope,
            permissions=full_perms,
        )
        with (
            patch(
                "apps.permissions.evaluator.evaluate_membership_rbac",
                return_value=EvaluatedRBAC(
                    roles=("department_head",),
                    permissions=full_perms,
                    requires_mfa=False,
                ),
            ),
            patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
            patch(
                "apps.permissions.org_views.resolve_subscription_state",
                return_value=None,
            ),
        ):
            view_inst = ResearchProjectIntegrationSummaryView()
            drf_req = view_inst.initialize_request(req_summary)
            drf_req.labops_scope = dept_scope  # type: ignore[attr-defined]
            drf_req.labops_rbac = EvaluatedRBAC(  # type: ignore[attr-defined]
                roles=("department_head",),
                permissions=full_perms,
                requires_mfa=False,
            )
            resp = view_inst.get(drf_req, project_id=pid)
        assert resp.status_code == 200
        assert "sponsorship_amount_paise" not in str(resp.data)
        assert resp.data["sponsorship"]["is_sponsored"] is True
        assert resp.data["sponsorship"]["company_name"] == "VoltEdge Robotics"
        assert resp.data["inventory"]["total_issued_quantity"] == "3.500"

        # Permission denied view check (missing researchops.projects.view)
        req_denied = _bind_authenticated_request(
            factory.get(f"/api/v1/integrations/research-projects/{pid}/summary/"),
            tenant_id=tid,
            user_id=uid,
            scope=dept_scope,
            permissions=frozenset({"labops.bookings.request"}),
        )
        with (
            patch(
                "apps.permissions.evaluator.evaluate_membership_rbac",
                return_value=EvaluatedRBAC(
                    roles=("lab_technician",),
                    permissions=frozenset({"labops.bookings.request"}),
                    requires_mfa=False,
                ),
            ),
            patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        ):
            resp_denied = summary_view(req_denied, project_id=pid)
        assert resp_denied.status_code == 403

        # Contracts catalog view check via TenantBoundAPIView
        req_contracts = _bind_authenticated_request(
            factory.get("/api/v1/integrations/contracts/"),
            tenant_id=tid,
            user_id=uid,
            scope=dept_scope,
            permissions=frozenset(),
        )
        with (
            patch(
                "apps.permissions.evaluator.evaluate_membership_rbac",
                return_value=EvaluatedRBAC(
                    roles=("faculty_researcher",),
                    permissions=frozenset(),
                    requires_mfa=False,
                ),
            ),
            patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        ):
            resp_cat = contracts_view(req_contracts)
        assert resp_cat.status_code == 200
        assert len(resp_cat.data["contracts"]) >= 4
        assert any(
            c["consumer_name"] == INTEGRATION_DISPATCH_CONSUMER_NAME
            for c in resp_cat.data["outbox_consumers"]
        )
        catalog_dict = list_integration_contract_catalog()
        assert len(catalog_dict["contracts"]) == len(resp_cat.data["contracts"])

    # 3. Verify OpenAPI v1 schema synchronization & M6-PO-10-A4 safety
    schema_path = Path(settings.BASE_DIR) / "schema" / "openapi-v1.yaml"
    spec = yaml.safe_load(schema_path.read_text(encoding="utf-8"))
    paths = spec["paths"]
    assert "/api/v1/integrations/contracts/" in paths
    assert "/api/v1/integrations/research-projects/{project_id}/summary/" in paths
    spon_ind_schema = spec["components"]["schemas"]["SponsorshipIndicator"][
        "properties"
    ]
    assert "is_sponsored" in spon_ind_schema
    assert "sponsorship_amount_paise" not in spon_ind_schema
