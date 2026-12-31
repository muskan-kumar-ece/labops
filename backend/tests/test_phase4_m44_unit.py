"""Offline unit tests for LabOps M4.4 Corrective Maintenance & Calibration Tracking."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings
from freezegun import freeze_time
from rest_framework.test import APIRequestFactory

from apps.audit.models import AppendOnlyViolationError
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    UnsupportedFileTypeError,
    ValidationDomainError,
)
from apps.core.middleware import VerifiedRequestTenantContext
from apps.core.models import generate_uuid7
from apps.core.tenancy import _CURRENT_TENANT_ID
from apps.documents.models import DocumentModule, FileRecord, FileUploadStatus
from apps.documents.services import (
    DocumentAuthorizationContext,
    confirm_uploaded_document,
)
from apps.documents.views import DocumentUploadUrlView
from apps.labops.enums import (
    AssetBookingMode,
    AssetOperationalStatus,
    BookingResourceType,
    BookingStatus,
    CalibrationResult,
    LaboratoryStatus,
    MaintenancePriority,
    MaintenanceTicketStatus,
)
from apps.labops.events import (
    MAINTENANCE_IMPACTED_BOOKING_STATUSES,
    BookingImpactSummary,
    BookingRestorationSummary,
    _asset_is_unobstructed_for_restoration,
    _collect_impact_recipients,
    flag_approved_bookings_for_cancelled_project,
    flag_impacted_bookings_and_notify,
    reconcile_restored_bookings_for_resource,
)
from apps.labops.events import (
    resolve_scoped_lab_recipients as resolve_event_recipients,
)
from apps.labops.exceptions import (
    ConcurrentModificationError,
    DuplicateResourceError,
    InvalidStateTransitionError,
)
from apps.labops.locks import (
    lock_asset_hierarchy,
    lock_laboratories_in_order,
    lock_laboratory_with_assets,
    lock_maintenance_ticket_hierarchy,
)
from apps.labops.models import (
    Asset,
    CalibrationProvider,
    CalibrationRecord,
    Laboratory,
    MaintenanceAssignment,
    MaintenanceAttachment,
    MaintenanceRecord,
    MaintenanceTicket,
)
from apps.labops.qr import (
    build_asset_qr_url,
    extract_qr_lookup_code,
    normalize_qr_base_url,
    resolve_controlled_qr_base_url,
)
from apps.labops.selectors import (
    compute_calibration_due_status,
    list_calibration_alerts,
    list_scoped_maintenance_technicians,
    resolve_members_with_any_permission,
)
from apps.labops.serializers import (
    CalibrationProviderUpdateSerializer,
    CalibrationRecordCreateSerializer,
    CalibrationRecordSerializer,
    MaintenanceAssignmentSerializer,
    MaintenanceRecordSerializer,
    MaintenanceTicketPatchSerializer,
    MaintenanceTicketSerializer,
)
from apps.labops.services.calibration import (
    _acquire_provider_name_lock,
    create_calibration_provider,
    delete_calibration_provider,
    record_calibration,
    run_daily_calibration_alert_sweep,
    update_calibration_provider,
)
from apps.labops.services.documents import (
    attach_maintenance_attachment,
    authorize_labops_document_access,
    create_calibration_certificate_download_url,
    create_calibration_certificate_upload_url,
    create_maintenance_attachment_download_url,
    create_maintenance_attachment_upload_url,
    detach_maintenance_attachment,
)
from apps.labops.services.maintenance import (
    MAINTENANCE_EXECUTION_PERMISSIONS,
    _acquire_ticket_sequence_lock,
    _next_ticket_number,
    add_maintenance_record,
    assign_maintenance_technician,
    cancel_maintenance_ticket,
    close_maintenance_ticket,
    create_maintenance_ticket,
    resolve_scoped_lab_recipients,
    transition_maintenance_ticket,
    triage_maintenance_ticket,
)
from apps.labops.tasks import run_daily_calibration_alert_sweep_task
from apps.labops.views import (
    CalibrationAlertsView,
    CalibrationProviderListCreateView,
    CalibrationRecordDetailView,
    CalibrationRecordListCreateView,
    MaintenanceTicketCloseView,
    MaintenanceTicketListCreateView,
)
from apps.notifications.services import _format_event_copy
from apps.organizations.models import ScopeLevel
from apps.outbox.models import OutboxEvent
from apps.permissions.catalog import PROPOSED_PERMISSIONS_GOV_015
from apps.permissions.evaluator import ScopeResolver, evaluate_membership_rbac
from apps.permissions.models import PermissionOverrideEffect
from apps.subscriptions.guards import SubscriptionActiveWriteRequired

pytestmark = pytest.mark.unit


def _wire_maint_locks(
    m_tkt: Any | None,
    m_ast: Any,
    m_lab: Any,
) -> None:
    """Wire offline mock chain for Laboratory -> Asset -> MaintenanceTicket locks."""
    ast_first = m_ast.for_tenant.return_value.select_for_update.return_value.filter.return_value.first  # noqa: E501
    m_ast.for_tenant.return_value.filter.return_value.only.return_value.first.side_effect = (  # noqa: E501
        lambda: ast_first()
    )
    if m_tkt is not None:
        tkt_first = m_tkt.for_tenant.return_value.select_for_update.return_value.filter.return_value.first  # noqa: E501
        m_tkt.for_tenant.return_value.filter.return_value.only.return_value.first.side_effect = (  # noqa: E501
            lambda: tkt_first()
        )
    else:
        tkt_first = lambda: None  # noqa: E731

    def _ordered_labs(*_args: Any, **_kwargs: Any) -> list[Any]:
        seen: set[uuid.UUID] = set()
        labs_list: list[Any] = []
        ast_obj = ast_first()
        tkt_obj = tkt_first()
        for candidate in (
            getattr(ast_obj, "laboratory_id", None) if ast_obj is not None else None,
            getattr(tkt_obj, "laboratory_id", None) if tkt_obj is not None else None,
        ):
            if candidate is not None and candidate not in seen:
                seen.add(candidate)
                labs_list.append(
                    SimpleNamespace(
                        id=candidate,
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


def test_maintenance_ticket_numbering_and_advisory_lock_paths() -> None:
    tid = generate_uuid7()
    m_conn = MagicMock()
    m_conn.vendor = "postgresql"
    m_cursor = MagicMock()
    m_conn.cursor.return_value.__enter__.return_value = m_cursor

    with (
        _fake_tenant_ctx(tid),
        patch.dict("apps.labops.services.maintenance.connections", {"default": m_conn}),
        patch("apps.labops.services.maintenance.MaintenanceTicket.objects") as m_tkt,
    ):
        _acquire_ticket_sequence_lock(tenant_id=tid, year=2026)
        m_cursor.execute.assert_called_once()
        assert "pg_advisory_xact_lock" in m_cursor.execute.call_args[0][0]

        # Initial ticket in year
        m_tkt.for_tenant.return_value.filter.return_value.values_list.return_value = []
        assert _next_ticket_number(tenant_id=tid, year=2026) == "MNT-2026-0001"

        # Incrementing handles unsorted/malformed numbers cleanly
        m_tkt.for_tenant.return_value.filter.return_value.values_list.return_value = [
            "MNT-2026-0004",
            "MNT-2026-BAD",
            "MNT-2026-0009",
        ]
        assert _next_ticket_number(tenant_id=tid, year=2026) == "MNT-2026-0010"


def test_maintenance_creation_triage_and_optimistic_locking_guards() -> None:
    tid = generate_uuid7()
    uid = generate_uuid7()
    member_id = generate_uuid7()
    did = generate_uuid7()
    cid = generate_uuid7()
    lab_id = generate_uuid7()
    scope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did)], member_id=member_id)

    active_asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_id=lab_id,
        category_id=generate_uuid7(),
        asset_code="AST-M44-01",
        name="Spectrometer",
        operational_status=AssetOperationalStatus.ACTIVE,
        qr_identifier="QR-M44-01",
    )
    disposed_asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_id=lab_id,
        category_id=generate_uuid7(),
        asset_code="AST-M44-OLD",
        name="Retired Bench",
        operational_status=AssetOperationalStatus.DISPOSED,
        qr_identifier="QR-M44-OLD",
    )

    with _fake_tenant_ctx(tid):
        with pytest.raises(ValidationDomainError, match="membership"):
            create_maintenance_ticket(
                tenant_id=tid,
                asset_id=active_asset.id,
                title="Pump fault",
                description="Leak detected",
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=None,
            )
        with pytest.raises(ValidationDomainError, match="title"):
            create_maintenance_ticket(
                tenant_id=tid,
                asset_id=active_asset.id,
                title="   ",
                description="Leak detected",
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=member_id,
            )
        with pytest.raises(ValidationDomainError, match="priority"):
            create_maintenance_ticket(
                tenant_id=tid,
                asset_id=active_asset.id,
                title="Pump fault",
                description="Leak detected",
                priority="EXTREME",
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=member_id,
            )

        with (
            patch("apps.labops.services.maintenance.transaction.atomic", _noop_tx),
            patch("apps.labops.services.maintenance._acquire_ticket_sequence_lock"),
            patch("apps.labops.services.maintenance.Asset.objects") as m_asset,
            patch("apps.labops.services.maintenance.Laboratory.objects") as m_lab,
        ):
            m_asset.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                disposed_asset
            )
            _wire_maint_locks(None, m_asset, m_lab)
            with pytest.raises(InvalidStateTransitionError, match="DISPOSED"):
                create_maintenance_ticket(
                    tenant_id=tid,
                    asset_id=disposed_asset.id,
                    title="Dead motor",
                    description="Wont start",
                    scope=scope,
                    actor_user_id=uid,
                    actor_membership_id=member_id,
                )

        # Successful ticket creation + atomic outbox & audit emission
        with (
            patch("apps.labops.services.maintenance.transaction.atomic", _noop_tx),
            patch("apps.labops.services.maintenance._acquire_ticket_sequence_lock"),
            patch("apps.labops.services.maintenance.Asset.objects") as m_asset,
            patch("apps.labops.services.maintenance.Laboratory.objects") as m_lab,
            patch(
                "apps.labops.services.maintenance._next_ticket_number",
                return_value="MNT-2026-0001",
            ),
            patch(
                "apps.labops.services.maintenance.MaintenanceTicket.objects"
            ) as m_tkt,
            patch(
                "apps.labops.services.maintenance.resolve_scoped_lab_recipients",
                return_value=[member_id],
            ),
            patch(
                "apps.labops.services.maintenance.AuditService.log_tenant_event"
            ) as m_aud,
            patch("apps.labops.services.maintenance.OutboxService.publish") as m_out,
        ):
            m_asset.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                active_asset
            )
            _wire_maint_locks(None, m_asset, m_lab)
            m_lab.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = SimpleNamespace(  # noqa: E501
                id=lab_id, incharge_membership_id=None
            )
            created_ticket = MaintenanceTicket(
                id=generate_uuid7(),
                tenant_id=tid,
                asset_id=active_asset.id,
                laboratory_id=lab_id,
                ticket_number="MNT-2026-0001",
                title="Vacuum leak",
                description="Pressure rose above threshold",
                priority=MaintenancePriority.HIGH,
                status=MaintenanceTicketStatus.OPEN,
                reported_by_membership_id=member_id,
                updated_at=datetime.now(UTC),
            )
            m_tkt.create.return_value = created_ticket
            res = create_maintenance_ticket(
                tenant_id=tid,
                asset_id=active_asset.id,
                title="Vacuum leak",
                description="Pressure rose above threshold",
                priority=MaintenancePriority.HIGH,
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=member_id,
            )
            assert res.ticket.ticket_number == "MNT-2026-0001"
            assert res.booking_impact.impacted_count == 0
            m_aud.assert_called_once()
            m_out.assert_called_once()
            assert m_out.call_args.kwargs["event_type"] == "labops.maintenance.reported"
            assert (
                m_out.call_args.kwargs["idempotency_key"]
                == f"mnt_rep:{created_ticket.id}"
            )

        # Stale expected_updated_at on triage raises ConcurrentModificationError (409)
        now_ts = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
        stale_ts = now_ts - timedelta(minutes=5)
        tkt = MaintenanceTicket(
            id=generate_uuid7(),
            tenant_id=tid,
            asset_id=active_asset.id,
            laboratory_id=lab_id,
            ticket_number="MNT-2026-0002",
            title="Laser misalignment",
            description="Beam off axis",
            status=MaintenanceTicketStatus.OPEN,
            reported_by_membership_id=member_id,
            updated_at=now_ts,
        )
        with (
            patch("apps.labops.services.maintenance.transaction.atomic", _noop_tx),
            patch(
                "apps.labops.services.maintenance.MaintenanceTicket.objects"
            ) as m_tkt,
            patch("apps.labops.services.maintenance.Asset.objects") as m_asset,
            patch("apps.labops.services.maintenance.Laboratory.objects") as m_lab,
        ):
            m_tkt.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                tkt
            )
            m_asset.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                active_asset
            )
            _wire_maint_locks(m_tkt, m_asset, m_lab)
            with pytest.raises(ConcurrentModificationError):
                triage_maintenance_ticket(
                    tenant_id=tid,
                    ticket_id=tkt.id,
                    expected_updated_at=stale_ts,
                    scope=scope,
                    actor_user_id=uid,
                    actor_membership_id=member_id,
                )


def test_assignment_rbac_scope_and_outage_flags_pending_approved_only() -> None:
    tid = generate_uuid7()
    uid = generate_uuid7()
    mgr_id = generate_uuid7()
    tech_id = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    other_did = generate_uuid7()
    lab_id = generate_uuid7()
    now_ts = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    scope = _scope(ScopeLevel.TENANT, member_id=mgr_id)

    asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_id=lab_id,
        category_id=generate_uuid7(),
        asset_code="AST-OUT-01",
        name="XRD Analyzer",
        operational_status=AssetOperationalStatus.ACTIVE,
        qr_identifier="QR-OUT-01",
    )
    ticket = MaintenanceTicket(
        id=generate_uuid7(),
        tenant_id=tid,
        asset_id=asset.id,
        laboratory_id=lab_id,
        ticket_number="MNT-2026-0005",
        title="Detector cooling fail",
        description="Chiller alarm E4",
        status=MaintenanceTicketStatus.OPEN,
        reported_by_membership_id=mgr_id,
        updated_at=now_ts,
    )

    assert MAINTENANCE_IMPACTED_BOOKING_STATUSES == (
        BookingStatus.PENDING,
        BookingStatus.APPROVED,
    )
    assert BookingStatus.CHECKED_IN not in MAINTENANCE_IMPACTED_BOOKING_STATUSES

    tech_wrong_dept = SimpleNamespace(
        id=tech_id,
        scope_level=ScopeLevel.DEPARTMENT,
        primary_campus_id=cid,
        primary_department_id=other_did,
        scoped_campus_ids=[],
        scoped_department_ids=[str(other_did)],
    )
    tech_ok = SimpleNamespace(
        id=tech_id,
        scope_level=ScopeLevel.DEPARTMENT,
        primary_campus_id=cid,
        primary_department_id=did,
        scoped_campus_ids=[],
        scoped_department_ids=[str(did)],
    )

    with _fake_tenant_ctx(tid):
        # Out-of-scope technician blocked fail-closed
        with (
            patch("apps.labops.services.maintenance.transaction.atomic", _noop_tx),
            patch(
                "apps.labops.services.maintenance.MaintenanceTicket.objects"
            ) as m_tkt,
            patch("apps.labops.services.maintenance.Asset.objects") as m_asset,
            patch("apps.labops.services.maintenance.Laboratory.objects") as m_lab,
            patch("apps.labops.services.maintenance.Membership.objects") as m_mem,
        ):
            m_tkt.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                ticket
            )
            m_asset.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                asset
            )
            _wire_maint_locks(m_tkt, m_asset, m_lab)
            m_mem.filter.return_value.only.return_value.first.return_value = (
                tech_wrong_dept
            )
            with pytest.raises(PermissionDeniedDomainError, match="scope"):
                assign_maintenance_technician(
                    tenant_id=tid,
                    ticket_id=ticket.id,
                    technician_membership_id=tech_id,
                    expected_updated_at=now_ts,
                    scope=scope,
                    actor_user_id=uid,
                    actor_membership_id=mgr_id,
                )

        # Valid assignment with outage flag transitions asset -> UNDER_MAINTENANCE
        with (
            patch("apps.labops.services.maintenance.transaction.atomic", _noop_tx),
            patch(
                "apps.labops.services.maintenance.MaintenanceTicket.objects"
            ) as m_tkt,
            patch("apps.labops.services.maintenance.Asset.objects") as m_asset,
            patch("apps.labops.services.maintenance.Laboratory.objects") as m_lab,
            patch("apps.labops.services.maintenance.Membership.objects") as m_mem,
            patch(
                "apps.labops.services.maintenance.evaluate_membership_rbac",
                return_value=SimpleNamespace(
                    permissions=frozenset({"labops.maintenance.create"})
                ),
            ),
            patch(
                "apps.labops.services.maintenance.MaintenanceAssignment.objects"
            ) as m_asg,
            patch.object(MaintenanceTicket, "full_clean"),
            patch.object(MaintenanceTicket, "save"),
            patch.object(Asset, "full_clean"),
            patch.object(Asset, "save"),
            patch("apps.labops.services.maintenance.AssetStatusHistory.objects.create"),
            patch(
                "apps.labops.services.maintenance.flag_impacted_bookings_and_notify",
                return_value=BookingImpactSummary(
                    impacted_count=2,
                    booking_ids=(generate_uuid7(), generate_uuid7()),
                    recipient_membership_ids=(mgr_id,),
                ),
            ) as m_flag,
            patch("apps.labops.services.maintenance.AuditService.log_tenant_event"),
            patch("apps.labops.services.maintenance.OutboxService.publish") as m_out,
        ):
            m_tkt.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                ticket
            )
            m_asset.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                asset
            )
            _wire_maint_locks(m_tkt, m_asset, m_lab)
            m_mem.filter.return_value.only.return_value.first.return_value = tech_ok
            created_assign = MaintenanceAssignment(
                id=generate_uuid7(),
                tenant_id=tid,
                ticket_id=ticket.id,
                technician_membership_id=tech_id,
                assigned_by_membership_id=mgr_id,
                is_current=True,
            )
            m_asg.create.return_value = created_assign
            res = assign_maintenance_technician(
                tenant_id=tid,
                ticket_id=ticket.id,
                technician_membership_id=tech_id,
                expected_updated_at=now_ts,
                mark_asset_under_maintenance=True,
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mgr_id,
            )
            assert res.ticket.status == MaintenanceTicketStatus.ASSIGNED
            assert (
                res.asset.operational_status == AssetOperationalStatus.UNDER_MAINTENANCE
            )
            assert res.booking_impact.impacted_count == 2
            assert (
                m_flag.call_args.kwargs["impacted_statuses"]
                == MAINTENANCE_IMPACTED_BOOKING_STATUSES
            )
            published_events = [c.kwargs["event_type"] for c in m_out.call_args_list]
            assert "labops.asset.status_changed" in published_events
            assert "labops.maintenance.assigned" in published_events


def test_repair_record_validation_closure_requirements_and_restoration() -> None:
    tid = generate_uuid7()
    uid = generate_uuid7()
    mgr_id = generate_uuid7()
    tech_id = generate_uuid7()
    stranger_id = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    lab_id = generate_uuid7()
    now_ts = datetime(2026, 12, 1, 11, 0, tzinfo=UTC)
    scope = _scope(ScopeLevel.TENANT, member_id=mgr_id)

    asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_id=lab_id,
        category_id=generate_uuid7(),
        asset_code="AST-CLS-01",
        name="Chiller Unit",
        operational_status=AssetOperationalStatus.UNDER_MAINTENANCE,
        qr_identifier="QR-CLS-01",
    )
    resolved_tkt = MaintenanceTicket(
        id=generate_uuid7(),
        tenant_id=tid,
        asset_id=asset.id,
        laboratory_id=lab_id,
        ticket_number="MNT-2026-0008",
        title="Compressor trip",
        description="Tripped overload relay",
        status=MaintenanceTicketStatus.RESOLVED,
        reported_by_membership_id=tech_id,
        updated_at=now_ts,
    )

    with _fake_tenant_ctx(tid):
        # Negative paise / downtime rejected
        with pytest.raises(ValidationDomainError, match="paise"):
            add_maintenance_record(
                tenant_id=tid,
                ticket_id=resolved_tkt.id,
                work_summary="Replaced relay",
                repair_cost_paise=-10,
                scope=scope,
                caller_permissions=frozenset({"labops.maintenance.assign"}),
                actor_user_id=uid,
                actor_membership_id=mgr_id,
            )

        # Unassigned non-manager rejected when adding worklog
        with (
            patch("apps.labops.services.maintenance.transaction.atomic", _noop_tx),
            patch(
                "apps.labops.services.maintenance.MaintenanceTicket.objects"
            ) as m_tkt,
            patch("apps.labops.services.maintenance.Asset.objects") as m_asset,
            patch("apps.labops.services.maintenance.Laboratory.objects") as m_lab,
            patch(
                "apps.labops.services.maintenance.MaintenanceAssignment.objects"
            ) as m_asg,
        ):
            m_tkt.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                resolved_tkt
            )
            m_asset.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                asset
            )
            _wire_maint_locks(m_tkt, m_asset, m_lab)
            m_asg.for_tenant.return_value.filter.return_value.exists.return_value = (
                False
            )
            with pytest.raises(
                PermissionDeniedDomainError, match="assigned technician"
            ):
                add_maintenance_record(
                    tenant_id=tid,
                    ticket_id=resolved_tkt.id,
                    work_summary="Unauthorized log",
                    scope=scope,
                    caller_permissions=frozenset({"labops.maintenance.create"}),
                    actor_user_id=uid,
                    actor_membership_id=stranger_id,
                )

        # Closing without labops.maintenance.close -> 403
        with pytest.raises(PermissionDeniedDomainError, match="close"):
            close_maintenance_ticket(
                tenant_id=tid,
                ticket_id=resolved_tkt.id,
                expected_updated_at=now_ts,
                scope=scope,
                caller_permissions=frozenset({"labops.maintenance.create"}),
                actor_user_id=uid,
                actor_membership_id=tech_id,
            )

        # Closing RESOLVED ticket with 0 MaintenanceRecord rows -> 400
        with (
            patch("apps.labops.services.maintenance.transaction.atomic", _noop_tx),
            patch(
                "apps.labops.services.maintenance.MaintenanceTicket.objects"
            ) as m_tkt,
            patch("apps.labops.services.maintenance.Asset.objects") as m_asset,
            patch("apps.labops.services.maintenance.Laboratory.objects") as m_lab,
            patch(
                "apps.labops.services.maintenance.MaintenanceRecord.objects"
            ) as m_rec,
        ):
            m_tkt.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                resolved_tkt
            )
            m_asset.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                asset
            )
            _wire_maint_locks(m_tkt, m_asset, m_lab)
            m_rec.for_tenant.return_value.filter.return_value.exists.return_value = (
                False
            )
            with pytest.raises(ValidationDomainError) as exc_info:
                close_maintenance_ticket(
                    tenant_id=tid,
                    ticket_id=resolved_tkt.id,
                    expected_updated_at=now_ts,
                    scope=scope,
                    caller_permissions=frozenset({"labops.maintenance.close"}),
                    actor_user_id=uid,
                    actor_membership_id=mgr_id,
                )
            assert (
                exc_info.value.field_errors["maintenance_records"][0]["code"]
                == "MAINTENANCE_RECORD_REQUIRED"
            )

        # Closing WITH >= 1 repair record restores asset ACTIVE and enqueues event
        with (
            patch("apps.labops.services.maintenance.transaction.atomic", _noop_tx),
            patch(
                "apps.labops.services.maintenance.MaintenanceTicket.objects"
            ) as m_tkt,
            patch("apps.labops.services.maintenance.Asset.objects") as m_asset,
            patch("apps.labops.services.maintenance.Laboratory.objects") as m_lab,
            patch("apps.labops.events.Booking.objects") as m_ev_bkg,
            patch(
                "apps.labops.services.maintenance.MaintenanceRecord.objects"
            ) as m_rec,
            patch(
                "apps.labops.services.maintenance.MaintenanceAssignment.objects"
            ) as m_asg,
            patch.object(MaintenanceTicket, "full_clean"),
            patch.object(MaintenanceTicket, "save"),
            patch.object(Asset, "full_clean"),
            patch.object(Asset, "save"),
            patch("apps.labops.services.maintenance.AssetStatusHistory.objects.create"),
            patch(
                "apps.labops.services.maintenance.resolve_scoped_lab_recipients",
                return_value=[mgr_id, tech_id],
            ),
            patch("apps.labops.services.maintenance.AuditService.log_tenant_event"),
            patch("apps.labops.services.maintenance.OutboxService.publish") as m_out,
        ):
            m_ev_bkg.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by.return_value = (  # noqa: E501
                []
            )
            m_tkt.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                resolved_tkt
            )
            m_tkt.for_tenant.return_value.filter.return_value.exclude.return_value.exists.return_value = (  # noqa: E501
                False
            )
            m_asset.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                asset
            )
            _wire_maint_locks(m_tkt, m_asset, m_lab)
            m_rec.for_tenant.return_value.filter.return_value.exists.return_value = True
            m_asg.for_tenant.return_value.filter.return_value.first.return_value = None
            closed_res = close_maintenance_ticket(
                tenant_id=tid,
                ticket_id=resolved_tkt.id,
                expected_updated_at=now_ts,
                restore_asset_active=True,
                scope=scope,
                caller_permissions=frozenset({"labops.maintenance.close"}),
                actor_user_id=uid,
                actor_membership_id=mgr_id,
            )
            assert closed_res.ticket.status == MaintenanceTicketStatus.CLOSED
            assert closed_res.asset.operational_status == AssetOperationalStatus.ACTIVE
            published_events = [c.kwargs["event_type"] for c in m_out.call_args_list]
            assert "labops.asset.status_changed" in published_events
            assert "labops.maintenance.closed" in published_events


def test_attachment_and_calibration_certificate_cross_scope_idor_guards() -> None:
    tid = generate_uuid7()
    uid = generate_uuid7()
    cid = generate_uuid7()
    did_1 = generate_uuid7()
    did_2 = generate_uuid7()
    member_1 = generate_uuid7()
    member_2 = generate_uuid7()
    scope_1 = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did_1)], member_id=member_1)
    scope_2 = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did_2)], member_id=member_2)

    asset_1 = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did_1,
        laboratory_id=generate_uuid7(),
        category_id=generate_uuid7(),
        asset_code="AST-IDOR-01",
        name="FTIR Unit",
        operational_status=AssetOperationalStatus.ACTIVE,
        qr_identifier="QR-IDOR-01",
    )
    closed_tkt = MaintenanceTicket(
        id=generate_uuid7(),
        tenant_id=tid,
        asset_id=asset_1.id,
        laboratory_id=asset_1.laboratory_id,
        ticket_number="MNT-2026-0099",
        title="Closed issue",
        description="Done",
        status=MaintenanceTicketStatus.CLOSED,
        reported_by_membership_id=member_1,
    )
    frec = FileRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        module=DocumentModule.LABOPS,
        original_filename="cert.pdf",
        s3_key="labops/cert.pdf",
        mime_type="application/pdf",
        size_bytes=200,
        upload_status=FileUploadStatus.AVAILABLE,
        uploaded_by_membership_id=member_1,
    )

    with _fake_tenant_ctx(tid):
        # Closed ticket cannot receive new attachment upload URL
        with (
            patch("apps.labops.services.documents.MaintenanceTicket.objects") as m_tkt,
            patch("apps.labops.services.documents.Asset.objects") as m_ast,
        ):
            m_tkt.for_tenant.return_value.filter.return_value.first.return_value = (
                closed_tkt
            )
            m_ast.for_tenant.return_value.filter.return_value.first.return_value = (
                asset_1
            )
            with pytest.raises(InvalidStateTransitionError, match="CLOSED"):
                create_maintenance_attachment_upload_url(
                    tenant_id=tid,
                    ticket_id=closed_tkt.id,
                    original_filename="photo.png",
                    mime_type="image/png",
                    size_bytes=120,
                    scope=scope_1,
                    uploaded_by_membership_id=member_1,
                    actor_user_id=uid,
                    caller_permissions=frozenset({"labops.maintenance.close"}),
                )

        # Dept 2 blocked by authorize_labops_document_access for ticket/cert files
        with (
            patch("apps.labops.services.documents.AssetDocument.objects") as m_ad,
            patch(
                "apps.labops.services.documents.MaintenanceAttachment.objects"
            ) as m_ma,
            patch("apps.labops.services.documents.MaintenanceTicket.objects") as m_mt,
            patch("apps.labops.services.documents.Asset.objects") as m_ast,
        ):
            m_ad.for_tenant.return_value.filter.return_value.values_list.return_value = (  # noqa: E501
                []
            )
            m_ma.for_tenant.return_value.filter.return_value.values_list.return_value = [  # noqa: E501
                closed_tkt.id
            ]
            m_mt.for_tenant.return_value.filter.return_value = [closed_tkt]
            m_ast.for_tenant.return_value.filter.return_value = [asset_1]
            with pytest.raises(
                PermissionDeniedDomainError, match="maintenance attachment"
            ):
                authorize_labops_document_access(
                    DocumentAuthorizationContext(
                        tenant_id=tid,
                        module=DocumentModule.LABOPS,
                        caller_membership_id=member_2,
                        caller_scope=scope_2,
                        write=False,
                        file_record=frec,
                        caller_permissions=frozenset({"labops.maintenance.view"}),
                    )
                )

        cal_rec = CalibrationRecord(
            id=generate_uuid7(),
            tenant_id=tid,
            asset_id=asset_1.id,
            certificate_file_id=frec.id,
            calibrated_at=date(2026, 11, 1),
            next_due_date=date(2027, 11, 1),
            result=CalibrationResult.PASS,
            recorded_by_membership_id=member_1,
        )
        with (
            patch("apps.labops.services.documents.CalibrationRecord.objects") as m_cal,
            patch("apps.labops.services.documents.Asset.objects") as m_ast,
        ):
            m_cal.for_tenant.return_value.filter.return_value.first.return_value = (
                cal_rec
            )
            m_ast.for_tenant.return_value.filter.return_value.first.return_value = (
                asset_1
            )
            with pytest.raises(
                PermissionDeniedDomainError, match="calibration certificate"
            ):
                create_calibration_certificate_download_url(
                    tenant_id=tid,
                    calibration_id=cal_rec.id,
                    scope=scope_2,
                    caller_permissions=frozenset({"labops.assets.view"}),
                )

        # Missing file on calibration raises clean 404
        cal_no_file = CalibrationRecord(
            id=generate_uuid7(),
            tenant_id=tid,
            asset_id=asset_1.id,
            certificate_file_id=None,
            calibrated_at=date(2026, 11, 1),
            result=CalibrationResult.PASS,
            recorded_by_membership_id=member_1,
        )
        with (
            patch("apps.labops.services.documents.CalibrationRecord.objects") as m_cal,
            patch("apps.labops.services.documents.Asset.objects") as m_ast,
        ):
            m_cal.for_tenant.return_value.filter.return_value.first.return_value = (
                cal_no_file
            )
            m_ast.for_tenant.return_value.filter.return_value.first.return_value = (
                asset_1
            )
            with pytest.raises(ResourceNotFoundDomainError, match="certificate file"):
                create_calibration_certificate_download_url(
                    tenant_id=tid,
                    calibration_id=cal_no_file.id,
                    scope=scope_1,
                    caller_permissions=frozenset({"labops.assets.view"}),
                )

        # Attaching already-linked file on another ticket raises DuplicateResourceError
        open_tkt = MaintenanceTicket(
            id=generate_uuid7(),
            tenant_id=tid,
            asset_id=asset_1.id,
            laboratory_id=asset_1.laboratory_id,
            ticket_number="MNT-2026-0100",
            title="Open issue",
            description="Leak",
            status=MaintenanceTicketStatus.OPEN,
            reported_by_membership_id=member_1,
        )
        with (
            patch("apps.labops.services.documents.transaction.atomic", _noop_tx),
            patch("apps.labops.services.documents.MaintenanceTicket.objects") as m_mt,
            patch("apps.labops.services.documents.Asset.objects") as m_ast,
            patch("apps.labops.services.documents.FileRecord.objects") as m_fr,
            patch("apps.labops.services.documents.AssetDocument.objects") as m_ad,
            patch("apps.labops.services.documents.CalibrationRecord.objects") as m_cal,
            patch(
                "apps.labops.services.documents.MaintenanceAttachment.objects"
            ) as m_ma,
        ):
            m_mt.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                open_tkt
            )
            m_ast.for_tenant.return_value.filter.return_value.first.return_value = (
                asset_1
            )
            m_fr.for_tenant.return_value.filter.return_value.first.return_value = frec
            m_ad.for_tenant.return_value.filter.return_value.exists.return_value = False
            m_cal.for_tenant.return_value.filter.return_value.exists.return_value = (
                False
            )
            m_ma.for_tenant.return_value.filter.return_value.filter.return_value.exists.return_value = (  # noqa: E501
                False
            )
            m_ma.for_tenant.return_value.filter.return_value.exclude.return_value.exists.return_value = (  # noqa: E501
                True
            )
            with pytest.raises(
                DuplicateResourceError, match="another maintenance ticket"
            ):
                attach_maintenance_attachment(
                    tenant_id=tid,
                    ticket_id=open_tkt.id,
                    file_record_id=frec.id,
                    scope=scope_1,
                    actor_user_id=uid,
                    actor_membership_id=member_1,
                )


def test_calibration_date_validation_is_latest_locking_and_immutability() -> None:
    tid = generate_uuid7()
    uid = generate_uuid7()
    member_id = generate_uuid7()
    did = generate_uuid7()
    scope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did)], member_id=member_id)

    with _fake_tenant_ctx(tid):
        # 1. next_due_date < calibrated_at returns INVALID_DATE_RANGE
        with pytest.raises(ValidationDomainError) as exc_info:
            record_calibration(
                tenant_id=tid,
                asset_id=generate_uuid7(),
                calibrated_at=date(2026, 12, 10),
                next_due_date=date(2026, 12, 9),
                result=CalibrationResult.PASS,
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=member_id,
            )
        assert exc_info.value.error_code == "INVALID_DATE_RANGE"
        assert (
            exc_info.value.field_errors["next_due_date"][0]["code"]
            == "INVALID_DATE_RANGE"
        )

        # 2. Referenced provider cannot be deleted (409)
        prov = CalibrationProvider(id=generate_uuid7(), tenant_id=tid, name="Metrology")
        with (
            patch("apps.labops.services.calibration.transaction.atomic", _noop_tx),
            patch(
                "apps.labops.services.calibration.CalibrationProvider.objects"
            ) as m_prov,
            patch(
                "apps.labops.services.calibration.CalibrationRecord.objects"
            ) as m_rec,
        ):
            m_prov.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                prov
            )
            m_rec.for_tenant.return_value.filter.return_value.exists.return_value = True
            with pytest.raises(DuplicateResourceError, match="calibration history"):
                delete_calibration_provider(
                    tenant_id=tid,
                    provider_id=prov.id,
                    scope=scope,
                    actor_user_id=uid,
                    actor_membership_id=member_id,
                )

        # 3. CalibrationRecord + MaintenanceRecord ORM immutability enforcement
        cal_existing = CalibrationRecord(
            id=generate_uuid7(),
            tenant_id=tid,
            asset_id=generate_uuid7(),
            calibrated_at=date(2026, 11, 1),
            result=CalibrationResult.PASS,
            is_latest=True,
            recorded_by_membership_id=member_id,
        )
        cal_existing._state.adding = False
        with pytest.raises(AppendOnlyViolationError):
            cal_existing.notes = "Tampered"
            cal_existing.save(update_fields=["notes"])
        with pytest.raises(AppendOnlyViolationError):
            cal_existing.is_latest = True
            cal_existing.save(update_fields=["is_latest"])
        with pytest.raises(AppendOnlyViolationError):
            cal_existing.delete()

        # Only update(is_latest=False) on CalibrationRecordQuerySet is allowed
        with pytest.raises(AppendOnlyViolationError):
            CalibrationRecord.objects.for_tenant(tid).update(notes="Blocked")

        rec_existing = MaintenanceRecord(
            id=generate_uuid7(),
            tenant_id=tid,
            ticket_id=generate_uuid7(),
            performed_by_membership_id=member_id,
            work_summary="Fixed valve",
        )
        rec_existing._state.adding = False
        with pytest.raises(AppendOnlyViolationError):
            rec_existing.save(update_fields=["work_summary"])
        with pytest.raises(AppendOnlyViolationError):
            rec_existing.delete()

        # 4. Recording FAIL with outage transitions asset -> UNDER_MAINTENANCE & alerts
        lab_id = generate_uuid7()
        asset = Asset(
            id=generate_uuid7(),
            tenant_id=tid,
            campus_id=generate_uuid7(),
            department_id=did,
            laboratory_id=lab_id,
            category_id=generate_uuid7(),
            asset_code="AST-CAL-FAIL",
            name="Precision Balance",
            operational_status=AssetOperationalStatus.ACTIVE,
            qr_identifier="QR-CAL-FAIL",
        )
        created_cal = CalibrationRecord(
            id=generate_uuid7(),
            tenant_id=tid,
            asset_id=asset.id,
            calibrated_at=date(2026, 12, 1),
            next_due_date=date(2027, 12, 1),
            result=CalibrationResult.FAIL,
            is_latest=True,
            recorded_by_membership_id=member_id,
        )
        with (
            patch("apps.labops.services.calibration.transaction.atomic", _noop_tx),
            patch("apps.labops.services.calibration.Asset.objects") as m_asset,
            patch(
                "apps.labops.services.calibration.CalibrationRecord.objects"
            ) as m_cal,
            patch("apps.labops.services.calibration.Laboratory.objects") as m_lab,
            patch(
                "apps.labops.services.calibration.resolve_scoped_lab_recipients",
                return_value=[member_id],
            ),
            patch(
                "apps.labops.services.calibration.AuditService.log_tenant_event"
            ) as m_aud,
            patch.object(Asset, "full_clean"),
            patch.object(Asset, "save"),
            patch("apps.labops.services.calibration.AssetStatusHistory.objects.create"),
            patch(
                "apps.labops.services.calibration.flag_impacted_bookings_and_notify"
            ) as m_flag,
            patch("apps.labops.services.calibration.OutboxService.publish") as m_out,
        ):
            m_asset.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                asset
            )
            _wire_maint_locks(None, m_asset, m_lab)
            m_cal.for_tenant.return_value.filter.return_value.select_for_update.return_value.values_list.return_value = (  # noqa: E501
                []
            )
            m_cal.create.return_value = created_cal
            m_lab.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = SimpleNamespace(  # noqa: E501
                id=lab_id, incharge_membership_id=None
            )
            res = record_calibration(
                tenant_id=tid,
                asset_id=asset.id,
                calibrated_at=date(2026, 12, 1),
                next_due_date=date(2027, 12, 1),
                result=CalibrationResult.FAIL,
                mark_asset_under_maintenance=True,
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=member_id,
            )
            assert res.result == CalibrationResult.FAIL
            assert asset.operational_status == AssetOperationalStatus.UNDER_MAINTENANCE
            m_flag.assert_called_once()
            assert m_flag.call_args.kwargs["skip_already_flagged"] is True
            published_events = [c.kwargs["event_type"] for c in m_out.call_args_list]
            assert "labops.asset.status_changed" in published_events
            assert "labops.calibration.failed" in published_events
            audit_actions = [c.kwargs["action"] for c in m_aud.call_args_list]
            assert "labops.asset_status_changed" in audit_actions
            assert "labops.calibration_recorded" in audit_actions


@freeze_time("2026-12-01T08:00:00Z")
def test_daily_calibration_alert_sweep_dedup_windows_and_celery_schedule() -> None:
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    lab_id = generate_uuid7()
    mgr_id = generate_uuid7()

    a_due30 = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_id=lab_id,
        category_id=generate_uuid7(),
        asset_code="AST-30D",
        name="30d Asset",
        operational_status=AssetOperationalStatus.ACTIVE,
        qr_identifier="QR-30D",
    )
    a_due7 = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_id=lab_id,
        category_id=generate_uuid7(),
        asset_code="AST-7D",
        name="7d Asset",
        operational_status=AssetOperationalStatus.ACTIVE,
        qr_identifier="QR-7D",
    )
    a_over = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        laboratory_id=lab_id,
        category_id=generate_uuid7(),
        asset_code="AST-OVR",
        name="Overdue Asset",
        operational_status=AssetOperationalStatus.ACTIVE,
        qr_identifier="QR-OVR",
    )

    rec_30 = CalibrationRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        asset_id=a_due30.id,
        calibrated_at=date(2025, 12, 31),
        next_due_date=date(2026, 12, 31),
        is_latest=True,
    )
    rec_7 = CalibrationRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        asset_id=a_due7.id,
        calibrated_at=date(2025, 12, 8),
        next_due_date=date(2026, 12, 8),
        is_latest=True,
    )
    rec_over = CalibrationRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        asset_id=a_over.id,
        calibrated_at=date(2025, 11, 20),
        next_due_date=date(2026, 11, 28),
        is_latest=True,
    )
    rec_compliant = CalibrationRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        asset_id=a_due30.id,
        calibrated_at=date(2026, 11, 1),
        next_due_date=date(2027, 6, 1),
        is_latest=True,
    )

    @contextmanager
    def _admin_ctx():
        yield

    emitted_keys: list[str] = []

    def _enqueue(**kwargs: object) -> object:
        key = str(kwargs["idempotency_key"])
        emitted_keys.append(key)
        if len(emitted_keys) <= 3:
            return SimpleNamespace(id=generate_uuid7(), idempotency_key=key)
        raise IntegrityError("duplicate key")

    from django.db import IntegrityError

    with (
        patch("apps.labops.services.calibration.platform_admin_db_context", _admin_ctx),
        patch("apps.labops.services.calibration.Tenant.objects") as m_ten,
        patch("apps.labops.services.calibration.tenant_context", _fake_tenant_ctx),
        patch("apps.labops.services.calibration.transaction.atomic", _noop_tx),
        patch("apps.labops.services.calibration.CalibrationRecord.objects") as m_cal,
        patch("apps.labops.services.calibration.Asset.objects") as m_ast,
        patch("apps.labops.services.calibration.Laboratory.objects") as m_lab,
        patch("apps.labops.services.calibration.OutboxEvent.objects") as m_ob,
        patch(
            "apps.labops.services.calibration.resolve_scoped_lab_recipients",
            return_value=[mgr_id],
        ),
        patch(
            "apps.labops.services.calibration.OutboxService.publish",
            side_effect=_enqueue,
        ) as m_out,
    ):
        m_ten.filter.return_value.values_list.return_value = [tid]
        m_cal.for_tenant.return_value.filter.return_value.order_by.return_value = [
            rec_over,
            rec_7,
            rec_30,
            rec_compliant,
        ]
        m_ast.for_tenant.return_value.exclude.return_value.only.return_value = [
            a_over,
            a_due7,
            a_due30,
        ]
        m_ob.for_tenant.return_value.filter.return_value.exists.side_effect = [
            False,
            False,
            False,
            True,
            True,
            True,
        ]
        m_lab.for_tenant.return_value.filter.return_value.only.return_value = [
            SimpleNamespace(id=lab_id, incharge_membership_id=None)
        ]

        summary_1 = run_daily_calibration_alert_sweep()
        assert summary_1["due_soon_alerts_emitted"] == 2
        assert summary_1["overdue_alerts_emitted"] == 1
        assert summary_1["deduplicated_skipped"] == 0
        assert f"cal_over:{rec_over.id}:2026-11-28" in emitted_keys
        assert f"cal_due:{rec_7.id}:7d" in emitted_keys
        assert f"cal_due:{rec_30.id}:30d" in emitted_keys
        assert m_out.call_count == 3

        # Running a second sweep hits IntegrityError dedup on all 3 idempotency keys
        summary_2 = run_daily_calibration_alert_sweep()
        assert summary_2["due_soon_alerts_emitted"] == 0
        assert summary_2["overdue_alerts_emitted"] == 0
        assert summary_2["deduplicated_skipped"] == 3

    # Verify Celery Beat schedule & task queue routing + GOV-015 boundary
    from config.settings import base as base_settings

    assert (
        run_daily_calibration_alert_sweep_task.name
        == "labops.run_daily_calibration_alert_sweep"
    )
    assert base_settings.CELERY_TASK_ROUTES[
        "labops.run_daily_calibration_alert_sweep"
    ] == {"queue": "scheduled"}
    beat_entry = base_settings.CELERY_BEAT_SCHEDULE["labops-daily-calibration-alerts"]
    assert beat_entry["task"] == "labops.run_daily_calibration_alert_sweep"
    assert beat_entry["options"] == {"queue": "scheduled"}
    assert base_settings.LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS is False
    proposed_codes = {p.code for p in PROPOSED_PERMISSIONS_GOV_015}
    assert "labops.maintenance.view" in proposed_codes
    assert "labops.calibration.view" in proposed_codes
    # Execute Celery wrapper calls domain service
    with patch(
        "apps.labops.tasks.run_daily_calibration_alert_sweep",
        return_value={"overdue_emitted": 1},
    ) as m_sweep:
        assert run_daily_calibration_alert_sweep_task() == {"overdue_emitted": 1}
        m_sweep.assert_called_once()


def test_notification_formatter_serializers_and_view_governance_contracts() -> None:
    tid = generate_uuid7()
    tkt_id = str(generate_uuid7())
    ast_id = str(generate_uuid7())
    event_specs = [
        (
            "labops.maintenance.reported",
            {
                "ticket_id": tkt_id,
                "ticket_number": "MNT-2026-0001",
                "asset_code": "A1",
                "title": "Leak",
            },
            f"/labops/maintenance/{tkt_id}",
        ),
        (
            "labops.maintenance.assigned",
            {"ticket_id": tkt_id, "ticket_number": "MNT-2026-0001", "asset_code": "A1"},
            f"/labops/maintenance/{tkt_id}",
        ),
        (
            "labops.maintenance.status_changed",
            {
                "ticket_id": tkt_id,
                "ticket_number": "MNT-2026-0001",
                "to_status": "RESOLVED",
            },
            f"/labops/maintenance/{tkt_id}",
        ),
        (
            "labops.maintenance.closed",
            {"ticket_id": tkt_id, "ticket_number": "MNT-2026-0001", "asset_code": "A1"},
            f"/labops/maintenance/{tkt_id}",
        ),
        (
            "labops.calibration.due_soon",
            {
                "asset_id": ast_id,
                "asset_code": "A1",
                "window_days": 7,
                "next_due_date": "2026-12-08",
            },
            f"/labops/calibration?asset_id={ast_id}",
        ),
        (
            "labops.calibration.overdue",
            {"asset_id": ast_id, "asset_code": "A1", "next_due_date": "2026-11-28"},
            f"/labops/calibration?asset_id={ast_id}",
        ),
        (
            "labops.calibration.failed",
            {"asset_id": ast_id, "asset_code": "A1"},
            f"/labops/calibration?asset_id={ast_id}",
        ),
    ]
    for ev_type, payload, expected_url in event_specs:
        ev = OutboxEvent(
            id=generate_uuid7(),
            tenant_id=tid,
            event_type=ev_type,
            payload={"data": payload},
            idempotency_key=f"test:{ev_type}",
        )
        title, body, action_url, dedup = _format_event_copy(ev)
        assert title and body and dedup
        assert action_url == expected_url

    # Serializer contract guards
    cal_ser = CalibrationRecordCreateSerializer(
        data={
            "asset_id": str(generate_uuid7()),
            "calibrated_at": "2026-12-10",
            "next_due_date": "2026-12-09",
        }
    )
    with pytest.raises(LabOpsAPIError) as exc_info:
        cal_ser.is_valid(raise_exception=True)
    assert exc_info.value.error_code == "INVALID_DATE_RANGE"

    patch_ser = MaintenanceTicketPatchSerializer(
        data={
            "expected_updated_at": "2026-12-01T10:00:00Z",
            "ticket_number": "MNT-9999-9999",
        }
    )
    assert not patch_ser.is_valid()
    assert "ticket_number" in patch_ser.errors

    # CalibrationRecordDetailView allows GET/HEAD/OPTIONS only -> 405 on PATCH/DELETE
    allowed_methods = CalibrationRecordDetailView().allowed_methods
    assert "GET" in allowed_methods
    assert "PATCH" not in allowed_methods
    assert "PUT" not in allowed_methods
    assert "DELETE" not in allowed_methods

    # SubscriptionActiveWriteRequired & zero GOV-015 checks on M4.4 views
    factory = APIRequestFactory()
    for view_cls in (
        MaintenanceTicketListCreateView,
        MaintenanceTicketCloseView,
        CalibrationProviderListCreateView,
        CalibrationRecordListCreateView,
        CalibrationAlertsView,
    ):
        req = factory.post("/api/v1/labops/maintenance/", {})
        req._request = req
        view = view_cls()
        view.request = req
        perms = view.get_permissions()
        assert any(isinstance(p, SubscriptionActiveWriteRequired) for p in perms)

    # Confirm subscription expired blocks writes cleanly
    req_get = factory.get("/api/v1/labops/maintenance/")
    req_post = factory.post("/api/v1/labops/maintenance/", {})
    req_post._request = req_post
    sub_guard = SubscriptionActiveWriteRequired()
    assert sub_guard.has_permission(req_get, MaintenanceTicketListCreateView()) is True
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
        sub_guard.has_permission(req_post, MaintenanceTicketListCreateView())


def test_calibration_provider_crud_due_status_and_serializer_projections() -> None:
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    did = generate_uuid7()
    lab_id = generate_uuid7()
    dept_scope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did)], member_id=mid)
    owned_scope = _scope(ScopeLevel.OWNED_ONLY, member_id=mid)

    # Due status classification windows
    ref = date(2026, 12, 1)
    assert compute_calibration_due_status(next_due_date=None, today=ref) == (
        "NO_DUE_DATE",
        None,
    )
    assert compute_calibration_due_status(
        next_due_date=date(2026, 11, 29), today=ref
    ) == ("OVERDUE", -2)
    assert compute_calibration_due_status(
        next_due_date=date(2026, 12, 8), today=ref
    ) == ("DUE_7D", 7)
    assert compute_calibration_due_status(
        next_due_date=date(2026, 12, 20), today=ref
    ) == ("DUE_30D", 19)
    assert compute_calibration_due_status(
        next_due_date=date(2027, 2, 1), today=ref
    ) == ("COMPLIANT", 62)

    with _fake_tenant_ctx(tid):
        with pytest.raises(PermissionDeniedDomainError, match="scope"):
            create_calibration_provider(
                tenant_id=tid,
                name="Blocked Owned",
                scope=owned_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(ValidationDomainError, match="email"):
            create_calibration_provider(
                tenant_id=tid,
                name="Metrology Co",
                contact_email="not-an-email",
                scope=dept_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        prov = CalibrationProvider(
            id=generate_uuid7(),
            tenant_id=tid,
            name="Precision Cal",
            accreditation_reference="CC-100",
            is_active=True,
        )
        with (
            patch("apps.labops.services.calibration.transaction.atomic", _noop_tx),
            patch("apps.labops.services.calibration._acquire_provider_name_lock"),
            patch(
                "apps.labops.services.calibration.CalibrationProvider.objects"
            ) as m_prov,
            patch("apps.labops.services.calibration.AuditService.log_tenant_event"),
        ):
            m_prov.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = (  # noqa: E501
                False
            )
            m_prov.create.return_value = prov
            created = create_calibration_provider(
                tenant_id=tid,
                name="Precision Cal",
                accreditation_reference="CC-100",
                contact_email="cal@precision.test",
                scope=dept_scope,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert created.name == "Precision Cal"

            # Duplicate name on create rejected
            m_prov.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = (  # noqa: E501
                True
            )
            with pytest.raises(DuplicateResourceError, match="already exists"):
                create_calibration_provider(
                    tenant_id=tid,
                    name="Precision Cal",
                    scope=dept_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            # Update & unreferenced delete paths
            m_prov.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                prov
            )
            m_prov.for_tenant.return_value.filter.return_value.exclude.return_value.exists.return_value = (  # noqa: E501
                False
            )
            with (
                patch.object(CalibrationProvider, "full_clean"),
                patch.object(CalibrationProvider, "save"),
            ):
                updated = update_calibration_provider(
                    tenant_id=tid,
                    provider_id=prov.id,
                    contact_name="S. Nair",
                    is_active=False,
                    scope=dept_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                assert updated.contact_name == "S. Nair"
                assert updated.is_active is False

            empty_ser = CalibrationProviderUpdateSerializer(data={})
            assert not empty_ser.is_valid()

            with (
                patch(
                    "apps.labops.services.calibration.CalibrationRecord.objects"
                ) as m_rec,
                patch.object(CalibrationProvider, "delete") as m_del,
            ):
                m_rec.for_tenant.return_value.filter.return_value.exists.return_value = (  # noqa: E501
                    False
                )
                delete_calibration_provider(
                    tenant_id=tid,
                    provider_id=prov.id,
                    scope=dept_scope,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
                m_del.assert_called_once()

    # Model-backed Serializer projections with enriched context
    asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=generate_uuid7(),
        department_id=did,
        laboratory_id=lab_id,
        category_id=generate_uuid7(),
        asset_code="AST-SER-01",
        name="FTIR Unit",
        operational_status=AssetOperationalStatus.ACTIVE,
        qr_identifier="QR-SER-01",
    )
    lab = Laboratory(
        id=lab_id,
        tenant_id=tid,
        campus_id=asset.campus_id,
        department_id=did,
        laboratory_type_id=generate_uuid7(),
        code="LAB-1",
        name="Spectroscopy",
    )
    member = SimpleNamespace(
        id=mid,
        user=SimpleNamespace(full_name="Dr. Meera", email="meera@lab.edu"),
    )
    ticket = MaintenanceTicket(
        id=generate_uuid7(),
        tenant_id=tid,
        asset_id=asset.id,
        laboratory_id=lab_id,
        ticket_number="MNT-2026-0042",
        title="Optics alignment",
        description="Mirror zero shift",
        priority=MaintenancePriority.HIGH,
        status=MaintenanceTicketStatus.ASSIGNED,
        reported_by_membership_id=mid,
    )
    assign = MaintenanceAssignment(
        id=generate_uuid7(),
        tenant_id=tid,
        ticket_id=ticket.id,
        technician_membership_id=mid,
        assigned_by_membership_id=mid,
        is_current=True,
    )
    worklog = MaintenanceRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        ticket_id=ticket.id,
        performed_by_membership_id=mid,
        work_summary="Aligned beam",
        repair_cost_paise=12500,
        downtime_minutes=30,
    )
    tkt_data = MaintenanceTicketSerializer(
        ticket,
        context={
            "assets": {asset.id: asset},
            "labs": {lab.id: lab},
            "current_assignments": {ticket.id: assign},
            "record_stats": {
                ticket.id: {
                    "records_count": 1,
                    "total_repair_cost_paise": 12500,
                    "total_downtime_minutes": 30,
                }
            },
            "attachment_counts": {ticket.id: 2},
            "memberships": {mid: member},
        },
    ).data
    assert tkt_data["asset_code"] == "AST-SER-01"
    assert tkt_data["current_technician_name"] == "Dr. Meera"
    assert tkt_data["total_repair_cost_paise"] == 12500
    assert tkt_data["attachments_count"] == 2

    asg_data = MaintenanceAssignmentSerializer(
        assign, context={"memberships": {mid: member}}
    ).data
    assert asg_data["technician_name"] == "Dr. Meera"
    rec_data = MaintenanceRecordSerializer(
        worklog, context={"memberships": {mid: member}}
    ).data
    assert rec_data["performed_by_name"] == "Dr. Meera"

    cal = CalibrationRecord(
        id=generate_uuid7(),
        tenant_id=tid,
        asset_id=asset.id,
        provider_id=prov.id,
        calibrated_at=ref,
        next_due_date=date(2026, 12, 5),
        result=CalibrationResult.PASS,
        cost_paise=50000,
        is_latest=True,
        recorded_by_membership_id=mid,
    )
    cal_data = CalibrationRecordSerializer(
        cal,
        context={
            "assets": {asset.id: asset},
            "labs": {lab.id: lab},
            "providers": {prov.id: prov},
            "memberships": {mid: member},
            "files": {},
            "today": ref,
        },
    ).data
    assert cal_data["due_status"] == "DUE_7D"
    assert cal_data["days_until_due"] == 4
    assert cal_data["provider_name"] == "Precision Cal"


def test_maintenance_cancel_transitions_and_attachment_download_detach_units() -> None:
    tid = generate_uuid7()
    uid = generate_uuid7()
    mgr_id = generate_uuid7()
    tech_id = generate_uuid7()
    did = generate_uuid7()
    lab_id = generate_uuid7()
    scope = _scope(ScopeLevel.DEPARTMENT, dept_ids=[str(did)], member_id=mgr_id)
    now_ts = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)

    asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=generate_uuid7(),
        department_id=did,
        laboratory_id=lab_id,
        category_id=generate_uuid7(),
        asset_code="AST-TRN-01",
        name="Vacuum Pump",
        operational_status=AssetOperationalStatus.UNDER_MAINTENANCE,
        qr_identifier="QR-TRN-01",
    )
    tkt = MaintenanceTicket(
        id=generate_uuid7(),
        tenant_id=tid,
        asset_id=asset.id,
        laboratory_id=lab_id,
        ticket_number="MNT-2026-0077",
        title="Seal leak",
        description="Pressure alarm",
        priority=MaintenancePriority.MEDIUM,
        status=MaintenanceTicketStatus.ASSIGNED,
        reported_by_membership_id=tech_id,
        updated_at=now_ts,
    )

    with _fake_tenant_ctx(tid):
        # Invalid transition ASSIGNED -> RESOLVED directly blocked
        with (
            patch("apps.labops.services.maintenance.transaction.atomic", _noop_tx),
            patch(
                "apps.labops.services.maintenance.MaintenanceTicket.objects"
            ) as m_tkt,
            patch("apps.labops.services.maintenance.Asset.objects") as m_asset,
            patch("apps.labops.services.maintenance.Laboratory.objects") as m_lab,
        ):
            m_tkt.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                tkt
            )
            m_asset.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                asset
            )
            _wire_maint_locks(m_tkt, m_asset, m_lab)
            with pytest.raises(InvalidStateTransitionError, match="Cannot transition"):
                transition_maintenance_ticket(
                    tenant_id=tid,
                    ticket_id=tkt.id,
                    expected_updated_at=now_ts,
                    status_value=MaintenanceTicketStatus.RESOLVED,
                    scope=scope,
                    caller_permissions=frozenset({"labops.maintenance.assign"}),
                    actor_user_id=uid,
                    actor_membership_id=mgr_id,
                )

            # Cancel restores UNDER_MAINTENANCE asset when no other outage is open
        with (
            patch("apps.labops.services.maintenance.transaction.atomic", _noop_tx),
            patch(
                "apps.labops.services.maintenance.MaintenanceTicket.objects"
            ) as m_tkt,
            patch("apps.labops.services.maintenance.Asset.objects") as m_asset,
            patch("apps.labops.services.maintenance.Laboratory.objects") as m_lab,
            patch("apps.labops.events.Booking.objects") as m_ev_bkg,
            patch.object(MaintenanceTicket, "full_clean"),
            patch.object(MaintenanceTicket, "save"),
            patch.object(Asset, "full_clean"),
            patch.object(Asset, "save"),
            patch("apps.labops.services.maintenance.AssetStatusHistory.objects.create"),
            patch(
                "apps.labops.services.maintenance.MaintenanceAssignment.objects"
            ) as m_asg,
            patch(
                "apps.labops.services.maintenance.resolve_scoped_lab_recipients",
                return_value=[mgr_id],
            ),
            patch("apps.labops.services.maintenance.AuditService.log_tenant_event"),
            patch("apps.labops.services.maintenance.OutboxService.publish"),
        ):
            m_ev_bkg.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by.return_value = (  # noqa: E501
                []
            )
            m_tkt.for_tenant.return_value.filter.return_value.exclude.return_value.exists.return_value = (  # noqa: E501
                False
            )
            m_asset.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                asset
            )
            m_tkt.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                tkt
            )
            _wire_maint_locks(m_tkt, m_asset, m_lab)
            m_asg.for_tenant.return_value.filter.return_value.first.return_value = None
            cancelled = cancel_maintenance_ticket(
                tenant_id=tid,
                ticket_id=tkt.id,
                expected_updated_at=now_ts,
                reason="False alarm",
                restore_asset_active=True,
                scope=scope,
                caller_permissions=frozenset({"labops.maintenance.assign"}),
                actor_user_id=uid,
                actor_membership_id=mgr_id,
            )
            assert cancelled.ticket.status == MaintenanceTicketStatus.CANCELLED
            assert cancelled.asset.operational_status == AssetOperationalStatus.ACTIVE

        # Download & detach maintenance attachment + calibration upload presign
        att = MaintenanceAttachment(
            id=generate_uuid7(),
            tenant_id=tid,
            ticket_id=tkt.id,
            file_record_id=generate_uuid7(),
            caption="Invoice",
        )
        tkt_open = MaintenanceTicket(
            id=tkt.id,
            tenant_id=tid,
            asset_id=asset.id,
            laboratory_id=lab_id,
            ticket_number="MNT-2026-0077",
            title="Seal leak",
            description="Pressure alarm",
            status=MaintenanceTicketStatus.IN_PROGRESS,
            reported_by_membership_id=tech_id,
        )
        with (
            patch("apps.labops.services.documents.MaintenanceTicket.objects") as m_mt,
            patch("apps.labops.services.documents.Asset.objects") as m_ast,
            patch(
                "apps.labops.services.documents.MaintenanceAttachment.objects"
            ) as m_ma,
            patch(
                "apps.labops.services.documents.create_download_url",
                return_value=SimpleNamespace(
                    file_record=SimpleNamespace(
                        id=att.file_record_id,
                        original_filename="inv.pdf",
                        mime_type="application/pdf",
                        size_bytes=512,
                    ),
                    download_url="https://s3.test/inv.pdf",
                    expires_in=120,
                ),
            ),
        ):
            m_mt.for_tenant.return_value.filter.return_value.first.return_value = (
                tkt_open
            )
            m_ast.for_tenant.return_value.filter.return_value.first.return_value = asset
            m_ma.for_tenant.return_value.filter.return_value.first.return_value = att
            dl = create_maintenance_attachment_download_url(
                tenant_id=tid,
                ticket_id=tkt_open.id,
                attachment_id=att.id,
                scope=scope,
                caller_permissions=frozenset({"labops.assets.view"}),
            )
            assert dl.download.download_url == "https://s3.test/inv.pdf"

        with (
            patch("apps.labops.services.documents.transaction.atomic", _noop_tx),
            patch("apps.labops.services.documents.MaintenanceTicket.objects") as m_mt,
            patch("apps.labops.services.documents.Asset.objects") as m_ast,
            patch(
                "apps.labops.services.documents.MaintenanceAttachment.objects"
            ) as m_ma,
            patch("apps.labops.services.documents.AuditService.log_tenant_event"),
            patch.object(MaintenanceTicket, "save"),
            patch.object(MaintenanceAttachment, "delete") as m_att_del,
        ):
            m_mt.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                tkt_open
            )
            m_ast.for_tenant.return_value.filter.return_value.first.return_value = asset
            m_ma.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                att
            )
            detach_maintenance_attachment(
                tenant_id=tid,
                ticket_id=tkt_open.id,
                attachment_id=att.id,
                scope=scope,
                actor_user_id=uid,
                actor_membership_id=mgr_id,
            )
            m_att_del.assert_called_once()

        with (
            patch(
                "apps.labops.services.documents.get_asset_for_scope",
                return_value=asset,
            ),
            patch(
                "apps.labops.services.documents.create_presigned_upload",
                return_value=SimpleNamespace(upload_url="https://s3.test/cal"),
            ) as m_up,
        ):
            res_up = create_calibration_certificate_upload_url(
                tenant_id=tid,
                asset_id=asset.id,
                original_filename="cal.pdf",
                mime_type="application/pdf",
                size_bytes=1024,
                scope=scope,
                uploaded_by_membership_id=mgr_id,
                actor_user_id=uid,
                caller_permissions=frozenset({"labops.calibration.manage"}),
            )
            assert res_up.upload_url == "https://s3.test/cal"
            assert m_up.call_args.kwargs["resource_type"] == "calibration"


def test_m44_remediation_restoration_uploads_scope_calibration_and_alerts_units() -> (
    None
):
    from django.db import IntegrityError

    tid = generate_uuid7()
    uid = generate_uuid7()
    mgr_id = generate_uuid7()
    tech_id = generate_uuid7()
    cid = generate_uuid7()
    did_1 = generate_uuid7()
    did_2 = generate_uuid7()
    lab_id = generate_uuid7()
    now_ts = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    dept1_scope = _scope(
        ScopeLevel.DEPARTMENT,
        campus_ids=[str(cid)],
        dept_ids=[str(did_1)],
        member_id=mgr_id,
    )

    asset = Asset(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did_1,
        laboratory_id=lab_id,
        category_id=generate_uuid7(),
        asset_code="AST-REM-01",
        name="Cryostat",
        operational_status=AssetOperationalStatus.UNDER_MAINTENANCE,
        qr_identifier="QR-REM-01",
    )
    tkt_resolved = MaintenanceTicket(
        id=generate_uuid7(),
        tenant_id=tid,
        asset_id=asset.id,
        laboratory_id=lab_id,
        ticket_number="MNT-2026-0201",
        title="Cryo compressor fault",
        description="Pressure drop",
        status=MaintenanceTicketStatus.RESOLVED,
        reported_by_membership_id=tech_id,
        resolved_at=now_ts,
        updated_at=now_ts,
    )

    with _fake_tenant_ctx(tid):
        # 1. Priority 2: Sibling non-terminal ticket blocks restoration on close
        with (
            patch("apps.labops.services.maintenance.transaction.atomic", _noop_tx),
            patch(
                "apps.labops.services.maintenance.MaintenanceTicket.objects"
            ) as m_tkt,
            patch("apps.labops.services.maintenance.Asset.objects") as m_asset,
            patch("apps.labops.services.maintenance.Laboratory.objects") as m_lab,
            patch(
                "apps.labops.services.maintenance.MaintenanceRecord.objects"
            ) as m_rec,
            patch(
                "apps.labops.services.maintenance.MaintenanceAssignment.objects"
            ) as m_asg,
            patch.object(MaintenanceTicket, "save"),
            patch.object(Asset, "save") as m_asset_save,
            patch("apps.labops.services.maintenance.AuditService.log_tenant_event"),
            patch("apps.labops.services.maintenance.OutboxService.publish"),
        ):
            m_tkt.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                tkt_resolved
            )
            m_tkt.for_tenant.return_value.filter.return_value.exclude.return_value.exists.return_value = (  # noqa: E501
                True
            )
            m_asset.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                asset
            )
            _wire_maint_locks(m_tkt, m_asset, m_lab)
            m_rec.for_tenant.return_value.filter.return_value.exists.return_value = True
            m_asg.for_tenant.return_value.filter.return_value.first.return_value = None
            res_blocked = close_maintenance_ticket(
                tenant_id=tid,
                ticket_id=tkt_resolved.id,
                expected_updated_at=now_ts,
                restore_asset_active=True,
                scope=dept1_scope,
                caller_permissions=frozenset({"labops.maintenance.close"}),
                actor_user_id=uid,
                actor_membership_id=mgr_id,
            )
            assert res_blocked.ticket.status == MaintenanceTicketStatus.CLOSED
            assert (
                res_blocked.asset.operational_status
                == AssetOperationalStatus.UNDER_MAINTENANCE
            )
            m_asset_save.assert_not_called()

        # 2. Priority 7: Reopening RESOLVED -> IN_PROGRESS clears resolved_at
        tkt_reopen = MaintenanceTicket(
            id=generate_uuid7(),
            tenant_id=tid,
            asset_id=asset.id,
            laboratory_id=lab_id,
            ticket_number="MNT-2026-0202",
            title="Reopen test",
            description="Leak returned",
            status=MaintenanceTicketStatus.RESOLVED,
            reported_by_membership_id=tech_id,
            resolved_at=now_ts,
            updated_at=now_ts,
        )
        with (
            patch("apps.labops.services.maintenance.transaction.atomic", _noop_tx),
            patch(
                "apps.labops.services.maintenance.MaintenanceTicket.objects"
            ) as m_tkt,
            patch("apps.labops.services.maintenance.Asset.objects") as m_asset,
            patch("apps.labops.services.maintenance.Laboratory.objects") as m_lab,
            patch(
                "apps.labops.services.maintenance.resolve_scoped_lab_recipients",
                return_value=[mgr_id],
            ),
            patch.object(MaintenanceTicket, "full_clean"),
            patch.object(MaintenanceTicket, "save"),
            patch("apps.labops.services.maintenance.AuditService.log_tenant_event"),
            patch("apps.labops.services.maintenance.OutboxService.publish"),
        ):
            m_tkt.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                tkt_reopen
            )
            m_asset.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                asset
            )
            _wire_maint_locks(m_tkt, m_asset, m_lab)
            reopened = transition_maintenance_ticket(
                tenant_id=tid,
                ticket_id=tkt_reopen.id,
                expected_updated_at=now_ts,
                status_value=MaintenanceTicketStatus.IN_PROGRESS,
                scope=dept1_scope,
                caller_permissions=frozenset({"labops.maintenance.assign"}),
                actor_user_id=uid,
                actor_membership_id=mgr_id,
            )
            assert reopened.ticket.status == MaintenanceTicketStatus.IN_PROGRESS
            assert reopened.ticket.resolved_at is None

        # 3. Priority 7: Assign tech via secondary scoped_department_ids
        tkt_open = MaintenanceTicket(
            id=generate_uuid7(),
            tenant_id=tid,
            asset_id=asset.id,
            laboratory_id=lab_id,
            ticket_number="MNT-2026-0203",
            title="Secondary dept assign",
            description="Valve fault",
            status=MaintenanceTicketStatus.OPEN,
            reported_by_membership_id=mgr_id,
            updated_at=now_ts,
        )
        multi_dept_tech = SimpleNamespace(
            id=tech_id,
            scope_level=ScopeLevel.DEPARTMENT,
            primary_campus_id=cid,
            primary_department_id=did_2,
            scoped_campus_ids=[str(cid)],
            scoped_department_ids=[str(did_2), str(did_1)],
        )
        owned_stranger = SimpleNamespace(
            id=generate_uuid7(),
            scope_level=ScopeLevel.OWNED_ONLY,
            primary_campus_id=cid,
            primary_department_id=did_2,
            scoped_campus_ids=[],
            scoped_department_ids=[],
        )
        with (
            patch("apps.labops.services.maintenance.transaction.atomic", _noop_tx),
            patch(
                "apps.labops.services.maintenance.MaintenanceTicket.objects"
            ) as m_tkt,
            patch("apps.labops.services.maintenance.Asset.objects") as m_asset,
            patch("apps.labops.services.maintenance.Laboratory.objects") as m_lab,
            patch("apps.labops.services.maintenance.Membership.objects") as m_mem,
            patch(
                "apps.labops.services.maintenance.evaluate_membership_rbac",
                return_value=SimpleNamespace(
                    permissions=frozenset({"labops.maintenance.create"})
                ),
            ),
            patch(
                "apps.labops.services.maintenance.MaintenanceAssignment.objects"
            ) as m_asg,
            patch.object(MaintenanceTicket, "save"),
            patch("apps.labops.services.maintenance.AuditService.log_tenant_event"),
            patch("apps.labops.services.maintenance.OutboxService.publish"),
        ):
            m_tkt.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                tkt_open
            )
            m_asset.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                asset
            )
            _wire_maint_locks(m_tkt, m_asset, m_lab)
            m_mem.filter.return_value.only.return_value.first.return_value = (
                multi_dept_tech
            )
            m_asg.create.return_value = MaintenanceAssignment(
                id=generate_uuid7(),
                tenant_id=tid,
                ticket_id=tkt_open.id,
                technician_membership_id=tech_id,
                assigned_by_membership_id=mgr_id,
                is_current=True,
            )
            res_multi = assign_maintenance_technician(
                tenant_id=tid,
                ticket_id=tkt_open.id,
                technician_membership_id=tech_id,
                expected_updated_at=now_ts,
                scope=dept1_scope,
                actor_user_id=uid,
                actor_membership_id=mgr_id,
            )
            assert res_multi.ticket.status == MaintenanceTicketStatus.ASSIGNED

            # OWNED_ONLY non-owner is blocked even under TENANT caller scope
            m_mem.filter.return_value.only.return_value.first.return_value = (
                owned_stranger
            )
            with pytest.raises(PermissionDeniedDomainError, match="scope"):
                assign_maintenance_technician(
                    tenant_id=tid,
                    ticket_id=tkt_open.id,
                    technician_membership_id=owned_stranger.id,
                    expected_updated_at=now_ts,
                    scope=_scope(ScopeLevel.TENANT, member_id=mgr_id),
                    actor_user_id=uid,
                    actor_membership_id=mgr_id,
                )

        # 4. Priority 3: .assign and .close users can presign & confirm LabOps documents
        factory = APIRequestFactory()
        s3_mock = MagicMock()
        s3_mock.generate_presigned_url.return_value = "https://s3.test/upload"
        for perm_code in ("labops.maintenance.assign", "labops.maintenance.close"):
            req = factory.post(
                "/api/v1/documents/upload-url/",
                {
                    "original_filename": "evidence.webp",
                    "mime_type": "image/webp",
                    "size_bytes": 120,
                    "module": "labops",
                    "resource_type": "maintenance",
                    "resource_id": str(tkt_reopen.id),
                },
                format="json",
            )
            req._request = req  # type: ignore[attr-defined]
            req.labops_tenant_context = VerifiedRequestTenantContext(  # type: ignore[attr-defined]
                user=SimpleNamespace(id=uid),
                tenant_id=tid,
                membership=SimpleNamespace(id=mgr_id),
            )
            req.labops_rbac = SimpleNamespace(permissions=frozenset({perm_code}))  # type: ignore[attr-defined]
            req.labops_scope = dept1_scope  # type: ignore[attr-defined]
            with (
                patch(
                    "apps.documents.views.get_verified_request_context",
                    return_value=req.labops_tenant_context,
                ),
                patch(
                    "apps.permissions.evaluator.TenantWorkspaceMemberRequired.has_permission",
                    return_value=True,
                ),
                patch(
                    "apps.documents.views._assert_document_upload_subscription_active"
                ),
                patch("apps.documents.views.enforce_rate_limit"),
                patch(
                    "apps.documents.services.get_object_storage_config",
                    return_value=SimpleNamespace(is_configured=True, bucket_name="bkt"),
                ),
                patch("apps.documents.services.create_s3_client", return_value=s3_mock),
                patch("apps.documents.services.assert_entitlement_quota"),
                patch("apps.documents.services.transaction.atomic", _noop_tx),
                patch("apps.documents.services.FileRecord.objects.create") as m_fcreate,
                patch("apps.documents.services.AuditService.log_tenant_event"),
                patch(
                    "apps.labops.services.documents.MaintenanceTicket.objects"
                ) as m_mt,
                patch("apps.labops.services.documents.Asset.objects") as m_ast,
            ):
                m_fcreate.return_value = FileRecord(
                    id=generate_uuid7(),
                    tenant_id=tid,
                    module=DocumentModule.LABOPS,
                    original_filename="evidence.webp",
                    s3_key="k",
                    mime_type="image/webp",
                    size_bytes=120,
                )
                m_mt.for_tenant.return_value.filter.return_value.first.return_value = (
                    tkt_reopen
                )
                m_ast.for_tenant.return_value.filter.return_value.first.return_value = (
                    asset
                )
                resp = DocumentUploadUrlView.as_view()(req)
                assert resp.status_code == 201

            pending = FileRecord(
                id=generate_uuid7(),
                tenant_id=tid,
                module=DocumentModule.LABOPS,
                original_filename="evidence.png",
                s3_key="k",
                mime_type="image/png",
                size_bytes=64,
                upload_status=FileUploadStatus.PENDING_UPLOAD,
                uploaded_by_membership_id=mgr_id,
            )
            s3_mock.head_object.return_value = {"ContentLength": 16, "ETag": "e1"}
            s3_mock.get_object.return_value = {
                "ETag": "e1",
                "Body": MagicMock(
                    read=MagicMock(side_effect=[b"\x89PNG\r\n\x1a\n12345678", b""]),
                    close=MagicMock(),
                ),
            }
            with (
                patch(
                    "apps.documents.services.resolve_subscription_state",
                    return_value=None,
                ),
                patch(
                    "apps.documents.services.get_object_storage_config",
                    return_value=SimpleNamespace(is_configured=True, bucket_name="bkt"),
                ),
                patch("apps.documents.services.create_s3_client", return_value=s3_mock),
                patch("apps.documents.services.transaction.atomic", _noop_tx),
                patch("apps.documents.services.FileRecord.objects") as m_fr,
                patch("apps.documents.services.AuditService.log_tenant_event"),
            ):
                m_fr.filter.return_value.first.return_value = pending
                m_fr.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
                    pending
                )
                with patch.object(FileRecord, "save"):
                    confirmed = confirm_uploaded_document(
                        tenant_id=tid,
                        file_record_id=pending.id,
                        caller_membership_id=mgr_id,
                        caller_permissions=frozenset({perm_code}),
                        actor_user_id=uid,
                    )
                assert confirmed.upload_status == FileUploadStatus.AVAILABLE

        # 5. Priority 4: Accepted vs rejected extensions (ALLOWED_FILE_POLICIES)
        with (
            patch("apps.labops.services.documents.MaintenanceTicket.objects") as m_mt,
            patch("apps.labops.services.documents.Asset.objects") as m_ast,
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=SimpleNamespace(is_configured=True, bucket_name="bkt"),
            ),
            patch("apps.documents.services.create_s3_client", return_value=s3_mock),
            patch("apps.documents.services.assert_entitlement_quota"),
            patch("apps.documents.services.transaction.atomic", _noop_tx),
            patch("apps.documents.services.FileRecord.objects.create") as m_fcreate,
            patch("apps.documents.services.AuditService.log_tenant_event"),
        ):
            m_mt.for_tenant.return_value.filter.return_value.first.return_value = (
                tkt_reopen
            )
            m_ast.for_tenant.return_value.filter.return_value.first.return_value = asset
            for fname, mime in (
                ("scan.pdf", "application/pdf"),
                ("photo.webp", "image/webp"),
                ("log.csv", "text/csv"),
            ):
                m_fcreate.return_value = FileRecord(
                    id=generate_uuid7(),
                    tenant_id=tid,
                    module=DocumentModule.LABOPS,
                    original_filename=fname,
                    s3_key=fname,
                    mime_type=mime,
                    size_bytes=50,
                )
                up = create_maintenance_attachment_upload_url(
                    tenant_id=tid,
                    ticket_id=tkt_reopen.id,
                    original_filename=fname,
                    mime_type=mime,
                    size_bytes=50,
                    scope=dept1_scope,
                    uploaded_by_membership_id=mgr_id,
                    actor_user_id=uid,
                    caller_permissions=frozenset({"labops.maintenance.close"}),
                )
                assert up.file_record.original_filename == fname
            for bad_name, bad_mime in (
                ("notes.txt", "text/plain"),
                ("bad.svg", "image/svg+xml"),
                ("payload.exe", "application/octet-stream"),
                ("bundle.zip", "application/zip"),
            ):
                with pytest.raises(UnsupportedFileTypeError):
                    create_maintenance_attachment_upload_url(
                        tenant_id=tid,
                        ticket_id=tkt_reopen.id,
                        original_filename=bad_name,
                        mime_type=bad_mime,
                        size_bytes=50,
                        scope=dept1_scope,
                        uploaded_by_membership_id=mgr_id,
                        actor_user_id=uid,
                        caller_permissions=frozenset({"labops.maintenance.close"}),
                    )

        # 6. Priority 5: skip_already_flagged skips previously flagged bookings
        already_flagged = SimpleNamespace(
            id=generate_uuid7(),
            status=BookingStatus.APPROVED,
            impact_flagged=True,
            requested_by_membership_id=tech_id,
            save=MagicMock(),
        )
        with (
            patch("apps.labops.events.Booking.objects") as m_bkg,
            patch("apps.labops.events.OutboxService.publish") as m_pub,
        ):
            m_bkg.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by.return_value = [  # noqa: E501
                already_flagged
            ]
            summary_dedup = flag_impacted_bookings_and_notify(
                tenant_id=tid,
                resource_type="asset",
                resource_id=asset.id,
                resource_code=asset.asset_code,
                resource_name=asset.name,
                impact_reason="ASSET_UNDER_MAINTENANCE",
                actor_user_id=uid,
                actor_membership_id=mgr_id,
                asset_ids=[asset.id],
                impacted_statuses=MAINTENANCE_IMPACTED_BOOKING_STATUSES,
                idempotency_key="dedup-key",
                skip_already_flagged=True,
            )
            assert summary_dedup.impacted_count == 0
            m_pub.assert_not_called()

        # Priority 5: Provider advisory lock & IntegrityError -> DuplicateResourceError
        m_conn = MagicMock()
        m_conn.vendor = "postgresql"
        m_cursor = MagicMock()
        m_conn.cursor.return_value.__enter__.return_value = m_cursor
        with patch.dict(
            "apps.labops.services.calibration.connections", {"default": m_conn}
        ):
            _acquire_provider_name_lock(tenant_id=tid, normalized_name="raced lab")
            m_cursor.execute.assert_called_once()
            assert "pg_advisory_xact_lock" in m_cursor.execute.call_args[0][0]

        with (
            patch("apps.labops.services.calibration.transaction.atomic", _noop_tx),
            patch("apps.labops.services.calibration._acquire_provider_name_lock"),
            patch(
                "apps.labops.services.calibration.CalibrationProvider.objects"
            ) as m_prov,
        ):
            m_prov.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value = (  # noqa: E501
                False
            )
            m_prov.create.side_effect = IntegrityError("dup")
            with pytest.raises(DuplicateResourceError, match="already exists"):
                create_calibration_provider(
                    tenant_id=tid,
                    name="Raced Lab",
                    scope=dept1_scope,
                    actor_user_id=uid,
                    actor_membership_id=mgr_id,
                )

        # 7. Priority 6: list_calibration_alerts forwards asset_id filter cleanly
        with patch(
            "apps.labops.selectors.list_calibration_records",
            return_value=MagicMock(filter=MagicMock(return_value=[])),
        ) as m_lcr:
            alerts_res = list_calibration_alerts(
                tenant_id=tid,
                scope=dept1_scope,
                asset_id=asset.id,
            )
            assert alerts_res["total_alerts"] == 0
            assert m_lcr.call_args.kwargs["asset_id"] == asset.id


def test_m44_rbac_per_permission_deny_semantics_units() -> None:
    """Verify per-(member, permission) override resolution matches evaluator."""
    tid = generate_uuid7()
    c1 = generate_uuid7()
    d1 = generate_uuid7()
    lab_id = generate_uuid7()
    role_split_id = generate_uuid7()
    role_create_id = generate_uuid7()
    role_view_id = generate_uuid7()

    def _member(name: str, email: str) -> SimpleNamespace:
        return SimpleNamespace(
            id=generate_uuid7(),
            tenant_id=tid,
            user_id=generate_uuid7(),
            scope_level=ScopeLevel.DEPARTMENT,
            primary_campus_id=c1,
            primary_department_id=d1,
            scoped_campus_ids=[str(c1)],
            scoped_department_ids=[str(d1)],
            status="ACTIVE",
            permission_version=1,
            user=SimpleNamespace(full_name=name, email=email, status="ACTIVE"),
        )

    m_split = _member("Split Tech", "split@lab.test")
    m_all_denied = _member("Denied Tech", "denied@lab.test")
    m_no_perm = _member("Viewer Only", "viewer@lab.test")
    m_grant_and_deny = _member("Conflict Tech", "conflict@lab.test")
    members = [m_split, m_all_denied, m_no_perm, m_grant_and_deny]

    def _mock_rp_filter(**kwargs: object) -> MagicMock:
        codes = set(kwargs.get("permission__code__in", ()))  # type: ignore[arg-type]
        pairs = [
            (rid, perm)
            for rid, perms in (
                (
                    role_split_id,
                    ("labops.maintenance.create", "labops.maintenance.assign"),
                ),
                (role_create_id, ("labops.maintenance.create",)),
            )
            for perm in perms
            if perm in codes
        ]
        qs = MagicMock()
        qs.values_list.return_value = pairs
        return qs

    def _mock_mr_filter(**kwargs: object) -> MagicMock:
        role_ids = set(kwargs.get("role_id__in", ()))  # type: ignore[arg-type]
        pairs = [
            (mid, rid)
            for mid, rid in (
                (m_split.id, role_split_id),
                (m_all_denied.id, role_create_id),
                (m_no_perm.id, role_view_id),
            )
            if rid in role_ids
        ]
        qs = MagicMock()
        qs.values_list.return_value = pairs
        return qs

    def _mock_mp_filter(**kwargs: object) -> MagicMock:
        codes = set(kwargs.get("permission__code__in", ()))  # type: ignore[arg-type]
        eff = kwargs.get("effect")
        if eff == PermissionOverrideEffect.GRANT:
            pairs = [
                (mid, perm)
                for mid, perm in ((m_grant_and_deny.id, "labops.maintenance.close"),)
                if perm in codes
            ]
        elif eff == PermissionOverrideEffect.DENY:
            pairs = [
                (mid, perm)
                for mid, perm in (
                    (m_split.id, "labops.maintenance.assign"),
                    (m_all_denied.id, "labops.maintenance.create"),
                    (m_grant_and_deny.id, "labops.maintenance.close"),
                )
                if perm in codes
            ]
        else:
            pairs = []
        qs = MagicMock()
        qs.values_list.return_value = pairs
        return qs

    with (
        patch("apps.labops.selectors.Role.objects.filter") as m_role,
        patch(
            "apps.labops.selectors.RolePermission.objects.filter",
            side_effect=_mock_rp_filter,
        ),
        patch(
            "apps.labops.selectors.MembershipRole.objects.filter",
            side_effect=_mock_mr_filter,
        ),
        patch(
            "apps.labops.selectors.MembershipPermission.objects.filter",
            side_effect=_mock_mp_filter,
        ),
    ):
        m_role.return_value.values_list.return_value = [
            role_split_id,
            role_create_id,
            role_view_id,
        ]
        member_ids = {m.id for m in members}

        # 1. One permitted + one denied perm: m_split keeps .create so stays matched
        matched_exec = resolve_members_with_any_permission(
            tenant_id=tid,
            membership_ids=member_ids,
            permission_codes=MAINTENANCE_EXECUTION_PERMISSIONS,
        )
        assert matched_exec == {m_split.id}

        # 2. Explicit denial for the single required perm excludes m_split too
        matched_assign_only = resolve_members_with_any_permission(
            tenant_id=tid,
            membership_ids=member_ids,
            permission_codes=("labops.maintenance.assign",),
        )
        assert matched_assign_only == set()

        # 3. Technician selector & recipient resolver respect per-code semantics
        asset = Asset(
            id=generate_uuid7(),
            tenant_id=tid,
            campus_id=c1,
            department_id=d1,
            laboratory_id=lab_id,
            category_id=generate_uuid7(),
            asset_code="AST-RBAC-1",
            name="Centrifuge",
            operational_status=AssetOperationalStatus.ACTIVE,
        )
        scope = ScopeResolver(m_split)  # type: ignore[arg-type]
        with (
            _fake_tenant_ctx(tid),
            patch("apps.labops.selectors.get_asset_for_scope", return_value=asset),
            patch("apps.labops.selectors.Membership.objects") as m_mem,
        ):
            m_mem.filter.return_value.select_related.return_value = members
            m_mem.filter.return_value.only.return_value = members
            techs = list_scoped_maintenance_technicians(
                tenant_id=tid, scope=scope, asset_id=asset.id
            )
            assert [row["membership_id"] for row in techs] == [m_split.id]

            recips_split = resolve_scoped_lab_recipients(
                tenant_id=tid,
                campus_id=c1,
                department_id=d1,
                permission_codes=(
                    "labops.maintenance.create",
                    "labops.maintenance.assign",
                ),
            )
            assert recips_split == [m_split.id]

            recips_assign_only = resolve_scoped_lab_recipients(
                tenant_id=tid,
                campus_id=c1,
                department_id=d1,
                permission_codes=("labops.maintenance.assign",),
            )
            assert recips_assign_only == []

    # 4. Canonical evaluator + service guards: split permitted succeeds; none/close fail
    with (
        patch("apps.permissions.evaluator.cache.get", return_value=None),
        patch("apps.permissions.evaluator.cache.set"),
        patch("apps.permissions.evaluator.MembershipRole.objects.filter") as m_ev_mr,
        patch("apps.permissions.evaluator.Role.objects.filter") as m_ev_r,
        patch("apps.permissions.models.RolePermission.objects.filter") as m_ev_rp,
        patch(
            "apps.permissions.evaluator.MembershipPermission.objects.filter"
        ) as m_ev_mp,
    ):
        m_ev_mr.return_value.values_list.return_value = [role_split_id]
        m_ev_r.return_value = [
            SimpleNamespace(id=role_split_id, slug="lab_tech", is_active=True)
        ]
        m_ev_rp.return_value.values_list.return_value = [
            "labops.maintenance.create",
            "labops.maintenance.assign",
        ]
        m_ev_mp.return_value.select_related.return_value = [
            SimpleNamespace(
                permission=SimpleNamespace(code="labops.maintenance.assign"),
                effect=PermissionOverrideEffect.DENY,
            ),
            SimpleNamespace(
                permission=SimpleNamespace(code="labops.maintenance.close"),
                effect=PermissionOverrideEffect.DENY,
            ),
        ]
        evaluated = evaluate_membership_rbac(m_split)  # type: ignore[arg-type]
        assert evaluated.permissions == frozenset({"labops.maintenance.create"})

    now_ts = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    ticket_open = MaintenanceTicket(
        id=generate_uuid7(),
        tenant_id=tid,
        asset_id=asset.id,
        laboratory_id=lab_id,
        ticket_number="MNT-2026-0301",
        title="Calibration drift",
        description="Needs sensor swap",
        status=MaintenanceTicketStatus.OPEN,
        reported_by_membership_id=m_no_perm.id,
        created_at=now_ts,
        updated_at=now_ts,
    )
    ticket_resolved = MaintenanceTicket(
        id=generate_uuid7(),
        tenant_id=tid,
        asset_id=asset.id,
        laboratory_id=lab_id,
        ticket_number="MNT-2026-0302",
        title="Ready for signoff",
        description="Replaced seal",
        status=MaintenanceTicketStatus.RESOLVED,
        reported_by_membership_id=m_split.id,
        created_at=now_ts,
        updated_at=now_ts,
    )

    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.services.maintenance.transaction.atomic", _noop_tx),
        patch("apps.labops.services.maintenance.MaintenanceTicket.objects") as m_tkt,
        patch("apps.labops.services.maintenance.Asset.objects") as m_ast,
        patch("apps.labops.services.maintenance.Laboratory.objects") as m_lab,
        patch("apps.labops.services.maintenance.Membership.objects") as m_mem,
        patch(
            "apps.labops.services.maintenance.MaintenanceAssignment.objects"
        ) as m_asg,
        patch("apps.labops.services.maintenance.AuditService.log_tenant_event"),
        patch("apps.labops.services.maintenance.OutboxService.publish"),
        patch(
            "apps.labops.services.maintenance.resolve_scoped_lab_recipients",
            return_value=[m_split.id],
        ),
        patch.object(MaintenanceTicket, "save"),
    ):
        m_tkt.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            ticket_open
        )
        m_ast.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            asset
        )
        _wire_maint_locks(m_tkt, m_ast, m_lab)
        m_mem.filter.return_value.only.return_value.first.return_value = m_split
        with patch(
            "apps.labops.services.maintenance.evaluate_membership_rbac",
            return_value=SimpleNamespace(
                permissions=frozenset({"labops.maintenance.create"})
            ),
        ):
            assigned = assign_maintenance_technician(
                tenant_id=tid,
                ticket_id=ticket_open.id,
                technician_membership_id=m_split.id,
                expected_updated_at=now_ts,
                scope=ScopeResolver(m_split),  # type: ignore[arg-type]
                actor_user_id=generate_uuid7(),
                actor_membership_id=m_split.id,
            )
            assert assigned.ticket.status == MaintenanceTicketStatus.ASSIGNED
            m_asg.create.assert_called_once()

        # Technician with zero effective maintenance perms is rejected
        m_mem.filter.return_value.only.return_value.first.return_value = m_no_perm
        ticket_open.status = MaintenanceTicketStatus.OPEN
        with (
            patch(
                "apps.labops.services.maintenance.evaluate_membership_rbac",
                return_value=SimpleNamespace(
                    permissions=frozenset({"labops.assets.view"})
                ),
            ),
            pytest.raises(ValidationDomainError, match="execution permissions"),
        ):
            assign_maintenance_technician(
                tenant_id=tid,
                ticket_id=ticket_open.id,
                technician_membership_id=m_no_perm.id,
                expected_updated_at=now_ts,
                scope=ScopeResolver(m_split),  # type: ignore[arg-type]
                actor_user_id=generate_uuid7(),
                actor_membership_id=m_split.id,
            )

        # Explicit denial of required permission (.close) blocks despite .create
        m_tkt.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
            ticket_resolved
        )
        with pytest.raises(PermissionDeniedDomainError, match="maintenance.close"):
            close_maintenance_ticket(
                tenant_id=tid,
                ticket_id=ticket_resolved.id,
                expected_updated_at=now_ts,
                scope=ScopeResolver(m_split),  # type: ignore[arg-type]
                caller_permissions=frozenset({"labops.maintenance.create"}),
                actor_user_id=generate_uuid7(),
                actor_membership_id=m_split.id,
            )


def test_m44_qr_url_normalization_resolution_and_extraction() -> None:
    """Cover controlled QR URL construction, validation, and code extraction."""
    assert normalize_qr_base_url(None) is None
    assert normalize_qr_base_url("   ") is None
    assert normalize_qr_base_url("ftp://lab.example.com") is None
    assert normalize_qr_base_url("/relative/path") is None
    assert normalize_qr_base_url("https://user:pass@lab.example.com") is None
    assert normalize_qr_base_url("https://user@lab.example.com") is None
    assert normalize_qr_base_url("https://lab.example.com/app;param=1") is None
    assert normalize_qr_base_url("https://lab.example.com/app?x=1") is None
    assert normalize_qr_base_url("https://lab.example.com/app#frag") is None
    with patch("apps.labops.qr.urlparse", side_effect=ValueError("invalid IPv6 URL")):
        assert normalize_qr_base_url("http://[::1") is None
    assert (
        normalize_qr_base_url(" HTTPS://LabOps.Example.COM/portal/// ")
        == "https://LabOps.Example.COM/portal"
    )

    with override_settings(
        LABOPS_STRICT_ENV_VALIDATION=False,
        LABOPS_PUBLIC_APP_URL="https://qr.example.com/",
        FRONTEND_ORIGIN="https://fe.example.com",
    ):
        assert resolve_controlled_qr_base_url() == "https://qr.example.com"
        assert build_asset_qr_url("") == ""
        assert build_asset_qr_url("  ") == ""
        assert build_asset_qr_url("LAB 01/A") == "https://qr.example.com/q/LAB%2001%2FA"

    with override_settings(
        LABOPS_STRICT_ENV_VALIDATION=False,
        LABOPS_PUBLIC_APP_URL="https://user:secret@bad.example.com",
        FRONTEND_ORIGIN="https://fe.example.com/sub/",
    ):
        assert resolve_controlled_qr_base_url() == "https://fe.example.com/sub"

    with override_settings(
        LABOPS_STRICT_ENV_VALIDATION=False,
        LABOPS_PUBLIC_APP_URL="",
        FRONTEND_ORIGIN="",
    ):
        assert resolve_controlled_qr_base_url() == "http://localhost:3000"

    with (
        override_settings(
            LABOPS_STRICT_ENV_VALIDATION=True,
            LABOPS_PUBLIC_APP_URL="https://bad.example.com?q=1",
            FRONTEND_ORIGIN="https://fe.example.com",
        ),
        pytest.raises(ImproperlyConfigured, match="LABOPS_PUBLIC_APP_URL"),
    ):
        resolve_controlled_qr_base_url()

    with (
        override_settings(
            LABOPS_STRICT_ENV_VALIDATION=True,
            LABOPS_PUBLIC_APP_URL="",
            FRONTEND_ORIGIN="",
        ),
        pytest.raises(ImproperlyConfigured, match="must be configured"),
    ):
        resolve_controlled_qr_base_url()

    assert extract_qr_lookup_code("") == ""
    assert extract_qr_lookup_code("   ") == ""
    assert extract_qr_lookup_code("/q/AST-01/details?v=1") == "AST-01"
    assert extract_qr_lookup_code("https://qr.example.com/q/AST%2002/") == "AST 02"
    assert extract_qr_lookup_code("/tenant/q/AST-03") == "AST-03"
    assert extract_qr_lookup_code("/assets/AST-04") == "/assets/AST-04"
    assert extract_qr_lookup_code("RAW-ASSET-CODE") == "RAW-ASSET-CODE"


def test_m44_lock_hierarchy_edge_and_concurrent_retry_paths() -> None:
    """Cover lock helper ordering, empty inputs, missing rows, and retry bounds."""
    tid = generate_uuid7()
    lab_id = generate_uuid7()
    lab2_id = generate_uuid7()
    ast_id = generate_uuid7()
    tkt_id = generate_uuid7()

    assert lock_laboratories_in_order(tenant_id=tid, laboratory_ids=[]) == {}
    assert lock_laboratories_in_order(tenant_id=tid, laboratory_ids=[None]) == {}

    lab_obj = SimpleNamespace(id=lab_id)
    ast_snap = SimpleNamespace(id=ast_id, laboratory_id=lab_id)
    ast_moved = SimpleNamespace(id=ast_id, laboratory_id=lab2_id)
    tkt_snap = SimpleNamespace(id=tkt_id, asset_id=ast_id, laboratory_id=lab_id)

    m_lab_mgr = MagicMock()
    m_ast_mgr = MagicMock()
    m_tkt_mgr = MagicMock()

    # lock_asset_hierarchy: missing snapshot -> 404
    m_ast_mgr.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = (  # noqa: E501
        None
    )
    with pytest.raises(ResourceNotFoundDomainError, match="Asset was not found"):
        lock_asset_hierarchy(
            tenant_id=tid,
            asset_id=ast_id,
            asset_manager=m_ast_mgr,
            laboratory_manager=m_lab_mgr,
        )

    # lock_asset_hierarchy: missing after FOR UPDATE lock -> 404
    m_ast_mgr.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = (  # noqa: E501
        ast_snap
    )
    m_lab_mgr.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by.return_value = [  # noqa: E501
        lab_obj
    ]
    m_ast_mgr.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
        None
    )
    with pytest.raises(ResourceNotFoundDomainError, match="Asset was not found"):
        lock_asset_hierarchy(
            tenant_id=tid,
            asset_id=ast_id,
            asset_manager=m_ast_mgr,
            laboratory_manager=m_lab_mgr,
        )

    # lock_asset_hierarchy: concurrent lab move exhausts retries
    m_ast_mgr.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
        ast_moved
    )
    with pytest.raises(
        ResourceNotFoundDomainError, match="laboratory assignment changed"
    ):
        lock_asset_hierarchy(
            tenant_id=tid,
            asset_id=ast_id,
            asset_manager=m_ast_mgr,
            laboratory_manager=m_lab_mgr,
        )

    # lock_laboratory_with_assets: missing lab -> 404; follow_lock_only & plain modes
    m_lab_mgr.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
        None
    )
    with pytest.raises(ResourceNotFoundDomainError, match="Laboratory was not found"):
        lock_laboratory_with_assets(
            tenant_id=tid,
            laboratory_id=lab_id,
            laboratory_manager=m_lab_mgr,
            asset_manager=m_ast_mgr,
        )

    m_lab_mgr.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
        lab_obj
    )
    m_ast_mgr.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by.return_value = [  # noqa: E501
        ast_snap
    ]
    got_lab, got_assets_follow = lock_laboratory_with_assets(
        tenant_id=tid,
        laboratory_id=lab_id,
        follow_lock_only=True,
        laboratory_manager=m_lab_mgr,
        asset_manager=m_ast_mgr,
    )
    assert got_lab.id == lab_id
    assert got_assets_follow == [ast_snap]
    assert (
        m_ast_mgr.for_tenant.return_value.select_for_update.return_value.filter.call_args.kwargs[
            "booking_mode"
        ]
        == AssetBookingMode.FOLLOW_LAB_LOCK
    )

    got_lab_none, got_assets_none = lock_laboratory_with_assets(
        tenant_id=tid,
        laboratory_id=lab_id,
        laboratory_manager=m_lab_mgr,
        asset_manager=m_ast_mgr,
    )
    assert got_lab_none.id == lab_id
    assert got_assets_none == []

    # lock_maintenance_ticket_hierarchy: missing ticket/asset & retry exhaustion
    m_tkt_mgr.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = (  # noqa: E501
        None
    )
    with pytest.raises(
        ResourceNotFoundDomainError, match="Maintenance ticket was not found"
    ):
        lock_maintenance_ticket_hierarchy(
            tenant_id=tid,
            ticket_id=tkt_id,
            ticket_manager=m_tkt_mgr,
            asset_manager=m_ast_mgr,
            laboratory_manager=m_lab_mgr,
        )

    m_tkt_mgr.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = (  # noqa: E501
        tkt_snap
    )
    m_ast_mgr.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = (  # noqa: E501
        None
    )
    with pytest.raises(ResourceNotFoundDomainError, match="Referenced equipment asset"):
        lock_maintenance_ticket_hierarchy(
            tenant_id=tid,
            ticket_id=tkt_id,
            ticket_manager=m_tkt_mgr,
            asset_manager=m_ast_mgr,
            laboratory_manager=m_lab_mgr,
        )

    m_ast_mgr.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = (  # noqa: E501
        ast_snap
    )
    m_ast_mgr.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
        None
    )
    with pytest.raises(ResourceNotFoundDomainError, match="Referenced equipment asset"):
        lock_maintenance_ticket_hierarchy(
            tenant_id=tid,
            ticket_id=tkt_id,
            ticket_manager=m_tkt_mgr,
            asset_manager=m_ast_mgr,
            laboratory_manager=m_lab_mgr,
        )

    ast_ok = SimpleNamespace(id=ast_id, laboratory_id=lab_id)
    m_ast_mgr.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
        ast_ok
    )
    m_tkt_mgr.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
        None
    )
    with pytest.raises(
        ResourceNotFoundDomainError, match="Maintenance ticket was not found"
    ):
        lock_maintenance_ticket_hierarchy(
            tenant_id=tid,
            ticket_id=tkt_id,
            ticket_manager=m_tkt_mgr,
            asset_manager=m_ast_mgr,
            laboratory_manager=m_lab_mgr,
        )

    tkt_reassigned = SimpleNamespace(
        id=tkt_id, asset_id=generate_uuid7(), laboratory_id=lab_id
    )
    m_tkt_mgr.for_tenant.return_value.select_for_update.return_value.filter.return_value.first.return_value = (  # noqa: E501
        tkt_reassigned
    )
    with pytest.raises(
        ResourceNotFoundDomainError, match="assignment changed concurrently"
    ):
        lock_maintenance_ticket_hierarchy(
            tenant_id=tid,
            ticket_id=tkt_id,
            ticket_manager=m_tkt_mgr,
            asset_manager=m_ast_mgr,
            laboratory_manager=m_lab_mgr,
        )


def test_m44_events_impact_restoration_and_cancelled_project_unit() -> None:
    """Cover recipient resolution, impact restoration, and project-cancel flagging."""
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    other_cid = generate_uuid7()
    uid = generate_uuid7()
    mid_req = generate_uuid7()
    mid_pi = generate_uuid7()
    mid_guide = generate_uuid7()
    mid_owned = generate_uuid7()
    mid_campus = generate_uuid7()
    mid_out = generate_uuid7()
    lab_id = generate_uuid7()
    asset_id = generate_uuid7()
    proj_id = generate_uuid7()

    # 1. resolve_scoped_lab_recipients: empty vs explicit + RBAC filtering
    with patch("apps.labops.events.Membership.objects") as m_mem:
        m_mem.filter.return_value.only.return_value = []
        assert (
            resolve_event_recipients(
                tenant_id=tid,
                campus_id=cid,
                department_id=did,
                permission_codes=("labops.bookings.approve",),
            )
            == []
        )

        mem_req = SimpleNamespace(
            id=mid_req,
            scope_level=ScopeLevel.DEPARTMENT,
            primary_campus_id=cid,
            primary_department_id=did,
            scoped_campus_ids=[str(cid)],
            scoped_department_ids=[str(did)],
        )
        mem_owned = SimpleNamespace(
            id=mid_owned,
            scope_level=ScopeLevel.OWNED_ONLY,
            primary_campus_id=cid,
            primary_department_id=did,
            scoped_campus_ids=[str(cid)],
            scoped_department_ids=[str(did)],
        )
        mem_campus = SimpleNamespace(
            id=mid_campus,
            scope_level=ScopeLevel.CAMPUS,
            primary_campus_id=cid,
            primary_department_id=None,
            scoped_campus_ids=[str(cid)],
            scoped_department_ids=[],
        )
        mem_out = SimpleNamespace(
            id=mid_out,
            scope_level=ScopeLevel.CAMPUS,
            primary_campus_id=other_cid,
            primary_department_id=None,
            scoped_campus_ids=[str(other_cid)],
            scoped_department_ids=[],
        )
        m_mem.filter.return_value.only.return_value = [
            mem_req,
            mem_owned,
            mem_campus,
            mem_out,
        ]
        with patch(
            "apps.labops.events.resolve_members_with_any_permission",
            return_value={mid_owned, mid_campus, mid_out},
        ):
            recips = resolve_event_recipients(
                tenant_id=tid,
                campus_id=cid,
                department_id=did,
                permission_codes=("labops.bookings.approve",),
                explicit_membership_ids=(None, mid_req, generate_uuid7()),
            )
            assert set(recips) == {mid_req, mid_campus}

    # 2. _collect_impact_recipients: stakeholder exception tolerance + dedup
    bk_no_proj = SimpleNamespace(
        requested_by_membership_id=mid_req, research_project_id=None
    )
    bk_with_proj = SimpleNamespace(
        requested_by_membership_id=mid_req, research_project_id=proj_id
    )
    bk_missing_proj = SimpleNamespace(
        requested_by_membership_id=mid_pi, research_project_id=generate_uuid7()
    )
    with patch(
        "apps.labops.events.get_research_project_stakeholder_membership_ids",
        side_effect=RuntimeError("db down"),
    ):
        assert _collect_impact_recipients(
            tenant_id=tid,
            bookings=[bk_with_proj],  # type: ignore[list-item]
        ) == (mid_req,)

    stakeholder_entry = SimpleNamespace(
        principal_investigator_id=mid_pi,
        guide_membership_ids=(mid_pi, mid_guide),
    )
    with patch(
        "apps.labops.events.get_research_project_stakeholder_membership_ids",
        return_value={proj_id: stakeholder_entry},
    ):
        assert _collect_impact_recipients(
            tenant_id=tid,
            bookings=[
                bk_no_proj,  # type: ignore[list-item]
                bk_with_proj,  # type: ignore[list-item]
                bk_missing_proj,  # type: ignore[list-item]
            ],
        ) == (mid_req, mid_pi, mid_guide)

    # 3. _asset_is_unobstructed_for_restoration edge matrix
    active_lab = SimpleNamespace(
        id=lab_id,
        campus_id=cid,
        department_id=did,
        status=LaboratoryStatus.ACTIVE,
        is_bookable=True,
        lock_contained_assets=False,
    )
    locked_parent_lab = SimpleNamespace(
        id=lab_id,
        campus_id=cid,
        department_id=did,
        status=LaboratoryStatus.ACTIVE,
        is_bookable=False,
        lock_contained_assets=True,
    )
    inactive_lab = SimpleNamespace(
        id=lab_id,
        status=LaboratoryStatus.INACTIVE,
        is_bookable=False,
        lock_contained_assets=False,
    )
    active_asset = SimpleNamespace(
        id=asset_id,
        laboratory_id=lab_id,
        campus_id=cid,
        department_id=did,
        operational_status=AssetOperationalStatus.ACTIVE,
        is_bookable=True,
        booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
    )
    assert (
        _asset_is_unobstructed_for_restoration(
            asset=None,
            laboratory=active_lab,  # type: ignore[arg-type]
        )
        is False
    )
    assert (
        _asset_is_unobstructed_for_restoration(
            asset=active_asset,  # type: ignore[arg-type]
            laboratory=inactive_lab,  # type: ignore[arg-type]
        )
        is False
    )
    assert (
        _asset_is_unobstructed_for_restoration(
            asset=SimpleNamespace(
                operational_status=AssetOperationalStatus.UNDER_MAINTENANCE,
                is_bookable=True,
                booking_mode=AssetBookingMode.EXCLUSIVE_INDEPENDENT,
            ),  # type: ignore[arg-type]
            laboratory=active_lab,  # type: ignore[arg-type]
        )
        is False
    )
    assert (
        _asset_is_unobstructed_for_restoration(
            asset=SimpleNamespace(
                operational_status=AssetOperationalStatus.ACTIVE,
                is_bookable=False,
                booking_mode=AssetBookingMode.EXCLUSIVE_INDEPENDENT,
            ),  # type: ignore[arg-type]
            laboratory=active_lab,  # type: ignore[arg-type]
        )
        is False
    )
    assert (
        _asset_is_unobstructed_for_restoration(
            asset=active_asset,  # type: ignore[arg-type]
            laboratory=locked_parent_lab,  # type: ignore[arg-type]
        )
        is False
    )
    assert (
        _asset_is_unobstructed_for_restoration(
            asset=active_asset,  # type: ignore[arg-type]
            laboratory=active_lab,  # type: ignore[arg-type]
        )
        is True
    )

    # 4. flag_impacted_bookings_and_notify: empty statuses, no target, skip flagged
    with _fake_tenant_ctx(tid):
        empty_stat = flag_impacted_bookings_and_notify(
            tenant_id=tid,
            resource_type="laboratory",
            resource_id=lab_id,
            resource_code="LAB-1",
            resource_name="Lab One",
            impact_reason="LOCKED",
            actor_user_id=uid,
            actor_membership_id=mid_req,
            laboratory_id=lab_id,
            include_lab_bookings=True,
            impacted_statuses=(),
        )
        assert empty_stat == BookingImpactSummary(0, (), ())

        no_tgt = flag_impacted_bookings_and_notify(
            tenant_id=tid,
            resource_type="asset",
            resource_id=asset_id,
            resource_code="AST-1",
            resource_name="Asset One",
            impact_reason="MAINTENANCE",
            actor_user_id=uid,
            actor_membership_id=mid_req,
            include_lab_bookings=False,
            asset_ids=(None,),  # type: ignore[arg-type]
        )
        assert no_tgt == BookingImpactSummary(0, (), ())

        already_flagged_bk = SimpleNamespace(
            id=generate_uuid7(),
            impact_flagged=True,
            requested_by_membership_id=mid_req,
            research_project_id=None,
            save=MagicMock(),
        )
        with patch("apps.labops.events.Booking.objects") as m_bkg:
            m_bkg.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by.return_value = [  # noqa: E501
                already_flagged_bk
            ]
            skipped_res = flag_impacted_bookings_and_notify(
                tenant_id=tid,
                resource_type="asset",
                resource_id=asset_id,
                resource_code="AST-1",
                resource_name="Asset One",
                impact_reason="MAINTENANCE",
                actor_user_id=uid,
                actor_membership_id=mid_req,
                asset_ids=(asset_id,),
                skip_already_flagged=True,
            )
            assert skipped_res == BookingImpactSummary(0, (), ())

    # 5. reconcile_restored_bookings_for_resource: empty, blocked, and cleared branches
    with _fake_tenant_ctx(tid):
        assert reconcile_restored_bookings_for_resource(
            tenant_id=tid,
            resource_type="laboratory",
            resource_id=lab_id,
            resource_code="LAB-1",
            resource_name="Lab One",
            actor_user_id=uid,
            actor_membership_id=mid_req,
            include_lab_bookings=False,
        ) == BookingRestorationSummary(0, (), ())

        with patch("apps.labops.events.Booking.objects") as m_bkg:
            m_bkg.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by.return_value = (  # noqa: E501
                []
            )
            assert reconcile_restored_bookings_for_resource(
                tenant_id=tid,
                resource_type="laboratory",
                resource_id=lab_id,
                resource_code="LAB-1",
                resource_name="Lab One",
                actor_user_id=uid,
                actor_membership_id=mid_req,
                laboratory=active_lab,  # type: ignore[arg-type]
                include_lab_bookings=True,
            ) == BookingRestorationSummary(0, (), ())

        # Unclearable bookings -> returns 0 without outbox publish
        cancelled_proj_id = generate_uuid7()
        bk_skip_unflagged = SimpleNamespace(
            id=generate_uuid7(),
            impact_flagged=False,
            status=BookingStatus.APPROVED,
            resource_type=BookingResourceType.LABORATORY,
            laboratory_id=lab_id,
            asset_id=None,
            research_project_id=None,
            save=MagicMock(),
        )
        bk_skip_cancelled_proj = SimpleNamespace(
            id=generate_uuid7(),
            impact_flagged=True,
            status=BookingStatus.APPROVED,
            resource_type=BookingResourceType.LABORATORY,
            laboratory_id=lab_id,
            asset_id=None,
            research_project_id=cancelled_proj_id,
            save=MagicMock(),
        )
        with (
            patch("apps.labops.events.Booking.objects") as m_bkg,
            patch(
                "apps.labops.events.get_research_project_summaries_by_ids",
                return_value={cancelled_proj_id: SimpleNamespace(status="CANCELLED")},
            ),
            patch("apps.labops.events.OutboxService.publish") as m_pub,
        ):
            m_bkg.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by.return_value = [  # noqa: E501
                bk_skip_unflagged,
                bk_skip_cancelled_proj,
            ]
            assert reconcile_restored_bookings_for_resource(
                tenant_id=tid,
                resource_type="laboratory",
                resource_id=lab_id,
                resource_code="LAB-1",
                resource_name="Lab One",
                actor_user_id=uid,
                actor_membership_id=mid_req,
                laboratory=active_lab,  # type: ignore[arg-type]
                include_lab_bookings=True,
            ) == BookingRestorationSummary(0, (), ())
            m_pub.assert_not_called()

        # Clearable LAB + ASSET bookings publish labops.booking.impact_cleared
        bk_clear_lab = SimpleNamespace(
            id=generate_uuid7(),
            impact_flagged=True,
            status=BookingStatus.APPROVED,
            resource_type=BookingResourceType.LABORATORY,
            laboratory_id=lab_id,
            asset_id=None,
            research_project_id=proj_id,
            requested_by_membership_id=mid_req,
            save=MagicMock(),
        )
        bk_clear_asset = SimpleNamespace(
            id=generate_uuid7(),
            impact_flagged=True,
            status=BookingStatus.PENDING,
            resource_type=BookingResourceType.ASSET,
            laboratory_id=None,
            asset_id=asset_id,
            research_project_id=None,
            requested_by_membership_id=mid_guide,
            save=MagicMock(),
        )
        with (
            patch("apps.labops.events.Booking.objects") as m_bkg,
            patch(
                "apps.labops.events.get_research_project_summaries_by_ids",
                return_value={proj_id: SimpleNamespace(status="IN_PROGRESS")},
            ),
            patch(
                "apps.labops.events.get_research_project_stakeholder_membership_ids",
                return_value={
                    proj_id: SimpleNamespace(
                        principal_investigator_id=mid_pi,
                        guide_membership_ids=(),
                    )
                },
            ),
            patch("apps.labops.events.AuditService.log_tenant_event") as m_aud,
            patch("apps.labops.events.OutboxService.publish") as m_pub,
        ):
            m_bkg.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by.return_value = [  # noqa: E501
                bk_clear_lab,
                bk_clear_asset,
            ]
            res_clear = reconcile_restored_bookings_for_resource(
                tenant_id=tid,
                resource_type="asset",
                resource_id=asset_id,
                resource_code="AST-1",
                resource_name="Asset One",
                actor_user_id=uid,
                actor_membership_id=mid_req,
                laboratory=active_lab,  # type: ignore[arg-type]
                asset=active_asset,  # type: ignore[arg-type]
                contained_assets=[active_asset],  # type: ignore[list-item]
                include_lab_bookings=True,
            )
            assert res_clear.cleared_count == 2
            assert bk_clear_lab.impact_flagged is False
            assert bk_clear_asset.impact_flagged is False
            assert m_aud.call_count == 2
            m_pub.assert_called_once()
            assert (
                m_pub.call_args.kwargs["event_type"] == "labops.booking.impact_cleared"
            )
            assert m_pub.call_args.kwargs["data"]["action_url"] == (
                f"/labops/assets/{asset_id}"
            )

    # 6. flag_approved_bookings_for_cancelled_project: empty, dedup, multi-resource
    with (
        _fake_tenant_ctx(tid),
        patch("apps.labops.events.transaction.atomic", _noop_tx),
        patch("apps.labops.events.Booking.objects") as m_bkg,
        patch("apps.labops.events.AuditLog.objects") as m_log,
        patch("apps.labops.events.Asset.objects") as m_ast,
        patch("apps.labops.events.Laboratory.objects") as m_lab,
        patch("apps.labops.events.AuditService.log_tenant_event") as m_aud,
        patch("apps.labops.events.OutboxService.publish") as m_pub,
    ):
        m_bkg.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by.return_value = (  # noqa: E501
            []
        )
        assert flag_approved_bookings_for_cancelled_project(
            tenant_id=tid,
            project_id=proj_id,
        ) == BookingImpactSummary(0, (), ())

        bk_dup = SimpleNamespace(
            id=generate_uuid7(),
            status=BookingStatus.APPROVED,
            impact_flagged=False,
            save=MagicMock(),
        )
        m_bkg.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by.return_value = [  # noqa: E501
            bk_dup
        ]
        m_log.for_tenant.return_value.filter.return_value.only.return_value = [
            SimpleNamespace(
                resource_id=bk_dup.id,
                changes={"project_cancel_history_id": "hist-1"},
            )
        ]
        assert flag_approved_bookings_for_cancelled_project(
            tenant_id=tid,
            project_id=proj_id,
            cancellation_ref="hist-1",
        ) == BookingImpactSummary(0, (), ())
        m_pub.assert_not_called()

        # Single ASSET booking -> single booking action_url + Audit + Outbox
        bk_ast = SimpleNamespace(
            id=generate_uuid7(),
            status=BookingStatus.APPROVED,
            impact_flagged=False,
            resource_type=BookingResourceType.ASSET,
            asset_id=asset_id,
            laboratory_id=None,
            save=MagicMock(),
        )
        bk_lab = SimpleNamespace(
            id=generate_uuid7(),
            status=BookingStatus.APPROVED,
            impact_flagged=True,
            resource_type=BookingResourceType.LABORATORY,
            asset_id=None,
            laboratory_id=lab_id,
            save=MagicMock(),
        )
        m_bkg.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by.return_value = [  # noqa: E501
            bk_ast
        ]
        m_log.for_tenant.return_value.filter.return_value.only.return_value = []
        m_ast.for_tenant.return_value.filter.return_value.only.return_value = [
            active_asset
        ]
        m_lab.for_tenant.return_value.filter.return_value.only.return_value = [
            active_lab
        ]
        with patch(
            "apps.labops.events.resolve_scoped_lab_recipients",
            return_value=[mid_req, mid_campus],
        ):
            res_single = flag_approved_bookings_for_cancelled_project(
                tenant_id=tid,
                project_id=proj_id,
                project_code="PRJ-01",
                project_title="IoT Grid",
                cancellation_ref="hist-2",
                actor_user_id=uid,
                actor_membership_id=mid_pi,
            )
        assert res_single.impacted_count == 1
        assert bk_ast.impact_flagged is True
        bk_ast.save.assert_called_once_with(
            update_fields=["impact_flagged", "updated_at"]
        )
        assert m_aud.call_count == 1
        assert m_pub.call_args.kwargs["data"]["action_url"] == (
            f"/labops/bookings/{bk_ast.id}"
        )

        # Two bookings (ASSET + LAB) -> list action_url & dedup recipients
        bk_ast.impact_flagged = False
        m_bkg.for_tenant.return_value.select_for_update.return_value.filter.return_value.order_by.return_value = [  # noqa: E501
            bk_ast,
            bk_lab,
        ]
        m_pub.reset_mock()
        with patch(
            "apps.labops.events.resolve_scoped_lab_recipients",
            return_value=[mid_req, mid_campus],
        ):
            res_multi = flag_approved_bookings_for_cancelled_project(
                tenant_id=tid,
                project_id=proj_id,
                project_code="PRJ-01",
                cancellation_ref="hist-3",
            )
        assert res_multi.impacted_count == 2
        assert m_pub.call_args.kwargs["data"]["action_url"] == "/labops/bookings"
        assert m_pub.call_args.kwargs["idempotency_key"] == (
            f"prj-cancel-bk-review:{proj_id}:hist-3"
        )
