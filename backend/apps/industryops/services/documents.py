"""IndustryOps FileRecord authorization, upload & download services (D-04)."""

from __future__ import annotations

import uuid
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from pathlib import Path
from typing import Final, cast

from django.db import IntegrityError, transaction
from django.db.models import Q

from apps.audit.models import AuditLog
from apps.audit.services import AuditService
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    UnsupportedFileTypeError,
    ValidationDomainError,
)
from apps.core.tenancy import coerce_uuid
from apps.documents.models import (
    DocumentModule,
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.documents.services import (
    DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS,
    DocumentAuthorizationContext,
    PresignedDownloadResult,
    PresignedUploadResult,
    confirm_uploaded_document,
    create_download_url,
    create_presigned_upload,
)
from apps.documents.validators import (
    ALLOWED_FILE_POLICIES,
    SAFE_RESOURCE_TYPE_RE,
    coerce_domain_uuid,
)
from apps.industryops.exceptions import DuplicateResourceError
from apps.industryops.models import (
    Company,
    IndustryDocument,
    MouAgreement,
    StudentInternship,
)
from apps.industryops.services.access import (
    COMPANY_VIEW_PERMISSIONS,
    COMPANY_WRITE_PERMISSIONS,
    INTERNSHIP_DOCUMENT_MANAGE_PERMISSIONS,
    INTERNSHIP_MANAGE_PERMISSIONS,
    MOU_DOCUMENT_MANAGE_PERMISSIONS,
    MOU_WRITE_PERMISSIONS,
    SPONSORED_PROJECT_MANAGE_PERMISSIONS,
    assert_has_any_permission,
    assert_mou_in_scope,
    assert_no_owned_only_internship_scope,
    assert_no_owned_only_sponsored_project_scope,
    assert_student_internship_in_scope,
    get_company_for_scope,
    get_mou_for_scope,
    get_sponsored_project_for_scope,
    get_student_internship_for_scope,
    require_active_membership,
    require_matching_tenant,
    require_writable_subscription,
    run_model_clean,
)
from apps.organizations.models import ScopeLevel
from apps.permissions.evaluator import ScopeResolver

MAX_INDUSTRY_DOCUMENT_TITLE_LENGTH: Final[int] = 160
COMPANY_DOC_RESOURCE_TYPE: Final[str] = "company"
MOU_SIGNED_DOCUMENT_RESOURCE_TYPE: Final[str] = "mou"
INTERNSHIP_CERTIFICATE_RESOURCE_TYPE: Final[str] = "student_internship"
SPONSORED_PROJECT_SOW_RESOURCE_TYPE: Final[str] = "sponsored_project"
_PDF_ALLOWED_MIME_TYPES: Final[frozenset[str]] = frozenset({"application/pdf"})
_ALLOWED_COMPANY_RESOURCE_TYPES: Final[frozenset[str]] = frozenset(
    {"company", "companies", "industry_document", "industry_documents"}
)
_MOU_RESOURCE_TYPES: Final[frozenset[str]] = frozenset(
    {"mou", "mous", "mou_agreement", "mou_agreements"}
)
_SPONSORED_PROJECT_RESOURCE_TYPES: Final[frozenset[str]] = frozenset(
    {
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
_INTERNSHIP_RESOURCE_TYPES: Final[frozenset[str]] = frozenset(
    {
        "internship",
        "internships",
        "student_internship",
        "student_internships",
        "certificate",
    }
)
_ALL_KNOWN_INDUSTRYOPS_RESOURCE_TYPES: Final[frozenset[str]] = (
    _ALLOWED_COMPANY_RESOURCE_TYPES
    | _MOU_RESOURCE_TYPES
    | _INTERNSHIP_RESOURCE_TYPES
    | _SPONSORED_PROJECT_RESOURCE_TYPES
)

__all__ = [
    "COMPANY_DOC_RESOURCE_TYPE",
    "CompanyDocumentDownloadResult",
    "INTERNSHIP_CERTIFICATE_RESOURCE_TYPE",
    "MAX_INDUSTRY_DOCUMENT_TITLE_LENGTH",
    "MOU_SIGNED_DOCUMENT_RESOURCE_TYPE",
    "SPONSORED_PROJECT_SOW_RESOURCE_TYPE",
    "SponsoredProjectSowConfirmResult",
    "SponsoredProjectSowDownloadResult",
    "assert_pdf_only_upload_metadata",
    "attach_company_document",
    "authorize_industryops_document_access",
    "confirm_sponsored_project_sow_upload",
    "create_company_document_download_url",
    "create_company_document_upload_url",
    "create_internship_certificate_download_url",
    "create_internship_certificate_upload_url",
    "create_mou_signed_document_download_url",
    "create_mou_signed_document_upload_url",
    "create_sponsored_project_sow_download_url",
    "create_sponsored_project_sow_upload_url",
    "validate_industryops_file_for_linking",
    "validate_internship_certificate_pdf_for_linking",
    "validate_signed_mou_pdf_for_linking",
    "validate_sow_pdf_for_linking",
]


def assert_pdf_only_upload_metadata(
    *,
    original_filename: str,
    mime_type: str,
    document_label: str = "Signed MoU agreements",
) -> None:
    """Enforce strict PDF-only rule (.pdf extension + application/pdf MIME)."""
    clean_name = original_filename.strip() if isinstance(original_filename, str) else ""
    ext = Path(clean_name).suffix.lower() if clean_name else ""
    clean_mime = (
        mime_type.split(";", 1)[0].strip().lower() if isinstance(mime_type, str) else ""
    )
    if ext != ".pdf":
        raise UnsupportedFileTypeError(
            f"{document_label} must be uploaded as PDF files (.pdf extension)."
        )
    if clean_mime not in _PDF_ALLOWED_MIME_TYPES:
        raise UnsupportedFileTypeError(
            f"{document_label} must carry the application/pdf MIME type."
        )


@dataclass(frozen=True, slots=True)
class CompanyDocumentDownloadResult:
    """Short-lived signed attachment payload returned for an IndustryDocument."""

    document: IndustryDocument
    download: PresignedDownloadResult


@dataclass(frozen=True, slots=True)
class SponsoredProjectSowConfirmResult:
    """Confirmed SOW PDF FileRecord and dedicated IndustryDocument association."""

    document: IndustryDocument
    file_record: FileRecord


@dataclass(frozen=True, slots=True)
class SponsoredProjectSowDownloadResult:
    """Short-lived signed SOW attachment payload returned for a SponsoredProject."""

    document: IndustryDocument
    download: PresignedDownloadResult


def _parse_industryops_s3_key(
    record: FileRecord,
    *,
    expected_tenant_id: uuid.UUID | None = None,
) -> tuple[str, str, bool]:
    """Validate and extract resource_type from a canonical IndustryOps S3 key."""
    raw_key = getattr(record, "s3_key", None)
    if not isinstance(raw_key, str) or not raw_key or raw_key.strip() != raw_key:
        return "", "missing or malformed storage key", False
    if "\\" in raw_key or "\x00" in raw_key or "?" in raw_key or "#" in raw_key:
        return "", "disallowed characters in storage key", False
    parts = raw_key.split("/")
    if len(parts) != 5:
        return (
            "",
            "storage key must include tenant, module, resource type, and object name",
            False,
        )
    prefix, raw_tenant, raw_module, raw_resource, raw_object = parts
    if prefix != "tenants":
        return "", "storage key must start with 'tenants/'", False
    if not raw_tenant or raw_tenant.strip() != raw_tenant:
        return "", "malformed tenant identifier in storage key", False
    try:
        key_tenant = uuid.UUID(raw_tenant)
    except (ValueError, TypeError, AttributeError):
        return "", "invalid tenant UUID in storage key", False
    if raw_tenant.lower() != str(key_tenant):
        return "", "non-canonical tenant UUID in storage key", False

    record_tid = getattr(record, "tenant_id", None)
    if expected_tenant_id is not None and key_tenant != coerce_uuid(expected_tenant_id):
        return "", "storage key tenant does not match caller tenant", True
    if record_tid is not None and key_tenant != coerce_uuid(record_tid):
        return "", "storage key tenant does not match record tenant", True

    if (
        not raw_module
        or raw_module.strip() != raw_module
        or raw_module.lower() != str(DocumentModule.INDUSTRYOPS).lower()
    ):
        return "", "storage key module does not match industryops", False
    if not raw_resource or raw_resource.strip() != raw_resource:
        return "", "missing or empty resource type in storage key", False
    if raw_resource in {".", ".."} or not SAFE_RESOURCE_TYPE_RE.match(raw_resource):
        return "", f"invalid resource type segment '{raw_resource}'", False
    if (
        not raw_object
        or raw_object.strip() != raw_object
        or raw_object in {".", ".."}
        or any(ch.isspace() for ch in raw_object)
    ):
        return "", "missing or invalid object filename in storage key", False
    return raw_resource, "", False


def _extract_s3_resource_type(
    record: FileRecord,
    *,
    expected_tenant_id: uuid.UUID | None = None,
) -> str:
    resource_type, reason, is_tenant_mismatch = _parse_industryops_s3_key(
        record, expected_tenant_id=expected_tenant_id
    )
    if reason or is_tenant_mismatch:
        return ""
    return resource_type


def _collect_linked_mou_records(
    *,
    tenant_id: uuid.UUID,
    record: FileRecord,
) -> tuple[bool, list[MouAgreement]]:
    """Return `(is_mou_document, linked_mous)` for signed or tagged MoU PDFs."""
    mous_by_id: dict[uuid.UUID, MouAgreement] = {
        mou.id: mou
        for mou in MouAgreement.objects.for_tenant(tenant_id).filter(
            signed_document_id=record.id
        )
    }
    doc_mou_ids = {
        mid
        for mid in IndustryDocument.objects.for_tenant(tenant_id)
        .filter(file_record_id=record.id, mou_id__isnull=False)
        .values_list("mou_id", flat=True)
        if mid is not None
    }
    if doc_mou_ids:
        for mou in MouAgreement.objects.for_tenant(tenant_id).filter(
            id__in=doc_mou_ids
        ):
            mous_by_id.setdefault(mou.id, mou)

    s3_rtype = _extract_s3_resource_type(record, expected_tenant_id=tenant_id).lower()
    is_mou_doc = bool(mous_by_id) or (s3_rtype in _MOU_RESOURCE_TYPES)
    return is_mou_doc, list(mous_by_id.values())


def _collect_linked_internship_certificate_records(
    *,
    tenant_id: uuid.UUID,
    record: FileRecord,
) -> tuple[bool, list[StudentInternship]]:
    """Return `(is_certificate_doc, linked_internships)` for certificate PDFs."""
    linked_internships = list(
        StudentInternship.objects.for_tenant(tenant_id).filter(
            certificate_file_id=record.id
        )
    )
    s3_rtype = _extract_s3_resource_type(record, expected_tenant_id=tenant_id).lower()
    is_cert_doc = bool(linked_internships) or (s3_rtype in _INTERNSHIP_RESOURCE_TYPES)
    return is_cert_doc, linked_internships


def _collect_linked_sow_project_ids(
    *,
    tenant_id: uuid.UUID,
    record: FileRecord,
    s3_rtype: str | None = None,
) -> tuple[bool, list[uuid.UUID]]:
    """Return `(is_sow_doc, linked_sponsored_project_ids)` for SOW PDFs."""
    raw_rows = (
        IndustryDocument.objects.for_tenant(tenant_id)
        .filter(file_record_id=record.id, sponsored_project_id__isnull=False)
        .values_list("sponsored_project_id", flat=True)
    )
    sp_ids: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()
    for item in raw_rows:
        candidate = (
            item
            if isinstance(item, uuid.UUID)
            else getattr(item, "sponsored_project_id", None)
        )
        if candidate is None and not hasattr(item, "id"):
            candidate = item
        if candidate is not None:
            uid = coerce_uuid(candidate)
            if uid not in seen:
                seen.add(uid)
                sp_ids.append(uid)

    resolved_rtype = (
        s3_rtype.strip().lower()
        if s3_rtype is not None
        else _extract_s3_resource_type(record, expected_tenant_id=tenant_id).lower()
    )
    is_sow_doc = bool(sp_ids) or (resolved_rtype in _SPONSORED_PROJECT_RESOURCE_TYPES)
    return is_sow_doc, sp_ids


def _authorize_linked_company_records(
    *,
    tenant_id: uuid.UUID,
    record: FileRecord,
    scope: ScopeResolver,
    enforce_company_scope: bool = True,
) -> bool:
    """Enforce company scope strictly on pure non-MoU, non-SOW company documents."""
    linked_docs = [
        doc
        for doc in IndustryDocument.objects.for_tenant(tenant_id).filter(
            file_record_id=record.id,
            mou_id__isnull=True,
            sponsored_project_id__isnull=True,
        )
        if getattr(doc, "mou_id", None) is None
        and getattr(doc, "sponsored_project_id", None) is None
        and getattr(doc, "company_id", None) is not None
    ]
    if not linked_docs:
        return False

    if enforce_company_scope:
        company_ids = {coerce_uuid(doc.company_id) for doc in linked_docs}
        for cid in company_ids:
            get_company_for_scope(
                tenant_id=tenant_id,
                company_id=cid,
                scope=scope,
                action_label="Accessing this partner document",
            )
    return True


def _assert_file_not_linked_elsewhere(
    *,
    tenant_id: uuid.UUID,
    record: FileRecord,
    allowed_sow_project_id: uuid.UUID | None = None,
) -> None:
    """Prevent re-confirming or attaching a FileRecord across targets."""
    is_mou_doc, linked_mous = _collect_linked_mou_records(
        tenant_id=tenant_id, record=record
    )
    if linked_mous or (is_mou_doc and allowed_sow_project_id is not None):
        raise DuplicateResourceError(
            "This file record is already attached to an MoU agreement."
        )
    linked_certs = list(
        StudentInternship.objects.for_tenant(tenant_id).filter(
            certificate_file_id=record.id
        )
    )
    if linked_certs:
        raise DuplicateResourceError(
            "This file record is already attached to a student internship."
        )
    existing_docs = list(
        IndustryDocument.objects.for_tenant(tenant_id).filter(file_record_id=record.id)
    )
    for doc in existing_docs:
        sp_id = getattr(doc, "sponsored_project_id", None)
        if allowed_sow_project_id is not None and sp_id is not None:
            if coerce_uuid(sp_id) != coerce_uuid(allowed_sow_project_id):
                raise DuplicateResourceError(
                    "This SOW file record is already attached to another "
                    "sponsored project."
                )
        elif (
            getattr(doc, "company_id", None) is not None
            or getattr(doc, "mou_id", None) is not None
            or sp_id is not None
        ):
            raise DuplicateResourceError(
                "This file record is already attached to another IndustryOps entity."
            )


def authorize_industryops_document_access(
    auth_ctx: DocumentAuthorizationContext,
) -> None:
    """Enforce IndustryOps RBAC & entity scope on shared and module document routes."""
    if auth_ctx.tenant_id is None:
        raise PermissionDeniedDomainError(
            "Tenant context is required for IndustryOps documents."
        )
    validated_tenant = coerce_uuid(auth_ctx.tenant_id)

    if not auth_ctx.trusted_internal:
        if auth_ctx.caller_scope is None:
            raise PermissionDeniedDomainError(
                "Institutional workspace scope is required for IndustryOps documents."
            )
        if auth_ctx.caller_membership_id is None:
            raise PermissionDeniedDomainError(
                "Active institutional membership is required for IndustryOps documents."
            )
        if auth_ctx.caller_permissions is None:
            raise PermissionDeniedDomainError(
                "Caller RBAC permissions are required for IndustryOps documents."
            )
        scope_obj = auth_ctx.caller_scope
        if getattr(scope_obj, "scope_level", None) not in ScopeLevel.values:
            raise PermissionDeniedDomainError(
                "Valid institutional workspace scope is required for "
                "IndustryOps documents."
            )
        scope_membership = getattr(scope_obj, "membership", None)
        if scope_membership is not None:
            mem_tid = getattr(scope_membership, "tenant_id", None)
            if mem_tid is None or coerce_uuid(mem_tid) != validated_tenant:
                raise PermissionDeniedDomainError(
                    "Workspace scope tenant does not match target tenant."
                )
            mem_id = getattr(scope_membership, "id", None)
            if mem_id is None or coerce_uuid(mem_id) != coerce_uuid(
                auth_ctx.caller_membership_id
            ):
                raise PermissionDeniedDomainError(
                    "Workspace scope membership does not match caller membership."
                )

    rtype = (auth_ctx.resource_type or "").strip().lower()
    if auth_ctx.write and not auth_ctx.trusted_internal:
        if auth_ctx.file_record is not None:
            rec_tid = getattr(auth_ctx.file_record, "tenant_id", None)
            if rec_tid is not None and coerce_uuid(rec_tid) != validated_tenant:
                raise PermissionDeniedDomainError(
                    "Document record does not belong to the active tenant."
                )
            if (
                getattr(auth_ctx.file_record, "module", None)
                != DocumentModule.INDUSTRYOPS
            ):
                raise ValidationDomainError(
                    "Only INDUSTRYOPS module documents are permitted here."
                )
            parsed_rtype, key_reason, is_tenant_mismatch = _parse_industryops_s3_key(
                auth_ctx.file_record,
                expected_tenant_id=validated_tenant,
            )
            if is_tenant_mismatch:
                raise PermissionDeniedDomainError(
                    "Document storage key does not belong to the active tenant."
                )
            if key_reason or not parsed_rtype:
                raise ValidationDomainError(
                    f"Malformed or missing IndustryOps storage identity ({key_reason})."
                )
            if not rtype or rtype != parsed_rtype:
                raise ValidationDomainError(
                    "IndustryOps document resource type does not match storage key."
                )

        if rtype in _MOU_RESOURCE_TYPES:
            assert_has_any_permission(
                auth_ctx.caller_permissions,
                MOU_WRITE_PERMISSIONS,
                detail=(
                    "Uploading MoU documents requires "
                    "industryops.mous.manage permission."
                ),
            )
            if auth_ctx.file_record is not None:
                assert_pdf_only_upload_metadata(
                    original_filename=auth_ctx.file_record.original_filename,
                    mime_type=auth_ctx.file_record.mime_type,
                )
            elif auth_ctx.original_filename or auth_ctx.mime_type:
                assert_pdf_only_upload_metadata(
                    original_filename=auth_ctx.original_filename,
                    mime_type=auth_ctx.mime_type,
                )
        elif rtype in _SPONSORED_PROJECT_RESOURCE_TYPES:
            assert_has_any_permission(
                auth_ctx.caller_permissions,
                SPONSORED_PROJECT_MANAGE_PERMISSIONS,
                detail=(
                    "Uploading Statement of Work (SOW) documents requires "
                    "industryops.sponsored_projects.manage permission."
                ),
            )
            if not auth_ctx.dedicated_module_route:
                raise ValidationDomainError(
                    "Statement of Work (SOW) uploads and confirmations must use "
                    "dedicated /api/v1/industryops/sponsored-projects/"
                    "{sponsored_project_id}/sow/ endpoints."
                )
            assert_no_owned_only_sponsored_project_scope(
                scope=cast(ScopeResolver | None, auth_ctx.caller_scope),
                action_label="Managing Statement of Work (SOW) documents",
            )
            if auth_ctx.file_record is not None:
                assert_pdf_only_upload_metadata(
                    original_filename=auth_ctx.file_record.original_filename,
                    mime_type=auth_ctx.file_record.mime_type,
                    document_label="Sponsored project Statement of Work (SOW) files",
                )
            else:
                assert_pdf_only_upload_metadata(
                    original_filename=auth_ctx.original_filename,
                    mime_type=auth_ctx.mime_type,
                    document_label="Sponsored project Statement of Work (SOW) files",
                )
        elif rtype in _INTERNSHIP_RESOURCE_TYPES:
            assert_has_any_permission(
                auth_ctx.caller_permissions,
                INTERNSHIP_DOCUMENT_MANAGE_PERMISSIONS,
                detail=(
                    "Uploading internship documents requires "
                    "industryops.internships.manage permission."
                ),
            )
            assert_no_owned_only_internship_scope(
                scope=cast(ScopeResolver | None, auth_ctx.caller_scope),
                action_label="Uploading internship completion certificates",
            )
            if auth_ctx.file_record is not None:
                assert_pdf_only_upload_metadata(
                    original_filename=auth_ctx.file_record.original_filename,
                    mime_type=auth_ctx.file_record.mime_type,
                    document_label="Internship completion certificates",
                )
            elif auth_ctx.original_filename or auth_ctx.mime_type:
                assert_pdf_only_upload_metadata(
                    original_filename=auth_ctx.original_filename,
                    mime_type=auth_ctx.mime_type,
                    document_label="Internship completion certificates",
                )
        elif rtype in _ALLOWED_COMPANY_RESOURCE_TYPES:
            assert_has_any_permission(
                auth_ctx.caller_permissions,
                COMPANY_WRITE_PERMISSIONS,
                detail=(
                    "Uploading partner company documents requires "
                    "industryops.companies.manage permission."
                ),
            )
        else:
            raise ValidationDomainError(
                "Unsupported IndustryOps document resource_type "
                f"'{auth_ctx.resource_type}'."
            )

    target_resource_id: uuid.UUID | None = (
        coerce_domain_uuid(auth_ctx.resource_id, field_label="resource_id")
        if auth_ctx.resource_id is not None
        else None
    )

    scope = cast(ScopeResolver | None, auth_ctx.caller_scope)

    if auth_ctx.write:
        if (
            not auth_ctx.trusted_internal
            and target_resource_id is not None
            and rtype in _MOU_RESOURCE_TYPES
        ):
            get_mou_for_scope(
                tenant_id=validated_tenant,
                mou_id=target_resource_id,
                scope=scope,
                action_label="Uploading signed documents for this MoU",
            )
        if (
            not auth_ctx.trusted_internal
            and target_resource_id is not None
            and rtype in _INTERNSHIP_RESOURCE_TYPES
        ):
            get_student_internship_for_scope(
                tenant_id=validated_tenant,
                internship_id=target_resource_id,
                scope=scope,
                action_label=(
                    "Uploading completion certificates for this student internship"
                ),
            )
        if not auth_ctx.trusted_internal and rtype in _SPONSORED_PROJECT_RESOURCE_TYPES:
            if target_resource_id is None:
                raise ValidationDomainError(
                    "sponsored_project_id target is required for SOW document routes."
                )
            get_sponsored_project_for_scope(
                tenant_id=validated_tenant,
                sponsored_project_id=target_resource_id,
                scope=scope,
                action_label=(
                    "Managing Statement of Work (SOW) for this sponsored project"
                ),
            )
            if auth_ctx.file_record is not None and (
                getattr(auth_ctx.file_record, "upload_status", None)
                == FileUploadStatus.AVAILABLE
                or bool(getattr(auth_ctx.file_record, "sha256_checksum", ""))
            ):
                _assert_file_not_linked_elsewhere(
                    tenant_id=validated_tenant,
                    record=auth_ctx.file_record,
                    allowed_sow_project_id=target_resource_id,
                )
            return

        if scope is None or scope.scope_level == ScopeLevel.TENANT:
            return
        if auth_ctx.file_record is not None and (
            getattr(auth_ctx.file_record, "upload_status", None)
            == FileUploadStatus.AVAILABLE
            or bool(getattr(auth_ctx.file_record, "sha256_checksum", ""))
        ):
            linked_mou, linked_mous = _collect_linked_mou_records(
                tenant_id=validated_tenant,
                record=auth_ctx.file_record,
            )
            if linked_mou:
                for mou in linked_mous:
                    assert_mou_in_scope(
                        tenant_id=validated_tenant,
                        mou=mou,
                        scope=scope,
                        action_label="Modifying signed documents for this MoU",
                    )
            linked_cert, linked_internships = (
                _collect_linked_internship_certificate_records(
                    tenant_id=validated_tenant,
                    record=auth_ctx.file_record,
                )
            )
            if linked_cert:
                for internship in linked_internships:
                    assert_student_internship_in_scope(
                        tenant_id=validated_tenant,
                        internship=internship,
                        scope=scope,
                        action_label=(
                            "Modifying completion certificates for this internship"
                        ),
                    )
            is_sow_doc, linked_sow_ids = _collect_linked_sow_project_ids(
                tenant_id=validated_tenant,
                record=auth_ctx.file_record,
            )
            if is_sow_doc:
                raise ValidationDomainError(
                    "SOW files can only be modified through dedicated "
                    "sponsored-project SOW endpoints."
                )
            if linked_sow_ids:
                for sp_id in linked_sow_ids:
                    get_sponsored_project_for_scope(
                        tenant_id=validated_tenant,
                        sponsored_project_id=sp_id,
                        scope=scope,
                        action_label=(
                            "Modifying SOW documents for this sponsored project"
                        ),
                    )
            _authorize_linked_company_records(
                tenant_id=validated_tenant,
                record=auth_ctx.file_record,
                scope=scope,
            )
        if target_resource_id is None:
            return
        if rtype in _MOU_RESOURCE_TYPES:
            return
        if not rtype or rtype in _ALLOWED_COMPANY_RESOURCE_TYPES:
            get_company_for_scope(
                tenant_id=validated_tenant,
                company_id=target_resource_id,
                scope=scope,
                action_label="Uploading documents for this partner company",
            )
            return
        return

    record = auth_ctx.file_record
    if record is None:
        if auth_ctx.trusted_internal:
            return
        raise PermissionDeniedDomainError(
            "Verified document record is required to download IndustryOps files."
        )

    s3_rtype = ""
    if not auth_ctx.trusted_internal:
        rec_tid = getattr(record, "tenant_id", None)
        if rec_tid is not None and coerce_uuid(rec_tid) != validated_tenant:
            raise PermissionDeniedDomainError(
                "Document record does not belong to the active tenant."
            )
        rec_module = getattr(record, "module", None)
        if rec_module is not None and rec_module != DocumentModule.INDUSTRYOPS:
            raise ValidationDomainError(
                "Only INDUSTRYOPS module documents are permitted here."
            )
        parsed_rtype, key_reason, is_tenant_mismatch = _parse_industryops_s3_key(
            record,
            expected_tenant_id=validated_tenant,
        )
        if is_tenant_mismatch:
            raise PermissionDeniedDomainError(
                "Document storage key does not belong to the active tenant."
            )
        if key_reason or not parsed_rtype:
            raise ValidationDomainError(
                f"Malformed or missing IndustryOps storage identity ({key_reason})."
            )
        s3_rtype = parsed_rtype.strip().lower()
        if s3_rtype not in _ALL_KNOWN_INDUSTRYOPS_RESOURCE_TYPES:
            raise ValidationDomainError(
                f"Unsupported IndustryOps document resource_type '{parsed_rtype}'."
            )

    is_sow_doc, linked_sow_project_ids = _collect_linked_sow_project_ids(
        tenant_id=validated_tenant,
        record=record,
        s3_rtype=s3_rtype or None,
    )
    is_mou_doc, linked_mous = _collect_linked_mou_records(
        tenant_id=validated_tenant,
        record=record,
    )
    is_cert_doc, linked_internships = _collect_linked_internship_certificate_records(
        tenant_id=validated_tenant,
        record=record,
    )

    if auth_ctx.trusted_internal:
        return

    if is_sow_doc:
        assert_has_any_permission(
            auth_ctx.caller_permissions,
            SPONSORED_PROJECT_MANAGE_PERMISSIONS,
            detail=(
                "Downloading Statement of Work (SOW) documents requires "
                "industryops.sponsored_projects.manage permission."
            ),
        )
        assert_no_owned_only_sponsored_project_scope(
            scope=scope,
            action_label="Accessing this Statement of Work (SOW) document",
        )
        if not linked_sow_project_ids:
            raise PermissionDeniedDomainError(
                "Unlinked Statement of Work (SOW) files cannot be downloaded directly."
            )
        for sp_id in linked_sow_project_ids:
            get_sponsored_project_for_scope(
                tenant_id=validated_tenant,
                sponsored_project_id=sp_id,
                scope=scope,
                action_label="Accessing this Statement of Work (SOW) document",
            )

    if is_mou_doc:
        assert_has_any_permission(
            auth_ctx.caller_permissions,
            MOU_DOCUMENT_MANAGE_PERMISSIONS,
            detail=(
                "Accessing signed MoU documents requires "
                "industryops.mous.manage permission."
            ),
        )
        assert scope is not None
        if not linked_mous:
            raise PermissionDeniedDomainError(
                "Unlinked signed MoU files cannot be downloaded directly."
            )
        for mou in linked_mous:
            assert_mou_in_scope(
                tenant_id=validated_tenant,
                mou=mou,
                scope=scope,
                action_label="Accessing this signed MoU document",
            )

    if is_cert_doc:
        assert_has_any_permission(
            auth_ctx.caller_permissions,
            INTERNSHIP_DOCUMENT_MANAGE_PERMISSIONS,
            detail=(
                "Accessing internship completion certificates requires "
                "industryops.internships.manage permission."
            ),
        )
        assert_no_owned_only_internship_scope(
            scope=scope,
            action_label="Accessing this internship completion certificate",
        )
        if not linked_internships:
            raise PermissionDeniedDomainError(
                "Unlinked internship certificate files cannot be downloaded directly."
            )
        for internship in linked_internships:
            assert_student_internship_in_scope(
                tenant_id=validated_tenant,
                internship=internship,
                scope=scope,
                action_label="Accessing this internship completion certificate",
            )

    assert scope is not None
    if is_sow_doc or is_mou_doc or is_cert_doc:
        if scope.scope_level != ScopeLevel.TENANT:
            _authorize_linked_company_records(
                tenant_id=validated_tenant,
                record=record,
                scope=scope,
            )
        return

    assert_has_any_permission(
        auth_ctx.caller_permissions,
        COMPANY_VIEW_PERMISSIONS,
        detail=(
            "Downloading partner company documents requires "
            "industryops.companies.view permission."
        ),
    )
    matched_any = _authorize_linked_company_records(
        tenant_id=validated_tenant,
        record=record,
        scope=scope,
        enforce_company_scope=scope.scope_level != ScopeLevel.TENANT,
    )
    if not matched_any:
        raise PermissionDeniedDomainError(
            "Unlinked IndustryOps files cannot be downloaded directly."
        )


def validate_signed_mou_pdf_for_linking(
    *,
    tenant_id: uuid.UUID,
    file_record_id: uuid.UUID,
    lock_for_update: bool = False,
    scope: ScopeResolver | None = None,
    caller_membership_id: uuid.UUID | None = None,
    exclude_mou_id: uuid.UUID | None = None,
    trusted_internal: bool = False,
) -> FileRecord:
    """Validate an AVAILABLE IndustryOps PDF FileRecord before linking to an MoU."""
    validated_tenant = require_matching_tenant(tenant_id)
    record = validate_industryops_file_for_linking(
        tenant_id=validated_tenant,
        file_record_id=file_record_id,
        lock_for_update=lock_for_update,
        scope=scope,
        caller_membership_id=caller_membership_id,
        check_unlinked_ownership=False,
        allowed_resource_types=_MOU_RESOURCE_TYPES | _ALLOWED_COMPANY_RESOURCE_TYPES,
        ensure_unattached=False,
        trusted_internal=trusted_internal,
    )
    assert_pdf_only_upload_metadata(
        original_filename=record.original_filename,
        mime_type=record.mime_type,
    )
    if (record.size_bytes or 0) <= 0:
        raise ValidationDomainError("Signed MoU PDF file cannot be empty.")

    other_mou_qs = MouAgreement.objects.for_tenant(validated_tenant).filter(
        signed_document_id=record.id
    )
    if exclude_mou_id is not None:
        other_mou_qs = other_mou_qs.exclude(id=coerce_uuid(exclude_mou_id))
    if other_mou_qs.exists():
        raise DuplicateResourceError(
            "This PDF file is already linked as the signed agreement of another MoU."
        )

    other_ind_qs = IndustryDocument.objects.for_tenant(validated_tenant).filter(
        file_record_id=record.id
    )
    if exclude_mou_id is not None:
        other_ind_qs = other_ind_qs.filter(~Q(mou_id=coerce_uuid(exclude_mou_id)))
    if (
        other_ind_qs.exists()
        or StudentInternship.objects.for_tenant(validated_tenant)
        .filter(certificate_file_id=record.id)
        .exists()
    ):
        raise DuplicateResourceError(
            "This file record is already attached to another IndustryOps entity."
        )

    if (
        not trusted_internal
        and scope is not None
        and scope.scope_level != ScopeLevel.TENANT
    ):
        already_this_mou = exclude_mou_id is not None and (
            MouAgreement.objects.for_tenant(validated_tenant)
            .filter(id=coerce_uuid(exclude_mou_id), signed_document_id=record.id)
            .exists()
            or IndustryDocument.objects.for_tenant(validated_tenant)
            .filter(mou_id=coerce_uuid(exclude_mou_id), file_record_id=record.id)
            .exists()
        )
        if not already_this_mou and (
            caller_membership_id is None
            or record.uploaded_by_membership_id != coerce_uuid(caller_membership_id)
        ):
            raise PermissionDeniedDomainError(
                "Signed MoU PDFs uploaded outside this MoU cannot be linked "
                "across users without TENANT scope."
            )
    return record


def validate_industryops_file_for_linking(
    *,
    tenant_id: uuid.UUID,
    file_record_id: uuid.UUID,
    lock_for_update: bool = False,
    scope: ScopeResolver | None = None,
    caller_membership_id: uuid.UUID | None = None,
    check_unlinked_ownership: bool = False,
    exclude_company_id: uuid.UUID | None = None,
    allowed_resource_types: AbstractSet[str] | None = None,
    ensure_unattached: bool = True,
    allow_pending_confirmed_upload: bool = False,
    trusted_internal: bool = False,
) -> FileRecord:
    """Validate an INDUSTRYOPS FileRecord before attaching."""
    validated_tenant = require_matching_tenant(tenant_id)
    qs = FileRecord.objects.for_tenant(validated_tenant)
    if lock_for_update:
        qs = qs.select_for_update()
    record = qs.filter(id=file_record_id).first()
    if record is None:
        raise ResourceNotFoundDomainError("Referenced file record was not found.")
    if record.upload_status == FileUploadStatus.QUARANTINED or (
        record.scan_status == FileScanStatus.INFECTED
    ):
        raise LabOpsAPIError(
            "Quarantined or infected file records cannot be attached "
            "to IndustryOps records.",
            code="DOCUMENT_QUARANTINED",
            status_code=403,
        )
    if record.module != DocumentModule.INDUSTRYOPS:
        raise ValidationDomainError(
            "Only INDUSTRYOPS module file uploads can be linked to IndustryOps records."
        )
    if allow_pending_confirmed_upload:
        if record.upload_status == FileUploadStatus.PENDING_UPLOAD:
            if not (record.sha256_checksum or "").strip():
                raise ValidationDomainError(
                    "Referenced file upload must complete content verification "
                    "before linking."
                )
        elif record.upload_status != FileUploadStatus.AVAILABLE:
            raise ValidationDomainError(
                "Referenced file upload must be confirmed AVAILABLE before attaching."
            )
    elif record.upload_status != FileUploadStatus.AVAILABLE:
        raise ValidationDomainError(
            "Referenced file upload must be confirmed AVAILABLE before attaching."
        )
    if allowed_resource_types is not None:
        actual_rtype = _extract_s3_resource_type(
            record, expected_tenant_id=validated_tenant
        )
        normalized_allowed = {rt.strip().lower() for rt in allowed_resource_types if rt}
        if actual_rtype not in normalized_allowed:
            raise ValidationDomainError(
                "Uploaded file resource path is not valid for "
                "this partner company entity."
            )
    filename_val = (
        record.original_filename if isinstance(record.original_filename, str) else ""
    )
    file_ext = Path(filename_val.strip()).suffix.lower()
    if not file_ext or file_ext not in ALLOWED_FILE_POLICIES:
        raise ValidationDomainError(
            f"File extension '{file_ext or '<none>'}' is not permitted "
            "for IndustryOps documents."
        )

    if (
        check_unlinked_ownership
        and not trusted_internal
        and scope is not None
        and scope.scope_level != ScopeLevel.TENANT
    ):
        already_same_company = (
            exclude_company_id is not None
            and IndustryDocument.objects.for_tenant(validated_tenant)
            .filter(company_id=exclude_company_id, file_record_id=record.id)
            .exists()
        )
        if not already_same_company and (
            caller_membership_id is None
            or record.uploaded_by_membership_id != caller_membership_id
        ):
            raise PermissionDeniedDomainError(
                "Only TENANT administrators or the initiating uploader may "
                "attach this unlinked file."
            )

    if ensure_unattached:
        existing_links = list(
            IndustryDocument.objects.for_tenant(validated_tenant)
            .filter(file_record_id=record.id)
            .values_list("company_id", flat=True)
        )
        if exclude_company_id is not None and exclude_company_id in existing_links:
            raise DuplicateResourceError(
                "This file record is already attached to this partner company."
            )
        if existing_links:
            raise DuplicateResourceError(
                "This file record is already attached to another partner record."
            )
        if (
            MouAgreement.objects.for_tenant(validated_tenant)
            .filter(signed_document_id=record.id)
            .exists()
            or StudentInternship.objects.for_tenant(validated_tenant)
            .filter(certificate_file_id=record.id)
            .exists()
        ):
            raise DuplicateResourceError(
                "This file record is already linked to another IndustryOps record."
            )
    return cast(FileRecord, record)


def create_company_document_upload_url(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    original_filename: str,
    mime_type: str,
    size_bytes: int,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    uploaded_by_membership_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    trusted_internal: bool = False,
) -> PresignedUploadResult:
    """Issue a scoped presigned S3 upload URL for a partner company document."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        COMPANY_WRITE_PERMISSIONS,
        detail=(
            "Uploading partner company documents requires "
            "industryops.companies.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=uploaded_by_membership_id,
        field_label="Uploader membership",
    )
    company = get_company_for_scope(
        tenant_id=validated_tenant,
        company_id=company_id,
        scope=scope,
        action_label="Uploading documents for this partner company",
        trusted_internal=trusted_internal,
    )
    return create_presigned_upload(
        tenant_id=validated_tenant,
        module=DocumentModule.INDUSTRYOPS,
        resource_type=COMPANY_DOC_RESOURCE_TYPE,
        original_filename=original_filename,
        mime_type=mime_type,
        size_bytes=size_bytes,
        uploaded_by_membership_id=actor.id,
        resource_id=company.id,
        caller_scope=scope,
        caller_permissions=(
            frozenset(caller_permissions) if caller_permissions is not None else None
        ),
        actor_user_id=actor_user_id,
        ip_address=ip_address,
        user_agent=user_agent,
        trusted_internal=trusted_internal,
    )


def attach_company_document(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    file_record_id: uuid.UUID,
    title: str,
    mou_id: uuid.UUID | None = None,
    sponsored_project_id: uuid.UUID | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> IndustryDocument:
    """Attach a confirmed AVAILABLE FileRecord to a partner company."""
    validated_tenant = require_matching_tenant(tenant_id)
    if sponsored_project_id is not None:
        raise ValidationDomainError(
            "Sponsored project SOW documents cannot be attached via company "
            "document endpoints; use /api/v1/industryops/sponsored-projects/"
            "{sponsored_project_id}/sow/confirm/.",
            field_errors={
                "sponsored_project_id": [
                    {
                        "code": "UNSUPPORTED_TARGET",
                        "message": (
                            "sponsored_project_id is isolated from company documents "
                            "and must use dedicated SOW routes."
                        ),
                    }
                ]
            },
        )
    if mou_id is not None:
        assert_has_any_permission(
            caller_permissions,
            ("industryops.mous.manage",),
            detail=(
                "Attaching MoU-linked company documents requires "
                "industryops.mous.manage permission."
            ),
            trusted_internal=trusted_internal,
        )
    else:
        assert_has_any_permission(
            caller_permissions,
            ("industryops.companies.manage",),
            detail=(
                "Attaching company documents requires "
                "industryops.companies.manage permission."
            ),
            trusted_internal=trusted_internal,
        )

    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )

    with transaction.atomic():
        company: Company = get_company_for_scope(
            tenant_id=validated_tenant,
            company_id=company_id,
            scope=scope,
            action_label="Attaching documents to this partner company",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )

        if mou_id is not None:
            mou = get_mou_for_scope(
                tenant_id=validated_tenant,
                mou_id=mou_id,
                scope=scope,
                action_label="Attaching documents to this MoU",
                trusted_internal=trusted_internal,
            )
            if mou.company_id != company.id:
                raise ResourceNotFoundDomainError(
                    "Referenced MoU agreement was not found for this partner company."
                )

        allowed_rtypes = set(_ALLOWED_COMPANY_RESOURCE_TYPES)
        if mou_id is not None:
            allowed_rtypes.update(_MOU_RESOURCE_TYPES)

        record = validate_industryops_file_for_linking(
            tenant_id=validated_tenant,
            file_record_id=file_record_id,
            lock_for_update=True,
            scope=scope,
            caller_membership_id=actor.id,
            check_unlinked_ownership=True,
            exclude_company_id=company.id,
            allowed_resource_types=allowed_rtypes,
            ensure_unattached=True,
            trusted_internal=trusted_internal,
        )
        if mou_id is not None:
            assert_pdf_only_upload_metadata(
                original_filename=record.original_filename,
                mime_type=record.mime_type,
            )

        doc = IndustryDocument(
            tenant_id=validated_tenant,
            company_id=company.id,
            mou_id=mou_id,
            sponsored_project_id=None,
            file_record_id=record.id,
            title=title,
        )
        run_model_clean(doc)
        try:
            with transaction.atomic():
                doc.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "This file record is already attached to this partner company."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="industryops.company_document.attached",
            resource_type="company",
            resource_id=company.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "document_id": str(doc.id),
                "file_record_id": str(record.id),
                "mou_id": str(mou_id) if mou_id else None,
                "title": doc.title,
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return doc


def create_company_document_download_url(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    document_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    caller_membership_id: uuid.UUID | None = None,
    expires_in: int = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS,
    trusted_internal: bool = False,
) -> CompanyDocumentDownloadResult:
    """Issue a short-lived private S3 download URL for an attached IndustryDocument."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        COMPANY_VIEW_PERMISSIONS,
        detail=(
            "Downloading partner documents requires "
            "industryops.companies.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    company = get_company_for_scope(
        tenant_id=validated_tenant,
        company_id=company_id,
        scope=scope,
        action_label="Downloading documents from this partner company",
        trusted_internal=trusted_internal,
    )
    doc = (
        IndustryDocument.objects.for_tenant(validated_tenant)
        .filter(
            id=document_id,
            company_id=company.id,
            sponsored_project_id__isnull=True,
        )
        .first()
    )
    if doc is None:
        raise ResourceNotFoundDomainError(
            "Referenced company document association was not found."
        )
    download = create_download_url(
        tenant_id=validated_tenant,
        file_record_id=doc.file_record_id,
        caller_permissions=(
            frozenset(caller_permissions) if caller_permissions is not None else None
        ),
        expires_in=expires_in,
        required_module=DocumentModule.INDUSTRYOPS,
        caller_scope=scope,
        caller_membership_id=caller_membership_id,
        trusted_internal=trusted_internal,
    )
    return CompanyDocumentDownloadResult(
        document=cast(IndustryDocument, doc), download=download
    )


def create_mou_signed_document_upload_url(
    *,
    tenant_id: uuid.UUID,
    mou_id: uuid.UUID,
    original_filename: str,
    mime_type: str,
    size_bytes: int,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    uploaded_by_membership_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    trusted_internal: bool = False,
) -> PresignedUploadResult:
    """Issue a scoped PDF-only presigned upload URL for a signed MoU agreement."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        MOU_WRITE_PERMISSIONS,
        detail=(
            "Uploading signed MoU PDFs requires industryops.mous.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=uploaded_by_membership_id,
        field_label="Uploader membership",
    )
    assert_pdf_only_upload_metadata(
        original_filename=original_filename,
        mime_type=mime_type,
    )
    mou = get_mou_for_scope(
        tenant_id=validated_tenant,
        mou_id=mou_id,
        scope=scope,
        action_label="Uploading signed documents for this MoU",
        trusted_internal=trusted_internal,
    )
    return create_presigned_upload(
        tenant_id=validated_tenant,
        module=DocumentModule.INDUSTRYOPS,
        resource_type=MOU_SIGNED_DOCUMENT_RESOURCE_TYPE,
        original_filename=original_filename,
        mime_type=mime_type,
        size_bytes=size_bytes,
        uploaded_by_membership_id=actor.id,
        resource_id=mou.id,
        caller_scope=scope,
        caller_permissions=(
            frozenset(caller_permissions) if caller_permissions is not None else None
        ),
        actor_user_id=actor_user_id,
        ip_address=ip_address,
        user_agent=user_agent,
        trusted_internal=trusted_internal,
    )


def create_mou_signed_document_download_url(
    *,
    tenant_id: uuid.UUID,
    mou_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    caller_membership_id: uuid.UUID | None = None,
    expires_in: int = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS,
    trusted_internal: bool = False,
) -> PresignedDownloadResult:
    """Issue a short-lived private S3 download URL for an MoU's signed PDF."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        MOU_DOCUMENT_MANAGE_PERMISSIONS,
        detail=(
            "Downloading signed MoU documents requires "
            "industryops.mous.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    mou = get_mou_for_scope(
        tenant_id=validated_tenant,
        mou_id=mou_id,
        scope=scope,
        action_label="Downloading the signed document for this MoU",
        trusted_internal=trusted_internal,
    )
    if mou.signed_document_id is None:
        raise ResourceNotFoundDomainError(
            "No signed PDF document is attached to this MoU agreement."
        )
    return create_download_url(
        tenant_id=validated_tenant,
        file_record_id=mou.signed_document_id,
        caller_permissions=(
            frozenset(caller_permissions) if caller_permissions is not None else None
        ),
        expires_in=expires_in,
        required_module=DocumentModule.INDUSTRYOPS,
        caller_scope=scope,
        caller_membership_id=caller_membership_id,
        trusted_internal=trusted_internal,
    )


def validate_internship_certificate_pdf_for_linking(
    *,
    tenant_id: uuid.UUID,
    file_record_id: uuid.UUID,
    lock_for_update: bool = False,
    scope: ScopeResolver | None = None,
    caller_membership_id: uuid.UUID | None = None,
    exclude_internship_id: uuid.UUID | None = None,
    trusted_internal: bool = False,
) -> FileRecord:
    """Validate an AVAILABLE IndustryOps PDF FileRecord for certificate linking."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_no_owned_only_internship_scope(
        scope=scope,
        action_label="Linking internship completion certificates",
        trusted_internal=trusted_internal,
    )
    record = validate_industryops_file_for_linking(
        tenant_id=validated_tenant,
        file_record_id=file_record_id,
        lock_for_update=lock_for_update,
        scope=scope,
        caller_membership_id=caller_membership_id,
        check_unlinked_ownership=False,
        allowed_resource_types=_INTERNSHIP_RESOURCE_TYPES,
        ensure_unattached=False,
        trusted_internal=trusted_internal,
    )
    assert_pdf_only_upload_metadata(
        original_filename=record.original_filename,
        mime_type=record.mime_type,
        document_label="Internship completion certificates",
    )
    if (record.size_bytes or 0) <= 0:
        raise ValidationDomainError(
            "Internship completion certificate PDF cannot be empty."
        )

    other_intern_qs = StudentInternship.objects.for_tenant(validated_tenant).filter(
        certificate_file_id=record.id
    )
    if exclude_internship_id is not None:
        other_intern_qs = other_intern_qs.exclude(id=coerce_uuid(exclude_internship_id))
    if other_intern_qs.exists():
        raise DuplicateResourceError(
            "This PDF file is already linked as the certificate of another internship."
        )

    if (
        MouAgreement.objects.for_tenant(validated_tenant)
        .filter(signed_document_id=record.id)
        .exists()
        or IndustryDocument.objects.for_tenant(validated_tenant)
        .filter(file_record_id=record.id)
        .exists()
    ):
        raise DuplicateResourceError(
            "This file record is already attached to another IndustryOps record."
        )

    if (
        not trusted_internal
        and scope is not None
        and scope.scope_level != ScopeLevel.TENANT
    ):
        already_this_internship = exclude_internship_id is not None and (
            StudentInternship.objects.for_tenant(validated_tenant)
            .filter(
                id=coerce_uuid(exclude_internship_id),
                certificate_file_id=record.id,
            )
            .exists()
        )
        if not already_this_internship and (
            caller_membership_id is None
            or record.uploaded_by_membership_id != coerce_uuid(caller_membership_id)
        ):
            raise PermissionDeniedDomainError(
                "Certificate PDFs uploaded outside this internship cannot be linked "
                "across users without TENANT scope."
            )
    return record


def create_internship_certificate_upload_url(
    *,
    tenant_id: uuid.UUID,
    internship_id: uuid.UUID,
    original_filename: str,
    mime_type: str,
    size_bytes: int,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    uploaded_by_membership_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    trusted_internal: bool = False,
) -> PresignedUploadResult:
    """Issue a scoped PDF-only presigned upload URL for an internship certificate."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INTERNSHIP_MANAGE_PERMISSIONS,
        detail=(
            "Uploading internship completion certificates requires "
            "industryops.internships.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=uploaded_by_membership_id,
        field_label="Uploader membership",
    )
    assert_pdf_only_upload_metadata(
        original_filename=original_filename,
        mime_type=mime_type,
        document_label="Internship completion certificates",
    )
    internship = get_student_internship_for_scope(
        tenant_id=validated_tenant,
        internship_id=internship_id,
        scope=scope,
        action_label="Uploading completion certificates for this student internship",
        trusted_internal=trusted_internal,
    )
    return create_presigned_upload(
        tenant_id=validated_tenant,
        module=DocumentModule.INDUSTRYOPS,
        resource_type=INTERNSHIP_CERTIFICATE_RESOURCE_TYPE,
        original_filename=original_filename,
        mime_type=mime_type,
        size_bytes=size_bytes,
        uploaded_by_membership_id=actor.id,
        resource_id=internship.id,
        caller_scope=scope,
        caller_permissions=(
            frozenset(caller_permissions) if caller_permissions is not None else None
        ),
        actor_user_id=actor_user_id,
        ip_address=ip_address,
        user_agent=user_agent,
        trusted_internal=trusted_internal,
    )


def create_internship_certificate_download_url(
    *,
    tenant_id: uuid.UUID,
    internship_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    caller_membership_id: uuid.UUID | None = None,
    expires_in: int = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS,
    trusted_internal: bool = False,
) -> PresignedDownloadResult:
    """Issue a short-lived private S3 download URL for an internship certificate."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        INTERNSHIP_DOCUMENT_MANAGE_PERMISSIONS,
        detail=(
            "Downloading internship completion certificates requires "
            "industryops.internships.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    internship = get_student_internship_for_scope(
        tenant_id=validated_tenant,
        internship_id=internship_id,
        scope=scope,
        action_label="Downloading the completion certificate for this internship",
        trusted_internal=trusted_internal,
    )
    if internship.certificate_file_id is None:
        raise ResourceNotFoundDomainError(
            "No completion certificate PDF is attached to this internship record."
        )
    return create_download_url(
        tenant_id=validated_tenant,
        file_record_id=internship.certificate_file_id,
        caller_permissions=(
            frozenset(caller_permissions) if caller_permissions is not None else None
        ),
        expires_in=expires_in,
        required_module=DocumentModule.INDUSTRYOPS,
        caller_scope=scope,
        caller_membership_id=caller_membership_id,
        trusted_internal=trusted_internal,
    )


def _assert_sow_initiation_target_matches(
    *,
    tenant_id: uuid.UUID,
    file_record_id: uuid.UUID,
    sponsored_project_id: uuid.UUID,
) -> None:
    """Reject SOW confirmation when initiation AuditLog bound the file elsewhere."""
    init_logs = list(
        AuditLog.objects.for_tenant(tenant_id)
        .filter(
            resource_type="file_record",
            resource_id=coerce_uuid(file_record_id),
            action="document.upload_initiated",
        )
        .order_by("-created_at")[:5]
    )
    target_str = str(coerce_uuid(sponsored_project_id))
    for log_row in init_logs:
        changes = getattr(log_row, "changes", None)
        if not isinstance(changes, dict):
            continue
        recorded_rtype = str(changes.get("resource_type") or "").strip().lower()
        if recorded_rtype and recorded_rtype not in _SPONSORED_PROJECT_RESOURCE_TYPES:
            raise PermissionDeniedDomainError(
                "Non-SOW file uploads cannot be confirmed on a sponsored project "
                "SOW route."
            )
        recorded_target = changes.get("resource_id")
        if recorded_target is not None and str(recorded_target) != target_str:
            raise PermissionDeniedDomainError(
                "This SOW file upload was initiated for a different sponsored project."
            )


def validate_sow_pdf_for_linking(
    *,
    tenant_id: uuid.UUID,
    file_record_id: uuid.UUID,
    lock_for_update: bool = False,
    scope: ScopeResolver | None = None,
    caller_membership_id: uuid.UUID | None = None,
    exclude_sponsored_project_id: uuid.UUID | None = None,
    allow_pending_confirmed_upload: bool = False,
    trusted_internal: bool = False,
) -> FileRecord:
    """Validate a confirmed IndustryOps PDF FileRecord before SOW association."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_no_owned_only_sponsored_project_scope(
        scope=scope,
        action_label="Linking Statement of Work (SOW) documents",
        trusted_internal=trusted_internal,
    )
    record = validate_industryops_file_for_linking(
        tenant_id=validated_tenant,
        file_record_id=file_record_id,
        lock_for_update=lock_for_update,
        scope=scope,
        caller_membership_id=caller_membership_id,
        check_unlinked_ownership=False,
        allowed_resource_types=_SPONSORED_PROJECT_RESOURCE_TYPES,
        ensure_unattached=False,
        allow_pending_confirmed_upload=allow_pending_confirmed_upload,
        trusted_internal=trusted_internal,
    )
    assert_pdf_only_upload_metadata(
        original_filename=record.original_filename,
        mime_type=record.mime_type,
        document_label="Sponsored project Statement of Work (SOW) files",
    )
    if (record.size_bytes or 0) <= 0:
        raise ValidationDomainError(
            "Sponsored project Statement of Work (SOW) PDF cannot be empty."
        )

    other_sow_qs = IndustryDocument.objects.for_tenant(validated_tenant).filter(
        file_record_id=record.id, sponsored_project_id__isnull=False
    )
    if exclude_sponsored_project_id is not None:
        other_sow_qs = other_sow_qs.exclude(
            sponsored_project_id=coerce_uuid(exclude_sponsored_project_id)
        )
    if other_sow_qs.exists():
        raise DuplicateResourceError(
            "This SOW PDF is already attached to another sponsored project."
        )

    if (
        IndustryDocument.objects.for_tenant(validated_tenant)
        .filter(file_record_id=record.id, sponsored_project_id__isnull=True)
        .exists()
        or MouAgreement.objects.for_tenant(validated_tenant)
        .filter(signed_document_id=record.id)
        .exists()
        or StudentInternship.objects.for_tenant(validated_tenant)
        .filter(certificate_file_id=record.id)
        .exists()
    ):
        raise DuplicateResourceError(
            "This file record is already attached to another IndustryOps record."
        )

    if (
        not trusted_internal
        and scope is not None
        and scope.scope_level != ScopeLevel.TENANT
    ):
        already_this_project = exclude_sponsored_project_id is not None and (
            IndustryDocument.objects.for_tenant(validated_tenant)
            .filter(
                sponsored_project_id=coerce_uuid(exclude_sponsored_project_id),
                file_record_id=record.id,
            )
            .exists()
        )
        if not already_this_project and (
            caller_membership_id is None
            or record.uploaded_by_membership_id != coerce_uuid(caller_membership_id)
        ):
            raise PermissionDeniedDomainError(
                "SOW PDFs uploaded outside this sponsored project cannot be linked "
                "across users without TENANT scope."
            )
    return record


def create_sponsored_project_sow_upload_url(
    *,
    tenant_id: uuid.UUID,
    sponsored_project_id: uuid.UUID,
    original_filename: str,
    mime_type: str,
    size_bytes: int,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    uploaded_by_membership_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    trusted_internal: bool = False,
) -> PresignedUploadResult:
    """Issue a scoped PDF-only presigned upload URL exclusively for SOW PDFs."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        SPONSORED_PROJECT_MANAGE_PERMISSIONS,
        detail=(
            "Uploading Statement of Work (SOW) PDFs requires "
            "industryops.sponsored_projects.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    assert_no_owned_only_sponsored_project_scope(
        scope=scope,
        action_label="Uploading SOW documents for sponsored projects",
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=uploaded_by_membership_id,
        field_label="Uploader membership",
    )
    assert_pdf_only_upload_metadata(
        original_filename=original_filename,
        mime_type=mime_type,
        document_label="Sponsored project Statement of Work (SOW) files",
    )
    project = get_sponsored_project_for_scope(
        tenant_id=validated_tenant,
        sponsored_project_id=sponsored_project_id,
        scope=scope,
        action_label="Uploading SOW documents for this sponsored project",
        trusted_internal=trusted_internal,
    )
    return create_presigned_upload(
        tenant_id=validated_tenant,
        module=DocumentModule.INDUSTRYOPS,
        resource_type=SPONSORED_PROJECT_SOW_RESOURCE_TYPE,
        original_filename=original_filename,
        mime_type=mime_type,
        size_bytes=size_bytes,
        uploaded_by_membership_id=actor.id,
        resource_id=project.id,
        caller_scope=scope,
        caller_permissions=(
            frozenset(caller_permissions) if caller_permissions is not None else None
        ),
        actor_user_id=actor_user_id,
        ip_address=ip_address,
        user_agent=user_agent,
        trusted_internal=trusted_internal,
        dedicated_module_route=True,
    )


def confirm_sponsored_project_sow_upload(
    *,
    tenant_id: uuid.UUID,
    sponsored_project_id: uuid.UUID,
    file_record_id: uuid.UUID,
    title: str | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    caller_membership_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> SponsoredProjectSowConfirmResult:
    """Confirm complete SOW PDF structure/AV & link to `sponsored_project_id`."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        SPONSORED_PROJECT_MANAGE_PERMISSIONS,
        detail=(
            "Confirming Statement of Work (SOW) uploads requires "
            "industryops.sponsored_projects.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    assert_no_owned_only_sponsored_project_scope(
        scope=scope,
        action_label="Confirming SOW documents for sponsored projects",
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=caller_membership_id,
        field_label="Caller membership",
    )
    explicit_title: str | None = None
    if title is not None:
        cleaned_title = title.strip()
        if not cleaned_title:
            raise ValidationDomainError(
                "Statement of Work (SOW) document title cannot be blank.",
                field_errors={
                    "title": [
                        {
                            "code": "BLANK",
                            "message": "Provide a non-blank title or omit it.",
                        }
                    ]
                },
            )
        if len(cleaned_title) > MAX_INDUSTRY_DOCUMENT_TITLE_LENGTH:
            raise ValidationDomainError(
                f"Document title must be {MAX_INDUSTRY_DOCUMENT_TITLE_LENGTH} "
                "characters or fewer.",
                field_errors={
                    "title": [
                        {
                            "code": "MAX_LENGTH",
                            "message": (
                                f"Title cannot exceed "
                                f"{MAX_INDUSTRY_DOCUMENT_TITLE_LENGTH} characters."
                            ),
                        }
                    ]
                },
            )
        explicit_title = cleaned_title

    project = get_sponsored_project_for_scope(
        tenant_id=validated_tenant,
        sponsored_project_id=sponsored_project_id,
        scope=scope,
        action_label="Confirming SOW documents for this sponsored project",
        trusted_internal=trusted_internal,
    )
    validated_file_id = coerce_domain_uuid(file_record_id, field_label="file_record_id")
    if not trusted_internal:
        _assert_sow_initiation_target_matches(
            tenant_id=validated_tenant,
            file_record_id=validated_file_id,
            sponsored_project_id=project.id,
        )

    confirmed = confirm_uploaded_document(
        tenant_id=validated_tenant,
        file_record_id=validated_file_id,
        caller_membership_id=actor.id,
        caller_permissions=(
            frozenset(caller_permissions)
            if caller_permissions is not None
            else frozenset()
        ),
        caller_scope=scope,
        actor_user_id=actor_user_id,
        ip_address=ip_address,
        user_agent=user_agent,
        dedicated_module_route=True,
        target_resource_id=project.id,
    )

    with transaction.atomic():
        locked_project = get_sponsored_project_for_scope(
            tenant_id=validated_tenant,
            sponsored_project_id=project.id,
            scope=scope,
            action_label="Confirming SOW documents for this sponsored project",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        record = validate_sow_pdf_for_linking(
            tenant_id=validated_tenant,
            file_record_id=confirmed.id,
            lock_for_update=True,
            scope=scope,
            caller_membership_id=actor.id,
            exclude_sponsored_project_id=locked_project.id,
            allow_pending_confirmed_upload=True,
            trusted_internal=trusted_internal,
        )
        existing_doc = (
            IndustryDocument.objects.for_tenant(validated_tenant)
            .filter(sponsored_project_id=locked_project.id, file_record_id=record.id)
            .first()
        )
        if existing_doc is not None:
            return SponsoredProjectSowConfirmResult(
                document=cast(IndustryDocument, existing_doc),
                file_record=record,
            )

        resolved_title = (
            explicit_title
            or (
                (record.original_filename or "Statement of Work (SOW)").strip()[
                    :MAX_INDUSTRY_DOCUMENT_TITLE_LENGTH
                ]
            )
        )
        doc = IndustryDocument(
            tenant_id=validated_tenant,
            company_id=None,
            mou_id=None,
            sponsored_project_id=locked_project.id,
            file_record_id=record.id,
            title=resolved_title,
        )
        run_model_clean(doc)
        try:
            with transaction.atomic():
                doc.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "This SOW file record is already attached to this sponsored project."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="industryops.sponsored_project.sow_confirmed",
            resource_type="sponsored_project",
            resource_id=locked_project.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "document_id": str(doc.id),
                "file_record_id": str(record.id),
                "title": doc.title,
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return SponsoredProjectSowConfirmResult(document=doc, file_record=record)


def create_sponsored_project_sow_download_url(
    *,
    tenant_id: uuid.UUID,
    sponsored_project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    caller_membership_id: uuid.UUID | None = None,
    expires_in: int = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS,
    trusted_internal: bool = False,
) -> SponsoredProjectSowDownloadResult:
    """Issue a short-lived private S3 download URL for a SponsoredProject SOW PDF."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        SPONSORED_PROJECT_MANAGE_PERMISSIONS,
        detail=(
            "Downloading Statement of Work (SOW) documents requires "
            "industryops.sponsored_projects.manage permission."
        ),
        trusted_internal=trusted_internal,
    )
    assert_no_owned_only_sponsored_project_scope(
        scope=scope,
        action_label="Downloading SOW documents for sponsored projects",
        trusted_internal=trusted_internal,
    )
    project = get_sponsored_project_for_scope(
        tenant_id=validated_tenant,
        sponsored_project_id=sponsored_project_id,
        scope=scope,
        action_label="Downloading the SOW document for this sponsored project",
        trusted_internal=trusted_internal,
    )
    doc = (
        IndustryDocument.objects.for_tenant(validated_tenant)
        .filter(sponsored_project_id=project.id)
        .order_by("-created_at", "-id")
        .first()
    )
    if doc is None:
        raise ResourceNotFoundDomainError(
            "No Statement of Work (SOW) PDF is attached to this sponsored project."
        )
    download = create_download_url(
        tenant_id=validated_tenant,
        file_record_id=doc.file_record_id,
        caller_permissions=(
            frozenset(caller_permissions) if caller_permissions is not None else None
        ),
        expires_in=expires_in,
        required_module=DocumentModule.INDUSTRYOPS,
        caller_scope=scope,
        caller_membership_id=caller_membership_id,
        trusted_internal=trusted_internal,
    )
    return SponsoredProjectSowDownloadResult(
        document=cast(IndustryDocument, doc), download=download
    )
