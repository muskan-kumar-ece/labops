"""Fail-closed, scope-enforced read selectors for LabOps M4.3 entities."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

from django.db.models import (
    Count,
    DecimalField,
    Exists,
    F,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Sum,
)
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.accounts.models import UserStatus
from apps.audit.models import AuditLog
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.documents.models import FileRecord
from apps.labops.concurrency import require_matching_tenant
from apps.labops.enums import (
    RETIRED_ASSET_STATUSES,
    AssetBookingMode,
    AssetOperationalStatus,
    BookingResourceType,
    BookingStatus,
    CalibrationResult,
    ImportJobStatus,
    LaboratoryStatus,
    MaintenancePriority,
    MaintenanceTicketStatus,
    StockAdjustmentStatus,
    StockTransactionType,
)
from apps.labops.models import (
    Asset,
    AssetAssignment,
    AssetCategory,
    AssetDocument,
    AssetStatusHistory,
    AssetTransfer,
    Booking,
    BookingApproval,
    CalibrationProvider,
    CalibrationRecord,
    Consumable,
    ImportJob,
    InventoryBalance,
    InventoryCategory,
    InventoryLocation,
    Laboratory,
    LaboratoryType,
    MaintenanceAssignment,
    MaintenanceAttachment,
    MaintenanceRecord,
    MaintenanceTicket,
    PurchaseRecord,
    StockAdjustment,
    StockTransaction,
    Supplier,
)
from apps.labops.qr import extract_qr_lookup_code
from apps.organizations.models import (
    Campus,
    Department,
    Membership,
    MembershipStatus,
    ScopeLevel,
)
from apps.permissions.evaluator import ScopeResolver
from apps.permissions.models import (
    MembershipPermission,
    MembershipRole,
    PermissionOverrideEffect,
    Role,
    RolePermission,
)
from apps.researchops.selectors import (
    ResearchProjectSummary,
    get_research_project_summaries_by_ids,
    require_linkable_research_project,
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
    clean = extract_qr_lookup_code(raw_code)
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


def list_bookable_assets_for_booking_selector(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    campus_id: uuid.UUID | None = None,
    laboratory_id: uuid.UUID | None = None,
    research_project_id: uuid.UUID | None = None,
    search: str = "",
) -> QuerySet[Asset]:
    """List currently bookable assets for booking dialogs with Stage B scope rules."""
    validated = require_matching_tenant(tenant_id)
    qs: QuerySet[Asset] = (
        Asset.objects.for_tenant(validated)
        .exclude(operational_status__in=RETIRED_ASSET_STATUSES)
        .filter(
            operational_status=AssetOperationalStatus.ACTIVE,
            is_bookable=True,
        )
        .order_by("asset_code", "name", "id")
    )
    bookable_lab = (
        Laboratory.objects.for_tenant(validated)
        .filter(id=OuterRef("laboratory_id"))
        .exclude(status=LaboratoryStatus.INACTIVE)
    )
    unblocked_follow_lab = bookable_lab.filter(
        Q(lock_contained_assets=False)
        | (Q(status=LaboratoryStatus.ACTIVE) & Q(is_bookable=True))
    )
    qs = qs.filter(Exists(bookable_lab)).filter(
        ~Q(booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK)
        | Exists(unblocked_follow_lab)
    )

    project_summary: ResearchProjectSummary | None = None
    if research_project_id is not None:
        project_summary = require_linkable_research_project(
            tenant_id=validated,
            project_id=research_project_id,
            scope=scope,
            lock_for_update=False,
        )

    if scope is not None:
        if scope.scope_level == ScopeLevel.OWNED_ONLY:
            if not scope.campus_ids:
                return qs.none()
            if project_summary is not None:
                if str(project_summary.campus_id) not in scope.campus_ids:
                    return qs.none()
            else:
                qs = qs.filter(
                    created_by_membership_id=scope.membership.id,
                    campus_id__in=scope.campus_ids,
                )
        else:
            qs = cast(QuerySet[Asset], scope.filter_queryset(qs))

    if project_summary is not None:
        if campus_id is not None and campus_id != project_summary.campus_id:
            return qs.none()
        qs = qs.filter(campus_id=project_summary.campus_id)
    elif campus_id is not None:
        qs = qs.filter(campus_id=campus_id)
    if laboratory_id is not None:
        qs = qs.filter(laboratory_id=laboratory_id)
    clean_search = search.strip()
    if clean_search:
        qs = qs.filter(
            Q(name__icontains=clean_search)
            | Q(asset_code__icontains=clean_search)
            | Q(serial_number__icontains=clean_search)
            | Q(model_number__icontains=clean_search)
        )
    return qs


def build_bookable_asset_context(
    *,
    tenant_id: uuid.UUID,
    assets: list[Asset] | tuple[Asset, ...],
) -> dict[str, Any]:
    """Hydrate minimal parent laboratory metadata for BookableAssetOptionSerializer."""
    validated = require_matching_tenant(tenant_id)
    if not assets:
        return {"labs_by_id": {}}
    lab_ids = {asset.laboratory_id for asset in assets}
    labs_by_id = {
        row.id: row
        for row in Laboratory.objects.for_tenant(validated)
        .filter(id__in=lab_ids)
        .only(
            "id",
            "code",
            "name",
            "status",
            "is_bookable",
            "lock_contained_assets",
        )
    }
    return {"labs_by_id": labs_by_id}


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


# ---------------------------------------------------------------------------
# M4.5 Atomic Inventory Ledger, Adjustments, Suppliers & Purchases Selectors
# ---------------------------------------------------------------------------


def _scoped_inventory_locations_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
) -> QuerySet[InventoryLocation]:
    qs = cast(
        QuerySet[InventoryLocation],
        InventoryLocation.objects.for_tenant(tenant_id),
    )
    if scope is None:
        return qs
    return cast(
        QuerySet[InventoryLocation],
        scope.filter_queryset(
            qs,
            campus_field="campus_id",
            department_field="department_id",
            owner_fields=(),
        ),
    )


def list_inventory_categories(
    *,
    tenant_id: uuid.UUID,
    is_active: bool | None = None,
    search: str = "",
) -> QuerySet[InventoryCategory]:
    """List tenant consumable categories."""
    validated = require_matching_tenant(tenant_id)
    qs = InventoryCategory.objects.for_tenant(validated).order_by("name", "code", "id")
    if is_active is not None:
        qs = qs.filter(is_active=is_active)
    clean_search = search.strip()
    if clean_search:
        qs = qs.filter(
            Q(name__icontains=clean_search) | Q(code__icontains=clean_search)
        )
    return qs


def get_inventory_category(
    *,
    tenant_id: uuid.UUID,
    category_id: uuid.UUID,
) -> InventoryCategory:
    """Fetch a tenant consumable category or raise 404."""
    validated = require_matching_tenant(tenant_id)
    cat = InventoryCategory.objects.for_tenant(validated).filter(id=category_id).first()
    if cat is None:
        raise ResourceNotFoundDomainError("Inventory category was not found.")
    return cast(InventoryCategory, cat)


def list_inventory_locations(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None = None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    laboratory_id: uuid.UUID | None = None,
    is_active: bool | None = None,
    search: str = "",
) -> QuerySet[InventoryLocation]:
    """List physical stores constrained by caller's ScopeResolver."""
    validated = require_matching_tenant(tenant_id)
    qs = _scoped_inventory_locations_queryset(tenant_id=validated, scope=scope)
    if campus_id is not None:
        qs = qs.filter(campus_id=campus_id)
    if department_id is not None:
        qs = qs.filter(department_id=department_id)
    if laboratory_id is not None:
        qs = qs.filter(laboratory_id=laboratory_id)
    if is_active is not None:
        qs = qs.filter(is_active=is_active)
    clean_search = search.strip()
    if clean_search:
        qs = qs.filter(
            Q(name__icontains=clean_search) | Q(code__icontains=clean_search)
        )
    return qs.order_by("-is_active", "name", "code", "id")


def get_inventory_location_for_scope(
    *,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    scope: ScopeResolver | None,
) -> InventoryLocation:
    """Fetch location verifying tenant existence (404) before ScopeResolver (403)."""
    validated = require_matching_tenant(tenant_id)
    loc = InventoryLocation.objects.for_tenant(validated).filter(id=location_id).first()
    if loc is None:
        raise ResourceNotFoundDomainError("Inventory location was not found.")
    if scope is not None and (
        scope.scope_level == ScopeLevel.OWNED_ONLY
        or not scope.allows_location(
            campus_id=loc.campus_id,
            department_id=loc.department_id,
        )
    ):
        raise PermissionDeniedDomainError(
            "Access to this inventory location lies outside your institutional scope."
        )
    return cast(InventoryLocation, loc)


def build_inventory_location_context(
    *,
    tenant_id: uuid.UUID,
    locations: list[InventoryLocation],
) -> dict[str, Any]:
    """Batch-load campus, department & laboratory maps for locations."""
    if not locations:
        return {"campuses": {}, "departments": {}, "labs": {}}
    campus_ids = {loc.campus_id for loc in locations}
    dept_ids = {loc.department_id for loc in locations if loc.department_id is not None}
    lab_ids = {loc.laboratory_id for loc in locations if loc.laboratory_id is not None}

    campuses = {
        c.id: c for c in Campus.objects.filter(tenant_id=tenant_id, id__in=campus_ids)
    }
    departments = (
        {
            d.id: d
            for d in Department.objects.filter(tenant_id=tenant_id, id__in=dept_ids)
        }
        if dept_ids
        else {}
    )
    labs = (
        {
            lab.id: lab
            for lab in Laboratory.objects.for_tenant(tenant_id).filter(id__in=lab_ids)
        }
        if lab_ids
        else {}
    )
    return {"campuses": campuses, "departments": departments, "labs": labs}


def list_consumables(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None = None,
    category_id: uuid.UUID | None = None,
    is_active: bool | None = None,
    low_stock: bool | None = None,
    location_id: uuid.UUID | None = None,
    search: str = "",
) -> QuerySet[Consumable]:
    """List tenant consumables with scoped location and low-stock filtering."""
    validated = require_matching_tenant(tenant_id)
    qs = Consumable.objects.for_tenant(validated)
    if category_id is not None:
        qs = qs.filter(category_id=category_id)
    if is_active is not None:
        qs = qs.filter(is_active=is_active)
    scoped_loc_qs = _scoped_inventory_locations_queryset(
        tenant_id=validated, scope=scope
    )
    if location_id is not None:
        authorized_loc_ids = scoped_loc_qs.filter(id=location_id).values_list(
            "id", flat=True
        )
        bal_consumable_ids = (
            InventoryBalance.objects.for_tenant(validated)
            .filter(location_id__in=authorized_loc_ids)
            .values_list("consumable_id", flat=True)
        )
        qs = qs.filter(id__in=bal_consumable_ids)
    clean_search = search.strip()
    if clean_search:
        qs = qs.filter(
            Q(sku__icontains=clean_search)
            | Q(name__icontains=clean_search)
            | Q(description__icontains=clean_search)
        )

    if low_stock is not None:
        active_loc_ids = list(
            scoped_loc_qs.filter(is_active=True).values_list("id", flat=True)
        )
        zero = Decimal("0.000")
        if active_loc_ids:
            bal_subq = (
                InventoryBalance.objects.for_tenant(validated)
                .filter(
                    consumable_id=OuterRef("id"),
                    location_id__in=active_loc_ids,
                )
                .values("consumable_id")
                .annotate(total=Sum("current_quantity"))
                .values("total")[:1]
            )
            qs = qs.annotate(
                _active_stock=Coalesce(
                    Subquery(
                        bal_subq,
                        output_field=DecimalField(max_digits=14, decimal_places=3),
                    ),
                    zero,
                    output_field=DecimalField(max_digits=14, decimal_places=3),
                )
            )
        else:
            qs = qs.annotate(
                _active_stock=Coalesce(
                    zero,
                    zero,
                    output_field=DecimalField(max_digits=14, decimal_places=3),
                )
            )
        if low_stock:
            qs = qs.filter(_active_stock__lte=F("minimum_threshold"))
        else:
            qs = qs.filter(_active_stock__gt=F("minimum_threshold"))

    return qs.order_by("-is_active", "name", "sku", "id")


def get_consumable(
    *,
    tenant_id: uuid.UUID,
    consumable_id: uuid.UUID,
) -> Consumable:
    """Fetch a tenant consumable or raise 404."""
    validated = require_matching_tenant(tenant_id)
    item = Consumable.objects.for_tenant(validated).filter(id=consumable_id).first()
    if item is None:
        raise ResourceNotFoundDomainError("Consumable was not found.")
    return cast(Consumable, item)


def build_consumable_context(
    *,
    tenant_id: uuid.UUID,
    consumables: list[Consumable],
    scope: ScopeResolver | None = None,
) -> dict[str, Any]:
    """Batch-load category metadata, tenant total active stock & scoped balances."""
    if not consumables:
        return {
            "categories": {},
            "active_totals": {},
            "scoped_totals": {},
            "location_balances": {},
        }
    cat_ids = {c.category_id for c in consumables}
    c_ids = [c.id for c in consumables]
    categories = {
        cat.id: cat
        for cat in InventoryCategory.objects.for_tenant(tenant_id).filter(
            id__in=cat_ids
        )
    }

    is_tenant_wide = scope is None or scope.scope_level == ScopeLevel.TENANT
    scoped_locs = list(
        _scoped_inventory_locations_queryset(tenant_id=tenant_id, scope=scope)
    )
    scoped_loc_by_id = {loc.id: loc for loc in scoped_locs}

    active_totals: dict[uuid.UUID, Decimal] = {cid: Decimal("0.000") for cid in c_ids}
    scoped_totals: dict[uuid.UUID, Decimal] = {cid: Decimal("0.000") for cid in c_ids}
    location_balances: dict[uuid.UUID, list[dict[str, Any]]] = {
        cid: [] for cid in c_ids
    }

    balance_qs = InventoryBalance.objects.for_tenant(tenant_id).filter(
        consumable_id__in=c_ids
    )
    if not is_tenant_wide:
        balance_qs = balance_qs.filter(location_id__in=scoped_loc_by_id.keys())

    for bal in balance_qs.order_by("location_id"):
        loc = scoped_loc_by_id.get(bal.location_id)
        if loc is None:
            continue
        qty = Decimal(bal.current_quantity).quantize(Decimal("0.001"))
        if loc.is_active:
            scoped_totals[bal.consumable_id] = (
                scoped_totals[bal.consumable_id] + qty
            ).quantize(Decimal("0.001"))
            active_totals[bal.consumable_id] = scoped_totals[bal.consumable_id]
        location_balances[bal.consumable_id].append(
            {
                "id": str(bal.id),
                "location_id": str(loc.id),
                "location_code": loc.code,
                "location_name": loc.name,
                "is_active_location": loc.is_active,
                "current_quantity": f"{qty:.3f}",
                "updated_at": bal.updated_at.isoformat(),
            }
        )

    return {
        "categories": categories,
        "active_totals": active_totals,
        "scoped_totals": scoped_totals,
        "location_balances": location_balances,
    }


def list_inventory_balances(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None = None,
    consumable_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None = None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    non_zero_only: bool = False,
    search: str = "",
) -> QuerySet[InventoryBalance]:
    """List current InventoryBalance rows scoped to caller's authorized locations."""
    validated = require_matching_tenant(tenant_id)
    loc_qs = _scoped_inventory_locations_queryset(tenant_id=validated, scope=scope)
    if campus_id is not None:
        loc_qs = loc_qs.filter(campus_id=campus_id)
    if department_id is not None:
        loc_qs = loc_qs.filter(department_id=department_id)
    if location_id is not None:
        loc_qs = loc_qs.filter(id=location_id)

    qs = InventoryBalance.objects.for_tenant(validated).filter(
        location_id__in=loc_qs.values_list("id", flat=True)
    )
    if consumable_id is not None:
        qs = qs.filter(consumable_id=consumable_id)
    if non_zero_only:
        qs = qs.filter(current_quantity__gt=Decimal("0.000"))
    clean_search = search.strip()
    if clean_search:
        matching_consumables = (
            Consumable.objects.for_tenant(validated)
            .filter(Q(sku__icontains=clean_search) | Q(name__icontains=clean_search))
            .values_list("id", flat=True)
        )
        matching_locs = loc_qs.filter(
            Q(code__icontains=clean_search) | Q(name__icontains=clean_search)
        ).values_list("id", flat=True)
        qs = qs.filter(
            Q(consumable_id__in=matching_consumables) | Q(location_id__in=matching_locs)
        )
    return qs.order_by("-updated_at", "-id")


def build_inventory_balance_context(
    *,
    tenant_id: uuid.UUID,
    balances: list[InventoryBalance],
) -> dict[str, Any]:
    """Batch-load consumable and location lookup maps for InventoryBalance rows."""
    if not balances:
        return {"consumables": {}, "locations": {}}
    c_ids = {b.consumable_id for b in balances}
    l_ids = {b.location_id for b in balances}
    consumables = {
        c.id: c for c in Consumable.objects.for_tenant(tenant_id).filter(id__in=c_ids)
    }
    locations = {
        loc.id: loc
        for loc in InventoryLocation.objects.for_tenant(tenant_id).filter(id__in=l_ids)
    }
    return {"consumables": consumables, "locations": locations}


def list_stock_transactions(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None = None,
    consumable_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None = None,
    transaction_type: str | None = None,
    research_project_id: uuid.UUID | None = None,
    purchase_record_id: uuid.UUID | None = None,
    search: str = "",
) -> QuerySet[StockTransaction]:
    """List immutable stock ledger entries within caller's institutional scope."""
    validated = require_matching_tenant(tenant_id)
    qs = StockTransaction.objects.for_tenant(validated)

    if scope is not None:
        if scope.scope_level == ScopeLevel.OWNED_ONLY:
            qs = qs.filter(performed_by_membership_id=scope.membership.id)
        elif scope.scope_level != ScopeLevel.TENANT:
            loc_ids = _scoped_inventory_locations_queryset(
                tenant_id=validated, scope=scope
            ).values_list("id", flat=True)
            qs = qs.filter(location_id__in=loc_ids)

    if consumable_id is not None:
        qs = qs.filter(consumable_id=consumable_id)
    if location_id is not None:
        qs = qs.filter(location_id=location_id)
    if transaction_type:
        clean_type = transaction_type.strip().upper()
        if clean_type not in StockTransactionType.values:
            raise ValidationDomainError(
                f"Invalid stock transaction_type filter '{transaction_type}'."
            )
        qs = qs.filter(transaction_type=clean_type)
    if research_project_id is not None:
        qs = qs.filter(research_project_id=research_project_id)
    if purchase_record_id is not None:
        qs = qs.filter(purchase_record_id=purchase_record_id)
    clean_search = search.strip()
    if clean_search:
        c_ids = (
            Consumable.objects.for_tenant(validated)
            .filter(Q(sku__icontains=clean_search) | Q(name__icontains=clean_search))
            .values_list("id", flat=True)
        )
        l_ids = (
            InventoryLocation.objects.for_tenant(validated)
            .filter(Q(code__icontains=clean_search) | Q(name__icontains=clean_search))
            .values_list("id", flat=True)
        )
        qs = qs.filter(
            Q(reference_note__icontains=clean_search)
            | Q(consumable_id__in=c_ids)
            | Q(location_id__in=l_ids)
        )
    return qs.order_by("-created_at", "-id")


def get_stock_transaction_for_scope(
    *,
    tenant_id: uuid.UUID,
    transaction_id: uuid.UUID,
    scope: ScopeResolver | None,
) -> StockTransaction:
    """Fetch a ledger entry enforcing tenant existence (404) and scope (403)."""
    validated = require_matching_tenant(tenant_id)
    tx = (
        StockTransaction.objects.for_tenant(validated).filter(id=transaction_id).first()
    )
    if tx is None:
        raise ResourceNotFoundDomainError("Stock transaction was not found.")
    if scope is not None:
        if scope.scope_level == ScopeLevel.OWNED_ONLY:
            if tx.performed_by_membership_id != scope.membership.id:
                raise PermissionDeniedDomainError(
                    "Access to this stock transaction lies outside your scope."
                )
        elif scope.scope_level != ScopeLevel.TENANT:
            loc = (
                InventoryLocation.objects.for_tenant(validated)
                .filter(id=tx.location_id)
                .only("campus_id", "department_id")
                .first()
            )
            if loc is None or not scope.allows_location(
                campus_id=loc.campus_id, department_id=loc.department_id
            ):
                raise PermissionDeniedDomainError(
                    "Access to this stock transaction lies outside your "
                    "institutional scope."
                )
    return cast(StockTransaction, tx)


def build_stock_transaction_context(
    *,
    tenant_id: uuid.UUID,
    transactions: list[StockTransaction],
) -> dict[str, Any]:
    """Batch-load consumable, location, project, purchase & actor maps."""
    if not transactions:
        return {
            "consumables": {},
            "locations": {},
            "memberships": {},
            "projects": {},
            "purchases": {},
        }
    c_ids = {t.consumable_id for t in transactions}
    l_ids = {t.location_id for t in transactions}
    m_ids = {t.performed_by_membership_id for t in transactions}
    p_ids = {t.research_project_id for t in transactions if t.research_project_id}
    po_ids = {t.purchase_record_id for t in transactions if t.purchase_record_id}

    consumables = {
        c.id: c for c in Consumable.objects.for_tenant(tenant_id).filter(id__in=c_ids)
    }
    locations = {
        loc.id: loc
        for loc in InventoryLocation.objects.for_tenant(tenant_id).filter(id__in=l_ids)
    }
    memberships = {
        m.id: m
        for m in Membership.objects.filter(
            tenant_id=tenant_id, id__in=m_ids
        ).select_related("user")
    }
    projects: dict[uuid.UUID, ResearchProjectSummary] = (
        get_research_project_summaries_by_ids(
            tenant_id=tenant_id,
            project_ids=p_ids,
        )
        if p_ids
        else {}
    )
    purchases = (
        {
            po.id: po
            for po in PurchaseRecord.objects.for_tenant(tenant_id).filter(id__in=po_ids)
        }
        if po_ids
        else {}
    )
    return {
        "consumables": consumables,
        "locations": locations,
        "memberships": memberships,
        "projects": projects,
        "purchases": purchases,
    }


def list_stock_adjustments(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None = None,
    status_value: str | None = None,
    consumable_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None = None,
    reason_code: str | None = None,
    search: str = "",
) -> QuerySet[StockAdjustment]:
    """List variance adjustment requests filtered by institutional scope."""
    validated = require_matching_tenant(tenant_id)
    qs = StockAdjustment.objects.for_tenant(validated)
    if scope is not None:
        if scope.scope_level == ScopeLevel.OWNED_ONLY:
            qs = qs.filter(requested_by_membership_id=scope.membership.id)
        elif scope.scope_level != ScopeLevel.TENANT:
            loc_ids = _scoped_inventory_locations_queryset(
                tenant_id=validated, scope=scope
            ).values_list("id", flat=True)
            qs = qs.filter(location_id__in=loc_ids)

    if status_value:
        clean_status = status_value.strip().upper()
        if clean_status not in StockAdjustmentStatus.values:
            raise ValidationDomainError(
                f"Invalid adjustment status filter '{status_value}'."
            )
        qs = qs.filter(status=clean_status)
    if consumable_id is not None:
        qs = qs.filter(consumable_id=consumable_id)
    if location_id is not None:
        qs = qs.filter(location_id=location_id)
    if reason_code:
        qs = qs.filter(reason_code=reason_code.strip().upper())
    clean_search = search.strip()
    if clean_search:
        c_ids = (
            Consumable.objects.for_tenant(validated)
            .filter(Q(sku__icontains=clean_search) | Q(name__icontains=clean_search))
            .values_list("id", flat=True)
        )
        qs = qs.filter(
            Q(justification__icontains=clean_search)
            | Q(reason_code__icontains=clean_search)
            | Q(consumable_id__in=c_ids)
        )
    return qs.order_by("-created_at", "-id")


def get_stock_adjustment_for_scope(
    *,
    tenant_id: uuid.UUID,
    adjustment_id: uuid.UUID,
    scope: ScopeResolver | None,
) -> StockAdjustment:
    """Fetch a StockAdjustment row verifying tenant (404) and ScopeResolver (403)."""
    validated = require_matching_tenant(tenant_id)
    adj = StockAdjustment.objects.for_tenant(validated).filter(id=adjustment_id).first()
    if adj is None:
        raise ResourceNotFoundDomainError("Stock adjustment request was not found.")
    if scope is not None:
        if scope.scope_level == ScopeLevel.OWNED_ONLY:
            if adj.requested_by_membership_id != scope.membership.id:
                raise PermissionDeniedDomainError(
                    "Access to this stock adjustment lies outside your scope."
                )
        elif scope.scope_level != ScopeLevel.TENANT:
            loc = (
                InventoryLocation.objects.for_tenant(validated)
                .filter(id=adj.location_id)
                .only("campus_id", "department_id")
                .first()
            )
            if loc is None or not scope.allows_location(
                campus_id=loc.campus_id, department_id=loc.department_id
            ):
                raise PermissionDeniedDomainError(
                    "Access to this stock adjustment lies outside your "
                    "institutional scope."
                )
    return cast(StockAdjustment, adj)


def build_stock_adjustment_context(
    *,
    tenant_id: uuid.UUID,
    adjustments: list[StockAdjustment],
) -> dict[str, Any]:
    """Batch-load consumables, locations & requester/approver memberships."""
    if not adjustments:
        return {"consumables": {}, "locations": {}, "memberships": {}}
    c_ids = {a.consumable_id for a in adjustments}
    l_ids = {a.location_id for a in adjustments}
    m_ids = {a.requested_by_membership_id for a in adjustments} | {
        a.approved_by_membership_id
        for a in adjustments
        if a.approved_by_membership_id is not None
    }
    consumables = {
        c.id: c for c in Consumable.objects.for_tenant(tenant_id).filter(id__in=c_ids)
    }
    locations = {
        loc.id: loc
        for loc in InventoryLocation.objects.for_tenant(tenant_id).filter(id__in=l_ids)
    }
    memberships = {
        m.id: m
        for m in Membership.objects.filter(
            tenant_id=tenant_id, id__in=m_ids
        ).select_related("user")
    }
    return {
        "consumables": consumables,
        "locations": locations,
        "memberships": memberships,
    }


def list_suppliers(
    *,
    tenant_id: uuid.UUID,
    is_active: bool | None = None,
    search: str = "",
) -> QuerySet[Supplier]:
    """List tenant suppliers with optional active filter and search."""
    validated = require_matching_tenant(tenant_id)
    qs = Supplier.objects.for_tenant(validated).order_by("-is_active", "name", "id")
    if is_active is not None:
        qs = qs.filter(is_active=is_active)
    clean_search = search.strip()
    if clean_search:
        qs = qs.filter(
            Q(name__icontains=clean_search)
            | Q(gstin__icontains=clean_search)
            | Q(contact_name__icontains=clean_search)
        )
    return qs


def get_supplier(
    *,
    tenant_id: uuid.UUID,
    supplier_id: uuid.UUID,
) -> Supplier:
    """Fetch a tenant supplier or raise 404."""
    validated = require_matching_tenant(tenant_id)
    sup = Supplier.objects.for_tenant(validated).filter(id=supplier_id).first()
    if sup is None:
        raise ResourceNotFoundDomainError("Supplier was not found.")
    return cast(Supplier, sup)


def resolve_unreceived_purchase_recorder_ids(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None = None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
) -> set[uuid.UUID]:
    """Resolve memberships whose unreceived consumable purchases fit scope/filters."""
    if (
        scope is not None
        and scope.scope_level == ScopeLevel.OWNED_ONLY
        and campus_id is None
        and department_id is None
    ):
        return {scope.membership.id}

    if scope is not None and scope.scope_level == ScopeLevel.OWNED_ONLY:
        return set()

    allowed_campuses: set[str] | None = (
        {str(cid) for cid in scope.campus_ids}
        if scope is not None and scope.scope_level == ScopeLevel.CAMPUS
        else None
    )
    allowed_depts: set[str] | None = (
        {str(did) for did in scope.department_ids}
        if scope is not None and scope.scope_level == ScopeLevel.DEPARTMENT
        else None
    )

    if campus_id is not None:
        c_set = {str(campus_id)}
        allowed_campuses = (
            c_set if allowed_campuses is None else (allowed_campuses & c_set)
        )
    if department_id is not None:
        d_set = {str(department_id)}
        allowed_depts = d_set if allowed_depts is None else (allowed_depts & d_set)

    if (allowed_campuses is not None and not allowed_campuses) or (
        allowed_depts is not None and not allowed_depts
    ):
        return set()

    need_dept_only = allowed_depts is not None
    # Skip Department query unless campus-level department parent resolution is needed.
    dept_campus_ids: dict[str, str] = (
        {
            str(did): str(cid)
            for did, cid in Department.objects.for_tenant(tenant_id).values_list(
                "id", "campus_id"
            )
        }
        if allowed_campuses is not None
        else {}
    )
    # Push scope_level filtering into SQL so TENANT and OWNED_ONLY members are skipped.
    target_scopes = (
        (ScopeLevel.DEPARTMENT,)
        if need_dept_only
        else (ScopeLevel.CAMPUS, ScopeLevel.DEPARTMENT)
    )
    matched: set[uuid.UUID] = set()
    for member in Membership.objects.filter(
        tenant_id=tenant_id, scope_level__in=target_scopes
    ).only(
        "id",
        "scope_level",
        "primary_campus_id",
        "primary_department_id",
        "scoped_campus_ids",
        "scoped_department_ids",
    ):
        # TENANT and OWNED_ONLY recorders do not fall into campus/department buckets.
        if member.scope_level in {ScopeLevel.TENANT, ScopeLevel.OWNED_ONLY}:
            continue
        if member.scope_level == ScopeLevel.CAMPUS:
            if need_dept_only:
                continue
            rec_campuses = {
                str(cid)
                for cid in (
                    member.scoped_campus_ids
                    or ([member.primary_campus_id] if member.primary_campus_id else [])
                )
            }
            if not rec_campuses:
                continue
            if allowed_campuses is not None and not rec_campuses <= allowed_campuses:
                continue
            matched.add(member.id)
            continue
        if member.scope_level == ScopeLevel.DEPARTMENT:
            rec_depts = {
                str(did)
                for did in (
                    member.scoped_department_ids
                    or (
                        [member.primary_department_id]
                        if member.primary_department_id
                        else []
                    )
                )
            }
            if not rec_depts:
                continue
            if allowed_depts is not None and not rec_depts <= allowed_depts:
                continue
            if allowed_campuses is not None:
                rec_campuses = {dept_campus_ids.get(did, "") for did in rec_depts}
                if "" in rec_campuses or not rec_campuses <= allowed_campuses:
                    continue
            matched.add(member.id)
    return matched


def _scoped_purchase_records_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
) -> QuerySet[PurchaseRecord]:
    qs = cast(QuerySet[PurchaseRecord], PurchaseRecord.objects.for_tenant(tenant_id))
    if scope is None or scope.scope_level == ScopeLevel.TENANT:
        return qs
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        owned_asset_ids = (
            Asset.objects.for_tenant(tenant_id)
            .filter(created_by_membership_id=scope.membership.id)
            .values_list("id", flat=True)
        )
        return qs.filter(
            Q(recorded_by_membership_id=scope.membership.id)
            | Q(asset_id__in=owned_asset_ids)
        )

    scoped_asset_ids = _scoped_assets_queryset(
        tenant_id=tenant_id, scope=scope
    ).values_list("id", flat=True)
    scoped_loc_ids = _scoped_inventory_locations_queryset(
        tenant_id=tenant_id, scope=scope
    ).values_list("id", flat=True)
    has_any_tx = Exists(
        StockTransaction.objects.for_tenant(tenant_id).filter(
            purchase_record_id=OuterRef("id")
        )
    )
    has_out_of_scope_tx = Exists(
        StockTransaction.objects.for_tenant(tenant_id)
        .filter(purchase_record_id=OuterRef("id"))
        .exclude(location_id__in=scoped_loc_ids)
    )
    fallback_mids = resolve_unreceived_purchase_recorder_ids(
        tenant_id=tenant_id, scope=scope
    )

    return qs.filter(
        Q(asset_id__in=scoped_asset_ids)
        | (Q(asset_id__isnull=True) & has_any_tx & ~has_out_of_scope_tx)
        | (
            Q(asset_id__isnull=True)
            & ~has_any_tx
            & (
                Q(recorded_by_membership_id__in=fallback_mids)
                | Q(recorded_by_membership_id=scope.membership.id)
            )
        )
    )


def list_purchase_records(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None = None,
    supplier_id: uuid.UUID | None = None,
    consumable_id: uuid.UUID | None = None,
    asset_id: uuid.UUID | None = None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    item_kind: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    search: str = "",
) -> QuerySet[PurchaseRecord]:
    """List procurement purchase records within caller's institutional scope."""
    validated = require_matching_tenant(tenant_id)
    qs = _scoped_purchase_records_queryset(tenant_id=validated, scope=scope)
    if campus_id is not None or department_id is not None:
        asset_qs = Asset.objects.for_tenant(validated)
        loc_qs = InventoryLocation.objects.for_tenant(validated)
        if campus_id is not None:
            asset_qs = asset_qs.filter(campus_id=campus_id)
            loc_qs = loc_qs.filter(campus_id=campus_id)
        if department_id is not None:
            asset_qs = asset_qs.filter(department_id=department_id)
            loc_qs = loc_qs.filter(department_id=department_id)
        filtered_tx_purchase_ids = (
            StockTransaction.objects.for_tenant(validated)
            .filter(
                purchase_record_id__isnull=False,
                location_id__in=loc_qs.values_list("id", flat=True),
            )
            .values_list("purchase_record_id", flat=True)
        )
        has_any_tx = Exists(
            StockTransaction.objects.for_tenant(validated).filter(
                purchase_record_id=OuterRef("id")
            )
        )
        filtered_mids = resolve_unreceived_purchase_recorder_ids(
            tenant_id=validated,
            scope=scope,
            campus_id=campus_id,
            department_id=department_id,
        )
        qs = qs.filter(
            Q(asset_id__in=asset_qs.values_list("id", flat=True))
            | (Q(asset_id__isnull=True) & Q(id__in=filtered_tx_purchase_ids))
            | (
                Q(asset_id__isnull=True)
                & ~has_any_tx
                & Q(recorded_by_membership_id__in=filtered_mids)
            )
        )
    if supplier_id is not None:
        qs = qs.filter(supplier_id=supplier_id)
    if consumable_id is not None:
        qs = qs.filter(consumable_id=consumable_id)
    if asset_id is not None:
        qs = qs.filter(asset_id=asset_id)
    if item_kind:
        kind_clean = item_kind.strip().upper()
        if kind_clean == "CONSUMABLE":
            qs = qs.filter(consumable_id__isnull=False)
        elif kind_clean in {"ASSET", "EQUIPMENT"}:
            qs = qs.filter(asset_id__isnull=False)
        else:
            raise ValidationDomainError(
                "item_kind filter must be 'CONSUMABLE' or 'ASSET'."
            )
    if date_from is not None and date_to is not None and date_from > date_to:
        raise ValidationDomainError("date_from cannot be later than date_to.")
    if date_from is not None:
        qs = qs.filter(purchase_date__gte=date_from)
    if date_to is not None:
        qs = qs.filter(purchase_date__lte=date_to)
    clean_search = search.strip()
    if clean_search:
        sup_ids = (
            Supplier.objects.for_tenant(validated)
            .filter(name__icontains=clean_search)
            .values_list("id", flat=True)
        )
        c_ids = (
            Consumable.objects.for_tenant(validated)
            .filter(Q(sku__icontains=clean_search) | Q(name__icontains=clean_search))
            .values_list("id", flat=True)
        )
        a_ids = (
            Asset.objects.for_tenant(validated)
            .filter(
                Q(asset_code__icontains=clean_search) | Q(name__icontains=clean_search)
            )
            .values_list("id", flat=True)
        )
        qs = qs.filter(
            Q(invoice_reference__icontains=clean_search)
            | Q(supplier_id__in=sup_ids)
            | Q(consumable_id__in=c_ids)
            | Q(asset_id__in=a_ids)
        )
    return qs.order_by("-purchase_date", "-created_at", "-id")


def get_purchase_record_for_scope(
    *,
    tenant_id: uuid.UUID,
    purchase_id: uuid.UUID,
    scope: ScopeResolver | None,
) -> PurchaseRecord:
    """Fetch a PurchaseRecord enforcing tenant isolation (404) & scope (403)."""
    validated = require_matching_tenant(tenant_id)
    purchase = (
        PurchaseRecord.objects.for_tenant(validated).filter(id=purchase_id).first()
    )
    if purchase is None:
        raise ResourceNotFoundDomainError("Purchase record was not found.")
    if scope is not None:
        from apps.labops.services.documents import purchase_allowed_in_scope

        if not purchase_allowed_in_scope(
            tenant_id=validated, purchase=purchase, scope=scope
        ):
            raise PermissionDeniedDomainError(
                "Access to this purchase record lies outside your institutional scope."
            )
    return cast(PurchaseRecord, purchase)


def build_purchase_record_context(
    *,
    tenant_id: uuid.UUID,
    purchases: list[PurchaseRecord],
) -> dict[str, Any]:
    """Batch-load suppliers, consumables, assets, files, actors & linked receipts."""
    if not purchases:
        return {
            "suppliers": {},
            "consumables": {},
            "assets": {},
            "files": {},
            "memberships": {},
            "linked_transactions": {},
            "linked_transactions_by_purchase": {},
            "received_quantities": {},
            "locations": {},
        }
    p_ids = [p.id for p in purchases]
    sup_ids = {p.supplier_id for p in purchases}
    c_ids = {p.consumable_id for p in purchases if p.consumable_id is not None}
    a_ids = {p.asset_id for p in purchases if p.asset_id is not None}
    f_ids = {p.invoice_file_id for p in purchases if p.invoice_file_id is not None}
    m_ids = {p.recorded_by_membership_id for p in purchases}

    suppliers = {
        s.id: s for s in Supplier.objects.for_tenant(tenant_id).filter(id__in=sup_ids)
    }
    consumables = (
        {c.id: c for c in Consumable.objects.for_tenant(tenant_id).filter(id__in=c_ids)}
        if c_ids
        else {}
    )
    assets = (
        {a.id: a for a in Asset.objects.for_tenant(tenant_id).filter(id__in=a_ids)}
        if a_ids
        else {}
    )
    files = (
        {f.id: f for f in FileRecord.objects.for_tenant(tenant_id).filter(id__in=f_ids)}
        if f_ids
        else {}
    )
    memberships = {
        m.id: m
        for m in Membership.objects.filter(
            tenant_id=tenant_id, id__in=m_ids
        ).select_related("user")
    }
    linked_transactions: dict[uuid.UUID, StockTransaction] = {}
    linked_transactions_by_purchase: dict[uuid.UUID, list[StockTransaction]] = {
        pid: [] for pid in p_ids
    }
    received_quantities: dict[uuid.UUID, Decimal] = {
        pid: Decimal("0.000") for pid in p_ids
    }
    loc_ids: set[uuid.UUID] = set()
    for tx in (
        StockTransaction.objects.for_tenant(tenant_id)
        .filter(
            purchase_record_id__in=p_ids,
            transaction_type=StockTransactionType.RECEIPT,
        )
        .order_by("created_at", "id")
    ):
        if tx.purchase_record_id is not None:
            linked_transactions[tx.purchase_record_id] = tx
            linked_transactions_by_purchase.setdefault(
                tx.purchase_record_id, []
            ).append(tx)
            received_quantities[tx.purchase_record_id] = (
                received_quantities.get(tx.purchase_record_id, Decimal("0.000"))
                + Decimal(tx.delta_quantity)
            ).quantize(Decimal("0.001"))
            loc_ids.add(tx.location_id)
    locations = (
        {
            loc.id: loc
            for loc in InventoryLocation.objects.for_tenant(tenant_id).filter(
                id__in=loc_ids
            )
        }
        if loc_ids
        else {}
    )
    return {
        "suppliers": suppliers,
        "consumables": consumables,
        "assets": assets,
        "files": files,
        "memberships": memberships,
        "linked_transactions": linked_transactions,
        "linked_transactions_by_purchase": linked_transactions_by_purchase,
        "received_quantities": received_quantities,
        "locations": locations,
    }


# ---------------------------------------------------------------------------
# M4.6 Bookings & Bulk Imports Selectors
# ---------------------------------------------------------------------------


def _scoped_laboratories_for_scope(
    *, tenant_id: uuid.UUID, scope: ScopeResolver | None
) -> QuerySet[Laboratory, Laboratory]:
    qs = cast(
        QuerySet[Laboratory, Laboratory], Laboratory.objects.for_tenant(tenant_id)
    )
    if scope is not None:
        qs = cast(QuerySet[Laboratory, Laboratory], scope.filter_queryset(qs))
    return qs


def _scoped_bookings_queryset(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
) -> QuerySet[Booking, Booking]:
    qs = cast(QuerySet[Booking, Booking], Booking.objects.for_tenant(tenant_id))
    if scope is None or scope.scope_level == ScopeLevel.TENANT:
        return qs
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        return qs.filter(requested_by_membership_id=scope.membership.id)
    scoped_lab_ids = _scoped_laboratories_for_scope(
        tenant_id=tenant_id, scope=scope
    ).values_list("id", flat=True)
    scoped_asset_ids = _scoped_assets_queryset(
        tenant_id=tenant_id, scope=scope
    ).values_list("id", flat=True)
    return qs.filter(
        Q(
            resource_type=BookingResourceType.LABORATORY,
            laboratory_id__in=scoped_lab_ids,
        )
        | Q(
            resource_type=BookingResourceType.ASSET,
            asset_id__in=scoped_asset_ids,
        )
    )


def booking_allowed_in_scope(
    *,
    tenant_id: uuid.UUID,
    booking: Booking,
    scope: ScopeResolver | None,
) -> bool:
    """Return True when booking falls cleanly inside caller institutional scope."""
    validated = require_matching_tenant(tenant_id)
    if scope is None or scope.scope_level == ScopeLevel.TENANT:
        return True
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        return bool(booking.requested_by_membership_id == scope.membership.id)
    return (
        _scoped_bookings_queryset(tenant_id=validated, scope=scope)
        .filter(id=booking.id)
        .exists()
    )


def list_bookings(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None = None,
    resource_type: str | None = None,
    status: str | None = None,
    laboratory_id: uuid.UUID | None = None,
    asset_id: uuid.UUID | None = None,
    research_project_id: uuid.UUID | None = None,
    requested_by_membership_id: uuid.UUID | None = None,
    starts_after: datetime | None = None,
    ends_before: datetime | None = None,
    impact_flagged: bool | None = None,
    search: str = "",
) -> QuerySet[Booking, Booking]:
    """Return tenant- & scope-isolated bookings ordered cleanly for schedules."""
    validated = require_matching_tenant(tenant_id)
    qs = _scoped_bookings_queryset(tenant_id=validated, scope=scope)

    if resource_type:
        r_clean = resource_type.strip().upper()
        if r_clean not in BookingResourceType.values:
            raise ValidationDomainError(
                f"Invalid booking resource_type filter '{resource_type}'."
            )
        qs = qs.filter(resource_type=r_clean)

    if status:
        s_clean = status.strip().upper()
        if s_clean not in BookingStatus.values:
            raise ValidationDomainError(f"Invalid booking status filter '{status}'.")
        qs = qs.filter(status=s_clean)

    if laboratory_id is not None:
        if (
            resource_type
            and resource_type.strip().upper() == BookingResourceType.LABORATORY
        ):
            qs = qs.filter(laboratory_id=laboratory_id)
        else:
            lab_asset_ids = (
                Asset.objects.for_tenant(validated)
                .filter(laboratory_id=laboratory_id)
                .values_list("id", flat=True)
            )
            qs = qs.filter(
                Q(laboratory_id=laboratory_id) | Q(asset_id__in=lab_asset_ids)
            )

    if asset_id is not None:
        qs = qs.filter(asset_id=asset_id)

    if research_project_id is not None:
        qs = qs.filter(research_project_id=research_project_id)

    if requested_by_membership_id is not None:
        qs = qs.filter(requested_by_membership_id=requested_by_membership_id)

    if starts_after is not None:
        qs = qs.filter(ends_at__gt=starts_after)

    if ends_before is not None:
        qs = qs.filter(starts_at__lt=ends_before)

    if impact_flagged is not None:
        qs = qs.filter(impact_flagged=impact_flagged)

    clean_search = search.strip()
    if clean_search:
        lab_ids = (
            Laboratory.objects.for_tenant(validated)
            .filter(Q(code__icontains=clean_search) | Q(name__icontains=clean_search))
            .values_list("id", flat=True)
        )
        asset_ids = (
            Asset.objects.for_tenant(validated)
            .filter(
                Q(asset_code__icontains=clean_search) | Q(name__icontains=clean_search)
            )
            .values_list("id", flat=True)
        )
        qs = qs.filter(
            Q(purpose__icontains=clean_search)
            | Q(laboratory_id__in=lab_ids)
            | Q(asset_id__in=asset_ids)
        )

    return qs.order_by("-starts_at", "-created_at", "-id")


def get_booking_for_scope(
    *,
    tenant_id: uuid.UUID,
    booking_id: uuid.UUID,
    scope: ScopeResolver | None,
) -> Booking:
    """Fetch single Booking enforcing tenant existence and institutional scope."""
    validated = require_matching_tenant(tenant_id)
    booking = cast(
        Booking | None,
        Booking.objects.for_tenant(validated).filter(id=booking_id).first(),
    )
    if booking is None:
        raise ResourceNotFoundDomainError("Booking was not found.")
    if not booking_allowed_in_scope(tenant_id=validated, booking=booking, scope=scope):
        raise PermissionDeniedDomainError(
            "Requested booking lies outside your institutional scope."
        )
    return booking


def build_booking_context(
    *,
    tenant_id: uuid.UUID,
    bookings: list[Booking],
) -> dict[str, Any]:
    """Hydrate related labs, assets, approvers, timeline events, & linked projects."""
    validated = require_matching_tenant(tenant_id)
    if not bookings:
        return {
            "laboratories": {},
            "assets": {},
            "memberships": {},
            "approvals": {},
            "audit_events": {},
            "research_projects": {},
        }

    booking_ids = [b.id for b in bookings]
    asset_ids = {b.asset_id for b in bookings if b.asset_id is not None}
    assets: dict[uuid.UUID, Asset] = {}
    if asset_ids:
        assets = {
            a.id: a
            for a in Asset.objects.for_tenant(validated).filter(id__in=asset_ids)
        }

    lab_ids = {b.laboratory_id for b in bookings if b.laboratory_id is not None}
    for asset in assets.values():
        lab_ids.add(asset.laboratory_id)
    laboratories: dict[uuid.UUID, Laboratory] = {}
    if lab_ids:
        laboratories = {
            lab.id: lab
            for lab in Laboratory.objects.for_tenant(validated).filter(id__in=lab_ids)
        }

    approvals_by_booking: dict[uuid.UUID, list[BookingApproval]] = {
        bid: [] for bid in booking_ids
    }
    membership_ids: set[uuid.UUID] = {
        b.requested_by_membership_id for b in bookings if b.requested_by_membership_id
    }
    for appr in (
        BookingApproval.objects.for_tenant(validated)
        .filter(booking_id__in=booking_ids)
        .order_by("decided_at", "id")
    ):
        approvals_by_booking.setdefault(appr.booking_id, []).append(appr)
        membership_ids.add(appr.decided_by_membership_id)

    audit_events_by_booking: dict[uuid.UUID, list[AuditLog]] = {
        bid: [] for bid in booking_ids
    }
    for evt in (
        AuditLog.objects.for_tenant(validated)
        .filter(resource_type="booking", resource_id__in=booking_ids)
        .order_by("created_at", "id")
    ):
        if evt.resource_id is not None:
            audit_events_by_booking.setdefault(evt.resource_id, []).append(evt)
        if evt.actor_membership_id is not None:
            membership_ids.add(evt.actor_membership_id)

    memberships: dict[uuid.UUID, Membership] = {}
    if membership_ids:
        memberships = {
            m.id: m
            for m in Membership.objects.for_tenant(validated)
            .select_related("user")
            .filter(id__in=membership_ids)
        }

    project_ids = {b.research_project_id for b in bookings if b.research_project_id}
    research_projects: dict[uuid.UUID, ResearchProjectSummary] = (
        get_research_project_summaries_by_ids(
            tenant_id=validated,
            project_ids=project_ids,
        )
    )

    return {
        "laboratories": laboratories,
        "assets": assets,
        "memberships": memberships,
        "approvals": approvals_by_booking,
        "audit_events": audit_events_by_booking,
        "research_projects": research_projects,
    }


def _extract_import_scope_targets(
    job: ImportJob,
) -> list[tuple[uuid.UUID | None, uuid.UUID | None]]:
    summary = job.error_summary if isinstance(job.error_summary, dict) else {}
    raw_targets = summary.get("scope_targets")
    if not isinstance(raw_targets, list):
        return []
    targets: list[tuple[uuid.UUID | None, uuid.UUID | None]] = []
    for entry in raw_targets:
        if not isinstance(entry, dict):
            continue
        raw_campus = entry.get("campus_id")
        raw_dept = entry.get("department_id")
        try:
            c_id = uuid.UUID(str(raw_campus)) if raw_campus else None
            d_id = uuid.UUID(str(raw_dept)) if raw_dept else None
        except ValueError:
            continue
        targets.append((c_id, d_id))
    return targets


def import_job_allowed_in_scope(
    *,
    tenant_id: uuid.UUID,
    job: ImportJob,
    scope: ScopeResolver | None,
) -> bool:
    """Enforce tenant, owner, and target-unit scope isolation on ImportJob."""
    validated = require_matching_tenant(tenant_id)
    if scope is None or scope.scope_level == ScopeLevel.TENANT:
        return True
    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        return bool(job.initiated_by_membership_id == scope.membership.id)

    targets = _extract_import_scope_targets(job)
    if targets:
        return all(
            c_id is not None
            and scope.allows_location(campus_id=c_id, department_id=d_id)
            for c_id, d_id in targets
        )

    if job.initiated_by_membership_id == scope.membership.id:
        return True

    allowed_mids = resolve_unreceived_purchase_recorder_ids(
        tenant_id=validated, scope=scope
    )
    return job.initiated_by_membership_id in allowed_mids


def list_import_jobs(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None = None,
    import_type: str | None = None,
    status: str | None = None,
) -> list[ImportJob]:
    """List ImportJobs isolated cleanly by tenant and caller institutional scope."""
    validated = require_matching_tenant(tenant_id)
    qs = cast(QuerySet[ImportJob, ImportJob], ImportJob.objects.for_tenant(validated))
    if import_type:
        qs = qs.filter(import_type=import_type.strip().upper())
    if status:
        s_clean = status.strip().upper()
        if s_clean not in ImportJobStatus.values:
            raise ValidationDomainError(f"Invalid import job status '{status}'.")
        qs = qs.filter(status=s_clean)
    rows = list(qs.order_by("-created_at", "-id"))
    if scope is None or scope.scope_level == ScopeLevel.TENANT:
        return rows
    return [
        job
        for job in rows
        if import_job_allowed_in_scope(tenant_id=validated, job=job, scope=scope)
    ]


def get_import_job_for_scope(
    *,
    tenant_id: uuid.UUID,
    job_id: uuid.UUID,
    scope: ScopeResolver | None,
) -> ImportJob:
    """Fetch single ImportJob enforcing tenant existence and institutional scope."""
    validated = require_matching_tenant(tenant_id)
    job = cast(
        ImportJob | None,
        ImportJob.objects.for_tenant(validated).filter(id=job_id).first(),
    )
    if job is None:
        raise ResourceNotFoundDomainError("Import job was not found.")
    if not import_job_allowed_in_scope(tenant_id=validated, job=job, scope=scope):
        raise PermissionDeniedDomainError(
            "Requested import job lies outside your institutional scope."
        )
    return job


def build_import_job_context(
    *,
    tenant_id: uuid.UUID,
    jobs: list[ImportJob],
) -> dict[str, Any]:
    """Hydrate source/error FileRecords and initiating Memberships without N+1."""
    validated = require_matching_tenant(tenant_id)
    if not jobs:
        return {"files": {}, "memberships": {}}

    file_ids: set[uuid.UUID] = set()
    membership_ids: set[uuid.UUID] = set()
    for job in jobs:
        file_ids.add(job.source_file_id)
        if job.error_report_file_id is not None:
            file_ids.add(job.error_report_file_id)
        membership_ids.add(job.initiated_by_membership_id)

    files: dict[uuid.UUID, FileRecord] = {}
    if file_ids:
        files = {
            f.id: f
            for f in FileRecord.objects.for_tenant(validated).filter(id__in=file_ids)
        }

    memberships: dict[uuid.UUID, Membership] = {}
    if membership_ids:
        memberships = {
            m.id: m
            for m in Membership.objects.for_tenant(validated)
            .select_related("user")
            .filter(id__in=membership_ids)
        }

    return {"files": files, "memberships": memberships}
