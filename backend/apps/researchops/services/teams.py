"""Research project team membership & faculty guide assignment contracts."""

from __future__ import annotations

import uuid
from collections.abc import Set as AbstractSet
from typing import Final, cast

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit.services import AuditService
from apps.core.exceptions import (
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.enums import GuideRole, ProjectMemberRole
from apps.researchops.exceptions import (
    DuplicateResourceError,
    InvalidStateTransitionError,
)
from apps.researchops.models import ProjectGuide, ResearchProjectMember
from apps.researchops.services.access import (
    assert_has_any_permission,
    get_project_for_scope,
    require_active_membership,
    require_matching_tenant,
    require_student_profile,
)

TEAM_MANAGE_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.projects.create",
    "researchops.projects.update",
    "researchops.projects.approve",
)
GUIDE_ASSIGN_PERMISSIONS: Final[tuple[str, ...]] = ("researchops.projects.approve",)

__all__ = [
    "GUIDE_ASSIGN_PERMISSIONS",
    "TEAM_MANAGE_PERMISSIONS",
    "add_project_member",
    "assign_project_guide",
    "deactivate_project_guide",
    "deactivate_project_member",
]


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
                    f"prj_mem:{member_row.id}:active:{member_row.joined_at.isoformat()}"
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
    """Assign faculty guide/co-guide, atomically swapping prior active PRIMARY_GUIDE."""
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

    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Assigner membership",
    )
    guide = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=guide_membership_id,
        field_label="Faculty guide membership",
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
