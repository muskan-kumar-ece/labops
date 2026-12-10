"""ResearchOps milestone lifecycle management, deadline sweep & alerts."""

from __future__ import annotations

import uuid
from collections.abc import Set as AbstractSet
from datetime import date, datetime, timedelta
from typing import Any, Final, cast

from django.conf import settings
from django.db import transaction
from django.db.models import Exists, Func, OuterRef, Q, QuerySet, TextField, Value
from django.db.models.functions import Cast, Concat
from django.utils import timezone

from apps.accounts.models import UserStatus
from apps.audit.services import AuditService
from apps.core.exceptions import (
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.tenancy import active_tenant_id, coerce_uuid, tenant_context
from apps.organizations.models import (
    Membership,
    MembershipStatus,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.outbox.models import OutboxEvent
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.enums import (
    ALLOWED_MILESTONE_STATUS_TRANSITIONS,
    MILESTONE_OPEN_DEADLINE_STATUSES,
    MILESTONE_TERMINAL_STATUSES,
    ResearchMilestoneStatus,
    ResearchProjectStatus,
)
from apps.researchops.exceptions import InvalidStateTransitionError
from apps.researchops.models import ProjectGuide, ResearchMilestone, ResearchProject
from apps.researchops.services.access import (
    assert_expected_updated_at,
    assert_has_any_permission,
    get_project_for_scope,
    normalize_pagination_window,
    require_active_membership,
    require_matching_tenant,
    require_writable_subscription,
    resolve_scoped_project_coordinators,
)
from config.db_routers import platform_admin_db_context

MILESTONE_VIEW_PERMISSIONS: Final[tuple[str, ...]] = ("researchops.projects.view",)
MILESTONE_CREATE_PERMISSIONS: Final[tuple[str, ...]] = ("researchops.projects.create",)
MILESTONE_UPDATE_PERMISSIONS: Final[tuple[str, ...]] = ("researchops.projects.update",)
MILESTONE_COORDINATOR_NOTIFICATION_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.projects.view",
)
MILESTONE_AUDIT_ACTION_CREATED: Final[str] = "researchops.milestone.created"
MILESTONE_AUDIT_ACTION_UPDATED: Final[str] = "researchops.milestone.updated"
MILESTONE_AUDIT_ACTION_COMPLETED: Final[str] = "researchops.milestone.completed"
MILESTONE_AUDIT_ACTION_CANCELLED: Final[str] = "researchops.milestone.cancelled"
MILESTONE_AUDIT_ACTION_MARKED_OVERDUE: Final[str] = (
    "researchops.milestone.marked_overdue"
)
MILESTONE_SWEEP_ELIGIBLE_STATUSES: Final[frozenset[str]] = frozenset(
    {
        ResearchMilestoneStatus.PENDING,
        ResearchMilestoneStatus.IN_PROGRESS,
        ResearchMilestoneStatus.OVERDUE,
    }
)
MILESTONE_CREATE_ALLOWED_STATUSES: Final[frozenset[str]] = frozenset(
    {
        ResearchMilestoneStatus.PENDING,
        ResearchMilestoneStatus.IN_PROGRESS,
    }
)
MILESTONE_TERMINAL_PROJECT_LOCK_STATUSES: Final[frozenset[str]] = frozenset(
    {
        ResearchProjectStatus.COMPLETED,
        ResearchProjectStatus.CANCELLED,
        ResearchProjectStatus.REJECTED,
    }
)
DEFAULT_MILESTONE_SWEEP_BATCH_SIZE: Final[int] = 200
MAX_MILESTONE_TITLE_LENGTH: Final[int] = 180
MILESTONE_UNSET: Final[Any] = object()
_UNSET: Final[Any] = MILESTONE_UNSET

__all__ = [
    "DEFAULT_MILESTONE_SWEEP_BATCH_SIZE",
    "MAX_MILESTONE_TITLE_LENGTH",
    "MILESTONE_AUDIT_ACTION_CANCELLED",
    "MILESTONE_AUDIT_ACTION_COMPLETED",
    "MILESTONE_AUDIT_ACTION_CREATED",
    "MILESTONE_AUDIT_ACTION_MARKED_OVERDUE",
    "MILESTONE_AUDIT_ACTION_UPDATED",
    "MILESTONE_COORDINATOR_NOTIFICATION_PERMISSIONS",
    "MILESTONE_CREATE_ALLOWED_STATUSES",
    "MILESTONE_CREATE_PERMISSIONS",
    "MILESTONE_SWEEP_ELIGIBLE_STATUSES",
    "MILESTONE_TERMINAL_PROJECT_LOCK_STATUSES",
    "MILESTONE_UNSET",
    "MILESTONE_UPDATE_PERMISSIONS",
    "MILESTONE_VIEW_PERMISSIONS",
    "build_milestone_action_url",
    "create_project_milestone",
    "get_project_milestone",
    "list_project_milestones",
    "list_project_milestones_queryset",
    "milestone_approaching_idempotency_key",
    "milestone_overdue_idempotency_key",
    "run_daily_milestone_deadline_sweep",
    "update_project_milestone",
]


def _validate_title(raw_title: object) -> str:
    if not isinstance(raw_title, str):
        raise ValidationDomainError("Milestone title must be a string.")
    cleaned = raw_title.strip()
    if not cleaned:
        raise ValidationDomainError("Milestone title cannot be blank.")
    if len(cleaned) > MAX_MILESTONE_TITLE_LENGTH:
        raise ValidationDomainError(
            f"Milestone title must not exceed {MAX_MILESTONE_TITLE_LENGTH} characters."
        )
    return cleaned


def _validate_description(raw_description: object) -> str:
    if raw_description is None:
        return ""
    if not isinstance(raw_description, str):
        raise ValidationDomainError("Milestone description must be a string.")
    return raw_description.strip()


def _validate_due_date(raw_due_date: object) -> date:
    if isinstance(raw_due_date, datetime) or not isinstance(raw_due_date, date):
        raise ValidationDomainError("Milestone due_date must be a valid calendar date.")
    return raw_due_date


def _validate_sort_order(raw_sort_order: object) -> int:
    if isinstance(raw_sort_order, bool) or not isinstance(raw_sort_order, int):
        raise ValidationDomainError("Milestone sort_order must be an integer.")
    if raw_sort_order < 0:
        raise ValidationDomainError("Milestone sort_order cannot be negative.")
    return raw_sort_order


def _resolve_reference_date(*, now: datetime | None, as_of_date: date | None) -> date:
    if as_of_date is not None:
        return _validate_due_date(as_of_date)
    if now is None:
        return timezone.localdate()
    if timezone.is_aware(now):
        return timezone.localdate(now)
    return now.date()


def _resolve_approaching_days(approaching_days: int | None) -> int:
    raw = (
        approaching_days
        if approaching_days is not None
        else getattr(settings, "RESEARCHOPS_MILESTONE_APPROACHING_DAYS", 7)
    )
    if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
        raise ValidationDomainError(
            "Milestone approaching window must be a positive integer number of days."
        )
    return raw


def build_milestone_action_url(
    *, project_id: uuid.UUID, milestone_id: uuid.UUID
) -> str:
    """Build canonical relative frontend deep link without student or user PII."""
    base_path = f"/researchops/projects/{project_id}"
    return f"{base_path}?tab=milestones&milestone_id={milestone_id}"


def milestone_approaching_idempotency_key(
    *,
    milestone_id: uuid.UUID,
    approaching_days: int,
    due_date: date,
) -> str:
    """Stable per-cycle approaching key permitting re-alert only if due_date changes."""
    return f"ms_due:{milestone_id}:{approaching_days}d:{due_date.isoformat()}"


def milestone_overdue_idempotency_key(
    *,
    milestone_id: uuid.UUID,
    due_date: date,
) -> str:
    """Stable overdue dedup key scoped to milestone UUID and breached due_date."""
    return f"ms_over:{milestone_id}:{due_date.isoformat()}"


def _milestone_transition_audit_action(
    *,
    from_status: str,
    to_status: str,
) -> str:
    if from_status != to_status:
        if to_status == ResearchMilestoneStatus.COMPLETED:
            return MILESTONE_AUDIT_ACTION_COMPLETED
        if to_status == ResearchMilestoneStatus.OVERDUE:
            return MILESTONE_AUDIT_ACTION_MARKED_OVERDUE
        if to_status == ResearchMilestoneStatus.CANCELLED:
            return MILESTONE_AUDIT_ACTION_CANCELLED
    return MILESTONE_AUDIT_ACTION_UPDATED


def list_project_milestones_queryset(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    status: str | None = None,
    due_before: date | None = None,
    due_after: date | None = None,
    overdue_only: bool = False,
    trusted_internal: bool = False,
) -> QuerySet[ResearchMilestone]:
    """Return scoped queryset of project milestones with validated optional filters."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        MILESTONE_VIEW_PERMISSIONS,
        detail=(
            "Viewing research project milestones requires "
            "researchops.projects.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    if status is not None and status not in ResearchMilestoneStatus.values:
        raise ValidationDomainError(f"Unsupported milestone status '{status}'.")
    if due_before is not None:
        due_before = _validate_due_date(due_before)
    if due_after is not None:
        due_after = _validate_due_date(due_after)
    if due_before is not None and due_after is not None and due_after > due_before:
        raise ValidationDomainError("due_after cannot be later than due_before.")

    project = get_project_for_scope(
        tenant_id=validated_tenant,
        project_id=coerce_uuid(project_id),
        scope=scope,
        action_label="Viewing milestones for this research project",
        lock_for_update=False,
        trusted_internal=trusted_internal,
    )
    qs = ResearchMilestone.objects.for_tenant(validated_tenant).filter(
        research_project_id=project.id
    )
    if status is not None:
        qs = qs.filter(status=status)
    if due_after is not None:
        qs = qs.filter(due_date__gte=due_after)
    if due_before is not None:
        qs = qs.filter(due_date__lte=due_before)
    if overdue_only:
        today = timezone.localdate()
        qs = qs.filter(
            Q(status=ResearchMilestoneStatus.OVERDUE)
            | (Q(status__in=MILESTONE_OPEN_DEADLINE_STATUSES) & Q(due_date__lt=today))
        )
    return qs.order_by("sort_order", "due_date", "id")


def list_project_milestones(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    status: str | None = None,
    due_before: date | None = None,
    due_after: date | None = None,
    overdue_only: bool = False,
    limit: int = 50,
    offset: int = 0,
    trusted_internal: bool = False,
) -> list[ResearchMilestone]:
    """List scoped ResearchMilestone rows for a project with bounded pagination."""
    page_limit, page_offset = normalize_pagination_window(
        limit=limit, offset=offset, max_limit=200
    )
    qs = list_project_milestones_queryset(
        tenant_id=tenant_id,
        project_id=project_id,
        scope=scope,
        caller_permissions=caller_permissions,
        status=status,
        due_before=due_before,
        due_after=due_after,
        overdue_only=overdue_only,
        trusted_internal=trusted_internal,
    )
    return list(qs[page_offset : page_offset + page_limit])


def get_project_milestone(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    milestone_id: uuid.UUID,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    trusted_internal: bool = False,
) -> ResearchMilestone:
    """Retrieve a single tenant- and project-scoped ResearchMilestone."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        MILESTONE_VIEW_PERMISSIONS,
        detail=(
            "Viewing research project milestones requires "
            "researchops.projects.view permission."
        ),
        trusted_internal=trusted_internal,
    )
    project = get_project_for_scope(
        tenant_id=validated_tenant,
        project_id=coerce_uuid(project_id),
        scope=scope,
        action_label="Viewing milestone details for this research project",
        lock_for_update=False,
        trusted_internal=trusted_internal,
    )
    milestone = (
        ResearchMilestone.objects.for_tenant(validated_tenant)
        .filter(research_project_id=project.id, id=coerce_uuid(milestone_id))
        .first()
    )
    if milestone is None:
        raise ResourceNotFoundDomainError(
            "Referenced research milestone was not found on this project."
        )
    return cast(ResearchMilestone, milestone)


def create_project_milestone(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    title: str,
    due_date: date,
    description: str = "",
    sort_order: int = 0,
    status: str = ResearchMilestoneStatus.PENDING,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> ResearchMilestone:
    """Create a deliverable milestone under a scoped active research project."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        MILESTONE_CREATE_PERMISSIONS,
        detail=(
            "Creating research project milestones requires "
            "researchops.projects.create permission."
        ),
        trusted_internal=trusted_internal,
    )
    clean_title = _validate_title(title)
    clean_description = _validate_description(description)
    clean_due_date = _validate_due_date(due_date)
    clean_sort_order = _validate_sort_order(sort_order)
    if status not in MILESTONE_CREATE_ALLOWED_STATUSES:
        raise ValidationDomainError(
            "New milestones must start in 'PENDING' or 'IN_PROGRESS' status."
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
            action_label="Creating milestones on this research project",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        if project.status in MILESTONE_TERMINAL_PROJECT_LOCK_STATUSES:
            raise InvalidStateTransitionError(
                f"Cannot create milestones when project status is '{project.status}'."
            )

        milestone = ResearchMilestone(
            tenant_id=validated_tenant,
            research_project_id=project.id,
            title=clean_title,
            description=clean_description,
            due_date=clean_due_date,
            status=status,
            sort_order=clean_sort_order,
        )
        milestone.clean_fields()
        milestone.clean()
        milestone.save()

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action=MILESTONE_AUDIT_ACTION_CREATED,
            resource_type="research_milestone",
            resource_id=milestone.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "research_project_id": str(project.id),
                "project_code": project.project_code,
                "title": milestone.title,
                "due_date": milestone.due_date.isoformat(),
                "status": milestone.status,
                "sort_order": milestone.sort_order,
            },
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return milestone


def update_project_milestone(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    milestone_id: uuid.UUID,
    title: str | Any = _UNSET,
    description: str | Any = _UNSET,
    due_date: date | Any = _UNSET,
    sort_order: int | Any = _UNSET,
    status: str | Any = _UNSET,
    expected_updated_at: datetime | None = None,
    scope: ScopeResolver | None,
    caller_permissions: AbstractSet[str] | None,
    actor_user_id: uuid.UUID,
    actor_membership_id: uuid.UUID,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id: str | None = None,
    trusted_internal: bool = False,
) -> ResearchMilestone:
    """Update milestone details and/or apply valid P0 lifecycle transitions."""
    validated_tenant = require_matching_tenant(tenant_id)
    assert_has_any_permission(
        caller_permissions,
        MILESTONE_UPDATE_PERMISSIONS,
        detail=(
            "Updating research project milestones requires "
            "researchops.projects.update permission."
        ),
        trusted_internal=trusted_internal,
    )
    if all(val is _UNSET for val in (title, description, due_date, sort_order, status)):
        raise ValidationDomainError("Provide at least one milestone field to update.")

    validated_title = _validate_title(title) if title is not _UNSET else _UNSET
    validated_desc = (
        _validate_description(description) if description is not _UNSET else _UNSET
    )
    validated_due = _validate_due_date(due_date) if due_date is not _UNSET else _UNSET
    validated_order = (
        _validate_sort_order(sort_order) if sort_order is not _UNSET else _UNSET
    )
    if status is not _UNSET and status not in ResearchMilestoneStatus.values:
        raise ValidationDomainError(f"Unsupported milestone status '{status}'.")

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
            action_label="Updating milestones on this research project",
            lock_for_update=True,
            trusted_internal=trusted_internal,
        )
        if project.status in MILESTONE_TERMINAL_PROJECT_LOCK_STATUSES:
            raise InvalidStateTransitionError(
                f"Cannot modify milestones when project status is '{project.status}'."
            )

        milestone = cast(
            ResearchMilestone | None,
            ResearchMilestone.objects.for_tenant(validated_tenant)
            .select_for_update()
            .filter(research_project_id=project.id, id=coerce_uuid(milestone_id))
            .first(),
        )
        if milestone is None:
            raise ResourceNotFoundDomainError(
                "Referenced research milestone was not found on this project."
            )

        assert_expected_updated_at(
            actual=milestone.updated_at,
            expected=expected_updated_at,
            resource_label="Research milestone",
        )
        if milestone.status in MILESTONE_TERMINAL_STATUSES:
            raise InvalidStateTransitionError(
                f"Cannot modify milestone in terminal '{milestone.status}' status."
            )

        from_status = milestone.status
        to_status = from_status
        change_diff: dict[str, Any] = {
            "research_project_id": str(project.id),
            "project_code": project.project_code,
        }
        update_fields: list[str] = []

        if validated_title is not _UNSET and validated_title != milestone.title:
            change_diff["title"] = {"from": milestone.title, "to": validated_title}
            milestone.title = validated_title
            update_fields.append("title")
        if validated_desc is not _UNSET and validated_desc != milestone.description:
            change_diff["description_updated"] = True
            milestone.description = validated_desc
            update_fields.append("description")
        if validated_due is not _UNSET and validated_due != milestone.due_date:
            change_diff["due_date"] = {
                "from": milestone.due_date.isoformat(),
                "to": validated_due.isoformat(),
            }
            milestone.due_date = validated_due
            update_fields.append("due_date")
        if validated_order is not _UNSET and validated_order != milestone.sort_order:
            change_diff["sort_order"] = {
                "from": milestone.sort_order,
                "to": validated_order,
            }
            milestone.sort_order = validated_order
            update_fields.append("sort_order")

        if status is not _UNSET and status != from_status:
            allowed_targets = ALLOWED_MILESTONE_STATUS_TRANSITIONS.get(
                from_status, frozenset()
            )
            if status not in allowed_targets:
                raise InvalidStateTransitionError(
                    f"Cannot transition milestone from '{from_status}' to '{status}'."
                )
            to_status = str(status)
            change_diff["status"] = {"from": from_status, "to": to_status}
            milestone.status = to_status
            update_fields.append("status")
            if to_status == ResearchMilestoneStatus.COMPLETED:
                milestone.completed_at = timezone.now()
                change_diff["completed_at"] = milestone.completed_at.isoformat()
                update_fields.append("completed_at")

        if not update_fields:
            return milestone

        update_fields.append("updated_at")
        milestone.clean_fields()
        milestone.clean()
        milestone.save(update_fields=update_fields)

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action=_milestone_transition_audit_action(
                from_status=from_status, to_status=to_status
            ),
            resource_type="research_milestone",
            resource_id=milestone.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes=change_diff,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )
        return milestone


def _batch_active_guides_for_projects(
    *,
    tenant_id: uuid.UUID,
    project_ids: set[uuid.UUID],
) -> dict[uuid.UUID, list[uuid.UUID]]:
    guides_by_proj: dict[uuid.UUID, list[uuid.UUID]] = {}
    if not project_ids:
        return guides_by_proj
    for proj_id, guide_mid in (
        ProjectGuide.objects.for_tenant(tenant_id)
        .filter(
            research_project_id__in=project_ids,
            is_active=True,
        )
        .values_list("research_project_id", "guide_membership_id")
    ):
        guides_by_proj.setdefault(proj_id, []).append(guide_mid)
    return guides_by_proj


def _resolve_active_stakeholder_members(
    *,
    tenant_id: uuid.UUID,
    candidate_ids: set[uuid.UUID],
) -> dict[uuid.UUID, Membership]:
    if not candidate_ids:
        return {}
    return {
        member.id: member
        for member in Membership.objects.filter(
            tenant_id=tenant_id,
            id__in=candidate_ids,
            status=MembershipStatus.ACTIVE,
            user__status=UserStatus.ACTIVE,
        ).only(
            "id",
            "scope_level",
            "primary_campus_id",
            "primary_department_id",
            "scoped_campus_ids",
            "scoped_department_ids",
        )
    }


def _stakeholder_in_project_scope(
    *,
    member: Membership,
    project: ResearchProject,
) -> bool:
    if member.scope_level == ScopeLevel.OWNED_ONLY:
        return True
    return ScopeResolver(member).allows_location(
        campus_id=project.campus_id,
        department_id=project.department_id,
    )


def _build_milestone_sweep_queryset(
    *,
    tenant_id: uuid.UUID,
    ref_date: date,
    horizon_date: date,
) -> QuerySet[ResearchMilestone]:
    overdue_published_subquery = OutboxEvent.objects.for_tenant(tenant_id).filter(
        event_type="researchops.milestone.overdue",
        aggregate_type="research_milestone",
        aggregate_id=OuterRef("id"),
        idempotency_key=Concat(
            Value("ms_over:", output_field=TextField()),
            Cast(OuterRef("id"), output_field=TextField()),
            Value(":", output_field=TextField()),
            Func(
                OuterRef("due_date"),
                Value("YYYY-MM-DD", output_field=TextField()),
                function="TO_CHAR",
                output_field=TextField(),
            ),
            output_field=TextField(),
        ),
    )
    return ResearchMilestone.objects.for_tenant(tenant_id).filter(
        Q(status__in=MILESTONE_OPEN_DEADLINE_STATUSES, due_date__lte=horizon_date)
        | (
            Q(status=ResearchMilestoneStatus.OVERDUE, due_date__lt=ref_date)
            & ~Exists(overdue_published_subquery)
        )
    )


def _sweep_tenant_milestone_deadlines(
    *,
    tenant_id: uuid.UUID,
    ref_date: date,
    approaching_days: int,
    batch_size: int,
) -> tuple[int, int, int, int]:
    """Process one bound tenant_context() in bounded keyset chunks safely."""
    horizon_date = ref_date + timedelta(days=approaching_days)
    approaching_alerts = 0
    overdue_transitioned = 0
    overdue_alerts = 0
    dedup_skipped = 0

    coordinators_by_loc: dict[tuple[uuid.UUID, uuid.UUID], list[uuid.UUID]] = {}
    last_seen_id: uuid.UUID | None = None

    while True:
        chunk_qs = _build_milestone_sweep_queryset(
            tenant_id=tenant_id,
            ref_date=ref_date,
            horizon_date=horizon_date,
        )
        if last_seen_id is not None:
            chunk_qs = chunk_qs.filter(id__gt=last_seen_id)
        chunk = list(chunk_qs.order_by("id")[:batch_size])
        if not chunk:
            break
        last_seen_id = chunk[-1].id

        chunk_project_ids = {ms.research_project_id for ms in chunk}
        projects_by_id = {
            proj.id: proj
            for proj in ResearchProject.objects.for_tenant(tenant_id)
            .filter(id__in=chunk_project_ids)
            .exclude(status__in=MILESTONE_TERMINAL_PROJECT_LOCK_STATUSES)
            .only(
                "id",
                "project_code",
                "title",
                "campus_id",
                "department_id",
                "principal_investigator_id",
                "status",
            )
        }
        if not projects_by_id:
            continue

        guides_by_proj = _batch_active_guides_for_projects(
            tenant_id=tenant_id,
            project_ids=set(projects_by_id.keys()),
        )
        raw_stakeholders: set[uuid.UUID] = set()
        for proj in projects_by_id.values():
            if proj.principal_investigator_id is not None:
                raw_stakeholders.add(proj.principal_investigator_id)
            raw_stakeholders.update(guides_by_proj.get(proj.id, ()))
        active_stakeholders = _resolve_active_stakeholder_members(
            tenant_id=tenant_id, candidate_ids=raw_stakeholders
        )

        for candidate in chunk:
            project = projects_by_id.get(candidate.research_project_id)
            if project is None:
                continue

            locked_ms = cast(
                ResearchMilestone | None,
                ResearchMilestone.objects.for_tenant(tenant_id)
                .select_for_update()
                .filter(id=candidate.id)
                .first(),
            )
            if (
                locked_ms is None
                or locked_ms.status in MILESTONE_TERMINAL_STATUSES
                or locked_ms.status not in MILESTONE_SWEEP_ELIGIBLE_STATUSES
            ):
                dedup_skipped += 1
                continue

            days_left = (locked_ms.due_date - ref_date).days
            action_url = build_milestone_action_url(
                project_id=project.id,
                milestone_id=locked_ms.id,
            )
            stakeholder_ids: set[uuid.UUID] = set()
            if project.principal_investigator_id is not None:
                pi_member = active_stakeholders.get(project.principal_investigator_id)
                if pi_member is not None and _stakeholder_in_project_scope(
                    member=pi_member, project=project
                ):
                    stakeholder_ids.add(pi_member.id)
            for guide_mid in guides_by_proj.get(project.id, ()):
                guide_member = active_stakeholders.get(guide_mid)
                if guide_member is not None and _stakeholder_in_project_scope(
                    member=guide_member, project=project
                ):
                    stakeholder_ids.add(guide_member.id)

            if days_left < 0:
                if locked_ms.status in MILESTONE_OPEN_DEADLINE_STATUSES:
                    prior_status = locked_ms.status
                    locked_ms.status = ResearchMilestoneStatus.OVERDUE
                    locked_ms.clean_fields()
                    locked_ms.clean()
                    locked_ms.save(update_fields=["status", "updated_at"])
                    overdue_transitioned += 1

                    AuditService.log_tenant_event(
                        tenant_id=tenant_id,
                        action=MILESTONE_AUDIT_ACTION_MARKED_OVERDUE,
                        resource_type="research_milestone",
                        resource_id=locked_ms.id,
                        changes={
                            "research_project_id": str(project.id),
                            "project_code": project.project_code,
                            "from_status": prior_status,
                            "to_status": ResearchMilestoneStatus.OVERDUE,
                            "due_date": locked_ms.due_date.isoformat(),
                            "days_overdue": abs(days_left),
                            "automated": True,
                        },
                    )

                idem_key = milestone_overdue_idempotency_key(
                    milestone_id=locked_ms.id,
                    due_date=locked_ms.due_date,
                )
                if (
                    OutboxEvent.objects.for_tenant(tenant_id)
                    .filter(
                        event_type="researchops.milestone.overdue",
                        idempotency_key=idem_key,
                    )
                    .exists()
                ):
                    dedup_skipped += 1
                    continue

                loc_key = (project.campus_id, project.department_id)
                if loc_key not in coordinators_by_loc:
                    coordinators_by_loc[loc_key] = resolve_scoped_project_coordinators(
                        tenant_id=tenant_id,
                        campus_id=project.campus_id,
                        department_id=project.department_id,
                        permission_codes=MILESTONE_COORDINATOR_NOTIFICATION_PERMISSIONS,
                    )
                recipient_ids = sorted(
                    stakeholder_ids | set(coordinators_by_loc[loc_key]),
                    key=str,
                )
                if not recipient_ids:
                    # Leave un-notified until an eligible recipient exists so future
                    # Beat sweeps retry recipient resolution without a false outbox hit.
                    continue
                OutboxService.publish(
                    event_type="researchops.milestone.overdue",
                    aggregate_type="research_milestone",
                    aggregate_id=locked_ms.id,
                    tenant_id=tenant_id,
                    data={
                        "project_id": str(project.id),
                        "project_code": project.project_code,
                        "project_title": project.title,
                        "milestone_id": str(locked_ms.id),
                        "milestone_title": locked_ms.title,
                        "due_date": locked_ms.due_date.isoformat(),
                        "days_overdue": abs(days_left),
                        "status": locked_ms.status,
                        "action_url": action_url,
                        "recipient_membership_ids": [str(mid) for mid in recipient_ids],
                    },
                    idempotency_key=idem_key,
                )
                overdue_alerts += 1
            elif (
                locked_ms.status in MILESTONE_OPEN_DEADLINE_STATUSES
                and 0 <= days_left <= approaching_days
            ):
                idem_key = milestone_approaching_idempotency_key(
                    milestone_id=locked_ms.id,
                    approaching_days=approaching_days,
                    due_date=locked_ms.due_date,
                )
                if (
                    OutboxEvent.objects.for_tenant(tenant_id)
                    .filter(
                        event_type="researchops.milestone.approaching",
                        idempotency_key=idem_key,
                    )
                    .exists()
                ):
                    dedup_skipped += 1
                    continue

                recipient_ids = sorted(stakeholder_ids, key=str)
                if not recipient_ids:
                    continue
                OutboxService.publish(
                    event_type="researchops.milestone.approaching",
                    aggregate_type="research_milestone",
                    aggregate_id=locked_ms.id,
                    tenant_id=tenant_id,
                    data={
                        "project_id": str(project.id),
                        "project_code": project.project_code,
                        "project_title": project.title,
                        "milestone_id": str(locked_ms.id),
                        "milestone_title": locked_ms.title,
                        "due_date": locked_ms.due_date.isoformat(),
                        "days_remaining": days_left,
                        "approaching_window_days": approaching_days,
                        "status": locked_ms.status,
                        "action_url": action_url,
                        "recipient_membership_ids": [str(mid) for mid in recipient_ids],
                    },
                    idempotency_key=idem_key,
                )
                approaching_alerts += 1

    return approaching_alerts, overdue_transitioned, overdue_alerts, dedup_skipped


def run_daily_milestone_deadline_sweep(
    *,
    now: datetime | None = None,
    as_of_date: date | None = None,
    approaching_days: int | None = None,
    batch_size: int = DEFAULT_MILESTONE_SWEEP_BATCH_SIZE,
) -> dict[str, int]:
    """Transition overdue milestones and emit deduplicated deadline alerts."""
    ref_date = _resolve_reference_date(now=now, as_of_date=as_of_date)
    window_days = _resolve_approaching_days(approaching_days)
    if (
        isinstance(batch_size, bool)
        or not isinstance(batch_size, int)
        or batch_size <= 0
    ):
        raise ValidationDomainError("batch_size must be a positive integer.")

    bound_tenant = active_tenant_id()
    if bound_tenant is not None:
        with transaction.atomic():
            ap, ot, oa, sk = _sweep_tenant_milestone_deadlines(
                tenant_id=bound_tenant,
                ref_date=ref_date,
                approaching_days=window_days,
                batch_size=batch_size,
            )
        return {
            "tenants_scanned": 1,
            "approaching_alerts_emitted": ap,
            "overdue_transitioned": ot,
            "overdue_alerts_emitted": oa,
            "deduplicated_skipped": sk,
        }

    tenants_scanned = 0
    approaching_total = 0
    overdue_transitioned_total = 0
    overdue_alerts_total = 0
    dedup_skipped_total = 0
    last_tenant_id: uuid.UUID | None = None

    while True:
        with platform_admin_db_context():
            tenant_qs = Tenant.objects.filter(
                status__in=[TenantStatus.ACTIVE, TenantStatus.PILOT]
            )
            if last_tenant_id is not None:
                tenant_qs = tenant_qs.filter(id__gt=last_tenant_id)
            tenant_ids = list(
                tenant_qs.order_by("id").values_list("id", flat=True)[:batch_size]
            )
        if not tenant_ids:
            break
        last_tenant_id = tenant_ids[-1]

        for tid in tenant_ids:
            with tenant_context(tid), transaction.atomic():
                ap, ot, oa, sk = _sweep_tenant_milestone_deadlines(
                    tenant_id=tid,
                    ref_date=ref_date,
                    approaching_days=window_days,
                    batch_size=batch_size,
                )
            tenants_scanned += 1
            approaching_total += ap
            overdue_transitioned_total += ot
            overdue_alerts_total += oa
            dedup_skipped_total += sk

    return {
        "tenants_scanned": tenants_scanned,
        "approaching_alerts_emitted": approaching_total,
        "overdue_transitioned": overdue_transitioned_total,
        "overdue_alerts_emitted": overdue_alerts_total,
        "deduplicated_skipped": dedup_skipped_total,
    }
