"""ResearchOps FileRecord authorization & linking validation contracts."""

from __future__ import annotations

import uuid
from typing import cast

from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.documents.models import DocumentModule, FileRecord, FileUploadStatus
from apps.documents.services import DocumentAuthorizationContext
from apps.organizations.models import ScopeLevel
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.models import (
    Patent,
    ProjectDocument,
    PrototypeRecord,
    ResearchMilestone,
)
from apps.researchops.services.access import (
    assert_has_any_permission,
    get_project_for_scope,
    require_matching_tenant,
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
_PATENT_WRITE_PERMS: tuple[str, ...] = (
    "researchops.patents.manage",
    "researchops.patents.verify",
)
_INNOVATION_WRITE_PERMS: tuple[str, ...] = (
    "researchops.innovation.manage",
    "researchops.projects.update",
)

__all__ = [
    "authorize_researchops_document_access",
    "validate_researchops_file_for_linking",
]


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
    if not scope.allows_object(patent, owner_attrs=("lead_inventor_membership_id",)):
        raise PermissionDeniedDomainError(
            "Access to this patent document lies outside your institutional scope."
        )


def validate_researchops_file_for_linking(
    *,
    tenant_id: uuid.UUID,
    file_record_id: uuid.UUID,
) -> FileRecord:
    """Verify FileRecord belongs to tenant, uses RESEARCHOPS module & AVAILABLE."""
    validated_tenant = require_matching_tenant(tenant_id)
    record = (
        FileRecord.objects.for_tenant(validated_tenant)
        .filter(id=file_record_id)
        .first()
    )
    if record is None:
        raise ResourceNotFoundDomainError("Referenced file record was not found.")
    if record.module != DocumentModule.RESEARCHOPS:
        raise ValidationDomainError(
            "Only RESEARCHOPS module file uploads can be linked to ResearchOps records."
        )
    if record.upload_status != FileUploadStatus.AVAILABLE:
        raise ValidationDomainError(
            "Referenced file upload must be confirmed AVAILABLE before linking."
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
                    "researchops.patents.manage or .verify permission."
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
            ("researchops.projects.view", *_PATENT_WRITE_PERMS),
            detail=(
                "Viewing patent uploads requires researchops view/manage permission."
            ),
        )

    if (
        auth_ctx.caller_membership_id is None
        or record.uploaded_by_membership_id != auth_ctx.caller_membership_id
    ):
        raise PermissionDeniedDomainError(
            "Access to unlinked ResearchOps document uploads is outside your scope."
        )
