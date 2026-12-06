"""Scoped AssetDocument upload, attachment, download & generic IDOR guard services."""

from __future__ import annotations

import posixpath
import uuid
from dataclasses import dataclass
from typing import cast

from django.db import IntegrityError, transaction
from django.db.models import Q

from apps.audit.services import AuditService
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    UnsupportedFileTypeError,
    ValidationDomainError,
)
from apps.documents.models import DocumentModule, FileRecord, FileUploadStatus
from apps.documents.services import (
    DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS,
    DocumentAuthorizationContext,
    PresignedDownloadResult,
    PresignedUploadResult,
    create_download_url,
    create_presigned_upload,
)
from apps.labops.concurrency import require_matching_tenant
from apps.labops.enums import (
    RETIRED_ASSET_STATUSES,
    AssetDocumentType,
    AssetOperationalStatus,
    MaintenanceTicketStatus,
)
from apps.labops.exceptions import DuplicateResourceError, InvalidStateTransitionError
from apps.labops.models import (
    Asset,
    AssetDocument,
    CalibrationRecord,
    ImportJob,
    InventoryLocation,
    Laboratory,
    MaintenanceAssignment,
    MaintenanceAttachment,
    MaintenanceRecord,
    MaintenanceTicket,
    PurchaseRecord,
    StockTransaction,
)
from apps.labops.selectors import (
    get_asset_for_scope,
    import_job_allowed_in_scope,
    resolve_unreceived_purchase_recorder_ids,
)
from apps.organizations.models import ScopeLevel
from apps.permissions.evaluator import ScopeResolver

_CLOSED_TICKET_ATTACHMENT_STATES: frozenset[str] = frozenset(
    {
        MaintenanceTicketStatus.CLOSED,
        MaintenanceTicketStatus.CANCELLED,
    }
)


@dataclass(frozen=True, slots=True)
class AssetDocumentDownloadResult:
    """Scoped AssetDocument metadata alongside short-lived S3 download URL."""

    document: AssetDocument
    download: PresignedDownloadResult


@dataclass(frozen=True, slots=True)
class MaintenanceAttachmentDownloadResult:
    """Scoped MaintenanceAttachment metadata with short-lived S3 download URL."""

    attachment: MaintenanceAttachment
    download: PresignedDownloadResult


@dataclass(frozen=True, slots=True)
class CalibrationCertificateDownloadResult:
    """Scoped CalibrationRecord metadata with short-lived certificate URL."""

    record: CalibrationRecord
    download: PresignedDownloadResult


@dataclass(frozen=True, slots=True)
class PurchaseInvoiceDownloadResult:
    """Scoped PurchaseRecord metadata paired with short-lived invoice download URL."""

    purchase: PurchaseRecord
    download: PresignedDownloadResult


PURCHASE_INVOICE_ALLOWED_EXTENSIONS: frozenset[str] = frozenset(
    {".pdf", ".png", ".jpg", ".jpeg", ".webp"}
)

ASSET_IMPORT_ALLOWED_EXTENSIONS: frozenset[str] = frozenset({".csv", ".xlsx"})


@dataclass(frozen=True, slots=True)
class ImportErrorReportDownloadResult:
    """Scoped ImportJob metadata paired with short-lived error CSV download URL."""

    job: ImportJob
    download: PresignedDownloadResult


def purchase_allowed_in_scope(
    *,
    tenant_id: uuid.UUID,
    purchase: PurchaseRecord,
    scope: ScopeResolver,
) -> bool:
    """Evaluate ScopeResolver against a purchase asset, store, or recorder."""
    if scope.scope_level == ScopeLevel.TENANT:
        return True
    caller_mid = scope.membership.id
    if purchase.asset_id is not None:
        asset = Asset.objects.for_tenant(tenant_id).filter(id=purchase.asset_id).first()
        if asset is None:
            return False
        if scope.scope_level == ScopeLevel.OWNED_ONLY:
            return bool(
                purchase.recorded_by_membership_id == caller_mid
                or asset.created_by_membership_id == caller_mid
            )
        return bool(scope.allows_object(asset))

    if scope.scope_level == ScopeLevel.OWNED_ONLY:
        return bool(purchase.recorded_by_membership_id == caller_mid)

    linked_loc_ids = list(
        StockTransaction.objects.for_tenant(tenant_id)
        .filter(purchase_record_id=purchase.id)
        .values_list("location_id", flat=True)
    )
    if linked_loc_ids:
        unique_loc_ids = set(linked_loc_ids)
        locs = {
            loc.id: loc
            for loc in InventoryLocation.objects.for_tenant(tenant_id)
            .filter(id__in=unique_loc_ids)
            .only("id", "campus_id", "department_id")
        }
        if len(locs) != len(unique_loc_ids):
            return False
        return all(
            scope.allows_location(
                campus_id=loc.campus_id,
                department_id=loc.department_id,
            )
            for loc in locs.values()
        )

    if purchase.recorded_by_membership_id == caller_mid:
        return True

    return (
        purchase.recorded_by_membership_id
        in resolve_unreceived_purchase_recorder_ids(tenant_id=tenant_id, scope=scope)
    )


def _ticket_allowed_in_scope(
    *,
    tenant_id: uuid.UUID,
    ticket: MaintenanceTicket,
    asset: Asset,
    scope: ScopeResolver,
) -> bool:
    if scope.scope_level != ScopeLevel.OWNED_ONLY:
        return bool(scope.allows_object(asset))
    caller_mid = scope.membership.id
    if (
        ticket.reported_by_membership_id == caller_mid
        or asset.created_by_membership_id == caller_mid
    ):
        return True
    return bool(
        MaintenanceAssignment.objects.for_tenant(tenant_id)
        .filter(
            ticket_id=ticket.id,
            technician_membership_id=caller_mid,
            is_current=True,
        )
        .exists()
    )


_PURCHASE_RESOURCE_TYPES: frozenset[str] = frozenset(
    {
        "purchase",
        "purchases",
        "purchase_record",
        "purchase_records",
        "purchase_invoice",
        "purchase_invoices",
    }
)
_PURCHASE_VIEW_PERMISSIONS: frozenset[str] = frozenset(
    {
        "labops.inventory.view",
        "labops.suppliers.manage",
    }
)
_IMPORT_RESOURCE_TYPES: frozenset[str] = frozenset(
    {
        "asset_import",
        "asset_imports",
        "import_job",
        "import_jobs",
        "import_error_report",
        "import_error_reports",
    }
)


def _extract_labops_s3_resource_type(record: FileRecord) -> str:
    parts = (getattr(record, "s3_key", "") or "").split("/")
    if len(parts) >= 4 and parts[0] == "tenants" and parts[2] == DocumentModule.LABOPS:
        return parts[3].strip().lower()
    return ""


def _assert_scope_or_trusted(
    scope: ScopeResolver | None,
    *,
    trusted_internal: bool,
    action_label: str,
) -> None:
    if scope is None and not trusted_internal:
        raise PermissionDeniedDomainError(
            f"Institutional workspace scope is required for {action_label}."
        )


def authorize_labops_document_access(auth_ctx: DocumentAuthorizationContext) -> None:
    """Enforce campus/department ScopeResolver on generic /api/v1/documents/ routes."""
    if not auth_ctx.trusted_internal:
        if auth_ctx.caller_scope is None:
            raise PermissionDeniedDomainError(
                "Institutional workspace scope is required for LabOps document access."
            )
        if auth_ctx.caller_permissions is None:
            raise PermissionDeniedDomainError(
                "Caller RBAC permissions are required for LabOps document access."
            )

    if (
        auth_ctx.write
        and auth_ctx.resource_type.lower() in _PURCHASE_RESOURCE_TYPES
        and not auth_ctx.trusted_internal
        and (
            auth_ctx.caller_permissions is None
            or "labops.suppliers.manage" not in auth_ctx.caller_permissions
        )
    ):
        raise PermissionDeniedDomainError(
            "Uploading purchase invoices requires labops.suppliers.manage permission."
        )
    if (
        auth_ctx.write
        and auth_ctx.resource_type.lower() in _IMPORT_RESOURCE_TYPES
        and not auth_ctx.trusted_internal
        and (
            auth_ctx.caller_permissions is None
            or "labops.assets.import" not in auth_ctx.caller_permissions
        )
    ):
        raise PermissionDeniedDomainError(
            "Uploading bulk asset import files requires "
            "labops.assets.import permission."
        )

    scope = cast(ScopeResolver | None, auth_ctx.caller_scope)
    if scope is None or scope.scope_level == ScopeLevel.TENANT:
        if (
            not auth_ctx.write
            and auth_ctx.file_record is not None
            and not auth_ctx.trusted_internal
            and (
                auth_ctx.caller_permissions is None
                or not (_PURCHASE_VIEW_PERMISSIONS & auth_ctx.caller_permissions)
            )
            and (
                _extract_labops_s3_resource_type(auth_ctx.file_record)
                in _PURCHASE_RESOURCE_TYPES
                or PurchaseRecord.objects.for_tenant(auth_ctx.tenant_id)
                .filter(invoice_file_id=auth_ctx.file_record.id)
                .exists()
            )
        ):
            raise PermissionDeniedDomainError(
                "Viewing or downloading purchase invoices requires "
                "labops.inventory.view or labops.suppliers.manage permission."
            )
        if (
            not auth_ctx.write
            and auth_ctx.file_record is not None
            and not auth_ctx.trusted_internal
            and (
                auth_ctx.caller_permissions is None
                or "labops.assets.import" not in auth_ctx.caller_permissions
            )
            and (
                _extract_labops_s3_resource_type(auth_ctx.file_record)
                in _IMPORT_RESOURCE_TYPES
                or ImportJob.objects.for_tenant(auth_ctx.tenant_id)
                .filter(
                    Q(source_file_id=auth_ctx.file_record.id)
                    | Q(error_report_file_id=auth_ctx.file_record.id)
                )
                .exists()
            )
        ):
            raise PermissionDeniedDomainError(
                "Viewing or downloading bulk import files requires "
                "labops.assets.import permission."
            )
        return

    if auth_ctx.write:
        rtype = auth_ctx.resource_type.lower()
        if auth_ctx.resource_id is None:
            if (
                rtype in _PURCHASE_RESOURCE_TYPES or rtype in _IMPORT_RESOURCE_TYPES
            ) and scope.scope_level == ScopeLevel.OWNED_ONLY:
                raise PermissionDeniedDomainError(
                    "Uploading purchase invoices or bulk imports requires department, "
                    "campus, or tenant scope."
                )
            return
        if rtype in {
            "asset",
            "assets",
            "calibration",
            "calibration_record",
            "calibration_records",
        }:
            get_asset_for_scope(
                tenant_id=auth_ctx.tenant_id,
                asset_id=auth_ctx.resource_id,
                scope=scope,
            )
            return
        if rtype in {"maintenance", "maintenance_ticket", "maintenance_tickets"}:
            ticket = (
                MaintenanceTicket.objects.for_tenant(auth_ctx.tenant_id)
                .filter(id=auth_ctx.resource_id)
                .first()
            )
            if ticket is None:
                raise ResourceNotFoundDomainError(
                    "Referenced maintenance ticket was not found."
                )
            asset = (
                Asset.objects.for_tenant(auth_ctx.tenant_id)
                .filter(id=ticket.asset_id)
                .first()
            )
            if asset is None or not _ticket_allowed_in_scope(
                tenant_id=auth_ctx.tenant_id,
                ticket=ticket,
                asset=asset,
                scope=scope,
            ):
                raise PermissionDeniedDomainError(
                    "Uploading attachments for this maintenance ticket lies outside "
                    "your scope."
                )
            return
        if rtype in _PURCHASE_RESOURCE_TYPES:
            purchase = (
                PurchaseRecord.objects.for_tenant(auth_ctx.tenant_id)
                .filter(id=auth_ctx.resource_id)
                .first()
            )
            if purchase is None:
                raise ResourceNotFoundDomainError(
                    "Referenced purchase record was not found."
                )
            if not purchase_allowed_in_scope(
                tenant_id=auth_ctx.tenant_id, purchase=purchase, scope=scope
            ):
                raise PermissionDeniedDomainError(
                    "Uploading invoices for this purchase record lies outside "
                    "your scope."
                )
            return
        if rtype in {"laboratory", "laboratories"}:
            lab = (
                Laboratory.objects.for_tenant(auth_ctx.tenant_id)
                .filter(id=auth_ctx.resource_id)
                .first()
            )
            if lab is None:
                raise ResourceNotFoundDomainError(
                    "Referenced laboratory was not found."
                )
            if not scope.allows_object(lab, owner_attrs=("incharge_membership_id",)):
                raise PermissionDeniedDomainError(
                    "Uploading documents for this laboratory lies outside your scope."
                )
            return
        if rtype in {"asset_import", "asset_imports", "import_job", "import_jobs"}:
            if scope.scope_level == ScopeLevel.OWNED_ONLY:
                raise PermissionDeniedDomainError(
                    "Uploading bulk import files requires department, campus, "
                    "or tenant scope."
                )
            job = (
                ImportJob.objects.for_tenant(auth_ctx.tenant_id)
                .filter(id=auth_ctx.resource_id)
                .first()
            )
            if job is None:
                raise ResourceNotFoundDomainError(
                    "Referenced import job was not found."
                )
            if not import_job_allowed_in_scope(
                tenant_id=auth_ctx.tenant_id, job=job, scope=scope
            ):
                raise PermissionDeniedDomainError(
                    "Uploading files for this bulk import job lies outside your scope."
                )
            return
        return

    record = auth_ctx.file_record
    if record is None:
        return

    matched_any = False

    linked_asset_ids = list(
        AssetDocument.objects.for_tenant(auth_ctx.tenant_id)
        .filter(file_record_id=record.id)
        .values_list("asset_id", flat=True)
    )
    if linked_asset_ids:
        matched_any = True
        assets = list(
            Asset.objects.for_tenant(auth_ctx.tenant_id).filter(id__in=linked_asset_ids)
        )
        if len(assets) != len(set(linked_asset_ids)) or any(
            not scope.allows_object(asset) for asset in assets
        ):
            raise PermissionDeniedDomainError(
                "Access to this asset document lies outside your institutional scope."
            )

    linked_ticket_ids = list(
        MaintenanceAttachment.objects.for_tenant(auth_ctx.tenant_id)
        .filter(file_record_id=record.id)
        .values_list("ticket_id", flat=True)
    )
    if linked_ticket_ids:
        matched_any = True
        tickets = list(
            MaintenanceTicket.objects.for_tenant(auth_ctx.tenant_id).filter(
                id__in=linked_ticket_ids
            )
        )
        if len(tickets) != len(set(linked_ticket_ids)):
            raise PermissionDeniedDomainError(
                "Access to this maintenance attachment lies outside your "
                "institutional scope."
            )
        ticket_assets = {
            a.id: a
            for a in Asset.objects.for_tenant(auth_ctx.tenant_id).filter(
                id__in=[t.asset_id for t in tickets]
            )
        }
        for tkt in tickets:
            t_asset = ticket_assets.get(tkt.asset_id)
            if t_asset is None or not _ticket_allowed_in_scope(
                tenant_id=auth_ctx.tenant_id,
                ticket=tkt,
                asset=t_asset,
                scope=scope,
            ):
                raise PermissionDeniedDomainError(
                    "Access to this maintenance attachment lies outside your "
                    "institutional scope."
                )

    calib_links = list(
        CalibrationRecord.objects.for_tenant(auth_ctx.tenant_id)
        .filter(certificate_file_id=record.id)
        .values_list("asset_id", "recorded_by_membership_id")
    )
    if calib_links:
        matched_any = True
        calib_assets = {
            a.id: a
            for a in Asset.objects.for_tenant(auth_ctx.tenant_id).filter(
                id__in=[aid for aid, _ in calib_links]
            )
        }
        for aid, recorder_id in calib_links:
            c_asset = calib_assets.get(aid)
            if c_asset is None:
                raise PermissionDeniedDomainError(
                    "Access to this calibration certificate lies outside your "
                    "institutional scope."
                )
            if scope.scope_level == ScopeLevel.OWNED_ONLY:
                if (
                    recorder_id != scope.membership.id
                    and c_asset.created_by_membership_id != scope.membership.id
                ):
                    raise PermissionDeniedDomainError(
                        "Access to this calibration certificate lies outside "
                        "your scope."
                    )
            elif not scope.allows_object(c_asset):
                raise PermissionDeniedDomainError(
                    "Access to this calibration certificate lies outside your "
                    "institutional scope."
                )

    purchase_links = list(
        PurchaseRecord.objects.for_tenant(auth_ctx.tenant_id).filter(
            invoice_file_id=record.id
        )
    )
    if purchase_links:
        matched_any = True
        if not auth_ctx.trusted_internal and (
            auth_ctx.caller_permissions is None
            or not (_PURCHASE_VIEW_PERMISSIONS & auth_ctx.caller_permissions)
        ):
            raise PermissionDeniedDomainError(
                "Viewing or downloading purchase invoices requires "
                "labops.inventory.view or labops.suppliers.manage permission."
            )
        for purch in purchase_links:
            if not purchase_allowed_in_scope(
                tenant_id=auth_ctx.tenant_id, purchase=purch, scope=scope
            ):
                raise PermissionDeniedDomainError(
                    "Access to this purchase invoice lies outside your "
                    "institutional scope."
                )

    import_links = list(
        ImportJob.objects.for_tenant(auth_ctx.tenant_id).filter(
            Q(source_file_id=record.id) | Q(error_report_file_id=record.id)
        )
    )
    if import_links:
        matched_any = True
        if not auth_ctx.trusted_internal and (
            auth_ctx.caller_permissions is None
            or "labops.assets.import" not in auth_ctx.caller_permissions
        ):
            raise PermissionDeniedDomainError(
                "Viewing or downloading bulk import files requires "
                "labops.assets.import permission."
            )
        if scope.scope_level == ScopeLevel.OWNED_ONLY:
            raise PermissionDeniedDomainError(
                "Viewing or downloading bulk import files requires department, "
                "campus, or tenant scope."
            )
        for job in import_links:
            if not import_job_allowed_in_scope(
                tenant_id=auth_ctx.tenant_id, job=job, scope=scope
            ):
                raise PermissionDeniedDomainError(
                    "Access to this bulk import file lies outside your "
                    "institutional scope."
                )

    if matched_any:
        return

    # Unlinked LabOps FileRecords (pending/detached) may only be fetched by their
    # uploader or TENANT administrators, after verifying resource-type RBAC.
    unlinked_rtype = _extract_labops_s3_resource_type(record)
    if not auth_ctx.trusted_internal and unlinked_rtype in _PURCHASE_RESOURCE_TYPES:
        if auth_ctx.caller_permissions is None or not (
            _PURCHASE_VIEW_PERMISSIONS & auth_ctx.caller_permissions
        ):
            raise PermissionDeniedDomainError(
                "Viewing or downloading purchase invoices requires "
                "labops.inventory.view or labops.suppliers.manage permission."
            )
        if scope.scope_level == ScopeLevel.OWNED_ONLY:
            raise PermissionDeniedDomainError(
                "Access to purchase invoices requires department, campus, or "
                "tenant scope."
            )
    if not auth_ctx.trusted_internal and unlinked_rtype in _IMPORT_RESOURCE_TYPES:
        if (
            auth_ctx.caller_permissions is None
            or "labops.assets.import" not in auth_ctx.caller_permissions
        ):
            raise PermissionDeniedDomainError(
                "Viewing or downloading bulk import files requires "
                "labops.assets.import permission."
            )
        if scope.scope_level == ScopeLevel.OWNED_ONLY:
            raise PermissionDeniedDomainError(
                "Viewing or downloading bulk import files requires department, "
                "campus, or tenant scope."
            )
    if (
        auth_ctx.caller_membership_id is None
        or record.uploaded_by_membership_id != auth_ctx.caller_membership_id
    ):
        raise PermissionDeniedDomainError(
            "Access to unlinked LabOps document uploads is outside your scope."
        )


def create_asset_document_upload_url(
    *,
    tenant_id: uuid.UUID,
    asset_id: uuid.UUID,
    original_filename: str,
    mime_type: str,
    size_bytes: int,
    scope: ScopeResolver | None,
    uploaded_by_membership_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    caller_permissions: frozenset[str] | set[str] | None = None,
    trusted_internal: bool = False,
    ip_address: str | None = None,
    user_agent: str = "",
) -> PresignedUploadResult:
    """Issue presigned upload URL after verifying asset access & lifecycle."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_scope_or_trusted(
        scope, trusted_internal=trusted_internal, action_label="asset document uploads"
    )
    asset = get_asset_for_scope(
        tenant_id=validated_tenant, asset_id=asset_id, scope=scope
    )
    if asset.operational_status == AssetOperationalStatus.DISPOSED:
        raise InvalidStateTransitionError(
            "Cannot upload documents for a permanently DISPOSED asset."
        )
    return create_presigned_upload(
        tenant_id=validated_tenant,
        module=DocumentModule.LABOPS,
        resource_type="assets",
        original_filename=original_filename,
        mime_type=mime_type,
        size_bytes=size_bytes,
        uploaded_by_membership_id=uploaded_by_membership_id,
        resource_id=asset.id,
        caller_scope=scope,
        caller_permissions=caller_permissions,
        trusted_internal=trusted_internal,
        actor_user_id=actor_user_id,
        ip_address=ip_address,
        user_agent=user_agent,
    )


def attach_asset_document(
    *,
    tenant_id: uuid.UUID,
    asset_id: uuid.UUID,
    file_record_id: uuid.UUID,
    document_type: str,
    title: str,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> AssetDocument:
    """Bind a confirmed LabOps FileRecord to an authorized asset."""
    validated_tenant = require_matching_tenant(tenant_id)
    if document_type not in AssetDocumentType.values:
        raise ValidationDomainError(
            f"Unsupported asset document type '{document_type}'."
        )
    clean_title = (title or "").strip()
    if not clean_title or len(clean_title) > 160:
        raise ValidationDomainError("Document title must be 1-160 characters.")

    with transaction.atomic():
        asset = (
            Asset.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=asset_id)
            .first()
        )
        if asset is None:
            raise ResourceNotFoundDomainError("Asset was not found.")
        if scope is not None and not scope.allows_object(asset):
            raise PermissionDeniedDomainError(
                "Attaching documents to this asset lies outside your scope."
            )
        if asset.operational_status == AssetOperationalStatus.DISPOSED:
            raise InvalidStateTransitionError(
                "Cannot attach documents to a permanently DISPOSED asset."
            )

        file_record = validate_labops_file_for_linking(
            tenant_id=validated_tenant,
            file_record_id=file_record_id,
            scope=scope,
            actor_membership_id=actor_membership_id,
            exclude_asset_id=asset.id,
            lock_file_record=True,
        )

        try:
            doc = cast(
                AssetDocument,
                AssetDocument.objects.create(
                    tenant_id=validated_tenant,
                    asset_id=asset.id,
                    file_record_id=file_record.id,
                    document_type=document_type,
                    title=clean_title,
                ),
            )
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "This file is already attached to the asset."
            ) from exc

        asset.save(update_fields=["updated_at"])
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.asset_document_attached",
            resource_type="asset_document",
            resource_id=doc.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "asset_id": str(asset.id),
                "file_record_id": str(file_record.id),
                "document_type": doc.document_type,
                "title": doc.title,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return doc


def create_asset_document_download_url(
    *,
    tenant_id: uuid.UUID,
    asset_id: uuid.UUID,
    document_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: frozenset[str] | set[str],
    expires_in: int = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS,
    trusted_internal: bool = False,
) -> AssetDocumentDownloadResult:
    """Issue a scoped presigned download URL strictly after asset authorization."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_scope_or_trusted(
        scope,
        trusted_internal=trusted_internal,
        action_label="asset document downloads",
    )
    asset = get_asset_for_scope(
        tenant_id=validated_tenant, asset_id=asset_id, scope=scope
    )
    doc = (
        AssetDocument.objects.for_tenant(validated_tenant)
        .filter(id=document_id, asset_id=asset.id)
        .first()
    )
    if doc is None:
        raise ResourceNotFoundDomainError("Asset document link was not found.")

    dl = create_download_url(
        tenant_id=validated_tenant,
        file_record_id=doc.file_record_id,
        caller_permissions=caller_permissions,
        expires_in=expires_in,
        skip_permission_check=True,
        required_module=DocumentModule.LABOPS,
        trusted_internal=True,
    )
    return AssetDocumentDownloadResult(document=doc, download=dl)


def detach_asset_document(
    *,
    tenant_id: uuid.UUID,
    asset_id: uuid.UUID,
    document_id: uuid.UUID,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> None:
    """Remove an AssetDocument link while preserving immutable operational records."""
    validated_tenant = require_matching_tenant(tenant_id)
    with transaction.atomic():
        asset = (
            Asset.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=asset_id)
            .first()
        )
        if asset is None:
            raise ResourceNotFoundDomainError("Asset was not found.")
        if scope is not None and not scope.allows_object(asset):
            raise PermissionDeniedDomainError(
                "Detaching documents from this asset lies outside your scope."
            )
        if asset.operational_status == AssetOperationalStatus.DISPOSED:
            raise InvalidStateTransitionError(
                "Cannot detach documents from a permanently DISPOSED asset."
            )
        doc = (
            AssetDocument.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=document_id, asset_id=asset.id)
            .first()
        )
        if doc is None:
            raise ResourceNotFoundDomainError("Asset document link was not found.")

        snapshot = {
            "asset_id": str(asset.id),
            "file_record_id": str(doc.file_record_id),
            "title": doc.title,
        }
        doc.delete()
        asset.save(update_fields=["updated_at"])
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.asset_document_detached",
            resource_type="asset_document",
            resource_id=document_id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes=snapshot,
            ip_address=ip_address,
            user_agent=user_agent,
        )


def validate_labops_file_for_linking(
    *,
    tenant_id: uuid.UUID,
    file_record_id: uuid.UUID,
    scope: ScopeResolver | None,
    actor_membership_id: uuid.UUID | None,
    exclude_asset_id: uuid.UUID | None = None,
    exclude_ticket_id: uuid.UUID | None = None,
    exclude_purchase_id: uuid.UUID | None = None,
    exclude_import_job_id: uuid.UUID | None = None,
    allowed_extensions: frozenset[str] | None = None,
    lock_file_record: bool = False,
) -> FileRecord:
    """Validate confirmed LabOps file & prevent cross-link hijacking."""
    file_qs = FileRecord.objects.for_tenant(tenant_id)
    if lock_file_record:
        file_qs = file_qs.select_for_update()
    file_record = file_qs.filter(id=file_record_id).first()
    if file_record is None:
        raise ResourceNotFoundDomainError("Referenced file record was not found.")
    if file_record.module != DocumentModule.LABOPS:
        raise ValidationDomainError(
            "Only files uploaded to the 'labops' module can attach here."
        )
    if allowed_extensions is not None:
        _, ext = posixpath.splitext(file_record.original_filename.lower())
        if ext not in allowed_extensions:
            raise UnsupportedFileTypeError(
                f"File extension '{ext or 'unknown'}' is not supported for this "
                "document type."
            )
    if file_record.upload_status == FileUploadStatus.QUARANTINED:
        raise LabOpsAPIError(
            "Quarantined file cannot be attached.",
            code="DOCUMENT_QUARANTINED",
            status_code=403,
        )
    if file_record.upload_status != FileUploadStatus.AVAILABLE:
        raise InvalidStateTransitionError(
            f"File in status '{file_record.upload_status}' must be confirmed "
            "before attaching."
        )

    asset_qs = AssetDocument.objects.for_tenant(tenant_id).filter(
        file_record_id=file_record.id
    )
    if exclude_asset_id is not None:
        if asset_qs.filter(asset_id=exclude_asset_id).exists():
            raise DuplicateResourceError("This file is already attached to the asset.")
        if asset_qs.exclude(asset_id=exclude_asset_id).exists():
            raise DuplicateResourceError(
                "File record is already attached to another asset."
            )
    elif asset_qs.exists():
        raise DuplicateResourceError(
            "File record is already attached to an equipment asset."
        )
    maint_qs = MaintenanceAttachment.objects.for_tenant(tenant_id).filter(
        file_record_id=file_record.id
    )
    if exclude_ticket_id is not None:
        if maint_qs.filter(ticket_id=exclude_ticket_id).exists():
            raise DuplicateResourceError(
                "This file is already attached to the maintenance ticket."
            )
        if maint_qs.exclude(ticket_id=exclude_ticket_id).exists():
            raise DuplicateResourceError(
                "File record is already attached to another maintenance ticket."
            )
    elif maint_qs.exists():
        raise DuplicateResourceError(
            "File record is already attached to a maintenance ticket."
        )

    if (
        CalibrationRecord.objects.for_tenant(tenant_id)
        .filter(certificate_file_id=file_record.id)
        .exists()
    ):
        raise DuplicateResourceError(
            "File record is already linked to a calibration record."
        )

    purch_qs = PurchaseRecord.objects.for_tenant(tenant_id).filter(
        invoice_file_id=file_record.id
    )
    if exclude_purchase_id is not None:
        purch_qs = purch_qs.exclude(id=exclude_purchase_id)
    if purch_qs.exists():
        raise DuplicateResourceError(
            "File record is already linked to another purchase record."
        )

    imp_qs = ImportJob.objects.for_tenant(tenant_id).filter(
        Q(source_file_id=file_record.id) | Q(error_report_file_id=file_record.id)
    )
    if exclude_import_job_id is not None:
        imp_qs = imp_qs.exclude(id=exclude_import_job_id)
    if imp_qs.exists():
        raise DuplicateResourceError(
            "File record is already linked to another bulk import job."
        )

    if (
        scope is not None
        and scope.scope_level != ScopeLevel.TENANT
        and file_record.uploaded_by_membership_id is not None
        and file_record.uploaded_by_membership_id != actor_membership_id
    ):
        raise PermissionDeniedDomainError(
            "You cannot attach a file uploaded by another staff member."
        )
    return cast(FileRecord, file_record)


def create_maintenance_attachment_upload_url(
    *,
    tenant_id: uuid.UUID,
    ticket_id: uuid.UUID,
    original_filename: str,
    mime_type: str,
    size_bytes: int,
    scope: ScopeResolver | None,
    uploaded_by_membership_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    caller_permissions: frozenset[str] | set[str] | None = None,
    trusted_internal: bool = False,
    ip_address: str | None = None,
    user_agent: str = "",
) -> PresignedUploadResult:
    """Issue presigned upload URL for a scoped maintenance ticket."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_scope_or_trusted(
        scope,
        trusted_internal=trusted_internal,
        action_label="maintenance attachment uploads",
    )
    ticket = (
        MaintenanceTicket.objects.for_tenant(validated_tenant)
        .filter(id=ticket_id)
        .first()
    )
    if ticket is None:
        raise ResourceNotFoundDomainError("Maintenance ticket was not found.")
    asset = (
        Asset.objects.for_tenant(validated_tenant).filter(id=ticket.asset_id).first()
    )
    if asset is None:
        raise ResourceNotFoundDomainError("Referenced equipment asset was not found.")
    if scope is not None and not _ticket_allowed_in_scope(
        tenant_id=validated_tenant,
        ticket=ticket,
        asset=asset,
        scope=scope,
    ):
        raise PermissionDeniedDomainError(
            "Uploading attachments for this maintenance ticket lies outside your scope."
        )
    if ticket.status in _CLOSED_TICKET_ATTACHMENT_STATES:
        raise InvalidStateTransitionError(
            f"Cannot upload attachments to a '{ticket.status}' ticket."
        )
    return create_presigned_upload(
        tenant_id=validated_tenant,
        module=DocumentModule.LABOPS,
        resource_type="maintenance",
        original_filename=original_filename,
        mime_type=mime_type,
        size_bytes=size_bytes,
        uploaded_by_membership_id=uploaded_by_membership_id,
        resource_id=ticket.id,
        caller_scope=scope,
        caller_permissions=caller_permissions,
        trusted_internal=trusted_internal,
        actor_user_id=actor_user_id,
        ip_address=ip_address,
        user_agent=user_agent,
    )


def attach_maintenance_attachment(
    *,
    tenant_id: uuid.UUID,
    ticket_id: uuid.UUID,
    file_record_id: uuid.UUID,
    maintenance_record_id: uuid.UUID | None = None,
    caption: str = "",
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> MaintenanceAttachment:
    """Bind a confirmed LabOps FileRecord to a scoped maintenance ticket/worklog."""
    validated_tenant = require_matching_tenant(tenant_id)
    clean_caption = (caption or "").strip()
    if len(clean_caption) > 200:
        raise ValidationDomainError("Attachment caption cannot exceed 200 characters.")

    with transaction.atomic():
        ticket = (
            MaintenanceTicket.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=ticket_id)
            .first()
        )
        if ticket is None:
            raise ResourceNotFoundDomainError("Maintenance ticket was not found.")
        asset = (
            Asset.objects.for_tenant(validated_tenant)
            .filter(id=ticket.asset_id)
            .first()
        )
        if asset is None:
            raise ResourceNotFoundDomainError(
                "Referenced equipment asset was not found."
            )
        if scope is not None and not _ticket_allowed_in_scope(
            tenant_id=validated_tenant,
            ticket=ticket,
            asset=asset,
            scope=scope,
        ):
            raise PermissionDeniedDomainError(
                "Attaching files to this maintenance ticket lies outside your scope."
            )
        if ticket.status in _CLOSED_TICKET_ATTACHMENT_STATES:
            raise InvalidStateTransitionError(
                f"Cannot attach files to a '{ticket.status}' maintenance ticket."
            )

        if maintenance_record_id is not None:
            rec_exists = (
                MaintenanceRecord.objects.for_tenant(validated_tenant)
                .filter(id=maintenance_record_id, ticket_id=ticket.id)
                .exists()
            )
            if not rec_exists:
                raise ResourceNotFoundDomainError(
                    "Referenced maintenance worklog was not found on this ticket."
                )

        file_record = validate_labops_file_for_linking(
            tenant_id=validated_tenant,
            file_record_id=file_record_id,
            scope=scope,
            actor_membership_id=actor_membership_id,
            exclude_ticket_id=ticket.id,
        )

        att = cast(
            MaintenanceAttachment,
            MaintenanceAttachment.objects.create(
                tenant_id=validated_tenant,
                ticket_id=ticket.id,
                maintenance_record_id=maintenance_record_id,
                file_record_id=file_record.id,
                caption=clean_caption,
            ),
        )
        ticket.save(update_fields=["updated_at"])
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.maintenance_attachment_added",
            resource_type="maintenance_attachment",
            resource_id=att.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={
                "ticket_id": str(ticket.id),
                "maintenance_record_id": (
                    str(maintenance_record_id) if maintenance_record_id else None
                ),
                "file_record_id": str(file_record.id),
                "caption": att.caption,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return att


def create_maintenance_attachment_download_url(
    *,
    tenant_id: uuid.UUID,
    ticket_id: uuid.UUID,
    attachment_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: frozenset[str] | set[str],
    expires_in: int = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS,
    trusted_internal: bool = False,
) -> MaintenanceAttachmentDownloadResult:
    """Issue short-lived download URL strictly after maintenance ticket scope check."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_scope_or_trusted(
        scope,
        trusted_internal=trusted_internal,
        action_label="maintenance attachment downloads",
    )
    ticket = (
        MaintenanceTicket.objects.for_tenant(validated_tenant)
        .filter(id=ticket_id)
        .first()
    )
    if ticket is None:
        raise ResourceNotFoundDomainError("Maintenance ticket was not found.")
    asset = (
        Asset.objects.for_tenant(validated_tenant).filter(id=ticket.asset_id).first()
    )
    if asset is None:
        raise ResourceNotFoundDomainError("Referenced equipment asset was not found.")
    if scope is not None and not _ticket_allowed_in_scope(
        tenant_id=validated_tenant,
        ticket=ticket,
        asset=asset,
        scope=scope,
    ):
        raise PermissionDeniedDomainError(
            "Access to this maintenance attachment lies outside your scope."
        )
    att = (
        MaintenanceAttachment.objects.for_tenant(validated_tenant)
        .filter(id=attachment_id, ticket_id=ticket.id)
        .first()
    )
    if att is None:
        raise ResourceNotFoundDomainError("Maintenance attachment was not found.")

    dl = create_download_url(
        tenant_id=validated_tenant,
        file_record_id=att.file_record_id,
        caller_permissions=caller_permissions,
        expires_in=expires_in,
        skip_permission_check=True,
        required_module=DocumentModule.LABOPS,
        trusted_internal=True,
    )
    return MaintenanceAttachmentDownloadResult(attachment=att, download=dl)


def detach_maintenance_attachment(
    *,
    tenant_id: uuid.UUID,
    ticket_id: uuid.UUID,
    attachment_id: uuid.UUID,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> None:
    """Remove a MaintenanceAttachment link before ticket closure/cancellation."""
    validated_tenant = require_matching_tenant(tenant_id)
    with transaction.atomic():
        ticket = (
            MaintenanceTicket.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=ticket_id)
            .first()
        )
        if ticket is None:
            raise ResourceNotFoundDomainError("Maintenance ticket was not found.")
        asset = (
            Asset.objects.for_tenant(validated_tenant)
            .filter(id=ticket.asset_id)
            .first()
        )
        if asset is None:
            raise ResourceNotFoundDomainError(
                "Referenced equipment asset was not found."
            )
        if scope is not None and not _ticket_allowed_in_scope(
            tenant_id=validated_tenant,
            ticket=ticket,
            asset=asset,
            scope=scope,
        ):
            raise PermissionDeniedDomainError(
                "Detaching files from this maintenance ticket lies outside your scope."
            )
        if ticket.status in _CLOSED_TICKET_ATTACHMENT_STATES:
            raise InvalidStateTransitionError(
                f"Cannot detach files from a '{ticket.status}' maintenance ticket."
            )
        att = (
            MaintenanceAttachment.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=attachment_id, ticket_id=ticket.id)
            .first()
        )
        if att is None:
            raise ResourceNotFoundDomainError("Maintenance attachment was not found.")

        snapshot = {
            "ticket_id": str(ticket.id),
            "file_record_id": str(att.file_record_id),
            "caption": att.caption,
        }
        att.delete()
        ticket.save(update_fields=["updated_at"])
        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="labops.maintenance_attachment_removed",
            resource_type="maintenance_attachment",
            resource_id=attachment_id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes=snapshot,
            ip_address=ip_address,
            user_agent=user_agent,
        )


def create_calibration_certificate_upload_url(
    *,
    tenant_id: uuid.UUID,
    asset_id: uuid.UUID,
    original_filename: str,
    mime_type: str,
    size_bytes: int,
    scope: ScopeResolver | None,
    uploaded_by_membership_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    caller_permissions: frozenset[str] | set[str] | None = None,
    trusted_internal: bool = False,
    ip_address: str | None = None,
    user_agent: str = "",
) -> PresignedUploadResult:
    """Issue presigned upload URL for a scoped calibration certificate PDF/image."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_scope_or_trusted(
        scope,
        trusted_internal=trusted_internal,
        action_label="calibration certificate uploads",
    )
    asset = get_asset_for_scope(
        tenant_id=validated_tenant,
        asset_id=asset_id,
        scope=scope,
    )
    if asset.operational_status in RETIRED_ASSET_STATUSES:
        raise InvalidStateTransitionError(
            "Cannot upload calibration certificates for a "
            f"'{asset.operational_status}' asset."
        )
    return create_presigned_upload(
        tenant_id=validated_tenant,
        module=DocumentModule.LABOPS,
        resource_type="calibration",
        original_filename=original_filename,
        mime_type=mime_type,
        size_bytes=size_bytes,
        uploaded_by_membership_id=uploaded_by_membership_id,
        resource_id=asset.id,
        caller_scope=scope,
        caller_permissions=caller_permissions,
        trusted_internal=trusted_internal,
        actor_user_id=actor_user_id,
        ip_address=ip_address,
        user_agent=user_agent,
    )


def create_calibration_certificate_download_url(
    *,
    tenant_id: uuid.UUID,
    calibration_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: frozenset[str] | set[str],
    expires_in: int = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS,
    trusted_internal: bool = False,
) -> CalibrationCertificateDownloadResult:
    """Issue short-lived download URL for a CalibrationRecord certificate_file_id."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_scope_or_trusted(
        scope,
        trusted_internal=trusted_internal,
        action_label="calibration certificate downloads",
    )
    rec = (
        CalibrationRecord.objects.for_tenant(validated_tenant)
        .filter(id=calibration_id)
        .first()
    )
    if rec is None:
        raise ResourceNotFoundDomainError("Calibration record was not found.")
    asset = Asset.objects.for_tenant(validated_tenant).filter(id=rec.asset_id).first()
    if asset is None:
        raise ResourceNotFoundDomainError("Referenced equipment asset was not found.")
    if scope is not None:
        if scope.scope_level == ScopeLevel.OWNED_ONLY:
            if (
                rec.recorded_by_membership_id != scope.membership.id
                and asset.created_by_membership_id != scope.membership.id
            ):
                raise PermissionDeniedDomainError(
                    "Access to this calibration certificate lies outside your scope."
                )
        elif not scope.allows_object(asset):
            raise PermissionDeniedDomainError(
                "Access to this calibration certificate lies outside your "
                "institutional scope."
            )
    if rec.certificate_file_id is None:
        raise ResourceNotFoundDomainError(
            "Calibration record does not have an attached certificate file."
        )
    dl = create_download_url(
        tenant_id=validated_tenant,
        file_record_id=rec.certificate_file_id,
        caller_permissions=caller_permissions,
        expires_in=expires_in,
        skip_permission_check=True,
        required_module=DocumentModule.LABOPS,
        trusted_internal=True,
    )
    return CalibrationCertificateDownloadResult(record=rec, download=dl)


def create_purchase_invoice_upload_url(
    *,
    tenant_id: uuid.UUID,
    original_filename: str,
    mime_type: str,
    size_bytes: int,
    scope: ScopeResolver | None,
    uploaded_by_membership_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    purchase_id: uuid.UUID | None = None,
    caller_permissions: frozenset[str] | set[str] | None = None,
    trusted_internal: bool = False,
    ip_address: str | None = None,
    user_agent: str = "",
) -> PresignedUploadResult:
    """Issue presigned upload URL for a purchase bill PDF or receipt image."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_scope_or_trusted(
        scope,
        trusted_internal=trusted_internal,
        action_label="purchase invoice uploads",
    )
    if not trusted_internal and (
        caller_permissions is None
        or "labops.suppliers.manage" not in caller_permissions
    ):
        raise PermissionDeniedDomainError(
            "Uploading purchase invoices requires labops.suppliers.manage permission."
        )
    if scope is not None and scope.scope_level == ScopeLevel.OWNED_ONLY:
        raise PermissionDeniedDomainError(
            "Uploading purchase invoices requires department, campus, or tenant scope."
        )
    if purchase_id is not None:
        purchase = (
            PurchaseRecord.objects.for_tenant(validated_tenant)
            .filter(id=purchase_id)
            .first()
        )
        if purchase is None:
            raise ResourceNotFoundDomainError(
                "Referenced purchase record was not found."
            )
        if scope is not None and not purchase_allowed_in_scope(
            tenant_id=validated_tenant, purchase=purchase, scope=scope
        ):
            raise PermissionDeniedDomainError(
                "Uploading invoices for this purchase record lies outside your scope."
            )

    _, ext = posixpath.splitext((original_filename or "").strip().lower())
    if ext not in PURCHASE_INVOICE_ALLOWED_EXTENSIONS:
        raise UnsupportedFileTypeError(
            "Purchase invoices must be PDF documents or receipt images "
            "(.pdf, .png, .jpg, .jpeg, .webp)."
        )

    return create_presigned_upload(
        tenant_id=validated_tenant,
        module=DocumentModule.LABOPS,
        resource_type="purchase_invoices",
        original_filename=original_filename,
        mime_type=mime_type,
        size_bytes=size_bytes,
        uploaded_by_membership_id=uploaded_by_membership_id,
        resource_id=purchase_id,
        caller_scope=scope,
        caller_permissions=caller_permissions,
        trusted_internal=trusted_internal,
        actor_user_id=actor_user_id,
        ip_address=ip_address,
        user_agent=user_agent,
    )


def create_purchase_invoice_download_url(
    *,
    tenant_id: uuid.UUID,
    purchase_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: frozenset[str] | set[str],
    expires_in: int = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS,
    trusted_internal: bool = False,
) -> PurchaseInvoiceDownloadResult:
    """Issue short-lived download URL for a PurchaseRecord invoice_file_id."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_scope_or_trusted(
        scope,
        trusted_internal=trusted_internal,
        action_label="purchase invoice downloads",
    )
    if not trusted_internal and not (
        _PURCHASE_VIEW_PERMISSIONS & frozenset(caller_permissions)
    ):
        raise PermissionDeniedDomainError(
            "Viewing or downloading purchase invoices requires "
            "labops.inventory.view or labops.suppliers.manage permission."
        )
    purchase = (
        PurchaseRecord.objects.for_tenant(validated_tenant)
        .filter(id=purchase_id)
        .first()
    )
    if purchase is None:
        raise ResourceNotFoundDomainError("Purchase record was not found.")
    if scope is not None and not purchase_allowed_in_scope(
        tenant_id=validated_tenant, purchase=purchase, scope=scope
    ):
        raise PermissionDeniedDomainError(
            "Access to this purchase invoice lies outside your institutional scope."
        )
    if purchase.invoice_file_id is None:
        raise ResourceNotFoundDomainError(
            "Purchase record does not have an attached invoice file."
        )
    dl = create_download_url(
        tenant_id=validated_tenant,
        file_record_id=purchase.invoice_file_id,
        caller_permissions=caller_permissions,
        expires_in=expires_in,
        skip_permission_check=True,
        required_module=DocumentModule.LABOPS,
        trusted_internal=True,
    )
    return PurchaseInvoiceDownloadResult(purchase=purchase, download=dl)


def create_asset_import_upload_url(
    *,
    tenant_id: uuid.UUID,
    original_filename: str,
    mime_type: str,
    size_bytes: int,
    uploaded_by_membership_id: uuid.UUID,
    scope: ScopeResolver | None,
    actor_user_id: uuid.UUID | None = None,
    caller_permissions: frozenset[str] | set[str] | None = None,
    trusted_internal: bool = False,
    ip_address: str | None = None,
    user_agent: str = "",
) -> PresignedUploadResult:
    """Issue private S3 presigned upload URL for bulk asset CSV/XLSX files."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_scope_or_trusted(
        scope,
        trusted_internal=trusted_internal,
        action_label="issuing an asset import upload URL",
    )
    _, ext = posixpath.splitext((original_filename or "").strip().lower())
    if ext not in ASSET_IMPORT_ALLOWED_EXTENSIONS:
        raise UnsupportedFileTypeError(
            "Bulk asset imports support only CSV (.csv) and Excel (.xlsx) files."
        )

    return create_presigned_upload(
        tenant_id=validated_tenant,
        module=DocumentModule.LABOPS,
        resource_type="asset_imports",
        original_filename=original_filename,
        mime_type=mime_type,
        size_bytes=size_bytes,
        uploaded_by_membership_id=uploaded_by_membership_id,
        resource_id=None,
        caller_scope=scope,
        caller_permissions=caller_permissions,
        trusted_internal=trusted_internal,
        actor_user_id=actor_user_id,
        ip_address=ip_address,
        user_agent=user_agent,
    )


def create_asset_import_error_download_url(
    *,
    tenant_id: uuid.UUID,
    job_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: frozenset[str] | set[str],
    trusted_internal: bool = False,
    expires_in: int = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS,
) -> ImportErrorReportDownloadResult:
    """Issue short-lived download URL for an ImportJob's sanitized error CSV."""
    validated_tenant = require_matching_tenant(tenant_id)
    _assert_scope_or_trusted(
        scope,
        trusted_internal=trusted_internal,
        action_label="downloading an import error report",
    )
    if "labops.assets.import" not in caller_permissions:
        raise PermissionDeniedDomainError(
            "Viewing or downloading bulk import files requires "
            "labops.assets.import permission."
        )
    job = cast(
        ImportJob | None,
        ImportJob.objects.for_tenant(validated_tenant).filter(id=job_id).first(),
    )
    if job is None:
        raise ResourceNotFoundDomainError("Import job was not found.")
    if not import_job_allowed_in_scope(
        tenant_id=validated_tenant, job=job, scope=scope
    ):
        raise PermissionDeniedDomainError(
            "Access to this import error report lies outside your institutional scope."
        )
    if job.error_report_file_id is None:
        raise ResourceNotFoundDomainError(
            "This import job does not have an error report CSV."
        )
    dl = create_download_url(
        tenant_id=validated_tenant,
        file_record_id=job.error_report_file_id,
        caller_scope=scope,
        caller_permissions=caller_permissions,
        trusted_internal=trusted_internal,
        expires_in=expires_in,
        skip_permission_check=trusted_internal,
        required_module=DocumentModule.LABOPS,
    )
    return ImportErrorReportDownloadResult(job=job, download=dl)
