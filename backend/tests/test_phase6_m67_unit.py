"""M6.7 IndustryOps operational dashboard offline unit, RBAC, scope & OpenAPI tests."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
import yaml
from django.conf import settings
from django.db.migrations.loader import MigrationLoader
from django.urls import resolve
from rest_framework.test import APIRequestFactory

from apps.core.exceptions import (
    PermissionDeniedDomainError,
    ValidationDomainError,
)
from apps.core.quotas import SubscriptionAccessState
from apps.core.tenancy import TenantContextMissingError, tenant_context
from apps.industryops.enums import CollaborationOutcomeType
from apps.industryops.serializers import IndustryOpsDashboardResponseSerializer
from apps.industryops.services import (
    INDUSTRYOPS_DASHBOARD_ANCHOR_PERMISSION,
    INDUSTRYOPS_DASHBOARD_ANY_PERMISSIONS,
    MAX_DASHBOARD_SECTOR_LENGTH,
    MOU_EXPIRY_DASHBOARD_LOOKAHEAD_DAYS,
    IndustryOpsDashboardSummary,
    assert_can_view_industryops_dashboard,
    get_industryops_dashboard_summary,
    has_industryops_dashboard_permission,
)
from apps.industryops.services.dashboard import _percent_2dp
from apps.industryops.views import IndustryOpsDashboardView
from apps.organizations.models import Membership, MembershipStatus, ScopeLevel
from apps.permissions.catalog import CANONICAL_PERMISSIONS, DEFAULT_ROLE_DEFINITIONS
from apps.permissions.evaluator import ScopeResolver
from apps.subscriptions.models import SubscriptionStatus
from config.urls import urlpatterns as _urls  # noqa: F401
from tests.test_phase6_m62_unit import (
    _bind_request,
    _offline_dispatch,
)

pytestmark = pytest.mark.unit


def _make_scope(
    *,
    tenant_id: uuid.UUID,
    membership_id: uuid.UUID | None = None,
    scope_level: str = ScopeLevel.TENANT,
    campus_id: uuid.UUID | None = None,
    dept_id: uuid.UUID | None = None,
) -> ScopeResolver:
    member = Membership(
        id=membership_id or uuid.uuid4(),
        tenant_id=tenant_id,
        user_id=uuid.uuid4(),
        status=MembershipStatus.ACTIVE,
        scope_level=scope_level,
        primary_campus_id=campus_id,
        primary_department_id=dept_id,
        scoped_campus_ids=[str(campus_id)] if campus_id else [],
        scoped_department_ids=[str(dept_id)] if dept_id else [],
    )
    return ScopeResolver(member)


def _mock_aggregate_qs(**agg_result: Any) -> MagicMock:
    qs = MagicMock()
    qs.filter.return_value = qs
    qs.exclude.return_value = qs
    qs.annotate.return_value = qs
    qs.values.return_value = qs
    qs.aggregate.return_value = agg_result
    return qs


def test_m67_governance_catalog_migrations_routes_and_openapi() -> None:
    """Verify GOV-015 disabled, zero new perms/migrations, route & OpenAPI v1."""
    assert settings.LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS is False

    seeded_ind_codes = sorted(
        p.code for p in CANONICAL_PERMISSIONS if p.code.startswith("industryops.")
    )
    assert seeded_ind_codes == sorted(INDUSTRYOPS_DASHBOARD_ANY_PERMISSIONS)
    assert len(seeded_ind_codes) == 7

    # Zero new migrations required by M6.7
    loader = MigrationLoader(None, ignore_no_migrations=True)
    ind_migrations = sorted(
        name for app, name in loader.disk_migrations if app == "industryops"
    )
    assert ind_migrations == [
        "0001_initial",
        "0002_industryops_constraints_rls_and_triggers",
        "0003_mou_predecessor_and_org_scope",
        "0004_student_internship_offered_default",
        "0005_sponsored_project_org_scope",
        "0006_collaboration_outcome_org_scope",
    ]

    match = resolve("/api/v1/industryops/dashboard/")
    assert match.func.view_class is IndustryOpsDashboardView
    assert match.url_name == "industryops-dashboard"

    schema_path = Path(__file__).resolve().parent.parent / "schema" / "openapi-v1.yaml"
    spec = yaml.safe_load(schema_path.read_text(encoding="utf-8"))
    assert "/api/v1/industryops/dashboard/" in spec["paths"]
    dash_path = spec["paths"]["/api/v1/industryops/dashboard/"]
    assert set(dash_path.keys()) == {"get"}
    param_names = {p["name"] for p in dash_path["get"]["parameters"]}
    assert param_names == {
        "campus_id",
        "department_id",
        "date_from",
        "date_to",
        "industry_sector",
    }

    schemas = spec["components"]["schemas"]
    resp_schema = schemas["IndustryOpsDashboardResponse"]
    assert {"as_of_date", "tenant_timezone", "filters", "metrics"}.issubset(
        set(resp_schema["properties"].keys())
    )
    metrics_props = schemas["IndustryOpsDashboardMetrics"]["properties"]
    assert set(metrics_props.keys()) == {
        "companies",
        "mous",
        "internship_opportunities",
        "internship_applications",
        "student_internships",
        "visits",
        "sponsored_projects",
        "expert_sessions",
        "collaboration_outcomes",
    }

    # Zero student-identifying or contact PII keys in any M6.7 dashboard schema
    m67_schema_text = "\n".join(
        yaml.safe_dump(schemas[k])
        for k in schemas
        if k.startswith("IndustryOpsDashboard")
    )
    for forbidden in (
        "student_profile_id",
        "full_name",
        "roll_number",
        "email",
        "phone",
        "aadhaar",
        "date_of_birth",
    ):
        assert forbidden not in m67_schema_text


def test_m67_composite_rbac_across_all_15_roles_and_custom_single_perms() -> None:
    """Verify GOV-015 disabled composite RBAC across all seeded and custom roles."""
    authorized_roles = {
        "institution_owner",
        "institution_admin",
        "university_admin",
        "campus_admin",
        "department_head",
        "faculty_member",
        "research_coordinator",
        "research_director",
        "industry_relations_officer",
        "placement_officer",
        "auditor",
        "read_only_user",
    }
    blocked_roles = {
        "lab_manager",
        "lab_technician",
        "inventory_manager",
        "student_portal_user",
    }
    all_role_slugs = {role_def.slug for role_def in DEFAULT_ROLE_DEFINITIONS}
    assert all_role_slugs == authorized_roles | blocked_roles

    for role_def in DEFAULT_ROLE_DEFINITIONS:
        perms = frozenset(role_def.permission_codes)
        allowed = has_industryops_dashboard_permission(perms)
        if role_def.slug in authorized_roles:
            assert allowed is True, f"Expected {role_def.slug} to access dashboard"
        else:
            assert allowed is False, f"Expected {role_def.slug} blocked with 403"

    # Custom role with analytics.dashboard.view + ANY single industryops.* permission
    for ind_perm in INDUSTRYOPS_DASHBOARD_ANY_PERMISSIONS:
        assert has_industryops_dashboard_permission(
            frozenset({INDUSTRYOPS_DASHBOARD_ANCHOR_PERMISSION, ind_perm})
        )
        # Missing anchor analytics.dashboard.view must fail closed
        assert not has_industryops_dashboard_permission(frozenset({ind_perm}))

    # analytics.dashboard.view alone or paired with non-industryops perms fails closed
    assert not has_industryops_dashboard_permission(
        frozenset({"analytics.dashboard.view"})
    )
    assert not has_industryops_dashboard_permission(
        frozenset(
            {
                "analytics.dashboard.view",
                "researchops.projects.view",
                "labops.assets.view",
            }
        )
    )
    assert not has_industryops_dashboard_permission(None)
    assert not has_industryops_dashboard_permission(frozenset())

    with pytest.raises(PermissionDeniedDomainError):
        assert_can_view_industryops_dashboard(frozenset({"analytics.dashboard.view"}))


def test_m67_percent_ratio_and_fail_closed_service_guards() -> None:
    """Verify safe 0.00 division and fail-closed tenant_context / scope checks."""
    assert _percent_2dp(0, 0) == Decimal("0.00")
    assert _percent_2dp(0, 5) == Decimal("0.00")
    assert _percent_2dp(1, 3) == Decimal("33.33")
    assert _percent_2dp(2, 3) == Decimal("66.67")
    assert _percent_2dp(3, 4) == Decimal("75.00")

    tenant_id = uuid.uuid4()
    with pytest.raises(TenantContextMissingError):
        get_industryops_dashboard_summary(
            tenant_id=tenant_id,
            scope=_make_scope(tenant_id=tenant_id),
            caller_permissions=frozenset(
                {"analytics.dashboard.view", "industryops.companies.view"}
            ),
        )

    mock_conn = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()
    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tenant_id),
        pytest.raises(PermissionDeniedDomainError),
    ):
        get_industryops_dashboard_summary(
            tenant_id=tenant_id,
            scope=None,
            caller_permissions=frozenset(
                {"analytics.dashboard.view", "industryops.companies.view"}
            ),
        )


def test_m67_offline_service_sponsorship_redaction_and_date_validation() -> None:
    """Verify M6-PO-10-A4 financial redaction, 60d cutoff, and input validation."""
    tenant_id = uuid.uuid4()
    scope = _make_scope(tenant_id=tenant_id, scope_level=ScopeLevel.TENANT)
    mock_conn = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()

    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tenant_id),
    ):
        with pytest.raises(ValidationDomainError):
            get_industryops_dashboard_summary(
                tenant_id=tenant_id,
                scope=scope,
                caller_permissions=frozenset(
                    {"analytics.dashboard.view", "industryops.companies.view"}
                ),
                date_from=date(2026, 5, 10),
                date_to=date(2026, 5, 1),
            )

        with pytest.raises(ValidationDomainError):
            get_industryops_dashboard_summary(
                tenant_id=tenant_id,
                scope=scope,
                caller_permissions=frozenset(
                    {"analytics.dashboard.view", "industryops.companies.view"}
                ),
                industry_sector="X" * (MAX_DASHBOARD_SECTOR_LENGTH + 1),
            )

        # Mock all 9 model managers cleanly for both redacted & authorized callers
        comp_mgr = _mock_aggregate_qs(
            total=4, active_partners=3, prospect=1, inactive=0
        )
        mou_mgr = _mock_aggregate_qs(
            active_count=2, expiring_soon_status_count=1, expiring_next_60d_count=1
        )
        opp_mgr = _mock_aggregate_qs(open_count=2, total_openings=7)
        app_mgr = _mock_aggregate_qs(
            applied=1, shortlisted=1, selected=2, rejected=0, withdrawn=2
        )
        intern_mgr = _mock_aggregate_qs(
            offered_count=1,
            active_count=2,
            completed_count=1,
            dropped_count=0,
            ppo_count=1,
        )
        sp_mgr_redacted = _mock_aggregate_qs(
            proposed_count=1, active_count=2, completed_count=1
        )
        sp_mgr_visible = _mock_aggregate_qs(
            proposed_count=1,
            active_count=2,
            completed_count=1,
            total_amount_paise=450000,
        )
        visit_mgr = _mock_aggregate_qs(
            planned_count=1, completed_count=2, cancelled_count=1, total_participants=18
        )
        sess_mgr = _mock_aggregate_qs(
            scheduled_count=1, completed_count=1, cancelled_count=0, total_attendees=35
        )
        out_mgr = _mock_aggregate_qs(
            **{
                str(t): (1 if t == CollaborationOutcomeType.LAB_SETUP else 0)
                for t in CollaborationOutcomeType.values
            }
        )

        # 2026-06-14T20:00Z is 2026-06-15 in Asia/Kolkata (+05:30)
        fixed_now = datetime(2026, 6, 14, 20, 0, tzinfo=UTC)

        with (
            patch(
                "apps.industryops.services.dashboard.resolve_tenant_timezone",
                return_value=ZoneInfo("Asia/Kolkata"),
            ),
            patch(
                "apps.industryops.services.dashboard.Company.objects.for_tenant",
                return_value=comp_mgr,
            ),
            patch(
                "apps.industryops.services.dashboard.MouAgreement.objects.for_tenant",
                return_value=mou_mgr,
            ),
            patch(
                "apps.industryops.services.dashboard.InternshipOpportunity.objects.for_tenant",
                return_value=opp_mgr,
            ),
            patch(
                "apps.industryops.services.dashboard.InternshipApplication.objects.for_tenant",
                return_value=app_mgr,
            ),
            patch(
                "apps.industryops.services.dashboard.StudentInternship.objects.for_tenant",
                return_value=intern_mgr,
            ),
            patch(
                "apps.industryops.services.dashboard.SponsoredProject.objects.for_tenant",
                return_value=sp_mgr_redacted,
            ),
            patch(
                "apps.industryops.services.dashboard.FacultyIndustryVisit.objects.for_tenant",
                return_value=visit_mgr,
            ),
            patch(
                "apps.industryops.services.dashboard.ExpertSession.objects.for_tenant",
                return_value=sess_mgr,
            ),
            patch(
                "apps.industryops.services.dashboard.CollaborationOutcome.objects.for_tenant",
                return_value=out_mgr,
            ),
        ):
            redacted_summary = get_industryops_dashboard_summary(
                tenant_id=tenant_id,
                scope=scope,
                caller_permissions=frozenset(
                    {"analytics.dashboard.view", "industryops.companies.view"}
                ),
                caller_roles=("auditor",),
                industry_sector="   ",
                now_dt=fixed_now,
            )

        assert redacted_summary.as_of_date == date(2026, 6, 15)
        assert redacted_summary.tenant_timezone == "Asia/Kolkata"
        assert redacted_summary.filters.industry_sector is None
        assert redacted_summary.metrics.sponsored_projects.total_count == 4
        assert (
            redacted_summary.metrics.sponsored_projects.sponsorship_amounts_visible
            is False
        )
        assert redacted_summary.metrics.sponsored_projects.total_amount_paise is None
        # Sum should NOT even be passed into aggregate() when unauthorized
        assert "total_amount_paise" not in sp_mgr_redacted.aggregate.call_args.kwargs
        assert (
            redacted_summary.metrics.internship_applications.selection_rate_percent
            == Decimal("50.00")
        )

        with (
            patch(
                "apps.industryops.services.dashboard.resolve_tenant_timezone",
                return_value=ZoneInfo("Asia/Kolkata"),
            ),
            patch(
                "apps.industryops.services.dashboard.Company.objects.for_tenant",
                return_value=comp_mgr,
            ),
            patch(
                "apps.industryops.services.dashboard.MouAgreement.objects.for_tenant",
                return_value=mou_mgr,
            ),
            patch(
                "apps.industryops.services.dashboard.InternshipOpportunity.objects.for_tenant",
                return_value=opp_mgr,
            ),
            patch(
                "apps.industryops.services.dashboard.InternshipApplication.objects.for_tenant",
                return_value=app_mgr,
            ),
            patch(
                "apps.industryops.services.dashboard.StudentInternship.objects.for_tenant",
                return_value=intern_mgr,
            ),
            patch(
                "apps.industryops.services.dashboard.SponsoredProject.objects.for_tenant",
                return_value=sp_mgr_visible,
            ),
            patch(
                "apps.industryops.services.dashboard.FacultyIndustryVisit.objects.for_tenant",
                return_value=visit_mgr,
            ),
            patch(
                "apps.industryops.services.dashboard.ExpertSession.objects.for_tenant",
                return_value=sess_mgr,
            ),
            patch(
                "apps.industryops.services.dashboard.CollaborationOutcome.objects.for_tenant",
                return_value=out_mgr,
            ),
        ):
            visible_summary = get_industryops_dashboard_summary(
                tenant_id=tenant_id,
                scope=scope,
                caller_permissions=frozenset(
                    {
                        "analytics.dashboard.view",
                        "industryops.sponsored_projects.manage",
                    }
                ),
                caller_roles=("industry_relations_officer",),
                now_dt=fixed_now,
            )

        assert (
            visible_summary.metrics.sponsored_projects.sponsorship_amounts_visible
            is True
        )
        assert visible_summary.metrics.sponsored_projects.total_amount_paise == 450000
        assert isinstance(
            visible_summary.metrics.sponsored_projects.total_amount_paise, int
        )
        assert MOU_EXPIRY_DASHBOARD_LOOKAHEAD_DAYS == 60


def test_m67_view_http_dispatch_validation_rbac_and_read_only_methods() -> None:
    """Verify DRF dispatch for query validation, composite RBAC, grace period & 405."""
    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    scope = _make_scope(tenant_id=tenant_id)
    factory = APIRequestFactory()
    view = IndustryOpsDashboardView.as_view()

    active_sub = SubscriptionAccessState(
        status=SubscriptionStatus.ACTIVE,
        is_write_restricted=False,
        grace_period_days=7,
        expires_at=None,
        grace_ends_at=None,
    )
    expired_sub = SubscriptionAccessState(
        status=SubscriptionStatus.EXPIRED_RESTRICTED,
        is_write_restricted=True,
        grace_period_days=7,
        expires_at=None,
        grace_ends_at=None,
    )

    # LabOps-only role blocked cleanly with 403
    req_labops = _bind_request(
        factory.get("/api/v1/industryops/dashboard/"),
        tenant_id=tenant_id,
        user_id=user_id,
        scope=scope,
    )
    with _offline_dispatch(
        tenant_id=tenant_id,
        perms=frozenset({"analytics.dashboard.view", "labops.assets.view"}),
        sub_state=active_sub,
    ):
        resp = view(req_labops)
    assert resp.status_code == 403

    # IndustryOps-only permission without analytics.dashboard.view blocked with 403
    req_no_anchor = _bind_request(
        factory.get("/api/v1/industryops/dashboard/"),
        tenant_id=tenant_id,
        user_id=user_id,
        scope=scope,
    )
    with _offline_dispatch(
        tenant_id=tenant_id,
        perms=frozenset({"industryops.companies.manage"}),
        sub_state=active_sub,
    ):
        assert view(req_no_anchor).status_code == 403

    # Unsupported query parameter, malformed UUID, invalid date -> 400
    for bad_url in (
        "/api/v1/industryops/dashboard/?unexpected=1",
        "/api/v1/industryops/dashboard/?campus_id=not-a-uuid",
        "/api/v1/industryops/dashboard/?department_id=not-a-uuid",
        "/api/v1/industryops/dashboard/?date_from=2026-99-01",
        "/api/v1/industryops/dashboard/?date_to=invalid",
    ):
        req_bad = _bind_request(
            factory.get(bad_url), tenant_id=tenant_id, user_id=user_id, scope=scope
        )
        with _offline_dispatch(
            tenant_id=tenant_id,
            perms=frozenset({"analytics.dashboard.view", "industryops.companies.view"}),
            sub_state=active_sub,
        ):
            assert view(req_bad).status_code == 400, bad_url

    # Write verbs disallowed -> 405
    for method_call in (
        factory.post("/api/v1/industryops/dashboard/", {}, format="json"),
        factory.patch("/api/v1/industryops/dashboard/", {}, format="json"),
        factory.delete("/api/v1/industryops/dashboard/"),
    ):
        req_verb = _bind_request(
            method_call, tenant_id=tenant_id, user_id=user_id, scope=scope
        )
        with _offline_dispatch(
            tenant_id=tenant_id,
            perms=frozenset(
                {"analytics.dashboard.view", "industryops.companies.manage"}
            ),
            sub_state=active_sub,
        ):
            assert view(req_verb).status_code == 405

    # Read-only grace/expired state succeeds cleanly -> 200
    req_ok = _bind_request(
        factory.get("/api/v1/industryops/dashboard/?industry_sector=FinTech"),
        tenant_id=tenant_id,
        user_id=user_id,
        scope=scope,
    )
    stub_summary = IndustryOpsDashboardSummary(
        as_of_date=date(2026, 6, 15),
        tenant_timezone="Asia/Kolkata",
        filters=MagicMock(
            campus_id=None,
            department_id=None,
            date_from=None,
            date_to=None,
            industry_sector="FinTech",
            scope_level=ScopeLevel.TENANT,
        ),
        metrics=MagicMock(
            companies=MagicMock(total=1, active_partners=1, prospect=0, inactive=0),
            mous=MagicMock(
                active_count=0, expiring_soon_status_count=0, expiring_next_60d_count=0
            ),
            internship_opportunities=MagicMock(open_count=0, total_openings=0),
            internship_applications=MagicMock(
                total=0,
                applied=0,
                shortlisted=0,
                selected=0,
                rejected=0,
                withdrawn=0,
                selection_rate_percent=Decimal("0.00"),
            ),
            student_internships=MagicMock(
                offered_count=0,
                active_count=0,
                completed_count=0,
                dropped_count=0,
                ppo_count=0,
            ),
            visits=MagicMock(
                total_count=0,
                planned_count=0,
                completed_count=0,
                cancelled_count=0,
                total_participants=0,
            ),
            sponsored_projects=MagicMock(
                total_count=0,
                proposed_count=0,
                active_count=0,
                completed_count=0,
                sponsorship_amounts_visible=False,
                total_amount_paise=None,
            ),
            expert_sessions=MagicMock(
                total_count=0,
                scheduled_count=0,
                completed_count=0,
                cancelled_count=0,
                total_attendees=0,
            ),
            collaboration_outcomes=MagicMock(
                total_count=0,
                by_type={str(t): 0 for t in CollaborationOutcomeType.values},
            ),
        ),
    )
    with (
        _offline_dispatch(
            tenant_id=tenant_id,
            perms=frozenset({"analytics.dashboard.view", "industryops.companies.view"}),
            sub_state=expired_sub,
        ),
        patch(
            "apps.industryops.views.get_industryops_dashboard_summary",
            return_value=stub_summary,
        ),
    ):
        resp_ok = view(req_ok)
    assert resp_ok.status_code == 200
    assert resp_ok.data["metrics"]["companies"]["total"] == 1
    assert (
        IndustryOpsDashboardResponseSerializer(stub_summary).data["as_of_date"]
        == "2026-06-15"
    )


def test_m67_student_profile_scope_and_owned_only_offline() -> None:
    """Verify student_profile scoping & OWNED_ONLY rules offline."""
    tenant_id = uuid.uuid4()
    c1, c2 = uuid.uuid4(), uuid.uuid4()
    d1, d2 = uuid.uuid4(), uuid.uuid4()
    m_own_id = uuid.uuid4()
    m_other_id = uuid.uuid4()
    stu_in_1 = uuid.uuid4()
    stu_in_2 = uuid.uuid4()
    stu_out_c2 = uuid.uuid4()

    mock_conn = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()

    # 1. DEPARTMENT scope: in-scope students accepted regardless of opp dept,
    #    out-of-scope students excluded; opp filter never applied to apps/interns
    dept_scope = _make_scope(
        tenant_id=tenant_id, scope_level=ScopeLevel.DEPARTMENT, campus_id=c1, dept_id=d1
    )
    app_rows = [
        ("SELECTED", stu_in_1, m_other_id),
        ("APPLIED", stu_in_2, m_other_id),
        ("SHORTLISTED", stu_out_c2, m_other_id),
    ]
    intern_rows = [
        ("IN_PROGRESS", False, stu_in_1),
        ("COMPLETED", True, stu_in_1),
        ("OFFERED", False, stu_out_c2),
    ]
    app_qs_dept = _mock_aggregate_qs()
    app_qs_dept.values_list.return_value = app_rows
    intern_qs_dept = _mock_aggregate_qs()
    intern_qs_dept.values_list.return_value = intern_rows

    student_map = {
        stu_in_1: (c1, d1),
        stu_in_2: (c1, d1),
        stu_out_c2: (c2, d2),
    }

    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tenant_id),
        patch(
            "apps.industryops.services.dashboard.resolve_tenant_timezone",
            return_value=ZoneInfo("UTC"),
        ),
        patch(
            "apps.industryops.services.dashboard.Company.objects.for_tenant",
            return_value=_mock_aggregate_qs(
                total=0, active_partners=0, prospect=0, inactive=0
            ),
        ),
        patch(
            "apps.industryops.services.dashboard.MouAgreement.objects.for_tenant",
            return_value=_mock_aggregate_qs(
                active_count=0, expiring_soon_status_count=0, expiring_next_60d_count=0
            ),
        ),
        patch(
            "apps.industryops.services.dashboard.InternshipOpportunity.objects.for_tenant",
            return_value=_mock_aggregate_qs(open_count=0, total_openings=0),
        ),
        patch(
            "apps.industryops.services.dashboard.InternshipApplication.objects.for_tenant",
            return_value=app_qs_dept,
        ),
        patch(
            "apps.industryops.services.dashboard.StudentInternship.objects.for_tenant",
            return_value=intern_qs_dept,
        ),
        patch(
            "apps.industryops.services.dashboard.SponsoredProject.objects.for_tenant",
            return_value=_mock_aggregate_qs(
                proposed_count=0, active_count=0, completed_count=0
            ),
        ),
        patch(
            "apps.industryops.services.dashboard.FacultyIndustryVisit.objects.for_tenant",
            return_value=_mock_aggregate_qs(
                planned_count=0,
                completed_count=0,
                cancelled_count=0,
                total_participants=0,
            ),
        ),
        patch(
            "apps.industryops.services.dashboard.ExpertSession.objects.for_tenant",
            return_value=_mock_aggregate_qs(
                scheduled_count=0,
                completed_count=0,
                cancelled_count=0,
                total_attendees=0,
            ),
        ),
        patch(
            "apps.industryops.services.dashboard.CollaborationOutcome.objects.for_tenant",
            return_value=_mock_aggregate_qs(
                **{str(t): 0 for t in CollaborationOutcomeType.values}
            ),
        ),
        patch(
            "apps.industryops.services.dashboard.map_student_profiles_scope_info_for_industryops",
            return_value=student_map,
        ),
    ):
        dept_summary = get_industryops_dashboard_summary(
            tenant_id=tenant_id,
            scope=dept_scope,
            caller_permissions=frozenset(
                {"analytics.dashboard.view", "industryops.internships.manage"}
            ),
            caller_roles=("department_head",),
        )
    assert dept_summary.metrics.internship_applications.total == 2
    assert dept_summary.metrics.internship_applications.selected == 1
    assert dept_summary.metrics.internship_applications.applied == 1
    assert (
        dept_summary.metrics.internship_applications.selection_rate_percent
        == Decimal("50.00")
    )
    assert dept_summary.metrics.student_internships.active_count == 1
    assert dept_summary.metrics.student_internships.completed_count == 1
    assert dept_summary.metrics.student_internships.offered_count == 0
    assert dept_summary.metrics.student_internships.ppo_count == 1

    # 2. OWNED_ONLY: StudentInternship stays fail-closed without querying ORM,
    #    while actor-owned entities filter by actor FK & student/org bounds
    owned_scope = _make_scope(
        tenant_id=tenant_id,
        membership_id=m_own_id,
        scope_level=ScopeLevel.OWNED_ONLY,
        campus_id=c1,
        dept_id=d1,
    )
    opp_mgr_own = _mock_aggregate_qs(open_count=1, total_openings=3)
    app_mgr_own = _mock_aggregate_qs()
    app_mgr_own.values_list.return_value = [
        ("SELECTED", stu_in_1, m_own_id),
        ("APPLIED", stu_in_2, m_other_id),
        ("REJECTED", stu_out_c2, m_own_id),
    ]
    intern_mgr_own = _mock_aggregate_qs()
    sp_mgr_own = _mock_aggregate_qs(
        proposed_count=1, active_count=1, completed_count=0, total_amount_paise=250_000
    )
    out_mgr_own = _mock_aggregate_qs(
        **{
            str(t): (2 if t == CollaborationOutcomeType.CONSULTANCY else 0)
            for t in CollaborationOutcomeType.values
        }
    )

    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tenant_id),
        patch(
            "apps.industryops.services.dashboard.resolve_tenant_timezone",
            return_value=ZoneInfo("UTC"),
        ),
        patch(
            "apps.industryops.services.dashboard.Company.objects.for_tenant",
            return_value=_mock_aggregate_qs(
                total=0, active_partners=0, prospect=0, inactive=0
            ),
        ),
        patch(
            "apps.industryops.services.dashboard.MouAgreement.objects.for_tenant",
            return_value=_mock_aggregate_qs(
                active_count=0, expiring_soon_status_count=0, expiring_next_60d_count=0
            ),
        ),
        patch(
            "apps.industryops.services.dashboard.InternshipOpportunity.objects.for_tenant",
            return_value=opp_mgr_own,
        ),
        patch(
            "apps.industryops.services.dashboard.InternshipApplication.objects.for_tenant",
            return_value=app_mgr_own,
        ),
        patch(
            "apps.industryops.services.dashboard.StudentInternship.objects.for_tenant",
            return_value=intern_mgr_own,
        ),
        patch(
            "apps.industryops.services.dashboard.SponsoredProject.objects.for_tenant",
            return_value=sp_mgr_own,
        ),
        patch(
            "apps.industryops.services.dashboard.FacultyIndustryVisit.objects.for_tenant",
            return_value=_mock_aggregate_qs(
                planned_count=0,
                completed_count=0,
                cancelled_count=0,
                total_participants=0,
            ),
        ),
        patch(
            "apps.industryops.services.dashboard.ExpertSession.objects.for_tenant",
            return_value=_mock_aggregate_qs(
                scheduled_count=0,
                completed_count=0,
                cancelled_count=0,
                total_attendees=0,
            ),
        ),
        patch(
            "apps.industryops.services.dashboard.CollaborationOutcome.objects.for_tenant",
            return_value=out_mgr_own,
        ),
        patch(
            "apps.industryops.services.dashboard.map_student_profiles_scope_info_for_industryops",
            return_value=student_map,
        ),
    ):
        own_summary = get_industryops_dashboard_summary(
            tenant_id=tenant_id,
            scope=owned_scope,
            caller_permissions=frozenset(
                {
                    "analytics.dashboard.view",
                    "industryops.sponsored_projects.manage",
                    "industryops.outcomes.manage",
                }
            ),
        )

    intern_mgr_own.aggregate.assert_not_called()
    intern_mgr_own.values_list.assert_not_called()
    sp_mgr_own.aggregate.assert_not_called()
    out_mgr_own.aggregate.assert_not_called()
    opp_mgr_own.filter.assert_any_call(
        created_by_membership_id=m_own_id, department_id__isnull=False
    )
    app_mgr_own.filter.assert_any_call(recorded_by_membership_id=m_own_id)
    assert own_summary.metrics.internship_opportunities.open_count == 1
    assert own_summary.metrics.internship_applications.total == 1
    assert own_summary.metrics.internship_applications.selected == 1
    assert own_summary.metrics.student_internships.active_count == 0
    assert own_summary.metrics.student_internships.completed_count == 0
    assert own_summary.metrics.sponsored_projects.total_count == 0
    assert own_summary.metrics.sponsored_projects.proposed_count == 0
    assert own_summary.metrics.sponsored_projects.active_count == 0
    assert own_summary.metrics.sponsored_projects.completed_count == 0
    assert own_summary.metrics.sponsored_projects.sponsorship_amounts_visible is False
    assert own_summary.metrics.sponsored_projects.total_amount_paise is None
    assert own_summary.metrics.collaboration_outcomes.total_count == 0
    assert all(
        v == 0 for v in own_summary.metrics.collaboration_outcomes.by_type.values()
    )
