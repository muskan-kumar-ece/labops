"""Offline unit tests for LabOps M4.5 inventory, adjustments & procurement."""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.conf import settings
from django.db import IntegrityError
from django.test import override_settings
from freezegun import freeze_time
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.accounts.models import UserStatus
from apps.core.exceptions import (
    InsufficientStockError,
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    UnsupportedFileTypeError,
    ValidationDomainError,
)
from apps.core.middleware import (
    VerifiedRequestTenantContext,
    bind_verified_request_context,
)
from apps.core.models import generate_uuid7
from apps.core.tenancy import _CURRENT_TENANT_ID
from apps.documents.models import DocumentModule, FileRecord, FileUploadStatus
from apps.documents.services import (
    DocumentAuthorizationContext,
    PresignedDownloadResult,
    PresignedUploadResult,
    create_download_url,
    create_presigned_upload,
)
from apps.labops.enums import (
    AssetDocumentType,
    StockAdjustmentStatus,
    StockTransactionType,
)
from apps.labops.exceptions import (
    ConcurrentModificationError,
    DuplicateResourceError,
    InvalidStateTransitionError,
)
from apps.labops.models import (
    Asset,
    Consumable,
    InventoryBalance,
    InventoryCategory,
    InventoryLocation,
    PurchaseRecord,
    StockAdjustment,
    StockTransaction,
    Supplier,
)
from apps.labops.selectors import (
    _scoped_purchase_records_queryset,
    build_consumable_context,
    build_inventory_balance_context,
    get_inventory_location_for_scope,
    get_stock_adjustment_for_scope,
    get_stock_transaction_for_scope,
    list_consumables,
    list_purchase_records,
    list_stock_adjustments,
    list_stock_transactions,
    resolve_unreceived_purchase_recorder_ids,
)
from apps.labops.serializers import (
    ConsumableSerializer,
    PurchaseRecordCreateSerializer,
    StockTransactionCreateSerializer,
)
from apps.labops.services.documents import (
    attach_asset_document,
    authorize_labops_document_access,
    create_purchase_invoice_download_url,
    create_purchase_invoice_upload_url,
    purchase_allowed_in_scope,
)
from apps.labops.services.inventory import (
    _resolve_low_stock_idempotency_key,
    _resolve_low_stock_recipients,
    create_consumable,
    create_inventory_category,
    create_inventory_location,
    decide_stock_adjustment,
    delete_inventory_category,
    delete_inventory_location,
    parse_stock_decimal,
    record_stock_movement,
    request_stock_adjustment,
    update_consumable,
    update_inventory_category,
    update_inventory_location,
)
from apps.labops.services.procurement import (
    attach_purchase_invoice,
    create_purchase_record,
    create_supplier,
    delete_supplier,
    update_supplier,
)
from apps.labops.views import (
    ConsumableDetailView,
    ConsumableListCreateView,
    InventoryBalanceListView,
    InventoryCategoryDetailView,
    InventoryCategoryListCreateView,
    InventoryLocationDetailView,
    InventoryLocationListCreateView,
    LinkableResearchProjectListView,
    PurchaseInvoiceAttachView,
    PurchaseInvoiceDownloadUrlView,
    PurchaseInvoiceUploadUrlView,
    PurchaseRecordListCreateView,
    StockAdjustmentDecideView,
    StockAdjustmentListCreateView,
    StockTransactionDetailView,
    StockTransactionListCreateView,
    SupplierListCreateView,
    SupplierSelectorListView,
)
from apps.notifications.services import _format_event_copy
from apps.organizations.models import MembershipStatus, ScopeLevel
from apps.outbox.models import OutboxEvent
from apps.permissions.catalog import PROPOSED_PERMISSIONS_GOV_015
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.selectors import (
    list_linkable_research_projects,
    require_linkable_research_project,
)
from apps.subscriptions.guards import SubscriptionActiveWriteRequired

pytestmark = pytest.mark.unit


@contextmanager
def _noop_tx(*_args: object, **_kwargs: object):
    yield


@contextmanager
def _fake_tenant_ctx(tid: uuid.UUID | str):
    uid_tid = tid if isinstance(tid, uuid.UUID) else uuid.UUID(str(tid))
    tok = _CURRENT_TENANT_ID.set(uid_tid)
    try:
        yield uid_tid
    finally:
        _CURRENT_TENANT_ID.reset(tok)


def _scope(
    level: str,
    *,
    campus_ids: list[str] | None = None,
    dept_ids: list[str] | None = None,
    member_id: uuid.UUID | None = None,
) -> ScopeResolver:
    member = SimpleNamespace(
        id=member_id or generate_uuid7(),
        scope_level=level,
        primary_campus_id=uuid.UUID(campus_ids[0]) if campus_ids else None,
        primary_department_id=uuid.UUID(dept_ids[0]) if dept_ids else None,
        scoped_campus_ids=list(campus_ids or []),
        scoped_department_ids=list(dept_ids or []),
    )
    return ScopeResolver(member)  # type: ignore[arg-type]


def _make_consumable(
    tid: uuid.UUID,
    *,
    sku: str = "RG-ETH-99",
    min_threshold: Decimal = Decimal("5.000"),
    is_active: bool = True,
) -> Consumable:
    return Consumable(
        id=generate_uuid7(),
        tenant_id=tid,
        category_id=generate_uuid7(),
        sku=sku,
        name="Ethanol 99%",
        unit_of_measure="LITRE",
        minimum_threshold=min_threshold,
        is_active=is_active,
    )


def _make_location(
    tid: uuid.UUID,
    cid: uuid.UUID,
    did: uuid.UUID | None,
    *,
    code: str = "CHEM-01",
    is_active: bool = True,
) -> InventoryLocation:
    return InventoryLocation(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        code=code,
        name="Chemistry Store 1",
        is_active=is_active,
    )


def test_parse_stock_decimal_precision_and_rejections() -> None:
    assert parse_stock_decimal(5, field_name="qty") == Decimal("5.000")
    assert parse_stock_decimal("12.34", field_name="qty") == Decimal("12.340")
    assert parse_stock_decimal(Decimal("-0.005"), field_name="qty") == Decimal("-0.005")
    assert parse_stock_decimal(
        "0", field_name="threshold", allow_zero=True, min_value=Decimal("0.000")
    ) == Decimal("0.000")

    for bad_val in (
        1.25,
        True,
        False,
        "",
        "   ",
        "NaN",
        "Infinity",
        "1.2345",
        "0",
        "0.000",
        "100000000000.000",
        "abc",
    ):
        with pytest.raises(ValidationDomainError):
            parse_stock_decimal(bad_val, field_name="delta_quantity", allow_zero=False)  # type: ignore[arg-type]

    with pytest.raises(ValidationDomainError, match="at least"):
        parse_stock_decimal(
            "-1.000",
            field_name="minimum_threshold",
            allow_zero=True,
            min_value=Decimal("0.000"),
        )


def test_record_stock_movement_rules_atomic_balances_and_insufficient_stock() -> None:
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    proj_id = generate_uuid7()
    other_did = generate_uuid7()

    scope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did)], member_id=mid)
    other_scope = _scope(
        ScopeLevel.DEPARTMENT, dept_ids=[str(other_did)], member_id=mid
    )
    consumable = _make_consumable(tid, min_threshold=Decimal("5.000"))
    location = _make_location(tid, cid, did)
    balance = InventoryBalance(
        id=generate_uuid7(),
        tenant_id=tid,
        consumable_id=consumable.id,
        location_id=location.id,
        current_quantity=Decimal("20.000"),
    )

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.inventory.transaction.atomic", _noop_tx),
        patch("apps.labops.services.inventory.Consumable.objects") as m_cons,
        patch("apps.labops.services.inventory.InventoryLocation.objects") as m_loc,
        patch("apps.labops.services.inventory.InventoryBalance.objects") as m_bal,
        patch("apps.labops.services.inventory.StockTransaction.objects") as m_tx,
        patch("apps.labops.services.inventory.OutboxEvent.objects") as m_outbox_qs,
        patch("apps.labops.services.inventory.OutboxService.publish") as m_outbox,
        patch(
            "apps.labops.services.inventory.AuditService.log_tenant_event"
        ) as m_audit,
        patch(
            "apps.labops.services.inventory.require_linkable_research_project"
        ) as m_proj,
        patch(
            "apps.labops.services.inventory._compute_active_total_stock",
            side_effect=lambda **_kw: Decimal(balance.current_quantity),
        ),
        patch(
            "apps.labops.services.inventory._resolve_low_stock_recipients",
            return_value=[mid],
        ),
    ):
        # 1. Disallowed P1 transfer types & gated internal adjustment types
        with pytest.raises(ValidationDomainError, match="deferred to P1"):
            record_stock_movement(
                tenant_id=tid,
                consumable_id=consumable.id,
                location_id=location.id,
                transaction_type=StockTransactionType.TRANSFER_OUT,
                delta_quantity="-2.000",
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(ValidationDomainError, match="approval-gated"):
            record_stock_movement(
                tenant_id=tid,
                consumable_id=consumable.id,
                location_id=location.id,
                transaction_type=StockTransactionType.ADJUSTMENT_OUT,
                delta_quantity="-2.000",
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # 2. Sign & attribution checks
        with pytest.raises(ValidationDomainError, match="negative delta_quantity"):
            record_stock_movement(
                tenant_id=tid,
                consumable_id=consumable.id,
                location_id=location.id,
                transaction_type=StockTransactionType.ISSUE,
                delta_quantity="3.000",
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(ValidationDomainError, match="positive delta_quantity"):
            record_stock_movement(
                tenant_id=tid,
                consumable_id=consumable.id,
                location_id=location.id,
                transaction_type=StockTransactionType.RECEIPT,
                delta_quantity="-3.000",
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(ValidationDomainError, match="only supported on ISSUE"):
            record_stock_movement(
                tenant_id=tid,
                consumable_id=consumable.id,
                location_id=location.id,
                transaction_type=StockTransactionType.RETURN,
                delta_quantity="2.000",
                research_project_id=proj_id,
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(ValidationDomainError, match="only supported on RECEIPT"):
            record_stock_movement(
                tenant_id=tid,
                consumable_id=consumable.id,
                location_id=location.id,
                transaction_type=StockTransactionType.OPENING,
                delta_quantity="2.000",
                purchase_record_id=generate_uuid7(),
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # 3. Missing consumable / inactive consumable / out-of-scope location
        m_cons.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            None
        )
        with pytest.raises(ResourceNotFoundDomainError, match="consumable"):
            record_stock_movement(
                tenant_id=tid,
                consumable_id=consumable.id,
                location_id=location.id,
                transaction_type=StockTransactionType.ISSUE,
                delta_quantity="-1.000",
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        consumable.is_active = False
        m_cons.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            consumable
        )
        with pytest.raises(InvalidStateTransitionError, match="inactive"):
            record_stock_movement(
                tenant_id=tid,
                consumable_id=consumable.id,
                location_id=location.id,
                transaction_type=StockTransactionType.ISSUE,
                delta_quantity="-1.000",
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        consumable.is_active = True
        m_loc.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            location
        )
        with pytest.raises(PermissionDeniedDomainError, match="outside"):
            record_stock_movement(
                tenant_id=tid,
                consumable_id=consumable.id,
                location_id=location.id,
                transaction_type=StockTransactionType.ISSUE,
                delta_quantity="-1.000",
                scope=other_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # 4. Successful ISSUE with ResearchProject link (20.000 -> 10.000)
        m_bal.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            balance
        )
        m_outbox_qs.for_tenant.return_value.filter.return_value.filter.return_value.count.return_value = (  # noqa: E501
            0
        )
        m_tx.create.side_effect = lambda **kw: StockTransaction(
            id=generate_uuid7(), **kw
        )
        with patch.object(InventoryBalance, "save") as m_bal_save:
            res = record_stock_movement(
                tenant_id=tid,
                consumable_id=consumable.id,
                location_id=location.id,
                transaction_type=StockTransactionType.ISSUE,
                delta_quantity="-10.000",
                research_project_id=proj_id,
                reference_note="Solvent wash",
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert res.balance.current_quantity == Decimal("10.000")
            assert res.transaction.balance_after == Decimal("10.000")
            assert res.transaction.research_project_id == proj_id
            assert res.low_stock_event is None
            m_proj.assert_called_once_with(
                tenant_id=tid, project_id=proj_id, scope=scope
            )
            m_bal_save.assert_called_once()
            m_outbox.assert_not_called()
            m_audit.assert_called_once()

        # 5. Insufficient stock blocks deduction & emits nothing
        with pytest.raises(InsufficientStockError, match="Insufficient stock") as exc_i:
            record_stock_movement(
                tenant_id=tid,
                consumable_id=consumable.id,
                location_id=location.id,
                transaction_type=StockTransactionType.ISSUE,
                delta_quantity="-11.000",
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        assert exc_i.value.details["available_quantity"] == "10.000"
        assert balance.current_quantity == Decimal("10.000")
        m_outbox.assert_not_called()

        # 6. Purchase linking fails closed without .suppliers.manage, enforces
        # partial receipt cumulative limits (400), and blocks 409 when full
        po_id = generate_uuid7()
        with patch("apps.labops.services.inventory.PurchaseRecord.objects") as m_po:
            m_po.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = PurchaseRecord(  # noqa: E501
                id=po_id,
                tenant_id=tid,
                supplier_id=generate_uuid7(),
                consumable_id=consumable.id,
                purchase_date=date(2026, 12, 3),
                quantity=Decimal("5.000"),
                total_cost_paise=100000,
                recorded_by_membership_id=mid,
            )
            with pytest.raises(PermissionDeniedDomainError, match="suppliers\\.manage"):
                record_stock_movement(
                    tenant_id=tid,
                    consumable_id=consumable.id,
                    location_id=location.id,
                    transaction_type=StockTransactionType.RECEIPT,
                    delta_quantity="2.000",
                    purchase_record_id=po_id,
                    scope=scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    caller_permissions=None,
                )

            m_tx.for_tenant.return_value.filter.return_value.values_list.return_value = (  # noqa: E501
                []
            )
            m_tx.for_tenant.return_value.filter.return_value.aggregate.return_value = {
                "total": Decimal("2.000")
            }
            with pytest.raises(ValidationDomainError, match="exceeds remaining"):
                record_stock_movement(
                    tenant_id=tid,
                    consumable_id=consumable.id,
                    location_id=location.id,
                    transaction_type=StockTransactionType.RECEIPT,
                    delta_quantity="4.000",
                    purchase_record_id=po_id,
                    scope=scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    caller_permissions=("labops.suppliers.manage",),
                )

            m_tx.for_tenant.return_value.filter.return_value.aggregate.return_value = {
                "total": Decimal("5.000")
            }
            with pytest.raises(
                DuplicateResourceError, match="already been fully received"
            ):
                record_stock_movement(
                    tenant_id=tid,
                    consumable_id=consumable.id,
                    location_id=location.id,
                    transaction_type=StockTransactionType.RECEIPT,
                    delta_quantity="1.000",
                    purchase_record_id=po_id,
                    scope=scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    caller_permissions=("labops.suppliers.manage",),
                )


def test_low_stock_outbox_threshold_edge_and_notification_formatter() -> None:
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    scope = _scope(ScopeLevel.CAMPUS, campus_ids=[str(cid)], member_id=mid)
    consumable = _make_consumable(tid, min_threshold=Decimal("5.000"))
    location = _make_location(tid, cid, did)
    balance = InventoryBalance(
        id=generate_uuid7(),
        tenant_id=tid,
        consumable_id=consumable.id,
        location_id=location.id,
        current_quantity=Decimal("10.000"),
    )

    with (
        _fake_tenant_ctx(tid),
        freeze_time("2026-12-03T10:15:00Z"),
        patch("apps.labops.services.inventory.transaction.atomic", _noop_tx),
        patch("apps.labops.services.inventory.Consumable.objects") as m_cons,
        patch("apps.labops.services.inventory.InventoryLocation.objects") as m_loc,
        patch("apps.labops.services.inventory.InventoryBalance.objects") as m_bal,
        patch("apps.labops.services.inventory.StockTransaction.objects") as m_tx,
        patch("apps.labops.services.inventory.OutboxEvent.objects") as m_outbox_qs,
        patch("apps.labops.services.inventory.OutboxService.publish") as m_outbox,
        patch("apps.labops.services.inventory.AuditService.log_tenant_event"),
        patch(
            "apps.labops.services.inventory._compute_active_total_stock",
            side_effect=lambda **_kw: Decimal(balance.current_quantity),
        ),
        patch(
            "apps.labops.services.inventory._resolve_low_stock_recipients",
            return_value=[mid],
        ),
        patch.object(InventoryBalance, "save"),
    ):
        m_cons.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            consumable
        )
        m_loc.for_tenant.return_value.filter.return_value.first.return_value = location
        m_loc.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            location
        )
        m_bal.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            balance
        )
        m_outbox_qs.for_tenant.return_value.filter.return_value.filter.return_value.count.return_value = (  # noqa: E501
            0
        )
        m_tx.create.side_effect = lambda **kw: StockTransaction(
            id=generate_uuid7(), **kw
        )
        m_outbox.side_effect = lambda **kw: OutboxEvent(
            id=generate_uuid7(),
            tenant_id=tid,
            event_type=kw["event_type"],
            payload={"data": kw["data"]},
            idempotency_key=kw["idempotency_key"],
        )

        # Boundary: exact hit at threshold (10.000 - 5.000 = 5.000 <= 5.000) MUST alert
        res = record_stock_movement(
            tenant_id=tid,
            consumable_id=consumable.id,
            location_id=location.id,
            transaction_type=StockTransactionType.ISSUE,
            delta_quantity="-5.000",
            scope=scope,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert res.low_stock_event is not None
        assert (
            res.low_stock_event.idempotency_key == f"inv_low:{consumable.id}:2026-12-03"
        )
        m_outbox.assert_called_once()
        pub_data = m_outbox.call_args.kwargs["data"]
        assert pub_data["current_qty"] == "5.000"
        assert pub_data["min_threshold"] == "5.000"
        assert (
            pub_data["action_url"] == f"/labops/inventory?consumable_id={consumable.id}"
        )

        title, body, action_url, dedup = _format_event_copy(res.low_stock_event)
        assert consumable.sku in title
        assert "5.000 LITRE" in body
        assert action_url == f"/labops/inventory?consumable_id={consumable.id}"
        assert dedup == f"inv_low:{consumable.id}:2026-12-03"

        # Positive movement (RECEIPT/RETURN while low) must NOT emit low-stock alert
        m_outbox.reset_mock()
        consumable.minimum_threshold = Decimal("10.000")
        res_pos = record_stock_movement(
            tenant_id=tid,
            consumable_id=consumable.id,
            location_id=location.id,
            transaction_type=StockTransactionType.RECEIPT,
            delta_quantity="1.000",
            scope=scope,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert res_pos.low_stock_event is None
        m_outbox.assert_not_called()


def test_stock_adjustments_decision_guards_and_view_governance_contracts() -> None:
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    mgr_mid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()

    scope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did)], member_id=mid)
    consumable = _make_consumable(tid)
    location = _make_location(tid, cid, did)
    pending_adj = StockAdjustment(
        id=generate_uuid7(),
        tenant_id=tid,
        consumable_id=consumable.id,
        location_id=location.id,
        adjustment_quantity=Decimal("-2.500"),
        reason_code="SPILLAGE",
        justification="Broken volumetric flask during preparation",
        status=StockAdjustmentStatus.PENDING,
        requested_by_membership_id=mid,
    )

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.inventory.transaction.atomic", _noop_tx),
        patch("apps.labops.services.inventory.Consumable.objects") as m_cons,
        patch("apps.labops.services.inventory.InventoryLocation.objects") as m_loc,
        patch("apps.labops.services.inventory.StockAdjustment.objects") as m_adj,
        patch("apps.labops.services.inventory.AuditService.log_tenant_event"),
    ):
        with pytest.raises(ValidationDomainError, match="justification"):
            request_stock_adjustment(
                tenant_id=tid,
                consumable_id=consumable.id,
                location_id=location.id,
                adjustment_quantity="-2.500",
                justification="   ",
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        m_cons.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            consumable
        )
        m_loc.for_tenant.return_value.filter.return_value.first.return_value = location
        m_loc.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            location
        )
        m_adj.create.side_effect = lambda **kw: StockAdjustment(
            id=generate_uuid7(), **kw
        )
        created = request_stock_adjustment(
            tenant_id=tid,
            consumable_id=consumable.id,
            location_id=location.id,
            adjustment_quantity="-2.500",
            reason_code="spillage",
            justification="Broken bottle",
            scope=scope,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert created.reason_code == "SPILLAGE"
        assert created.status == StockAdjustmentStatus.PENDING

        # Approve pending adjustment atomically posts ADJUSTMENT_OUT (peer checker)
        m_adj.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            pending_adj
        )
        mgr_uid = generate_uuid7()
        mgr_scope = _scope(
            ScopeLevel.DEPARTMENT, dept_ids=[str(did)], member_id=mgr_mid
        )
        mgr_member = SimpleNamespace(
            id=mgr_mid,
            tenant_id=tid,
            user_id=mgr_uid,
            status="ACTIVE",
            scope_level=ScopeLevel.DEPARTMENT,
            primary_campus_id=cid,
            primary_department_id=did,
            scoped_campus_ids=[],
            scoped_department_ids=[str(did)],
            user=SimpleNamespace(id=mgr_uid, status="ACTIVE"),
        )
        fake_tx = StockTransaction(
            id=generate_uuid7(),
            tenant_id=tid,
            consumable_id=consumable.id,
            location_id=location.id,
            transaction_type=StockTransactionType.ADJUSTMENT_OUT,
            delta_quantity=Decimal("-2.500"),
            balance_after=Decimal("7.500"),
            performed_by_membership_id=mgr_mid,
        )
        with (
            patch("apps.labops.services.inventory.Membership.objects") as m_mem,
            patch(
                "apps.labops.services.inventory.evaluate_membership_rbac",
                return_value=SimpleNamespace(
                    permissions=frozenset({"labops.inventory.adjust"})
                ),
            ),
            patch(
                "apps.labops.services.inventory.record_stock_movement",
                return_value=SimpleNamespace(transaction=fake_tx),
            ) as m_move,
            patch.object(StockAdjustment, "save"),
        ):
            m_mem.select_related.return_value.filter.return_value.first.return_value = (
                mgr_member
            )
            decided = decide_stock_adjustment(
                tenant_id=tid,
                adjustment_id=pending_adj.id,
                decision="APPROVED",
                review_note="Verified logbook",
                scope=mgr_scope,
                actor_user_id=mgr_uid,
                actor_membership_id=mgr_mid,
            )
            assert decided.adjustment.status == StockAdjustmentStatus.APPROVED
            assert decided.adjustment.stock_transaction_id == fake_tx.id
            assert decided.adjustment.approved_by_membership_id == mgr_mid
            m_move.assert_called_once()
            assert m_move.call_args.kwargs["allow_adjustment_types"] is True
            assert (
                m_move.call_args.kwargs["transaction_type"]
                == StockTransactionType.ADJUSTMENT_OUT
            )

            # Second decision on already-APPROVED row must fail
            with pytest.raises(InvalidStateTransitionError, match="already 'APPROVED'"):
                decide_stock_adjustment(
                    tenant_id=tid,
                    adjustment_id=pending_adj.id,
                    decision="REJECTED",
                    scope=mgr_scope,
                    actor_user_id=mgr_uid,
                    actor_membership_id=mgr_mid,
                )

    # Serializer contract rejects direct internal/P1 types on public ledger API
    bad_tx_ser = StockTransactionCreateSerializer(
        data={
            "consumable_id": str(generate_uuid7()),
            "location_id": str(generate_uuid7()),
            "transaction_type": StockTransactionType.ADJUSTMENT_IN,
            "delta_quantity": "2.000",
        }
    )
    assert not bad_tx_ser.is_valid()
    assert "transaction_type" in bad_tx_ser.errors

    # Ledger detail view must never expose PATCH/PUT/DELETE
    ledger_detail_methods = StockTransactionDetailView().allowed_methods
    assert "GET" in ledger_detail_methods
    assert "PATCH" not in ledger_detail_methods
    assert "DELETE" not in ledger_detail_methods

    # Idempotency-Key execution + replay header on StockTransactionListCreateView
    factory = APIRequestFactory()
    drf_req = factory.post(
        "/api/v1/labops/stock-transactions/",
        {
            "consumable_id": str(consumable.id),
            "location_id": str(location.id),
            "transaction_type": StockTransactionType.ISSUE,
            "delta_quantity": "-1.000",
            "reference_note": "Retry test",
        },
        format="json",
        HTTP_IDEMPOTENCY_KEY="idem-key-001",
    )
    mock_drf_request = SimpleNamespace(
        _request=drf_req,
        headers={"Idempotency-Key": "idem-key-001", "User-Agent": "pytest"},
        data={
            "consumable_id": str(consumable.id),
            "location_id": str(location.id),
            "transaction_type": StockTransactionType.ISSUE,
            "delta_quantity": "-1.000",
            "reference_note": "Retry test",
        },
        user=SimpleNamespace(id=uid),
    )
    verified_ctx = VerifiedRequestTenantContext(
        tenant_id=tid,
        user=SimpleNamespace(id=uid),  # type: ignore[arg-type]
        membership=SimpleNamespace(id=mid, scope_level=ScopeLevel.TENANT),  # type: ignore[arg-type]
    )
    with (
        patch(
            "apps.permissions.org_views.get_verified_request_context",
            return_value=verified_ctx,
        ),
        patch(
            "apps.labops.views.execute_idempotent_operation",
            return_value=(
                201,
                {"id": str(generate_uuid7()), "balance_after": "9.000"},
                True,
            ),
        ) as m_idem,
    ):
        resp = StockTransactionListCreateView().post(mock_drf_request)  # type: ignore[arg-type]
        assert resp.status_code == 201
        assert resp["X-Idempotent-Replay"] == "true"
        m_idem.assert_called_once()

    # Governance checks across M4.5 views (Subscription + GOV-015 disabled)
    assert len(PROPOSED_PERMISSIONS_GOV_015) > 0
    assert not settings.LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS
    for view_cls in (
        InventoryCategoryListCreateView,
        InventoryLocationListCreateView,
        ConsumableListCreateView,
        InventoryBalanceListView,
        StockTransactionListCreateView,
        StockAdjustmentListCreateView,
        StockAdjustmentDecideView,
        SupplierListCreateView,
        PurchaseRecordListCreateView,
        PurchaseInvoiceUploadUrlView,
        PurchaseInvoiceAttachView,
        PurchaseInvoiceDownloadUrlView,
    ):
        post_req = factory.post("/")
        post_req._request = post_req  # type: ignore[attr-defined]
        view = view_cls()
        view.request = post_req  # type: ignore[assignment]
        perms = view.get_permissions()
        assert any(isinstance(p, SubscriptionActiveWriteRequired) for p in perms)

    # Confirm expired subscription blocks writes on M4.5 stock movements cleanly
    sub_guard = SubscriptionActiveWriteRequired()
    blocked_post = factory.post("/api/v1/labops/stock-transactions/", {})
    blocked_post._request = blocked_post  # type: ignore[attr-defined]
    with (
        patch(
            "apps.subscriptions.guards.get_verified_request_context",
            return_value=VerifiedRequestTenantContext(
                tenant_id=tid,
                user=None,
                membership=None,
            ),
        ),
        patch(
            "apps.subscriptions.guards.resolve_subscription_state",
            return_value=SimpleNamespace(is_write_restricted=True),
        ),
        override_settings(DEBUG=False),
        pytest.raises(LabOpsAPIError, match="expired"),
    ):
        sub_guard.has_permission(blocked_post, StockTransactionListCreateView())  # type: ignore[arg-type]

    # M4.3 SupplierSelectorListView backward compatibility preserved
    assert SupplierSelectorListView is SupplierListCreateView
    with (
        override_settings(LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False),
        patch(
            "apps.permissions.org_views.get_verified_request_context",
            return_value=verified_ctx,
        ),
        patch("apps.labops.views.list_active_suppliers") as m_m43_sup,
        patch("apps.labops.views.SupplierSerializer") as m_ser,
    ):
        m_m43_sup.return_value = []
        m_ser.return_value = SimpleNamespace(data=[])
        req = factory.get("/api/v1/labops/suppliers/")
        get_view = SupplierListCreateView()
        get_view.request = req  # type: ignore[assignment]
        req_obj = SimpleNamespace(_request=req, query_params=req.GET)
        with patch.object(get_view, "paginate_queryset", return_value=None):
            res_m43 = get_view.get(req_obj)  # type: ignore[arg-type]
        assert res_m43.status_code == 200
        m_m43_sup.assert_called_once_with(tenant_id=tid, search="")


def test_suppliers_purchases_atomic_receipt_and_invoice_authorization() -> None:
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    sup_id = generate_uuid7()
    cons_id = generate_uuid7()
    loc_id = generate_uuid7()
    asset_id = generate_uuid7()
    file_id = generate_uuid7()

    scope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did)], member_id=mid)
    owned_scope = _scope(ScopeLevel.OWNED_ONLY, member_id=mid)
    supplier = Supplier(
        id=sup_id, tenant_id=tid, name="Sigma Aldrich India", is_active=True
    )
    consumable = _make_consumable(tid)
    consumable.id = cons_id

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.procurement.transaction.atomic", _noop_tx),
        patch("apps.labops.services.procurement.Supplier.objects") as m_sup,
        patch("apps.labops.services.procurement.Consumable.objects") as m_cons,
        patch("apps.labops.services.procurement.Asset.objects") as m_ast,
        patch("apps.labops.services.procurement.PurchaseRecord.objects") as m_po,
        patch("apps.labops.services.procurement.AuditService.log_tenant_event"),
    ):
        # 1. Invalid GSTIN & invalid email rejected on supplier create
        with pytest.raises(ValidationDomainError, match="GSTIN"):
            create_supplier(
                tenant_id=tid,
                name="Bad GST Vendor",
                gstin="INVALID-GST-TOO-LONG-123",
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(ValidationDomainError, match="email"):
            create_supplier(
                tenant_id=tid,
                name="Bad Email Vendor",
                email="not-an-email",
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # 2. Duplicate active supplier name raises 409 DuplicateResourceError
        m_sup.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = (  # noqa: E501
            True
        )
        with pytest.raises(DuplicateResourceError, match="already exists"):
            create_supplier(
                tenant_id=tid,
                name="Sigma Aldrich India",
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # 3. Referenced supplier cannot be deleted
        m_sup.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            supplier
        )
        m_ast.for_tenant.return_value.filter.return_value.exists.return_value = False
        m_po.for_tenant.return_value.filter.return_value.exists.return_value = True
        with pytest.raises(
            InvalidStateTransitionError, match="referenced by assets or purchase"
        ):
            delete_supplier(
                tenant_id=tid,
                supplier_id=sup_id,
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # 4. Purchase validations: exclusive target, location only for consumables
        for bad_kwargs in (
            {
                "consumable_id": None,
                "asset_id": None,
                "quantity": "1.000",
                "total_cost_paise": 100,
            },
            {
                "consumable_id": cons_id,
                "asset_id": asset_id,
                "quantity": "1.000",
                "total_cost_paise": 100,
            },
            {
                "consumable_id": None,
                "asset_id": asset_id,
                "location_id": loc_id,
                "quantity": "1.000",
                "total_cost_paise": 100,
            },
            {
                "consumable_id": cons_id,
                "asset_id": None,
                "quantity": "0.000",
                "total_cost_paise": 100,
            },
            {
                "consumable_id": cons_id,
                "asset_id": None,
                "quantity": "1.000",
                "total_cost_paise": -1,
            },
            {
                "consumable_id": cons_id,
                "asset_id": None,
                "quantity": "1.000",
                "total_cost_paise": True,
            },
        ):
            with pytest.raises(ValidationDomainError):
                create_purchase_record(
                    tenant_id=tid,
                    supplier_id=sup_id,
                    purchase_date=date(2026, 12, 3),
                    scope=scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    **bad_kwargs,  # type: ignore[arg-type]
                )

        # 5. Atomic consumable purchase + optional location_id creates 1 PO + 1 RECEIPT
        m_sup.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            supplier
        )
        m_cons.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            consumable
        )
        m_po.create.side_effect = lambda **kw: PurchaseRecord(id=generate_uuid7(), **kw)
        fake_move_res = SimpleNamespace(
            transaction=StockTransaction(
                id=generate_uuid7(),
                tenant_id=tid,
                consumable_id=cons_id,
                location_id=loc_id,
                transaction_type=StockTransactionType.RECEIPT,
                delta_quantity=Decimal("10.000"),
                balance_after=Decimal("10.000"),
                performed_by_membership_id=mid,
            )
        )
        with patch(
            "apps.labops.services.procurement.record_stock_movement",
            return_value=fake_move_res,
        ) as m_rec_move:
            po_res = create_purchase_record(
                tenant_id=tid,
                supplier_id=sup_id,
                consumable_id=cons_id,
                location_id=loc_id,
                invoice_reference="INV-2026-099",
                purchase_date=date(2026, 12, 3),
                quantity="10.000",
                total_cost_paise=450000,
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert po_res.purchase.total_cost_paise == 450000
            assert po_res.stock_movement is fake_move_res
            m_rec_move.assert_called_once()
            assert (
                m_rec_move.call_args.kwargs["transaction_type"]
                == StockTransactionType.RECEIPT
            )
            assert (
                m_rec_move.call_args.kwargs["purchase_record_id"] == po_res.purchase.id
            )

        # 6. Purchase serializer rejects non-positive qty or negative total_cost_paise
        bad_po_ser = PurchaseRecordCreateSerializer(
            data={
                "supplier_id": str(sup_id),
                "consumable_id": str(cons_id),
                "purchase_date": "2026-12-03",
                "quantity": "1.000",
                "total_cost_paise": -50,
            }
        )
        with pytest.raises(LabOpsAPIError):
            bad_po_ser.is_valid(raise_exception=True)

        # 7. Private invoice upload/attach/download authorization + extension allowlist
        with _fake_tenant_ctx(tid):
            with pytest.raises(
                PermissionDeniedDomainError, match="requires department"
            ):
                create_purchase_invoice_upload_url(
                    tenant_id=tid,
                    original_filename="bill.pdf",
                    mime_type="application/pdf",
                    size_bytes=1024,
                    scope=owned_scope,
                    uploaded_by_membership_id=mid,
                    actor_user_id=uid,
                    caller_permissions=frozenset({"labops.suppliers.manage"}),
                )
            with pytest.raises(UnsupportedFileTypeError, match="PDF documents"):
                create_purchase_invoice_upload_url(
                    tenant_id=tid,
                    original_filename="macro.xlsm",
                    mime_type="application/octet-stream",
                    size_bytes=1024,
                    scope=scope,
                    uploaded_by_membership_id=mid,
                    actor_user_id=uid,
                    caller_permissions=frozenset({"labops.suppliers.manage"}),
                )
            with patch(
                "apps.labops.services.documents.create_presigned_upload",
                return_value=PresignedUploadResult(
                    file_record=SimpleNamespace(id=file_id, s3_key="k"),  # type: ignore[arg-type]
                    upload_url="https://s3.example/put",
                    headers={"Content-Type": "application/pdf"},
                    expires_in=300,
                ),
            ):
                up = create_purchase_invoice_upload_url(
                    tenant_id=tid,
                    original_filename="vendor-bill.pdf",
                    mime_type="application/pdf",
                    size_bytes=2048,
                    scope=scope,
                    uploaded_by_membership_id=mid,
                    actor_user_id=uid,
                    caller_permissions=frozenset({"labops.suppliers.manage"}),
                )
                assert up.file_record.id == file_id

            # attach_purchase_invoice blocks attaching to a purchase with another bill
            existing_po = PurchaseRecord(
                id=generate_uuid7(),
                tenant_id=tid,
                supplier_id=sup_id,
                consumable_id=cons_id,
                purchase_date=date(2026, 12, 3),
                quantity=Decimal("5.000"),
                total_cost_paise=100000,
                invoice_file_id=generate_uuid7(),
                recorded_by_membership_id=mid,
            )
            m_po.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                existing_po
            )
            with (
                patch(
                    "apps.labops.services.procurement.purchase_allowed_in_scope",
                    return_value=True,
                ),
                pytest.raises(
                    DuplicateResourceError, match="already has an attached invoice"
                ),
            ):
                attach_purchase_invoice(
                    tenant_id=tid,
                    purchase_id=existing_po.id,
                    file_record_id=file_id,
                    scope=scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        # Generic document download authorization rejects cross-scope equipment invoice
        out_of_scope_asset = Asset(
            id=asset_id,
            tenant_id=tid,
            campus_id=cid,
            department_id=generate_uuid7(),
            asset_code="EQ-OTHER",
            name="Other Dept Pump",
            created_by_membership_id=generate_uuid7(),
        )
        linked_po = PurchaseRecord(
            id=generate_uuid7(),
            tenant_id=tid,
            supplier_id=sup_id,
            asset_id=asset_id,
            purchase_date=date(2026, 12, 3),
            quantity=Decimal("1.000"),
            total_cost_paise=900000,
            invoice_file_id=file_id,
            recorded_by_membership_id=mid,
        )
        file_rec = FileRecord(
            id=file_id,
            tenant_id=tid,
            module=DocumentModule.LABOPS,
            s3_key="t/k",
            original_filename="pump-bill.pdf",
            mime_type="application/pdf",
            size_bytes=512,
            upload_status=FileUploadStatus.AVAILABLE,
            uploaded_by_membership_id=mid,
            created_at=datetime(2026, 12, 3, 12, 0, tzinfo=UTC),
        )
        with (
            _fake_tenant_ctx(tid),
            patch("apps.labops.services.documents.AssetDocument.objects") as m_doc_ad,
            patch(
                "apps.labops.services.documents.MaintenanceAttachment.objects"
            ) as m_doc_ma,
            patch(
                "apps.labops.services.documents.CalibrationRecord.objects"
            ) as m_doc_cal,
            patch("apps.labops.services.documents.PurchaseRecord.objects") as m_doc_po,
            patch("apps.labops.services.documents.Asset.objects") as m_doc_ast,
        ):
            m_doc_ad.for_tenant.return_value.filter.return_value.values_list.return_value = (  # noqa: E501
                []
            )
            m_doc_ma.for_tenant.return_value.filter.return_value.values_list.return_value = (  # noqa: E501
                []
            )
            m_doc_cal.for_tenant.return_value.filter.return_value.values_list.return_value = (  # noqa: E501
                []
            )
            po_qs = MagicMock()
            po_qs.__iter__.side_effect = lambda: iter([linked_po])
            po_qs.first.return_value = linked_po
            m_doc_po.for_tenant.return_value.filter.return_value = po_qs
            m_doc_ast.for_tenant.return_value.filter.return_value.first.return_value = (
                out_of_scope_asset
            )
            with pytest.raises(PermissionDeniedDomainError, match="outside"):
                authorize_labops_document_access(
                    DocumentAuthorizationContext(
                        tenant_id=tid,
                        module=DocumentModule.LABOPS,
                        caller_membership_id=mid,
                        caller_scope=scope,
                        write=False,
                        file_record=file_rec,
                        caller_permissions=frozenset({"labops.inventory.view"}),
                    ),
                )

            with pytest.raises(PermissionDeniedDomainError, match="outside"):
                create_purchase_invoice_download_url(
                    tenant_id=tid,
                    purchase_id=linked_po.id,
                    scope=scope,
                    caller_permissions=frozenset({"labops.inventory.view"}),
                )

            # In-scope returns signed URL
            out_of_scope_asset.department_id = did
            with patch(
                "apps.labops.services.documents.create_download_url",
                return_value=PresignedDownloadResult(
                    file_record=file_rec,
                    download_url="https://s3.example/get-bill",
                    expires_in=300,
                ),
            ):
                dl = create_purchase_invoice_download_url(
                    tenant_id=tid,
                    purchase_id=linked_po.id,
                    scope=scope,
                    caller_permissions=frozenset({"labops.inventory.view"}),
                )
                assert dl.download.download_url == "https://s3.example/get-bill"


def test_consumable_scope_isolation_totals_and_filters() -> None:
    """Consumable totals, low-stock flags, and location filters obey ScopeResolver."""
    tid = generate_uuid7()
    c1, c2 = generate_uuid7(), generate_uuid7()
    d1, d2 = generate_uuid7(), generate_uuid7()
    item = _make_consumable(tid, min_threshold=Decimal("5.000"))
    loc_d1 = _make_location(tid, c1, d1, code="D1-S1", is_active=True)
    loc_d1_inactive = _make_location(tid, c1, d1, code="D1-OLD", is_active=False)
    loc_d2 = _make_location(tid, c2, d2, code="D2-S1", is_active=True)
    now_dt = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    bal_d1 = InventoryBalance(
        id=generate_uuid7(),
        tenant_id=tid,
        consumable_id=item.id,
        location_id=loc_d1.id,
        current_quantity=Decimal("2.000"),
        updated_at=now_dt,
    )
    bal_d1_old = InventoryBalance(
        id=generate_uuid7(),
        tenant_id=tid,
        consumable_id=item.id,
        location_id=loc_d1_inactive.id,
        current_quantity=Decimal("50.000"),
        updated_at=now_dt,
    )
    bal_d2 = InventoryBalance(
        id=generate_uuid7(),
        tenant_id=tid,
        consumable_id=item.id,
        location_id=loc_d2.id,
        current_quantity=Decimal("15.000"),
        updated_at=now_dt,
    )
    cat = InventoryCategory(
        id=item.category_id, tenant_id=tid, code="REAG", name="Reagents"
    )

    tenant_scope = _scope(ScopeLevel.TENANT)
    dept1_scope = _scope(
        ScopeLevel.DEPARTMENT, campus_ids=[str(c1)], dept_ids=[str(d1)]
    )
    campus2_scope = _scope(ScopeLevel.CAMPUS, campus_ids=[str(c2)])
    owned_scope = _scope(ScopeLevel.OWNED_ONLY)

    def _loc_qs_for(*, tenant_id: uuid.UUID, scope: ScopeResolver | None):  # noqa: ANN202
        _ = tenant_id
        locs = [loc_d1, loc_d1_inactive, loc_d2]
        if scope is None or scope.scope_level == ScopeLevel.TENANT:
            return locs
        if scope.scope_level == ScopeLevel.DEPARTMENT:
            return [loc_d1, loc_d1_inactive]
        if scope.scope_level == ScopeLevel.CAMPUS:
            return [loc_d2]
        return []

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.selectors.InventoryCategory.objects") as m_cat,
        patch(
            "apps.labops.selectors._scoped_inventory_locations_queryset",
            side_effect=_loc_qs_for,
        ),
        patch("apps.labops.selectors.InventoryBalance.objects") as m_bal,
    ):
        m_cat.for_tenant.return_value.filter.return_value = [cat]

        bal_chain = m_bal.for_tenant.return_value.filter.return_value
        bal_chain.order_by.return_value = [bal_d1, bal_d1_old, bal_d2]

        # 1. TENANT sees active total across all tenant stores (2 + 15 = 17 > 5)
        ctx_t = build_consumable_context(
            tenant_id=tid, consumables=[item], scope=tenant_scope
        )
        data_t = ConsumableSerializer(item, context=ctx_t).data
        assert data_t["current_quantity"] == "17.000"
        assert data_t["scoped_quantity"] == "17.000"
        assert data_t["is_low_stock"] is False

        # 2. DEPARTMENT(d1) sees only d1 active store (2 <= 5) & no d2 leak
        m_bal.for_tenant.return_value.filter.return_value.filter.return_value.order_by.return_value = [  # noqa: E501
            bal_d1,
            bal_d1_old,
        ]
        ctx_d1 = build_consumable_context(
            tenant_id=tid, consumables=[item], scope=dept1_scope
        )
        data_d1 = ConsumableSerializer(item, context=ctx_d1).data
        assert data_d1["current_quantity"] == "2.000"
        assert data_d1["scoped_quantity"] == "2.000"
        assert data_d1["is_low_stock"] is True
        assert {b["location_code"] for b in data_d1["location_balances"]} == {
            "D1-S1",
            "D1-OLD",
        }

        # 3. CAMPUS(c2) sees only c2 active store (15 > 5)
        m_bal.for_tenant.return_value.filter.return_value.filter.return_value.order_by.return_value = [  # noqa: E501
            bal_d2
        ]
        ctx_c2 = build_consumable_context(
            tenant_id=tid, consumables=[item], scope=campus2_scope
        )
        data_c2 = ConsumableSerializer(item, context=ctx_c2).data
        assert data_c2["current_quantity"] == "15.000"
        assert data_c2["is_low_stock"] is False

        # 4. OWNED_ONLY sees 0.000 & empty location_balances
        m_bal.for_tenant.return_value.filter.return_value.filter.return_value.order_by.return_value = (  # noqa: E501
            []
        )
        ctx_own = build_consumable_context(
            tenant_id=tid, consumables=[item], scope=owned_scope
        )
        data_own = ConsumableSerializer(item, context=ctx_own).data
        assert data_own["current_quantity"] == "0.000"
        assert data_own["scoped_quantity"] == "0.000"
        assert data_own["is_low_stock"] is True
        assert data_own["location_balances"] == []

    # Verify list_consumables applies ScopeResolver to both location_id and low_stock
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.selectors.Consumable.objects") as m_cons,
        patch(
            "apps.labops.selectors._scoped_inventory_locations_queryset"
        ) as m_scoped_locs,
        patch("apps.labops.selectors.InventoryBalance.objects") as m_bal2,
    ):
        scoped_loc_mgr = MagicMock()
        scoped_loc_mgr.filter.return_value.values_list.return_value = []
        m_scoped_locs.return_value = scoped_loc_mgr
        cons_qs = m_cons.for_tenant.return_value
        cons_qs.filter.return_value = cons_qs
        cons_qs.annotate.return_value = cons_qs
        cons_qs.order_by.return_value = cons_qs

        list_consumables(
            tenant_id=tid,
            scope=dept1_scope,
            location_id=loc_d2.id,
            low_stock=True,
        )
        m_scoped_locs.assert_called_once_with(tenant_id=tid, scope=dept1_scope)
        scoped_loc_mgr.filter.assert_any_call(id=loc_d2.id)
        scoped_loc_mgr.filter.assert_any_call(is_active=True)
        m_bal2.for_tenant.return_value.filter.assert_called_once()


def test_research_project_scope_on_selector_view_and_stock_issue() -> None:
    """Linkable ResearchProjects enforce ScopeResolver across selector, view & ISSUE."""
    tid = generate_uuid7()
    c1, c2 = generate_uuid7(), generate_uuid7()
    d1, d2 = generate_uuid7(), generate_uuid7()
    owner_mid = generate_uuid7()
    other_mid = generate_uuid7()

    dept1_scope = _scope(
        ScopeLevel.DEPARTMENT, campus_ids=[str(c1)], dept_ids=[str(d1)]
    )
    owned_scope = _scope(
        ScopeLevel.OWNED_ONLY,
        campus_ids=[str(c1)],
        dept_ids=[str(d1)],
        member_id=owner_mid,
    )

    proj_d2 = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=c2,
        department_id=d2,
        principal_investigator_id=other_mid,
        created_by_membership_id=other_mid,
        project_code="RP-D2-01",
        title="Biology Assay",
        project_type="FACULTY_RESEARCH",
        status="IN_PROGRESS",
    )
    proj_owned = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=c1,
        department_id=d1,
        principal_investigator_id=owner_mid,
        created_by_membership_id=other_mid,
        project_code="RP-OWN-01",
        title="Owned Catalytic Project",
        project_type="FACULTY_RESEARCH",
        status="IN_PROGRESS",
    )

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.inventory.transaction.atomic", _noop_tx),
        patch("apps.researchops.selectors.ResearchProject.objects") as m_rp,
    ):
        qs = m_rp.for_tenant.return_value.filter.return_value
        qs.filter.return_value = qs
        qs.only.return_value.order_by.return_value = []

        # Passing an out-of-scope campus/dept query still narrows AFTER scope
        res = list_linkable_research_projects(
            tenant_id=tid,
            scope=dept1_scope,
            campus_id=c2,
            department_id=d2,
        )
        assert res == ()
        qs.filter.assert_any_call(department_id__in=(str(d1),))
        qs.filter.assert_any_call(campus_id=c2)
        qs.filter.assert_any_call(department_id=d2)

        # Out-of-scope project raises 403 before balance mutation in stock ISSUE
        qs.only.return_value.first.return_value = proj_d2
        with pytest.raises(PermissionDeniedDomainError, match="outside"):
            require_linkable_research_project(
                tenant_id=tid,
                project_id=proj_d2.id,
                scope=dept1_scope,
            )
        with pytest.raises(PermissionDeniedDomainError, match="outside"):
            record_stock_movement(
                tenant_id=tid,
                consumable_id=generate_uuid7(),
                location_id=generate_uuid7(),
                transaction_type=StockTransactionType.ISSUE,
                delta_quantity="-1.000",
                research_project_id=proj_d2.id,
                scope=dept1_scope,
                actor_user_id=generate_uuid7(),
                actor_membership_id=other_mid,
            )

        # OWNED_ONLY can link project where membership is PI
        qs.only.return_value.first.return_value = proj_owned
        summary = require_linkable_research_project(
            tenant_id=tid, project_id=proj_owned.id, scope=owned_scope
        )
        assert summary.project_code == "RP-OWN-01"

        # M4.1 compatibility: scope=None preserves get_research_project_summary path
        with patch(
            "apps.researchops.selectors.get_research_project_summary",
            return_value=summary,
        ) as m_get:
            assert (
                require_linkable_research_project(
                    tenant_id=tid, project_id=proj_owned.id
                )
                == summary
            )
            m_get.assert_called_once()

    # LinkableResearchProjectListView forwards request scope to selector
    factory = APIRequestFactory()
    req = factory.get("/api/v1/labops/inventory/linkable-projects/")
    bind_verified_request_context(
        req,
        tenant_id=tid,
        user=SimpleNamespace(
            id=generate_uuid7(),
            is_authenticated=True,
            status=UserStatus.ACTIVE,
            is_platform_admin=False,
            mfa_enabled=False,
        ),
        membership=dept1_scope.membership,
        mfa_verified=True,
    )
    drf_link_req = LinkableResearchProjectListView().initialize_request(req)
    drf_link_req.labops_scope = dept1_scope  # type: ignore[attr-defined]
    with patch(
        "apps.labops.views.list_linkable_research_projects", return_value=()
    ) as m_list:
        resp = LinkableResearchProjectListView().get(drf_link_req)
        assert resp.status_code == 200
        m_list.assert_called_once()
        assert m_list.call_args.kwargs["scope"] is dept1_scope


def test_inventory_permissions_and_tenant_catalog_scope() -> None:
    """Split adjust vs transact permissions and enforce TENANT scope for catalog."""
    factory = APIRequestFactory()
    tid, uid, mid = generate_uuid7(), generate_uuid7(), generate_uuid7()
    cid, did = generate_uuid7(), generate_uuid7()
    tech_perms = frozenset({"labops.inventory.view", "labops.inventory.transact"})
    mgr_perms = frozenset(
        {
            "labops.inventory.view",
            "labops.inventory.transact",
            "labops.inventory.adjust",
        }
    )

    def _drf_req(method: str, perms: frozenset[str]):  # noqa: ANN202
        raw = getattr(factory, method.lower())("/api/v1/labops/x/")
        bind_verified_request_context(
            raw,
            tenant_id=tid,
            user=SimpleNamespace(
                id=uid,
                is_authenticated=True,
                status=UserStatus.ACTIVE,
                is_platform_admin=False,
                mfa_enabled=False,
            ),
            membership=SimpleNamespace(
                id=mid,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=cid,
                primary_department_id=did,
                scoped_campus_ids=[],
                scoped_department_ids=[str(did)],
            ),
            mfa_verified=True,
        )
        return raw

    # lab_technician (.transact only) blocked on category/consumable/location writes
    for view_cls in (
        InventoryCategoryListCreateView,
        InventoryCategoryDetailView,
        InventoryLocationListCreateView,
        InventoryLocationDetailView,
        ConsumableListCreateView,
        ConsumableDetailView,
    ):
        v = view_cls()
        req = v.initialize_request(_drf_req("post", tech_perms))
        v.request = req
        with (
            patch(
                "apps.permissions.evaluator.evaluate_membership_rbac",
                return_value=SimpleNamespace(
                    permissions=tech_perms, requires_mfa=False
                ),
            ),
            pytest.raises(PermissionDeniedDomainError),
        ):
            v.get_permissions()[1].has_permission(req, v)
        mgr_req = v.initialize_request(_drf_req("post", mgr_perms))
        v.request = mgr_req
        with patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=SimpleNamespace(permissions=mgr_perms, requires_mfa=False),
        ):
            assert v.get_permissions()[1].has_permission(mgr_req, v) is True

    # lab_technician CAN submit adjustment request (.transact OR .adjust)
    adj_view = StockAdjustmentListCreateView()
    adj_req = adj_view.initialize_request(_drf_req("post", tech_perms))
    adj_view.request = adj_req
    with patch(
        "apps.permissions.evaluator.evaluate_membership_rbac",
        return_value=SimpleNamespace(permissions=tech_perms, requires_mfa=False),
    ):
        assert adj_view.get_permissions()[1].has_permission(adj_req, adj_view) is True

    # Catalog CRUD services strictly require ScopeLevel.TENANT even with .adjust
    dept_scope = _scope(
        ScopeLevel.DEPARTMENT, campus_ids=[str(cid)], dept_ids=[str(did)]
    )
    campus_scope = _scope(ScopeLevel.CAMPUS, campus_ids=[str(cid)])
    with _fake_tenant_ctx(tid):
        for bad_scope in (dept_scope, campus_scope):
            with pytest.raises(PermissionDeniedDomainError, match="TENANT"):
                create_inventory_category(
                    tenant_id=tid,
                    code="CAT1",
                    name="Restricted",
                    scope=bad_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(PermissionDeniedDomainError, match="TENANT"):
                update_inventory_category(
                    tenant_id=tid,
                    category_id=generate_uuid7(),
                    name="Renamed",
                    scope=bad_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(PermissionDeniedDomainError, match="TENANT"):
                delete_inventory_category(
                    tenant_id=tid,
                    category_id=generate_uuid7(),
                    scope=bad_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(PermissionDeniedDomainError, match="TENANT"):
                create_consumable(
                    tenant_id=tid,
                    category_id=generate_uuid7(),
                    sku="SKU-1",
                    name="Acetone",
                    scope=bad_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(PermissionDeniedDomainError, match="TENANT"):
                update_consumable(
                    tenant_id=tid,
                    consumable_id=generate_uuid7(),
                    name="Acetone New",
                    scope=bad_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        # InventoryLocation still permits DEPARTMENT/CAMPUS scope within authority
        with (
            patch("apps.labops.services.inventory.Campus.objects") as m_camp,
            patch("apps.labops.services.inventory.Department.objects") as m_dept,
            patch("apps.labops.services.inventory.InventoryLocation.objects") as m_loc,
            patch("apps.labops.services.inventory.transaction.atomic", _noop_tx),
            patch("apps.labops.services.inventory.AuditService.log_tenant_event"),
        ):
            m_camp.filter.return_value.first.return_value = SimpleNamespace(
                id=cid, is_active=True
            )
            m_dept.filter.return_value.first.return_value = SimpleNamespace(
                id=did, campus_id=cid, is_active=True
            )
            m_loc.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = (  # noqa: E501
                False
            )
            m_loc.create.return_value = _make_location(tid, cid, did, code="DEPT-S1")
            created_loc = create_inventory_location(
                tenant_id=tid,
                campus_id=cid,
                department_id=did,
                code="DEPT-S1",
                name="Dept Store",
                scope=dept_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert created_loc.code == "DEPT-S1"


def test_purchase_scope_parity_filters_and_invoice_locking() -> None:
    """PurchaseRecord list/detail parity, narrowing filters, and FileRecord locking."""
    tid = generate_uuid7()
    c1 = generate_uuid7()
    d1, d2 = generate_uuid7(), generate_uuid7()
    tenant_mgr_id = generate_uuid7()
    dept1_mgr_id = generate_uuid7()
    dept1_override_id = generate_uuid7()
    dept2_mgr_id = generate_uuid7()

    dept1_scope = _scope(
        ScopeLevel.DEPARTMENT,
        campus_ids=[str(c1)],
        dept_ids=[str(d1)],
        member_id=dept1_mgr_id,
    )
    owned_scope = _scope(ScopeLevel.OWNED_ONLY, member_id=dept1_mgr_id)

    m_tenant = SimpleNamespace(
        id=tenant_mgr_id,
        scope_level=ScopeLevel.TENANT,
        primary_campus_id=c1,
        primary_department_id=d1,
        scoped_campus_ids=[],
        scoped_department_ids=[],
    )
    m_d1_only = SimpleNamespace(
        id=dept1_mgr_id,
        scope_level=ScopeLevel.DEPARTMENT,
        primary_campus_id=c1,
        primary_department_id=d1,
        scoped_campus_ids=[],
        scoped_department_ids=[],
    )
    # Override replaces primary_department_id per ScopeResolver precedence
    m_d2_override = SimpleNamespace(
        id=dept1_override_id,
        scope_level=ScopeLevel.DEPARTMENT,
        primary_campus_id=c1,
        primary_department_id=d1,
        scoped_campus_ids=[],
        scoped_department_ids=[str(d2)],
    )
    m_d2_only = SimpleNamespace(
        id=dept2_mgr_id,
        scope_level=ScopeLevel.DEPARTMENT,
        primary_campus_id=c1,
        primary_department_id=d2,
        scoped_campus_ids=[],
        scoped_department_ids=[],
    )

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.selectors.Department.objects") as m_dept,
        patch("apps.labops.selectors.Membership.objects") as m_mem,
    ):
        m_dept.for_tenant.return_value.values_list.return_value = [
            (d1, c1),
            (d2, c1),
        ]
        m_mem.filter.return_value.only.return_value = [
            m_tenant,
            m_d1_only,
            m_d2_override,
            m_d2_only,
        ]
        matched = resolve_unreceived_purchase_recorder_ids(
            tenant_id=tid, scope=dept1_scope
        )
        assert matched == {dept1_mgr_id}

    # Unreceived PO recorded by TENANT admin (primary_department_id=d1) is hidden
    unreceived_tenant_po = PurchaseRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        supplier_id=generate_uuid7(),
        consumable_id=generate_uuid7(),
        purchase_date=date(2026, 12, 3),
        quantity=Decimal("2.000"),
        total_cost_paise=1000,
        recorded_by_membership_id=tenant_mgr_id,
    )
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.documents.StockTransaction.objects") as m_tx,
        patch(
            "apps.labops.services.documents.resolve_unreceived_purchase_recorder_ids",
            return_value={dept1_mgr_id},
        ),
    ):
        m_tx.for_tenant.return_value.filter.return_value.values_list.return_value = []
        assert (
            purchase_allowed_in_scope(
                tenant_id=tid, purchase=unreceived_tenant_po, scope=dept1_scope
            )
            is False
        )

    # Received PO into d2 store is hidden from d1 even if recorded_by == dept1_mgr_id
    received_d2_po = PurchaseRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        supplier_id=generate_uuid7(),
        consumable_id=generate_uuid7(),
        purchase_date=date(2026, 12, 3),
        quantity=Decimal("2.000"),
        total_cost_paise=1000,
        recorded_by_membership_id=dept1_mgr_id,
    )
    loc_d1 = _make_location(tid, c1, d1, code="D1-S1")
    loc_d2 = _make_location(tid, c1, d2, code="D2-S1")
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.documents.StockTransaction.objects") as m_tx,
        patch("apps.labops.services.documents.InventoryLocation.objects") as m_loc,
    ):
        m_tx.for_tenant.return_value.filter.return_value.values_list.return_value = [
            loc_d2.id
        ]
        m_loc.for_tenant.return_value.filter.return_value.only.return_value = [loc_d2]
        assert (
            purchase_allowed_in_scope(
                tenant_id=tid, purchase=received_d2_po, scope=dept1_scope
            )
            is False
        )

        # Partial receipt into BOTH d1 and d2 stores must still hide PO from d1
        m_tx.for_tenant.return_value.filter.return_value.values_list.return_value = [
            loc_d1.id,
            loc_d2.id,
        ]
        m_loc.for_tenant.return_value.filter.return_value.only.return_value = [
            loc_d1,
            loc_d2,
        ]
        assert (
            purchase_allowed_in_scope(
                tenant_id=tid, purchase=received_d2_po, scope=dept1_scope
            )
            is False
        )

    # OWNED_ONLY queryset includes assets created_by_membership_id == caller
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.selectors.PurchaseRecord.objects") as m_po,
        patch("apps.labops.selectors.Asset.objects") as m_ast,
    ):
        m_ast.for_tenant.return_value.filter.return_value.values_list.return_value = [
            generate_uuid7()
        ]
        _scoped_purchase_records_queryset(tenant_id=tid, scope=owned_scope)
        m_ast.for_tenant.return_value.filter.assert_called_once_with(
            created_by_membership_id=dept1_mgr_id
        )
        m_po.for_tenant.return_value.filter.assert_called_once()

    # Generic /documents/upload-url/ blocks OWNED_ONLY on purchase_invoices
    with pytest.raises(PermissionDeniedDomainError, match="purchase invoices"):
        authorize_labops_document_access(
            DocumentAuthorizationContext(
                tenant_id=tid,
                module=DocumentModule.LABOPS,
                resource_type="purchase_invoices",
                resource_id=None,
                caller_membership_id=dept1_mgr_id,
                caller_scope=owned_scope,
                write=True,
                caller_permissions=frozenset({"labops.suppliers.manage"}),
            )
        )

    # PurchaseRecordListCreateView.get forwards campus_id & department_id filters
    factory = APIRequestFactory()
    req = factory.get(
        f"/api/v1/labops/purchase-records/?campus_id={c1}&department_id={d1}"
    )
    bind_verified_request_context(
        req,
        tenant_id=tid,
        user=SimpleNamespace(
            id=generate_uuid7(),
            is_authenticated=True,
            status=UserStatus.ACTIVE,
            is_platform_admin=False,
            mfa_enabled=False,
        ),
        membership=dept1_scope.membership,
        mfa_verified=True,
    )
    drf_req = PurchaseRecordListCreateView().initialize_request(req)
    drf_req.labops_scope = dept1_scope  # type: ignore[attr-defined]
    with patch("apps.labops.views.list_purchase_records", return_value=[]) as m_lp:
        v = PurchaseRecordListCreateView()
        v.paginate_queryset = MagicMock(return_value=None)  # type: ignore[method-assign]
        resp = v.get(drf_req)
        assert resp.status_code == 200
        assert m_lp.call_args.kwargs["campus_id"] == c1
        assert m_lp.call_args.kwargs["department_id"] == d1

    # Selector list_purchase_records narrows by campus_id & department_id after scope
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.selectors._scoped_purchase_records_queryset") as m_scoped_po,
        patch("apps.labops.selectors.Asset.objects") as m_ast,
        patch("apps.labops.selectors.InventoryLocation.objects") as m_loc,
        patch("apps.labops.selectors.StockTransaction.objects") as m_stx,
        patch(
            "apps.labops.selectors.resolve_unreceived_purchase_recorder_ids",
            return_value={dept1_mgr_id},
        ) as m_rec,
    ):
        po_qs = MagicMock()
        po_qs.filter.return_value = po_qs
        po_qs.order_by.return_value = po_qs
        m_scoped_po.return_value = po_qs
        m_ast.for_tenant.return_value.filter.return_value.filter.return_value.values_list.return_value = (  # noqa: E501
            []
        )
        m_loc.for_tenant.return_value.filter.return_value.filter.return_value.values_list.return_value = (  # noqa: E501
            []
        )
        m_stx.for_tenant.return_value.filter.return_value.values_list.return_value = []
        list_purchase_records(
            tenant_id=tid, scope=dept1_scope, campus_id=c1, department_id=d1
        )
        m_rec.assert_called_once_with(
            tenant_id=tid, scope=dept1_scope, campus_id=c1, department_id=d1
        )
        po_qs.filter.assert_called_once()

    # create_purchase_record & attach_purchase_invoice lock FileRecord
    file_rec = FileRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        module=DocumentModule.LABOPS,
        s3_key="t/inv.pdf",
        original_filename="inv.pdf",
        mime_type="application/pdf",
        size_bytes=512,
        upload_status=FileUploadStatus.AVAILABLE,
        uploaded_by_membership_id=dept1_mgr_id,
        created_at=datetime(2026, 12, 3, 12, 0, tzinfo=UTC),
    )
    sup = Supplier(id=generate_uuid7(), tenant_id=tid, name="Merck", is_active=True)
    cons = _make_consumable(tid)
    po = PurchaseRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        supplier_id=sup.id,
        consumable_id=cons.id,
        purchase_date=date(2026, 12, 3),
        quantity=Decimal("2.000"),
        total_cost_paise=1000,
        recorded_by_membership_id=dept1_mgr_id,
    )
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.procurement.transaction.atomic", _noop_tx),
        patch("apps.labops.services.procurement.Supplier.objects") as m_sup,
        patch("apps.labops.services.procurement.Consumable.objects") as m_con,
        patch("apps.labops.services.procurement.PurchaseRecord.objects") as m_po,
        patch("apps.labops.services.procurement.AuditService.log_tenant_event"),
        patch("apps.labops.services.documents.FileRecord.objects") as m_fr,
        patch("apps.labops.services.documents.AssetDocument.objects") as m_ad,
        patch("apps.labops.services.documents.MaintenanceAttachment.objects") as m_ma,
        patch("apps.labops.services.documents.CalibrationRecord.objects") as m_cal,
        patch("apps.labops.services.documents.ImportJob.objects") as m_imp,
    ):
        m_sup.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            sup
        )
        m_con.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            cons
        )
        m_po.create.return_value = po
        m_po.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            po
        )
        m_fr.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            file_rec
        )
        m_ad.for_tenant.return_value.filter.return_value.exists.return_value = False
        m_ma.for_tenant.return_value.filter.return_value.exists.return_value = False
        m_cal.for_tenant.return_value.filter.return_value.exists.return_value = False
        m_po.for_tenant.return_value.filter.return_value.exists.return_value = False
        m_po.for_tenant.return_value.filter.return_value.exclude.return_value.exists.return_value = (  # noqa: E501
            False
        )
        m_imp.for_tenant.return_value.filter.return_value.exists.return_value = False
        m_imp.for_tenant.return_value.filter.return_value.exclude.return_value.exists.return_value = (  # noqa: E501
            False
        )

        res = create_purchase_record(
            tenant_id=tid,
            supplier_id=sup.id,
            consumable_id=cons.id,
            purchase_date=date(2026, 12, 3),
            quantity="2.000",
            total_cost_paise=1000,
            invoice_file_id=file_rec.id,
            scope=dept1_scope,
            actor_user_id=generate_uuid7(),
            actor_membership_id=dept1_mgr_id,
        )
        assert res.purchase.id == po.id
        with (
            patch(
                "apps.labops.services.procurement.purchase_allowed_in_scope",
                return_value=True,
            ),
            patch.object(PurchaseRecord, "save"),
        ):
            attach_purchase_invoice(
                tenant_id=tid,
                purchase_id=po.id,
                file_record_id=file_rec.id,
                scope=dept1_scope,
                actor_user_id=generate_uuid7(),
                actor_membership_id=dept1_mgr_id,
            )
        assert m_fr.for_tenant.return_value.select_for_update.call_count == 2


def test_update_inventory_location_blocks_reassignment_with_history() -> None:
    """Block org reassignment when store has history while allowing metadata edits."""
    tid, uid, mid = generate_uuid7(), generate_uuid7(), generate_uuid7()
    c1 = generate_uuid7()
    d1, d2 = generate_uuid7(), generate_uuid7()
    l1, l2 = generate_uuid7(), generate_uuid7()
    tenant_scope = _scope(ScopeLevel.TENANT)

    def _fresh_loc() -> InventoryLocation:
        return InventoryLocation(
            id=generate_uuid7(),
            tenant_id=tid,
            campus_id=c1,
            department_id=d1,
            laboratory_id=l1,
            code="CHEM-01",
            name="Chemistry Store 1",
            is_active=True,
        )

    def _org_side_effects():  # noqa: ANN202
        def _dept_filter(*_a: object, **kw: object) -> MagicMock:
            m = MagicMock()
            did_arg = kw.get("id")
            if did_arg in {d1, d2}:
                m.first.return_value = SimpleNamespace(
                    id=did_arg, campus_id=c1, is_active=True
                )
            else:
                m.first.return_value = None
            return m

        def _lab_filter(*_a: object, **kw: object) -> MagicMock:
            m = MagicMock()
            lid_arg = kw.get("id")
            if lid_arg in {l1, l2}:
                m.first.return_value = SimpleNamespace(
                    id=lid_arg, campus_id=c1, department_id=d1
                )
            else:
                m.first.return_value = None
            return m

        return _dept_filter, _lab_filter

    dept_filter_fn, lab_filter_fn = _org_side_effects()

    # 1. Location with NO history can be reassigned within valid org hierarchy
    loc_clean = _fresh_loc()
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.inventory.transaction.atomic", _noop_tx),
        patch("apps.labops.services.inventory.InventoryLocation.objects") as m_loc,
        patch("apps.labops.services.inventory.Campus.objects") as m_camp,
        patch("apps.labops.services.inventory.Department.objects") as m_dept,
        patch("apps.labops.services.inventory.Laboratory.objects") as m_lab,
        patch("apps.labops.services.inventory.InventoryBalance.objects") as m_bal,
        patch("apps.labops.services.inventory.StockTransaction.objects") as m_stx,
        patch("apps.labops.services.inventory.StockAdjustment.objects") as m_adj,
        patch("apps.labops.services.inventory.AuditService.log_tenant_event"),
        patch.object(loc_clean, "full_clean"),
        patch.object(loc_clean, "save") as m_save_clean,
    ):
        m_loc.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            loc_clean
        )
        m_camp.filter.return_value.first.return_value = SimpleNamespace(id=c1)
        m_dept.filter.side_effect = dept_filter_fn
        m_lab.for_tenant.return_value.filter.side_effect = lab_filter_fn
        m_bal.for_tenant.return_value.filter.return_value.exists.return_value = False
        m_stx.for_tenant.return_value.filter.return_value.exists.return_value = False
        m_adj.for_tenant.return_value.filter.return_value.exists.return_value = False

        updated = update_inventory_location(
            tenant_id=tid,
            location_id=loc_clean.id,
            department_id=d2,
            clear_laboratory=True,
            scope=tenant_scope,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert updated.department_id == d2
        assert updated.laboratory_id is None
        m_loc.for_tenant.return_value.select_for_update.assert_called_once()
        m_save_clean.assert_called_once()

    # 2-4 & 7. Each history table blocks reassignment & keeps associations intact
    history_cases = (
        (
            "balance",
            {"bal": True, "tx": False, "adj": False},
            {"department_id": d2, "clear_laboratory": True},
        ),
        (
            "transaction",
            {"bal": False, "tx": True, "adj": False},
            {"laboratory_id": l2},
        ),
        (
            "adjustment",
            {"bal": False, "tx": False, "adj": True},
            {"clear_laboratory": True},
        ),
    )
    for _label, flags, kwargs in history_cases:
        loc_hist = _fresh_loc()
        with (
            _fake_tenant_ctx(tid),
            patch("apps.labops.services.inventory.transaction.atomic", _noop_tx),
            patch("apps.labops.services.inventory.InventoryLocation.objects") as m_loc,
            patch("apps.labops.services.inventory.Campus.objects") as m_camp,
            patch("apps.labops.services.inventory.Department.objects") as m_dept,
            patch("apps.labops.services.inventory.Laboratory.objects") as m_lab,
            patch("apps.labops.services.inventory.InventoryBalance.objects") as m_bal,
            patch("apps.labops.services.inventory.StockTransaction.objects") as m_stx,
            patch("apps.labops.services.inventory.StockAdjustment.objects") as m_adj,
            patch.object(loc_hist, "save") as m_save_hist,
        ):
            m_loc.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                loc_hist
            )
            m_camp.filter.return_value.first.return_value = SimpleNamespace(id=c1)
            m_dept.filter.side_effect = dept_filter_fn
            m_lab.for_tenant.return_value.filter.side_effect = lab_filter_fn
            m_bal.for_tenant.return_value.filter.return_value.exists.return_value = (
                flags["bal"]
            )
            m_stx.for_tenant.return_value.filter.return_value.exists.return_value = (
                flags["tx"]
            )
            m_adj.for_tenant.return_value.filter.return_value.exists.return_value = (
                flags["adj"]
            )
            with pytest.raises(InvalidStateTransitionError, match="stock history"):
                update_inventory_location(
                    tenant_id=tid,
                    location_id=loc_hist.id,
                    scope=tenant_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    **kwargs,  # type: ignore[arg-type]
                )
            assert loc_hist.department_id == d1
            assert loc_hist.laboratory_id == l1
            m_save_hist.assert_not_called()

    # 5 & 6. Location WITH history can still update name & deactivate
    loc_meta = _fresh_loc()
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.inventory.transaction.atomic", _noop_tx),
        patch("apps.labops.services.inventory.InventoryLocation.objects") as m_loc,
        patch("apps.labops.services.inventory.Campus.objects") as m_camp,
        patch("apps.labops.services.inventory.Department.objects") as m_dept,
        patch("apps.labops.services.inventory.Laboratory.objects") as m_lab,
        patch("apps.labops.services.inventory.InventoryBalance.objects") as m_bal,
        patch("apps.labops.services.inventory.StockTransaction.objects") as m_stx,
        patch("apps.labops.services.inventory.StockAdjustment.objects") as m_adj,
        patch("apps.labops.services.inventory.AuditService.log_tenant_event"),
        patch.object(loc_meta, "full_clean"),
        patch.object(loc_meta, "save") as m_save_meta,
    ):
        m_loc.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            loc_meta
        )
        m_camp.filter.return_value.first.return_value = SimpleNamespace(id=c1)
        m_dept.filter.side_effect = dept_filter_fn
        m_lab.for_tenant.return_value.filter.side_effect = lab_filter_fn
        m_bal.for_tenant.return_value.filter.return_value.exists.return_value = True
        m_stx.for_tenant.return_value.filter.return_value.exists.return_value = True
        m_adj.for_tenant.return_value.filter.return_value.exists.return_value = True

        renamed = update_inventory_location(
            tenant_id=tid,
            location_id=loc_meta.id,
            department_id=d1,
            laboratory_id=l1,
            name="Archived Solvent Cabinet",
            is_active=False,
            scope=tenant_scope,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert renamed.name == "Archived Solvent Cabinet"
        assert renamed.is_active is False
        assert renamed.department_id == d1
        assert renamed.laboratory_id == l1
        m_save_meta.assert_called_once()


def test_create_purchase_record_strict_integer_cost_validation() -> None:
    """Enforce genuine non-negative integer contract for total_cost_paise."""
    tid, uid, mid = generate_uuid7(), generate_uuid7(), generate_uuid7()
    sup_id, cons_id, loc_id = generate_uuid7(), generate_uuid7(), generate_uuid7()
    did = generate_uuid7()
    scope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did)], member_id=mid)
    sup = Supplier(id=sup_id, tenant_id=tid, name="Sigma", is_active=True)
    cons = _make_consumable(tid)
    cons.id = cons_id

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.procurement.transaction.atomic", _noop_tx),
        patch("apps.labops.services.procurement.Supplier.objects") as m_sup,
        patch("apps.labops.services.procurement.Consumable.objects") as m_cons,
        patch("apps.labops.services.procurement.PurchaseRecord.objects") as m_po,
        patch("apps.labops.services.procurement.record_stock_movement") as m_move,
        patch("apps.labops.services.procurement.AuditService.log_tenant_event"),
    ):
        m_sup.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            sup
        )
        m_cons.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            cons
        )
        m_po.create.side_effect = lambda **kw: PurchaseRecord(id=generate_uuid7(), **kw)

        # 1 & 2. Zero and positive integers accepted
        res_zero = create_purchase_record(
            tenant_id=tid,
            supplier_id=sup_id,
            consumable_id=cons_id,
            purchase_date=date(2026, 12, 3),
            quantity="1.000",
            total_cost_paise=0,
            scope=scope,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert res_zero.purchase.total_cost_paise == 0

        res_pos = create_purchase_record(
            tenant_id=tid,
            supplier_id=sup_id,
            consumable_id=cons_id,
            purchase_date=date(2026, 12, 3),
            quantity="1.000",
            total_cost_paise=1250,
            scope=scope,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert res_pos.purchase.total_cost_paise == 1250

        m_po.create.reset_mock()
        m_move.reset_mock()

        # 3-9. All negative ints, booleans, floats (fractional & whole), Decimals
        # (fractional & whole), NaN/Inf, and strings rejected before DB writes
        invalid_costs: tuple[object, ...] = (
            -1,
            -100,
            True,
            False,
            1250.75,
            -0.5,
            0.0,
            1250.0,
            Decimal("1250.75"),
            Decimal("-0.5"),
            Decimal("0"),
            Decimal("1250"),
            Decimal("1250.00"),
            float("nan"),
            float("inf"),
            float("-inf"),
            Decimal("NaN"),
            Decimal("Infinity"),
            Decimal("-Infinity"),
            "1250.75",
            "1250",
            "",
        )
        for bad_cost in invalid_costs:
            with pytest.raises(ValidationDomainError):
                create_purchase_record(
                    tenant_id=tid,
                    supplier_id=sup_id,
                    consumable_id=cons_id,
                    location_id=loc_id,
                    purchase_date=date(2026, 12, 3),
                    quantity="1.000",
                    total_cost_paise=bad_cost,  # type: ignore[arg-type]
                    scope=scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
        m_po.create.assert_not_called()
        m_move.assert_not_called()


def test_purchase_record_serializer_and_api_strict_cost_validation() -> None:
    """Reject fractional, float, bool, negative & string costs at serializer/API."""
    tid, uid, mid = generate_uuid7(), generate_uuid7(), generate_uuid7()
    sup_id, cons_id, loc_id = generate_uuid7(), generate_uuid7(), generate_uuid7()
    did = generate_uuid7()
    base_payload = {
        "supplier_id": str(sup_id),
        "consumable_id": str(cons_id),
        "location_id": str(loc_id),
        "purchase_date": "2026-12-03",
        "quantity": "2.000",
    }

    # Direct serializer checks
    for valid_cost in (1250, 0):
        ser = PurchaseRecordCreateSerializer(
            data={**base_payload, "total_cost_paise": valid_cost}
        )
        assert ser.is_valid(raise_exception=True)
        parsed_cost = ser.validated_data["total_cost_paise"]
        assert parsed_cost == valid_cost
        assert type(parsed_cost) is int

    for bad_cost in (1250.75, 1250.0, True, False, "1250", "1250.75"):
        ser = PurchaseRecordCreateSerializer(
            data={**base_payload, "total_cost_paise": bad_cost}
        )
        assert ser.is_valid() is False
        assert "total_cost_paise" in ser.errors

    neg_ser = PurchaseRecordCreateSerializer(
        data={**base_payload, "total_cost_paise": -1}
    )
    with pytest.raises(ValidationDomainError, match="cannot be negative"):
        neg_ser.is_valid(raise_exception=True)

    # Full DRF view + JSONParser dispatch verification (HTTP 201 vs HTTP 400)
    factory = APIRequestFactory()
    view_callable = PurchaseRecordListCreateView.as_view()
    sup = Supplier(id=sup_id, tenant_id=tid, name="Sigma", is_active=True)
    cons = _make_consumable(tid)
    cons.id = cons_id
    loc = _make_location(tid, generate_uuid7(), did, code="CHEM-S1")
    loc.id = loc_id
    sup_perms = frozenset({"labops.inventory.view", "labops.suppliers.manage"})

    def _authed_post(body: dict[str, object], *, idem_key: str | None = None):  # noqa: ANN202
        extra_headers = (
            {"HTTP_IDEMPOTENCY_KEY": idem_key or f"cost-val-{generate_uuid7()}"}
            if idem_key != ""
            else {}
        )
        raw = factory.post(
            "/api/v1/labops/purchase-records/",
            json.dumps(body),
            content_type="application/json",
            **extra_headers,
        )
        user = SimpleNamespace(
            id=uid,
            is_authenticated=True,
            status=UserStatus.ACTIVE,
            is_platform_admin=False,
            mfa_enabled=False,
        )
        membership = SimpleNamespace(
            id=mid,
            status=MembershipStatus.ACTIVE,
            scope_level=ScopeLevel.DEPARTMENT,
            primary_campus_id=loc.campus_id,
            primary_department_id=did,
            scoped_campus_ids=[],
            scoped_department_ids=[str(did)],
        )
        bind_verified_request_context(
            raw,
            tenant_id=tid,
            user=user,
            membership=membership,
            mfa_verified=True,
        )
        force_authenticate(raw, user=user)  # type: ignore[arg-type]
        return raw

    with (
        _fake_tenant_ctx(tid),
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=SimpleNamespace(permissions=sup_perms, requires_mfa=False),
        ),
        patch(
            "apps.permissions.org_views.resolve_subscription_state",
            return_value=SimpleNamespace(is_write_restricted=False),
        ),
        patch(
            "apps.subscriptions.guards.resolve_subscription_state",
            return_value=SimpleNamespace(is_write_restricted=False),
        ),
        patch(
            "apps.labops.views.execute_idempotent_operation",
            side_effect=lambda *, handler, **kw: (*handler(), False),
        ),
        patch("apps.labops.services.procurement.transaction.atomic", _noop_tx),
        patch("apps.labops.services.procurement.Supplier.objects") as m_sup,
        patch("apps.labops.services.procurement.Consumable.objects") as m_cons,
        patch("apps.labops.services.procurement.PurchaseRecord.objects") as m_po,
        patch("apps.labops.services.procurement.record_stock_movement") as m_move,
        patch("apps.labops.services.procurement.AuditService.log_tenant_event"),
        patch(
            "apps.labops.views.build_purchase_record_context",
            return_value={
                "suppliers": {sup_id: sup},
                "consumables": {cons_id: cons},
                "assets": {},
                "files": {},
                "memberships": {},
                "linked_transactions_by_purchase": {},
                "received_quantities": {},
                "locations": {},
            },
        ),
    ):
        m_sup.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            sup
        )
        m_cons.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            cons
        )
        m_po.create.side_effect = lambda **kw: PurchaseRecord(
            id=generate_uuid7(),
            created_at=datetime(2026, 12, 3, 12, 0, tzinfo=UTC),
            **kw,
        )
        m_move.return_value = SimpleNamespace(
            transaction=SimpleNamespace(id=generate_uuid7())
        )

        for ok_cost in (1250, 0):
            resp = view_callable(
                _authed_post({**base_payload, "total_cost_paise": ok_cost})
            )
            assert resp.status_code == 201
            assert resp.data["total_cost_paise"] == ok_cost

        m_po.create.reset_mock()
        m_move.reset_mock()

        for bad_api_cost in (1250.75, 1250.0, -1, True, False, "1250"):
            resp_bad = view_callable(
                _authed_post({**base_payload, "total_cost_paise": bad_api_cost})
            )
            assert resp_bad.status_code == 400

        m_po.create.assert_not_called()
        m_move.assert_not_called()


def test_inventory_catalog_and_location_crud_validations() -> None:
    """Cover category, consumable & location update/delete checks & conflicts."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    other_did = generate_uuid7()

    tenant_scope = _scope(ScopeLevel.TENANT, member_id=mid)
    dept_scope = _scope(
        ScopeLevel.DEPARTMENT,
        campus_ids=[str(cid)],
        dept_ids=[str(did)],
        member_id=mid,
    )
    other_dept_scope = _scope(
        ScopeLevel.DEPARTMENT,
        campus_ids=[str(cid)],
        dept_ids=[str(other_did)],
        member_id=mid,
    )

    cat = InventoryCategory(
        id=generate_uuid7(),
        tenant_id=tid,
        code="SOLV",
        name="Solvents",
        is_active=True,
    )
    cat.full_clean = MagicMock()  # type: ignore[method-assign]
    cat.save = MagicMock()  # type: ignore[method-assign]
    cat.delete = MagicMock()  # type: ignore[method-assign]

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.inventory.transaction.atomic", _noop_tx),
        patch("apps.labops.services.inventory.InventoryCategory.objects") as m_cat,
        patch("apps.labops.services.inventory.Consumable.objects") as m_cons,
        patch(
            "apps.labops.services.inventory.AuditService.log_tenant_event"
        ) as m_audit,
    ):
        cat_locked = m_cat.for_tenant.return_value.select_for_update.return_value
        cat_locked.filter.return_value.first.return_value = None
        with pytest.raises(ResourceNotFoundDomainError, match="category"):
            update_inventory_category(
                tenant_id=tid,
                category_id=cat.id,
                name="Renamed",
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        cat_locked.filter.return_value.first.return_value = cat
        dup_q = m_cat.for_tenant.return_value.filter.return_value
        dup_q.exclude.return_value.exists.return_value = True
        with pytest.raises(DuplicateResourceError, match="already exists"):
            update_inventory_category(
                tenant_id=tid,
                category_id=cat.id,
                code="acids",
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        dup_q.exclude.return_value.exists.return_value = False
        updated_cat = update_inventory_category(
            tenant_id=tid,
            category_id=cat.id,
            code="acids",
            name="Mineral Acids",
            is_active=False,
            scope=tenant_scope,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert updated_cat.code == "ACIDS"
        assert updated_cat.name == "Mineral Acids"
        assert updated_cat.is_active is False
        assert m_audit.call_args.kwargs["action"] == "labops.inventory_category_updated"

        # delete_inventory_category: 404, 409 referenced, and 204 unused
        cat_locked.filter.return_value.first.return_value = None
        with pytest.raises(ResourceNotFoundDomainError):
            delete_inventory_category(
                tenant_id=tid,
                category_id=cat.id,
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        cat_locked.filter.return_value.first.return_value = cat
        m_cons.for_tenant.return_value.filter.return_value.exists.return_value = True
        with pytest.raises(InvalidStateTransitionError, match="referenced"):
            delete_inventory_category(
                tenant_id=tid,
                category_id=cat.id,
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        m_cons.for_tenant.return_value.filter.return_value.exists.return_value = False
        delete_inventory_category(
            tenant_id=tid,
            category_id=cat.id,
            scope=tenant_scope,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        cat.delete.assert_called_once()
        assert m_audit.call_args.kwargs["action"] == "labops.inventory_category_deleted"

    # update_consumable paths: 404, optimistic lock 409, inactive cat, dup SKU, happy
    ts_now = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
    consumable = _make_consumable(tid)
    consumable.updated_at = ts_now
    consumable.full_clean = MagicMock()  # type: ignore[method-assign]
    consumable.save = MagicMock()  # type: ignore[method-assign]
    inactive_cat = InventoryCategory(
        id=generate_uuid7(),
        tenant_id=tid,
        code="OLD",
        name="Inactive",
        is_active=False,
    )
    active_cat = InventoryCategory(
        id=generate_uuid7(),
        tenant_id=tid,
        code="NEW",
        name="New Cat",
        is_active=True,
    )

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.inventory.transaction.atomic", _noop_tx),
        patch("apps.labops.services.inventory.Consumable.objects") as m_cons,
        patch("apps.labops.services.inventory.InventoryCategory.objects") as m_cat,
        patch(
            "apps.labops.services.inventory.AuditService.log_tenant_event"
        ) as m_audit,
    ):
        cons_locked = m_cons.for_tenant.return_value.select_for_update.return_value
        cons_locked.filter.return_value.first.return_value = None
        with pytest.raises(ResourceNotFoundDomainError, match="Consumable"):
            update_consumable(
                tenant_id=tid,
                consumable_id=consumable.id,
                name="X",
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        cons_locked.filter.return_value.first.return_value = consumable
        with pytest.raises(ConcurrentModificationError):
            update_consumable(
                tenant_id=tid,
                consumable_id=consumable.id,
                expected_updated_at=datetime(2026, 12, 3, 11, 59, tzinfo=UTC),
                name="Stale",
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        cat_upd_locked = m_cat.for_tenant.return_value.select_for_update.return_value
        cat_upd_locked.filter.return_value.first.return_value = None
        with pytest.raises(ResourceNotFoundDomainError, match="category"):
            update_consumable(
                tenant_id=tid,
                consumable_id=consumable.id,
                category_id=active_cat.id,
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        cat_upd_locked.filter.return_value.first.return_value = inactive_cat
        with pytest.raises(ValidationDomainError, match="inactive"):
            update_consumable(
                tenant_id=tid,
                consumable_id=consumable.id,
                category_id=inactive_cat.id,
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        cat_upd_locked.filter.return_value.first.return_value = active_cat
        sku_dup = m_cons.for_tenant.return_value.filter.return_value
        sku_dup.exclude.return_value.exists.return_value = True
        with pytest.raises(DuplicateResourceError, match="SKU"):
            update_consumable(
                tenant_id=tid,
                consumable_id=consumable.id,
                sku="rg-dup",
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        sku_dup.exclude.return_value.exists.return_value = False
        saved_cons = update_consumable(
            tenant_id=tid,
            consumable_id=consumable.id,
            expected_updated_at=ts_now,
            category_id=active_cat.id,
            sku="rg-meoh-99",
            name="Methanol AR",
            unit_of_measure="ml",
            minimum_threshold="10.5",
            description="  HPLC solvent  ",
            is_active=False,
            scope=tenant_scope,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert saved_cons.sku == "RG-MEOH-99"
        assert saved_cons.unit_of_measure == "ML"
        assert saved_cons.minimum_threshold == Decimal("10.500")
        assert saved_cons.description == "HPLC solvent"
        assert saved_cons.is_active is False
        assert m_audit.call_args.kwargs["action"] == "labops.consumable_updated"

    # delete_inventory_location paths: 404, 403 out-of-scope, 409 history, 204
    loc = _make_location(tid, cid, did)
    loc.delete = MagicMock()  # type: ignore[method-assign]
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.inventory.transaction.atomic", _noop_tx),
        patch("apps.labops.services.inventory.InventoryLocation.objects") as m_loc,
        patch("apps.labops.services.inventory._location_has_stock_history") as m_hist,
        patch(
            "apps.labops.services.inventory.AuditService.log_tenant_event"
        ) as m_audit,
    ):
        loc_locked = m_loc.for_tenant.return_value.select_for_update.return_value
        loc_locked.filter.return_value.first.return_value = None
        with pytest.raises(ResourceNotFoundDomainError, match="location"):
            delete_inventory_location(
                tenant_id=tid,
                location_id=loc.id,
                scope=dept_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        loc_locked.filter.return_value.first.return_value = loc
        with pytest.raises(PermissionDeniedDomainError):
            delete_inventory_location(
                tenant_id=tid,
                location_id=loc.id,
                scope=other_dept_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        m_hist.return_value = True
        with pytest.raises(InvalidStateTransitionError, match="history"):
            delete_inventory_location(
                tenant_id=tid,
                location_id=loc.id,
                scope=dept_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        m_hist.return_value = False
        delete_inventory_location(
            tenant_id=tid,
            location_id=loc.id,
            scope=dept_scope,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        loc.delete.assert_called_once()
        assert m_audit.call_args.kwargs["action"] == "labops.inventory_location_deleted"


def test_resolve_low_stock_recipients_department_and_central_store_branches() -> None:
    """Verify dept delegation vs central campus store recipient filtering."""
    tid = generate_uuid7()
    c1, c2 = generate_uuid7(), generate_uuid7()
    d1, lab_id = generate_uuid7(), generate_uuid7()
    incharge_id = generate_uuid7()
    tenant_mgr_id = generate_uuid7()
    c1_mgr_id = generate_uuid7()
    c2_mgr_id = generate_uuid7()
    d1_mgr_id = generate_uuid7()

    dept_loc = _make_location(tid, c1, d1, code="DEPT-L")
    dept_loc.laboratory_id = lab_id

    central_loc = _make_location(tid, c1, None, code="CENT-L")
    central_loc.laboratory_id = lab_id

    members = [
        SimpleNamespace(
            id=incharge_id,
            scope_level=ScopeLevel.DEPARTMENT,
            primary_campus_id=c1,
            primary_department_id=d1,
            scoped_campus_ids=[],
            scoped_department_ids=[],
        ),
        SimpleNamespace(
            id=tenant_mgr_id,
            scope_level=ScopeLevel.TENANT,
            primary_campus_id=None,
            primary_department_id=None,
            scoped_campus_ids=[],
            scoped_department_ids=[],
        ),
        SimpleNamespace(
            id=c1_mgr_id,
            scope_level=ScopeLevel.CAMPUS,
            primary_campus_id=c1,
            primary_department_id=None,
            scoped_campus_ids=[],
            scoped_department_ids=[],
        ),
        SimpleNamespace(
            id=c2_mgr_id,
            scope_level=ScopeLevel.CAMPUS,
            primary_campus_id=c2,
            primary_department_id=None,
            scoped_campus_ids=[],
            scoped_department_ids=[],
        ),
        SimpleNamespace(
            id=d1_mgr_id,
            scope_level=ScopeLevel.DEPARTMENT,
            primary_campus_id=c1,
            primary_department_id=d1,
            scoped_campus_ids=[],
            scoped_department_ids=[],
        ),
    ]

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.inventory.Laboratory.objects") as m_lab,
        patch(
            "apps.labops.services.inventory.resolve_scoped_lab_recipients",
            return_value=[incharge_id],
        ) as m_dept_rec,
        patch("apps.labops.services.inventory.Membership.objects") as m_mem,
        patch(
            "apps.labops.services.inventory.resolve_members_with_any_permission",
            return_value={tenant_mgr_id, c1_mgr_id, c2_mgr_id, d1_mgr_id},
        ),
    ):
        m_lab.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = SimpleNamespace(  # noqa: E501
            incharge_membership_id=incharge_id
        )
        dept_res = _resolve_low_stock_recipients(tenant_id=tid, location=dept_loc)
        assert dept_res == [incharge_id]
        assert m_dept_rec.call_args.kwargs["explicit_membership_ids"] == (incharge_id,)

        m_mem.filter.return_value.only.return_value = []
        assert _resolve_low_stock_recipients(tenant_id=tid, location=central_loc) == []

        m_mem.filter.return_value.only.return_value = members
        central_res = _resolve_low_stock_recipients(tenant_id=tid, location=central_loc)
        assert set(central_res) == {incharge_id, tenant_mgr_id, c1_mgr_id}


def test_supplier_update_delete_and_selector_edge_guards() -> None:
    """Cover supplier update/delete validations & M4.5 selector scope guards."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()

    tenant_scope = _scope(ScopeLevel.TENANT, member_id=mid)
    owned_scope = _scope(ScopeLevel.OWNED_ONLY, member_id=mid)
    other_dept_scope = _scope(
        ScopeLevel.DEPARTMENT,
        campus_ids=[str(cid)],
        dept_ids=[str(generate_uuid7())],
        member_id=mid,
    )

    sup = Supplier(
        id=generate_uuid7(),
        tenant_id=tid,
        name="Sigma Aldrich",
        gstin="27AAACS1234A1Z5",
        contact_name="A. Sen",
        email="orders@sigma.example",
        phone="022-4000",
        address="Mumbai",
        is_active=True,
    )
    sup.full_clean = MagicMock()  # type: ignore[method-assign]
    sup.save = MagicMock()  # type: ignore[method-assign]
    sup.delete = MagicMock()  # type: ignore[method-assign]

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.procurement.transaction.atomic", _noop_tx),
        patch("apps.labops.services.procurement.Supplier.objects") as m_sup,
        patch("apps.labops.services.procurement.Asset.objects") as m_asset,
        patch("apps.labops.services.procurement.PurchaseRecord.objects") as m_po,
        patch(
            "apps.labops.services.procurement.AuditService.log_tenant_event"
        ) as m_audit,
    ):
        with pytest.raises(PermissionDeniedDomainError, match="scope"):
            update_supplier(
                tenant_id=tid,
                supplier_id=sup.id,
                name="Blocked",
                scope=owned_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        sup_locked = m_sup.for_tenant.return_value.select_for_update.return_value
        sup_locked.filter.return_value.first.return_value = None
        with pytest.raises(ResourceNotFoundDomainError, match="Supplier"):
            update_supplier(
                tenant_id=tid,
                supplier_id=sup.id,
                name="Missing",
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        sup_locked.filter.return_value.first.return_value = sup
        with pytest.raises(ValidationDomainError, match="1-180"):
            update_supplier(
                tenant_id=tid,
                supplier_id=sup.id,
                name="   ",
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        dup_sup = m_sup.for_tenant.return_value.filter.return_value
        dup_sup.exclude.return_value.exists.return_value = True
        with pytest.raises(DuplicateResourceError, match="already exists"):
            update_supplier(
                tenant_id=tid,
                supplier_id=sup.id,
                name="Merck India",
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        dup_sup.exclude.return_value.exists.return_value = False
        for bad_gst in ("BAD-GST!", "A" * 16):
            with pytest.raises(ValidationDomainError, match="GSTIN"):
                update_supplier(
                    tenant_id=tid,
                    supplier_id=sup.id,
                    gstin=bad_gst,
                    scope=tenant_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
        with pytest.raises(ValidationDomainError, match="email"):
            update_supplier(
                tenant_id=tid,
                supplier_id=sup.id,
                email="not-an-email",
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        updated = update_supplier(
            tenant_id=tid,
            supplier_id=sup.id,
            name="Sigma Scientific",
            gstin="29bbbbb1111b1z2",
            contact_name="  B. Rao  ",
            email="sales@sigma.example",
            phone="022-5000",
            address="  Pune  ",
            is_active=False,
            scope=tenant_scope,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert updated.name == "Sigma Scientific"
        assert updated.gstin == "29BBBBB1111B1Z2"
        assert updated.contact_name == "B. Rao"
        assert updated.is_active is False
        assert m_audit.call_args.kwargs["action"] == "labops.supplier_updated"

        cleared = update_supplier(
            tenant_id=tid,
            supplier_id=sup.id,
            clear_gstin=True,
            scope=tenant_scope,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert cleared.gstin is None

        # delete_supplier: 404, 409 Asset ref, and 204 unused
        sup_locked.filter.return_value.first.return_value = None
        with pytest.raises(ResourceNotFoundDomainError):
            delete_supplier(
                tenant_id=tid,
                supplier_id=sup.id,
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        sup_locked.filter.return_value.first.return_value = sup
        m_asset.for_tenant.return_value.filter.return_value.exists.return_value = True
        with pytest.raises(InvalidStateTransitionError, match="referenced"):
            delete_supplier(
                tenant_id=tid,
                supplier_id=sup.id,
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        m_asset.for_tenant.return_value.filter.return_value.exists.return_value = False
        m_po.for_tenant.return_value.filter.return_value.exists.return_value = False
        delete_supplier(
            tenant_id=tid,
            supplier_id=sup.id,
            scope=tenant_scope,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        sup.delete.assert_called_once()
        assert m_audit.call_args.kwargs["action"] == "labops.supplier_deleted"

    # Selector edge guards (offline)
    assert build_inventory_balance_context(tenant_id=tid, balances=[]) == {
        "consumables": {},
        "locations": {},
    }
    loc = _make_location(tid, cid, did)
    tx_other = StockTransaction(
        id=generate_uuid7(),
        tenant_id=tid,
        consumable_id=generate_uuid7(),
        location_id=loc.id,
        transaction_type=StockTransactionType.OPENING,
        delta_quantity=Decimal("1.000"),
        balance_after=Decimal("1.000"),
        performed_by_membership_id=generate_uuid7(),
    )
    adj_other = StockAdjustment(
        id=generate_uuid7(),
        tenant_id=tid,
        consumable_id=generate_uuid7(),
        location_id=loc.id,
        adjustment_quantity=Decimal("-1.000"),
        reason_code="SPILL",
        justification="Test",
        requested_by_membership_id=generate_uuid7(),
    )
    with _fake_tenant_ctx(tid):
        with (
            patch("apps.labops.selectors.InventoryLocation.objects") as m_loc,
            pytest.raises(PermissionDeniedDomainError),
        ):
            m_loc.for_tenant.return_value.filter.return_value.first.return_value = loc
            get_inventory_location_for_scope(
                tenant_id=tid, location_id=loc.id, scope=owned_scope
            )
        with (
            patch("apps.labops.selectors.StockTransaction.objects") as m_tx,
            pytest.raises(ValidationDomainError, match="transaction_type"),
        ):
            m_tx.for_tenant.return_value.filter.return_value = (
                m_tx.for_tenant.return_value
            )
            list_stock_transactions(
                tenant_id=tid, scope=tenant_scope, transaction_type="BOGUS"
            )
        with (
            patch("apps.labops.selectors.StockTransaction.objects") as m_tx,
            patch("apps.labops.selectors.InventoryLocation.objects") as m_loc,
        ):
            m_tx.for_tenant.return_value.filter.return_value.first.return_value = (
                tx_other
            )
            with pytest.raises(PermissionDeniedDomainError):
                get_stock_transaction_for_scope(
                    tenant_id=tid, transaction_id=tx_other.id, scope=owned_scope
                )
            m_loc.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = loc  # noqa: E501
            with pytest.raises(PermissionDeniedDomainError):
                get_stock_transaction_for_scope(
                    tenant_id=tid, transaction_id=tx_other.id, scope=other_dept_scope
                )
        with (
            patch("apps.labops.selectors.StockAdjustment.objects") as m_adj,
            pytest.raises(ValidationDomainError, match="status"),
        ):
            m_adj.for_tenant.return_value.filter.return_value = (
                m_adj.for_tenant.return_value
            )
            list_stock_adjustments(
                tenant_id=tid, scope=tenant_scope, status_value="INVALID"
            )
        with (
            patch("apps.labops.selectors.StockAdjustment.objects") as m_adj,
            patch("apps.labops.selectors.InventoryLocation.objects") as m_loc,
        ):
            m_adj.for_tenant.return_value.filter.return_value.first.return_value = (
                adj_other
            )
            with pytest.raises(PermissionDeniedDomainError):
                get_stock_adjustment_for_scope(
                    tenant_id=tid, adjustment_id=adj_other.id, scope=owned_scope
                )
            m_loc.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = loc  # noqa: E501
            with pytest.raises(PermissionDeniedDomainError):
                get_stock_adjustment_for_scope(
                    tenant_id=tid, adjustment_id=adj_other.id, scope=other_dept_scope
                )


def test_m45_f01_purchase_link_requires_procurement_perm_and_scope() -> None:
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    dept1_id = generate_uuid7()
    dept2_id = generate_uuid7()
    campus_id = generate_uuid7()

    dept2_scope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(dept2_id)], member_id=mid)
    tenant_scope = _scope(ScopeLevel.TENANT, member_id=mid)
    consumable = Consumable(
        id=generate_uuid7(),
        tenant_id=tid,
        category_id=generate_uuid7(),
        sku="REAG-F01",
        name="Acetonitrile",
        is_active=True,
    )
    loc_d2 = InventoryLocation(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=campus_id,
        department_id=dept2_id,
        name="Dept 2 Store",
        code="D2-STR",
        is_active=True,
    )
    po_d1 = PurchaseRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        supplier_id=generate_uuid7(),
        consumable_id=consumable.id,
        purchase_date=date(2026, 12, 3),
        quantity=Decimal("5.000"),
        total_cost_paise=50000,
        invoice_file_id=generate_uuid7(),
        recorded_by_membership_id=generate_uuid7(),
    )

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.inventory.transaction.atomic", _noop_tx),
        patch("apps.labops.services.inventory.Consumable.objects") as m_cons,
        patch("apps.labops.services.inventory.PurchaseRecord.objects") as m_po,
        patch(
            "apps.labops.services.inventory.purchase_allowed_in_scope",
            return_value=False,
        ) as m_po_scope,
    ):
        m_cons.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            consumable
        )
        m_po.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            po_d1
        )

        # 1. Technician without labops.suppliers.manage cannot link purchase_record_id
        with pytest.raises(PermissionDeniedDomainError, match="suppliers\\.manage"):
            record_stock_movement(
                tenant_id=tid,
                consumable_id=consumable.id,
                location_id=loc_d2.id,
                transaction_type=StockTransactionType.RECEIPT,
                delta_quantity="5.000",
                purchase_record_id=po_d1.id,
                scope=dept2_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
                caller_permissions=frozenset(
                    {"labops.inventory.view", "labops.inventory.transact"}
                ),
            )

        # 2. Dept 2 manager holding suppliers.manage still blocked on Dept 1 PO
        with pytest.raises(PermissionDeniedDomainError, match="institutional scope"):
            record_stock_movement(
                tenant_id=tid,
                consumable_id=consumable.id,
                location_id=loc_d2.id,
                transaction_type=StockTransactionType.RECEIPT,
                delta_quantity="5.000",
                purchase_record_id=po_d1.id,
                scope=dept2_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
                caller_permissions=frozenset(
                    {"labops.inventory.transact", "labops.suppliers.manage"}
                ),
            )
        m_po_scope.assert_called_once()

    # 3. Generic /documents/ access to private invoice requires purchase view perms
    inv_file = FileRecord(
        id=po_d1.invoice_file_id,
        tenant_id=tid,
        module=DocumentModule.LABOPS,
        original_filename="secret-invoice.pdf",
        s3_key="tenants/t/labops/secret-invoice.pdf",
        mime_type="application/pdf",
        size_bytes=512,
        upload_status=FileUploadStatus.AVAILABLE,
        uploaded_by_membership_id=generate_uuid7(),
    )
    with patch("apps.labops.services.documents.PurchaseRecord.objects") as m_doc_po:
        m_doc_po.for_tenant.return_value.filter.return_value.exists.return_value = True
        with pytest.raises(
            PermissionDeniedDomainError, match="labops\\.inventory\\.view"
        ):
            authorize_labops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.LABOPS,
                    caller_membership_id=mid,
                    caller_scope=tenant_scope,
                    write=False,
                    file_record=inv_file,
                    caller_permissions=frozenset({"labops.assets.view"}),
                )
            )
        with pytest.raises(PermissionDeniedDomainError, match="suppliers\\.manage"):
            authorize_labops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.LABOPS,
                    caller_membership_id=mid,
                    caller_scope=tenant_scope,
                    write=True,
                    resource_type="purchase_invoices",
                    caller_permissions=frozenset({"labops.assets.create"}),
                )
            )
        # Department scope without purchase view permissions also blocked
        po_qs = MagicMock()
        po_qs.__iter__.side_effect = lambda: iter([po_d1])
        m_doc_po.for_tenant.return_value.filter.return_value = po_qs
        with (
            patch("apps.labops.services.documents.AssetDocument.objects") as m_ad,
            patch(
                "apps.labops.services.documents.MaintenanceAttachment.objects"
            ) as m_ma,
            patch("apps.labops.services.documents.CalibrationRecord.objects") as m_cal,
        ):
            m_ad.for_tenant.return_value.filter.return_value.values_list.return_value = (  # noqa: E501
                []
            )
            m_ma.for_tenant.return_value.filter.return_value.values_list.return_value = (  # noqa: E501
                []
            )
            m_cal.for_tenant.return_value.filter.return_value.values_list.return_value = (  # noqa: E501
                []
            )
            with pytest.raises(
                PermissionDeniedDomainError, match="labops\\.inventory\\.view"
            ):
                authorize_labops_document_access(
                    DocumentAuthorizationContext(
                        tenant_id=tid,
                        module=DocumentModule.LABOPS,
                        caller_membership_id=dept1_id,
                        caller_scope=dept2_scope,
                        write=False,
                        file_record=inv_file,
                        caller_permissions=frozenset({"labops.assets.view"}),
                    )
                )


def test_m45_f02_f03_purchase_and_adjustment_idempotency() -> None:
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    sup_id = generate_uuid7()
    cons_id = generate_uuid7()
    loc_id = generate_uuid7()
    inv_id = generate_uuid7()

    factory = APIRequestFactory()
    verified_ctx = VerifiedRequestTenantContext(
        tenant_id=tid,
        user=SimpleNamespace(id=uid),  # type: ignore[arg-type]
        membership=SimpleNamespace(id=mid, scope_level=ScopeLevel.TENANT),  # type: ignore[arg-type]
    )

    po_payload = {
        "supplier_id": str(sup_id),
        "consumable_id": str(cons_id),
        "location_id": str(loc_id),
        "invoice_reference": "  PO-2026-F02  ",
        "purchase_date": "2026-12-03",
        "quantity": "4.5",
        "total_cost_paise": 25000,
        "invoice_file_id": str(inv_id),
    }
    po_drf = factory.post(
        "/api/v1/labops/purchase-records/",
        po_payload,
        format="json",
        HTTP_IDEMPOTENCY_KEY="m45-f02-key",
    )
    po_req = SimpleNamespace(
        _request=po_drf,
        headers={"Idempotency-Key": "m45-f02-key", "User-Agent": "pytest"},
        data=po_payload,
        user=SimpleNamespace(id=uid),
    )

    adj_payload = {
        "consumable_id": str(cons_id),
        "location_id": str(loc_id),
        "adjustment_quantity": "-1.5",
        "reason_code": "count",
        "justification": "  Shelf recount discrepancy  ",
    }
    adj_drf = factory.post(
        "/api/v1/labops/stock-adjustments/",
        adj_payload,
        format="json",
        HTTP_IDEMPOTENCY_KEY="m45-f03-key",
    )
    adj_req = SimpleNamespace(
        _request=adj_drf,
        headers={"Idempotency-Key": "m45-f03-key", "User-Agent": "pytest"},
        data=adj_payload,
        user=SimpleNamespace(id=uid),
    )

    with patch(
        "apps.permissions.org_views.get_verified_request_context",
        return_value=verified_ctx,
    ):
        with patch(
            "apps.labops.views.execute_idempotent_operation",
            return_value=(201, {"id": str(generate_uuid7())}, True),
        ) as m_po_idem:
            resp_po = PurchaseRecordListCreateView().post(po_req)  # type: ignore[arg-type]
            assert resp_po.status_code == 201
            assert resp_po["X-Idempotent-Replay"] == "true"
            assert m_po_idem.call_args.kwargs["endpoint"] == (
                "POST:/api/v1/labops/purchase-records/"
            )
            assert m_po_idem.call_args.kwargs["idempotency_key"] == "m45-f02-key"
            assert m_po_idem.call_args.kwargs["request_payload"] == {
                "supplier_id": str(sup_id),
                "consumable_id": str(cons_id),
                "asset_id": None,
                "location_id": str(loc_id),
                "invoice_reference": "PO-2026-F02",
                "purchase_date": "2026-12-03",
                "quantity": "4.500",
                "total_cost_paise": 25000,
                "invoice_file_id": str(inv_id),
            }

        with patch(
            "apps.labops.views.execute_idempotent_operation",
            return_value=(201, {"id": str(generate_uuid7())}, True),
        ) as m_adj_idem:
            resp_adj = StockAdjustmentListCreateView().post(adj_req)  # type: ignore[arg-type]
            assert resp_adj.status_code == 201
            assert resp_adj["X-Idempotent-Replay"] == "true"
            assert m_adj_idem.call_args.kwargs["endpoint"] == (
                "POST:/api/v1/labops/stock-adjustments/"
            )
            assert m_adj_idem.call_args.kwargs["idempotency_key"] == "m45-f03-key"
            assert m_adj_idem.call_args.kwargs["request_payload"] == {
                "consumable_id": str(cons_id),
                "location_id": str(loc_id),
                "adjustment_quantity": "-1.500",
                "reason_code": "COUNT",
                "justification": "Shelf recount discrepancy",
            }


def test_m45_f04_f05_f06_integrity_error_handlers_and_constraints() -> None:
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    scope = _scope(ScopeLevel.TENANT, member_id=mid)

    cat = InventoryCategory(id=generate_uuid7(), tenant_id=tid, code="C1", name="Cat")
    cat.delete = MagicMock(side_effect=IntegrityError("fk violation"))  # type: ignore[method-assign]
    loc = InventoryLocation(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=generate_uuid7(),
        department_id=generate_uuid7(),
        code="L1",
        name="Loc",
    )
    loc.delete = MagicMock(side_effect=IntegrityError("fk violation"))  # type: ignore[method-assign]
    sup = Supplier(id=generate_uuid7(), tenant_id=tid, name="Acme Labs")
    sup.save = MagicMock(side_effect=IntegrityError("uq_suppliers_tenant_name_lower"))  # type: ignore[method-assign]
    sup.delete = MagicMock(side_effect=IntegrityError("fk violation"))  # type: ignore[method-assign]
    cons = Consumable(
        id=generate_uuid7(),
        tenant_id=tid,
        category_id=cat.id,
        sku="SKU-F04",
        name="Reagent",
        is_active=True,
    )
    bal = InventoryBalance(
        id=generate_uuid7(),
        tenant_id=tid,
        consumable_id=cons.id,
        location_id=loc.id,
        current_quantity=Decimal("0.000"),
    )
    bal.save = MagicMock()  # type: ignore[method-assign]
    po = PurchaseRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        supplier_id=sup.id,
        consumable_id=cons.id,
        purchase_date=date(2026, 12, 3),
        quantity=Decimal("5.000"),
        total_cost_paise=1000,
        recorded_by_membership_id=mid,
    )

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.inventory.transaction.atomic", _noop_tx),
        patch("apps.labops.services.procurement.transaction.atomic", _noop_tx),
        patch("apps.labops.services.inventory.InventoryCategory.objects") as m_cat,
        patch("apps.labops.services.inventory.Consumable.objects") as m_cons,
        patch("apps.labops.services.inventory.InventoryLocation.objects") as m_loc,
        patch("apps.labops.services.inventory.InventoryBalance.objects") as m_bal,
        patch("apps.labops.services.inventory.StockTransaction.objects") as m_tx,
        patch("apps.labops.services.inventory.PurchaseRecord.objects") as m_po,
        patch(
            "apps.labops.services.inventory._location_has_stock_history",
            return_value=False,
        ),
        patch("apps.labops.services.procurement.Supplier.objects") as m_sup,
        patch("apps.labops.services.procurement.Asset.objects") as m_ast,
        patch("apps.labops.services.inventory.AuditService.log_tenant_event"),
        patch("apps.labops.services.procurement.AuditService.log_tenant_event"),
    ):
        m_cat.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            cat
        )
        m_cons.for_tenant.return_value.filter.return_value.exists.return_value = False
        with pytest.raises(InvalidStateTransitionError, match="referenced by"):
            delete_inventory_category(
                tenant_id=tid,
                category_id=cat.id,
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        m_loc.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            loc
        )
        with pytest.raises(InvalidStateTransitionError, match="stock history"):
            delete_inventory_location(
                tenant_id=tid,
                location_id=loc.id,
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        m_sup.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            sup
        )
        m_ast.for_tenant.return_value.filter.return_value.exists.return_value = False
        m_po.for_tenant.return_value.filter.return_value.exists.return_value = False
        with pytest.raises(InvalidStateTransitionError, match="referenced by"):
            delete_supplier(
                tenant_id=tid,
                supplier_id=sup.id,
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        sup.full_clean = MagicMock()  # type: ignore[method-assign]
        m_sup.for_tenant.return_value.filter.return_value.exclude.return_value.exists.return_value = (  # noqa: E501
            False
        )
        with pytest.raises(DuplicateResourceError, match="already exists"):
            update_supplier(
                tenant_id=tid,
                supplier_id=sup.id,
                name="Concurrent Vendor",
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        m_cons.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            cons
        )
        m_po.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            po
        )
        m_loc.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            loc
        )
        m_tx.for_tenant.return_value.filter.return_value.values_list.return_value = []
        m_tx.for_tenant.return_value.filter.return_value.aggregate.return_value = {
            "total": Decimal("5.000")
        }
        m_bal.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            bal
        )
        with pytest.raises(DuplicateResourceError, match="already been fully received"):
            record_stock_movement(
                tenant_id=tid,
                consumable_id=cons.id,
                location_id=loc.id,
                transaction_type=StockTransactionType.RECEIPT,
                delta_quantity="5.000",
                purchase_record_id=po.id,
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
                caller_permissions=("labops.suppliers.manage",),
            )

    sup_constraints = {c.name for c in Supplier._meta.constraints}
    tx_constraints = {c.name for c in StockTransaction._meta.constraints}
    tx_indexes = {idx.name for idx in StockTransaction._meta.indexes}
    adj_constraints = {c.name for c in StockAdjustment._meta.constraints}
    po_constraints = {c.name for c in PurchaseRecord._meta.constraints}
    assert "uq_suppliers_tenant_name_lower" in sup_constraints
    assert "uq_stock_tx_tenant_purchase_record" not in tx_constraints
    assert "idx_stock_tx_purchase_record" in tx_indexes
    assert "chk_stock_adj_distinct_approver" in adj_constraints
    assert "chk_purchase_records_exclusive_target" in po_constraints


def test_m45_f07_f08_multi_dept_low_stock_cycles_and_self_approval_policy() -> None:
    tid = generate_uuid7()
    c1 = generate_uuid7()
    d1, d2 = generate_uuid7(), generate_uuid7()
    cons = _make_consumable(tid, min_threshold=Decimal("5.000"))
    loc_d1 = _make_location(tid, c1, d1, code="D1-S")
    loc_d2 = _make_location(tid, c1, d2, code="D2-S")
    mgr_d1 = generate_uuid7()
    mgr_d2 = generate_uuid7()
    inv_mgr = generate_uuid7()

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.inventory.OutboxEvent.objects") as m_outbox_qs,
        patch("apps.labops.services.inventory.InventoryBalance.objects") as m_bal,
        patch("apps.labops.services.inventory.InventoryLocation.objects") as m_loc,
        patch(
            "apps.labops.services.inventory._resolve_location_low_stock_recipients"
        ) as m_loc_rec,
    ):
        # First depletion crossing 8 -> 4 (< 5): emits base key
        count_mock = (
            m_outbox_qs.for_tenant.return_value.filter.return_value.filter.return_value
        )
        count_mock.count.return_value = 0
        assert (
            _resolve_low_stock_idempotency_key(
                tenant_id=tid,
                consumable=cons,
                delta=Decimal("-4.000"),
                total_after=Decimal("4.000"),
                date_bucket="2026-12-05",
            )
            == f"inv_low:{cons.id}:2026-12-05"
        )

        # Consecutive issue while already low (4 -> 3): reuses active key -> deduped
        count_mock.count.return_value = 1
        assert (
            _resolve_low_stock_idempotency_key(
                tenant_id=tid,
                consumable=cons,
                delta=Decimal("-1.000"),
                total_after=Decimal("3.000"),
                date_bucket="2026-12-05",
            )
            == f"inv_low:{cons.id}:2026-12-05"
        )

        # Same-day restock above threshold (3 -> 13) then re-deplete (13 -> 4): c2 key
        assert (
            _resolve_low_stock_idempotency_key(
                tenant_id=tid,
                consumable=cons,
                delta=Decimal("-9.000"),
                total_after=Decimal("4.000"),
                date_bucket="2026-12-05",
            )
            == f"inv_low:{cons.id}:2026-12-05:c2"
        )

        # Multi-dept consumable balance locations union both dept custodians
        m_bal.for_tenant.return_value.filter.return_value.values_list.return_value = [
            loc_d1.id,
            loc_d2.id,
        ]
        m_loc.for_tenant.return_value.filter.return_value.exclude.return_value = [
            loc_d2
        ]
        m_loc_rec.side_effect = lambda **kw: (
            {inv_mgr, mgr_d1}
            if kw["location"].department_id == d1
            else {inv_mgr, mgr_d2}
        )
        recipients = _resolve_low_stock_recipients(
            tenant_id=tid, location=loc_d1, consumable_id=cons.id
        )
        assert set(recipients) == {inv_mgr, mgr_d1, mgr_d2}

    # M45-F08 (GOV-038 Option B): Mandatory Maker-Checker Unit Guards
    maker_uid = generate_uuid7()
    checker_uid = generate_uuid7()
    peer_d1 = generate_uuid7()
    adj = StockAdjustment(
        id=generate_uuid7(),
        tenant_id=tid,
        consumable_id=cons.id,
        location_id=loc_d1.id,
        adjustment_quantity=Decimal("-1.000"),
        reason_code="COUNT",
        justification="Cycle variance verified",
        status=StockAdjustmentStatus.PENDING,
        requested_by_membership_id=mgr_d1,
    )
    fake_tx = StockTransaction(
        id=generate_uuid7(),
        tenant_id=tid,
        consumable_id=cons.id,
        location_id=loc_d1.id,
        transaction_type=StockTransactionType.ADJUSTMENT_OUT,
        delta_quantity=Decimal("-1.000"),
        balance_after=Decimal("3.000"),
        performed_by_membership_id=peer_d1,
    )
    d1_scope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(d1)], member_id=mgr_d1)
    peer_scope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(d1)], member_id=peer_d1)
    maker_member = SimpleNamespace(
        id=mgr_d1,
        tenant_id=tid,
        user_id=maker_uid,
        status="ACTIVE",
        scope_level=ScopeLevel.DEPARTMENT,
        primary_campus_id=c1,
        primary_department_id=d1,
        scoped_campus_ids=[],
        scoped_department_ids=[str(d1)],
        user=SimpleNamespace(id=maker_uid, status="ACTIVE"),
    )
    peer_member = SimpleNamespace(
        id=peer_d1,
        tenant_id=tid,
        user_id=checker_uid,
        status="ACTIVE",
        scope_level=ScopeLevel.DEPARTMENT,
        primary_campus_id=c1,
        primary_department_id=d1,
        scoped_campus_ids=[],
        scoped_department_ids=[str(d1)],
        user=SimpleNamespace(id=checker_uid, status="ACTIVE"),
    )
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.inventory.transaction.atomic", _noop_tx),
        patch("apps.labops.services.inventory.StockAdjustment.objects") as m_adj,
        patch("apps.labops.services.inventory.InventoryLocation.objects") as m_loc,
        patch("apps.labops.services.inventory.Membership.objects") as m_mem,
        patch("apps.labops.services.inventory.evaluate_membership_rbac") as m_eval,
        patch(
            "apps.labops.services.inventory.AuditService.log_tenant_event"
        ) as m_adj_audit,
        patch(
            "apps.labops.services.inventory.record_stock_movement",
            return_value=SimpleNamespace(transaction=fake_tx),
        ),
        patch.object(StockAdjustment, "save"),
    ):
        m_adj.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            adj
        )
        m_loc.for_tenant.return_value.filter.return_value.first.return_value = loc_d1
        m_eval.return_value = SimpleNamespace(
            permissions=frozenset({"labops.inventory.adjust"})
        )

        # 1. Self-decision blocked even when maker holds .adjust in scope
        m_mem.select_related.return_value.filter.return_value.first.return_value = (
            maker_member
        )
        with pytest.raises(PermissionDeniedDomainError, match="Maker-checker"):
            decide_stock_adjustment(
                tenant_id=tid,
                adjustment_id=adj.id,
                decision="APPROVED",
                review_note="Attempt self-approval",
                scope=d1_scope,
                actor_user_id=maker_uid,
                actor_membership_id=mgr_d1,
            )

        # 2. Peer missing labops.inventory.adjust blocked by service RBAC check
        m_mem.select_related.return_value.filter.return_value.first.return_value = (
            peer_member
        )
        m_eval.return_value = SimpleNamespace(
            permissions=frozenset({"labops.inventory.transact"})
        )
        with pytest.raises(PermissionDeniedDomainError, match="inventory\\.adjust"):
            decide_stock_adjustment(
                tenant_id=tid,
                adjustment_id=adj.id,
                decision="APPROVED",
                scope=peer_scope,
                actor_user_id=checker_uid,
                actor_membership_id=peer_d1,
            )

        # 3. Inactive membership / user blocked
        inactive_peer = SimpleNamespace(
            **{**peer_member.__dict__, "status": "INACTIVE"}
        )
        m_mem.select_related.return_value.filter.return_value.first.return_value = (
            inactive_peer
        )
        m_eval.return_value = SimpleNamespace(
            permissions=frozenset({"labops.inventory.adjust"})
        )
        with pytest.raises(PermissionDeniedDomainError, match="active institutional"):
            decide_stock_adjustment(
                tenant_id=tid,
                adjustment_id=adj.id,
                decision="APPROVED",
                scope=None,
                actor_user_id=checker_uid,
                actor_membership_id=peer_d1,
            )

        # 4. Active peer checker with scope & .adjust succeeds cleanly
        m_mem.select_related.return_value.filter.return_value.first.return_value = (
            peer_member
        )
        decided = decide_stock_adjustment(
            tenant_id=tid,
            adjustment_id=adj.id,
            decision="APPROVED",
            review_note="Verified by peer",
            scope=peer_scope,
            actor_user_id=checker_uid,
            actor_membership_id=peer_d1,
        )
        assert decided.adjustment.status == StockAdjustmentStatus.APPROVED
        assert decided.adjustment.requested_by_membership_id == mgr_d1
        assert decided.adjustment.approved_by_membership_id == peer_d1
        assert m_adj_audit.call_args.kwargs["changes"][
            "requested_by_membership_id"
        ] == str(mgr_d1)
        assert m_adj_audit.call_args.kwargs["changes"][
            "approved_by_membership_id"
        ] == str(peer_d1)


def test_m45_phase5_selector_sql_pushdown_and_consumable_optimistic_lock_type() -> None:
    """Verify selector SQL pushdown & strict expected_updated_at validation."""
    from pathlib import Path

    import yaml

    tid = generate_uuid7()
    c1 = generate_uuid7()
    d1 = generate_uuid7()
    m_id = generate_uuid7()

    owned_scope = _scope(ScopeLevel.OWNED_ONLY, member_id=m_id)
    dept_scope = _scope(
        ScopeLevel.DEPARTMENT,
        campus_ids=[str(c1)],
        dept_ids=[str(d1)],
        member_id=m_id,
    )
    campus_scope = _scope(
        ScopeLevel.CAMPUS,
        campus_ids=[str(c1)],
        member_id=m_id,
    )

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.selectors.Department.objects") as m_dept,
        patch("apps.labops.selectors.Membership.objects") as m_mem,
    ):
        assert resolve_unreceived_purchase_recorder_ids(
            tenant_id=tid, scope=owned_scope
        ) == {m_id}
        assert (
            resolve_unreceived_purchase_recorder_ids(
                tenant_id=tid, scope=owned_scope, campus_id=c1
            )
            == set()
        )
        m_dept.for_tenant.assert_not_called()
        m_mem.filter.assert_not_called()

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.selectors.Department.objects") as m_dept,
        patch("apps.labops.selectors.Membership.objects") as m_mem,
    ):
        m_mem.filter.return_value.only.return_value = []
        assert (
            resolve_unreceived_purchase_recorder_ids(tenant_id=tid, scope=dept_scope)
            == set()
        )
        m_dept.for_tenant.assert_not_called()
        m_mem.filter.assert_called_once_with(
            tenant_id=tid, scope_level__in=(ScopeLevel.DEPARTMENT,)
        )

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.selectors.Department.objects") as m_dept,
        patch("apps.labops.selectors.Membership.objects") as m_mem,
    ):
        m_dept.for_tenant.return_value.values_list.return_value = [(d1, c1)]
        m_mem.filter.return_value.only.return_value = []
        assert (
            resolve_unreceived_purchase_recorder_ids(tenant_id=tid, scope=campus_scope)
            == set()
        )
        m_dept.for_tenant.assert_called_once()
        m_mem.filter.assert_called_once_with(
            tenant_id=tid,
            scope_level__in=(ScopeLevel.CAMPUS, ScopeLevel.DEPARTMENT),
        )

    cons = _make_consumable(tid)
    cons.updated_at = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    tenant_scope = _scope(ScopeLevel.TENANT, member_id=m_id)
    uid = generate_uuid7()
    for bad_ts in ("not-a-timestamp", 12345):
        with (
            _fake_tenant_ctx(tid),
            patch("apps.labops.services.inventory.transaction.atomic", _noop_tx),
            patch("apps.labops.services.inventory.Consumable.objects") as m_cons,
        ):
            m_cons.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                cons
            )
            with pytest.raises(
                ValidationDomainError, match="expected_updated_at must be a valid"
            ):
                update_consumable(
                    tenant_id=tid,
                    consumable_id=cons.id,
                    expected_updated_at=bad_ts,
                    name="New Name",
                    scope=tenant_scope,
                    actor_user_id=uid,
                    actor_membership_id=m_id,
                )

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.inventory.transaction.atomic", _noop_tx),
        patch("apps.labops.services.inventory.Consumable.objects") as m_cons,
    ):
        m_cons.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            cons
        )
        with pytest.raises(ConcurrentModificationError):
            update_consumable(
                tenant_id=tid,
                consumable_id=cons.id,
                expected_updated_at="2026-12-05T09:00:00Z",
                name="New Name",
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=m_id,
            )

    schema_path = Path(__file__).resolve().parents[1] / "schema" / "openapi-v1.yaml"
    doc = yaml.safe_load(schema_path.read_text(encoding="utf-8"))
    expected_params: dict[str, set[str]] = {
        "/api/v1/labops/suppliers/": {"is_active", "include_inactive", "search"},
        "/api/v1/labops/inventory-categories/": {"is_active", "search"},
        "/api/v1/labops/inventory-locations/": {
            "campus_id",
            "department_id",
            "laboratory_id",
            "is_active",
            "search",
        },
        "/api/v1/labops/consumables/": {
            "category_id",
            "is_active",
            "low_stock",
            "location_id",
            "search",
        },
        "/api/v1/labops/inventory-balances/": {
            "consumable_id",
            "location_id",
            "campus_id",
            "department_id",
            "non_zero_only",
            "search",
        },
        "/api/v1/labops/inventory/linkable-projects/": {"campus_id", "department_id"},
        "/api/v1/labops/stock-transactions/": {
            "consumable_id",
            "location_id",
            "transaction_type",
            "research_project_id",
            "purchase_record_id",
            "search",
        },
        "/api/v1/labops/stock-adjustments/": {
            "status",
            "consumable_id",
            "location_id",
            "reason_code",
            "search",
        },
        "/api/v1/labops/purchase-records/": {
            "supplier_id",
            "consumable_id",
            "asset_id",
            "campus_id",
            "department_id",
            "item_kind",
            "date_from",
            "date_to",
            "search",
        },
    }
    for path_key, required_names in expected_params.items():
        op_params = {
            p["name"] for p in doc["paths"][path_key]["get"].get("parameters", [])
        }
        assert required_names <= op_params

    assert (
        "409"
        in doc["paths"]["/api/v1/labops/consumables/{consumable_id}/"]["patch"][
            "responses"
        ]
    )
    assert (
        "409"
        in doc["paths"]["/api/v1/labops/suppliers/{supplier_id}/"]["patch"]["responses"]
    )
    assert (
        "409"
        in doc["paths"]["/api/v1/labops/suppliers/{supplier_id}/"]["delete"][
            "responses"
        ]
    )
    assert (
        "409"
        in doc["paths"]["/api/v1/labops/purchase-records/{purchase_id}/invoice/"][
            "post"
        ]["responses"]
    )
    # F10: Mandatory Idempotency-Key + 400 + 422 on all 4 mutating endpoints
    for idem_path in (
        "/api/v1/labops/stock-transactions/",
        "/api/v1/labops/stock-adjustments/",
        "/api/v1/labops/stock-adjustments/{adjustment_id}/decide/",
        "/api/v1/labops/purchase-records/",
    ):
        op = doc["paths"][idem_path]["post"]
        idem_param = next(p for p in op["parameters"] if p["name"] == "Idempotency-Key")
        assert idem_param["required"] is True
        assert "400" in op["responses"]
        assert "422" in op["responses"]

    # F11: Partial receipt fields declared on PurchaseRecord schema
    po_props = doc["components"]["schemas"]["PurchaseRecord"]["properties"]
    assert {
        "received_quantity",
        "remaining_quantity",
        "receipt_status",
        "linked_receipt_count",
        "linked_receipts",
    } <= set(po_props.keys())


def test_m45_f01_f05_f06_f09_f10_additional_unit_contracts() -> None:
    """Verify multi-receipt scope, supplier norm, keys & unknown filters."""
    from apps.labops.services.documents import purchase_allowed_in_scope
    from apps.labops.services.procurement import normalize_supplier_name
    from apps.labops.views import (
        ConsumableListCreateView,
        PurchaseRecordListCreateView,
        StockAdjustmentDecideView,
        StockAdjustmentListCreateView,
        StockTransactionListCreateView,
    )

    # F05 whitespace normalization
    assert normalize_supplier_name("   Acme   Analytical   India  ") == (
        "Acme Analytical India"
    )

    # F01 + F06: PO with partial receipts spanning D1 & D2 rejected for D1 scope
    tid = generate_uuid7()
    c1 = generate_uuid7()
    d1, d2 = generate_uuid7(), generate_uuid7()
    po = PurchaseRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        supplier_id=generate_uuid7(),
        consumable_id=generate_uuid7(),
        purchase_date=date(2026, 12, 3),
        quantity=Decimal("10.000"),
        total_cost_paise=10000,
        recorded_by_membership_id=generate_uuid7(),
    )
    loc1 = _make_location(tid, c1, d1)
    loc2 = _make_location(tid, c1, d2)
    d1_scope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(d1)])
    t_scope = _scope(ScopeLevel.TENANT)

    assert purchase_allowed_in_scope(tenant_id=tid, purchase=po, scope=t_scope) is True
    with (
        patch("apps.labops.services.documents.StockTransaction.objects") as m_stx,
        patch("apps.labops.services.documents.InventoryLocation.objects") as m_iloc,
    ):
        m_stx.for_tenant.return_value.filter.return_value.values_list.return_value = [
            loc1.id,
            loc2.id,
        ]
        m_iloc.for_tenant.return_value.filter.return_value.only.return_value = [
            loc1,
            loc2,
        ]
        assert (
            purchase_allowed_in_scope(tenant_id=tid, purchase=po, scope=d1_scope)
            is False
        )

    # F09: Unsupported query parameter raises ValidationDomainError (400)
    factory = APIRequestFactory()
    uid = generate_uuid7()
    mid = generate_uuid7()
    verified_ctx = VerifiedRequestTenantContext(
        tenant_id=tid,
        user=SimpleNamespace(id=uid),  # type: ignore[arg-type]
        membership=SimpleNamespace(id=mid, scope_level=ScopeLevel.TENANT),  # type: ignore[arg-type]
    )
    bad_get = factory.get("/api/v1/labops/consumables/?lowstock=true")
    bad_req = SimpleNamespace(
        _request=bad_get,
        query_params=bad_get.GET,
        headers={},
        user=SimpleNamespace(id=uid),
    )
    with (
        patch(
            "apps.permissions.org_views.get_verified_request_context",
            return_value=verified_ctx,
        ),
        pytest.raises(ValidationDomainError, match="Unsupported query parameter"),
    ):
        ConsumableListCreateView().get(bad_req)  # type: ignore[arg-type]

    # F10: Missing Idempotency-Key fails closed (400) across all 4 mutating M4.5 POSTs
    uid1 = str(generate_uuid7())
    uid2 = str(generate_uuid7())
    for view_obj, body_data, kwargs in (
        (
            StockTransactionListCreateView(),
            {
                "consumable_id": uid1,
                "location_id": uid2,
                "transaction_type": "RECEIPT",
                "delta_quantity": "2.000",
            },
            {},
        ),
        (
            StockAdjustmentListCreateView(),
            {
                "consumable_id": uid1,
                "location_id": uid2,
                "adjustment_quantity": "-1.000",
                "justification": "Bin check",
            },
            {},
        ),
        (
            StockAdjustmentDecideView(),
            {"decision": "APPROVED"},
            {"adjustment_id": generate_uuid7()},
        ),
        (
            PurchaseRecordListCreateView(),
            {
                "supplier_id": uid1,
                "consumable_id": uid2,
                "purchase_date": "2026-12-03",
                "quantity": "1.000",
                "total_cost_paise": 500,
            },
            {},
        ),
    ):
        post_req = SimpleNamespace(
            _request=factory.post("/", body_data, format="json"),
            headers={"User-Agent": "pytest"},
            data=body_data,
            user=SimpleNamespace(id=uid),
        )
        with (
            patch(
                "apps.permissions.org_views.get_verified_request_context",
                return_value=verified_ctx,
            ),
            pytest.raises(ValidationDomainError, match="Idempotency-Key"),
        ):
            view_obj.post(post_req, **kwargs)  # type: ignore[arg-type]


def test_m45_migration_0004_guards_and_invalid_idempotency_keys() -> None:
    """Verify labops/0004 forward/reverse guards and invalid Idempotency-Key cases."""
    import importlib

    mig_0004 = importlib.import_module(
        "apps.labops.migrations.0004_labops_m45_partial_receipts_and_maker_checker"
    )
    assert mig_0004.Migration.operations
    assert all(
        getattr(op, "reversible", False) is True for op in mig_0004.Migration.operations
    )

    fake_schema = SimpleNamespace(
        connection=SimpleNamespace(vendor="sqlite", alias="default")
    )

    clean_adj_qs = MagicMock()
    clean_adj_qs.filter.return_value = clean_adj_qs
    clean_adj_qs.order_by.return_value = clean_adj_qs
    clean_adj_qs.values_list.return_value = []
    clean_adj_mgr = MagicMock()
    clean_adj_mgr.using.return_value = clean_adj_qs

    dirty_adj_qs = MagicMock()
    dirty_adj_qs.filter.return_value = dirty_adj_qs
    dirty_adj_qs.order_by.return_value = dirty_adj_qs
    dirty_adj_qs.values_list.return_value = [generate_uuid7()]
    dirty_adj_qs.count.return_value = 1
    dirty_adj_mgr = MagicMock()
    dirty_adj_mgr.using.return_value = dirty_adj_qs

    fake_apps_clean_adj = SimpleNamespace(
        get_model=lambda app, name: SimpleNamespace(objects=clean_adj_mgr)
    )
    mig_0004._verify_safe_forward_0004(fake_apps_clean_adj, fake_schema)

    fake_apps_dirty_adj = SimpleNamespace(
        get_model=lambda app, name: SimpleNamespace(objects=dirty_adj_mgr)
    )
    with pytest.raises(RuntimeError, match="legacy self-approved"):
        mig_0004._verify_safe_forward_0004(fake_apps_dirty_adj, fake_schema)

    clean_tx_qs = MagicMock()
    clean_tx_qs.filter.return_value = clean_tx_qs
    clean_tx_qs.values.return_value = clean_tx_qs
    clean_tx_qs.annotate.return_value = clean_tx_qs
    clean_tx_qs.order_by.return_value = []
    clean_tx_mgr = MagicMock()
    clean_tx_mgr.using.return_value = clean_tx_qs

    multi_tx_qs = MagicMock()
    multi_tx_qs.filter.return_value = multi_tx_qs
    multi_tx_qs.values.return_value = multi_tx_qs
    multi_tx_qs.annotate.return_value = multi_tx_qs
    multi_tx_qs.order_by.return_value = [
        {"tenant_id": generate_uuid7(), "purchase_record_id": generate_uuid7()}
    ]
    multi_tx_mgr = MagicMock()
    multi_tx_mgr.using.return_value = multi_tx_qs

    fake_apps_clean_tx = SimpleNamespace(
        get_model=lambda app, name: SimpleNamespace(objects=clean_tx_mgr)
    )
    mig_0004._verify_safe_downgrade_from_0004(fake_apps_clean_tx, fake_schema)

    fake_apps_multi_tx = SimpleNamespace(
        get_model=lambda app, name: SimpleNamespace(objects=multi_tx_mgr)
    )
    with pytest.raises(RuntimeError, match="BACKUP_DISASTER_RECOVERY.md"):
        mig_0004._verify_safe_downgrade_from_0004(fake_apps_multi_tx, fake_schema)

    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    verified_ctx = VerifiedRequestTenantContext(
        tenant_id=tid,
        user=SimpleNamespace(id=uid),  # type: ignore[arg-type]
        membership=SimpleNamespace(id=mid, scope_level=ScopeLevel.TENANT),  # type: ignore[arg-type]
    )
    factory = APIRequestFactory()
    uid1 = str(generate_uuid7())
    uid2 = str(generate_uuid7())
    for bad_key in ("   ", "bad key", "bad\nkey", "k" * 161):
        req = SimpleNamespace(
            _request=factory.post(
                "/",
                {
                    "consumable_id": uid1,
                    "location_id": uid2,
                    "transaction_type": "RECEIPT",
                    "delta_quantity": "1.000",
                },
                format="json",
            ),
            headers={"Idempotency-Key": bad_key, "User-Agent": "pytest"},
            data={
                "consumable_id": uid1,
                "location_id": uid2,
                "transaction_type": "RECEIPT",
                "delta_quantity": "1.000",
            },
            user=SimpleNamespace(id=uid),
        )
        with (
            patch(
                "apps.permissions.org_views.get_verified_request_context",
                return_value=verified_ctx,
            ),
            pytest.raises(ValidationDomainError, match="Idempotency-Key"),
        ):
            StockTransactionListCreateView().post(req)  # type: ignore[arg-type]


def test_m45_mixed_resource_filerecord_and_fail_closed_auth_context_units() -> None:
    """Verify M45-SEC-01 multi-resource checks and M45-SEC-02 fail-closed contexts."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid_d1 = generate_uuid7()
    mid_d2 = generate_uuid7()
    c1 = generate_uuid7()
    d1, d2 = generate_uuid7(), generate_uuid7()
    tenant_scope = _scope(ScopeLevel.TENANT, member_id=mid_d1)
    d1_scope = _scope(
        ScopeLevel.DEPARTMENT,
        campus_ids=[str(c1)],
        dept_ids=[str(d1)],
        member_id=mid_d1,
    )
    d1_asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=c1,
        department_id=d1,
        laboratory_id=generate_uuid7(),
        category_id=generate_uuid7(),
        asset_code="AST-D1-1",
        name="D1 Scope Asset",
        qr_identifier="qr-m45-d1-mix",
    )
    d2_asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=c1,
        department_id=d2,
        laboratory_id=generate_uuid7(),
        category_id=generate_uuid7(),
        asset_code="AST-D2-1",
        name="D2 Private Asset",
        qr_identifier="qr-m45-d2-mix",
    )
    mixed_file = FileRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        module=DocumentModule.LABOPS,
        original_filename="mixed-bill.pdf",
        s3_key=f"tenants/{tid}/labops/assets/{generate_uuid7()}_mixed-bill.pdf",
        mime_type="application/pdf",
        size_bytes=512,
        upload_status=FileUploadStatus.AVAILABLE,
        uploaded_by_membership_id=mid_d1,
    )
    d2_po = PurchaseRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        supplier_id=generate_uuid7(),
        asset_id=d2_asset.id,
        purchase_date=date(2026, 12, 4),
        quantity=Decimal("1.000"),
        total_cost_paise=10000,
        invoice_file_id=mixed_file.id,
        recorded_by_membership_id=mid_d2,
    )

    # 1. Mixed-resource linking is blocked at attach_asset_document() time
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.documents.transaction.atomic", _noop_tx),
        patch("apps.labops.services.documents.Asset.objects") as m_ast,
        patch("apps.labops.services.documents.FileRecord.objects") as m_fr,
        patch("apps.labops.services.documents.AssetDocument.objects") as m_ad,
        patch("apps.labops.services.documents.MaintenanceAttachment.objects") as m_ma,
        patch("apps.labops.services.documents.CalibrationRecord.objects") as m_cal,
        patch("apps.labops.services.documents.PurchaseRecord.objects") as m_po,
    ):
        m_ast.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            d1_asset
        )
        m_fr.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            mixed_file
        )
        ad_flt = m_ad.for_tenant.return_value.filter.return_value
        ad_flt.filter.return_value.exists.return_value = False
        ad_flt.exclude.return_value.exists.return_value = False
        m_ma.for_tenant.return_value.filter.return_value.exists.return_value = False
        m_cal.for_tenant.return_value.filter.return_value.exists.return_value = False
        m_po.for_tenant.return_value.filter.return_value.exists.return_value = True
        with pytest.raises(DuplicateResourceError, match="purchase record"):
            attach_asset_document(
                tenant_id=tid,
                asset_id=d1_asset.id,
                file_record_id=mixed_file.id,
                document_type=AssetDocumentType.INVOICE,
                title="Cross-linked bill",
                scope=d1_scope,
                actor_user_id=uid,
                actor_membership_id=mid_d1,
            )

    # 2. Even if DB rows link one FileRecord to in-scope AssetDocument AND
    # out-of-scope PurchaseRecord, authorizer must not early return.
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.documents.AssetDocument.objects") as m_ad,
        patch("apps.labops.services.documents.MaintenanceAttachment.objects") as m_ma,
        patch("apps.labops.services.documents.CalibrationRecord.objects") as m_cal,
        patch("apps.labops.services.documents.PurchaseRecord.objects") as m_po,
        patch("apps.labops.services.documents.Asset.objects") as m_ast,
    ):
        m_ad.for_tenant.return_value.filter.return_value.values_list.return_value = [
            d1_asset.id
        ]
        m_ma.for_tenant.return_value.filter.return_value.values_list.return_value = []
        m_cal.for_tenant.return_value.filter.return_value.values_list.return_value = []
        po_qs = MagicMock()
        po_qs.__iter__.side_effect = lambda: iter([d2_po])
        m_po.for_tenant.return_value.filter.return_value = po_qs
        m_ast.for_tenant.return_value.filter.side_effect = [
            [d1_asset],
            SimpleNamespace(first=lambda: d2_asset),
        ]
        with pytest.raises(PermissionDeniedDomainError, match="purchase invoice"):
            authorize_labops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.LABOPS,
                    caller_membership_id=mid_d1,
                    caller_scope=d1_scope,
                    write=False,
                    file_record=mixed_file,
                    caller_permissions=frozenset(
                        {"labops.assets.view", "labops.inventory.view"}
                    ),
                )
            )

    # 3. Missing caller_scope / caller_permissions fail closed unless trusted_internal
    with pytest.raises(PermissionDeniedDomainError, match="workspace scope"):
        authorize_labops_document_access(
            DocumentAuthorizationContext(
                tenant_id=tid,
                module=DocumentModule.LABOPS,
                caller_membership_id=mid_d1,
                caller_scope=None,
                write=False,
                file_record=mixed_file,
                caller_permissions=frozenset({"labops.assets.view"}),
            )
        )
    with pytest.raises(PermissionDeniedDomainError, match="RBAC permissions"):
        authorize_labops_document_access(
            DocumentAuthorizationContext(
                tenant_id=tid,
                module=DocumentModule.LABOPS,
                caller_membership_id=mid_d1,
                caller_scope=tenant_scope,
                write=True,
                resource_type="purchase_invoices",
                caller_permissions=None,
            )
        )
    # Explicit trusted_internal=True permits trusted internal authorization context
    authorize_labops_document_access(
        DocumentAuthorizationContext(
            tenant_id=tid,
            module=DocumentModule.LABOPS,
            caller_membership_id=None,
            caller_scope=None,
            write=False,
            file_record=mixed_file,
            caller_permissions=None,
            trusted_internal=True,
        )
    )

    # 4. create_presigned_upload & create_download_url invoke LabOps authorizer even
    # when caller_scope=None, failing closed instead of skipping authorizer checks
    unlinked_inv = FileRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        module=DocumentModule.LABOPS,
        original_filename="staged-bill.pdf",
        s3_key=f"tenants/{tid}/labops/purchase_invoices/{generate_uuid7()}_staged.pdf",
        mime_type="application/pdf",
        size_bytes=256,
        upload_status=FileUploadStatus.AVAILABLE,
        uploaded_by_membership_id=mid_d1,
    )
    with (
        patch("apps.documents.services.active_tenant_id", return_value=tid),
        patch("apps.labops.services.documents.PurchaseRecord.objects") as m_po,
    ):
        m_po.for_tenant.return_value.filter.return_value.exists.return_value = False
        with pytest.raises(PermissionDeniedDomainError, match="workspace scope"):
            create_presigned_upload(
                tenant_id=tid,
                module=DocumentModule.LABOPS,
                resource_type="purchase_invoices",
                original_filename="bill.pdf",
                mime_type="application/pdf",
                size_bytes=512,
                uploaded_by_membership_id=mid_d1,
                caller_scope=None,
                caller_permissions=frozenset({"labops.suppliers.manage"}),
            )
        with pytest.raises(PermissionDeniedDomainError, match="RBAC permissions"):
            create_presigned_upload(
                tenant_id=tid,
                module=DocumentModule.LABOPS,
                resource_type="purchase_invoices",
                original_filename="bill.pdf",
                mime_type="application/pdf",
                size_bytes=512,
                uploaded_by_membership_id=mid_d1,
                caller_scope=tenant_scope,
                caller_permissions=None,
            )

        with patch("apps.documents.services.FileRecord.objects") as m_fr:
            m_fr.filter.return_value.first.return_value = unlinked_inv
            with pytest.raises(PermissionDeniedDomainError, match="workspace scope"):
                create_download_url(
                    tenant_id=tid,
                    file_record_id=unlinked_inv.id,
                    caller_permissions=frozenset({"labops.inventory.view"}),
                    caller_scope=None,
                )
            # TENANT member lacking purchase permissions cannot download staged bill
            with pytest.raises(PermissionDeniedDomainError, match="inventory\\.view"):
                create_download_url(
                    tenant_id=tid,
                    file_record_id=unlinked_inv.id,
                    caller_permissions=frozenset({"labops.assets.view"}),
                    caller_scope=tenant_scope,
                    caller_membership_id=mid_d2,
                )
