"""DRF HTTP API views for LabOps M4.3 laboratories, taxonomy, assets, QR & docs."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from typing import Any, cast

from django.conf import settings
from django.db.models import Count
from django.http import HttpResponse
from django.utils.dateparse import parse_date, parse_datetime
from drf_spectacular.types import OpenApiTypes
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
    Laboratory,
    LaboratoryType,
    MaintenanceTicket,
    Supplier,
)
from apps.labops.qr import build_asset_qr_url
from apps.labops.selectors import (
    build_bookable_asset_context,
    build_booking_context,
    build_calibration_record_context,
    build_consumable_context,
    build_import_job_context,
    build_inventory_balance_context,
    build_inventory_location_context,
    build_maintenance_ticket_context,
    build_purchase_record_context,
    build_stock_adjustment_context,
    build_stock_transaction_context,
    get_asset_category,
    get_asset_for_scope,
    get_asset_history,
    get_booking_for_scope,
    get_calibration_provider,
    get_calibration_record_for_scope,
    get_consumable,
    get_import_job_for_scope,
    get_inventory_category,
    get_inventory_location_for_scope,
    get_laboratory_for_scope,
    get_laboratory_type,
    get_maintenance_ticket_detail_bundle,
    get_purchase_record_for_scope,
    get_stock_adjustment_for_scope,
    get_stock_transaction_for_scope,
    get_supplier,
    list_active_suppliers,
    list_asset_categories,
    list_assets,
    list_bookable_assets_for_booking_selector,
    list_bookings,
    list_calibration_alerts,
    list_calibration_providers,
    list_calibration_records,
    list_consumables,
    list_import_jobs,
    list_inventory_balances,
    list_inventory_categories,
    list_inventory_locations,
    list_laboratories,
    list_laboratory_types,
    list_maintenance_tickets,
    list_purchase_records,
    list_scoped_asset_documents,
    list_scoped_maintenance_attachments,
    list_scoped_maintenance_technicians,
    list_stock_adjustments,
    list_stock_transactions,
    list_suppliers,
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
    AssetImportUploadUrlRequestSerializer,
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
    BookableAssetOptionSerializer,
    BookingAvailabilityRequestSerializer,
    BookingAvailabilityResponseSerializer,
    BookingCancelSerializer,
    BookingDecisionSerializer,
    BookingLifecycleSerializer,
    BookingRequestCreateSerializer,
    BookingSerializer,
    CalibrationAlertsResponseSerializer,
    CalibrationCertificateDownloadUrlResponseSerializer,
    CalibrationCertificateUploadUrlRequestSerializer,
    CalibrationProviderCreateSerializer,
    CalibrationProviderSerializer,
    CalibrationProviderUpdateSerializer,
    CalibrationRecordCreateSerializer,
    CalibrationRecordSerializer,
    ConsumableCreateSerializer,
    ConsumableSerializer,
    ConsumableUpdateSerializer,
    ImportErrorDownloadUrlResponseSerializer,
    ImportJobConfirmSerializer,
    ImportJobCreateSerializer,
    ImportJobSerializer,
    ImportJobValidateSerializer,
    InventoryBalanceSerializer,
    InventoryCategorySerializer,
    InventoryCategoryWriteSerializer,
    InventoryLocationCreateSerializer,
    InventoryLocationSerializer,
    InventoryLocationUpdateSerializer,
    LabOpsDashboardResponseSerializer,
    LaboratoryCreateSerializer,
    LaboratoryMutationResponseSerializer,
    LaboratorySerializer,
    LaboratoryTypeSerializer,
    LaboratoryTypeWriteSerializer,
    LaboratoryUpdateSerializer,
    LinkableResearchProjectListResponseSerializer,
    LinkableResearchProjectSerializer,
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
    PurchaseInvoiceAttachSerializer,
    PurchaseInvoiceDownloadUrlResponseSerializer,
    PurchaseInvoiceUploadUrlRequestSerializer,
    PurchaseRecordCreateSerializer,
    PurchaseRecordSerializer,
    StockAdjustmentCreateSerializer,
    StockAdjustmentDecideSerializer,
    StockAdjustmentSerializer,
    StockTransactionCreateSerializer,
    StockTransactionSerializer,
    SupplierCreateSerializer,
    SupplierSerializer,
    SupplierUpdateSerializer,
    render_qr_svg,
)
from apps.labops.services import (
    MaintenanceMutationResult,
    add_maintenance_record,
    approve_booking,
    assign_asset_custodian,
    assign_maintenance_technician,
    attach_asset_document,
    attach_maintenance_attachment,
    attach_purchase_invoice,
    cancel_booking,
    cancel_maintenance_ticket,
    check_booking_availability,
    check_in_booking,
    close_maintenance_ticket,
    complete_booking,
    confirm_import_job,
    create_asset_category,
    create_asset_document_download_url,
    create_asset_document_upload_url,
    create_asset_import_error_download_url,
    create_asset_import_upload_url,
    create_calibration_certificate_download_url,
    create_calibration_certificate_upload_url,
    create_calibration_provider,
    create_consumable,
    create_import_job,
    create_inventory_category,
    create_inventory_location,
    create_laboratory,
    create_laboratory_type,
    create_maintenance_attachment_download_url,
    create_maintenance_attachment_upload_url,
    create_maintenance_ticket,
    create_purchase_invoice_download_url,
    create_purchase_invoice_upload_url,
    create_purchase_record,
    create_supplier,
    decide_stock_adjustment,
    decommission_asset,
    delete_asset_category,
    delete_calibration_provider,
    delete_draft_asset,
    delete_inventory_category,
    delete_inventory_location,
    delete_laboratory_type,
    delete_supplier,
    detach_asset_document,
    detach_maintenance_attachment,
    generate_asset_import_template,
    get_labops_dashboard_summary,
    reactivate_asset,
    record_calibration,
    record_stock_movement,
    regenerate_asset_qr,
    register_asset,
    reject_booking,
    request_booking,
    request_stock_adjustment,
    retry_import_job,
    transfer_asset,
    transition_asset_status,
    transition_maintenance_ticket,
    triage_maintenance_ticket,
    unassign_asset_custodian,
    update_asset,
    update_asset_category,
    update_calibration_provider,
    update_consumable,
    update_inventory_category,
    update_inventory_location,
    update_laboratory,
    update_laboratory_type,
    update_supplier,
    validate_import_job,
)
from apps.organizations.models import Campus, Department, Membership
from apps.permissions.evaluator import (
    EvaluatedRBAC,
    ScopeResolver,
    require_tenant_permissions,
)
from apps.permissions.org_views import TenantBoundAPIView, _ctx_ids, _rbac, _scope, _ua
from apps.researchops.selectors import list_linkable_research_projects
from apps.subscriptions.guards import SubscriptionActiveWriteRequired


def _query_param(name: str, param_type: Any, description: str = "") -> OpenApiParameter:
    return OpenApiParameter(
        name=name,
        type=param_type,
        required=False,
        location=OpenApiParameter.QUERY,
        description=description,
    )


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


def _assert_supported_query_params(
    request: Request, *, allowed: frozenset[str] | set[str]
) -> None:
    unsupported = sorted(set(request.query_params.keys()) - set(allowed) - {"format"})
    if unsupported:
        joined = ", ".join(unsupported)
        raise ValidationDomainError(f"Unsupported query parameter(s): {joined}.")


def _execute_idempotent_post(
    *,
    request: Request,
    tenant_id: uuid.UUID,
    endpoint: str,
    request_payload: dict[str, Any],
    handler: Callable[[], tuple[int, dict[str, Any]]],
) -> Response:
    idem_key = str(request.headers.get("Idempotency-Key", "") or "").strip()
    status_code, body, replayed = execute_idempotent_operation(
        tenant_id=tenant_id,
        endpoint=endpoint,
        idempotency_key=idem_key,
        request_payload=request_payload,
        handler=handler,
    )
    resp = Response(body, status=status_code)
    if replayed:
        resp["X-Idempotent-Replay"] = "true"
    return resp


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
                "qr_url": build_asset_qr_url(asset.qr_identifier),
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
            caller_permissions=_rbac(request).permissions,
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
# Suppliers Directory & Procurement CRUD (Preserves M4.3 Selector Compatibility)
# ---------------------------------------------------------------------------

_SUPPLIER_READ_PERMS: tuple[str, ...] = (
    "labops.assets.view",
    "labops.inventory.view",
    "labops.suppliers.manage",
)
_PURCHASE_READ_PERMS: tuple[str, ...] = (
    "labops.inventory.view",
    "labops.suppliers.manage",
)
_INVENTORY_MANAGE_PERMS: tuple[str, ...] = ("labops.inventory.adjust",)
_STOCK_ADJUSTMENT_REQUEST_PERMS: tuple[str, ...] = (
    "labops.inventory.transact",
    "labops.inventory.adjust",
)


class SupplierListCreateView(TenantBoundAPIView):
    """List tenant suppliers (active default for asset selector) or create vendor."""

    serializer_class = SupplierSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=_SUPPLIER_READ_PERMS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=("labops.suppliers.manage",))(),
        ]

    @extend_schema(
        parameters=[
            _query_param("is_active", bool, "Filter active/inactive suppliers."),
            _query_param(
                "include_inactive",
                bool,
                "Include inactive suppliers when true.",
            ),
            _query_param("search", str, "Search supplier name, GSTIN, or contact."),
        ],
        responses={200: SupplierSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={"page", "page_size", "is_active", "include_inactive", "search"},
        )
        tenant_id, _, _ = _ctx_ids(request)
        raw_is_active = request.query_params.get("is_active")
        include_inactive = _coerce_optional_bool(
            request.query_params.get("include_inactive"),
            param_name="include_inactive",
        )
        search = str(request.query_params.get("search") or "")
        if raw_is_active is None and not include_inactive:
            qs = list_active_suppliers(tenant_id=tenant_id, search=search)
        else:
            qs = list_suppliers(
                tenant_id=tenant_id,
                is_active=_coerce_optional_bool(raw_is_active, param_name="is_active"),
                search=search,
            )
        page = self.paginate_queryset(qs)
        if page is not None:
            return self.get_paginated_response(SupplierSerializer(page, many=True).data)
        return Response({"results": SupplierSerializer(qs, many=True).data}, status=200)

    @extend_schema(
        request=SupplierCreateSerializer,
        responses={
            201: SupplierSerializer,
            409: OpenApiResponse(description="Duplicate supplier name or GSTIN"),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = SupplierCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        sup = create_supplier(
            tenant_id=tenant_id,
            name=str(data["name"]),
            gstin=data.get("gstin"),
            contact_name=str(data.get("contact_name") or ""),
            email=str(data.get("email") or ""),
            phone=str(data.get("phone") or ""),
            address=str(data.get("address") or ""),
            is_active=bool(data.get("is_active", True)),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(SupplierSerializer(sup).data, status=201)


SupplierSelectorListView = SupplierListCreateView


class SupplierDetailView(TenantBoundAPIView):
    """Retrieve, update, or delete an unused tenant supplier."""

    serializer_class = SupplierSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=_SUPPLIER_READ_PERMS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=("labops.suppliers.manage",))(),
        ]

    @extend_schema(responses={200: SupplierSerializer})
    def get(self, request: Request, supplier_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        sup = get_supplier(tenant_id=tenant_id, supplier_id=supplier_id)
        return Response(SupplierSerializer(sup).data, status=200)

    @extend_schema(
        request=SupplierUpdateSerializer,
        responses={
            200: SupplierSerializer,
            409: OpenApiResponse(description="Duplicate supplier name or GSTIN"),
        },
    )
    def patch(self, request: Request, supplier_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = SupplierUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        clear_gstin = "gstin" in data and not str(data.get("gstin") or "").strip()
        sup = update_supplier(
            tenant_id=tenant_id,
            supplier_id=supplier_id,
            name=data.get("name"),
            gstin=data.get("gstin"),
            clear_gstin=clear_gstin,
            contact_name=data.get("contact_name"),
            email=data.get("email"),
            phone=data.get("phone"),
            address=data.get("address"),
            is_active=data.get("is_active"),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(SupplierSerializer(sup).data, status=200)

    @extend_schema(
        responses={
            204: OpenApiResponse(description="Deleted."),
            409: OpenApiResponse(
                description="Supplier is referenced by assets or purchase records"
            ),
        }
    )
    def delete(self, request: Request, supplier_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        delete_supplier(
            tenant_id=tenant_id,
            supplier_id=supplier_id,
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(status=204)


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
            caller_permissions=_rbac(request).permissions,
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
            caller_permissions=_rbac(request).permissions,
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
# M4.5 Atomic Inventory Ledger, Adjustments & Purchase Records APIs
# ---------------------------------------------------------------------------


def _coerce_optional_date(raw_value: str | None, *, param_name: str) -> date | None:
    clean = (raw_value or "").strip()
    if not clean:
        return None
    try:
        parsed = parse_date(clean)
    except ValueError as exc:
        raise ValidationDomainError(
            f"Invalid date format for query parameter '{param_name}' "
            "(expected YYYY-MM-DD)."
        ) from exc
    if parsed is None:
        raise ValidationDomainError(
            f"Invalid date format for query parameter '{param_name}' "
            "(expected YYYY-MM-DD)."
        )
    return parsed


class InventoryCategoryListCreateView(TenantBoundAPIView):
    """List or create consumable inventory categories."""

    serializer_class = InventoryCategorySerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=("labops.inventory.view",))(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=_INVENTORY_MANAGE_PERMS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param("is_active", bool, "Filter active/inactive categories."),
            _query_param("search", str, "Search category code or name."),
        ],
        responses={200: InventoryCategorySerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request, allowed={"page", "page_size", "is_active", "search"}
        )
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_inventory_categories(
            tenant_id=tenant_id,
            is_active=_coerce_optional_bool(
                request.query_params.get("is_active"), param_name="is_active"
            ),
            search=str(request.query_params.get("search") or ""),
        )
        page = self.paginate_queryset(qs)
        if page is not None:
            return self.get_paginated_response(
                InventoryCategorySerializer(page, many=True).data
            )
        return Response(
            {"results": InventoryCategorySerializer(qs, many=True).data}, status=200
        )

    @extend_schema(
        request=InventoryCategoryWriteSerializer,
        responses={
            201: InventoryCategorySerializer,
            409: OpenApiResponse(description="Duplicate inventory category code"),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = InventoryCategoryWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        cat = create_inventory_category(
            tenant_id=tenant_id,
            code=str(data["code"]),
            name=str(data["name"]),
            is_active=bool(data.get("is_active", True)),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(InventoryCategorySerializer(cat).data, status=201)


class InventoryCategoryDetailView(TenantBoundAPIView):
    """Retrieve, update, or delete an unused consumable category."""

    serializer_class = InventoryCategorySerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=("labops.inventory.view",))(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=_INVENTORY_MANAGE_PERMS)(),
        ]

    @extend_schema(responses={200: InventoryCategorySerializer})
    def get(self, request: Request, category_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        cat = get_inventory_category(tenant_id=tenant_id, category_id=category_id)
        return Response(InventoryCategorySerializer(cat).data, status=200)

    @extend_schema(
        request=InventoryCategoryWriteSerializer,
        responses={
            200: InventoryCategorySerializer,
            409: OpenApiResponse(description="Duplicate inventory category code"),
        },
    )
    def patch(self, request: Request, category_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = InventoryCategoryWriteSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        cat = update_inventory_category(
            tenant_id=tenant_id,
            category_id=category_id,
            code=data.get("code"),
            name=data.get("name"),
            is_active=data.get("is_active"),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(InventoryCategorySerializer(cat).data, status=200)

    @extend_schema(
        responses={
            204: OpenApiResponse(description="Deleted."),
            409: OpenApiResponse(
                description="Inventory category is referenced by consumables"
            ),
        }
    )
    def delete(self, request: Request, category_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        delete_inventory_category(
            tenant_id=tenant_id,
            category_id=category_id,
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(status=204)


class InventoryLocationListCreateView(TenantBoundAPIView):
    """List scoped stock stores or create a campus/dept/lab store location."""

    serializer_class = InventoryLocationSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=("labops.inventory.view",))(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=_INVENTORY_MANAGE_PERMS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param("campus_id", uuid.UUID, "Filter stores by campus UUID."),
            _query_param(
                "department_id", uuid.UUID, "Filter stores by department UUID."
            ),
            _query_param(
                "laboratory_id", uuid.UUID, "Filter stores by laboratory UUID."
            ),
            _query_param("is_active", bool, "Filter active/inactive store locations."),
            _query_param("search", str, "Search location code or name."),
        ],
        responses={200: InventoryLocationSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "page",
                "page_size",
                "campus_id",
                "department_id",
                "laboratory_id",
                "is_active",
                "search",
            },
        )
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_inventory_locations(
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
            is_active=_coerce_optional_bool(
                request.query_params.get("is_active"), param_name="is_active"
            ),
            search=str(request.query_params.get("search") or ""),
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        ctx = build_inventory_location_context(tenant_id=tenant_id, locations=items)
        serialized = InventoryLocationSerializer(items, many=True, context=ctx).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        request=InventoryLocationCreateSerializer,
        responses={
            201: InventoryLocationSerializer,
            409: OpenApiResponse(description="Duplicate inventory location code"),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = InventoryLocationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        loc = create_inventory_location(
            tenant_id=tenant_id,
            campus_id=data["campus_id"],
            department_id=data.get("department_id"),
            laboratory_id=data.get("laboratory_id"),
            code=str(data["code"]),
            name=str(data["name"]),
            is_active=bool(data.get("is_active", True)),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        ctx = build_inventory_location_context(tenant_id=tenant_id, locations=[loc])
        return Response(InventoryLocationSerializer(loc, context=ctx).data, status=201)


class InventoryLocationDetailView(TenantBoundAPIView):
    """Retrieve, update, or delete an unused scoped inventory location."""

    serializer_class = InventoryLocationSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=("labops.inventory.view",))(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=_INVENTORY_MANAGE_PERMS)(),
        ]

    @extend_schema(responses={200: InventoryLocationSerializer})
    def get(self, request: Request, location_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        loc = get_inventory_location_for_scope(
            tenant_id=tenant_id, location_id=location_id, scope=_scope_obj(request)
        )
        ctx = build_inventory_location_context(tenant_id=tenant_id, locations=[loc])
        return Response(InventoryLocationSerializer(loc, context=ctx).data, status=200)

    @extend_schema(
        request=InventoryLocationUpdateSerializer,
        responses={
            200: InventoryLocationSerializer,
            409: OpenApiResponse(description="Duplicate inventory location code"),
        },
    )
    def patch(self, request: Request, location_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        serializer = InventoryLocationUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        clear_dept = "department_id" in data and data.get("department_id") is None
        clear_lab = "laboratory_id" in data and data.get("laboratory_id") is None
        loc = update_inventory_location(
            tenant_id=tenant_id,
            location_id=location_id,
            department_id=data.get("department_id"),
            clear_department=clear_dept,
            laboratory_id=data.get("laboratory_id"),
            clear_laboratory=clear_lab,
            code=data.get("code"),
            name=data.get("name"),
            is_active=data.get("is_active"),
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        ctx = build_inventory_location_context(tenant_id=tenant_id, locations=[loc])
        return Response(InventoryLocationSerializer(loc, context=ctx).data, status=200)

    @extend_schema(
        responses={
            204: OpenApiResponse(description="Deleted."),
            409: OpenApiResponse(
                description=(
                    "Location has stock balances, ledger entries, or adjustments"
                )
            ),
        }
    )
    def delete(self, request: Request, location_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        delete_inventory_location(
            tenant_id=tenant_id,
            location_id=location_id,
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        return Response(status=204)


class ConsumableListCreateView(TenantBoundAPIView):
    """List consumables with active stock & low-stock flags, or create an item."""

    serializer_class = ConsumableSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=("labops.inventory.view",))(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=_INVENTORY_MANAGE_PERMS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param("category_id", uuid.UUID, "Filter consumables by category."),
            _query_param("is_active", bool, "Filter active/inactive consumables."),
            _query_param(
                "low_stock",
                bool,
                "When true, return only consumables at or below minimum_threshold.",
            ),
            _query_param(
                "location_id",
                uuid.UUID,
                "Scope stock totals to a single store location UUID.",
            ),
            _query_param("search", str, "Search SKU, name, or description."),
        ],
        responses={200: ConsumableSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "page",
                "page_size",
                "category_id",
                "is_active",
                "low_stock",
                "location_id",
                "search",
            },
        )
        tenant_id, _, _ = _ctx_ids(request)
        scope = _scope_obj(request)
        qs = list_consumables(
            tenant_id=tenant_id,
            scope=scope,
            category_id=_coerce_optional_uuid(
                request.query_params.get("category_id"), param_name="category_id"
            ),
            is_active=_coerce_optional_bool(
                request.query_params.get("is_active"), param_name="is_active"
            ),
            low_stock=_coerce_optional_bool(
                request.query_params.get("low_stock"), param_name="low_stock"
            ),
            location_id=_coerce_optional_uuid(
                request.query_params.get("location_id"), param_name="location_id"
            ),
            search=str(request.query_params.get("search") or ""),
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        ctx = build_consumable_context(
            tenant_id=tenant_id, consumables=items, scope=scope
        )
        serialized = ConsumableSerializer(items, many=True, context=ctx).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        request=ConsumableCreateSerializer,
        responses={
            201: ConsumableSerializer,
            409: OpenApiResponse(description="Duplicate consumable SKU"),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        scope = _scope_obj(request)
        serializer = ConsumableCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        item = create_consumable(
            tenant_id=tenant_id,
            category_id=data["category_id"],
            sku=str(data["sku"]),
            name=str(data["name"]),
            unit_of_measure=str(data.get("unit_of_measure") or "UNITS"),
            minimum_threshold=data.get("minimum_threshold", Decimal("0.000")),
            description=str(data.get("description") or ""),
            is_active=bool(data.get("is_active", True)),
            scope=scope,
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        ctx = build_consumable_context(
            tenant_id=tenant_id, consumables=[item], scope=scope
        )
        return Response(ConsumableSerializer(item, context=ctx).data, status=201)


class ConsumableDetailView(TenantBoundAPIView):
    """Retrieve or update a consumable item and its scoped stock balances."""

    serializer_class = ConsumableSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=("labops.inventory.view",))(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=_INVENTORY_MANAGE_PERMS)(),
        ]

    @extend_schema(responses={200: ConsumableSerializer})
    def get(self, request: Request, consumable_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        scope = _scope_obj(request)
        item = get_consumable(tenant_id=tenant_id, consumable_id=consumable_id)
        ctx = build_consumable_context(
            tenant_id=tenant_id, consumables=[item], scope=scope
        )
        return Response(ConsumableSerializer(item, context=ctx).data, status=200)

    @extend_schema(
        request=ConsumableUpdateSerializer,
        responses={
            200: ConsumableSerializer,
            409: OpenApiResponse(
                description=(
                    "Duplicate SKU or optimistic locking expected_updated_at conflict"
                )
            ),
        },
    )
    def patch(self, request: Request, consumable_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        scope = _scope_obj(request)
        serializer = ConsumableUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        item = update_consumable(
            tenant_id=tenant_id,
            consumable_id=consumable_id,
            expected_updated_at=data.get("expected_updated_at"),
            category_id=data.get("category_id"),
            sku=data.get("sku"),
            name=data.get("name"),
            unit_of_measure=data.get("unit_of_measure"),
            minimum_threshold=data.get("minimum_threshold"),
            description=data.get("description"),
            is_active=data.get("is_active"),
            scope=scope,
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        ctx = build_consumable_context(
            tenant_id=tenant_id, consumables=[item], scope=scope
        )
        return Response(ConsumableSerializer(item, context=ctx).data, status=200)


class InventoryBalanceListView(TenantBoundAPIView):
    """List scoped current per-location inventory stock balances."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(read=("labops.inventory.view",)),
    ]
    serializer_class = InventoryBalanceSerializer
    pagination_class = LabOpsPagination

    @extend_schema(
        parameters=[
            _query_param(
                "consumable_id", uuid.UUID, "Filter balances by consumable UUID."
            ),
            _query_param("location_id", uuid.UUID, "Filter balances by store UUID."),
            _query_param("campus_id", uuid.UUID, "Filter balances by campus UUID."),
            _query_param(
                "department_id", uuid.UUID, "Filter balances by department UUID."
            ),
            _query_param(
                "non_zero_only", bool, "Exclude zero-quantity store balances when true."
            ),
            _query_param("search", str, "Search consumable SKU/name or location."),
        ],
        responses={200: InventoryBalanceSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "page",
                "page_size",
                "consumable_id",
                "location_id",
                "campus_id",
                "department_id",
                "non_zero_only",
                "search",
            },
        )
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_inventory_balances(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            consumable_id=_coerce_optional_uuid(
                request.query_params.get("consumable_id"), param_name="consumable_id"
            ),
            location_id=_coerce_optional_uuid(
                request.query_params.get("location_id"), param_name="location_id"
            ),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            non_zero_only=bool(
                _coerce_optional_bool(
                    request.query_params.get("non_zero_only"),
                    param_name="non_zero_only",
                )
            ),
            search=str(request.query_params.get("search") or ""),
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        ctx = build_inventory_balance_context(tenant_id=tenant_id, balances=items)
        serialized = InventoryBalanceSerializer(items, many=True, context=ctx).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)


class LinkableResearchProjectListView(TenantBoundAPIView):
    """Read-only selector exposing active linkable ResearchProjects for LabOps."""

    pagination_class = None
    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(
            read=(
                "labops.inventory.view",
                "labops.inventory.transact",
                "labops.bookings.request",
                "labops.bookings.approve",
            )
        ),
    ]
    serializer_class = LinkableResearchProjectListResponseSerializer

    @extend_schema(
        parameters=[
            _query_param("campus_id", uuid.UUID, "Filter projects by campus UUID."),
            _query_param(
                "department_id", uuid.UUID, "Filter projects by department UUID."
            ),
        ],
        responses={200: LinkableResearchProjectListResponseSerializer},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(request, allowed={"campus_id", "department_id"})
        tenant_id, _, _ = _ctx_ids(request)
        rows = list_linkable_research_projects(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
        )
        return Response(
            {"results": LinkableResearchProjectSerializer(rows, many=True).data},
            status=200,
        )


class StockTransactionListCreateView(TenantBoundAPIView):
    """List immutable stock ledger or execute an atomic movement (Idempotency-Key)."""

    serializer_class = StockTransactionSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=("labops.inventory.view",))(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=("labops.inventory.transact",))(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "consumable_id", uuid.UUID, "Filter ledger entries by consumable UUID."
            ),
            _query_param(
                "location_id", uuid.UUID, "Filter ledger entries by store UUID."
            ),
            _query_param(
                "transaction_type",
                str,
                (
                    "Filter by transaction type "
                    "(RECEIPT, ISSUE, RETURN, ADJUSTMENT_IN, ADJUSTMENT_OUT)."
                ),
            ),
            _query_param(
                "research_project_id",
                uuid.UUID,
                "Filter ISSUE transactions by linked ResearchProject UUID.",
            ),
            _query_param(
                "purchase_record_id",
                uuid.UUID,
                "Filter RECEIPT transactions by linked PurchaseRecord UUID.",
            ),
            _query_param("search", str, "Search SKU, store code, or reference note."),
        ],
        responses={200: StockTransactionSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "page",
                "page_size",
                "consumable_id",
                "location_id",
                "transaction_type",
                "research_project_id",
                "purchase_record_id",
                "search",
            },
        )
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_stock_transactions(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            consumable_id=_coerce_optional_uuid(
                request.query_params.get("consumable_id"), param_name="consumable_id"
            ),
            location_id=_coerce_optional_uuid(
                request.query_params.get("location_id"), param_name="location_id"
            ),
            transaction_type=request.query_params.get("transaction_type") or None,
            research_project_id=_coerce_optional_uuid(
                request.query_params.get("research_project_id"),
                param_name="research_project_id",
            ),
            purchase_record_id=_coerce_optional_uuid(
                request.query_params.get("purchase_record_id"),
                param_name="purchase_record_id",
            ),
            search=str(request.query_params.get("search") or ""),
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        ctx = build_stock_transaction_context(tenant_id=tenant_id, transactions=items)
        serialized = StockTransactionSerializer(items, many=True, context=ctx).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="Idempotency-Key",
                type=str,
                location=OpenApiParameter.HEADER,
                required=True,
                description=(
                    "Mandatory key preventing duplicate stock movements on retry."
                ),
            )
        ],
        request=StockTransactionCreateSerializer,
        responses={
            201: StockTransactionSerializer,
            400: OpenApiResponse(
                description=(
                    "Missing or invalid Idempotency-Key or stock movement payload"
                )
            ),
            409: OpenApiResponse(
                description="Insufficient stock or fully received purchase order"
            ),
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError(
                "Active membership required for stock movement."
            )
        serializer = StockTransactionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        scope = _scope_obj(request)
        ip_addr = extract_client_ip(request._request)
        ua = _ua(request)

        def _execute() -> tuple[int, dict[str, Any]]:
            res = record_stock_movement(
                tenant_id=tenant_id,
                consumable_id=data["consumable_id"],
                location_id=data["location_id"],
                transaction_type=str(data["transaction_type"]),
                delta_quantity=data["delta_quantity"],
                research_project_id=data.get("research_project_id"),
                purchase_record_id=data.get("purchase_record_id"),
                reference_note=str(data.get("reference_note") or ""),
                scope=scope,
                actor_user_id=user_id,
                actor_membership_id=member_id,
                ip_address=ip_addr,
                user_agent=ua,
                caller_permissions=_caller_permissions(request),
            )
            ctx = build_stock_transaction_context(
                tenant_id=tenant_id, transactions=[res.transaction]
            )
            return 201, cast(
                dict[str, Any],
                StockTransactionSerializer(res.transaction, context=ctx).data,
            )

        return _execute_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST:/api/v1/labops/stock-transactions/",
            request_payload={
                "consumable_id": str(data["consumable_id"]),
                "location_id": str(data["location_id"]),
                "transaction_type": str(data["transaction_type"]),
                "delta_quantity": f"{Decimal(data['delta_quantity']):.3f}",
                "research_project_id": (
                    str(data["research_project_id"])
                    if data.get("research_project_id")
                    else None
                ),
                "purchase_record_id": (
                    str(data["purchase_record_id"])
                    if data.get("purchase_record_id")
                    else None
                ),
                "reference_note": str(data.get("reference_note") or "").strip(),
            },
            handler=_execute,
        )


class StockTransactionDetailView(TenantBoundAPIView):
    """Immutable read-only detail view for a single StockTransaction."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(read=("labops.inventory.view",)),
    ]
    serializer_class = StockTransactionSerializer

    @extend_schema(responses={200: StockTransactionSerializer})
    def get(self, request: Request, transaction_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        tx = get_stock_transaction_for_scope(
            tenant_id=tenant_id,
            transaction_id=transaction_id,
            scope=_scope_obj(request),
        )
        ctx = build_stock_transaction_context(tenant_id=tenant_id, transactions=[tx])
        return Response(StockTransactionSerializer(tx, context=ctx).data, status=200)


class StockAdjustmentListCreateView(TenantBoundAPIView):
    """List scoped adjustment requests or submit a PENDING variance correction."""

    serializer_class = StockAdjustmentSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=("labops.inventory.view",))(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=_STOCK_ADJUSTMENT_REQUEST_PERMS)(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "status",
                str,
                "Filter adjustments by status (PENDING, APPROVED, REJECTED).",
            ),
            _query_param(
                "consumable_id", uuid.UUID, "Filter adjustments by consumable UUID."
            ),
            _query_param("location_id", uuid.UUID, "Filter adjustments by store UUID."),
            _query_param("reason_code", str, "Filter adjustments by reason code."),
            _query_param("search", str, "Search SKU, store code, or reason note."),
        ],
        responses={200: StockAdjustmentSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "page",
                "page_size",
                "status",
                "consumable_id",
                "location_id",
                "reason_code",
                "search",
            },
        )
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_stock_adjustments(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            status_value=request.query_params.get("status") or None,
            consumable_id=_coerce_optional_uuid(
                request.query_params.get("consumable_id"), param_name="consumable_id"
            ),
            location_id=_coerce_optional_uuid(
                request.query_params.get("location_id"), param_name="location_id"
            ),
            reason_code=request.query_params.get("reason_code") or None,
            search=str(request.query_params.get("search") or ""),
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        ctx = build_stock_adjustment_context(tenant_id=tenant_id, adjustments=items)
        serialized = StockAdjustmentSerializer(items, many=True, context=ctx).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="Idempotency-Key",
                type=str,
                location=OpenApiParameter.HEADER,
                required=True,
                description=(
                    "Mandatory key preventing duplicate adjustment requests on retry."
                ),
            )
        ],
        request=StockAdjustmentCreateSerializer,
        responses={
            201: StockAdjustmentSerializer,
            400: OpenApiResponse(
                description="Missing or invalid Idempotency-Key or adjustment payload"
            ),
            409: OpenApiResponse(description="Conflicting state transition"),
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError(
                "Active membership required to request a stock adjustment."
            )
        serializer = StockAdjustmentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        scope = _scope_obj(request)
        ip_addr = extract_client_ip(request._request)
        ua = _ua(request)

        def _execute() -> tuple[int, dict[str, Any]]:
            adj = request_stock_adjustment(
                tenant_id=tenant_id,
                consumable_id=data["consumable_id"],
                location_id=data["location_id"],
                adjustment_quantity=data["adjustment_quantity"],
                reason_code=str(data.get("reason_code") or "AUDIT_VARIANCE"),
                justification=str(data["justification"]),
                scope=scope,
                actor_user_id=user_id,
                actor_membership_id=member_id,
                ip_address=ip_addr,
                user_agent=ua,
            )
            ctx = build_stock_adjustment_context(tenant_id=tenant_id, adjustments=[adj])
            return 201, cast(
                dict[str, Any], StockAdjustmentSerializer(adj, context=ctx).data
            )

        return _execute_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST:/api/v1/labops/stock-adjustments/",
            request_payload={
                "consumable_id": str(data["consumable_id"]),
                "location_id": str(data["location_id"]),
                "adjustment_quantity": f"{Decimal(data['adjustment_quantity']):.3f}",
                "reason_code": (
                    str(data.get("reason_code") or "AUDIT_VARIANCE").strip().upper()
                ),
                "justification": str(data["justification"]).strip(),
            },
            handler=_execute,
        )


class StockAdjustmentDetailView(TenantBoundAPIView):
    """Retrieve a single scoped StockAdjustment request."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(read=("labops.inventory.view",)),
    ]
    serializer_class = StockAdjustmentSerializer

    @extend_schema(responses={200: StockAdjustmentSerializer})
    def get(self, request: Request, adjustment_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        adj = get_stock_adjustment_for_scope(
            tenant_id=tenant_id,
            adjustment_id=adjustment_id,
            scope=_scope_obj(request),
        )
        ctx = build_stock_adjustment_context(tenant_id=tenant_id, adjustments=[adj])
        return Response(StockAdjustmentSerializer(adj, context=ctx).data, status=200)


class StockAdjustmentDecideView(TenantBoundAPIView):
    """Approve or reject a PENDING adjustment (labops.inventory.adjust only)."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=("labops.inventory.adjust",)),
    ]
    serializer_class = StockAdjustmentDecideSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="Idempotency-Key",
                type=str,
                location=OpenApiParameter.HEADER,
                required=True,
                description=(
                    "Mandatory key preventing duplicate adjustment approval/rejection "
                    "decisions on retry."
                ),
            )
        ],
        request=StockAdjustmentDecideSerializer,
        responses={
            200: StockAdjustmentSerializer,
            400: OpenApiResponse(
                description="Missing or invalid Idempotency-Key or decision payload"
            ),
            403: OpenApiResponse(
                description=(
                    "Requires labops.inventory.adjust, in-scope location, "
                    "and distinct approver (maker-checker)"
                )
            ),
            409: OpenApiResponse(description="Insufficient stock or already decided"),
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request, adjustment_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError(
                "Active membership required to decide a stock adjustment."
            )
        serializer = StockAdjustmentDecideSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        scope = _scope_obj(request)
        ip_addr = extract_client_ip(request._request)
        ua = _ua(request)

        def _execute() -> tuple[int, dict[str, Any]]:
            res = decide_stock_adjustment(
                tenant_id=tenant_id,
                adjustment_id=adjustment_id,
                decision=str(data["decision"]),
                review_note=str(data.get("review_note") or ""),
                scope=scope,
                actor_user_id=user_id,
                actor_membership_id=member_id,
                ip_address=ip_addr,
                user_agent=ua,
            )
            ctx = build_stock_adjustment_context(
                tenant_id=tenant_id, adjustments=[res.adjustment]
            )
            return 200, cast(
                dict[str, Any],
                StockAdjustmentSerializer(res.adjustment, context=ctx).data,
            )

        return _execute_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST:/api/v1/labops/stock-adjustments/{id}/decide/",
            request_payload={
                "adjustment_id": str(adjustment_id),
                "decision": str(data["decision"]).strip().upper(),
                "review_note": str(data.get("review_note") or "").strip(),
            },
            handler=_execute,
        )


class PurchaseRecordListCreateView(TenantBoundAPIView):
    """List scoped purchase records or record consumable/equipment purchases."""

    serializer_class = PurchaseRecordSerializer
    pagination_class = LabOpsPagination

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=_PURCHASE_READ_PERMS)(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=("labops.suppliers.manage",))(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "supplier_id", uuid.UUID, "Filter purchases by supplier UUID."
            ),
            _query_param(
                "consumable_id", uuid.UUID, "Filter purchases by consumable UUID."
            ),
            _query_param("asset_id", uuid.UUID, "Filter purchases by asset UUID."),
            _query_param("campus_id", uuid.UUID, "Filter purchases by campus UUID."),
            _query_param(
                "department_id", uuid.UUID, "Filter purchases by department UUID."
            ),
            _query_param(
                "item_kind", str, "Filter by item kind (CONSUMABLE or ASSET)."
            ),
            _query_param(
                "date_from", date, "Include purchases on or after YYYY-MM-DD."
            ),
            _query_param("date_to", date, "Include purchases on or before YYYY-MM-DD."),
            _query_param(
                "search",
                str,
                "Search invoice reference, supplier name, SKU, or asset code.",
            ),
        ],
        responses={200: PurchaseRecordSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "page",
                "page_size",
                "supplier_id",
                "consumable_id",
                "asset_id",
                "campus_id",
                "department_id",
                "item_kind",
                "date_from",
                "date_to",
                "search",
            },
        )
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_purchase_records(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            supplier_id=_coerce_optional_uuid(
                request.query_params.get("supplier_id"), param_name="supplier_id"
            ),
            consumable_id=_coerce_optional_uuid(
                request.query_params.get("consumable_id"), param_name="consumable_id"
            ),
            asset_id=_coerce_optional_uuid(
                request.query_params.get("asset_id"), param_name="asset_id"
            ),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            item_kind=request.query_params.get("item_kind") or None,
            date_from=_coerce_optional_date(
                request.query_params.get("date_from"), param_name="date_from"
            ),
            date_to=_coerce_optional_date(
                request.query_params.get("date_to"), param_name="date_to"
            ),
            search=str(request.query_params.get("search") or ""),
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        ctx = build_purchase_record_context(tenant_id=tenant_id, purchases=items)
        serialized = PurchaseRecordSerializer(items, many=True, context=ctx).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="Idempotency-Key",
                type=str,
                location=OpenApiParameter.HEADER,
                required=True,
                description=(
                    "Mandatory key preventing duplicate purchase records on retry."
                ),
            )
        ],
        request=PurchaseRecordCreateSerializer,
        responses={
            201: PurchaseRecordSerializer,
            400: OpenApiResponse(
                description="Missing or invalid Idempotency-Key or purchase payload"
            ),
            409: OpenApiResponse(
                description="Reused invoice file or insufficient store stock"
            ),
            422: OpenApiResponse(description="Idempotency-Key payload mismatch"),
        },
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError(
                "Active membership required to create a purchase record."
            )
        serializer = PurchaseRecordCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        scope = _scope_obj(request)
        ip_addr = extract_client_ip(request._request)
        ua = _ua(request)

        def _execute() -> tuple[int, dict[str, Any]]:
            res = create_purchase_record(
                tenant_id=tenant_id,
                supplier_id=data["supplier_id"],
                consumable_id=data.get("consumable_id"),
                asset_id=data.get("asset_id"),
                location_id=data.get("location_id"),
                invoice_reference=str(data.get("invoice_reference") or ""),
                purchase_date=data["purchase_date"],
                quantity=data.get("quantity", Decimal("1.000")),
                total_cost_paise=data["total_cost_paise"],
                invoice_file_id=data.get("invoice_file_id"),
                scope=scope,
                actor_user_id=user_id,
                actor_membership_id=member_id,
                ip_address=ip_addr,
                user_agent=ua,
            )
            ctx = build_purchase_record_context(
                tenant_id=tenant_id, purchases=[res.purchase]
            )
            return 201, cast(
                dict[str, Any],
                PurchaseRecordSerializer(res.purchase, context=ctx).data,
            )

        return _execute_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST:/api/v1/labops/purchase-records/",
            request_payload={
                "supplier_id": str(data["supplier_id"]),
                "consumable_id": (
                    str(data["consumable_id"]) if data.get("consumable_id") else None
                ),
                "asset_id": str(data["asset_id"]) if data.get("asset_id") else None,
                "location_id": (
                    str(data["location_id"]) if data.get("location_id") else None
                ),
                "invoice_reference": str(data.get("invoice_reference") or "").strip(),
                "purchase_date": data["purchase_date"].isoformat(),
                "quantity": f"{Decimal(data.get('quantity', Decimal('1.000'))):.3f}",
                "total_cost_paise": int(data["total_cost_paise"]),
                "invoice_file_id": (
                    str(data["invoice_file_id"])
                    if data.get("invoice_file_id")
                    else None
                ),
            },
            handler=_execute,
        )


class PurchaseRecordDetailView(TenantBoundAPIView):
    """Retrieve a single scoped PurchaseRecord."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(read=_PURCHASE_READ_PERMS),
    ]
    serializer_class = PurchaseRecordSerializer

    @extend_schema(responses={200: PurchaseRecordSerializer})
    def get(self, request: Request, purchase_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        purchase = get_purchase_record_for_scope(
            tenant_id=tenant_id,
            purchase_id=purchase_id,
            scope=_scope_obj(request),
        )
        ctx = build_purchase_record_context(tenant_id=tenant_id, purchases=[purchase])
        return Response(
            PurchaseRecordSerializer(purchase, context=ctx).data, status=200
        )


class PurchaseInvoiceUploadUrlView(TenantBoundAPIView):
    """Issue a scoped presigned upload URL for a purchase bill PDF/image."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=("labops.suppliers.manage",)),
    ]
    serializer_class = PurchaseInvoiceUploadUrlRequestSerializer

    @extend_schema(
        request=PurchaseInvoiceUploadUrlRequestSerializer,
        responses={201: AssetDocumentUploadUrlResponseSerializer},
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError("Active membership required for upload.")
        enforce_rate_limit(
            scope="labops_purchase_inv_presign",
            identifier=f"{tenant_id}:{user_id}",
            max_attempts=30,
            window_seconds=60,
        )
        serializer = PurchaseInvoiceUploadUrlRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        res = create_purchase_invoice_upload_url(
            tenant_id=tenant_id,
            original_filename=str(data["original_filename"]),
            mime_type=str(data["mime_type"]),
            size_bytes=int(data["size_bytes"]),
            scope=_scope_obj(request),
            uploaded_by_membership_id=member_id,
            actor_user_id=user_id,
            purchase_id=data.get("purchase_id"),
            caller_permissions=_rbac(request).permissions,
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


class PurchaseInvoiceAttachView(TenantBoundAPIView):
    """Attach a confirmed private bill FileRecord to a PurchaseRecord."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=("labops.suppliers.manage",)),
    ]
    serializer_class = PurchaseInvoiceAttachSerializer

    @extend_schema(
        request=PurchaseInvoiceAttachSerializer,
        responses={
            200: PurchaseRecordSerializer,
            409: OpenApiResponse(
                description="Invoice file already attached or invalid file state"
            ),
        },
    )
    def post(self, request: Request, purchase_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError(
                "Active membership required to attach a purchase invoice."
            )
        serializer = PurchaseInvoiceAttachSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        purchase = attach_purchase_invoice(
            tenant_id=tenant_id,
            purchase_id=purchase_id,
            file_record_id=serializer.validated_data["file_record_id"],
            scope=_scope_obj(request),
            actor_user_id=user_id,
            actor_membership_id=member_id,
            ip_address=extract_client_ip(request._request),
            user_agent=_ua(request),
        )
        ctx = build_purchase_record_context(tenant_id=tenant_id, purchases=[purchase])
        return Response(
            PurchaseRecordSerializer(purchase, context=ctx).data, status=200
        )


class PurchaseInvoiceDownloadUrlView(TenantBoundAPIView):
    """Issue a short-lived download URL for a PurchaseRecord invoice PDF/file."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(read=_PURCHASE_READ_PERMS),
    ]
    serializer_class = PurchaseInvoiceDownloadUrlResponseSerializer

    @extend_schema(responses={200: PurchaseInvoiceDownloadUrlResponseSerializer})
    def get(self, request: Request, purchase_id: uuid.UUID) -> Response:
        tenant_id, user_id, _ = _ctx_ids(request)
        enforce_rate_limit(
            scope="labops_purchase_inv_download",
            identifier=f"{tenant_id}:{user_id}",
            max_attempts=60,
            window_seconds=60,
        )
        res = create_purchase_invoice_download_url(
            tenant_id=tenant_id,
            purchase_id=purchase_id,
            scope=_scope_obj(request),
            caller_permissions=_caller_permissions(request),
            expires_in=_parse_download_ttl(request),
        )
        return Response(
            {
                "purchase_id": str(res.purchase.id),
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
# M4.6 Bookings & Bulk Asset Imports Views
# ---------------------------------------------------------------------------


def _booking_read_perms() -> tuple[str, ...]:
    base = (
        "labops.bookings.request",
        "labops.bookings.approve",
        "labops.laboratories.view",
        "labops.assets.view",
    )
    if bool(getattr(settings, "LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS", False)):
        return ("labops.bookings.view", *base)
    return base


def _bookable_asset_read_perms() -> tuple[str, ...]:
    base = (
        "labops.bookings.request",
        "labops.bookings.approve",
        "labops.assets.view",
    )
    if bool(getattr(settings, "LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS", False)):
        return ("labops.bookings.view", *base)
    return base


def _booking_work_perms() -> tuple[str, ...]:
    return ("labops.bookings.approve", "labops.bookings.request")


def _import_read_perms() -> tuple[str, ...]:
    return ("labops.assets.import",)


def _caller_perm_codes(request: Request) -> frozenset[str]:
    evaluated = _rbac_obj(request)
    if evaluated is None:
        return frozenset()
    return frozenset(evaluated.permissions)


def _coerce_optional_datetime(
    raw_value: str | None, *, param_name: str
) -> datetime | None:
    if raw_value is None or raw_value.strip() == "":
        return None
    parsed = parse_datetime(raw_value.strip())
    if parsed is None:
        raise ValidationDomainError(f"{param_name} must be a valid ISO-8601 datetime.")
    return parsed


def _serialize_booking_single(
    *,
    tenant_id: uuid.UUID,
    booking: Any,
    existing_conflict_count: int = 0,
) -> dict[str, Any]:
    ctx = build_booking_context(tenant_id=tenant_id, bookings=[booking])
    ctx["existing_conflict_counts"] = {booking.id: existing_conflict_count}
    return dict(BookingSerializer(booking, context=ctx).data)


def _serialize_import_job_single(
    *,
    tenant_id: uuid.UUID,
    job: Any,
) -> dict[str, Any]:
    ctx = build_import_job_context(tenant_id=tenant_id, jobs=[job])
    return dict(ImportJobSerializer(job, context=ctx).data)


def _run_idempotent_post(
    *,
    request: Request,
    tenant_id: uuid.UUID,
    endpoint: str,
    request_payload: dict[str, Any],
    handler: Any,
) -> Response:
    idem_key = str(request.headers.get("Idempotency-Key", "") or "").strip()
    if idem_key:
        status_code, body, replayed = execute_idempotent_operation(
            tenant_id=tenant_id,
            endpoint=endpoint,
            idempotency_key=idem_key,
            request_payload=request_payload,
            handler=handler,
        )
        resp = Response(body, status=status_code)
        if replayed:
            resp["X-Idempotent-Replay"] = "true"
        return resp
    status_code, body = handler()
    return Response(body, status=status_code)


class BookingListCreateView(TenantBoundAPIView):
    """List scoped bookings or request a new laboratory/equipment reservation."""

    pagination_class = LabOpsPagination
    serializer_class = BookingSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=_booking_read_perms())(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=("labops.bookings.request",))(),
        ]

    @extend_schema(responses={200: BookingSerializer(many=True)})
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_bookings(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            resource_type=request.query_params.get("resource_type") or None,
            status=request.query_params.get("status") or None,
            laboratory_id=_coerce_optional_uuid(
                request.query_params.get("laboratory_id"), param_name="laboratory_id"
            ),
            asset_id=_coerce_optional_uuid(
                request.query_params.get("asset_id"), param_name="asset_id"
            ),
            research_project_id=_coerce_optional_uuid(
                request.query_params.get("research_project_id"),
                param_name="research_project_id",
            ),
            requested_by_membership_id=_coerce_optional_uuid(
                request.query_params.get("requested_by_membership_id"),
                param_name="requested_by_membership_id",
            ),
            starts_after=_coerce_optional_datetime(
                request.query_params.get("starts_after"), param_name="starts_after"
            ),
            ends_before=_coerce_optional_datetime(
                request.query_params.get("ends_before"), param_name="ends_before"
            ),
            impact_flagged=_coerce_optional_bool(
                request.query_params.get("impact_flagged"), param_name="impact_flagged"
            ),
            search=str(request.query_params.get("search") or ""),
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        ctx = build_booking_context(tenant_id=tenant_id, bookings=items)
        serialized = BookingSerializer(items, many=True, context=ctx).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        request=BookingRequestCreateSerializer,
        responses={201: BookingSerializer},
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError(
                "An active institutional membership is required."
            )
        serializer = BookingRequestCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        client_ip = extract_client_ip(request._request)
        ua = _ua(request)

        def _execute() -> tuple[int, dict[str, Any]]:
            res = request_booking(
                tenant_id=tenant_id,
                resource_type=str(data["resource_type"]),
                laboratory_id=data.get("laboratory_id"),
                asset_id=data.get("asset_id"),
                starts_at=data["starts_at"],
                ends_at=data["ends_at"],
                purpose=str(data["purpose"]),
                research_project_id=data.get("research_project_id"),
                scope=_scope_obj(request),
                actor_user_id=user_id,
                actor_membership_id=member_id,
                ip_address=client_ip,
                user_agent=ua,
            )
            return 201, _serialize_booking_single(
                tenant_id=tenant_id,
                booking=res.booking,
                existing_conflict_count=res.existing_conflict_count,
            )

        payload = {
            "resource_type": str(data["resource_type"]),
            "laboratory_id": (
                str(data["laboratory_id"]) if data.get("laboratory_id") else None
            ),
            "asset_id": str(data["asset_id"]) if data.get("asset_id") else None,
            "research_project_id": (
                str(data["research_project_id"])
                if data.get("research_project_id")
                else None
            ),
            "starts_at": data["starts_at"].isoformat(),
            "ends_at": data["ends_at"].isoformat(),
            "purpose": str(data["purpose"]).strip(),
        }
        return _run_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST:/api/v1/labops/bookings/",
            request_payload=payload,
            handler=_execute,
        )


class BookingAvailabilityView(TenantBoundAPIView):
    """Preview time slot availability including FOLLOW_LAB_LOCK parent rules."""

    serializer_class = BookingAvailabilityRequestSerializer

    def get_permissions(self) -> list[Any]:
        perms = _booking_read_perms()
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(read=perms, write=perms)(),
        ]

    def _run_check(self, request: Request, raw_data: Any) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        serializer = BookingAvailabilityRequestSerializer(data=raw_data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        result = check_booking_availability(
            tenant_id=tenant_id,
            resource_type=str(data["resource_type"]),
            laboratory_id=data.get("laboratory_id"),
            asset_id=data.get("asset_id"),
            starts_at=data["starts_at"],
            ends_at=data["ends_at"],
            scope=_scope_obj(request),
            exclude_booking_id=data.get("exclude_booking_id"),
            research_project_id=data.get("research_project_id"),
        )
        out = {
            "available": result.available,
            "resource_bookable": result.resource_bookable,
            "follow_lab_lock_active": result.follow_lab_lock_active,
            "resource_type": result.resource_type,
            "laboratory_id": result.laboratory_id,
            "asset_id": result.asset_id,
            "reason": result.reason,
            "blocking_conflict_count": len(result.conflicts),
            "conflicts": [
                {
                    "booking_id": c.booking_id,
                    "resource_type": c.resource_type,
                    "laboratory_id": c.laboratory_id,
                    "asset_id": c.asset_id,
                    "starts_at": c.starts_at,
                    "ends_at": c.ends_at,
                    "status": c.status,
                    "conflict_source": c.conflict_source,
                }
                for c in result.conflicts
            ],
        }
        return Response(
            BookingAvailabilityResponseSerializer(out).data,
            status=200,
        )

    @extend_schema(
        parameters=[
            OpenApiParameter(name="resource_type", required=True, type=str),
            OpenApiParameter(name="laboratory_id", required=False, type=str),
            OpenApiParameter(name="asset_id", required=False, type=str),
            OpenApiParameter(name="research_project_id", required=False, type=str),
            OpenApiParameter(name="starts_at", required=True, type=str),
            OpenApiParameter(name="ends_at", required=True, type=str),
            OpenApiParameter(name="exclude_booking_id", required=False, type=str),
        ],
        responses={200: BookingAvailabilityResponseSerializer},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "resource_type",
                "laboratory_id",
                "asset_id",
                "research_project_id",
                "starts_at",
                "ends_at",
                "exclude_booking_id",
            },
        )
        params: dict[str, Any] = {
            "resource_type": request.query_params.get("resource_type"),
            "starts_at": request.query_params.get("starts_at"),
            "ends_at": request.query_params.get("ends_at"),
        }
        if request.query_params.get("laboratory_id"):
            params["laboratory_id"] = request.query_params.get("laboratory_id")
        if request.query_params.get("asset_id"):
            params["asset_id"] = request.query_params.get("asset_id")
        if request.query_params.get("research_project_id"):
            params["research_project_id"] = request.query_params.get(
                "research_project_id"
            )
        if request.query_params.get("exclude_booking_id"):
            params["exclude_booking_id"] = request.query_params.get(
                "exclude_booking_id"
            )
        return self._run_check(request, params)

    @extend_schema(
        request=BookingAvailabilityRequestSerializer,
        responses={200: BookingAvailabilityResponseSerializer},
    )
    def post(self, request: Request) -> Response:
        return self._run_check(request, request.data)


class BookableAssetListView(TenantBoundAPIView):
    """Paginated selector returning bookable assets for booking dialogs."""

    pagination_class = LabOpsPagination
    serializer_class = BookableAssetOptionSerializer

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(read=_bookable_asset_read_perms())(),
        ]

    @extend_schema(
        parameters=[
            _query_param(
                "search",
                str,
                "Search assets by asset_code, name, serial_number, or model_number.",
            ),
            _query_param("campus_id", uuid.UUID, "Filter assets by campus UUID."),
            _query_param(
                "laboratory_id", uuid.UUID, "Filter assets by laboratory UUID."
            ),
            _query_param(
                "research_project_id",
                uuid.UUID,
                (
                    "Optional active ResearchProject UUID authorizing campus-scoped "
                    "bookable asset selection."
                ),
            ),
        ],
        responses={200: BookableAssetOptionSerializer(many=True)},
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "search",
                "campus_id",
                "laboratory_id",
                "research_project_id",
                "page",
                "page_size",
            },
        )
        tenant_id, _, _ = _ctx_ids(request)
        qs = list_bookable_assets_for_booking_selector(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            laboratory_id=_coerce_optional_uuid(
                request.query_params.get("laboratory_id"), param_name="laboratory_id"
            ),
            research_project_id=_coerce_optional_uuid(
                request.query_params.get("research_project_id"),
                param_name="research_project_id",
            ),
            search=str(request.query_params.get("search") or ""),
        )
        page = self.paginate_queryset(qs)
        items = list(page) if page is not None else list(qs)
        ctx = build_bookable_asset_context(tenant_id=tenant_id, assets=items)
        serialized = BookableAssetOptionSerializer(
            items, many=True, context=ctx
        ).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)


class BookingDetailView(TenantBoundAPIView):
    """Retrieve a single scoped booking with immutable approval & audit timeline."""

    serializer_class = BookingSerializer

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(read=_booking_read_perms())(),
        ]

    @extend_schema(responses={200: BookingSerializer})
    def get(self, request: Request, booking_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        booking = get_booking_for_scope(
            tenant_id=tenant_id,
            booking_id=coerce_uuid(booking_id),
            scope=_scope_obj(request),
        )
        return Response(
            _serialize_booking_single(tenant_id=tenant_id, booking=booking),
            status=200,
        )


class BookingApproveView(TenantBoundAPIView):
    """Approve PENDING booking under deterministic Lab -> Asset -> Booking lock."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=("labops.bookings.approve",)),
    ]
    serializer_class = BookingDecisionSerializer

    @extend_schema(
        request=BookingDecisionSerializer,
        responses={200: BookingSerializer},
    )
    def post(self, request: Request, booking_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError(
                "An active institutional membership is required."
            )
        serializer = BookingDecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        b_id = coerce_uuid(booking_id)
        client_ip = extract_client_ip(request._request)
        ua = _ua(request)

        def _execute() -> tuple[int, dict[str, Any]]:
            res = approve_booking(
                tenant_id=tenant_id,
                booking_id=b_id,
                remarks=str(data.get("remarks") or ""),
                expected_updated_at=data.get("expected_updated_at"),
                scope=_scope_obj(request),
                actor_user_id=user_id,
                actor_membership_id=member_id,
                ip_address=client_ip,
                user_agent=ua,
            )
            return 200, _serialize_booking_single(
                tenant_id=tenant_id, booking=res.booking
            )

        return _run_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST:/api/v1/labops/bookings/{id}/approve/",
            request_payload={
                "booking_id": str(b_id),
                "remarks": str(data.get("remarks") or "").strip(),
            },
            handler=_execute,
        )


class BookingRejectView(TenantBoundAPIView):
    """Reject a PENDING booking with mandatory remarks & immutable audit history."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=("labops.bookings.approve",)),
    ]
    serializer_class = BookingDecisionSerializer

    @extend_schema(
        request=BookingDecisionSerializer,
        responses={200: BookingSerializer},
    )
    def post(self, request: Request, booking_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError(
                "An active institutional membership is required."
            )
        serializer = BookingDecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        b_id = coerce_uuid(booking_id)
        client_ip = extract_client_ip(request._request)
        ua = _ua(request)

        def _execute() -> tuple[int, dict[str, Any]]:
            res = reject_booking(
                tenant_id=tenant_id,
                booking_id=b_id,
                remarks=str(data.get("remarks") or ""),
                expected_updated_at=data.get("expected_updated_at"),
                scope=_scope_obj(request),
                actor_user_id=user_id,
                actor_membership_id=member_id,
                ip_address=client_ip,
                user_agent=ua,
            )
            return 200, _serialize_booking_single(
                tenant_id=tenant_id, booking=res.booking
            )

        return _run_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST:/api/v1/labops/bookings/{id}/reject/",
            request_payload={
                "booking_id": str(b_id),
                "remarks": str(data.get("remarks") or "").strip(),
            },
            handler=_execute,
        )


class BookingCancelView(TenantBoundAPIView):
    """Cancel own PENDING/APPROVED booking (or manager override cancellation)."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=_booking_work_perms()),
    ]
    serializer_class = BookingCancelSerializer

    @extend_schema(
        request=BookingCancelSerializer,
        responses={200: BookingSerializer},
    )
    def post(self, request: Request, booking_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError(
                "An active institutional membership is required."
            )
        serializer = BookingCancelSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        b_id = coerce_uuid(booking_id)
        clean_remarks = str(data.get("remarks") or data.get("reason") or "").strip()
        client_ip = extract_client_ip(request._request)
        ua = _ua(request)

        def _execute() -> tuple[int, dict[str, Any]]:
            res = cancel_booking(
                tenant_id=tenant_id,
                booking_id=b_id,
                remarks=clean_remarks,
                expected_updated_at=data.get("expected_updated_at"),
                scope=_scope_obj(request),
                caller_permissions=_caller_perm_codes(request),
                actor_user_id=user_id,
                actor_membership_id=member_id,
                ip_address=client_ip,
                user_agent=ua,
            )
            return 200, _serialize_booking_single(
                tenant_id=tenant_id, booking=res.booking
            )

        return _run_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST:/api/v1/labops/bookings/{id}/cancel/",
            request_payload={"booking_id": str(b_id), "remarks": clean_remarks},
            handler=_execute,
        )


class BookingCheckInView(TenantBoundAPIView):
    """Check into an APPROVED booking before or during the scheduled window."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=_booking_work_perms()),
    ]
    serializer_class = BookingLifecycleSerializer

    @extend_schema(
        request=BookingLifecycleSerializer,
        responses={200: BookingSerializer},
    )
    def post(self, request: Request, booking_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError(
                "An active institutional membership is required."
            )
        serializer = BookingLifecycleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        b_id = coerce_uuid(booking_id)
        client_ip = extract_client_ip(request._request)
        ua = _ua(request)

        def _execute() -> tuple[int, dict[str, Any]]:
            res = check_in_booking(
                tenant_id=tenant_id,
                booking_id=b_id,
                remarks=str(data.get("remarks") or ""),
                expected_updated_at=data.get("expected_updated_at"),
                scope=_scope_obj(request),
                caller_permissions=_caller_perm_codes(request),
                actor_user_id=user_id,
                actor_membership_id=member_id,
                ip_address=client_ip,
                user_agent=ua,
            )
            return 200, _serialize_booking_single(
                tenant_id=tenant_id, booking=res.booking
            )

        return _run_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST:/api/v1/labops/bookings/{id}/check-in/",
            request_payload={
                "booking_id": str(b_id),
                "remarks": str(data.get("remarks") or "").strip(),
            },
            handler=_execute,
        )


class BookingCompleteView(TenantBoundAPIView):
    """Complete a CHECKED_IN booking & release future overlap constraints."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=_booking_work_perms()),
    ]
    serializer_class = BookingLifecycleSerializer

    @extend_schema(
        request=BookingLifecycleSerializer,
        responses={200: BookingSerializer},
    )
    def post(self, request: Request, booking_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError(
                "An active institutional membership is required."
            )
        serializer = BookingLifecycleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        b_id = coerce_uuid(booking_id)
        client_ip = extract_client_ip(request._request)
        ua = _ua(request)

        def _execute() -> tuple[int, dict[str, Any]]:
            res = complete_booking(
                tenant_id=tenant_id,
                booking_id=b_id,
                remarks=str(data.get("remarks") or ""),
                expected_updated_at=data.get("expected_updated_at"),
                scope=_scope_obj(request),
                caller_permissions=_caller_perm_codes(request),
                actor_user_id=user_id,
                actor_membership_id=member_id,
                ip_address=client_ip,
                user_agent=ua,
            )
            return 200, _serialize_booking_single(
                tenant_id=tenant_id, booking=res.booking
            )

        return _run_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST:/api/v1/labops/bookings/{id}/complete/",
            request_payload={
                "booking_id": str(b_id),
                "remarks": str(data.get("remarks") or "").strip(),
            },
            handler=_execute,
        )


class AssetImportTemplateDownloadView(TenantBoundAPIView):
    """Download formula-safe starter CSV or XLSX template for bulk asset import."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(read=("labops.assets.import",)),
    ]

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="file_format",
                description="Template format ('csv' or 'xlsx')",
                required=False,
                type=str,
            )
        ],
        responses={200: OpenApiTypes.BINARY},
    )
    def get(self, request: Request) -> HttpResponse:
        file_format = str(request.query_params.get("file_format") or "csv")
        payload, content_type, filename = generate_asset_import_template(
            file_format=file_format
        )
        response = HttpResponse(payload, content_type=content_type, status=200)
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        response["X-Content-Type-Options"] = "nosniff"
        return response


class AssetImportUploadUrlView(TenantBoundAPIView):
    """Issue private presigned S3 upload URL for CSV/XLSX bulk asset sheets."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=("labops.assets.import",)),
    ]
    serializer_class = AssetImportUploadUrlRequestSerializer

    @extend_schema(
        request=AssetImportUploadUrlRequestSerializer,
        responses={201: AssetDocumentUploadUrlResponseSerializer},
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError(
                "An active institutional membership is required."
            )
        client_ip = extract_client_ip(request._request)
        enforce_rate_limit(
            scope="labops_asset_import",
            identifier=f"{tenant_id}:{member_id}:{client_ip}",
            max_attempts=20,
            window_seconds=60,
        )
        serializer = AssetImportUploadUrlRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        res = create_asset_import_upload_url(
            tenant_id=tenant_id,
            original_filename=str(data["original_filename"]),
            mime_type=str(data["mime_type"]),
            size_bytes=int(data["size_bytes"]),
            uploaded_by_membership_id=member_id,
            scope=_scope_obj(request),
            actor_user_id=user_id,
            caller_permissions=_caller_perm_codes(request),
            ip_address=client_ip,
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


class AssetImportJobListCreateView(TenantBoundAPIView):
    """List scoped bulk asset import jobs or create & validate a new import job."""

    pagination_class = LabOpsPagination
    serializer_class = ImportJobSerializer

    def get_permissions(self) -> list[Any]:
        if self.request.method == "GET":
            return [
                SubscriptionActiveWriteRequired(),
                require_tenant_permissions(read=_import_read_perms())(),
            ]
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(write=("labops.assets.import",))(),
        ]

    @extend_schema(responses={200: ImportJobSerializer(many=True)})
    def get(self, request: Request) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        jobs = list_import_jobs(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            import_type=request.query_params.get("import_type") or None,
            status=request.query_params.get("status") or None,
        )
        page = self.paginate_queryset(jobs)
        items = list(page) if page is not None else jobs
        ctx = build_import_job_context(tenant_id=tenant_id, jobs=items)
        serialized = ImportJobSerializer(items, many=True, context=ctx).data
        if page is not None:
            return self.get_paginated_response(serialized)
        return Response({"results": serialized}, status=200)

    @extend_schema(
        request=ImportJobCreateSerializer,
        responses={201: ImportJobSerializer, 202: ImportJobSerializer},
    )
    def post(self, request: Request) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError(
                "An active institutional membership is required."
            )
        client_ip = extract_client_ip(request._request)
        enforce_rate_limit(
            scope="labops_asset_import",
            identifier=f"{tenant_id}:{member_id}:{client_ip}",
            max_attempts=20,
            window_seconds=60,
        )
        serializer = ImportJobCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        run_async = bool(data.get("run_async", False))
        ua = _ua(request)

        def _execute() -> tuple[int, dict[str, Any]]:
            job = create_import_job(
                tenant_id=tenant_id,
                import_type=str(data.get("import_type") or "ASSETS"),
                source_file_id=data["source_file_id"],
                column_mapping=data.get("column_mapping"),
                scope=_scope_obj(request),
                actor_user_id=user_id,
                actor_membership_id=member_id,
                run_async=run_async,
                ip_address=client_ip,
                user_agent=ua,
            )
            return (
                202 if run_async else 201,
                _serialize_import_job_single(tenant_id=tenant_id, job=job),
            )

        return _run_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST:/api/v1/labops/assets/imports/",
            request_payload={
                "source_file_id": str(data["source_file_id"]),
                "import_type": str(data.get("import_type") or "ASSETS").upper(),
                "column_mapping": data.get("column_mapping") or {},
                "run_async": run_async,
            },
            handler=_execute,
        )


class AssetImportJobDetailView(TenantBoundAPIView):
    """Retrieve validation preview, column mapping, quota check & row errors."""

    serializer_class = ImportJobSerializer

    def get_permissions(self) -> list[Any]:
        return [
            SubscriptionActiveWriteRequired(),
            require_tenant_permissions(read=_import_read_perms())(),
        ]

    @extend_schema(responses={200: ImportJobSerializer})
    def get(self, request: Request, job_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        job = get_import_job_for_scope(
            tenant_id=tenant_id,
            job_id=coerce_uuid(job_id),
            scope=_scope_obj(request),
        )
        return Response(
            _serialize_import_job_single(tenant_id=tenant_id, job=job),
            status=200,
        )


class AssetImportJobValidateView(TenantBoundAPIView):
    """Re-validate an ImportJob after adjusting spreadsheet column mappings."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=("labops.assets.import",)),
    ]
    serializer_class = ImportJobValidateSerializer

    @extend_schema(
        request=ImportJobValidateSerializer,
        responses={200: ImportJobSerializer},
    )
    def post(self, request: Request, job_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        serializer = ImportJobValidateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        job = validate_import_job(
            tenant_id=tenant_id,
            job_id=coerce_uuid(job_id),
            column_mapping=data.get("column_mapping"),
            scope=_scope_obj(request),
        )
        return Response(
            _serialize_import_job_single(tenant_id=tenant_id, job=job),
            status=200,
        )


class AssetImportJobConfirmView(TenantBoundAPIView):
    """Confirm atomic batch asset import under quota lock and duplicate guards."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=("labops.assets.import",)),
    ]
    serializer_class = ImportJobConfirmSerializer

    @extend_schema(
        request=ImportJobConfirmSerializer,
        responses={200: ImportJobSerializer, 202: ImportJobSerializer},
    )
    def post(self, request: Request, job_id: uuid.UUID) -> Response:
        tenant_id, user_id, member_id = _ctx_ids(request)
        if member_id is None:
            raise ValidationDomainError(
                "An active institutional membership is required."
            )
        serializer = ImportJobConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        j_id = coerce_uuid(job_id)
        skip_invalid = bool(data.get("skip_invalid_rows", False))
        run_async = bool(data.get("run_async", False))
        client_ip = extract_client_ip(request._request)
        ua = _ua(request)

        def _execute() -> tuple[int, dict[str, Any]]:
            job = confirm_import_job(
                tenant_id=tenant_id,
                job_id=j_id,
                skip_invalid_rows=skip_invalid,
                run_async=run_async,
                scope=_scope_obj(request),
                actor_user_id=user_id,
                actor_membership_id=member_id,
                ip_address=client_ip,
                user_agent=ua,
            )
            return (
                202 if run_async else 200,
                _serialize_import_job_single(tenant_id=tenant_id, job=job),
            )

        return _run_idempotent_post(
            request=request,
            tenant_id=tenant_id,
            endpoint="POST:/api/v1/labops/assets/imports/{id}/confirm/",
            request_payload={
                "job_id": str(j_id),
                "skip_invalid_rows": skip_invalid,
                "run_async": run_async,
            },
            handler=_execute,
        )


class AssetImportJobRetryView(TenantBoundAPIView):
    """Re-validate a FAILED or PREVIEW_READY bulk import job."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(write=("labops.assets.import",)),
    ]
    serializer_class = ImportJobValidateSerializer

    @extend_schema(
        request=ImportJobValidateSerializer,
        responses={200: ImportJobSerializer},
    )
    def post(self, request: Request, job_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        serializer = ImportJobValidateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        job = retry_import_job(
            tenant_id=tenant_id,
            job_id=coerce_uuid(job_id),
            column_mapping=data.get("column_mapping"),
            scope=_scope_obj(request),
        )
        return Response(
            _serialize_import_job_single(tenant_id=tenant_id, job=job),
            status=200,
        )


class AssetImportErrorDownloadUrlView(TenantBoundAPIView):
    """Issue short-lived download URL for the job's sanitized CSV error report."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(read=("labops.assets.import",)),
    ]
    serializer_class = ImportErrorDownloadUrlResponseSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="expires_in",
                description="Download link expiry in seconds (60-900).",
                required=False,
                type=int,
            )
        ],
        responses={200: ImportErrorDownloadUrlResponseSerializer},
    )
    def get(self, request: Request, job_id: uuid.UUID) -> Response:
        tenant_id, _, _ = _ctx_ids(request)
        res = create_asset_import_error_download_url(
            tenant_id=tenant_id,
            job_id=coerce_uuid(job_id),
            scope=_scope_obj(request),
            caller_permissions=_caller_perm_codes(request),
            expires_in=_parse_download_ttl(request),
        )
        return Response(
            {
                "import_job_id": str(res.job.id),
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
# M4.7 Basic Operational Dashboard API (AC-LAB-10, GOV-037)
# ---------------------------------------------------------------------------


class LabOpsDashboardView(TenantBoundAPIView):
    """Return scoped 11-metric LabOps operational summary (AC-LAB-10, GOV-037)."""

    permission_classes = [
        SubscriptionActiveWriteRequired,
        require_tenant_permissions(read=("analytics.dashboard.view",)),
    ]
    serializer_class = LabOpsDashboardResponseSerializer

    @extend_schema(
        parameters=[
            _query_param(
                "campus_id",
                uuid.UUID,
                "Filter metrics to a specific campus UUID within caller scope.",
            ),
            _query_param(
                "department_id",
                uuid.UUID,
                "Filter metrics to a specific department UUID within caller scope.",
            ),
            _query_param(
                "date_from",
                date,
                "Start date (YYYY-MM-DD) for utilization and maintenance spend.",
            ),
            _query_param(
                "date_to",
                date,
                "End date (YYYY-MM-DD) for utilization and maintenance spend.",
            ),
            _query_param(
                "include_retired",
                bool,
                (
                    "Include DECOMMISSIONED and DISPOSED assets in total_assets "
                    "(default false)."
                ),
            ),
        ],
        responses={
            200: LabOpsDashboardResponseSerializer,
            400: OpenApiResponse(
                description="Unsupported or malformed filter query parameter"
            ),
            401: OpenApiResponse(description="Authentication required"),
            403: OpenApiResponse(
                description="Missing analytics.dashboard.view permission or MFA gate"
            ),
        },
    )
    def get(self, request: Request) -> Response:
        _assert_supported_query_params(
            request,
            allowed={
                "campus_id",
                "department_id",
                "date_from",
                "date_to",
                "include_retired",
            },
        )
        tenant_id, _, _ = _ctx_ids(request)
        include_retired_opt = _coerce_optional_bool(
            request.query_params.get("include_retired"),
            param_name="include_retired",
        )
        summary = get_labops_dashboard_summary(
            tenant_id=tenant_id,
            scope=_scope_obj(request),
            campus_id=_coerce_optional_uuid(
                request.query_params.get("campus_id"), param_name="campus_id"
            ),
            department_id=_coerce_optional_uuid(
                request.query_params.get("department_id"), param_name="department_id"
            ),
            date_from=_coerce_optional_date(
                request.query_params.get("date_from"), param_name="date_from"
            ),
            date_to=_coerce_optional_date(
                request.query_params.get("date_to"), param_name="date_to"
            ),
            include_retired=(
                False if include_retired_opt is None else include_retired_opt
            ),
        )
        return Response(
            LabOpsDashboardResponseSerializer(asdict(summary)).data, status=200
        )
