"""Research project team membership & faculty guide assignment contracts."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final, cast

from django.db import IntegrityError, transaction
from django.db.models import QuerySet
from django.utils import timezone

from apps.audit.services import AuditService
from apps.core.exceptions import (
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.tenancy import coerce_uuid
from apps.organizations.models import Membership
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import ScopeResolver
from apps.permissions.models import MembershipRole, Role
from apps.researchops.enums import (
    GuideRole,
    ProjectMemberRole,
    ResearchProjectStatus,
)
from apps.researchops.exceptions import (
    DuplicateResourceError,
    InvalidStateTransitionError,
)
from apps.researchops.models import (
    FacultyProfile,
    ProjectGuide,
    ResearchProjectMember,
    StudentProfile,
)
from apps.researchops.services.access import (
    assert_has_any_permission,
    get_project_for_scope,
    require_active_membership,
    require_matching_tenant,
    require_student_profile,
    require_writable_subscription,
)

TEAM_VIEW_PERMISSIONS: Final[tuple[str, ...]] = ("researchops.projects.view",)
TEAM_MANAGE_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.projects.create",
    "researchops.projects.update",
    "researchops.projects.approve",
)
GUIDE_ASSIGN_PERMISSIONS: Final[tuple[str, ...]] = ("researchops.projects.approve",)
CANONICAL_FACULTY_ROLE_SLUG: Final[str] = "faculty_member"
_TERMINAL_PROJECT_LOCK_STATUSES: Final[frozenset[str]] = frozenset(
    {ResearchProjectStatus.CANCELLED, ResearchProjectStatus.REJECTED}
)

__all__ = [
    "CANONICAL_FACULTY_ROLE_SLUG",
    "GUIDE_ASSIGN_PERMISSIONS",
    "TEAM_MANAGE_PERMISSIONS",
    "TEAM_VIEW_PERMISSIONS",
    "ProjectGuideDetail",
    "ProjectMemberDetail",
    "add_project_member",
    "assign_project_guide",
    "deactivate_project_guide",
    "deactivate_project_member",
    "enrich_project_guides",
    "enrich_project_members",
    "list_project_guides",
    "list_project_guides_queryset",
    "list_project_members",
    "list_project_members_queryset",
    "require_eligible_faculty_guide",
]


@dataclass(frozen=True, slots=True)
class ProjectMemberDetail:
    """Enriched read representation for a staff XOR student project member."""

    id: uuid.UUID
    research_project_id: uuid.UUID
    participant_type: str
    membership_id: uuid.UUID | None
    student_profile_id: uuid.UUID | None
    member_role: str
    joined_at: date
    is_active: bool
    display_name: str
    designation: str | None
    roll_number: str | None
    program: str | None


@dataclass(frozen=True, slots=True)
class ProjectGuideDetail:
    """Enriched read representation for a project faculty guide assignment."""

    id: uuid.UUID
    research_project_id: uuid.UUID
    guide_membership_id: uuid.UUID
    guide_role: str
    assigned_by_membership_id: uuid.UUID
    assigned_at: datetime
    is_active: bool
    guide_name: str
    guide_designation: str
    assigned_by_name: str


def enrich_project_members(
    *, tenant_id: uuid.UUID, rows: Sequence[ResearchProjectMember]
) -> list[ProjectMemberDetail]:
    """Batch-enrich project member rows with staff or student display metadata."""
    validated_tenant = require_matching_tenant(tenant_id)
    row_list = list(rows)
    if not row_list:
        return []
    member_ids = {
        row.membership_id for row in row_list if row.membership_id is not None
    }
    student_ids = {
        row.student_profile_id for row in row_list if row.student_profile_id is not None
    }
    members_by_id = (
        {
            m.id: m
            for m in Membership.objects.for_tenant(validated_tenant)
            .select_related("user")
            .filter(id__in=member_ids)
        }
        if member_ids
        else {}
    )
    students_by_id = (
        {
            s.id: s
            for s in StudentProfile.objects.for_tenant(validated_tenant)
            .filter(id__in=student_ids)
            .only("id", "roll_number", "full_name", "program")
        }
        if student_ids
        else {}
    )
    enriched: list[ProjectMemberDetail] = []
    for row in row_list:
        if row.membership_id is not None:
            m = members_by_id.get(row.membership_id)
            user = getattr(m, "user", None) if m is not None else None
            display_name = str(getattr(user, "full_name", "") or "")
            designation = str(getattr(m, "designation", "") or "") if m else ""
            enriched.append(
                ProjectMemberDetail(
                    id=row.id,
                    research_project_id=row.research_project_id,
                    participant_type="STAFF",
                    membership_id=row.membership_id,
                    student_profile_id=None,
                    member_role=row.member_role,
                    joined_at=row.joined_at,
                    is_active=row.is_active,
                    display_name=display_name,
                    designation=designation,
                    roll_number=None,
                    program=None,
                )
            )
        else:
            stu = (
                students_by_id.get(row.student_profile_id)
                if row.student_profile_id is not None
                else None
            )
            enriched.append(
                ProjectMemberDetail(
                    id=row.id,
                    research_project_id=row.research_project_id,
                    participant_type="STUDENT",
                    membership_id=None,
                    student_profile_id=row.student_profile_id,
                    member_role=row.member_role,
                    joined_at=row.joined_at,
                    is_active=row.is_active,
                    display_name=stu.full_name if stu is not None else "",
                    designation=None,
                    roll_number=stu.roll_number if stu is not None else "",
                    program=stu.program if stu is not None else "",
                )
            )
    return enriched


def enrich_project_guides(
    *, tenant_id: uuid.UUID, rows: Sequence[ProjectGuide]
) -> list[ProjectGuideDetail]:
    """Batch-enrich project guide assignments with faculty and assigner names."""
    validated_tenant = require_matching_tenant(tenant_id)
    row_list = list(rows)
    if not row_list:
        return []
    membership_ids = {row.guide_membership_id for row in row_list} | {
        row.assigned_by_membership_id for row in row_list
    }
    members_by_id = {
        m.id: m
        for m in Membership.objects.for_tenant(validated_tenant)
        .select_related("user")
        .filter(id__in=membership_ids)
    }
    enriched: list[ProjectGuideDetail] = []
    for row in row_list:
        guide_member = members_by_id.get(row.guide_membership_id)
        guide_user = (
            getattr(guide_member, "user", None) if guide_member is not None else None
        )
        assigner_member = members_by_id.get(row.assigned_by_membership_id)
        assigner_user = (
            getattr(assigner_member, "user", None)
            if assigner_member is not None
            else None
        )
        enriched.append(
            ProjectGuideDetail(
                id=row.id,
                research_project_id=row.research_project_id,
                guide_membership_id=row.guide_membership_id,
                guide_role=row.guide_role,
                assigned_by_membership_id=row.assigned_by_membership_id,
                assigned_at=row.assigned_at,
                is_active=row.is_active,
                guide_name=str(getattr(guide_user, "full_name", "") or ""),
                guide_designation=(
                    str(getattr(guide_member, "designation", "") or "")
                    if guide_member is not None
                    else ""
                ),
                assigned_by_name=str(getattr(assigner_user, "full_name", "") or ""),
            )
        )
    return enriched


def list_project_members_queryset(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    include_inactive: bool = False,
    trusted_internal: bool = False,
) -> QuerySet[ResearchProjectMember]:
    """Return scoped project member queryset ordered active-first."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        TEAM_VIEW_PERMISSIONS,
        detail=(
            "Viewing research project team members requires "
            "researchops.projects.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    project = get_project_for_scope(
        tenant_id=validated_tenant,
        project_id=coerce_uuid(project_id),
        scope=scope,
        action_label="Viewing team members on this research project",
        lock_for_update=False,
        trusted_internal=trusted_internal,
    )
    qs = ResearchProjectMember.objects.for_tenant(validated_tenant).filter(
        research_project_id=project.id
    )
    if not include_inactive:
        qs = qs.filter(is_active=True)
    return qs.order_by("-is_active", "-joined_at", "id")


def list_project_members(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    include_inactive: bool = False,
    trusted_internal: bool = False,
) -> list[ProjectMemberDetail]:
    """List scoped staff/student participants for a research project."""
    rows = list(
        list_project_members_queryset(
            tenant_id=tenant_id,
            project_id=project_id,
            scope=scope,
            caller_permissions=caller_permissions,
            include_inactive=include_inactive,
            trusted_internal=trusted_internal,
        )
    )
    return enrich_project_members(tenant_id=tenant_id, rows=rows)


def list_project_guides_queryset(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    include_inactive: bool = False,
    trusted_internal: bool = False,
) -> QuerySet[ProjectGuide]:
    """Return scoped project guide queryset ordered active and primary first."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        TEAM_VIEW_PERMISSIONS,
        detail=(
            "Viewing research project guides requires "
            "researchops.projects.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    project = get_project_for_scope(
        tenant_id=validated_tenant,
        project_id=coerce_uuid(project_id),
        scope=scope,
        action_label="Viewing guides on this research project",
        lock_for_update=False,
        trusted_internal=trusted_internal,
    )
    qs = ProjectGuide.objects.for_tenant(validated_tenant).filter(
        research_project_id=project.id
    )
    if not include_inactive:
        qs = qs.filter(is_active=True)
    return qs.order_by("-is_active", "-guide_role", "-assigned_at", "id")


def list_project_guides(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    include_inactive: bool = False,
    trusted_internal: bool = False,
) -> list[ProjectGuideDetail]:
    """List scoped faculty guide assignments (including optional history)."""
    rows = list(
        list_project_guides_queryset(
            tenant_id=tenant_id,
            project_id=project_id,
            scope=scope,
            caller_permissions=caller_permissions,
            include_inactive=include_inactive,
            trusted_internal=trusted_internal,
        )
    )
    return enrich_project_guides(tenant_id=tenant_id, rows=rows)


def add_project_member(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    membership_id: uuid.UUID | None = None,
    student_profile_id: uuid.UUID | None = None,
    member_role: str = ProjectMemberRole.TEAM_MEMBER,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> ResearchProjectMember:
    """Attach a staff membership XOR student_profile participant to a project."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        TEAM_MANAGE_PERMISSIONS,
        detail=(
            "Managing research project team members requires "
            "researchops.projects.create, .update, or .approve permission."
        ),
        trusted_internal=trusted_internal,
    )

    has_staff = membership_id is not None
    has_student = student_profile_id is not None
    if has_staff == has_student:
        raise ValidationDomainError(
            "Provide exactly one of membership_id or student_profile_id."
        )
    if member_role not in ProjectMemberRole.values:
        raise ValidationDomainError(f"Unsupported project member_role '{member_role}'.")
    require_writable_subscription(tenant_id=validated_tenant)

    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )
    if membership_id is not None:
        require_active_membership(
            tenant_id=validated_tenant,
            membership_id=membership_id,
            field_label="Project member",
        )
    if student_profile_id is not None:
        require_student_profile(
            tenant_id=validated_tenant,
            student_profile_id=student_profile_id,
            require_active=True,
        )

    with transaction.atomic():
        project = get_project_for_scope(
            tenant_id=validated_tenant,
            project_id=project_id,
            scope=scope,
            action_label="Managing team members on this research project",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        if project.status in _TERMINAL_PROJECT_LOCK_STATUSES:
            raise InvalidStateTransitionError(
                f"Cannot modify team members when project status is '{project.status}'."
            )
        lookup_kwargs: dict[str, object] = (
            {"membership_id": membership_id}
            if membership_id is not None
            else {"student_profile_id": student_profile_id}
        )
        existing = (
            ResearchProjectMember.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(research_project_id=project.id, **lookup_kwargs)
            .first()
        )
        reactivated = False
        if existing is not None:
            if existing.is_active:
                raise DuplicateResourceError(
                    "Participant is already an active member of this project."
                )
            existing.member_role = member_role
            existing.joined_at = timezone.localdate()
            existing.is_active = True
            existing.clean_fields()
            existing.clean()
            existing.save(update_fields=["member_role", "joined_at", "is_active"])
            member_row = cast(ResearchProjectMember, existing)
            reactivated = True
        else:
            try:
                member_row = cast(
                    ResearchProjectMember,
                    ResearchProjectMember.objects.create(
                        tenant_id=validated_tenant,
                        research_project_id=project.id,
                        membership_id=membership_id,
                        student_profile_id=student_profile_id,
                        member_role=member_role,
                        joined_at=timezone.localdate(),
                        is_active=True,
                    ),
                )
            except IntegrityError as exc:
                raise DuplicateResourceError(
                    "Participant is already registered on this project."
                ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="researchops.project_member_added",
            resource_type="research_project",
            resource_id=project.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "member_row_id": str(member_row.id),
                "membership_id": str(membership_id) if membership_id else None,
                "student_profile_id": (
                    str(student_profile_id) if student_profile_id else None
                ),
                "member_role": member_role,
                "reactivated": reactivated,
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )

        if membership_id is not None:
            OutboxService.publish(
                event_type="researchops.project.assigned",
                aggregate_type="research_project",
                aggregate_id=project.id,
                tenant_id=validated_tenant,
                actor_user_id=actor_user_id,
                actor_membership_id=actor.id,
                data={
                    "project_id": str(project.id),
                    "project_code": project.project_code,
                    "title": project.title,
                    "member_row_id": str(member_row.id),
                    "target_membership_id": str(membership_id),
                    "member_role": member_role,
                },
                idempotency_key=(
                    f"prj_mem:{member_row.id}:active:{timezone.now().isoformat()}"
                ),
            )

        return member_row


def deactivate_project_member(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    member_row_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> ResearchProjectMember:
    """Soft-remove a participant from an active research project roster."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        TEAM_MANAGE_PERMISSIONS,
        detail=(
            "Removing research project team members requires "
            "researchops.projects.create, .update, or .approve permission."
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
            project_id=project_id,
            scope=scope,
            action_label="Deactivating a team member on this research project",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        if project.status in _TERMINAL_PROJECT_LOCK_STATUSES:
            raise InvalidStateTransitionError(
                f"Cannot modify team members when project status is '{project.status}'."
            )
        member_row = (
            ResearchProjectMember.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=member_row_id, research_project_id=project.id)
            .first()
        )
        if member_row is None:
            raise ResourceNotFoundDomainError(
                "Referenced project member record was not found."
            )
        if not member_row.is_active:
            raise InvalidStateTransitionError(
                "Project member assignment is already inactive."
            )
        member_row.is_active = False
        member_row.save(update_fields=["is_active"])

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="researchops.project_member_deactivated",
            resource_type="research_project",
            resource_id=project.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "member_row_id": str(member_row.id),
                "membership_id": (
                    str(member_row.membership_id) if member_row.membership_id else None
                ),
                "student_profile_id": (
                    str(member_row.student_profile_id)
                    if member_row.student_profile_id
                    else None
                ),
                "member_role": member_row.member_role,
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return cast(ResearchProjectMember, member_row)


def require_eligible_faculty_guide(
    *,
    tenant_id: uuid.UUID,
    guide_membership_id: uuid.UUID,
    lock_for_update: bool = False,
) -> tuple[Membership, FacultyProfile]:
    """Validate active membership, active user, faculty_member role & FacultyProfile."""
    validated_tenant = require_matching_tenant(tenant_id)
    guide_uuid = coerce_uuid(guide_membership_id)
    guide = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=guide_uuid,
        field_label="Faculty guide membership",
        lock_for_update=lock_for_update,
    )
    assigned_role_ids = list(
        MembershipRole.objects.filter(
            tenant_id=validated_tenant,
            membership_id=guide.id,
        ).values_list("role_id", flat=True)
    )
    has_faculty_role = bool(assigned_role_ids) and (
        Role.objects.filter(
            tenant_id=validated_tenant,
            id__in=assigned_role_ids,
            slug=CANONICAL_FACULTY_ROLE_SLUG,
            is_active=True,
            is_portal_role=False,
        ).exists()
    )
    if not has_faculty_role:
        raise ValidationDomainError(
            "Target institutional member must hold the active canonical "
            f"'{CANONICAL_FACULTY_ROLE_SLUG}' role to serve as a project guide."
        )
    profile_qs = FacultyProfile.objects.for_tenant(validated_tenant).filter(
        membership_id=guide.id
    )
    if lock_for_update:
        profile_qs = profile_qs.select_for_update()
    profile = profile_qs.only("id", "tenant_id", "membership_id").first()
    if (
        profile is None
        or profile.tenant_id != validated_tenant
        or profile.membership_id != guide.id
    ):
        raise ValidationDomainError(
            "Target faculty member must have an institutional FacultyProfile "
            "in this tenant before being assigned as a project guide."
        )
    return guide, cast(FacultyProfile, profile)


def assign_project_guide(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    guide_membership_id: uuid.UUID,
    guide_role: str = GuideRole.PRIMARY_GUIDE,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> ProjectGuide:
    """Assign eligible faculty guide, atomically swapping prior active PRIMARY_GUIDE."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        GUIDE_ASSIGN_PERMISSIONS,
        detail=(
            "Assigning faculty guides requires researchops.projects.approve permission."
        ),
        trusted_internal=trusted_internal,
    )
    if guide_role not in GuideRole.values:
        raise ValidationDomainError(f"Unsupported guide_role '{guide_role}'.")
    require_writable_subscription(tenant_id=validated_tenant)

    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Assigner membership",
    )

    with transaction.atomic():
        project = get_project_for_scope(
            tenant_id=validated_tenant,
            project_id=project_id,
            scope=scope,
            action_label="Assigning a guide on this research project",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        if project.status in _TERMINAL_PROJECT_LOCK_STATUSES:
            raise InvalidStateTransitionError(
                "Cannot modify faculty guides when project status is "
                f"'{project.status}'."
            )
        # Check eligibility atomically before mutating ProjectGuide rows.
        guide, _ = require_eligible_faculty_guide(
            tenant_id=validated_tenant,
            guide_membership_id=guide_membership_id,
            lock_for_update=True,
        )
        existing_guides = list(
            ProjectGuide.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(research_project_id=project.id)
        )
        target_row = next(
            (g for g in existing_guides if g.guide_membership_id == guide.id), None
        )
        if (
            target_row is not None
            and target_row.is_active
            and target_row.guide_role == guide_role
        ):
            raise DuplicateResourceError(
                f"Membership is already assigned as an active {guide_role}."
            )

        deactivated_primary_ids: list[str] = []
        if guide_role == GuideRole.PRIMARY_GUIDE:
            for existing in existing_guides:
                if (
                    existing.guide_membership_id != guide.id
                    and existing.is_active
                    and existing.guide_role == GuideRole.PRIMARY_GUIDE
                ):
                    existing.is_active = False
                    existing.save(update_fields=["is_active"])
                    deactivated_primary_ids.append(str(existing.guide_membership_id))

        assigned_at = timezone.now()
        if target_row is not None:
            target_row.guide_role = guide_role
            target_row.assigned_by_membership_id = actor.id
            target_row.assigned_at = assigned_at
            target_row.is_active = True
            target_row.clean_fields()
            target_row.clean()
            target_row.save(
                update_fields=[
                    "guide_role",
                    "assigned_by_membership_id",
                    "assigned_at",
                    "is_active",
                ]
            )
            guide_row = cast(ProjectGuide, target_row)
        else:
            try:
                guide_row = cast(
                    ProjectGuide,
                    ProjectGuide.objects.create(
                        tenant_id=validated_tenant,
                        research_project_id=project.id,
                        guide_membership_id=guide.id,
                        guide_role=guide_role,
                        assigned_by_membership_id=actor.id,
                        assigned_at=assigned_at,
                        is_active=True,
                    ),
                )
            except IntegrityError as exc:
                raise DuplicateResourceError(
                    "Guide assignment conflicts with an existing active primary guide."
                ) from exc

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="researchops.project_guide_assigned",
            resource_type="research_project",
            resource_id=project.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "guide_row_id": str(guide_row.id),
                "guide_membership_id": str(guide.id),
                "guide_role": guide_role,
                "deactivated_primary_guide_ids": deactivated_primary_ids,
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )

        recipients = [
            str(mid)
            for mid in sorted(
                {
                    guide.id,
                    *(
                        [project.principal_investigator_id]
                        if project.principal_investigator_id is not None
                        else []
                    ),
                },
                key=str,
            )
        ]
        OutboxService.publish(
            event_type="researchops.project.guide_assigned",
            aggregate_type="research_project",
            aggregate_id=project.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            data={
                "project_id": str(project.id),
                "project_code": project.project_code,
                "title": project.title,
                "guide_row_id": str(guide_row.id),
                "guide_membership_id": str(guide.id),
                "guide_role": guide_role,
                "recipient_membership_ids": recipients,
            },
            idempotency_key=f"prj_gd:{guide_row.id}:{guide_role}:{assigned_at.isoformat()}",
        )
        return guide_row


def deactivate_project_guide(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    guide_row_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> ProjectGuide:
    """Deactivate an existing active guide assignment on a research project."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        GUIDE_ASSIGN_PERMISSIONS,
        detail=(
            "Deactivating faculty guides requires "
            "researchops.projects.approve permission."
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
            project_id=project_id,
            scope=scope,
            action_label="Deactivating a guide on this research project",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        if project.status in _TERMINAL_PROJECT_LOCK_STATUSES:
            raise InvalidStateTransitionError(
                "Cannot modify faculty guides when project status is "
                f"'{project.status}'."
            )
        guide_row = (
            ProjectGuide.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(id=guide_row_id, research_project_id=project.id)
            .first()
        )
        if guide_row is None:
            raise ResourceNotFoundDomainError(
                "Referenced project guide record was not found."
            )
        if not guide_row.is_active:
            raise InvalidStateTransitionError("Project guide is already inactive.")
        guide_row.is_active = False
        guide_row.save(update_fields=["is_active"])

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="researchops.project_guide_deactivated",
            resource_type="research_project",
            resource_id=project.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "guide_row_id": str(guide_row.id),
                "guide_membership_id": str(guide_row.guide_membership_id),
                "guide_role": guide_row.guide_role,
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return cast(ProjectGuide, guide_row)
