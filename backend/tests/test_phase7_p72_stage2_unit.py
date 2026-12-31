"""Offline unit, RBAC, quota-isolation & contract tests for P7.2 Stage 2."""

from __future__ import annotations

import uuid
from contextlib import ExitStack
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.apps import apps
from django.conf import settings
from django.utils import timezone

from apps.core.exceptions import (
    PermissionDeniedDomainError,
    QuotaExceededError,
    ValidationDomainError,
)
from apps.core.models import generate_uuid7
from apps.core.quotas import (
    SubscriptionAccessState,
    get_entitlement_usage_counter,
)
from apps.core.tenancy import tenant_context
from apps.industryops.exceptions import (
    GovernanceBlockerError as IndustryOpsGovernanceBlockerError,
)
from apps.industryops.services.access import (
    assert_gov024_internship_onboarding_cleared,
)
from apps.organizations.models import OrgUnitStatus, ScopeLevel
from apps.researchops.apps import ResearchOpsConfig
from apps.researchops.enums import (
    NON_QUOTA_CONSUMING_PROJECT_STATUSES,
    IncubationStage,
    ResearchProjectStatus,
    ResearchProjectType,
)
from apps.researchops.models import (
    ProjectStatusHistory,
    ResearchProject,
)
from apps.researchops.quota_guards import (
    FACULTY_RESEARCH_QUOTA_KEY,
    INNOVATION_PROJECT_QUOTA_KEY,
    STUDENT_PROJECT_QUOTA_KEY,
    consumes_project_quota,
    count_faculty_research_projects,
    count_innovation_projects,
    count_student_projects,
    resolve_project_entitlement_key,
)
from apps.researchops.selectors import (
    ResearchProjectSummary,
    require_linkable_research_project,
)
from apps.researchops.services.projects import (
    InnovationProjectInput,
    create_project_for_sponsorship,
    transition_research_project_status,
)
from apps.subscriptions.models import (
    EntitlementKey,
    EntitlementSource,
    SubscriptionStatus,
)
from apps.subscriptions.services import DatabaseCommercialQuotaProvider
from tests.test_phase6_m62_unit import _make_scope

pytestmark = pytest.mark.unit


def _active_sub_ctx() -> ExitStack:
    stack = ExitStack()
    stack.enter_context(patch("apps.core.tenancy.connection", MagicMock()))
    stack.enter_context(patch("apps.core.tenancy.transaction.atomic"))
    stack.enter_context(patch("apps.researchops.services.projects.transaction.atomic"))
    stack.enter_context(
        patch(
            "apps.researchops.services.access.resolve_subscription_state",
            return_value=SubscriptionAccessState(
                status=SubscriptionStatus.ACTIVE,
                is_write_restricted=False,
                grace_period_days=15,
                expires_at=None,
                grace_ends_at=None,
            ),
        )
    )
    return stack


def _provider_ctx(*, tid: uuid.UUID, ent_obj: Any, usage: int = 0) -> ExitStack:
    active_sub = SimpleNamespace(
        id=generate_uuid7(),
        status=SubscriptionStatus.ACTIVE,
        grace_period_days=15,
        grace_ends_at=None,
        expires_at=None,
    )
    stack = _active_sub_ctx()
    stack.enter_context(tenant_context(tid))
    stack.enter_context(patch("apps.subscriptions.services._acquire_quota_lock"))
    stack.enter_context(
        patch(
            "apps.subscriptions.services._compute_live_subscription_state",
            return_value=(None, None),
        )
    )
    stack.enter_context(
        patch(
            "apps.subscriptions.services.is_quota_fail_closed_active",
            return_value=True,
        )
    )
    stack.enter_context(
        patch(
            "apps.subscriptions.services.get_entitlement_usage_counter",
            return_value=lambda _tid: usage,
        )
    )
    stack.enter_context(
        patch(
            "apps.subscriptions.services._load_effective_subscription",
            return_value=active_sub,
        )
    )
    mock_ent_cls = stack.enter_context(
        patch("apps.subscriptions.services.SubscriptionEntitlement")
    )
    mock_ent_cls.objects.for_tenant.return_value.filter.return_value.first.return_value = ent_obj  # noqa: E501
    stack.enter_context(
        patch(
            "apps.subscriptions.services.compute_entitlement_usage",
            return_value=usage,
        )
    )
    return stack


def _make_rp_stub(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID,
    department_id: uuid.UUID,
    project_type: str = ResearchProjectType.INNOVATION,
    status: str = ResearchProjectStatus.DRAFT,
    membership_id: uuid.UUID,
) -> ResearchProject:
    rp = ResearchProject(
        id=generate_uuid7(),
        tenant_id=tenant_id,
        campus_id=campus_id,
        department_id=department_id,
        project_code="INN-STG2-01",
        title="Autonomous Lab Sensor Node",
        project_type=project_type,
        created_by_membership_id=membership_id,
        status=status,
    )
    rp.created_at = timezone.now()
    rp.updated_at = timezone.now()
    rp.clean_fields = MagicMock()  # type: ignore[method-assign]
    rp.clean = MagicMock()  # type: ignore[method-assign]
    rp.save = MagicMock()  # type: ignore[method-assign]
    return rp


def test_p72_stage2_innovation_counter_isolation_and_app_registration() -> None:
    """Verify G4-Q1/Q2/Q3 counter separation, exempt states & ready() binding."""
    cfg = apps.get_app_config("researchops")
    assert isinstance(cfg, ResearchOpsConfig)
    cfg.ready()
    assert (
        get_entitlement_usage_counter(INNOVATION_PROJECT_QUOTA_KEY)
        is count_innovation_projects
    )

    assert (
        resolve_project_entitlement_key(ResearchProjectType.FACULTY_RESEARCH)
        == FACULTY_RESEARCH_QUOTA_KEY
    )
    assert (
        resolve_project_entitlement_key(ResearchProjectType.STUDENT_PROJECT)
        == STUDENT_PROJECT_QUOTA_KEY
    )
    assert (
        resolve_project_entitlement_key(ResearchProjectType.INNOVATION)
        == INNOVATION_PROJECT_QUOTA_KEY
    )

    for st in (
        ResearchProjectStatus.DRAFT,
        ResearchProjectStatus.CANCELLED,
        ResearchProjectStatus.REJECTED,
    ):
        assert consumes_project_quota(st) is False
    for st in (
        ResearchProjectStatus.PROPOSED,
        ResearchProjectStatus.UNDER_REVIEW,
        ResearchProjectStatus.APPROVED,
        ResearchProjectStatus.IN_PROGRESS,
        ResearchProjectStatus.ON_HOLD,
        ResearchProjectStatus.COMPLETED,
    ):
        assert consumes_project_quota(st) is True

    tid = generate_uuid7()
    with (
        _active_sub_ctx(),
        tenant_context(tid),
        patch("apps.researchops.quota_guards.ResearchProject") as mock_rp,
    ):
        flt = mock_rp.objects.for_tenant.return_value.filter
        exc = flt.return_value.exclude
        exc.return_value.count.return_value = 3

        assert count_innovation_projects(tid) == 3
        flt.assert_called_with(project_type=ResearchProjectType.INNOVATION)
        exc.assert_called_with(status__in=NON_QUOTA_CONSUMING_PROJECT_STATUSES)
        assert count_faculty_research_projects(tid) == 3
        assert count_student_projects(tid) == 3


def test_p72_stage2_quota_provider_fail_closed_for_innovation_entitlements() -> None:
    """Verify missing or malformed MAX_INNOVATION_PROJECTS entitlements fail closed."""
    tid = generate_uuid7()
    provider = DatabaseCommercialQuotaProvider()

    # 1. Missing MAX_INNOVATION_PROJECTS row -> fail closed with limit_value=0
    with _provider_ctx(tid=tid, ent_obj=None), pytest.raises(QuotaExceededError) as exc:
        provider.check_and_reserve_quota(
            tenant_id=tid,
            entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            requested_delta=1,
        )
    assert exc.value.details["limit_value"] == 0

    # 2. Malformed entitlements fail closed BEFORE any unlimited grant
    bad_records = [
        SimpleNamespace(
            entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            source=EntitlementSource.PLAN_DEFAULT,
            is_unlimited=True,
            limit_value=10,
        ),
        SimpleNamespace(
            entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            source="CORRUPT_SOURCE",
            is_unlimited=False,
            limit_value=10,
        ),
        SimpleNamespace(
            entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            source=EntitlementSource.TENANT_OVERRIDE,
            is_unlimited=False,
            limit_value=True,
        ),
        SimpleNamespace(
            entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            source=EntitlementSource.TENANT_OVERRIDE,
            is_unlimited="yes",
            limit_value=10,
        ),
        SimpleNamespace(
            entitlement_key=EntitlementKey.MAX_RESEARCH_PROJECTS,
            source=EntitlementSource.TENANT_OVERRIDE,
            is_unlimited=True,
            limit_value=0,
        ),
    ]
    for bad in bad_records:
        with (
            _provider_ctx(tid=tid, ent_obj=bad),
            pytest.raises(QuotaExceededError) as bad_exc,
        ):
            provider.check_and_reserve_quota(
                tenant_id=tid,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
                requested_delta=1,
            )
        assert bad_exc.value.details["limit_value"] == 0

    # 3. Authorized TENANT_OVERRIDE & LEGACY_UNKNOWN + is_unlimited=True grant quota
    for allowed_src in (
        EntitlementSource.TENANT_OVERRIDE,
        EntitlementSource.LEGACY_UNKNOWN,
    ):
        valid_unlimited = SimpleNamespace(
            entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
            source=allowed_src,
            is_unlimited=True,
            limit_value=0,
        )
        with _provider_ctx(tid=tid, ent_obj=valid_unlimited, usage=500):
            provider.check_and_reserve_quota(
                tenant_id=tid,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
                requested_delta=1,
            )


def test_p72_stage2_innovation_transition_quota_release_and_consumption() -> None:
    """Verify DRAFT->PROPOSED checks quota while slot release skips quota checks."""
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    coord_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        campus_ids=[str(cid)],
        department_ids=[str(did)],
        membership_id=mid,
    )
    approver_perms = frozenset(
        {"researchops.projects.update", "researchops.projects.approve"}
    )
    actor = SimpleNamespace(id=mid, primary_campus_id=cid, primary_department_id=did)

    # 1. DRAFT -> PROPOSED consumes INNOVATION quota & bubbles QuotaExceededError
    rp_draft = _make_rp_stub(
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        status=ResearchProjectStatus.DRAFT,
        membership_id=mid,
    )
    with (
        _active_sub_ctx(),
        tenant_context(tid),
        patch(
            "apps.researchops.services.projects.require_active_membership",
            return_value=actor,
        ),
        patch(
            "apps.researchops.services.projects.get_project_for_scope",
            return_value=rp_draft,
        ),
        patch(
            "apps.researchops.services.projects.assert_research_project_quota",
            side_effect=QuotaExceededError("Innovation quota exhausted."),
        ) as m_quota,
    ):
        with pytest.raises(QuotaExceededError):
            transition_research_project_status(
                tenant_id=tid,
                project_id=rp_draft.id,
                to_status=ResearchProjectStatus.PROPOSED,
                scope=coord_scope,
                caller_permissions=approver_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        m_quota.assert_called_once_with(
            tenant_id=tid,
            project_type=ResearchProjectType.INNOVATION,
            target_status=ResearchProjectStatus.PROPOSED,
            requested_delta=1,
            lock_for_update=True,
        )

    # 2. DRAFT -> PROPOSED succeeds when Innovation quota has capacity
    hist_prop = ProjectStatusHistory(
        id=generate_uuid7(),
        tenant_id=tid,
        research_project_id=rp_draft.id,
        from_status=ResearchProjectStatus.DRAFT,
        to_status=ResearchProjectStatus.PROPOSED,
        changed_by_membership_id=mid,
    )
    with (
        _active_sub_ctx(),
        tenant_context(tid),
        patch(
            "apps.researchops.services.projects.require_active_membership",
            return_value=actor,
        ),
        patch(
            "apps.researchops.services.projects.get_project_for_scope",
            return_value=rp_draft,
        ),
        patch("apps.researchops.services.projects.ProjectStatusHistory") as mock_psh,
        patch(
            "apps.researchops.services.projects.assert_research_project_quota"
        ) as m_ok,
        patch("apps.researchops.services.projects.AuditService"),
        patch("apps.researchops.services.projects.OutboxService"),
        patch(
            "apps.researchops.services.projects.resolve_project_notification_recipients",
            return_value=[mid],
        ),
    ):
        mock_psh.objects.create.return_value = hist_prop
        res = transition_research_project_status(
            tenant_id=tid,
            project_id=rp_draft.id,
            to_status=ResearchProjectStatus.PROPOSED,
            scope=coord_scope,
            caller_permissions=approver_perms,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert res.project.status == ResearchProjectStatus.PROPOSED
        m_ok.assert_called_once()

    # 3. Slot release transitions (UNDER_REVIEW -> DRAFT / REJECTED,
    # IN_PROGRESS -> CANCELLED) skip quota consumption checks
    for from_st, release_to in (
        (ResearchProjectStatus.UNDER_REVIEW, ResearchProjectStatus.DRAFT),
        (ResearchProjectStatus.UNDER_REVIEW, ResearchProjectStatus.REJECTED),
        (ResearchProjectStatus.IN_PROGRESS, ResearchProjectStatus.CANCELLED),
    ):
        rp_rel = _make_rp_stub(
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            status=from_st,
            membership_id=mid,
        )
        hist_rel = ProjectStatusHistory(
            id=generate_uuid7(),
            tenant_id=tid,
            research_project_id=rp_rel.id,
            from_status=from_st,
            to_status=release_to,
            changed_by_membership_id=mid,
        )
        with (
            _active_sub_ctx(),
            tenant_context(tid),
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=actor,
            ),
            patch(
                "apps.researchops.services.projects.get_project_for_scope",
                return_value=rp_rel,
            ),
            patch(
                "apps.researchops.services.projects.ProjectStatusHistory"
            ) as mock_psh,
            patch(
                "apps.researchops.services.projects.assert_research_project_quota"
            ) as m_rel_q,
            patch("apps.researchops.services.projects.AuditService"),
            patch("apps.researchops.services.projects.OutboxService"),
            patch(
                "apps.researchops.services.projects.resolve_project_notification_recipients",
                return_value=[mid],
            ),
        ):
            mock_psh.objects.create.return_value = hist_rel
            rel_res = transition_research_project_status(
                tenant_id=tid,
                project_id=rp_rel.id,
                to_status=release_to,
                remarks="Releasing quota slot",
                scope=coord_scope,
                caller_permissions=approver_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert rel_res.project.status == release_to
            m_rel_q.assert_not_called()


def test_p72_stage2_sponsorship_adapter_and_labops_linkable_boundary() -> None:
    """Verify inline Sponsorship boundaries & LabOps linkable statuses stay strict."""
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    dept = SimpleNamespace(
        id=did,
        campus_id=cid,
        status=OrgUnitStatus.ACTIVE,
        campus=SimpleNamespace(status=OrgUnitStatus.ACTIVE),
    )
    dept_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        campus_ids=[str(cid)],
        department_ids=[str(did)],
        membership_id=mid,
    )
    sp_plus_approve = frozenset(
        {"industryops.sponsored_projects.manage", "researchops.projects.approve"}
    )

    # All 7 non-(DRAFT/PROPOSED) statuses rejected 400 even with .approve
    with (
        _active_sub_ctx(),
        tenant_context(tid),
        patch(
            "apps.researchops.services.projects.require_active_department",
            return_value=dept,
        ),
    ):
        for bad_status in (
            ResearchProjectStatus.UNDER_REVIEW,
            ResearchProjectStatus.APPROVED,
            ResearchProjectStatus.IN_PROGRESS,
            ResearchProjectStatus.ON_HOLD,
            ResearchProjectStatus.COMPLETED,
            ResearchProjectStatus.CANCELLED,
            ResearchProjectStatus.REJECTED,
        ):
            with pytest.raises(ValidationDomainError, match="DRAFT or PROPOSED"):
                create_project_for_sponsorship(
                    tenant_id=tid,
                    department_id=did,
                    project_code=f"SP-DENY-{bad_status[:4]}",
                    title="Disallowed Inline Target",
                    project_type=ResearchProjectType.INNOVATION,
                    initial_status=bad_status,
                    innovation=InnovationProjectInput(
                        problem_statement="Edge telemetry",
                        trl_level=3,
                        incubation_stage=IncubationStage.IDEATION,
                        target_sector="IoT",
                    ),
                    scope=dept_scope,
                    caller_permissions=sp_plus_approve,
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

    # OWNED_ONLY caller denied even for INNOVATION DRAFT/PROPOSED
    owned_scope = _make_scope(scope_level=ScopeLevel.OWNED_ONLY, membership_id=mid)
    with (
        _active_sub_ctx(),
        tenant_context(tid),
        pytest.raises(PermissionDeniedDomainError),
    ):
        create_project_for_sponsorship(
            tenant_id=tid,
            department_id=did,
            project_code="SP-OWN-DENY",
            title="Owned Only Denied",
            project_type=ResearchProjectType.INNOVATION,
            initial_status=ResearchProjectStatus.DRAFT,
            innovation=InnovationProjectInput(
                problem_statement="Edge telemetry",
                trl_level=3,
                incubation_stage=IncubationStage.IDEATION,
                target_sector="IoT",
            ),
            scope=owned_scope,
            caller_permissions=sp_plus_approve,
            actor_user_id=uid,
            actor_membership_id=mid,
        )

    # LabOps booking linkability rejects DRAFT/PROPOSED/UNDER_REVIEW/terminal statuses
    # and allows only APPROVED/IN_PROGRESS/ON_HOLD across INNOVATION too
    for dis_st in (
        ResearchProjectStatus.DRAFT,
        ResearchProjectStatus.PROPOSED,
        ResearchProjectStatus.UNDER_REVIEW,
        ResearchProjectStatus.COMPLETED,
        ResearchProjectStatus.CANCELLED,
        ResearchProjectStatus.REJECTED,
    ):
        rp_bad = _make_rp_stub(
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            project_type=ResearchProjectType.INNOVATION,
            status=dis_st,
            membership_id=mid,
        )
        with (
            _active_sub_ctx(),
            tenant_context(tid),
            patch("apps.researchops.selectors.ResearchProject") as mock_rp_cls,
        ):
            mock_rp_cls.objects.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = rp_bad  # noqa: E501
            with pytest.raises(ValidationDomainError):
                require_linkable_research_project(
                    tenant_id=tid,
                    project_id=rp_bad.id,
                )

    for ok_st in (
        ResearchProjectStatus.APPROVED,
        ResearchProjectStatus.IN_PROGRESS,
        ResearchProjectStatus.ON_HOLD,
    ):
        rp_ok = _make_rp_stub(
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            project_type=ResearchProjectType.INNOVATION,
            status=ok_st,
            membership_id=mid,
        )
        with (
            _active_sub_ctx(),
            tenant_context(tid),
            patch("apps.researchops.selectors.ResearchProject") as mock_rp_cls,
        ):
            mock_rp_cls.objects.for_tenant.return_value.filter.return_value.only.return_value.first.return_value = rp_ok  # noqa: E501
            summary = require_linkable_research_project(
                tenant_id=tid,
                project_id=rp_ok.id,
            )
            assert isinstance(summary, ResearchProjectSummary)
            assert summary.project_type == ResearchProjectType.INNOVATION
            assert summary.status == ok_st

    # Preserved governance locks: GOV-024 fail-closed & GOV-015 disabled
    assert settings.LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS is False
    with pytest.raises(IndustryOpsGovernanceBlockerError) as gov_exc:
        assert_gov024_internship_onboarding_cleared(
            operation_label="Student nomination"
        )
    assert gov_exc.value.error_code == "GOVERNANCE_POLICY_PENDING"
    assert SubscriptionStatus.ACTIVE == "ACTIVE"
