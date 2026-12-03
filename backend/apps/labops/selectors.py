"""Fail-closed, scope-enforced read selectors for LabOps M4.3 entities."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, cast

from django.db.models import Count, Q, QuerySet, Sum
from django.utils import timezone

from apps.accounts.models import UserStatus
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.documents.models import FileRecord
from apps.labops.concurrency import require_matching_tenant
from apps.labops.enums import (
    AssetBookingMode,
    AssetOperationalStatus,
    CalibrationResult,
    LaboratoryStatus,
    MaintenancePriority,
    MaintenanceTicketStatus,
)
from apps.labops.models import (
    Asset,
    AssetAssignment,
    AssetCategory,
    AssetDocument,
    AssetStatusHistory,
    AssetTransfer,
    CalibrationProvider,
    CalibrationRecord,
    Laboratory,
    LaboratoryType,
    MaintenanceAssignment,
    MaintenanceAttachment,
    MaintenanceRecord,
    MaintenanceTicket,
    Supplier,
)
from apps.organizations.models import Membership, MembershipStatus, ScopeLevel
from apps.permissions.evaluator import ScopeResolver
from apps.permissions.models import (
    MembershipPermission,
    MembershipRole,
    PermissionOverrideEffect,
    Role,
    RolePermission,
)


@dataclass(frozen=True, slots=True)
class AssetHistorySnapshot:
    """Combined chronological read projection for an asset's operational logs."""

    status_history: list[AssetStatusHistory]
    transfers: list[AssetTransfer]
    assignments: list[AssetAssignment]


def list_laboratory_types(
    *,
    tenant_id: uuid.UUID,
    is_active: bool | None = None,
    search: str = "",
) -> QuerySet[LaboratoryType]:
    """List tenant-shared laboratory types (read-accessible to scoped staff)."""
    validated = require_matching_tenant(tenant_id)
    qs = LaboratoryType.objects.for_tenant(validated).order_by("name", "code")
    if is_active is not None:
        qs = qs.filter(is_active=is_active)
    clean_search = search.strip()
    if clean_search:
        qs = qs.filter(
            Q(name__icontains=clean_search) | Q(code__icontains=clean_search)
        )
    return qs


def get_laboratory_type(
    *,
    tenant_id: uuid.UUID,
    type_id: uuid.UUID,
) -> LaboratoryType:
    """Fetch a tenant-shared laboratory type or raise 404."""
    validated = require_matching_tenant(tenant_id)
    lab_type = LaboratoryType.objects.for_tenant(validated).filter(id=type_id).first()
    if lab_type is None:
        raise ResourceNotFoundDomainError("Laboratory type was not found.")
    return cast(LaboratoryType, lab_type)


def list_asset_categories(
    *,
    tenant_id: uuid.UUID,
    parent_id: uuid.UUID | None = None,
    is_active: bool | None = None,
    requires_calibration: bool | None = None,
    search: str = "",
) -> QuerySet[AssetCategory]:
    """List tenant-shared equipment categories (read-accessible to scoped staff)."""
    validated = require_matching_tenant(tenant_id)
    qs = AssetCategory.objects.for_tenant(validated).order_by("name", "code")
    if parent_id is not None:
        qs = qs.filter(parent_id=parent_id)
    if is_active is not None:
        qs = qs.filter(is_active=is_active)
    if requires_calibration is not None:
        qs = qs.filter(requires_calibration=requires_calibration)
    clean_search = search.strip()
    if clean_search:
        qs = qs.filter(
            Q(name__icontains=clean_search) | Q(code__icontains=clean_search)
        )
    return qs


def get_asset_category(
    *,
    tenant_id: uuid.UUID,
    category_id: uuid.UUID,
) -> AssetCategory:
    """Fetch a tenant-shared asset category or raise 404."""
    validated = require_matching_tenant(tenant_id)
    category = (
        AssetCategory.objects.for_tenant(validated).filter(id=category_id).first()
    )
    if category is None:
        raise ResourceNotFoundDomainError("Asset category was not found.")
    return cast(AssetCategory, category)


def list_laboratories(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    status_value: str | None = None,
    laboratory_type_id: uuid.UUID | None = None,
    is_bookable: bool | None = None,
    search: str = "",
) -> QuerySet[Laboratory]:
    """List laboratories constrained strictly to caller's institutional scope."""
    validated = require_matching_tenant(tenant_id)
    qs: QuerySet[Laboratory] = Laboratory.objects.for_tenant(validated).order_by(
        "name", "code"
    )
    if scope is not None:
        qs = cast(
            QuerySet[Laboratory],
            scope.filter_queryset(
                qs,
                campus_field="campus_id",
                department_field="department_id",
                owner_fields=("incharge_membership_id",),
            ),
        )
    if campus_id is not None:
        qs = qs.filter(campus_id=campus_id)
    if department_id is not None:
        qs = qs.filter(department_id=department_id)
    if status_value:
        qs = qs.filter(status=status_value)
    if laboratory_type_id is not None:
        qs = qs.filter(laboratory_type_id=laboratory_type_id)
    if is_bookable is not None:
        qs = qs.filter(is_bookable=is_bookable)
    clean_search = search.strip()
    if clean_search:
        qs = qs.filter(
            Q(name__icontains=clean_search)
            | Q(code__icontains=clean_search)
            | Q(room_number__icontains=clean_search)
        )
    return qs


def get_laboratory_for_scope(
    *,
    tenant_id: uuid.UUID,
    laboratory_id: uuid.UUID,
    scope: ScopeResolver | None,
) -> Laboratory:
    """Fetch a single laboratory verifying caller institutional scope (404 / 403)."""
    validated = require_matching_tenant(tenant_id)
    lab = Laboratory.objects.for_tenant(validated).filter(id=laboratory_id).first()
    if lab is None:
        raise ResourceNotFoundDomainError("Laboratory was not found.")
    if scope is not None and not scope.allows_object(
        lab,
        owner_attrs=("incharge_membership_id",),
    ):
        raise PermissionDeniedDomainError(
            "Access to this laboratory lies outside your institutional scope."
        )
    return cast(Laboratory, lab)


def list_assets(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    laboratory_id: uuid.UUID | None = None,
    category_id: uuid.UUID | None = None,
    operational_status: str | None = None,
    condition: str | None = None,
    is_bookable: bool | None = None,
    search: str = "",
) -> QuerySet[Asset]:
    """List equipment assets constrained strictly to caller's institutional scope."""
    validated = require_matching_tenant(tenant_id)
    qs: QuerySet[Asset] = Asset.objects.for_tenant(validated).order_by(
        "-created_at", "asset_code"
    )
    if scope is not None:
        qs = cast(QuerySet[Asset], scope.filter_queryset(qs))
    if campus_id is not None:
        qs = qs.filter(campus_id=campus_id)
    if department_id is not None:
        qs = qs.filter(department_id=department_id)
    if laboratory_id is not None:
        qs = qs.filter(laboratory_id=laboratory_id)
    if category_id is not None:
        qs = qs.filter(category_id=category_id)
    if operational_status:
        qs = qs.filter(operational_status=operational_status)
    if condition:
        qs = qs.filter(condition=condition)
    if is_bookable is not None:
        qs = qs.filter(is_bookable=is_bookable)
    clean_search = search.strip()
    if clean_search:
        qs = qs.filter(
            Q(name__icontains=clean_search)
            | Q(asset_code__icontains=clean_search)
            | Q(serial_number__icontains=clean_search)
            | Q(model_number__icontains=clean_search)
        )
    return qs


def get_asset_for_scope(
    *,
    tenant_id: uuid.UUID,
    asset_id: uuid.UUID,
    scope: ScopeResolver | None,
) -> Asset:
    """Fetch a single asset verifying caller institutional scope (404 / 403)."""
    validated = require_matching_tenant(tenant_id)
    asset = Asset.objects.for_tenant(validated).filter(id=asset_id).first()
    if asset is None:
        raise ResourceNotFoundDomainError("Asset was not found.")
    if scope is not None and not scope.allows_object(asset):
        raise PermissionDeniedDomainError(
            "Access to this asset lies outside your institutional scope."
        )
    return cast(Asset, asset)


def resolve_asset_by_qr_or_code(
    *,
    tenant_id: uuid.UUID,
    raw_code: str,
    scope: ScopeResolver | None,
) -> Asset:
    """Resolve an asset by exact opaque qr_identifier first, then asset_code."""
    validated = require_matching_tenant(tenant_id)
    clean = (raw_code or "").strip()
    if not clean:
        raise ValidationDomainError("QR identifier or asset code cannot be blank.")
    asset = Asset.objects.for_tenant(validated).filter(qr_identifier=clean).first()
    if asset is None:
        asset = (
            Asset.objects.for_tenant(validated).filter(asset_code__iexact=clean).first()
        )
    if asset is None:
        raise ResourceNotFoundDomainError("No matching asset found for scanned code.")
    if scope is not None and not scope.allows_object(asset):
        raise PermissionDeniedDomainError(
            "Scanned asset lies outside your institutional scope."
        )
    return cast(Asset, asset)


def compute_effective_asset_bookable(
    *,
    asset: Asset,
    laboratory: Laboratory | None,
) -> bool:
    """Determine whether an asset can currently be booked considering parent lock."""
    if (
        asset.operational_status != AssetOperationalStatus.ACTIVE
        or not asset.is_bookable
    ):
        return False
    return not (
        asset.booking_mode == AssetBookingMode.FOLLOW_LAB_LOCK
        and laboratory is not None
        and laboratory.lock_contained_assets
        and (laboratory.status != LaboratoryStatus.ACTIVE or not laboratory.is_bookable)
    )


def list_active_suppliers(
    *,
    tenant_id: uuid.UUID,
    search: str = "",
) -> QuerySet[Supplier]:
    """Read-only tenant supplier selector for asset registration (M4.5 owns CRUD)."""
    validated = require_matching_tenant(tenant_id)
    qs = Supplier.objects.for_tenant(validated).filter(is_active=True).order_by("name")
    clean_search = search.strip()
    if clean_search:
        qs = qs.filter(name__icontains=clean_search)
    return qs


def get_asset_history(
    *,
    tenant_id: uuid.UUID,
    asset_id: uuid.UUID,
    scope: ScopeResolver | None,
) -> AssetHistorySnapshot:
    """Load scoped chronological status, transfer, and assignment history."""
    asset = get_asset_for_scope(tenant_id=tenant_id, asset_id=asset_id, scope=scope)
    return AssetHistorySnapshot(
        status_history=list(
            AssetStatusHistory.objects.for_tenant(tenant_id)
            .filter(asset_id=asset.id)
            .order_by("-changed_at", "-id")
        ),
        transfers=list(
            AssetTransfer.objects.for_tenant(tenant_id)
            .filter(asset_id=asset.id)
            .order_by("-transferred_at", "-id")
        ),
        assignments=list(
            AssetAssignment.objects.for_tenant(tenant_id)
            .filter(asset_id=asset.id)
            .order_by("-assigned_at", "-id")
        ),
    )


def list_scoped_asset_documents(
    *,
    tenant_id: uuid.UUID,
    asset_id: uuid.UUID,
    scope: ScopeResolver | None,
) -> list[dict[str, Any]]:
    """List AssetDocument links enriched with FileRecord storage metadata."""
    asset = get_asset_for_scope(tenant_id=tenant_id, asset_id=asset_id, scope=scope)
    docs = list(
        AssetDocument.objects.for_tenant(tenant_id)
        .filter(asset_id=asset.id)
        .order_by("-created_at", "-id")
    )
    if not docs:
        return []
    file_ids = [doc.file_record_id for doc in docs]
    files_by_id = {
        rec.id: rec
        for rec in FileRecord.objects.for_tenant(tenant_id).filter(id__in=file_ids)
    }
    rows: list[dict[str, Any]] = []
    for doc in docs:
        frec = files_by_id.get(doc.file_record_id)
        rows.append(
            {
                "id": doc.id,
                "asset_id": doc.asset_id,
                "file_record_id": doc.file_record_id,
                "document_type": doc.document_type,
                "title": doc.title,
                "created_at": doc.created_at,
                "original_filename": frec.original_filename if frec else "",
                "mime_type": frec.mime_type if frec else "",
                "size_bytes": frec.size_bytes if frec else 0,
                "upload_status": frec.upload_status if frec else "",
                "scan_status": frec.scan_status if frec else "",
            }
        )
    return rows


# ---------------------------------------------------------------------------
# M4.4 Corrective Maintenance & Calibration Tracking Selectors
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MaintenanceDetailSnapshot:
    """Scoped maintenance ticket detail projection with assignments & logs."""

    ticket: MaintenanceTicket
    asset: Asset
    laboratory: Laboratory
    assignments: list[dict[str, Any]]
    records: list[dict[str, Any]]
    attachments: list[dict[str, Any]]


def _scoped_assets_queryset(
    *, tenant_id: uuid.UUID, scope: ScopeResolver | None
) -> QuerySet[Asset, Asset]:
    qs = cast(QuerySet[Asset, Asset], Asset.objects.for_tenant(tenant_id))
    if scope is not None:
        qs = cast(QuerySet[Asset, Asset], scope.filter_queryset(qs))
    return qs


def _check_maintenance_ticket_scope(
    *,
    tenant_id: uuid.UUID,
    ticket: MaintenanceTicket,
    asset: Asset,
    scope: ScopeResolver | None,
) -> None:
    if scope is None:
        return
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        member_id = scope.membership.id
        is_assigned = (
            MaintenanceAssignment.objects.for_tenant(tenant_id)
            .filter(
                ticket_id=ticket.id,
                technician_membership_id=member_id,
                is_current=True,
            )
            .exists()
        )
        if (
            asset.created_by_membership_id != member_id
            and ticket.reported_by_membership_id != member_id
            and not is_assigned
        ):
            raise PermissionDeniedDomainError(
                "Target maintenance ticket is outside your institutional scope."
            )
        return
    if not scope.allows_object(asset):
        raise PermissionDeniedDomainError(
            "Target maintenance ticket is outside your institutional scope."
        )


def list_maintenance_tickets(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None = None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    laboratory_id: uuid.UUID | None = None,
    asset_id: uuid.UUID | None = None,
    technician_membership_id: uuid.UUID | None = None,
    status: str | None = None,
    priority: str | None = None,
    search: str = "",
) -> QuerySet[MaintenanceTicket, MaintenanceTicket]:
    """List scoped corrective maintenance tickets with optional filters."""
    validated_tenant = require_matching_tenant(tenant_id)
    scoped_assets = _scoped_assets_queryset(tenant_id=validated_tenant, scope=scope)
    qs = cast(
        QuerySet[MaintenanceTicket, MaintenanceTicket],
        MaintenanceTicket.objects.for_tenant(validated_tenant),
    )

    if scope is not None:
        if scope.scope_level == ScopeLevel.OWNED_ONLY:
            member_id = scope.membership.id
            assigned_ids = (
                MaintenanceAssignment.objects.for_tenant(validated_tenant)
                .filter(
                    technician_membership_id=member_id,
                    is_current=True,
                )
                .values("ticket_id")
            )
            qs = qs.filter(
                Q(asset_id__in=scoped_assets.values("id"))
                | Q(reported_by_membership_id=member_id)
                | Q(id__in=assigned_ids)
            )
        else:
            qs = qs.filter(asset_id__in=scoped_assets.values("id"))

    if campus_id is not None or department_id is not None:
        loc_assets = Asset.objects.for_tenant(validated_tenant)
        if campus_id is not None:
            loc_assets = loc_assets.filter(campus_id=campus_id)
        if department_id is not None:
            loc_assets = loc_assets.filter(department_id=department_id)
        qs = qs.filter(asset_id__in=loc_assets.values("id"))

    if laboratory_id is not None:
        qs = qs.filter(laboratory_id=laboratory_id)
    if asset_id is not None:
        qs = qs.filter(asset_id=asset_id)
    if technician_membership_id is not None:
        tech_ticket_ids = (
            MaintenanceAssignment.objects.for_tenant(validated_tenant)
            .filter(
                technician_membership_id=technician_membership_id,
                is_current=True,
            )
            .values("ticket_id")
        )
        qs = qs.filter(id__in=tech_ticket_ids)

    if status:
        statuses = [item.strip() for item in status.split(",") if item.strip()]
        invalid = [
            item for item in statuses if item not in MaintenanceTicketStatus.values
        ]
        if invalid:
            raise ValidationDomainError(
                f"Invalid maintenance ticket status filter: {', '.join(invalid)}."
            )
        if len(statuses) == 1:
            qs = qs.filter(status=statuses[0])
        elif statuses:
            qs = qs.filter(status__in=statuses)

    if priority:
        priorities = [item.strip() for item in priority.split(",") if item.strip()]
        invalid_p = [
            item for item in priorities if item not in MaintenancePriority.values
        ]
        if invalid_p:
            raise ValidationDomainError(
                f"Invalid maintenance priority filter: {', '.join(invalid_p)}."
            )
        if len(priorities) == 1:
            qs = qs.filter(priority=priorities[0])
        elif priorities:
            qs = qs.filter(priority__in=priorities)

    clean_search = search.strip()
    if clean_search:
        matching_asset_ids = (
            Asset.objects.for_tenant(validated_tenant)
            .filter(
                Q(asset_code__icontains=clean_search) | Q(name__icontains=clean_search)
            )
            .values("id")
        )
        qs = qs.filter(
            Q(ticket_number__icontains=clean_search)
            | Q(title__icontains=clean_search)
            | Q(asset_id__in=matching_asset_ids)
        )

    return qs.order_by("-reported_at", "-created_at", "-id")


def get_maintenance_ticket_for_scope(
    *,
    tenant_id: uuid.UUID,
    ticket_id: uuid.UUID,
    scope: ScopeResolver | None,
) -> MaintenanceTicket:
    """Fetch a maintenance ticket and fail-closed if outside tenant or scope."""
    validated_tenant = require_matching_tenant(tenant_id)
    ticket = cast(
        MaintenanceTicket | None,
        MaintenanceTicket.objects.for_tenant(validated_tenant)
        .filter(id=ticket_id)
        .first(),
    )
    if ticket is None:
        raise ResourceNotFoundDomainError("Maintenance ticket was not found.")
    asset = cast(
        Asset | None,
        Asset.objects.for_tenant(validated_tenant).filter(id=ticket.asset_id).first(),
    )
    if asset is None:
        raise ResourceNotFoundDomainError("Maintenance ticket asset was not found.")
    _check_maintenance_ticket_scope(
        tenant_id=validated_tenant,
        ticket=ticket,
        asset=asset,
        scope=scope,
    )
    return ticket


def build_maintenance_ticket_context(
    *,
    tenant_id: uuid.UUID,
    tickets: list[MaintenanceTicket],
) -> dict[str, Any]:
    """Batch-load asset, lab, technician, cost & attachment counts without N+1."""
    if not tickets:
        return {
            "assets": {},
            "labs": {},
            "current_assignments": {},
            "record_stats": {},
            "attachment_counts": {},
            "memberships": {},
        }
    ticket_ids = [t.id for t in tickets]
    asset_ids = {t.asset_id for t in tickets}
    lab_ids = {t.laboratory_id for t in tickets}

    assets = {
        a.id: a for a in Asset.objects.for_tenant(tenant_id).filter(id__in=asset_ids)
    }
    labs = {
        lab.id: lab
        for lab in Laboratory.objects.for_tenant(tenant_id).filter(id__in=lab_ids)
    }
    current_assignments = {
        a.ticket_id: a
        for a in MaintenanceAssignment.objects.for_tenant(tenant_id).filter(
            ticket_id__in=ticket_ids, is_current=True
        )
    }
    record_stats: dict[uuid.UUID, dict[str, int]] = {}
    for row in (
        MaintenanceRecord.objects.for_tenant(tenant_id)
        .filter(ticket_id__in=ticket_ids)
        .values("ticket_id")
        .annotate(
            records_count=Count("id"),
            total_cost_paise=Sum("repair_cost_paise"),
            total_downtime_minutes=Sum("downtime_minutes"),
        )
    ):
        record_stats[row["ticket_id"]] = {
            "records_count": int(row["records_count"] or 0),
            "total_repair_cost_paise": int(row["total_cost_paise"] or 0),
            "total_downtime_minutes": int(row["total_downtime_minutes"] or 0),
        }
    attachment_counts = {
        row["ticket_id"]: int(row["count"] or 0)
        for row in MaintenanceAttachment.objects.for_tenant(tenant_id)
        .filter(ticket_id__in=ticket_ids)
        .values("ticket_id")
        .annotate(count=Count("id"))
    }
    member_ids: set[uuid.UUID] = {t.reported_by_membership_id for t in tickets}
    for assign in current_assignments.values():
        member_ids.add(assign.technician_membership_id)
    memberships = {
        m.id: m
        for m in Membership.objects.filter(
            tenant_id=tenant_id, id__in=member_ids
        ).select_related("user")
    }
    return {
        "assets": assets,
        "labs": labs,
        "current_assignments": current_assignments,
        "record_stats": record_stats,
        "attachment_counts": attachment_counts,
        "memberships": memberships,
    }


def list_scoped_maintenance_attachments(
    *,
    tenant_id: uuid.UUID,
    ticket_id: uuid.UUID,
    scope: ScopeResolver | None,
) -> list[dict[str, Any]]:
    """List MaintenanceAttachment links enriched with private FileRecord metadata."""
    validated_tenant = require_matching_tenant(tenant_id)
    ticket = get_maintenance_ticket_for_scope(
        tenant_id=validated_tenant,
        ticket_id=ticket_id,
        scope=scope,
    )
    attachments = list(
        MaintenanceAttachment.objects.for_tenant(validated_tenant)
        .filter(ticket_id=ticket.id)
        .order_by("-created_at", "-id")
    )
    if not attachments:
        return []
    file_ids = [att.file_record_id for att in attachments]
    files_by_id = {
        rec.id: rec
        for rec in FileRecord.objects.for_tenant(validated_tenant).filter(
            id__in=file_ids
        )
    }
    rows: list[dict[str, Any]] = []
    for att in attachments:
        frec = files_by_id.get(att.file_record_id)
        rows.append(
            {
                "id": att.id,
                "ticket_id": att.ticket_id,
                "maintenance_record_id": att.maintenance_record_id,
                "file_record_id": att.file_record_id,
                "caption": att.caption,
                "created_at": att.created_at,
                "uploaded_by_membership_id": (
                    frec.uploaded_by_membership_id if frec else None
                ),
                "original_filename": frec.original_filename if frec else "",
                "mime_type": frec.mime_type if frec else "",
                "size_bytes": frec.size_bytes if frec else 0,
                "upload_status": frec.upload_status if frec else "",
                "scan_status": frec.scan_status if frec else "",
            }
        )
    return rows


def get_maintenance_ticket_detail_bundle(
    *,
    tenant_id: uuid.UUID,
    ticket_id: uuid.UUID,
    scope: ScopeResolver | None,
) -> MaintenanceDetailSnapshot:
    """Load ticket detail, asset, laboratory, assignments, logs & attachments."""
    validated_tenant = require_matching_tenant(tenant_id)
    ticket = get_maintenance_ticket_for_scope(
        tenant_id=validated_tenant,
        ticket_id=ticket_id,
        scope=scope,
    )
    asset = cast(
        Asset,
        Asset.objects.for_tenant(validated_tenant).get(id=ticket.asset_id),
    )
    laboratory = cast(
        Laboratory,
        Laboratory.objects.for_tenant(validated_tenant).get(id=ticket.laboratory_id),
    )
    assignments = list(
        MaintenanceAssignment.objects.for_tenant(validated_tenant)
        .filter(ticket_id=ticket.id)
        .order_by("-assigned_at", "-id")
    )
    records = list(
        MaintenanceRecord.objects.for_tenant(validated_tenant)
        .filter(ticket_id=ticket.id)
        .order_by("-performed_at", "-id")
    )
    attachments = list_scoped_maintenance_attachments(
        tenant_id=validated_tenant,
        ticket_id=ticket.id,
        scope=scope,
    )

    member_ids: set[uuid.UUID] = {ticket.reported_by_membership_id}
    for assign in assignments:
        member_ids.add(assign.technician_membership_id)
        member_ids.add(assign.assigned_by_membership_id)
    for rec in records:
        member_ids.add(rec.performed_by_membership_id)

    memberships = {
        m.id: m
        for m in Membership.objects.filter(
            tenant_id=validated_tenant, id__in=member_ids
        ).select_related("user")
    }

    assignment_rows: list[dict[str, Any]] = []
    for assign in assignments:
        tech = memberships.get(assign.technician_membership_id)
        assigner = memberships.get(assign.assigned_by_membership_id)
        assignment_rows.append(
            {
                "id": assign.id,
                "ticket_id": assign.ticket_id,
                "technician_membership_id": assign.technician_membership_id,
                "technician_name": tech.user.full_name if tech else "",
                "technician_email": tech.user.email if tech else "",
                "assigned_by_membership_id": assign.assigned_by_membership_id,
                "assigned_by_name": assigner.user.full_name if assigner else "",
                "is_current": assign.is_current,
                "assigned_at": assign.assigned_at,
                "notes": assign.notes,
            }
        )

    record_rows: list[dict[str, Any]] = []
    for rec in records:
        performer = memberships.get(rec.performed_by_membership_id)
        record_rows.append(
            {
                "id": rec.id,
                "ticket_id": rec.ticket_id,
                "performed_by_membership_id": rec.performed_by_membership_id,
                "performed_by_name": performer.user.full_name if performer else "",
                "performed_by_email": performer.user.email if performer else "",
                "work_summary": rec.work_summary,
                "parts_replaced": rec.parts_replaced,
                "repair_cost_paise": rec.repair_cost_paise,
                "external_vendor_name": rec.external_vendor_name,
                "downtime_minutes": rec.downtime_minutes,
                "performed_at": rec.performed_at,
            }
        )

    return MaintenanceDetailSnapshot(
        ticket=ticket,
        asset=asset,
        laboratory=laboratory,
        assignments=assignment_rows,
        records=record_rows,
        attachments=attachments,
    )


def resolve_members_with_any_permission(
    *,
    tenant_id: uuid.UUID,
    membership_ids: set[uuid.UUID],
    permission_codes: tuple[str, ...],
) -> set[uuid.UUID]:
    """Evaluate `(Union(Active Roles) U GRANT) - DENY` per `(member, code)` pair."""
    if not membership_ids or not permission_codes:
        return set()

    active_role_ids = list(
        Role.objects.filter(tenant_id=tenant_id, is_active=True).values_list(
            "id", flat=True
        )
    )
    role_perms_by_role: dict[uuid.UUID, set[str]] = {}
    if active_role_ids:
        for role_id, code in RolePermission.objects.filter(
            tenant_id=tenant_id,
            role_id__in=active_role_ids,
            permission__code__in=permission_codes,
            permission__is_platform_only=False,
        ).values_list("role_id", "permission__code"):
            role_perms_by_role.setdefault(role_id, set()).add(str(code))

    perms_by_member: dict[uuid.UUID, set[str]] = {}
    if role_perms_by_role:
        for member_id, role_id in MembershipRole.objects.filter(
            tenant_id=tenant_id,
            membership_id__in=membership_ids,
            role_id__in=list(role_perms_by_role.keys()),
        ).values_list("membership_id", "role_id"):
            perms_by_member.setdefault(member_id, set()).update(
                role_perms_by_role[role_id]
            )

    for member_id, code in MembershipPermission.objects.filter(
        tenant_id=tenant_id,
        membership_id__in=membership_ids,
        permission__code__in=permission_codes,
        permission__is_platform_only=False,
        effect=PermissionOverrideEffect.GRANT,
    ).values_list("membership_id", "permission__code"):
        perms_by_member.setdefault(member_id, set()).add(str(code))

    for member_id, code in MembershipPermission.objects.filter(
        tenant_id=tenant_id,
        membership_id__in=membership_ids,
        permission__code__in=permission_codes,
        permission__is_platform_only=False,
        effect=PermissionOverrideEffect.DENY,
    ).values_list("membership_id", "permission__code"):
        if member_id in perms_by_member:
            perms_by_member[member_id].discard(str(code))

    return {member_id for member_id, codes in perms_by_member.items() if codes}


def list_scoped_maintenance_technicians(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    laboratory_id: uuid.UUID | None = None,
    asset_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    """Return active scoped members authorized to execute maintenance work."""
    validated_tenant = require_matching_tenant(tenant_id)
    target_locations: list[tuple[uuid.UUID, uuid.UUID]] = []

    if asset_id is not None:
        asset = get_asset_for_scope(
            tenant_id=validated_tenant, asset_id=asset_id, scope=scope
        )
        target_locations = [(asset.campus_id, asset.department_id)]
    elif laboratory_id is not None:
        lab = get_laboratory_for_scope(
            tenant_id=validated_tenant, laboratory_id=laboratory_id, scope=scope
        )
        target_locations = [(lab.campus_id, lab.department_id)]
    else:
        labs = list_laboratories(tenant_id=validated_tenant, scope=scope)
        target_locations = list({(lab.campus_id, lab.department_id) for lab in labs})

    maintenance_perms = (
        "labops.maintenance.create",
        "labops.maintenance.assign",
        "labops.maintenance.close",
    )
    active_members = list(
        Membership.objects.filter(
            tenant_id=validated_tenant,
            status=MembershipStatus.ACTIVE,
            user__status=UserStatus.ACTIVE,
        ).select_related("user")
    )
    if not active_members:
        return []
    members_by_id = {m.id: m for m in active_members}
    active_ids = set(members_by_id.keys())
    eligible_ids = resolve_members_with_any_permission(
        tenant_id=validated_tenant,
        membership_ids=active_ids,
        permission_codes=maintenance_perms,
    )

    rows: list[dict[str, Any]] = []
    for mid in eligible_ids:
        member = members_by_id[mid]
        if member.scope_level == ScopeLevel.OWNED_ONLY:
            continue
        resolver = ScopeResolver(member)
        if target_locations:
            if not any(
                resolver.allows_location(campus_id=c_id, department_id=d_id)
                for c_id, d_id in target_locations
            ):
                continue
        elif scope is not None and scope.scope_level != ScopeLevel.TENANT:
            continue
        rows.append(
            {
                "membership_id": member.id,
                "user_id": member.user_id,
                "full_name": member.user.full_name,
                "email": member.user.email,
                "scope_level": member.scope_level,
                "primary_campus_id": member.primary_campus_id,
                "primary_department_id": member.primary_department_id,
            }
        )
    rows.sort(key=lambda item: (item["full_name"].lower(), item["email"].lower()))
    return rows


def list_calibration_providers(
    *,
    tenant_id: uuid.UUID,
    is_active: bool | None = None,
    search: str = "",
) -> QuerySet[CalibrationProvider, CalibrationProvider]:
    """List calibration providers for the verified tenant."""
    validated_tenant = require_matching_tenant(tenant_id)
    qs = cast(
        QuerySet[CalibrationProvider, CalibrationProvider],
        CalibrationProvider.objects.for_tenant(validated_tenant),
    )
    if is_active is not None:
        qs = qs.filter(is_active=is_active)
    clean_search = search.strip()
    if clean_search:
        qs = qs.filter(
            Q(name__icontains=clean_search)
            | Q(accreditation_reference__icontains=clean_search)
            | Q(contact_name__icontains=clean_search)
        )
    return qs.order_by("-is_active", "name", "-id")


def get_calibration_provider(
    *, tenant_id: uuid.UUID, provider_id: uuid.UUID
) -> CalibrationProvider:
    """Fetch a tenant calibration provider or raise ResourceNotFoundDomainError."""
    validated_tenant = require_matching_tenant(tenant_id)
    provider = cast(
        CalibrationProvider | None,
        CalibrationProvider.objects.for_tenant(validated_tenant)
        .filter(id=provider_id)
        .first(),
    )
    if provider is None:
        raise ResourceNotFoundDomainError("Calibration provider was not found.")
    return provider


def compute_calibration_due_status(
    *,
    next_due_date: date | None,
    today: date | None = None,
) -> tuple[str, int | None]:
    """Classify calibration compliance state relative to next_due_date."""
    if next_due_date is None:
        return ("NO_DUE_DATE", None)
    ref_day = today or timezone.localdate()
    delta_days = (next_due_date - ref_day).days
    if delta_days < 0:
        return ("OVERDUE", delta_days)
    if delta_days <= 7:
        return ("DUE_7D", delta_days)
    if delta_days <= 30:
        return ("DUE_30D", delta_days)
    return ("COMPLIANT", delta_days)


def list_calibration_records(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None = None,
    asset_id: uuid.UUID | None = None,
    provider_id: uuid.UUID | None = None,
    laboratory_id: uuid.UUID | None = None,
    result: str | None = None,
    is_latest: bool | None = None,
    search: str = "",
) -> QuerySet[CalibrationRecord, CalibrationRecord]:
    """List immutable calibration history records within institutional scope."""
    validated_tenant = require_matching_tenant(tenant_id)
    scoped_assets = _scoped_assets_queryset(tenant_id=validated_tenant, scope=scope)
    qs = cast(
        QuerySet[CalibrationRecord, CalibrationRecord],
        CalibrationRecord.objects.for_tenant(validated_tenant).filter(
            asset_id__in=scoped_assets.values("id")
        ),
    )
    if asset_id is not None:
        qs = qs.filter(asset_id=asset_id)
    if provider_id is not None:
        qs = qs.filter(provider_id=provider_id)
    if laboratory_id is not None:
        lab_assets = Asset.objects.for_tenant(validated_tenant).filter(
            laboratory_id=laboratory_id
        )
        qs = qs.filter(asset_id__in=lab_assets.values("id"))
    if result:
        if result not in CalibrationResult.values:
            raise ValidationDomainError(f"Invalid calibration result filter: {result}.")
        qs = qs.filter(result=result)
    if is_latest is not None:
        qs = qs.filter(is_latest=is_latest)
    clean_search = search.strip()
    if clean_search:
        matching_assets = (
            Asset.objects.for_tenant(validated_tenant)
            .filter(
                Q(asset_code__icontains=clean_search) | Q(name__icontains=clean_search)
            )
            .values("id")
        )
        qs = qs.filter(
            Q(certificate_number__icontains=clean_search)
            | Q(asset_id__in=matching_assets)
        )
    return qs.order_by("-calibrated_at", "-created_at", "-id")


def get_calibration_record_for_scope(
    *,
    tenant_id: uuid.UUID,
    calibration_id: uuid.UUID,
    scope: ScopeResolver | None,
) -> CalibrationRecord:
    """Fetch a calibration record and enforce asset scope fail-closed."""
    validated_tenant = require_matching_tenant(tenant_id)
    record = cast(
        CalibrationRecord | None,
        CalibrationRecord.objects.for_tenant(validated_tenant)
        .filter(id=calibration_id)
        .first(),
    )
    if record is None:
        raise ResourceNotFoundDomainError("Calibration record was not found.")
    get_asset_for_scope(
        tenant_id=validated_tenant,
        asset_id=record.asset_id,
        scope=scope,
    )
    return record


def build_calibration_record_context(
    *,
    tenant_id: uuid.UUID,
    records: list[CalibrationRecord],
    today: date | None = None,
) -> dict[str, Any]:
    """Batch-load assets, labs, providers, certificates & recorder names cleanly."""
    ref_day = today or timezone.localdate()
    if not records:
        return {
            "assets": {},
            "labs": {},
            "providers": {},
            "files": {},
            "memberships": {},
            "today": ref_day,
        }
    asset_ids = {rec.asset_id for rec in records}
    provider_ids = {rec.provider_id for rec in records if rec.provider_id is not None}
    file_ids = {
        rec.certificate_file_id
        for rec in records
        if rec.certificate_file_id is not None
    }
    member_ids = {rec.recorded_by_membership_id for rec in records}

    assets = {
        a.id: a for a in Asset.objects.for_tenant(tenant_id).filter(id__in=asset_ids)
    }
    lab_ids = {a.laboratory_id for a in assets.values()}
    labs = {
        lab.id: lab
        for lab in Laboratory.objects.for_tenant(tenant_id).filter(id__in=lab_ids)
    }
    providers = {
        p.id: p
        for p in CalibrationProvider.objects.for_tenant(tenant_id).filter(
            id__in=provider_ids
        )
    }
    files = {
        f.id: f
        for f in FileRecord.objects.for_tenant(tenant_id).filter(id__in=file_ids)
    }
    memberships = {
        m.id: m
        for m in Membership.objects.filter(
            tenant_id=tenant_id, id__in=member_ids
        ).select_related("user")
    }
    return {
        "assets": assets,
        "labs": labs,
        "providers": providers,
        "files": files,
        "memberships": memberships,
        "today": ref_day,
    }


def list_calibration_alerts(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None = None,
    window_days: int = 30,
    include_overdue: bool = True,
    include_failed: bool = True,
    asset_id: uuid.UUID | None = None,
    laboratory_id: uuid.UUID | None = None,
    search: str = "",
) -> dict[str, Any]:
    """Compute live scoped calibration alerts from latest calibration records."""
    validated_tenant = require_matching_tenant(tenant_id)
    if window_days < 1 or window_days > 365:
        raise ValidationDomainError("window_days must be between 1 and 365.")
    today = timezone.localdate()
    horizon = today + timedelta(days=window_days)

    base_qs = list_calibration_records(
        tenant_id=validated_tenant,
        scope=scope,
        asset_id=asset_id,
        laboratory_id=laboratory_id,
        is_latest=True,
        search=search,
    )
    alert_filter = Q(next_due_date__isnull=False, next_due_date__lte=horizon)
    if not include_overdue:
        alert_filter = Q(
            next_due_date__isnull=False,
            next_due_date__gte=today,
            next_due_date__lte=horizon,
        )
    if include_failed:
        alert_filter = alert_filter | Q(result=CalibrationResult.FAIL)

    matched = list(base_qs.filter(alert_filter))
    overdue_count = 0
    due_soon_count = 0
    failed_count = 0

    def _sort_key(rec: CalibrationRecord) -> tuple[int, date, str]:
        is_overdue = rec.next_due_date is not None and rec.next_due_date < today
        is_due = rec.next_due_date is not None and today <= rec.next_due_date <= horizon
        if is_overdue:
            rank = 0
        elif rec.result == CalibrationResult.FAIL:
            rank = 1
        elif is_due:
            rank = 2
        else:
            rank = 3
        return (rank, rec.next_due_date or rec.calibrated_at, str(rec.id))

    for rec in matched:
        if rec.next_due_date is not None and rec.next_due_date < today:
            overdue_count += 1
        elif rec.next_due_date is not None and today <= rec.next_due_date <= horizon:
            due_soon_count += 1
        if rec.result == CalibrationResult.FAIL:
            failed_count += 1

    matched.sort(key=_sort_key)
    return {
        "as_of_date": today,
        "window_days": window_days,
        "overdue_count": overdue_count,
        "due_soon_count": due_soon_count,
        "failed_count": failed_count,
        "total_alerts": len(matched),
        "records": matched,
    }
