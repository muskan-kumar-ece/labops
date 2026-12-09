"""Research project creation, metadata updates, lifecycle & history contracts."""

from __future__ import annotations

import uuid
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Final, cast

from django.db import IntegrityError, transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from apps.audit.services import AuditService
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ValidationDomainError,
)
from apps.core.tenancy import coerce_uuid
from apps.organizations.models import ScopeLevel
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.enums import (
    ALLOWED_PROJECT_STATUS_TRANSITIONS,
    REVIEW_REQUIRED_PROJECT_TARGET_STATUSES,
    IncubationStage,
    ResearchProjectStatus,
    ResearchProjectType,
)
from apps.researchops.exceptions import (
    DuplicateResourceError,
    InvalidStateTransitionError,
)
from apps.researchops.models import (
    InnovationProject,
    ProjectStatusHistory,
    ResearchProject,
)
from apps.researchops.quota_guards import (
    assert_research_project_quota,
    consumes_project_quota,
)
from apps.researchops.services.access import (
    assert_campus_department_scope,
    assert_expected_updated_at,
    assert_has_any_permission,
    filter_projects_by_scope,
    get_project_for_scope,
    normalize_pagination_window,
    require_active_department,
    require_active_membership,
    require_matching_tenant,
    require_writable_subscription,
    resolve_project_notification_recipients,
)

PROJECT_VIEW_PERMISSIONS: Final[tuple[str, ...]] = ("researchops.projects.view",)
PROJECT_CREATE_PERMISSIONS: Final[tuple[str, ...]] = ("researchops.projects.create",)
PROJECT_WRITE_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.projects.update",
    "researchops.projects.approve",
)
PROJECT_APPROVE_PERMISSIONS: Final[tuple[str, ...]] = ("researchops.projects.approve",)
PROJECT_INITIAL_ALLOWED_STATUSES: Final[frozenset[str]] = frozenset(
    {
        ResearchProjectStatus.DRAFT,
        ResearchProjectStatus.PROPOSED,
        ResearchProjectStatus.IN_PROGRESS,
    }
)
_UNSET: Final[Any] = object()

__all__ = [
    "PROJECT_APPROVE_PERMISSIONS",
    "PROJECT_CREATE_PERMISSIONS",
    "PROJECT_INITIAL_ALLOWED_STATUSES",
    "PROJECT_VIEW_PERMISSIONS",
    "PROJECT_WRITE_PERMISSIONS",
    "InnovationProjectInput",
    "ProjectStatusTransitionResult",
    "ResearchProjectCreationResult",
    "append_initial_project_history",
    "create_research_project",
    "get_research_project",
    "list_project_status_history",
    "list_research_projects",
    "transition_research_project_status",
    "update_research_project",
]


@dataclass(frozen=True, slots=True)
class InnovationProjectInput:
    """Validated 1:1 extension fields for INNOVATION projects (DD §5.13)."""

    problem_statement: str = ""
    trl_level: int = 1
    incubation_stage: str = IncubationStage.IDEATION
    target_sector: str = ""


@dataclass(frozen=True, slots=True)
class ResearchProjectCreationResult:
    """Atomic output pairing new ResearchProject, optional Innovation ext & history."""

    project: ResearchProject
    innovation_profile: InnovationProject | None
    history_entry: ProjectStatusHistory


@dataclass(frozen=True, slots=True)
class ProjectStatusTransitionResult:
    """Atomic output pairing the updated project with its immutable history entry."""

    project: ResearchProject
    history_entry: ProjectStatusHistory


def _validate_innovation_input(
    innovation: InnovationProjectInput | None,
) -> InnovationProjectInput:
    payload = innovation if innovation is not None else InnovationProjectInput()
    if (
        isinstance(payload.trl_level, bool)
        or not isinstance(payload.trl_level, int)
        or not 1 <= payload.trl_level <= 9
    ):
        raise ValidationDomainError(
            "Innovation trl_level must be an integer between 1 and 9."
        )
    if payload.incubation_stage not in IncubationStage.values:
        raise ValidationDomainError(
            f"Unsupported innovation incubation_stage '{payload.incubation_stage}'."
        )
    if not isinstance(payload.problem_statement, str):
        raise ValidationDomainError("Innovation problem_statement must be a string.")
    if not isinstance(payload.target_sector, str):
        raise ValidationDomainError("Innovation target_sector must be a string.")
    clean_sector = payload.target_sector.strip()
    if len(clean_sector) > 100:
        raise ValidationDomainError(
            "Innovation target_sector must not exceed 100 characters."
        )
    return InnovationProjectInput(
        problem_statement=payload.problem_statement.strip(),
        trl_level=payload.trl_level,
        incubation_stage=payload.incubation_stage,
        target_sector=clean_sector,
    )


def _validate_project_dates(
    *,
    start_date: date | None,
    expected_end_date: date | None,
) -> None:
    if (
        start_date is not None
        and expected_end_date is not None
        and expected_end_date < start_date
    ):
        raise ValidationDomainError(
            "expected_end_date cannot be earlier than start_date."
        )


def _validate_project_code(raw_code: object) -> str:
    if not isinstance(raw_code, str):
        raise ValidationDomainError("project_code must be a string.")
    cleaned = raw_code.strip()
    if not cleaned or len(cleaned) > 48:
        raise ValidationDomainError("project_code must be 1-48 characters.")
    return cleaned


def _validate_project_title(raw_title: object) -> str:
    if not isinstance(raw_title, str):
        raise ValidationDomainError("title must be a string.")
    cleaned = raw_title.strip()
    if not cleaned or len(cleaned) > 255:
        raise ValidationDomainError("title must be 1-255 characters.")
    return cleaned


def _assert_direct_start_authorized(
    *,
    caller_permissions: AbstractSet[str] | None,
    scope: ScopeResolver | None,
    actor_membership_id: uuid.UUID,
    principal_investigator_id: uuid.UUID | None,
    trusted_internal: bool,
    detail: str,
) -> None:
    """Enforce PI/Admin restriction for initial IN_PROGRESS and DRAFT -> IN_PROGRESS."""
    if trusted_internal:
        return
    if caller_permissions and any(
        perm in caller_permissions for perm in PROJECT_APPROVE_PERMISSIONS
    ):
        return
    caller_matches_actor = scope is None or scope.membership.id == actor_membership_id
    if (
        caller_matches_actor
        and principal_investigator_id is not None
        and actor_membership_id == principal_investigator_id
    ):
        return
    raise PermissionDeniedDomainError(detail)


def append_initial_project_history(
    *,
    tenant_id: uuid.UUID,
    project: ResearchProject,
    actor_membership_id: uuid.UUID,
    remarks: str = "Initial project record",
) -> ProjectStatusHistory:
    """Record the initial append-only ProjectStatusHistory entry (from_status=None)."""
    validated_tenant = require_matching_tenant(tenant_id)
    return cast(
        ProjectStatusHistory,
        ProjectStatusHistory.objects.create(
            tenant_id=validated_tenant,
            research_project_id=project.id,
            from_status=None,
            to_status=project.status,
            changed_by_membership_id=actor_membership_id,
            remarks=(remarks or "").strip(),
        ),
    )


def create_research_project(
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID,
    project_code: str,
    title: str,
    project_type: str,
    campus_id: uuid.UUID | None = None,
    description: str = "",
    principal_investigator_id: uuid.UUID | None = None,
    start_date: date | None = None,
    expected_end_date: date | None = None,
    status: str = ResearchProjectStatus.DRAFT,
    innovation: InnovationProjectInput | None = None,
    remarks: str = "",
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> ResearchProjectCreationResult:
    """Create a unified ResearchProject with GOV-004 quotas, history, audit & outbox."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PROJECT_CREATE_PERMISSIONS,
        detail=(
            "Creating research projects requires "
            "researchops.projects.create permission."
        ),
        trusted_internal=trusted_internal,
    )
    require_writable_subscription(tenant_id=validated_tenant)

    if project_type not in ResearchProjectType.values:
        raise ValidationDomainError(
            f"Unsupported research project_type '{project_type}'."
        )
    if status not in PROJECT_INITIAL_ALLOWED_STATUSES:
        raise ValidationDomainError(
            "Initial project status on creation must be "
            "DRAFT, PROPOSED, or IN_PROGRESS."
        )

    clean_code = _validate_project_code(project_code)
    clean_title = _validate_project_title(title)
    if not isinstance(description, str):
        raise ValidationDomainError("description must be a string.")
    clean_description = description.strip()
    _validate_project_dates(start_date=start_date, expected_end_date=expected_end_date)

    if (
        project_type == ResearchProjectType.FACULTY_RESEARCH
        and principal_investigator_id is None
    ):
        raise ValidationDomainError(
            "principal_investigator_id is required for FACULTY_RESEARCH projects."
        )

    validated_innovation: InnovationProjectInput | None = None
    if innovation is not None and project_type != ResearchProjectType.INNOVATION:
        raise ValidationDomainError(
            "Innovation details are permitted only for INNOVATION projects."
        )
    if project_type == ResearchProjectType.INNOVATION:
        validated_innovation = _validate_innovation_input(innovation)

    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )
    pi_uuid = (
        coerce_uuid(principal_investigator_id)
        if principal_investigator_id is not None
        else None
    )
    if pi_uuid is not None:
        require_active_membership(
            tenant_id=validated_tenant,
            membership_id=pi_uuid,
            field_label="Principal investigator",
        )

    dept = require_active_department(
        tenant_id=validated_tenant,
        department_id=department_id,
        campus_id=campus_id,
    )
    assert_campus_department_scope(
        scope=scope,
        campus_id=dept.campus_id,
        department_id=dept.id,
        owner_membership_id=actor.id,
        action_label="Creating a research project",
        trusted_internal=trusted_internal,
    )
    if (
        scope is not None
        and scope.scope_level == ScopeLevel.OWNED_ONLY
        and (
            actor.id != scope.membership.id
            or (pi_uuid is not None and pi_uuid != scope.membership.id)
        )
    ):
        raise PermissionDeniedDomainError(
            "OWNED_ONLY scope cannot create projects owned by another member."
        )
    if status == ResearchProjectStatus.IN_PROGRESS:
        _assert_direct_start_authorized(
            caller_permissions=caller_permissions,
            scope=scope,
            actor_membership_id=actor.id,
            principal_investigator_id=pi_uuid,
            trusted_internal=trusted_internal,
            detail=(
                "Direct project start (IN_PROGRESS) requires "
                "researchops.projects.approve permission or active PI ownership."
            ),
        )

    clean_remarks = (remarks or "").strip() or "Initial project record"

    with transaction.atomic():
        if consumes_project_quota(status):
            assert_research_project_quota(
                tenant_id=validated_tenant,
                project_type=project_type,
                target_status=status,
                requested_delta=1,
                lock_for_update=True,
            )

        if (
            ResearchProject.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(project_code__iexact=clean_code)
            .exists()
        ):
            raise DuplicateResourceError(
                f"Research project code '{clean_code}' already exists in this "
                "institution."
            )

        project = ResearchProject(
            tenant_id=validated_tenant,
            campus_id=dept.campus_id,
            department_id=dept.id,
            project_code=clean_code,
            title=clean_title,
            description=clean_description,
            project_type=project_type,
            principal_investigator_id=pi_uuid,
            created_by_membership_id=actor.id,
            start_date=start_date,
            expected_end_date=expected_end_date,
            status=status,
        )
        project.clean_fields()
        project.clean()
        try:
            with transaction.atomic():
                project.save()
        except IntegrityError as exc:
            raise DuplicateResourceError(
                f"Research project code '{clean_code}' already exists in this "
                "institution."
            ) from exc

        innovation_profile: InnovationProject | None = None
        if validated_innovation is not None:
            innovation_profile = InnovationProject(
                tenant_id=validated_tenant,
                research_project_id=project.id,
                problem_statement=validated_innovation.problem_statement,
                trl_level=validated_innovation.trl_level,
                incubation_stage=validated_innovation.incubation_stage,
                target_sector=validated_innovation.target_sector,
            )
            innovation_profile.clean_fields()
            innovation_profile.clean()
            innovation_profile.save()

        history_entry = append_initial_project_history(
            tenant_id=validated_tenant,
            project=project,
            actor_membership_id=actor.id,
            remarks=clean_remarks,
        )

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="researchops.project_created",
            resource_type="research_project",
            resource_id=project.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "project_code": project.project_code,
                "project_type": project.project_type,
                "status": project.status,
                "campus_id": str(project.campus_id),
                "department_id": str(project.department_id),
                "principal_investigator_id": (
                    str(project.principal_investigator_id)
                    if project.principal_investigator_id
                    else None
                ),
                "history_id": str(history_entry.id),
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )

        recipients = (
            resolve_project_notification_recipients(
                tenant_id=validated_tenant,
                project=project,
                include_active_team=False,
                include_active_guides=False,
                extra_membership_ids=(actor.id,),
            )
            if project.status != ResearchProjectStatus.DRAFT
            else []
        )
        OutboxService.publish(
            event_type="researchops.project.created",
            aggregate_type="research_project",
            aggregate_id=project.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            data={
                "project_id": str(project.id),
                "project_code": project.project_code,
                "title": project.title,
                "project_type": project.project_type,
                "status": project.status,
                "history_id": str(history_entry.id),
                "recipient_membership_ids": [str(mid) for mid in recipients],
            },
            idempotency_key=f"prj_cr:{project.id}",
        )

        return ResearchProjectCreationResult(
            project=project,
            innovation_profile=innovation_profile,
            history_entry=history_entry,
        )


def update_research_project(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    title: str | Any = _UNSET,
    description: str | Any = _UNSET,
    principal_investigator_id: uuid.UUID | None | Any = _UNSET,
    start_date: date | None | Any = _UNSET,
    expected_end_date: date | None | Any = _UNSET,
    outcome_summary: str | Any = _UNSET,
    expected_updated_at: datetime | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> ResearchProject:
    """Update editable project metadata cleanly without bypassing status lifecycle."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PROJECT_WRITE_PERMISSIONS,
        detail=(
            "Updating research project details requires "
            "researchops.projects.update or researchops.projects.approve permission."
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
            action_label="Updating this research project",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        assert_expected_updated_at(
            actual=project.updated_at,
            expected=expected_updated_at,
            resource_label="Research project",
        )
        if project.status in {
            ResearchProjectStatus.CANCELLED,
            ResearchProjectStatus.REJECTED,
        }:
            raise InvalidStateTransitionError(
                f"Cannot modify project metadata when status is '{project.status}'."
            )

        changes: dict[str, Any] = {}
        update_fields: list[str] = []

        if title is not _UNSET:
            clean_title = _validate_project_title(title)
            if clean_title != project.title:
                changes["title"] = {"from": project.title, "to": clean_title}
                project.title = clean_title
                update_fields.append("title")

        if description is not _UNSET:
            if not isinstance(description, str):
                raise ValidationDomainError("description must be a string.")
            clean_desc = description.strip()
            if clean_desc != project.description:
                changes["description"] = {
                    "from": project.description,
                    "to": clean_desc,
                }
                project.description = clean_desc
                update_fields.append("description")

        if outcome_summary is not _UNSET:
            if not isinstance(outcome_summary, str):
                raise ValidationDomainError("outcome_summary must be a string.")
            clean_outcome = outcome_summary.strip()
            if clean_outcome != project.outcome_summary:
                changes["outcome_summary"] = {
                    "from": project.outcome_summary,
                    "to": clean_outcome,
                }
                project.outcome_summary = clean_outcome
                update_fields.append("outcome_summary")

        if principal_investigator_id is not _UNSET:
            new_pi = (
                coerce_uuid(principal_investigator_id)
                if principal_investigator_id is not None
                else None
            )
            if (
                project.project_type == ResearchProjectType.FACULTY_RESEARCH
                and new_pi is None
            ):
                raise ValidationDomainError(
                    "principal_investigator_id is required for "
                    "FACULTY_RESEARCH projects."
                )
            if new_pi is not None and new_pi != project.principal_investigator_id:
                require_active_membership(
                    tenant_id=validated_tenant,
                    membership_id=new_pi,
                    field_label="Principal investigator",
                )
            if new_pi != project.principal_investigator_id:
                changes["principal_investigator_id"] = {
                    "from": (
                        str(project.principal_investigator_id)
                        if project.principal_investigator_id
                        else None
                    ),
                    "to": str(new_pi) if new_pi else None,
                }
                project.principal_investigator_id = new_pi
                update_fields.append("principal_investigator_id")

        next_start = project.start_date if start_date is _UNSET else start_date
        next_expected_end = (
            project.expected_end_date
            if expected_end_date is _UNSET
            else expected_end_date
        )
        _validate_project_dates(
            start_date=next_start,
            expected_end_date=next_expected_end,
        )
        if next_start != project.start_date:
            changes["start_date"] = {
                "from": project.start_date.isoformat() if project.start_date else None,
                "to": next_start.isoformat() if next_start else None,
            }
            project.start_date = next_start
            update_fields.append("start_date")
        if next_expected_end != project.expected_end_date:
            changes["expected_end_date"] = {
                "from": (
                    project.expected_end_date.isoformat()
                    if project.expected_end_date
                    else None
                ),
                "to": next_expected_end.isoformat() if next_expected_end else None,
            }
            project.expected_end_date = next_expected_end
            update_fields.append("expected_end_date")

        if not update_fields:
            return project

        project.clean_fields()
        project.clean()
        project.save(update_fields=[*update_fields, "updated_at"])

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="researchops.project_updated",
            resource_type="research_project",
            resource_id=project.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes=changes,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return project


def get_research_project(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    trusted_internal: bool = False,
) -> ResearchProject:
    """Retrieve a single scoped ResearchProject within active tenant context."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PROJECT_VIEW_PERMISSIONS,
        detail=(
            "Viewing research projects requires researchops.projects.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    return get_project_for_scope(
        tenant_id=validated_tenant,
        project_id=coerce_uuid(project_id),
        scope=scope,
        action_label="Viewing this research project",
        trusted_internal=trusted_internal,
    )


def list_research_projects(
    *,
    tenant_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    project_type: str | None = None,
    status: str | None = None,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    search: str | None = None,
    limit: int = 25,
    offset: int = 0,
    trusted_internal: bool = False,
) -> list[ResearchProject]:
    """List scoped ResearchProject rows matching type/status/org/search filters."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PROJECT_VIEW_PERMISSIONS,
        detail=(
            "Listing research projects requires researchops.projects.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    safe_limit, safe_offset = normalize_pagination_window(limit=limit, offset=offset)

    qs: QuerySet[ResearchProject] = filter_projects_by_scope(
        tenant_id=validated_tenant,
        queryset=ResearchProject.objects.for_tenant(validated_tenant),
        scope=scope,
        trusted_internal=trusted_internal,
    )
    if project_type is not None:
        if project_type not in ResearchProjectType.values:
            raise ValidationDomainError(
                f"Unsupported research project_type '{project_type}'."
            )
        qs = qs.filter(project_type=project_type)
    if status is not None:
        if status not in ResearchProjectStatus.values:
            raise ValidationDomainError(f"Unsupported project status '{status}'.")
        qs = qs.filter(status=status)
    if campus_id is not None:
        qs = qs.filter(campus_id=coerce_uuid(campus_id))
    if department_id is not None:
        qs = qs.filter(department_id=coerce_uuid(department_id))
    clean_search = (search or "").strip()
    if clean_search:
        qs = qs.filter(
            Q(project_code__icontains=clean_search) | Q(title__icontains=clean_search)
        )
    return list(
        qs.order_by("-created_at", "id")[safe_offset : safe_offset + safe_limit]
    )


def list_project_status_history(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    trusted_internal: bool = False,
) -> list[ProjectStatusHistory]:
    """Return ordered immutable status history for a scoped ResearchProject."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        PROJECT_VIEW_PERMISSIONS,
        detail=(
            "Viewing project status history requires "
            "researchops.projects.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    project = get_project_for_scope(
        tenant_id=validated_tenant,
        project_id=coerce_uuid(project_id),
        scope=scope,
        action_label="Viewing status history for this research project",
        trusted_internal=trusted_internal,
    )
    return list(
        ProjectStatusHistory.objects.for_tenant(validated_tenant)
        .filter(research_project_id=project.id)
        .order_by("changed_at", "id")
    )


def transition_research_project_status(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    to_status: str,
    remarks: str = "",
    outcome_summary: str | None = None,
    actual_end_date: date | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    expected_updated_at: datetime | None = None,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> ProjectStatusTransitionResult:
    """Validate and apply an institutional ResearchProject status transition."""
    validated_tenant = require_matching_tenant(tenant_id)
    if to_status not in ResearchProjectStatus.values:
        raise ValidationDomainError(f"Unsupported project status '{to_status}'.")

    if to_status in REVIEW_REQUIRED_PROJECT_TARGET_STATUSES:
        assert_has_any_permission(
            caller_permissions,
            PROJECT_APPROVE_PERMISSIONS,
            detail=(
                f"Transitioning a project to '{to_status}' requires "
                "researchops.projects.approve permission."
            ),
            trusted_internal=trusted_internal,
        )
    else:
        assert_has_any_permission(
            caller_permissions,
            PROJECT_WRITE_PERMISSIONS,
            detail=(
                "Updating project lifecycle status requires "
                "researchops.projects.update or researchops.projects.approve."
            ),
            trusted_internal=trusted_internal,
        )

    if actual_end_date is not None and to_status not in {
        ResearchProjectStatus.COMPLETED,
        ResearchProjectStatus.CANCELLED,
    }:
        raise ValidationDomainError(
            "actual_end_date may only be supplied on "
            "COMPLETED or CANCELLED transitions."
        )
    if outcome_summary is not None and not isinstance(outcome_summary, str):
        raise ValidationDomainError("outcome_summary must be a string.")

    require_writable_subscription(tenant_id=validated_tenant)
    actor = require_active_membership(
        tenant_id=validated_tenant,
        membership_id=actor_membership_id,
        field_label="Actor membership",
    )
    clean_remarks = (remarks or "").strip()

    with transaction.atomic():
        project = get_project_for_scope(
            tenant_id=validated_tenant,
            project_id=project_id,
            scope=scope,
            action_label="Transitioning this research project",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        from_status = project.status
        if (
            from_status == ResearchProjectStatus.DRAFT
            and to_status == ResearchProjectStatus.IN_PROGRESS
        ):
            _assert_direct_start_authorized(
                caller_permissions=caller_permissions,
                scope=scope,
                actor_membership_id=actor.id,
                principal_investigator_id=project.principal_investigator_id,
                trusted_internal=trusted_internal,
                detail=(
                    "Direct transition from DRAFT to IN_PROGRESS requires "
                    "researchops.projects.approve permission or active PI ownership."
                ),
            )
        assert_expected_updated_at(
            actual=project.updated_at,
            expected=expected_updated_at,
            resource_label="Research project",
        )

        allowed_targets = ALLOWED_PROJECT_STATUS_TRANSITIONS.get(
            from_status, frozenset()
        )
        if to_status not in allowed_targets:
            raise InvalidStateTransitionError(
                f"Cannot transition research project from '{from_status}' "
                f"to '{to_status}'."
            )

        if not consumes_project_quota(from_status) and consumes_project_quota(
            to_status
        ):
            assert_research_project_quota(
                tenant_id=validated_tenant,
                project_type=project.project_type,
                target_status=to_status,
                requested_delta=1,
                lock_for_update=True,
            )

        update_fields = ["status", "updated_at"]
        project.status = to_status
        if actual_end_date is not None:
            if (
                to_status == ResearchProjectStatus.COMPLETED
                and project.start_date is not None
                and actual_end_date < project.start_date
            ):
                raise ValidationDomainError(
                    "actual_end_date cannot be earlier than start_date."
                )
            project.actual_end_date = actual_end_date
            update_fields.append("actual_end_date")
        elif (
            to_status
            in {ResearchProjectStatus.COMPLETED, ResearchProjectStatus.CANCELLED}
            and project.actual_end_date is None
        ):
            project.actual_end_date = timezone.localdate()
            update_fields.append("actual_end_date")

        if outcome_summary is not None:
            clean_outcome = outcome_summary.strip()
            if clean_outcome != project.outcome_summary:
                project.outcome_summary = clean_outcome
                update_fields.append("outcome_summary")

        project.clean_fields()
        project.clean()
        project.save(update_fields=update_fields)

        history_entry = cast(
            ProjectStatusHistory,
            ProjectStatusHistory.objects.create(
                tenant_id=validated_tenant,
                research_project_id=project.id,
                from_status=from_status,
                to_status=to_status,
                changed_by_membership_id=actor.id,
                remarks=clean_remarks,
            ),
        )

        transition_changes: dict[str, Any] = {
            "history_id": str(history_entry.id),
            "project_code": project.project_code,
            "from_status": from_status,
            "to_status": to_status,
            "remarks": clean_remarks,
        }
        if "actual_end_date" in update_fields and project.actual_end_date is not None:
            transition_changes["actual_end_date"] = project.actual_end_date.isoformat()
        if "outcome_summary" in update_fields:
            transition_changes["outcome_summary"] = project.outcome_summary

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="researchops.project_status_changed",
            resource_type="research_project",
            resource_id=project.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes=transition_changes,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )

        recipients = resolve_project_notification_recipients(
            tenant_id=validated_tenant,
            project=project,
        )
        OutboxService.publish(
            event_type="researchops.project.status_changed",
            aggregate_type="research_project",
            aggregate_id=project.id,
            tenant_id=validated_tenant,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            data={
                "project_id": str(project.id),
                "project_code": project.project_code,
                "title": project.title,
                "from_status": from_status,
                "to_status": to_status,
                "history_id": str(history_entry.id),
                "recipient_membership_ids": [str(mid) for mid in recipients],
            },
            idempotency_key=f"prj_st:{history_entry.id}",
        )

        return ProjectStatusTransitionResult(
            project=project,
            history_entry=history_entry,
        )
