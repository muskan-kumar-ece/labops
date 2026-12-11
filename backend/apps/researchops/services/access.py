"""Shared ResearchOps tenant, concurrency, RBAC, and scope access contracts."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from datetime import datetime
from typing import Final, cast

from django.db.models import Q, QuerySet, Subquery

from apps.accounts.models import UserStatus
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    SubscriptionExpiredError,
    ValidationDomainError,
)
from apps.core.quotas import resolve_subscription_state
from apps.core.tenancy import TenantContextMissingError, active_tenant_id, coerce_uuid
from apps.organizations.models import (
    Campus,
    Department,
    Membership,
    MembershipStatus,
    OrgUnitStatus,
    ScopeLevel,
)
from apps.permissions.evaluator import ScopeResolver
from apps.permissions.models import (
    MembershipPermission,
    MembershipRole,
    PermissionOverrideEffect,
    Role,
    RolePermission,
)
from apps.researchops.enums import StudentProfileStatus
from apps.researchops.models import (
    ProjectGuide,
    ResearchProject,
    ResearchProjectMember,
    StudentProfile,
)

CANONICAL_RESEARCH_COORDINATOR_ROLE_SLUG: Final[str] = "research_coordinator"

__all__ = [
    "CANONICAL_RESEARCH_COORDINATOR_ROLE_SLUG",
    "assert_campus_department_scope",
    "assert_expected_updated_at",
    "assert_has_any_permission",
    "assert_project_in_scope",
    "filter_projects_by_scope",
    "get_project_for_scope",
    "is_active_project_participant",
    "normalize_pagination_window",
    "project_allowed_in_scope",
    "require_active_department",
    "require_active_membership",
    "require_matching_tenant",
    "require_student_profile",
    "require_writable_subscription",
    "resolve_project_notification_recipients",
    "resolve_research_members_with_any_permission",
    "resolve_scoped_project_coordinators",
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


def normalize_pagination_window(
    *,
    limit: int = 25,
    offset: int = 0,
    max_limit: int = 100,
) -> tuple[int, int]:
    """Validate bounded limit/offset slicing parameters."""
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not 1 <= limit <= max_limit
    ):
        raise ValidationDomainError(
            f"limit must be an integer between 1 and {max_limit}."
        )
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValidationDomainError("offset must be a non-negative integer.")
    return limit, offset


def require_writable_subscription(*, tenant_id: uuid.UUID) -> None:
    """Block ResearchOps mutations when tenant subscription is write-restricted."""
    validated_tenant = require_matching_tenant(tenant_id)
    state = resolve_subscription_state(tenant_id=validated_tenant)
    if state is not None and state.is_write_restricted:
        raise SubscriptionExpiredError()


def require_active_department(
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID,
    campus_id: uuid.UUID | None = None,
    field_label: str = "Department",
) -> Department:
    """Validate active Department and matching active Campus inside tenant."""
    validated_tenant = require_matching_tenant(tenant_id)
    dept_uuid = coerce_uuid(department_id)
    campus_uuid = coerce_uuid(campus_id) if campus_id is not None else None

    dept = (
        Department.objects.for_tenant(validated_tenant)
        .filter(id=dept_uuid)
        .only("id", "tenant_id", "campus_id", "status", "code", "name")
        .first()
    )
    if dept is None:
        raise ResourceNotFoundDomainError(
            f"{field_label} was not found in this institution."
        )
    if campus_uuid is not None and dept.campus_id != campus_uuid:
        raise ValidationDomainError(
            f"{field_label} does not belong to the specified campus."
        )
    if dept.status != OrgUnitStatus.ACTIVE:
        raise ValidationDomainError(f"{field_label} is not active.")

    campus = (
        Campus.objects.for_tenant(validated_tenant)
        .filter(id=dept.campus_id)
        .only("id", "status")
        .first()
    )
    if campus is None:
        raise ResourceNotFoundDomainError(
            "Referenced campus was not found in this institution."
        )
    if campus.status != OrgUnitStatus.ACTIVE:
        raise ValidationDomainError("Referenced campus is not active.")
    return cast(Department, dept)


def assert_campus_department_scope(
    *,
    scope: ScopeResolver | None,
    campus_id: uuid.UUID,
    department_id: uuid.UUID,
    owner_membership_id: uuid.UUID | None = None,
    action_label: str,
    trusted_internal: bool = False,
) -> None:
    """Enforce hierarchical ScopeResolver against target campus/department location."""
    if scope is None:
        if trusted_internal:
            return
        raise PermissionDeniedDomainError(
            f"Institutional workspace scope is required for {action_label}."
        )
    if not scope.allows_location(
        campus_id=campus_id,
        department_id=department_id,
        owner_membership_id=owner_membership_id,
    ):
        raise PermissionDeniedDomainError(
            f"{action_label} lies outside your institutional scope."
        )


def filter_projects_by_scope(
    *,
    tenant_id: uuid.UUID,
    queryset: QuerySet[ResearchProject],
    scope: ScopeResolver | None,
    trusted_internal: bool = False,
) -> QuerySet[ResearchProject]:
    """Filter ResearchProject queryset strictly by caller ScopeResolver."""
    validated_tenant = require_matching_tenant(tenant_id)
    if scope is None:
        if trusted_internal:
            return queryset
        raise PermissionDeniedDomainError(
            "Institutional workspace scope is required for listing research projects."
        )
    if scope.scope_level != ScopeLevel.OWNED_ONLY:
        return cast(
            QuerySet[ResearchProject],
            scope.filter_queryset(
                queryset,
                campus_field="campus_id",
                department_field="department_id",
                owner_fields=("principal_investigator_id", "created_by_membership_id"),
            ),
        )
    team_ids = (
        ResearchProjectMember.objects.for_tenant(validated_tenant)
        .filter(membership_id=scope.membership.id, is_active=True)
        .values("research_project_id")
    )
    guide_ids = (
        ProjectGuide.objects.for_tenant(validated_tenant)
        .filter(guide_membership_id=scope.membership.id, is_active=True)
        .values("research_project_id")
    )
    return queryset.filter(
        Q(principal_investigator_id=scope.membership.id)
        | Q(created_by_membership_id=scope.membership.id)
        | Q(id__in=Subquery(team_ids))
        | Q(id__in=Subquery(guide_ids))
    )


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


def resolve_research_members_with_any_permission(
    *,
    tenant_id: uuid.UUID,
    membership_ids: AbstractSet[uuid.UUID],
    permission_codes: tuple[str, ...],
) -> set[uuid.UUID]:
    """Evaluate `(Union(Active Roles) U GRANT) - DENY` per `(member, code)` pair."""
    if not membership_ids or not permission_codes:
        return set()

    active_role_ids = list(
        Role.objects.filter(tenant_id=tenant_id, is_active=True).values_list(
            "id", flat=True
        )
    )
    role_perms_by_role: dict[uuid.UUID, set[str]] = {}
    if active_role_ids:
        for role_id, code in RolePermission.objects.filter(
            tenant_id=tenant_id,
            role_id__in=active_role_ids,
            permission__code__in=permission_codes,
            permission__is_platform_only=False,
        ).values_list("role_id", "permission__code"):
            role_perms_by_role.setdefault(role_id, set()).add(str(code))

    perms_by_member: dict[uuid.UUID, set[str]] = {}
    if role_perms_by_role:
        for member_id, role_id in MembershipRole.objects.filter(
            tenant_id=tenant_id,
            membership_id__in=membership_ids,
            role_id__in=list(role_perms_by_role.keys()),
        ).values_list("membership_id", "role_id"):
            perms_by_member.setdefault(member_id, set()).update(
                role_perms_by_role[role_id]
            )

    for member_id, code in MembershipPermission.objects.filter(
        tenant_id=tenant_id,
        membership_id__in=membership_ids,
        permission__code__in=permission_codes,
        permission__is_platform_only=False,
        effect=PermissionOverrideEffect.GRANT,
    ).values_list("membership_id", "permission__code"):
        perms_by_member.setdefault(member_id, set()).add(str(code))

    for member_id, code in MembershipPermission.objects.filter(
        tenant_id=tenant_id,
        membership_id__in=membership_ids,
        permission__code__in=permission_codes,
        permission__is_platform_only=False,
        effect=PermissionOverrideEffect.DENY,
    ).values_list("membership_id", "permission__code"):
        if member_id in perms_by_member:
            perms_by_member[member_id].discard(str(code))

    return {member_id for member_id, codes in perms_by_member.items() if codes}


def resolve_scoped_project_coordinators(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID,
    department_id: uuid.UUID,
    permission_codes: tuple[str, ...] = ("researchops.projects.view",),
    role_slugs: tuple[str, ...] = (CANONICAL_RESEARCH_COORDINATOR_ROLE_SLUG,),
) -> list[uuid.UUID]:
    """Return active scoped Research Coordinators eligible for project alerts."""
    validated_tenant = require_matching_tenant(tenant_id)
    if not role_slugs:
        return []
    coordinator_role_ids = list(
        Role.objects.filter(
            tenant_id=validated_tenant,
            slug__in=role_slugs,
            is_active=True,
            is_portal_role=False,
        ).values_list("id", flat=True)
    )
    if not coordinator_role_ids:
        return []
    assigned_coordinator_ids = set(
        MembershipRole.objects.filter(
            tenant_id=validated_tenant,
            role_id__in=coordinator_role_ids,
        ).values_list("membership_id", flat=True)
    )
    if not assigned_coordinator_ids:
        return []
    active_members = list(
        Membership.objects.filter(
            tenant_id=validated_tenant,
            id__in=assigned_coordinator_ids,
            status=MembershipStatus.ACTIVE,
            user__status=UserStatus.ACTIVE,
        )
        .exclude(scope_level=ScopeLevel.OWNED_ONLY)
        .only(
            "id",
            "scope_level",
            "primary_campus_id",
            "primary_department_id",
            "scoped_campus_ids",
            "scoped_department_ids",
        )
    )
    if not active_members:
        return []
    members_by_id = {m.id: m for m in active_members}
    rbac_matched = resolve_research_members_with_any_permission(
        tenant_id=validated_tenant,
        membership_ids=set(members_by_id.keys()),
        permission_codes=permission_codes,
    )
    scoped_ids: list[uuid.UUID] = []
    for mid in rbac_matched:
        member = members_by_id[mid]
        if ScopeResolver(member).allows_location(
            campus_id=campus_id,
            department_id=department_id,
        ):
            scoped_ids.append(mid)
    return sorted(scoped_ids, key=str)
