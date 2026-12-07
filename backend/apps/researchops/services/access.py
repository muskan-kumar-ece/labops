"""Shared ResearchOps tenant, concurrency, RBAC, and scope access contracts."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from datetime import datetime
from typing import cast

from apps.accounts.models import UserStatus
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from apps.organizations.models import Membership, MembershipStatus, ScopeLevel
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.enums import StudentProfileStatus
from apps.researchops.models import (
    ProjectGuide,
    ResearchProject,
    ResearchProjectMember,
    StudentProfile,
)

__all__ = [
    "assert_expected_updated_at",
    "assert_has_any_permission",
    "assert_project_in_scope",
    "get_project_for_scope",
    "is_active_project_participant",
    "project_allowed_in_scope",
    "require_active_membership",
    "require_matching_tenant",
    "require_student_profile",
    "resolve_project_notification_recipients",
]


def require_matching_tenant(tenant_id: uuid.UUID | str) -> uuid.UUID:
    """Fail-closed guard requiring active tenant_context matching `tenant_id`."""
    expected = coerce_uuid(tenant_id)
    current = active_tenant_id()
    if current is None:
        raise TenantContextMissingError(
            "ResearchOps operations require an active tenant_context()."
        )
    if current != expected:
        raise TenantContextMissingError(
            "Active tenant_context() does not match target ResearchOps tenant_id."
        )
    return expected


def assert_has_any_permission(
    caller_permissions: AbstractSet[str] | None,
    required: tuple[str, ...],
    *,
    detail: str,
    trusted_internal: bool = False,
) -> None:
    """Require at least one canonical permission code unless explicitly trusted."""
    if trusted_internal:
        return
    if caller_permissions is None or not any(
        code in caller_permissions for code in required
    ):
        raise PermissionDeniedDomainError(detail)


def assert_expected_updated_at(
    *,
    actual: datetime,
    expected: datetime | None,
    resource_label: str = "Record",
) -> None:
    """Reject stale concurrent mutations with HTTP 409 Conflict."""
    if expected is not None and actual != expected:
        raise LabOpsAPIError(
            f"{resource_label} was modified concurrently; refresh and retry.",
            code="CONFLICT",
            status_code=409,
        )


def is_active_project_participant(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    membership_id: uuid.UUID,
) -> bool:
    """Return True when membership holds an active team or guide role on project."""
    in_team = (
        ResearchProjectMember.objects.for_tenant(tenant_id)
        .filter(
            research_project_id=project_id,
            membership_id=membership_id,
            is_active=True,
        )
        .exists()
    )
    if in_team:
        return True
    return (
        ProjectGuide.objects.for_tenant(tenant_id)
        .filter(
            research_project_id=project_id,
            guide_membership_id=membership_id,
            is_active=True,
        )
        .exists()
    )


def project_allowed_in_scope(
    *,
    tenant_id: uuid.UUID,
    project: ResearchProject,
    scope: ScopeResolver,
    allow_team_member: bool = True,
) -> bool:
    """Evaluate ScopeResolver plus active project participation for OWNED_ONLY."""
    if scope.scope_level != ScopeLevel.OWNED_ONLY:
        return scope.allows_object(
            project,
            owner_attrs=("principal_investigator_id", "created_by_membership_id"),
        )
    if scope.allows_object(
        project,
        owner_attrs=("principal_investigator_id", "created_by_membership_id"),
    ):
        return True
    if allow_team_member:
        return is_active_project_participant(
            tenant_id=tenant_id,
            project_id=project.id,
            membership_id=scope.membership.id,
        )
    return False


def assert_project_in_scope(
    *,
    tenant_id: uuid.UUID,
    project: ResearchProject,
    scope: ScopeResolver | None,
    action_label: str,
    allow_team_member: bool = True,
    trusted_internal: bool = False,
) -> None:
    """Enforce caller ScopeResolver against a ResearchProject (fail-closed)."""
    if scope is None:
        if trusted_internal:
            return
        raise PermissionDeniedDomainError(
            f"Institutional workspace scope is required for {action_label}."
        )
    if not project_allowed_in_scope(
        tenant_id=tenant_id,
        project=project,
        scope=scope,
        allow_team_member=allow_team_member,
    ):
        raise PermissionDeniedDomainError(
            f"{action_label} lies outside your institutional scope."
        )


def get_project_for_scope(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    action_label: str = "Accessing this research project",
    lock_for_update: bool = False,
    allow_team_member: bool = True,
    trusted_internal: bool = False,
) -> ResearchProject:
    """Fetch tenant ResearchProject, optionally row-locked, and enforce scope."""
    validated_tenant = require_matching_tenant(tenant_id)
    if scope is None and not trusted_internal:
        raise PermissionDeniedDomainError(
            f"Institutional workspace scope is required for {action_label}."
        )
    qs = ResearchProject.objects.for_tenant(validated_tenant)
    if lock_for_update:
        qs = qs.select_for_update()
    project = qs.filter(id=project_id).first()
    if project is None:
        raise ResourceNotFoundDomainError("Referenced research project was not found.")
    assert_project_in_scope(
        tenant_id=validated_tenant,
        project=project,
        scope=scope,
        action_label=action_label,
        allow_team_member=allow_team_member,
        trusted_internal=trusted_internal,
    )
    return cast(ResearchProject, project)


def require_active_membership(
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    field_label: str = "Membership",
    lock_for_update: bool = False,
) -> Membership:
    """Ensure target membership belongs to tenant and both membership & user ACTIVE."""
    validated_tenant = require_matching_tenant(tenant_id)
    qs = Membership.objects.select_related("user").filter(
        tenant_id=validated_tenant,
        id=membership_id,
    )
    if lock_for_update:
        qs = qs.select_for_update()
    membership = qs.first()
    if membership is None:
        raise ResourceNotFoundDomainError(
            f"{field_label} was not found in this institution."
        )
    if membership.status != MembershipStatus.ACTIVE:
        raise ValidationDomainError(
            f"{field_label} must have ACTIVE institutional membership status."
        )
    user = getattr(membership, "user", None)
    if user is None or getattr(user, "status", None) != UserStatus.ACTIVE:
        raise ValidationDomainError(f"{field_label} user account must be ACTIVE.")
    return cast(Membership, membership)


def require_student_profile(
    *,
    tenant_id: uuid.UUID,
    student_profile_id: uuid.UUID,
    require_active: bool = True,
    lock_for_update: bool = False,
) -> StudentProfile:
    """Ensure StudentProfile exists in tenant and meets enrollment state checks."""
    validated_tenant = require_matching_tenant(tenant_id)
    qs = StudentProfile.objects.for_tenant(validated_tenant)
    if lock_for_update:
        qs = qs.select_for_update()
    student = qs.filter(id=student_profile_id).first()
    if student is None:
        raise ResourceNotFoundDomainError(
            "Referenced student profile was not found in this institution."
        )
    if require_active and student.status != StudentProfileStatus.ACTIVE:
        raise ValidationDomainError(
            "Student profile must be ACTIVE to join an active project roster."
        )
    return cast(StudentProfile, student)


def resolve_project_notification_recipients(
    *,
    tenant_id: uuid.UUID,
    project: ResearchProject,
    include_active_team: bool = True,
    include_active_guides: bool = True,
    extra_membership_ids: Iterable[uuid.UUID | None] = (),
) -> list[uuid.UUID]:
    """Return sorted unique active membership UUIDs associated with a project."""
    candidate_ids: set[uuid.UUID] = set()
    if project.principal_investigator_id is not None:
        candidate_ids.add(project.principal_investigator_id)
    if include_active_team:
        team_ids = (
            ResearchProjectMember.objects.for_tenant(tenant_id)
            .filter(
                research_project_id=project.id,
                is_active=True,
                membership_id__isnull=False,
            )
            .values_list("membership_id", flat=True)
        )
        candidate_ids.update(mid for mid in team_ids if mid is not None)
    if include_active_guides:
        guide_ids = (
            ProjectGuide.objects.for_tenant(tenant_id)
            .filter(research_project_id=project.id, is_active=True)
            .values_list("guide_membership_id", flat=True)
        )
        candidate_ids.update(gid for gid in guide_ids if gid is not None)
    for extra in extra_membership_ids:
        if extra is not None:
            candidate_ids.add(extra)
    if not candidate_ids:
        return []
    active_ids = Membership.objects.filter(
        tenant_id=tenant_id,
        id__in=candidate_ids,
        status=MembershipStatus.ACTIVE,
        user__status=UserStatus.ACTIVE,
    ).values_list("id", flat=True)
    return sorted((mid for mid in active_ids), key=str)
