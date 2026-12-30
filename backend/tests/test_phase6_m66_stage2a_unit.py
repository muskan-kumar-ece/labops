"""M6.6 Stage 2A offline unit, RBAC, scope, contract & API tests."""

from __future__ import annotations

import uuid
from contextlib import ExitStack
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import yaml
from django.conf import settings
from django.urls import resolve
from rest_framework.test import APIRequestFactory

from apps.accounts.models import UserStatus
from apps.core.exceptions import (
    IdempotencyKeyMismatchError,
    LabOpsAPIError,
    PermissionDeniedDomainError,
    QuotaExceededError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.quotas import SubscriptionAccessState
from apps.core.tenancy import tenant_context
from apps.documents.models import FileRecord, FileScanStatus, FileUploadStatus
from apps.documents.services import (
    DocumentAuthorizationContext,
    confirm_uploaded_document,
    create_download_url,
)
from apps.industryops.enums import (
    CompanyStatus,
    MouStatus,
    SponsoredProjectStatus,
)
from apps.industryops.exceptions import InvalidStateTransitionError
from apps.industryops.models import (
    Company,
    IndustryDocument,
    MouAgreement,
    SponsoredProject,
)
from apps.industryops.selectors import (
    enrich_sponsorable_research_project_options,
    enrich_sponsored_projects,
    list_sponsorable_research_project_options_queryset,
    list_sponsored_projects_queryset,
)
from apps.industryops.serializers import (
    SponsoredProjectCreateSerializer,
    SponsoredProjectUpdateSerializer,
)
from apps.industryops.services import (
    SPONSORED_PROJECT_MANAGE_PERMISSIONS,
    create_sponsored_project,
    sponsored_project_cancelled_idempotency_key,
    sponsored_project_completed_idempotency_key,
    sponsored_project_created_idempotency_key,
    update_sponsored_project,
)
from apps.industryops.views import (
    SponsorableResearchProjectOptionListView,
    SponsoredProjectDetailView,
    SponsoredProjectListCreateView,
    SponsoredProjectSowConfirmView,
    SponsoredProjectSowUploadUrlView,
)
from apps.notifications.services import handle_outbox_event_for_notifications
from apps.organizations.models import MembershipStatus, OrgUnitStatus, ScopeLevel
from apps.outbox.models import OutboxEvent
from apps.permissions.evaluator import ScopeResolver
from apps.permissions.role_services import DEFAULT_ROLE_DEFINITIONS
from apps.researchops.enums import (
    IncubationStage,
    ResearchProjectStatus,
    ResearchProjectType,
)
from apps.researchops.exceptions import (
    InvalidStateTransitionError as ResearchOpsInvalidStateTransitionError,
)
from apps.researchops.models import InnovationProject, ResearchProject
from apps.researchops.selectors import (
    SPONSORABLE_ACTIVE_RESEARCH_PROJECT_STATUSES,
    SPONSORABLE_BACKFILL_RESEARCH_PROJECT_STATUSES,
    ResearchProjectSummary,
    list_sponsorable_research_projects_queryset,
    require_sponsorable_research_project,
)
from apps.researchops.services import (
    InnovationProjectInput,
    create_project_for_sponsorship,
)
from apps.researchops.views import ResearchProjectListCreateView
from apps.subscriptions.models import SubscriptionStatus
from config.urls import urlpatterns as _urls  # noqa: F401
from tests.test_phase6_m62_unit import (
    _bind_request,
    _make_fake_qs,
    _make_scope,
    _offline_dispatch,
    generate_uuid7,
)


def _dispatch_view(
    view_cls: Any,
    req: Any,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    scope: ScopeResolver,
    perms: frozenset[str],
    **kwargs: Any,
) -> Any:
    active_sub = SubscriptionAccessState(
        status=SubscriptionStatus.ACTIVE, is_write_restricted=False
    )
    with _offline_dispatch(tenant_id=tenant_id, perms=perms, sub_state=active_sub):
        return view_cls.as_view()(
            _bind_request(req, tenant_id=tenant_id, user_id=user_id, scope=scope),
            **kwargs,
        )


def _mk_rp(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID,
    department_id: uuid.UUID,
    status: str = ResearchProjectStatus.DRAFT,
    project_type: str = ResearchProjectType.FACULTY_RESEARCH,
    code: str = "RP-2026-01",
    title: str = "Smart Grid Lab",
) -> ResearchProject:
    return ResearchProject(
        id=generate_uuid7(),
        tenant_id=tenant_id,
        campus_id=campus_id,
        department_id=department_id,
        project_code=code,
        title=title,
        project_type=project_type,
        status=status,
        created_by_membership_id=generate_uuid7(),
    )


def _mk_sp(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    campus_id: uuid.UUID | None,
    department_id: uuid.UUID | None,
    research_project_id: uuid.UUID | None = None,
    mou_id: uuid.UUID | None = None,
    status: str = SponsoredProjectStatus.PROPOSED,
    amount: int = 250_000,
    managed_by: uuid.UUID | None = None,
) -> SponsoredProject:
    now = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
    sp = SponsoredProject(
        id=generate_uuid7(),
        tenant_id=tenant_id,
        company_id=company_id,
        mou_id=mou_id,
        research_project_id=research_project_id or generate_uuid7(),
        campus_id=campus_id,
        department_id=department_id,
        title="Sponsored Sensor Testbed",
        sponsorship_amount_paise=amount,
        status=status,
        managed_by_membership_id=managed_by or generate_uuid7(),
    )
    sp.created_at = now
    sp.updated_at = now
    return sp


def _patch_pg_env(stack: ExitStack) -> None:
    stack.enter_context(patch("apps.core.tenancy.connection", MagicMock()))
    stack.enter_context(patch("apps.core.tenancy.transaction.atomic"))


# ---------------------------------------------------------------------------
# 1. Routes, OpenAPI Sync & Zero Permission Catalog / Deletion Regression
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_m66_stage2a_routes_openapi_and_governance_invariants() -> None:
    """Verify Stage 2A routes, committed OpenAPI sync, 405 DELETE, and GOV-015."""
    sp_id = generate_uuid7()
    expected = {
        "/api/v1/industryops/sponsored-projects/": SponsoredProjectListCreateView,
        f"/api/v1/industryops/sponsored-projects/{sp_id}/": SponsoredProjectDetailView,
        "/api/v1/industryops/research-projects/options/": (
            SponsorableResearchProjectOptionListView
        ),
    }
    for path, view_cls in expected.items():
        assert getattr(resolve(path).func, "view_class", None) is view_cls

    # Governance invariants: GOV-015 disabled, zero new permission codes added
    assert getattr(settings, "LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS", False) is False
    all_codes = {c for role in DEFAULT_ROLE_DEFINITIONS for c in role.permission_codes}
    assert "industryops.sponsored_projects.manage" in all_codes
    assert "industryops.sponsored_projects.view" not in all_codes
    assert "collaboration_outcomes.view" not in all_codes

    # OpenAPI v1 YAML sync verification
    spec = yaml.safe_load(
        (Path(settings.BASE_DIR) / "schema" / "openapi-v1.yaml").read_text(
            encoding="utf-8"
        )
    )
    paths = spec["paths"]
    for req_path in (
        "/api/v1/industryops/sponsored-projects/",
        "/api/v1/industryops/sponsored-projects/{sponsored_project_id}/",
        "/api/v1/industryops/research-projects/options/",
    ):
        assert req_path in paths
        assert "delete" not in paths[req_path]

    post_op = paths["/api/v1/industryops/sponsored-projects/"]["post"]
    post_headers = {p["name"]: p for p in post_op.get("parameters", [])}
    assert "Idempotency-Key" in post_headers
    assert post_headers["Idempotency-Key"]["required"] is True

    # AUD-M66S1-04: optional Idempotency-Key documented on dedicated SOW routes
    for sow_mut in (
        "/api/v1/industryops/sponsored-projects/{sponsored_project_id}/sow/upload-url/",
        "/api/v1/industryops/sponsored-projects/{sponsored_project_id}/sow/confirm/",
    ):
        headers = {p["name"]: p for p in paths[sow_mut]["post"].get("parameters", [])}
        assert "Idempotency-Key" in headers
        assert bool(headers["Idempotency-Key"].get("required", False)) is False

    opt_props = spec["components"]["schemas"]["SponsorableResearchProjectOption"][
        "properties"
    ]
    for pii_field in ("email", "phone", "roll_number", "student_profile_id"):
        assert pii_field not in opt_props
    assert "sponsorship_amount_paise" not in opt_props


# ---------------------------------------------------------------------------
# 2. M6-PO-10-A1 / A2 / A4 RBAC & Bounded ResearchOps Adapter Matrix
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_m66_stage2a_rbac_15_role_matrix_and_deny_overrides() -> None:
    """Enforce .sponsored_projects.manage exclusivity across all 15 roles & DENY."""
    tid, uid, mid = generate_uuid7(), generate_uuid7(), generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()
    factory = APIRequestFactory()
    tenant_scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid
    )
    owned_scope = _make_scope(
        scope_level=ScopeLevel.OWNED_ONLY,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=(str(c1),),
        department_ids=(str(d1),),
    )

    allowed_slugs = {
        "institution_owner",
        "institution_admin",
        "university_admin",
        "campus_admin",
        "industry_relations_officer",
    }
    for role in DEFAULT_ROLE_DEFINITIONS:
        perms = frozenset(role.permission_codes)
        is_allowed = "industryops.sponsored_projects.manage" in perms
        assert is_allowed is (role.slug in allowed_slugs)

        if not is_allowed:
            req_list = factory.get("/api/v1/industryops/sponsored-projects/")
            res_list = _dispatch_view(
                SponsoredProjectListCreateView,
                req_list,
                tenant_id=tid,
                user_id=uid,
                scope=tenant_scope,
                perms=perms,
            )
            assert res_list.status_code == 403, f"Expected 403 for {role.slug}"

            req_opt = factory.get("/api/v1/industryops/research-projects/options/")
            res_opt = _dispatch_view(
                SponsorableResearchProjectOptionListView,
                req_opt,
                tenant_id=tid,
                user_id=uid,
                scope=tenant_scope,
                perms=perms,
            )
            assert res_opt.status_code == 403, f"Expected 403 opt for {role.slug}"

    # OWNED_ONLY caller EVEN WITH industryops.sponsored_projects.manage gets 403
    req_owned_list = factory.get("/api/v1/industryops/sponsored-projects/")
    res_owned_list = _dispatch_view(
        SponsoredProjectListCreateView,
        req_owned_list,
        tenant_id=tid,
        user_id=uid,
        scope=owned_scope,
        perms=frozenset(SPONSORED_PROJECT_MANAGE_PERMISSIONS),
    )
    assert res_owned_list.status_code == 403

    req_owned_opt = factory.get("/api/v1/industryops/research-projects/options/")
    res_owned_opt = _dispatch_view(
        SponsorableResearchProjectOptionListView,
        req_owned_opt,
        tenant_id=tid,
        user_id=uid,
        scope=owned_scope,
        perms=frozenset(SPONSORED_PROJECT_MANAGE_PERMISSIONS),
    )
    assert res_owned_opt.status_code == 403

    # DELETE rejected with 405 on list, detail, and options
    res_del_list = _dispatch_view(
        SponsoredProjectListCreateView,
        factory.delete("/api/v1/industryops/sponsored-projects/"),
        tenant_id=tid,
        user_id=uid,
        scope=tenant_scope,
        perms=frozenset(SPONSORED_PROJECT_MANAGE_PERMISSIONS),
    )
    assert res_del_list.status_code == 405

    res_del_detail = _dispatch_view(
        SponsoredProjectDetailView,
        factory.delete(f"/api/v1/industryops/sponsored-projects/{generate_uuid7()}/"),
        tenant_id=tid,
        user_id=uid,
        scope=tenant_scope,
        perms=frozenset(SPONSORED_PROJECT_MANAGE_PERMISSIONS),
        sponsored_project_id=generate_uuid7(),
    )
    assert res_del_detail.status_code == 405

    # IRO role lacks researchops.projects.create -> /researchops/projects/ POST 403
    iro_role = next(
        r for r in DEFAULT_ROLE_DEFINITIONS if r.slug == "industry_relations_officer"
    )
    iro_perms = frozenset(iro_role.permission_codes)
    assert "researchops.projects.create" not in iro_perms
    req_rp_post = factory.post(
        "/api/v1/researchops/projects/", {"title": "Direct Bypass"}, format="json"
    )
    res_rp_post = _dispatch_view(
        ResearchProjectListCreateView,
        req_rp_post,
        tenant_id=tid,
        user_id=uid,
        scope=tenant_scope,
        perms=iro_perms,
    )
    assert res_rp_post.status_code == 403


@pytest.mark.unit
def test_m66_stage2a_bounded_researchops_adapter_a1_and_c1b() -> None:
    """Test create_project_for_sponsorship() RBAC, scope, types, DRAFT/GOV-004."""
    tid, uid, mid = generate_uuid7(), generate_uuid7(), generate_uuid7()
    pi_id = generate_uuid7()
    c1, c2 = generate_uuid7(), generate_uuid7()
    d1, d2 = generate_uuid7(), generate_uuid7()
    sp_only = frozenset({"industryops.sponsored_projects.manage"})
    camp_scope = _make_scope(
        scope_level=ScopeLevel.CAMPUS,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=(str(c1),),
    )
    dept_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=(str(c1),),
        department_ids=(str(d1),),
    )
    owned_scope = _make_scope(
        scope_level=ScopeLevel.OWNED_ONLY,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=(str(c1),),
        department_ids=(str(d1),),
    )

    depts = {
        d1: SimpleNamespace(
            id=d1,
            tenant_id=tid,
            campus_id=c1,
            status=OrgUnitStatus.ACTIVE,
            code="D1",
            name="CSE",
        ),
        d2: SimpleNamespace(
            id=d2,
            tenant_id=tid,
            campus_id=c2,
            status=OrgUnitStatus.ACTIVE,
            code="D2",
            name="ECE",
        ),
    }
    campuses = {
        c1: SimpleNamespace(id=c1, status=OrgUnitStatus.ACTIVE),
        c2: SimpleNamespace(id=c2, status=OrgUnitStatus.ACTIVE),
    }
    active_members = {
        mid: SimpleNamespace(
            id=mid,
            tenant_id=tid,
            status=MembershipStatus.ACTIVE,
            user=SimpleNamespace(status=UserStatus.ACTIVE),
        ),
        pi_id: SimpleNamespace(
            id=pi_id,
            tenant_id=tid,
            status=MembershipStatus.ACTIVE,
            user=SimpleNamespace(status=UserStatus.ACTIVE),
        ),
    }

    with ExitStack() as stack:
        _patch_pg_env(stack)
        stack.enter_context(tenant_context(tid))
        stack.enter_context(
            patch("apps.researchops.services.projects.transaction.atomic")
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.projects.require_writable_subscription",
                return_value=None,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.projects.require_active_membership",
                side_effect=lambda **kw: active_members[kw["membership_id"]],
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.projects.require_active_department",
                side_effect=lambda **kw: depts[kw["department_id"]],
            )
        )
        mock_quota = stack.enter_context(
            patch("apps.researchops.services.projects.assert_research_project_quota")
        )
        mock_rp_mgr = stack.enter_context(
            patch("apps.researchops.services.projects.ResearchProject.objects")
        )
        (
            mock_rp_mgr.for_tenant.return_value.select_for_update.return_value.filter.return_value.exists.return_value
        ) = False
        stack.enter_context(
            patch.object(ResearchProject, "clean_fields", return_value=None)
        )
        stack.enter_context(patch.object(ResearchProject, "clean", return_value=None))
        stack.enter_context(patch.object(ResearchProject, "save", return_value=None))
        stack.enter_context(
            patch.object(InnovationProject, "clean_fields", return_value=None)
        )
        stack.enter_context(patch.object(InnovationProject, "clean", return_value=None))
        stack.enter_context(patch.object(InnovationProject, "save", return_value=None))
        stack.enter_context(
            patch("apps.researchops.services.projects.append_initial_project_history")
        )
        stack.enter_context(
            patch("apps.researchops.services.projects.AuditService.log_tenant_event")
        )
        mock_outbox = stack.enter_context(
            patch("apps.researchops.services.projects.OutboxService.publish")
        )

        # Missing permission -> 403
        with pytest.raises(PermissionDeniedDomainError):
            create_project_for_sponsorship(
                tenant_id=tid,
                department_id=d1,
                project_code="SP-001",
                title="Test",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=pi_id,
                initial_status=ResearchProjectStatus.DRAFT,
                scope=camp_scope,
                caller_permissions=frozenset({"researchops.projects.create"}),
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # OWNED_ONLY -> 403
        with pytest.raises(PermissionDeniedDomainError, match="OWNED_ONLY"):
            create_project_for_sponsorship(
                tenant_id=tid,
                department_id=d1,
                project_code="SP-001",
                title="Test",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=pi_id,
                initial_status=ResearchProjectStatus.DRAFT,
                scope=owned_scope,
                caller_permissions=sp_only,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Scope escape (CAMPUS c1 caller creating in d2 on c2) -> 403
        with pytest.raises(PermissionDeniedDomainError):
            create_project_for_sponsorship(
                tenant_id=tid,
                department_id=d2,
                project_code="SP-002",
                title="Escape",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                initial_status=ResearchProjectStatus.DRAFT,
                scope=camp_scope,
                caller_permissions=sp_only,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Mandatory boundary: disallowed initial_status values rejected 400
        # across all 3 project types EVEN when caller holds .approve
        for bad_pt, bad_pi in (
            (ResearchProjectType.INNOVATION, None),
            (ResearchProjectType.FACULTY_RESEARCH, pi_id),
            (ResearchProjectType.STUDENT_PROJECT, None),
        ):
            for bad_st in (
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
                        department_id=d1,
                        project_code=f"SP-BAD-{bad_st}",
                        title="Bypass Status",
                        project_type=bad_pt,
                        principal_investigator_id=bad_pi,
                        initial_status=bad_st,
                        innovation=(
                            InnovationProjectInput(
                                problem_statement="Grid fault telemetry",
                                trl_level=4,
                                incubation_stage=IncubationStage.PROTOTYPING,
                                target_sector="Energy",
                            )
                            if bad_pt == ResearchProjectType.INNOVATION
                            else None
                        ),
                        scope=dept_scope,
                        caller_permissions=sp_only | {"researchops.projects.approve"},
                        actor_user_id=uid,
                        actor_membership_id=mid,
                    )
        mock_quota.assert_not_called()
        mock_outbox.assert_not_called()

        # GOV-004 P7.2 Stage 2: INNOVATION in PROPOSED enforces max_innovation_projects
        inn_prop_summary = create_project_for_sponsorship(
            tenant_id=tid,
            department_id=d1,
            project_code="SP-004",
            title="IoT Edge Prototype Proposed",
            project_type=ResearchProjectType.INNOVATION,
            initial_status=ResearchProjectStatus.PROPOSED,
            innovation=InnovationProjectInput(
                problem_statement="Grid fault telemetry",
                trl_level=4,
                incubation_stage=IncubationStage.PROTOTYPING,
                target_sector="Energy",
            ),
            scope=dept_scope,
            caller_permissions=sp_only,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert inn_prop_summary.project_type == ResearchProjectType.INNOVATION
        assert inn_prop_summary.status == ResearchProjectStatus.PROPOSED
        assert (
            mock_quota.call_args.kwargs["project_type"]
            == ResearchProjectType.INNOVATION
        )
        assert (
            mock_quota.call_args.kwargs["target_status"]
            == ResearchProjectStatus.PROPOSED
        )
        assert mock_outbox.call_args.kwargs["data"]["recipient_membership_ids"] == []
        mock_quota.reset_mock()

        # Quota failure on PROPOSED INNOVATION bubbles QuotaExceededError without save
        mock_quota.side_effect = QuotaExceededError("Innovation quota exhausted.")
        with pytest.raises(QuotaExceededError):
            create_project_for_sponsorship(
                tenant_id=tid,
                department_id=d1,
                project_code="SP-004B",
                title="Quota Fail Innovation",
                project_type=ResearchProjectType.INNOVATION,
                initial_status=ResearchProjectStatus.PROPOSED,
                innovation=InnovationProjectInput(
                    problem_statement="Grid fault telemetry",
                    trl_level=4,
                    incubation_stage=IncubationStage.PROTOTYPING,
                    target_sector="Energy",
                ),
                scope=dept_scope,
                caller_permissions=sp_only,
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        mock_quota.side_effect = None
        mock_quota.reset_mock()

        # Valid INNOVATION in DRAFT succeeds without consuming GOV-004 quota
        inn_summary = create_project_for_sponsorship(
            tenant_id=tid,
            department_id=d1,
            project_code="SP-005",
            title="IoT Edge Prototype",
            project_type=ResearchProjectType.INNOVATION,
            initial_status=ResearchProjectStatus.DRAFT,
            innovation=InnovationProjectInput(
                problem_statement="Grid fault telemetry",
                trl_level=4,
                incubation_stage=IncubationStage.PROTOTYPING,
                target_sector="Energy",
            ),
            scope=dept_scope,
            caller_permissions=sp_only,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert isinstance(inn_summary, ResearchProjectSummary)
        assert inn_summary.project_type == ResearchProjectType.INNOVATION
        assert inn_summary.status == ResearchProjectStatus.DRAFT
        assert inn_summary.campus_id == c1
        assert inn_summary.department_id == d1
        mock_quota.assert_not_called()
        assert mock_outbox.call_args.kwargs["data"]["recipient_membership_ids"] == []

        # FACULTY_RESEARCH in PROPOSED checks max_research_projects quota
        fac_summary = create_project_for_sponsorship(
            tenant_id=tid,
            department_id=d1,
            project_code="SP-006",
            title="HV Lab Grant",
            project_type=ResearchProjectType.FACULTY_RESEARCH,
            principal_investigator_id=pi_id,
            initial_status=ResearchProjectStatus.PROPOSED,
            scope=dept_scope,
            caller_permissions=sp_only,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert fac_summary.status == ResearchProjectStatus.PROPOSED
        assert mock_quota.call_args.kwargs["project_type"] == (
            ResearchProjectType.FACULTY_RESEARCH
        )
        assert mock_outbox.call_args.kwargs["data"]["recipient_membership_ids"] == []

        # STUDENT_PROJECT in PROPOSED allows optional PI & checks max_student_projects
        stu_summary = create_project_for_sponsorship(
            tenant_id=tid,
            department_id=d1,
            project_code="SP-007",
            title="Capstone EV Telemetry",
            project_type=ResearchProjectType.STUDENT_PROJECT,
            principal_investigator_id=None,
            initial_status=ResearchProjectStatus.PROPOSED,
            scope=dept_scope,
            caller_permissions=sp_only,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert stu_summary.project_type == ResearchProjectType.STUDENT_PROJECT
        assert mock_quota.call_args.kwargs["project_type"] == (
            ResearchProjectType.STUDENT_PROJECT
        )
        _ = campuses


# ---------------------------------------------------------------------------
# 3. C2-B Sponsorable Selector & ResearchProject Options API
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_m66_stage2a_sponsorable_selector_and_options_api() -> None:
    """Verify sponsorable statuses, COMPLETED backfill gating, scope & 0 PII."""
    tid, uid, mid = generate_uuid7(), generate_uuid7(), generate_uuid7()
    c1, c2 = generate_uuid7(), generate_uuid7()
    d1, d2 = generate_uuid7(), generate_uuid7()
    sp_perms = frozenset(SPONSORED_PROJECT_MANAGE_PERMISSIONS)
    camp_scope = _make_scope(
        scope_level=ScopeLevel.CAMPUS,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=(str(c1),),
    )
    owned_scope = _make_scope(
        scope_level=ScopeLevel.OWNED_ONLY,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=(str(c1),),
        department_ids=(str(d1),),
    )

    rp_draft = _mk_rp(tenant_id=tid, campus_id=c1, department_id=d1, code="RP-1")
    rp_done = _mk_rp(
        tenant_id=tid,
        campus_id=c1,
        department_id=d1,
        status=ResearchProjectStatus.COMPLETED,
        code="RP-2",
    )
    rp_cancel = _mk_rp(
        tenant_id=tid,
        campus_id=c1,
        department_id=d1,
        status=ResearchProjectStatus.CANCELLED,
        code="RP-3",
    )
    rp_reject = _mk_rp(
        tenant_id=tid,
        campus_id=c1,
        department_id=d1,
        status=ResearchProjectStatus.REJECTED,
        code="RP-4",
    )
    rp_other = _mk_rp(tenant_id=tid, campus_id=c2, department_id=d2, code="RP-5")

    with ExitStack() as stack:
        _patch_pg_env(stack)
        stack.enter_context(tenant_context(tid))

        # Status lists preserve exact M6-PO-10-C2-B rules
        assert ResearchProjectStatus.CANCELLED not in (
            SPONSORABLE_BACKFILL_RESEARCH_PROJECT_STATUSES
        )
        assert ResearchProjectStatus.REJECTED not in (
            SPONSORABLE_BACKFILL_RESEARCH_PROJECT_STATUSES
        )
        assert ResearchProjectStatus.COMPLETED not in (
            SPONSORABLE_ACTIVE_RESEARCH_PROJECT_STATUSES
        )
        assert ResearchProjectStatus.COMPLETED in (
            SPONSORABLE_BACKFILL_RESEARCH_PROJECT_STATUSES
        )

        # OWNED_ONLY blocked fail-closed in selector
        with pytest.raises(PermissionDeniedDomainError, match="OWNED_ONLY"):
            list_sponsorable_research_projects_queryset(
                tenant_id=tid, scope=owned_scope
            )

        # Cancelled & rejected rejected with 409 INVALID_STATE_TRANSITION on link
        mock_rp_mgr = stack.enter_context(
            patch("apps.researchops.selectors.ResearchProject.objects")
        )
        filter_mock = mock_rp_mgr.for_tenant.return_value.filter.return_value
        for bad_rp in (rp_cancel, rp_reject):
            filter_mock.only.return_value.first.return_value = bad_rp
            with pytest.raises(ResearchOpsInvalidStateTransitionError):
                require_sponsorable_research_project(
                    tenant_id=tid,
                    project_id=bad_rp.id,
                    scope=camp_scope,
                    allow_completed=True,
                )

        # COMPLETED rejected with 409 when allow_completed=False, allowed when True
        filter_mock.only.return_value.first.return_value = rp_done
        with pytest.raises(ResearchOpsInvalidStateTransitionError):
            require_sponsorable_research_project(
                tenant_id=tid,
                project_id=rp_done.id,
                scope=camp_scope,
                allow_completed=False,
            )
        summary_done = require_sponsorable_research_project(
            tenant_id=tid, project_id=rp_done.id, scope=camp_scope, allow_completed=True
        )
        assert summary_done.id == rp_done.id

        # Out-of-scope project raises 403
        filter_mock.only.return_value.first.return_value = rp_other
        with pytest.raises(PermissionDeniedDomainError):
            require_sponsorable_research_project(
                tenant_id=tid, project_id=rp_other.id, scope=camp_scope
            )

        # Missing project raises 404
        filter_mock.only.return_value.first.return_value = None
        with pytest.raises(ResourceNotFoundDomainError):
            require_sponsorable_research_project(
                tenant_id=tid, project_id=generate_uuid7(), scope=camp_scope
            )

    # Options view: invalid target_status / extra query param -> 400; 200 zero PII
    factory = APIRequestFactory()
    with (
        patch(
            "apps.industryops.views.list_sponsorable_research_project_options_queryset"
        ) as mock_opt_qs,
        patch(
            "apps.industryops.views.enrich_sponsorable_research_project_options"
        ) as mock_enrich_opt,
    ):
        mock_opt_qs.return_value = [rp_draft]
        mock_enrich_opt.return_value = enrich_payload = [
            {
                "id": rp_draft.id,
                "project_code": rp_draft.project_code,
                "title": rp_draft.title,
                "project_type": rp_draft.project_type,
                "status": rp_draft.status,
                "campus_id": rp_draft.campus_id,
                "campus_name": "Campus 1",
                "department_id": rp_draft.department_id,
                "department_name": "CSE",
                "start_date": None,
                "expected_end_date": None,
            }
        ]
        res_ok = _dispatch_view(
            SponsorableResearchProjectOptionListView,
            factory.get("/api/v1/industryops/research-projects/options/"),
            tenant_id=tid,
            user_id=uid,
            scope=camp_scope,
            perms=sp_perms,
        )
        assert res_ok.status_code == 200
        assert len(res_ok.data["results"]) == len(enrich_payload)
        assert "sponsorship_amount_paise" not in res_ok.data["results"][0]

        res_bad_opt_q = _dispatch_view(
            SponsorableResearchProjectOptionListView,
            factory.get("/api/v1/industryops/research-projects/options/?foo=bar"),
            tenant_id=tid,
            user_id=uid,
            scope=camp_scope,
            perms=sp_perms,
        )
        assert res_bad_opt_q.status_code == 400
        assert "Unsupported query" in str(res_bad_opt_q.data)

        with ExitStack() as s2:
            _patch_pg_env(s2)
            s2.enter_context(tenant_context(tid))
            with pytest.raises(ValidationDomainError, match="target_status"):
                list_sponsorable_research_project_options_queryset(
                    tenant_id=tid,
                    scope=camp_scope,
                    caller_permissions=sp_perms,
                    target_status="CANCELLED",
                )

    with ExitStack() as s3:
        _patch_pg_env(s3)
        s3.enter_context(tenant_context(tid))
        mock_camp = s3.enter_context(patch("apps.industryops.selectors.Campus.objects"))
        mock_dept = s3.enter_context(
            patch("apps.industryops.selectors.Department.objects")
        )
        camp_qs = mock_camp.for_tenant.return_value.filter.return_value
        camp_qs.values_list.return_value = [(c1, "Main Campus")]
        dept_qs = mock_dept.for_tenant.return_value.filter.return_value
        dept_qs.values_list.return_value = [(d1, "Computer Science")]
        enriched_opts = enrich_sponsorable_research_project_options(
            tenant_id=tid, rows=[rp_draft]
        )
        assert enriched_opts == [
            {
                "id": rp_draft.id,
                "project_code": "RP-1",
                "title": "Smart Grid Lab",
                "project_type": ResearchProjectType.FACULTY_RESEARCH,
                "status": ResearchProjectStatus.DRAFT,
                "campus_id": c1,
                "campus_name": "Main Campus",
                "department_id": d1,
                "department_name": "Computer Science",
                "start_date": None,
                "expected_end_date": None,
            }
        ]


# ---------------------------------------------------------------------------
# 4. Serializers, Mandatory Idempotency-Key & Validation Boundaries
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_m66_stage2a_serializer_and_idempotency_validation() -> None:
    """Reject <=0/bool/float/string paise, XOR violations, PII & bad Idempotency-Key."""
    cid, rpid, dept_id = generate_uuid7(), generate_uuid7(), generate_uuid7()

    # Negative, zero, bool, float, and string sponsorship_amount_paise -> 400
    for bad_amt in (0, -500, True, False, 100.5, "1000"):
        ser = SponsoredProjectCreateSerializer(
            data={
                "company_id": str(cid),
                "title": "Bad Amount",
                "sponsorship_amount_paise": bad_amt,
                "research_project_id": str(rpid),
            }
        )
        assert not ser.is_valid(), f"Expected invalid for {bad_amt!r}"

    # XOR both or neither -> invalid
    ser_both = SponsoredProjectCreateSerializer(
        data={
            "company_id": str(cid),
            "title": "Both",
            "sponsorship_amount_paise": 1000,
            "research_project_id": str(rpid),
            "create_research_project": {
                "department_id": str(dept_id),
                "project_code": "P-1",
                "title": "New RP",
                "project_type": ResearchProjectType.STUDENT_PROJECT,
            },
        }
    )
    assert not ser_both.is_valid()
    ser_neither = SponsoredProjectCreateSerializer(
        data={
            "company_id": str(cid),
            "title": "Neither",
            "sponsorship_amount_paise": 1000,
        }
    )
    assert not ser_neither.is_valid()

    # CANCELLED on create invalid; direct COMPLETED without end_date invalid
    ser_cancel = SponsoredProjectCreateSerializer(
        data={
            "company_id": str(cid),
            "title": "Cancel Create",
            "sponsorship_amount_paise": 1000,
            "status": SponsoredProjectStatus.CANCELLED,
            "research_project_id": str(rpid),
        }
    )
    assert not ser_cancel.is_valid()
    ser_comp = SponsoredProjectCreateSerializer(
        data={
            "company_id": str(cid),
            "title": "Comp No End",
            "sponsorship_amount_paise": 1000,
            "status": SponsoredProjectStatus.COMPLETED,
            "research_project_id": str(rpid),
        }
    )
    assert not ser_comp.is_valid()

    # Disallowed inline initial_status values rejected cleanly by serializer
    for bad_init_st in (
        ResearchProjectStatus.UNDER_REVIEW,
        ResearchProjectStatus.APPROVED,
        ResearchProjectStatus.IN_PROGRESS,
        ResearchProjectStatus.ON_HOLD,
        ResearchProjectStatus.COMPLETED,
        ResearchProjectStatus.CANCELLED,
        ResearchProjectStatus.REJECTED,
    ):
        ser_bad_inline = SponsoredProjectCreateSerializer(
            data={
                "company_id": str(cid),
                "title": f"Disallowed Inline {bad_init_st}",
                "sponsorship_amount_paise": 1000,
                "create_research_project": {
                    "department_id": str(dept_id),
                    "project_code": f"INN-{bad_init_st}",
                    "title": "Inn Bad Status",
                    "project_type": ResearchProjectType.INNOVATION,
                    "initial_status": bad_init_st,
                    "innovation": {
                        "problem_statement": "Sensor fusion",
                        "trl_level": 3,
                        "incubation_stage": IncubationStage.IDEATION,
                        "target_sector": "AgriTech",
                    },
                },
            }
        )
        assert not ser_bad_inline.is_valid()

    # INNOVATION requires innovation block; FACULTY_RESEARCH requires PI
    ser_inn_missing = SponsoredProjectCreateSerializer(
        data={
            "company_id": str(cid),
            "title": "Inn Missing",
            "sponsorship_amount_paise": 1000,
            "create_research_project": {
                "department_id": str(dept_id),
                "project_code": "INN-1",
                "title": "Inn",
                "project_type": ResearchProjectType.INNOVATION,
                "initial_status": ResearchProjectStatus.DRAFT,
            },
        }
    )
    assert not ser_inn_missing.is_valid()

    ser_fac_no_pi = SponsoredProjectCreateSerializer(
        data={
            "company_id": str(cid),
            "title": "Fac Missing PI",
            "sponsorship_amount_paise": 1000,
            "create_research_project": {
                "department_id": str(dept_id),
                "project_code": "FAC-1",
                "title": "Fac",
                "project_type": ResearchProjectType.FACULTY_RESEARCH,
            },
        }
    )
    assert not ser_fac_no_pi.is_valid()

    # GOV-024 prohibited fields rejected
    for pii_key in ("email", "phone", "dob", "minor_consent"):
        ser_pii = SponsoredProjectCreateSerializer(
            data={
                "company_id": str(cid),
                "title": "PII Rejected",
                "sponsorship_amount_paise": 1000,
                "research_project_id": str(rpid),
                pii_key: "bad@example.com",
            }
        )
        assert not ser_pii.is_valid()

    ser_upd_bad = SponsoredProjectUpdateSerializer(
        data={"sponsorship_amount_paise": True}
    )
    assert not ser_upd_bad.is_valid()

    # View mandatory Idempotency-Key: missing / whitespace / control char / >160 -> 400
    tid, uid, mid = generate_uuid7(), generate_uuid7(), generate_uuid7()
    tenant_scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid
    )
    sp_perms = frozenset(SPONSORED_PROJECT_MANAGE_PERMISSIONS)
    factory = APIRequestFactory()
    valid_body = {
        "company_id": str(cid),
        "title": "Valid Payload",
        "sponsorship_amount_paise": 50000,
        "research_project_id": str(rpid),
    }

    for hdrs in (
        {},
        {"HTTP_IDEMPOTENCY_KEY": ""},
        {"HTTP_IDEMPOTENCY_KEY": "   "},
        {"HTTP_IDEMPOTENCY_KEY": " has-space "},
        {"HTTP_IDEMPOTENCY_KEY": "x" * 161},
    ):
        req = factory.post(
            "/api/v1/industryops/sponsored-projects/",
            valid_body,
            format="json",
            **hdrs,
        )
        res_missing_ikey = _dispatch_view(
            SponsoredProjectListCreateView,
            req,
            tenant_id=tid,
            user_id=uid,
            scope=tenant_scope,
            perms=sp_perms,
        )
        assert res_missing_ikey.status_code == 400
        assert "Idempotency-Key" in str(res_missing_ikey.data)

    # Nested prohibited GOV-024 field inside create_research_project -> invalid
    ser_nested_pii = SponsoredProjectCreateSerializer(
        data={
            "company_id": str(cid),
            "title": "Nested PII Rejected",
            "sponsorship_amount_paise": 50000,
            "create_research_project": {
                "department_id": str(dept_id),
                "project_code": "P-NESTED-PII",
                "title": "New RP",
                "project_type": ResearchProjectType.STUDENT_PROJECT,
                "date_of_birth": "2006-01-01",
            },
        }
    )
    assert not ser_nested_pii.is_valid()
    assert "date_of_birth" in ser_nested_pii.errors


# ---------------------------------------------------------------------------
# 5. Service Logic: Single-Scope Consistency, Company/MoU, Lifecycle, Amendments
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_m66_stage2a_create_scope_mou_company_backfill_and_outbox() -> None:
    """Verify scope consistency, company, MoU rules, backfill & telemetry."""
    tid, uid, mid = generate_uuid7(), generate_uuid7(), generate_uuid7()
    c1, c2 = generate_uuid7(), generate_uuid7()
    d1, d2 = generate_uuid7(), generate_uuid7()
    tenant_scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid
    )
    camp_scope = _make_scope(
        scope_level=ScopeLevel.CAMPUS,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=(str(c1),),
    )

    comp_active = Company(
        id=generate_uuid7(),
        tenant_id=tid,
        name="Acme Energy",
        status=CompanyStatus.ACTIVE,
        city="Pune",
        owner_membership_id=generate_uuid7(),
    )
    comp_inactive = Company(
        id=generate_uuid7(),
        tenant_id=tid,
        name="Dormant Corp",
        status=CompanyStatus.INACTIVE,
        owner_membership_id=generate_uuid7(),
    )
    mou_camp1_active = MouAgreement(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_active.id,
        campus_id=c1,
        department_id=None,
        reference_number="MOU-C1",
        title="Campus 1 MoU",
        start_date=date(2026, 1, 1),
        status=MouStatus.ACTIVE,
        created_by_membership_id=mid,
    )
    mou_camp2_active = MouAgreement(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_active.id,
        campus_id=c2,
        department_id=None,
        reference_number="MOU-C2",
        title="Campus 2 MoU",
        start_date=date(2026, 1, 1),
        status=MouStatus.ACTIVE,
        created_by_membership_id=mid,
    )
    mou_expired = MouAgreement(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_active.id,
        campus_id=c1,
        department_id=d1,
        reference_number="MOU-EXP",
        title="Old Expired MoU",
        start_date=date(2024, 1, 1),
        status=MouStatus.EXPIRED,
        created_by_membership_id=mid,
    )

    rp_c1_d1 = ResearchProjectSummary(
        id=generate_uuid7(),
        tenant_id=tid,
        campus_id=c1,
        department_id=d1,
        project_code="RP-C1D1",
        title="Smart Grid",
        project_type=ResearchProjectType.FACULTY_RESEARCH,
        status=ResearchProjectStatus.APPROVED,
    )

    companies_map = {comp_active.id: comp_active, comp_inactive.id: comp_inactive}
    mous_map = {
        mou_camp1_active.id: mou_camp1_active,
        mou_camp2_active.id: mou_camp2_active,
        mou_expired.id: mou_expired,
    }
    depts_map = {
        d1: SimpleNamespace(id=d1, campus_id=c1),
        d2: SimpleNamespace(id=d2, campus_id=c2),
    }

    with ExitStack() as stack:
        _patch_pg_env(stack)
        stack.enter_context(tenant_context(tid))
        stack.enter_context(
            patch("apps.industryops.services.sponsored_projects.transaction.atomic")
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.sponsored_projects.require_writable_subscription"
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.sponsored_projects.require_active_membership",
                return_value=SimpleNamespace(id=mid, tenant_id=tid),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.sponsored_projects.resolve_tenant_local_today",
                return_value=date(2026, 12, 19),
            )
        )
        mock_camp = stack.enter_context(
            patch("apps.industryops.services.access.Campus.objects")
        )
        mock_camp.for_tenant.return_value.filter.return_value.exists.return_value = True
        mock_dept = stack.enter_context(
            patch("apps.industryops.services.access.Department.objects")
        )
        mock_dept.for_tenant.return_value.filter.side_effect = lambda **kw: (
            _make_fake_qs([depts_map[kw["id"]]] if kw.get("id") in depts_map else [])
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.sponsored_projects."
                "require_sponsorable_research_project",
                return_value=rp_c1_d1,
            )
        )
        mock_sp_mgr = stack.enter_context(
            patch(
                "apps.industryops.services.sponsored_projects.SponsoredProject.objects"
            )
        )
        mock_sp_mgr.for_tenant.return_value.filter.return_value.exists.return_value = (
            False
        )
        mock_comp_mgr = stack.enter_context(
            patch("apps.industryops.services.sponsored_projects.Company.objects")
        )
        comp_filter = (
            mock_comp_mgr.for_tenant.return_value.select_for_update.return_value.filter
        )
        comp_filter.side_effect = lambda **kw: _make_fake_qs(
            [companies_map[kw["id"]]] if kw.get("id") in companies_map else []
        )
        mock_mou_mgr = stack.enter_context(
            patch("apps.industryops.services.sponsored_projects.MouAgreement.objects")
        )
        mou_filter = (
            mock_mou_mgr.for_tenant.return_value.select_for_update.return_value.filter
        )
        mou_filter.side_effect = lambda **kw: _make_fake_qs(
            [mous_map[kw["id"]]] if kw.get("id") in mous_map else []
        )
        stack.enter_context(patch.object(SponsoredProject, "save", return_value=None))
        stack.enter_context(
            patch(
                "apps.industryops.services.sponsored_projects.AuditService.log_tenant_event"
            )
        )
        mock_outbox = stack.enter_context(
            patch("apps.industryops.services.sponsored_projects.OutboxService.publish")
        )
        sp_perms = frozenset(SPONSORED_PROJECT_MANAGE_PERMISSIONS)

        # Explicit (NULL, NULL) fails exact scope match against rp_c1_d1 -> 400
        with pytest.raises(ValidationDomainError, match="exact"):
            create_sponsored_project(
                tenant_id=tid,
                company_id=comp_active.id,
                campus_id=None,
                campus_provided=True,
                department_id=None,
                department_provided=True,
                title="Null vs Dept Mismatch",
                sponsorship_amount_paise=100_000,
                research_project_id=rp_c1_d1.id,
                scope=tenant_scope,
                caller_permissions=sp_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # INACTIVE company rejected -> 400
        with pytest.raises(ValidationDomainError, match="INACTIVE"):
            create_sponsored_project(
                tenant_id=tid,
                company_id=comp_inactive.id,
                title="Inactive Co",
                sponsorship_amount_paise=100_000,
                research_project_id=rp_c1_d1.id,
                scope=camp_scope,
                caller_permissions=sp_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Non-enclosing Campus 2 MoU rejected for Campus 1 / Dept 1 sponsorship -> 400
        with pytest.raises(ValidationDomainError, match="enclose"):
            create_sponsored_project(
                tenant_id=tid,
                company_id=comp_active.id,
                mou_id=mou_camp2_active.id,
                title="Cross Campus MoU",
                sponsorship_amount_paise=100_000,
                research_project_id=rp_c1_d1.id,
                scope=tenant_scope,
                caller_permissions=sp_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # EXPIRED MoU rejected for PROPOSED/ACTIVE, allowed ONLY on COMPLETED backfill
        with pytest.raises(ValidationDomainError, match="cannot be linked here"):
            create_sponsored_project(
                tenant_id=tid,
                company_id=comp_active.id,
                mou_id=mou_expired.id,
                title="Expired MoU on Active",
                sponsorship_amount_paise=100_000,
                status=SponsoredProjectStatus.ACTIVE,
                research_project_id=rp_c1_d1.id,
                scope=camp_scope,
                caller_permissions=sp_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Direct COMPLETED backfill with future end_date -> 400
        with pytest.raises(ValidationDomainError, match="exceed tenant local today"):
            create_sponsored_project(
                tenant_id=tid,
                company_id=comp_active.id,
                mou_id=mou_expired.id,
                title="Future Completed",
                sponsorship_amount_paise=100_000,
                start_date=date(2024, 1, 1),
                end_date=date(2026, 12, 20),
                status=SponsoredProjectStatus.COMPLETED,
                research_project_id=rp_c1_d1.id,
                scope=camp_scope,
                caller_permissions=sp_perms,
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        # Direct COMPLETED backfill with valid past end_date & EXPIRED MoU succeeds
        created_bf = create_sponsored_project(
            tenant_id=tid,
            company_id=comp_active.id,
            mou_id=mou_expired.id,
            title="Historical Backfill Grant",
            sponsorship_amount_paise=750_000,
            start_date=date(2024, 1, 1),
            end_date=date(2025, 12, 31),
            status=SponsoredProjectStatus.COMPLETED,
            research_project_id=rp_c1_d1.id,
            scope=camp_scope,
            caller_permissions=sp_perms,
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert created_bf.status == SponsoredProjectStatus.COMPLETED
        assert created_bf.campus_id == c1
        assert created_bf.department_id == d1
        ob_kwargs = mock_outbox.call_args.kwargs
        assert ob_kwargs["event_type"] == "industryops.sponsored_project.created"
        assert ob_kwargs[
            "idempotency_key"
        ] == sponsored_project_created_idempotency_key(created_bf.id)
        assert ob_kwargs["data"]["recipient_membership_ids"] == []
        assert "sponsorship_amount_paise" not in ob_kwargs["data"]

        # Verify handle_outbox_event_for_notifications creates 0 Notifications for event
        ev = OutboxEvent(
            id=generate_uuid7(),
            tenant_id=tid,
            event_type="industryops.sponsored_project.created",
            aggregate_type="sponsored_project",
            aggregate_id=created_bf.id,
            payload={"data": ob_kwargs["data"]},
            idempotency_key=ob_kwargs["idempotency_key"],
        )
        with patch(
            "apps.notifications.services.dispatch_notification_to_member"
        ) as mock_disp:
            handle_outbox_event_for_notifications(ev)
            mock_disp.assert_not_called()


@pytest.mark.unit
def test_m66_stage2a_update_lifecycle_active_amendments_and_telemetry() -> None:
    """Verify transitions, ACTIVE amendment locks/reason, audit & telemetry."""
    tid, uid, mid = generate_uuid7(), generate_uuid7(), generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()
    cid = generate_uuid7()
    sp_perms = frozenset(SPONSORED_PROJECT_MANAGE_PERMISSIONS)
    camp_scope = _make_scope(
        scope_level=ScopeLevel.CAMPUS,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=(str(c1),),
    )

    sp = _mk_sp(
        tenant_id=tid,
        company_id=cid,
        campus_id=c1,
        department_id=d1,
        status=SponsoredProjectStatus.PROPOSED,
        amount=500_000,
        managed_by=mid,
    )

    with ExitStack() as stack:
        _patch_pg_env(stack)
        stack.enter_context(tenant_context(tid))
        stack.enter_context(
            patch("apps.industryops.services.sponsored_projects.transaction.atomic")
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.sponsored_projects.require_writable_subscription"
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.sponsored_projects.require_active_membership",
                return_value=SimpleNamespace(id=mid, tenant_id=tid),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.sponsored_projects.get_sponsored_project_for_scope",
                return_value=sp,
            )
        )
        stack.enter_context(patch.object(SponsoredProject, "save", return_value=None))
        mock_audit = stack.enter_context(
            patch(
                "apps.industryops.services.sponsored_projects.AuditService.log_tenant_event"
            )
        )
        mock_outbox = stack.enter_context(
            patch("apps.industryops.services.sponsored_projects.OutboxService.publish")
        )

        # PROPOSED allows direct amount edit without amendment_reason
        updated = update_sponsored_project(
            tenant_id=tid,
            sponsored_project_id=sp.id,
            actor_user_id=uid,
            actor_membership_id=mid,
            scope=camp_scope,
            caller_permissions=sp_perms,
            sponsorship_amount_paise=600_000,
        )
        assert updated.sponsorship_amount_paise == 600_000
        assert mock_audit.call_args.kwargs["action"] == (
            "industryops.sponsored_project.amount_amended"
        )

        # PROPOSED -> COMPLETED invalid (must activate first) -> 409
        with pytest.raises(InvalidStateTransitionError):
            update_sponsored_project(
                tenant_id=tid,
                sponsored_project_id=sp.id,
                actor_user_id=uid,
                actor_membership_id=mid,
                scope=camp_scope,
                caller_permissions=sp_perms,
                status=SponsoredProjectStatus.COMPLETED,
            )

        # PROPOSED -> ACTIVE
        update_sponsored_project(
            tenant_id=tid,
            sponsored_project_id=sp.id,
            actor_user_id=uid,
            actor_membership_id=mid,
            scope=camp_scope,
            caller_permissions=sp_perms,
            status=SponsoredProjectStatus.ACTIVE,
        )
        assert sp.status == SponsoredProjectStatus.ACTIVE

        # ACTIVE amount edit requires expected_updated_at (400 if omitted)
        with pytest.raises(ValidationDomainError, match="expected_updated_at"):
            update_sponsored_project(
                tenant_id=tid,
                sponsored_project_id=sp.id,
                actor_user_id=uid,
                actor_membership_id=mid,
                scope=camp_scope,
                caller_permissions=sp_perms,
                sponsorship_amount_paise=700_000,
                amendment_reason="Scope expansion",
            )

        # ACTIVE amount edit requires matching expected_updated_at -> 409 CONFLICT
        with pytest.raises(LabOpsAPIError) as conflict_exc:
            update_sponsored_project(
                tenant_id=tid,
                sponsored_project_id=sp.id,
                actor_user_id=uid,
                actor_membership_id=mid,
                scope=camp_scope,
                caller_permissions=sp_perms,
                sponsorship_amount_paise=700_000,
                amendment_reason="Scope expansion",
                expected_updated_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        assert conflict_exc.value.status_code == 409
        assert conflict_exc.value.error_code == "CONFLICT"

        # ACTIVE amount edit requires non-blank amendment_reason -> 400
        with pytest.raises(ValidationDomainError, match="amendment_reason"):
            update_sponsored_project(
                tenant_id=tid,
                sponsored_project_id=sp.id,
                actor_user_id=uid,
                actor_membership_id=mid,
                scope=camp_scope,
                caller_permissions=sp_perms,
                sponsorship_amount_paise=700_000,
                amendment_reason="   ",
                expected_updated_at=sp.updated_at,
            )

        # Valid ACTIVE amendment records amendment_reason in AuditService
        mock_audit.reset_mock()
        update_sponsored_project(
            tenant_id=tid,
            sponsored_project_id=sp.id,
            actor_user_id=uid,
            actor_membership_id=mid,
            scope=camp_scope,
            caller_permissions=sp_perms,
            sponsorship_amount_paise=700_000,
            amendment_reason="Added oscilloscope calibration budget",
            expected_updated_at=sp.updated_at,
        )
        assert sp.sponsorship_amount_paise == 700_000
        assert mock_audit.call_args.kwargs["action"] == (
            "industryops.sponsored_project.amount_amended"
        )
        assert mock_audit.call_args.kwargs["changes"]["amendment_reason"] == (
            "Added oscilloscope calibration budget"
        )

        # ACTIVE -> COMPLETED emits telemetry-only outbox spon_cmp:{id}
        mock_outbox.reset_mock()
        update_sponsored_project(
            tenant_id=tid,
            sponsored_project_id=sp.id,
            actor_user_id=uid,
            actor_membership_id=mid,
            scope=camp_scope,
            caller_permissions=sp_perms,
            status=SponsoredProjectStatus.COMPLETED,
        )
        assert sp.status == SponsoredProjectStatus.COMPLETED
        assert mock_outbox.call_args.kwargs["event_type"] == (
            "industryops.sponsored_project.completed"
        )
        assert mock_outbox.call_args.kwargs["idempotency_key"] == (
            sponsored_project_completed_idempotency_key(sp.id)
        )
        assert mock_outbox.call_args.kwargs["data"]["recipient_membership_ids"] == []
        assert "sponsorship_amount_paise" not in mock_outbox.call_args.kwargs["data"]

        # Terminal COMPLETED rejects further edits or transitions -> 409
        with pytest.raises(InvalidStateTransitionError):
            update_sponsored_project(
                tenant_id=tid,
                sponsored_project_id=sp.id,
                actor_user_id=uid,
                actor_membership_id=mid,
                scope=camp_scope,
                caller_permissions=sp_perms,
                title="Try edit completed",
            )

        # Cancelled transition check on fresh ACTIVE sponsorship
        sp2 = _mk_sp(
            tenant_id=tid,
            company_id=cid,
            campus_id=c1,
            department_id=d1,
            status=SponsoredProjectStatus.ACTIVE,
            managed_by=mid,
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.sponsored_projects.get_sponsored_project_for_scope",
                return_value=sp2,
            )
        )
        mock_outbox.reset_mock()
        update_sponsored_project(
            tenant_id=tid,
            sponsored_project_id=sp2.id,
            actor_user_id=uid,
            actor_membership_id=mid,
            scope=camp_scope,
            caller_permissions=sp_perms,
            status=SponsoredProjectStatus.CANCELLED,
        )
        assert sp2.status == SponsoredProjectStatus.CANCELLED
        assert mock_outbox.call_args.kwargs["event_type"] == (
            "industryops.sponsored_project.cancelled"
        )
        assert mock_outbox.call_args.kwargs["idempotency_key"] == (
            sponsored_project_cancelled_idempotency_key(sp2.id)
        )
        assert mock_outbox.call_args.kwargs["data"]["recipient_membership_ids"] == []


# ---------------------------------------------------------------------------
# 6. AUD-M66S1-04 & AUD-M66S1-07 SOW Optional Idempotency & Security Regressions
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_m66_stage2a_sow_optional_idempotency_and_detail_query_validation() -> None:
    """Verify AUD-M66S1-04 optional SOW idempotency, AUD-M66S1-07 & detail queries."""
    tid, uid, mid = generate_uuid7(), generate_uuid7(), generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()
    sp_id = generate_uuid7()
    sp_perms = frozenset(SPONSORED_PROJECT_MANAGE_PERMISSIONS)
    dept_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=(str(c1),),
        department_ids=(str(d1),),
    )
    factory = APIRequestFactory()

    # Unsupported query params on list and detail rejected with 400
    res_bad_list_q = _dispatch_view(
        SponsoredProjectListCreateView,
        factory.get("/api/v1/industryops/sponsored-projects/?amount=100"),
        tenant_id=tid,
        user_id=uid,
        scope=dept_scope,
        perms=sp_perms,
    )
    assert res_bad_list_q.status_code == 400
    assert "Unsupported query" in str(res_bad_list_q.data)
    res_bad_detail_q = _dispatch_view(
        SponsoredProjectDetailView,
        factory.get(f"/api/v1/industryops/sponsored-projects/{sp_id}/?expand=all"),
        tenant_id=tid,
        user_id=uid,
        scope=dept_scope,
        perms=sp_perms,
        sponsored_project_id=sp_id,
    )
    assert res_bad_detail_q.status_code == 400
    assert "Unsupported query" in str(res_bad_detail_q.data)

    # SOW optional Idempotency-Key replay & 422 payload mismatch
    seen_sow_keys: dict[str, tuple[dict[str, Any], int, dict[str, Any]]] = {}

    def _fake_exec_idem(
        *,
        tenant_id: uuid.UUID | None,
        endpoint: str,
        idempotency_key: str,
        request_payload: Any,
        handler: Any,
    ) -> tuple[int, dict[str, Any], bool]:
        k = f"{tenant_id}:{endpoint}:{idempotency_key}"
        if k in seen_sow_keys:
            prev_payload, prev_status, prev_body = seen_sow_keys[k]
            if prev_payload != request_payload:
                raise IdempotencyKeyMismatchError("Mismatch")
            return prev_status, prev_body, True
        st, body = handler()
        seen_sow_keys[k] = (request_payload, st, body)
        return st, body, False

    def _fake_non_tx_exec_idem(
        *,
        tenant_id: uuid.UUID | None,
        endpoint: str,
        idempotency_key: str,
        request_payload: Any,
        handler: Any,
    ) -> tuple[int, dict[str, Any], bool]:
        k = f"{tenant_id}:{endpoint}:{idempotency_key}"
        if k in seen_sow_keys:
            prev_payload, prev_status, prev_body = seen_sow_keys[k]
            if prev_payload != request_payload:
                raise IdempotencyKeyMismatchError("Mismatch")
            return prev_status, prev_body, True
        st, body, should_cache = handler()
        if should_cache:
            seen_sow_keys[k] = (request_payload, st, body)
        return st, body, False

    fid = generate_uuid7()
    with (
        patch(
            "apps.industryops.views.enforce_rate_limit",
            return_value=None,
        ),
        patch(
            "apps.industryops.views.execute_idempotent_operation",
            side_effect=_fake_exec_idem,
        ),
        patch(
            "apps.industryops.views.execute_non_transactional_idempotent_operation",
            side_effect=_fake_non_tx_exec_idem,
        ),
        patch(
            "apps.industryops.views.create_sponsored_project_sow_upload_url"
        ) as mock_presign,
        patch(
            "apps.industryops.views.confirm_sponsored_project_sow_upload"
        ) as mock_confirm,
    ):
        mock_presign.return_value = SimpleNamespace(
            file_record=SimpleNamespace(
                id=fid,
                s3_key=f"tenants/{tid}/industryops/sponsored_project/{sp_id}/sow.pdf",
            ),
            upload_url="https://s3.labops.test/up",
            headers={"Content-Type": "application/pdf"},
            expires_in=120,
        )
        req1 = factory.post(
            f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/upload-url/",
            {
                "original_filename": "sow.pdf",
                "mime_type": "application/pdf",
                "size_bytes": 1024,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="sow-up-key-1",
        )
        r1 = _dispatch_view(
            SponsoredProjectSowUploadUrlView,
            req1,
            tenant_id=tid,
            user_id=uid,
            scope=dept_scope,
            perms=sp_perms,
            sponsored_project_id=sp_id,
        )
        assert r1.status_code == 201
        assert "X-Idempotent-Replay" not in r1.headers

        r2 = _dispatch_view(
            SponsoredProjectSowUploadUrlView,
            factory.post(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/upload-url/",
                {
                    "original_filename": "sow.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": 1024,
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="sow-up-key-1",
            ),
            tenant_id=tid,
            user_id=uid,
            scope=dept_scope,
            perms=sp_perms,
            sponsored_project_id=sp_id,
        )
        assert r2.status_code == 201
        assert r2.headers["X-Idempotent-Replay"] == "true"
        assert mock_presign.call_count == 1

        res_sow_mismatch = _dispatch_view(
            SponsoredProjectSowUploadUrlView,
            factory.post(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/upload-url/",
                {
                    "original_filename": "different.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": 1024,
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="sow-up-key-1",
            ),
            tenant_id=tid,
            user_id=uid,
            scope=dept_scope,
            perms=sp_perms,
            sponsored_project_id=sp_id,
        )
        assert res_sow_mismatch.status_code == 422
        assert res_sow_mismatch.data["error"]["code"] == "IDEMPOTENCY_KEY_MISMATCH"

        # PENDING_UPLOAD AV response must NOT be cached by SOW confirm idempotency
        mock_confirm.return_value = SimpleNamespace(
            document=SimpleNamespace(
                id=generate_uuid7(),
                sponsored_project_id=sp_id,
                title="Pending AV SOW",
                created_at=datetime(2026, 12, 18, tzinfo=UTC),
            ),
            file_record=SimpleNamespace(
                id=fid,
                original_filename="sow.pdf",
                mime_type="application/pdf",
                size_bytes=1024,
                upload_status=FileUploadStatus.PENDING_UPLOAD,
                scan_status=FileScanStatus.PENDING,
            ),
        )
        p1_resp = _dispatch_view(
            SponsoredProjectSowConfirmView,
            factory.post(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/confirm/",
                {"file_record_id": str(fid), "title": "Pending AV SOW"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="sow-conf-av-1",
            ),
            tenant_id=tid,
            user_id=uid,
            scope=dept_scope,
            perms=sp_perms,
            sponsored_project_id=sp_id,
        )
        assert p1_resp.status_code == 200
        assert p1_resp.data["upload_status"] == FileUploadStatus.PENDING_UPLOAD
        assert "X-Idempotent-Replay" not in p1_resp.headers

        # Once ClamAV promotes PENDING -> AVAILABLE, retry returns live & caches
        mock_confirm.return_value.file_record.upload_status = FileUploadStatus.AVAILABLE
        mock_confirm.return_value.file_record.scan_status = FileScanStatus.CLEAN
        p2_resp = _dispatch_view(
            SponsoredProjectSowConfirmView,
            factory.post(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/confirm/",
                {"file_record_id": str(fid), "title": "Pending AV SOW"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="sow-conf-av-1",
            ),
            tenant_id=tid,
            user_id=uid,
            scope=dept_scope,
            perms=sp_perms,
            sponsored_project_id=sp_id,
        )
        assert p2_resp.status_code == 200
        assert p2_resp.data["upload_status"] == FileUploadStatus.AVAILABLE
        assert "X-Idempotent-Replay" not in p2_resp.headers

        # Subsequent retry replays cached AVAILABLE response cleanly
        p3_resp = _dispatch_view(
            SponsoredProjectSowConfirmView,
            factory.post(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/confirm/",
                {"file_record_id": str(fid), "title": "Pending AV SOW"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="sow-conf-av-1",
            ),
            tenant_id=tid,
            user_id=uid,
            scope=dept_scope,
            perms=sp_perms,
            sponsored_project_id=sp_id,
        )
        assert p3_resp.status_code == 200
        assert p3_resp.headers["X-Idempotent-Replay"] == "true"

        # AUD-M66S2A-04: X-Request-ID / Middleware request_id forwarded cleanly
        req_corr = factory.post(
            f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/confirm/",
            {"file_record_id": str(fid), "title": "Corr SOW"},
            format="json",
        )
        req_corr.request_id = "req-corr-s2a-unit-01"
        _dispatch_view(
            SponsoredProjectSowConfirmView,
            req_corr,
            tenant_id=tid,
            user_id=uid,
            scope=dept_scope,
            perms=sp_perms,
            sponsored_project_id=sp_id,
        )
        assert mock_confirm.call_args.kwargs["request_id"] == "req-corr-s2a-unit-01"

        # SOW confirm optional Idempotency-Key replay when already AVAILABLE
        mock_confirm.reset_mock()
        mock_confirm.return_value = SimpleNamespace(
            document=SimpleNamespace(
                id=generate_uuid7(),
                sponsored_project_id=sp_id,
                title="Executed SOW",
                created_at=datetime(2026, 12, 18, tzinfo=UTC),
            ),
            file_record=SimpleNamespace(
                id=fid,
                original_filename="sow.pdf",
                mime_type="application/pdf",
                size_bytes=1024,
                upload_status=FileUploadStatus.AVAILABLE,
                scan_status=FileScanStatus.CLEAN,
            ),
        )
        c1_resp = _dispatch_view(
            SponsoredProjectSowConfirmView,
            factory.post(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/confirm/",
                {"file_record_id": str(fid), "title": "Executed SOW"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="sow-conf-1",
            ),
            tenant_id=tid,
            user_id=uid,
            scope=dept_scope,
            perms=sp_perms,
            sponsored_project_id=sp_id,
        )
        assert c1_resp.status_code == 200
        c2_resp = _dispatch_view(
            SponsoredProjectSowConfirmView,
            factory.post(
                f"/api/v1/industryops/sponsored-projects/{sp_id}/sow/confirm/",
                {"file_record_id": str(fid), "title": "Executed SOW"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="sow-conf-1",
            ),
            tenant_id=tid,
            user_id=uid,
            scope=dept_scope,
            perms=sp_perms,
            sponsored_project_id=sp_id,
        )
        assert c2_resp.status_code == 200
        assert c2_resp.headers["X-Idempotent-Replay"] == "true"
        assert mock_confirm.call_count == 1


@pytest.mark.unit
def test_m66_stage2a_aud_m66s1_07_confirm_and_shared_download_permutations() -> None:
    """Verify AUD-M66S1-07 SOW confirm & shared download failure permutations."""
    tid, mid = generate_uuid7(), generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()
    fid = generate_uuid7()
    sp = _mk_sp(
        tenant_id=tid,
        company_id=generate_uuid7(),
        campus_id=c1,
        department_id=d1,
        managed_by=mid,
    )
    f_rec = FileRecord(
        id=fid,
        tenant_id=tid,
        module="industryops",
        original_filename="sow.pdf",
        s3_key=f"tenants/{tid}/industryops/sponsored_project/sow.pdf",
        mime_type="application/pdf",
        size_bytes=512,
        upload_status=FileUploadStatus.AVAILABLE,
        scan_status=FileScanStatus.CLEAN,
        uploaded_by_membership_id=mid,
    )
    idoc = IndustryDocument(
        id=generate_uuid7(),
        tenant_id=tid,
        sponsored_project_id=sp.id,
        file_record_id=fid,
        title="Signed SOW",
    )
    dept_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=(str(c1),),
        department_ids=(str(d1),),
    )

    from apps.industryops.services.documents import (
        authorize_industryops_document_access,
    )

    with ExitStack() as stack:
        _patch_pg_env(stack)
        stack.enter_context(tenant_context(tid))
        stack.enter_context(patch("apps.documents.services.transaction.atomic"))
        stack.enter_context(
            patch(
                "apps.documents.services.FileRecord.objects.filter",
                return_value=_make_fake_qs([f_rec]),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.documents.IndustryDocument.objects.for_tenant",
                return_value=_make_fake_qs([idoc]),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.documents.MouAgreement.objects.for_tenant",
                return_value=_make_fake_qs([]),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.documents.StudentInternship.objects.for_tenant",
                return_value=_make_fake_qs([]),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.access.SponsoredProject.objects.for_tenant",
                return_value=_make_fake_qs([sp]),
            )
        )
        mock_s3 = MagicMock()
        mock_s3.generate_presigned_url.return_value = "https://s3.labops.test/dl"
        stack.enter_context(
            patch(
                "apps.documents.services._require_configured_s3",
                return_value=(mock_s3, "bucket-labops"),
            )
        )
        stack.enter_context(
            patch.dict(
                "apps.documents.services._MODULE_DOCUMENT_AUTHORIZERS",
                {"industryops": authorize_industryops_document_access},
            )
        )
        stack.enter_context(
            patch(
                "apps.documents.services.resolve_subscription_state",
                return_value=SubscriptionAccessState(
                    status=SubscriptionStatus.ACTIVE,
                    is_write_restricted=False,
                ),
            )
        )

        # outcomes.manage, visits.manage, companies.view, researchops.* all denied
        for non_sp_perm in (
            "industryops.companies.view",
            "industryops.outcomes.manage",
            "industryops.visits.manage",
            "researchops.projects.view",
        ):
            with pytest.raises(PermissionDeniedDomainError):
                create_download_url(
                    tenant_id=tid,
                    file_record_id=fid,
                    caller_permissions=frozenset({non_sp_perm}),
                    required_module="industryops",
                    caller_scope=dept_scope,
                    caller_membership_id=mid,
                )

        # Generic document confirm rejects sponsored_project even with .sp.manage
        with pytest.raises(ValidationDomainError, match="dedicated"):
            confirm_uploaded_document(
                tenant_id=tid,
                file_record_id=fid,
                caller_membership_id=mid,
                caller_permissions=frozenset(SPONSORED_PROJECT_MANAGE_PERMISSIONS),
                caller_scope=dept_scope,
                actor_user_id=generate_uuid7(),
                dedicated_module_route=False,
            )

        # Empty resource_type in DocumentAuthorizationContext fails closed 400
        with pytest.raises(ValidationDomainError):
            authorize_industryops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module="industryops",
                    file_record=FileRecord(
                        id=fid,
                        tenant_id=tid,
                        module="industryops",
                        original_filename="sow.pdf",
                        s3_key=f"tenants/{tid}/industryops/bad.pdf",
                        mime_type="application/pdf",
                        size_bytes=512,
                        uploaded_by_membership_id=mid,
                    ),
                    resource_type="",
                    resource_id=sp.id,
                    write=True,
                    caller_permissions=frozenset(SPONSORED_PROJECT_MANAGE_PERMISSIONS),
                    caller_scope=dept_scope,
                    caller_membership_id=mid,
                    dedicated_module_route=True,
                )
            )


@pytest.mark.unit
def test_m66_stage2a_list_and_enrich_sponsored_projects() -> None:
    """Verify list filtering, enrichment without N+1 & NULL org scope visibility."""
    tid, mid = generate_uuid7(), generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()
    comp_id = generate_uuid7()
    mou_id = generate_uuid7()
    sp = _mk_sp(
        tenant_id=tid,
        company_id=comp_id,
        campus_id=c1,
        department_id=d1,
        mou_id=mou_id,
        managed_by=mid,
    )
    tenant_scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid
    )
    sp_perms = frozenset(SPONSORED_PROJECT_MANAGE_PERMISSIONS)

    with ExitStack() as stack:
        _patch_pg_env(stack)
        stack.enter_context(tenant_context(tid))

        with pytest.raises(ValidationDomainError, match="Unsupported sponsored"):
            list_sponsored_projects_queryset(
                tenant_id=tid,
                scope=tenant_scope,
                caller_permissions=sp_perms,
                status_filter="NONEXISTENT",
            )

        stack.enter_context(
            patch(
                "apps.industryops.selectors.Company.objects.for_tenant",
                return_value=_make_fake_qs(
                    [(comp_id, "Bosch India", CompanyStatus.ACTIVE)],
                ),
            )
        )
        comp_qs = MagicMock()
        comp_qs.filter.return_value.values_list.return_value = [
            (comp_id, "Bosch India", CompanyStatus.ACTIVE)
        ]
        stack.enter_context(
            patch(
                "apps.industryops.selectors.Company.objects.for_tenant",
                return_value=comp_qs,
            )
        )
        mou_qs = MagicMock()
        mou_qs.filter.return_value.values_list.return_value = [
            (mou_id, "MOU-BOSCH-1", "Bosch Master MoU", MouStatus.ACTIVE)
        ]
        stack.enter_context(
            patch(
                "apps.industryops.selectors.MouAgreement.objects.for_tenant",
                return_value=mou_qs,
            )
        )
        camp_qs = MagicMock()
        camp_qs.filter.return_value.values_list.return_value = [(c1, "Main Campus")]
        stack.enter_context(
            patch(
                "apps.industryops.selectors.Campus.objects.for_tenant",
                return_value=camp_qs,
            )
        )
        dept_qs = MagicMock()
        dept_qs.filter.return_value.values_list.return_value = [(d1, "ECE Dept")]
        stack.enter_context(
            patch(
                "apps.industryops.selectors.Department.objects.for_tenant",
                return_value=dept_qs,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.selectors.get_research_project_summaries_by_ids",
                return_value={
                    sp.research_project_id: ResearchProjectSummary(
                        id=sp.research_project_id,
                        tenant_id=tid,
                        campus_id=c1,
                        department_id=d1,
                        project_code="RP-B1",
                        title="Battery BMS",
                        project_type=ResearchProjectType.INNOVATION,
                        status=ResearchProjectStatus.DRAFT,
                    )
                },
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.selectors._member_name_map",
                return_value={mid: ("Dr. Rao", "EMP101")},
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.selectors.IndustryDocument.objects.for_tenant",
                return_value=_make_fake_qs([]),
            )
        )

        rows = enrich_sponsored_projects(tenant_id=tid, rows=[sp])
        assert len(rows) == 1
        row = rows[0]
        assert row["company_name"] == "Bosch India"
        assert row["mou_reference_number"] == "MOU-BOSCH-1"
        assert row["campus_name"] == "Main Campus"
        assert row["department_name"] == "ECE Dept"
        assert row["managed_by_name"] == "Dr. Rao"
        assert row["research_project"]["project_code"] == "RP-B1"
        assert row["sponsorship_amount_paise"] == 250_000
        assert row["sow_document"] is None
