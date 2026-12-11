"""ResearchOps FileRecord authorization & linking validation contracts."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final, cast

from django.db import IntegrityError, transaction
from django.db.models import QuerySet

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
    create_download_url,
    create_presigned_upload,
)
from apps.documents.validators import ALLOWED_FILE_POLICIES
from apps.organizations.models import ScopeLevel
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.enums import ProjectDocumentType, ResearchProjectStatus
from apps.researchops.exceptions import (
    DuplicateResourceError,
    InvalidStateTransitionError,
)
from apps.researchops.models import (
    Patent,
    ProjectDocument,
    PrototypeRecord,
    ResearchMilestone,
)
from apps.researchops.services.access import (
    assert_has_any_permission,
    get_project_for_scope,
    patent_allowed_in_scope,
    require_active_membership,
    require_matching_tenant,
    require_writable_subscription,
)

_PATENT_RESOURCE_TYPES: frozenset[str] = frozenset({"patent", "patents"})
_INNOVATION_RESOURCE_TYPES: frozenset[str] = frozenset(
    {"prototype", "prototype_record", "prototype_records", "innovation", "innovations"}
)
_MILESTONE_RESOURCE_TYPES: frozenset[str] = frozenset(
    {"milestone", "milestones", "research_milestone", "research_milestones"}
)
_PROJECT_WRITE_PERMS: tuple[str, ...] = (
    "researchops.projects.create",
    "researchops.projects.update",
    "researchops.projects.approve",
)
PROJECT_DOCUMENT_VIEW_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.projects.view",
)
PROJECT_DOCUMENT_WRITE_PERMISSIONS: Final[tuple[str, ...]] = _PROJECT_WRITE_PERMS
PROJECT_DOCUMENT_UPLOAD_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.projects.create",
    "researchops.projects.update",
)
_TERMINAL_PROJECT_LOCK_STATUSES: Final[frozenset[str]] = frozenset(
    {ResearchProjectStatus.CANCELLED, ResearchProjectStatus.REJECTED}
)
MAX_PROJECT_DOCUMENT_TITLE_LENGTH: Final[int] = 160
_PATENT_WRITE_PERMS: tuple[str, ...] = ("researchops.patents.manage",)
_INNOVATION_WRITE_PERMS: tuple[str, ...] = (
    "researchops.innovation.manage",
    "researchops.projects.update",
)
PATENT_DOCUMENT_RESOURCE_TYPES: Final[frozenset[str]] = _PATENT_RESOURCE_TYPES
PATENT_DOCUMENT_ALLOWED_EXTENSIONS: Final[frozenset[str]] = frozenset({".pdf", ".docx"})
PROTOTYPE_PHOTO_RESOURCE_TYPES: Final[frozenset[str]] = _INNOVATION_RESOURCE_TYPES
PROTOTYPE_PHOTO_ALLOWED_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {".png", ".jpg", ".jpeg", ".webp"}
)

__all__ = [
    "MAX_PROJECT_DOCUMENT_TITLE_LENGTH",
    "PATENT_DOCUMENT_ALLOWED_EXTENSIONS",
    "PATENT_DOCUMENT_RESOURCE_TYPES",
    "PROJECT_DOCUMENT_UPLOAD_PERMISSIONS",
    "PROJECT_DOCUMENT_VIEW_PERMISSIONS",
    "PROJECT_DOCUMENT_WRITE_PERMISSIONS",
    "PROTOTYPE_PHOTO_ALLOWED_EXTENSIONS",
    "PROTOTYPE_PHOTO_RESOURCE_TYPES",
    "ProjectDocumentDetail",
    "ProjectDocumentDownloadResult",
    "attach_project_document",
    "authorize_researchops_document_access",
    "create_project_document_download_url",
    "create_project_document_upload_url",
    "detach_project_document",
    "enrich_project_documents",
    "list_project_documents",
    "list_project_documents_queryset",
    "validate_researchops_file_for_linking",
]


@dataclass(frozen=True, slots=True)
class ProjectDocumentDetail:
    """Enriched ProjectDocument link joined with FileRecord and milestone metadata."""

    id: uuid.UUID
    research_project_id: uuid.UUID
    file_record_id: uuid.UUID
    milestone_id: uuid.UUID | None
    milestone_title: str | None
    document_type: str
    title: str
    created_at: datetime
    original_filename: str
    mime_type: str
    size_bytes: int
    upload_status: str
    scan_status: str


@dataclass(frozen=True, slots=True)
class ProjectDocumentDownloadResult:
    """Short-lived download payload returned for a linked ProjectDocument."""

    document: ProjectDocument
    download: PresignedDownloadResult


def _extract_s3_resource_type(record: FileRecord) -> str:
    parts = (getattr(record, "s3_key", "") or "").split("/")
    if (
        len(parts) >= 4
        and parts[0] == "tenants"
        and parts[2] == DocumentModule.RESEARCHOPS
    ):
        return parts[3].strip().lower()
    return ""


def _authorize_patent_scope(
    *,
    tenant_id: uuid.UUID,
    patent: Patent,
    scope: ScopeResolver,
) -> None:
    if patent.research_project_id is not None:
        get_project_for_scope(
            tenant_id=tenant_id,
            project_id=patent.research_project_id,
            scope=scope,
            action_label="Accessing this patent document",
        )
        return
    if not patent_allowed_in_scope(
        tenant_id=tenant_id,
        patent=patent,
        scope=scope,
    ):
        raise PermissionDeniedDomainError(
            "Access to this patent document lies outside your institutional scope."
        )


def validate_researchops_file_for_linking(
    *,
    tenant_id: uuid.UUID,
    file_record_id: uuid.UUID,
    lock_for_update: bool = False,
    scope: ScopeResolver | None = None,
    caller_membership_id: uuid.UUID | None = None,
    check_unlinked_ownership: bool = False,
    exclude_project_id: uuid.UUID | None = None,
    exclude_patent_id: uuid.UUID | None = None,
    exclude_prototype_id: uuid.UUID | None = None,
    allowed_resource_types: AbstractSet[str] | None = None,
    allowed_extensions: AbstractSet[str] | None = None,
    ensure_unattached: bool = False,
    trusted_internal: bool = False,
) -> FileRecord:
    """Verify FileRecord belongs to tenant, uses RESEARCHOPS module & AVAILABLE."""
    validated_tenant = require_matching_tenant(tenant_id)
    file_uuid = coerce_uuid(file_record_id)
    qs = FileRecord.objects.for_tenant(validated_tenant)
    if lock_for_update:
        qs = qs.select_for_update()
    record = qs.filter(id=file_uuid).first()
    if record is None:
        raise ResourceNotFoundDomainError("Referenced file record was not found.")
    if record.upload_status == FileUploadStatus.QUARANTINED or (
        record.scan_status == FileScanStatus.INFECTED
    ):
        raise LabOpsAPIError(
            "Quarantined or infected file records cannot be linked to "
            "ResearchOps records.",
            code="DOCUMENT_QUARANTINED",
            status_code=403,
        )
    if record.module != DocumentModule.RESEARCHOPS:
        raise ValidationDomainError(
            "Only RESEARCHOPS module file uploads can be linked to ResearchOps records."
        )
    if record.upload_status != FileUploadStatus.AVAILABLE:
        raise ValidationDomainError(
            "Referenced file upload must be confirmed AVAILABLE before linking."
        )
    if allowed_resource_types is not None:
        normalized_allowed_rtypes = {
            rt.strip().lower() for rt in allowed_resource_types if rt and rt.strip()
        }
        actual_rtype = _extract_s3_resource_type(record)
        if actual_rtype not in normalized_allowed_rtypes:
            raise ValidationDomainError(
                "Uploaded file resource path is not valid for this ResearchOps entity."
            )
    if allowed_extensions is not None:
        normalized_exts = {ext.lower() for ext in allowed_extensions}
        filename_val = (
            record.original_filename
            if isinstance(record.original_filename, str)
            else ""
        )
        file_ext = Path(filename_val.strip()).suffix.lower()
        if not file_ext or file_ext not in normalized_exts:
            allowed_display = ", ".join(sorted(normalized_exts))
            raise UnsupportedFileTypeError(
                f"File extension '{file_ext or '<none>'}' is not permitted; "
                f"allowed extensions: {allowed_display}."
            )
        policy = ALLOWED_FILE_POLICIES.get(file_ext)
        if (
            policy is not None
            and isinstance(record.mime_type, str)
            and record.mime_type
        ):
            normalized_mime = record.mime_type.split(";")[0].strip().lower()
            if normalized_mime not in policy.allowed_mimes:
                raise UnsupportedFileTypeError(
                    f"MIME type '{normalized_mime}' is not valid for '{file_ext}'."
                )
    if (
        check_unlinked_ownership
        and not trusted_internal
        and scope is not None
        and scope.scope_level != ScopeLevel.TENANT
    ):
        already_same_record = (
            (
                exclude_project_id is not None
                and ProjectDocument.objects.for_tenant(validated_tenant)
                .filter(
                    research_project_id=exclude_project_id,
                    file_record_id=record.id,
                )
                .exists()
            )
            or (
                exclude_patent_id is not None
                and Patent.objects.for_tenant(validated_tenant)
                .filter(
                    id=exclude_patent_id,
                    document_file_id=record.id,
                )
                .exists()
            )
            or (
                exclude_prototype_id is not None
                and PrototypeRecord.objects.for_tenant(validated_tenant)
                .filter(
                    id=exclude_prototype_id,
                    photo_file_id=record.id,
                )
                .exists()
            )
        )
        if not already_same_record and (
            caller_membership_id is None
            or record.uploaded_by_membership_id != caller_membership_id
        ):
            raise PermissionDeniedDomainError(
                "Only TENANT administrators or the initiating uploader may link "
                "this unlinked ResearchOps upload."
            )
    if ensure_unattached:
        existing_links = list(
            ProjectDocument.objects.for_tenant(validated_tenant)
            .filter(file_record_id=record.id)
            .values_list("research_project_id", flat=True)
        )
        if exclude_project_id is not None and exclude_project_id in existing_links:
            raise DuplicateResourceError(
                "This file record is already attached to this research project."
            )
        if existing_links:
            raise DuplicateResourceError(
                "This file record is already linked to another research project."
            )
        patent_qs = Patent.objects.for_tenant(validated_tenant).filter(
            document_file_id=record.id
        )
        if exclude_patent_id is not None:
            patent_qs = patent_qs.exclude(id=exclude_patent_id)
        proto_qs = PrototypeRecord.objects.for_tenant(validated_tenant).filter(
            photo_file_id=record.id
        )
        if exclude_prototype_id is not None:
            proto_qs = proto_qs.exclude(id=exclude_prototype_id)
        if patent_qs.exists() or proto_qs.exists():
            raise DuplicateResourceError(
                "This file record is already linked to another ResearchOps record."
            )
    return cast(FileRecord, record)


def authorize_researchops_document_access(
    auth_ctx: DocumentAuthorizationContext,
) -> None:
    """Enforce ResearchOps RBAC & project/patent scope on shared documents routes."""
    if not auth_ctx.trusted_internal:
        if auth_ctx.caller_scope is None:
            raise PermissionDeniedDomainError(
                "Institutional workspace scope is required for ResearchOps documents."
            )
        if auth_ctx.caller_permissions is None:
            raise PermissionDeniedDomainError(
                "Caller RBAC permissions are required for ResearchOps documents."
            )

    rtype = (auth_ctx.resource_type or "").strip().lower()
    if auth_ctx.write and not auth_ctx.trusted_internal:
        if rtype in _PATENT_RESOURCE_TYPES:
            assert_has_any_permission(
                auth_ctx.caller_permissions,
                _PATENT_WRITE_PERMS,
                detail=(
                    "Uploading patent documents requires "
                    "researchops.patents.manage permission."
                ),
            )
        elif rtype in _INNOVATION_RESOURCE_TYPES:
            assert_has_any_permission(
                auth_ctx.caller_permissions,
                _INNOVATION_WRITE_PERMS,
                detail=(
                    "Uploading prototype media requires "
                    "researchops.innovation.manage or researchops.projects.update."
                ),
            )
        else:
            assert_has_any_permission(
                auth_ctx.caller_permissions,
                _PROJECT_WRITE_PERMS,
                detail=(
                    "Uploading ResearchOps project documents requires "
                    "researchops.projects.create, .update, or .approve."
                ),
            )

    scope = cast(ScopeResolver | None, auth_ctx.caller_scope)
    if scope is None or scope.scope_level == ScopeLevel.TENANT:
        return

    if auth_ctx.write:
        if auth_ctx.resource_id is None:
            return
        if rtype in _PATENT_RESOURCE_TYPES:
            patent = (
                Patent.objects.for_tenant(auth_ctx.tenant_id)
                .filter(id=auth_ctx.resource_id)
                .first()
            )
            if patent is None:
                raise ResourceNotFoundDomainError(
                    "Referenced patent record was not found."
                )
            _authorize_patent_scope(
                tenant_id=auth_ctx.tenant_id,
                patent=cast(Patent, patent),
                scope=scope,
            )
            return
        project_id = auth_ctx.resource_id
        if rtype in _MILESTONE_RESOURCE_TYPES:
            milestone = (
                ResearchMilestone.objects.for_tenant(auth_ctx.tenant_id)
                .filter(id=auth_ctx.resource_id)
                .first()
            )
            if milestone is None:
                raise ResourceNotFoundDomainError(
                    "Referenced research milestone was not found."
                )
            project_id = milestone.research_project_id
        get_project_for_scope(
            tenant_id=auth_ctx.tenant_id,
            project_id=project_id,
            scope=scope,
            action_label="Uploading documents for this research resource",
        )
        return

    record = auth_ctx.file_record
    if record is None:
        return

    matched_any = False

    linked_project_ids = list(
        ProjectDocument.objects.for_tenant(auth_ctx.tenant_id)
        .filter(file_record_id=record.id)
        .values_list("research_project_id", flat=True)
    )
    if linked_project_ids:
        matched_any = True
        for proj_id in set(linked_project_ids):
            get_project_for_scope(
                tenant_id=auth_ctx.tenant_id,
                project_id=proj_id,
                scope=scope,
                action_label="Accessing this project document",
            )

    proto_project_ids = list(
        PrototypeRecord.objects.for_tenant(auth_ctx.tenant_id)
        .filter(photo_file_id=record.id)
        .values_list("research_project_id", flat=True)
    )
    if proto_project_ids:
        matched_any = True
        for proj_id in set(proto_project_ids):
            get_project_for_scope(
                tenant_id=auth_ctx.tenant_id,
                project_id=proj_id,
                scope=scope,
                action_label="Accessing this prototype photo",
            )

    linked_patents = list(
        Patent.objects.for_tenant(auth_ctx.tenant_id).filter(document_file_id=record.id)
    )
    if linked_patents:
        matched_any = True
        for patent in linked_patents:
            _authorize_patent_scope(
                tenant_id=auth_ctx.tenant_id,
                patent=cast(Patent, patent),
                scope=scope,
            )

    if matched_any:
        return

    unlinked_rtype = _extract_s3_resource_type(record)
    if not auth_ctx.trusted_internal and unlinked_rtype in _PATENT_RESOURCE_TYPES:
        assert_has_any_permission(
            auth_ctx.caller_permissions,
            (
                "researchops.projects.view",
                "researchops.patents.manage",
                "researchops.patents.verify",
            ),
            detail=(
                "Viewing patent uploads requires researchops view/manage/verify "
                "permission."
            ),
        )
    elif not auth_ctx.trusted_internal and unlinked_rtype in _INNOVATION_RESOURCE_TYPES:
        assert_has_any_permission(
            auth_ctx.caller_permissions,
            ("researchops.projects.view", *_INNOVATION_WRITE_PERMS),
            detail=(
                "Viewing prototype uploads requires researchops view/manage permission."
            ),
        )

    if (
        auth_ctx.caller_membership_id is None
        or record.uploaded_by_membership_id != auth_ctx.caller_membership_id
    ):
        raise PermissionDeniedDomainError(
            "Access to unlinked ResearchOps document uploads is outside your scope."
        )


def enrich_project_documents(
    *, tenant_id: uuid.UUID, rows: Sequence[ProjectDocument]
) -> list[ProjectDocumentDetail]:
    """Batch-enrich ProjectDocument rows with FileRecord & milestone metadata."""
    validated_tenant = require_matching_tenant(tenant_id)
    doc_list = list(rows)
    if not doc_list:
        return []
    file_ids = {doc.file_record_id for doc in doc_list}
    milestone_ids = {doc.milestone_id for doc in doc_list if doc.milestone_id}
    files_by_id = {
        rec.id: rec
        for rec in FileRecord.objects.for_tenant(validated_tenant).filter(
            id__in=file_ids
        )
    }
    milestones_by_id = (
        {
            ms.id: ms
            for ms in ResearchMilestone.objects.for_tenant(validated_tenant)
            .filter(id__in=milestone_ids)
            .only("id", "title")
        }
        if milestone_ids
        else {}
    )
    enriched: list[ProjectDocumentDetail] = []
    for doc in doc_list:
        frec = files_by_id.get(doc.file_record_id)
        ms = (
            milestones_by_id.get(doc.milestone_id)
            if doc.milestone_id is not None
            else None
        )
        enriched.append(
            ProjectDocumentDetail(
                id=doc.id,
                research_project_id=doc.research_project_id,
                file_record_id=doc.file_record_id,
                milestone_id=doc.milestone_id,
                milestone_title=ms.title if ms is not None else None,
                document_type=doc.document_type,
                title=doc.title,
                created_at=doc.created_at,
                original_filename=frec.original_filename if frec else "",
                mime_type=frec.mime_type if frec else "",
                size_bytes=frec.size_bytes if frec else 0,
                upload_status=frec.upload_status if frec else "",
                scan_status=frec.scan_status if frec else "",
            )
        )
    return enriched


def list_project_documents_queryset(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    milestone_id: uuid.UUID | None = None,
    document_type: str | None = None,
    trusted_internal: bool = False,
) -> QuerySet[ProjectDocument]:
    """Return scoped queryset of ProjectDocument rows for a research project."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PROJECT_DOCUMENT_VIEW_PERMISSIONS,
        detail=(
            "Viewing research project documents requires "
            "researchops.projects.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    if document_type is not None and document_type not in ProjectDocumentType.values:
        raise ValidationDomainError(
            f"Unsupported project document_type '{document_type}'."
        )
    project = get_project_for_scope(
        tenant_id=validated_tenant,
        project_id=coerce_uuid(project_id),
        scope=scope,
        action_label="Viewing documents on this research project",
        lock_for_update=False,
        trusted_internal=trusted_internal,
    )
    qs = ProjectDocument.objects.for_tenant(validated_tenant).filter(
        research_project_id=project.id
    )
    if milestone_id is not None:
        qs = qs.filter(milestone_id=coerce_uuid(milestone_id))
    if document_type is not None:
        qs = qs.filter(document_type=document_type)
    return qs.order_by("-created_at", "-id")


def list_project_documents(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    milestone_id: uuid.UUID | None = None,
    document_type: str | None = None,
    trusted_internal: bool = False,
) -> list[ProjectDocumentDetail]:
    """List scoped ProjectDocument links enriched with FileRecord metadata."""
    rows = list(
        list_project_documents_queryset(
            tenant_id=tenant_id,
            project_id=project_id,
            scope=scope,
            caller_permissions=caller_permissions,
            milestone_id=milestone_id,
            document_type=document_type,
            trusted_internal=trusted_internal,
        )
    )
    return enrich_project_documents(tenant_id=tenant_id, rows=rows)


def _validate_optional_project_milestone(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    milestone_id: uuid.UUID | None,
) -> uuid.UUID | None:
    if milestone_id is None:
        return None
    ms_uuid = coerce_uuid(milestone_id)
    milestone = (
        ResearchMilestone.objects.for_tenant(tenant_id)
        .filter(id=ms_uuid)
        .only("id", "research_project_id")
        .first()
    )
    if milestone is None:
        raise ResourceNotFoundDomainError(
            "Referenced research milestone was not found."
        )
    if milestone.research_project_id != project_id:
        raise ValidationDomainError(
            "Referenced milestone does not belong to this research project."
        )
    return ms_uuid


def create_project_document_upload_url(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    original_filename: str,
    mime_type: str,
    size_bytes: int,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    uploaded_by_membership_id: uuid.UUID,
    actor_user_id: uuid.UUID | None = None,
    milestone_id: uuid.UUID | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    trusted_internal: bool = False,
) -> PresignedUploadResult:
    """Issue a scoped presigned S3 upload URL via shared /documents/ contract."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PROJECT_DOCUMENT_UPLOAD_PERMISSIONS,
        detail=(
            "Uploading project documents requires researchops.projects.create or "
            ".update permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    uploader = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=uploaded_by_membership_id,
        field_label="Uploader membership",
    )
    project = get_project_for_scope(
        tenant_id=validated_tenant,
        project_id=coerce_uuid(project_id),
        scope=scope,
        action_label="Uploading documents to this research project",
        lock_for_update=False,
        trusted_internal=trusted_internal,
    )
    if project.status in _TERMINAL_PROJECT_LOCK_STATUSES:
        raise InvalidStateTransitionError(
            f"Cannot upload documents when project status is '{project.status}'."
        )
    clean_milestone_id = _validate_optional_project_milestone(
        tenant_id=validated_tenant,
        project_id=project.id,
        milestone_id=milestone_id,
    )
    return create_presigned_upload(
        tenant_id=validated_tenant,
        module=DocumentModule.RESEARCHOPS,
        resource_type="milestone" if clean_milestone_id is not None else "project",
        resource_id=(
            clean_milestone_id if clean_milestone_id is not None else project.id
        ),
        original_filename=original_filename,
        mime_type=mime_type,
        size_bytes=size_bytes,
        uploaded_by_membership_id=uploader.id,
        caller_scope=scope,
        caller_permissions=(
            frozenset(caller_permissions) if caller_permissions is not None else None
        ),
        actor_user_id=actor_user_id,
        ip_address=ip_address,
        user_agent=user_agent,
        trusted_internal=trusted_internal,
    )


def attach_project_document(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    file_record_id: uuid.UUID,
    document_type: str,
    title: str,
    milestone_id: uuid.UUID | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> ProjectDocument:
    """Attach a confirmed AVAILABLE RESEARCHOPS FileRecord to a scoped project."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PROJECT_DOCUMENT_WRITE_PERMISSIONS,
        detail=(
            "Linking project documents requires researchops.projects.create, "
            ".update, or .approve permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)
    if document_type not in ProjectDocumentType.values:
        raise ValidationDomainError(
            f"Unsupported project document_type '{document_type}'."
        )
    if not isinstance(title, str):
        raise ValidationDomainError("Document title must be a string.")
    clean_title = title.strip()
    if not clean_title:
        raise ValidationDomainError("Document title cannot be blank.")
    if len(clean_title) > MAX_PROJECT_DOCUMENT_TITLE_LENGTH:
        raise ValidationDomainError(
            f"Document title cannot exceed {MAX_PROJECT_DOCUMENT_TITLE_LENGTH} "
            "characters."
        )

    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )

    with transaction.atomic():
        project = get_project_for_scope(
            tenant_id=validated_tenant,
            project_id=coerce_uuid(project_id),
            scope=scope,
            action_label="Attaching documents to this research project",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        if project.status in _TERMINAL_PROJECT_LOCK_STATUSES:
            raise InvalidStateTransitionError(
                f"Cannot attach documents when project status is '{project.status}'."
            )
        clean_milestone_id = _validate_optional_project_milestone(
            tenant_id=validated_tenant,
            project_id=project.id,
            milestone_id=milestone_id,
        )
        record = validate_researchops_file_for_linking(
            tenant_id=validated_tenant,
            file_record_id=coerce_uuid(file_record_id),
            lock_for_update=True,
            scope=scope,
            caller_membership_id=actor.id,
            check_unlinked_ownership=True,
            exclude_project_id=project.id,
            ensure_unattached=True,
            trusted_internal=trusted_internal,
        )
        try:
            doc = cast(
                ProjectDocument,
                ProjectDocument.objects.create(
                    tenant_id=validated_tenant,
                    research_project_id=project.id,
                    milestone_id=clean_milestone_id,
                    file_record_id=record.id,
                    document_type=document_type,
                    title=clean_title,
                ),
            )
        except IntegrityError as exc:
            raise DuplicateResourceError(
                "This file record is already attached to this research project."
            ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="researchops.project_document_attached",
            resource_type="research_project",
            resource_id=project.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "document_id": str(doc.id),
                "file_record_id": str(record.id),
                "milestone_id": str(clean_milestone_id) if clean_milestone_id else None,
                "document_type": document_type,
                "title": clean_title,
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return doc


def detach_project_document(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> None:
    """Unlink a ProjectDocument association without deleting the FileRecord."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PROJECT_DOCUMENT_WRITE_PERMISSIONS,
        detail=(
            "Removing project document links requires researchops.projects.create, "
            ".update, or .approve permission."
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
        project = get_project_for_scope(
            tenant_id=validated_tenant,
            project_id=coerce_uuid(project_id),
            scope=scope,
            action_label="Detaching documents from this research project",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        if project.status in _TERMINAL_PROJECT_LOCK_STATUSES:
            raise InvalidStateTransitionError(
                f"Cannot detach documents when project status is '{project.status}'."
            )
        doc = (
            ProjectDocument.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=coerce_uuid(document_id), research_project_id=project.id)
            .first()
        )
        if doc is None:
            raise ResourceNotFoundDomainError(
                "Referenced project document association was not found."
            )
        captured = {
            "document_id": str(doc.id),
            "file_record_id": str(doc.file_record_id),
            "milestone_id": str(doc.milestone_id) if doc.milestone_id else None,
            "document_type": doc.document_type,
            "title": doc.title,
        }
        doc.delete()

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="researchops.project_document_detached",
            resource_type="research_project",
            resource_id=project.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes=captured,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )


def create_project_document_download_url(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_membership_id: uuid.UUID | None = None,
    expires_in: int = DEFAULT_DOWNLOAD_URL_EXPIRY_SECONDS,
    trusted_internal: bool = False,
) -> ProjectDocumentDownloadResult:
    """Issue a scoped presigned download URL via the shared documents service."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PROJECT_DOCUMENT_VIEW_PERMISSIONS,
        detail=(
            "Downloading research project documents requires "
            "researchops.projects.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    project = get_project_for_scope(
        tenant_id=validated_tenant,
        project_id=coerce_uuid(project_id),
        scope=scope,
        action_label="Downloading documents from this research project",
        lock_for_update=False,
        trusted_internal=trusted_internal,
    )
    doc = (
        ProjectDocument.objects.for_tenant(validated_tenant)
        .filter(id=coerce_uuid(document_id), research_project_id=project.id)
        .first()
    )
    if doc is None:
        raise ResourceNotFoundDomainError(
            "Referenced project document association was not found."
        )
    download = create_download_url(
        tenant_id=validated_tenant,
        file_record_id=doc.file_record_id,
        caller_permissions=(
            frozenset(caller_permissions) if caller_permissions is not None else None
        ),
        expires_in=expires_in,
        skip_permission_check=trusted_internal,
        required_module=DocumentModule.RESEARCHOPS,
        caller_scope=scope,
        caller_membership_id=actor_membership_id,
        trusted_internal=trusted_internal,
    )
    return ProjectDocumentDownloadResult(
        document=cast(ProjectDocument, doc),
        download=download,
    )
