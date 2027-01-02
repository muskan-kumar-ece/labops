"""DRF serializers for LabOps M4.3 laboratory, asset, QR & document APIs."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any, cast

import segno
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.core.exceptions import ValidationDomainError
from apps.labops.enums import (
    AssetBookingMode,
    AssetCondition,
    AssetDocumentType,
    AssetOperationalStatus,
    BookingResourceType,
    BookingStatus,
    CalibrationResult,
    LaboratoryStatus,
    MaintenancePriority,
    MaintenanceTicketStatus,
    StockAdjustmentStatus,
    StockTransactionType,
)
from apps.labops.events import resolve_effective_booking_impact_reason
from apps.labops.models import (
    Asset,
    AssetAssignment,
    AssetCategory,
    AssetStatusHistory,
    AssetTransfer,
    Booking,
    CalibrationProvider,
    CalibrationRecord,
    Consumable,
    ImportJob,
    InventoryBalance,
    InventoryCategory,
    InventoryLocation,
    Laboratory,
    LaboratoryType,
    MaintenanceTicket,
    PurchaseRecord,
    StockAdjustment,
    StockTransaction,
    Supplier,
)
from apps.labops.qr import build_asset_qr_url
from apps.labops.selectors import (
    compute_calibration_due_status,
    compute_effective_asset_bookable,
)
from apps.organizations.models import ScopeLevel

_PROTECTED_ASSET_PATCH_FIELDS: frozenset[str] = frozenset(
    {
        "operational_status",
        "laboratory_id",
        "campus_id",
        "department_id",
        "qr_identifier",
        "created_by_membership_id",
        "tenant_id",
        "id",
    }
)

_PROTECTED_LAB_PATCH_FIELDS: frozenset[str] = frozenset(
    {
        "campus_id",
        "department_id",
        "tenant_id",
        "id",
    }
)

_PROTECTED_MAINTENANCE_PATCH_FIELDS: frozenset[str] = frozenset(
    {
        "asset_id",
        "laboratory_id",
        "ticket_number",
        "reported_by_membership_id",
        "reported_at",
        "resolved_at",
        "closed_at",
        "tenant_id",
        "id",
    }
)


def _reject_protected_fields(
    initial_data: Any, *, forbidden: frozenset[str], message_prefix: str
) -> None:
    if not isinstance(initial_data, dict):
        return
    present = sorted(k for k in initial_data if k in forbidden)
    if present:
        raise serializers.ValidationError(
            {
                key: f"{message_prefix}: field '{key}' cannot be modified directly."
                for key in present
            }
        )


def render_qr_svg(qr_identifier: str) -> str:
    """Render inline monochrome QR SVG locally encoding controlled /q/ URL."""
    qr_url = build_asset_qr_url(qr_identifier)
    if not qr_url:
        return ""
    qr = segno.make(qr_url, error="m")
    return str(qr.svg_inline(scale=4, border=2, dark="#0f172a"))


class LaboratoryTypeSerializer(serializers.ModelSerializer[LaboratoryType]):
    """Read serializer for shared institutional laboratory types."""

    class Meta:
        model = LaboratoryType
        fields = ("id", "code", "name", "description", "is_active")
        read_only_fields = fields


class LaboratoryTypeWriteSerializer(serializers.Serializer[dict[str, Any]]):
    """Create/update serializer for TENANT-scoped laboratory types."""

    code = serializers.CharField(max_length=32)
    name = serializers.CharField(max_length=100)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    is_active = serializers.BooleanField(required=False, default=True)


class AssetCategorySerializer(serializers.ModelSerializer[AssetCategory]):
    """Read serializer for hierarchical asset categories."""

    class Meta:
        model = AssetCategory
        fields = (
            "id",
            "parent_id",
            "code",
            "name",
            "requires_calibration",
            "is_active",
        )
        read_only_fields = fields


class AssetCategoryWriteSerializer(serializers.Serializer[dict[str, Any]]):
    """Create/update serializer for TENANT-scoped asset categories."""

    parent_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    code = serializers.CharField(max_length=40)
    name = serializers.CharField(max_length=120)
    requires_calibration = serializers.BooleanField(required=False, default=False)
    is_active = serializers.BooleanField(required=False, default=True)


class LaboratorySerializer(serializers.ModelSerializer[Laboratory]):
    """Read serializer for scoped physical laboratories with display labels."""

    laboratory_type_name = serializers.SerializerMethodField()
    campus_name = serializers.SerializerMethodField()
    department_name = serializers.SerializerMethodField()
    active_asset_count = serializers.SerializerMethodField()

    class Meta:
        model = Laboratory
        fields = (
            "id",
            "campus_id",
            "department_id",
            "laboratory_type_id",
            "laboratory_type_name",
            "campus_name",
            "department_name",
            "code",
            "name",
            "room_number",
            "capacity",
            "incharge_membership_id",
            "is_bookable",
            "lock_contained_assets",
            "status",
            "active_asset_count",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def get_laboratory_type_name(self, obj: Laboratory) -> str:
        mapping: dict[uuid.UUID, str] = self.context.get("lab_types_by_id", {})
        return mapping.get(obj.laboratory_type_id, "")

    def get_campus_name(self, obj: Laboratory) -> str:
        mapping: dict[uuid.UUID, str] = self.context.get("campuses_by_id", {})
        return mapping.get(obj.campus_id, "")

    def get_department_name(self, obj: Laboratory) -> str:
        mapping: dict[uuid.UUID, str] = self.context.get("departments_by_id", {})
        return mapping.get(obj.department_id, "")

    def get_active_asset_count(self, obj: Laboratory) -> int:
        counts: dict[uuid.UUID, int] = self.context.get("asset_counts_by_lab", {})
        return int(counts.get(obj.id, 0))


class LaboratoryCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Input serializer for POST /api/v1/labops/laboratories/."""

    campus_id = serializers.UUIDField()
    department_id = serializers.UUIDField()
    laboratory_type_id = serializers.UUIDField()
    code = serializers.CharField(max_length=40)
    name = serializers.CharField(max_length=160)
    room_number = serializers.CharField(max_length=60, required=False, allow_blank=True)
    capacity = serializers.IntegerField(min_value=0, required=False, default=0)
    incharge_membership_id = serializers.UUIDField(required=False, allow_null=True)
    is_bookable = serializers.BooleanField(required=False, default=True)
    lock_contained_assets = serializers.BooleanField(required=False, default=True)
    status = serializers.ChoiceField(
        choices=LaboratoryStatus.choices,
        required=False,
        default=LaboratoryStatus.ACTIVE,
    )


class LaboratoryUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Optimistic-locked partial update serializer for laboratories."""

    expected_updated_at = serializers.DateTimeField(required=True)
    laboratory_type_id = serializers.UUIDField(required=False)
    code = serializers.CharField(max_length=40, required=False)
    name = serializers.CharField(max_length=160, required=False)
    room_number = serializers.CharField(max_length=60, required=False, allow_blank=True)
    capacity = serializers.IntegerField(min_value=0, required=False)
    incharge_membership_id = serializers.UUIDField(required=False, allow_null=True)
    is_bookable = serializers.BooleanField(required=False)
    lock_contained_assets = serializers.BooleanField(required=False)
    status = serializers.ChoiceField(choices=LaboratoryStatus.choices, required=False)
    reason = serializers.CharField(required=False, allow_blank=True, default="")

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_protected_fields(
            self.initial_data,
            forbidden=_PROTECTED_LAB_PATCH_FIELDS,
            message_prefix="Restricted laboratory mutation",
        )
        return attrs


class AssetAssignmentSerializer(serializers.ModelSerializer[AssetAssignment]):
    """Read serializer for custodian assignment log rows."""

    class Meta:
        model = AssetAssignment
        fields = (
            "id",
            "asset_id",
            "assignee_membership_id",
            "assigned_by_membership_id",
            "assigned_at",
            "unassigned_at",
            "notes",
        )
        read_only_fields = fields


class AssetSerializer(serializers.ModelSerializer[Asset]):
    """Read serializer for scoped laboratory equipment assets."""

    laboratory_code = serializers.SerializerMethodField()
    laboratory_name = serializers.SerializerMethodField()
    category_name = serializers.SerializerMethodField()
    supplier_name = serializers.SerializerMethodField()
    effective_is_bookable = serializers.SerializerMethodField()
    active_assignment = serializers.SerializerMethodField()
    qr_url = serializers.SerializerMethodField()
    qr_svg = serializers.SerializerMethodField()

    class Meta:
        model = Asset
        fields = (
            "id",
            "campus_id",
            "department_id",
            "laboratory_id",
            "laboratory_code",
            "laboratory_name",
            "category_id",
            "category_name",
            "supplier_id",
            "supplier_name",
            "asset_code",
            "name",
            "manufacturer",
            "model_number",
            "serial_number",
            "purchase_date",
            "purchase_cost_paise",
            "warranty_expiry",
            "condition",
            "operational_status",
            "qr_identifier",
            "qr_url",
            "qr_svg",
            "is_bookable",
            "booking_mode",
            "effective_is_bookable",
            "specifications",
            "created_by_membership_id",
            "active_assignment",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def _get_lab(self, obj: Asset) -> Laboratory | None:
        labs_by_id: dict[uuid.UUID, Laboratory] = self.context.get("labs_by_id", {})
        return labs_by_id.get(obj.laboratory_id)

    def get_laboratory_code(self, obj: Asset) -> str:
        lab = self._get_lab(obj)
        return lab.code if lab else ""

    def get_laboratory_name(self, obj: Asset) -> str:
        lab = self._get_lab(obj)
        return lab.name if lab else ""

    def get_category_name(self, obj: Asset) -> str:
        cats_by_id: dict[uuid.UUID, str] = self.context.get("categories_by_id", {})
        return cats_by_id.get(obj.category_id, "")

    def get_supplier_name(self, obj: Asset) -> str:
        if obj.supplier_id is None:
            return ""
        suppliers_by_id: dict[uuid.UUID, str] = self.context.get("suppliers_by_id", {})
        return suppliers_by_id.get(obj.supplier_id, "")

    def get_effective_is_bookable(self, obj: Asset) -> bool:
        return compute_effective_asset_bookable(
            asset=obj, laboratory=self._get_lab(obj)
        )

    def get_active_assignment(self, obj: Asset) -> dict[str, Any] | None:
        assignments_by_asset: dict[uuid.UUID, AssetAssignment] = self.context.get(
            "active_assignments_by_asset", {}
        )
        row = assignments_by_asset.get(obj.id)
        if row is None:
            return None
        return dict(AssetAssignmentSerializer(row).data)

    def get_qr_url(self, obj: Asset) -> str:
        return build_asset_qr_url(obj.qr_identifier)

    def get_qr_svg(self, obj: Asset) -> str:
        if not bool(self.context.get("include_qr_svg", False)):
            return ""
        return render_qr_svg(obj.qr_identifier)


class BookableAssetOptionSerializer(serializers.ModelSerializer[Asset]):
    """Compact scoped read projection for booking equipment asset selectors."""

    laboratory_code = serializers.SerializerMethodField()
    laboratory_name = serializers.SerializerMethodField()
    effective_is_bookable = serializers.SerializerMethodField()

    class Meta:
        model = Asset
        fields = (
            "id",
            "asset_code",
            "name",
            "laboratory_id",
            "laboratory_code",
            "laboratory_name",
            "campus_id",
            "department_id",
            "operational_status",
            "is_bookable",
            "booking_mode",
            "effective_is_bookable",
        )
        read_only_fields = fields

    def _get_lab(self, obj: Asset) -> Laboratory | None:
        labs_by_id: dict[uuid.UUID, Laboratory] = self.context.get("labs_by_id", {})
        return labs_by_id.get(obj.laboratory_id)

    def get_laboratory_code(self, obj: Asset) -> str:
        lab = self._get_lab(obj)
        return lab.code if lab else ""

    def get_laboratory_name(self, obj: Asset) -> str:
        lab = self._get_lab(obj)
        return lab.name if lab else ""

    def get_effective_is_bookable(self, obj: Asset) -> bool:
        return compute_effective_asset_bookable(
            asset=obj, laboratory=self._get_lab(obj)
        )


class AssetCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Input serializer for POST /api/v1/labops/assets/."""

    laboratory_id = serializers.UUIDField()
    category_id = serializers.UUIDField()
    supplier_id = serializers.UUIDField(required=False, allow_null=True)
    asset_code = serializers.CharField(max_length=64)
    name = serializers.CharField(max_length=200)
    manufacturer = serializers.CharField(
        max_length=120, required=False, allow_blank=True, default=""
    )
    model_number = serializers.CharField(
        max_length=120, required=False, allow_blank=True, default=""
    )
    serial_number = serializers.CharField(
        max_length=120, required=False, allow_blank=True, default=""
    )
    purchase_date = serializers.DateField(required=False, allow_null=True)
    purchase_cost_paise = serializers.IntegerField(
        min_value=0, required=False, allow_null=True
    )
    warranty_expiry = serializers.DateField(required=False, allow_null=True)
    condition = serializers.ChoiceField(
        choices=AssetCondition.choices,
        required=False,
        default=AssetCondition.GOOD,
    )
    is_bookable = serializers.BooleanField(required=False, default=True)
    booking_mode = serializers.ChoiceField(
        choices=AssetBookingMode.choices,
        required=False,
        default=AssetBookingMode.FOLLOW_LAB_LOCK,
    )
    specifications = serializers.CharField(required=False, allow_blank=True, default="")

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_protected_fields(
            self.initial_data,
            forbidden=frozenset(
                {"operational_status", "qr_identifier", "campus_id", "department_id"}
            ),
            message_prefix="Restricted asset creation field",
        )
        return attrs


class AssetUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Optimistic-locked metadata update serializer rejecting lifecycle/QR edits."""

    expected_updated_at = serializers.DateTimeField(required=True)
    category_id = serializers.UUIDField(required=False)
    supplier_id = serializers.UUIDField(required=False, allow_null=True)
    asset_code = serializers.CharField(max_length=64, required=False)
    name = serializers.CharField(max_length=200, required=False)
    manufacturer = serializers.CharField(
        max_length=120, required=False, allow_blank=True
    )
    model_number = serializers.CharField(
        max_length=120, required=False, allow_blank=True
    )
    serial_number = serializers.CharField(
        max_length=120, required=False, allow_blank=True
    )
    purchase_date = serializers.DateField(required=False, allow_null=True)
    purchase_cost_paise = serializers.IntegerField(
        min_value=0, required=False, allow_null=True
    )
    warranty_expiry = serializers.DateField(required=False, allow_null=True)
    condition = serializers.ChoiceField(choices=AssetCondition.choices, required=False)
    is_bookable = serializers.BooleanField(required=False)
    booking_mode = serializers.ChoiceField(
        choices=AssetBookingMode.choices, required=False
    )
    specifications = serializers.CharField(required=False, allow_blank=True)
    reason = serializers.CharField(required=False, allow_blank=True, default="")

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_protected_fields(
            self.initial_data,
            forbidden=_PROTECTED_ASSET_PATCH_FIELDS,
            message_prefix="Protected asset field",
        )
        return attrs


class AssetTransitionStatusSerializer(serializers.Serializer[dict[str, Any]]):
    """Operational lifecycle transition payload for non-retired asset states."""

    expected_updated_at = serializers.DateTimeField(required=True)
    to_status = serializers.ChoiceField(choices=AssetOperationalStatus.choices)
    to_condition = serializers.ChoiceField(
        choices=AssetCondition.choices, required=False, allow_null=True
    )
    reason = serializers.CharField(max_length=500)


class AssetDecommissionSerializer(serializers.Serializer[dict[str, Any]]):
    """Retirement payload for DECOMMISSIONED or permanent DISPOSED transition."""

    expected_updated_at = serializers.DateTimeField(required=True)
    target_status = serializers.ChoiceField(
        choices=AssetOperationalStatus.choices,
        default=AssetOperationalStatus.DECOMMISSIONED,
    )
    reason = serializers.CharField(max_length=500)


class AssetReactivateSerializer(serializers.Serializer[dict[str, Any]]):
    """Reactivation payload returning DECOMMISSIONED asset into active quota pool."""

    expected_updated_at = serializers.DateTimeField(required=True)
    target_status = serializers.ChoiceField(
        choices=AssetOperationalStatus.choices,
        required=False,
        default=AssetOperationalStatus.ACTIVE,
    )
    reason = serializers.CharField(max_length=500)


class AssetTransferRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Single-step atomic transfer payload across authorized laboratories."""

    expected_updated_at = serializers.DateTimeField(required=True)
    to_laboratory_id = serializers.UUIDField()
    reason = serializers.CharField(max_length=500)


class AssetAssignSerializer(serializers.Serializer[dict[str, Any]]):
    """Custodian assignment payload."""

    expected_updated_at = serializers.DateTimeField(required=True)
    assignee_membership_id = serializers.UUIDField()
    notes = serializers.CharField(required=False, allow_blank=True, default="")


class AssetUnassignSerializer(serializers.Serializer[dict[str, Any]]):
    """Custodian unassignment payload."""

    expected_updated_at = serializers.DateTimeField(required=True)
    notes = serializers.CharField(required=False, allow_blank=True, default="")


class AssetRegenerateQrSerializer(serializers.Serializer[dict[str, Any]]):
    """QR identifier rotation request payload."""

    expected_updated_at = serializers.DateTimeField(required=True)
    reason = serializers.CharField(max_length=500)


class AssetTransferSerializer(serializers.ModelSerializer[AssetTransfer]):
    """Read serializer for immutable AssetTransfer ledger entries."""

    class Meta:
        model = AssetTransfer
        fields = (
            "id",
            "asset_id",
            "from_laboratory_id",
            "to_laboratory_id",
            "transferred_by_membership_id",
            "reason",
            "transferred_at",
        )
        read_only_fields = fields


class AssetStatusHistorySerializer(serializers.ModelSerializer[AssetStatusHistory]):
    """Read serializer for immutable AssetStatusHistory entries."""

    class Meta:
        model = AssetStatusHistory
        fields = (
            "id",
            "asset_id",
            "from_status",
            "to_status",
            "from_condition",
            "to_condition",
            "changed_by_membership_id",
            "reason",
            "changed_at",
        )
        read_only_fields = fields


class AssetHistorySerializer(serializers.Serializer[Any]):
    """Chronological timeline bundle for an asset detail workbench."""

    status_history = AssetStatusHistorySerializer(many=True)
    transfers = AssetTransferSerializer(many=True)
    assignments = AssetAssignmentSerializer(many=True)


class AssetDocumentSerializer(serializers.Serializer[Any]):
    """Joined AssetDocument and FileRecord metadata representation."""

    id = serializers.UUIDField(read_only=True)
    asset_id = serializers.UUIDField(read_only=True)
    file_record_id = serializers.UUIDField(read_only=True)
    document_type = serializers.ChoiceField(
        choices=AssetDocumentType.choices, read_only=True
    )
    title = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    original_filename = serializers.CharField(read_only=True)
    mime_type = serializers.CharField(read_only=True)
    size_bytes = serializers.IntegerField(read_only=True)
    upload_status = serializers.CharField(read_only=True)
    scan_status = serializers.CharField(read_only=True)


class AssetDocumentUploadUrlRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Presign upload payload scoped strictly to a target asset."""

    original_filename = serializers.CharField(max_length=255)
    mime_type = serializers.CharField(max_length=120)
    size_bytes = serializers.IntegerField(min_value=1)


class AssetDocumentUploadUrlResponseSerializer(serializers.Serializer[dict[str, Any]]):
    """Presigned PUT response returned for asset uploads."""

    file_record_id = serializers.UUIDField()
    upload_url = serializers.URLField()
    headers = serializers.DictField(child=serializers.CharField())
    expires_in = serializers.IntegerField()
    s3_key = serializers.CharField()


class AssetDocumentAttachSerializer(serializers.Serializer[dict[str, Any]]):
    """Attach a confirmed AVAILABLE FileRecord to an asset."""

    file_record_id = serializers.UUIDField()
    document_type = serializers.ChoiceField(
        choices=AssetDocumentType.choices,
        default=AssetDocumentType.MANUAL,
    )
    title = serializers.CharField(max_length=160)


class AssetDocumentDownloadUrlResponseSerializer(
    serializers.Serializer[dict[str, Any]]
):
    """Scoped short-lived download URL response."""

    document_id = serializers.UUIDField()
    file_record_id = serializers.UUIDField()
    original_filename = serializers.CharField()
    mime_type = serializers.CharField()
    size_bytes = serializers.IntegerField()
    download_url = serializers.URLField()
    expires_in = serializers.IntegerField()


class SupplierSummarySerializer(serializers.ModelSerializer[Supplier]):
    """Read-only supplier selector representation for M4.3 asset forms."""

    class Meta:
        model = Supplier
        fields = ("id", "name", "gstin", "contact_name", "email", "phone", "is_active")
        read_only_fields = fields


class LaboratoryMutationResponseSerializer(serializers.Serializer[dict[str, Any]]):
    """OpenAPI wrapper combining updated laboratory and booking impact count."""

    laboratory = LaboratorySerializer()
    impacted_bookings_count = serializers.IntegerField()
    impacted_booking_ids = serializers.ListField(child=serializers.UUIDField())


class AssetMutationResponseSerializer(serializers.Serializer[dict[str, Any]]):
    """OpenAPI wrapper combining mutated asset, optional history ID & impacts."""

    asset = AssetSerializer()
    history_entry_id = serializers.UUIDField(allow_null=True)
    impacted_bookings_count = serializers.IntegerField()
    impacted_booking_ids = serializers.ListField(child=serializers.UUIDField())


class AssetTransferResponseSerializer(serializers.Serializer[dict[str, Any]]):
    """OpenAPI wrapper for atomic transfer outcome."""

    asset = AssetSerializer()
    transfer = AssetTransferSerializer()
    closed_assignment_id = serializers.UUIDField(allow_null=True)
    impacted_bookings_count = serializers.IntegerField()
    impacted_booking_ids = serializers.ListField(child=serializers.UUIDField())


class AssetRegenerateQrResponseSerializer(serializers.Serializer[dict[str, Any]]):
    """OpenAPI response returning rotated QR asset payload & inline SVG."""

    asset = AssetSerializer()
    qr_identifier = serializers.CharField()
    qr_url = serializers.CharField()
    qr_svg = serializers.CharField()


# ---------------------------------------------------------------------------
# M4.4 Corrective Maintenance & Calibration Tracking Serializers
# ---------------------------------------------------------------------------


def _obj_or_dict_val(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


class MaintenanceTicketSerializer(serializers.ModelSerializer[MaintenanceTicket]):
    """Scoped maintenance ticket projection with asset, lab, assignee & metrics."""

    asset_code = serializers.SerializerMethodField()
    asset_name = serializers.SerializerMethodField()
    asset_operational_status = serializers.SerializerMethodField()
    laboratory_code = serializers.SerializerMethodField()
    laboratory_name = serializers.SerializerMethodField()
    campus_id = serializers.SerializerMethodField()
    department_id = serializers.SerializerMethodField()
    reported_by_name = serializers.SerializerMethodField()
    reported_by_email = serializers.SerializerMethodField()
    current_technician_membership_id = serializers.SerializerMethodField()
    current_technician_name = serializers.SerializerMethodField()
    current_technician_email = serializers.SerializerMethodField()
    records_count = serializers.SerializerMethodField()
    total_repair_cost_paise = serializers.SerializerMethodField()
    total_downtime_minutes = serializers.SerializerMethodField()
    attachments_count = serializers.SerializerMethodField()

    class Meta:
        model = MaintenanceTicket
        fields = (
            "id",
            "tenant_id",
            "asset_id",
            "laboratory_id",
            "ticket_number",
            "title",
            "description",
            "priority",
            "status",
            "reported_by_membership_id",
            "reported_at",
            "resolved_at",
            "closed_at",
            "created_at",
            "updated_at",
            "asset_code",
            "asset_name",
            "asset_operational_status",
            "laboratory_code",
            "laboratory_name",
            "campus_id",
            "department_id",
            "reported_by_name",
            "reported_by_email",
            "current_technician_membership_id",
            "current_technician_name",
            "current_technician_email",
            "records_count",
            "total_repair_cost_paise",
            "total_downtime_minutes",
            "attachments_count",
        )
        read_only_fields = fields

    def _asset(self, obj: MaintenanceTicket) -> Asset | None:
        assets: dict[uuid.UUID, Asset] = self.context.get("assets", {})
        return assets.get(obj.asset_id)

    def _lab(self, obj: MaintenanceTicket) -> Laboratory | None:
        labs: dict[uuid.UUID, Laboratory] = self.context.get("labs", {})
        return labs.get(obj.laboratory_id)

    def _member(self, member_id: uuid.UUID | None) -> Any | None:
        if member_id is None:
            return None
        members: dict[uuid.UUID, Any] = self.context.get("memberships", {})
        return members.get(member_id)

    def _current_assignment(self, obj: MaintenanceTicket) -> Any | None:
        assigns: dict[uuid.UUID, Any] = self.context.get("current_assignments", {})
        return assigns.get(obj.id)

    def _stats(self, obj: MaintenanceTicket) -> dict[str, int]:
        stats: dict[uuid.UUID, dict[str, int]] = self.context.get("record_stats", {})
        return stats.get(obj.id, {})

    def get_asset_code(self, obj: MaintenanceTicket) -> str:
        asset = self._asset(obj)
        return asset.asset_code if asset is not None else ""

    def get_asset_name(self, obj: MaintenanceTicket) -> str:
        asset = self._asset(obj)
        return asset.name if asset is not None else ""

    def get_asset_operational_status(self, obj: MaintenanceTicket) -> str:
        asset = self._asset(obj)
        return asset.operational_status if asset is not None else ""

    def get_laboratory_code(self, obj: MaintenanceTicket) -> str:
        lab = self._lab(obj)
        return lab.code if lab is not None else ""

    def get_laboratory_name(self, obj: MaintenanceTicket) -> str:
        lab = self._lab(obj)
        return lab.name if lab is not None else ""

    def get_campus_id(self, obj: MaintenanceTicket) -> uuid.UUID | None:
        asset = self._asset(obj)
        return asset.campus_id if asset is not None else None

    def get_department_id(self, obj: MaintenanceTicket) -> uuid.UUID | None:
        asset = self._asset(obj)
        return asset.department_id if asset is not None else None

    def get_reported_by_name(self, obj: MaintenanceTicket) -> str:
        member = self._member(obj.reported_by_membership_id)
        return member.user.full_name if member is not None else ""

    def get_reported_by_email(self, obj: MaintenanceTicket) -> str:
        member = self._member(obj.reported_by_membership_id)
        return member.user.email if member is not None else ""

    def get_current_technician_membership_id(
        self, obj: MaintenanceTicket
    ) -> uuid.UUID | None:
        assign = self._current_assignment(obj)
        if assign is None:
            return None
        return cast(
            uuid.UUID | None, _obj_or_dict_val(assign, "technician_membership_id")
        )

    def get_current_technician_name(self, obj: MaintenanceTicket) -> str:
        assign = self._current_assignment(obj)
        if assign is None:
            return ""
        member = self._member(_obj_or_dict_val(assign, "technician_membership_id"))
        return member.user.full_name if member is not None else ""

    def get_current_technician_email(self, obj: MaintenanceTicket) -> str:
        assign = self._current_assignment(obj)
        if assign is None:
            return ""
        member = self._member(_obj_or_dict_val(assign, "technician_membership_id"))
        return member.user.email if member is not None else ""

    def get_records_count(self, obj: MaintenanceTicket) -> int:
        return int(self._stats(obj).get("records_count", 0))

    def get_total_repair_cost_paise(self, obj: MaintenanceTicket) -> int:
        return int(self._stats(obj).get("total_repair_cost_paise", 0))

    def get_total_downtime_minutes(self, obj: MaintenanceTicket) -> int:
        return int(self._stats(obj).get("total_downtime_minutes", 0))

    def get_attachments_count(self, obj: MaintenanceTicket) -> int:
        counts: dict[uuid.UUID, int] = self.context.get("attachment_counts", {})
        return int(counts.get(obj.id, 0))


class MaintenanceAssignmentSerializer(serializers.Serializer[Any]):
    """Read serializer matching MaintenanceAssignment rows or detail dicts."""

    id = serializers.UUIDField(read_only=True)
    ticket_id = serializers.UUIDField(read_only=True)
    technician_membership_id = serializers.UUIDField(read_only=True)
    technician_name = serializers.SerializerMethodField()
    technician_email = serializers.SerializerMethodField()
    assigned_by_membership_id = serializers.UUIDField(read_only=True)
    assigned_by_name = serializers.SerializerMethodField()
    is_current = serializers.BooleanField(read_only=True)
    assigned_at = serializers.DateTimeField(read_only=True)
    notes = serializers.CharField(read_only=True)

    def get_technician_name(self, obj: Any) -> str:
        explicit = _obj_or_dict_val(obj, "technician_name")
        if explicit:
            return str(explicit)
        mid = _obj_or_dict_val(obj, "technician_membership_id")
        member = self.context.get("memberships", {}).get(mid)
        return member.user.full_name if member is not None else ""

    def get_technician_email(self, obj: Any) -> str:
        explicit = _obj_or_dict_val(obj, "technician_email")
        if explicit:
            return str(explicit)
        mid = _obj_or_dict_val(obj, "technician_membership_id")
        member = self.context.get("memberships", {}).get(mid)
        return member.user.email if member is not None else ""

    def get_assigned_by_name(self, obj: Any) -> str:
        explicit = _obj_or_dict_val(obj, "assigned_by_name")
        if explicit:
            return str(explicit)
        mid = _obj_or_dict_val(obj, "assigned_by_membership_id")
        member = self.context.get("memberships", {}).get(mid)
        return member.user.full_name if member is not None else ""


class MaintenanceRecordSerializer(serializers.Serializer[Any]):
    """Read serializer matching append-only MaintenanceRecord worklogs."""

    id = serializers.UUIDField(read_only=True)
    ticket_id = serializers.UUIDField(read_only=True)
    performed_by_membership_id = serializers.UUIDField(read_only=True)
    performed_by_name = serializers.SerializerMethodField()
    performed_by_email = serializers.SerializerMethodField()
    work_summary = serializers.CharField(read_only=True)
    parts_replaced = serializers.CharField(read_only=True)
    repair_cost_paise = serializers.IntegerField(read_only=True)
    external_vendor_name = serializers.CharField(read_only=True)
    downtime_minutes = serializers.IntegerField(read_only=True)
    performed_at = serializers.DateTimeField(read_only=True)

    def get_performed_by_name(self, obj: Any) -> str:
        explicit = _obj_or_dict_val(obj, "performed_by_name")
        if explicit:
            return str(explicit)
        mid = _obj_or_dict_val(obj, "performed_by_membership_id")
        member = self.context.get("memberships", {}).get(mid)
        return member.user.full_name if member is not None else ""

    def get_performed_by_email(self, obj: Any) -> str:
        explicit = _obj_or_dict_val(obj, "performed_by_email")
        if explicit:
            return str(explicit)
        mid = _obj_or_dict_val(obj, "performed_by_membership_id")
        member = self.context.get("memberships", {}).get(mid)
        return member.user.email if member is not None else ""


class MaintenanceAttachmentSerializer(serializers.Serializer[Any]):
    """Read serializer for MaintenanceAttachment joined with FileRecord metadata."""

    id = serializers.UUIDField()
    ticket_id = serializers.UUIDField()
    maintenance_record_id = serializers.UUIDField(allow_null=True)
    file_record_id = serializers.UUIDField()
    caption = serializers.CharField()
    created_at = serializers.DateTimeField()
    uploaded_by_membership_id = serializers.UUIDField(allow_null=True)
    original_filename = serializers.CharField()
    mime_type = serializers.CharField()
    size_bytes = serializers.IntegerField()
    upload_status = serializers.CharField()
    scan_status = serializers.CharField()


class MaintenanceTicketDetailSerializer(serializers.Serializer[Any]):
    """Full ticket workbench payload with asset, assignments, logs & files."""

    ticket = MaintenanceTicketSerializer()
    asset = AssetSerializer()
    laboratory = LaboratorySerializer()
    assignments = MaintenanceAssignmentSerializer(many=True)
    records = MaintenanceRecordSerializer(many=True)
    attachments = MaintenanceAttachmentSerializer(many=True)


class MaintenanceTicketCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for asset-linked corrective maintenance fault reporting."""

    asset_id = serializers.UUIDField()
    title = serializers.CharField(max_length=200)
    description = serializers.CharField(allow_blank=False)
    priority = serializers.ChoiceField(
        choices=MaintenancePriority.choices,
        required=False,
        default=MaintenancePriority.MEDIUM,
    )
    attachment_file_ids = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        default=list,
    )


class MaintenanceTicketTriageSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for manager triage into IN_REVIEW (optional asset outage)."""

    expected_updated_at = serializers.DateTimeField()
    priority = serializers.ChoiceField(
        choices=MaintenancePriority.choices, required=False, allow_null=True
    )
    mark_asset_under_maintenance = serializers.BooleanField(
        required=False, default=False
    )
    reason = serializers.CharField(
        max_length=500, required=False, allow_blank=True, default=""
    )


class MaintenanceTicketAssignSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for assigning or reassigning the active technician."""

    expected_updated_at = serializers.DateTimeField()
    technician_membership_id = serializers.UUIDField()
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    mark_asset_under_maintenance = serializers.BooleanField(
        required=False, default=False
    )


class MaintenanceTicketPatchSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for updating status, priority, metadata or outage flag."""

    expected_updated_at = serializers.DateTimeField()
    status = serializers.ChoiceField(
        choices=MaintenanceTicketStatus.choices, required=False, allow_null=True
    )
    priority = serializers.ChoiceField(
        choices=MaintenancePriority.choices, required=False, allow_null=True
    )
    title = serializers.CharField(max_length=200, required=False)
    description = serializers.CharField(allow_blank=False, required=False)
    mark_asset_under_maintenance = serializers.BooleanField(
        required=False, default=False
    )
    restore_asset_active = serializers.BooleanField(required=False, default=False)
    reason = serializers.CharField(
        max_length=500, required=False, allow_blank=True, default=""
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        _reject_protected_fields(
            self.initial_data,
            forbidden=_PROTECTED_MAINTENANCE_PATCH_FIELDS,
            message_prefix="Immutable ticket field(s) cannot be modified via PATCH",
        )
        return attrs


class MaintenanceRecordCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for appending an immutable repair worklog & expense."""

    work_summary = serializers.CharField(allow_blank=False)
    parts_replaced = serializers.CharField(required=False, allow_blank=True, default="")
    repair_cost_paise = serializers.IntegerField(min_value=0, required=False, default=0)
    external_vendor_name = serializers.CharField(
        max_length=160, required=False, allow_blank=True, default=""
    )
    downtime_minutes = serializers.IntegerField(min_value=0, required=False, default=0)
    performed_at = serializers.DateTimeField(required=False, allow_null=True)
    attachment_file_ids = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        default=list,
    )


class MaintenanceTicketResolveSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for technician resolution transition -> RESOLVED."""

    expected_updated_at = serializers.DateTimeField()
    reason = serializers.CharField(
        max_length=500, required=False, allow_blank=True, default=""
    )


class MaintenanceTicketCloseSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for verified manager closure of a RESOLVED ticket."""

    expected_updated_at = serializers.DateTimeField()
    restore_asset_active = serializers.BooleanField(required=False, default=True)
    closing_notes = serializers.CharField(
        max_length=500, required=False, allow_blank=True, default=""
    )


class MaintenanceTicketCancelSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for cancelling an unclosed maintenance ticket."""

    expected_updated_at = serializers.DateTimeField()
    reason = serializers.CharField(
        max_length=500, required=False, allow_blank=True, default=""
    )
    restore_asset_active = serializers.BooleanField(required=False, default=False)


class MaintenanceMutationResponseSerializer(serializers.Serializer[dict[str, Any]]):
    """OpenAPI wrapper combining ticket, asset, assignment & booking impact."""

    ticket = MaintenanceTicketSerializer()
    asset = AssetSerializer()
    assignment = MaintenanceAssignmentSerializer(allow_null=True)
    impacted_bookings_count = serializers.IntegerField()
    impacted_booking_ids = serializers.ListField(child=serializers.UUIDField())


class MaintenanceTechnicianSerializer(serializers.Serializer[Any]):
    """Scoped active technician option for ticket assignment dropdowns."""

    membership_id = serializers.UUIDField()
    user_id = serializers.UUIDField()
    full_name = serializers.CharField()
    email = serializers.CharField()
    scope_level = serializers.CharField()
    primary_campus_id = serializers.UUIDField(allow_null=True)
    primary_department_id = serializers.UUIDField(allow_null=True)


class MaintenanceAttachmentUploadUrlRequestSerializer(
    serializers.Serializer[dict[str, Any]]
):
    """Input request for a scoped maintenance evidence/receipt upload URL."""

    original_filename = serializers.CharField(max_length=255)
    mime_type = serializers.CharField(max_length=120)
    size_bytes = serializers.IntegerField(min_value=1)


class MaintenanceAttachmentAttachSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload linking a confirmed FileRecord onto a ticket/record."""

    file_record_id = serializers.UUIDField()
    maintenance_record_id = serializers.UUIDField(required=False, allow_null=True)
    caption = serializers.CharField(
        max_length=200, required=False, allow_blank=True, default=""
    )


class MaintenanceAttachmentDownloadUrlResponseSerializer(
    serializers.Serializer[dict[str, Any]]
):
    """Scoped short-lived download URL response for ticket attachments."""

    attachment_id = serializers.UUIDField()
    file_record_id = serializers.UUIDField()
    original_filename = serializers.CharField()
    mime_type = serializers.CharField()
    size_bytes = serializers.IntegerField()
    download_url = serializers.URLField()
    expires_in = serializers.IntegerField()


class CalibrationProviderSerializer(serializers.ModelSerializer[CalibrationProvider]):
    """Read serializer for tenant CalibrationProvider records."""

    class Meta:
        model = CalibrationProvider
        fields = (
            "id",
            "tenant_id",
            "name",
            "accreditation_reference",
            "contact_name",
            "contact_email",
            "contact_phone",
            "is_active",
            "created_at",
        )
        read_only_fields = fields


class CalibrationProviderCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for creating a calibration vendor/laboratory provider."""

    name = serializers.CharField(max_length=160)
    accreditation_reference = serializers.CharField(
        max_length=100, required=False, allow_blank=True, default=""
    )
    contact_name = serializers.CharField(
        max_length=120, required=False, allow_blank=True, default=""
    )
    contact_email = serializers.EmailField(
        max_length=254, required=False, allow_blank=True, default=""
    )
    contact_phone = serializers.CharField(
        max_length=24, required=False, allow_blank=True, default=""
    )
    is_active = serializers.BooleanField(required=False, default=True)


class CalibrationProviderUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for updating calibration provider contact/active state."""

    name = serializers.CharField(max_length=160, required=False)
    accreditation_reference = serializers.CharField(
        max_length=100, required=False, allow_blank=True
    )
    contact_name = serializers.CharField(
        max_length=120, required=False, allow_blank=True
    )
    contact_email = serializers.EmailField(
        max_length=254, required=False, allow_blank=True
    )
    contact_phone = serializers.CharField(
        max_length=24, required=False, allow_blank=True
    )
    is_active = serializers.BooleanField(required=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if not attrs:
            raise serializers.ValidationError("At least one field must be provided.")
        return attrs


class CalibrationRecordSerializer(serializers.ModelSerializer[CalibrationRecord]):
    """Read serializer for immutable CalibrationRecord logs with due status."""

    asset_code = serializers.SerializerMethodField()
    asset_name = serializers.SerializerMethodField()
    laboratory_id = serializers.SerializerMethodField()
    laboratory_name = serializers.SerializerMethodField()
    provider_name = serializers.SerializerMethodField()
    recorded_by_name = serializers.SerializerMethodField()
    certificate_filename = serializers.SerializerMethodField()
    certificate_mime_type = serializers.SerializerMethodField()
    due_status = serializers.SerializerMethodField()
    days_until_due = serializers.SerializerMethodField()

    class Meta:
        model = CalibrationRecord
        fields = (
            "id",
            "tenant_id",
            "asset_id",
            "provider_id",
            "certificate_number",
            "certificate_file_id",
            "calibrated_at",
            "next_due_date",
            "result",
            "cost_paise",
            "is_latest",
            "recorded_by_membership_id",
            "notes",
            "created_at",
            "asset_code",
            "asset_name",
            "laboratory_id",
            "laboratory_name",
            "provider_name",
            "recorded_by_name",
            "certificate_filename",
            "certificate_mime_type",
            "due_status",
            "days_until_due",
        )
        read_only_fields = fields

    def _asset(self, obj: CalibrationRecord) -> Asset | None:
        assets: dict[uuid.UUID, Asset] = self.context.get("assets", {})
        return assets.get(obj.asset_id)

    def _lab(self, obj: CalibrationRecord) -> Laboratory | None:
        asset = self._asset(obj)
        if asset is None:
            return None
        labs: dict[uuid.UUID, Laboratory] = self.context.get("labs", {})
        return labs.get(asset.laboratory_id)

    def _today(self) -> date | None:
        return self.context.get("today")

    def get_asset_code(self, obj: CalibrationRecord) -> str:
        asset = self._asset(obj)
        return asset.asset_code if asset is not None else ""

    def get_asset_name(self, obj: CalibrationRecord) -> str:
        asset = self._asset(obj)
        return asset.name if asset is not None else ""

    def get_laboratory_id(self, obj: CalibrationRecord) -> uuid.UUID | None:
        asset = self._asset(obj)
        return asset.laboratory_id if asset is not None else None

    def get_laboratory_name(self, obj: CalibrationRecord) -> str:
        lab = self._lab(obj)
        return lab.name if lab is not None else ""

    def get_provider_name(self, obj: CalibrationRecord) -> str:
        if obj.provider_id is None:
            return ""
        providers: dict[uuid.UUID, CalibrationProvider] = self.context.get(
            "providers", {}
        )
        prov = providers.get(obj.provider_id)
        return prov.name if prov is not None else ""

    def get_recorded_by_name(self, obj: CalibrationRecord) -> str:
        members: dict[uuid.UUID, Any] = self.context.get("memberships", {})
        member = members.get(obj.recorded_by_membership_id)
        return member.user.full_name if member is not None else ""

    def get_certificate_filename(self, obj: CalibrationRecord) -> str:
        if obj.certificate_file_id is None:
            return ""
        files: dict[uuid.UUID, Any] = self.context.get("files", {})
        frec = files.get(obj.certificate_file_id)
        return frec.original_filename if frec is not None else ""

    def get_certificate_mime_type(self, obj: CalibrationRecord) -> str:
        if obj.certificate_file_id is None:
            return ""
        files: dict[uuid.UUID, Any] = self.context.get("files", {})
        frec = files.get(obj.certificate_file_id)
        return frec.mime_type if frec is not None else ""

    def get_due_status(self, obj: CalibrationRecord) -> str:
        status_label, _ = compute_calibration_due_status(
            next_due_date=obj.next_due_date, today=self._today()
        )
        return status_label

    def get_days_until_due(self, obj: CalibrationRecord) -> int | None:
        _, delta = compute_calibration_due_status(
            next_due_date=obj.next_due_date, today=self._today()
        )
        return delta


class CalibrationRecordCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for recording an immutable equipment calibration event."""

    asset_id = serializers.UUIDField()
    provider_id = serializers.UUIDField(required=False, allow_null=True)
    calibrated_at = serializers.DateField()
    next_due_date = serializers.DateField(required=False, allow_null=True)
    result = serializers.ChoiceField(
        choices=CalibrationResult.choices,
        required=False,
        default=CalibrationResult.PASS,
    )
    certificate_number = serializers.CharField(
        max_length=100, required=False, allow_blank=True, default=""
    )
    certificate_file_id = serializers.UUIDField(required=False, allow_null=True)
    cost_paise = serializers.IntegerField(min_value=0, required=False, default=0)
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    mark_asset_under_maintenance = serializers.BooleanField(
        required=False, default=False
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        cal_date = attrs.get("calibrated_at")
        due_date = attrs.get("next_due_date")
        if cal_date is not None and due_date is not None and due_date < cal_date:
            raise ValidationDomainError(
                "next_due_date must be on or after calibrated_at.",
                code="INVALID_DATE_RANGE",
                field_errors={
                    "next_due_date": [
                        {
                            "code": "INVALID_DATE_RANGE",
                            "message": (
                                "next_due_date must be on or after calibrated_at."
                            ),
                        }
                    ]
                },
            )
        return attrs


class CalibrationCertificateUploadUrlRequestSerializer(
    serializers.Serializer[dict[str, Any]]
):
    """Input request for a scoped calibration certificate upload URL."""

    asset_id = serializers.UUIDField()
    original_filename = serializers.CharField(max_length=255)
    mime_type = serializers.CharField(max_length=120)
    size_bytes = serializers.IntegerField(min_value=1)


class CalibrationCertificateDownloadUrlResponseSerializer(
    serializers.Serializer[dict[str, Any]]
):
    """Scoped short-lived download URL response for calibration certificates."""

    calibration_id = serializers.UUIDField()
    file_record_id = serializers.UUIDField()
    original_filename = serializers.CharField()
    mime_type = serializers.CharField()
    size_bytes = serializers.IntegerField()
    download_url = serializers.URLField()
    expires_in = serializers.IntegerField()


class CalibrationAlertsResponseSerializer(serializers.Serializer[dict[str, Any]]):
    """Scoped alert summary of due-soon, overdue & failed calibrations."""

    as_of_date = serializers.DateField()
    window_days = serializers.IntegerField()
    overdue_count = serializers.IntegerField()
    due_soon_count = serializers.IntegerField()
    failed_count = serializers.IntegerField()
    total_alerts = serializers.IntegerField()
    results = CalibrationRecordSerializer(many=True)


# ---------------------------------------------------------------------------
# M4.5 Atomic Inventory Ledger, Adjustments, Suppliers & Purchases Serializers
# ---------------------------------------------------------------------------


class InventoryCategorySerializer(serializers.ModelSerializer[InventoryCategory]):
    """Tenant consumable inventory category serializer."""

    class Meta:
        model = InventoryCategory
        fields = ("id", "tenant_id", "code", "name", "is_active")
        read_only_fields = fields


class InventoryCategoryWriteSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for creating or updating an InventoryCategory."""

    code = serializers.CharField(max_length=32)
    name = serializers.CharField(max_length=120)
    is_active = serializers.BooleanField(required=False, default=True)


class InventoryLocationSerializer(serializers.ModelSerializer[InventoryLocation]):
    """Physical inventory store/cabinet projection with campus/dept/lab names."""

    campus_name = serializers.SerializerMethodField()
    department_name = serializers.SerializerMethodField()
    laboratory_code = serializers.SerializerMethodField()
    laboratory_name = serializers.SerializerMethodField()

    class Meta:
        model = InventoryLocation
        fields = (
            "id",
            "tenant_id",
            "campus_id",
            "department_id",
            "laboratory_id",
            "code",
            "name",
            "is_active",
            "campus_name",
            "department_name",
            "laboratory_code",
            "laboratory_name",
        )
        read_only_fields = fields

    def get_campus_name(self, obj: InventoryLocation) -> str:
        campuses = self.context.get("campuses", {})
        campus = campuses.get(obj.campus_id)
        return campus.name if campus is not None else ""

    def get_department_name(self, obj: InventoryLocation) -> str:
        if obj.department_id is None:
            return ""
        departments = self.context.get("departments", {})
        dept = departments.get(obj.department_id)
        return dept.name if dept is not None else ""

    def get_laboratory_code(self, obj: InventoryLocation) -> str:
        if obj.laboratory_id is None:
            return ""
        labs = self.context.get("labs", {})
        lab = labs.get(obj.laboratory_id)
        return lab.code if lab is not None else ""

    def get_laboratory_name(self, obj: InventoryLocation) -> str:
        if obj.laboratory_id is None:
            return ""
        labs = self.context.get("labs", {})
        lab = labs.get(obj.laboratory_id)
        return lab.name if lab is not None else ""


class InventoryLocationCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for creating an InventoryLocation."""

    campus_id = serializers.UUIDField()
    department_id = serializers.UUIDField(required=False, allow_null=True)
    laboratory_id = serializers.UUIDField(required=False, allow_null=True)
    code = serializers.CharField(max_length=32)
    name = serializers.CharField(max_length=140)
    is_active = serializers.BooleanField(required=False, default=True)


class InventoryLocationUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for patching an InventoryLocation."""

    department_id = serializers.UUIDField(required=False, allow_null=True)
    laboratory_id = serializers.UUIDField(required=False, allow_null=True)
    code = serializers.CharField(max_length=32, required=False)
    name = serializers.CharField(max_length=140, required=False)
    is_active = serializers.BooleanField(required=False)


class ConsumableLocationBalanceSerializer(serializers.Serializer[dict[str, Any]]):
    """Per-location balance summary nested inside ConsumableSerializer."""

    id = serializers.UUIDField()
    location_id = serializers.UUIDField()
    location_code = serializers.CharField()
    location_name = serializers.CharField()
    is_active_location = serializers.BooleanField()
    current_quantity = serializers.CharField()
    updated_at = serializers.CharField()


class ConsumableSerializer(serializers.ModelSerializer[Consumable]):
    """Master consumable catalog item enriched with current stock totals & alerts."""

    category_code = serializers.SerializerMethodField()
    category_name = serializers.SerializerMethodField()
    current_quantity = serializers.SerializerMethodField()
    scoped_quantity = serializers.SerializerMethodField()
    is_low_stock = serializers.SerializerMethodField()
    location_balances = serializers.SerializerMethodField()

    class Meta:
        model = Consumable
        fields = (
            "id",
            "tenant_id",
            "category_id",
            "sku",
            "name",
            "unit_of_measure",
            "minimum_threshold",
            "description",
            "is_active",
            "created_at",
            "updated_at",
            "category_code",
            "category_name",
            "current_quantity",
            "scoped_quantity",
            "is_low_stock",
            "location_balances",
        )
        read_only_fields = fields

    def _active_total(self, obj: Consumable) -> Decimal:
        totals: dict[uuid.UUID, Decimal] = self.context.get("active_totals", {})
        return totals.get(obj.id, Decimal("0.000"))

    def get_category_code(self, obj: Consumable) -> str:
        categories = self.context.get("categories", {})
        cat = categories.get(obj.category_id)
        return cat.code if cat is not None else ""

    def get_category_name(self, obj: Consumable) -> str:
        categories = self.context.get("categories", {})
        cat = categories.get(obj.category_id)
        return cat.name if cat is not None else ""

    def get_current_quantity(self, obj: Consumable) -> str:
        return f"{self._active_total(obj):.3f}"

    def get_scoped_quantity(self, obj: Consumable) -> str:
        scoped: dict[uuid.UUID, Decimal] = self.context.get("scoped_totals", {})
        val = scoped.get(obj.id, Decimal("0.000"))
        return f"{val:.3f}"

    def get_is_low_stock(self, obj: Consumable) -> bool:
        return self._active_total(obj) <= Decimal(obj.minimum_threshold)

    @extend_schema_field(ConsumableLocationBalanceSerializer(many=True))
    def get_location_balances(self, obj: Consumable) -> list[dict[str, Any]]:
        mapping: dict[uuid.UUID, list[dict[str, Any]]] = self.context.get(
            "location_balances", {}
        )
        return list(mapping.get(obj.id, []))


class ConsumableCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for creating a Consumable."""

    category_id = serializers.UUIDField()
    sku = serializers.CharField(max_length=64)
    name = serializers.CharField(max_length=180)
    unit_of_measure = serializers.CharField(
        max_length=24, required=False, default="UNITS"
    )
    minimum_threshold = serializers.DecimalField(
        max_digits=14,
        decimal_places=3,
        min_value=Decimal("0.000"),
        required=False,
        default=Decimal("0.000"),
    )
    description = serializers.CharField(required=False, allow_blank=True, default="")
    is_active = serializers.BooleanField(required=False, default=True)


class ConsumableUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for patching a Consumable."""

    expected_updated_at = serializers.DateTimeField(
        required=False,
        help_text=(
            "Optional ISO-8601 timestamp from the last read for optimistic locking; "
            "returns 409 CONFLICT if modified concurrently."
        ),
    )
    category_id = serializers.UUIDField(required=False)
    sku = serializers.CharField(max_length=64, required=False)
    name = serializers.CharField(max_length=180, required=False)
    unit_of_measure = serializers.CharField(max_length=24, required=False)
    minimum_threshold = serializers.DecimalField(
        max_digits=14,
        decimal_places=3,
        min_value=Decimal("0.000"),
        required=False,
    )
    description = serializers.CharField(required=False, allow_blank=True)
    is_active = serializers.BooleanField(required=False)


class InventoryBalanceSerializer(serializers.ModelSerializer[InventoryBalance]):
    """Scoped per-location stock balance projection."""

    consumable_sku = serializers.SerializerMethodField()
    consumable_name = serializers.SerializerMethodField()
    unit_of_measure = serializers.SerializerMethodField()
    minimum_threshold = serializers.SerializerMethodField()
    location_code = serializers.SerializerMethodField()
    location_name = serializers.SerializerMethodField()
    campus_id = serializers.SerializerMethodField()
    department_id = serializers.SerializerMethodField()
    is_active_location = serializers.SerializerMethodField()

    class Meta:
        model = InventoryBalance
        fields = (
            "id",
            "tenant_id",
            "consumable_id",
            "location_id",
            "current_quantity",
            "updated_at",
            "consumable_sku",
            "consumable_name",
            "unit_of_measure",
            "minimum_threshold",
            "location_code",
            "location_name",
            "campus_id",
            "department_id",
            "is_active_location",
        )
        read_only_fields = fields

    def _consumable(self, obj: InventoryBalance) -> Consumable | None:
        return cast(
            Consumable | None,
            self.context.get("consumables", {}).get(obj.consumable_id),
        )

    def _location(self, obj: InventoryBalance) -> InventoryLocation | None:
        return cast(
            InventoryLocation | None,
            self.context.get("locations", {}).get(obj.location_id),
        )

    def get_consumable_sku(self, obj: InventoryBalance) -> str:
        c = self._consumable(obj)
        return c.sku if c is not None else ""

    def get_consumable_name(self, obj: InventoryBalance) -> str:
        c = self._consumable(obj)
        return c.name if c is not None else ""

    def get_unit_of_measure(self, obj: InventoryBalance) -> str:
        c = self._consumable(obj)
        return c.unit_of_measure if c is not None else ""

    def get_minimum_threshold(self, obj: InventoryBalance) -> str:
        c = self._consumable(obj)
        return f"{Decimal(c.minimum_threshold):.3f}" if c is not None else "0.000"

    def get_location_code(self, obj: InventoryBalance) -> str:
        loc = self._location(obj)
        return loc.code if loc is not None else ""

    def get_location_name(self, obj: InventoryBalance) -> str:
        loc = self._location(obj)
        return loc.name if loc is not None else ""

    def get_campus_id(self, obj: InventoryBalance) -> uuid.UUID | None:
        loc = self._location(obj)
        return loc.campus_id if loc is not None else None

    def get_department_id(self, obj: InventoryBalance) -> uuid.UUID | None:
        loc = self._location(obj)
        return loc.department_id if loc is not None else None

    def get_is_active_location(self, obj: InventoryBalance) -> bool:
        loc = self._location(obj)
        return bool(loc.is_active) if loc is not None else False


class LinkableResearchProjectSerializer(serializers.Serializer[Any]):
    """Read-only projection of linkable ResearchProject rows for LabOps workflows."""

    id = serializers.UUIDField()
    project_code = serializers.CharField()
    title = serializers.CharField()
    project_type = serializers.CharField()
    status = serializers.CharField()
    campus_id = serializers.UUIDField()
    department_id = serializers.UUIDField()


class LinkableResearchProjectListResponseSerializer(
    serializers.Serializer[dict[str, Any]]
):
    """Non-paginated wrapper response for active linkable ResearchProjects."""

    results = LinkableResearchProjectSerializer(many=True)


class StockTransactionSerializer(serializers.ModelSerializer[StockTransaction]):
    """Immutable stock movement ledger serializer (API_SPECIFICATION §8.8)."""

    consumable_sku = serializers.SerializerMethodField()
    consumable_name = serializers.SerializerMethodField()
    unit_of_measure = serializers.SerializerMethodField()
    location_code = serializers.SerializerMethodField()
    location_name = serializers.SerializerMethodField()
    performed_by_name = serializers.SerializerMethodField()
    research_project_code = serializers.SerializerMethodField()
    research_project_title = serializers.SerializerMethodField()
    purchase_invoice_reference = serializers.SerializerMethodField()

    class Meta:
        model = StockTransaction
        fields = (
            "id",
            "tenant_id",
            "consumable_id",
            "location_id",
            "transaction_type",
            "delta_quantity",
            "balance_after",
            "research_project_id",
            "purchase_record_id",
            "performed_by_membership_id",
            "reference_note",
            "created_at",
            "consumable_sku",
            "consumable_name",
            "unit_of_measure",
            "location_code",
            "location_name",
            "performed_by_name",
            "research_project_code",
            "research_project_title",
            "purchase_invoice_reference",
        )
        read_only_fields = fields

    def _consumable(self, obj: StockTransaction) -> Consumable | None:
        return cast(
            Consumable | None,
            self.context.get("consumables", {}).get(obj.consumable_id),
        )

    def _location(self, obj: StockTransaction) -> InventoryLocation | None:
        return cast(
            InventoryLocation | None,
            self.context.get("locations", {}).get(obj.location_id),
        )

    def get_consumable_sku(self, obj: StockTransaction) -> str:
        c = self._consumable(obj)
        return c.sku if c is not None else ""

    def get_consumable_name(self, obj: StockTransaction) -> str:
        c = self._consumable(obj)
        return c.name if c is not None else ""

    def get_unit_of_measure(self, obj: StockTransaction) -> str:
        c = self._consumable(obj)
        return c.unit_of_measure if c is not None else ""

    def get_location_code(self, obj: StockTransaction) -> str:
        loc = self._location(obj)
        return loc.code if loc is not None else ""

    def get_location_name(self, obj: StockTransaction) -> str:
        loc = self._location(obj)
        return loc.name if loc is not None else ""

    def get_performed_by_name(self, obj: StockTransaction) -> str:
        member = self.context.get("memberships", {}).get(obj.performed_by_membership_id)
        return member.user.full_name if member is not None else ""

    def get_research_project_code(self, obj: StockTransaction) -> str:
        if obj.research_project_id is None:
            return ""
        proj = self.context.get("projects", {}).get(obj.research_project_id)
        return proj.project_code if proj is not None else ""

    def get_research_project_title(self, obj: StockTransaction) -> str:
        if obj.research_project_id is None:
            return ""
        proj = self.context.get("projects", {}).get(obj.research_project_id)
        return proj.title if proj is not None else ""

    def get_purchase_invoice_reference(self, obj: StockTransaction) -> str:
        if obj.purchase_record_id is None:
            return ""
        po = self.context.get("purchases", {}).get(obj.purchase_record_id)
        return po.invoice_reference if po is not None else ""


class StockTransactionCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for posting P0 stock ledger movements."""

    consumable_id = serializers.UUIDField()
    location_id = serializers.UUIDField()
    transaction_type = serializers.ChoiceField(
        choices=[
            (StockTransactionType.OPENING, "Opening Balance"),
            (StockTransactionType.RECEIPT, "Receipt"),
            (StockTransactionType.ISSUE, "Issue"),
            (StockTransactionType.RETURN, "Return"),
        ]
    )
    delta_quantity = serializers.DecimalField(max_digits=14, decimal_places=3)
    research_project_id = serializers.UUIDField(required=False, allow_null=True)
    purchase_record_id = serializers.UUIDField(required=False, allow_null=True)
    reference_note = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default=""
    )


class StockAdjustmentSerializer(serializers.ModelSerializer[StockAdjustment]):
    """Approval-gated stock variance adjustment request projection."""

    consumable_sku = serializers.SerializerMethodField()
    consumable_name = serializers.SerializerMethodField()
    unit_of_measure = serializers.SerializerMethodField()
    location_code = serializers.SerializerMethodField()
    location_name = serializers.SerializerMethodField()
    requested_by_name = serializers.SerializerMethodField()
    approved_by_name = serializers.SerializerMethodField()

    class Meta:
        model = StockAdjustment
        fields = (
            "id",
            "tenant_id",
            "consumable_id",
            "location_id",
            "adjustment_quantity",
            "reason_code",
            "justification",
            "status",
            "requested_by_membership_id",
            "approved_by_membership_id",
            "stock_transaction_id",
            "created_at",
            "decided_at",
            "consumable_sku",
            "consumable_name",
            "unit_of_measure",
            "location_code",
            "location_name",
            "requested_by_name",
            "approved_by_name",
        )
        read_only_fields = fields

    def get_consumable_sku(self, obj: StockAdjustment) -> str:
        c = self.context.get("consumables", {}).get(obj.consumable_id)
        return c.sku if c is not None else ""

    def get_consumable_name(self, obj: StockAdjustment) -> str:
        c = self.context.get("consumables", {}).get(obj.consumable_id)
        return c.name if c is not None else ""

    def get_unit_of_measure(self, obj: StockAdjustment) -> str:
        c = self.context.get("consumables", {}).get(obj.consumable_id)
        return c.unit_of_measure if c is not None else ""

    def get_location_code(self, obj: StockAdjustment) -> str:
        loc = self.context.get("locations", {}).get(obj.location_id)
        return loc.code if loc is not None else ""

    def get_location_name(self, obj: StockAdjustment) -> str:
        loc = self.context.get("locations", {}).get(obj.location_id)
        return loc.name if loc is not None else ""

    def get_requested_by_name(self, obj: StockAdjustment) -> str:
        member = self.context.get("memberships", {}).get(obj.requested_by_membership_id)
        return member.user.full_name if member is not None else ""

    def get_approved_by_name(self, obj: StockAdjustment) -> str:
        if obj.approved_by_membership_id is None:
            return ""
        member = self.context.get("memberships", {}).get(obj.approved_by_membership_id)
        return member.user.full_name if member is not None else ""


class StockAdjustmentCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for submitting a PENDING variance adjustment request."""

    consumable_id = serializers.UUIDField()
    location_id = serializers.UUIDField()
    adjustment_quantity = serializers.DecimalField(max_digits=14, decimal_places=3)
    reason_code = serializers.CharField(
        max_length=32, required=False, default="AUDIT_VARIANCE"
    )
    justification = serializers.CharField()


class StockAdjustmentDecideSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for approving or rejecting a PENDING stock adjustment."""

    decision = serializers.ChoiceField(
        choices=[
            (StockAdjustmentStatus.APPROVED, "Approved"),
            (StockAdjustmentStatus.REJECTED, "Rejected"),
        ]
    )
    review_note = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default=""
    )


class SupplierSerializer(serializers.ModelSerializer[Supplier]):
    """Full tenant supplier CRUD projection preserving SupplierSummary fields."""

    class Meta:
        model = Supplier
        fields = (
            "id",
            "name",
            "gstin",
            "contact_name",
            "email",
            "phone",
            "is_active",
            "address",
            "created_at",
        )
        read_only_fields = fields


class SupplierCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for registering a supplier vendor."""

    name = serializers.CharField(max_length=180)
    gstin = serializers.CharField(
        max_length=15, required=False, allow_null=True, allow_blank=True
    )
    contact_name = serializers.CharField(
        max_length=120, required=False, allow_blank=True, default=""
    )
    email = serializers.CharField(
        max_length=254, required=False, allow_blank=True, default=""
    )
    phone = serializers.CharField(
        max_length=24, required=False, allow_blank=True, default=""
    )
    address = serializers.CharField(required=False, allow_blank=True, default="")
    is_active = serializers.BooleanField(required=False, default=True)


class SupplierUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for updating a supplier vendor."""

    name = serializers.CharField(max_length=180, required=False)
    gstin = serializers.CharField(
        max_length=15, required=False, allow_null=True, allow_blank=True
    )
    contact_name = serializers.CharField(
        max_length=120, required=False, allow_blank=True
    )
    email = serializers.CharField(max_length=254, required=False, allow_blank=True)
    phone = serializers.CharField(max_length=24, required=False, allow_blank=True)
    address = serializers.CharField(required=False, allow_blank=True)
    is_active = serializers.BooleanField(required=False)


class PurchaseLinkedReceiptSerializer(serializers.Serializer[dict[str, Any]]):
    """Linked stock receipt summary for multi-receipt PO visibility."""

    id = serializers.UUIDField()
    location_id = serializers.UUIDField()
    location_code = serializers.CharField()
    location_name = serializers.CharField()
    delta_quantity = serializers.CharField()
    created_at = serializers.DateTimeField()


class PurchaseRecordSerializer(serializers.ModelSerializer[PurchaseRecord]):
    """Scoped procurement purchase record serializer with linked receipt & invoice."""

    supplier_name = serializers.SerializerMethodField()
    consumable_sku = serializers.SerializerMethodField()
    consumable_name = serializers.SerializerMethodField()
    consumable_uom = serializers.SerializerMethodField()
    asset_code = serializers.SerializerMethodField()
    asset_name = serializers.SerializerMethodField()
    item_kind = serializers.SerializerMethodField()
    invoice_filename = serializers.SerializerMethodField()
    invoice_mime_type = serializers.SerializerMethodField()
    recorded_by_name = serializers.SerializerMethodField()
    received_quantity = serializers.SerializerMethodField()
    remaining_quantity = serializers.SerializerMethodField()
    receipt_status = serializers.SerializerMethodField()
    linked_receipt_count = serializers.SerializerMethodField()
    linked_receipts = serializers.SerializerMethodField()
    linked_stock_transaction_id = serializers.SerializerMethodField()
    linked_location_id = serializers.SerializerMethodField()
    linked_location_code = serializers.SerializerMethodField()
    linked_location_name = serializers.SerializerMethodField()
    is_stock_received = serializers.SerializerMethodField()

    class Meta:
        model = PurchaseRecord
        fields = (
            "id",
            "tenant_id",
            "supplier_id",
            "consumable_id",
            "asset_id",
            "invoice_reference",
            "purchase_date",
            "quantity",
            "total_cost_paise",
            "invoice_file_id",
            "recorded_by_membership_id",
            "created_at",
            "supplier_name",
            "consumable_sku",
            "consumable_name",
            "consumable_uom",
            "asset_code",
            "asset_name",
            "item_kind",
            "invoice_filename",
            "invoice_mime_type",
            "recorded_by_name",
            "received_quantity",
            "remaining_quantity",
            "receipt_status",
            "linked_receipt_count",
            "linked_receipts",
            "linked_stock_transaction_id",
            "linked_location_id",
            "linked_location_code",
            "linked_location_name",
            "is_stock_received",
        )
        read_only_fields = fields

    def _linked_tx_list(self, obj: PurchaseRecord) -> list[StockTransaction]:
        tx_map = self.context.get("linked_transactions_by_purchase")
        if isinstance(tx_map, dict) and obj.id in tx_map:
            return cast(list[StockTransaction], tx_map[obj.id])
        legacy_tx = self.context.get("linked_transactions", {}).get(obj.id)
        return [cast(StockTransaction, legacy_tx)] if legacy_tx is not None else []

    def _linked_tx(self, obj: PurchaseRecord) -> StockTransaction | None:
        tx_list = self._linked_tx_list(obj)
        return tx_list[-1] if tx_list else None

    def _received_qty(self, obj: PurchaseRecord) -> Decimal:
        if obj.consumable_id is None:
            return Decimal("0.000")
        rec_map = self.context.get("received_quantities")
        if isinstance(rec_map, dict) and obj.id in rec_map:
            return Decimal(rec_map[obj.id]).quantize(Decimal("0.001"))
        tx_list = self._linked_tx_list(obj)
        total = sum((Decimal(tx.delta_quantity) for tx in tx_list), Decimal("0.000"))
        return total.quantize(Decimal("0.001"))

    def _remaining_qty(self, obj: PurchaseRecord) -> Decimal:
        if obj.consumable_id is None:
            return Decimal("0.000")
        rem = (Decimal(obj.quantity) - self._received_qty(obj)).quantize(
            Decimal("0.001")
        )
        return rem if rem > Decimal("0.000") else Decimal("0.000")

    def get_supplier_name(self, obj: PurchaseRecord) -> str:
        sup = self.context.get("suppliers", {}).get(obj.supplier_id)
        return sup.name if sup is not None else ""

    def get_consumable_sku(self, obj: PurchaseRecord) -> str:
        if obj.consumable_id is None:
            return ""
        c = self.context.get("consumables", {}).get(obj.consumable_id)
        return c.sku if c is not None else ""

    def get_consumable_name(self, obj: PurchaseRecord) -> str:
        if obj.consumable_id is None:
            return ""
        c = self.context.get("consumables", {}).get(obj.consumable_id)
        return c.name if c is not None else ""

    def get_consumable_uom(self, obj: PurchaseRecord) -> str:
        if obj.consumable_id is None:
            return ""
        c = self.context.get("consumables", {}).get(obj.consumable_id)
        return c.unit_of_measure if c is not None else ""

    def get_asset_code(self, obj: PurchaseRecord) -> str:
        if obj.asset_id is None:
            return ""
        a = self.context.get("assets", {}).get(obj.asset_id)
        return a.asset_code if a is not None else ""

    def get_asset_name(self, obj: PurchaseRecord) -> str:
        if obj.asset_id is None:
            return ""
        a = self.context.get("assets", {}).get(obj.asset_id)
        return a.name if a is not None else ""

    def get_item_kind(self, obj: PurchaseRecord) -> str:
        return "CONSUMABLE" if obj.consumable_id is not None else "ASSET"

    def get_invoice_filename(self, obj: PurchaseRecord) -> str:
        if obj.invoice_file_id is None:
            return ""
        f = self.context.get("files", {}).get(obj.invoice_file_id)
        return f.original_filename if f is not None else ""

    def get_invoice_mime_type(self, obj: PurchaseRecord) -> str:
        if obj.invoice_file_id is None:
            return ""
        f = self.context.get("files", {}).get(obj.invoice_file_id)
        return f.mime_type if f is not None else ""

    def get_recorded_by_name(self, obj: PurchaseRecord) -> str:
        member = self.context.get("memberships", {}).get(obj.recorded_by_membership_id)
        return member.user.full_name if member is not None else ""

    def get_received_quantity(self, obj: PurchaseRecord) -> str:
        return f"{self._received_qty(obj):.3f}"

    def get_remaining_quantity(self, obj: PurchaseRecord) -> str:
        return f"{self._remaining_qty(obj):.3f}"

    @extend_schema_field(
        serializers.ChoiceField(
            choices=("ASSET", "UNRECEIVED", "PARTIALLY_RECEIVED", "RECEIVED")
        )
    )
    def get_receipt_status(self, obj: PurchaseRecord) -> str:
        if obj.consumable_id is None:
            return "ASSET"
        received = self._received_qty(obj)
        if received <= Decimal("0.000"):
            return "UNRECEIVED"
        if self._remaining_qty(obj) <= Decimal("0.000"):
            return "RECEIVED"
        return "PARTIALLY_RECEIVED"

    def get_linked_receipt_count(self, obj: PurchaseRecord) -> int:
        return len(self._linked_tx_list(obj))

    @extend_schema_field(PurchaseLinkedReceiptSerializer(many=True))
    def get_linked_receipts(self, obj: PurchaseRecord) -> list[dict[str, Any]]:
        locations = self.context.get("locations", {})
        out: list[dict[str, Any]] = []
        for tx in self._linked_tx_list(obj):
            loc = locations.get(tx.location_id)
            out.append(
                {
                    "id": str(tx.id),
                    "location_id": str(tx.location_id),
                    "location_code": loc.code if loc is not None else "",
                    "location_name": loc.name if loc is not None else "",
                    "delta_quantity": f"{Decimal(tx.delta_quantity):.3f}",
                    "created_at": tx.created_at.isoformat(),
                }
            )
        return out

    def get_linked_stock_transaction_id(self, obj: PurchaseRecord) -> uuid.UUID | None:
        tx = self._linked_tx(obj)
        return tx.id if tx is not None else None

    def get_linked_location_id(self, obj: PurchaseRecord) -> uuid.UUID | None:
        tx = self._linked_tx(obj)
        return tx.location_id if tx is not None else None

    def get_linked_location_code(self, obj: PurchaseRecord) -> str:
        tx = self._linked_tx(obj)
        if tx is None:
            return ""
        loc = self.context.get("locations", {}).get(tx.location_id)
        return loc.code if loc is not None else ""

    def get_linked_location_name(self, obj: PurchaseRecord) -> str:
        tx = self._linked_tx(obj)
        if tx is None:
            return ""
        loc = self.context.get("locations", {}).get(tx.location_id)
        return loc.name if loc is not None else ""

    def get_is_stock_received(self, obj: PurchaseRecord) -> bool:
        if obj.consumable_id is None:
            return False
        return self._remaining_qty(obj) <= Decimal("0.000")


class _StrictIntegerField(serializers.IntegerField):
    """IntegerField accepting genuine JSON/Python ints without float/str coercion."""

    def to_internal_value(self, data: Any) -> int:
        if isinstance(data, bool) or not isinstance(data, int):
            self.fail("invalid")
        return cast(int, data)


class PurchaseRecordCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for recording a consumable or equipment purchase record."""

    supplier_id = serializers.UUIDField()
    consumable_id = serializers.UUIDField(required=False, allow_null=True)
    asset_id = serializers.UUIDField(required=False, allow_null=True)
    location_id = serializers.UUIDField(required=False, allow_null=True)
    invoice_reference = serializers.CharField(
        max_length=100, required=False, allow_blank=True, default=""
    )
    purchase_date = serializers.DateField()
    quantity = serializers.DecimalField(
        max_digits=14, decimal_places=3, required=False, default=Decimal("1.000")
    )
    total_cost_paise = _StrictIntegerField()
    invoice_file_id = serializers.UUIDField(required=False, allow_null=True)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs.get("quantity") is not None and attrs["quantity"] <= Decimal("0.000"):
            raise ValidationDomainError("Purchase quantity must be strictly positive.")
        total_cost_paise = attrs.get("total_cost_paise")
        if isinstance(total_cost_paise, bool) or not isinstance(total_cost_paise, int):
            raise ValidationDomainError(
                "total_cost_paise must be a genuine non-negative integer."
            )
        if total_cost_paise < 0:
            raise ValidationDomainError("total_cost_paise cannot be negative.")
        return attrs


class PurchaseInvoiceAttachSerializer(serializers.Serializer[dict[str, Any]]):
    """Input payload for binding a confirmed invoice FileRecord to a purchase."""

    file_record_id = serializers.UUIDField()


class PurchaseInvoiceUploadUrlRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Input request for a scoped purchase bill PDF/image presigned upload URL."""

    original_filename = serializers.CharField(max_length=255)
    mime_type = serializers.CharField(max_length=120)
    size_bytes = serializers.IntegerField(min_value=1)
    purchase_id = serializers.UUIDField(required=False, allow_null=True)


class PurchaseInvoiceDownloadUrlResponseSerializer(
    serializers.Serializer[dict[str, Any]]
):
    """Scoped short-lived download URL response for purchase bill files."""

    purchase_id = serializers.UUIDField()
    file_record_id = serializers.UUIDField()
    original_filename = serializers.CharField()
    mime_type = serializers.CharField()
    size_bytes = serializers.IntegerField()
    download_url = serializers.URLField()
    expires_in = serializers.IntegerField()


# ---------------------------------------------------------------------------
# M4.6 Bookings & Bulk Imports Serializers
# ---------------------------------------------------------------------------


def _format_membership_identity(membership: Any | None) -> tuple[str, str]:
    if membership is None:
        return "", ""
    user = getattr(membership, "user", None)
    if user is None:
        return "", ""
    email = str(getattr(user, "email", "") or "")
    full_name = str(getattr(user, "full_name", "") or "").strip()
    if not full_name:
        full_name = (
            f"{getattr(user, 'first_name', '')} {getattr(user, 'last_name', '')}"
        ).strip()
    return full_name or email, email


class BookingConflictItemSerializer(serializers.Serializer[dict[str, Any]]):
    """Individual blocking reservation overlap item."""

    booking_id = serializers.UUIDField()
    resource_type = serializers.ChoiceField(choices=BookingResourceType.choices)
    laboratory_id = serializers.UUIDField(allow_null=True)
    asset_id = serializers.UUIDField(allow_null=True)
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    status = serializers.ChoiceField(choices=BookingStatus.choices)
    conflict_source = serializers.CharField()


class BookingApprovalEntrySerializer(serializers.Serializer[dict[str, Any]]):
    """Immutable append-only approval decision entry."""

    id = serializers.UUIDField()
    decision = serializers.CharField()
    remarks = serializers.CharField()
    decided_at = serializers.DateTimeField()
    decided_by_membership_id = serializers.UUIDField()
    decided_by_name = serializers.CharField()
    decided_by_email = serializers.CharField()


class BookingTimelineEventSerializer(serializers.Serializer[dict[str, Any]]):
    """Chronological audit & decision timeline item for a booking."""

    event_type = serializers.CharField()
    timestamp = serializers.DateTimeField()
    actor_membership_id = serializers.UUIDField(allow_null=True)
    actor_name = serializers.CharField()
    actor_email = serializers.CharField()
    remarks = serializers.CharField()


class BookingSerializer(serializers.ModelSerializer[Booking]):
    """Hydrated Booking response with resource, project, requester & timeline."""

    laboratory_code = serializers.SerializerMethodField()
    laboratory_name = serializers.SerializerMethodField()
    asset_code = serializers.SerializerMethodField()
    asset_name = serializers.SerializerMethodField()
    campus_id = serializers.SerializerMethodField()
    department_id = serializers.SerializerMethodField()
    research_project_code = serializers.SerializerMethodField()
    research_project_title = serializers.SerializerMethodField()
    requested_by_name = serializers.SerializerMethodField()
    requested_by_email = serializers.SerializerMethodField()
    approvals = serializers.SerializerMethodField()
    timeline = serializers.SerializerMethodField()
    existing_conflict_count = serializers.SerializerMethodField()
    impact_reason = serializers.SerializerMethodField()

    class Meta:
        model = Booking
        fields = (
            "id",
            "tenant_id",
            "resource_type",
            "laboratory_id",
            "laboratory_code",
            "laboratory_name",
            "asset_id",
            "asset_code",
            "asset_name",
            "campus_id",
            "department_id",
            "research_project_id",
            "research_project_code",
            "research_project_title",
            "requested_by_membership_id",
            "requested_by_name",
            "requested_by_email",
            "starts_at",
            "ends_at",
            "purpose",
            "status",
            "impact_flagged",
            "impact_reason",
            "created_at",
            "updated_at",
            "approvals",
            "timeline",
            "existing_conflict_count",
        )
        read_only_fields = fields

    def _resolve_lab(self, obj: Booking) -> Laboratory | None:
        labs: dict[uuid.UUID, Laboratory] = self.context.get("laboratories", {})
        if obj.laboratory_id is not None:
            return labs.get(obj.laboratory_id)
        if obj.asset_id is not None:
            asset = self.context.get("assets", {}).get(obj.asset_id)
            if asset is not None:
                return labs.get(asset.laboratory_id)
        return None

    def get_laboratory_code(self, obj: Booking) -> str:
        lab = self._resolve_lab(obj)
        return lab.code if lab is not None else ""

    def get_laboratory_name(self, obj: Booking) -> str:
        lab = self._resolve_lab(obj)
        return lab.name if lab is not None else ""

    def get_asset_code(self, obj: Booking) -> str:
        if obj.asset_id is None:
            return ""
        asset = self.context.get("assets", {}).get(obj.asset_id)
        return asset.asset_code if asset is not None else ""

    def get_asset_name(self, obj: Booking) -> str:
        if obj.asset_id is None:
            return ""
        asset = self.context.get("assets", {}).get(obj.asset_id)
        return asset.name if asset is not None else ""

    @extend_schema_field(serializers.UUIDField(allow_null=True))
    def get_campus_id(self, obj: Booking) -> uuid.UUID | None:
        lab = self._resolve_lab(obj)
        return lab.campus_id if lab is not None else None

    @extend_schema_field(serializers.UUIDField(allow_null=True))
    def get_department_id(self, obj: Booking) -> uuid.UUID | None:
        lab = self._resolve_lab(obj)
        return lab.department_id if lab is not None else None

    def get_research_project_code(self, obj: Booking) -> str:
        if obj.research_project_id is None:
            return ""
        proj = self.context.get("research_projects", {}).get(obj.research_project_id)
        return str(getattr(proj, "project_code", "") or "")

    def get_research_project_title(self, obj: Booking) -> str:
        if obj.research_project_id is None:
            return ""
        proj = self.context.get("research_projects", {}).get(obj.research_project_id)
        return str(getattr(proj, "title", "") or "")

    def get_requested_by_name(self, obj: Booking) -> str:
        mem = self.context.get("memberships", {}).get(obj.requested_by_membership_id)
        name, _ = _format_membership_identity(mem)
        return name

    def get_requested_by_email(self, obj: Booking) -> str:
        mem = self.context.get("memberships", {}).get(obj.requested_by_membership_id)
        _, email = _format_membership_identity(mem)
        return email

    @extend_schema_field(BookingApprovalEntrySerializer(many=True))
    def get_approvals(self, obj: Booking) -> list[dict[str, Any]]:
        memberships = self.context.get("memberships", {})
        entries: list[dict[str, Any]] = []
        for appr in self.context.get("approvals", {}).get(obj.id, []):
            mem = memberships.get(appr.decided_by_membership_id)
            name, email = _format_membership_identity(mem)
            entries.append(
                {
                    "id": appr.id,
                    "decision": appr.decision,
                    "remarks": appr.remarks,
                    "decided_at": appr.decided_at,
                    "decided_by_membership_id": appr.decided_by_membership_id,
                    "decided_by_name": name,
                    "decided_by_email": email,
                }
            )
        return entries

    @extend_schema_field(BookingTimelineEventSerializer(many=True))
    def get_timeline(self, obj: Booking) -> list[dict[str, Any]]:
        memberships = self.context.get("memberships", {})
        req_name, req_email = _format_membership_identity(
            memberships.get(obj.requested_by_membership_id)
        )
        timeline: list[dict[str, Any]] = [
            {
                "event_type": "REQUESTED",
                "timestamp": obj.created_at,
                "actor_membership_id": obj.requested_by_membership_id,
                "actor_name": req_name,
                "actor_email": req_email,
                "remarks": obj.purpose,
            }
        ]
        for appr in self.context.get("approvals", {}).get(obj.id, []):
            name, email = _format_membership_identity(
                memberships.get(appr.decided_by_membership_id)
            )
            timeline.append(
                {
                    "event_type": appr.decision,
                    "timestamp": appr.decided_at,
                    "actor_membership_id": appr.decided_by_membership_id,
                    "actor_name": name,
                    "actor_email": email,
                    "remarks": appr.remarks,
                }
            )
        action_labels = {
            "labops.booking.checked_in": "CHECKED_IN",
            "labops.booking.completed": "COMPLETED",
            "labops.booking.impact_flagged": "IMPACT_FLAGGED",
            "labops.booking.impact_cleared": "IMPACT_CLEARED",
        }
        for evt in self.context.get("audit_events", {}).get(obj.id, []):
            label = action_labels.get(evt.action)
            if not label:
                continue
            name, email = _format_membership_identity(
                memberships.get(evt.actor_membership_id)
            )
            changes = evt.changes if isinstance(evt.changes, dict) else {}
            remarks = str(changes.get("remarks", "") or changes.get("reason", "") or "")
            timeline.append(
                {
                    "event_type": label,
                    "timestamp": evt.created_at,
                    "actor_membership_id": evt.actor_membership_id,
                    "actor_name": name,
                    "actor_email": email,
                    "remarks": remarks,
                }
            )
        timeline.sort(key=lambda item: item["timestamp"])
        return timeline

    def get_existing_conflict_count(self, obj: Booking) -> int:
        counts = self.context.get("existing_conflict_counts", {})
        return int(counts.get(obj.id, 0) or 0)

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_impact_reason(self, obj: Booking) -> str | None:
        asset = (
            self.context.get("assets", {}).get(obj.asset_id)
            if obj.asset_id is not None
            else None
        )
        lab = self._resolve_lab(obj)
        proj = (
            self.context.get("research_projects", {}).get(obj.research_project_id)
            if obj.research_project_id is not None
            else None
        )
        audit_events = self.context.get("audit_events", {}).get(obj.id, [])
        return resolve_effective_booking_impact_reason(
            booking=obj,
            laboratory=lab,
            asset=asset,
            project_summary=proj,
            audit_events=audit_events,
        )


class BookingRequestCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create payload for LABORATORY or ASSET booking request."""

    resource_type = serializers.ChoiceField(choices=BookingResourceType.choices)
    laboratory_id = serializers.UUIDField(required=False, allow_null=True)
    asset_id = serializers.UUIDField(required=False, allow_null=True)
    research_project_id = serializers.UUIDField(required=False, allow_null=True)
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    purpose = serializers.CharField(max_length=255)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        r_type = attrs.get("resource_type")
        lab_id = attrs.get("laboratory_id")
        asset_id = attrs.get("asset_id")
        if r_type == BookingResourceType.LABORATORY and (
            lab_id is None or asset_id is not None
        ):
            raise ValidationDomainError(
                "LABORATORY bookings require laboratory_id and must omit asset_id."
            )
        if r_type == BookingResourceType.ASSET and (
            asset_id is None or lab_id is not None
        ):
            raise ValidationDomainError(
                "ASSET bookings require asset_id and must omit laboratory_id."
            )
        if attrs["ends_at"] <= attrs["starts_at"]:
            raise ValidationDomainError("ends_at must be strictly after starts_at.")
        if not str(attrs.get("purpose") or "").strip():
            raise ValidationDomainError("Booking purpose is required.")
        return attrs


class BookingAvailabilityRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Availability check input for time slot + FOLLOW_LAB_LOCK preview."""

    resource_type = serializers.ChoiceField(choices=BookingResourceType.choices)
    laboratory_id = serializers.UUIDField(required=False, allow_null=True)
    asset_id = serializers.UUIDField(required=False, allow_null=True)
    research_project_id = serializers.UUIDField(required=False, allow_null=True)
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    exclude_booking_id = serializers.UUIDField(required=False, allow_null=True)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        r_type = attrs.get("resource_type")
        lab_id = attrs.get("laboratory_id")
        asset_id = attrs.get("asset_id")
        if r_type == BookingResourceType.LABORATORY and (
            lab_id is None or asset_id is not None
        ):
            raise ValidationDomainError(
                "LABORATORY checks require laboratory_id and must omit asset_id."
            )
        if r_type == BookingResourceType.ASSET and (
            asset_id is None or lab_id is not None
        ):
            raise ValidationDomainError(
                "ASSET checks require asset_id and must omit laboratory_id."
            )
        if attrs["ends_at"] <= attrs["starts_at"]:
            raise ValidationDomainError("ends_at must be strictly after starts_at.")
        return attrs


class BookingAvailabilityResponseSerializer(serializers.Serializer[dict[str, Any]]):
    """Availability response with FOLLOW_LAB_LOCK & active overlap breakdown."""

    available = serializers.BooleanField()
    resource_bookable = serializers.BooleanField()
    follow_lab_lock_active = serializers.BooleanField()
    resource_type = serializers.ChoiceField(choices=BookingResourceType.choices)
    laboratory_id = serializers.UUIDField(allow_null=True)
    asset_id = serializers.UUIDField(allow_null=True)
    reason = serializers.CharField()
    blocking_conflict_count = serializers.IntegerField()
    conflicts = BookingConflictItemSerializer(many=True)


class BookingDecisionSerializer(serializers.Serializer[dict[str, Any]]):
    """Approve or reject payload with optional remarks and optimistic lock."""

    remarks = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=2000
    )
    expected_updated_at = serializers.DateTimeField(required=False, allow_null=True)


class BookingCancelSerializer(serializers.Serializer[dict[str, Any]]):
    """Cancel payload accepting either remarks or reason plus optimistic lock."""

    remarks = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=2000
    )
    reason = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=2000
    )
    expected_updated_at = serializers.DateTimeField(required=False, allow_null=True)


class BookingLifecycleSerializer(serializers.Serializer[dict[str, Any]]):
    """Check-in or complete payload with optional notes and optimistic lock."""

    remarks = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=2000
    )
    expected_updated_at = serializers.DateTimeField(required=False, allow_null=True)


class ImportQuotaPreviewSerializer(serializers.Serializer[dict[str, Any]]):
    """Non-retired asset quota projection reported during import validation."""

    quota_key = serializers.CharField()
    current_usage = serializers.IntegerField()
    incoming_billable_count = serializers.IntegerField()
    projected_usage = serializers.IntegerField()
    limit_value = serializers.IntegerField(allow_null=True)
    would_exceed = serializers.BooleanField()
    message = serializers.CharField()


class ImportRowErrorSerializer(serializers.Serializer[dict[str, Any]]):
    """Bounded per-row validation error item."""

    row_number = serializers.IntegerField()
    asset_code = serializers.CharField()
    field = serializers.CharField()
    error_code = serializers.CharField()
    message = serializers.CharField()


class ImportSampleAssetRowSerializer(serializers.Serializer[dict[str, Any]]):
    """Validated asset preview sample entry."""

    row_number = serializers.IntegerField()
    asset_code = serializers.CharField()
    name = serializers.CharField()
    laboratory_code = serializers.CharField()
    category_code = serializers.CharField()
    operational_status = serializers.CharField()
    condition = serializers.CharField()
    purchase_cost_paise = serializers.IntegerField(allow_null=True)


class ImportJobSerializer(serializers.ModelSerializer[ImportJob]):
    """Scoped ImportJob projection with validation preview, mapping & quota info."""

    source_filename = serializers.SerializerMethodField()
    source_size_bytes = serializers.SerializerMethodField()
    error_report_filename = serializers.SerializerMethodField()
    initiated_by_name = serializers.SerializerMethodField()
    initiated_by_email = serializers.SerializerMethodField()
    file_format = serializers.SerializerMethodField()
    detected_headers = serializers.SerializerMethodField()
    column_mapping = serializers.SerializerMethodField()
    quota_preview = serializers.SerializerMethodField()
    sample_valid_rows = serializers.SerializerMethodField()
    row_errors = serializers.SerializerMethodField()
    errors_truncated = serializers.SerializerMethodField()
    fatal_error = serializers.SerializerMethodField()
    error_report_note = serializers.SerializerMethodField()

    class Meta:
        model = ImportJob
        fields = (
            "id",
            "tenant_id",
            "import_type",
            "source_file_id",
            "source_filename",
            "source_size_bytes",
            "error_report_file_id",
            "error_report_filename",
            "initiated_by_membership_id",
            "initiated_by_name",
            "initiated_by_email",
            "status",
            "total_rows",
            "valid_rows",
            "imported_rows",
            "failed_rows",
            "file_format",
            "detected_headers",
            "column_mapping",
            "quota_preview",
            "sample_valid_rows",
            "row_errors",
            "errors_truncated",
            "fatal_error",
            "error_report_note",
            "created_at",
            "completed_at",
        )
        read_only_fields = fields

    def _summary(self, obj: ImportJob) -> dict[str, Any]:
        return obj.error_summary if isinstance(obj.error_summary, dict) else {}

    def get_source_filename(self, obj: ImportJob) -> str:
        rec = self.context.get("files", {}).get(obj.source_file_id)
        return str(rec.original_filename) if rec is not None else ""

    def get_source_size_bytes(self, obj: ImportJob) -> int:
        rec = self.context.get("files", {}).get(obj.source_file_id)
        return int(rec.size_bytes) if rec is not None else 0

    def get_error_report_filename(self, obj: ImportJob) -> str:
        if obj.error_report_file_id is None:
            return ""
        rec = self.context.get("files", {}).get(obj.error_report_file_id)
        return str(rec.original_filename) if rec is not None else ""

    def get_initiated_by_name(self, obj: ImportJob) -> str:
        mem = self.context.get("memberships", {}).get(obj.initiated_by_membership_id)
        name, _ = _format_membership_identity(mem)
        return name

    def get_initiated_by_email(self, obj: ImportJob) -> str:
        mem = self.context.get("memberships", {}).get(obj.initiated_by_membership_id)
        _, email = _format_membership_identity(mem)
        return email

    def get_file_format(self, obj: ImportJob) -> str:
        return str(self._summary(obj).get("file_format", "") or "")

    @extend_schema_field(serializers.ListField(child=serializers.CharField()))
    def get_detected_headers(self, obj: ImportJob) -> list[str]:
        raw = self._summary(obj).get("detected_headers")
        return [str(h) for h in raw] if isinstance(raw, list) else []

    @extend_schema_field(serializers.DictField(child=serializers.CharField()))
    def get_column_mapping(self, obj: ImportJob) -> dict[str, str]:
        raw = self._summary(obj).get("column_mapping")
        return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}

    @extend_schema_field(ImportQuotaPreviewSerializer(allow_null=True))
    def get_quota_preview(self, obj: ImportJob) -> dict[str, Any] | None:
        raw = self._summary(obj).get("quota_preview")
        return dict(raw) if isinstance(raw, dict) else None

    @extend_schema_field(ImportSampleAssetRowSerializer(many=True))
    def get_sample_valid_rows(self, obj: ImportJob) -> list[dict[str, Any]]:
        raw = self._summary(obj).get("sample_valid_rows")
        return (
            [dict(r) for r in raw if isinstance(r, dict)]
            if isinstance(raw, list)
            else []
        )

    @extend_schema_field(ImportRowErrorSerializer(many=True))
    def get_row_errors(self, obj: ImportJob) -> list[dict[str, Any]]:
        raw = self._summary(obj).get("errors")
        return (
            [dict(e) for e in raw if isinstance(e, dict)]
            if isinstance(raw, list)
            else []
        )

    def get_errors_truncated(self, obj: ImportJob) -> bool:
        return bool(self._summary(obj).get("errors_truncated", False))

    def get_fatal_error(self, obj: ImportJob) -> str:
        return str(self._summary(obj).get("fatal_error", "") or "")

    def get_error_report_note(self, obj: ImportJob) -> str:
        return str(self._summary(obj).get("error_report_note", "") or "")


class AssetImportUploadUrlRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Presign upload request for CSV/XLSX bulk asset import sheets."""

    original_filename = serializers.CharField(max_length=255)
    mime_type = serializers.CharField(max_length=120)
    size_bytes = _StrictIntegerField(min_value=1, max_value=20 * 1024 * 1024)


class ImportJobCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create and immediately validate a bulk import job for a FileRecord."""

    source_file_id = serializers.UUIDField()
    import_type = serializers.CharField(required=False, default="ASSETS", max_length=32)
    column_mapping = serializers.DictField(
        child=serializers.CharField(allow_blank=True, max_length=120),
        required=False,
        allow_null=True,
    )
    run_async = serializers.BooleanField(required=False, default=False)


class ImportJobValidateSerializer(serializers.Serializer[dict[str, Any]]):
    """Re-validate an ImportJob with updated canonical -> header mapping."""

    column_mapping = serializers.DictField(
        child=serializers.CharField(allow_blank=True, max_length=120),
        required=False,
        allow_null=True,
    )


class ImportJobConfirmSerializer(serializers.Serializer[dict[str, Any]]):
    """Confirm atomic commit for a PREVIEW_READY bulk import job."""

    skip_invalid_rows = serializers.BooleanField(required=False, default=False)
    run_async = serializers.BooleanField(required=False, default=False)


class ImportErrorDownloadUrlResponseSerializer(serializers.Serializer[dict[str, Any]]):
    """Short-lived download URL response for CWE-1236 sanitized error CSV."""

    import_job_id = serializers.UUIDField()
    file_record_id = serializers.UUIDField()
    original_filename = serializers.CharField()
    mime_type = serializers.CharField()
    size_bytes = serializers.IntegerField()
    download_url = serializers.URLField()
    expires_in = serializers.IntegerField()


# ---------------------------------------------------------------------------
# M4.7 Basic Operational Dashboard Serializers (AC-LAB-10, GOV-037)
# ---------------------------------------------------------------------------


class LabOpsDashboardFiltersSerializer(serializers.Serializer[dict[str, Any]]):
    """Resolved query filters and centralized GOV-013 policy metadata."""

    campus_id = serializers.UUIDField(allow_null=True)
    department_id = serializers.UUIDField(allow_null=True)
    date_from = serializers.DateField()
    date_to = serializers.DateField()
    include_retired = serializers.BooleanField()
    scope_level = serializers.ChoiceField(choices=ScopeLevel.choices)
    bookable_hours_per_day = serializers.IntegerField()
    days_in_period = serializers.IntegerField()


class LabOpsDashboardMetricsSerializer(serializers.Serializer[dict[str, Any]]):
    """Eleven scoped operational summary metrics per LABOPS_SPECIFICATION §3.8."""

    total_assets = serializers.IntegerField()
    active_assets = serializers.IntegerField()
    assets_under_maintenance = serializers.IntegerField()
    open_maintenance_requests = serializers.IntegerField()
    overdue_calibration_count = serializers.IntegerField()
    upcoming_calibration_30d_count = serializers.IntegerField()
    low_stock_inventory_count = serializers.IntegerField()
    active_bookings_count = serializers.IntegerField()
    upcoming_bookings_today_count = serializers.IntegerField()
    pending_booking_approvals_count = serializers.IntegerField()
    asset_utilization_percent = serializers.DecimalField(max_digits=7, decimal_places=2)
    bookable_asset_count = serializers.IntegerField()
    booked_asset_hours = serializers.DecimalField(max_digits=10, decimal_places=2)
    bookable_hours_in_period = serializers.IntegerField()
    maintenance_expenditure_paise = serializers.IntegerField()


class LabOpsDashboardResponseSerializer(serializers.Serializer[dict[str, Any]]):
    """Phase-4 basic LabOps operational dashboard response envelope."""

    as_of_date = serializers.DateField()
    filters = LabOpsDashboardFiltersSerializer()
    metrics = LabOpsDashboardMetricsSerializer()
