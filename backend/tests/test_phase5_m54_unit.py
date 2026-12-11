"""Offline unit, service, Beat sweep, notification & view tests for M5.4."""

from __future__ import annotations

import uuid
from contextlib import ExitStack
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
import yaml
from django.db import IntegrityError
from django.db.models import Q
from django.urls import resolve
from django.utils import timezone
from freezegun import freeze_time
from rest_framework.test import APIRequestFactory

from apps.accounts.models import UserStatus
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    SubscriptionExpiredError,
    ValidationDomainError,
)
from apps.core.middleware import bind_verified_request_context
from apps.core.models import generate_uuid7
from apps.core.quotas import (
    CommercialQuotaProvider,
    SubscriptionAccessState,
    register_commercial_quota_provider,
)
from apps.core.tenancy import TenantContextMissingError, tenant_context
from apps.notifications.consumers import register_notification_consumers
from apps.notifications.models import (
    NotificationCategory,
    NotificationChannel,
    NotificationPreference,
)
from apps.notifications.services import (
    categorize_event_type,
    dispatch_notification_to_member,
    handle_outbox_event_for_notifications,
)
from apps.organizations.models import MembershipStatus, ScopeLevel
from apps.outbox.models import OutboxEvent
from apps.outbox.registry import outbox_registry
from apps.permissions.catalog import PROPOSED_PERMISSIONS_GOV_015
from apps.permissions.models import PermissionOverrideEffect
from apps.researchops.enums import (
    ALLOWED_MILESTONE_STATUS_TRANSITIONS,
    MILESTONE_OPEN_DEADLINE_STATUSES,
    MILESTONE_TERMINAL_STATUSES,
    ResearchMilestoneStatus,
    ResearchProjectStatus,
)
from apps.researchops.exceptions import InvalidStateTransitionError
from apps.researchops.models import ResearchMilestone, ResearchProject
from apps.researchops.serializers import (
    ResearchMilestoneCreateSerializer,
    ResearchMilestoneSerializer,
    ResearchMilestoneUpdateSerializer,
)
from apps.researchops.services import (
    CANONICAL_RESEARCH_COORDINATOR_ROLE_SLUG,
    MILESTONE_AUDIT_ACTION_CANCELLED,
    MILESTONE_AUDIT_ACTION_COMPLETED,
    MILESTONE_AUDIT_ACTION_CREATED,
    MILESTONE_AUDIT_ACTION_MARKED_OVERDUE,
    MILESTONE_AUDIT_ACTION_UPDATED,
    MILESTONE_CREATE_PERMISSIONS,
    MILESTONE_UPDATE_PERMISSIONS,
    MILESTONE_VIEW_PERMISSIONS,
    create_project_milestone,
    get_project_milestone,
    list_project_milestones,
    list_project_milestones_queryset,
    milestone_approaching_idempotency_key,
    milestone_overdue_idempotency_key,
    resolve_project_notification_recipients,
    resolve_scoped_project_coordinators,
    run_daily_milestone_deadline_sweep,
    update_project_milestone,
)
from apps.researchops.services.milestones import (
    _batch_active_guides_for_projects,
    _build_milestone_sweep_queryset,
    _resolve_active_stakeholder_members,
    _stakeholder_in_project_scope,
)
from apps.researchops.tasks import run_daily_milestone_deadline_sweep_task
from apps.researchops.views import (
    ProjectMilestoneDetailView,
    ProjectMilestoneListCreateView,
)
from apps.subscriptions.models import SubscriptionStatus

pytestmark = pytest.mark.unit


class _OfflineQuotaProvider(CommercialQuotaProvider):
    def __init__(self, *, write_restricted: bool = False) -> None:
        self.write_restricted = write_restricted

    def check_and_reserve_quota(
        self,
        *,
        tenant_id: uuid.UUID,
        entitlement_key: str,
        requested_delta: int = 1,
        lock_for_update: bool = True,
        verify_within_limit: bool = False,
        allow_write_restricted: bool = False,
    ) -> None:
        del (
            tenant_id,
            entitlement_key,
            requested_delta,
            lock_for_update,
            verify_within_limit,
            allow_write_restricted,
        )

    def get_subscription_state(
        self, *, tenant_id: uuid.UUID
    ) -> SubscriptionAccessState | None:
        del tenant_id
        if self.write_restricted:
            return SubscriptionAccessState(
                status=SubscriptionStatus.GRACE_PERIOD,
                is_write_restricted=True,
            )
        return SubscriptionAccessState(
            status=SubscriptionStatus.ACTIVE,
            is_write_restricted=False,
        )


def _offline_tenant(tid: uuid.UUID) -> ExitStack:
    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()
    stack = ExitStack()
    stack.enter_context(patch("apps.core.tenancy.connection", mock_conn))
    stack.enter_context(patch("apps.core.tenancy.transaction.atomic"))
    stack.enter_context(tenant_context(tid))
    return stack


def _make_scope(
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID,
    scope_level: str = ScopeLevel.DEPARTMENT,
    campus_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
) -> Any:
    from apps.permissions.evaluator import ScopeResolver

    cid = campus_id or generate_uuid7()
    did = department_id or generate_uuid7()
    member = SimpleNamespace(
        id=membership_id,
        tenant_id=tenant_id,
        scope_level=scope_level,
        primary_campus_id=cid,
        primary_department_id=did,
        scoped_campus_ids=[str(cid)],
        scoped_department_ids=[str(did)],
        status=MembershipStatus.ACTIVE,
        user=SimpleNamespace(id=generate_uuid7(), status=UserStatus.ACTIVE),
    )
    return ScopeResolver(cast(Any, member))


def _bind_req(
    req: Any,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    scope: Any,
) -> Any:
    bind_verified_request_context(
        req,
        tenant_id=tenant_id,
        user=SimpleNamespace(
            id=user_id,
            is_authenticated=True,
            is_platform_admin=False,
            mfa_enabled=False,
            status=UserStatus.ACTIVE,
        ),
        session=SimpleNamespace(id=generate_uuid7(), mfa_verified_at=timezone.now()),
        membership=scope.membership,
        mfa_verified=True,
    )
    return req


def test_milestone_enums_and_transition_graph_contracts() -> None:
    """Verify P0 milestone states and transition graph match BUSINESS_LOGIC_SPEC."""
    assert ResearchMilestoneStatus.values == [
        "PENDING",
        "IN_PROGRESS",
        "COMPLETED",
        "OVERDUE",
        "CANCELLED",
    ]
    assert "SUBMITTED_FOR_REVIEW" not in ResearchMilestoneStatus.values
    assert (
        frozenset(
            {ResearchMilestoneStatus.COMPLETED, ResearchMilestoneStatus.CANCELLED}
        )
        == MILESTONE_TERMINAL_STATUSES
    )
    assert (
        frozenset(
            {ResearchMilestoneStatus.PENDING, ResearchMilestoneStatus.IN_PROGRESS}
        )
        == MILESTONE_OPEN_DEADLINE_STATUSES
    )
    assert ALLOWED_MILESTONE_STATUS_TRANSITIONS[ResearchMilestoneStatus.PENDING] == {
        ResearchMilestoneStatus.IN_PROGRESS,
        ResearchMilestoneStatus.COMPLETED,
        ResearchMilestoneStatus.OVERDUE,
        ResearchMilestoneStatus.CANCELLED,
    }
    assert ALLOWED_MILESTONE_STATUS_TRANSITIONS[
        ResearchMilestoneStatus.IN_PROGRESS
    ] == {
        ResearchMilestoneStatus.COMPLETED,
        ResearchMilestoneStatus.OVERDUE,
        ResearchMilestoneStatus.CANCELLED,
    }
    assert ALLOWED_MILESTONE_STATUS_TRANSITIONS[ResearchMilestoneStatus.OVERDUE] == {
        ResearchMilestoneStatus.COMPLETED,
        ResearchMilestoneStatus.CANCELLED,
    }
    assert (
        ALLOWED_MILESTONE_STATUS_TRANSITIONS[ResearchMilestoneStatus.COMPLETED]
        == frozenset()
    )
    assert (
        ALLOWED_MILESTONE_STATUS_TRANSITIONS[ResearchMilestoneStatus.CANCELLED]
        == frozenset()
    )


def test_create_milestone_validation_authorization_and_audit() -> None:
    """Verify milestone creation checks, permissions, and atomic audit logging."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    pid = generate_uuid7()
    scope = _make_scope(tenant_id=tid, membership_id=mid)
    write_perms = frozenset({"researchops.projects.create"})
    project = ResearchProject(
        id=pid,
        tenant_id=tid,
        campus_id=scope.membership.primary_campus_id,
        department_id=scope.membership.primary_department_id,
        project_code="RES-540",
        title="Signal Study",
        status=ResearchProjectStatus.IN_PROGRESS,
    )

    with pytest.raises(TenantContextMissingError):
        create_project_milestone(
            tenant_id=tid,
            project_id=pid,
            title="Deliverable 1",
            due_date=date(2026, 12, 20),
            scope=scope,
            caller_permissions=write_perms,
            actor_user_id=uid,
            actor_membership_id=mid,
        )

    register_commercial_quota_provider(_OfflineQuotaProvider())
    with _offline_tenant(tid):
        for denied_perms in (
            frozenset({"researchops.projects.view"}),
            frozenset({"researchops.projects.update"}),
            frozenset({"researchops.projects.approve"}),
        ):
            with pytest.raises(PermissionDeniedDomainError):
                create_project_milestone(
                    tenant_id=tid,
                    project_id=pid,
                    title="Deliverable 1",
                    due_date=date(2026, 12, 20),
                    scope=scope,
                    caller_permissions=denied_perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        for bad_kwargs in [
            {"title": "   ", "due_date": date(2026, 12, 20)},
            {"title": "x" * 181, "due_date": date(2026, 12, 20)},
            {"title": 123, "due_date": date(2026, 12, 20)},
            {"title": "Valid", "due_date": datetime(2026, 12, 20, tzinfo=UTC)},
            {"title": "Valid", "due_date": date(2026, 12, 20), "description": 99},
            {"title": "Valid", "due_date": date(2026, 12, 20), "sort_order": -1},
            {"title": "Valid", "due_date": date(2026, 12, 20), "sort_order": True},
            {
                "title": "Valid",
                "due_date": date(2026, 12, 20),
                "status": ResearchMilestoneStatus.COMPLETED,
            },
            {
                "title": "Valid",
                "due_date": date(2026, 12, 20),
                "status": ResearchMilestoneStatus.OVERDUE,
            },
        ]:
            with pytest.raises(ValidationDomainError):
                create_project_milestone(
                    tenant_id=tid,
                    project_id=pid,
                    scope=scope,
                    caller_permissions=write_perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    **bad_kwargs,  # type: ignore[arg-type]
                )

        # Write-restricted subscription blocks creation
        register_commercial_quota_provider(_OfflineQuotaProvider(write_restricted=True))
        with pytest.raises(SubscriptionExpiredError):
            create_project_milestone(
                tenant_id=tid,
                project_id=pid,
                title="Deliverable",
                due_date=date(2026, 12, 20),
                scope=scope,
                caller_permissions=write_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Terminal project rejects creation (409)
        register_commercial_quota_provider(_OfflineQuotaProvider())
        term_project = ResearchProject(
            id=pid,
            tenant_id=tid,
            campus_id=scope.membership.primary_campus_id,
            department_id=scope.membership.primary_department_id,
            project_code="RES-540",
            title="Closed",
            status=ResearchProjectStatus.COMPLETED,
        )
        with (
            patch(
                "apps.researchops.services.milestones.require_active_membership",
                return_value=scope.membership,
            ),
            patch(
                "apps.researchops.services.milestones.get_project_for_scope",
                return_value=term_project,
            ),
            patch("apps.researchops.services.milestones.transaction.atomic"),
            pytest.raises(InvalidStateTransitionError),
        ):
            create_project_milestone(
                tenant_id=tid,
                project_id=pid,
                title="Blocked",
                due_date=date(2026, 12, 20),
                scope=scope,
                caller_permissions=write_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Valid creation saves milestone & logs audit atomically
        with (
            patch(
                "apps.researchops.services.milestones.require_active_membership",
                return_value=scope.membership,
            ),
            patch(
                "apps.researchops.services.milestones.get_project_for_scope",
                return_value=project,
            ),
            patch("apps.researchops.services.milestones.transaction.atomic"),
            patch.object(ResearchMilestone, "save") as m_save,
            patch(
                "apps.researchops.services.milestones.AuditService.log_tenant_event"
            ) as m_audit,
        ):
            ms = create_project_milestone(
                tenant_id=tid,
                project_id=pid,
                title="  Phase 1 Hardware  ",
                description="  Bench build  ",
                due_date=date(2026, 12, 24),
                sort_order=2,
                status=ResearchMilestoneStatus.IN_PROGRESS,
                scope=scope,
                caller_permissions=write_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert ms.title == "Phase 1 Hardware"
            assert ms.description == "Bench build"
            assert ms.status == ResearchMilestoneStatus.IN_PROGRESS
            assert ms.sort_order == 2
            m_save.assert_called_once()
            assert m_audit.call_args.kwargs["action"] == "researchops.milestone.created"
            assert m_audit.call_args.kwargs["changes"]["project_code"] == "RES-540"


def test_update_get_and_list_milestone_transitions_and_concurrency() -> None:
    """Verify milestone GET/LIST/PATCH, completed_at, transitions & 409 lock."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    pid = generate_uuid7()
    ms_id = generate_uuid7()
    scope = _make_scope(tenant_id=tid, membership_id=mid)
    write_perms = frozenset({"researchops.projects.update"})
    view_perms = frozenset({"researchops.projects.view"})
    now_dt = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    project = ResearchProject(
        id=pid,
        tenant_id=tid,
        campus_id=scope.membership.primary_campus_id,
        department_id=scope.membership.primary_department_id,
        project_code="RES-541",
        title="Antenna",
        status=ResearchProjectStatus.APPROVED,
    )

    register_commercial_quota_provider(_OfflineQuotaProvider())
    with _offline_tenant(tid):
        for denied_perms in (
            frozenset({"researchops.projects.view"}),
            frozenset({"researchops.projects.create"}),
            frozenset({"researchops.projects.approve"}),
        ):
            with pytest.raises(PermissionDeniedDomainError):
                update_project_milestone(
                    tenant_id=tid,
                    project_id=pid,
                    milestone_id=ms_id,
                    title="Blocked",
                    scope=scope,
                    caller_permissions=denied_perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

        # Empty PATCH rejected
        with pytest.raises(ValidationDomainError):
            update_project_milestone(
                tenant_id=tid,
                project_id=pid,
                milestone_id=ms_id,
                scope=scope,
                caller_permissions=write_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Invalid list query params rejected
        with pytest.raises(ValidationDomainError):
            list_project_milestones(
                tenant_id=tid,
                project_id=pid,
                scope=scope,
                caller_permissions=view_perms,
                status="BOGUS",
            )
        with pytest.raises(ValidationDomainError):
            list_project_milestones(
                tenant_id=tid,
                project_id=pid,
                scope=scope,
                caller_permissions=view_perms,
                due_after=date(2026, 12, 20),
                due_before=date(2026, 12, 10),
            )
        with pytest.raises(ValidationDomainError):
            list_project_milestones(
                tenant_id=tid,
                project_id=pid,
                scope=scope,
                caller_permissions=view_perms,
                limit=0,
            )

        # Missing milestone returns 404 ResourceNotFoundDomainError
        with (
            patch(
                "apps.researchops.services.milestones.get_project_for_scope",
                return_value=project,
            ),
            patch("apps.researchops.services.milestones.ResearchMilestone") as m_ms,
        ):
            m_ms.objects.for_tenant.return_value.filter.return_value.first.return_value = None  # noqa: E501
            with pytest.raises(ResourceNotFoundDomainError):
                get_project_milestone(
                    tenant_id=tid,
                    project_id=pid,
                    milestone_id=ms_id,
                    scope=scope,
                    caller_permissions=view_perms,
                )

        # Stale expected_updated_at -> 409 CONFLICT
        ms_open = ResearchMilestone(
            id=ms_id,
            tenant_id=tid,
            research_project_id=pid,
            title="Initial Bench",
            description="",
            due_date=date(2026, 12, 20),
            status=ResearchMilestoneStatus.IN_PROGRESS,
            sort_order=1,
            updated_at=now_dt,
        )
        with (
            patch(
                "apps.researchops.services.milestones.require_active_membership",
                return_value=scope.membership,
            ),
            patch(
                "apps.researchops.services.milestones.get_project_for_scope",
                return_value=project,
            ),
            patch("apps.researchops.services.milestones.transaction.atomic"),
            patch("apps.researchops.services.milestones.ResearchMilestone") as m_ms,
        ):
            qs = m_ms.objects.for_tenant.return_value.select_for_update.return_value
            qs.filter.return_value.first.return_value = ms_open
            with pytest.raises(LabOpsAPIError) as exc_info:
                update_project_milestone(
                    tenant_id=tid,
                    project_id=pid,
                    milestone_id=ms_id,
                    title="Renamed",
                    expected_updated_at=now_dt - timedelta(seconds=5),
                    scope=scope,
                    caller_permissions=write_perms,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )
            assert exc_info.value.status_code == 409

        # Invalid backward transition OVERDUE -> IN_PROGRESS rejected
        ms_over = ResearchMilestone(
            id=ms_id,
            tenant_id=tid,
            research_project_id=pid,
            title="Missed",
            description="",
            due_date=date(2026, 12, 1),
            status=ResearchMilestoneStatus.OVERDUE,
            sort_order=1,
            updated_at=now_dt,
        )
        with (
            patch(
                "apps.researchops.services.milestones.require_active_membership",
                return_value=scope.membership,
            ),
            patch(
                "apps.researchops.services.milestones.get_project_for_scope",
                return_value=project,
            ),
            patch("apps.researchops.services.milestones.transaction.atomic"),
            patch("apps.researchops.services.milestones.ResearchMilestone") as m_ms,
            pytest.raises(InvalidStateTransitionError),
        ):
            qs = m_ms.objects.for_tenant.return_value.select_for_update.return_value
            qs.filter.return_value.first.return_value = ms_over
            update_project_milestone(
                tenant_id=tid,
                project_id=pid,
                milestone_id=ms_id,
                status=ResearchMilestoneStatus.IN_PROGRESS,
                scope=scope,
                caller_permissions=write_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Valid IN_PROGRESS -> COMPLETED sets completed_at + logs milestone.completed
        with (
            freeze_time("2026-12-10T10:30:00Z"),
            patch(
                "apps.researchops.services.milestones.require_active_membership",
                return_value=scope.membership,
            ),
            patch(
                "apps.researchops.services.milestones.get_project_for_scope",
                return_value=project,
            ),
            patch("apps.researchops.services.milestones.transaction.atomic"),
            patch("apps.researchops.services.milestones.ResearchMilestone") as m_ms,
            patch.object(ResearchMilestone, "save"),
            patch(
                "apps.researchops.services.milestones.AuditService.log_tenant_event"
            ) as m_audit,
        ):
            qs = m_ms.objects.for_tenant.return_value.select_for_update.return_value
            qs.filter.return_value.first.return_value = ms_open
            updated = update_project_milestone(
                tenant_id=tid,
                project_id=pid,
                milestone_id=ms_id,
                status=ResearchMilestoneStatus.COMPLETED,
                scope=scope,
                caller_permissions=write_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert updated.status == ResearchMilestoneStatus.COMPLETED
            assert updated.completed_at == datetime(2026, 12, 10, 10, 30, tzinfo=UTC)
            assert (
                m_audit.call_args.kwargs["action"] == "researchops.milestone.completed"
            )

        # Terminal milestone rejects subsequent mutation (409)
        with (
            patch(
                "apps.researchops.services.milestones.require_active_membership",
                return_value=scope.membership,
            ),
            patch(
                "apps.researchops.services.milestones.get_project_for_scope",
                return_value=project,
            ),
            patch("apps.researchops.services.milestones.transaction.atomic"),
            patch("apps.researchops.services.milestones.ResearchMilestone") as m_ms,
            pytest.raises(InvalidStateTransitionError),
        ):
            qs = m_ms.objects.for_tenant.return_value.select_for_update.return_value
            qs.filter.return_value.first.return_value = ms_open
            update_project_milestone(
                tenant_id=tid,
                project_id=pid,
                milestone_id=ms_id,
                title="Post-Close Edit",
                scope=scope,
                caller_permissions=write_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )


def test_daily_sweep_frozen_time_dedup_changed_due_date_and_celery_contract() -> None:
    """Verify frozen-time sweep, changed due-date cycle & Beat schedule."""
    tid = generate_uuid7()
    pi_id = generate_uuid7()
    guide_id = generate_uuid7()
    coord_id = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    p_active = ResearchProject(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        project_code="RES-542",
        title="Photonics",
        principal_investigator_id=pi_id,
        status=ResearchProjectStatus.IN_PROGRESS,
    )
    p_cancelled = ResearchProject(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        project_code="RES-542-C",
        title="Cancelled",
        principal_investigator_id=pi_id,
        status=ResearchProjectStatus.CANCELLED,
    )

    ms_app = ResearchMilestone(
        id=generate_uuid7(),
        tenant_id=tid,
        research_project_id=p_active.id,
        title="Prototype Demo",
        description="PRIVATE STUDENT ROLL: 22ECE001 email hidden",
        due_date=date(2026, 12, 17),
        status=ResearchMilestoneStatus.PENDING,
    )
    ms_today = ResearchMilestone(
        id=generate_uuid7(),
        tenant_id=tid,
        research_project_id=p_active.id,
        title="Due Today Check",
        due_date=date(2026, 12, 10),
        status=ResearchMilestoneStatus.IN_PROGRESS,
    )
    ms_over = ResearchMilestone(
        id=generate_uuid7(),
        tenant_id=tid,
        research_project_id=p_active.id,
        title="Overdue Report",
        due_date=date(2026, 12, 9),
        status=ResearchMilestoneStatus.PENDING,
    )
    ms_far = ResearchMilestone(
        id=generate_uuid7(),
        tenant_id=tid,
        research_project_id=p_active.id,
        title="Future Deliverable",
        due_date=date(2026, 12, 25),
        status=ResearchMilestoneStatus.PENDING,
    )
    ms_term_proj = ResearchMilestone(
        id=generate_uuid7(),
        tenant_id=tid,
        research_project_id=p_cancelled.id,
        title="Cancelled Project Milestone",
        due_date=date(2026, 12, 8),
        status=ResearchMilestoneStatus.PENDING,
    )
    rows_by_id = {ms.id: ms for ms in (ms_app, ms_today, ms_over, ms_far, ms_term_proj)}
    emitted: list[tuple[str, str, dict[str, Any]]] = []

    def _chunk_rows(
        ref_date: date, horizon: date, after_id: uuid.UUID | None
    ) -> list[ResearchMilestone]:
        return sorted(
            [
                m
                for m in rows_by_id.values()
                if (after_id is None or m.id > after_id)
                and (
                    (
                        m.status in MILESTONE_OPEN_DEADLINE_STATUSES
                        and m.due_date <= horizon
                    )
                    or (
                        m.status == ResearchMilestoneStatus.OVERDUE
                        and m.due_date < ref_date
                        and not any(
                            ev == "researchops.milestone.overdue"
                            and k
                            == milestone_overdue_idempotency_key(
                                milestone_id=m.id, due_date=m.due_date
                            )
                            for ev, k, _ in emitted
                        )
                    )
                )
            ],
            key=lambda x: x.id,
        )

    class _ChunkQS:
        def __init__(
            self,
            ref_date: date,
            horizon: date,
            after_id: uuid.UUID | None = None,
        ) -> None:
            self.ref_date = ref_date
            self.horizon = horizon
            self.after_id = after_id

        def filter(self, *args: Any, **kwargs: Any) -> _ChunkQS:
            del args
            if "id__gt" in kwargs:
                return _ChunkQS(self.ref_date, self.horizon, kwargs["id__gt"])
            return _ChunkQS(self.ref_date, self.horizon, self.after_id)

        def order_by(self, *_args: str) -> list[ResearchMilestone]:
            return _chunk_rows(self.ref_date, self.horizon, self.after_id)

    def _lock_filter(**kwargs: Any) -> Any:
        raw_id = kwargs.get("id")
        target = rows_by_id.get(raw_id) if isinstance(raw_id, uuid.UUID) else None
        return SimpleNamespace(first=lambda: target)

    def _publish(**kwargs: Any) -> OutboxEvent:
        key = str(kwargs["idempotency_key"])
        etype = str(kwargs["event_type"])
        data = dict(kwargs["data"])
        emitted.append((etype, key, data))
        return OutboxEvent(
            id=generate_uuid7(),
            tenant_id=tid,
            event_type=etype,
            aggregate_type="research_milestone",
            aggregate_id=kwargs["aggregate_id"],
            payload={"data": data},
            idempotency_key=key,
        )

    def _exists_for_outbox(*args: Any, **kwargs: Any) -> Any:
        if args and not kwargs:
            return MagicMock()
        etype = kwargs["event_type"]
        key = kwargs["idempotency_key"]
        found = any(ev == etype and k == key for ev, k, _ in emitted)
        return SimpleNamespace(exists=lambda: found)

    stakeholder_members = {
        pi_id: _make_scope(
            tenant_id=tid,
            membership_id=pi_id,
            scope_level=ScopeLevel.OWNED_ONLY,
            campus_id=cid,
            department_id=did,
        ).membership,
        guide_id: _make_scope(
            tenant_id=tid,
            membership_id=guide_id,
            scope_level=ScopeLevel.OWNED_ONLY,
            campus_id=cid,
            department_id=did,
        ).membership,
    }

    with (
        freeze_time("2026-12-10T09:00:00Z"),
        _offline_tenant(tid),
        patch("apps.researchops.services.milestones.transaction.atomic"),
        patch("apps.researchops.services.milestones.Exists", return_value=Q()),
        patch("apps.researchops.services.milestones.ResearchMilestone") as m_ms,
        patch("apps.researchops.services.milestones.ResearchProject") as m_proj,
        patch.object(ResearchMilestone, "save"),
        patch(
            "apps.researchops.services.milestones._batch_active_guides_for_projects",
            return_value={p_active.id: [guide_id]},
        ),
        patch(
            "apps.researchops.services.milestones._resolve_active_stakeholder_members",
            return_value=stakeholder_members,
        ),
        patch(
            "apps.researchops.services.milestones.resolve_scoped_project_coordinators",
            return_value=[coord_id],
        ),
        patch(
            "apps.researchops.services.milestones.AuditService.log_tenant_event"
        ) as m_audit,
        patch("apps.researchops.services.milestones.OutboxEvent") as m_ob,
        patch(
            "apps.researchops.services.milestones.OutboxService.publish",
            side_effect=_publish,
        ),
    ):

        def _ms_filter(*args: Any, **kwargs: Any) -> Any:
            del args, kwargs
            return _ChunkQS(date(2026, 12, 10), date(2026, 12, 17))

        m_ms.objects.for_tenant.return_value.filter.side_effect = _ms_filter
        m_ms.objects.for_tenant.return_value.select_for_update.return_value.filter.side_effect = _lock_filter  # noqa: E501
        m_proj.objects.for_tenant.return_value.filter.return_value.exclude.return_value.only.return_value = [  # noqa: E501
            p_active
        ]
        m_ob.objects.for_tenant.return_value.filter.side_effect = _exists_for_outbox

        # Run 1 on 2026-12-10 (batch_size=2 exercises multi-page keyset cursor!)
        res_1 = run_daily_milestone_deadline_sweep(batch_size=2)
        assert res_1 == {
            "tenants_scanned": 1,
            "approaching_alerts_emitted": 2,
            "overdue_transitioned": 1,
            "overdue_alerts_emitted": 1,
            "deduplicated_skipped": 0,
        }
        assert ms_over.status == ResearchMilestoneStatus.OVERDUE
        assert ms_far.status == ResearchMilestoneStatus.PENDING
        assert ms_term_proj.status == ResearchMilestoneStatus.PENDING
        m_audit.assert_called_once()
        assert (
            m_audit.call_args.kwargs["action"] == "researchops.milestone.marked_overdue"
        )

        # Verify recipients & non-PII payload content
        by_key = {k: (et, d) for et, k, d in emitted}
        app_key = milestone_approaching_idempotency_key(
            milestone_id=ms_app.id,
            approaching_days=7,
            due_date=date(2026, 12, 17),
        )
        over_key = milestone_overdue_idempotency_key(
            milestone_id=ms_over.id,
            due_date=date(2026, 12, 9),
        )
        assert set(by_key[app_key][1]["recipient_membership_ids"]) == {
            str(pi_id),
            str(guide_id),
        }
        assert set(by_key[over_key][1]["recipient_membership_ids"]) == {
            str(pi_id),
            str(guide_id),
            str(coord_id),
        }
        assert "description" not in by_key[app_key][1]
        assert "22ECE001" not in str(by_key[app_key][1])

        # Run 2 same frozen day -> zero new emissions (approaching deduplicated)
        res_2 = run_daily_milestone_deadline_sweep()
        assert res_2["approaching_alerts_emitted"] == 0
        assert res_2["overdue_transitioned"] == 0
        assert res_2["overdue_alerts_emitted"] == 0
        assert res_2["deduplicated_skipped"] == 2

    # Changed due_date later allows new approaching cycle cleanly
    ms_app.due_date = date(2026, 12, 24)
    ms_today.status = ResearchMilestoneStatus.COMPLETED
    with (
        freeze_time("2026-12-17T09:00:00Z"),
        _offline_tenant(tid),
        patch("apps.researchops.services.milestones.transaction.atomic"),
        patch("apps.researchops.services.milestones.Exists", return_value=Q()),
        patch("apps.researchops.services.milestones.ResearchMilestone") as m_ms,
        patch("apps.researchops.services.milestones.ResearchProject") as m_proj,
        patch(
            "apps.researchops.services.milestones._batch_active_guides_for_projects",
            return_value={p_active.id: [guide_id]},
        ),
        patch(
            "apps.researchops.services.milestones._resolve_active_stakeholder_members",
            return_value=stakeholder_members,
        ),
        patch("apps.researchops.services.milestones.OutboxEvent") as m_ob,
        patch(
            "apps.researchops.services.milestones.OutboxService.publish",
            side_effect=_publish,
        ),
    ):
        m_ms.objects.for_tenant.return_value.filter.side_effect = lambda *a, **kw: (
            _ChunkQS(date(2026, 12, 17), date(2026, 12, 24))
        )
        m_ms.objects.for_tenant.return_value.select_for_update.return_value.filter.side_effect = _lock_filter  # noqa: E501
        m_proj.objects.for_tenant.return_value.filter.return_value.exclude.return_value.only.return_value = [  # noqa: E501
            p_active
        ]
        m_ob.objects.for_tenant.return_value.filter.side_effect = _exists_for_outbox
        res_3 = run_daily_milestone_deadline_sweep()
        assert res_3["approaching_alerts_emitted"] == 1
        assert any(
            k
            == milestone_approaching_idempotency_key(
                milestone_id=ms_app.id,
                approaching_days=7,
                due_date=date(2026, 12, 24),
            )
            for _, k, _ in emitted
        )

    # Finding 4: Empty recipient set transitions overdue cleanly, skips false outbox,
    # and subsequent Beat sweep retries recipient resolution & publishes once ready.
    ms_no_recip = ResearchMilestone(
        id=generate_uuid7(),
        tenant_id=tid,
        research_project_id=p_active.id,
        title="No Recipient Gate",
        due_date=date(2026, 12, 16),
        status=ResearchMilestoneStatus.PENDING,
    )
    rows_by_id = {ms_no_recip.id: ms_no_recip}
    retry_emitted: list[tuple[str, str, dict[str, Any]]] = []

    def _retry_publish(**kwargs: Any) -> OutboxEvent:
        key = str(kwargs["idempotency_key"])
        etype = str(kwargs["event_type"])
        data = dict(kwargs["data"])
        retry_emitted.append((etype, key, data))
        return OutboxEvent(
            id=generate_uuid7(),
            tenant_id=tid,
            event_type=etype,
            aggregate_type="research_milestone",
            aggregate_id=kwargs["aggregate_id"],
            payload={"data": data},
            idempotency_key=key,
        )

    def _retry_exists(*args: Any, **kwargs: Any) -> Any:
        if args and not kwargs:
            return MagicMock()
        etype = kwargs["event_type"]
        key = kwargs["idempotency_key"]
        found = any(ev == etype and k == key for ev, k, _ in retry_emitted)
        return SimpleNamespace(exists=lambda: found)

    def _retry_chunk_rows(ref_date: date) -> list[ResearchMilestone]:
        return [
            m
            for m in rows_by_id.values()
            if (
                m.status in MILESTONE_OPEN_DEADLINE_STATUSES
                and m.due_date <= ref_date + timedelta(days=7)
            )
            or (
                m.status == ResearchMilestoneStatus.OVERDUE
                and m.due_date < ref_date
                and not any(
                    ev == "researchops.milestone.overdue"
                    and k
                    == milestone_overdue_idempotency_key(
                        milestone_id=m.id, due_date=m.due_date
                    )
                    for ev, k, _ in retry_emitted
                )
            )
        ]

    coord_box: dict[str, list[uuid.UUID]] = {"ids": []}
    with (
        freeze_time("2026-12-17T09:00:00Z"),
        _offline_tenant(tid),
        patch("apps.researchops.services.milestones.transaction.atomic"),
        patch("apps.researchops.services.milestones.Exists", return_value=Q()),
        patch("apps.researchops.services.milestones.ResearchMilestone") as m_ms,
        patch("apps.researchops.services.milestones.ResearchProject") as m_proj,
        patch.object(ResearchMilestone, "save"),
        patch(
            "apps.researchops.services.milestones._batch_active_guides_for_projects",
            return_value={},
        ),
        patch(
            "apps.researchops.services.milestones._resolve_active_stakeholder_members",
            return_value={},
        ),
        patch(
            "apps.researchops.services.milestones.resolve_scoped_project_coordinators",
            side_effect=lambda **_kw: coord_box["ids"],
        ),
        patch(
            "apps.researchops.services.milestones.AuditService.log_tenant_event"
        ) as m_retry_audit,
        patch("apps.researchops.services.milestones.OutboxEvent") as m_ob,
        patch(
            "apps.researchops.services.milestones.OutboxService.publish",
            side_effect=_retry_publish,
        ) as m_pub_retry,
    ):

        class _StatefulRetryChunkQS:
            def __init__(self, *, paged: bool = False) -> None:
                self.paged = paged

            def filter(self, *args: Any, **kwargs: Any) -> _StatefulRetryChunkQS:
                del args
                return _StatefulRetryChunkQS(paged=("id__gt" in kwargs))

            def order_by(self, *_args: str) -> list[ResearchMilestone]:
                return [] if self.paged else _retry_chunk_rows(date(2026, 12, 17))

        m_ms.objects.for_tenant.return_value.filter.side_effect = lambda *a, **kw: (
            _StatefulRetryChunkQS()
        )
        m_ms.objects.for_tenant.return_value.select_for_update.return_value.filter.side_effect = _lock_filter  # noqa: E501
        m_proj.objects.for_tenant.return_value.filter.return_value.exclude.return_value.only.return_value = [  # noqa: E501
            p_active
        ]
        m_ob.objects.for_tenant.return_value.filter.side_effect = _retry_exists

        # Sweep 1: transitions OVERDUE with zero recipients; skips false publish
        res_empty_1 = run_daily_milestone_deadline_sweep()
        assert res_empty_1["overdue_transitioned"] == 1
        assert res_empty_1["overdue_alerts_emitted"] == 0
        assert ms_no_recip.status == ResearchMilestoneStatus.OVERDUE
        assert m_retry_audit.call_count == 1
        m_pub_retry.assert_not_called()

        # Sweep 2: still zero recipients -> no duplicate audit & no publish
        res_empty_2 = run_daily_milestone_deadline_sweep()
        assert res_empty_2["overdue_transitioned"] == 0
        assert res_empty_2["overdue_alerts_emitted"] == 0
        assert m_retry_audit.call_count == 1
        m_pub_retry.assert_not_called()

        # Sweep 3: coordinator becomes eligible -> emits overdue event ONCE
        coord_box["ids"] = [coord_id]
        res_recovered = run_daily_milestone_deadline_sweep()
        assert res_recovered["overdue_transitioned"] == 0
        assert res_recovered["overdue_alerts_emitted"] == 1
        assert m_retry_audit.call_count == 1
        m_pub_retry.assert_called_once()

        # Sweep 4: already notified -> no duplicate emission
        res_after = run_daily_milestone_deadline_sweep()
        assert res_after["overdue_transitioned"] == 0
        assert res_after["overdue_alerts_emitted"] == 0
        m_pub_retry.assert_called_once()

    # Multi-tenant unbound sweep handles empty dataset cleanly & rejects invalid args
    with pytest.raises(ValidationDomainError):
        run_daily_milestone_deadline_sweep(approaching_days=0)
    with pytest.raises(ValidationDomainError):
        run_daily_milestone_deadline_sweep(batch_size=False)

    with (
        patch("apps.researchops.services.milestones.platform_admin_db_context"),
        patch("apps.researchops.services.milestones.Tenant") as m_ten,
    ):
        m_ten.objects.filter.return_value.order_by.return_value.values_list.return_value.__getitem__.return_value = []  # noqa: E501
        empty_res = run_daily_milestone_deadline_sweep(as_of_date=date(2026, 12, 10))
        assert empty_res == {
            "tenants_scanned": 0,
            "approaching_alerts_emitted": 0,
            "overdue_transitioned": 0,
            "overdue_alerts_emitted": 0,
            "deduplicated_skipped": 0,
        }

    # Verify Celery Beat schedule & task queue routing
    from config.settings import base as base_settings

    assert (
        run_daily_milestone_deadline_sweep_task.name
        == "researchops.run_daily_milestone_deadline_sweep"
    )
    assert base_settings.RESEARCHOPS_MILESTONE_APPROACHING_DAYS == 7
    assert base_settings.CELERY_TASK_ROUTES[
        "researchops.run_daily_milestone_deadline_sweep"
    ] == {"queue": "scheduled"}
    beat = base_settings.CELERY_BEAT_SCHEDULE["researchops-daily-milestone-deadlines"]
    assert beat["task"] == "researchops.run_daily_milestone_deadline_sweep"
    assert beat["schedule"] == 86400.0
    assert beat["options"] == {"queue": "scheduled"}
    with patch(
        "apps.researchops.tasks.run_daily_milestone_deadline_sweep",
        return_value={"overdue_transitioned": 2},
    ) as m_task_run:
        assert run_daily_milestone_deadline_sweep_task() == {"overdue_transitioned": 2}
        m_task_run.assert_called_once()


def test_notification_consumer_copy_preferences_and_coordinator_rbac() -> None:
    """Verify M5.4 notifications formatting, category, preferences & RBAC helper."""
    tid = generate_uuid7()
    proj_id = generate_uuid7()
    ms_id = generate_uuid7()
    pi_id = generate_uuid7()
    coord_id = generate_uuid7()

    register_notification_consumers()
    assert "notifications_v1" in {
        entry.consumer_name
        for entry in outbox_registry.get_handlers("researchops.milestone.approaching")
    }
    assert (
        categorize_event_type("researchops.milestone.approaching")
        == NotificationCategory.RESEARCH_MILESTONES
    )
    assert (
        categorize_event_type("researchops.milestone.overdue")
        == NotificationCategory.RESEARCH_MILESTONES
    )

    ev_app = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=tid,
        event_type="researchops.milestone.approaching",
        aggregate_type="research_milestone",
        aggregate_id=ms_id,
        idempotency_key=f"ms_due:{ms_id}:7d:2026-12-17",
        payload={
            "data": {
                "project_id": str(proj_id),
                "project_code": "RES-544",
                "milestone_title": "Bench Verification",
                "due_date": "2026-12-17",
                "days_remaining": 7,
                "action_url": "//evil.example/phish",
                "recipient_membership_ids": [str(pi_id)],
            }
        },
    )
    dispatched: list[dict[str, Any]] = []

    def _capture_dispatch(**kwargs: Any) -> Any:
        dispatched.append(kwargs)
        return SimpleNamespace(id=generate_uuid7())

    with (
        patch("apps.notifications.services.Membership") as m_mem,
        patch(
            "apps.notifications.services.dispatch_notification_to_member",
            side_effect=_capture_dispatch,
        ),
    ):
        m_mem.objects.filter.return_value.values_list.return_value = [pi_id]
        handle_outbox_event_for_notifications(ev_app)

    assert len(dispatched) == 1
    assert dispatched[0]["title"] == "Milestone Due Soon (RES-544): Bench Verification"
    assert "2026-12-17" in dispatched[0]["body"]
    assert "7 day(s) remaining" in dispatched[0]["body"]
    assert (
        dispatched[0]["action_url"] == f"/researchops/projects/{proj_id}?tab=milestones"
    )  # noqa: E501
    assert dispatched[0]["dedup_key"] == f"ms_due:{ms_id}:7d:2026-12-17:{pi_id}"

    ev_over = OutboxEvent(
        id=generate_uuid7(),
        tenant_id=tid,
        event_type="researchops.milestone.overdue",
        aggregate_type="research_milestone",
        aggregate_id=ms_id,
        idempotency_key=f"ms_over:{ms_id}:2026-12-09",
        payload={
            "data": {
                "project_id": str(proj_id),
                "project_code": "RES-544",
                "milestone_title": "Bench Verification",
                "due_date": "2026-12-09",
                "days_overdue": 1,
                "action_url": f"/researchops/projects/{proj_id}?tab=milestones&milestone_id={ms_id}",  # noqa: E501
                "recipient_membership_ids": [str(coord_id)],
            }
        },
    )
    dispatched.clear()
    with (
        patch("apps.notifications.services.Membership") as m_mem,
        patch(
            "apps.notifications.services.dispatch_notification_to_member",
            side_effect=_capture_dispatch,
        ),
    ):
        m_mem.objects.filter.return_value.values_list.return_value = [coord_id]
        handle_outbox_event_for_notifications(ev_over)

    assert len(dispatched) == 1
    assert dispatched[0]["title"] == "Milestone Overdue (RES-544): Bench Verification"
    assert "now OVERDUE" in dispatched[0]["body"]
    assert (
        dispatched[0]["action_url"]
        == f"/researchops/projects/{proj_id}?tab=milestones&milestone_id={ms_id}"
    )
    assert dispatched[0]["dedup_key"] == f"ms_over:{ms_id}:2026-12-09:{coord_id}"

    # User-muted email & in-app preferences prevent dispatch
    muted_pref = NotificationPreference(
        tenant_id=tid,
        membership_id=pi_id,
        event_category=NotificationCategory.RESEARCH_MILESTONES,
        in_app_enabled=False,
        email_enabled=False,
    )
    with patch("apps.notifications.services.NotificationPreference") as m_pref:
        m_pref.objects.filter.return_value.first.return_value = muted_pref
        res = dispatch_notification_to_member(
            tenant_id=tid,
            recipient_membership_id=pi_id,
            event_type="researchops.milestone.approaching",
            title="Test",
            body="Body",
            dedup_key="k1",
        )
        assert res is None

    # IntegrityError dedup returns existing row seamlessly
    existing_notif: Any = SimpleNamespace(id=generate_uuid7())
    with (
        patch("apps.notifications.services.transaction.atomic"),
        patch("apps.notifications.services.NotificationPreference") as m_pref,
        patch("apps.notifications.services.Notification") as m_notif,
    ):
        m_pref.objects.filter.return_value.first.return_value = NotificationPreference(
            tenant_id=tid,
            membership_id=pi_id,
            event_category=NotificationCategory.RESEARCH_MILESTONES,
            in_app_enabled=True,
            email_enabled=False,
        )
        m_notif.objects.create.side_effect = IntegrityError("dup")
        m_notif.objects.filter.return_value.first.return_value = existing_notif
        assert (
            dispatch_notification_to_member(
                tenant_id=tid,
                recipient_membership_id=pi_id,
                event_type="researchops.milestone.approaching",
                title="Test",
                body="Body",
                dedup_key="k1",
            )
            is existing_notif
        )

    # Scoped coordinator role + RBAC helper excludes non-coordinator staff,
    # respects scope, overrides & active state (Finding 2).
    cid = generate_uuid7()
    did = generate_uuid7()
    other_did = generate_uuid7()
    m_in_dept = SimpleNamespace(
        id=coord_id,
        scope_level=ScopeLevel.DEPARTMENT,
        primary_campus_id=cid,
        primary_department_id=did,
        scoped_campus_ids=[str(cid)],
        scoped_department_ids=[str(did)],
    )
    m_out_dept = SimpleNamespace(
        id=generate_uuid7(),
        scope_level=ScopeLevel.DEPARTMENT,
        primary_campus_id=cid,
        primary_department_id=other_did,
        scoped_campus_ids=[str(cid)],
        scoped_department_ids=[str(other_did)],
    )
    role_id = generate_uuid7()
    assert CANONICAL_RESEARCH_COORDINATOR_ROLE_SLUG == "research_coordinator"
    with (
        _offline_tenant(tid),
        patch("apps.researchops.services.access.Membership") as m_mem,
        patch("apps.researchops.services.access.Role") as m_role,
        patch("apps.researchops.services.access.RolePermission") as m_rp,
        patch("apps.researchops.services.access.MembershipRole") as m_mr,
        patch("apps.researchops.services.access.MembershipPermission") as m_mp,
    ):
        m_mem.objects.filter.return_value.exclude.return_value.only.return_value = [
            m_in_dept,
            m_out_dept,
        ]
        m_role.objects.filter.side_effect = [
            SimpleNamespace(values_list=lambda *_a, **_kw: [role_id]),
            SimpleNamespace(values_list=lambda *_a, **_kw: [role_id]),
        ]
        m_rp.objects.filter.return_value.values_list.return_value = [
            (role_id, "researchops.projects.view")
        ]
        m_mr.objects.filter.side_effect = [
            SimpleNamespace(
                values_list=lambda *_a, **_kw: [m_in_dept.id, m_out_dept.id]
            ),
            SimpleNamespace(
                values_list=lambda *_a, **_kw: [
                    (m_in_dept.id, role_id),
                    (m_out_dept.id, role_id),
                ]
            ),
        ]
        m_mp.objects.filter.side_effect = [
            SimpleNamespace(values_list=lambda *_a: []),
            SimpleNamespace(
                values_list=lambda *_a: [(m_out_dept.id, "researchops.projects.view")]
            ),
        ]
        assert resolve_scoped_project_coordinators(
            tenant_id=tid, campus_id=cid, department_id=did
        ) == [coord_id]
        assert m_role.objects.filter.call_args_list[0].kwargs["slug__in"] == (
            "research_coordinator",
        )

    with _offline_tenant(tid):
        assert (
            resolve_scoped_project_coordinators(
                tenant_id=tid, campus_id=cid, department_id=did, role_slugs=()
            )
            == []
        )

    assert PermissionOverrideEffect.DENY == "DENY"
    _ = resolve_project_notification_recipients


def test_serializers_views_urls_and_openapi_gov015_boundaries() -> None:
    """Verify M5.4 serializer validation, API view routing, OpenAPI & GOV-015."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    pid = generate_uuid7()
    ms_id = generate_uuid7()
    scope = _make_scope(tenant_id=tid, membership_id=mid)

    # Create serializer validation
    s_bad_blank = ResearchMilestoneCreateSerializer(
        data={"title": "   ", "due_date": "2026-12-20"}
    )
    assert not s_bad_blank.is_valid()
    s_bad_status = ResearchMilestoneCreateSerializer(
        data={"title": "Test", "due_date": "2026-12-20", "status": "OVERDUE"}
    )
    assert not s_bad_status.is_valid()
    s_bad_extra = ResearchMilestoneCreateSerializer(
        data={
            "title": "Test",
            "due_date": "2026-12-20",
            "completed_at": "2026-12-10T00:00:00Z",
        }
    )
    assert not s_bad_extra.is_valid()
    s_ok = ResearchMilestoneCreateSerializer(
        data={"title": " Deliverable ", "due_date": "2026-12-20"}
    )
    assert s_ok.is_valid(), s_ok.errors

    # Patch serializer rejects empty body and unknown completed_at spoofing
    s_empty = ResearchMilestoneUpdateSerializer(data={})
    assert not s_empty.is_valid()
    s_spoof = ResearchMilestoneUpdateSerializer(
        data={"status": "COMPLETED", "completed_at": "2020-01-01T00:00:00Z"}
    )
    assert not s_spoof.is_valid()
    s_patch_ok = ResearchMilestoneUpdateSerializer(data={"status": "COMPLETED"})
    assert s_patch_ok.is_valid(), s_patch_ok.errors

    # Read serializer exposes expected fields cleanly
    ms_obj = ResearchMilestone(
        id=ms_id,
        tenant_id=tid,
        research_project_id=pid,
        title="Build Rig",
        description="",
        due_date=date(2026, 12, 20),
        status=ResearchMilestoneStatus.PENDING,
        sort_order=1,
    )
    ser_data = ResearchMilestoneSerializer(ms_obj).data
    assert ser_data["research_project_id"] == str(pid)
    assert ser_data["status"] == "PENDING"

    # URL resolution
    match_list = resolve(f"/api/v1/researchops/projects/{pid}/milestones/")
    assert cast(Any, match_list.func).view_class is ProjectMilestoneListCreateView
    match_detail = resolve(f"/api/v1/researchops/projects/{pid}/milestones/{ms_id}/")
    assert cast(Any, match_detail.func).view_class is ProjectMilestoneDetailView

    # Unsupported query params & bad dates fail with 400
    factory = APIRequestFactory()
    register_commercial_quota_provider(_OfflineQuotaProvider())
    fake_rbac = SimpleNamespace(
        roles=("faculty_member",),
        permissions=frozenset(MILESTONE_VIEW_PERMISSIONS),
        requires_mfa=False,
    )

    with (
        _offline_tenant(tid),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=fake_rbac,
        ),
        patch(
            "apps.subscriptions.guards.resolve_subscription_state",
            return_value=SubscriptionAccessState(
                status=SubscriptionStatus.ACTIVE, is_write_restricted=False
            ),
        ),
    ):
        raw_bad_q = factory.get(
            f"/api/v1/researchops/projects/{pid}/milestones/?unknown=1"
        )
        _bind_req(raw_bad_q, tenant_id=tid, user_id=uid, scope=scope)
        resp_bad_q = ProjectMilestoneListCreateView.as_view()(raw_bad_q, project_id=pid)
        assert resp_bad_q.status_code == 400

        raw_bad_date = factory.get(
            f"/api/v1/researchops/projects/{pid}/milestones/?due_after=not-a-date"
        )
        _bind_req(raw_bad_date, tenant_id=tid, user_id=uid, scope=scope)
        resp_bad_date = ProjectMilestoneListCreateView.as_view()(
            raw_bad_date, project_id=pid
        )
        assert resp_bad_date.status_code == 400

        raw_unauth_post = factory.post(
            f"/api/v1/researchops/projects/{pid}/milestones/",
            {"title": "Nope", "due_date": "2026-12-20"},
            format="json",
        )
        _bind_req(raw_unauth_post, tenant_id=tid, user_id=uid, scope=scope)
        resp_unauth = ProjectMilestoneListCreateView.as_view()(
            raw_unauth_post, project_id=pid
        )
        assert resp_unauth.status_code == 403

    # OpenAPI schema contains milestone routes & zero GOV-015 proposed permissions
    schema_path = Path(__file__).resolve().parents[1] / "schema" / "openapi-v1.yaml"
    schema = yaml.safe_load(schema_path.read_text(encoding="utf-8"))
    paths = schema.get("paths", {})
    assert "/api/v1/researchops/projects/{project_id}/milestones/" in paths
    assert (
        "/api/v1/researchops/projects/{project_id}/milestones/{milestone_id}/" in paths
    )
    schema_text = schema_path.read_text(encoding="utf-8")
    for prop in PROPOSED_PERMISSIONS_GOV_015:
        assert prop.code not in schema_text
    assert MILESTONE_VIEW_PERMISSIONS == ("researchops.projects.view",)
    assert MILESTONE_CREATE_PERMISSIONS == ("researchops.projects.create",)
    assert MILESTONE_UPDATE_PERMISSIONS == ("researchops.projects.update",)
    assert MILESTONE_AUDIT_ACTION_CREATED == "researchops.milestone.created"
    assert MILESTONE_AUDIT_ACTION_UPDATED == "researchops.milestone.updated"
    assert MILESTONE_AUDIT_ACTION_COMPLETED == "researchops.milestone.completed"
    assert MILESTONE_AUDIT_ACTION_CANCELLED == "researchops.milestone.cancelled"
    assert (
        MILESTONE_AUDIT_ACTION_MARKED_OVERDUE == "researchops.milestone.marked_overdue"
    )
    assert NotificationChannel.BOTH == "BOTH"


def test_milestone_filters_manual_transitions_batch_helpers_and_views() -> None:
    """Exercise remaining list filter, manual PATCH, multi-tenant & view branches."""
    tid = generate_uuid7()
    tid2 = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    pid = generate_uuid7()
    ms_id = generate_uuid7()
    scope = _make_scope(tenant_id=tid, membership_id=mid)
    write_perms = frozenset(MILESTONE_UPDATE_PERMISSIONS)
    view_perms = frozenset(MILESTONE_VIEW_PERMISSIONS)
    now_dt = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    project = ResearchProject(
        id=pid,
        tenant_id=tid,
        campus_id=scope.membership.primary_campus_id,
        department_id=scope.membership.primary_department_id,
        project_code="RES-545",
        title="Filters & Views",
        status=ResearchProjectStatus.IN_PROGRESS,
    )

    register_commercial_quota_provider(_OfflineQuotaProvider())
    with _offline_tenant(tid):
        # Empty helper inputs short-circuit without DB
        assert _batch_active_guides_for_projects(tenant_id=tid, project_ids=set()) == {}
        assert (
            _resolve_active_stakeholder_members(tenant_id=tid, candidate_ids=set())
            == {}
        )

        with patch("apps.researchops.services.milestones.ProjectGuide") as m_pg:
            m_pg.objects.for_tenant.return_value.filter.return_value.values_list.return_value = [  # noqa: E501
                (pid, mid)
            ]
            assert _batch_active_guides_for_projects(
                tenant_id=tid, project_ids={pid}
            ) == {pid: [mid]}

        m_in_scope = _make_scope(
            tenant_id=tid,
            membership_id=mid,
            scope_level=ScopeLevel.DEPARTMENT,
            campus_id=project.campus_id,
            department_id=project.department_id,
        ).membership
        m_other_dept = _make_scope(
            tenant_id=tid,
            membership_id=generate_uuid7(),
            scope_level=ScopeLevel.DEPARTMENT,
            campus_id=project.campus_id,
            department_id=generate_uuid7(),
        ).membership
        with patch("apps.researchops.services.milestones.Membership") as m_mem:
            m_mem.objects.filter.return_value.only.return_value = [m_in_scope]
            assert _resolve_active_stakeholder_members(
                tenant_id=tid, candidate_ids={mid}
            ) == {mid: m_in_scope}
        assert _stakeholder_in_project_scope(member=m_in_scope, project=project) is True
        assert (
            _stakeholder_in_project_scope(member=m_other_dept, project=project) is False
        )

        # Queryset filter chaining covers status, due_after, due_before & overdue_only
        fake_qs = MagicMock()
        fake_qs.filter.return_value = fake_qs
        fake_qs.order_by.return_value = fake_qs
        with (
            patch(
                "apps.researchops.services.milestones.get_project_for_scope",
                return_value=project,
            ),
            patch("apps.researchops.services.milestones.ResearchMilestone") as m_ms,
        ):
            m_ms.objects.for_tenant.return_value.filter.return_value = fake_qs
            list_project_milestones_queryset(
                tenant_id=tid,
                project_id=pid,
                scope=scope,
                caller_permissions=view_perms,
                status=ResearchMilestoneStatus.PENDING,
                due_after=date(2026, 12, 1),
                due_before=date(2026, 12, 31),
                overdue_only=True,
            )
            assert fake_qs.filter.call_count == 4

        # Invalid status & missing milestone / terminal project on update
        with pytest.raises(ValidationDomainError):
            update_project_milestone(
                tenant_id=tid,
                project_id=pid,
                milestone_id=ms_id,
                status="NOT_REAL",
                scope=scope,
                caller_permissions=write_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        term_proj = ResearchProject(
            id=pid,
            tenant_id=tid,
            campus_id=scope.membership.primary_campus_id,
            department_id=scope.membership.primary_department_id,
            project_code="RES-545-T",
            title="Rejected",
            status=ResearchProjectStatus.REJECTED,
        )
        with (
            patch(
                "apps.researchops.services.milestones.require_active_membership",
                return_value=scope.membership,
            ),
            patch(
                "apps.researchops.services.milestones.get_project_for_scope",
                return_value=term_proj,
            ),
            patch("apps.researchops.services.milestones.transaction.atomic"),
            pytest.raises(InvalidStateTransitionError),
        ):
            update_project_milestone(
                tenant_id=tid,
                project_id=pid,
                milestone_id=ms_id,
                title="Nope",
                scope=scope,
                caller_permissions=write_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        with (
            patch(
                "apps.researchops.services.milestones.require_active_membership",
                return_value=scope.membership,
            ),
            patch(
                "apps.researchops.services.milestones.get_project_for_scope",
                return_value=project,
            ),
            patch("apps.researchops.services.milestones.transaction.atomic"),
            patch("apps.researchops.services.milestones.ResearchMilestone") as m_ms,
            pytest.raises(ResourceNotFoundDomainError),
        ):
            qs = m_ms.objects.for_tenant.return_value.select_for_update.return_value
            qs.filter.return_value.first.return_value = None
            update_project_milestone(
                tenant_id=tid,
                project_id=pid,
                milestone_id=ms_id,
                title="Missing",
                scope=scope,
                caller_permissions=write_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Metadata update + no-op + manual OVERDUE + CANCELLED audit paths
        ms_edit = ResearchMilestone(
            id=ms_id,
            tenant_id=tid,
            research_project_id=pid,
            title="Old Title",
            description="Old",
            due_date=date(2026, 12, 20),
            status=ResearchMilestoneStatus.PENDING,
            sort_order=1,
            updated_at=now_dt,
        )
        with (
            patch(
                "apps.researchops.services.milestones.require_active_membership",
                return_value=scope.membership,
            ),
            patch(
                "apps.researchops.services.milestones.get_project_for_scope",
                return_value=project,
            ),
            patch("apps.researchops.services.milestones.transaction.atomic"),
            patch("apps.researchops.services.milestones.ResearchMilestone") as m_ms,
            patch.object(ResearchMilestone, "save"),
            patch(
                "apps.researchops.services.milestones.AuditService.log_tenant_event"
            ) as m_audit,
        ):
            qs = m_ms.objects.for_tenant.return_value.select_for_update.return_value
            qs.filter.return_value.first.return_value = ms_edit

            # No-op change skips audit and save
            same = update_project_milestone(
                tenant_id=tid,
                project_id=pid,
                milestone_id=ms_id,
                title="Old Title",
                scope=scope,
                caller_permissions=write_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert same is ms_edit
            assert m_audit.call_count == 0

            # Metadata-only update logs canonical researchops.milestone.updated
            update_project_milestone(
                tenant_id=tid,
                project_id=pid,
                milestone_id=ms_id,
                title="Mid Title",
                scope=scope,
                caller_permissions=write_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert m_audit.call_args.kwargs["action"] == "researchops.milestone.updated"

            # Full metadata update + manual OVERDUE logs milestone.marked_overdue
            update_project_milestone(
                tenant_id=tid,
                project_id=pid,
                milestone_id=ms_id,
                title="New Title",
                description="Updated desc",
                due_date=date(2026, 12, 22),
                sort_order=3,
                status=ResearchMilestoneStatus.OVERDUE,
                scope=scope,
                caller_permissions=write_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert (
                m_audit.call_args.kwargs["action"]
                == "researchops.milestone.marked_overdue"
            )

            # OVERDUE -> CANCELLED logs milestone.cancelled
            update_project_milestone(
                tenant_id=tid,
                project_id=pid,
                milestone_id=ms_id,
                status=ResearchMilestoneStatus.CANCELLED,
                scope=scope,
                caller_permissions=write_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert (
                m_audit.call_args.kwargs["action"] == "researchops.milestone.cancelled"
            )

    # Unbound multi-tenant keyset loop iterates non-empty tenant pages cleanly
    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()
    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        patch("apps.researchops.services.milestones.transaction.atomic"),
        patch("apps.researchops.services.milestones.platform_admin_db_context"),
        patch("apps.researchops.services.milestones.Tenant") as m_ten,
        patch(
            "apps.researchops.services.milestones._sweep_tenant_milestone_deadlines",
            side_effect=[(1, 0, 0, 0), (0, 1, 1, 0)],
        ),
    ):
        page_1 = MagicMock()
        page_1.__getitem__.return_value = [tid, tid2]
        page_2 = MagicMock()
        page_2.__getitem__.return_value = []
        base_qs = m_ten.objects.filter.return_value
        base_qs.order_by.return_value.values_list.return_value = page_1
        filtered_qs = base_qs.filter.return_value
        filtered_qs.order_by.return_value.values_list.return_value = page_2

        multi = run_daily_milestone_deadline_sweep(
            as_of_date=date(2026, 12, 10), batch_size=2
        )
        assert multi == {
            "tenants_scanned": 2,
            "approaching_alerts_emitted": 1,
            "overdue_transitioned": 1,
            "overdue_alerts_emitted": 1,
            "deduplicated_skipped": 0,
        }

    # Happy-path & separated create/update RBAC view tests (GET, POST, PATCH)
    factory = APIRequestFactory()
    full_rbac = SimpleNamespace(
        roles=("department_head",),
        permissions=frozenset(
            MILESTONE_VIEW_PERMISSIONS
            + MILESTONE_CREATE_PERMISSIONS
            + MILESTONE_UPDATE_PERMISSIONS
        ),
        requires_mfa=False,
    )
    create_only_rbac = SimpleNamespace(
        roles=("custom_creator",),
        permissions=frozenset(
            MILESTONE_VIEW_PERMISSIONS + MILESTONE_CREATE_PERMISSIONS
        ),
        requires_mfa=False,
    )
    update_only_rbac = SimpleNamespace(
        roles=("custom_updater",),
        permissions=frozenset(
            MILESTONE_VIEW_PERMISSIONS + MILESTONE_UPDATE_PERMISSIONS
        ),
        requires_mfa=False,
    )
    approve_only_rbac = SimpleNamespace(
        roles=("custom_approver",),
        permissions=frozenset(
            {"researchops.projects.view", "researchops.projects.approve"}
        ),
        requires_mfa=False,
    )
    ms_view_row = ResearchMilestone(
        id=ms_id,
        tenant_id=tid,
        research_project_id=pid,
        title="View Milestone",
        description="",
        due_date=date(2026, 12, 20),
        status=ResearchMilestoneStatus.PENDING,
        sort_order=1,
        created_at=now_dt,
        updated_at=now_dt,
    )
    with (
        _offline_tenant(tid),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=full_rbac,
        ),
        patch(
            "apps.subscriptions.guards.resolve_subscription_state",
            return_value=SubscriptionAccessState(
                status=SubscriptionStatus.ACTIVE, is_write_restricted=False
            ),
        ),
        patch(
            "apps.researchops.views.list_project_milestones_queryset",
            return_value=[ms_view_row],
        ),
        patch(
            "apps.researchops.views.create_project_milestone",
            return_value=ms_view_row,
        ),
        patch(
            "apps.researchops.views.get_project_milestone",
            return_value=ms_view_row,
        ),
        patch(
            "apps.researchops.views.update_project_milestone",
            return_value=ms_view_row,
        ),
        patch.object(
            ProjectMilestoneListCreateView, "paginate_queryset", return_value=None
        ),  # noqa: E501
    ):
        req_get_list = factory.get(f"/api/v1/researchops/projects/{pid}/milestones/")
        _bind_req(req_get_list, tenant_id=tid, user_id=uid, scope=scope)
        r_list = ProjectMilestoneListCreateView.as_view()(req_get_list, project_id=pid)
        assert r_list.status_code == 200
        assert len(r_list.data["results"]) == 1

        req_post = factory.post(
            f"/api/v1/researchops/projects/{pid}/milestones/",
            {"title": "View Milestone", "due_date": "2026-12-20", "sort_order": 1},
            format="json",
        )
        _bind_req(req_post, tenant_id=tid, user_id=uid, scope=scope)
        r_post = ProjectMilestoneListCreateView.as_view()(req_post, project_id=pid)
        assert r_post.status_code == 201

        req_get_one = factory.get(
            f"/api/v1/researchops/projects/{pid}/milestones/{ms_id}/"
        )
        _bind_req(req_get_one, tenant_id=tid, user_id=uid, scope=scope)
        r_one = ProjectMilestoneDetailView.as_view()(
            req_get_one, project_id=pid, milestone_id=ms_id
        )
        assert r_one.status_code == 200

        req_patch = factory.patch(
            f"/api/v1/researchops/projects/{pid}/milestones/{ms_id}/",
            {"title": "Renamed", "status": "IN_PROGRESS"},
            format="json",
        )
        _bind_req(req_patch, tenant_id=tid, user_id=uid, scope=scope)
        r_patch = ProjectMilestoneDetailView.as_view()(
            req_patch, project_id=pid, milestone_id=ms_id
        )
        assert r_patch.status_code == 200

    # Separated RBAC enforcement at DRF views (Finding 3)
    with (
        _offline_tenant(tid),
        patch(
            "apps.subscriptions.guards.resolve_subscription_state",
            return_value=SubscriptionAccessState(
                status=SubscriptionStatus.ACTIVE, is_write_restricted=False
            ),
        ),
        patch(
            "apps.researchops.views.create_project_milestone",
            return_value=ms_view_row,
        ),
        patch(
            "apps.researchops.views.update_project_milestone",
            return_value=ms_view_row,
        ),
    ):
        with patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=create_only_rbac,
        ):
            r_post_ok = ProjectMilestoneListCreateView.as_view()(
                _bind_req(
                    factory.post(
                        f"/api/v1/researchops/projects/{pid}/milestones/",
                        {"title": "Allowed Create", "due_date": "2026-12-20"},
                        format="json",
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                ),
                project_id=pid,
            )
            assert r_post_ok.status_code == 201
            r_patch_deny = ProjectMilestoneDetailView.as_view()(
                _bind_req(
                    factory.patch(
                        f"/api/v1/researchops/projects/{pid}/milestones/{ms_id}/",
                        {"title": "Denied Update"},
                        format="json",
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                ),
                project_id=pid,
                milestone_id=ms_id,
            )
            assert r_patch_deny.status_code == 403

        with patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=update_only_rbac,
        ):
            r_post_deny = ProjectMilestoneListCreateView.as_view()(
                _bind_req(
                    factory.post(
                        f"/api/v1/researchops/projects/{pid}/milestones/",
                        {"title": "Denied Create", "due_date": "2026-12-20"},
                        format="json",
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                ),
                project_id=pid,
            )
            assert r_post_deny.status_code == 403
            r_patch_ok = ProjectMilestoneDetailView.as_view()(
                _bind_req(
                    factory.patch(
                        f"/api/v1/researchops/projects/{pid}/milestones/{ms_id}/",
                        {"title": "Allowed Update"},
                        format="json",
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                ),
                project_id=pid,
                milestone_id=ms_id,
            )
            assert r_patch_ok.status_code == 200

        with patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=approve_only_rbac,
        ):
            r_post_app_deny = ProjectMilestoneListCreateView.as_view()(
                _bind_req(
                    factory.post(
                        f"/api/v1/researchops/projects/{pid}/milestones/",
                        {"title": "Denied Approver", "due_date": "2026-12-20"},
                        format="json",
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                ),
                project_id=pid,
            )
            assert r_post_app_deny.status_code == 403
            r_patch_app_deny = ProjectMilestoneDetailView.as_view()(
                _bind_req(
                    factory.patch(
                        f"/api/v1/researchops/projects/{pid}/milestones/{ms_id}/",
                        {"title": "Denied Approver"},
                        format="json",
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                ),
                project_id=pid,
                milestone_id=ms_id,
            )
            assert r_patch_app_deny.status_code == 403

        no_perms_rbac = SimpleNamespace(
            roles=("empty",),
            permissions=frozenset(),
            requires_mfa=False,
        )
        with patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=no_perms_rbac,
        ):
            r_head_deny = ProjectMilestoneListCreateView.as_view()(
                _bind_req(
                    factory.head(f"/api/v1/researchops/projects/{pid}/milestones/"),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                ),
                project_id=pid,
            )
            assert r_head_deny.status_code == 403
            r_opt_deny = ProjectMilestoneDetailView.as_view()(
                _bind_req(
                    factory.options(
                        f"/api/v1/researchops/projects/{pid}/milestones/{ms_id}/"
                    ),
                    tenant_id=tid,
                    user_id=uid,
                    scope=scope,
                ),
                project_id=pid,
                milestone_id=ms_id,
            )
            assert r_opt_deny.status_code == 403

    # Verify sweep queryset (~Exists + Concat + TO_CHAR + Cast) compiles on PG cleanly
    with _offline_tenant(tid):
        sweep_qs = _build_milestone_sweep_queryset(
            tenant_id=tid,
            ref_date=date(2026, 12, 10),
            horizon_date=date(2026, 12, 17),
        )
        from django.conf import settings as django_settings
        from django.db.backends.postgresql.base import DatabaseWrapper

        pg_conn = DatabaseWrapper(django_settings.DATABASES["default"])
        compiler = sweep_qs.query.get_compiler(connection=pg_conn)
        sql_text, _params = compiler.as_sql()
        assert "TO_CHAR" in sql_text
        assert "outbox_events" in sql_text
        assert "NOT EXISTS" in sql_text
