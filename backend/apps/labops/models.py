"""Foundational 25 LabOps domain models (DATA_DICTIONARY.md §4.1-4.25).

Strict Tier-3 tenant isolation (`FORCE RLS` + composite FKs in migration 0002),
UUIDv7 primary keys, GOV-009 `FOLLOW_LAB_LOCK` defaults, GOV-003 non-retired
asset lifecycle alignment, and defense-in-depth immutability guards.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import date, datetime
from decimal import Decimal
from typing import Any, NoReturn

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower, Trim
from django.utils import timezone

from apps.audit.models import (
    AppendOnlyTenantManager,
    AppendOnlyViolationError,
)
from apps.core.models import (
    TenantBaseModel,
    TenantCreatedModel,
    TenantScopedManager,
    TenantScopedModel,
    TenantScopedQuerySet,
    extract_save_flags,
)
from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from apps.labops.enums import (
    AssetBookingMode,
    AssetCondition,
    AssetDocumentType,
    AssetOperationalStatus,
    BookingApprovalDecision,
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


def _check_append_only_save(instance: models.Model, *args: Any, **kwargs: Any) -> None:
    force_update, _ = extract_save_flags(args, kwargs)
    if not instance._state.adding or force_update:
        raise AppendOnlyViolationError(
            f"{instance.__class__.__name__} is append-only; UPDATE is prohibited."
        )


def _raise_append_only_delete(model_cls: type[models.Model]) -> NoReturn:
    raise AppendOnlyViolationError(
        f"{model_cls.__name__} is append-only; DELETE is prohibited."
    )


def _reject_calibration_upsert(kwargs: dict[str, Any]) -> None:
    if kwargs.get("update_conflicts"):
        raise AppendOnlyViolationError(
            "CalibrationRecord is append-only; bulk upsert "
            "(update_conflicts) is prohibited."
        )


class CalibrationRecordQuerySet(TenantScopedQuerySet):
    """QuerySet blocking CalibrationRecord mutations except is_latest=False."""

    def bulk_create(
        self,
        objs: Iterable[Any],
        *args: Any,
        **kwargs: Any,
    ) -> list[Any]:
        _reject_calibration_upsert(kwargs)
        return super().bulk_create(objs, *args, **kwargs)

    def update(self, **kwargs: Any) -> int:
        if list(kwargs.keys()) != ["is_latest"] or kwargs["is_latest"] is not False:
            raise AppendOnlyViolationError(
                "CalibrationRecord is immutable; only superseding "
                "is_latest=False is permitted."
            )
        return super().update(**kwargs)

    def bulk_update(
        self,
        objs: Iterable[Any],
        fields: Iterable[str],
        batch_size: int | None = None,
    ) -> int:
        raise AppendOnlyViolationError(
            "CalibrationRecord prohibits bulk_update(); use "
            "filter(...).update(is_latest=False) or save(update_fields=['is_latest'])."
        )

    def delete(self) -> tuple[int, dict[str, int]]:
        raise AppendOnlyViolationError(
            "CalibrationRecord is append-only; DELETE is prohibited."
        )


class CalibrationRecordManager(TenantScopedManager):
    """Fail-closed manager allowing only CalibrationRecord is_latest supersession."""

    def get_queryset(self) -> CalibrationRecordQuerySet:
        qs = CalibrationRecordQuerySet(self.model, using=self._db)
        bound = active_tenant_id()
        if bound is None:
            raise TenantContextMissingError(
                f"{self.model.__name__} accessed outside tenant_context()."
            )
        return qs.filter(tenant_id=bound)

    def for_tenant(self, tenant_id: uuid.UUID | str) -> CalibrationRecordQuerySet:
        validated = coerce_uuid(tenant_id)
        bound = active_tenant_id()
        if bound is None:
            raise TenantContextMissingError(
                f"{self.model.__name__}.objects.for_tenant() requires "
                "active tenant_context()."
            )
        if bound != validated:
            raise TenantContextMissingError(
                "Requested tenant_id does not match active tenant_context()."
            )
        return CalibrationRecordQuerySet(self.model, using=self._db).filter(
            tenant_id=validated
        )

    def bulk_create(
        self,
        objs: Iterable[Any],
        *args: Any,
        **kwargs: Any,
    ) -> list[Any]:
        _reject_calibration_upsert(kwargs)
        return super().bulk_create(objs, *args, **kwargs)

    def update(self, **kwargs: Any) -> int:
        return self.get_queryset().update(**kwargs)

    def bulk_update(
        self,
        objs: Iterable[Any],
        fields: Iterable[str],
        batch_size: int | None = None,
    ) -> int:
        raise AppendOnlyViolationError(
            "CalibrationRecord prohibits bulk_update(); use "
            "filter(...).update(is_latest=False) or save(update_fields=['is_latest'])."
        )

    def delete(self) -> tuple[int, dict[str, int]]:
        raise AppendOnlyViolationError(
            "CalibrationRecord is append-only; DELETE is prohibited."
        )


# ---------------------------------------------------------------------------
# §4.1 - §4.2: Laboratories
# ---------------------------------------------------------------------------


class LaboratoryType(TenantBaseModel):
    """Tenant-configurable laboratory categories (DATA_DICTIONARY §4.1)."""

    name: models.CharField[str, str] = models.CharField(max_length=100)
    code: models.CharField[str, str] = models.CharField(max_length=32)
    description: models.TextField[str, str] = models.TextField(default="", blank=True)
    is_active: models.BooleanField[bool, bool] = models.BooleanField(default=True)

    class Meta:
        base_manager_name = "objects"
        db_table = "laboratory_types"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_lab_types_tenant_id_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "code"],
                name="uq_lab_types_tenant_code",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "is_active"], name="idx_lab_types_active"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.code} - {self.name}"


class Laboratory(TenantScopedModel):
    """Physical laboratory assigned to campus & department (DD §4.2, GOV-009)."""

    campus_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    department_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    laboratory_type_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    code: models.CharField[str, str] = models.CharField(max_length=40)
    name: models.CharField[str, str] = models.CharField(max_length=160)
    room_number: models.CharField[str, str] = models.CharField(
        max_length=60, default="", blank=True
    )
    capacity: models.IntegerField[int, int] = models.IntegerField(default=0)
    incharge_membership_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    is_bookable: models.BooleanField[bool, bool] = models.BooleanField(default=True)
    lock_contained_assets: models.BooleanField[bool, bool] = models.BooleanField(
        default=True
    )
    status: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=LaboratoryStatus.choices,
        default=LaboratoryStatus.ACTIVE,
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "laboratories"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_laboratories_tenant_id_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "campus_id", "department_id", "id"],
                name="uq_laboratories_tenant_campus_dept_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "campus_id", "code"],
                name="uq_laboratories_tenant_campus_code",
            ),
            models.CheckConstraint(
                condition=Q(status__in=LaboratoryStatus.values),
                name="chk_laboratories_status",
            ),
            models.CheckConstraint(
                condition=Q(capacity__gte=0),
                name="chk_laboratories_capacity",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "campus_id", "department_id", "status"],
                name="idx_laboratories_scope",
            ),
            models.Index(
                fields=["tenant_id", "incharge_membership_id"],
                name="idx_laboratories_incharge",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.capacity is not None and self.capacity < 0:
            raise ValidationError({"capacity": "Capacity cannot be negative."})

    def __str__(self) -> str:
        return f"{self.code} - {self.name}"


# ---------------------------------------------------------------------------
# §4.3 - §4.8: Equipment & Assets
# ---------------------------------------------------------------------------


class AssetCategory(TenantBaseModel):
    """Hierarchical taxonomy of laboratory equipment & instruments (DD §4.3)."""

    parent_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = models.UUIDField(
        null=True, blank=True
    )
    name: models.CharField[str, str] = models.CharField(max_length=120)
    code: models.CharField[str, str] = models.CharField(max_length=40)
    requires_calibration: models.BooleanField[bool, bool] = models.BooleanField(
        default=False
    )
    is_active: models.BooleanField[bool, bool] = models.BooleanField(default=True)

    class Meta:
        base_manager_name = "objects"
        db_table = "asset_categories"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_asset_categories_tenant_id_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "code"],
                name="uq_asset_categories_tenant_code",
            ),
            models.CheckConstraint(
                condition=Q(parent_id__isnull=True) | ~Q(parent_id=F("id")),
                name="chk_asset_categories_not_self",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "parent_id"],
                name="idx_asset_categories_parent",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.parent_id is not None and self.parent_id == self.id:
            raise ValidationError({"parent_id": "Category cannot be its own parent."})

    def __str__(self) -> str:
        return f"{self.code} - {self.name}"


class Asset(TenantScopedModel):
    """Authoritative equipment & capital asset registry (DD §4.4, GOV-003/009)."""

    campus_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    department_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    laboratory_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    category_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    supplier_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    asset_code: models.CharField[str, str] = models.CharField(max_length=64)
    name: models.CharField[str, str] = models.CharField(max_length=200)
    manufacturer: models.CharField[str, str] = models.CharField(
        max_length=120, default="", blank=True
    )
    model_number: models.CharField[str, str] = models.CharField(
        max_length=120, default="", blank=True
    )
    serial_number: models.CharField[str, str] = models.CharField(
        max_length=120, default="", blank=True
    )
    purchase_date: models.DateField[date | None, date | None] = models.DateField(
        null=True, blank=True
    )
    purchase_cost_paise: models.BigIntegerField[int | None, int | None] = (
        models.BigIntegerField(null=True, blank=True)
    )
    warranty_expiry: models.DateField[date | None, date | None] = models.DateField(
        null=True, blank=True
    )
    condition: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=AssetCondition.choices,
        default=AssetCondition.GOOD,
    )
    operational_status: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=AssetOperationalStatus.choices,
        default=AssetOperationalStatus.ACTIVE,
    )
    qr_identifier: models.CharField[str, str] = models.CharField(max_length=64)
    is_bookable: models.BooleanField[bool, bool] = models.BooleanField(default=True)
    booking_mode: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=AssetBookingMode.choices,
        default=AssetBookingMode.FOLLOW_LAB_LOCK,
    )
    specifications: models.TextField[str, str] = models.TextField(
        default="", blank=True
    )
    created_by_membership_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "assets"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_assets_tenant_id_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "asset_code"],
                name="uq_assets_tenant_code",
            ),
            models.UniqueConstraint(
                fields=["qr_identifier"],
                name="uq_assets_qr",
            ),
            models.CheckConstraint(
                condition=(
                    Q(purchase_cost_paise__isnull=True) | Q(purchase_cost_paise__gte=0)
                ),
                name="chk_assets_cost_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(operational_status__in=AssetOperationalStatus.values),
                name="chk_assets_operational_status",
            ),
            models.CheckConstraint(
                condition=Q(condition__in=AssetCondition.values),
                name="chk_assets_condition",
            ),
            models.CheckConstraint(
                condition=Q(booking_mode__in=AssetBookingMode.values),
                name="chk_assets_booking_mode",
            ),
        ]
        indexes = [
            models.Index(
                fields=[
                    "tenant_id",
                    "campus_id",
                    "department_id",
                    "operational_status",
                ],
                name="idx_assets_tenant_scope",
            ),
            models.Index(
                fields=["tenant_id", "laboratory_id", "operational_status"],
                name="idx_assets_lab",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if not (self.asset_code or "").strip():
            raise ValidationError({"asset_code": "Asset code cannot be blank."})
        if not (self.name or "").strip():
            raise ValidationError({"name": "Asset name cannot be blank."})
        if not (self.qr_identifier or "").strip():
            raise ValidationError({"qr_identifier": "QR identifier cannot be blank."})
        if self.purchase_cost_paise is not None and self.purchase_cost_paise < 0:
            raise ValidationError(
                {"purchase_cost_paise": "Purchase cost cannot be negative."}
            )

    def __str__(self) -> str:
        return f"{self.asset_code} - {self.name}"


class AssetDocument(TenantCreatedModel):
    """Links manuals, invoices, and datasheets to an asset (DD §4.5)."""

    asset_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    file_record_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    document_type: models.CharField[str, str] = models.CharField(
        max_length=32,
        choices=AssetDocumentType.choices,
        default=AssetDocumentType.MANUAL,
    )
    title: models.CharField[str, str] = models.CharField(max_length=160)

    class Meta:
        base_manager_name = "objects"
        db_table = "asset_documents"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "asset_id", "file_record_id"],
                name="uq_asset_documents_pair",
            ),
            models.CheckConstraint(
                condition=Q(document_type__in=AssetDocumentType.values),
                name="chk_asset_documents_type",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "asset_id"],
                name="idx_asset_documents_asset",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.document_type}: {self.title}"


class AssetAssignment(TenantBaseModel):
    """Custodian / responsible staff assignment log for assets (DD §4.6)."""

    asset_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    assignee_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    assigned_by_membership_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    assigned_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now
    )
    unassigned_at: models.DateTimeField[datetime | None, datetime | None] = (
        models.DateTimeField(null=True, blank=True)
    )
    notes: models.TextField[str, str] = models.TextField(default="", blank=True)

    class Meta:
        base_manager_name = "objects"
        db_table = "asset_assignments"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "asset_id"],
                condition=Q(unassigned_at__isnull=True),
                name="uq_asset_active_custodian",
            ),
            models.CheckConstraint(
                condition=(
                    Q(unassigned_at__isnull=True)
                    | Q(unassigned_at__gte=F("assigned_at"))
                ),
                name="chk_asset_assignments_dates",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "asset_id", "-assigned_at"],
                name="idx_asset_assignments_asset",
            ),
            models.Index(
                fields=["tenant_id", "assignee_membership_id"],
                name="idx_asset_assignments_assignee",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if (
            self.unassigned_at is not None
            and self.assigned_at is not None
            and self.unassigned_at < self.assigned_at
        ):
            raise ValidationError(
                {"unassigned_at": "Unassigned timestamp cannot precede assigned_at."}
            )

    def __str__(self) -> str:
        return f"Assignment {self.asset_id} -> {self.assignee_membership_id}"


class AssetTransfer(TenantBaseModel):
    """Immutable log of physical asset transfers across laboratories (DD §4.7)."""

    asset_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    from_laboratory_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    to_laboratory_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    transferred_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )
    reason: models.TextField[str, str] = models.TextField(default="", blank=True)
    transferred_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now
    )

    objects = AppendOnlyTenantManager()

    class Meta:
        base_manager_name = "objects"
        db_table = "asset_transfers"
        constraints = [
            models.CheckConstraint(
                condition=~Q(from_laboratory_id=F("to_laboratory_id")),
                name="chk_asset_transfers_diff_labs",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "asset_id", "-transferred_at"],
                name="idx_asset_transfers_asset",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if (
            self.from_laboratory_id is not None
            and self.to_laboratory_id is not None
            and self.from_laboratory_id == self.to_laboratory_id
        ):
            raise ValidationError(
                {"to_laboratory_id": "Destination laboratory must differ from source."}
            )

    def save(self, *args: Any, **kwargs: Any) -> None:
        _check_append_only_save(self, *args, **kwargs)
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        return _raise_append_only_delete(self.__class__)

    def __str__(self) -> str:
        return (
            f"Transfer {self.asset_id}: "
            f"{self.from_laboratory_id} -> {self.to_laboratory_id}"
        )


class AssetStatusHistory(TenantBaseModel):
    """Immutable log of asset lifecycle & condition transitions (DD §4.8, ADR-011)."""

    asset_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    from_status: models.CharField[str | None, str | None] = models.CharField(  # noqa: DJ001
        max_length=24,
        choices=AssetOperationalStatus.choices,
        null=True,
        blank=True,
    )
    to_status: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=AssetOperationalStatus.choices,
    )
    from_condition: models.CharField[str | None, str | None] = models.CharField(  # noqa: DJ001
        max_length=20,
        choices=AssetCondition.choices,
        null=True,
        blank=True,
    )
    to_condition: models.CharField[str | None, str | None] = models.CharField(  # noqa: DJ001
        max_length=20,
        choices=AssetCondition.choices,
        null=True,
        blank=True,
    )
    changed_by_membership_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    reason: models.TextField[str, str] = models.TextField(default="", blank=True)
    changed_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now
    )

    objects = AppendOnlyTenantManager()

    class Meta:
        base_manager_name = "objects"
        db_table = "asset_status_history"
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(from_status__isnull=True)
                    | Q(from_status__in=AssetOperationalStatus.values)
                ),
                name="chk_asset_status_history_from_status",
            ),
            models.CheckConstraint(
                condition=Q(to_status__in=AssetOperationalStatus.values),
                name="chk_asset_status_history_to_status",
            ),
            models.CheckConstraint(
                condition=(
                    Q(from_condition__isnull=True)
                    | Q(from_condition__in=AssetCondition.values)
                ),
                name="chk_asset_status_history_from_cond",
            ),
            models.CheckConstraint(
                condition=(
                    Q(to_condition__isnull=True)
                    | Q(to_condition__in=AssetCondition.values)
                ),
                name="chk_asset_status_history_to_cond",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "asset_id", "-changed_at"],
                name="idx_asset_status_hist_asset",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        for fname in ("from_status", "from_condition", "to_condition"):
            if getattr(self, fname) == "":
                raise ValidationError(
                    {fname: "Optional status/condition cannot be empty; use null."}
                )

    def save(self, *args: Any, **kwargs: Any) -> None:
        _check_append_only_save(self, *args, **kwargs)
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        return _raise_append_only_delete(self.__class__)

    def __str__(self) -> str:
        return f"Asset {self.asset_id}: {self.from_status or '*'} -> {self.to_status}"


# ---------------------------------------------------------------------------
# §4.9 - §4.12: Maintenance
# ---------------------------------------------------------------------------


class MaintenanceTicket(TenantScopedModel):
    """Corrective fault reports and repair work requests (DD §4.9)."""

    asset_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    laboratory_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    ticket_number: models.CharField[str, str] = models.CharField(max_length=32)
    title: models.CharField[str, str] = models.CharField(max_length=200)
    description: models.TextField[str, str] = models.TextField()
    priority: models.CharField[str, str] = models.CharField(
        max_length=16,
        choices=MaintenancePriority.choices,
        default=MaintenancePriority.MEDIUM,
    )
    status: models.CharField[str, str] = models.CharField(
        max_length=24,
        choices=MaintenanceTicketStatus.choices,
        default=MaintenanceTicketStatus.OPEN,
    )
    reported_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )
    reported_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now
    )
    resolved_at: models.DateTimeField[datetime | None, datetime | None] = (
        models.DateTimeField(null=True, blank=True)
    )
    closed_at: models.DateTimeField[datetime | None, datetime | None] = (
        models.DateTimeField(null=True, blank=True)
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "maintenance_tickets"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_maint_tickets_tenant_id_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "ticket_number"],
                name="uq_maint_tickets_tenant_number",
            ),
            models.CheckConstraint(
                condition=Q(priority__in=MaintenancePriority.values),
                name="chk_maint_tickets_priority",
            ),
            models.CheckConstraint(
                condition=Q(status__in=MaintenanceTicketStatus.values),
                name="chk_maint_tickets_status",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "status", "priority", "-reported_at"],
                name="idx_tickets_tenant_status",
            ),
            models.Index(
                fields=["tenant_id", "asset_id", "-created_at"],
                name="idx_tickets_asset",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.ticket_number} ({self.status})"


class MaintenanceAssignment(TenantBaseModel):
    """Technician assignment log for maintenance tickets (DD §4.10)."""

    ticket_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    technician_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )
    assigned_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )
    is_current: models.BooleanField[bool, bool] = models.BooleanField(default=True)
    assigned_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now
    )
    notes: models.TextField[str, str] = models.TextField(default="", blank=True)

    class Meta:
        base_manager_name = "objects"
        db_table = "maintenance_assignments"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "ticket_id"],
                condition=Q(is_current=True),
                name="uq_maint_current_tech",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "technician_membership_id", "is_current"],
                name="idx_maint_assignments_tech",
            ),
        ]

    def __str__(self) -> str:
        return f"Ticket {self.ticket_id} -> {self.technician_membership_id}"


class MaintenanceRecord(TenantBaseModel):
    """Immutable repair worklogs, spare-part notes & expenses (DD §4.11)."""

    ticket_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    performed_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )
    work_summary: models.TextField[str, str] = models.TextField()
    parts_replaced: models.TextField[str, str] = models.TextField(
        default="", blank=True
    )
    repair_cost_paise: models.BigIntegerField[int, int] = models.BigIntegerField(
        default=0
    )
    external_vendor_name: models.CharField[str, str] = models.CharField(
        max_length=160, default="", blank=True
    )
    downtime_minutes: models.IntegerField[int, int] = models.IntegerField(default=0)
    performed_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now
    )

    objects = AppendOnlyTenantManager()

    class Meta:
        base_manager_name = "objects"
        db_table = "maintenance_records"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_maint_records_tenant_id_id",
            ),
            models.CheckConstraint(
                condition=Q(repair_cost_paise__gte=0),
                name="chk_maint_records_cost",
            ),
            models.CheckConstraint(
                condition=Q(downtime_minutes__gte=0),
                name="chk_maint_records_downtime",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "ticket_id", "-performed_at"],
                name="idx_maint_records_ticket",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.repair_cost_paise is not None and self.repair_cost_paise < 0:
            raise ValidationError(
                {"repair_cost_paise": "Repair cost cannot be negative."}
            )
        if self.downtime_minutes is not None and self.downtime_minutes < 0:
            raise ValidationError(
                {"downtime_minutes": "Downtime minutes cannot be negative."}
            )

    def save(self, *args: Any, **kwargs: Any) -> None:
        _check_append_only_save(self, *args, **kwargs)
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        return _raise_append_only_delete(self.__class__)

    def __str__(self) -> str:
        return f"Repair log {self.id} (ticket={self.ticket_id})"


class MaintenanceAttachment(TenantCreatedModel):
    """Links fault evidence and receipts to maintenance tickets/records (DD §4.12)."""

    ticket_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    maintenance_record_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    file_record_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    caption: models.CharField[str, str] = models.CharField(
        max_length=200, default="", blank=True
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "maintenance_attachments"
        indexes = [
            models.Index(
                fields=["tenant_id", "ticket_id"],
                name="idx_maint_attachments_ticket",
            ),
        ]

    def __str__(self) -> str:
        return f"Attachment {self.file_record_id} (ticket={self.ticket_id})"


# ---------------------------------------------------------------------------
# §4.13 - §4.14: Calibration
# ---------------------------------------------------------------------------


class CalibrationProvider(TenantCreatedModel):
    """External or internal calibration agencies/laboratories (DD §4.13)."""

    name: models.CharField[str, str] = models.CharField(max_length=160)
    accreditation_reference: models.CharField[str, str] = models.CharField(
        max_length=100, default="", blank=True
    )
    contact_name: models.CharField[str, str] = models.CharField(
        max_length=120, default="", blank=True
    )
    contact_email: models.CharField[str, str] = models.CharField(
        max_length=254, default="", blank=True
    )
    contact_phone: models.CharField[str, str] = models.CharField(
        max_length=24, default="", blank=True
    )
    is_active: models.BooleanField[bool, bool] = models.BooleanField(default=True)

    class Meta:
        base_manager_name = "objects"
        db_table = "calibration_providers"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_calib_providers_tenant_id_id",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "is_active"],
                name="idx_calib_providers_active",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class CalibrationRecord(TenantCreatedModel):
    """Immutable log of calibration events with single-is_latest flag (DD §4.14)."""

    asset_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    provider_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    certificate_number: models.CharField[str, str] = models.CharField(
        max_length=100, default="", blank=True
    )
    certificate_file_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    calibrated_at: models.DateField[date, date] = models.DateField()
    next_due_date: models.DateField[date | None, date | None] = models.DateField(
        null=True, blank=True
    )
    result: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=CalibrationResult.choices,
        default=CalibrationResult.PASS,
    )
    cost_paise: models.BigIntegerField[int, int] = models.BigIntegerField(default=0)
    is_latest: models.BooleanField[bool, bool] = models.BooleanField(default=True)
    recorded_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )
    notes: models.TextField[str, str] = models.TextField(default="", blank=True)

    objects = CalibrationRecordManager()

    class Meta:
        base_manager_name = "objects"
        db_table = "calibration_records"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "asset_id"],
                condition=Q(is_latest=True),
                name="uq_calib_latest",
            ),
            models.CheckConstraint(
                condition=Q(result__in=CalibrationResult.values),
                name="chk_calib_records_result",
            ),
            models.CheckConstraint(
                condition=(
                    Q(next_due_date__isnull=True)
                    | Q(next_due_date__gte=F("calibrated_at"))
                ),
                name="chk_calib_records_dates",
            ),
            models.CheckConstraint(
                condition=Q(cost_paise__gte=0),
                name="chk_calib_records_cost",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "next_due_date"],
                condition=Q(is_latest=True),
                name="idx_calib_due_latest",
            ),
            models.Index(
                fields=["tenant_id", "asset_id", "-calibrated_at"],
                name="idx_calib_records_asset",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if (
            self.next_due_date is not None
            and self.calibrated_at is not None
            and self.next_due_date < self.calibrated_at
        ):
            raise ValidationError(
                {"next_due_date": "Next due date cannot precede calibrated_at."}
            )
        if self.cost_paise is not None and self.cost_paise < 0:
            raise ValidationError(
                {"cost_paise": "Calibration cost cannot be negative."}
            )

    def save(self, *args: Any, **kwargs: Any) -> None:
        force_update, fields = extract_save_flags(args, kwargs)
        if (not self._state.adding or force_update) and (
            fields != {"is_latest"} or self.is_latest is not False
        ):
            raise AppendOnlyViolationError(
                "CalibrationRecord is immutable; only superseding "
                "is_latest=False is permitted."
            )
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        return _raise_append_only_delete(self.__class__)

    def __str__(self) -> str:
        return f"Calibration {self.asset_id} on {self.calibrated_at} ({self.result})"


# ---------------------------------------------------------------------------
# §4.15 - §4.20: Consumable Inventory & Atomic Ledger
# ---------------------------------------------------------------------------


class InventoryCategory(TenantBaseModel):
    """Categories for laboratory consumables (DD §4.15)."""

    name: models.CharField[str, str] = models.CharField(max_length=120)
    code: models.CharField[str, str] = models.CharField(max_length=32)
    is_active: models.BooleanField[bool, bool] = models.BooleanField(default=True)

    class Meta:
        base_manager_name = "objects"
        db_table = "inventory_categories"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_inv_categories_tenant_id_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "code"],
                name="uq_inv_categories_tenant_code",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "is_active"],
                name="idx_inv_categories_active",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.code} - {self.name}"


class Consumable(TenantScopedModel):
    """Master catalog of consumable inventory items & thresholds (DD §4.16)."""

    category_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    sku: models.CharField[str, str] = models.CharField(max_length=64)
    name: models.CharField[str, str] = models.CharField(max_length=180)
    unit_of_measure: models.CharField[str, str] = models.CharField(
        max_length=24, default="UNITS"
    )
    minimum_threshold: models.DecimalField[Decimal, Decimal] = models.DecimalField(
        max_digits=14, decimal_places=3, default=Decimal("0.000")
    )
    description: models.TextField[str, str] = models.TextField(default="", blank=True)
    is_active: models.BooleanField[bool, bool] = models.BooleanField(default=True)

    class Meta:
        base_manager_name = "objects"
        db_table = "consumables"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_consumables_tenant_id_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "sku"],
                name="uq_consumables_tenant_sku",
            ),
            models.CheckConstraint(
                condition=Q(minimum_threshold__gte=Decimal("0.000")),
                name="chk_consumables_min_threshold",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "category_id", "is_active"],
                name="idx_consumables_cat_active",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.minimum_threshold is not None and self.minimum_threshold < Decimal(
            "0.000"
        ):
            raise ValidationError(
                {"minimum_threshold": "Minimum threshold cannot be negative."}
            )

    def __str__(self) -> str:
        return f"{self.sku} - {self.name}"


class InventoryLocation(TenantBaseModel):
    """Physical stock stores and lab cabinets (DD §4.17)."""

    campus_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    department_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    laboratory_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    name: models.CharField[str, str] = models.CharField(max_length=140)
    code: models.CharField[str, str] = models.CharField(max_length=32)
    is_active: models.BooleanField[bool, bool] = models.BooleanField(default=True)

    class Meta:
        base_manager_name = "objects"
        db_table = "inventory_locations"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_inv_locations_tenant_id_id",
            ),
            models.UniqueConstraint(
                fields=["tenant_id", "campus_id", "code"],
                name="uq_inv_locations_campus_code",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "campus_id", "laboratory_id"],
                name="idx_inv_locations_scope",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.code} - {self.name}"


class InventoryBalance(TenantBaseModel):
    """Row-lockable current stock balance per consumable & location (DD §4.18)."""

    consumable_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    location_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    current_quantity: models.DecimalField[Decimal, Decimal] = models.DecimalField(
        max_digits=14, decimal_places=3, default=Decimal("0.000")
    )
    updated_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "inventory_balances"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "consumable_id", "location_id"],
                name="uq_inv_balance_item_loc",
            ),
            models.CheckConstraint(
                condition=Q(current_quantity__gte=Decimal("0.000")),
                name="chk_inv_balance_non_negative",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "location_id", "current_quantity"],
                name="idx_inv_balances_loc_qty",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.current_quantity is not None and self.current_quantity < Decimal(
            "0.000"
        ):
            raise ValidationError(
                {"current_quantity": "Inventory balance cannot be negative."}
            )

    def __str__(self) -> str:
        return (
            f"Balance {self.consumable_id}@{self.location_id}: {self.current_quantity}"
        )


class StockTransaction(TenantCreatedModel):
    """Strictly immutable, append-only stock movement ledger (DD §4.19)."""

    consumable_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    location_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    transaction_type: models.CharField[str, str] = models.CharField(
        max_length=24, choices=StockTransactionType.choices
    )
    delta_quantity: models.DecimalField[Decimal, Decimal] = models.DecimalField(
        max_digits=14, decimal_places=3
    )
    balance_after: models.DecimalField[Decimal, Decimal] = models.DecimalField(
        max_digits=14, decimal_places=3
    )
    research_project_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    purchase_record_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    performed_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )
    reference_note: models.CharField[str, str] = models.CharField(
        max_length=255, default="", blank=True
    )

    objects = AppendOnlyTenantManager()

    class Meta:
        base_manager_name = "objects"
        db_table = "stock_transactions"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_stock_tx_tenant_id_id",
            ),
            models.CheckConstraint(
                condition=~Q(delta_quantity=Decimal("0.000")),
                name="chk_stock_tx_nonzero_delta",
            ),
            models.CheckConstraint(
                condition=Q(balance_after__gte=Decimal("0.000")),
                name="chk_stock_tx_balance_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(transaction_type__in=StockTransactionType.values),
                name="chk_stock_tx_type",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "consumable_id", "location_id", "-created_at"],
                name="idx_stock_tx_history",
            ),
            models.Index(
                fields=["tenant_id", "research_project_id"],
                name="idx_stock_tx_project",
            ),
            models.Index(
                fields=["tenant_id", "purchase_record_id"],
                condition=Q(purchase_record_id__isnull=False),
                name="idx_stock_tx_purchase_record",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.delta_quantity is not None and self.delta_quantity == Decimal("0.000"):
            raise ValidationError(
                {"delta_quantity": "Delta quantity must be non-zero."}
            )
        if self.balance_after is not None and self.balance_after < Decimal("0.000"):
            raise ValidationError(
                {"balance_after": "Balance after transaction cannot be negative."}
            )

    def save(self, *args: Any, **kwargs: Any) -> None:
        _check_append_only_save(self, *args, **kwargs)
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        return _raise_append_only_delete(self.__class__)

    def __str__(self) -> str:
        return f"{self.transaction_type} {self.delta_quantity} -> {self.balance_after}"


class StockAdjustment(TenantCreatedModel):
    """Approval-gated stock variance adjustment requests (DD §4.20)."""

    consumable_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    location_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    adjustment_quantity: models.DecimalField[Decimal, Decimal] = models.DecimalField(
        max_digits=14, decimal_places=3
    )
    reason_code: models.CharField[str, str] = models.CharField(max_length=32)
    justification: models.TextField[str, str] = models.TextField()
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=StockAdjustmentStatus.choices,
        default=StockAdjustmentStatus.PENDING,
    )
    requested_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )
    approved_by_membership_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    stock_transaction_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    decided_at: models.DateTimeField[datetime | None, datetime | None] = (
        models.DateTimeField(null=True, blank=True)
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "stock_adjustments"
        constraints = [
            models.CheckConstraint(
                condition=~Q(adjustment_quantity=Decimal("0.000")),
                name="chk_stock_adj_nonzero_qty",
            ),
            models.CheckConstraint(
                condition=Q(status__in=StockAdjustmentStatus.values),
                name="chk_stock_adj_status",
            ),
            models.CheckConstraint(
                condition=(
                    Q(approved_by_membership_id__isnull=True)
                    | ~Q(approved_by_membership_id=F("requested_by_membership_id"))
                ),
                name="chk_stock_adj_distinct_approver",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "status", "-created_at"],
                name="idx_stock_adj_status",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.adjustment_quantity is not None and self.adjustment_quantity == Decimal(
            "0.000"
        ):
            raise ValidationError(
                {"adjustment_quantity": "Adjustment quantity must be non-zero."}
            )

    def __str__(self) -> str:
        return f"Adjustment {self.adjustment_quantity} ({self.status})"


# ---------------------------------------------------------------------------
# §4.21 - §4.22: Suppliers & Procurement
# ---------------------------------------------------------------------------


class Supplier(TenantCreatedModel):
    """Equipment and consumable vendor master directory (DD §4.21)."""

    name: models.CharField[str, str] = models.CharField(max_length=180)
    gstin: models.CharField[str | None, str | None] = models.CharField(  # noqa: DJ001
        max_length=15, null=True, blank=True
    )
    contact_name: models.CharField[str, str] = models.CharField(
        max_length=120, default="", blank=True
    )
    email: models.CharField[str, str] = models.CharField(
        max_length=254, default="", blank=True
    )
    phone: models.CharField[str, str] = models.CharField(
        max_length=24, default="", blank=True
    )
    address: models.TextField[str, str] = models.TextField(default="", blank=True)
    is_active: models.BooleanField[bool, bool] = models.BooleanField(default=True)

    class Meta:
        base_manager_name = "objects"
        db_table = "suppliers"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_suppliers_tenant_id_id",
            ),
            models.UniqueConstraint(
                F("tenant_id"),
                Lower(Trim("name")),
                name="uq_suppliers_tenant_name_lower",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "is_active", "name"],
                name="idx_suppliers_active_name",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        normalized = " ".join((self.name or "").split())
        if not normalized:
            raise ValidationError({"name": "Supplier name cannot be blank."})
        self.name = normalized

    def __str__(self) -> str:
        return self.name


class PurchaseRecord(TenantCreatedModel):
    """Institutional procurement records for consumables and equipment (DD §4.22)."""

    supplier_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    consumable_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    asset_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = models.UUIDField(
        null=True, blank=True
    )
    invoice_reference: models.CharField[str, str] = models.CharField(
        max_length=100, default="", blank=True
    )
    purchase_date: models.DateField[date, date] = models.DateField()
    quantity: models.DecimalField[Decimal, Decimal] = models.DecimalField(
        max_digits=14, decimal_places=3, default=Decimal("1.000")
    )
    total_cost_paise: models.BigIntegerField[int, int] = models.BigIntegerField()
    invoice_file_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    recorded_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "purchase_records"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_purchase_records_tenant_id_id",
            ),
            models.CheckConstraint(
                condition=Q(total_cost_paise__gte=0),
                name="chk_purchase_records_cost",
            ),
            models.CheckConstraint(
                condition=Q(quantity__gt=Decimal("0.000")),
                name="chk_purchase_records_qty",
            ),
            models.CheckConstraint(
                condition=(
                    Q(consumable_id__isnull=False, asset_id__isnull=True)
                    | Q(consumable_id__isnull=True, asset_id__isnull=False)
                ),
                name="chk_purchase_records_exclusive_target",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "supplier_id", "-purchase_date"],
                name="idx_purchase_records_supplier",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if (self.consumable_id is None) == (self.asset_id is None):
            raise ValidationError(
                "Purchase record must reference either a consumable_id or an asset_id."
            )
        if self.quantity is not None and self.quantity <= Decimal("0.000"):
            raise ValidationError({"quantity": "Purchase quantity must be positive."})
        if self.total_cost_paise is not None and self.total_cost_paise < 0:
            raise ValidationError(
                {"total_cost_paise": "Purchase cost cannot be negative."}
            )

    def __str__(self) -> str:
        return f"Purchase {self.invoice_reference or self.id} ({self.purchase_date})"


# ---------------------------------------------------------------------------
# §4.23 - §4.25: Bookings & Bulk Imports
# ---------------------------------------------------------------------------


class Booking(TenantScopedModel):
    """Lab or asset reservation backed by PG time_slot & btree_gist (DD §4.23)."""

    resource_type: models.CharField[str, str] = models.CharField(
        max_length=16, choices=BookingResourceType.choices
    )
    laboratory_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    asset_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = models.UUIDField(
        null=True, blank=True
    )
    research_project_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    requested_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )
    starts_at: models.DateTimeField[datetime, datetime] = models.DateTimeField()
    ends_at: models.DateTimeField[datetime, datetime] = models.DateTimeField()
    purpose: models.CharField[str, str] = models.CharField(max_length=255)
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=BookingStatus.choices,
        default=BookingStatus.PENDING,
    )
    impact_flagged: models.BooleanField[bool, bool] = models.BooleanField(default=False)

    class Meta:
        base_manager_name = "objects"
        db_table = "bookings"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "id"],
                name="uq_bookings_tenant_id_id",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        resource_type=BookingResourceType.LABORATORY,
                        laboratory_id__isnull=False,
                        asset_id__isnull=True,
                    )
                    | Q(
                        resource_type=BookingResourceType.ASSET,
                        asset_id__isnull=False,
                        laboratory_id__isnull=True,
                    )
                ),
                name="chk_bookings_exclusive_target",
            ),
            models.CheckConstraint(
                condition=Q(ends_at__gt=F("starts_at")),
                name="chk_bookings_time_valid",
            ),
            models.CheckConstraint(
                condition=Q(status__in=BookingStatus.values),
                name="chk_bookings_status",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "status", "starts_at", "ends_at"],
                name="idx_bookings_schedule",
            ),
            models.Index(
                fields=["tenant_id", "research_project_id"],
                name="idx_bookings_project",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.resource_type == BookingResourceType.LABORATORY:
            if self.laboratory_id is None or self.asset_id is not None:
                raise ValidationError(
                    "LABORATORY booking requires laboratory_id and null asset_id."
                )
        elif self.resource_type == BookingResourceType.ASSET:
            if self.asset_id is None or self.laboratory_id is not None:
                raise ValidationError(
                    "ASSET booking requires asset_id and null laboratory_id."
                )
        else:
            raise ValidationError(
                {"resource_type": f"Invalid resource_type '{self.resource_type}'."}
            )
        if (
            self.starts_at is not None
            and self.ends_at is not None
            and self.ends_at <= self.starts_at
        ):
            raise ValidationError(
                {"ends_at": "ends_at must be strictly after starts_at."}
            )
        if not (self.purpose or "").strip():
            raise ValidationError({"purpose": "Booking purpose cannot be blank."})

    def __str__(self) -> str:
        target = self.laboratory_id or self.asset_id
        return f"Booking {self.resource_type}:{target} ({self.status})"


class BookingApproval(TenantBaseModel):
    """Immutable decision audit trail for booking workflow transitions (DD §4.24)."""

    booking_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    decided_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )
    decision: models.CharField[str, str] = models.CharField(
        max_length=20, choices=BookingApprovalDecision.choices
    )
    remarks: models.TextField[str, str] = models.TextField(default="", blank=True)
    decided_at: models.DateTimeField[datetime, datetime] = models.DateTimeField(
        default=timezone.now
    )

    objects = AppendOnlyTenantManager()

    class Meta:
        base_manager_name = "objects"
        db_table = "booking_approvals"
        constraints = [
            models.CheckConstraint(
                condition=Q(decision__in=BookingApprovalDecision.values),
                name="chk_booking_approvals_decision",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "booking_id", "-decided_at"],
                name="idx_booking_approvals_booking",
            ),
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        _check_append_only_save(self, *args, **kwargs)
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        return _raise_append_only_delete(self.__class__)

    def __str__(self) -> str:
        return f"Booking {self.booking_id}: {self.decision}"


class ImportJob(TenantCreatedModel):
    """Tracks async CSV/XLSX bulk import jobs & row-error summaries (DD §4.25)."""

    import_type: models.CharField[str, str] = models.CharField(
        max_length=32, default="ASSETS"
    )
    source_file_id: models.UUIDField[uuid.UUID, uuid.UUID] = models.UUIDField()
    error_report_file_id: models.UUIDField[uuid.UUID | None, uuid.UUID | None] = (
        models.UUIDField(null=True, blank=True)
    )
    initiated_by_membership_id: models.UUIDField[uuid.UUID, uuid.UUID] = (
        models.UUIDField()
    )
    status: models.CharField[str, str] = models.CharField(
        max_length=20,
        choices=ImportJobStatus.choices,
        default=ImportJobStatus.VALIDATING,
    )
    total_rows: models.IntegerField[int, int] = models.IntegerField(default=0)
    valid_rows: models.IntegerField[int, int] = models.IntegerField(default=0)
    imported_rows: models.IntegerField[int, int] = models.IntegerField(default=0)
    failed_rows: models.IntegerField[int, int] = models.IntegerField(default=0)
    error_summary: models.JSONField[dict[str, Any], dict[str, Any]] = models.JSONField(
        default=dict
    )
    completed_at: models.DateTimeField[datetime | None, datetime | None] = (
        models.DateTimeField(null=True, blank=True)
    )

    class Meta:
        base_manager_name = "objects"
        db_table = "import_jobs"
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=ImportJobStatus.values),
                name="chk_import_jobs_status",
            ),
            models.CheckConstraint(
                condition=Q(total_rows__gte=0),
                name="chk_import_jobs_total_rows",
            ),
            models.CheckConstraint(
                condition=(
                    Q(valid_rows__gte=0)
                    & Q(imported_rows__gte=0)
                    & Q(failed_rows__gte=0)
                ),
                name="chk_import_jobs_row_counts",
            ),
        ]
        indexes = [
            models.Index(
                fields=["tenant_id", "-created_at"],
                name="idx_import_jobs_tenant_created",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        for fname in ("total_rows", "valid_rows", "imported_rows", "failed_rows"):
            val = getattr(self, fname)
            if val is not None and val < 0:
                raise ValidationError({fname: f"{fname} cannot be negative."})

    def __str__(self) -> str:
        return f"ImportJob {self.import_type} ({self.status})"
