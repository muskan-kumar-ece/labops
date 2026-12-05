"""DRF HTTP API views for LabOps M4.3 laboratories, taxonomy, assets, QR & docs."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Any, cast

from django.db.models import Count
from django.utils.dateparse import parse_datetime
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts.rate_limit import enforce_rate_limit, extract_client_ip
from apps.billing.services import execute_idempotent_operation
from apps.core.exceptions import ValidationDomainError
from apps.core.pagination import LabOpsPagination
from apps.core.tenancy import coerce_uuid
from apps.documents.services import DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS
from apps.labops.enums import RETIRED_ASSET_STATUSES, MaintenanceTicketStatus
from apps.labops.models import (
    Asset,
    AssetAssignment,
    AssetCategory,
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
    build_calibration_record_context,
    build_maintenance_ticket_context,
    get_asset_category,
    get_asset_for_scope,
    get_asset_history,
    get_calibration_provider,
    get_calibration_record_for_scope,
    get_laboratory_for_scope,
    get_laboratory_type,
    get_maintenance_ticket_detail_bundle,
    list_active_suppliers,
    list_asset_categories,
    list_assets,
    list_calibration_alerts,
    list_calibration_providers,
    list_calibration_records,
    list_laboratories,
    list_laboratory_types,
    list_maintenance_tickets,
    list_scoped_asset_documents,
    list_scoped_maintenance_attachments,
    list_scoped_maintenance_technicians,
    resolve_asset_by_qr_or_code,
)
from apps.labops.serializers import (
    AssetAssignmentSerializer,
    AssetAssignSerializer,
    AssetCategorySerializer,
    AssetCategoryWriteSerializer,
    AssetCreateSerializer,
    AssetDecommissionSerializer,
    AssetDocumentAttachSerializer,
    AssetDocumentDownloadUrlResponseSerializer,
    AssetDocumentSerializer,
    AssetDocumentUploadUrlRequestSerializer,
    AssetDocumentUploadUrlResponseSerializer,
    AssetHistorySerializer,
    AssetMutationResponseSerializer,
    AssetReactivateSerializer,
    AssetRegenerateQrResponseSerializer,
    AssetRegenerateQrSerializer,
    AssetSerializer,
    AssetTransferRequestSerializer,
    AssetTransferResponseSerializer,
    AssetTransitionStatusSerializer,
    AssetUnassignSerializer,
    AssetUpdateSerializer,
    CalibrationAlertsResponseSerializer,
    CalibrationCertificateDownloadUrlResponseSerializer,
    CalibrationCertificateUploadUrlRequestSerializer,
    CalibrationProviderCreateSerializer,
    CalibrationProviderSerializer,
    CalibrationProviderUpdateSerializer,
    CalibrationRecordCreateSerializer,
    CalibrationRecordSerializer,
    ConsumableSerializer,
    InventoryBalanceSerializer,
    InventoryCategorySerializer,
    InventoryLocationSerializer,
    LaboratoryCreateSerializer,
    LaboratoryMutationResponseSerializer,
    LaboratorySerializer,
    LaboratoryTypeSerializer,
    LaboratoryTypeWriteSerializer,
    LaboratoryUpdateSerializer,
    MaintenanceAssignmentSerializer,
    MaintenanceAttachmentAttachSerializer,
    MaintenanceAttachmentDownloadUrlResponseSerializer,
    MaintenanceAttachmentSerializer,
    MaintenanceAttachmentUploadUrlRequestSerializer,
    MaintenanceMutationResponseSerializer,
    MaintenanceRecordCreateSerializer,
    MaintenanceRecordSerializer,
    MaintenanceTechnicianSerializer,
    MaintenanceTicketAssignSerializer,
    MaintenanceTicketCancelSerializer,
    MaintenanceTicketCloseSerializer,
    MaintenanceTicketCreateSerializer,
    MaintenanceTicketDetailSerializer,
    MaintenanceTicketPatchSerializer,
    MaintenanceTicketResolveSerializer,
    MaintenanceTicketSerializer,
    MaintenanceTicketTriageSerializer,
    PurchaseRecordCreateSerializer,
    PurchaseRecordSerializer,
    StockAdjustmentCreateSerializer,
    StockAdjustmentDecisionSerializer,
    StockAdjustmentSerializer,
    StockTransactionCreateSerializer,
    StockTransactionSerializer,
    SupplierCreateSerializer,
    SupplierSerializer,
    SupplierSummarySerializer,
    render_qr_svg,
)
from apps.labops.services import (
    MaintenanceMutationResult,
    add_maintenance_record,
    assign_asset_custodian,
    assign_maintenance_technician,
    attach_asset_document,
    attach_maintenance_attachment,
    cancel_maintenance_ticket,
    close_maintenance_ticket,
    create_asset_category,
    create_asset_document_download_url,
    create_asset_document_upload_url,
    create_calibration_certificate_download_url,
    create_calibration_certificate_upload_url,
    create_calibration_provider,
    create_laboratory,
    create_laboratory_type,
    create_maintenance_attachment_download_url,
    create_maintenance_attachment_upload_url,
    create_maintenance_ticket,
    decommission_asset,
    delete_asset_category,
    delete_calibration_provider,
    delete_draft_asset,
    delete_laboratory_type,
    detach_asset_document,
    detach_maintenance_attachment,
    reactivate_asset,
    record_calibration,
    regenerate_asset_qr,
    register_asset,
    transfer_asset,
    transition_asset_status,
    transition_maintenance_ticket,
    triage_maintenance_ticket,
    unassign_asset_custodian,
    update_asset,
    update_asset_category,
    update_calibration_provider,
    update_laboratory,
    update_laboratory_type,
)
from apps.labops.services.inventory import (
    create_purchase_record,
    create_supplier,
    decide_stock_adjustment,
    record_stock_transaction,
    request_stock_adjustment,
)
from apps.organizations.models import Campus, Department, Membership
from apps.permissions.evaluator import (
    EvaluatedRBAC,
    ScopeResolver,
    require_tenant_permissions,
)
from apps.permissions.org_views import TenantBoundAPIView, _ctx_ids, _rbac, _scope, _ua
from apps.subscriptions.guards import SubscriptionActiveWriteRequired


def _coerce_optional_uuid(
    raw_value: str | None, *, param_name: str
) -> uuid.UUID | None:
    if not raw_value:
        return None
    try:
        return coerce_uuid(raw_value)
    except (TypeError, ValueError) as exc:
        raise ValidationDomainError(
            f"Invalid UUID for query parameter '{param_name}'."
        ) from exc


def _coerce_optional_bool(raw_value: str | None, *, param_name: str) -> bool | None:
    if raw_value is None or raw_value == "":
        return None
    norm = raw_value.strip().lower()
    if norm in {"true", "1", "yes"}:
        return True
    if norm in {"false", "0", "no"}:
        return False
    raise ValidationDomainError(f"Invalid boolean for query parameter '{param_name}'.")


def _extract_expected_updated_at_for_delete(request: Request) -> datetime:
    raw = (
        request.query_params.get("expected_updated_at")
        or request.META.get("HTTP_X_EXPECTED_UPDATED_AT")
        or (
            request.data.get("expected_updated_at")
            if isinstance(request.data, dict)
            else None
        )
    )
    if not raw or not isinstance(raw, str):
        raise ValidationDomainError(
            "expected_updated_at is required (query param or "
            "X-Expected-Updated-At header)."
        )
    parsed = parse_datetime(raw.strip())
    if parsed is None:
        raise ValidationDomainError(
            "expected_updated_at must be a valid ISO-8601 timestamp."
        )
    return parsed


def _build_lab_serializer_context(
    *, tenant_id: uuid.UUID, labs: Iterable[Laboratory]
) -> dict[str, Any]:
    lab_list = list(labs)
    if not lab_list:
        return {
            "lab_types_by_id": {},
            "campuses_by_id": {},
            "departments_by_id": {},
            "asset_counts_by_lab": {},
        }
    type_ids = {lab.laboratory_type_id for lab in lab_list}
    campus_ids = {lab.campus_id for lab in lab_list}
    dept_ids = {lab.department_id for lab in lab_list}
    lab_ids = [lab.id for lab in lab_list]

    lab_types_by_id = {
        row.id: row.name
        for row in LaboratoryType.objects.for_tenant(tenant_id)
        .filter(id__in=type_ids)
        .only("id", "name")
    }
    campuses_by_id = {
        row.id: row.name
        for row in Campus.objects.filter(tenant_id=tenant_id, id__in=campus_ids).only(
            "id", "name"
        )
    }
    departments_by_id = {
        row.id: row.name
        for row in Department.objects.filter(tenant_id=tenant_id, id__in=dept_ids).only(
            "id", "name"
        )
    }
    count_rows = (
        Asset.objects.for_tenant(tenant_id)
        .filter(laboratory_id__in=lab_ids)
        .exclude(operational_status__in=RETIRED_ASSET_STATUSES)
        .values("laboratory_id")
        .annotate(total=Count("id"))
    )
    asset_counts_by_lab = {
        row["laboratory_id"]: int(row["total"]) for row in count_rows
    }
    return {
        "lab_types_by_id": lab_types_by_id,
        "campuses_by_id": campuses_by_id,
        "departments_by_id": departments_by_id,
        "asset_counts_by_lab": asset_counts_by_lab,
    }


def _build_asset_serializer_context(
    *,
    tenant_id: uuid.UUID,
    assets: Iterable[Asset],
    include_qr_svg: bool = False,
) -> dict[str, Any]:
    asset_list = list(assets)
    if not asset_list:
        return {
            "labs_by_id": {},
            "categories_by_id": {},
            "suppliers_by_id": {},
            "active_assignments_by_asset": {},
            "include_qr_svg": include_qr_svg,
        }
    lab_ids = {asset.laboratory_id for asset in asset_list}
    cat_ids = {asset.category_id for asset in asset_list}
    sup_ids = {asset.supplier_id for asset in asset_list if asset.supplier_id}
    asset_ids = [asset.id for asset in asset_list]

    labs_by_id = {
        row.id: row
        for row in Laboratory.objects.for_tenant(tenant_id)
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
    categories_by_id = {
        row.id: row.name
        for row in AssetCategory.objects.for_tenant(tenant_id)
        .filter(id__in=cat_ids)
        .only("id", "name")
    }
    suppliers_by_id = (
        {
            row.id: row.name
            for row in Supplier.objects.for_tenant(tenant_id)
            .filter(id__in=sup_ids)
            .only("id", "name")
        }
        if sup_ids
        else {}
    )
    active_assignments_by_asset = {
        row.asset_id: row
        for row in AssetAssignment.objects.for_tenant(tenant_id).filter(
            asset_id__in=asset_ids, unassigned_at__isnull=True
        )
    }
    return {
        "labs_by_id": labs_by_id,
        "categories_by_id": categories_by_id,
        "suppliers_by_id": suppliers_by_id,
        "active_assignments_by_asset": active_assignments_by_asset,
        "include_qr_svg": include_qr_svg,
    }


def _scope_obj(request: Request) -> ScopeResolver | None:
    return _scope(request)


def _rbac_obj(request: Request) -> EvaluatedRBAC | None:
    return cast(EvaluatedRBAC | None, _rbac(request))


# ---------------------------------------------------------------------------
# Taxonomy: LaboratoryType & AssetCategory
# ---------------------------------------------------------------------------


class LaboratoryTypeListCreateView(TenantBoundAPIView):
    """List tenant laboratory types or create one (TENANT scope writes only)."""

    serializer_class = LaboratoryTypeSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [require_tenant_permissions(read=("labops.laboratories.view",))()]
        return [require_tenant_permissions(write=("labops.laboratories.manage",))()]

    @extend_schema(responses={200: LaboratoryTypeSerializer(many=True)})
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_laboratory_types(
            tenant_id=tenant_id,
            is_active=_coerce_optional_bool(
                request.query_params.get("is_active"), param_name="is_active"
            ),
            search=str(request.query_params.get("search") or ""),
        )
        page = self.paginate_queryset(qs)
        if page is not None:
            return self.get_paginated_response(
                LaboratoryTypeSerializer(page, many=True).data
            )
        return Response(
            {"results": LaboratoryTypeSerializer(qs, many=True).data}, status=200
        )

    @extend_schema(
        request=LaboratoryTypeWriteSerializer,
        responses={201: LaboratoryTypeSerializer},
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = LaboratoryTypeWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        lab_type = create_laboratory_type(
            tenant_id=tenant_id,
            code=str(data["code"]),
            name=str(data["name"]),
            description=str(data.get("description") or ""),
            is_active=bool(data.get("is_active", True)),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(LaboratoryTypeSerializer(lab_type).data, status=201)


class LaboratoryTypeDetailView(TenantBoundAPIView):
    """Retrieve, update, or delete an unused LaboratoryType."""

    serializer_class = LaboratoryTypeSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [require_tenant_permissions(read=("labops.laboratories.view",))()]
        return [require_tenant_permissions(write=("labops.laboratories.manage",))()]

    @extend_schema(responses={200: LaboratoryTypeSerializer})
    def get(self, request: Request, type_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        lab_type = get_laboratory_type(tenant_id=tenant_id, type_id=type_id)
        return Response(LaboratoryTypeSerializer(lab_type).data, status=200)

    @extend_schema(
        request=LaboratoryTypeWriteSerializer,
        responses={200: LaboratoryTypeSerializer},
    )
    def patch(self, request: Request, type_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = LaboratoryTypeWriteSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        updated = update_laboratory_type(
            tenant_id=tenant_id,
            type_id=type_id,
            code=data.get("code"),
            name=data.get("name"),
            description=data.get("description"),
            is_active=data.get("is_active"),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(LaboratoryTypeSerializer(updated).data, status=200)

    @extend_schema(responses={204: OpenApiResponse(description="Deleted.")})
    def delete(self, request: Request, type_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        delete_laboratory_type(
            tenant_id=tenant_id,
            type_id=type_id,
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(status=204)


class AssetCategoryListCreateView(TenantBoundAPIView):
    """List tenant equipment categories or create one (TENANT scope writes only)."""

    serializer_class = AssetCategorySerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [require_tenant_permissions(read=("labops.assets.view",))()]
        return [
            require_tenant_permissions(
                write=("labops.assets.create", "labops.assets.update")
            )()
        ]

    @extend_schema(responses={200: AssetCategorySerializer(many=True)})
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_asset_categories(
            tenant_id=tenant_id,
            parent_id=_coerce_optional_uuid(
                request.query_params.get("parent_id"), param_name="parent_id"
            ),
            is_active=_coerce_optional_bool(
                request.query_params.get("is_active"), param_name="is_active"
            ),
            requires_calibration=_coerce_optional_bool(
                request.query_params.get("requires_calibration"),
                param_name="requires_calibration",
            ),
            search=str(request.query_params.get("search") or ""),
        )
        page = self.paginate_queryset(qs)
        if page is not None:
            return self.get_paginated_response(
                AssetCategorySerializer(page, many=True).data
            )
        return Response(
            {"results": AssetCategorySerializer(qs, many=True).data}, status=200
        )

    @extend_schema(
        request=AssetCategoryWriteSerializer,
        responses={201: AssetCategorySerializer},
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = AssetCategoryWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        category = create_asset_category(
            tenant_id=tenant_id,
            code=str(data["code"]),
            name=str(data["name"]),
            parent_id=data.get("parent_id"),
            requires_calibration=bool(data.get("requires_calibration", False)),
            is_active=bool(data.get("is_active", True)),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(AssetCategorySerializer(category).data, status=201)


class AssetCategoryDetailView(TenantBoundAPIView):
    """Retrieve, update, or delete an unused AssetCategory."""

    serializer_class = AssetCategorySerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [require_tenant_permissions(read=("labops.assets.view",))()]
        return [
            require_tenant_permissions(
                write=("labops.assets.create", "labops.assets.update")
            )()
        ]

    @extend_schema(responses={200: AssetCategorySerializer})
    def get(self, request: Request, category_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        category = get_asset_category(tenant_id=tenant_id, category_id=category_id)
        return Response(AssetCategorySerializer(category).data, status=200)

    @extend_schema(
        request=AssetCategoryWriteSerializer,
        responses={200: AssetCategorySerializer},
    )
    def patch(self, request: Request, category_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = AssetCategoryWriteSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        clear_parent = "parent_id" in request.data and data.get("parent_id") is None
        updated = update_asset_category(
            tenant_id=tenant_id,
            category_id=category_id,
            parent_id=data.get("parent_id"),
            clear_parent=clear_parent,
            code=data.get("code"),
            name=data.get("name"),
            requires_calibration=data.get("requires_calibration"),
            is_active=data.get("is_active"),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(AssetCategorySerializer(updated).data, status=200)

    @extend_schema(responses={204: OpenApiResponse(description="Deleted.")})
    def delete(self, request: Request, category_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        delete_asset_category(
            tenant_id=tenant_id,
            category_id=category_id,
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(status=204)


# ---------------------------------------------------------------------------
# Laboratories Registry
# ---------------------------------------------------------------------------


class LaboratoryListCreateView(TenantBoundAPIView):
    """List scoped laboratories or register a new laboratory under quota lock."""

    serializer_class = LaboratorySerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [require_tenant_permissions(read=("labops.laboratories.view",))()]
        return [require_tenant_permissions(write=("labops.laboratories.manage",))()]

    @extend_schema(responses={200: LaboratorySerializer(many=True)})
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_laboratories(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            status_value=request.query_params.get("status") or None,
            laboratory_type_id=_coerce_optional_uuid(
                request.query_params.get("laboratory_type_id"),
                param_name="laboratory_type_id",
            ),
            is_bookable=_coerce_optional_bool(
                request.query_params.get("is_bookable"), param_name="is_bookable"
            ),
            search=str(request.query_params.get("search") or ""),
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        ctx = _build_lab_serializer_context(tenant_id=tenant_id, labs=items)
        serialized = LaboratorySerializer(items, many=True, context=ctx).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        request=LaboratoryCreateSerializer,
        responses={201: LaboratorySerializer},
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = LaboratoryCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        lab = create_laboratory(
            tenant_id=tenant_id,
            campus_id=data["campus_id"],
            department_id=data["department_id"],
            laboratory_type_id=data["laboratory_type_id"],
            code=str(data["code"]),
            name=str(data["name"]),
            room_number=str(data.get("room_number") or ""),
            capacity=int(data.get("capacity", 0)),
            incharge_membership_id=data.get("incharge_membership_id"),
            is_bookable=bool(data.get("is_bookable", True)),
            lock_contained_assets=bool(data.get("lock_contained_assets", True)),
            status_value=str(data.get("status", "ACTIVE")),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        ctx = _build_lab_serializer_context(tenant_id=tenant_id, labs=[lab])
        return Response(LaboratorySerializer(lab, context=ctx).data, status=201)


class LaboratoryDetailView(TenantBoundAPIView):
    """Retrieve or optimistically update a scoped laboratory."""

    serializer_class = LaboratorySerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [require_tenant_permissions(read=("labops.laboratories.view",))()]
        return [require_tenant_permissions(write=("labops.laboratories.manage",))()]

    @extend_schema(responses={200: LaboratorySerializer})
    def get(self, request: Request, laboratory_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        lab = get_laboratory_for_scope(
            tenant_id=tenant_id,
            laboratory_id=laboratory_id,
            scope=_scope_obj(request),
        )
        ctx = _build_lab_serializer_context(tenant_id=tenant_id, labs=[lab])
        return Response(LaboratorySerializer(lab, context=ctx).data, status=200)

    @extend_schema(
        request=LaboratoryUpdateSerializer,
        responses={200: LaboratoryMutationResponseSerializer},
    )
    def patch(self, request: Request, laboratory_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = LaboratoryUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        clear_incharge = "incharge_membership_id" in request.data and (
            data.get("incharge_membership_id") is None
        )
        res = update_laboratory(
            tenant_id=tenant_id,
            laboratory_id=laboratory_id,
            expected_updated_at=data["expected_updated_at"],
            laboratory_type_id=data.get("laboratory_type_id"),
            code=data.get("code"),
            name=data.get("name"),
            room_number=data.get("room_number"),
            capacity=data.get("capacity"),
            incharge_membership_id=data.get("incharge_membership_id"),
            clear_incharge=clear_incharge,
            is_bookable=data.get("is_bookable"),
            lock_contained_assets=data.get("lock_contained_assets"),
            status_value=data.get("status"),
            reason=str(data.get("reason") or ""),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        ctx = _build_lab_serializer_context(tenant_id=tenant_id, labs=[res.laboratory])
        return Response(
            {
                "laboratory": LaboratorySerializer(res.laboratory, context=ctx).data,
                "impacted_bookings_count": res.booking_impact.impacted_count,
                "impacted_booking_ids": [
                    str(bid) for bid in res.booking_impact.booking_ids
                ],
            },
            status=200,
        )


# ---------------------------------------------------------------------------
# Assets, Lifecycle, QR, Transfers, Custodians & Scoped Documents
# ---------------------------------------------------------------------------


class AssetListCreateView(TenantBoundAPIView):
    """List scoped equipment assets or register a new asset under MAX_ASSETS."""

    serializer_class = AssetSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [require_tenant_permissions(read=("labops.assets.view",))()]
        return [require_tenant_permissions(write=("labops.assets.create",))()]

    @extend_schema(responses={200: AssetSerializer(many=True)})
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_assets(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            laboratory_id=_coerce_optional_uuid(
                request.query_params.get("laboratory_id"), param_name="laboratory_id"
            ),
            category_id=_coerce_optional_uuid(
                request.query_params.get("category_id"), param_name="category_id"
            ),
            operational_status=request.query_params.get("operational_status") or None,
            condition=request.query_params.get("condition") or None,
            is_bookable=_coerce_optional_bool(
                request.query_params.get("is_bookable"), param_name="is_bookable"
            ),
            search=str(request.query_params.get("search") or ""),
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        ctx = _build_asset_serializer_context(tenant_id=tenant_id, assets=items)
        serialized = AssetSerializer(items, many=True, context=ctx).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        request=AssetCreateSerializer,
        responses={201: AssetSerializer},
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = AssetCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        asset = register_asset(
            tenant_id=tenant_id,
            laboratory_id=data["laboratory_id"],
            category_id=data["category_id"],
            supplier_id=data.get("supplier_id"),
            asset_code=str(data["asset_code"]),
            name=str(data["name"]),
            manufacturer=str(data.get("manufacturer") or ""),
            model_number=str(data.get("model_number") or ""),
            serial_number=str(data.get("serial_number") or ""),
            purchase_date=data.get("purchase_date"),
            purchase_cost_paise=data.get("purchase_cost_paise"),
            warranty_expiry=data.get("warranty_expiry"),
            condition=str(data.get("condition", "GOOD")),
            is_bookable=bool(data.get("is_bookable", True)),
            booking_mode=str(data.get("booking_mode", "FOLLOW_LAB_LOCK")),
            specifications=str(data.get("specifications") or ""),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        ctx = _build_asset_serializer_context(
            tenant_id=tenant_id, assets=[asset], include_qr_svg=True
        )
        return Response(AssetSerializer(asset, context=ctx).data, status=201)


class AssetDetailView(TenantBoundAPIView):
    """Retrieve, update metadata on, or hard-delete a scoped draft asset."""

    serializer_class = AssetSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [require_tenant_permissions(read=("labops.assets.view",))()]
        if self.request.method == "DELETE":
            return [require_tenant_permissions(write=("labops.assets.delete",))()]
        return [require_tenant_permissions(write=("labops.assets.update",))()]

    @extend_schema(responses={200: AssetSerializer})
    def get(self, request: Request, asset_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        asset = get_asset_for_scope(
            tenant_id=tenant_id,
            asset_id=asset_id,
            scope=_scope_obj(request),
        )
        ctx = _build_asset_serializer_context(
            tenant_id=tenant_id, assets=[asset], include_qr_svg=True
        )
        return Response(AssetSerializer(asset, context=ctx).data, status=200)

    @extend_schema(
        request=AssetUpdateSerializer,
        responses={200: AssetMutationResponseSerializer},
    )
    def patch(self, request: Request, asset_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = AssetUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        raw = request.data if isinstance(request.data, dict) else {}
        res = update_asset(
            tenant_id=tenant_id,
            asset_id=asset_id,
            expected_updated_at=data["expected_updated_at"],
            category_id=data.get("category_id"),
            supplier_id=data.get("supplier_id"),
            clear_supplier="supplier_id" in raw and data.get("supplier_id") is None,
            asset_code=data.get("asset_code"),
            name=data.get("name"),
            manufacturer=data.get("manufacturer"),
            model_number=data.get("model_number"),
            serial_number=data.get("serial_number"),
            purchase_date=data.get("purchase_date"),
            clear_purchase_date=(
                "purchase_date" in raw and data.get("purchase_date") is None
            ),
            purchase_cost_paise=data.get("purchase_cost_paise"),
            clear_purchase_cost=(
                "purchase_cost_paise" in raw and data.get("purchase_cost_paise") is None
            ),
            warranty_expiry=data.get("warranty_expiry"),
            clear_warranty_expiry=(
                "warranty_expiry" in raw and data.get("warranty_expiry") is None
            ),
            condition=data.get("condition"),
            is_bookable=data.get("is_bookable"),
            booking_mode=data.get("booking_mode"),
            specifications=data.get("specifications"),
            reason=str(data.get("reason") or ""),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        ctx = _build_asset_serializer_context(
            tenant_id=tenant_id, assets=[res.asset], include_qr_svg=True
        )
        return Response(
            {
                "asset": AssetSerializer(res.asset, context=ctx).data,
                "history_entry_id": (
                    str(res.history_entry_id) if res.history_entry_id else None
                ),
                "impacted_bookings_count": res.booking_impact.impacted_count,
                "impacted_booking_ids": [
                    str(bid) for bid in res.booking_impact.booking_ids
                ],
            },
            status=200,
        )

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="expected_updated_at",
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
                description="ISO-8601 asset updated_at for optimistic concurrency.",
            )
        ],
        responses={204: OpenApiResponse(description="Draft asset deleted.")},
    )
    def delete(self, request: Request, asset_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        expected_updated_at = _extract_expected_updated_at_for_delete(request)
        delete_draft_asset(
            tenant_id=tenant_id,
            asset_id=asset_id,
            expected_updated_at=expected_updated_at,
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(status=204)


class AssetTransitionStatusView(TenantBoundAPIView):
    """Transition operational status/condition between active states."""

    permission_classes = [require_tenant_permissions(write=("labops.assets.update",))]
    serializer_class = AssetTransitionStatusSerializer

    @extend_schema(
        request=AssetTransitionStatusSerializer,
        responses={200: AssetMutationResponseSerializer},
    )
    def post(self, request: Request, asset_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = AssetTransitionStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        res = transition_asset_status(
            tenant_id=tenant_id,
            asset_id=asset_id,
            to_status=str(data["to_status"]),
            to_condition=data.get("to_condition"),
            reason=str(data["reason"]),
            expected_updated_at=data["expected_updated_at"],
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        ctx = _build_asset_serializer_context(
            tenant_id=tenant_id, assets=[res.asset], include_qr_svg=True
        )
        return Response(
            {
                "asset": AssetSerializer(res.asset, context=ctx).data,
                "history_entry_id": (
                    str(res.history_entry_id) if res.history_entry_id else None
                ),
                "impacted_bookings_count": res.booking_impact.impacted_count,
                "impacted_booking_ids": [
                    str(bid) for bid in res.booking_impact.booking_ids
                ],
            },
            status=200,
        )


class AssetDecommissionView(TenantBoundAPIView):
    """Retire an asset to DECOMMISSIONED or permanent DISPOSED."""

    permission_classes = [
        require_tenant_permissions(write=("labops.assets.decommission",))
    ]
    serializer_class = AssetDecommissionSerializer

    @extend_schema(
        request=AssetDecommissionSerializer,
        responses={200: AssetMutationResponseSerializer},
    )
    def post(self, request: Request, asset_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = AssetDecommissionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        res = decommission_asset(
            tenant_id=tenant_id,
            asset_id=asset_id,
            target_status=str(data["target_status"]),
            reason=str(data["reason"]),
            expected_updated_at=data["expected_updated_at"],
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        ctx = _build_asset_serializer_context(
            tenant_id=tenant_id, assets=[res.asset], include_qr_svg=True
        )
        return Response(
            {
                "asset": AssetSerializer(res.asset, context=ctx).data,
                "history_entry_id": (
                    str(res.history_entry_id) if res.history_entry_id else None
                ),
                "impacted_bookings_count": res.booking_impact.impacted_count,
                "impacted_booking_ids": [
                    str(bid) for bid in res.booking_impact.booking_ids
                ],
            },
            status=200,
        )


class AssetReactivateView(TenantBoundAPIView):
    """Reactivate a DECOMMISSIONED asset after fail-closed MAX_ASSETS quota check."""

    permission_classes = [
        require_tenant_permissions(write=("labops.assets.decommission",))
    ]
    serializer_class = AssetReactivateSerializer

    @extend_schema(
        request=AssetReactivateSerializer,
        responses={200: AssetMutationResponseSerializer},
    )
    def post(self, request: Request, asset_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = AssetReactivateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        res = reactivate_asset(
            tenant_id=tenant_id,
            asset_id=asset_id,
            target_status=str(data.get("target_status", "ACTIVE")),
            reason=str(data["reason"]),
            expected_updated_at=data["expected_updated_at"],
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        ctx = _build_asset_serializer_context(
            tenant_id=tenant_id, assets=[res.asset], include_qr_svg=True
        )
        return Response(
            {
                "asset": AssetSerializer(res.asset, context=ctx).data,
                "history_entry_id": (
                    str(res.history_entry_id) if res.history_entry_id else None
                ),
                "impacted_bookings_count": res.booking_impact.impacted_count,
                "impacted_booking_ids": [
                    str(bid) for bid in res.booking_impact.booking_ids
                ],
            },
            status=200,
        )


class AssetTransferView(TenantBoundAPIView):
    """Single-step atomic transfer auto-closing custodian & flagging bookings."""

    permission_classes = [require_tenant_permissions(write=("labops.assets.update",))]
    serializer_class = AssetTransferRequestSerializer

    @extend_schema(
        request=AssetTransferRequestSerializer,
        responses={200: AssetTransferResponseSerializer},
    )
    def post(self, request: Request, asset_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError(
                "Active tenant membership is required for transfer."
            )
        serializer = AssetTransferRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        res = transfer_asset(
            tenant_id=tenant_id,
            asset_id=asset_id,
            to_laboratory_id=data["to_laboratory_id"],
            reason=str(data["reason"]),
            expected_updated_at=data["expected_updated_at"],
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        ctx = _build_asset_serializer_context(
            tenant_id=tenant_id, assets=[res.asset], include_qr_svg=True
        )
        return Response(
            {
                "asset": AssetSerializer(res.asset, context=ctx).data,
                "transfer": {
                    "id": str(res.transfer.id),
                    "asset_id": str(res.transfer.asset_id),
                    "from_laboratory_id": str(res.transfer.from_laboratory_id),
                    "to_laboratory_id": str(res.transfer.to_laboratory_id),
                    "transferred_by_membership_id": str(
                        res.transfer.transferred_by_membership_id
                    ),
                    "reason": res.transfer.reason,
                    "transferred_at": res.transfer.transferred_at,
                },
                "closed_assignment_id": (
                    str(res.closed_assignment_id) if res.closed_assignment_id else None
                ),
                "impacted_bookings_count": res.booking_impact.impacted_count,
                "impacted_booking_ids": [
                    str(bid) for bid in res.booking_impact.booking_ids
                ],
            },
            status=200,
        )


class AssetAssignView(TenantBoundAPIView):
    """Assign an active staff custodian to an operational asset."""

    permission_classes = [require_tenant_permissions(write=("labops.assets.update",))]
    serializer_class = AssetAssignSerializer

    @extend_schema(
        request=AssetAssignSerializer,
        responses={201: AssetAssignmentSerializer},
    )
    def post(self, request: Request, asset_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = AssetAssignSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        asset, assignment = assign_asset_custodian(
            tenant_id=tenant_id,
            asset_id=asset_id,
            assignee_membership_id=data["assignee_membership_id"],
            notes=str(data.get("notes") or ""),
            expected_updated_at=data["expected_updated_at"],
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        payload = dict(AssetAssignmentSerializer(assignment).data)
        payload["asset_updated_at"] = asset.updated_at
        return Response(payload, status=201)


class AssetUnassignView(TenantBoundAPIView):
    """Close active custodian assignment on an asset."""

    permission_classes = [require_tenant_permissions(write=("labops.assets.update",))]
    serializer_class = AssetUnassignSerializer

    @extend_schema(
        request=AssetUnassignSerializer,
        responses={200: AssetAssignmentSerializer},
    )
    def post(self, request: Request, asset_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = AssetUnassignSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        asset, assignment = unassign_asset_custodian(
            tenant_id=tenant_id,
            asset_id=asset_id,
            notes=str(data.get("notes") or ""),
            expected_updated_at=data["expected_updated_at"],
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        payload = dict(AssetAssignmentSerializer(assignment).data)
        payload["asset_updated_at"] = asset.updated_at
        return Response(payload, status=200)


class AssetHistoryView(TenantBoundAPIView):
    """Fetch chronological status transitions, transfers & assignments for an asset."""

    permission_classes = [require_tenant_permissions(read=("labops.assets.view",))]
    serializer_class = AssetHistorySerializer

    @extend_schema(responses={200: AssetHistorySerializer})
    def get(self, request: Request, asset_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        snapshot = get_asset_history(
            tenant_id=tenant_id,
            asset_id=asset_id,
            scope=_scope_obj(request),
        )
        return Response(AssetHistorySerializer(snapshot).data, status=200)


class AssetResolveQrView(TenantBoundAPIView):
    """Resolve an opaque QR identifier or asset_code within caller scope."""

    permission_classes = [require_tenant_permissions(read=("labops.assets.view",))]
    serializer_class = AssetSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="code",
                type=str,
                required=True,
                location=OpenApiParameter.QUERY,
                description="Opaque qr_identifier or exact asset_code fallback.",
            )
        ],
        responses={200: AssetSerializer},
    )
    def get(self, request: Request) -> Response:
        tenant_id, user_id, _ = _ctx_ids(request)
        enforce_rate_limit(
            scope="labops_qr_resolve",
            identifier=f"{tenant_id}:{user_id}",
            max_attempts=60,
            window_seconds=60,
        )
        raw_code = str(request.query_params.get("code") or "")
        asset = resolve_asset_by_qr_or_code(
            tenant_id=tenant_id,
            raw_code=raw_code,
            scope=_scope_obj(request),
        )
        ctx = _build_asset_serializer_context(
            tenant_id=tenant_id, assets=[asset], include_qr_svg=True
        )
        return Response(AssetSerializer(asset, context=ctx).data, status=200)


class AssetRegenerateQrView(TenantBoundAPIView):
    """Rotate asset QR identifier with CSPRNG entropy and audit logging."""

    permission_classes = [require_tenant_permissions(write=("labops.assets.update",))]
    serializer_class = AssetRegenerateQrSerializer

    @extend_schema(
        request=AssetRegenerateQrSerializer,
        responses={200: AssetRegenerateQrResponseSerializer},
    )
    def post(self, request: Request, asset_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        enforce_rate_limit(
            scope="labops_qr_regenerate",
            identifier=f"{tenant_id}:{user_id}",
            max_attempts=20,
            window_seconds=60,
        )
        serializer = AssetRegenerateQrSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        asset = regenerate_asset_qr(
            tenant_id=tenant_id,
            asset_id=asset_id,
            reason=str(data["reason"]),
            expected_updated_at=data["expected_updated_at"],
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        ctx = _build_asset_serializer_context(
            tenant_id=tenant_id, assets=[asset], include_qr_svg=True
        )
        return Response(
            {
                "asset": AssetSerializer(asset, context=ctx).data,
                "qr_identifier": asset.qr_identifier,
                "qr_svg": render_qr_svg(asset.qr_identifier),
            },
            status=200,
        )


class AssetDocumentUploadUrlView(TenantBoundAPIView):
    """Issue scoped presigned upload URL targeting a specific laboratory asset."""

    permission_classes = [
        require_tenant_permissions(
            write=("labops.assets.update", "labops.assets.create")
        )
    ]
    serializer_class = AssetDocumentUploadUrlRequestSerializer

    @extend_schema(
        request=AssetDocumentUploadUrlRequestSerializer,
        responses={201: AssetDocumentUploadUrlResponseSerializer},
    )
    def post(self, request: Request, asset_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError("Active membership required for upload.")
        enforce_rate_limit(
            scope="labops_asset_doc_presign",
            identifier=f"{tenant_id}:{user_id}",
            max_attempts=30,
            window_seconds=60,
        )
        serializer = AssetDocumentUploadUrlRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        res = create_asset_document_upload_url(
            tenant_id=tenant_id,
            asset_id=asset_id,
            original_filename=str(data["original_filename"]),
            mime_type=str(data["mime_type"]),
            size_bytes=int(data["size_bytes"]),
            scope=_scope_obj(request),
            uploaded_by_membership_id=member_id,
            actor_user_id=user_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(
            {
                "file_record_id": str(res.file_record.id),
                "upload_url": res.upload_url,
                "headers": res.headers,
                "expires_in": res.expires_in,
                "s3_key": res.file_record.s3_key,
            },
            status=201,
        )


class AssetDocumentListAttachView(TenantBoundAPIView):
    """List scoped asset documents or attach a confirmed LabOps file record."""

    serializer_class = AssetDocumentSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [require_tenant_permissions(read=("labops.assets.view",))()]
        return [
            require_tenant_permissions(
                write=("labops.assets.update", "labops.assets.create")
            )()
        ]

    @extend_schema(responses={200: AssetDocumentSerializer(many=True)})
    def get(self, request: Request, asset_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        rows = list_scoped_asset_documents(
            tenant_id=tenant_id,
            asset_id=asset_id,
            scope=_scope_obj(request),
        )
        return Response(
            {"results": AssetDocumentSerializer(rows, many=True).data},
            status=200,
        )

    @extend_schema(
        request=AssetDocumentAttachSerializer,
        responses={201: AssetDocumentSerializer},
    )
    def post(self, request: Request, asset_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = AssetDocumentAttachSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        doc = attach_asset_document(
            tenant_id=tenant_id,
            asset_id=asset_id,
            file_record_id=data["file_record_id"],
            document_type=str(data["document_type"]),
            title=str(data["title"]),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        rows = [
            row
            for row in list_scoped_asset_documents(
                tenant_id=tenant_id, asset_id=asset_id, scope=_scope_obj(request)
            )
            if row["id"] == doc.id
        ]
        payload = rows[0] if rows else {"id": doc.id, "asset_id": doc.asset_id}
        return Response(AssetDocumentSerializer(payload).data, status=201)


class AssetDocumentDetailView(TenantBoundAPIView):
    """Detach a document link from a scoped asset."""

    permission_classes = [require_tenant_permissions(write=("labops.assets.update",))]
    serializer_class = AssetDocumentSerializer

    @extend_schema(responses={204: OpenApiResponse(description="Document detached.")})
    def delete(
        self, request: Request, asset_id: uuid.UUID, document_id: uuid.UUID
    ) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        detach_asset_document(
            tenant_id=tenant_id,
            asset_id=asset_id,
            document_id=document_id,
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(status=204)


class AssetDocumentDownloadUrlView(TenantBoundAPIView):
    """Issue a scoped presigned download URL enforcing asset-level ScopeResolver."""

    permission_classes = [require_tenant_permissions(read=("labops.assets.view",))]
    serializer_class = AssetDocumentDownloadUrlResponseSerializer

    @extend_schema(responses={200: AssetDocumentDownloadUrlResponseSerializer})
    def get(
        self, request: Request, asset_id: uuid.UUID, document_id: uuid.UUID
    ) -> Response:
        tenant_id, user_id, _ = _ctx_ids(request)
        enforce_rate_limit(
            scope="labops_asset_doc_download",
            identifier=f"{tenant_id}:{user_id}",
            max_attempts=60,
            window_seconds=60,
        )
        rbac = _rbac_obj(request)
        perms = rbac.permissions if rbac is not None else frozenset()
        raw_expires = request.query_params.get("expires_in")
        ttl = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS
        if raw_expires is not None:
            try:
                ttl = int(raw_expires)
            except (TypeError, ValueError):
                ttl = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS

        res = create_asset_document_download_url(
            tenant_id=tenant_id,
            asset_id=asset_id,
            document_id=document_id,
            scope=_scope_obj(request),
            caller_permissions=perms,
            expires_in=ttl,
        )
        return Response(
            {
                "document_id": str(res.document.id),
                "file_record_id": str(res.download.file_record.id),
                "original_filename": res.download.file_record.original_filename,
                "mime_type": res.download.file_record.mime_type,
                "size_bytes": res.download.file_record.size_bytes,
                "download_url": res.download.download_url,
                "expires_in": res.download.expires_in,
            },
            status=200,
        )


# ---------------------------------------------------------------------------
# Read-only Supplier Selector (Full CRUD Deferred to M4.5)
# ---------------------------------------------------------------------------


class SupplierSelectorListView(TenantBoundAPIView):
    """Read-only active tenant supplier selector for M4.3 asset forms."""

    permission_classes = [require_tenant_permissions(read=("labops.assets.view",))]
    serializer_class = SupplierSummarySerializer
    pagination_class = LabOpsPagination

    @extend_schema(responses={200: SupplierSummarySerializer(many=True)})
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_active_suppliers(
            tenant_id=tenant_id,
            search=str(request.query_params.get("search") or ""),
        )
        page = self.paginate_queryset(qs)
        if page is not None:
            return self.get_paginated_response(
                SupplierSummarySerializer(page, many=True).data
            )
        return Response(
            {"results": SupplierSummarySerializer(qs, many=True).data}, status=200
        )


# ---------------------------------------------------------------------------
# M4.4 Corrective Maintenance & Calibration Tracking APIs
# ---------------------------------------------------------------------------

_MAINTENANCE_READ_PERMS: tuple[str, ...] = (
    "labops.assets.view",
    "labops.maintenance.create",
    "labops.maintenance.assign",
    "labops.maintenance.close",
)
_MAINTENANCE_WORK_PERMS: tuple[str, ...] = (
    "labops.maintenance.create",
    "labops.maintenance.assign",
    "labops.maintenance.close",
)
_CALIBRATION_READ_PERMS: tuple[str, ...] = (
    "labops.assets.view",
    "labops.calibration.manage",
)


def _caller_permissions(request: Request) -> frozenset[str]:
    rbac = _rbac_obj(request)
    return rbac.permissions if rbac is not None else frozenset()


def _parse_download_ttl(request: Request) -> int:
    raw_expires = request.query_params.get("expires_in")
    ttl = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS
    if raw_expires is not None:
        try:
            ttl = int(raw_expires)
        except (TypeError, ValueError):
            ttl = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS
    return ttl


def _serialize_maintenance_mutation(
    *, tenant_id: uuid.UUID, res: MaintenanceMutationResult
) -> dict[str, Any]:
    t_ctx = build_maintenance_ticket_context(tenant_id=tenant_id, tickets=[res.ticket])
    a_ctx = _build_asset_serializer_context(tenant_id=tenant_id, assets=[res.asset])
    assign_payload = None
    if res.assignment is not None:
        assign_member_ids = {
            res.assignment.technician_membership_id,
            res.assignment.assigned_by_membership_id,
        }
        assign_memberships = {
            m.id: m
            for m in Membership.objects.filter(
                tenant_id=tenant_id, id__in=assign_member_ids
            ).select_related("user")
        }
        assign_payload = MaintenanceAssignmentSerializer(
            res.assignment, context={"memberships": assign_memberships}
        ).data
    return {
        "ticket": MaintenanceTicketSerializer(res.ticket, context=t_ctx).data,
        "asset": AssetSerializer(res.asset, context=a_ctx).data,
        "assignment": assign_payload,
        "impacted_bookings_count": res.booking_impact.impacted_count,
        "impacted_booking_ids": [str(bid) for bid in res.booking_impact.booking_ids],
    }


class MaintenanceTicketListCreateView(TenantBoundAPIView):
    """List scoped maintenance tickets or create an asset-linked fault ticket."""

    serializer_class = MaintenanceTicketSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=_MAINTENANCE_READ_PERMS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=("labops.maintenance.create",))(),
        ]

    @extend_schema(responses={200: MaintenanceTicketSerializer(many=True)})
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_maintenance_tickets(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            laboratory_id=_coerce_optional_uuid(
                request.query_params.get("laboratory_id"), param_name="laboratory_id"
            ),
            asset_id=_coerce_optional_uuid(
                request.query_params.get("asset_id"), param_name="asset_id"
            ),
            technician_membership_id=_coerce_optional_uuid(
                request.query_params.get("technician_membership_id"),
                param_name="technician_membership_id",
            ),
            status=request.query_params.get("status") or None,
            priority=request.query_params.get("priority") or None,
            search=str(request.query_params.get("search") or ""),
        )
        page = self.paginate_queryset(qs)
        items: list[MaintenanceTicket] = list(page) if page is not None else list(qs)
        ctx = build_maintenance_ticket_context(tenant_id=tenant_id, tickets=items)
        serialized = MaintenanceTicketSerializer(items, many=True, context=ctx).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        request=MaintenanceTicketCreateSerializer,
        responses={201: MaintenanceMutationResponseSerializer},
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = MaintenanceTicketCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        res = create_maintenance_ticket(
            tenant_id=tenant_id,
            asset_id=data["asset_id"],
            title=str(data["title"]),
            description=str(data["description"]),
            priority=str(data["priority"]),
            attachment_file_ids=tuple(data.get("attachment_file_ids") or ()),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(
            _serialize_maintenance_mutation(tenant_id=tenant_id, res=res),
            status=201,
        )


class MaintenanceTechnicianListView(TenantBoundAPIView):
    """Scoped active technicians selector for maintenance ticket assignments."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(read=("labops.maintenance.assign",)),
    ]
    serializer_class = MaintenanceTechnicianSerializer

    @extend_schema(responses={200: MaintenanceTechnicianSerializer(many=True)})
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        rows = list_scoped_maintenance_technicians(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            laboratory_id=_coerce_optional_uuid(
                request.query_params.get("laboratory_id"), param_name="laboratory_id"
            ),
            asset_id=_coerce_optional_uuid(
                request.query_params.get("asset_id"), param_name="asset_id"
            ),
        )
        return Response(
            {"results": MaintenanceTechnicianSerializer(rows, many=True).data},
            status=200,
        )


class MaintenanceTicketDetailView(TenantBoundAPIView):
    """Retrieve full ticket workbench detail or transition ticket fields/status."""

    serializer_class = MaintenanceTicketDetailSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=_MAINTENANCE_READ_PERMS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=_MAINTENANCE_WORK_PERMS)(),
        ]

    @extend_schema(responses={200: MaintenanceTicketDetailSerializer})
    def get(self, request: Request, ticket_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        bundle = get_maintenance_ticket_detail_bundle(
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            scope=_scope_obj(request),
        )
        t_ctx = build_maintenance_ticket_context(
            tenant_id=tenant_id, tickets=[bundle.ticket]
        )
        a_ctx = _build_asset_serializer_context(
            tenant_id=tenant_id, assets=[bundle.asset]
        )
        l_ctx = _build_lab_serializer_context(
            tenant_id=tenant_id, labs=[bundle.laboratory]
        )
        return Response(
            {
                "ticket": MaintenanceTicketSerializer(
                    bundle.ticket, context=t_ctx
                ).data,
                "asset": AssetSerializer(bundle.asset, context=a_ctx).data,
                "laboratory": LaboratorySerializer(
                    bundle.laboratory, context=l_ctx
                ).data,
                "assignments": MaintenanceAssignmentSerializer(
                    bundle.assignments, many=True
                ).data,
                "records": MaintenanceRecordSerializer(bundle.records, many=True).data,
                "attachments": MaintenanceAttachmentSerializer(
                    bundle.attachments, many=True
                ).data,
            },
            status=200,
        )

    @extend_schema(
        request=MaintenanceTicketPatchSerializer,
        responses={200: MaintenanceMutationResponseSerializer},
    )
    def patch(self, request: Request, ticket_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = MaintenanceTicketPatchSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        res = transition_maintenance_ticket(
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            expected_updated_at=data["expected_updated_at"],
            status_value=data.get("status"),
            priority=data.get("priority"),
            title=data.get("title"),
            description=data.get("description"),
            mark_asset_under_maintenance=bool(
                data.get("mark_asset_under_maintenance", False)
            ),
            restore_asset_active=bool(data.get("restore_asset_active", False)),
            reason=str(data.get("reason", "")),
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(
            _serialize_maintenance_mutation(tenant_id=tenant_id, res=res),
            status=200,
        )


class MaintenanceTicketTriageView(TenantBoundAPIView):
    """Manager triage moving OPEN ticket -> IN_REVIEW & optional outage flag."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=("labops.maintenance.assign",)),
    ]
    serializer_class = MaintenanceTicketTriageSerializer

    @extend_schema(
        request=MaintenanceTicketTriageSerializer,
        responses={200: MaintenanceMutationResponseSerializer},
    )
    def post(self, request: Request, ticket_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = MaintenanceTicketTriageSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        res = triage_maintenance_ticket(
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            expected_updated_at=data["expected_updated_at"],
            priority=data.get("priority"),
            mark_asset_under_maintenance=bool(
                data.get("mark_asset_under_maintenance", False)
            ),
            reason=str(data.get("reason", "")),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(
            _serialize_maintenance_mutation(tenant_id=tenant_id, res=res),
            status=200,
        )


class MaintenanceTicketAssignView(TenantBoundAPIView):
    """Assign or reassign a scoped active technician onto a maintenance ticket."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=("labops.maintenance.assign",)),
    ]
    serializer_class = MaintenanceTicketAssignSerializer

    @extend_schema(
        request=MaintenanceTicketAssignSerializer,
        responses={200: MaintenanceMutationResponseSerializer},
    )
    def post(self, request: Request, ticket_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = MaintenanceTicketAssignSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        res = assign_maintenance_technician(
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            technician_membership_id=data["technician_membership_id"],
            expected_updated_at=data["expected_updated_at"],
            notes=str(data.get("notes", "")),
            mark_asset_under_maintenance=bool(
                data.get("mark_asset_under_maintenance", False)
            ),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(
            _serialize_maintenance_mutation(tenant_id=tenant_id, res=res),
            status=200,
        )


class MaintenanceRecordListCreateView(TenantBoundAPIView):
    """List or append immutable repair worklogs & paise expenses for a ticket."""

    serializer_class = MaintenanceRecordSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=_MAINTENANCE_READ_PERMS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=_MAINTENANCE_WORK_PERMS)(),
        ]

    @extend_schema(responses={200: MaintenanceRecordSerializer(many=True)})
    def get(self, request: Request, ticket_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        bundle = get_maintenance_ticket_detail_bundle(
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            scope=_scope_obj(request),
        )
        return Response(
            {"results": MaintenanceRecordSerializer(bundle.records, many=True).data},
            status=200,
        )

    @extend_schema(
        request=MaintenanceRecordCreateSerializer,
        responses={201: MaintenanceRecordSerializer},
    )
    def post(self, request: Request, ticket_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = MaintenanceRecordCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        record = add_maintenance_record(
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            work_summary=str(data["work_summary"]),
            parts_replaced=str(data.get("parts_replaced", "")),
            repair_cost_paise=int(data.get("repair_cost_paise", 0)),
            external_vendor_name=str(data.get("external_vendor_name", "")),
            downtime_minutes=int(data.get("downtime_minutes", 0)),
            performed_at=data.get("performed_at"),
            attachment_file_ids=tuple(data.get("attachment_file_ids") or ()),
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        memberships = {
            m.id: m
            for m in Membership.objects.filter(
                tenant_id=tenant_id, id=record.performed_by_membership_id
            ).select_related("user")
        }
        return Response(
            MaintenanceRecordSerializer(
                record, context={"memberships": memberships}
            ).data,
            status=201,
        )


class MaintenanceTicketResolveView(TenantBoundAPIView):
    """Transition an active ticket into RESOLVED after repair execution."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=_MAINTENANCE_WORK_PERMS),
    ]
    serializer_class = MaintenanceTicketResolveSerializer

    @extend_schema(
        request=MaintenanceTicketResolveSerializer,
        responses={200: MaintenanceMutationResponseSerializer},
    )
    def post(self, request: Request, ticket_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = MaintenanceTicketResolveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        res = transition_maintenance_ticket(
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            expected_updated_at=data["expected_updated_at"],
            status_value=MaintenanceTicketStatus.RESOLVED,
            reason=str(data.get("reason", "")),
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(
            _serialize_maintenance_mutation(tenant_id=tenant_id, res=res),
            status=200,
        )


class MaintenanceTicketCloseView(TenantBoundAPIView):
    """Verify & close a RESOLVED ticket (requires .close + >= 1 repair record)."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=("labops.maintenance.close",)),
    ]
    serializer_class = MaintenanceTicketCloseSerializer

    @extend_schema(
        request=MaintenanceTicketCloseSerializer,
        responses={200: MaintenanceMutationResponseSerializer},
    )
    def post(self, request: Request, ticket_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = MaintenanceTicketCloseSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        res = close_maintenance_ticket(
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            expected_updated_at=data["expected_updated_at"],
            restore_asset_active=bool(data.get("restore_asset_active", True)),
            closing_notes=str(data.get("closing_notes", "")),
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(
            _serialize_maintenance_mutation(tenant_id=tenant_id, res=res),
            status=200,
        )


class MaintenanceTicketCancelView(TenantBoundAPIView):
    """Cancel an unclosed maintenance ticket with optional asset restoration."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=_MAINTENANCE_WORK_PERMS),
    ]
    serializer_class = MaintenanceTicketCancelSerializer

    @extend_schema(
        request=MaintenanceTicketCancelSerializer,
        responses={200: MaintenanceMutationResponseSerializer},
    )
    def post(self, request: Request, ticket_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = MaintenanceTicketCancelSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        res = cancel_maintenance_ticket(
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            expected_updated_at=data["expected_updated_at"],
            reason=str(data.get("reason", "")),
            restore_asset_active=bool(data.get("restore_asset_active", False)),
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(
            _serialize_maintenance_mutation(tenant_id=tenant_id, res=res),
            status=200,
        )


class MaintenanceAttachmentUploadUrlView(TenantBoundAPIView):
    """Issue a scoped presigned upload URL for maintenance ticket attachments."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=_MAINTENANCE_WORK_PERMS),
    ]
    serializer_class = MaintenanceAttachmentUploadUrlRequestSerializer

    @extend_schema(
        request=MaintenanceAttachmentUploadUrlRequestSerializer,
        responses={201: AssetDocumentUploadUrlResponseSerializer},
    )
    def post(self, request: Request, ticket_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError("Active membership required for upload.")
        enforce_rate_limit(
            scope="labops_maint_attachment_presign",
            identifier=f"{tenant_id}:{user_id}",
            max_attempts=30,
            window_seconds=60,
        )
        serializer = MaintenanceAttachmentUploadUrlRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        res = create_maintenance_attachment_upload_url(
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            original_filename=str(data["original_filename"]),
            mime_type=str(data["mime_type"]),
            size_bytes=int(data["size_bytes"]),
            scope=_scope_obj(request),
            uploaded_by_membership_id=member_id,
            actor_user_id=user_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(
            {
                "file_record_id": str(res.file_record.id),
                "upload_url": res.upload_url,
                "headers": res.headers,
                "expires_in": res.expires_in,
                "s3_key": res.file_record.s3_key,
            },
            status=201,
        )


class MaintenanceAttachmentListAttachView(TenantBoundAPIView):
    """List scoped ticket attachments or link a confirmed LabOps file record."""

    serializer_class = MaintenanceAttachmentSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=_MAINTENANCE_READ_PERMS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=_MAINTENANCE_WORK_PERMS)(),
        ]

    @extend_schema(responses={200: MaintenanceAttachmentSerializer(many=True)})
    def get(self, request: Request, ticket_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        rows = list_scoped_maintenance_attachments(
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            scope=_scope_obj(request),
        )
        return Response(
            {"results": MaintenanceAttachmentSerializer(rows, many=True).data},
            status=200,
        )

    @extend_schema(
        request=MaintenanceAttachmentAttachSerializer,
        responses={201: MaintenanceAttachmentSerializer},
    )
    def post(self, request: Request, ticket_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = MaintenanceAttachmentAttachSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        attach_maintenance_attachment(
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            file_record_id=data["file_record_id"],
            maintenance_record_id=data.get("maintenance_record_id"),
            caption=str(data.get("caption", "")),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        rows = list_scoped_maintenance_attachments(
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            scope=_scope_obj(request),
        )
        matched = next(
            (r for r in rows if r["file_record_id"] == data["file_record_id"]),
            rows[0],
        )
        return Response(MaintenanceAttachmentSerializer(matched).data, status=201)


class MaintenanceAttachmentDetailView(TenantBoundAPIView):
    """Detach a maintenance attachment link from a ticket."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=_MAINTENANCE_WORK_PERMS),
    ]
    serializer_class = MaintenanceAttachmentSerializer

    @extend_schema(responses={204: None})
    def delete(
        self, request: Request, ticket_id: uuid.UUID, attachment_id: uuid.UUID
    ) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        detach_maintenance_attachment(
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            attachment_id=attachment_id,
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(status=204)


class MaintenanceAttachmentDownloadUrlView(TenantBoundAPIView):
    """Issue a short-lived download URL enforcing ticket & asset scope."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(read=_MAINTENANCE_READ_PERMS),
    ]
    serializer_class = MaintenanceAttachmentDownloadUrlResponseSerializer

    @extend_schema(responses={200: MaintenanceAttachmentDownloadUrlResponseSerializer})
    def get(
        self, request: Request, ticket_id: uuid.UUID, attachment_id: uuid.UUID
    ) -> Response:
        tenant_id, user_id, _ = _ctx_ids(request)
        enforce_rate_limit(
            scope="labops_maint_attachment_download",
            identifier=f"{tenant_id}:{user_id}",
            max_attempts=60,
            window_seconds=60,
        )
        res = create_maintenance_attachment_download_url(
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            attachment_id=attachment_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            expires_in=_parse_download_ttl(request),
        )
        return Response(
            {
                "attachment_id": str(res.attachment.id),
                "file_record_id": str(res.download.file_record.id),
                "original_filename": res.download.file_record.original_filename,
                "mime_type": res.download.file_record.mime_type,
                "size_bytes": res.download.file_record.size_bytes,
                "download_url": res.download.download_url,
                "expires_in": res.download.expires_in,
            },
            status=200,
        )


class CalibrationProviderListCreateView(TenantBoundAPIView):
    """List tenant calibration providers or register a new provider."""

    serializer_class = CalibrationProviderSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=_CALIBRATION_READ_PERMS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=("labops.calibration.manage",))(),
        ]

    @extend_schema(responses={200: CalibrationProviderSerializer(many=True)})
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_calibration_providers(
            tenant_id=tenant_id,
            is_active=_coerce_optional_bool(
                request.query_params.get("is_active"), param_name="is_active"
            ),
            search=str(request.query_params.get("search") or ""),
        )
        page = self.paginate_queryset(qs)
        items: list[CalibrationProvider] = list(page) if page is not None else list(qs)
        serialized = CalibrationProviderSerializer(items, many=True).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        request=CalibrationProviderCreateSerializer,
        responses={201: CalibrationProviderSerializer},
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = CalibrationProviderCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        provider = create_calibration_provider(
            tenant_id=tenant_id,
            name=str(data["name"]),
            accreditation_reference=str(data.get("accreditation_reference", "")),
            contact_name=str(data.get("contact_name", "")),
            contact_email=str(data.get("contact_email", "")),
            contact_phone=str(data.get("contact_phone", "")),
            is_active=bool(data.get("is_active", True)),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(CalibrationProviderSerializer(provider).data, status=201)


class CalibrationProviderDetailView(TenantBoundAPIView):
    """Retrieve, update or delete an unreferenced calibration provider."""

    serializer_class = CalibrationProviderSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=_CALIBRATION_READ_PERMS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=("labops.calibration.manage",))(),
        ]

    @extend_schema(responses={200: CalibrationProviderSerializer})
    def get(self, request: Request, provider_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        provider = get_calibration_provider(
            tenant_id=tenant_id, provider_id=provider_id
        )
        return Response(CalibrationProviderSerializer(provider).data, status=200)

    @extend_schema(
        request=CalibrationProviderUpdateSerializer,
        responses={200: CalibrationProviderSerializer},
    )
    def patch(self, request: Request, provider_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = CalibrationProviderUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        provider = update_calibration_provider(
            tenant_id=tenant_id,
            provider_id=provider_id,
            name=data.get("name"),
            accreditation_reference=data.get("accreditation_reference"),
            contact_name=data.get("contact_name"),
            contact_email=data.get("contact_email"),
            contact_phone=data.get("contact_phone"),
            is_active=data.get("is_active"),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(CalibrationProviderSerializer(provider).data, status=200)

    @extend_schema(responses={204: None})
    def delete(self, request: Request, provider_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        delete_calibration_provider(
            tenant_id=tenant_id,
            provider_id=provider_id,
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(status=204)


class CalibrationRecordListCreateView(TenantBoundAPIView):
    """List scoped calibration history or record a new immutable calibration."""

    serializer_class = CalibrationRecordSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=_CALIBRATION_READ_PERMS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=("labops.calibration.manage",))(),
        ]

    @extend_schema(responses={200: CalibrationRecordSerializer(many=True)})
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_calibration_records(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            asset_id=_coerce_optional_uuid(
                request.query_params.get("asset_id"), param_name="asset_id"
            ),
            provider_id=_coerce_optional_uuid(
                request.query_params.get("provider_id"), param_name="provider_id"
            ),
            laboratory_id=_coerce_optional_uuid(
                request.query_params.get("laboratory_id"), param_name="laboratory_id"
            ),
            result=request.query_params.get("result") or None,
            is_latest=_coerce_optional_bool(
                request.query_params.get("is_latest"), param_name="is_latest"
            ),
            search=str(request.query_params.get("search") or ""),
        )
        page = self.paginate_queryset(qs)
        items: list[CalibrationRecord] = list(page) if page is not None else list(qs)
        ctx = build_calibration_record_context(tenant_id=tenant_id, records=items)
        serialized = CalibrationRecordSerializer(items, many=True, context=ctx).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        request=CalibrationRecordCreateSerializer,
        responses={201: CalibrationRecordSerializer},
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = CalibrationRecordCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        record = record_calibration(
            tenant_id=tenant_id,
            asset_id=data["asset_id"],
            provider_id=data.get("provider_id"),
            calibrated_at=data["calibrated_at"],
            next_due_date=data.get("next_due_date"),
            result=str(data.get("result", "PASS")),
            certificate_number=str(data.get("certificate_number", "")),
            certificate_file_id=data.get("certificate_file_id"),
            cost_paise=int(data.get("cost_paise", 0)),
            notes=str(data.get("notes", "")),
            mark_asset_under_maintenance=bool(
                data.get("mark_asset_under_maintenance", False)
            ),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        ctx = build_calibration_record_context(tenant_id=tenant_id, records=[record])
        return Response(
            CalibrationRecordSerializer(record, context=ctx).data, status=201
        )


class CalibrationAlertsView(TenantBoundAPIView):
    """Scoped due-soon, overdue & failed calibration compliance summary."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(read=_CALIBRATION_READ_PERMS),
    ]
    serializer_class = CalibrationAlertsResponseSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="asset_id",
                type=uuid.UUID,
                required=False,
                location=OpenApiParameter.QUERY,
                description="Filter calibration alerts to a specific asset UUID.",
            ),
            OpenApiParameter(
                name="laboratory_id",
                type=uuid.UUID,
                required=False,
                location=OpenApiParameter.QUERY,
                description="Filter calibration alerts by laboratory UUID.",
            ),
            OpenApiParameter(
                name="window_days",
                type=int,
                required=False,
                location=OpenApiParameter.QUERY,
                description="Lookahead days (1-365, default 30).",
            ),
            OpenApiParameter(
                name="include_overdue",
                type=bool,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name="include_failed",
                type=bool,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name="search",
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
        ],
        responses={200: CalibrationAlertsResponseSerializer},
    )
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        raw_window = request.query_params.get("window_days")
        window_days = 30
        if raw_window is not None and raw_window != "":
            try:
                window_days = int(raw_window)
            except (TypeError, ValueError) as exc:
                raise ValidationDomainError(
                    "Invalid integer for query parameter 'window_days'."
                ) from exc
        include_overdue = _coerce_optional_bool(
            request.query_params.get("include_overdue"),
            param_name="include_overdue",
        )
        include_failed = _coerce_optional_bool(
            request.query_params.get("include_failed"),
            param_name="include_failed",
        )
        summary = list_calibration_alerts(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            window_days=window_days,
            include_overdue=True if include_overdue is None else include_overdue,
            include_failed=True if include_failed is None else include_failed,
            asset_id=_coerce_optional_uuid(
                request.query_params.get("asset_id"), param_name="asset_id"
            ),
            laboratory_id=_coerce_optional_uuid(
                request.query_params.get("laboratory_id"), param_name="laboratory_id"
            ),
            search=str(request.query_params.get("search") or ""),
        )
        records: list[CalibrationRecord] = summary["records"]
        ctx = build_calibration_record_context(
            tenant_id=tenant_id, records=records, today=summary["as_of_date"]
        )
        return Response(
            {
                "as_of_date": summary["as_of_date"].isoformat(),
                "window_days": summary["window_days"],
                "overdue_count": summary["overdue_count"],
                "due_soon_count": summary["due_soon_count"],
                "failed_count": summary["failed_count"],
                "total_alerts": summary["total_alerts"],
                "results": CalibrationRecordSerializer(
                    records, many=True, context=ctx
                ).data,
            },
            status=200,
        )


class CalibrationCertificateUploadUrlView(TenantBoundAPIView):
    """Issue a scoped presigned upload URL for calibration certificate files."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=("labops.calibration.manage",)),
    ]
    serializer_class = CalibrationCertificateUploadUrlRequestSerializer

    @extend_schema(
        request=CalibrationCertificateUploadUrlRequestSerializer,
        responses={201: AssetDocumentUploadUrlResponseSerializer},
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError("Active membership required for upload.")
        enforce_rate_limit(
            scope="labops_calib_cert_presign",
            identifier=f"{tenant_id}:{user_id}",
            max_attempts=30,
            window_seconds=60,
        )
        serializer = CalibrationCertificateUploadUrlRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        res = create_calibration_certificate_upload_url(
            tenant_id=tenant_id,
            asset_id=data["asset_id"],
            original_filename=str(data["original_filename"]),
            mime_type=str(data["mime_type"]),
            size_bytes=int(data["size_bytes"]),
            scope=_scope_obj(request),
            uploaded_by_membership_id=member_id,
            actor_user_id=user_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(
            {
                "file_record_id": str(res.file_record.id),
                "upload_url": res.upload_url,
                "headers": res.headers,
                "expires_in": res.expires_in,
                "s3_key": res.file_record.s3_key,
            },
            status=201,
        )


class CalibrationRecordDetailView(TenantBoundAPIView):
    """Immutable read-only detail view for a CalibrationRecord (405 on writes)."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(read=_CALIBRATION_READ_PERMS),
    ]
    serializer_class = CalibrationRecordSerializer

    @extend_schema(responses={200: CalibrationRecordSerializer})
    def get(self, request: Request, calibration_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        record = get_calibration_record_for_scope(
            tenant_id=tenant_id,
            calibration_id=calibration_id,
            scope=_scope_obj(request),
        )
        ctx = build_calibration_record_context(tenant_id=tenant_id, records=[record])
        return Response(
            CalibrationRecordSerializer(record, context=ctx).data, status=200
        )


class CalibrationCertificateDownloadUrlView(TenantBoundAPIView):
    """Issue a short-lived download URL for a calibration certificate file."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(read=_CALIBRATION_READ_PERMS),
    ]
    serializer_class = CalibrationCertificateDownloadUrlResponseSerializer

    @extend_schema(responses={200: CalibrationCertificateDownloadUrlResponseSerializer})
    def get(self, request: Request, calibration_id: uuid.UUID) -> Response:
        tenant_id, user_id, _ = _ctx_ids(request)
        enforce_rate_limit(
            scope="labops_calib_cert_download",
            identifier=f"{tenant_id}:{user_id}",
            max_attempts=60,
            window_seconds=60,
        )
        res = create_calibration_certificate_download_url(
            tenant_id=tenant_id,
            calibration_id=calibration_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            expires_in=_parse_download_ttl(request),
        )
        return Response(
            {
                "calibration_id": str(res.record.id),
                "file_record_id": str(res.download.file_record.id),
                "original_filename": res.download.file_record.original_filename,
                "mime_type": res.download.file_record.mime_type,
                "size_bytes": res.download.file_record.size_bytes,
                "download_url": res.download.download_url,
                "expires_in": res.download.expires_in,
            },
            status=200,
        )


# ---------------------------------------------------------------------------
# M4.5 Inventory, Stock Ledger & Procurement APIs
# ---------------------------------------------------------------------------


class InventoryCategoryListCreateView(TenantBoundAPIView):
    serializer_class = InventoryCategorySerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [require_tenant_permissions(read=("labops.inventory.view",))()]
        return [require_tenant_permissions(write=("labops.inventory.transact",))()]

    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        qs = InventoryCategory.objects.for_tenant(tenant_id).order_by("name")
        return Response({"results": InventoryCategorySerializer(qs, many=True).data})

    def post(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        serializer = InventoryCategorySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        obj = InventoryCategory.objects.create(
            tenant_id=tenant_id, **serializer.validated_data
        )
        return Response(InventoryCategorySerializer(obj).data, status=201)


class InventoryLocationListCreateView(TenantBoundAPIView):
    serializer_class = InventoryLocationSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [require_tenant_permissions(read=("labops.inventory.view",))()]
        return [require_tenant_permissions(write=("labops.inventory.transact",))()]

    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        qs = InventoryLocation.objects.for_tenant(tenant_id).order_by("name")
        scope = _scope(request)
        if scope is not None and scope.scope_level != "TENANT":
            qs = (
                qs.filter(campus_id__in=scope.campus_ids)
                if scope.campus_ids
                else qs.none()
            )
        return Response({"results": InventoryLocationSerializer(qs, many=True).data})

    def post(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        serializer = InventoryLocationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        scope = _scope(request)
        if (
            scope is not None
            and scope.scope_level != "TENANT"
            and str(data["campus_id"]) not in scope.campus_ids
        ):
            from apps.core.exceptions import PermissionDeniedDomainError

            raise PermissionDeniedDomainError(
                "Inventory location campus lies outside your scope."
            )
        obj = InventoryLocation.objects.create(tenant_id=tenant_id, **data)
        return Response(InventoryLocationSerializer(obj).data, status=201)


class ConsumableListCreateView(TenantBoundAPIView):
    serializer_class = ConsumableSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [require_tenant_permissions(read=("labops.inventory.view",))()]
        return [require_tenant_permissions(write=("labops.inventory.transact",))()]

    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        qs = Consumable.objects.for_tenant(tenant_id).order_by("name")
        category_id = _coerce_optional_uuid(
            request.query_params.get("category_id"), param_name="category_id"
        )
        if category_id:
            qs = qs.filter(category_id=category_id)
        return Response({"results": ConsumableSerializer(qs, many=True).data})

    def post(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        serializer = ConsumableSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if (
            not InventoryCategory.objects.for_tenant(tenant_id)
            .filter(id=data["category_id"], is_active=True)
            .exists()
        ):
            raise ValidationDomainError(
                "An active inventory category from this institution is required."
            )
        obj = Consumable.objects.create(tenant_id=tenant_id, **data)
        return Response(ConsumableSerializer(obj).data, status=201)


class InventoryBalanceListView(TenantBoundAPIView):
    serializer_class = InventoryBalanceSerializer
    permission_classes = [require_tenant_permissions(read=("labops.inventory.view",))]

    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        qs = InventoryBalance.objects.for_tenant(tenant_id).order_by(
            "location_id", "consumable_id"
        )
        item_id = _coerce_optional_uuid(
            request.query_params.get("consumable_id"), param_name="consumable_id"
        )
        location_id = _coerce_optional_uuid(
            request.query_params.get("location_id"), param_name="location_id"
        )
        if item_id:
            qs = qs.filter(consumable_id=item_id)
        if location_id:
            qs = qs.filter(location_id=location_id)
        scope = _scope(request)
        if scope is not None and scope.scope_level != "TENANT":
            location_ids = (
                InventoryLocation.objects.for_tenant(tenant_id)
                .filter(campus_id__in=scope.campus_ids)
                .values("id")
            )
            qs = qs.filter(location_id__in=location_ids)
        consumables = {
            x.id: x
            for x in Consumable.objects.for_tenant(tenant_id).filter(
                id__in=qs.values("consumable_id")
            )
        }
        return Response(
            {
                "results": InventoryBalanceSerializer(
                    qs, many=True, context={"consumables": consumables}
                ).data
            }
        )


class StockTransactionListCreateView(TenantBoundAPIView):
    serializer_class = StockTransactionCreateSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [require_tenant_permissions(read=("labops.inventory.view",))()]
        return [require_tenant_permissions(write=("labops.inventory.transact",))()]

    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        qs = StockTransaction.objects.for_tenant(tenant_id).order_by("-created_at")
        for field in ("consumable_id", "location_id", "research_project_id"):
            value = _coerce_optional_uuid(
                request.query_params.get(field), param_name=field
            )
            if value:
                qs = qs.filter(**{field: value})
        scope = _scope(request)
        if scope is not None and scope.scope_level != "TENANT":
            location_ids = (
                InventoryLocation.objects.for_tenant(tenant_id)
                .filter(campus_id__in=scope.campus_ids)
                .values("id")
            )
            qs = qs.filter(location_id__in=location_ids)
        page = self.paginate_queryset(qs)
        if page is not None:
            return self.get_paginated_response(
                StockTransactionSerializer(page, many=True).data
            )
        return Response({"results": StockTransactionSerializer(qs, many=True).data})

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="Idempotency-Key",
                type=str,
                location=OpenApiParameter.HEADER,
                required=True,
            )
        ]
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError(
                "An active membership is required for stock transactions."
            )
        serializer = StockTransactionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        idem = str(request.headers.get("Idempotency-Key", "")).strip()

        def handler() -> tuple[int, dict[str, Any]]:
            result = record_stock_transaction(
                tenant_id=tenant_id,
                performed_by_membership_id=member_id,
                actor_user_id=user_id,
                **data,
            )
            return 201, StockTransactionSerializer(result.transaction).data

        status_code, body, replayed = execute_idempotent_operation(
            tenant_id=tenant_id,
            endpoint="POST:/api/v1/labops/stock-transactions/",
            idempotency_key=idem,
            request_payload=data,
            handler=handler,
        )
        response = Response(body, status=status_code)
        if replayed:
            response["Idempotency-Replayed"] = "true"
        return response


class StockAdjustmentListCreateView(TenantBoundAPIView):
    serializer_class = StockAdjustmentCreateSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [require_tenant_permissions(read=("labops.inventory.view",))()]
        return [require_tenant_permissions(write=("labops.inventory.transact",))()]

    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        qs = StockAdjustment.objects.for_tenant(tenant_id).order_by("-created_at")
        status_filter = request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter.upper())
        page = self.paginate_queryset(qs)
        if page is not None:
            return self.get_paginated_response(
                StockAdjustmentSerializer(page, many=True).data
            )
        return Response({"results": StockAdjustmentSerializer(qs, many=True).data})

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="Idempotency-Key",
                type=str,
                location=OpenApiParameter.HEADER,
                required=True,
            )
        ]
    )
    def post(self, request: Request) -> Response:
        tenant_id, _, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError("An active membership is required.")
        serializer = StockAdjustmentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        def handler() -> tuple[int, dict[str, Any]]:
            obj = request_stock_adjustment(
                tenant_id=tenant_id, requested_by_membership_id=member_id, **data
            )
            return 201, StockAdjustmentSerializer(obj).data

        code, body, replayed = execute_idempotent_operation(
            tenant_id=tenant_id,
            endpoint="POST:/api/v1/labops/stock-adjustments/",
            idempotency_key=str(request.headers.get("Idempotency-Key", "")),
            request_payload=data,
            handler=handler,
        )
        response = Response(body, status=code)
        if replayed:
            response["Idempotency-Replayed"] = "true"
        return response


class StockAdjustmentDecisionView(TenantBoundAPIView):
    serializer_class = StockAdjustmentDecisionSerializer
    permission_classes = [
        require_tenant_permissions(write=("labops.inventory.adjust",))
    ]

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="Idempotency-Key",
                type=str,
                location=OpenApiParameter.HEADER,
                required=True,
            )
        ]
    )
    def post(self, request: Request, adjustment_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError("An active membership is required.")
        serializer = StockAdjustmentDecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        def handler() -> tuple[int, dict[str, Any]]:
            obj = decide_stock_adjustment(
                tenant_id=tenant_id,
                adjustment_id=adjustment_id,
                decided_by_membership_id=member_id,
                actor_user_id=user_id,
                **data,
            )
            return 200, StockAdjustmentSerializer(obj).data

        code, body, replayed = execute_idempotent_operation(
            tenant_id=tenant_id,
            endpoint=f"POST:/api/v1/labops/stock-adjustments/{adjustment_id}/decide/",
            idempotency_key=str(request.headers.get("Idempotency-Key", "")),
            request_payload={**data, "adjustment_id": str(adjustment_id)},
            handler=handler,
        )
        response = Response(body, status=code)
        if replayed:
            response["Idempotency-Replayed"] = "true"
        return response


class SupplierListCreateView(TenantBoundAPIView):
    serializer_class = SupplierSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                require_tenant_permissions(
                    read=("labops.inventory.view", "labops.suppliers.manage")
                )()
            ]
        return [require_tenant_permissions(write=("labops.suppliers.manage",))()]

    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        qs = Supplier.objects.for_tenant(tenant_id).order_by("name")
        if request.query_params.get("active") != "all":
            qs = qs.filter(is_active=True)
        return Response({"results": SupplierSerializer(qs, many=True).data})

    def post(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        serializer = SupplierCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        obj = create_supplier(tenant_id=tenant_id, **serializer.validated_data)
        return Response(SupplierSerializer(obj).data, status=201)


class PurchaseRecordListCreateView(TenantBoundAPIView):
    serializer_class = PurchaseRecordCreateSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                require_tenant_permissions(
                    read=("labops.inventory.view", "labops.suppliers.manage")
                )()
            ]
        return [require_tenant_permissions(write=("labops.suppliers.manage",))()]

    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        qs = PurchaseRecord.objects.for_tenant(tenant_id).order_by(
            "-purchase_date", "-created_at"
        )
        supplier_id = _coerce_optional_uuid(
            request.query_params.get("supplier_id"), param_name="supplier_id"
        )
        if supplier_id:
            qs = qs.filter(supplier_id=supplier_id)
        return Response({"results": PurchaseRecordSerializer(qs, many=True).data})

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="Idempotency-Key",
                type=str,
                location=OpenApiParameter.HEADER,
                required=True,
            )
        ]
    )
    def post(self, request: Request) -> Response:
        tenant_id, _, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError("An active membership is required.")
        serializer = PurchaseRecordCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        def handler() -> tuple[int, dict[str, Any]]:
            obj = create_purchase_record(
                tenant_id=tenant_id,
                recorded_by_membership_id=member_id,
                **data,
            )
            return 201, PurchaseRecordSerializer(obj).data

        code, body, replayed = execute_idempotent_operation(
            tenant_id=tenant_id,
            endpoint="POST:/api/v1/labops/purchase-records/",
            idempotency_key=str(request.headers.get("Idempotency-Key", "")),
            request_payload=data,
            handler=handler,
        )
        response = Response(body, status=code)
        if replayed:
            response["Idempotency-Replayed"] = "true"
        return response
