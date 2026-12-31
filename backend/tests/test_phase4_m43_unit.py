"""Offline unit, RBAC, scope, quota, concurrency & security tests for M4.3."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.accounts.models import UserStatus
from apps.core.exceptions import (
    AssetHasHistoryError,
    LabOpsAPIError,
    PermissionDeniedDomainError,
    QuotaExceededError,
    ResourceNotFoundDomainError,
    ServiceUnavailableDomainError,
    SubscriptionExpiredError,
    ValidationDomainError,
)
from apps.core.middleware import bind_verified_request_context
from apps.core.models import generate_uuid7
from apps.core.quotas import (
    clear_entitlement_usage_counters,
    entitlement_usage_counters_scope,
    get_commercial_quota_provider,
    get_entitlement_usage_counter,
    quota_fail_closed_scope,
    register_commercial_quota_provider,
    restore_entitlement_usage_counters,
    snapshot_entitlement_usage_counters,
)
from apps.core.tenancy import _CURRENT_TENANT_ID, TenantContextMissingError
from apps.documents.models import DocumentModule, FileRecord, FileUploadStatus
from apps.documents.services import (
    DocumentAuthorizationContext,
    get_module_document_authorizer,
)
from apps.labops.apps import LabOpsConfig
from apps.labops.concurrency import assert_expected_updated_at, require_matching_tenant
from apps.labops.enums import (
    AssetBookingMode,
    AssetCondition,
    AssetDocumentType,
    AssetOperationalStatus,
    BookingStatus,
    LaboratoryStatus,
)
from apps.labops.events import (
    BookingImpactSummary,
    BookingRestorationSummary,
    flag_impacted_bookings_and_notify,
)
from apps.labops.exceptions import (
    ConcurrentModificationError,
    DuplicateResourceError,
    InvalidStateTransitionError,
)
from apps.labops.models import Asset, AssetCategory, Laboratory, LaboratoryType
from apps.labops.quota_guards import (
    ASSET_QUOTA_KEY,
    LABORATORY_QUOTA_KEY,
    assert_labops_quota,
    count_billable_laboratories,
    count_non_retired_assets,
)
from apps.labops.selectors import (
    compute_effective_asset_bookable,
    get_asset_category,
    get_asset_for_scope,
    get_asset_history,
    get_laboratory_for_scope,
    get_laboratory_type,
    list_active_suppliers,
    list_asset_categories,
    list_assets,
    list_laboratories,
    list_laboratory_types,
    list_scoped_asset_documents,
    resolve_asset_by_qr_or_code,
)
from apps.labops.serializers import (
    AssetCreateSerializer,
    AssetUpdateSerializer,
    LaboratoryUpdateSerializer,
    render_qr_svg,
)
from apps.labops.services.assets import (
    decommission_asset,
    delete_draft_asset,
    generate_opaque_qr_identifier,
    reactivate_asset,
    regenerate_asset_qr,
    register_asset,
    transition_asset_status,
    update_asset,
)
from apps.labops.services.documents import (
    attach_asset_document,
    authorize_labops_document_access,
    create_asset_document_download_url,
    create_asset_document_upload_url,
    detach_asset_document,
)
from apps.labops.services.laboratories import create_laboratory, update_laboratory
from apps.labops.services.taxonomy import (
    create_asset_category,
    create_laboratory_type,
    delete_asset_category,
    delete_laboratory_type,
    update_asset_category,
    update_laboratory_type,
)
from apps.labops.services.transfers import (
    assign_asset_custodian,
    transfer_asset,
    unassign_asset_custodian,
)
from apps.labops.views import (
    AssetAssignView,
    AssetCategoryListCreateView,
    AssetDecommissionView,
    AssetDetailView,
    AssetDocumentDetailView,
    AssetDocumentDownloadUrlView,
    AssetDocumentListAttachView,
    AssetDocumentUploadUrlView,
    AssetHistoryView,
    AssetListCreateView,
    AssetReactivateView,
    AssetRegenerateQrView,
    AssetResolveQrView,
    AssetTransferView,
    AssetTransitionStatusView,
    AssetUnassignView,
    LaboratoryDetailView,
    LaboratoryListCreateView,
    LaboratoryTypeDetailView,
    LaboratoryTypeListCreateView,
    SupplierSelectorListView,
)
from apps.notifications.models import Notification, NotificationCategory
from apps.notifications.services import (
    _format_event_copy,
    categorize_event_type,
    handle_outbox_event_for_notifications,
)
from apps.organizations.models import MembershipStatus, OrgUnitStatus, ScopeLevel
from apps.outbox.registry import outbox_registry
from apps.permissions.evaluator import EvaluatedRBAC, ScopeResolver
from apps.subscriptions.models import EntitlementSource, SubscriptionStatus
from apps.subscriptions.services import (
    DatabaseCommercialQuotaProvider,
    compute_entitlement_usage,
)

pytestmark = pytest.mark.unit


def _wire_asset_locks(
    m_ast: Any,
    m_lab: Any,
    *,
    extra_labs: tuple[Any, ...] = (),
    extra_lab_fn: Any | None = None,
) -> Any:
    """Wire offline mock chain for canonical Laboratory -> Asset lock helpers."""
    ast_lock = m_ast.for_tenant.return_value.select_for_update.return_value
    ast_first = ast_lock.filter.return_value.first
    m_ast.for_tenant.return_value.filter.return_value.only.return_value.first.side_effect = (  # noqa: E501
        lambda: ast_first()
    )

    def _ordered_labs(*_args: Any, **_kwargs: Any) -> list[Any]:
        cur = ast_first()
        labs_list: list[Any] = list(extra_labs)
        if extra_lab_fn is not None:
            dyn_lab = extra_lab_fn()
            if dyn_lab is not None and not any(
                getattr(item, "id", None) == dyn_lab.id for item in labs_list
            ):
                labs_list.append(dyn_lab)
        cur_lab_id = getattr(cur, "laboratory_id", None) if cur is not None else None
        if cur_lab_id is not None and not any(
            getattr(item, "id", None) == cur_lab_id for item in labs_list
        ):
            labs_list.append(
                SimpleNamespace(
                    id=cur_lab_id,
                    status=LaboratoryStatus.ACTIVE,
                    is_bookable=True,
                    lock_contained_assets=False,
                    incharge_membership_id=None,
                )
            )
        return labs_list

    m_lab.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by.side_effect = (  # noqa: E501
        _ordered_labs
    )
    return ast_lock


@contextmanager
def _tenant_ctx(tid: uuid.UUID) -> Iterator[uuid.UUID]:
    token = _CURRENT_TENANT_ID.set(tid)
    try:
        yield tid
    finally:
        _CURRENT_TENANT_ID.reset(token)


@contextmanager
def _noop_tx() -> Iterator[None]:
    yield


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
        scoped_campus_ids=campus_ids or [],
        scoped_department_ids=dept_ids or [],
        primary_campus_id=uuid.UUID(campus_ids[0]) if campus_ids else None,
        primary_department_id=uuid.UUID(dept_ids[0]) if dept_ids else None,
    )
    return ScopeResolver(member)  # type: ignore[arg-type]


def test_quota_registration_counters_and_fail_closed_behavior() -> None:
    """Verify startup counter registration, quota filtering, and fail-closed guards."""
    tid = generate_uuid7()
    prev_provider = get_commercial_quota_provider()
    prev_counters = snapshot_entitlement_usage_counters()
    clear_entitlement_usage_counters()

    try:
        # 1. Fail-closed when provider or counter missing
        register_commercial_quota_provider(None)
        with _tenant_ctx(tid), pytest.raises(ServiceUnavailableDomainError):
            assert_labops_quota(
                tenant_id=tid,
                entitlement_key=LABORATORY_QUOTA_KEY,
            )

        register_commercial_quota_provider(DatabaseCommercialQuotaProvider())
        with _tenant_ctx(tid), pytest.raises(ServiceUnavailableDomainError):
            assert_labops_quota(
                tenant_id=tid,
                entitlement_key=LABORATORY_QUOTA_KEY,
            )

        # 2. LabOpsConfig.ready() registers both usage counters & doc authorizer
        LabOpsConfig("apps.labops", __import__("apps.labops")).ready()
        assert (
            get_entitlement_usage_counter(LABORATORY_QUOTA_KEY)
            is count_billable_laboratories
        )
        assert (
            get_entitlement_usage_counter(ASSET_QUOTA_KEY) is count_non_retired_assets
        )
        assert (
            get_module_document_authorizer(DocumentModule.LABOPS)
            is authorize_labops_document_access
        )

        # 3. Counter query filters: labs ACTIVE+MAINT; assets exclude retired
        with (
            _tenant_ctx(tid),
            patch("apps.labops.quota_guards.Laboratory.objects") as mock_lab_mgr,
            patch("apps.labops.quota_guards.Asset.objects") as mock_asset_mgr,
        ):
            lab_qs = mock_lab_mgr.for_tenant.return_value.filter.return_value
            asset_qs = mock_asset_mgr.for_tenant.return_value.exclude.return_value
            lab_qs.count.return_value = 3
            asset_qs.count.return_value = 9
            assert count_billable_laboratories(tenant_id=tid) == 3
            assert count_non_retired_assets(tenant_id=tid) == 9
            filter_kw = mock_lab_mgr.for_tenant.return_value.filter.call_args.kwargs
            assert set(filter_kw["status__in"]) == {
                LaboratoryStatus.ACTIVE,
                LaboratoryStatus.UNDER_MAINTENANCE,
            }
            exclude_kw = mock_asset_mgr.for_tenant.return_value.exclude.call_args.kwargs
            assert set(exclude_kw["operational_status__in"]) == {
                AssetOperationalStatus.DECOMMISSIONED,
                AssetOperationalStatus.DISPOSED,
            }

        # 4. DatabaseCommercialQuotaProvider fails closed under strict scope
        provider = DatabaseCommercialQuotaProvider()
        unregistered_sentinel = "unregistered_layer2_sentinel"
        # M4.1 compat: plain compute_entitlement_usage stays 0 for unregistered keys
        with _tenant_ctx(tid):
            assert (
                compute_entitlement_usage(
                    tenant_id=tid, entitlement_key=unregistered_sentinel
                )
                == 0
            )

        # Unregistered Layer-2 sentinel key fails closed under strict scope
        with (
            _tenant_ctx(tid),
            quota_fail_closed_scope(True),
            patch("apps.subscriptions.services._acquire_quota_lock"),
            patch(
                "apps.subscriptions.services._compute_live_subscription_state",
                return_value=(None, None),
            ),
            pytest.raises(ServiceUnavailableDomainError, match="not registered"),
        ):
            provider.check_and_reserve_quota(
                tenant_id=tid,
                entitlement_key=unregistered_sentinel,
                requested_delta=1,
                lock_for_update=True,
            )

        # Missing Subscription fails closed under strict scope
        with (
            _tenant_ctx(tid),
            quota_fail_closed_scope(True),
            patch("apps.subscriptions.services._acquire_quota_lock"),
            patch(
                "apps.subscriptions.services._compute_live_subscription_state",
                return_value=(None, None),
            ),
            patch(
                "apps.subscriptions.services._load_effective_subscription",
                return_value=None,
            ),
            pytest.raises(SubscriptionExpiredError),
        ):
            provider.check_and_reserve_quota(
                tenant_id=tid,
                entitlement_key=LABORATORY_QUOTA_KEY,
                requested_delta=1,
                lock_for_update=True,
            )

        # Missing entitlement on active Sub fails closed with QuotaExceededError
        active_sub = SimpleNamespace(
            id=generate_uuid7(), status=SubscriptionStatus.ACTIVE
        )
        qs_none = MagicMock()
        qs_none.filter.return_value.first.return_value = None
        with (
            _tenant_ctx(tid),
            quota_fail_closed_scope(True),
            patch("apps.subscriptions.services._acquire_quota_lock"),
            patch(
                "apps.subscriptions.services._compute_live_subscription_state",
                return_value=(None, None),
            ),
            patch(
                "apps.subscriptions.services._load_effective_subscription",
                return_value=active_sub,
            ),
            patch(
                "apps.subscriptions.services.SubscriptionEntitlement.objects.for_tenant",
                return_value=qs_none,
            ),
            patch(
                "apps.subscriptions.services.compute_entitlement_usage", return_value=0
            ),
            pytest.raises(QuotaExceededError, match="not configured"),
        ):
            provider.check_and_reserve_quota(
                tenant_id=tid,
                entitlement_key=ASSET_QUOTA_KEY,
                requested_delta=1,
                lock_for_update=True,
            )
    finally:
        restore_entitlement_usage_counters(prev_counters)
        register_commercial_quota_provider(prev_provider)


def test_concurrency_helpers_and_protected_patch_serializer_guards() -> None:
    """Verify expected_updated_at UTC comparison and PATCH protected-field blocks."""
    tid = generate_uuid7()
    rid = generate_uuid7()
    with pytest.raises(TenantContextMissingError):
        require_matching_tenant(tid)

    ts = datetime(2026, 12, 2, 10, 0, 0, 123456, tzinfo=UTC)
    assert_expected_updated_at(
        current_updated_at=ts,
        expected_updated_at=datetime(2026, 12, 2, 10, 0, 0, 123456),
        resource_type="asset",
        resource_id=rid,
    )
    with pytest.raises(ConcurrentModificationError) as exc:
        assert_expected_updated_at(
            current_updated_at=ts,
            expected_updated_at=ts - timedelta(seconds=1),
            resource_type="asset",
            resource_id=rid,
        )
    assert exc.value.status_code == 409
    assert exc.value.error_code == "OPTIMISTIC_CONCURRENCY_CONFLICT"

    # Serializers reject protected lifecycle/hierarchy/QR mutations
    ser_lab = LaboratoryUpdateSerializer(
        data={
            "expected_updated_at": ts.isoformat(),
            "campus_id": str(generate_uuid7()),
        },
        partial=True,
    )
    assert not ser_lab.is_valid()
    assert "campus_id" in ser_lab.errors

    ser_asset_create = AssetCreateSerializer(
        data={
            "laboratory_id": str(generate_uuid7()),
            "category_id": str(generate_uuid7()),
            "asset_code": "AST-1",
            "name": "Scope",
            "operational_status": "DISPOSED",
        }
    )
    assert not ser_asset_create.is_valid()
    assert "operational_status" in ser_asset_create.errors

    for bad_field, bad_val in (
        ("operational_status", "DISPOSED"),
        ("laboratory_id", str(generate_uuid7())),
        ("qr_identifier", "FORGED"),
        ("campus_id", str(generate_uuid7())),
        ("department_id", str(generate_uuid7())),
    ):
        ser_upd = AssetUpdateSerializer(
            data={"expected_updated_at": ts.isoformat(), bad_field: bad_val},
            partial=True,
        )
        assert not ser_upd.is_valid()
        assert bad_field in ser_upd.errors


def test_taxonomy_permissions_cycle_guards_and_crud() -> None:
    """Verify TENANT-only taxonomy writes, read access, cycle & in-use checks."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    dept_scope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(generate_uuid7())])
    tenant_scope = _scope(ScopeLevel.TENANT, member_id=mid)

    with _tenant_ctx(tid):
        # Department-scoped managers cannot mutate shared taxonomy
        with pytest.raises(PermissionDeniedDomainError):
            create_laboratory_type(
                tenant_id=tid,
                code="BIO",
                name="Bio Lab",
                scope=dept_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(PermissionDeniedDomainError):
            create_asset_category(
                tenant_id=tid,
                code="MIC",
                name="Microscopes",
                scope=dept_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Duplicate & success on LaboratoryType
        lt_obj = LaboratoryType(
            id=generate_uuid7(), tenant_id=tid, code="OPT", name="Optics"
        )
        with (
            patch("apps.labops.services.taxonomy.transaction.atomic", _noop_tx),
            patch("apps.labops.services.taxonomy.LaboratoryType.objects") as mock_ltm,
            patch(
                "apps.labops.services.taxonomy.AuditService.log_tenant_event"
            ) as mock_aud,
        ):
            lt_qs = mock_ltm.for_tenant.return_value.select_for_update.return_value
            lt_qs.filter.return_value.exists.return_value = False
            mock_ltm.create.return_value = lt_obj
            created = create_laboratory_type(
                tenant_id=tid,
                code="opt",
                name="Optics",
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert created.code == "OPT"
            mock_aud.assert_called_once()

            lt_qs.filter.return_value.exists.return_value = True
            with pytest.raises(DuplicateResourceError):
                create_laboratory_type(
                    tenant_id=tid,
                    code="OPT",
                    name="Duplicate Optics",
                    scope=tenant_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        # Deleting in-use LaboratoryType or AssetCategory fails cleanly with 409
        with (
            patch("apps.labops.services.taxonomy.transaction.atomic", _noop_tx),
            patch("apps.labops.services.taxonomy.LaboratoryType.objects") as mock_ltm,
            patch("apps.labops.services.taxonomy.Laboratory.objects") as mock_lm,
            pytest.raises(DuplicateResourceError),
        ):
            lt_qs = mock_ltm.for_tenant.return_value.select_for_update.return_value
            lt_qs.filter.return_value.first.return_value = lt_obj
            mock_lm.for_tenant.return_value.filter.return_value.exists.return_value = (
                True
            )
            delete_laboratory_type(
                tenant_id=tid,
                type_id=lt_obj.id,
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # AssetCategory cycle detection A -> B -> A
        cat_a_id = generate_uuid7()
        cat_b_id = generate_uuid7()
        cat_a = AssetCategory(id=cat_a_id, tenant_id=tid, code="C1", name="Root")
        cat_b = AssetCategory(
            id=cat_b_id, tenant_id=tid, parent_id=cat_a_id, code="C2", name="Child"
        )

        def _lookup_cat(**kw: Any) -> Any:
            cid = kw.get("id")
            if cid == cat_b_id:
                obj: AssetCategory | None = cat_b
            elif cid == cat_a_id:
                obj = cat_a
            else:
                obj = None
            return SimpleNamespace(only=lambda *_: SimpleNamespace(first=lambda: obj))

        with (
            patch("apps.labops.services.taxonomy.transaction.atomic", _noop_tx),
            patch("apps.labops.services.taxonomy.AssetCategory.objects") as mock_cm,
            pytest.raises(ValidationDomainError, match="cycle"),
        ):
            cm_qs = mock_cm.for_tenant.return_value.select_for_update.return_value
            cm_qs.filter.return_value.first.return_value = cat_a
            mock_cm.for_tenant.return_value.filter.side_effect = _lookup_cat
            update_asset_category(
                tenant_id=tid,
                category_id=cat_a_id,
                parent_id=cat_b_id,
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )


def test_laboratory_quota_scope_and_outage_impact_logic() -> None:
    """Verify lab create quota skip for INACTIVE, reactivation & booking impact."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    ltid = generate_uuid7()
    tenant_scope = _scope(ScopeLevel.TENANT, member_id=mid)
    other_dept_scope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(generate_uuid7())])

    with _tenant_ctx(tid):
        # Out-of-scope blocked cleanly
        with (
            patch("apps.labops.services.laboratories.Campus.objects") as mock_c,
            patch("apps.labops.services.laboratories.Department.objects") as mock_d,
            pytest.raises(PermissionDeniedDomainError),
        ):
            mock_c.filter.return_value.only.return_value.first.return_value = (
                SimpleNamespace(id=cid, status=OrgUnitStatus.ACTIVE)
            )
            mock_d.filter.return_value.only.return_value.first.return_value = (
                SimpleNamespace(id=did, status=OrgUnitStatus.ACTIVE)
            )
            create_laboratory(
                tenant_id=tid,
                campus_id=cid,
                department_id=did,
                laboratory_type_id=ltid,
                code="L1",
                name="Lab 1",
                scope=other_dept_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Creating INACTIVE lab does NOT invoke assert_labops_quota
        lab_inact = Laboratory(
            id=generate_uuid7(),
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            laboratory_type_id=ltid,
            code="L-INACT",
            name="Inactive Reserve",
            status=LaboratoryStatus.INACTIVE,
        )
        with (
            patch("apps.labops.services.laboratories.transaction.atomic", _noop_tx),
            patch(
                "apps.labops.services.laboratories.assert_labops_quota"
            ) as mock_quota,
            patch("apps.labops.services.laboratories._validate_lab_hierarchy"),
            patch("apps.labops.services.laboratories._validate_incharge_member"),
            patch("apps.labops.services.laboratories.Laboratory.objects") as mock_lm,
            patch("apps.labops.services.laboratories.AuditService.log_tenant_event"),
            patch("apps.labops.services.laboratories.OutboxService.publish"),
        ):
            lm_qs = mock_lm.for_tenant.return_value.select_for_update.return_value
            lm_qs.filter.return_value.exists.return_value = False
            mock_lm.create.return_value = lab_inact
            create_laboratory(
                tenant_id=tid,
                campus_id=cid,
                department_id=did,
                laboratory_type_id=ltid,
                code="L-INACT",
                name="Inactive Reserve",
                status_value=LaboratoryStatus.INACTIVE,
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            mock_quota.assert_not_called()

        # Updating INACTIVE -> UNDER_MAINTENANCE reserves quota & flags impact
        ts = timezone.now()
        lab_live = Laboratory(
            id=lab_inact.id,
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            laboratory_type_id=ltid,
            code="L-INACT",
            name="Reserve Lab",
            status=LaboratoryStatus.INACTIVE,
            is_bookable=True,
            lock_contained_assets=True,
        )
        lab_live.updated_at = ts
        with (
            patch("apps.labops.services.laboratories.transaction.atomic", _noop_tx),
            patch(
                "apps.labops.services.laboratories.assert_labops_quota"
            ) as mock_quota,
            patch("apps.labops.services.laboratories.Laboratory.objects") as mock_lm,
            patch.object(lab_live, "full_clean"),
            patch.object(lab_live, "save"),
            patch("apps.labops.services.laboratories.AuditService.log_tenant_event"),
            patch("apps.labops.services.laboratories.OutboxService.publish"),
        ):
            lm_qs = mock_lm.for_tenant.return_value.select_for_update.return_value
            lm_qs.filter.return_value.first.return_value = lab_live
            res = update_laboratory(
                tenant_id=tid,
                laboratory_id=lab_live.id,
                expected_updated_at=ts,
                status_value=LaboratoryStatus.UNDER_MAINTENANCE,
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            mock_quota.assert_called_once()
            assert res.laboratory.status == LaboratoryStatus.UNDER_MAINTENANCE


def test_asset_lifecycle_draft_delete_qr_and_transfer_units() -> None:
    """Verify QR entropy/SVG, draft delete rules, DISPOSED lock, transfer & bookings."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    lab1_id = generate_uuid7()
    lab2_id = generate_uuid7()
    cat_id = generate_uuid7()
    tenant_scope = _scope(ScopeLevel.TENANT, member_id=mid)

    qr1 = generate_opaque_qr_identifier()
    qr2 = generate_opaque_qr_identifier()
    assert qr1.startswith("LABOPS-QR-") and len(qr1) <= 64 and qr1 != qr2
    svg = render_qr_svg(qr1)
    assert "<svg" in svg and render_qr_svg("") == ""

    ts = timezone.now()
    asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_id=lab1_id,
        category_id=cat_id,
        asset_code="AST-001",
        name="Spectrometer",
        condition=AssetCondition.GOOD,
        operational_status=AssetOperationalStatus.ACTIVE,
        qr_identifier=qr1,
        is_bookable=True,
        booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
    )
    asset.updated_at = ts

    with _tenant_ctx(tid):
        # 1. Draft delete blocks when history exists; succeeds when empty
        with (
            patch("apps.labops.services.assets.transaction.atomic", _noop_tx),
            patch("apps.labops.services.assets.Asset.objects") as mock_am,
            patch("apps.labops.services.assets.Laboratory.objects") as mock_lm,
            patch(
                "apps.labops.services.assets._has_operational_history",
                return_value=True,
            ),
            pytest.raises(AssetHasHistoryError),
        ):
            am_qs = _wire_asset_locks(mock_am, mock_lm)
            am_qs.filter.return_value.first.return_value = asset
            delete_draft_asset(
                tenant_id=tid,
                asset_id=asset.id,
                expected_updated_at=ts,
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        with (
            patch("apps.labops.services.assets.transaction.atomic", _noop_tx),
            patch("apps.labops.services.assets.Asset.objects") as mock_am,
            patch("apps.labops.services.assets.Laboratory.objects") as mock_lm,
            patch(
                "apps.labops.services.assets._has_operational_history",
                return_value=False,
            ),
            patch.object(asset, "delete") as mock_del,
            patch("apps.labops.services.assets.AuditService.log_tenant_event"),
            patch("apps.labops.services.assets.OutboxService.publish"),
        ):
            am_qs = _wire_asset_locks(mock_am, mock_lm)
            am_qs.filter.return_value.first.return_value = asset
            delete_draft_asset(
                tenant_id=tid,
                asset_id=asset.id,
                expected_updated_at=ts,
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            mock_del.assert_called_once()

        # 2. DISPOSED asset is permanently terminal across all mutations
        disposed_asset = Asset(
            id=generate_uuid7(),
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            laboratory_id=lab1_id,
            category_id=cat_id,
            asset_code="AST-DISP",
            name="Disposed Scope",
            operational_status=AssetOperationalStatus.DISPOSED,
            qr_identifier=qr2,
        )
        disposed_asset.updated_at = ts

        with (
            patch("apps.labops.services.assets.transaction.atomic", _noop_tx),
            patch("apps.labops.services.assets.Asset.objects") as mock_am,
            patch("apps.labops.services.assets.Laboratory.objects") as mock_lm,
        ):
            am_qs = _wire_asset_locks(mock_am, mock_lm)
            am_qs.filter.return_value.first.return_value = disposed_asset
            mock_am.for_tenant.return_value.filter.return_value.first.return_value = (
                disposed_asset
            )
            with pytest.raises(InvalidStateTransitionError):
                update_asset(
                    tenant_id=tid,
                    asset_id=disposed_asset.id,
                    expected_updated_at=ts,
                    name="New Name",
                    scope=tenant_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(InvalidStateTransitionError):
                transition_asset_status(
                    tenant_id=tid,
                    asset_id=disposed_asset.id,
                    to_status=AssetOperationalStatus.ACTIVE,
                    reason="Cannot return",
                    expected_updated_at=ts,
                    scope=tenant_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(InvalidStateTransitionError):
                reactivate_asset(
                    tenant_id=tid,
                    asset_id=disposed_asset.id,
                    reason="Attempt reactivate",
                    expected_updated_at=ts,
                    scope=tenant_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(InvalidStateTransitionError):
                regenerate_asset_qr(
                    tenant_id=tid,
                    asset_id=disposed_asset.id,
                    reason="Rotate",
                    expected_updated_at=ts,
                    scope=tenant_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        # 3. transition-status blocks direct DECOMMISSIONED/DISPOSED bypass with 403
        with pytest.raises(PermissionDeniedDomainError):
            transition_asset_status(
                tenant_id=tid,
                asset_id=asset.id,
                to_status=AssetOperationalStatus.DISPOSED,
                reason="Attempt bypass",
                expected_updated_at=ts,
                scope=tenant_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # 4. Transfer checks destination scope, closes assignments & flags bookings
        dest_lab = Laboratory(
            id=lab2_id,
            tenant_id=tid,
            campus_id=cid,
            department_id=generate_uuid7(),
            laboratory_type_id=generate_uuid7(),
            code="L2",
            name="Laser Lab",
            status=LaboratoryStatus.ACTIVE,
        )
        dept1_only = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did)])
        with (
            patch("apps.labops.services.transfers.transaction.atomic", _noop_tx),
            patch("apps.labops.services.transfers.Asset.objects") as mock_am,
            patch("apps.labops.services.transfers.Laboratory.objects") as mock_lm,
            pytest.raises(PermissionDeniedDomainError, match="Destination"),
        ):
            am_qs = _wire_asset_locks(mock_am, mock_lm, extra_labs=(dest_lab,))
            am_qs.filter.return_value.first.return_value = asset
            mock_lm.for_tenant.return_value.filter.return_value.first.return_value = (
                dest_lab
            )
            transfer_asset(
                tenant_id=tid,
                asset_id=asset.id,
                to_laboratory_id=lab2_id,
                reason="Cross-dept unauthorized",
                expected_updated_at=ts,
                scope=dept1_only,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Effective bookability reflects FOLLOW_LAB_LOCK when parent lab in maintenance
        lab_maint = Laboratory(
            id=lab1_id,
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            laboratory_type_id=generate_uuid7(),
            code="L1",
            name="Lab 1",
            status=LaboratoryStatus.UNDER_MAINTENANCE,
            is_bookable=True,
            lock_contained_assets=True,
        )
        assert (
            compute_effective_asset_bookable(asset=asset, laboratory=lab_maint) is False
        )
        asset.booking_mode = AssetBookingMode.EXCLUSIVE_INDEPENDENT
        assert (
            compute_effective_asset_bookable(asset=asset, laboratory=lab_maint) is True
        )


def test_booking_impact_notification_formatting_and_document_idor_guard() -> None:
    """Verify BOOKINGS notification mapping & LabOps generic/native doc IDOR defense."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    dept1_id = generate_uuid7()
    dept2_id = generate_uuid7()
    dept1_member_id = generate_uuid7()
    dept2_member_id = generate_uuid7()

    # 1. Notification category & copy
    assert (
        categorize_event_type("labops.booking.impact_flagged")
        == NotificationCategory.BOOKINGS
    )
    assert (
        categorize_event_type("labops.asset.transferred")
        == NotificationCategory.ORGANIZATION
    )
    ev = SimpleNamespace(
        event_type="labops.booking.impact_flagged",
        idempotency_key="ik-123",
        payload={
            "data": {
                "resource_code": "AST-01",
                "resource_name": "Laser",
                "detail_reason": "Transferred to L2",
                "action_url": "/labops/assets/123",
            }
        },
    )
    title, body, url, dedup = _format_event_copy(ev)  # type: ignore[arg-type]
    assert (
        "AST-01" in title and "remains active" in body and url == "/labops/assets/123"
    )
    assert dedup == "ik-123"

    # 2. Booking impact helper sets impact_flagged=True without cancelling status
    requester_1 = generate_uuid7()
    b1 = SimpleNamespace(
        id=generate_uuid7(),
        status=BookingStatus.APPROVED,
        impact_flagged=False,
        requested_by_membership_id=requester_1,
        save=MagicMock(),
    )
    with (
        _tenant_ctx(tid),
        patch("apps.labops.events.Booking.objects") as mock_bm,
        patch("apps.labops.events.AuditService.log_tenant_event"),
        patch("apps.labops.events.OutboxService.publish") as mock_pub,
    ):
        bm_qs = mock_bm.for_tenant.return_value.select_for_update.return_value
        bm_qs.filter.return_value.order_by.return_value = [b1]
        summary = flag_impacted_bookings_and_notify(
            tenant_id=tid,
            resource_type="asset",
            resource_id=generate_uuid7(),
            resource_code="AST-01",
            resource_name="Laser",
            impact_reason="TRANSFERRED",
            actor_user_id=uid,
            actor_membership_id=dept1_member_id,
            asset_ids=[generate_uuid7()],
        )
        assert summary.impacted_count == 1
        assert b1.impact_flagged is True
        assert b1.status == BookingStatus.APPROVED
        mock_pub.assert_called_once()
        assert mock_pub.call_args.kwargs["data"]["recipient_membership_ids"] == [
            str(requester_1)
        ]

    # 3. Document scope authorizer blocks Dept 2 accessing Dept 1 asset file
    dept1_asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=generate_uuid7(),
        department_id=dept1_id,
        laboratory_id=generate_uuid7(),
        category_id=generate_uuid7(),
        asset_code="AST-D1",
        name="Dept 1 Scope",
        qr_identifier="QR-D1",
    )
    dept2_scope = _scope(
        ScopeLevel.DEPARTMENT, dept_ids=[str(dept2_id)], member_id=dept2_member_id
    )
    frec = FileRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        module=DocumentModule.LABOPS,
        original_filename="manual.pdf",
        s3_key="k",
        mime_type="application/pdf",
        size_bytes=128,
        upload_status=FileUploadStatus.AVAILABLE,
        uploaded_by_membership_id=dept1_member_id,
    )
    with (
        _tenant_ctx(tid),
        patch("apps.labops.services.documents.AssetDocument.objects") as mock_adm,
        patch("apps.labops.services.documents.Asset.objects") as mock_am,
        pytest.raises(PermissionDeniedDomainError),
    ):
        adm_filter = mock_adm.for_tenant.return_value.filter.return_value
        adm_filter.values_list.return_value = [dept1_asset.id]
        mock_am.for_tenant.return_value.filter.return_value = [dept1_asset]
        authorize_labops_document_access(
            DocumentAuthorizationContext(
                tenant_id=tid,
                module=DocumentModule.LABOPS,
                caller_membership_id=dept2_member_id,
                caller_scope=dept2_scope,
                write=False,
                file_record=frec,
                caller_permissions=frozenset({"labops.assets.view"}),
            )
        )


def test_http_views_permissions_delete_header_and_suppliers() -> None:
    """Verify M4.3 DRF views permission mapping, DELETE header & responses."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    factory = APIRequestFactory()

    def _make_req(
        method: str,
        path: str,
        perms: frozenset[str],
        data: Any = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        req_fn = getattr(factory, method.lower())
        kwargs = {"format": "json"} if data is not None else {}
        req = req_fn(path, data, **kwargs) if data is not None else req_fn(path)
        if headers:
            for k, v in headers.items():
                req.META[k] = v
        user = SimpleNamespace(
            id=uid,
            is_authenticated=True,
            is_platform_admin=False,
            status="ACTIVE",
            mfa_enabled=False,
        )
        membership = SimpleNamespace(
            id=mid,
            tenant_id=tid,
            status="ACTIVE",
            scope_level=ScopeLevel.TENANT,
            scoped_campus_ids=[],
            scoped_department_ids=[],
            primary_campus_id=None,
            primary_department_id=None,
            permission_version=1,
        )
        bind_verified_request_context(
            req, tenant_id=tid, user=user, membership=membership, mfa_verified=True
        )
        force_authenticate(req, user=cast(Any, user))
        any_req = cast(Any, req)
        any_req.labops_rbac = EvaluatedRBAC(
            roles=("tenant_admin",),
            permissions=perms,
            requires_mfa=False,
        )
        any_req.labops_membership = membership
        any_req.labops_scope = ScopeResolver(cast(Any, membership))
        return req

    def _eval_rbac(member: Any) -> EvaluatedRBAC:
        del member
        return EvaluatedRBAC(
            roles=("tenant_admin",),
            permissions=current_perms["val"],
            requires_mfa=False,
        )

    current_perms: dict[str, frozenset[str]] = {"val": frozenset()}
    prev_provider = get_commercial_quota_provider()
    register_commercial_quota_provider(None)
    try:
        # DELETE missing expected_updated_at -> 400
        asset_id = generate_uuid7()
        current_perms["val"] = frozenset({"labops.assets.delete"})
        req_no_ts = _make_req(
            "DELETE",
            f"/api/v1/labops/assets/{asset_id}/",
            current_perms["val"],
        )
        with (
            patch("apps.permissions.org_views.tenant_context", _tenant_ctx),
            patch(
                "apps.permissions.evaluator.evaluate_membership_rbac",
                side_effect=_eval_rbac,
            ),
            patch(
                "apps.permissions.evaluator.TenantWorkspaceMemberRequired"
                ".has_permission",
                return_value=True,
            ),
        ):
            resp_bad = AssetDetailView.as_view()(req_no_ts, asset_id=asset_id)
            assert resp_bad.status_code == 400, resp_bad.data

        # DELETE with X-Expected-Updated-At header succeeds -> 204
        req_hdr = _make_req(
            "DELETE",
            f"/api/v1/labops/assets/{asset_id}/",
            current_perms["val"],
            headers={"HTTP_X_EXPECTED_UPDATED_AT": datetime.now(UTC).isoformat()},
        )
        with (
            patch("apps.permissions.org_views.tenant_context", _tenant_ctx),
            patch(
                "apps.permissions.evaluator.evaluate_membership_rbac",
                side_effect=_eval_rbac,
            ),
            patch(
                "apps.permissions.evaluator.TenantWorkspaceMemberRequired"
                ".has_permission",
                return_value=True,
            ),
            patch("apps.labops.views.delete_draft_asset") as mock_del,
        ):
            resp_ok = AssetDetailView.as_view()(req_hdr, asset_id=asset_id)
            assert resp_ok.status_code == 204
            mock_del.assert_called_once()

        # Reactivate requires labops.assets.decommission -> 403 for update only
        current_perms["val"] = frozenset({"labops.assets.update"})
        req_react = _make_req(
            "POST",
            f"/api/v1/labops/assets/{asset_id}/reactivate/",
            current_perms["val"],
            data={
                "expected_updated_at": datetime.now(UTC).isoformat(),
                "reason": "Try",
            },
        )
        with (
            patch("apps.permissions.org_views.tenant_context", _tenant_ctx),
            patch(
                "apps.permissions.evaluator.evaluate_membership_rbac",
                side_effect=_eval_rbac,
            ),
            patch(
                "apps.permissions.evaluator.TenantWorkspaceMemberRequired"
                ".has_permission",
                return_value=True,
            ),
        ):
            resp_403 = AssetReactivateView.as_view()(req_react, asset_id=asset_id)
            assert resp_403.status_code == 403

        # Supplier selector list works read-only with labops.assets.view
        current_perms["val"] = frozenset({"labops.assets.view"})
        req_sup = _make_req(
            "GET",
            "/api/v1/labops/suppliers/",
            current_perms["val"],
        )
        with (
            patch("apps.permissions.org_views.tenant_context", _tenant_ctx),
            patch(
                "apps.permissions.evaluator.evaluate_membership_rbac",
                side_effect=_eval_rbac,
            ),
            patch(
                "apps.permissions.evaluator.TenantWorkspaceMemberRequired"
                ".has_permission",
                return_value=True,
            ),
            patch("apps.labops.views.list_active_suppliers", return_value=[]),
        ):
            resp_sup = SupplierSelectorListView.as_view()(req_sup)
            assert resp_sup.status_code == 200
            assert resp_sup.data["results"] == []
            assert resp_sup.data["count"] == 0
    finally:
        register_commercial_quota_provider(prev_provider)

    # Sanity check route views instantiate cleanly with expected classes
    for v_cls in (
        LaboratoryTypeListCreateView,
        LaboratoryTypeDetailView,
        AssetCategoryListCreateView,
        LaboratoryListCreateView,
        LaboratoryDetailView,
        AssetListCreateView,
        AssetTransitionStatusView,
        AssetDecommissionView,
        AssetTransferView,
        AssetAssignView,
        AssetUnassignView,
        AssetHistoryView,
        AssetResolveQrView,
        AssetRegenerateQrView,
        AssetDocumentUploadUrlView,
        AssetDocumentListAttachView,
        AssetDocumentDetailView,
        AssetDocumentDownloadUrlView,
    ):
        assert callable(v_cls.as_view())


def test_selectors_services_and_lifecycle_coverage_units() -> None:
    """Exercise LabOps selectors, lifecycle mutations, transfers & documents."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    ltid = generate_uuid7()
    cat_id = generate_uuid7()
    lab_id = generate_uuid7()
    lab2_id = generate_uuid7()
    ts = timezone.now()
    tscope = _scope(ScopeLevel.TENANT, member_id=mid)
    dscope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did)], member_id=mid)

    lab = Laboratory(
        id=lab_id,
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_type_id=ltid,
        code="L1",
        name="Chem Lab",
        status=LaboratoryStatus.ACTIVE,
        is_bookable=True,
    )
    lab2 = Laboratory(
        id=lab2_id,
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_type_id=ltid,
        code="L2",
        name="Clean Room",
        status=LaboratoryStatus.ACTIVE,
        is_bookable=True,
    )
    cat = AssetCategory(id=cat_id, tenant_id=tid, code="CAT1", name="Optics")
    lt = LaboratoryType(id=ltid, tenant_id=tid, code="CHEM", name="Chemistry")
    asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_id=lab_id,
        category_id=cat_id,
        asset_code="AST-10",
        name="Centrifuge",
        condition=AssetCondition.GOOD,
        operational_status=AssetOperationalStatus.ACTIVE,
        qr_identifier="LABOPS-QR-ABC123",
    )
    asset.updated_at = ts

    with _tenant_ctx(tid):
        # Selectors: taxonomy, labs, assets, resolve_qr, history, docs, suppliers
        with (
            patch("apps.labops.selectors.LaboratoryType.objects") as m_lt,
            patch("apps.labops.selectors.AssetCategory.objects") as m_cat,
            patch("apps.labops.selectors.Laboratory.objects") as m_lab,
            patch("apps.labops.selectors.Asset.objects") as m_ast,
            patch("apps.labops.selectors.AssetStatusHistory.objects") as m_ash,
            patch("apps.labops.selectors.AssetTransfer.objects") as m_tr,
            patch("apps.labops.selectors.AssetAssignment.objects") as m_asgn,
            patch("apps.labops.selectors.AssetDocument.objects") as m_adoc,
            patch("apps.labops.selectors.Supplier.objects") as m_sup,
        ):
            m_lt.for_tenant.return_value.order_by.return_value = [lt]
            assert list(list_laboratory_types(tenant_id=tid)) == [lt]
            m_lt.for_tenant.return_value.filter.return_value.first.return_value = lt
            assert get_laboratory_type(tenant_id=tid, type_id=ltid) == lt

            m_cat.for_tenant.return_value.order_by.return_value = [cat]
            assert list(list_asset_categories(tenant_id=tid)) == [cat]
            m_cat.for_tenant.return_value.filter.return_value.first.return_value = cat
            assert get_asset_category(tenant_id=tid, category_id=cat_id) == cat

            m_lab.for_tenant.return_value.order_by.return_value = [lab]
            assert list(list_laboratories(tenant_id=tid, scope=tscope)) == [lab]
            m_lab.for_tenant.return_value.filter.return_value.first.return_value = lab
            assert (
                get_laboratory_for_scope(
                    tenant_id=tid, laboratory_id=lab_id, scope=dscope
                )
                == lab
            )

            m_ast.for_tenant.return_value.filter.return_value.first.return_value = asset
            assert (
                get_asset_for_scope(tenant_id=tid, asset_id=asset.id, scope=dscope)
                == asset
            )
            assert (
                resolve_asset_by_qr_or_code(
                    tenant_id=tid, raw_code="LABOPS-QR-ABC123", scope=dscope
                )
                == asset
            )
            with pytest.raises(ValidationDomainError):
                resolve_asset_by_qr_or_code(tenant_id=tid, raw_code="", scope=dscope)

            m_ash.for_tenant.return_value.filter.return_value.order_by.return_value = []
            m_tr.for_tenant.return_value.filter.return_value.order_by.return_value = []
            asgn_ord = m_asgn.for_tenant.return_value.filter.return_value.order_by
            asgn_ord.return_value = []
            snap = get_asset_history(tenant_id=tid, asset_id=asset.id, scope=dscope)
            assert snap.status_history == []
            assert snap.transfers == []
            assert snap.assignments == []

            adoc_ord = m_adoc.for_tenant.return_value.filter.return_value.order_by
            adoc_ord.return_value = []
            assert (
                list_scoped_asset_documents(
                    tenant_id=tid, asset_id=asset.id, scope=dscope
                )
                == []
            )
            m_sup.for_tenant.return_value.filter.return_value.order_by.return_value = []
            assert list(list_active_suppliers(tenant_id=tid)) == []

        # Taxonomy updates & category delete
        with (
            patch("apps.labops.services.taxonomy.transaction.atomic", _noop_tx),
            patch("apps.labops.services.taxonomy.LaboratoryType.objects") as m_lt,
            patch("apps.labops.services.taxonomy.AssetCategory.objects") as m_cat,
            patch("apps.labops.services.taxonomy.Asset.objects") as m_ast,
            patch("apps.labops.services.taxonomy.AuditService.log_tenant_event"),
        ):
            lt_lock = m_lt.for_tenant.return_value.select_for_update.return_value
            lt_lock.filter.return_value.first.return_value = lt
            with (
                patch.object(lt, "full_clean"),
                patch.object(lt, "save"),
            ):
                updated_lt = update_laboratory_type(
                    tenant_id=tid,
                    type_id=lt.id,
                    name="Analytical Chem",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                assert updated_lt.name == "Analytical Chem"

            cat_lock = m_cat.for_tenant.return_value.select_for_update.return_value
            cat_lock.filter.return_value.first.return_value = cat
            m_ast.for_tenant.return_value.filter.return_value.exists.return_value = (
                False
            )
            m_cat.for_tenant.return_value.filter.return_value.exists.return_value = (
                False
            )
            with patch.object(cat, "delete") as mock_cat_del:
                delete_asset_category(
                    tenant_id=tid,
                    category_id=cat.id,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                mock_cat_del.assert_called_once()

        # Asset register -> transition -> decommission -> reactivate
        hist_row = SimpleNamespace(id=generate_uuid7())
        with (
            patch("apps.labops.services.assets.transaction.atomic", _noop_tx),
            patch("apps.labops.services.assets.assert_labops_quota") as mock_quota,
            patch("apps.labops.services.assets.Laboratory.objects") as m_lab,
            patch("apps.labops.services.assets.AssetCategory.objects") as m_cat,
            patch("apps.labops.services.assets.Asset.objects") as m_ast,
            patch("apps.labops.services.assets.AssetStatusHistory.objects") as m_ash,
            patch("apps.labops.services.assets.AssetAssignment.objects") as m_asgn,
            patch(
                "apps.labops.services.assets.flag_impacted_bookings_and_notify"
            ) as m_blk,
            patch("apps.labops.services.assets.AuditService.log_tenant_event"),
            patch("apps.labops.services.assets.OutboxService.publish"),
        ):
            from apps.labops.events import BookingImpactSummary

            m_blk.return_value = BookingImpactSummary(0, (), ())
            ast_lock = _wire_asset_locks(m_ast, m_lab, extra_labs=(lab,))
            m_lab.for_tenant.return_value.filter.return_value.first.return_value = lab
            m_cat.for_tenant.return_value.filter.return_value.first.return_value = cat
            ast_lock.filter.return_value.exists.return_value = False
            m_ast.filter.return_value.exists.return_value = False
            m_ast.create.return_value = asset
            created_ast = register_asset(
                tenant_id=tid,
                laboratory_id=lab.id,
                category_id=cat.id,
                asset_code="AST-10",
                name="Centrifuge",
                scope=tscope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert created_ast.id == asset.id
            mock_quota.assert_called_once()

            ast_lock.filter.return_value.first.return_value = asset
            m_ash.create.return_value = hist_row
            with (
                patch.object(asset, "full_clean"),
                patch.object(asset, "save"),
                patch(
                    "apps.labops.services.assets.reconcile_restored_bookings_for_resource",
                    return_value=BookingRestorationSummary(0, (), ()),
                ),
            ):
                tr_res = transition_asset_status(
                    tenant_id=tid,
                    asset_id=asset.id,
                    to_status=AssetOperationalStatus.UNDER_MAINTENANCE,
                    reason="Routine calibration",
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                assert (
                    tr_res.asset.operational_status
                    == AssetOperationalStatus.UNDER_MAINTENANCE
                )

                asgn_flt = m_asgn.for_tenant.return_value.filter.return_value
                asgn_flt.update.return_value = 1
                dec_res = decommission_asset(
                    tenant_id=tid,
                    asset_id=asset.id,
                    target_status=AssetOperationalStatus.DECOMMISSIONED,
                    reason="Storage",
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                assert (
                    dec_res.asset.operational_status
                    == AssetOperationalStatus.DECOMMISSIONED
                )

                m_ast.for_tenant.return_value.filter.return_value.first.return_value = (
                    asset
                )
                react_res = reactivate_asset(
                    tenant_id=tid,
                    asset_id=asset.id,
                    reason="Restored",
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                assert (
                    react_res.asset.operational_status == AssetOperationalStatus.ACTIVE
                )
                assert mock_quota.call_count == 2

                upd_res = update_asset(
                    tenant_id=tid,
                    asset_id=asset.id,
                    expected_updated_at=ts,
                    condition=AssetCondition.POOR,
                    reason="Calibration drift observed",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                assert upd_res.asset.condition == AssetCondition.POOR
                assert upd_res.history_entry_id == hist_row.id

                m_ast.filter.return_value.exists.return_value = False
                rotated = regenerate_asset_qr(
                    tenant_id=tid,
                    asset_id=asset.id,
                    reason="Reprint damaged label",
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                assert rotated.qr_identifier.startswith("LABOPS-QR-")

        # Transfers & custodian assignments
        tr_row = SimpleNamespace(id=generate_uuid7())
        asgn_row = SimpleNamespace(id=generate_uuid7(), unassigned_at=None)
        with (
            patch("apps.labops.services.transfers.transaction.atomic", _noop_tx),
            patch("apps.labops.services.transfers.Asset.objects") as m_ast,
            patch("apps.labops.services.transfers.Laboratory.objects") as m_lab,
            patch("apps.labops.services.transfers.AssetAssignment.objects") as m_asgn,
            patch("apps.labops.services.transfers.AssetTransfer.objects") as m_tr,
            patch(
                "apps.labops.services.transfers.flag_impacted_bookings_and_notify"
            ) as m_blk,
            patch("apps.labops.services.transfers.AuditService.log_tenant_event"),
            patch("apps.labops.services.transfers.OutboxService.publish"),
        ):
            from apps.labops.events import BookingImpactSummary

            m_blk.return_value = BookingImpactSummary(1, (generate_uuid7(),), ())
            ast_lock = _wire_asset_locks(m_ast, m_lab, extra_labs=(lab2,))
            ast_lock.filter.return_value.first.return_value = asset
            m_lab.for_tenant.return_value.filter.return_value.first.return_value = lab2
            active_asgn = SimpleNamespace(
                id=generate_uuid7(), unassigned_at=None, notes="Existing"
            )
            active_asgn.full_clean = MagicMock()
            active_asgn.save = MagicMock()
            asgn_lock = m_asgn.for_tenant.return_value.select_for_update.return_value
            asgn_lock.filter.return_value.order_by.return_value.first.return_value = (
                active_asgn
            )
            asgn_lock.filter.return_value.first.return_value = active_asgn
            m_tr.create.return_value = tr_row
            with patch.object(asset, "full_clean"), patch.object(asset, "save"):
                t_out = transfer_asset(
                    tenant_id=tid,
                    asset_id=asset.id,
                    to_laboratory_id=lab2.id,
                    reason="Relocation",
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                assert t_out.closed_assignment_id == active_asgn.id
                assert t_out.asset.laboratory_id == lab2.id

            with patch("apps.labops.services.transfers.Membership.objects") as m_mem:
                m_mem.filter.return_value.only.return_value.first.return_value = (
                    SimpleNamespace(
                        id=mid,
                        status="ACTIVE",
                        scope_level=ScopeLevel.TENANT,
                        scoped_campus_ids=[],
                        scoped_department_ids=[],
                        primary_campus_id=None,
                        primary_department_id=None,
                    )
                )
                asgn_lock = (
                    m_asgn.for_tenant.return_value.select_for_update.return_value
                )
                asgn_lock.filter.return_value.exists.return_value = False
                m_asgn.create.return_value = asgn_row
                with patch.object(asset, "save"):
                    _, created_asgn = assign_asset_custodian(
                        tenant_id=tid,
                        asset_id=asset.id,
                        assignee_membership_id=mid,
                        expected_updated_at=ts,
                        scope=tscope,
                        actor_user_id=uid,
                        actor_membership_id=mid,
                    )
                    assert created_asgn.id == asgn_row.id

            asgn_lock = m_asgn.for_tenant.return_value.select_for_update.return_value
            asgn_lock.filter.return_value.first.return_value = asgn_row
            asgn_row.assignee_membership_id = mid
            asgn_row.notes = ""
            asgn_row.full_clean = MagicMock()
            asgn_row.save = MagicMock()
            with patch.object(asset, "save"):
                _, closed = unassign_asset_custodian(
                    tenant_id=tid,
                    asset_id=asset.id,
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                assert closed.unassigned_at is not None

        # Asset document upload / attach / download / detach
        file_rec = FileRecord(
            id=generate_uuid7(),
            tenant_id=tid,
            module=DocumentModule.LABOPS,
            original_filename="sop.pdf",
            s3_key="labops/sop.pdf",
            mime_type="application/pdf",
            size_bytes=512,
            upload_status=FileUploadStatus.AVAILABLE,
            uploaded_by_membership_id=mid,
        )
        adoc_row = SimpleNamespace(
            id=generate_uuid7(),
            file_record_id=file_rec.id,
            asset_id=asset.id,
            document_type=AssetDocumentType.MANUAL,
            title="SOP",
            delete=MagicMock(),
        )
        with (
            patch("apps.labops.services.documents.transaction.atomic", _noop_tx),
            patch("apps.labops.services.documents.Asset.objects") as m_ast,
            patch("apps.labops.services.documents.FileRecord.objects") as m_fr,
            patch("apps.labops.services.documents.AssetDocument.objects") as m_adoc,
            patch(
                "apps.labops.services.documents.MaintenanceAttachment.objects"
            ) as m_matt,
            patch("apps.labops.services.documents.CalibrationRecord.objects") as m_cal,
            patch("apps.labops.services.documents.PurchaseRecord.objects") as m_po,
            patch("apps.labops.services.documents.ImportJob.objects") as m_imp,
            patch("apps.labops.services.documents.create_presigned_upload") as m_req_up,
            patch(
                "apps.labops.services.documents.create_download_url",
                return_value=SimpleNamespace(
                    download_url="https://dl.example/doc",
                    expires_in=300,
                    file_record_id=file_rec.id,
                ),
            ),
            patch("apps.labops.services.documents.AuditService.log_tenant_event"),
        ):
            m_matt.for_tenant.return_value.filter.return_value.exists.return_value = (
                False
            )
            m_cal.for_tenant.return_value.filter.return_value.exists.return_value = (
                False
            )
            m_po.for_tenant.return_value.filter.return_value.exists.return_value = False
            m_imp.for_tenant.return_value.filter.return_value.exists.return_value = (
                False
            )
            m_ast.for_tenant.return_value.filter.return_value.first.return_value = asset
            ast_lock = m_ast.for_tenant.return_value.select_for_update.return_value
            ast_lock.filter.return_value.first.return_value = asset
            m_req_up.return_value = SimpleNamespace(
                file_record=file_rec,
                upload_url="https://ul.example/put",
                headers={},
            )
            up_res = create_asset_document_upload_url(
                tenant_id=tid,
                asset_id=asset.id,
                original_filename="sop.pdf",
                mime_type="application/pdf",
                size_bytes=512,
                scope=tscope,
                uploaded_by_membership_id=mid,
                actor_user_id=uid,
                caller_permissions=frozenset({"labops.assets.create"}),
            )
            assert (
                up_res.upload_url.startswith("https://ul.example")
                and up_res.file_record is file_rec
            )

            m_fr.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                file_rec
            )
            adoc_flt = m_adoc.for_tenant.return_value.filter.return_value
            adoc_flt.filter.return_value.exists.return_value = False
            adoc_flt.exclude.return_value.exists.return_value = False
            m_adoc.create.return_value = adoc_row
            with patch.object(asset, "save"):
                attached = attach_asset_document(
                    tenant_id=tid,
                    asset_id=asset.id,
                    file_record_id=file_rec.id,
                    document_type=AssetDocumentType.MANUAL,
                    title="SOP",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                assert attached.id == adoc_row.id

            m_adoc.for_tenant.return_value.filter.return_value.first.return_value = (
                adoc_row
            )
            dl_res = create_asset_document_download_url(
                tenant_id=tid,
                asset_id=asset.id,
                document_id=adoc_row.id,
                scope=tscope,
                caller_permissions=frozenset({"labops.assets.view"}),
            )
            assert dl_res.download.download_url.startswith("https://dl.example")

            adoc_lock = m_adoc.for_tenant.return_value.select_for_update.return_value
            adoc_lock.filter.return_value.first.return_value = adoc_row
            with patch.object(asset, "save"):
                detach_asset_document(
                    tenant_id=tid,
                    asset_id=asset.id,
                    document_id=adoc_row.id,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                adoc_row.delete.assert_called_once()


def test_http_views_list_resolve_qr_history_and_taxonomy_paths() -> None:
    """Verify additional DRF views for taxonomy, labs, assets, QR resolve & history."""
    from django.urls import resolve

    from apps.labops import urls as labops_urls
    from apps.labops.selectors import AssetHistorySnapshot
    from apps.labops.views import _coerce_optional_bool, _coerce_optional_uuid

    assert len(labops_urls.urlpatterns) >= 18
    assert (
        resolve("/api/v1/labops/assets/resolve-qr/").view_name
        == "labops-assets-resolve-qr"
    )

    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    ltid = generate_uuid7()
    cat_id = generate_uuid7()
    factory = APIRequestFactory()

    assert _coerce_optional_uuid(None, param_name="p") is None
    assert _coerce_optional_uuid(str(cid), param_name="p") == cid
    with pytest.raises(ValidationDomainError):
        _coerce_optional_uuid("not-a-uuid", param_name="p")
    assert _coerce_optional_bool("true", param_name="b") is True
    assert _coerce_optional_bool("0", param_name="b") is False
    with pytest.raises(ValidationDomainError):
        _coerce_optional_bool("maybe", param_name="b")

    def _make_req(
        method: str, path: str, perms: frozenset[str], data: Any = None
    ) -> Any:
        req_fn = getattr(factory, method.lower())
        kwargs = {"format": "json"} if data is not None else {}
        req = req_fn(path, data, **kwargs) if data is not None else req_fn(path)
        user = SimpleNamespace(
            id=uid,
            is_authenticated=True,
            is_platform_admin=False,
            status="ACTIVE",
            mfa_enabled=False,
        )
        membership = SimpleNamespace(
            id=mid,
            tenant_id=tid,
            status="ACTIVE",
            scope_level=ScopeLevel.TENANT,
            scoped_campus_ids=[],
            scoped_department_ids=[],
            primary_campus_id=None,
            primary_department_id=None,
            permission_version=1,
        )
        bind_verified_request_context(
            req, tenant_id=tid, user=user, membership=membership, mfa_verified=True
        )
        force_authenticate(req, user=cast(Any, user))
        any_req = cast(Any, req)
        any_req.labops_rbac = EvaluatedRBAC(
            roles=("tenant_admin",), permissions=perms, requires_mfa=False
        )
        any_req.labops_membership = membership
        any_req.labops_scope = ScopeResolver(cast(Any, membership))
        return req

    lt = LaboratoryType(id=ltid, tenant_id=tid, code="OPT", name="Optics")
    cat = AssetCategory(id=cat_id, tenant_id=tid, code="MIC", name="Microscopy")
    lab = Laboratory(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_type_id=ltid,
        code="LAB-1",
        name="Optics Lab",
        status=LaboratoryStatus.ACTIVE,
        is_bookable=True,
    )
    lab.created_at = timezone.now()
    lab.updated_at = timezone.now()
    asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_id=lab.id,
        category_id=cat_id,
        asset_code="AST-1",
        name="Spectrometer",
        condition=AssetCondition.GOOD,
        operational_status=AssetOperationalStatus.ACTIVE,
        qr_identifier="LABOPS-QR-VIEW01",
    )
    asset.created_at = timezone.now()
    asset.updated_at = timezone.now()

    perms = frozenset(
        {
            "labops.laboratories.view",
            "labops.laboratories.manage",
            "labops.assets.view",
            "labops.assets.create",
        }
    )
    prev_provider = get_commercial_quota_provider()
    register_commercial_quota_provider(None)
    try:
        with (
            patch("apps.permissions.org_views.tenant_context", _tenant_ctx),
            patch(
                "apps.permissions.evaluator.TenantWorkspaceMemberRequired"
                ".has_permission",
                return_value=True,
            ),
            patch(
                "apps.labops.views.list_laboratory_types",
                return_value=[lt],
            ),
            patch(
                "apps.labops.views.list_asset_categories",
                return_value=[cat],
            ),
            patch("apps.labops.views.list_laboratories", return_value=[]),
            patch("apps.labops.views.list_assets", return_value=[]),
            patch("apps.labops.views.resolve_asset_by_qr_or_code", return_value=asset),
            patch(
                "apps.labops.views._build_asset_serializer_context",
                return_value={
                    "labs_by_id": {lab.id: lab},
                    "categories_by_id": {cat.id: cat.name},
                    "suppliers_by_id": {},
                    "active_assignments_by_asset": {},
                    "include_qr_svg": True,
                },
            ),
            patch(
                "apps.labops.views.get_asset_history",
                return_value=AssetHistorySnapshot([], [], []),
            ),
            patch("apps.labops.views.enforce_rate_limit"),
        ):
            r_lt = LaboratoryTypeListCreateView.as_view()(
                _make_req("GET", "/api/v1/labops/laboratory-types/", perms)
            )
            assert r_lt.status_code == 200
            r_cat = AssetCategoryListCreateView.as_view()(
                _make_req("GET", "/api/v1/labops/asset-categories/", perms)
            )
            assert r_cat.status_code == 200
            r_labs = LaboratoryListCreateView.as_view()(
                _make_req("GET", "/api/v1/labops/laboratories/", perms)
            )
            assert r_labs.status_code == 200 and r_labs.data["results"] == []
            r_ast = AssetListCreateView.as_view()(
                _make_req("GET", "/api/v1/labops/assets/", perms)
            )
            assert r_ast.status_code == 200 and r_ast.data["results"] == []
            r_qr = AssetResolveQrView.as_view()(
                _make_req(
                    "GET",
                    "/api/v1/labops/assets/resolve-qr/?code=LABOPS-QR-VIEW01",
                    perms,
                )
            )
            assert r_qr.status_code == 200
            assert r_qr.data["qr_identifier"] == "LABOPS-QR-VIEW01"
            r_hist = AssetHistoryView.as_view()(
                _make_req("GET", f"/api/v1/labops/assets/{asset.id}/history/", perms),
                asset_id=asset.id,
            )
            assert r_hist.status_code == 200
    finally:
        register_commercial_quota_provider(prev_provider)


def test_asset_creation_audit_action_and_assign_response_contract() -> None:
    """Verify labops.asset_created AuditLog action & AssetAssignView payload shape."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    lab_id = generate_uuid7()
    cat_id = generate_uuid7()
    asset_id = generate_uuid7()
    now_ts = timezone.now()

    lab = SimpleNamespace(
        id=lab_id,
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        status=LaboratoryStatus.ACTIVE,
    )
    created_asset = Asset(
        id=asset_id,
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_id=lab_id,
        category_id=cat_id,
        asset_code="AST-AUDIT-01",
        name="Fluorescence Detector",
        condition=AssetCondition.GOOD,
        operational_status=AssetOperationalStatus.ACTIVE,
        qr_identifier="LABOPS-QR-AUD1",
    )
    created_asset.updated_at = now_ts

    with (
        _tenant_ctx(tid),
        patch("apps.labops.services.assets.transaction.atomic", _noop_tx),
        patch("apps.labops.services.assets.assert_labops_quota"),
        patch("apps.labops.services.assets._validate_category"),
        patch("apps.labops.services.assets._validate_supplier"),
        patch("apps.labops.services.assets.Laboratory.objects") as mock_lm,
        patch("apps.labops.services.assets.Asset.objects") as mock_am,
        patch("apps.labops.services.assets.AssetStatusHistory.objects") as mock_ash,
        patch("apps.labops.services.assets.AuditService.log_tenant_event") as mock_aud,
        patch("apps.labops.services.assets.OutboxService.publish"),
    ):
        mock_lm.for_tenant.return_value.filter.return_value.first.return_value = lab
        am_qs = mock_am.for_tenant.return_value.select_for_update.return_value
        am_qs.filter.return_value.exists.return_value = False
        mock_am.create.return_value = created_asset
        res_asset = register_asset(
            tenant_id=tid,
            laboratory_id=lab_id,
            category_id=cat_id,
            asset_code="ast-audit-01",
            name="Fluorescence Detector",
            scope=_scope(ScopeLevel.TENANT, member_id=mid),
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert res_asset.id == asset_id
        assert mock_aud.call_args.kwargs["action"] == "labops.asset_created"
        mock_ash.create.assert_not_called()

    # AssetAssignView returns flat serializer fields + top-level asset_updated_at
    assignee_mid = generate_uuid7()
    assignment_obj = SimpleNamespace(
        id=generate_uuid7(),
        asset_id=asset_id,
        assignee_membership_id=assignee_mid,
        assigned_by_membership_id=mid,
        assigned_at=now_ts,
        unassigned_at=None,
        notes="Primary operator",
    )
    req = APIRequestFactory().post(
        f"/api/v1/labops/assets/{asset_id}/assign/",
        {
            "expected_updated_at": now_ts.isoformat(),
            "assignee_membership_id": str(assignee_mid),
            "notes": "Primary operator",
        },
        format="json",
    )
    user = SimpleNamespace(
        id=uid,
        is_authenticated=True,
        is_platform_admin=False,
        status="ACTIVE",
        mfa_enabled=False,
    )
    membership = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status="ACTIVE",
        scope_level=ScopeLevel.TENANT,
        scoped_campus_ids=[],
        scoped_department_ids=[],
        primary_campus_id=None,
        primary_department_id=None,
        permission_version=1,
    )
    bind_verified_request_context(
        req, tenant_id=tid, user=user, membership=membership, mfa_verified=True
    )
    force_authenticate(req, user=cast(Any, user))
    any_req = cast(Any, req)
    any_req.labops_rbac = EvaluatedRBAC(
        roles=("tenant_admin",),
        permissions=frozenset({"labops.assets.update"}),
        requires_mfa=False,
    )
    any_req.labops_membership = membership
    any_req.labops_scope = ScopeResolver(cast(Any, membership))

    with (
        patch("apps.permissions.org_views.tenant_context", _tenant_ctx),
        patch(
            "apps.permissions.evaluator.TenantWorkspaceMemberRequired.has_permission",
            return_value=True,
        ),
        patch(
            "apps.labops.views.assign_asset_custodian",
            return_value=(created_asset, assignment_obj),
        ),
    ):
        prev_provider = get_commercial_quota_provider()
        register_commercial_quota_provider(None)
        try:
            resp = AssetAssignView.as_view()(req, asset_id=asset_id)
        finally:
            register_commercial_quota_provider(prev_provider)
        assert resp.status_code == 201
        assert "asset" not in resp.data
        assert resp.data["asset_updated_at"] == now_ts
        assert resp.data["assignee_membership_id"] == str(assignee_mid)


def test_custodian_assignment_notification_copy_and_outbox_routing() -> None:
    """Verify labops.asset.assigned/unassigned copy, deep links, & existing events."""
    tid = generate_uuid7()
    asset_id = generate_uuid7()
    target_mid = generate_uuid7()

    for ev_type, expected_title, expected_frag in (
        (
            "labops.asset.assigned",
            "Custodian Assigned (AST-01)",
            "assigned as custodian for FTIR Spectrometer (AST-01)",
        ),
        (
            "labops.asset.unassigned",
            "Custodian Unassigned (AST-01)",
            "assignment for FTIR Spectrometer (AST-01) has been closed",
        ),
    ):
        assert categorize_event_type(ev_type) == NotificationCategory.ORGANIZATION
        ev = SimpleNamespace(
            tenant_id=tid,
            event_type=ev_type,
            idempotency_key=f"ik-{ev_type}",
            payload={
                "data": {
                    "asset_id": str(asset_id),
                    "asset_code": "AST-01",
                    "name": "FTIR Spectrometer",
                    "target_membership_id": str(target_mid),
                }
            },
        )
        title, body, action_url, dedup = _format_event_copy(ev)  # type: ignore[arg-type]
        assert title == expected_title
        assert expected_frag in body
        assert action_url == f"/labops/assets/{asset_id}"
        assert dedup == f"ik-{ev_type}"

        with (
            patch("apps.notifications.services.Membership.objects") as mock_mm,
            patch(
                "apps.notifications.services.dispatch_notification_to_member"
            ) as mock_disp,
        ):
            mock_mm.filter.return_value.values_list.return_value = [target_mid]
            handle_outbox_event_for_notifications(ev)  # type: ignore[arg-type]
            filter_kw = mock_mm.filter.call_args.kwargs
            assert filter_kw["status"] == MembershipStatus.ACTIVE
            assert filter_kw["user__status"] == UserStatus.ACTIVE
            mock_disp.assert_called_once()
            disp_kw = mock_disp.call_args.kwargs
            assert disp_kw["recipient_membership_id"] == target_mid
            assert disp_kw["action_url"] == f"/labops/assets/{asset_id}"
            assert disp_kw["title"] == expected_title

    # Preserve fallback when code/asset_id omitted + existing Phase 3 copy
    ev_min = SimpleNamespace(
        event_type="labops.asset.assigned",
        idempotency_key="ik-min",
        payload={"data": {}},
    )
    assert _format_event_copy(ev_min)[:3] == (  # type: ignore[arg-type]
        "Custodian Assigned",
        "You have been assigned as custodian for equipment.",
        "/labops/assets",
    )
    ev_bill = SimpleNamespace(
        event_type="billing.invoice.issued",
        idempotency_key="ik-bill",
        payload={"data": {"invoice_number": "INV-42", "invoice_id": "id-42"}},
    )
    assert _format_event_copy(ev_bill) == (  # type: ignore[arg-type]
        "New Invoice Issued (INV-42)",
        "Invoice INV-42 is ready for payment and UTR confirmation.",
        "/billing",
        "inv_issued:id-42",
    )


def test_quota_registry_clear_simulating_prior_m41_leak() -> None:
    """Deliberately clear registries to prove autouse conftest restores after exit."""
    tid = generate_uuid7()
    clear_entitlement_usage_counters()
    register_commercial_quota_provider(None)
    with _tenant_ctx(tid), pytest.raises(ServiceUnavailableDomainError) as exc_info:
        assert_labops_quota(
            tenant_id=tid,
            entitlement_key=LABORATORY_QUOTA_KEY,
        )
    assert exc_info.value.status_code == 503


def test_quota_registry_isolation_prevents_503_after_prior_clear() -> None:
    """Regression: ACTIVE lab creation must never 503 after earlier counter clears."""
    assert (
        get_entitlement_usage_counter(LABORATORY_QUOTA_KEY)
        is count_billable_laboratories
    )
    assert get_entitlement_usage_counter(ASSET_QUOTA_KEY) is count_non_retired_assets
    assert isinstance(get_commercial_quota_provider(), DatabaseCommercialQuotaProvider)

    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    campus_id = generate_uuid7()
    dept_id = generate_uuid7()
    lab_type_id = generate_uuid7()

    # Fail-closed 503 behavior remains intact when cleared, and scope restores cleanly
    with entitlement_usage_counters_scope(clear=False):
        assert (
            get_entitlement_usage_counter(LABORATORY_QUOTA_KEY)
            is count_billable_laboratories
        )
    with entitlement_usage_counters_scope(clear=True):
        with _tenant_ctx(tid), pytest.raises(ServiceUnavailableDomainError) as exc_info:
            assert_labops_quota(
                tenant_id=tid,
                entitlement_key=LABORATORY_QUOTA_KEY,
            )
        assert exc_info.value.status_code == 503

    assert (
        get_entitlement_usage_counter(LABORATORY_QUOTA_KEY)
        is count_billable_laboratories
    )

    # Active lab creation executes real assert_labops_quota counter lookup
    fake_lab = Laboratory(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=campus_id,
        department_id=dept_id,
        laboratory_type_id=lab_type_id,
        code="MECH-01",
        name="Thermodynamics Lab",
        status=LaboratoryStatus.ACTIVE,
    )
    ent_qs = MagicMock()
    ent_qs.filter.return_value.first.return_value = SimpleNamespace(
        entitlement_key=LABORATORY_QUOTA_KEY,
        source=EntitlementSource.PLAN_DEFAULT,
        limit_value=10,
        is_unlimited=False,
    )
    sub_obj = SimpleNamespace(id=generate_uuid7(), status=SubscriptionStatus.ACTIVE)

    with (
        _tenant_ctx(tid),
        patch("apps.labops.services.laboratories.transaction.atomic", _noop_tx),
        patch("apps.labops.services.laboratories.Campus.objects") as mock_cm,
        patch("apps.labops.services.laboratories.Department.objects") as mock_dm,
        patch("apps.labops.services.laboratories.LaboratoryType.objects") as mock_ltm,
        patch("apps.labops.models.Laboratory.objects") as mock_labm,
        patch("apps.labops.services.laboratories.AuditService.log_tenant_event"),
        patch("apps.labops.services.laboratories.OutboxService.publish"),
        patch("apps.subscriptions.services._acquire_quota_lock"),
        patch(
            "apps.subscriptions.services._compute_live_subscription_state",
            return_value=(
                SimpleNamespace(
                    status=SubscriptionStatus.ACTIVE,
                    is_write_restricted=False,
                ),
                None,
            ),
        ),
        patch(
            "apps.subscriptions.services._load_effective_subscription",
            return_value=sub_obj,
        ),
        patch(
            "apps.subscriptions.services.SubscriptionEntitlement.objects.for_tenant",
            return_value=ent_qs,
        ),
    ):
        mock_cm.filter.return_value.only.return_value.first.return_value = (
            SimpleNamespace(id=campus_id, status=OrgUnitStatus.ACTIVE)
        )
        mock_dm.filter.return_value.only.return_value.first.return_value = (
            SimpleNamespace(id=dept_id, status=OrgUnitStatus.ACTIVE)
        )
        lt_first = (
            mock_ltm.for_tenant.return_value.filter.return_value.only.return_value.first
        )
        lt_first.return_value = SimpleNamespace(id=lab_type_id, is_active=True)
        lab_ft = mock_labm.for_tenant.return_value
        lab_ft.filter.return_value.count.return_value = 1
        lab_exists = lab_ft.select_for_update.return_value.filter.return_value.exists
        lab_exists.return_value = False
        mock_labm.create.return_value = fake_lab

        created = create_laboratory(
            tenant_id=tid,
            campus_id=campus_id,
            department_id=dept_id,
            laboratory_type_id=lab_type_id,
            code="MECH-01",
            name="Thermodynamics Lab",
            status_value=LaboratoryStatus.ACTIVE,
            scope=_scope(ScopeLevel.TENANT, member_id=mid),
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert created is fake_lab
        mock_labm.for_tenant.return_value.filter.return_value.count.assert_called_once()


def test_booking_impact_outbox_consumer_persists_expected_notification() -> None:
    """Verify booking impact outbox dispatch stores event_type & deep link."""
    handlers = outbox_registry.get_handlers("labops.booking.impact_flagged")
    assert any(
        h.consumer_name == "notifications_v1"
        and h.handler is handle_outbox_event_for_notifications
        for h in handlers
    )

    tid = generate_uuid7()
    asset_id = generate_uuid7()
    requester_mid = generate_uuid7()
    expected_url = f"/labops/assets/{asset_id}"

    impact_ev = SimpleNamespace(
        tenant_id=tid,
        event_type="labops.booking.impact_flagged",
        idempotency_key=f"labops-booking-impact:asset:{asset_id}:1",
        payload={
            "data": {
                "resource_type": "asset",
                "resource_id": str(asset_id),
                "resource_code": "PHY-AST-01",
                "resource_name": "FTIR Spectrometer",
                "impact_reason": "TRANSFERRED",
                "detail_reason": "Transferred to PHY-RACE-1: Moved",
                "recipient_membership_ids": [str(requester_mid)],
                "action_url": expected_url,
            }
        },
    )
    transfer_ev = SimpleNamespace(
        tenant_id=tid,
        event_type="labops.asset.transferred",
        idempotency_key=f"labops-asset-transfer:{generate_uuid7()}",
        payload={
            "data": {
                "asset_id": str(asset_id),
                "asset_code": "PHY-AST-01",
                "name": "FTIR Spectrometer",
            }
        },
    )

    with (
        patch("apps.notifications.services.transaction.atomic", _noop_tx),
        patch("apps.notifications.services.transaction.on_commit"),
        patch("apps.notifications.services.Membership.objects") as mock_mm,
        patch("apps.notifications.services.NotificationPreference.objects") as mock_pm,
        patch("apps.notifications.services.Notification.objects") as mock_nm,
    ):
        mock_mm.filter.return_value.values_list.return_value = [requester_mid]
        mock_pm.filter.return_value.first.return_value = None
        mock_nm.create.side_effect = lambda **kw: Notification(
            id=generate_uuid7(), **kw
        )

        # Direct asset transfer telemetry event carries no target_membership_id
        handle_outbox_event_for_notifications(transfer_ev)  # type: ignore[arg-type]
        mock_nm.create.assert_not_called()

        # Impacted booking event persists Notification with BOOKINGS category mapping
        handle_outbox_event_for_notifications(impact_ev)  # type: ignore[arg-type]
        mock_pm.filter.assert_called_once_with(
            tenant_id=tid,
            membership_id=requester_mid,
            event_category=NotificationCategory.BOOKINGS,
        )
        mock_nm.create.assert_called_once()
        create_kw = mock_nm.create.call_args.kwargs
        assert create_kw["tenant_id"] == tid
        assert create_kw["recipient_membership_id"] == requester_mid
        assert create_kw["event_type"] == "labops.booking.impact_flagged"
        assert create_kw["action_url"] == expected_url
        assert "category" not in create_kw
        assert (
            categorize_event_type(create_kw["event_type"])
            == NotificationCategory.BOOKINGS
        )


def test_selectors_filtering_and_not_found_units() -> None:
    """Exercise LabOps read selectors, filters, scope handling & 404 paths."""

    class _RecordingQS:
        def __init__(self, items: list[Any]) -> None:
            self.items = list(items)
            self.filter_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

        def order_by(self, *args: Any) -> _RecordingQS:
            del args
            return self

        def filter(self, *args: Any, **kwargs: Any) -> _RecordingQS:
            self.filter_calls.append((args, kwargs))
            return self

        def none(self) -> _RecordingQS:
            self.items = []
            return self

        def first(self) -> Any:
            return None

        def __iter__(self) -> Iterator[Any]:
            return iter(self.items)

    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    ltid = generate_uuid7()
    cat_id = generate_uuid7()
    parent_id = generate_uuid7()
    lab_id = generate_uuid7()
    dscope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did)])

    lt = LaboratoryType(id=ltid, tenant_id=tid, code="OPT", name="Optics")
    cat = AssetCategory(id=cat_id, tenant_id=tid, code="MIC", name="Microscopes")
    lab = Laboratory(
        id=lab_id,
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_type_id=ltid,
        code="LAB-1",
        name="Optics Lab",
        status=LaboratoryStatus.ACTIVE,
        is_bookable=True,
    )
    asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_id=lab_id,
        category_id=cat_id,
        asset_code="AST-99",
        name="FTIR Unit",
        condition=AssetCondition.GOOD,
        operational_status=AssetOperationalStatus.ACTIVE,
        qr_identifier="LABOPS-QR-99",
    )
    supplier = SimpleNamespace(id=generate_uuid7(), name="Zeiss India", is_active=True)

    with (
        _tenant_ctx(tid),
        patch("apps.labops.selectors.LaboratoryType.objects") as m_lt,
        patch("apps.labops.selectors.AssetCategory.objects") as m_cat,
        patch("apps.labops.selectors.Laboratory.objects") as m_lab,
        patch("apps.labops.selectors.Asset.objects") as m_ast,
        patch("apps.labops.selectors.Supplier.objects") as m_sup,
    ):
        # LaboratoryType filters & 404
        lt_qs = _RecordingQS([lt])
        m_lt.for_tenant.return_value = lt_qs
        assert list(
            list_laboratory_types(tenant_id=tid, is_active=True, search=" opt ")
        ) == [lt]
        assert any(kw == {"is_active": True} for _, kw in lt_qs.filter_calls)
        assert any(len(args) == 1 for args, _ in lt_qs.filter_calls)
        with pytest.raises(ResourceNotFoundDomainError):
            get_laboratory_type(tenant_id=tid, type_id=ltid)

        # AssetCategory filters & 404
        cat_qs = _RecordingQS([cat])
        m_cat.for_tenant.return_value = cat_qs
        assert list(
            list_asset_categories(
                tenant_id=tid,
                parent_id=parent_id,
                is_active=True,
                requires_calibration=True,
                search="mic",
            )
        ) == [cat]
        cat_kwargs = [kw for _, kw in cat_qs.filter_calls]
        assert {"parent_id": parent_id} in cat_kwargs
        assert {"is_active": True} in cat_kwargs
        assert {"requires_calibration": True} in cat_kwargs
        with pytest.raises(ResourceNotFoundDomainError):
            get_asset_category(tenant_id=tid, category_id=cat_id)

        # Laboratory list: scope=None + all filters
        lab_qs = _RecordingQS([lab])
        m_lab.for_tenant.return_value = lab_qs
        assert list(
            list_laboratories(
                tenant_id=tid,
                scope=None,
                campus_id=cid,
                department_id=did,
                status_value=LaboratoryStatus.ACTIVE,
                laboratory_type_id=ltid,
                is_bookable=True,
                search="LAB-1",
            )
        ) == [lab]
        lab_kwargs = [kw for _, kw in lab_qs.filter_calls]
        assert {"campus_id": cid} in lab_kwargs
        assert {"department_id": did} in lab_kwargs
        assert {"status": LaboratoryStatus.ACTIVE} in lab_kwargs
        assert {"laboratory_type_id": ltid} in lab_kwargs
        assert {"is_bookable": True} in lab_kwargs

        # Asset list: unfiltered scope=None, then scoped + all filters, and 404
        ast_unfiltered_qs = _RecordingQS([asset])
        m_ast.for_tenant.return_value = ast_unfiltered_qs
        assert list(list_assets(tenant_id=tid, scope=None)) == [asset]
        assert ast_unfiltered_qs.filter_calls == []

        ast_filtered_qs = _RecordingQS([asset])
        m_ast.for_tenant.return_value = ast_filtered_qs
        assert list(
            list_assets(
                tenant_id=tid,
                scope=dscope,
                campus_id=cid,
                department_id=did,
                laboratory_id=lab_id,
                category_id=cat_id,
                operational_status=AssetOperationalStatus.ACTIVE,
                condition=AssetCondition.GOOD,
                is_bookable=False,
                search="FTIR",
            )
        ) == [asset]
        ast_kwargs = [kw for _, kw in ast_filtered_qs.filter_calls]
        assert {"department_id__in": (str(did),)} in ast_kwargs
        assert {"campus_id": cid} in ast_kwargs
        assert {"department_id": did} in ast_kwargs
        assert {"laboratory_id": lab_id} in ast_kwargs
        assert {"category_id": cat_id} in ast_kwargs
        assert {"operational_status": AssetOperationalStatus.ACTIVE} in ast_kwargs
        assert {"condition": AssetCondition.GOOD} in ast_kwargs
        assert {"is_bookable": False} in ast_kwargs

        with pytest.raises(ResourceNotFoundDomainError):
            get_asset_for_scope(tenant_id=tid, asset_id=asset.id, scope=dscope)

        # Active supplier search filter
        sup_qs = _RecordingQS([supplier])
        m_sup.for_tenant.return_value = sup_qs
        assert list(list_active_suppliers(tenant_id=tid, search="zeiss")) == [supplier]
        assert ((), {"is_active": True}) in sup_qs.filter_calls
        assert ((), {"name__icontains": "zeiss"}) in sup_qs.filter_calls


def test_asset_update_metadata_clears_bookability_and_lifecycle_guards_units() -> None:
    """Exercise asset validation, full metadata/clear updates & lifecycle guards."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    other_did = generate_uuid7()
    lab_id = generate_uuid7()
    cat_id = generate_uuid7()
    cat2_id = generate_uuid7()
    sup_id = generate_uuid7()
    ts = timezone.now()
    tscope = _scope(ScopeLevel.TENANT, member_id=mid)
    dscope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did)], member_id=mid)

    active_lab = Laboratory(
        id=lab_id,
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_type_id=generate_uuid7(),
        code="L1",
        name="Main Lab",
        status=LaboratoryStatus.ACTIVE,
    )
    other_dept_lab = Laboratory(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=other_did,
        laboratory_type_id=generate_uuid7(),
        code="L-EXT",
        name="External Dept Lab",
        status=LaboratoryStatus.ACTIVE,
    )
    inactive_lab = Laboratory(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_type_id=generate_uuid7(),
        code="L-INACT",
        name="Closed Lab",
        status=LaboratoryStatus.INACTIVE,
    )
    active_cat = AssetCategory(
        id=cat_id, tenant_id=tid, code="C1", name="Cat 1", is_active=True
    )
    inactive_cat = AssetCategory(
        id=cat2_id, tenant_id=tid, code="C2", name="Cat 2", is_active=False
    )

    asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_id=lab_id,
        category_id=cat_id,
        supplier_id=None,
        asset_code="AST-01",
        name="Initial Instrument",
        manufacturer="",
        model_number="",
        serial_number="",
        purchase_date=None,
        purchase_cost_paise=None,
        warranty_expiry=None,
        condition=AssetCondition.GOOD,
        operational_status=AssetOperationalStatus.ACTIVE,
        qr_identifier="LABOPS-QR-INIT",
        is_bookable=True,
        booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
        specifications="Old spec",
    )
    asset.updated_at = ts

    with _tenant_ctx(tid):
        # 1. register_asset input, lab, category, supplier & duplicate validations
        for bad_kw in (
            {"asset_code": "   ", "name": "Valid"},
            {"asset_code": "OK", "name": ""},
            {"asset_code": "OK", "name": "Valid", "condition": "BROKEN"},
            {"asset_code": "OK", "name": "Valid", "booking_mode": "FREE_FOR_ALL"},
            {"asset_code": "OK", "name": "Valid", "purchase_cost_paise": -1},
        ):
            with pytest.raises(ValidationDomainError):
                register_asset(
                    tenant_id=tid,
                    laboratory_id=lab_id,
                    category_id=cat_id,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    **bad_kw,  # type: ignore[arg-type]
                )

        with patch("apps.labops.services.assets.Laboratory.objects") as m_lab:
            m_lab.for_tenant.return_value.filter.return_value.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                register_asset(
                    tenant_id=tid,
                    laboratory_id=lab_id,
                    category_id=cat_id,
                    asset_code="AST-X",
                    name="Scope",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            lab_flt = m_lab.for_tenant.return_value.filter.return_value
            lab_flt.first.return_value = other_dept_lab
            with pytest.raises(PermissionDeniedDomainError):
                register_asset(
                    tenant_id=tid,
                    laboratory_id=other_dept_lab.id,
                    category_id=cat_id,
                    asset_code="AST-X",
                    name="Scope",
                    scope=dscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            lab_flt.first.return_value = inactive_lab
            with pytest.raises(ValidationDomainError):
                register_asset(
                    tenant_id=tid,
                    laboratory_id=inactive_lab.id,
                    category_id=cat_id,
                    asset_code="AST-X",
                    name="Scope",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        with (
            patch("apps.labops.services.assets.Laboratory.objects") as m_lab,
            patch("apps.labops.services.assets.AssetCategory.objects") as m_cat,
            patch("apps.labops.services.assets.Supplier.objects") as m_sup,
            patch("apps.labops.services.assets.transaction.atomic", _noop_tx),
            patch("apps.labops.services.assets.assert_labops_quota"),
            patch("apps.labops.services.assets.Asset.objects") as m_ast,
        ):
            m_lab.for_tenant.return_value.filter.return_value.first.return_value = (
                active_lab
            )
            cat_flt = m_cat.for_tenant.return_value.filter.return_value
            cat_flt.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                register_asset(
                    tenant_id=tid,
                    laboratory_id=lab_id,
                    category_id=cat_id,
                    asset_code="AST-X",
                    name="Scope",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            cat_flt.first.return_value = inactive_cat
            with pytest.raises(ValidationDomainError):
                register_asset(
                    tenant_id=tid,
                    laboratory_id=lab_id,
                    category_id=cat2_id,
                    asset_code="AST-X",
                    name="Scope",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            cat_flt.first.return_value = active_cat
            m_sup.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = (  # noqa: E501
                False
            )
            with pytest.raises(ResourceNotFoundDomainError):
                register_asset(
                    tenant_id=tid,
                    laboratory_id=lab_id,
                    category_id=cat_id,
                    supplier_id=sup_id,
                    asset_code="AST-X",
                    name="Scope",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            ast_lock = m_ast.for_tenant.return_value.select_for_update.return_value
            ast_lock.filter.return_value.exists.return_value = True
            with pytest.raises(DuplicateResourceError):
                register_asset(
                    tenant_id=tid,
                    laboratory_id=lab_id,
                    category_id=cat_id,
                    asset_code="AST-01",
                    name="Duplicate",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        # 2. update_asset: validations, 404/403, all metadata/clears & bookability
        for bad_upd in (
            {"condition": "INVALID"},
            {"booking_mode": "INVALID"},
            {"purchase_cost_paise": -10},
        ):
            with pytest.raises(ValidationDomainError):
                update_asset(
                    tenant_id=tid,
                    asset_id=asset.id,
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    **bad_upd,  # type: ignore[arg-type]
                )

        with (
            patch("apps.labops.services.assets.transaction.atomic", _noop_tx),
            patch("apps.labops.services.assets.Asset.objects") as m_ast,
            patch("apps.labops.services.assets.Laboratory.objects") as m_lab,
        ):
            ast_lock = _wire_asset_locks(m_ast, m_lab)
            ast_lock.filter.return_value.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                update_asset(
                    tenant_id=tid,
                    asset_id=asset.id,
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            ast_lock.filter.return_value.first.return_value = asset
            with pytest.raises(PermissionDeniedDomainError):
                update_asset(
                    tenant_id=tid,
                    asset_id=asset.id,
                    expected_updated_at=ts,
                    scope=_scope(ScopeLevel.DEPARTMENT, dept_ids=[str(other_did)]),
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        with (
            patch("apps.labops.services.assets.transaction.atomic", _noop_tx),
            patch("apps.labops.services.assets.Asset.objects") as m_ast,
            patch("apps.labops.services.assets.Laboratory.objects") as m_lab,
            patch("apps.labops.services.assets.AssetCategory.objects") as m_cat,
            patch("apps.labops.services.assets.Supplier.objects") as m_sup,
            patch("apps.labops.services.assets.AssetStatusHistory.objects") as m_ash,
            patch(
                "apps.labops.services.assets.flag_impacted_bookings_and_notify"
            ) as m_blk,
            patch("apps.labops.services.assets.AuditService.log_tenant_event") as m_aud,
            patch("apps.labops.services.assets.OutboxService.publish"),
        ):
            ast_lock = _wire_asset_locks(m_ast, m_lab)
            ast_lock.filter.return_value.first.return_value = asset
            m_ast.for_tenant.return_value.filter.return_value.exclude.return_value.exists.return_value = (  # noqa: E501
                False
            )
            m_cat.for_tenant.return_value.filter.return_value.first.return_value = (
                AssetCategory(
                    id=cat2_id, tenant_id=tid, code="C2", name="Cat 2", is_active=True
                )
            )
            m_sup.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = (  # noqa: E501
                True
            )
            bkg_id = generate_uuid7()
            m_blk.return_value = BookingImpactSummary(1, (bkg_id,), (mid,))

            # Pass A: populate all metadata + disable bookability (no condition change)
            with patch.object(asset, "full_clean"), patch.object(asset, "save"):
                res_a = update_asset(
                    tenant_id=tid,
                    asset_id=asset.id,
                    expected_updated_at=ts,
                    category_id=cat2_id,
                    supplier_id=sup_id,
                    asset_code="ast-new",
                    name="NMR 500",
                    manufacturer="Bruker",
                    model_number="Avance",
                    serial_number="SN-42",
                    purchase_date=date(2025, 1, 10),
                    purchase_cost_paise=250000,
                    warranty_expiry=date(2028, 1, 10),
                    condition=None,
                    is_bookable=False,
                    booking_mode=AssetBookingMode.EXCLUSIVE_INDEPENDENT,
                    specifications="500 MHz",
                    reason="",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            assert res_a.history_entry_id is None
            m_ash.create.assert_not_called()
            assert res_a.booking_impact.impacted_count == 1
            m_blk.assert_called_once()
            assert "reason" not in m_aud.call_args.kwargs["changes"]
            assert asset.asset_code == "AST-NEW"
            assert asset.booking_mode == AssetBookingMode.EXCLUSIVE_INDEPENDENT

            # Pass B: clear_* when fields are set + pass unchanged strings
            m_blk.reset_mock()
            with patch.object(asset, "full_clean"), patch.object(asset, "save"):
                update_asset(
                    tenant_id=tid,
                    asset_id=asset.id,
                    expected_updated_at=ts,
                    clear_supplier=True,
                    asset_code="AST-NEW",
                    name="NMR 500",
                    manufacturer="Bruker",
                    clear_purchase_date=True,
                    clear_purchase_cost=True,
                    clear_warranty_expiry=True,
                    condition=AssetCondition.GOOD,
                    is_bookable=False,
                    booking_mode=AssetBookingMode.EXCLUSIVE_INDEPENDENT,
                    specifications="500 MHz",
                    reason="Cleared procurement fields",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            m_blk.assert_not_called()
            assert asset.supplier_id is None
            assert asset.purchase_date is None
            assert asset.purchase_cost_paise is None
            assert asset.warranty_expiry is None

            # Pass C: clear_* when already None + code/name update errors
            with patch.object(asset, "full_clean"), patch.object(asset, "save"):
                update_asset(
                    tenant_id=tid,
                    asset_id=asset.id,
                    expected_updated_at=ts,
                    clear_supplier=True,
                    clear_purchase_date=True,
                    clear_purchase_cost=True,
                    clear_warranty_expiry=True,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(ValidationDomainError):
                update_asset(
                    tenant_id=tid,
                    asset_id=asset.id,
                    expected_updated_at=ts,
                    asset_code="   ",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            m_ast.for_tenant.return_value.filter.return_value.exclude.return_value.exists.return_value = (  # noqa: E501
                True
            )
            with pytest.raises(DuplicateResourceError):
                update_asset(
                    tenant_id=tid,
                    asset_id=asset.id,
                    expected_updated_at=ts,
                    asset_code="AST-TAKEN",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(ValidationDomainError):
                update_asset(
                    tenant_id=tid,
                    asset_id=asset.id,
                    expected_updated_at=ts,
                    name=" ",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        # 3. Draft delete, transition, decommission, reactivate & QR guards
        other_scope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(other_did)])
        decomm_asset = Asset(
            id=generate_uuid7(),
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            laboratory_id=lab_id,
            category_id=cat_id,
            asset_code="AST-DEC",
            name="Retired Bench",
            condition=AssetCondition.GOOD,
            operational_status=AssetOperationalStatus.DECOMMISSIONED,
            qr_identifier="LABOPS-QR-DEC",
        )
        decomm_asset.updated_at = ts
        disp_asset = Asset(
            id=generate_uuid7(),
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            laboratory_id=lab_id,
            category_id=cat_id,
            asset_code="AST-DISP2",
            name="Disposed Bench",
            operational_status=AssetOperationalStatus.DISPOSED,
            qr_identifier="LABOPS-QR-D2",
        )
        disp_asset.updated_at = ts

        with pytest.raises(ValidationDomainError):
            transition_asset_status(
                tenant_id=tid,
                asset_id=asset.id,
                to_status=AssetOperationalStatus.UNDER_MAINTENANCE,
                reason=" ",
                expected_updated_at=ts,
                scope=tscope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(ValidationDomainError):
            transition_asset_status(
                tenant_id=tid,
                asset_id=asset.id,
                to_status="UNKNOWN_STATUS",
                reason="Test",
                expected_updated_at=ts,
                scope=tscope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(ValidationDomainError):
            transition_asset_status(
                tenant_id=tid,
                asset_id=asset.id,
                to_status=AssetOperationalStatus.INACTIVE,
                to_condition="BROKEN",
                reason="Test",
                expected_updated_at=ts,
                scope=tscope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(ValidationDomainError):
            decommission_asset(
                tenant_id=tid,
                asset_id=asset.id,
                target_status=AssetOperationalStatus.DECOMMISSIONED,
                reason="",
                expected_updated_at=ts,
                scope=tscope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(ValidationDomainError):
            decommission_asset(
                tenant_id=tid,
                asset_id=asset.id,
                target_status=AssetOperationalStatus.ACTIVE,
                reason="Invalid target",
                expected_updated_at=ts,
                scope=tscope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(ValidationDomainError):
            reactivate_asset(
                tenant_id=tid,
                asset_id=asset.id,
                reason="",
                expected_updated_at=ts,
                scope=tscope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(ValidationDomainError):
            reactivate_asset(
                tenant_id=tid,
                asset_id=asset.id,
                target_status=AssetOperationalStatus.DISPOSED,
                reason="Invalid",
                expected_updated_at=ts,
                scope=tscope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(ValidationDomainError):
            regenerate_asset_qr(
                tenant_id=tid,
                asset_id=asset.id,
                reason=" ",
                expected_updated_at=ts,
                scope=tscope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        with (
            patch("apps.labops.services.assets.transaction.atomic", _noop_tx),
            patch("apps.labops.services.assets.Asset.objects") as m_ast,
            patch("apps.labops.services.assets.Laboratory.objects") as m_lab,
        ):
            ast_lock = _wire_asset_locks(m_ast, m_lab)
            ast_lock.filter.return_value.first.return_value = None
            m_ast.for_tenant.return_value.filter.return_value.first.return_value = None

            with pytest.raises(ResourceNotFoundDomainError):
                delete_draft_asset(
                    tenant_id=tid,
                    asset_id=asset.id,
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(ResourceNotFoundDomainError):
                transition_asset_status(
                    tenant_id=tid,
                    asset_id=asset.id,
                    to_status=AssetOperationalStatus.INACTIVE,
                    reason="Missing",
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(ResourceNotFoundDomainError):
                decommission_asset(
                    tenant_id=tid,
                    asset_id=asset.id,
                    target_status=AssetOperationalStatus.DECOMMISSIONED,
                    reason="Missing",
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(ResourceNotFoundDomainError):
                reactivate_asset(
                    tenant_id=tid,
                    asset_id=asset.id,
                    reason="Missing",
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(ResourceNotFoundDomainError):
                regenerate_asset_qr(
                    tenant_id=tid,
                    asset_id=asset.id,
                    reason="Missing",
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            ast_lock.filter.return_value.first.return_value = asset
            m_ast.for_tenant.return_value.filter.return_value.first.return_value = asset
            with pytest.raises(PermissionDeniedDomainError):
                delete_draft_asset(
                    tenant_id=tid,
                    asset_id=asset.id,
                    expected_updated_at=ts,
                    scope=other_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(PermissionDeniedDomainError):
                transition_asset_status(
                    tenant_id=tid,
                    asset_id=asset.id,
                    to_status=AssetOperationalStatus.INACTIVE,
                    reason="Scope",
                    expected_updated_at=ts,
                    scope=other_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(PermissionDeniedDomainError):
                decommission_asset(
                    tenant_id=tid,
                    asset_id=asset.id,
                    target_status=AssetOperationalStatus.DECOMMISSIONED,
                    reason="Scope",
                    expected_updated_at=ts,
                    scope=other_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(PermissionDeniedDomainError):
                reactivate_asset(
                    tenant_id=tid,
                    asset_id=asset.id,
                    reason="Scope",
                    expected_updated_at=ts,
                    scope=other_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(PermissionDeniedDomainError):
                regenerate_asset_qr(
                    tenant_id=tid,
                    asset_id=asset.id,
                    reason="Scope",
                    expected_updated_at=ts,
                    scope=other_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            # Invalid transitions: no-op, ACTIVE on reactivate, DECOMMISSIONED, DISPOSED
            with pytest.raises(InvalidStateTransitionError, match="already"):
                transition_asset_status(
                    tenant_id=tid,
                    asset_id=asset.id,
                    to_status=AssetOperationalStatus.ACTIVE,
                    to_condition=AssetCondition.GOOD,
                    reason="No-op",
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(
                InvalidStateTransitionError, match="Only DECOMMISSIONED"
            ):
                reactivate_asset(
                    tenant_id=tid,
                    asset_id=asset.id,
                    reason="Already active",
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            ast_lock.filter.return_value.first.return_value = decomm_asset
            with pytest.raises(InvalidStateTransitionError, match="reactivate"):
                transition_asset_status(
                    tenant_id=tid,
                    asset_id=decomm_asset.id,
                    to_status=AssetOperationalStatus.ACTIVE,
                    reason="Must reactivate",
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(InvalidStateTransitionError, match="already in status"):
                decommission_asset(
                    tenant_id=tid,
                    asset_id=decomm_asset.id,
                    target_status=AssetOperationalStatus.DECOMMISSIONED,
                    reason="Already retired",
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            ast_lock.filter.return_value.first.return_value = disp_asset
            with pytest.raises(InvalidStateTransitionError, match="terminal"):
                decommission_asset(
                    tenant_id=tid,
                    asset_id=disp_asset.id,
                    target_status=AssetOperationalStatus.DECOMMISSIONED,
                    reason="Terminal",
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )


def test_laboratory_incharge_hierarchy_and_update_fields_units() -> None:
    """Exercise laboratory hierarchy, in-charge validation & metadata/lock updates."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    incharge_id = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    other_did = generate_uuid7()
    ltid = generate_uuid7()
    lt2_id = generate_uuid7()
    ts = timezone.now()
    tscope = _scope(ScopeLevel.TENANT, member_id=mid)
    dscope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did)], member_id=mid)

    with _tenant_ctx(tid):
        # 1. Input & hierarchy validations on create_laboratory
        for bad_kw in (
            {"code": " ", "name": "Valid"},
            {"code": "LAB-1", "name": ""},
            {"code": "LAB-1", "name": "Valid", "status_value": "RETIRED"},
            {"code": "LAB-1", "name": "Valid", "capacity": -5},
        ):
            with pytest.raises(ValidationDomainError):
                create_laboratory(
                    tenant_id=tid,
                    campus_id=cid,
                    department_id=did,
                    laboratory_type_id=ltid,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    **bad_kw,  # type: ignore[arg-type]
                )

        with (
            patch("apps.labops.services.laboratories.Campus.objects") as m_c,
            patch("apps.labops.services.laboratories.Department.objects") as m_d,
            patch("apps.labops.services.laboratories.LaboratoryType.objects") as m_lt,
            patch("apps.labops.services.laboratories.Membership.objects") as m_mem,
            patch("apps.labops.services.laboratories.transaction.atomic", _noop_tx),
            patch("apps.labops.services.laboratories.assert_labops_quota"),
            patch("apps.labops.services.laboratories.Laboratory.objects") as m_lab,
            patch("apps.labops.services.laboratories.AuditService.log_tenant_event"),
            patch("apps.labops.services.laboratories.OutboxService.publish"),
        ):
            c_first = m_c.filter.return_value.only.return_value.first
            d_first = m_d.filter.return_value.only.return_value.first
            lt_first = (
                m_lt.for_tenant.return_value.filter.return_value.only.return_value.first
            )
            mem_first = m_mem.filter.return_value.only.return_value.first

            c_first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                create_laboratory(
                    tenant_id=tid,
                    campus_id=cid,
                    department_id=did,
                    laboratory_type_id=ltid,
                    code="L1",
                    name="Lab",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            c_first.return_value = SimpleNamespace(
                id=cid, status=OrgUnitStatus.INACTIVE
            )
            with pytest.raises(ValidationDomainError, match="campus"):
                create_laboratory(
                    tenant_id=tid,
                    campus_id=cid,
                    department_id=did,
                    laboratory_type_id=ltid,
                    code="L1",
                    name="Lab",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            c_first.return_value = SimpleNamespace(id=cid, status=OrgUnitStatus.ACTIVE)

            d_first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                create_laboratory(
                    tenant_id=tid,
                    campus_id=cid,
                    department_id=did,
                    laboratory_type_id=ltid,
                    code="L1",
                    name="Lab",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            d_first.return_value = SimpleNamespace(
                id=did, status=OrgUnitStatus.INACTIVE
            )
            with pytest.raises(ValidationDomainError, match="department"):
                create_laboratory(
                    tenant_id=tid,
                    campus_id=cid,
                    department_id=did,
                    laboratory_type_id=ltid,
                    code="L1",
                    name="Lab",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            d_first.return_value = SimpleNamespace(id=did, status=OrgUnitStatus.ACTIVE)

            lt_first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                create_laboratory(
                    tenant_id=tid,
                    campus_id=cid,
                    department_id=did,
                    laboratory_type_id=ltid,
                    code="L1",
                    name="Lab",
                    scope=dscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            lt_first.return_value = SimpleNamespace(id=ltid, is_active=False)
            with pytest.raises(ValidationDomainError, match="laboratory type"):
                create_laboratory(
                    tenant_id=tid,
                    campus_id=cid,
                    department_id=did,
                    laboratory_type_id=ltid,
                    code="L1",
                    name="Lab",
                    scope=dscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            lt_first.return_value = SimpleNamespace(id=ltid, is_active=True)

            # In-charge validation: inactive/missing -> 400; out-of-scope -> 403
            mem_first.return_value = None
            with pytest.raises(ValidationDomainError, match="in-charge"):
                create_laboratory(
                    tenant_id=tid,
                    campus_id=cid,
                    department_id=did,
                    laboratory_type_id=ltid,
                    code="L1",
                    name="Lab",
                    incharge_membership_id=incharge_id,
                    scope=dscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            mem_first.return_value = SimpleNamespace(
                id=incharge_id, primary_campus_id=cid, primary_department_id=other_did
            )
            with pytest.raises(PermissionDeniedDomainError, match="in-charge"):
                create_laboratory(
                    tenant_id=tid,
                    campus_id=cid,
                    department_id=did,
                    laboratory_type_id=ltid,
                    code="L1",
                    name="Lab",
                    incharge_membership_id=incharge_id,
                    scope=dscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            # Duplicate campus+code -> 409, valid incharge -> 201
            mem_first.return_value = SimpleNamespace(
                id=incharge_id, primary_campus_id=cid, primary_department_id=did
            )
            lab_lock = m_lab.for_tenant.return_value.select_for_update.return_value
            lab_lock.filter.return_value.exists.return_value = True
            with pytest.raises(DuplicateResourceError):
                create_laboratory(
                    tenant_id=tid,
                    campus_id=cid,
                    department_id=did,
                    laboratory_type_id=ltid,
                    code="L1",
                    name="Lab",
                    incharge_membership_id=incharge_id,
                    scope=dscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            lab_lock.filter.return_value.exists.return_value = False
            created_lab = Laboratory(
                id=generate_uuid7(),
                tenant_id=tid,
                campus_id=cid,
                department_id=did,
                laboratory_type_id=ltid,
                code="L1",
                name="Lab",
                incharge_membership_id=incharge_id,
                status=LaboratoryStatus.ACTIVE,
            )
            m_lab.create.return_value = created_lab
            assert (
                create_laboratory(
                    tenant_id=tid,
                    campus_id=cid,
                    department_id=did,
                    laboratory_type_id=ltid,
                    code="L1",
                    name="Lab",
                    incharge_membership_id=incharge_id,
                    scope=dscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                ).incharge_membership_id
                == incharge_id
            )

        # 2. update_laboratory guards & full field mutations
        lab = Laboratory(
            id=generate_uuid7(),
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            laboratory_type_id=ltid,
            code="L-OLD",
            name="Old Lab",
            room_number="101",
            capacity=10,
            incharge_membership_id=incharge_id,
            is_bookable=True,
            lock_contained_assets=True,
            status=LaboratoryStatus.ACTIVE,
        )
        lab.updated_at = ts

        with pytest.raises(ValidationDomainError):
            update_laboratory(
                tenant_id=tid,
                laboratory_id=lab.id,
                expected_updated_at=ts,
                status_value="INVALID",
                scope=tscope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(ValidationDomainError):
            update_laboratory(
                tenant_id=tid,
                laboratory_id=lab.id,
                expected_updated_at=ts,
                capacity=-1,
                scope=tscope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        with (
            patch("apps.labops.services.laboratories.transaction.atomic", _noop_tx),
            patch("apps.labops.services.laboratories.Laboratory.objects") as m_lab,
            patch("apps.labops.services.laboratories.LaboratoryType.objects") as m_lt,
            patch("apps.labops.services.laboratories.Membership.objects") as m_mem,
            patch("apps.labops.services.laboratories.Asset.objects") as m_ast,
            patch(
                "apps.labops.services.laboratories.flag_impacted_bookings_and_notify"
            ) as m_blk,
            patch(
                "apps.labops.services.laboratories.AuditService.log_tenant_event"
            ) as m_aud,
            patch("apps.labops.services.laboratories.OutboxService.publish"),
        ):
            lab_lock = m_lab.for_tenant.return_value.select_for_update.return_value
            lab_lock.filter.return_value.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                update_laboratory(
                    tenant_id=tid,
                    laboratory_id=lab.id,
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            lab_lock.filter.return_value.first.return_value = lab
            with pytest.raises(PermissionDeniedDomainError):
                update_laboratory(
                    tenant_id=tid,
                    laboratory_id=lab.id,
                    expected_updated_at=ts,
                    scope=_scope(ScopeLevel.DEPARTMENT, dept_ids=[str(other_did)]),
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            lt_first = (
                m_lt.for_tenant.return_value.filter.return_value.only.return_value.first
            )
            lt_first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                update_laboratory(
                    tenant_id=tid,
                    laboratory_id=lab.id,
                    expected_updated_at=ts,
                    laboratory_type_id=lt2_id,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            lt_first.return_value = SimpleNamespace(id=lt2_id, is_active=False)
            with pytest.raises(ValidationDomainError):
                update_laboratory(
                    tenant_id=tid,
                    laboratory_id=lab.id,
                    expected_updated_at=ts,
                    laboratory_type_id=lt2_id,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            lt_first.return_value = SimpleNamespace(id=lt2_id, is_active=True)

            with pytest.raises(ValidationDomainError):
                update_laboratory(
                    tenant_id=tid,
                    laboratory_id=lab.id,
                    expected_updated_at=ts,
                    code=" ",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            m_lab.for_tenant.return_value.filter.return_value.exclude.return_value.exists.return_value = (  # noqa: E501
                True
            )
            with pytest.raises(DuplicateResourceError):
                update_laboratory(
                    tenant_id=tid,
                    laboratory_id=lab.id,
                    expected_updated_at=ts,
                    code="L-DUP",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            m_lab.for_tenant.return_value.filter.return_value.exclude.return_value.exists.return_value = (  # noqa: E501
                False
            )
            with pytest.raises(ValidationDomainError):
                update_laboratory(
                    tenant_id=tid,
                    laboratory_id=lab.id,
                    expected_updated_at=ts,
                    name="",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            # Update fields, clear_incharge, bookability & lock_contained_assets
            m_blk.return_value = BookingImpactSummary(1, (generate_uuid7(),), (mid,))
            with patch.object(lab, "full_clean"), patch.object(lab, "save"):
                res_upd = update_laboratory(
                    tenant_id=tid,
                    laboratory_id=lab.id,
                    expected_updated_at=ts,
                    laboratory_type_id=lt2_id,
                    code="L-NEW",
                    name="Photonics Annex",
                    room_number="202B",
                    capacity=24,
                    clear_incharge=True,
                    is_bookable=False,
                    lock_contained_assets=False,
                    status_value=LaboratoryStatus.ACTIVE,
                    reason="Reassigned annex bench",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            assert res_upd.laboratory.code == "L-NEW"
            assert res_upd.laboratory.incharge_membership_id is None
            assert res_upd.booking_impact.impacted_count == 1
            m_ast.for_tenant.assert_not_called()
            m_blk.assert_called_once()
            assert m_blk.call_args.kwargs["impact_reason"] == "LABORATORY_LOCKED"
            assert m_aud.call_args.kwargs["action"] == "labops.laboratory_updated"
            assert (
                m_aud.call_args.kwargs["changes"]["reason"] == "Reassigned annex bench"
            )

            # Second update: assign new in-charge + unchanged field branches
            new_incharge = generate_uuid7()
            m_mem.filter.return_value.only.return_value.first.return_value = (
                SimpleNamespace(
                    id=new_incharge, primary_campus_id=cid, primary_department_id=did
                )
            )
            with patch.object(lab, "full_clean"), patch.object(lab, "save"):
                update_laboratory(
                    tenant_id=tid,
                    laboratory_id=lab.id,
                    expected_updated_at=ts,
                    code="L-NEW",
                    name="Photonics Annex",
                    room_number="202B",
                    capacity=24,
                    incharge_membership_id=new_incharge,
                    is_bookable=False,
                    lock_contained_assets=False,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                assert lab.incharge_membership_id == new_incharge

                # Clear when already None after resetting incharge_membership_id
                lab.incharge_membership_id = None
                update_laboratory(
                    tenant_id=tid,
                    laboratory_id=lab.id,
                    expected_updated_at=ts,
                    clear_incharge=True,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )


def test_taxonomy_update_delete_and_validation_units() -> None:
    """Exercise taxonomy validation, updates, reparenting & delete checks."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    tscope = _scope(ScopeLevel.TENANT, member_id=mid)

    with _tenant_ctx(tid):
        # 1. Code & name normalization bounds
        with pytest.raises(ValidationDomainError):
            create_laboratory_type(
                tenant_id=tid,
                code=" ",
                name="Valid",
                scope=tscope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(ValidationDomainError):
            create_asset_category(
                tenant_id=tid,
                code="CAT",
                name=" ",
                scope=tscope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        lt = LaboratoryType(
            id=generate_uuid7(),
            tenant_id=tid,
            code="OPT",
            name="Optics",
            description="Initial",
            is_active=True,
        )
        root_id = generate_uuid7()
        root_cat = AssetCategory(
            id=root_id, tenant_id=tid, parent_id=None, code="ROOT", name="Instruments"
        )
        cat = AssetCategory(
            id=generate_uuid7(),
            tenant_id=tid,
            parent_id=None,
            code="MIC",
            name="Microscopes",
            requires_calibration=False,
            is_active=True,
        )

        # 2. update_laboratory_type & delete_laboratory_type
        with (
            patch("apps.labops.services.taxonomy.transaction.atomic", _noop_tx),
            patch("apps.labops.services.taxonomy.LaboratoryType.objects") as m_lt,
            patch("apps.labops.services.taxonomy.Laboratory.objects") as m_lab,
            patch(
                "apps.labops.services.taxonomy.AuditService.log_tenant_event"
            ) as m_aud,
        ):
            lt_lock = m_lt.for_tenant.return_value.select_for_update.return_value
            lt_lock.filter.return_value.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                update_laboratory_type(
                    tenant_id=tid,
                    type_id=lt.id,
                    name="New",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(ResourceNotFoundDomainError):
                delete_laboratory_type(
                    tenant_id=tid,
                    type_id=lt.id,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            lt_lock.filter.return_value.first.return_value = lt
            m_lt.for_tenant.return_value.filter.return_value.exclude.return_value.exists.return_value = (  # noqa: E501
                True
            )
            with pytest.raises(DuplicateResourceError):
                update_laboratory_type(
                    tenant_id=tid,
                    type_id=lt.id,
                    code="BIO",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            m_lt.for_tenant.return_value.filter.return_value.exclude.return_value.exists.return_value = (  # noqa: E501
                False
            )
            with patch.object(lt, "full_clean"), patch.object(lt, "save"):
                upd_lt = update_laboratory_type(
                    tenant_id=tid,
                    type_id=lt.id,
                    code="opt2",
                    name=None,
                    description="Updated optical labs",
                    is_active=False,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                assert upd_lt.code == "OPT2"
                assert upd_lt.description == "Updated optical labs"
                assert upd_lt.is_active is False

                # Unchanged code/name/description branch coverage
                update_laboratory_type(
                    tenant_id=tid,
                    type_id=lt.id,
                    code="OPT2",
                    name="Optics",
                    description="Updated optical labs",
                    is_active=False,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            # Happy-path delete_laboratory_type when unused
            m_lab.for_tenant.return_value.filter.return_value.exists.return_value = (
                False
            )
            with patch.object(lt, "delete") as m_del:
                delete_laboratory_type(
                    tenant_id=tid,
                    type_id=lt.id,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                m_del.assert_called_once()
                assert (
                    m_aud.call_args.kwargs["action"] == "labops.laboratory_type_deleted"
                )

        # 3. create_asset_category dup check, update_asset_category & delete checks
        def _lookup_parent(**kw: Any) -> Any:
            cid = kw.get("id")
            obj = root_cat if cid == root_id else None
            return SimpleNamespace(only=lambda *_: SimpleNamespace(first=lambda: obj))

        with (
            patch("apps.labops.services.taxonomy.transaction.atomic", _noop_tx),
            patch("apps.labops.services.taxonomy.AssetCategory.objects") as m_cat,
            patch("apps.labops.services.taxonomy.Asset.objects") as m_ast,
            patch(
                "apps.labops.services.taxonomy.AuditService.log_tenant_event"
            ) as m_aud,
        ):
            cat_lock = m_cat.for_tenant.return_value.select_for_update.return_value
            cat_lock.filter.return_value.exists.return_value = True
            with pytest.raises(DuplicateResourceError):
                create_asset_category(
                    tenant_id=tid,
                    code="MIC",
                    name="Microscopes",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            cat_lock.filter.return_value.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                update_asset_category(
                    tenant_id=tid,
                    category_id=cat.id,
                    name="X",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(ResourceNotFoundDomainError):
                delete_asset_category(
                    tenant_id=tid,
                    category_id=cat.id,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            cat_lock.filter.return_value.first.return_value = cat
            with pytest.raises(ValidationDomainError, match="own parent"):
                update_asset_category(
                    tenant_id=tid,
                    category_id=cat.id,
                    parent_id=cat.id,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            m_cat.for_tenant.return_value.filter.side_effect = _lookup_parent
            with pytest.raises(ResourceNotFoundDomainError, match="Parent"):
                update_asset_category(
                    tenant_id=tid,
                    category_id=cat.id,
                    parent_id=generate_uuid7(),
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            # Reparent cleanly + rename/toggle all fields
            m_cat.for_tenant.return_value.filter.side_effect = None
            m_cat.for_tenant.return_value.filter.return_value.only.return_value.first.side_effect = [  # noqa: E501
                root_cat
            ]
            m_cat.for_tenant.return_value.filter.return_value.exclude.return_value.exists.return_value = (  # noqa: E501
                True
            )
            with pytest.raises(DuplicateResourceError):
                update_asset_category(
                    tenant_id=tid,
                    category_id=cat.id,
                    code="DUP",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            m_cat.for_tenant.return_value.filter.return_value.only.return_value.first.side_effect = [  # noqa: E501
                root_cat
            ]
            m_cat.for_tenant.return_value.filter.return_value.exclude.return_value.exists.return_value = (  # noqa: E501
                False
            )
            with patch.object(cat, "full_clean"), patch.object(cat, "save"):
                upd_cat = update_asset_category(
                    tenant_id=tid,
                    category_id=cat.id,
                    parent_id=root_id,
                    code="mic-pro",
                    name="Optical Microscopes",
                    requires_calibration=True,
                    is_active=False,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                assert upd_cat.parent_id == root_id
                assert upd_cat.code == "MIC-PRO"
                assert upd_cat.requires_calibration is True
                assert upd_cat.is_active is False
                assert (
                    m_aud.call_args.kwargs["action"] == "labops.asset_category_updated"
                )

                # Clear parent when set + unchanged code/name + clear when None
                update_asset_category(
                    tenant_id=tid,
                    category_id=cat.id,
                    clear_parent=True,
                    code="MIC-PRO",
                    name="Optical Microscopes",
                    requires_calibration=True,
                    is_active=False,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                assert cat.parent_id is None
                update_asset_category(
                    tenant_id=tid,
                    category_id=cat.id,
                    clear_parent=True,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            # Delete blocked by child categories (409), then by referenced assets (409)
            m_cat.for_tenant.return_value.filter.return_value.exists.return_value = True
            with pytest.raises(DuplicateResourceError, match="child"):
                delete_asset_category(
                    tenant_id=tid,
                    category_id=cat.id,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            m_cat.for_tenant.return_value.filter.return_value.exists.return_value = (
                False
            )
            m_ast.for_tenant.return_value.filter.return_value.exists.return_value = True
            with pytest.raises(DuplicateResourceError, match="assets"):
                delete_asset_category(
                    tenant_id=tid,
                    category_id=cat.id,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )


def test_asset_document_attachment_and_authorizer_guards_units() -> None:
    """Exercise asset document validation, quarantine, same-dept IDOR & scope exits."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    did = generate_uuid7()
    other_did = generate_uuid7()
    member_a = generate_uuid7()
    member_b = generate_uuid7()
    tscope = _scope(ScopeLevel.TENANT, member_id=member_a)
    d1_scope_a = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did)], member_id=member_a)
    d1_scope_b = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did)], member_id=member_b)
    d2_scope = _scope(
        ScopeLevel.DEPARTMENT, dept_ids=[str(other_did)], member_id=member_b
    )

    active_asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=generate_uuid7(),
        department_id=did,
        laboratory_id=generate_uuid7(),
        category_id=generate_uuid7(),
        asset_code="AST-DOC",
        name="FTIR Unit",
        operational_status=AssetOperationalStatus.ACTIVE,
        qr_identifier="LABOPS-QR-DOC",
    )
    disposed_asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=generate_uuid7(),
        department_id=did,
        laboratory_id=generate_uuid7(),
        category_id=generate_uuid7(),
        asset_code="AST-DISP-DOC",
        name="Disposed Unit",
        operational_status=AssetOperationalStatus.DISPOSED,
        qr_identifier="LABOPS-QR-DISP-DOC",
    )
    frec_ok = FileRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        module=DocumentModule.LABOPS,
        original_filename="manual.pdf",
        s3_key="labops/manual.pdf",
        mime_type="application/pdf",
        size_bytes=512,
        upload_status=FileUploadStatus.AVAILABLE,
        uploaded_by_membership_id=member_a,
    )

    with _tenant_ctx(tid):
        # 1. Generic LabOps authorizer exits: TENANT scope, unlinked write, own read
        authorize_labops_document_access(
            DocumentAuthorizationContext(
                tenant_id=tid,
                module=DocumentModule.LABOPS,
                caller_membership_id=member_a,
                caller_scope=tscope,
                write=True,
                resource_type="assets",
                resource_id=active_asset.id,
                caller_permissions=frozenset({"labops.assets.create"}),
            )
        )
        authorize_labops_document_access(
            DocumentAuthorizationContext(
                tenant_id=tid,
                module=DocumentModule.LABOPS,
                caller_membership_id=member_a,
                caller_scope=d1_scope_a,
                write=True,
                resource_type="assets",
                resource_id=None,
                caller_permissions=frozenset({"labops.assets.create"}),
            )
        )
        with (
            patch("apps.labops.services.documents.AssetDocument.objects") as m_adoc,
            patch(
                "apps.labops.services.documents.MaintenanceAttachment.objects"
            ) as m_matt,
            patch("apps.labops.services.documents.CalibrationRecord.objects") as m_cal,
            patch("apps.labops.services.documents.PurchaseRecord.objects") as m_po,
            patch("apps.labops.services.documents.ImportJob.objects") as m_imp,
        ):
            m_adoc.for_tenant.return_value.filter.return_value.values_list.return_value = (  # noqa: E501
                []
            )
            m_matt.for_tenant.return_value.filter.return_value.values_list.return_value = (  # noqa: E501
                []
            )
            m_cal.for_tenant.return_value.filter.return_value.values_list.return_value = (  # noqa: E501
                []
            )
            m_po.for_tenant.return_value.filter.return_value = []
            m_imp.for_tenant.return_value.filter.return_value = []
            authorize_labops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.LABOPS,
                    caller_membership_id=member_a,
                    caller_scope=d1_scope_a,
                    write=False,
                    file_record=frec_ok,
                    caller_permissions=frozenset({"labops.assets.view"}),
                )
            )

        # 2. Validation & lifecycle blocks on upload / attach / download / detach
        with pytest.raises(ValidationDomainError, match="document type"):
            attach_asset_document(
                tenant_id=tid,
                asset_id=active_asset.id,
                file_record_id=frec_ok.id,
                document_type="UNKNOWN_DOC",
                title="Manual",
                scope=tscope,
                actor_user_id=uid,
                actor_membership_id=member_a,
            )
        with pytest.raises(ValidationDomainError, match="title"):
            attach_asset_document(
                tenant_id=tid,
                asset_id=active_asset.id,
                file_record_id=frec_ok.id,
                document_type=AssetDocumentType.MANUAL,
                title="   ",
                scope=tscope,
                actor_user_id=uid,
                actor_membership_id=member_a,
            )

        with (
            patch("apps.labops.services.documents.transaction.atomic", _noop_tx),
            patch("apps.labops.services.documents.Asset.objects") as m_ast,
            patch("apps.labops.services.documents.FileRecord.objects") as m_fr,
            patch("apps.labops.services.documents.AssetDocument.objects") as m_adoc,
            patch(
                "apps.labops.services.documents.MaintenanceAttachment.objects"
            ) as m_matt,
            patch("apps.labops.services.documents.CalibrationRecord.objects") as m_cal,
            patch("apps.labops.services.documents.PurchaseRecord.objects") as m_po,
            patch("apps.labops.services.documents.ImportJob.objects") as m_imp,
        ):
            m_matt.for_tenant.return_value.filter.return_value.exists.return_value = (
                False
            )
            m_cal.for_tenant.return_value.filter.return_value.exists.return_value = (
                False
            )
            m_po.for_tenant.return_value.filter.return_value.exists.return_value = False
            m_imp.for_tenant.return_value.filter.return_value.exists.return_value = (
                False
            )
            m_fr_sel = m_fr.for_tenant.return_value.select_for_update.return_value
            m_ast.for_tenant.return_value.filter.return_value.first.return_value = (
                disposed_asset
            )
            with pytest.raises(InvalidStateTransitionError, match="DISPOSED"):
                create_asset_document_upload_url(
                    tenant_id=tid,
                    asset_id=disposed_asset.id,
                    original_filename="m.pdf",
                    mime_type="application/pdf",
                    size_bytes=100,
                    scope=tscope,
                    uploaded_by_membership_id=member_a,
                    actor_user_id=uid,
                    caller_permissions=frozenset({"labops.assets.create"}),
                )

            ast_lock = m_ast.for_tenant.return_value.select_for_update.return_value
            ast_lock.filter.return_value.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                attach_asset_document(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    file_record_id=frec_ok.id,
                    document_type=AssetDocumentType.MANUAL,
                    title="SOP",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=member_a,
                )
            with pytest.raises(ResourceNotFoundDomainError):
                detach_asset_document(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    document_id=generate_uuid7(),
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=member_a,
                )

            ast_lock.filter.return_value.first.return_value = disposed_asset
            with pytest.raises(InvalidStateTransitionError, match="DISPOSED"):
                attach_asset_document(
                    tenant_id=tid,
                    asset_id=disposed_asset.id,
                    file_record_id=frec_ok.id,
                    document_type=AssetDocumentType.MANUAL,
                    title="SOP",
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=member_a,
                )
            with pytest.raises(InvalidStateTransitionError, match="DISPOSED"):
                detach_asset_document(
                    tenant_id=tid,
                    asset_id=disposed_asset.id,
                    document_id=generate_uuid7(),
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=member_a,
                )

            ast_lock.filter.return_value.first.return_value = active_asset
            m_ast.for_tenant.return_value.filter.return_value.first.return_value = (
                active_asset
            )
            with pytest.raises(PermissionDeniedDomainError):
                detach_asset_document(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    document_id=generate_uuid7(),
                    scope=d2_scope,
                    actor_user_id=uid,
                    actor_membership_id=member_b,
                )

            # FileRecord validation, quarantine, pending, cross-asset & same-dept IDOR
            m_fr_sel.filter.return_value.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                attach_asset_document(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    file_record_id=frec_ok.id,
                    document_type=AssetDocumentType.MANUAL,
                    title="SOP",
                    scope=d1_scope_a,
                    actor_user_id=uid,
                    actor_membership_id=member_a,
                )

            wrong_mod = FileRecord(
                id=generate_uuid7(),
                tenant_id=tid,
                module=DocumentModule.REPORTS,
                original_filename="r.pdf",
                s3_key="k",
                mime_type="application/pdf",
                size_bytes=10,
                upload_status=FileUploadStatus.AVAILABLE,
            )
            m_fr_sel.filter.return_value.first.return_value = wrong_mod
            with pytest.raises(ValidationDomainError, match="labops"):
                attach_asset_document(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    file_record_id=wrong_mod.id,
                    document_type=AssetDocumentType.MANUAL,
                    title="SOP",
                    scope=d1_scope_a,
                    actor_user_id=uid,
                    actor_membership_id=member_a,
                )

            quarantined = FileRecord(
                id=generate_uuid7(),
                tenant_id=tid,
                module=DocumentModule.LABOPS,
                original_filename="q.pdf",
                s3_key="k",
                mime_type="application/pdf",
                size_bytes=10,
                upload_status=FileUploadStatus.QUARANTINED,
            )
            m_fr_sel.filter.return_value.first.return_value = quarantined
            with pytest.raises(LabOpsAPIError) as exc_q:
                attach_asset_document(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    file_record_id=quarantined.id,
                    document_type=AssetDocumentType.MANUAL,
                    title="SOP",
                    scope=d1_scope_a,
                    actor_user_id=uid,
                    actor_membership_id=member_a,
                )
            assert exc_q.value.error_code == "DOCUMENT_QUARANTINED"
            assert exc_q.value.status_code == 403

            pending = FileRecord(
                id=generate_uuid7(),
                tenant_id=tid,
                module=DocumentModule.LABOPS,
                original_filename="p.pdf",
                s3_key="k",
                mime_type="application/pdf",
                size_bytes=10,
                upload_status=FileUploadStatus.PENDING_UPLOAD,
            )
            m_fr_sel.filter.return_value.first.return_value = pending
            with pytest.raises(InvalidStateTransitionError, match="confirmed"):
                attach_asset_document(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    file_record_id=pending.id,
                    document_type=AssetDocumentType.MANUAL,
                    title="SOP",
                    scope=d1_scope_a,
                    actor_user_id=uid,
                    actor_membership_id=member_a,
                )

            m_fr_sel.filter.return_value.first.return_value = frec_ok
            adoc_flt = m_adoc.for_tenant.return_value.filter.return_value
            adoc_flt.filter.return_value.exists.return_value = False
            adoc_flt.exclude.return_value.exists.return_value = True
            with pytest.raises(DuplicateResourceError, match="another asset"):
                attach_asset_document(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    file_record_id=frec_ok.id,
                    document_type=AssetDocumentType.MANUAL,
                    title="SOP",
                    scope=d1_scope_a,
                    actor_user_id=uid,
                    actor_membership_id=member_a,
                )

            # Different member inside the SAME dept cannot hijack member_a's upload
            adoc_flt.exclude.return_value.exists.return_value = False
            with pytest.raises(PermissionDeniedDomainError, match="another staff"):
                attach_asset_document(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    file_record_id=frec_ok.id,
                    document_type=AssetDocumentType.MANUAL,
                    title="Hijack",
                    scope=d1_scope_b,
                    actor_user_id=uid,
                    actor_membership_id=member_b,
                )

            # Missing AssetDocument link on download & detach -> 404
            m_adoc.for_tenant.return_value.filter.return_value.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                create_asset_document_download_url(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    document_id=generate_uuid7(),
                    scope=d1_scope_a,
                    caller_permissions=frozenset({"labops.assets.view"}),
                )
            adoc_lock = m_adoc.for_tenant.return_value.select_for_update.return_value
            adoc_lock.filter.return_value.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                detach_asset_document(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    document_id=generate_uuid7(),
                    scope=d1_scope_a,
                    actor_user_id=uid,
                    actor_membership_id=member_a,
                )


def test_custodian_and_transfer_validation_units() -> None:
    """Exercise custodian assignment/unassignment & transfer guard branches."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    other_did = generate_uuid7()
    lab1_id = generate_uuid7()
    lab2_id = generate_uuid7()
    ts = timezone.now()
    tscope = _scope(ScopeLevel.TENANT, member_id=mid)
    d1_scope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did)], member_id=mid)
    d2_scope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(other_did)], member_id=mid)

    active_asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_id=lab1_id,
        category_id=generate_uuid7(),
        asset_code="AST-TR",
        name="Oscilloscope",
        operational_status=AssetOperationalStatus.ACTIVE,
        qr_identifier="LABOPS-QR-TR",
    )
    active_asset.updated_at = ts
    retired_asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_id=lab1_id,
        category_id=generate_uuid7(),
        asset_code="AST-RET",
        name="Retired Scope",
        operational_status=AssetOperationalStatus.DECOMMISSIONED,
        qr_identifier="LABOPS-QR-RET",
    )
    retired_asset.updated_at = ts
    active_dest_lab = Laboratory(
        id=lab2_id,
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_type_id=generate_uuid7(),
        code="L2",
        name="Lab 2",
        status=LaboratoryStatus.ACTIVE,
    )
    inactive_dest_lab = Laboratory(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_type_id=generate_uuid7(),
        code="L-DEAD",
        name="Inactive Dest",
        status=LaboratoryStatus.INACTIVE,
    )

    with _tenant_ctx(tid):
        # Blank transfer reason rejected immediately
        with pytest.raises(ValidationDomainError, match="reason"):
            transfer_asset(
                tenant_id=tid,
                asset_id=active_asset.id,
                to_laboratory_id=lab2_id,
                reason="   ",
                expected_updated_at=ts,
                scope=tscope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        with (
            patch("apps.labops.services.transfers.transaction.atomic", _noop_tx),
            patch("apps.labops.services.transfers.Asset.objects") as m_ast,
            patch("apps.labops.services.transfers.Laboratory.objects") as m_lab,
            patch("apps.labops.services.transfers.Membership.objects") as m_mem,
            patch("apps.labops.services.transfers.AssetAssignment.objects") as m_asgn,
            patch("apps.labops.services.transfers.AssetTransfer.objects") as m_tr,
            patch(
                "apps.labops.services.transfers.flag_impacted_bookings_and_notify"
            ) as m_blk,
            patch("apps.labops.services.transfers.AuditService.log_tenant_event"),
            patch("apps.labops.services.transfers.OutboxService.publish"),
        ):
            ast_lock = _wire_asset_locks(
                m_ast,
                m_lab,
                extra_lab_fn=lambda: (
                    m_lab.for_tenant.return_value.filter.return_value.first()
                ),
            )
            ast_lock.filter.return_value.first.return_value = None
            for fn_call in (
                lambda: assign_asset_custodian(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    assignee_membership_id=mid,
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                ),
                lambda: unassign_asset_custodian(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                ),
                lambda: transfer_asset(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    to_laboratory_id=lab2_id,
                    reason="Missing",
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                ),
            ):
                with pytest.raises(ResourceNotFoundDomainError):
                    fn_call()

            ast_lock.filter.return_value.first.return_value = active_asset
            for scoped_call in (
                lambda: assign_asset_custodian(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    assignee_membership_id=mid,
                    expected_updated_at=ts,
                    scope=d2_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                ),
                lambda: unassign_asset_custodian(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    expected_updated_at=ts,
                    scope=d2_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                ),
                lambda: transfer_asset(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    to_laboratory_id=lab2_id,
                    reason="Out of source scope",
                    expected_updated_at=ts,
                    scope=d2_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                ),
            ):
                with pytest.raises(PermissionDeniedDomainError):
                    scoped_call()

            # Retired assets blocked for assignment & transfer
            ast_lock.filter.return_value.first.return_value = retired_asset
            with pytest.raises(InvalidStateTransitionError):
                assign_asset_custodian(
                    tenant_id=tid,
                    asset_id=retired_asset.id,
                    assignee_membership_id=mid,
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            with pytest.raises(InvalidStateTransitionError):
                transfer_asset(
                    tenant_id=tid,
                    asset_id=retired_asset.id,
                    to_laboratory_id=lab2_id,
                    reason="Retired",
                    expected_updated_at=ts,
                    scope=tscope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            # Assignee validation, scope check & duplicate active custodian
            ast_lock.filter.return_value.first.return_value = active_asset
            m_mem.filter.return_value.only.return_value.first.return_value = None
            with pytest.raises(ValidationDomainError, match="active member"):
                assign_asset_custodian(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    assignee_membership_id=generate_uuid7(),
                    expected_updated_at=ts,
                    scope=d1_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            m_mem.filter.return_value.only.return_value.first.return_value = (
                SimpleNamespace(
                    id=generate_uuid7(),
                    primary_campus_id=cid,
                    primary_department_id=other_did,
                )
            )
            with pytest.raises(PermissionDeniedDomainError, match="custodian"):
                assign_asset_custodian(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    assignee_membership_id=generate_uuid7(),
                    expected_updated_at=ts,
                    scope=d1_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            m_mem.filter.return_value.only.return_value.first.return_value = (
                SimpleNamespace(
                    id=mid, primary_campus_id=cid, primary_department_id=did
                )
            )
            asgn_lock = m_asgn.for_tenant.return_value.select_for_update.return_value
            asgn_lock.filter.return_value.exists.return_value = True
            with pytest.raises(DuplicateResourceError, match="already"):
                assign_asset_custodian(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    assignee_membership_id=mid,
                    expected_updated_at=ts,
                    scope=d1_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            # Unassign: no active assignment (409), then closing with notes appended
            asgn_lock.filter.return_value.first.return_value = None
            with pytest.raises(InvalidStateTransitionError, match="does not have"):
                unassign_asset_custodian(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    expected_updated_at=ts,
                    scope=d1_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            open_asgn = SimpleNamespace(
                id=generate_uuid7(),
                assignee_membership_id=mid,
                unassigned_at=None,
                notes="Issued on Day 1",
                full_clean=MagicMock(),
                save=MagicMock(),
            )
            asgn_lock.filter.return_value.first.return_value = open_asgn
            with patch.object(active_asset, "save"):
                _, closed = unassign_asset_custodian(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    notes="Handed over cleanly",
                    expected_updated_at=ts,
                    scope=d1_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            assert closed.notes == "Issued on Day 1\nUnassigned: Handed over cleanly"

            # Transfer: same lab (400), missing dest (404), INACTIVE dest (400), no cust
            with pytest.raises(ValidationDomainError, match="differ"):
                transfer_asset(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    to_laboratory_id=lab1_id,
                    reason="No-op",
                    expected_updated_at=ts,
                    scope=d1_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            m_lab.for_tenant.return_value.filter.return_value.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError, match="Destination"):
                transfer_asset(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    to_laboratory_id=lab2_id,
                    reason="Missing lab",
                    expected_updated_at=ts,
                    scope=d1_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            m_lab.for_tenant.return_value.filter.return_value.first.return_value = (
                inactive_dest_lab
            )
            with pytest.raises(ValidationDomainError, match="INACTIVE"):
                transfer_asset(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    to_laboratory_id=inactive_dest_lab.id,
                    reason="Closed dest",
                    expected_updated_at=ts,
                    scope=d1_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            m_lab.for_tenant.return_value.filter.return_value.first.return_value = (
                active_dest_lab
            )
            asgn_lock.filter.return_value.order_by.return_value.first.return_value = (
                None
            )
            asgn_lock.filter.return_value.first.return_value = None
            m_tr.create.return_value = SimpleNamespace(id=generate_uuid7())
            m_blk.return_value = BookingImpactSummary(0, (), ())
            with (
                patch.object(active_asset, "full_clean"),
                patch.object(active_asset, "save"),
            ):
                t_res = transfer_asset(
                    tenant_id=tid,
                    asset_id=active_asset.id,
                    to_laboratory_id=lab2_id,
                    reason="Bench reallocation",
                    expected_updated_at=ts,
                    scope=d1_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            assert t_res.closed_assignment_id is None
            assert t_res.asset.laboratory_id == lab2_id
