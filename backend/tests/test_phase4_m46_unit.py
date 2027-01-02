"""Offline unit tests for LabOps M4.6 Bookings & Bulk Asset Imports."""

from __future__ import annotations

import io
import struct
import uuid
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch

import openpyxl
import pytest
from django.db import IntegrityError
from django.db.models import Q
from django.test import override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.accounts.models import UserStatus
from apps.core.csv_safety import sanitize_csv_cell
from apps.core.exceptions import (
    BookingConflictError,
    FileTooLargeError,
    PermissionDeniedDomainError,
    QuotaExceededError,
    UnsupportedFileTypeError,
    ValidationDomainError,
)
from apps.core.middleware import bind_verified_request_context
from apps.core.models import generate_uuid7
from apps.core.storage import ObjectStorageConfig
from apps.core.tenancy import _CURRENT_TENANT_ID
from apps.documents.models import (
    DocumentModule,
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.documents.services import (
    DocumentAuthorizationContext,
    read_available_file_bytes,
)
from apps.labops.enums import (
    AssetBookingMode,
    AssetCondition,
    AssetOperationalStatus,
    BookingApprovalDecision,
    BookingResourceType,
    BookingStatus,
    ImportJobStatus,
    LaboratoryStatus,
)
from apps.labops.events import resolve_effective_booking_impact_reason
from apps.labops.exceptions import (
    ConcurrentModificationError,
    DuplicateResourceError,
)
from apps.labops.models import (
    Asset,
    AssetCategory,
    Booking,
    BookingApproval,
    ImportJob,
    Laboratory,
    Supplier,
)
from apps.labops.selectors import (
    booking_allowed_in_scope,
    build_bookable_asset_context,
    import_job_allowed_in_scope,
    list_bookable_assets_for_booking_selector,
    list_bookings,
    list_import_jobs,
)
from apps.labops.serializers import (
    BookableAssetOptionSerializer,
    BookingSerializer,
    ImportJobSerializer,
)
from apps.labops.services.bookings import (
    BookingMutationResult,
    approve_booking,
    cancel_booking,
    check_booking_availability,
    check_in_booking,
    complete_booking,
    reject_booking,
    request_booking,
)
from apps.labops.services.documents import (
    authorize_labops_document_access,
    create_asset_import_error_download_url,
    create_asset_import_upload_url,
)
from apps.labops.services.imports import (
    _XLSX_STREAM_CHUNK_BYTES,
    MAX_IMPORT_ROWS,
    MAX_XLSX_COMPRESSION_RATIO,
    MAX_XLSX_MEMBER_COUNT,
    MAX_XLSX_UNCOMPRESSED_BYTES,
    _inspect_xlsx_zip_safety,
    _parse_xlsx_bytes,
    execute_import_job,
    generate_asset_import_template,
    get_importer_spec,
    mark_import_job_failed,
    validate_import_job,
)
from apps.labops.tasks import execute_import_job_task, validate_import_job_task
from apps.labops.views import (
    AssetImportErrorDownloadUrlView,
    AssetImportJobConfirmView,
    AssetImportJobDetailView,
    AssetImportJobListCreateView,
    AssetImportJobRetryView,
    AssetImportJobValidateView,
    AssetImportTemplateDownloadView,
    AssetImportUploadUrlView,
    BookableAssetListView,
    BookingApproveView,
    BookingAvailabilityView,
    BookingCancelView,
    BookingCheckInView,
    BookingCompleteView,
    BookingDetailView,
    BookingListCreateView,
    BookingRejectView,
)
from apps.notifications.models import NotificationCategory
from apps.notifications.services import (
    _format_event_copy,
    categorize_event_type,
)
from apps.organizations.models import Campus, MembershipStatus, ScopeLevel
from apps.outbox.models import OutboxEvent
from apps.permissions.catalog import (
    _RESEARCH_COORDINATOR_PERMISSIONS,
    PROPOSED_PERMISSIONS_GOV_015,
)
from apps.permissions.evaluator import EvaluatedRBAC, ScopeResolver

pytestmark = pytest.mark.unit


@contextmanager
def _noop_tx(*_args: object, **_kwargs: object) -> Iterator[None]:
    yield


@contextmanager
def _fake_tenant_ctx(tid: uuid.UUID) -> Iterator[uuid.UUID]:
    tok = _CURRENT_TENANT_ID.set(tid)
    try:
        yield tid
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


def _make_lab(
    tid: uuid.UUID,
    cid: uuid.UUID,
    did: uuid.UUID,
    *,
    code: str = "ECE-101",
    status: str = LaboratoryStatus.ACTIVE,
    is_bookable: bool = True,
    lock_contained_assets: bool = True,
    incharge_id: uuid.UUID | None = None,
) -> Laboratory:
    return Laboratory(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_type_id=generate_uuid7(),
        name="VLSI Verification Lab",
        code=code,
        status=status,
        is_bookable=is_bookable,
        lock_contained_assets=lock_contained_assets,
        incharge_membership_id=incharge_id,
    )


def _make_asset(
    tid: uuid.UUID,
    lab: Laboratory,
    *,
    asset_code: str = "EQP-1001",
    operational_status: str = AssetOperationalStatus.ACTIVE,
    is_bookable: bool = True,
    booking_mode: str = AssetBookingMode.FOLLOW_LAB_LOCK,
) -> Asset:
    return Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=lab.campus_id,
        department_id=lab.department_id,
        laboratory_id=lab.id,
        category_id=generate_uuid7(),
        asset_code=asset_code,
        name="Logic Analyzer 34Ch",
        operational_status=operational_status,
        condition=AssetCondition.GOOD,
        qr_identifier=f"QR-{uuid.uuid4().hex[:12].upper()}",
        is_bookable=is_bookable,
        booking_mode=booking_mode,
    )


def _make_booking(
    tid: uuid.UUID,
    *,
    resource_type: str = BookingResourceType.LABORATORY,
    lab: Laboratory | None = None,
    asset: Asset | None = None,
    requester_id: uuid.UUID | None = None,
    starts_at: datetime | None = None,
    ends_at: datetime | None = None,
    status: str = BookingStatus.PENDING,
) -> Booking:
    now = datetime.now(UTC)
    s_dt = starts_at or (now + timedelta(hours=2))
    e_dt = ends_at or (s_dt + timedelta(hours=2))
    bk = Booking(
        id=generate_uuid7(),
        tenant_id=tid,
        resource_type=resource_type,
        laboratory_id=(
            lab.id
            if resource_type == BookingResourceType.LABORATORY and lab is not None
            else None
        ),
        asset_id=(
            asset.id
            if resource_type == BookingResourceType.ASSET and asset is not None
            else None
        ),
        requested_by_membership_id=requester_id or generate_uuid7(),
        starts_at=s_dt,
        ends_at=e_dt,
        purpose="Semiconductor characterization measurement",
        status=status,
        impact_flagged=False,
    )
    bk.created_at = now
    bk.updated_at = now
    return bk


def _make_chain_qs(
    *, first_val: object = None, list_vals: list[object] | None = None
) -> MagicMock:
    qs = MagicMock()
    qs.filter.return_value = qs
    qs.exclude.return_value = qs
    qs.select_for_update.return_value = qs
    qs.only.return_value = qs
    qs.select_related.return_value = qs
    qs.order_by.return_value = qs
    qs.first.return_value = first_val
    qs.exists.return_value = bool(
        first_val is not None or (list_vals and len(list_vals) > 0)
    )
    if list_vals is not None:
        qs.__iter__.return_value = iter(list_vals)
        qs.values_list.return_value = [getattr(item, "id", item) for item in list_vals]
    else:
        qs.__iter__.return_value = iter([])
        qs.values_list.return_value = []
    return qs


def _bind_api_request(
    req: object,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    member_id: uuid.UUID,
    scope: ScopeResolver,
) -> None:
    user = SimpleNamespace(
        id=user_id,
        email="ops@labops.internal",
        is_authenticated=True,
        status=UserStatus.ACTIVE,
        is_platform_admin=False,
        mfa_enabled=False,
    )
    membership = SimpleNamespace(
        id=member_id,
        status=MembershipStatus.ACTIVE,
        scope_level=scope.scope_level,
        primary_campus_id=scope.membership.primary_campus_id,
        primary_department_id=scope.membership.primary_department_id,
        scoped_campus_ids=list(scope.membership.scoped_campus_ids),
        scoped_department_ids=list(scope.membership.scoped_department_ids),
    )
    bind_verified_request_context(
        req,  # type: ignore[arg-type]
        tenant_id=tenant_id,
        user=user,
        membership=membership,
        mfa_verified=True,
    )
    force_authenticate(req, user=user)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 1. Bookings Domain Services & GOV-009 / Self-Approval / Conflict Rules
# ---------------------------------------------------------------------------


def test_request_booking_validation_overlapping_pending_and_exclusive_independent() -> (
    None
):
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    other_did = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    lab = _make_lab(
        tid,
        cid,
        did,
        status=LaboratoryStatus.UNDER_MAINTENANCE,
        lock_contained_assets=True,
    )
    active_lab = _make_lab(tid, cid, did, code="ECE-ACTIVE")
    follow_asset = _make_asset(
        tid,
        lab,
        asset_code="EQP-FOLLOW",
        booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
    )
    exclusive_asset = _make_asset(
        tid,
        lab,
        asset_code="EQP-EXCL",
        booking_mode=AssetBookingMode.EXCLUSIVE_INDEPENDENT,
    )
    scope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did)], member_id=mid)
    other_scope = _scope(
        ScopeLevel.DEPARTMENT, dept_ids=[str(other_did)], member_id=mid
    )
    now = datetime.now(UTC)
    start_dt = now + timedelta(days=1)
    end_dt = start_dt + timedelta(hours=2)

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.bookings.transaction.atomic", _noop_tx),
    ):
        # Argument validation checks
        with pytest.raises(ValidationDomainError, match="ends_at"):
            request_booking(
                tenant_id=tid,
                resource_type=BookingResourceType.LABORATORY,
                laboratory_id=active_lab.id,
                asset_id=None,
                starts_at=end_dt,
                ends_at=start_dt,
                purpose="Invalid window",
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        with pytest.raises(ValidationDomainError, match="omit asset_id"):
            request_booking(
                tenant_id=tid,
                resource_type=BookingResourceType.LABORATORY,
                laboratory_id=active_lab.id,
                asset_id=follow_asset.id,
                starts_at=start_dt,
                ends_at=end_dt,
                purpose="Bad target",
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Cross-department scope rejection
        with patch("apps.labops.services.bookings.Laboratory.objects") as m_lab:
            m_lab.for_tenant.return_value = _make_chain_qs(first_val=active_lab)
            with pytest.raises(PermissionDeniedDomainError):
                request_booking(
                    tenant_id=tid,
                    resource_type=BookingResourceType.LABORATORY,
                    laboratory_id=active_lab.id,
                    asset_id=None,
                    starts_at=start_dt,
                    ends_at=end_dt,
                    purpose="Cross dept denied",
                    scope=other_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        # FOLLOW_LAB_LOCK asset blocked when parent lab is UNDER_MAINTENANCE
        with (
            patch("apps.labops.services.bookings.Asset.objects") as m_asset,
            patch("apps.labops.services.bookings.Laboratory.objects") as m_lab,
        ):
            m_asset.for_tenant.return_value = _make_chain_qs(first_val=follow_asset)
            m_lab.for_tenant.return_value = _make_chain_qs(first_val=lab)
            with pytest.raises(
                ValidationDomainError, match="follows parent laboratory lock"
            ):
                request_booking(
                    tenant_id=tid,
                    resource_type=BookingResourceType.ASSET,
                    laboratory_id=None,
                    asset_id=follow_asset.id,
                    starts_at=start_dt,
                    ends_at=end_dt,
                    purpose="Should fail on maintenance parent lab",
                    scope=scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        # EXCLUSIVE_INDEPENDENT asset ALLOWED when parent lab is UNDER_MAINTENANCE
        # and reports existing_conflict_count cleanly while permitting PENDING queue
        existing_conflict = _make_booking(
            tid,
            resource_type=BookingResourceType.ASSET,
            lab=lab,
            asset=exclusive_asset,
            status=BookingStatus.APPROVED,
            starts_at=start_dt,
            ends_at=end_dt,
        )
        created_pending = _make_booking(
            tid,
            resource_type=BookingResourceType.ASSET,
            lab=lab,
            asset=exclusive_asset,
            requester_id=mid,
            starts_at=start_dt,
            ends_at=end_dt,
            status=BookingStatus.PENDING,
        )
        with (
            patch("apps.labops.services.bookings.Asset.objects") as m_asset,
            patch("apps.labops.services.bookings.Laboratory.objects") as m_lab,
            patch("apps.labops.services.bookings.Booking.objects") as m_bk,
            patch(
                "apps.labops.services.bookings.resolve_scoped_lab_recipients",
                return_value=[mid],
            ),
            patch(
                "apps.labops.services.bookings.AuditService.log_tenant_event"
            ) as m_aud,
            patch("apps.labops.services.bookings.OutboxService.publish") as m_obx,
        ):
            m_asset.for_tenant.return_value = _make_chain_qs(first_val=exclusive_asset)
            m_lab.for_tenant.return_value = _make_chain_qs(first_val=lab)
            m_bk.for_tenant.return_value = _make_chain_qs(list_vals=[existing_conflict])
            m_bk.create.return_value = created_pending

            res = request_booking(
                tenant_id=tid,
                resource_type=BookingResourceType.ASSET,
                laboratory_id=None,
                asset_id=exclusive_asset.id,
                starts_at=start_dt,
                ends_at=end_dt,
                purpose="Independent bay reservation",
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert res.booking.id == created_pending.id
            assert res.existing_conflict_count == 1
            m_aud.assert_called_once()
            m_obx.assert_called_once()
            assert m_obx.call_args.kwargs["event_type"] == "labops.booking.requested"


def test_availability_check_follow_lab_lock_and_exclusive_independent() -> None:
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    lab = _make_lab(tid, cid, did, lock_contained_assets=True)
    follow_asset = _make_asset(
        tid, lab, asset_code="EQP-F", booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK
    )
    excl_asset = _make_asset(
        tid,
        lab,
        asset_code="EQP-X",
        booking_mode=AssetBookingMode.EXCLUSIVE_INDEPENDENT,
    )
    scope = _scope(ScopeLevel.TENANT)
    now = datetime.now(UTC)
    start_dt = now + timedelta(days=2)
    end_dt = start_dt + timedelta(hours=3)
    approved_lab_bk = _make_booking(
        tid,
        resource_type=BookingResourceType.LABORATORY,
        lab=lab,
        status=BookingStatus.APPROVED,
        starts_at=start_dt,
        ends_at=end_dt,
    )

    with _fake_tenant_ctx(tid):
        # FOLLOW_LAB_LOCK asset sees conflict with parent LABORATORY booking
        with (
            patch("apps.labops.services.bookings.Asset.objects") as m_asset,
            patch("apps.labops.services.bookings.Laboratory.objects") as m_lab,
            patch("apps.labops.services.bookings.Booking.objects") as m_bk,
        ):
            m_asset.for_tenant.return_value = _make_chain_qs(first_val=follow_asset)
            m_lab.for_tenant.return_value = _make_chain_qs(first_val=lab)
            q_asset = _make_chain_qs(list_vals=[])
            q_lab = _make_chain_qs(list_vals=[approved_lab_bk])
            base_qs = MagicMock()
            base_qs.filter.side_effect = [q_asset, q_lab]
            root_qs = MagicMock()
            root_qs.filter.return_value = base_qs
            m_bk.for_tenant.return_value = root_qs

            avail = check_booking_availability(
                tenant_id=tid,
                resource_type=BookingResourceType.ASSET,
                laboratory_id=None,
                asset_id=follow_asset.id,
                starts_at=start_dt,
                ends_at=end_dt,
                scope=scope,
            )
            assert not avail.available
            assert avail.follow_lab_lock_active is True
            assert len(avail.conflicts) == 1
            assert avail.conflicts[0].conflict_source == "FOLLOW_LAB_LOCK"

        # EXCLUSIVE_INDEPENDENT asset ignores parent lab booking
        with (
            patch("apps.labops.services.bookings.Asset.objects") as m_asset,
            patch("apps.labops.services.bookings.Laboratory.objects") as m_lab,
            patch("apps.labops.services.bookings.Booking.objects") as m_bk,
        ):
            m_asset.for_tenant.return_value = _make_chain_qs(first_val=excl_asset)
            m_lab.for_tenant.return_value = _make_chain_qs(first_val=lab)
            m_bk.for_tenant.return_value = _make_chain_qs(list_vals=[])

            avail_excl = check_booking_availability(
                tenant_id=tid,
                resource_type=BookingResourceType.ASSET,
                laboratory_id=None,
                asset_id=excl_asset.id,
                starts_at=start_dt,
                ends_at=end_dt,
                scope=scope,
            )
            assert avail_excl.available is True
            assert avail_excl.follow_lab_lock_active is False
            assert avail_excl.conflicts == ()


def test_approve_self_approval_conflict_and_pg_exclusion_mapping() -> None:
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    uid = generate_uuid7()
    approver_mid = generate_uuid7()
    lab = _make_lab(tid, cid, did)
    booking = _make_booking(
        tid,
        resource_type=BookingResourceType.LABORATORY,
        lab=lab,
        requester_id=approver_mid,
        status=BookingStatus.PENDING,
    )
    scope_dept = _scope(
        ScopeLevel.DEPARTMENT, dept_ids=[str(did)], member_id=approver_mid
    )
    scope_owned = _scope(ScopeLevel.OWNED_ONLY, member_id=approver_mid)

    def _lock_stub(**_kwargs: object) -> tuple[Laboratory, Asset | None, list[Asset]]:
        return lab, None, []

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.bookings.transaction.atomic", _noop_tx),
        patch(
            "apps.labops.services.bookings._lock_booking_hierarchy_for_target",
            side_effect=_lock_stub,
        ),
    ):
        # OWNED_ONLY approver blocked fail-closed
        with patch("apps.labops.services.bookings.Booking.objects") as m_bk:
            snap_qs = _make_chain_qs(first_val=booking)
            lock_qs = _make_chain_qs(first_val=booking)
            m_bk.for_tenant.side_effect = [snap_qs, lock_qs]
            with pytest.raises(PermissionDeniedDomainError):
                approve_booking(
                    tenant_id=tid,
                    booking_id=booking.id,
                    scope=scope_owned,
                    actor_user_id=uid,
                    actor_membership_id=approver_mid,
                )

        # Self-approval succeeds when user has scope and approve permission
        created_appr = BookingApproval(
            id=generate_uuid7(),
            tenant_id=tid,
            booking_id=booking.id,
            decided_by_membership_id=approver_mid,
            decision=BookingApprovalDecision.APPROVED,
            remarks="Self-approved by Lab Incharge",
        )
        booking.save = MagicMock()  # type: ignore[method-assign]
        with (
            patch("apps.labops.services.bookings.Booking.objects") as m_bk,
            patch("apps.labops.services.bookings.BookingApproval.objects") as m_appr,
            patch(
                "apps.labops.services.bookings.AuditService.log_tenant_event"
            ) as m_aud,
            patch("apps.labops.services.bookings.OutboxService.publish") as m_obx,
            patch(
                "apps.labops.services.bookings._find_overlapping_blocking_bookings",
                return_value=[],
            ),
        ):
            m_bk.for_tenant.return_value = _make_chain_qs(first_val=booking)
            m_appr.create.return_value = created_appr

            res = approve_booking(
                tenant_id=tid,
                booking_id=booking.id,
                remarks="Self-approved by Lab Incharge",
                scope=scope_dept,
                actor_user_id=uid,
                actor_membership_id=approver_mid,
            )
            assert res.booking.status == BookingStatus.APPROVED
            assert res.approval is created_appr
            assert m_aud.call_args.kwargs["changes"][
                "requested_by_membership_id"
            ] == str(approver_mid)
            assert m_aud.call_args.kwargs["changes"]["decided_by_membership_id"] == str(
                approver_mid
            )
            assert m_obx.call_args.kwargs["event_type"] == "labops.booking.approved"

        # PG 23P01 ExclusionViolation maps cleanly to 409 BookingConflictError
        class _FakePgCause(Exception):
            pgcode = "23P01"

        booking.status = BookingStatus.PENDING
        pg_err = IntegrityError(
            "conflicting key value violates exclusion constraint "
            "excl_bookings_lab_overlap"
        )
        pg_err.__cause__ = _FakePgCause("23P01")
        booking.save = MagicMock(side_effect=pg_err)  # type: ignore[method-assign]
        with (
            patch("apps.labops.services.bookings.Booking.objects") as m_bk,
            patch(
                "apps.labops.services.bookings._find_overlapping_blocking_bookings",
                return_value=[],
            ),
        ):
            m_bk.for_tenant.return_value = _make_chain_qs(first_val=booking)
            with pytest.raises(BookingConflictError) as exc_info:
                approve_booking(
                    tenant_id=tid,
                    booking_id=booking.id,
                    scope=scope_dept,
                    actor_user_id=uid,
                    actor_membership_id=approver_mid,
                )
            assert exc_info.value.status_code == 409
            assert exc_info.value.error_code == "BOOKING_CONFLICT"


def test_booking_reject_cancel_checkin_complete_and_stale_lock() -> None:
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    uid = generate_uuid7()
    req_mid = generate_uuid7()
    mgr_mid = generate_uuid7()
    stranger_mid = generate_uuid7()
    lab = _make_lab(tid, cid, did)
    scope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did)], member_id=req_mid)

    def _lock_stub(**_kwargs: object) -> tuple[Laboratory, Asset | None, list[Asset]]:
        return lab, None, []

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.bookings.transaction.atomic", _noop_tx),
        patch(
            "apps.labops.services.bookings._lock_booking_hierarchy_for_target",
            side_effect=_lock_stub,
        ),
    ):
        # Reject
        bk_rej = _make_booking(
            tid, lab=lab, requester_id=req_mid, status=BookingStatus.PENDING
        )
        bk_rej.save = MagicMock()  # type: ignore[method-assign]
        with (
            patch("apps.labops.services.bookings.Booking.objects") as m_bk,
            patch("apps.labops.services.bookings.BookingApproval.objects") as m_appr,
            patch("apps.labops.services.bookings.AuditService.log_tenant_event"),
            patch("apps.labops.services.bookings.OutboxService.publish") as m_obx,
        ):
            m_bk.for_tenant.return_value = _make_chain_qs(first_val=bk_rej)
            m_appr.create.return_value = BookingApproval(
                id=generate_uuid7(),
                tenant_id=tid,
                booking_id=bk_rej.id,
                decided_by_membership_id=mgr_mid,
                decision=BookingApprovalDecision.REJECTED,
                remarks="Maintenance conflict",
            )
            res = reject_booking(
                tenant_id=tid,
                booking_id=bk_rej.id,
                remarks="Maintenance conflict",
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mgr_mid,
            )
            assert res.booking.status == BookingStatus.REJECTED
            assert m_obx.call_args.kwargs["event_type"] == "labops.booking.rejected"

        # Requester cannot cancel another user's booking without approve permission
        bk_can = _make_booking(
            tid, lab=lab, requester_id=req_mid, status=BookingStatus.APPROVED
        )
        with patch("apps.labops.services.bookings.Booking.objects") as m_bk:
            m_bk.for_tenant.return_value = _make_chain_qs(first_val=bk_can)
            with pytest.raises(PermissionDeniedDomainError):
                cancel_booking(
                    tenant_id=tid,
                    booking_id=bk_can.id,
                    scope=scope,
                    caller_permissions=frozenset({"labops.bookings.request"}),
                    actor_user_id=uid,
                    actor_membership_id=stranger_mid,
                )

        # Check-in optimistic lock stale -> 409 ConcurrentModificationError
        with patch("apps.labops.services.bookings.Booking.objects") as m_bk:
            m_bk.for_tenant.return_value = _make_chain_qs(first_val=bk_can)
            with pytest.raises(ConcurrentModificationError):
                check_in_booking(
                    tenant_id=tid,
                    booking_id=bk_can.id,
                    expected_updated_at=bk_can.updated_at - timedelta(minutes=5),
                    scope=scope,
                    caller_permissions=frozenset({"labops.bookings.request"}),
                    actor_user_id=uid,
                    actor_membership_id=req_mid,
                )

        # Check-in -> Complete happy path
        bk_can.save = MagicMock()  # type: ignore[method-assign]
        with (
            patch("apps.labops.services.bookings.Booking.objects") as m_bk,
            patch("apps.labops.services.bookings.AuditService.log_tenant_event"),
            patch("apps.labops.services.bookings.OutboxService.publish"),
        ):
            m_bk.for_tenant.return_value = _make_chain_qs(first_val=bk_can)
            res_in = check_in_booking(
                tenant_id=tid,
                booking_id=bk_can.id,
                remarks="Key issued",
                scope=scope,
                caller_permissions=frozenset({"labops.bookings.request"}),
                actor_user_id=uid,
                actor_membership_id=req_mid,
            )
            assert res_in.booking.status == BookingStatus.CHECKED_IN
            res_done = complete_booking(
                tenant_id=tid,
                booking_id=bk_can.id,
                remarks="Bench wiped",
                scope=scope,
                caller_permissions=frozenset({"labops.bookings.request"}),
                actor_user_id=uid,
                actor_membership_id=req_mid,
            )
            assert res_done.booking.status == BookingStatus.COMPLETED


# ---------------------------------------------------------------------------
# 2. Seeded Catalog Decision, GOV-015 Toggle & Booking/Import Selectors
# ---------------------------------------------------------------------------


def test_seeded_research_coordinator_decision_and_selectors_scope() -> None:
    # Approved owner decision #2: research_coordinator unchanged
    assert "labops.bookings.request" not in _RESEARCH_COORDINATOR_PERMISSIONS
    assert any(p.code == "labops.bookings.view" for p in PROPOSED_PERMISSIONS_GOV_015)

    tid = generate_uuid7()
    mid_owner = generate_uuid7()
    mid_other = generate_uuid7()
    bk = _make_booking(tid, requester_id=mid_owner)

    owned_scope = _scope(ScopeLevel.OWNED_ONLY, member_id=mid_owner)
    other_owned = _scope(ScopeLevel.OWNED_ONLY, member_id=mid_other)
    with _fake_tenant_ctx(tid):
        assert (
            booking_allowed_in_scope(tenant_id=tid, booking=bk, scope=owned_scope)
            is True
        )
        assert (
            booking_allowed_in_scope(tenant_id=tid, booking=bk, scope=other_owned)
            is False
        )

        cid1 = generate_uuid7()
        cid2 = generate_uuid7()
        did1 = generate_uuid7()
        job = ImportJob(
            id=generate_uuid7(),
            tenant_id=tid,
            import_type="ASSETS",
            source_file_id=generate_uuid7(),
            initiated_by_membership_id=mid_owner,
            status=ImportJobStatus.PREVIEW_READY,
            error_summary={
                "scope_targets": [{"campus_id": str(cid1), "department_id": str(did1)}]
            },
        )
        assert (
            import_job_allowed_in_scope(
                tenant_id=tid,
                job=job,
                scope=_scope(
                    ScopeLevel.DEPARTMENT,
                    campus_ids=[str(cid1)],
                    dept_ids=[str(did1)],
                    member_id=mid_other,
                ),
            )
            is True
        )
        assert (
            import_job_allowed_in_scope(
                tenant_id=tid,
                job=job,
                scope=_scope(
                    ScopeLevel.CAMPUS,
                    campus_ids=[str(cid2)],
                    member_id=mid_other,
                ),
            )
            is False
        )

        with pytest.raises(ValidationDomainError):
            list_bookings(tenant_id=tid, status="BOGUS_STATUS")
        with pytest.raises(ValidationDomainError):
            list_import_jobs(tenant_id=tid, status="BOGUS_STATUS")


def test_booking_and_import_views_rbac_gov015_idempotency_and_rate_limit() -> None:
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    factory = APIRequestFactory()
    scope = _scope(ScopeLevel.TENANT, member_id=mid)

    # Custom role with ONLY proposed labops.bookings.view
    view = BookingListCreateView.as_view()
    req = factory.get("/api/v1/labops/bookings/")
    _bind_api_request(
        req,
        tenant_id=tid,
        user_id=uid,
        member_id=mid,
        scope=scope,
    )

    with (
        _fake_tenant_ctx(tid),
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch(
            "apps.permissions.org_views.resolve_subscription_state",
            return_value=SimpleNamespace(is_write_restricted=False),
        ),
        patch(
            "apps.subscriptions.guards.resolve_subscription_state",
            return_value=SimpleNamespace(is_write_restricted=False),
        ),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=EvaluatedRBAC(
                roles=(),
                permissions=frozenset({"labops.bookings.view"}),
                requires_mfa=False,
            ),
        ),
        override_settings(LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=False),
    ):
        resp_denied = view(req)
        assert resp_denied.status_code == 403

    req_ok = factory.get("/api/v1/labops/bookings/")
    _bind_api_request(
        req_ok,
        tenant_id=tid,
        user_id=uid,
        member_id=mid,
        scope=scope,
    )
    with (
        _fake_tenant_ctx(tid),
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch(
            "apps.permissions.org_views.resolve_subscription_state",
            return_value=SimpleNamespace(is_write_restricted=False),
        ),
        patch(
            "apps.subscriptions.guards.resolve_subscription_state",
            return_value=SimpleNamespace(is_write_restricted=False),
        ),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=EvaluatedRBAC(
                roles=(),
                permissions=frozenset({"labops.bookings.view"}),
                requires_mfa=False,
            ),
        ),
        override_settings(LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS=True),
        patch("apps.labops.views.list_bookings", return_value=[]),
        patch(
            "apps.labops.views.build_booking_context",
            return_value={
                "laboratories": {},
                "assets": {},
                "memberships": {},
                "approvals": {},
                "audit_events": {},
                "research_projects": {},
            },
        ),
    ):
        resp_ok = view(req_ok)
        assert resp_ok.status_code == 200

    # Rate limit enforcement (429 RATE_LIMIT_EXCEEDED) on AssetImportUploadUrlView
    upload_view = AssetImportUploadUrlView.as_view()
    req_up = factory.post(
        "/api/v1/labops/assets/imports/upload-url/",
        {
            "original_filename": "assets.csv",
            "mime_type": "text/csv",
            "size_bytes": 120,
        },
        format="json",
    )
    _bind_api_request(
        req_up,
        tenant_id=tid,
        user_id=uid,
        member_id=mid,
        scope=scope,
    )
    with (
        _fake_tenant_ctx(tid),
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch(
            "apps.permissions.org_views.resolve_subscription_state",
            return_value=SimpleNamespace(is_write_restricted=False),
        ),
        patch(
            "apps.subscriptions.guards.resolve_subscription_state",
            return_value=SimpleNamespace(is_write_restricted=False),
        ),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=EvaluatedRBAC(
                roles=(),
                permissions=frozenset({"labops.assets.import"}),
                requires_mfa=False,
            ),
        ),
        patch(
            "apps.labops.views.create_asset_import_upload_url",
            return_value=SimpleNamespace(
                file_record=SimpleNamespace(id=generate_uuid7(), s3_key="k"),
                upload_url="https://s3.local/put",
                headers={"Content-Type": "text/csv"},
                expires_in=300,
            ),
        ),
        patch("apps.accounts.rate_limit.cache") as m_cache,
    ):
        m_cache.add.return_value = False
        m_cache.incr.return_value = 21
        resp_429 = upload_view(req_up)
        assert resp_429.status_code == 429

    # Idempotency replay header check
    req_create = factory.post(
        "/api/v1/labops/assets/imports/",
        {"source_file_id": str(generate_uuid7()), "import_type": "ASSETS"},
        format="json",
        HTTP_IDEMPOTENCY_KEY="imp-key-1",
    )
    _bind_api_request(
        req_create,
        tenant_id=tid,
        user_id=uid,
        member_id=mid,
        scope=scope,
    )
    create_view = AssetImportJobListCreateView.as_view()
    with (
        _fake_tenant_ctx(tid),
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch(
            "apps.permissions.org_views.resolve_subscription_state",
            return_value=SimpleNamespace(is_write_restricted=False),
        ),
        patch(
            "apps.subscriptions.guards.resolve_subscription_state",
            return_value=SimpleNamespace(is_write_restricted=False),
        ),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=EvaluatedRBAC(
                roles=(),
                permissions=frozenset({"labops.assets.import"}),
                requires_mfa=False,
            ),
        ),
        patch("apps.labops.views.enforce_rate_limit"),
        patch(
            "apps.labops.views.execute_idempotent_operation",
            return_value=(
                201,
                {"id": str(generate_uuid7()), "status": "PREVIEW_READY"},
                True,
            ),
        ),
    ):
        resp_idem = create_view(req_create)
        assert resp_idem.status_code == 201
        assert resp_idem["X-Idempotent-Replay"] == "true"


# ---------------------------------------------------------------------------
# 3. Bulk Asset Imports: CSV/XLSX, CWE-1236, Mapping, Disambiguation, Quota & Commit
# ---------------------------------------------------------------------------


def _build_xlsx_bytes(rows: list[list[object]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_cwe1236_formula_neutralization_and_template_generation() -> None:
    for dangerous in (
        "=CMD|'/C calc'!A0",
        "+SUM(A1:A2)",
        "-10+2",
        "@SUM(1,2)",
        "\t=1+1",
        "\r+2+2",
    ):
        neutral = sanitize_csv_cell(dangerous)
        assert neutral.startswith("'")
        assert neutral[1:] == dangerous
    assert sanitize_csv_cell("EQP-2026-01") == "EQP-2026-01"

    csv_bytes, c_type, c_name = generate_asset_import_template(file_format="csv")
    assert "text/csv" in c_type and c_name.endswith(".csv")
    assert b"asset_code,name,laboratory_code,category_code" in csv_bytes

    xlsx_bytes, x_type, x_name = generate_asset_import_template(file_format="xlsx")
    assert "spreadsheetml" in x_type and x_name.endswith(".xlsx")
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), read_only=True)
    ws = wb.active
    assert ws is not None
    sheet_rows = list(ws.iter_rows(values_only=True))
    wb.close()
    assert len(sheet_rows) == 2
    assert sheet_rows[0][0] == "asset_code"


def test_xlsx_zip_bomb_and_row_limit_protections() -> None:
    tid = generate_uuid7()
    job_id = generate_uuid7()
    mid = generate_uuid7()
    spec = get_importer_spec("ASSETS")
    assert spec.import_type == "ASSETS"
    with pytest.raises(ValidationDomainError, match="Unsupported import_type"):
        get_importer_spec("CONSUMABLES")

    # Crafted archive with >100x compression ratio
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/sharedStrings.xml", "A" * 500_000)
    bomb_bytes = buf.getvalue()

    job = ImportJob(
        id=job_id,
        tenant_id=tid,
        import_type="ASSETS",
        source_file_id=generate_uuid7(),
        initiated_by_membership_id=mid,
        status=ImportJobStatus.VALIDATING,
        error_summary={},
    )
    job.save = MagicMock()  # type: ignore[method-assign]
    frec = FileRecord(
        id=job.source_file_id,
        tenant_id=tid,
        module=DocumentModule.LABOPS,
        original_filename="bomb.xlsx",
        s3_key="k",
        mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        size_bytes=len(bomb_bytes),
        sha256_checksum="0" * 64,
        upload_status=FileUploadStatus.AVAILABLE,
        scan_status=FileScanStatus.CLEAN,
    )

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.imports.transaction.atomic", _noop_tx),
        patch("apps.labops.services.imports.ImportJob.objects") as m_job,
        patch(
            "apps.labops.services.imports.read_available_file_bytes",
            return_value=(frec, bomb_bytes),
        ),
        patch("apps.labops.services.imports._persist_failed_validation"),
    ):
        m_job.for_tenant.return_value = _make_chain_qs(first_val=job)
        with pytest.raises(ValidationDomainError, match="compression safety"):
            validate_import_job(
                tenant_id=tid, job_id=job_id, scope=_scope(ScopeLevel.TENANT)
            )

    # Row limit guard (>5000)
    too_many_rows = "asset_code,name,laboratory_code,category_code\n" + "\n".join(
        f"E-{i},Asset {i},LAB1,CAT1" for i in range(MAX_IMPORT_ROWS + 1)
    )
    frec_csv = FileRecord(
        id=job.source_file_id,
        tenant_id=tid,
        module=DocumentModule.LABOPS,
        original_filename="huge.csv",
        s3_key="k",
        mime_type="text/csv",
        size_bytes=len(too_many_rows),
        sha256_checksum="0" * 64,
        upload_status=FileUploadStatus.AVAILABLE,
        scan_status=FileScanStatus.CLEAN,
    )
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.imports.transaction.atomic", _noop_tx),
        patch("apps.labops.services.imports.ImportJob.objects") as m_job,
        patch(
            "apps.labops.services.imports.read_available_file_bytes",
            return_value=(frec_csv, too_many_rows.encode("utf-8")),
        ),
        patch("apps.labops.services.imports._persist_failed_validation"),
    ):
        m_job.for_tenant.return_value = _make_chain_qs(first_val=job)
        with pytest.raises(ValidationDomainError, match="cannot exceed 5000"):
            validate_import_job(
                tenant_id=tid, job_id=job_id, scope=_scope(ScopeLevel.TENANT)
            )


def test_asset_import_xlsx_mapping_campus_disambiguation_and_errors() -> None:
    tid = generate_uuid7()
    mid = generate_uuid7()
    c1 = Campus(id=generate_uuid7(), tenant_id=tid, code="MAIN", name="Main Campus")
    c2 = Campus(id=generate_uuid7(), tenant_id=tid, code="NORTH", name="North Campus")
    did1 = generate_uuid7()
    did2 = generate_uuid7()
    lab_main = _make_lab(tid, c1.id, did1, code="SHARED-LAB")
    lab_north = _make_lab(tid, c2.id, did2, code="SHARED-LAB")
    cat = AssetCategory(
        id=generate_uuid7(),
        tenant_id=tid,
        code="ELEC",
        name="Electronics",
        is_active=True,
    )
    sup_unique = Supplier(
        id=generate_uuid7(), tenant_id=tid, name="Keysight India", is_active=True
    )
    sup_dup1 = Supplier(
        id=generate_uuid7(), tenant_id=tid, name="SameVendor", is_active=True
    )
    sup_dup2 = Supplier(
        id=generate_uuid7(), tenant_id=tid, name="SameVendor", is_active=True
    )

    # Custom column headers -> validated via explicit column_mapping
    xlsx_bytes = _build_xlsx_bytes(
        [
            [
                "CodeTag",
                "EquipmentTitle",
                "LabKey",
                "CatKey",
                "CampusKey",
                "VendorTitle",
                "PaiseValue",
                "StatusVal",
            ],
            # Row 2: Valid active row on MAIN campus
            [
                "EQP-01",
                "Scope Pro",
                "SHARED-LAB",
                "ELEC",
                "MAIN",
                "Keysight India",
                550000,
                "ACTIVE",
            ],
            # Row 3: Valid DECOMMISSIONED row (excluded from max_assets billable count!)
            [
                "EQP-02",
                "Legacy Meter",
                "SHARED-LAB",
                "ELEC",
                "NORTH",
                "",
                1000,
                "DECOMMISSIONED",
            ],
            # Row 4: Duplicate in file
            ["EQP-01", "Dup Row", "SHARED-LAB", "ELEC", "MAIN", "", 100, "ACTIVE"],
            # Row 5: Ambiguous lab without campus_code
            ["EQP-03", "Missing Campus", "SHARED-LAB", "ELEC", "", "", 100, "ACTIVE"],
            # Row 6: Ambiguous supplier name + CWE-1236 formula payload
            [
                "+CMD|calc",
                "Ambiguous Sup",
                "SHARED-LAB",
                "ELEC",
                "MAIN",
                "SameVendor",
                -5,
                "ACTIVE",
            ],
        ]
    )
    job = ImportJob(
        id=generate_uuid7(),
        tenant_id=tid,
        import_type="ASSETS",
        source_file_id=generate_uuid7(),
        initiated_by_membership_id=mid,
        status=ImportJobStatus.VALIDATING,
        error_summary={},
    )
    frec = FileRecord(
        id=job.source_file_id,
        tenant_id=tid,
        module=DocumentModule.LABOPS,
        original_filename="assets.xlsx",
        s3_key="k",
        mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        size_bytes=len(xlsx_bytes),
        sha256_checksum="0" * 64,
        upload_status=FileUploadStatus.AVAILABLE,
        scan_status=FileScanStatus.CLEAN,
    )
    stored_csv_payloads: list[bytes] = []

    def _fake_store_generated(**kwargs: object) -> FileRecord:
        stored_csv_payloads.append(kwargs["content"])  # type: ignore[arg-type]
        return FileRecord(
            id=generate_uuid7(),
            tenant_id=tid,
            module=DocumentModule.LABOPS,
            original_filename=str(kwargs["original_filename"]),
            s3_key="err-k",
            mime_type="text/csv",
            size_bytes=len(stored_csv_payloads[-1]),
            sha256_checksum="1" * 64,
            upload_status=FileUploadStatus.AVAILABLE,
            scan_status=FileScanStatus.CLEAN,
        )

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.imports.transaction.atomic", _noop_tx),
        patch("apps.labops.services.imports.ImportJob.objects") as m_job,
        patch(
            "apps.labops.services.imports.read_available_file_bytes",
            return_value=(frec, xlsx_bytes),
        ),
        patch("apps.labops.services.imports.Campus.objects") as m_camp,
        patch("apps.labops.services.imports.Laboratory.objects") as m_lab,
        patch("apps.labops.services.imports.AssetCategory.objects") as m_cat,
        patch("apps.labops.services.imports.Supplier.objects") as m_sup,
        patch("apps.labops.services.imports.Asset.objects") as m_asset,
        patch("apps.labops.services.imports.count_non_retired_assets", return_value=4),
        patch(
            "apps.labops.services.imports.get_commercial_quota_provider",
            return_value=object(),
        ),
        patch(
            "apps.labops.services.imports.assert_entitlement_quota",
            side_effect=QuotaExceededError("Over quota", details={"limit_value": 4}),
        ),
        patch(
            "apps.labops.services.imports.store_generated_file",
            side_effect=_fake_store_generated,
        ),
    ):
        lock_qs = _make_chain_qs(first_val=job)
        lock_qs.get.return_value = job
        m_job.for_tenant.return_value = lock_qs
        m_camp.for_tenant.return_value = [c1, c2]
        m_lab.for_tenant.return_value = [lab_main, lab_north]
        m_cat.for_tenant.return_value.filter.return_value = [cat]
        m_sup.for_tenant.return_value.filter.return_value = [
            sup_unique,
            sup_dup1,
            sup_dup2,
        ]
        m_asset.for_tenant.return_value = _make_chain_qs(list_vals=[])
        job.save = MagicMock()  # type: ignore[method-assign]

        updated = validate_import_job(
            tenant_id=tid,
            job_id=job.id,
            column_mapping={
                "asset_code": "CodeTag",
                "name": "EquipmentTitle",
                "laboratory_code": "LabKey",
                "category_code": "CatKey",
                "campus_code": "CampusKey",
                "supplier_name": "VendorTitle",
                "purchase_cost_paise": "PaiseValue",
                "operational_status": "StatusVal",
            },
            scope=_scope(ScopeLevel.TENANT, member_id=mid),
        )
        assert updated.status == ImportJobStatus.PREVIEW_READY
        assert updated.total_rows == 5
        assert updated.valid_rows == 2
        assert updated.failed_rows == 3
        assert updated.error_report_file_id is not None

        # Only 1 billable non-retired asset out of 2 valid rows
        qp = updated.error_summary["quota_preview"]
        assert qp["incoming_billable_count"] == 1
        assert qp["would_exceed"] is True
        assert qp["limit_value"] == 4

        err_codes = {e["error_code"] for e in updated.error_summary["errors"]}
        assert err_codes == {
            "DUPLICATE_IN_FILE",
            "AMBIGUOUS_LABORATORY",
            "AMBIGUOUS_SUPPLIER",
        }

        # Stored CSV error report neutralized CWE-1236 formula starting with '+'
        csv_text = stored_csv_payloads[0].decode("utf-8")
        assert "'+CMD|CALC" in csv_text


def test_confirm_atomic_rollback_on_race_conflict_or_quota_and_document_idor() -> None:
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    c1 = Campus(id=generate_uuid7(), tenant_id=tid, code="MAIN", name="Main")
    did1 = generate_uuid7()
    lab = _make_lab(tid, c1.id, did1, code="LAB1")
    cat = AssetCategory(
        id=generate_uuid7(), tenant_id=tid, code="CAT1", name="Cat", is_active=True
    )

    csv_payload = (
        b"asset_code,name,laboratory_code,category_code\n"
        b"EQP-A,Oscilloscope,LAB1,CAT1\n"
        b"EQP-B,Power Supply,LAB1,CAT1\n"
    )
    job = ImportJob(
        id=generate_uuid7(),
        tenant_id=tid,
        import_type="ASSETS",
        source_file_id=generate_uuid7(),
        initiated_by_membership_id=mid,
        status=ImportJobStatus.PREVIEW_READY,
        total_rows=2,
        valid_rows=2,
        failed_rows=0,
        error_summary={},
    )
    frec = FileRecord(
        id=job.source_file_id,
        tenant_id=tid,
        module=DocumentModule.LABOPS,
        original_filename="ok.csv",
        s3_key="k",
        mime_type="text/csv",
        size_bytes=len(csv_payload),
        sha256_checksum="0" * 64,
        upload_status=FileUploadStatus.AVAILABLE,
        scan_status=FileScanStatus.CLEAN,
    )

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.imports.transaction.atomic", _noop_tx),
        patch("apps.labops.services.imports.ImportJob.objects") as m_job,
        patch(
            "apps.labops.services.imports.read_available_file_bytes",
            return_value=(frec, csv_payload),
        ),
        patch("apps.labops.services.imports.Campus.objects") as m_camp,
        patch("apps.labops.services.imports.Laboratory.objects") as m_lab,
        patch("apps.labops.services.imports.AssetCategory.objects") as m_cat,
        patch("apps.labops.services.imports.Supplier.objects") as m_sup,
        patch("apps.labops.services.imports.Asset.objects") as m_asset,
        patch("apps.labops.services.imports.AssetStatusHistory.objects") as m_hist,
    ):
        m_job.for_tenant.return_value = _make_chain_qs(first_val=job)
        m_camp.for_tenant.return_value = [c1]
        m_lab.for_tenant.return_value = [lab]
        m_cat.for_tenant.return_value.filter.return_value = [cat]
        m_sup.for_tenant.return_value.filter.return_value = []
        m_asset.for_tenant.return_value = _make_chain_qs(list_vals=[])

        # QuotaExceededError aborts before any bulk_create
        with patch(
            "apps.labops.services.imports.assert_labops_quota",
            side_effect=QuotaExceededError("Max assets reached"),
        ):
            with pytest.raises(QuotaExceededError):
                execute_import_job(
                    tenant_id=tid,
                    job_id=job.id,
                    scope=_scope(ScopeLevel.TENANT),
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            m_asset.bulk_create.assert_not_called()
            m_hist.bulk_create.assert_not_called()

        # Race-time IntegrityError during bulk_create triggers atomic rollback
        m_asset.bulk_create.side_effect = IntegrityError("uq_assets_tenant_code")
        with (
            patch("apps.labops.services.imports.assert_labops_quota"),
            pytest.raises(DuplicateResourceError, match="rolled back"),
        ):
            execute_import_job(
                tenant_id=tid,
                job_id=job.id,
                scope=_scope(ScopeLevel.TENANT),
                actor_user_id=uid,
                actor_membership_id=mid,
            )

    # Document IDOR guard + extension rejection
    with _fake_tenant_ctx(tid), pytest.raises(UnsupportedFileTypeError):
        create_asset_import_upload_url(
            tenant_id=tid,
            original_filename="payload.exe",
            mime_type="application/octet-stream",
            size_bytes=100,
            uploaded_by_membership_id=mid,
            scope=_scope(ScopeLevel.TENANT),
        )

        stranger_scope = _scope(
            ScopeLevel.CAMPUS,
            campus_ids=[str(generate_uuid7())],
            member_id=generate_uuid7(),
        )
        auth_ctx = DocumentAuthorizationContext(
            tenant_id=tid,
            module=DocumentModule.LABOPS,
            caller_membership_id=stranger_scope.membership.id,
            caller_scope=stranger_scope,
            write=False,
            file_record=frec,
        )
        linked_job = ImportJob(
            id=generate_uuid7(),
            tenant_id=tid,
            import_type="ASSETS",
            source_file_id=frec.id,
            initiated_by_membership_id=mid,
            status=ImportJobStatus.PREVIEW_READY,
            error_summary={
                "scope_targets": [{"campus_id": str(c1.id), "department_id": str(did1)}]
            },
        )
        with (
            patch("apps.labops.services.documents.AssetDocument.objects") as m_ad,
            patch(
                "apps.labops.services.documents.MaintenanceAttachment.objects"
            ) as m_ma,
            patch("apps.labops.services.documents.CalibrationRecord.objects") as m_cr,
            patch("apps.labops.services.documents.PurchaseRecord.objects") as m_pr,
            patch("apps.labops.services.documents.ImportJob.objects") as m_ij,
        ):
            m_ad.for_tenant.return_value = _make_chain_qs(list_vals=[])
            m_ma.for_tenant.return_value = _make_chain_qs(list_vals=[])
            m_cr.for_tenant.return_value = _make_chain_qs(list_vals=[])
            m_pr.for_tenant.return_value = _make_chain_qs(list_vals=[])
            m_ij.for_tenant.return_value = _make_chain_qs(list_vals=[linked_job])
            with pytest.raises(PermissionDeniedDomainError, match="bulk import file"):
                authorize_labops_document_access(auth_ctx=auth_ctx)


def test_read_available_file_bytes_bounds_and_notifications_formatting() -> None:
    tid = generate_uuid7()
    f_id = generate_uuid7()
    rec = FileRecord(
        id=f_id,
        tenant_id=tid,
        module=DocumentModule.LABOPS,
        original_filename="batch.csv",
        s3_key="tenants/t/batch.csv",
        mime_type="text/csv",
        size_bytes=200,
        sha256_checksum="a" * 64,
        upload_status=FileUploadStatus.AVAILABLE,
        scan_status=FileScanStatus.CLEAN,
    )
    fake_body = MagicMock()
    fake_body.read.side_effect = [b"x" * 150, b""]
    fake_client = MagicMock()
    fake_client.get_object.return_value = {"Body": fake_body}

    with (
        _fake_tenant_ctx(tid),
        patch("apps.documents.services.FileRecord.objects") as m_fr,
        patch(
            "apps.documents.services.get_object_storage_config",
            return_value=ObjectStorageConfig(
                bucket_name="b",
                region="us-east-1",
                endpoint_url="http://localhost:9000",
                access_key_id="k",
                secret_access_key="s",
            ),
        ),
        patch("apps.documents.services.create_s3_client", return_value=fake_client),
    ):
        m_fr.for_tenant.return_value = _make_chain_qs(first_val=rec)
        with pytest.raises(FileTooLargeError):
            read_available_file_bytes(
                tenant_id=tid,
                file_record_id=f_id,
                required_module=DocumentModule.LABOPS,
                max_bytes=100,
            )

    # Notification categories & copy formatting
    assert (
        categorize_event_type("labops.booking.requested")
        == NotificationCategory.BOOKINGS
    )
    assert (
        categorize_event_type("labops.import.completed")
        == NotificationCategory.ORGANIZATION
    )

    for ev_type, data in (
        (
            "labops.booking.requested",
            {
                "resource_name": "VLSI Lab",
                "starts_at": "2026-12-06T09:00",
                "ends_at": "11:00",
                "action_url": "/labops/bookings/1",
            },
        ),
        (
            "labops.booking.approved",
            {
                "resource_name": "VLSI Lab",
                "starts_at": "2026-12-06T09:00",
                "ends_at": "11:00",
                "action_url": "/labops/bookings/1",
            },
        ),
        (
            "labops.booking.rejected",
            {
                "resource_name": "VLSI Lab",
                "remarks": "Conflict",
                "action_url": "/labops/bookings/1",
            },
        ),
        (
            "labops.booking.cancelled",
            {
                "resource_name": "VLSI Lab",
                "remarks": "Rescheduled",
                "action_url": "/labops/bookings/1",
            },
        ),
        (
            "labops.import.completed",
            {
                "import_type": "ASSETS",
                "imported_rows": 25,
                "failed_rows": 2,
                "action_url": "/labops/assets/import",
            },
        ),
    ):
        title, body, url, _ = _format_event_copy(
            OutboxEvent(
                event_type=ev_type,
                aggregate_type="booking",
                aggregate_id=generate_uuid7(),
                tenant_id=tid,
                payload=data,
                idempotency_key="k",
            )
        )
        assert title and body and url.startswith("/labops/")


def test_serializers_celery_tasks_and_workflow_action_views() -> None:
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    lab = _make_lab(tid, cid, did)
    asset = _make_asset(tid, lab)
    bk = _make_booking(
        tid,
        resource_type=BookingResourceType.ASSET,
        lab=lab,
        asset=asset,
        requester_id=mid,
        status=BookingStatus.COMPLETED,
    )
    now = bk.created_at
    appr = BookingApproval(
        id=generate_uuid7(),
        tenant_id=tid,
        booking_id=bk.id,
        decided_by_membership_id=mid,
        decision=BookingApprovalDecision.APPROVED,
        remarks="Approved",
        decided_at=now + timedelta(minutes=2),
    )
    member_obj = SimpleNamespace(
        id=mid,
        user=SimpleNamespace(email="incharge@labops.internal", full_name="Dr. Rao"),
    )
    evt = SimpleNamespace(
        action="labops.booking.completed",
        created_at=now + timedelta(hours=3),
        actor_membership_id=mid,
        changes={"remarks": "Calibrated & bench cleared"},
    )
    b_data = BookingSerializer(
        bk,
        context={
            "laboratories": {lab.id: lab},
            "assets": {asset.id: asset},
            "memberships": {mid: member_obj},
            "approvals": {bk.id: [appr]},
            "audit_events": {bk.id: [evt]},
            "research_projects": {},
            "existing_conflict_counts": {bk.id: 2},
        },
    ).data
    assert [e["event_type"] for e in b_data["timeline"]] == [
        "REQUESTED",
        "APPROVED",
        "COMPLETED",
    ]
    assert b_data["existing_conflict_count"] == 2
    assert b_data["requested_by_name"] == "Dr. Rao"

    job = ImportJob(
        id=generate_uuid7(),
        tenant_id=tid,
        import_type="ASSETS",
        source_file_id=generate_uuid7(),
        initiated_by_membership_id=mid,
        status=ImportJobStatus.PREVIEW_READY,
        total_rows=1,
        valid_rows=0,
        imported_rows=0,
        failed_rows=1,
        error_summary={
            "file_format": "CSV",
            "detected_headers": ["asset_code"],
            "column_mapping": {"asset_code": "asset_code"},
            "errors": [
                {
                    "row_number": 2,
                    "asset_code": "BAD",
                    "field": "laboratory_code",
                    "error_code": "UNKNOWN_LABORATORY",
                    "message": "Unknown lab",
                }
            ],
        },
    )
    job_data = ImportJobSerializer(
        job,
        context={
            "files": {
                job.source_file_id: SimpleNamespace(
                    original_filename="test.csv", size_bytes=64
                )
            },
            "memberships": {mid: member_obj},
        },
    ).data
    assert job_data["source_filename"] == "test.csv"
    assert job_data["row_errors"][0]["error_code"] == "UNKNOWN_LABORATORY"

    # Celery tasks resolve active initiator membership scope inside tenant_context
    active_member = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        user_id=uid,
        user=SimpleNamespace(id=uid, status=UserStatus.ACTIVE),
        status=MembershipStatus.ACTIVE,
        scope_level=ScopeLevel.DEPARTMENT,
        primary_campus_id=cid,
        primary_department_id=did,
        scoped_campus_ids=[],
        scoped_department_ids=[str(did)],
    )
    active_rbac = EvaluatedRBAC(
        roles=("lab_manager",),
        permissions=frozenset({"labops.assets.import"}),
        requires_mfa=True,
    )
    with (
        patch("apps.labops.tasks.tenant_context", _fake_tenant_ctx),
        patch("apps.labops.tasks.ImportJob.objects") as m_job,
        patch("apps.labops.tasks.Membership.objects") as m_mem,
        patch(
            "apps.labops.tasks.evaluate_membership_rbac",
            return_value=active_rbac,
        ),
        patch(
            "apps.labops.tasks.import_job_allowed_in_scope",
            return_value=True,
        ),
        patch("apps.labops.tasks.validate_import_job", return_value=job) as m_val,
    ):
        m_job.for_tenant.return_value = _make_chain_qs(first_val=job)
        m_mem.for_tenant.return_value = _make_chain_qs(first_val=active_member)
        out = validate_import_job_task(str(tid), str(job.id))
        assert out["status"] == ImportJobStatus.PREVIEW_READY
        assert m_val.call_args.kwargs["scope"] is not None

    job.save = MagicMock()  # type: ignore[method-assign]
    with (
        patch("apps.labops.tasks.tenant_context", _fake_tenant_ctx),
        patch("apps.labops.services.imports.transaction.atomic", _noop_tx),
        patch("apps.labops.tasks.ImportJob.objects") as m_job,
        patch("apps.labops.services.imports.ImportJob.objects") as m_imp_job,
        patch("apps.labops.tasks.Membership.objects") as m_mem,
        patch(
            "apps.labops.tasks.evaluate_membership_rbac",
            return_value=active_rbac,
        ),
        patch(
            "apps.labops.tasks.import_job_allowed_in_scope",
            return_value=True,
        ),
        patch(
            "apps.labops.tasks.execute_import_job",
            side_effect=QuotaExceededError("Over quota"),
        ),
    ):
        m_job.for_tenant.return_value = _make_chain_qs(first_val=job)
        m_imp_job.for_tenant.return_value = _make_chain_qs(first_val=job)
        m_mem.for_tenant.return_value = _make_chain_qs(first_val=active_member)
        fail_out = execute_import_job_task(str(tid), str(job.id))
        assert fail_out["status"] == ImportJobStatus.FAILED
        assert "Over quota" in job.error_summary["fatal_error"]

    # Remaining M4.6 API views cleanly wire services & permissions
    factory = APIRequestFactory()
    scope = _scope(ScopeLevel.TENANT, member_id=mid)
    all_perms = frozenset(
        {
            "labops.bookings.request",
            "labops.bookings.approve",
            "labops.assets.import",
        }
    )

    def _run_view(view_cls: Any, req: object, **kwargs: object) -> Any:
        _bind_api_request(req, tenant_id=tid, user_id=uid, member_id=mid, scope=scope)
        with (
            _fake_tenant_ctx(tid),
            patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
            patch(
                "apps.permissions.org_views.resolve_subscription_state",
                return_value=SimpleNamespace(is_write_restricted=False),
            ),
            patch(
                "apps.subscriptions.guards.resolve_subscription_state",
                return_value=SimpleNamespace(is_write_restricted=False),
            ),
            patch(
                "apps.permissions.evaluator.evaluate_membership_rbac",
                return_value=EvaluatedRBAC(
                    roles=(), permissions=all_perms, requires_mfa=False
                ),
            ),
        ):
            return view_cls.as_view()(req, **kwargs)

    with (
        patch(
            "apps.labops.views.check_booking_availability",
            return_value=SimpleNamespace(
                available=True,
                resource_bookable=True,
                follow_lab_lock_active=False,
                resource_type=BookingResourceType.LABORATORY,
                laboratory_id=lab.id,
                asset_id=None,
                reason="",
                conflicts=(),
            ),
        ),
    ):
        r_avail = _run_view(
            BookingAvailabilityView,
            factory.get(
                "/api/v1/labops/bookings/availability/",
                {
                    "resource_type": "LABORATORY",
                    "laboratory_id": str(lab.id),
                    "starts_at": now.isoformat(),
                    "ends_at": (now + timedelta(hours=2)).isoformat(),
                },
            ),
        )
        assert r_avail.status_code == 200

    empty_b_ctx = {
        "laboratories": {lab.id: lab},
        "assets": {asset.id: asset},
        "memberships": {mid: member_obj},
        "approvals": {},
        "audit_events": {},
        "research_projects": {},
    }
    mut_res = BookingMutationResult(booking=bk, approval=appr)
    with (
        patch("apps.labops.views.get_booking_for_scope", return_value=bk),
        patch("apps.labops.views.approve_booking", return_value=mut_res),
        patch("apps.labops.views.reject_booking", return_value=mut_res),
        patch("apps.labops.views.cancel_booking", return_value=mut_res),
        patch("apps.labops.views.check_in_booking", return_value=mut_res),
        patch("apps.labops.views.complete_booking", return_value=mut_res),
        patch("apps.labops.views.build_booking_context", return_value=empty_b_ctx),
    ):
        assert (
            _run_view(BookingDetailView, factory.get("/"), booking_id=bk.id).status_code
            == 200
        )
        assert (
            _run_view(
                BookingApproveView,
                factory.post("/", {}, format="json"),
                booking_id=bk.id,
            ).status_code
            == 200
        )
        assert (
            _run_view(
                BookingRejectView,
                factory.post("/", {"remarks": "No"}, format="json"),
                booking_id=bk.id,
            ).status_code
            == 200
        )
        assert (
            _run_view(
                BookingCancelView,
                factory.post("/", {"reason": "Done"}, format="json"),
                booking_id=bk.id,
            ).status_code
            == 200
        )
        assert (
            _run_view(
                BookingCheckInView,
                factory.post("/", {}, format="json"),
                booking_id=bk.id,
            ).status_code
            == 200
        )
        assert (
            _run_view(
                BookingCompleteView,
                factory.post("/", {}, format="json"),
                booking_id=bk.id,
            ).status_code
            == 200
        )

    r_tpl = _run_view(
        AssetImportTemplateDownloadView,
        factory.get("/api/v1/labops/assets/imports/template/?file_format=csv"),
    )
    assert r_tpl.status_code == 200

    empty_i_ctx: dict[str, Any] = {"files": {}, "memberships": {}}
    with (
        patch("apps.labops.views.get_import_job_for_scope", return_value=job),
        patch("apps.labops.views.validate_import_job", return_value=job),
        patch("apps.labops.views.confirm_import_job", return_value=job),
        patch("apps.labops.views.retry_import_job", return_value=job),
        patch("apps.labops.views.build_import_job_context", return_value=empty_i_ctx),
        patch(
            "apps.labops.views.create_asset_import_error_download_url",
            return_value=SimpleNamespace(
                job=job,
                download=SimpleNamespace(
                    file_record=SimpleNamespace(
                        id=generate_uuid7(),
                        original_filename="err.csv",
                        mime_type="text/csv",
                        size_bytes=20,
                    ),
                    download_url="https://s3.local/err",
                    expires_in=300,
                ),
            ),
        ),
    ):
        assert (
            _run_view(
                AssetImportJobDetailView, factory.get("/"), job_id=job.id
            ).status_code
            == 200
        )
        assert (
            _run_view(
                AssetImportJobValidateView,
                factory.post("/", {}, format="json"),
                job_id=job.id,
            ).status_code
            == 200
        )
        assert (
            _run_view(
                AssetImportJobConfirmView,
                factory.post("/", {}, format="json"),
                job_id=job.id,
            ).status_code
            == 200
        )
        assert (
            _run_view(
                AssetImportJobRetryView,
                factory.post("/", {}, format="json"),
                job_id=job.id,
            ).status_code
            == 200
        )
        assert (
            _run_view(
                AssetImportErrorDownloadUrlView, factory.get("/"), job_id=job.id
            ).status_code
            == 200
        )


def test_m46_audit_remediation_async_failures_security_guards_and_filters() -> None:
    from apps.labops.services.imports import (
        _inspect_xlsx_zip_safety,
        _parse_csv_bytes,
        confirm_import_job,
        create_import_job,
        retry_import_job,
    )

    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    now = datetime.now(UTC)

    # 1. CSV NUL-byte rejection & streaming row-limit protection (>5000 rows)
    with pytest.raises(ValidationDomainError, match="NUL bytes"):
        _parse_csv_bytes(
            b"asset_code,name,laboratory_code,category_code\nA\x001,N,L,C\n"
        )

    header_line = b"asset_code,name,laboratory_code,category_code\n"
    oversized_csv = header_line + (b"EQP-1,Scope,LAB1,CAT1\n" * (MAX_IMPORT_ROWS + 2))
    with pytest.raises(ValidationDomainError, match=f"exceed {MAX_IMPORT_ROWS}"):
        _parse_csv_bytes(oversized_csv)

    # 2. XLSX traversal & zero-compress-size zip-bomb rejection
    trav_buf = io.BytesIO()
    with zipfile.ZipFile(trav_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("../../evil.xml", b"x")
    with pytest.raises(ValidationDomainError, match="unsafe entry paths"):
        _inspect_xlsx_zip_safety(trav_buf.getvalue())

    with patch("apps.labops.services.imports.zipfile.ZipFile") as m_zf:
        m_ctx = MagicMock()
        m_ctx.infolist.return_value = [
            SimpleNamespace(filename="xl/sheet1.xml", compress_size=0, file_size=2048)
        ]
        m_zf.return_value.__enter__.return_value = m_ctx
        with pytest.raises(ValidationDomainError, match="compression safety"):
            _inspect_xlsx_zip_safety(b"PK\x03\x04fake")

    # 3. OWNED_ONLY blocked upfront across import services & document write auth
    owned_scope = _scope(ScopeLevel.OWNED_ONLY, member_id=mid)
    with _fake_tenant_ctx(tid):
        with pytest.raises(PermissionDeniedDomainError):
            create_import_job(
                tenant_id=tid,
                source_file_id=generate_uuid7(),
                scope=owned_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(PermissionDeniedDomainError):
            confirm_import_job(
                tenant_id=tid,
                job_id=generate_uuid7(),
                scope=owned_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(PermissionDeniedDomainError):
            retry_import_job(
                tenant_id=tid,
                job_id=generate_uuid7(),
                scope=owned_scope,
            )
        with pytest.raises(PermissionDeniedDomainError):
            authorize_labops_document_access(
                auth_ctx=DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.LABOPS,
                    caller_membership_id=mid,
                    caller_scope=owned_scope,
                    write=True,
                    resource_type="import_job",
                    resource_id=generate_uuid7(),
                    caller_permissions=frozenset({"labops.assets.import"}),
                )
            )

    # 4. Async Celery enqueue failure transitions VALIDATING/IMPORTING job to FAILED
    frec = FileRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        module=DocumentModule.LABOPS,
        original_filename="batch.csv",
        s3_key="k",
        mime_type="text/csv",
        size_bytes=64,
        sha256_checksum="0" * 64,
        upload_status=FileUploadStatus.AVAILABLE,
        scan_status=FileScanStatus.CLEAN,
    )
    job = ImportJob(
        id=generate_uuid7(),
        tenant_id=tid,
        import_type="ASSETS",
        source_file_id=frec.id,
        initiated_by_membership_id=mid,
        status=ImportJobStatus.PREVIEW_READY,
        total_rows=5,
        valid_rows=5,
        imported_rows=0,
        failed_rows=0,
        error_report_file_id=generate_uuid7(),
        error_summary={"column_mapping": {"asset_code": "asset_code"}},
    )
    job.save = MagicMock()  # type: ignore[method-assign]

    def _run_on_commit(cb: Any) -> None:
        cb()

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.imports.transaction.atomic", _noop_tx),
        patch(
            "apps.labops.services.imports.transaction.on_commit",
            side_effect=_run_on_commit,
        ),
        patch(
            "apps.labops.services.imports.validate_labops_file_for_linking",
            return_value=frec,
        ),
        patch("apps.labops.services.imports.AuditService.log_tenant_event"),
        patch(
            "apps.labops.services.imports.celery_app.send_task",
            side_effect=RuntimeError("Redis broker offline"),
        ),
        patch("apps.labops.services.imports.ImportJob.objects") as m_job,
    ):
        created_job = ImportJob(
            id=generate_uuid7(),
            tenant_id=tid,
            import_type="ASSETS",
            source_file_id=frec.id,
            initiated_by_membership_id=mid,
            status=ImportJobStatus.VALIDATING,
            error_summary={},
        )
        created_job.save = MagicMock()  # type: ignore[method-assign]
        m_job.create.return_value = created_job
        m_job.for_tenant.return_value = _make_chain_qs(first_val=created_job)

        res_async = create_import_job(
            tenant_id=tid,
            source_file_id=frec.id,
            scope=_scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did)], member_id=mid),
            actor_user_id=uid,
            actor_membership_id=mid,
            run_async=True,
        )
        assert res_async.status == ImportJobStatus.FAILED
        assert "worker queue is unavailable" in res_async.error_summary["fatal_error"]

        # confirm_import_job(run_async=True) broker failure also marks FAILED cleanly
        job.status = ImportJobStatus.PREVIEW_READY
        m_job.for_tenant.return_value = _make_chain_qs(first_val=job)
        res_conf = confirm_import_job(
            tenant_id=tid,
            job_id=job.id,
            scope=_scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did)], member_id=mid),
            actor_user_id=uid,
            actor_membership_id=mid,
            run_async=True,
        )
        assert res_conf.status == ImportJobStatus.FAILED

    # 5. validate_import_job_task catches PermissionError & clears stale preview counts
    stale_job = ImportJob(
        id=generate_uuid7(),
        tenant_id=tid,
        import_type="ASSETS",
        source_file_id=frec.id,
        initiated_by_membership_id=mid,
        status=ImportJobStatus.VALIDATING,
        total_rows=10,
        valid_rows=8,
        failed_rows=2,
        error_report_file_id=generate_uuid7(),
        error_summary={},
    )
    stale_job.save = MagicMock()  # type: ignore[method-assign]
    with (
        patch("apps.labops.tasks.tenant_context", _fake_tenant_ctx),
        patch("apps.labops.services.imports.transaction.atomic", _noop_tx),
        patch(
            "apps.labops.tasks._resolve_active_job_scope",
            side_effect=PermissionError("Initiator suspended"),
        ),
        patch("apps.labops.services.imports.ImportJob.objects") as m_job,
        patch("apps.labops.services.imports.AuditService.log_tenant_event") as m_audit,
    ):
        m_job.for_tenant.return_value = _make_chain_qs(first_val=stale_job)
        out_val = validate_import_job_task(str(tid), str(stale_job.id))
        assert out_val["status"] == ImportJobStatus.FAILED
        assert stale_job.status == ImportJobStatus.FAILED
        assert stale_job.valid_rows == 0
        assert stale_job.error_report_file_id is None
        assert "Initiator suspended" in stale_job.error_summary["fatal_error"]
        m_audit.assert_called_once()
        assert (
            m_audit.call_args.kwargs["action"] == "labops.import.authorization_denied"
        )

    # 6. Check-In & Complete views include remarks in idempotency digest
    factory = APIRequestFactory()
    scope_ten = _scope(ScopeLevel.TENANT, member_id=mid)
    lab = _make_lab(tid, cid, did)
    bk = _make_booking(tid, lab=lab, requester_id=mid, status=BookingStatus.APPROVED)
    captured_payloads: list[dict[str, Any]] = []

    def _capture_idem(**kwargs: Any) -> tuple[int, dict[str, Any], bool]:
        captured_payloads.append(kwargs["request_payload"])
        return 200, {"id": str(bk.id)}, False

    for view_cls in (BookingCheckInView, BookingCompleteView):
        req = factory.post(
            "/",
            {"remarks": "Gate key verified"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="idem-remark-check-1",
        )
        _bind_api_request(
            req, tenant_id=tid, user_id=uid, member_id=mid, scope=scope_ten
        )
        with (
            _fake_tenant_ctx(tid),
            patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
            patch(
                "apps.permissions.org_views.resolve_subscription_state",
                return_value=SimpleNamespace(is_write_restricted=False),
            ),
            patch(
                "apps.subscriptions.guards.resolve_subscription_state",
                return_value=SimpleNamespace(is_write_restricted=False),
            ),
            patch(
                "apps.permissions.evaluator.evaluate_membership_rbac",
                return_value=EvaluatedRBAC(
                    roles=(),
                    permissions=frozenset({"labops.bookings.approve"}),
                    requires_mfa=False,
                ),
            ),
            patch(
                "apps.labops.views.execute_idempotent_operation",
                side_effect=_capture_idem,
            ),
        ):
            resp = view_cls.as_view()(req, booking_id=bk.id)
            assert resp.status_code == 200
    assert all(p.get("remarks") == "Gate key verified" for p in captured_payloads)

    # 7. Selector filters validation (bookings & import jobs)
    with _fake_tenant_ctx(tid):
        with (
            patch("apps.labops.selectors.Booking.objects") as m_bk,
            patch("apps.labops.selectors.Asset.objects") as m_ast,
            patch("apps.labops.selectors.Laboratory.objects") as m_lb,
        ):
            m_bk.for_tenant.return_value = _make_chain_qs(list_vals=[])
            m_ast.for_tenant.return_value = _make_chain_qs(list_vals=[])
            m_lb.for_tenant.return_value = _make_chain_qs(list_vals=[])
            list_bookings(
                tenant_id=tid,
                scope=scope_ten,
                resource_type="ASSET",
                status="PENDING",
                laboratory_id=lab.id,
                asset_id=generate_uuid7(),
                research_project_id=generate_uuid7(),
                requested_by_membership_id=mid,
                starts_after=now,
                ends_before=now + timedelta(days=1),
                impact_flagged=True,
                search="VLSI",
            )
            with pytest.raises(ValidationDomainError):
                list_bookings(tenant_id=tid, resource_type="INVALID")
            with pytest.raises(ValidationDomainError):
                list_bookings(tenant_id=tid, status="BOGUS")

        with patch("apps.labops.selectors.ImportJob.objects") as m_ij:
            m_ij.for_tenant.return_value = _make_chain_qs(list_vals=[])
            assert (
                list_import_jobs(
                    tenant_id=tid,
                    scope=scope_ten,
                    import_type="ASSETS",
                    status=ImportJobStatus.PREVIEW_READY,
                )
                == []
            )
            with pytest.raises(ValidationDomainError):
                list_import_jobs(tenant_id=tid, status="NOT_REAL")


def _build_spoofed_zip_with_valid_crc(
    *, filename: str, payload: bytes, spoofed_file_size: int
) -> bytes:
    """Create ZIP with forged header uncompressed size while keeping CRC valid."""
    buf = io.BytesIO()
    with zipfile.ZipFile(
        buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9
    ) as zf:
        zf.writestr(filename, payload)
    raw = bytearray(buf.getvalue())
    actual_size = len(payload)
    assert actual_size != spoofed_file_size

    # Local File Header: PK\x03\x04 -> uncompressed size at offset +22..+26
    lfh_idx = raw.find(b"PK\x03\x04")
    assert lfh_idx != -1
    assert struct.unpack_from("<I", raw, lfh_idx + 22)[0] == actual_size
    struct.pack_into("<I", raw, lfh_idx + 22, spoofed_file_size)

    # Central Directory Header: PK\x01\x02 -> uncompressed size at offset +24..+28
    cdh_idx = raw.find(b"PK\x01\x02")
    assert cdh_idx != -1
    assert struct.unpack_from("<I", raw, cdh_idx + 24)[0] == actual_size
    struct.pack_into("<I", raw, cdh_idx + 24, spoofed_file_size)
    return bytes(raw)


def test_m46_rev03_xlsx_streaming_zip_bomb_and_metadata_spoof_rejection() -> None:
    # 1. Valid minimal XLSX via openpyxl passes streaming safety & parses rows cleanly
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(["asset_code", "name", "laboratory_code", "category_code"])
    ws.append(["EQP-V1", "Oscilloscope", "ECE-101", "INST"])
    valid_buf = io.BytesIO()
    wb.save(valid_buf)
    _inspect_xlsx_zip_safety(valid_buf.getvalue())
    parsed = _parse_xlsx_bytes(valid_buf.getvalue())
    assert parsed.file_format == "XLSX"
    assert len(parsed.rows) == 1

    # 2. Oversized uncompressed content (> 50 MiB total) rejected
    oversized_payload = b"A" * (MAX_XLSX_UNCOMPRESSED_BYTES + 4096)
    oversized_zip_buf = io.BytesIO()
    with zipfile.ZipFile(
        oversized_zip_buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1
    ) as zf:
        zf.writestr("xl/worksheets/sheet1.xml", oversized_payload)
    with pytest.raises(ValidationDomainError, match="uncompressed size"):
        _inspect_xlsx_zip_safety(oversized_zip_buf.getvalue())

    # 3. Spoofed ZIP metadata with forged file_size / compress_size -> rejected
    mixed_payload = b"".join(
        bytes((i ^ (j % 251)) & 0xFF for j in range(1024)) for i in range(64)
    )
    spoofed_bytes = _build_spoofed_zip_with_valid_crc(
        filename="xl/worksheets/sheet1.xml",
        payload=mixed_payload,
        spoofed_file_size=128,
    )
    with pytest.raises(ValidationDomainError):
        _inspect_xlsx_zip_safety(spoofed_bytes)

    # Streaming inflation aborts early when stream exceeds header or 50MB cap
    fake_stream = MagicMock()
    chunks_remaining = [900]

    def _bomb_read(size: int = 65536) -> bytes:
        if chunks_remaining[0] <= 0:
            return b""
        chunks_remaining[0] -= 1
        return b"A" * size

    fake_stream.read.side_effect = _bomb_read
    with patch("apps.labops.services.imports.zipfile.ZipFile") as m_zf_stream:
        m_ctx = MagicMock()
        m_ctx.infolist.return_value = [
            SimpleNamespace(
                filename="xl/worksheets/sheet1.xml",
                compress_size=2000,
                file_size=128,
            )
        ]
        m_ctx.open.return_value.__enter__.return_value = fake_stream
        m_zf_stream.return_value.__enter__.return_value = m_ctx
        with pytest.raises(
            ValidationDomainError, match="(compression safety|uncompressed size)"
        ):
            _inspect_xlsx_zip_safety(b"PK\x03\x04" + b"\x00" * 4096)
        assert chunks_remaining[0] > 800

    # Also test > 50 MiB spoofed compress_size exceeding raw archive length
    with patch("apps.labops.services.imports.zipfile.ZipFile") as m_zf_comp:
        m_ctx_c = MagicMock()
        m_ctx_c.infolist.return_value = [
            SimpleNamespace(
                filename="xl/worksheets/sheet1.xml",
                compress_size=10_000_000,
                file_size=40_000_000,
            )
        ]
        m_zf_comp.return_value.__enter__.return_value = m_ctx_c
        with pytest.raises(ValidationDomainError, match="does not match archive size"):
            _inspect_xlsx_zip_safety(b"PK\x03\x04" + b"\x00" * 512)

    # Also test real > 256 KiB high-ratio payload with forged header
    rng_chunks = b"ABCD1234" * 8192  # 64 KiB repeating blocks
    big_spoof = _build_spoofed_zip_with_valid_crc(
        filename="xl/worksheets/sheet1.xml",
        payload=rng_chunks * 4,
        spoofed_file_size=64,
    )
    with pytest.raises(ValidationDomainError):
        _inspect_xlsx_zip_safety(big_spoof)

    # 4. Excessive decompression ratio (> MAX_XLSX_COMPRESSION_RATIO) rejected
    high_ratio_buf = io.BytesIO()
    with zipfile.ZipFile(
        high_ratio_buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9
    ) as zf:
        zf.writestr(
            "xl/sharedStrings.xml",
            b"<sst>" + (b"0" * (200 * (MAX_XLSX_COMPRESSION_RATIO + 20))) + b"</sst>",
        )
    with pytest.raises(ValidationDomainError, match="compression safety"):
        _inspect_xlsx_zip_safety(high_ratio_buf.getvalue())

    # 5. Excessive member count (> MAX_XLSX_MEMBER_COUNT) rejected
    many_buf = io.BytesIO()
    with zipfile.ZipFile(many_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx in range(MAX_XLSX_MEMBER_COUNT + 1):
            zf.writestr(f"xl/worksheets/part_{idx}.xml", b"<x/>")
    with pytest.raises(ValidationDomainError, match="maximum internal entry limit"):
        _inspect_xlsx_zip_safety(many_buf.getvalue())

    # 6. Unsafe path traversal entries rejected
    for unsafe_name in ("../../etc/passwd", "/absolute/evil.xml", "\\win\\evil.xml"):
        tbuf = io.BytesIO()
        with zipfile.ZipFile(tbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(unsafe_name, b"<x/>")
        with pytest.raises(ValidationDomainError, match="unsafe entry paths"):
            _inspect_xlsx_zip_safety(tbuf.getvalue())

    # 7. Malformed ZIP & corrupt zlib stream rejected cleanly
    with pytest.raises(ValidationDomainError, match="corrupt or not a valid OpenXML"):
        _inspect_xlsx_zip_safety(b"not-a-zip-archive-at-all")

    corrupt_deflate = bytearray(valid_buf.getvalue())
    # Flip bytes near end of compressed XML body inside archive (zlib/BadZipFile error)
    corrupt_deflate[-80] ^= 0xFF
    corrupt_deflate[-79] ^= 0xAA
    with pytest.raises(ValidationDomainError):
        _inspect_xlsx_zip_safety(bytes(corrupt_deflate))

    # 8. Multi-part XLSX with xl/sharedStrings.xml + multiple XML parts succeeds
    multi_buf = io.BytesIO()
    with zipfile.ZipFile(multi_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("_rels/.rels", "<Relationships/>")
        zf.writestr("xl/styles.xml", "<styleSheet/>")
        zf.writestr("xl/sharedStrings.xml", "<sst><si><t>Shared</t></si></sst>")
        zf.writestr("xl/worksheets/sheet1.xml", "<worksheet/>")
    _inspect_xlsx_zip_safety(multi_buf.getvalue())

    # 9. Explicit XML DTD/ENTITY declarations rejected (including split chunks & UTF-16)
    dtd_buf = io.BytesIO()
    with zipfile.ZipFile(dtd_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe "boom">]><worksheet/>',
        )
    with pytest.raises(ValidationDomainError, match="DOCTYPE or ENTITY"):
        _inspect_xlsx_zip_safety(dtd_buf.getvalue())

    import hashlib

    pad_chunks: list[bytes] = []
    idx_pad = 0
    while sum(len(c) for c in pad_chunks) < (_XLSX_STREAM_CHUNK_BYTES - 8):
        pad_chunks.append(
            hashlib.sha256(f"pad-{idx_pad}".encode()).hexdigest().encode("ascii")
        )
        idx_pad += 1
    pseudo_padding = b"".join(pad_chunks)[: (_XLSX_STREAM_CHUNK_BYTES - 8)]
    split_xml = b"<sst>" + pseudo_padding + b'<!ENTITY xxe "split"></sst>'
    split_buf = io.BytesIO()
    with zipfile.ZipFile(split_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/sharedStrings.xml", split_xml)
    with pytest.raises(ValidationDomainError, match="DOCTYPE or ENTITY"):
        _inspect_xlsx_zip_safety(split_buf.getvalue())

    utf16_buf = io.BytesIO()
    with zipfile.ZipFile(utf16_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0"?><!DOCTYPE rels><Relationships/>'.encode("utf-16-le"),
        )
    with pytest.raises(ValidationDomainError, match="DOCTYPE or ENTITY"):
        _inspect_xlsx_zip_safety(utf16_buf.getvalue())


def test_m46_rev01_and_rev02_unit_guards_and_audit() -> None:
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    uid_a = generate_uuid7()
    mid_a = generate_uuid7()
    uid_b = generate_uuid7()
    mid_b = generate_uuid7()

    # M46-REV-02: authorize_labops_document_access rejects missing labops.assets.import
    src_file = FileRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        module=DocumentModule.LABOPS,
        original_filename="batch.csv",
        s3_key=f"tenants/{tid}/labops/asset_imports/f1_batch.csv",
        mime_type="text/csv",
        size_bytes=100,
        uploaded_by_membership_id=mid_a,
    )
    linked_job = ImportJob(
        id=generate_uuid7(),
        tenant_id=tid,
        import_type="ASSETS",
        source_file_id=src_file.id,
        initiated_by_membership_id=mid_a,
        status=ImportJobStatus.PREVIEW_READY,
        error_summary={
            "scope_targets": [{"campus_id": str(cid), "department_id": str(did)}],
            "confirmed_by_membership_id": str(mid_b),
            "confirmed_by_user_id": str(uid_b),
        },
    )

    for test_scope in (
        _scope(ScopeLevel.TENANT, member_id=mid_a),
        _scope(
            ScopeLevel.DEPARTMENT,
            campus_ids=[str(cid)],
            dept_ids=[str(did)],
            member_id=mid_a,
        ),
    ):
        with (
            patch("apps.labops.services.documents.AssetDocument.objects") as m_ad,
            patch(
                "apps.labops.services.documents.MaintenanceAttachment.objects"
            ) as m_ma,
            patch("apps.labops.services.documents.CalibrationRecord.objects") as m_cr,
            patch("apps.labops.services.documents.PurchaseRecord.objects") as m_pr,
            patch("apps.labops.services.documents.ImportJob.objects") as m_ij,
        ):
            m_ad.for_tenant.return_value = _make_chain_qs(list_vals=[])
            m_ma.for_tenant.return_value = _make_chain_qs(list_vals=[])
            m_cr.for_tenant.return_value = _make_chain_qs(list_vals=[])
            m_pr.for_tenant.return_value = _make_chain_qs(list_vals=[])
            m_ij.for_tenant.return_value = _make_chain_qs(list_vals=[linked_job])
            with pytest.raises(
                PermissionDeniedDomainError, match="labops\\.assets\\.import"
            ):
                authorize_labops_document_access(
                    auth_ctx=DocumentAuthorizationContext(
                        tenant_id=tid,
                        module=DocumentModule.LABOPS,
                        caller_membership_id=mid_a,
                        caller_scope=test_scope,
                        write=False,
                        file_record=src_file,
                        caller_permissions=frozenset({"labops.assets.view"}),
                    )
                )

    # Generic presigned upload write=True requires labops.assets.import
    with pytest.raises(PermissionDeniedDomainError, match="labops\\.assets\\.import"):
        authorize_labops_document_access(
            auth_ctx=DocumentAuthorizationContext(
                tenant_id=tid,
                module=DocumentModule.LABOPS,
                caller_membership_id=mid_a,
                caller_scope=_scope(ScopeLevel.TENANT, member_id=mid_a),
                write=True,
                resource_type="asset_imports",
                caller_permissions=frozenset({"labops.assets.create"}),
            )
        )

    # Service-level error CSV helper enforces labops.assets.import directly
    with (
        _fake_tenant_ctx(tid),
        pytest.raises(PermissionDeniedDomainError, match="labops\\.assets\\.import"),
    ):
        create_asset_import_error_download_url(
            tenant_id=tid,
            job_id=linked_job.id,
            scope=_scope(ScopeLevel.TENANT, member_id=mid_a),
            caller_permissions=frozenset({"labops.assets.view"}),
        )

    # M46-REV-01: Celery task denies suspended confirmer even if initiator is active,
    # denies revoked permission, denies tampered actor mismatch, and writes audit event
    from apps.labops.tasks import _resolve_active_job_scope

    suspended_confirmer = SimpleNamespace(
        id=mid_b,
        tenant_id=tid,
        user_id=uid_b,
        user=SimpleNamespace(id=uid_b, status=UserStatus.DISABLED),
        status=MembershipStatus.ACTIVE,
        scope_level=ScopeLevel.TENANT,
        primary_campus_id=cid,
        primary_department_id=did,
        scoped_campus_ids=[],
        scoped_department_ids=[],
    )
    active_confirmer_no_perm = SimpleNamespace(
        id=mid_b,
        tenant_id=tid,
        user_id=uid_b,
        user=SimpleNamespace(id=uid_b, status=UserStatus.ACTIVE),
        status=MembershipStatus.ACTIVE,
        scope_level=ScopeLevel.TENANT,
        primary_campus_id=cid,
        primary_department_id=did,
        scoped_campus_ids=[],
        scoped_department_ids=[],
    )
    with _fake_tenant_ctx(tid):
        # 1. Suspended user rejected
        with (
            patch("apps.labops.tasks.ImportJob.objects") as m_job,
            patch("apps.labops.tasks.Membership.objects") as m_mem,
        ):
            m_job.for_tenant.return_value = _make_chain_qs(first_val=linked_job)
            m_mem.for_tenant.return_value = _make_chain_qs(
                first_val=suspended_confirmer
            )
            with pytest.raises(PermissionError, match="no longer active"):
                _resolve_active_job_scope(
                    tenant_id=tid,
                    job_id=linked_job.id,
                    actor_user_id=uid_b,
                    actor_membership_id=mid_b,
                    is_execution=True,
                )

        # 2. Tampered actor_membership_id contradicting confirmed_by_membership_id fails
        with patch("apps.labops.tasks.ImportJob.objects") as m_job:
            m_job.for_tenant.return_value = _make_chain_qs(first_val=linked_job)
            with pytest.raises(PermissionError, match="Confirming membership"):
                _resolve_active_job_scope(
                    tenant_id=tid,
                    job_id=linked_job.id,
                    actor_user_id=uid_a,
                    actor_membership_id=mid_a,
                    is_execution=True,
                )

        # 3. Revoked labops.assets.import permission fails execution & logs audit event
        linked_job.save = MagicMock()  # type: ignore[method-assign]
        with (
            patch("apps.labops.tasks.tenant_context", _fake_tenant_ctx),
            patch("apps.labops.services.imports.transaction.atomic", _noop_tx),
            patch("apps.labops.tasks.ImportJob.objects") as m_job,
            patch("apps.labops.services.imports.ImportJob.objects") as m_imp_job,
            patch("apps.labops.tasks.Membership.objects") as m_mem,
            patch(
                "apps.labops.tasks.evaluate_membership_rbac",
                return_value=EvaluatedRBAC(
                    roles=("lab_technician",),
                    permissions=frozenset({"labops.assets.view"}),
                    requires_mfa=False,
                ),
            ),
            patch(
                "apps.labops.services.imports.AuditService.log_tenant_event"
            ) as m_audit,
        ):
            m_job.for_tenant.return_value = _make_chain_qs(first_val=linked_job)
            m_imp_job.for_tenant.return_value = _make_chain_qs(first_val=linked_job)
            m_mem.for_tenant.return_value = _make_chain_qs(
                first_val=active_confirmer_no_perm
            )
            exec_res = execute_import_job_task(
                str(tid), str(linked_job.id), False, str(uid_b), str(mid_b)
            )
            assert exec_res["status"] == ImportJobStatus.FAILED
            assert "labops.assets.import" in linked_job.error_summary["fatal_error"]
            m_audit.assert_called_once()
            assert (
                m_audit.call_args.kwargs["action"]
                == "labops.import.authorization_denied"
            )
            assert m_audit.call_args.kwargs["actor_membership_id"] is None

    assert mark_import_job_failed is not None


def test_m46_mixed_resource_import_document_and_duplicate_delivery_units() -> None:
    """Verify M45-SEC-01/02 for ImportJob & M46-REL-01 duplicate-delivery safety."""
    tid = generate_uuid7()
    cid1 = generate_uuid7()
    did1 = generate_uuid7()
    did2 = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    mixed_file = FileRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        module=DocumentModule.LABOPS,
        original_filename="mixed-import.csv",
        s3_key=f"tenants/{tid}/labops/asset_imports/mixed_import.csv",
        mime_type="text/csv",
        size_bytes=128,
        uploaded_by_membership_id=mid,
    )
    lab1 = _make_lab(tid, cid1, did1)
    asset1 = _make_asset(tid, lab1)
    job_d2 = ImportJob(
        id=generate_uuid7(),
        tenant_id=tid,
        import_type="ASSETS",
        source_file_id=mixed_file.id,
        initiated_by_membership_id=mid,
        status=ImportJobStatus.PREVIEW_READY,
        error_summary={
            "scope_targets": [{"campus_id": str(cid1), "department_id": str(did2)}]
        },
    )
    d1_scope = _scope(
        ScopeLevel.DEPARTMENT,
        campus_ids=[str(cid1)],
        dept_ids=[str(did1)],
        member_id=mid,
    )

    # 1. FileRecord linked to both AssetDocument(D1) & ImportJob(D2) -> denied
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.documents.AssetDocument.objects") as m_ad,
        patch("apps.labops.services.documents.Asset.objects") as m_ast,
        patch("apps.labops.services.documents.MaintenanceAttachment.objects") as m_ma,
        patch("apps.labops.services.documents.CalibrationRecord.objects") as m_cr,
        patch("apps.labops.services.documents.PurchaseRecord.objects") as m_pr,
        patch("apps.labops.services.documents.ImportJob.objects") as m_ij,
    ):
        m_ad.for_tenant.return_value = _make_chain_qs(list_vals=[asset1.id])
        m_ast.for_tenant.return_value = _make_chain_qs(list_vals=[asset1])
        m_ma.for_tenant.return_value = _make_chain_qs(list_vals=[])
        m_cr.for_tenant.return_value = _make_chain_qs(list_vals=[])
        m_pr.for_tenant.return_value = _make_chain_qs(list_vals=[])
        m_ij.for_tenant.return_value = _make_chain_qs(list_vals=[job_d2])
        with pytest.raises(PermissionDeniedDomainError, match="institutional scope"):
            authorize_labops_document_access(
                auth_ctx=DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.LABOPS,
                    caller_membership_id=mid,
                    caller_scope=d1_scope,
                    write=False,
                    file_record=mixed_file,
                    caller_permissions=frozenset(
                        {"labops.assets.view", "labops.assets.import"}
                    ),
                )
            )

    # 2. Import wrappers fail closed when scope=None and trusted_internal=False
    with _fake_tenant_ctx(tid):
        with pytest.raises(PermissionDeniedDomainError, match="workspace scope"):
            create_asset_import_upload_url(
                tenant_id=tid,
                original_filename="batch.csv",
                mime_type="text/csv",
                size_bytes=64,
                uploaded_by_membership_id=mid,
                scope=None,
                actor_user_id=uid,
                caller_permissions=frozenset({"labops.assets.import"}),
            )
        with pytest.raises(PermissionDeniedDomainError, match="workspace scope"):
            create_asset_import_error_download_url(
                tenant_id=tid,
                job_id=job_d2.id,
                scope=None,
                caller_permissions=frozenset({"labops.assets.import"}),
            )
        with pytest.raises(PermissionDeniedDomainError, match="permissions"):
            authorize_labops_document_access(
                auth_ctx=DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.LABOPS,
                    caller_membership_id=mid,
                    caller_scope=d1_scope,
                    write=True,
                    resource_type="asset_imports",
                    caller_permissions=None,
                )
            )

    # 3. Duplicate validate_import_job_task delivery while IMPORTING or COMPLETED
    # preserves job status, row counters, and error_report_file_id
    err_id = generate_uuid7()
    for protected_status in (ImportJobStatus.IMPORTING, ImportJobStatus.COMPLETED):
        active_job = ImportJob(
            id=generate_uuid7(),
            tenant_id=tid,
            import_type="ASSETS",
            source_file_id=mixed_file.id,
            initiated_by_membership_id=mid,
            status=protected_status,
            total_rows=12,
            valid_rows=10,
            imported_rows=10 if protected_status == ImportJobStatus.COMPLETED else 0,
            failed_rows=2,
            error_report_file_id=err_id,
            error_summary={"confirmed_by_membership_id": str(mid)},
        )
        active_job.save = MagicMock()  # type: ignore[method-assign]
        with (
            patch("apps.labops.tasks.tenant_context", _fake_tenant_ctx),
            patch("apps.labops.services.imports.transaction.atomic", _noop_tx),
            patch("apps.labops.tasks._resolve_active_job_scope", return_value=d1_scope),
            patch("apps.labops.services.imports.ImportJob.objects") as m_imp,
        ):
            m_imp.for_tenant.return_value = _make_chain_qs(first_val=active_job)
            res = validate_import_job_task(str(tid), str(active_job.id))
            assert res["status"] == protected_status
            assert active_job.status == protected_status
            assert active_job.total_rows == 12
            assert active_job.valid_rows == 10
            assert active_job.error_report_file_id == err_id
            active_job.save.assert_not_called()

    # 4. Duplicate execute_import_job_task delivery on COMPLETED job preserves COMPLETED
    completed_job = ImportJob(
        id=generate_uuid7(),
        tenant_id=tid,
        import_type="ASSETS",
        source_file_id=mixed_file.id,
        initiated_by_membership_id=mid,
        status=ImportJobStatus.COMPLETED,
        total_rows=5,
        valid_rows=5,
        imported_rows=5,
        failed_rows=0,
        error_summary={
            "confirmed_by_membership_id": str(mid),
            "confirmed_by_user_id": str(uid),
        },
    )
    completed_job.save = MagicMock()  # type: ignore[method-assign]
    with (
        patch("apps.labops.tasks.tenant_context", _fake_tenant_ctx),
        patch("apps.labops.services.imports.transaction.atomic", _noop_tx),
        patch(
            "apps.labops.tasks._resolve_active_job_scope",
            side_effect=PermissionError("Later revoked"),
        ),
        patch("apps.labops.services.imports.ImportJob.objects") as m_imp,
    ):
        m_imp.for_tenant.return_value = _make_chain_qs(first_val=completed_job)
        res_dup = execute_import_job_task(
            str(tid), str(completed_job.id), False, str(uid), str(mid)
        )
        assert res_dup["status"] == ImportJobStatus.COMPLETED
        assert completed_job.status == ImportJobStatus.COMPLETED
        completed_job.save.assert_not_called()


def test_m46_stage_b_bookable_assets_view_serializer_and_impact_reason() -> None:
    """Cover P7.4 Stage B BookableAssetListView & BookingSerializer.impact_reason."""
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    mid = generate_uuid7()
    uid = generate_uuid7()
    lab = _make_lab(tid, cid, did)
    asset = _make_asset(tid, lab)
    asset.created_by_membership_id = mid

    opt_data = BookableAssetOptionSerializer(
        asset, context={"labs_by_id": {lab.id: lab}}
    ).data
    assert opt_data["laboratory_code"] == lab.code
    assert opt_data["laboratory_name"] == lab.name
    assert opt_data["effective_is_bookable"] is True

    # Empty build_bookable_asset_context & Selector query construction
    with patch("apps.labops.selectors.require_matching_tenant", return_value=tid):
        assert build_bookable_asset_context(tenant_id=tid, assets=[]) == {
            "labs_by_id": {}
        }

    # BookableAssetListView happy path + unsupported param 400
    factory = APIRequestFactory()
    scope = ScopeResolver(
        cast(
            Any,
            SimpleNamespace(
                id=mid,
                scope_level=ScopeLevel.TENANT,
                scoped_campus_ids=[str(cid)],
                scoped_department_ids=[str(did)],
                primary_campus_id=cid,
                primary_department_id=did,
            ),
        )
    )
    req = factory.get("/api/v1/labops/bookings/bookable-assets/")
    _bind_api_request(
        req, tenant_id=tid, user_id=uid, member_id=mid, scope=scope
    )
    rbac = EvaluatedRBAC(
        roles=("faculty_member",),
        permissions=frozenset({"labops.bookings.request"}),
        requires_mfa=False,
    )
    with (
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch("apps.permissions.evaluator.evaluate_membership_rbac", return_value=rbac),
        patch(
            "apps.labops.views.list_bookable_assets_for_booking_selector",
            return_value=[asset],
        ),
        patch(
            "apps.labops.views.build_bookable_asset_context",
            return_value={"labs_by_id": {lab.id: lab}},
        ),
    ):
        resp = BookableAssetListView.as_view()(req)
    assert resp.status_code == 200
    assert resp.data["results"][0]["id"] == str(asset.id)

    req_bad = factory.get("/api/v1/labops/bookings/bookable-assets/?bad=1")
    _bind_api_request(
        req_bad, tenant_id=tid, user_id=uid, member_id=mid, scope=scope
    )
    with (
        patch("apps.permissions.org_views.tenant_context", _fake_tenant_ctx),
        patch("apps.permissions.evaluator.evaluate_membership_rbac", return_value=rbac),
    ):
        assert BookableAssetListView.as_view()(req_bad).status_code == 400

    # Effective impact_reason branches in events.py
    bk_asset = _make_booking(
        tid,
        resource_type=BookingResourceType.ASSET,
        asset=asset,
        requester_id=mid,
    )
    bk_asset.impact_flagged = True
    assert (
        BookingSerializer(
            bk_asset,
            context={
                "laboratories": {lab.id: lab},
                "assets": {asset.id: asset},
                "memberships": {},
                "approvals": {},
                "audit_events": {},
                "research_projects": {},
            },
        ).data["impact_reason"]
        is None
    )

    locked_lab = _make_lab(
        tid, cid, did, status=LaboratoryStatus.ACTIVE, is_bookable=False
    )
    bk_lab = _make_booking(
        tid,
        resource_type=BookingResourceType.LABORATORY,
        lab=locked_lab,
        requester_id=mid,
    )
    bk_lab.impact_flagged = True
    assert (
        resolve_effective_booking_impact_reason(
            booking=bk_lab,
            laboratory=locked_lab,
            asset=None,
            project_summary=None,
            audit_events=[],
        )
        == "LABORATORY_LOCKED"
    )
    assert (
        resolve_effective_booking_impact_reason(
            booking=bk_asset,
            laboratory=locked_lab,
            asset=asset,
            project_summary=SimpleNamespace(status="CANCELLED"),
            audit_events=[],
        )
        == "RESEARCH_PROJECT_CANCELLED"
    )

    # list_bookable_assets_for_booking_selector TENANT scope branch
    class _StubQS:
        def exclude(self, *_a: Any, **_k: Any) -> _StubQS:
            return self

        def filter(self, *_a: Any, **_k: Any) -> _StubQS:
            return self

        def order_by(self, *_a: Any, **_k: Any) -> _StubQS:
            return self

        def none(self) -> _StubQS:
            return self

    stub_qs = _StubQS()
    with (
        patch("apps.labops.selectors.require_matching_tenant", return_value=tid),
        patch("apps.labops.selectors.Asset.objects.for_tenant", return_value=stub_qs),
        patch(
            "apps.labops.selectors.Laboratory.objects.for_tenant", return_value=stub_qs
        ),
        patch("apps.labops.selectors.Exists", side_effect=lambda _q: Q()),
    ):
        assert (
            list_bookable_assets_for_booking_selector(tenant_id=tid, scope=scope)
            is stub_qs
        )
        proj_id = generate_uuid7()
        with patch(
            "apps.labops.selectors.require_linkable_research_project",
            return_value=SimpleNamespace(id=proj_id, campus_id=cid),
        ):
            assert (
                list_bookable_assets_for_booking_selector(
                    tenant_id=tid, scope=scope, research_project_id=proj_id
                )
                is stub_qs
            )
            assert (
                list_bookable_assets_for_booking_selector(
                    tenant_id=tid,
                    scope=scope,
                    campus_id=generate_uuid7(),
                    research_project_id=proj_id,
                )
                is stub_qs
            )

    # Non-empty build_bookable_asset_context & remaining impact_reason branches
    class _LabOnlyQS:
        def filter(self, *_a: Any, **_k: Any) -> _LabOnlyQS:
            return self

        def only(self, *_a: Any) -> list[Laboratory]:
            return [lab]

    with (
        patch("apps.labops.selectors.require_matching_tenant", return_value=tid),
        patch(
            "apps.labops.selectors.Laboratory.objects.for_tenant",
            return_value=_LabOnlyQS(),
        ),
    ):
        assert build_bookable_asset_context(tenant_id=tid, assets=[asset]) == {
            "labs_by_id": {lab.id: lab}
        }

    maint_asset = _make_asset(
        tid,
        lab,
        asset_code="EQP-MAINT",
        operational_status=AssetOperationalStatus.UNDER_MAINTENANCE,
    )
    unbookable_asset = _make_asset(
        tid, lab, asset_code="EQP-NOBOOK", is_bookable=False
    )
    inact_lab = _make_lab(tid, cid, did, status=LaboratoryStatus.INACTIVE)
    inact_lab_asset = _make_asset(tid, inact_lab, asset_code="EQP-ILAB")
    now = datetime.now(UTC)

    def _evt(action: str, reason: str = "") -> SimpleNamespace:
        return SimpleNamespace(
            action=action,
            changes={"impact_reason": reason} if reason else {},
            created_at=now,
        )

    def _imp_bk(
        *,
        resource_type: str = BookingResourceType.ASSET,
        target_lab: Laboratory | None = None,
        target_asset: Asset | None = None,
    ) -> Booking:
        row = _make_booking(
            tid,
            resource_type=resource_type,
            lab=target_lab,
            asset=target_asset,
            requester_id=mid,
        )
        row.impact_flagged = True
        return row

    assert (
        resolve_effective_booking_impact_reason(
            booking=_imp_bk(target_asset=maint_asset),
            laboratory=lab,
            asset=maint_asset,
            project_summary=None,
            audit_events=[
                _evt("labops.booking.impact_flagged", "CALIBRATION_FAILED"),
                _evt("labops.booking.impact_flagged", "TRANSFERRED"),
            ],
        )
        == "CALIBRATION_FAILED"
    )
    assert (
        resolve_effective_booking_impact_reason(
            booking=_imp_bk(target_asset=unbookable_asset),
            laboratory=lab,
            asset=unbookable_asset,
            project_summary=None,
            audit_events=[
                _evt("labops.booking.impact_flagged", "BOOKABILITY_DISABLED"),
            ],
        )
        == "BOOKABILITY_DISABLED"
    )
    assert (
        resolve_effective_booking_impact_reason(
            booking=_imp_bk(target_asset=inact_lab_asset),
            laboratory=inact_lab,
            asset=inact_lab_asset,
            project_summary=None,
            audit_events=[
                _evt("labops.booking.impact_flagged", "LABORATORY_STATUS_CHANGED"),
            ],
        )
        == "LABORATORY_STATUS_CHANGED"
    )
    assert (
        resolve_effective_booking_impact_reason(
            booking=_imp_bk(target_asset=asset),
            laboratory=locked_lab,
            asset=asset,
            project_summary=None,
            audit_events=[
                _evt("labops.booking.impact_flagged", "LABORATORY_LOCKED"),
            ],
        )
        == "LABORATORY_LOCKED"
    )
    assert (
        resolve_effective_booking_impact_reason(
            booking=_imp_bk(
                resource_type=BookingResourceType.LABORATORY,
                target_lab=inact_lab,
            ),
            laboratory=inact_lab,
            asset=None,
            project_summary=None,
            audit_events=[
                _evt("labops.booking.impact_flagged", "LABORATORY_STATUS_CHANGED"),
            ],
        )
        == "LABORATORY_STATUS_CHANGED"
    )
    assert (
        resolve_effective_booking_impact_reason(
            booking=_imp_bk(target_asset=maint_asset),
            laboratory=lab,
            asset=maint_asset,
            project_summary=None,
            audit_events=[
                _evt("labops.booking.approved"),
                SimpleNamespace(
                    action="labops.booking.impact_flagged",
                    changes="bad",
                    created_at=now,
                ),
                _evt("labops.booking.impact_flagged", "OTHER"),
            ],
        )
        == "ASSET_UNDER_MAINTENANCE"
    )
