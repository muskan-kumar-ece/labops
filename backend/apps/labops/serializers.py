"""DRF serializers for LabOps M4.3 laboratory, asset, QR & document APIs."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any, cast

import segno
from rest_framework import serializers

from apps.core.exceptions import ValidationDomainError
from apps.labops.enums import (
    AssetBookingMode,
    AssetCondition,
    AssetDocumentType,
    AssetOperationalStatus,
    CalibrationResult,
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
    AssetStatusHistory,
    AssetTransfer,
    CalibrationProvider,
    CalibrationRecord,
    Consumable,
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
from apps.labops.selectors import (
    compute_calibration_due_status,
    compute_effective_asset_bookable,
)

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
    """Render inline monochrome QR SVG locally without network requests."""
    if not qr_identifier:
        return ""
    qr = segno.make(qr_identifier, error="m")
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

    def get_qr_svg(self, obj: Asset) -> str:
        if not bool(self.context.get("include_qr_svg", False)):
            return ""
        return render_qr_svg(obj.qr_identifier)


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
# M4.5 Inventory, Stock Ledger & Procurement
# ---------------------------------------------------------------------------


class InventoryCategorySerializer(serializers.ModelSerializer[InventoryCategory]):
    class Meta:
        model = InventoryCategory
        fields = ("id", "name", "code", "is_active", "created_at", "updated_at")
        read_only_fields = ("id", "created_at", "updated_at")


class ConsumableSerializer(serializers.ModelSerializer[Consumable]):
    class Meta:
        model = Consumable
        fields = (
            "id",
            "category_id",
            "sku",
            "name",
            "unit_of_measure",
            "minimum_threshold",
            "description",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")

    def validate_minimum_threshold(self, value: Any) -> Any:
        if value < 0:
            raise serializers.ValidationError("Minimum threshold cannot be negative.")
        return value


class InventoryLocationSerializer(serializers.ModelSerializer[InventoryLocation]):
    class Meta:
        model = InventoryLocation
        fields = (
            "id",
            "campus_id",
            "department_id",
            "laboratory_id",
            "name",
            "code",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")


class InventoryBalanceSerializer(serializers.ModelSerializer[InventoryBalance]):
    consumable = serializers.SerializerMethodField()

    class Meta:
        model = InventoryBalance
        fields = (
            "id",
            "consumable_id",
            "consumable",
            "location_id",
            "current_quantity",
            "updated_at",
        )
        read_only_fields = fields

    def get_consumable(self, obj: InventoryBalance) -> dict[str, str] | None:
        item = self.context.get("consumables", {}).get(obj.consumable_id)
        if item is None:
            return None
        return {
            "sku": item.sku,
            "name": item.name,
            "unit_of_measure": item.unit_of_measure,
        }


class StockTransactionSerializer(serializers.ModelSerializer[StockTransaction]):
    class Meta:
        model = StockTransaction
        fields = (
            "id",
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
        )
        read_only_fields = fields


class StockTransactionCreateSerializer(serializers.Serializer[dict[str, Any]]):
    consumable_id = serializers.UUIDField()
    location_id = serializers.UUIDField()
    transaction_type = serializers.ChoiceField(choices=StockTransactionType.choices)
    delta_quantity = serializers.DecimalField(max_digits=14, decimal_places=3)
    research_project_id = serializers.UUIDField(required=False, allow_null=True)
    purchase_record_id = serializers.UUIDField(required=False, allow_null=True)
    reference_note = serializers.CharField(
        required=False, allow_blank=True, max_length=255
    )


class StockAdjustmentSerializer(serializers.ModelSerializer[StockAdjustment]):
    class Meta:
        model = StockAdjustment
        fields = (
            "id",
            "consumable_id",
            "location_id",
            "adjustment_quantity",
            "reason_code",
            "justification",
            "status",
            "requested_by_membership_id",
            "approved_by_membership_id",
            "stock_transaction_id",
            "decided_at",
            "created_at",
        )
        read_only_fields = (
            "id",
            "status",
            "requested_by_membership_id",
            "approved_by_membership_id",
            "stock_transaction_id",
            "decided_at",
            "created_at",
        )


class StockAdjustmentCreateSerializer(serializers.Serializer[dict[str, Any]]):
    consumable_id = serializers.UUIDField()
    location_id = serializers.UUIDField()
    adjustment_quantity = serializers.DecimalField(max_digits=14, decimal_places=3)
    reason_code = serializers.CharField(max_length=32)
    justification = serializers.CharField()


class StockAdjustmentDecisionSerializer(serializers.Serializer[dict[str, Any]]):
    decision = serializers.ChoiceField(
        choices=(StockAdjustmentStatus.APPROVED, StockAdjustmentStatus.REJECTED)
    )


class SupplierSerializer(serializers.ModelSerializer[Supplier]):
    class Meta:
        model = Supplier
        fields = (
            "id",
            "name",
            "gstin",
            "contact_name",
            "email",
            "phone",
            "address",
            "is_active",
            "created_at",
        )
        read_only_fields = ("id", "created_at")


class SupplierCreateSerializer(serializers.Serializer[dict[str, Any]]):
    name = serializers.CharField(max_length=180)
    gstin = serializers.CharField(max_length=15, required=False, allow_blank=True)
    contact_name = serializers.CharField(
        max_length=120, required=False, allow_blank=True
    )
    email = serializers.EmailField(required=False, allow_blank=True)
    phone = serializers.CharField(max_length=24, required=False, allow_blank=True)
    address = serializers.CharField(required=False, allow_blank=True)


class PurchaseRecordSerializer(serializers.ModelSerializer[PurchaseRecord]):
    class Meta:
        model = PurchaseRecord
        fields = (
            "id",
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
        )
        read_only_fields = fields


class PurchaseRecordCreateSerializer(serializers.Serializer[dict[str, Any]]):
    supplier_id = serializers.UUIDField()
    consumable_id = serializers.UUIDField(required=False)
    asset_id = serializers.UUIDField(required=False)
    invoice_reference = serializers.CharField(
        max_length=100, required=False, allow_blank=True
    )
    purchase_date = serializers.DateField()
    quantity = serializers.DecimalField(max_digits=14, decimal_places=3)
    total_cost_paise = serializers.IntegerField(min_value=0)
    invoice_file_id = serializers.UUIDField(required=False, allow_null=True)
    location_id = serializers.UUIDField(required=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if ("consumable_id" in attrs) == ("asset_id" in attrs):
            raise serializers.ValidationError(
                "Exactly one of consumable_id or asset_id is required."
            )
        if "consumable_id" in attrs and "location_id" not in attrs:
            raise serializers.ValidationError(
                {"location_id": "Required for consumable purchases."}
            )
        if attrs["quantity"] <= 0:
            raise serializers.ValidationError(
                {"quantity": "Quantity must be positive."}
            )
        return attrs
