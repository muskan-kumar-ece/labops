"""Fail-closed, scope-enforced read selectors for LabOps M4.3 entities."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, cast

from django.db.models import Q, QuerySet

from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.documents.models import FileRecord
from apps.labops.concurrency import require_matching_tenant
from apps.labops.enums import AssetBookingMode, AssetOperationalStatus, LaboratoryStatus
from apps.labops.models import (
    Asset,
    AssetAssignment,
    AssetCategory,
    AssetDocument,
    AssetStatusHistory,
    AssetTransfer,
    Laboratory,
    LaboratoryType,
    Supplier,
)
from apps.permissions.evaluator import ScopeResolver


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
