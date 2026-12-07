"""Research project lifecycle transition & immutable history contracts."""

from __future__ import annotations

import uuid
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import datetime
from typing import Final, cast

from django.db import transaction
from django.utils import timezone

from apps.audit.services import AuditService
from apps.core.exceptions import ValidationDomainError
from apps.outbox.services import OutboxService
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.enums import (
    ALLOWED_PROJECT_STATUS_TRANSITIONS,
    REVIEW_REQUIRED_PROJECT_TARGET_STATUSES,
    ResearchProjectStatus,
)
from apps.researchops.exceptions import InvalidStateTransitionError
from apps.researchops.models import ProjectStatusHistory, ResearchProject
from apps.researchops.quota_guards import (
    assert_research_project_quota,
    consumes_project_quota,
)
from apps.researchops.services.access import (
    assert_expected_updated_at,
    assert_has_any_permission,
    get_project_for_scope,
    require_active_membership,
    require_matching_tenant,
    resolve_project_notification_recipients,
)

PROJECT_WRITE_PERMISSIONS: Final[tuple[str, ...]] = (
    "researchops.projects.update",
    "researchops.projects.approve",
)
PROJECT_APPROVE_PERMISSIONS: Final[tuple[str, ...]] = ("researchops.projects.approve",)

__all__ = [
    "PROJECT_APPROVE_PERMISSIONS",
    "PROJECT_WRITE_PERMISSIONS",
    "ProjectStatusTransitionResult",
    "append_initial_project_history",
    "transition_research_project_status",
]


@dataclass(frozen=True, slots=True)
class ProjectStatusTransitionResult:
    """Atomic output pairing the updated project with its immutable history entry."""

    project: ResearchProject
    history_entry: ProjectStatusHistory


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


def transition_research_project_status(
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    to_status: str,
    remarks: str = "",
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
        assert_expected_updated_at(
            actual=project.updated_at,
            expected=expected_updated_at,
            resource_label="Research project",
        )

        from_status = project.status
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
        if (
            to_status
            in {ResearchProjectStatus.COMPLETED, ResearchProjectStatus.CANCELLED}
            and project.actual_end_date is None
        ):
            project.actual_end_date = timezone.localdate()
            update_fields.append("actual_end_date")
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

        AuditService.log_tenant_event(
            tenant_id=validated_tenant,
            action="researchops.project_status_changed",
            resource_type="research_project",
            resource_id=project.id,
            actor_user_id=actor_user_id,
            actor_membership_id=actor.id,
            changes={
                "history_id": str(history_entry.id),
                "project_code": project.project_code,
                "from_status": from_status,
                "to_status": to_status,
                "remarks": clean_remarks,
            },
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
