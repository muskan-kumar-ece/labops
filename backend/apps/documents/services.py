"""Private S3/R2/MinIO presigning, magic-byte inspection, ClamAV & download logic."""

from __future__ import annotations

import hashlib
import logging
import posixpath
import socket
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, cast

from botocore.exceptions import ClientError
from django.conf import settings
from django.db import transaction
from django.db.models import Sum

from apps.audit.services import AuditService
from apps.core.exceptions import (
    FileTooLargeError,
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ServiceUnavailableDomainError,
    SubscriptionExpiredError,
    UnsupportedFileTypeError,
    ValidationDomainError,
)
from apps.core.models import generate_uuid7
from apps.core.quotas import assert_entitlement_quota, resolve_subscription_state
from apps.core.storage import create_s3_client, get_object_storage_config
from apps.core.tenancy import (
    TenantContextMissingError,
    active_tenant_id,
    coerce_uuid,
    tenant_context,
)
from apps.documents.models import (
    DocumentModule,
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.documents.validators import (
    ALLOWED_FILE_POLICIES,
    coerce_domain_uuid,
    inspect_stream_and_checksum,
    normalize_resource_type,
    validate_upload_metadata,
)
from celery import current_app as celery_app
from config.db_routers import is_platform_admin_db_context

logger = logging.getLogger("labops.documents")

UPLOAD_URL_EXPIRY_SECONDS = 300
MIN_DOWNLOAD_URL_EXPIRY_SECONDS = 60
MAX_DOWNLOAD_URL_EXPIRY_SECONDS = 300
DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS = 120

MODULE_UPLOAD_PERMISSIONS: dict[str, tuple[str, ...]] = {
    DocumentModule.LABOPS: (
        "labops.assets.create",
        "labops.assets.update",
        "labops.assets.import",
        "labops.maintenance.create",
        "labops.maintenance.assign",
        "labops.maintenance.close",
        "labops.calibration.manage",
        "labops.suppliers.manage",
    ),
    DocumentModule.RESEARCHOPS: (
        "researchops.projects.create",
        "researchops.projects.update",
        "researchops.publications.manage",
        "researchops.patents.manage",
        "researchops.innovation.manage",
    ),
    DocumentModule.INDUSTRYOPS: (
        "industryops.companies.manage",
        "industryops.mous.manage",
        "industryops.internships.manage",
        "industryops.visits.manage",
        "industryops.sponsored_projects.manage",
        "industryops.outcomes.manage",
    ),
    DocumentModule.BILLING: ("billing.subscription.manage",),
    DocumentModule.REPORTS: (
        "organization.exports.manage",
        "analytics.reports.export",
    ),
}

MODULE_VIEW_PERMISSIONS: dict[str, tuple[str, ...]] = {
    DocumentModule.LABOPS: (
        "labops.assets.view",
        "labops.laboratories.view",
        "labops.inventory.view",
        *MODULE_UPLOAD_PERMISSIONS[DocumentModule.LABOPS],
    ),
    DocumentModule.RESEARCHOPS: (
        "researchops.projects.view",
        "researchops.patents.verify",
        *MODULE_UPLOAD_PERMISSIONS[DocumentModule.RESEARCHOPS],
    ),
    DocumentModule.INDUSTRYOPS: (
        "industryops.companies.view",
        *MODULE_UPLOAD_PERMISSIONS[DocumentModule.INDUSTRYOPS],
    ),
    DocumentModule.BILLING: (
        "billing.subscription.view",
        "billing.subscription.manage",
    ),
    DocumentModule.REPORTS: (
        "organization.exports.manage",
        "analytics.reports.export",
        "analytics.dashboard.view",
    ),
}

_COMPLETE_PDF_INDUSTRYOPS_RESOURCE_TYPES: frozenset[str] = frozenset(
    {
        "mou",
        "mous",
        "mou_agreement",
        "mou_agreements",
        "internship",
        "internships",
        "student_internship",
        "student_internships",
        "certificate",
        "sow",
        "sows",
        "sow_document",
        "sow_documents",
        "statement_of_work",
        "sponsored_project",
        "sponsored_projects",
        "sponsored_project_sow",
    }
)


@dataclass(frozen=True, slots=True)
class PresignedUploadResult:
    """Presigned PUT payload returned to authenticated frontend uploaders."""

    file_record: FileRecord
    upload_url: str
    headers: dict[str, str]
    expires_in: int


@dataclass(frozen=True, slots=True)
class PresignedDownloadResult:
    """Short-lived attachment download link for verified private objects."""

    file_record: FileRecord
    download_url: str
    expires_in: int


@dataclass(frozen=True, slots=True)
class DocumentAuthorizationContext:
    """Invocation context passed to Layer-2 object-scope document authorizers."""

    tenant_id: uuid.UUID
    module: str
    caller_membership_id: uuid.UUID | None
    caller_scope: Any | None
    write: bool
    file_record: FileRecord | None = None
    resource_type: str = ""
    resource_id: uuid.UUID | None = None
    caller_permissions: frozenset[str] | None = None
    trusted_internal: bool = False
    original_filename: str = ""
    mime_type: str = ""
    dedicated_module_route: bool = False


DocumentScopeAuthorizerFn = Callable[[DocumentAuthorizationContext], None]
_MODULE_DOCUMENT_AUTHORIZERS: dict[str, DocumentScopeAuthorizerFn] = {}


def register_module_document_authorizer(
    *,
    module: str,
    authorizer: DocumentScopeAuthorizerFn | None,
) -> None:
    """Register a Layer-2 object-scope callback without reversing .importlinter."""
    if module not in DocumentModule.values:
        raise ValueError(f"Unsupported document module '{module}'.")
    if authorizer is None:
        _MODULE_DOCUMENT_AUTHORIZERS.pop(module, None)
        return
    if not callable(authorizer):
        raise TypeError("Document scope authorizer must be callable or None.")
    _MODULE_DOCUMENT_AUTHORIZERS[module] = authorizer


def get_module_document_authorizer(module: str) -> DocumentScopeAuthorizerFn | None:
    """Return registered scope authorizer for `module`, if any."""
    return _MODULE_DOCUMENT_AUTHORIZERS.get(module)


def assert_caller_module_permission(
    *,
    module: str,
    caller_permissions: frozenset[str] | set[str],
    write: bool,
) -> None:
    """Verify caller holds at least one canonical permission for owning module."""
    if module not in DocumentModule.values:
        raise ValidationDomainError(f"Unsupported document module '{module}'.")
    perm_map = MODULE_UPLOAD_PERMISSIONS if write else MODULE_VIEW_PERMISSIONS
    allowed = perm_map.get(module, ())
    if not any(code in caller_permissions for code in allowed):
        raise PermissionDeniedDomainError(
            f"You do not hold permission to {'upload' if write else 'access'} "
            f"'{module}' documents."
        )


def _require_configured_s3() -> tuple[Any, str]:
    cfg = get_object_storage_config()
    if not cfg.is_configured:
        raise ServiceUnavailableDomainError(
            "Object storage is not configured; set S3_* environment variables."
        )
    return create_s3_client(cfg), cfg.bucket_name


def _delete_s3_object_safely(s3_key: str) -> None:
    try:
        cfg = get_object_storage_config()
        if not cfg.is_configured:
            return
        client = create_s3_client(cfg)
        client.delete_object(Bucket=cfg.bucket_name, Key=s3_key)
    except Exception:
        logger.warning("Failed cleaning S3 object s3_key=%s", s3_key)


def get_tenant_storage_usage_bytes(*, tenant_id: uuid.UUID) -> int:
    """Return total active storage footprint (AVAILABLE + PENDING_UPLOAD) in bytes."""
    total = FileRecord.objects.filter(
        tenant_id=tenant_id,
        upload_status__in=[
            FileUploadStatus.AVAILABLE,
            FileUploadStatus.PENDING_UPLOAD,
        ],
    ).aggregate(total=Sum("size_bytes"))["total"]
    return int(total or 0)


def create_presigned_upload(
    *,
    tenant_id: uuid.UUID,
    module: str,
    resource_type: str,
    original_filename: str,
    mime_type: str,
    size_bytes: int,
    uploaded_by_membership_id: uuid.UUID,
    resource_id: uuid.UUID | None = None,
    caller_scope: Any | None = None,
    caller_permissions: frozenset[str] | set[str] | None = None,
    actor_user_id: uuid.UUID | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    trusted_internal: bool = False,
    dedicated_module_route: bool = False,
) -> PresignedUploadResult:
    """Validate file policy & quota, persist PENDING_UPLOAD record, and presign S3."""
    if active_tenant_id() != tenant_id:
        raise TenantContextMissingError(
            "create_presigned_upload() requires active matching tenant_context()."
        )
    if module not in DocumentModule.values:
        raise ValidationDomainError(f"Unsupported document module '{module}'.")

    if not trusted_internal:
        if caller_permissions is None:
            raise PermissionDeniedDomainError(
                "Caller RBAC permissions are required for document upload."
            )
        assert_caller_module_permission(
            module=module,
            caller_permissions=caller_permissions,
            write=True,
        )

    clean_resource = normalize_resource_type(resource_type)
    authorizer = _MODULE_DOCUMENT_AUTHORIZERS.get(module)
    if (
        not trusted_internal
        and module == DocumentModule.INDUSTRYOPS
        and authorizer is None
    ):
        raise PermissionDeniedDomainError(
            "IndustryOps document authorization handler is not registered."
        )
    if authorizer is not None:
        authorizer(
            DocumentAuthorizationContext(
                tenant_id=tenant_id,
                module=module,
                caller_membership_id=uploaded_by_membership_id,
                caller_scope=caller_scope,
                write=True,
                resource_type=clean_resource,
                resource_id=resource_id,
                caller_permissions=(
                    frozenset(caller_permissions)
                    if caller_permissions is not None
                    else None
                ),
                trusted_internal=trusted_internal,
                original_filename=original_filename,
                mime_type=mime_type,
                dedicated_module_route=dedicated_module_route,
            )
        )
    safe_name, normalized_mime, _ = validate_upload_metadata(
        original_filename=original_filename,
        mime_type=mime_type,
        size_bytes=size_bytes,
    )
    client, bucket = _require_configured_s3()

    file_id = generate_uuid7()
    s3_key = f"tenants/{tenant_id}/{module}/{clean_resource}/{file_id}_{safe_name}"

    with transaction.atomic():
        assert_entitlement_quota(
            tenant_id=tenant_id,
            entitlement_key="max_storage_bytes",
            requested_delta=size_bytes,
            lock_for_update=True,
        )
        record = FileRecord.objects.create(
            id=file_id,
            tenant_id=tenant_id,
            module=module,
            original_filename=safe_name,
            s3_key=s3_key,
            mime_type=normalized_mime,
            size_bytes=size_bytes,
            upload_status=FileUploadStatus.PENDING_UPLOAD,
            scan_status=FileScanStatus.PENDING,
            uploaded_by_membership_id=uploaded_by_membership_id,
        )
        audit_changes: dict[str, Any] = {
            "module": module,
            "resource_type": clean_resource,
            "filename": safe_name,
            "size_bytes": size_bytes,
        }
        if resource_id is not None:
            audit_changes["resource_id"] = str(resource_id)
        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="document.upload_initiated",
            resource_type="file_record",
            resource_id=record.id,
            actor_user_id=actor_user_id,
            actor_membership_id=uploaded_by_membership_id,
            changes=audit_changes,
            ip_address=ip_address,
            user_agent=user_agent,
        )

    presigned_url = str(
        client.generate_presigned_url(
            "put_object",
            Params={
                "Bucket": bucket,
                "Key": s3_key,
                "ContentType": normalized_mime,
                "ContentLength": size_bytes,
            },
            ExpiresIn=UPLOAD_URL_EXPIRY_SECONDS,
        )
    )
    return PresignedUploadResult(
        file_record=record,
        upload_url=presigned_url,
        headers={
            "Content-Type": normalized_mime,
            "Content-Length": str(size_bytes),
        },
        expires_in=UPLOAD_URL_EXPIRY_SECONDS,
    )


def _enqueue_av_scan(tenant_id: uuid.UUID, file_record_id: uuid.UUID) -> None:
    try:
        celery_app.send_task(
            "documents.scan_uploaded_document",
            args=[str(tenant_id), str(file_record_id)],
            queue="imports_exports",
        )
    except Exception:
        logger.warning(
            "Unable to queue ClamAV scan for file_record=%s; stays PENDING.",
            file_record_id,
        )


def _quarantine_record(
    *,
    tenant_id: uuid.UUID,
    record: FileRecord,
    scan_status: str,
    reason: str,
    actor_user_id: uuid.UUID | None,
    actor_membership_id: uuid.UUID | None,
    ip_address: str | None = None,
    user_agent: str = "",
) -> FileRecord:
    with transaction.atomic():
        record.upload_status = FileUploadStatus.QUARANTINED
        record.scan_status = scan_status
        record.save(update_fields=["upload_status", "scan_status"])
        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="document.quarantined",
            resource_type="file_record",
            resource_id=record.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor_membership_id,
            changes={"reason": reason, "scan_status": scan_status},
            ip_address=ip_address,
            user_agent=user_agent,
        )
    _delete_s3_object_safely(record.s3_key)
    return record


def _extract_record_resource_type(record: FileRecord) -> str:
    parts = (getattr(record, "s3_key", "") or "").split("/")
    if (
        len(parts) >= 4
        and parts[0] == "tenants"
        and parts[2].strip().upper() == str(record.module).strip().upper()
    ):
        return parts[3].strip().lower()
    return ""


def confirm_uploaded_document(
    *,
    tenant_id: uuid.UUID,
    file_record_id: uuid.UUID,
    caller_membership_id: uuid.UUID,
    caller_permissions: frozenset[str] | set[str],
    caller_scope: Any | None = None,
    actor_user_id: uuid.UUID | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    dedicated_module_route: bool = False,
    target_resource_id: uuid.UUID | None = None,
) -> FileRecord:
    """Verify uploaded S3 object size, magic bytes & SHA-256 cleanly outside DB tx."""
    if tenant_id is None:
        raise TenantContextMissingError(
            "confirm_uploaded_document() requires an active tenant_context()."
        )
    validated_tenant = coerce_domain_uuid(tenant_id, field_label="tenant_id")
    if active_tenant_id() != validated_tenant:
        raise TenantContextMissingError(
            "confirm_uploaded_document() requires active matching tenant_context()."
        )
    validated_file_id = coerce_domain_uuid(file_record_id, field_label="file_record_id")

    record = FileRecord.objects.filter(
        tenant_id=validated_tenant, id=validated_file_id
    ).first()
    if record is None:
        raise ResourceNotFoundDomainError("Document record was not found.")
    record_tenant = getattr(record, "tenant_id", validated_tenant)
    if record_tenant is None or coerce_uuid(record_tenant) != validated_tenant:
        raise PermissionDeniedDomainError(
            "Document record does not belong to the active tenant."
        )

    assert_caller_module_permission(
        module=record.module,
        caller_permissions=caller_permissions,
        write=True,
    )
    if record.module != DocumentModule.BILLING:
        sub_state = resolve_subscription_state(tenant_id=validated_tenant)
        if sub_state is not None and sub_state.is_write_restricted:
            raise SubscriptionExpiredError(
                "Document confirmation is restricted while subscription renewal "
                "is pending."
            )
    if caller_membership_id is None:
        raise PermissionDeniedDomainError(
            "Active institutional membership context is required to confirm uploads."
        )
    validated_caller_membership = coerce_uuid(caller_membership_id)
    if (
        record.module == DocumentModule.INDUSTRYOPS
        and record.uploaded_by_membership_id is None
    ):
        raise PermissionDeniedDomainError(
            "IndustryOps uploads must be bound to an initiating uploader membership."
        )
    if (
        record.uploaded_by_membership_id is not None
        and record.uploaded_by_membership_id != validated_caller_membership
    ):
        raise PermissionDeniedDomainError(
            "Only the initiating uploader can confirm a pending upload."
        )
    extracted_rtype = _extract_record_resource_type(record)
    authorizer = _MODULE_DOCUMENT_AUTHORIZERS.get(record.module)
    if record.module == DocumentModule.INDUSTRYOPS:
        if authorizer is None:
            raise PermissionDeniedDomainError(
                "IndustryOps document authorization handler is not registered."
            )
        authorizer(
            DocumentAuthorizationContext(
                tenant_id=validated_tenant,
                module=record.module,
                caller_membership_id=validated_caller_membership,
                caller_scope=caller_scope,
                write=True,
                file_record=record,
                resource_type=extracted_rtype,
                resource_id=target_resource_id,
                caller_permissions=frozenset(caller_permissions),
                trusted_internal=False,
                original_filename=record.original_filename,
                mime_type=record.mime_type,
                dedicated_module_route=dedicated_module_route,
            )
        )
    elif authorizer is not None and caller_scope is not None and extracted_rtype:
        authorizer(
            DocumentAuthorizationContext(
                tenant_id=validated_tenant,
                module=record.module,
                caller_membership_id=validated_caller_membership,
                caller_scope=caller_scope,
                write=True,
                file_record=record,
                resource_type=extracted_rtype,
                resource_id=target_resource_id,
                caller_permissions=frozenset(caller_permissions),
                trusted_internal=False,
                original_filename=record.original_filename,
                mime_type=record.mime_type,
                dedicated_module_route=dedicated_module_route,
            )
        )

    if record.upload_status == FileUploadStatus.AVAILABLE:
        return cast(FileRecord, record)
    if record.upload_status != FileUploadStatus.PENDING_UPLOAD:
        raise LabOpsAPIError(
            f"Document in status '{record.upload_status}' cannot be confirmed.",
            code="INVALID_STATE_TRANSITION",
            status_code=409,
        )

    _, ext = posixpath.splitext(record.original_filename.lower())
    policy = ALLOWED_FILE_POLICIES.get(ext)
    if policy is None:
        raise UnsupportedFileTypeError(f"Extension '{ext}' is unsupported.")

    client, bucket = _require_configured_s3()
    try:
        head_meta = client.head_object(Bucket=bucket, Key=record.s3_key)
    except ClientError as exc:
        err_code = str(exc.response.get("Error", {}).get("Code", ""))
        if err_code in {"404", "NoSuchKey", "NotFound"}:
            raise ValidationDomainError(
                "Object has not been uploaded to storage yet."
            ) from exc
        raise ServiceUnavailableDomainError(
            "Unable to verify uploaded object in object storage."
        ) from exc

    expected_etag = str(head_meta.get("ETag", "") or "").strip('"')
    actual_head_size = int(head_meta.get("ContentLength", 0))
    if actual_head_size <= 0:
        raise ValidationDomainError("Uploaded object cannot be empty.")
    require_complete_pdf = (
        ext == ".pdf"
        and record.module == DocumentModule.INDUSTRYOPS
        and extracted_rtype in _COMPLETE_PDF_INDUSTRYOPS_RESOURCE_TYPES
    )
    if require_complete_pdf:
        head_ctype = (
            str(head_meta.get("ContentType", "") or "").split(";")[0].strip().lower()
        )
        if head_ctype and head_ctype not in {
            "application/pdf",
            "binary/octet-stream",
            "application/octet-stream",
        }:
            _quarantine_record(
                tenant_id=tenant_id,
                record=record,
                scan_status=FileScanStatus.INFECTED,
                reason=f"Object storage Content-Type mismatch: {head_ctype}",
                actor_user_id=actor_user_id,
                actor_membership_id=caller_membership_id,
                ip_address=ip_address,
                user_agent=user_agent,
            )
            raise UnsupportedFileTypeError(
                "Uploaded object Content-Type does not match application/pdf."
            )
    if actual_head_size > policy.max_bytes:
        _quarantine_record(
            tenant_id=tenant_id,
            record=record,
            scan_status=FileScanStatus.SKIPPED,
            reason="Uploaded size exceeded policy ceiling.",
            actor_user_id=actor_user_id,
            actor_membership_id=caller_membership_id,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        raise FileTooLargeError("Uploaded file exceeds policy size ceiling.")

    obj_resp = client.get_object(Bucket=bucket, Key=record.s3_key)
    actual_etag = str(obj_resp.get("ETag", "") or "").strip('"')
    body = obj_resp["Body"]
    try:
        if expected_etag and actual_etag and expected_etag != actual_etag:
            raise LabOpsAPIError(
                "Uploaded object changed during verification; retry confirmation.",
                code="UPLOAD_CONFLICT",
                status_code=409,
            )
        valid_magic, msg, stream_size, checksum = inspect_stream_and_checksum(
            body,
            extension=ext,
            max_bytes=policy.max_bytes,
            require_complete_pdf=require_complete_pdf,
        )
    finally:
        if hasattr(body, "close"):
            body.close()

    if require_complete_pdf and stream_size != actual_head_size:
        valid_magic = False
        msg = "Uploaded PDF stream was truncated relative to storage size."

    if not valid_magic:
        _quarantine_record(
            tenant_id=tenant_id,
            record=record,
            scan_status=FileScanStatus.INFECTED,
            reason=f"Magic-byte signature mismatch: {msg}",
            actor_user_id=actor_user_id,
            actor_membership_id=caller_membership_id,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        raise UnsupportedFileTypeError(
            f"Uploaded file content failed security verification: {msg}"
        )

    size_delta = max(0, stream_size - int(record.size_bytes))
    av_enabled = bool(getattr(settings, "MALWARE_SCAN_ENABLED", False))

    with transaction.atomic():
        locked = (
            FileRecord.objects.select_for_update()
            .filter(tenant_id=tenant_id, id=record.id)
            .first()
        )
        if locked is None:
            raise ResourceNotFoundDomainError("Document record was not found.")
        if locked.upload_status == FileUploadStatus.AVAILABLE:
            return cast(FileRecord, locked)
        if locked.upload_status != FileUploadStatus.PENDING_UPLOAD:
            raise LabOpsAPIError(
                f"Document in status '{locked.upload_status}' cannot be confirmed.",
                code="INVALID_STATE_TRANSITION",
                status_code=409,
            )
        if size_delta > 0:
            assert_entitlement_quota(
                tenant_id=tenant_id,
                entitlement_key="max_storage_bytes",
                requested_delta=size_delta,
                lock_for_update=True,
            )
        locked.size_bytes = stream_size
        locked.sha256_checksum = checksum
        if av_enabled:
            locked.scan_status = FileScanStatus.PENDING
            locked.upload_status = FileUploadStatus.PENDING_UPLOAD
            transaction.on_commit(lambda: _enqueue_av_scan(tenant_id, locked.id))
        else:
            locked.scan_status = FileScanStatus.SKIPPED
            locked.upload_status = FileUploadStatus.AVAILABLE
        locked.save(
            update_fields=[
                "size_bytes",
                "sha256_checksum",
                "scan_status",
                "upload_status",
            ]
        )
        AuditService.log_tenant_event(
            tenant_id=tenant_id,
            action="document.uploaded",
            resource_type="file_record",
            resource_id=locked.id,
            actor_user_id=actor_user_id,
            actor_membership_id=caller_membership_id,
            changes={
                "module": locked.module,
                "size_bytes": locked.size_bytes,
                "sha256_checksum": locked.sha256_checksum,
                "scan_status": locked.scan_status,
                "upload_status": locked.upload_status,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        return cast(FileRecord, locked)


def create_download_url(
    *,
    tenant_id: uuid.UUID,
    file_record_id: uuid.UUID,
    caller_permissions: frozenset[str] | set[str] | None,
    expires_in: int = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS,
    skip_permission_check: bool = False,
    required_module: str | None = None,
    caller_scope: Any | None = None,
    caller_membership_id: uuid.UUID | None = None,
    trusted_internal: bool = False,
) -> PresignedDownloadResult:
    """Issue a 60-300s presigned attachment download URL for clean AVAILABLE files."""
    if active_tenant_id() != tenant_id:
        raise TenantContextMissingError(
            "create_download_url() requires active matching tenant_context()."
        )
    record = FileRecord.objects.filter(tenant_id=tenant_id, id=file_record_id).first()
    if record is None:
        raise ResourceNotFoundDomainError("Document record was not found.")

    if required_module is not None and record.module != required_module:
        raise PermissionDeniedDomainError(
            f"Access is restricted to '{required_module}' documents."
        )

    is_trusted_internal = bool(skip_permission_check or trusted_internal)
    if not is_trusted_internal:
        if caller_permissions is None:
            raise PermissionDeniedDomainError(
                "Caller RBAC permissions are required for document download."
            )
        assert_caller_module_permission(
            module=record.module,
            caller_permissions=caller_permissions,
            write=False,
        )
        authorizer = _MODULE_DOCUMENT_AUTHORIZERS.get(record.module)
        if record.module == DocumentModule.INDUSTRYOPS and authorizer is None:
            raise PermissionDeniedDomainError(
                "IndustryOps document authorization handler is not registered."
            )
        if authorizer is not None:
            authorizer(
                DocumentAuthorizationContext(
                    tenant_id=tenant_id,
                    module=record.module,
                    caller_membership_id=caller_membership_id,
                    caller_scope=caller_scope,
                    write=False,
                    file_record=record,
                    caller_permissions=frozenset(caller_permissions),
                    trusted_internal=False,
                )
            )

    if record.upload_status == FileUploadStatus.QUARANTINED or (
        record.scan_status == FileScanStatus.INFECTED
    ):
        raise LabOpsAPIError(
            "Document is quarantined and blocked from download.",
            code="DOCUMENT_QUARANTINED",
            status_code=403,
        )
    if record.upload_status != FileUploadStatus.AVAILABLE:
        raise LabOpsAPIError(
            f"Document in status '{record.upload_status}' is not downloadable.",
            code="INVALID_STATE_TRANSITION",
            status_code=409,
        )

    bounded_ttl = min(
        MAX_DOWNLOAD_URL_EXPIRY_SECONDS,
        max(MIN_DOWNLOAD_URL_EXPIRY_SECONDS, int(expires_in)),
    )
    client, bucket = _require_configured_s3()
    disposition = f'attachment; filename="{record.original_filename}"'
    signed_url = str(
        client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": bucket,
                "Key": record.s3_key,
                "ResponseContentDisposition": disposition,
                "ResponseContentType": record.mime_type,
            },
            ExpiresIn=bounded_ttl,
        )
    )
    return PresignedDownloadResult(
        file_record=record,
        download_url=signed_url,
        expires_in=bounded_ttl,
    )


def scan_stream_with_clamav(
    data: bytes | bytearray | Iterable[bytes],
) -> tuple[bool, str]:
    """Scan bytes or chunk stream against ClamAV clamd TCP INSTREAM protocol (H07)."""
    host = str(getattr(settings, "CLAMAV_HOST", "") or "").strip()
    port = int(getattr(settings, "CLAMAV_PORT", 3310) or 3310)
    if not host:
        raise ServiceUnavailableDomainError("CLAMAV_HOST is not configured.")

    chunk_size = 65536
    chunks: Iterable[bytes]
    if isinstance(data, (bytes, bytearray)):
        raw_bytes = bytes(data)
        chunks = (
            raw_bytes[idx : idx + chunk_size]
            for idx in range(0, len(raw_bytes), chunk_size)
        )
    else:
        chunks = data

    try:
        with socket.create_connection((host, port), timeout=15) as sock:
            sock.sendall(b"zINSTREAM\0")
            for chunk in chunks:
                if not chunk:
                    continue
                sock.sendall(len(chunk).to_bytes(4, "big") + chunk)
            sock.sendall(b"\x00\x00\x00\x00")
            reply_buf = bytearray()
            while len(reply_buf) < 4096:
                part = sock.recv(4096 - len(reply_buf))
                if not part:
                    break
                reply_buf.extend(part)
                if b"\x00" in part or b"\n" in part:
                    break
    except OSError as exc:
        raise ServiceUnavailableDomainError(
            f"ClamAV daemon communication error: {type(exc).__name__}"
        ) from exc

    reply = (
        bytes(reply_buf).decode("utf-8", errors="replace").replace("\x00", "").strip()
    )
    if reply == "stream: OK":
        return True, "ok"
    if reply.endswith("FOUND"):
        return False, reply
    raise ServiceUnavailableDomainError(
        f"Unexpected ClamAV daemon response: {reply or '<empty>'}"
    )


def store_generated_file(
    *,
    tenant_id: uuid.UUID,
    module: str,
    resource_type: str,
    original_filename: str,
    mime_type: str,
    content: bytes,
    uploaded_by_membership_id: uuid.UUID | None = None,
    allow_auto_tenant_context: bool = False,
) -> FileRecord:
    """Persist server-generated invoice PDF or data export cleanly into S3/DB."""
    validated_tenant = coerce_uuid(tenant_id)
    bound = active_tenant_id()
    is_plat = is_platform_admin_db_context()
    if bound is not None:
        if bound != validated_tenant:
            raise TenantContextMissingError(
                "store_generated_file() tenant_id conflicts with tenant_context()."
            )
    elif not is_plat and not allow_auto_tenant_context:
        raise TenantContextMissingError(
            "store_generated_file() requires active tenant_context() or "
            "platform_admin_db_context()."
        )

    if not content:
        raise ValidationDomainError("Generated file content cannot be empty.")
    safe_name, normalized_mime, _ = validate_upload_metadata(
        original_filename=original_filename,
        mime_type=mime_type,
        size_bytes=len(content),
        allow_zip=True,
    )
    clean_resource = normalize_resource_type(resource_type)
    file_id = generate_uuid7()
    s3_key = (
        f"tenants/{validated_tenant}/{module}/{clean_resource}/{file_id}_{safe_name}"
    )
    checksum = hashlib.sha256(content).hexdigest()

    client, bucket = _require_configured_s3()
    client.put_object(
        Bucket=bucket,
        Key=s3_key,
        Body=content,
        ContentType=normalized_mime,
    )

    rec_kwargs: dict[str, Any] = {
        "id": file_id,
        "tenant_id": validated_tenant,
        "module": module,
        "original_filename": safe_name,
        "s3_key": s3_key,
        "mime_type": normalized_mime,
        "size_bytes": len(content),
        "sha256_checksum": checksum,
        "upload_status": FileUploadStatus.AVAILABLE,
        "scan_status": FileScanStatus.CLEAN,
        "uploaded_by_membership_id": uploaded_by_membership_id,
    }
    try:
        if bound is not None:
            return cast(FileRecord, FileRecord.objects.create(**rec_kwargs))
        if is_plat:
            rec = FileRecord(**rec_kwargs)
            rec.save(using="platform_admin")
            return rec
        with tenant_context(validated_tenant):
            return cast(FileRecord, FileRecord.objects.create(**rec_kwargs))
    except Exception:
        _delete_s3_object_safely(s3_key)
        raise


def read_available_file_bytes(
    *,
    tenant_id: uuid.UUID,
    file_record_id: uuid.UUID,
    required_module: str | None = None,
    max_bytes: int | None = None,
) -> tuple[FileRecord, bytes]:
    """Read an AVAILABLE, non-infected tenant FileRecord from private S3 storage."""
    validated_tenant = coerce_uuid(tenant_id)
    bound = active_tenant_id()
    if bound is not None and coerce_uuid(bound) != validated_tenant:
        raise PermissionDeniedDomainError("Tenant context mismatch reading file.")

    record = cast(
        FileRecord | None,
        FileRecord.objects.for_tenant(validated_tenant)
        .filter(id=coerce_uuid(file_record_id))
        .first(),
    )
    if record is None:
        raise ResourceNotFoundDomainError("Referenced file record was not found.")
    if required_module is not None and record.module != required_module:
        raise ValidationDomainError(
            f"File record does not belong to the '{required_module}' module."
        )
    if record.upload_status != FileUploadStatus.AVAILABLE:
        raise ValidationDomainError(
            "File upload must be confirmed and scanned before reading."
        )
    if record.scan_status == FileScanStatus.INFECTED:
        raise ValidationDomainError("Infected files cannot be processed.")
    if max_bytes is not None and record.size_bytes > max_bytes:
        raise FileTooLargeError(
            f"File exceeds maximum allowed size ({max_bytes} bytes)."
        )

    cfg = get_object_storage_config()
    if cfg is None:
        raise ServiceUnavailableDomainError(
            "Object storage is not configured; cannot read uploaded file."
        )

    client = create_s3_client(cfg)
    try:
        response = client.get_object(Bucket=cfg.bucket_name, Key=record.s3_key)
    except ClientError as exc:
        raise ResourceNotFoundDomainError(
            "Stored object payload could not be retrieved from private storage."
        ) from exc

    body = response["Body"]
    chunks: list[bytes] = []
    total_read = 0
    try:
        while True:
            chunk = body.read(65536)
            if not chunk:
                break
            total_read += len(chunk)
            if max_bytes is not None and total_read > max_bytes:
                raise FileTooLargeError(
                    "Stored file stream exceeds maximum allowed size "
                    f"({max_bytes} bytes)."
                )
            chunks.append(chunk)
    finally:
        body.close()
    return record, b"".join(chunks)
