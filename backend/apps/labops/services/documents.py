"""Scoped AssetDocument upload, attachment, download & generic IDOR guard services."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import cast

from django.db import IntegrityError, transaction

from apps.audit.services import AuditService
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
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
from apps.labops.enums import AssetDocumentType, AssetOperationalStatus
from apps.labops.exceptions import DuplicateResourceError, InvalidStateTransitionError
from apps.labops.models import Asset, AssetDocument, Laboratory
from apps.labops.selectors import get_asset_for_scope
from apps.organizations.models import ScopeLevel
from apps.permissions.evaluator import ScopeResolver


@dataclass(frozen=True, slots=True)
class AssetDocumentDownloadResult:
    """Scoped AssetDocument metadata alongside short-lived S3 download URL."""

    document: AssetDocument
    download: PresignedDownloadResult


def authorize_labops_document_access(auth_ctx: DocumentAuthorizationContext) -> None:
    """Enforce campus/department ScopeResolver on generic /api/v1/documents/ routes."""
    scope = cast(ScopeResolver | None, auth_ctx.caller_scope)
    if scope is None or scope.scope_level == ScopeLevel.TENANT:
        return

    if auth_ctx.write:
        if auth_ctx.resource_id is None:
            return
        rtype = auth_ctx.resource_type.lower()
        if rtype in {"asset", "assets"}:
            get_asset_for_scope(
                tenant_id=auth_ctx.tenant_id,
                asset_id=auth_ctx.resource_id,
                scope=scope,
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
        return

    record = auth_ctx.file_record
    if record is None:
        return

    linked_asset_ids = list(
        AssetDocument.objects.for_tenant(auth_ctx.tenant_id)
        .filter(file_record_id=record.id)
        .values_list("asset_id", flat=True)
    )
    if linked_asset_ids:
        assets = list(
            Asset.objects.for_tenant(auth_ctx.tenant_id).filter(id__in=linked_asset_ids)
        )
        if len(assets) != len(set(linked_asset_ids)) or any(
            not scope.allows_object(asset) for asset in assets
        ):
            raise PermissionDeniedDomainError(
                "Access to this asset document lies outside your institutional scope."
            )
        return

    # Unlinked LabOps FileRecords (pending/detached) may only be fetched by their
    # uploader or TENANT administrators so another department cannot probe them.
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
    ip_address: str | None = None,
    user_agent: str = "",
) -> PresignedUploadResult:
    """Issue presigned upload URL after verifying asset access & lifecycle."""
    validated_tenant = require_matching_tenant(tenant_id)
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

        file_record = (
            FileRecord.objects.for_tenant(validated_tenant)
            .filter(id=file_record_id)
            .first()
        )
        if file_record is None:
            raise ResourceNotFoundDomainError("Referenced file record was not found.")
        if file_record.module != DocumentModule.LABOPS:
            raise ValidationDomainError(
                "Only files uploaded to the 'labops' module can attach to assets."
            )
        if file_record.upload_status == FileUploadStatus.QUARANTINED:
            raise LabOpsAPIError(
                "Quarantined file cannot be attached to an asset.",
                code="DOCUMENT_QUARANTINED",
                status_code=403,
            )
        if file_record.upload_status != FileUploadStatus.AVAILABLE:
            raise InvalidStateTransitionError(
                f"File in status '{file_record.upload_status}' must be confirmed "
                "before attaching."
            )

        # Prevent cross-department binding hijacking: block re-linking files bound
        # to another asset or uploaded by someone else unless caller holds TENANT scope.
        if (
            AssetDocument.objects.for_tenant(validated_tenant)
            .filter(file_record_id=file_record.id)
            .exclude(asset_id=asset.id)
            .exists()
        ):
            raise DuplicateResourceError(
                "File record is already attached to another asset."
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
) -> AssetDocumentDownloadResult:
    """Issue a scoped presigned download URL strictly after asset authorization."""
    validated_tenant = require_matching_tenant(tenant_id)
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
