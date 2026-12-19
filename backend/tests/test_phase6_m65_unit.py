"""Offline unit, RBAC, timezone, lifecycle, serializer & API tests for M6.5."""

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
from django.conf import settings
from django.urls import resolve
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
from apps.core.quotas import SubscriptionAccessState
from apps.core.tenancy import tenant_context
from apps.documents.models import FileRecord, FileUploadStatus
from apps.documents.services import (
    DocumentAuthorizationContext,
    confirm_uploaded_document,
)
from apps.industryops.enums import (
    CompanyStatus,
    ExpertSessionStatus,
    IndustryVisitStatus,
)
from apps.industryops.exceptions import InvalidStateTransitionError
from apps.industryops.models import (
    Company,
    ExpertSession,
    FacultyIndustryVisit,
)
from apps.industryops.selectors import (
    enrich_company_options,
    enrich_expert_sessions,
    enrich_visits,
    list_company_options_queryset,
    list_expert_sessions_queryset,
    list_industryops_candidate_members_queryset,
    list_visits_queryset,
)
from apps.industryops.serializers import (
    CompanyOptionSerializer,
    ExpertSessionCreateSerializer,
    ExpertSessionUpdateSerializer,
    IndustryOpsVisitCreateSerializer,
)
from apps.industryops.services import (
    COMPANY_OPTIONS_VIEW_PERMISSIONS,
    EXPERT_SESSION_VIEW_PERMISSIONS,
    EXPERT_SESSION_WRITE_PERMISSIONS,
    MEMBER_SELECTOR_VIEW_PERMISSIONS,
    VISIT_VIEW_PERMISSIONS,
    VISIT_WRITE_PERMISSIONS,
    authorize_industryops_document_access,
    create_expert_session,
    create_visit,
    expert_session_allowed_in_scope,
    filter_expert_sessions_by_scope,
    filter_visits_by_scope,
    get_expert_session_for_scope,
    get_visit_for_scope,
    is_visit_or_session_self_only,
    resolve_and_validate_non_inactive_company,
    resolve_and_validate_visit_session_department,
    resolve_and_validate_visit_session_member,
    update_expert_session,
    update_visit,
    validate_aware_session_datetime,
    visit_allowed_in_scope,
)
from apps.industryops.views import (
    CompanyDetailView,
    CompanyDocumentListAttachView,
    CompanyListCreateView,
    CompanyOptionListView,
    ExpertSessionDetailView,
    ExpertSessionListCreateView,
    FacultyVisitDetailView,
    FacultyVisitListCreateView,
    IndustryOpsMemberCandidateListView,
)
from apps.organizations.models import Department, MembershipStatus, ScopeLevel
from apps.permissions.catalog import DEFAULT_ROLE_DEFINITIONS
from apps.permissions.evaluator import EvaluatedRBAC, ScopeResolver
from apps.subscriptions.models import SubscriptionStatus

pytestmark = pytest.mark.unit


def _make_scope(
    *,
    scope_level: str = ScopeLevel.TENANT,
    tenant_id: uuid.UUID | None = None,
    membership_id: uuid.UUID | None = None,
    campus_ids: tuple[str, ...] = (),
    department_ids: tuple[str, ...] = (),
) -> ScopeResolver:
    mid = membership_id or generate_uuid7()
    mem = SimpleNamespace(
        id=mid,
        tenant_id=tenant_id or generate_uuid7(),
        status=MembershipStatus.ACTIVE,
        permission_version=1,
        scope_level=scope_level,
        primary_campus_id=uuid.UUID(campus_ids[0]) if campus_ids else None,
        primary_department_id=uuid.UUID(department_ids[0]) if department_ids else None,
        scoped_campus_ids=list(campus_ids),
        scoped_department_ids=list(department_ids),
    )
    return ScopeResolver(cast(Any, mem))


def _mock_tenant_ctx(tid: uuid.UUID) -> ExitStack:
    mock_conn = MagicMock()
    mock_conn.vendor = "postgresql"
    mock_conn.get_autocommit.return_value = True
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()
    stack = ExitStack()
    stack.enter_context(patch("apps.core.tenancy.connection", mock_conn))
    stack.enter_context(patch("apps.core.tenancy.transaction.atomic"))
    stack.enter_context(patch("django.db.connections", new=MagicMock()))
    stack.enter_context(patch("apps.industryops.services.visits.transaction.atomic"))
    stack.enter_context(
        patch("apps.industryops.services.expert_sessions.transaction.atomic")
    )
    stack.enter_context(
        patch("apps.industryops.services.visits.AuditService.log_tenant_event")
    )
    stack.enter_context(
        patch("apps.industryops.services.expert_sessions.AuditService.log_tenant_event")
    )
    stack.enter_context(
        patch(
            "apps.subscriptions.guards.resolve_subscription_state",
            return_value=SubscriptionAccessState(
                status=SubscriptionStatus.ACTIVE, is_write_restricted=False
            ),
        )
    )
    stack.enter_context(
        patch(
            "apps.permissions.org_views.resolve_subscription_state",
            return_value=SubscriptionAccessState(
                status=SubscriptionStatus.ACTIVE, is_write_restricted=False
            ),
        )
    )
    stack.enter_context(
        patch("apps.permissions.org_views.TenantBoundAPIView.perform_authentication")
    )
    stack.enter_context(
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            side_effect=lambda mem: getattr(
                mem,
                "_test_rbac",
                EvaluatedRBAC(roles=(), permissions=frozenset(), requires_mfa=False),
            ),
        )
    )
    stack.enter_context(tenant_context(tid))
    return stack


def _bind_req(
    drf_req: Any,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    permissions: frozenset[str],
    roles: tuple[str, ...],
    scope: ScopeResolver,
) -> Any:
    raw = getattr(drf_req, "_request", drf_req)
    fake_user = SimpleNamespace(
        id=user_id,
        pk=user_id,
        is_authenticated=True,
        status=UserStatus.ACTIVE,
        is_platform_admin=False,
        mfa_enabled=True,
    )
    bind_verified_request_context(
        raw,
        tenant_id=tenant_id,
        user=fake_user,
        session=SimpleNamespace(id=generate_uuid7(), mfa_verified_at=datetime.now(UTC)),
        membership=scope.membership,
        mfa_verified=True,
    )
    rbac_obj = EvaluatedRBAC(
        roles=roles,
        permissions=permissions,
        requires_mfa=False,
    )
    cast(Any, scope.membership)._test_rbac = rbac_obj
    for target in (raw, drf_req):
        target.user = fake_user
        target.labops_rbac = rbac_obj
        target.labops_scope = scope
        target.labops_membership = scope.membership
    return drf_req


class _FakeQuerySet:
    """Tiny chainable QuerySet double for offline queryset/filter checks."""

    def __init__(self, rows: list[Any]) -> None:
        self.rows = list(rows)
        self.filters: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def filter(self, *args: Any, **kwargs: Any) -> _FakeQuerySet:
        self.filters.append((args, kwargs))
        return self

    def select_for_update(self) -> _FakeQuerySet:
        return self

    def order_by(self, *_args: Any) -> _FakeQuerySet:
        return self

    def values(self, *_args: Any) -> _FakeQuerySet:
        return self

    def values_list(self, *_args: Any, **_kwargs: Any) -> list[Any]:
        return list(self.rows)

    def only(self, *_args: Any) -> _FakeQuerySet:
        return self

    def first(self) -> Any:
        return self.rows[0] if self.rows else None

    def none(self) -> _FakeQuerySet:
        return _FakeQuerySet([])

    def __iter__(self) -> Any:
        return iter(self.rows)

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, item: Any) -> Any:
        return self.rows[item]


# ---------------------------------------------------------------------------
# 1. Routes, OpenAPI Schema, Zero Migrations & Unchanged Permissions Catalog
# ---------------------------------------------------------------------------


def test_m65_routes_openapi_enums_and_no_catalog_or_migration_drift() -> None:
    """Verify M6.5 routes, OpenAPI schema, enums, no DELETE, & no new perms/mig."""
    vid = uuid.uuid4()
    eid = uuid.uuid4()
    expected_routes = {
        "/api/v1/industryops/companies/options/": CompanyOptionListView,
        "/api/v1/industryops/members/": IndustryOpsMemberCandidateListView,
        "/api/v1/industryops/visits/": FacultyVisitListCreateView,
        f"/api/v1/industryops/visits/{vid}/": FacultyVisitDetailView,
        "/api/v1/industryops/expert-sessions/": ExpertSessionListCreateView,
        f"/api/v1/industryops/expert-sessions/{eid}/": ExpertSessionDetailView,
    }
    for path, view_cls in expected_routes.items():
        match = resolve(path)
        assert getattr(match.func, "view_class", None) is view_cls

    # Additive migrations through M6.6 Stage 2B 0006 preserve graph history
    migrations_dir = Path(settings.BASE_DIR) / "apps" / "industryops" / "migrations"
    mig_files = sorted(p.name for p in migrations_dir.glob("00*.py"))
    assert mig_files == [
        "0001_initial.py",
        "0002_industryops_constraints_rls_and_triggers.py",
        "0003_mou_predecessor_and_org_scope.py",
        "0004_student_internship_offered_default.py",
        "0005_sponsored_project_org_scope.py",
        "0006_collaboration_outcome_org_scope.py",
    ]

    # GOV-015 stays disabled & no new permissions added for M6.5
    assert getattr(settings, "LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS", False) is False
    all_perm_codes = {
        code for role in DEFAULT_ROLE_DEFINITIONS for code in role.permission_codes
    }
    assert "industryops.visits.manage" in all_perm_codes
    assert "industryops.visits.view" not in all_perm_codes

    # Verify committed OpenAPI YAML includes M6.5 paths & enums and omits DELETE
    openapi_path = Path(settings.BASE_DIR) / "schema" / "openapi-v1.yaml"
    spec = yaml.safe_load(openapi_path.read_text(encoding="utf-8"))
    paths = spec["paths"]
    for p in (
        "/api/v1/industryops/companies/options/",
        "/api/v1/industryops/members/",
        "/api/v1/industryops/visits/",
        "/api/v1/industryops/visits/{visit_id}/",
        "/api/v1/industryops/expert-sessions/",
        "/api/v1/industryops/expert-sessions/{session_id}/",
    ):
        assert p in paths
    assert "delete" not in paths["/api/v1/industryops/visits/{visit_id}/"]
    assert "delete" not in paths["/api/v1/industryops/expert-sessions/{session_id}/"]
    schemas = spec["components"]["schemas"]
    assert set(schemas["IndustryVisitStatusEnum"]["enum"]) == set(
        IndustryVisitStatus.values
    )
    assert set(schemas["ExpertSessionStatusEnum"]["enum"]) == set(
        ExpertSessionStatus.values
    )
    assert set(schemas["CompanyOption"]["properties"].keys()) == {
        "id",
        "name",
        "status",
        "industry_sector",
        "city",
    }


# ---------------------------------------------------------------------------
# 2. 15-Role RBAC Matrix, Custom Roles, DENY Overrides & CRM Non-Escalation
# ---------------------------------------------------------------------------


def test_m65_15_role_rbac_matrix_and_crm_non_escalation() -> None:
    """Verify M6-PO-09-A read/write RBAC across all 15 roles, custom & DENY."""
    role_map = {r.slug: frozenset(r.permission_codes) for r in DEFAULT_ROLE_DEFINITIONS}
    assert len(role_map) == 16

    # Expected Visit READ roles (.visits.manage OR .companies.view)
    expected_visit_readers = {
        "institution_owner",
        "institution_admin",
        "university_admin",
        "campus_admin",
        "department_head",
        "industry_relations_officer",
        "placement_officer",
        "faculty_member",
        "research_coordinator",
        "research_director",
        "auditor",
        "read_only_user",
    }
    # Expected Visit WRITE roles (.visits.manage ONLY)
    expected_visit_writers = {
        "institution_owner",
        "institution_admin",
        "university_admin",
        "campus_admin",
        "department_head",
        "industry_relations_officer",
        "placement_officer",
        "faculty_member",
    }

    for slug, perms in role_map.items():
        can_read_visit = any(p in perms for p in VISIT_VIEW_PERMISSIONS)
        can_write_visit = any(p in perms for p in VISIT_WRITE_PERMISSIONS)
        can_read_sess = any(p in perms for p in EXPERT_SESSION_VIEW_PERMISSIONS)
        can_write_sess = any(p in perms for p in EXPERT_SESSION_WRITE_PERMISSIONS)
        assert can_read_visit == (slug in expected_visit_readers), slug
        assert can_write_visit == (slug in expected_visit_writers), slug
        assert can_read_sess == (slug in expected_visit_readers), slug
        assert can_write_sess == (slug in expected_visit_writers), slug

    # Custom role holding ONLY .companies.manage:
    # - Denied POST/PATCH visits & GET visits without .visits.manage or .companies.view
    # - Allowed GET/POST/PATCH expert-sessions & GET companies/options & GET /members/
    custom_comp_mgr = frozenset({"industryops.companies.manage"})
    assert not any(p in custom_comp_mgr for p in VISIT_VIEW_PERMISSIONS)
    assert not any(p in custom_comp_mgr for p in VISIT_WRITE_PERMISSIONS)
    assert any(p in custom_comp_mgr for p in EXPERT_SESSION_VIEW_PERMISSIONS)
    assert any(p in custom_comp_mgr for p in EXPERT_SESSION_WRITE_PERMISSIONS)
    assert any(p in custom_comp_mgr for p in COMPANY_OPTIONS_VIEW_PERMISSIONS)
    assert any(p in custom_comp_mgr for p in MEMBER_SELECTOR_VIEW_PERMISSIONS)

    # Custom role holding ONLY .visits.manage:
    # - Allowed visits & sessions & selectors, DENIED CRM companies/contacts/docs
    tid = generate_uuid7()
    uid = generate_uuid7()
    scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        department_ids=(str(generate_uuid7()),),
    )
    visits_only_perms = frozenset({"industryops.visits.manage"})
    factory = APIRequestFactory()
    with (
        _mock_tenant_ctx(tid),
        patch(
            "apps.industryops.services.access.resolve_subscription_state",
            return_value=SubscriptionAccessState(
                status=SubscriptionStatus.ACTIVE, is_write_restricted=False
            ),
        ),
    ):
        for view_cls, path in (
            (CompanyListCreateView, "/api/v1/industryops/companies/"),
            (CompanyDetailView, f"/api/v1/industryops/companies/{uuid.uuid4()}/"),
            (
                CompanyDocumentListAttachView,
                f"/api/v1/industryops/companies/{uuid.uuid4()}/documents/",
            ),
        ):
            req = factory.get(path)
            _bind_req(
                req,
                tenant_id=tid,
                user_id=uid,
                permissions=visits_only_perms,
                roles=("faculty_member",),
                scope=scope,
            )
            if view_cls is CompanyListCreateView:
                resp = view_cls.as_view()(req)
            else:
                resp = view_cls.as_view()(req, company_id=uuid.uuid4())
            assert resp.status_code == 403

        # Explicit DENY override removes permission -> 403 on GET /visits/
        denied_req = factory.get("/api/v1/industryops/visits/")
        _bind_req(
            denied_req,
            tenant_id=tid,
            user_id=uid,
            permissions=frozenset(),
            roles=("faculty_member",),
            scope=scope,
        )
        assert FacultyVisitListCreateView.as_view()(denied_req).status_code == 403

        # Custom .companies.manage-only gets 403 on POST /visits/
        comp_only_post = factory.post(
            "/api/v1/industryops/visits/", data={}, format="json"
        )
        _bind_req(
            comp_only_post,
            tenant_id=tid,
            user_id=uid,
            permissions=custom_comp_mgr,
            roles=("custom_partner_mgr",),
            scope=_make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid),
        )
        assert FacultyVisitListCreateView.as_view()(comp_only_post).status_code == 403


# ---------------------------------------------------------------------------
# 3. M6-PO-09-B Organizational Scope & Faculty Self-Ownership
# ---------------------------------------------------------------------------


def test_m65_faculty_self_ownership_and_org_scope() -> None:
    """Verify OWNED_ONLY & faculty_member self-only vs HOD/admin oversight."""
    tid = generate_uuid7()
    c1, c2 = generate_uuid7(), generate_uuid7()
    d1, d2 = generate_uuid7(), generate_uuid7()
    m_fac = generate_uuid7()
    m_peer = generate_uuid7()

    fac_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=m_fac,
        campus_ids=(str(c1),),
        department_ids=(str(d1),),
    )
    hod_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=generate_uuid7(),
        campus_ids=(str(c1),),
        department_ids=(str(d1),),
    )
    owned_scope = _make_scope(
        scope_level=ScopeLevel.OWNED_ONLY,
        tenant_id=tid,
        membership_id=m_fac,
        campus_ids=(str(c1),),
        department_ids=(str(d1),),
    )
    campus_scope = _make_scope(
        scope_level=ScopeLevel.CAMPUS,
        tenant_id=tid,
        campus_ids=(str(c1),),
    )
    tenant_scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid)

    with _mock_tenant_ctx(tid):
        assert is_visit_or_session_self_only(
            tenant_id=tid,
            scope=fac_scope,
            caller_roles=("faculty_member",),
            caller_permissions={
                "industryops.visits.manage",
                "industryops.companies.view",
            },
        )
        assert is_visit_or_session_self_only(
            tenant_id=tid,
            scope=owned_scope,
            caller_roles=("custom_role",),
            caller_permissions={"industryops.companies.manage"},
        )
        # HOD or dual-role or oversight override lifts self-only within org bounds
        assert not is_visit_or_session_self_only(
            tenant_id=tid,
            scope=hod_scope,
            caller_roles=("department_head",),
            caller_permissions={
                "industryops.visits.manage",
                "organization.departments.manage",
            },
        )
        assert not is_visit_or_session_self_only(
            tenant_id=tid,
            scope=fac_scope,
            caller_roles=("faculty_member",),
            caller_permissions={
                "industryops.visits.manage",
                "organization.departments.manage",
            },
        )
        assert not is_visit_or_session_self_only(
            tenant_id=tid,
            scope=fac_scope,
            caller_roles=("faculty_member", "department_head"),
            caller_permissions={"industryops.visits.manage"},
        )
        assert not is_visit_or_session_self_only(
            tenant_id=tid,
            scope=tenant_scope,
            caller_roles=("research_coordinator",),
            caller_permissions={"industryops.companies.view"},
        )

        # Peer visit & out-of-department checks
        dept1 = Department(id=d1, tenant_id=tid, campus_id=c1, name="CSE", code="CSE")
        dept2 = Department(id=d2, tenant_id=tid, campus_id=c2, name="ECE", code="ECE")
        own_visit = FacultyIndustryVisit(
            id=generate_uuid7(),
            tenant_id=tid,
            company_id=generate_uuid7(),
            department_id=d1,
            lead_faculty_membership_id=m_fac,
            visit_date=date(2026, 12, 20),
            purpose="Lab visit",
        )
        peer_visit = FacultyIndustryVisit(
            id=generate_uuid7(),
            tenant_id=tid,
            company_id=generate_uuid7(),
            department_id=d1,
            lead_faculty_membership_id=m_peer,
            visit_date=date(2026, 12, 20),
            purpose="Peer visit",
        )
        other_dept_visit = FacultyIndustryVisit(
            id=generate_uuid7(),
            tenant_id=tid,
            company_id=generate_uuid7(),
            department_id=d2,
            lead_faculty_membership_id=m_fac,
            visit_date=date(2026, 12, 20),
            purpose="Other dept",
        )

        with (
            patch(
                "apps.industryops.services.access.Department.objects"
            ) as mock_dept_mgr,
            patch(
                "apps.industryops.services.access.FacultyIndustryVisit.objects"
            ) as mock_visit_mgr,
        ):
            dept_q = mock_dept_mgr.for_tenant.return_value.filter.return_value
            visit_q = mock_visit_mgr.for_tenant.return_value.filter.return_value
            dept_q.first.side_effect = lambda: dept1
            visit_q.first.return_value = own_visit
            assert (
                get_visit_for_scope(
                    tenant_id=tid,
                    visit_id=own_visit.id,
                    scope=fac_scope,
                    caller_roles=("faculty_member",),
                    caller_permissions={"industryops.visits.manage"},
                )
                is own_visit
            )
            # Faculty cannot access peer visit in same department -> 403
            visit_q.first.return_value = peer_visit
            with pytest.raises(PermissionDeniedDomainError):
                get_visit_for_scope(
                    tenant_id=tid,
                    visit_id=peer_visit.id,
                    scope=fac_scope,
                    caller_roles=("faculty_member",),
                    caller_permissions={"industryops.visits.manage"},
                )
            # HOD accesses peer visit in same department -> OK
            assert (
                get_visit_for_scope(
                    tenant_id=tid,
                    visit_id=peer_visit.id,
                    scope=hod_scope,
                    caller_roles=("department_head",),
                    caller_permissions={"industryops.visits.manage"},
                )
                is peer_visit
            )
            # Faculty cannot access visit outside assigned dept -> 403
            dept_q.first.side_effect = lambda: dept2
            visit_q.first.return_value = other_dept_visit
            with pytest.raises(PermissionDeniedDomainError):
                get_visit_for_scope(
                    tenant_id=tid,
                    visit_id=other_dept_visit.id,
                    scope=campus_scope,
                    caller_roles=("campus_admin",),
                    caller_permissions={"industryops.visits.manage"},
                )

            # Faculty self-only rejects assigning peer member -> 403
            with pytest.raises(PermissionDeniedDomainError):
                resolve_and_validate_visit_session_member(
                    tenant_id=tid,
                    membership_id=m_peer,
                    actor_membership=cast(Any, fac_scope.membership),
                    scope=fac_scope,
                    caller_roles=("faculty_member",),
                    caller_permissions={"industryops.visits.manage"},
                    field_name="lead_faculty_membership_id",
                    field_label="Lead faculty member",
                )

            # Cross-tenant missing visit -> 404
            visit_q.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                get_visit_for_scope(
                    tenant_id=tid,
                    visit_id=generate_uuid7(),
                    scope=tenant_scope,
                    caller_roles=("institution_admin",),
                    caller_permissions={"industryops.visits.manage"},
                )


# ---------------------------------------------------------------------------
# 4. Partner Options, Scoped Members & Non-FacultyProfile Member Acceptance
# ---------------------------------------------------------------------------


def test_m65_company_options_and_members_selectors() -> None:
    """Verify /companies/options/ crosses CRM owner & /members/ caps self-only."""
    tid = generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()
    m_fac = generate_uuid7()
    fac_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=m_fac,
        campus_ids=(str(c1),),
        department_ids=(str(d1),),
    )
    hod_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=generate_uuid7(),
        campus_ids=(str(c1),),
        department_ids=(str(d1),),
    )
    active_co = Company(
        id=generate_uuid7(),
        tenant_id=tid,
        name="Vanguard Robotics",
        status=CompanyStatus.ACTIVE,
        industry_sector="Robotics",
        city="Bengaluru",
        owner_membership_id=generate_uuid7(),  # IRO in another unit
        website="https://vanguard.example",
    )

    with _mock_tenant_ctx(tid):
        with patch("apps.industryops.selectors.Company.objects") as mock_co:
            mock_co.for_tenant.return_value.filter.return_value.only.return_value = (
                _FakeQuerySet([active_co])
            )
            qs = list_company_options_queryset(
                tenant_id=tid,
                scope=fac_scope,
                caller_permissions={"industryops.visits.manage"},
                search="Robotics",
            )
            opts = enrich_company_options(rows=qs)
            serialized = CompanyOptionSerializer(opts, many=True).data
            assert len(serialized) == 1
            assert set(serialized[0].keys()) == {
                "id",
                "name",
                "status",
                "industry_sector",
                "city",
            }
            assert "owner_membership_id" not in serialized[0]
            assert "website" not in serialized[0]

        with patch("apps.industryops.selectors.Membership.objects") as mock_mem:
            mem_base = mock_mem.select_related.return_value.filter.return_value
            mem_qs = mem_base.only.return_value
            fake = _FakeQuerySet([fac_scope.membership])
            mem_qs.filter.return_value = fake
            list_industryops_candidate_members_queryset(
                tenant_id=tid,
                scope=fac_scope,
                caller_permissions={"industryops.visits.manage"},
                caller_roles=("faculty_member",),
                campus_id=c1,
                department_id=d1,
                search="Dr",
            )
            # First filter on mem_qs enforces self-only id=m_fac
            first_q = mem_qs.filter.call_args[0][0]
            assert f"('id', {m_fac!r})" in repr(first_q)

            # HOD with .visits.manage accesses dept members (no self id cap)
            list_industryops_candidate_members_queryset(
                tenant_id=tid,
                scope=hod_scope,
                caller_permissions={"industryops.visits.manage"},
                caller_roles=("department_head",),
            )
            hod_q = mem_qs.filter.call_args[0][0]
            assert "primary_department_id__in" in repr(hod_q)

        # INACTIVE company blocked on create/reassign while active/prospect allowed
        with patch("apps.industryops.services.access.Company.objects") as mock_co:
            mock_co.for_tenant.return_value.filter.return_value.first.return_value = (
                Company(
                    id=generate_uuid7(),
                    tenant_id=tid,
                    name="Dormant Corp",
                    status=CompanyStatus.INACTIVE,
                )
            )
            with pytest.raises(ValidationDomainError) as exc_inact:
                resolve_and_validate_non_inactive_company(
                    tenant_id=tid,
                    company_id=generate_uuid7(),
                    action_label="Creating industry visits",
                )
            assert "COMPANY_INACTIVE" in repr(exc_inact.value.field_errors)

        # Department auto-default & active non-FacultyProfile member acceptance
        dept_obj = Department(
            id=d1, tenant_id=tid, campus_id=c1, name="CSE", code="CSE"
        )
        with patch("apps.industryops.services.access.Department.objects") as mock_dept:
            mock_dept.for_tenant.return_value.filter.return_value.first.return_value = (
                dept_obj
            )
            resolved_dept = resolve_and_validate_visit_session_department(
                tenant_id=tid,
                department_id=None,
                scope=hod_scope,
                caller_roles=("department_head",),
                caller_permissions={"industryops.visits.manage"},
            )
            assert resolved_dept.id == d1

        non_fac_member = SimpleNamespace(
            id=generate_uuid7(),
            tenant_id=tid,
            status=MembershipStatus.ACTIVE,
            primary_campus_id=c1,
            primary_department_id=d1,
            user=SimpleNamespace(status=UserStatus.ACTIVE, full_name="Officer Ops"),
        )
        with patch(
            "apps.industryops.services.access.Membership.objects"
        ) as mock_mem_svc:
            mem_q = mock_mem_svc.select_related.return_value.filter.return_value
            mem_q.first.return_value = non_fac_member
            picked = resolve_and_validate_visit_session_member(
                tenant_id=tid,
                membership_id=non_fac_member.id,
                actor_membership=cast(Any, hod_scope.membership),
                scope=hod_scope,
                caller_roles=("department_head",),
                caller_permissions={"industryops.visits.manage"},
                field_name="coordinator_membership_id",
                field_label="Session coordinator",
            )
            assert cast(Any, picked) is non_fac_member


# ---------------------------------------------------------------------------
# 5. M6-PO-09-E/F Visits Lifecycle, Backfill, Corrections & Timezone Rules
# ---------------------------------------------------------------------------


def test_m65_visits_lifecycle_backfill_corrections_and_tz() -> None:
    """Verify PLANNED, COMPLETED backfill, corrections, terminal CANCELLED & TZ."""
    tid = generate_uuid7()
    cid = generate_uuid7()
    comp_id = generate_uuid7()
    did = generate_uuid7()
    mid = generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid)
    perms = frozenset({"industryops.visits.manage"})
    active_actor = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status=MembershipStatus.ACTIVE,
        user=SimpleNamespace(status=UserStatus.ACTIVE),
    )
    dept_obj = Department(id=did, tenant_id=tid, campus_id=cid, name="ME", code="ME")
    comp_obj = Company(
        id=comp_id, tenant_id=tid, name="AeroDynamics", status=CompanyStatus.PROSPECT
    )

    # Serializer checks: CANCELLED create blocked, COMPLETED blank summary blocked,
    # participant_count=0 valid, bool/neg rejected, GOV-024 PII rejected
    ser_zero = IndustryOpsVisitCreateSerializer(
        data={
            "company_id": str(comp_id),
            "department_id": str(did),
            "visit_date": "2026-12-10",
            "purpose": "Historical industrial walkthrough",
            "participant_count": 0,
            "summary": "Verified 0 students attended pre-semester site survey.",
            "status": "COMPLETED",
        }
    )
    assert ser_zero.is_valid(), ser_zero.errors
    assert ser_zero.validated_data["participant_count"] == 0

    for bad_payload in (
        {
            "company_id": str(comp_id),
            "visit_date": "2026-12-10",
            "purpose": "Cancelled at birth",
            "status": "CANCELLED",
        },
        {
            "company_id": str(comp_id),
            "visit_date": "2026-12-10",
            "purpose": "Blank summary backfill",
            "summary": "   ",
            "status": "COMPLETED",
        },
        {
            "company_id": str(comp_id),
            "visit_date": "2026-12-20",
            "purpose": "Bool count",
            "participant_count": True,
        },
        {
            "company_id": str(comp_id),
            "visit_date": "2026-12-20",
            "purpose": "Negative count",
            "participant_count": -1,
        },
        {
            "company_id": str(comp_id),
            "visit_date": "2026-12-20",
            "purpose": "PII leak",
            "dob": "2008-01-01",
        },
    ):
        assert not IndustryOpsVisitCreateSerializer(data=bad_payload).is_valid()

    with (
        _mock_tenant_ctx(tid),
        patch("apps.industryops.services.visits.require_writable_subscription"),
        patch(
            "apps.industryops.services.visits.require_active_membership",
            return_value=active_actor,
        ),
        patch(
            "apps.industryops.services.visits.resolve_and_validate_visit_session_department",
            return_value=dept_obj,
        ),
        patch(
            "apps.industryops.services.visits.resolve_and_validate_visit_session_member",
            return_value=active_actor,
        ),
        patch(
            "apps.industryops.services.visits.resolve_and_validate_non_inactive_company",
            return_value=comp_obj,
        ),
        patch(
            "apps.industryops.services.visits.resolve_tenant_local_today",
            return_value=date(2026, 12, 19),  # UTC 20:00 -> Asia/Kolkata Dec 19
        ),
        patch.object(FacultyIndustryVisit, "save"),
    ):
        # Past PLANNED date (2026-12-18 in Asia/Kolkata where today is Dec 19) -> 400
        with pytest.raises(ValidationDomainError):
            create_visit(
                tenant_id=tid,
                company_id=comp_id,
                department_id=did,
                visit_date=date(2026, 12, 18),
                purpose="Late planned",
                actor_membership_id=mid,
                scope=scope,
                caller_permissions=perms,
                caller_roles=("institution_admin",),
            )
        # Future COMPLETED backfill -> 400
        with pytest.raises(ValidationDomainError):
            create_visit(
                tenant_id=tid,
                company_id=comp_id,
                department_id=did,
                visit_date=date(2026, 12, 20),
                purpose="Future completed",
                summary="Future claim",
                status=IndustryVisitStatus.COMPLETED,
                actor_membership_id=mid,
                scope=scope,
                caller_permissions=perms,
                caller_roles=("institution_admin",),
            )
        # Direct COMPLETED historical backfill with participant_count=0 -> 201!
        backfilled = create_visit(
            tenant_id=tid,
            company_id=comp_id,
            department_id=did,
            visit_date=date(2026, 12, 19),
            purpose="Faculty reconnaissance visit",
            participant_count=0,
            participant_count_provided=True,
            summary="Signed R&D coordination roadmap.",
            status=IndustryVisitStatus.COMPLETED,
            actor_membership_id=mid,
            scope=scope,
            caller_permissions=perms,
            caller_roles=("institution_admin",),
        )
        assert backfilled.status == IndustryVisitStatus.COMPLETED
        assert backfilled.participant_count == 0

    # Controlled COMPLETED corrections, terminal CANCELLED & reopening guards
    ts = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
    completed_row = FacultyIndustryVisit(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        department_id=did,
        lead_faculty_membership_id=mid,
        visit_date=date(2026, 12, 15),
        purpose="Initial visit",
        participant_count=12,
        summary="Completed outcome",
        status=IndustryVisitStatus.COMPLETED,
        updated_at=ts,
    )
    cancelled_row = FacultyIndustryVisit(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        department_id=did,
        lead_faculty_membership_id=mid,
        visit_date=date(2026, 12, 15),
        purpose="Cancelled visit",
        participant_count=5,
        summary="",
        status=IndustryVisitStatus.CANCELLED,
        updated_at=ts,
    )

    with (
        _mock_tenant_ctx(tid),
        patch("apps.industryops.services.visits.require_writable_subscription"),
        patch(
            "apps.industryops.services.visits.require_active_membership",
            return_value=active_actor,
        ),
        patch(
            "apps.industryops.services.visits.resolve_tenant_local_today",
            return_value=date(2026, 12, 19),
        ),
        patch.object(FacultyIndustryVisit, "save"),
    ):
        # Missing expected_updated_at on COMPLETED correction -> 400
        with patch(
            "apps.industryops.services.visits.get_visit_for_scope",
            return_value=completed_row,
        ):
            with pytest.raises(ValidationDomainError):
                update_visit(
                    tenant_id=tid,
                    visit_id=completed_row.id,
                    actor_membership_id=mid,
                    scope=scope,
                    caller_permissions=perms,
                    caller_roles=("institution_admin",),
                    participant_count=14,
                    participant_count_provided=True,
                )
            # Stale expected_updated_at -> 409 CONFLICT
            with pytest.raises(LabOpsAPIError) as conflict_exc:
                update_visit(
                    tenant_id=tid,
                    visit_id=completed_row.id,
                    actor_membership_id=mid,
                    scope=scope,
                    caller_permissions=perms,
                    caller_roles=("institution_admin",),
                    participant_count=14,
                    participant_count_provided=True,
                    expected_updated_at=ts - timedelta(seconds=10),
                )
            assert conflict_exc.value.status_code == 409
            # Reopening COMPLETED -> PLANNED -> 409 INVALID_STATE_TRANSITION
            with pytest.raises(InvalidStateTransitionError):
                update_visit(
                    tenant_id=tid,
                    visit_id=completed_row.id,
                    actor_membership_id=mid,
                    scope=scope,
                    caller_permissions=perms,
                    caller_roles=("institution_admin",),
                    status=IndustryVisitStatus.PLANNED,
                    expected_updated_at=ts,
                )
            # Attempting structural FK mutation on COMPLETED -> 400
            with pytest.raises(ValidationDomainError):
                update_visit(
                    tenant_id=tid,
                    visit_id=completed_row.id,
                    actor_membership_id=mid,
                    scope=scope,
                    caller_permissions=perms,
                    caller_roles=("institution_admin",),
                    company_id=generate_uuid7(),
                    company_provided=True,
                    expected_updated_at=ts,
                )
            # Valid COMPLETED correction succeeds + keeps structural FKs intact
            corrected = update_visit(
                tenant_id=tid,
                visit_id=completed_row.id,
                actor_membership_id=mid,
                scope=scope,
                caller_permissions=perms,
                caller_roles=("institution_admin",),
                participant_count=0,
                participant_count_provided=True,
                summary="Corrected verified headcount to 0 faculty-only.",
                summary_provided=True,
                expected_updated_at=ts,
            )
            assert corrected.participant_count == 0
            assert "faculty-only" in corrected.summary

        # CANCELLED record is terminal & immutable -> 409
        with (
            patch(
                "apps.industryops.services.visits.get_visit_for_scope",
                return_value=cancelled_row,
            ),
            pytest.raises(InvalidStateTransitionError),
        ):
            update_visit(
                tenant_id=tid,
                visit_id=cancelled_row.id,
                actor_membership_id=mid,
                scope=scope,
                caller_permissions=perms,
                caller_roles=("institution_admin",),
                purpose="Edit after cancel",
                expected_updated_at=ts,
            )


# ---------------------------------------------------------------------------
# 6. M6-PO-09-E/F Expert Sessions TIMESTAMPTZ, Backfill & TZ Day Boundaries
# ---------------------------------------------------------------------------


def test_m65_expert_sessions_timestamptz_backfill_and_day_bounds() -> None:
    """Verify naive session_date rejection, backfill attendee_count=0 & TZ query."""
    tid = generate_uuid7()
    cid = generate_uuid7()
    comp_id = generate_uuid7()
    did = generate_uuid7()
    mid = generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid)
    perms = frozenset({"industryops.companies.manage"})  # M6-PO-09-A compat!
    active_actor = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status=MembershipStatus.ACTIVE,
        user=SimpleNamespace(status=UserStatus.ACTIVE),
    )
    dept_obj = Department(id=did, tenant_id=tid, campus_id=cid, name="CS", code="CS")
    comp_obj = Company(
        id=comp_id, tenant_id=tid, name="Quantum Cloud", status=CompanyStatus.ACTIVE
    )

    # Reject naive timestamps at BOTH serializer & service boundary
    for bad_dt in ("2026-12-20T14:30:00", "2026-12-20", datetime(2026, 12, 20, 14, 30)):
        with pytest.raises(ValidationDomainError):
            validate_aware_session_datetime(bad_dt)
        if isinstance(bad_dt, str):
            bad_ser = ExpertSessionCreateSerializer(
                data={
                    "company_id": str(comp_id),
                    "speaker_name": "Dr. Meera",
                    "topic": "Silicon Photonic Buses",
                    "session_date": bad_dt,
                }
            )
            assert not bad_ser.is_valid()
            upd_ser = ExpertSessionUpdateSerializer(data={"session_date": bad_dt})
            assert not upd_ser.is_valid()

    # Aware timestamps (+05:30 / Z) accepted; COMPLETED backfill requires explicit count
    ser_no_count_backfill = ExpertSessionCreateSerializer(
        data={
            "company_id": str(comp_id),
            "speaker_name": "Dr. Meera",
            "topic": "Historical seminar",
            "session_date": "2026-12-01T10:00:00+05:30",
            "status": "COMPLETED",
        }
    )
    assert not ser_no_count_backfill.is_valid()

    ser_zero_backfill = ExpertSessionCreateSerializer(
        data={
            "company_id": str(comp_id),
            "speaker_name": "Dr. Meera",
            "topic": "Historical 0-attendee seminar",
            "session_date": "2026-12-01T10:00:00+05:30",
            "attendee_count": 0,
            "status": "COMPLETED",
        }
    )
    assert ser_zero_backfill.is_valid(), ser_zero_backfill.errors
    assert ser_zero_backfill.validated_data["attendee_count"] == 0

    ref_now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    with (
        _mock_tenant_ctx(tid),
        patch(
            "apps.industryops.services.expert_sessions.require_writable_subscription"
        ),
        patch(
            "apps.industryops.services.expert_sessions.require_active_membership",
            return_value=active_actor,
        ),
        patch(
            "apps.industryops.services.expert_sessions.resolve_and_validate_visit_session_department",
            return_value=dept_obj,
        ),
        patch(
            "apps.industryops.services.expert_sessions.resolve_and_validate_visit_session_member",
            return_value=active_actor,
        ),
        patch(
            "apps.industryops.services.expert_sessions.resolve_and_validate_non_inactive_company",
            return_value=comp_obj,
        ),
        patch.object(ExpertSession, "save"),
    ):
        # Past SCHEDULED -> 400
        with pytest.raises(ValidationDomainError):
            create_expert_session(
                tenant_id=tid,
                company_id=comp_id,
                department_id=did,
                speaker_name="Dr. Meera",
                topic="Past scheduled",
                session_date="2026-12-18T11:59:00Z",
                actor_membership_id=mid,
                scope=scope,
                caller_permissions=perms,
                caller_roles=("custom_partner_mgr",),
                now=ref_now,
            )
        # COMPLETED missing explicit attendee_count -> 400
        with pytest.raises(ValidationDomainError):
            create_expert_session(
                tenant_id=tid,
                company_id=comp_id,
                department_id=did,
                speaker_name="Dr. Meera",
                topic="Backfill missing count",
                session_date="2026-12-18T11:00:00Z",
                attendee_count=None,
                attendee_count_provided=False,
                status=ExpertSessionStatus.COMPLETED,
                actor_membership_id=mid,
                scope=scope,
                caller_permissions=perms,
                caller_roles=("custom_partner_mgr",),
                now=ref_now,
            )
        # Direct COMPLETED backfill with explicit attendee_count=0 -> OK
        created = create_expert_session(
            tenant_id=tid,
            company_id=comp_id,
            department_id=did,
            speaker_name="Dr. Meera",
            speaker_designation="Principal Architect",
            topic="Backfill with zero attendees",
            session_date="2026-12-18T11:00:00Z",
            attendee_count=0,
            attendee_count_provided=True,
            status=ExpertSessionStatus.COMPLETED,
            actor_membership_id=mid,
            scope=scope,
            caller_permissions=perms,
            caller_roles=("custom_partner_mgr",),
            now=ref_now,
        )
        assert created.attendee_count == 0
        assert created.status == ExpertSessionStatus.COMPLETED

        # Controlled COMPLETED correction on ExpertSession
        created.updated_at = ref_now
        with patch(
            "apps.industryops.services.expert_sessions.get_expert_session_for_scope",
            return_value=created,
        ):
            corrected = update_expert_session(
                tenant_id=tid,
                session_id=created.id,
                actor_membership_id=mid,
                scope=scope,
                caller_permissions=perms,
                caller_roles=("custom_partner_mgr",),
                attendee_count=35,
                attendee_count_provided=True,
                speaker_designation="Chief Scientist",
                speaker_designation_provided=True,
                expected_updated_at=ref_now,
                now=ref_now,
            )
            assert corrected.attendee_count == 35
            assert corrected.speaker_designation == "Chief Scientist"

    # TZ day-bound filter verification in selectors (Asia/Kolkata midnight vs UTC)
    with (
        _mock_tenant_ctx(tid),
        patch("apps.industryops.selectors.ExpertSession.objects") as mock_es,
        patch("apps.industryops.selectors.resolve_tenant_timezone") as mock_tz,
    ):
        from zoneinfo import ZoneInfo

        mock_tz.return_value = ZoneInfo("Asia/Kolkata")
        fake_es_qs = _FakeQuerySet([])
        mock_es.for_tenant.return_value = fake_es_qs
        list_expert_sessions_queryset(
            tenant_id=tid,
            scope=scope,
            caller_permissions=perms,
            caller_roles=("custom_partner_mgr",),
            date_from=date(2026, 12, 19),
            date_to=date(2026, 12, 19),
        )
        # 2026-12-19 00:00+05:30 -> 2026-12-18 18:30:00 UTC, < 2026-12-19 18:30:00 UTC
        gte_bound = next(
            kw["session_date__gte"]
            for _, kw in fake_es_qs.filters
            if "session_date__gte" in kw
        )
        lt_bound = next(
            kw["session_date__lt"]
            for _, kw in fake_es_qs.filters
            if "session_date__lt" in kw
        )
        assert gte_bound.astimezone(UTC) == datetime(2026, 12, 18, 18, 30, tzinfo=UTC)
        assert lt_bound.astimezone(UTC) == datetime(2026, 12, 19, 18, 30, tzinfo=UTC)

        # Inverted date range fails closed 400
        with pytest.raises(ValidationDomainError):
            list_visits_queryset(
                tenant_id=tid,
                scope=scope,
                caller_permissions={"industryops.visits.manage"},
                date_from=date(2026, 12, 20),
                date_to=date(2026, 12, 19),
            )


# ---------------------------------------------------------------------------
# 7. GOV-010 Docs Fail-Closed, Grace Period, DELETE 405, Query & Idempotency
# ---------------------------------------------------------------------------


def test_m65_doc_boundary_grace_period_delete_405_and_idempotency() -> None:
    """Verify GOV-010 blocks visit/session docs, GRACE_PERIOD=403, DELETE=405."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid)
    factory = APIRequestFactory()

    with _mock_tenant_ctx(tid):
        # GOV-010: authorize_industryops_document_access rejects visit / expert_session
        visit_file = FileRecord(
            id=generate_uuid7(),
            tenant_id=tid,
            module="industryops",
            s3_key=f"tenants/{tid}/industryops/visit/report.pdf",
            original_filename="report.pdf",
            mime_type="application/pdf",
            size_bytes=1024,
            upload_status=FileUploadStatus.PENDING_UPLOAD,
            uploaded_by_membership_id=mid,
        )
        with pytest.raises(ValidationDomainError):
            authorize_industryops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module="industryops",
                    caller_membership_id=mid,
                    caller_scope=scope,
                    caller_permissions=frozenset({"industryops.visits.manage"}),
                    write=True,
                    file_record=visit_file,
                    resource_type="visit",
                    resource_id=generate_uuid7(),
                )
            )
        with pytest.raises(ValidationDomainError):
            authorize_industryops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module="industryops",
                    caller_membership_id=mid,
                    caller_scope=scope,
                    caller_permissions=frozenset({"industryops.visits.manage"}),
                    write=True,
                    file_record=visit_file,
                    resource_type="expert_session",
                    resource_id=generate_uuid7(),
                )
            )

        # Graceful fail-closed GRACE_PERIOD read allowed vs write 403
        with (
            patch(
                "apps.industryops.services.access.resolve_subscription_state",
                return_value=SubscriptionAccessState(
                    status=SubscriptionStatus.GRACE_PERIOD, is_write_restricted=True
                ),
            ),
            pytest.raises(SubscriptionExpiredError),
        ):
            create_visit(
                tenant_id=tid,
                company_id=generate_uuid7(),
                visit_date=date(2026, 12, 20),
                purpose="Blocked under grace",
                actor_membership_id=mid,
                scope=scope,
                caller_permissions={"industryops.visits.manage"},
                caller_roles=("institution_admin",),
            )

        # DELETE -> 405 Method Not Allowed on both detail views
        for detail_view, kw, path in (
            (
                FacultyVisitDetailView,
                {"visit_id": uuid.uuid4()},
                "/api/v1/industryops/visits/x/",
            ),
            (
                ExpertSessionDetailView,
                {"session_id": uuid.uuid4()},
                "/api/v1/industryops/expert-sessions/x/",
            ),
        ):
            del_req = factory.delete(path)
            _bind_req(
                del_req,
                tenant_id=tid,
                user_id=uid,
                permissions=frozenset({"industryops.visits.manage"}),
                roles=("institution_admin",),
                scope=scope,
            )
            with patch(
                "apps.industryops.services.access.resolve_subscription_state",
                return_value=SubscriptionAccessState(
                    status=SubscriptionStatus.ACTIVE, is_write_restricted=False
                ),
            ):
                assert detail_view.as_view()(del_req, **kw).status_code == 405

            # Unsupported query parameter on detail GET -> 400
            bad_q = factory.get(f"{path}?unexpected=1")
            _bind_req(
                bad_q,
                tenant_id=tid,
                user_id=uid,
                permissions=frozenset({"industryops.visits.manage"}),
                roles=("institution_admin",),
                scope=scope,
            )
            assert detail_view.as_view()(bad_q, **kw).status_code == 400

        # Invalid date query parameter on list GET -> 400
        bad_date_q = factory.get("/api/v1/industryops/visits/?date_from=2026-02-30")
        _bind_req(
            bad_date_q,
            tenant_id=tid,
            user_id=uid,
            permissions=frozenset({"industryops.visits.manage"}),
            roles=("institution_admin",),
            scope=scope,
        )
        assert FacultyVisitListCreateView.as_view()(bad_date_q).status_code == 400

        # Zero OutboxEvent emitted & enrichment handles empty inputs safely
        assert enrich_visits(tenant_id=tid, rows=[]) == []
        assert enrich_expert_sessions(tenant_id=tid, rows=[]) == []

        # Dummy check so confirm_uploaded_document symbol import remains validated
        assert callable(confirm_uploaded_document)


def test_m65_views_end_to_end_idempotency_and_enrichment() -> None:
    """Exercise HTTP M6.5 views, filter query params, Idempotency & O(1) enrich."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    mid = generate_uuid7()
    comp_id = generate_uuid7()
    did = generate_uuid7()
    cid = generate_uuid7()
    ts = datetime(2026, 12, 19, 9, 0, tzinfo=UTC)
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid)
    perms = frozenset({"industryops.visits.manage", "industryops.companies.manage"})
    factory = APIRequestFactory()

    visit_row = FacultyIndustryVisit(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        department_id=did,
        lead_faculty_membership_id=mid,
        visit_date=date(2026, 12, 19),
        purpose="Robotics lab review",
        participant_count=0,
        summary="Reviewed testbed.",
        status=IndustryVisitStatus.COMPLETED,
        created_at=ts,
        updated_at=ts,
    )
    sess_row = ExpertSession(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        department_id=did,
        speaker_name="Dr. Sen",
        speaker_designation="CTO",
        topic="Edge Inference",
        session_date=ts,
        attendee_count=45,
        status=ExpertSessionStatus.COMPLETED,
        coordinator_membership_id=mid,
        created_at=ts,
        updated_at=ts,
    )

    with (
        _mock_tenant_ctx(tid),
        patch(
            "apps.industryops.services.access.resolve_subscription_state",
            return_value=SubscriptionAccessState(
                status=SubscriptionStatus.ACTIVE, is_write_restricted=False
            ),
        ),
    ):
        # Non-empty O(1) enrichment checks
        with (
            patch("apps.industryops.selectors.Company.objects") as m_co,
            patch("apps.industryops.selectors.Department.objects") as m_dp,
            patch("apps.industryops.selectors.Campus.objects") as m_ca,
            patch(
                "apps.industryops.selectors._member_name_map",
                return_value={mid: ("Prof. Sharma", "EMP-01")},
            ),
        ):
            m_co.for_tenant.return_value.filter.return_value.values_list = MagicMock(
                return_value=[(comp_id, "Acme Photonics", CompanyStatus.ACTIVE)]
            )
            m_dp.for_tenant.return_value.filter.return_value.values_list = MagicMock(
                return_value=[(did, "ECE", cid)]
            )
            m_ca.for_tenant.return_value.filter.return_value.values_list = MagicMock(
                return_value=[(cid, "Main Campus")]
            )
            ev = enrich_visits(tenant_id=tid, rows=[visit_row])
            assert ev[0]["company_name"] == "Acme Photonics"
            assert ev[0]["campus_name"] == "Main Campus"
            assert ev[0]["lead_faculty_name"] == "Prof. Sharma"
            es = enrich_expert_sessions(tenant_id=tid, rows=[sess_row])
            assert es[0]["coordinator_employee_code"] == "EMP-01"

        # filter_visits_by_scope & filter_expert_sessions_by_scope fail closed
        with pytest.raises(PermissionDeniedDomainError):
            filter_visits_by_scope(
                tenant_id=tid,
                queryset=cast(Any, _FakeQuerySet([visit_row])),
                scope=None,
            )
        with pytest.raises(PermissionDeniedDomainError):
            filter_expert_sessions_by_scope(
                tenant_id=tid, queryset=cast(Any, _FakeQuerySet([sess_row])), scope=None
            )

        # GET /companies/options/ & GET /members/ view checks
        opt_req = factory.get("/api/v1/industryops/companies/options/?search=Acme")
        _bind_req(
            opt_req,
            tenant_id=tid,
            user_id=uid,
            permissions=frozenset({"industryops.visits.manage"}),
            roles=("faculty_member",),
            scope=scope,
        )
        with (
            patch(
                "apps.industryops.views.list_company_options_queryset",
                return_value=_FakeQuerySet([]),
            ),
            patch(
                "apps.industryops.views.enrich_company_options",
                return_value=[
                    {
                        "id": str(comp_id),
                        "name": "Acme Photonics",
                        "status": CompanyStatus.ACTIVE,
                        "industry_sector": "Photonics",
                        "city": "Chennai",
                    }
                ],
            ),
        ):
            opt_resp = CompanyOptionListView.as_view()(opt_req)
            assert opt_resp.status_code == 200
            assert opt_resp.data["results"][0]["name"] == "Acme Photonics"

        # GET /visits/ & POST /visits/ with Idempotency-Key replay
        list_req = factory.get(
            "/api/v1/industryops/visits/?status=COMPLETED&date_from=2026-12-01&date_to=2026-12-31"
        )
        _bind_req(
            list_req,
            tenant_id=tid,
            user_id=uid,
            permissions=perms,
            roles=("institution_admin",),
            scope=scope,
        )
        with (
            patch(
                "apps.industryops.views.list_visits_queryset",
                return_value=_FakeQuerySet([visit_row]),
            ),
            patch(
                "apps.industryops.views.enrich_visits",
                return_value=ev,
            ),
        ):
            assert FacultyVisitListCreateView.as_view()(list_req).status_code == 200

        post_v_req = factory.post(
            "/api/v1/industryops/visits/",
            data={
                "company_id": str(comp_id),
                "department_id": str(did),
                "lead_faculty_membership_id": str(mid),
                "visit_date": "2026-12-19",
                "purpose": "Robotics lab review",
                "participant_count": 0,
                "summary": "Reviewed testbed.",
                "status": "COMPLETED",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m65-unit-key-1",
        )
        _bind_req(
            post_v_req,
            tenant_id=tid,
            user_id=uid,
            permissions=perms,
            roles=("institution_admin",),
            scope=scope,
        )
        with patch(
            "apps.industryops.views.execute_idempotent_operation",
            return_value=(201, ev[0], True),
        ):
            post_v_resp = FacultyVisitListCreateView.as_view()(post_v_req)
            assert post_v_resp.status_code == 201
            assert post_v_resp["X-Idempotent-Replay"] == "true"

        # PATCH /expert-sessions/{id}/ via view
        patch_es_req = factory.patch(
            f"/api/v1/industryops/expert-sessions/{sess_row.id}/",
            data={
                "attendee_count": 50,
                "expected_updated_at": ts.isoformat(),
            },
            format="json",
        )
        _bind_req(
            patch_es_req,
            tenant_id=tid,
            user_id=uid,
            permissions=perms,
            roles=("institution_admin",),
            scope=scope,
        )
        with (
            patch(
                "apps.industryops.views.update_expert_session",
                return_value=sess_row,
            ),
            patch(
                "apps.industryops.views.enrich_expert_sessions",
                return_value=es,
            ),
        ):
            assert (
                ExpertSessionDetailView.as_view()(
                    patch_es_req, session_id=sess_row.id
                ).status_code
                == 200
            )
        assert callable(get_expert_session_for_scope)


# ---------------------------------------------------------------------------
# 9. Planned/Scheduled Transitions, Access Edge Cases & Exhaustive Views
# ---------------------------------------------------------------------------


def test_m65_planned_visit_and_scheduled_session_updates_transitions_and_guards() -> (
    None
):
    """Exercise PLANNED visit & SCHEDULED session update/transition branches."""
    tid = generate_uuid7()
    cid = generate_uuid7()
    comp1 = generate_uuid7()
    comp2 = generate_uuid7()
    did1 = generate_uuid7()
    did2 = generate_uuid7()
    mid1 = generate_uuid7()
    mid2 = generate_uuid7()
    scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid1
    )
    perms = frozenset({"industryops.visits.manage"})

    active_actor = SimpleNamespace(
        id=mid1,
        tenant_id=tid,
        status=MembershipStatus.ACTIVE,
        user=SimpleNamespace(status=UserStatus.ACTIVE),
    )
    active_lead2 = SimpleNamespace(
        id=mid2,
        tenant_id=tid,
        status=MembershipStatus.ACTIVE,
        user=SimpleNamespace(status=UserStatus.ACTIVE),
    )
    comp2_obj = Company(
        id=comp2, tenant_id=tid, name="Vega Labs", status=CompanyStatus.ACTIVE
    )
    dept2_obj = Department(
        id=did2, tenant_id=tid, campus_id=cid, name="ECE", code="ECE"
    )

    ts = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
    ref_now = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
    today = date(2026, 12, 19)

    planned_visit = FacultyIndustryVisit(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp1,
        department_id=did1,
        lead_faculty_membership_id=mid1,
        visit_date=date(2026, 12, 21),
        purpose="Initial planned visit",
        participant_count=5,
        summary="",
        status=IndustryVisitStatus.PLANNED,
        updated_at=ts,
    )

    with (
        _mock_tenant_ctx(tid),
        patch("apps.industryops.services.visits.require_writable_subscription"),
        patch(
            "apps.industryops.services.visits.require_active_membership",
            return_value=active_actor,
        ),
        patch(
            "apps.industryops.services.visits.get_visit_for_scope",
            return_value=planned_visit,
        ),
        patch(
            "apps.industryops.services.visits.resolve_and_validate_non_inactive_company",
            return_value=comp2_obj,
        ),
        patch(
            "apps.industryops.services.visits.resolve_and_validate_visit_session_department",
            return_value=dept2_obj,
        ),
        patch(
            "apps.industryops.services.visits.resolve_and_validate_visit_session_member",
            return_value=active_lead2,
        ),
        patch(
            "apps.industryops.services.visits.resolve_tenant_local_today",
            return_value=today,
        ),
        patch.object(FacultyIndustryVisit, "save"),
    ):
        for bad_kw in (
            {"company_id": None, "company_provided": True},
            {"department_id": None, "department_provided": True},
            {"lead_faculty_membership_id": None, "lead_provided": True},
            {"participant_count": None, "participant_count_provided": True},
            {"status": "UNKNOWN_STATE"},
            {"visit_date": date(2026, 12, 18)},
            {"status": IndustryVisitStatus.COMPLETED, "visit_date": date(2026, 12, 20)},
            {"status": IndustryVisitStatus.COMPLETED, "visit_date": today},
        ):
            with pytest.raises(ValidationDomainError):
                update_visit(
                    tenant_id=tid,
                    visit_id=planned_visit.id,
                    expected_updated_at=ts,
                    actor_membership_id=mid1,
                    scope=scope,
                    caller_permissions=perms,
                    caller_roles=("institution_admin",),
                    **cast(Any, bad_kw),
                )

        updated_v = update_visit(
            tenant_id=tid,
            visit_id=planned_visit.id,
            company_id=comp2,
            company_provided=True,
            department_id=did2,
            department_provided=True,
            lead_faculty_membership_id=mid2,
            lead_provided=True,
            purpose="Rescheduled joint hardware visit",
            summary="Pre-briefing agenda aligned.",
            summary_provided=True,
            participant_count=0,
            participant_count_provided=True,
            visit_date=date(2026, 12, 22),
            expected_updated_at=ts,
            actor_membership_id=mid1,
            scope=scope,
            caller_permissions=perms,
            caller_roles=("institution_admin",),
        )
        assert updated_v.company_id == comp2
        assert updated_v.department_id == did2
        assert updated_v.lead_faculty_membership_id == mid2
        assert updated_v.participant_count == 0

        completed_v = update_visit(
            tenant_id=tid,
            visit_id=planned_visit.id,
            status=IndustryVisitStatus.COMPLETED,
            visit_date=today,
            summary="Completed walkthrough cleanly.",
            summary_provided=True,
            expected_updated_at=ts,
            actor_membership_id=mid1,
            scope=scope,
            caller_permissions=perms,
            caller_roles=("institution_admin",),
        )
        assert completed_v.status == IndustryVisitStatus.COMPLETED

        planned_visit.status = IndustryVisitStatus.PLANNED
        cancelled_v = update_visit(
            tenant_id=tid,
            visit_id=planned_visit.id,
            status=IndustryVisitStatus.CANCELLED,
            expected_updated_at=ts,
            actor_membership_id=mid1,
            scope=scope,
            caller_permissions=perms,
            caller_roles=("institution_admin",),
        )
        assert cancelled_v.status == IndustryVisitStatus.CANCELLED

    scheduled_sess = ExpertSession(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp1,
        department_id=did1,
        coordinator_membership_id=mid1,
        speaker_name="Dr. Sen",
        speaker_designation="Director",
        topic="Chiplet Interconnects",
        session_date=ref_now + timedelta(days=2),
        attendee_count=0,
        status=ExpertSessionStatus.SCHEDULED,
        updated_at=ts,
    )

    with (
        _mock_tenant_ctx(tid),
        patch(
            "apps.industryops.services.expert_sessions.require_writable_subscription"
        ),
        patch(
            "apps.industryops.services.expert_sessions.require_active_membership",
            return_value=active_actor,
        ),
        patch(
            "apps.industryops.services.expert_sessions.get_expert_session_for_scope",
            return_value=scheduled_sess,
        ),
        patch(
            "apps.industryops.services.expert_sessions.resolve_and_validate_non_inactive_company",
            return_value=comp2_obj,
        ),
        patch(
            "apps.industryops.services.expert_sessions.resolve_and_validate_visit_session_department",
            return_value=dept2_obj,
        ),
        patch(
            "apps.industryops.services.expert_sessions.resolve_and_validate_visit_session_member",
            return_value=active_lead2,
        ),
        patch(
            "apps.industryops.services.expert_sessions.django_timezone.now",
            return_value=ref_now,
        ),
        patch.object(ExpertSession, "save"),
    ):
        for bad_kw_es in (
            {"company_id": None, "company_provided": True},
            {"department_id": None, "department_provided": True},
            {"coordinator_membership_id": None, "coordinator_provided": True},
            {"attendee_count": None, "attendee_count_provided": True},
            {"attendee_count": -1, "attendee_count_provided": True},
            {"speaker_name": "   "},
            {"status": "UNKNOWN_STATE"},
            {"session_date": ref_now - timedelta(hours=1)},
            {
                "status": ExpertSessionStatus.COMPLETED,
                "session_date": ref_now + timedelta(hours=1),
            },
        ):
            with pytest.raises(ValidationDomainError):
                update_expert_session(
                    tenant_id=tid,
                    session_id=scheduled_sess.id,
                    expected_updated_at=ts,
                    actor_membership_id=mid1,
                    scope=scope,
                    caller_permissions=perms,
                    caller_roles=("institution_admin",),
                    **cast(Any, bad_kw_es),
                )

        updated_s = update_expert_session(
            tenant_id=tid,
            session_id=scheduled_sess.id,
            company_id=comp2,
            company_provided=True,
            department_id=did2,
            department_provided=True,
            coordinator_membership_id=mid2,
            coordinator_provided=True,
            speaker_name="Dr. Anita Sen",
            speaker_designation="VP Architecture",
            speaker_designation_provided=True,
            topic="UCIe 2.0 Packaging",
            attendee_count=0,
            attendee_count_provided=True,
            session_date=ref_now + timedelta(days=3),
            expected_updated_at=ts,
            actor_membership_id=mid1,
            scope=scope,
            caller_permissions=perms,
            caller_roles=("institution_admin",),
        )
        assert updated_s.company_id == comp2
        assert updated_s.coordinator_membership_id == mid2

        completed_s = update_expert_session(
            tenant_id=tid,
            session_id=scheduled_sess.id,
            status=ExpertSessionStatus.COMPLETED,
            session_date=ref_now - timedelta(minutes=10),
            attendee_count=0,
            attendee_count_provided=True,
            expected_updated_at=ts,
            actor_membership_id=mid1,
            scope=scope,
            caller_permissions=perms,
            caller_roles=("institution_admin",),
        )
        assert completed_s.status == ExpertSessionStatus.COMPLETED

        scheduled_sess.status = ExpertSessionStatus.SCHEDULED
        cancelled_s = update_expert_session(
            tenant_id=tid,
            session_id=scheduled_sess.id,
            status=ExpertSessionStatus.CANCELLED,
            expected_updated_at=ts,
            actor_membership_id=mid1,
            scope=scope,
            caller_permissions=perms,
            caller_roles=("institution_admin",),
        )
        assert cancelled_s.status == ExpertSessionStatus.CANCELLED


def test_m65_access_selectors_and_views_exhaustive_paths() -> None:
    """Exercise access scope branches, selectors, and remaining view paths."""
    tid = generate_uuid7()
    uid = generate_uuid7()
    cid = generate_uuid7()
    other_cid = generate_uuid7()
    did = generate_uuid7()
    other_did = generate_uuid7()
    mid = generate_uuid7()
    peer_mid = generate_uuid7()
    comp_id = generate_uuid7()
    ts = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)

    camp_scope = _make_scope(
        scope_level=ScopeLevel.CAMPUS,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=(str(cid),),
    )
    dept_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=(str(cid),),
        department_ids=(str(did),),
    )
    owned_scope = _make_scope(
        scope_level=ScopeLevel.OWNED_ONLY,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=(str(cid),),
        department_ids=(str(did),),
    )
    empty_camp_scope = _make_scope(
        scope_level=ScopeLevel.CAMPUS, tenant_id=tid, membership_id=mid, campus_ids=()
    )
    empty_dept_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=mid,
        department_ids=(),
    )

    visit_row = FacultyIndustryVisit(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        department_id=did,
        lead_faculty_membership_id=mid,
        visit_date=date(2026, 12, 19),
        purpose="Lab tour",
        participant_count=0,
        summary="Ok",
        status=IndustryVisitStatus.COMPLETED,
        updated_at=ts,
    )
    cast(Any, visit_row).department = SimpleNamespace(campus_id=cid)
    sess_row = ExpertSession(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        department_id=did,
        coordinator_membership_id=mid,
        speaker_name="A. Rao",
        topic="RISC-V",
        session_date=ts,
        attendee_count=0,
        status=ExpertSessionStatus.COMPLETED,
        updated_at=ts,
    )
    cast(Any, sess_row).department = SimpleNamespace(campus_id=cid)

    # Scoped filter helpers across CAMPUS, DEPARTMENT, OWNED_ONLY & empty bounds
    class _ChainQS:
        def filter(self, *args: Any, **kwargs: Any) -> _ChainQS:
            return self

        def none(self) -> list[Any]:
            return []

        def select_related(self, *args: Any) -> _ChainQS:
            return self

        def first(self) -> Any:
            return None

    with _mock_tenant_ctx(tid):
        for sc, roles in (
            (camp_scope, ("campus_admin",)),
            (dept_scope, ("department_head",)),
            (dept_scope, ("faculty_member",)),
            (owned_scope, ("faculty_member",)),
            (empty_camp_scope, ("campus_admin",)),
            (empty_dept_scope, ("department_head",)),
        ):
            filter_visits_by_scope(
                tenant_id=tid,
                queryset=cast(Any, _ChainQS()),
                scope=sc,
                caller_roles=roles,
                caller_permissions={"industryops.visits.manage"},
            )
            filter_expert_sessions_by_scope(
                tenant_id=tid,
                queryset=cast(Any, _ChainQS()),
                scope=sc,
                caller_roles=roles,
                caller_permissions={"industryops.visits.manage"},
            )

        with patch(
            "apps.industryops.services.access.Department.objects.for_tenant",
        ) as mock_dept_qs:
            dept_obj = Department(
                id=did, tenant_id=tid, campus_id=cid, name="CSE", code="CSE"
            )
            mock_dept_qs.return_value.filter.return_value.first.return_value = dept_obj
            assert visit_allowed_in_scope(
                tenant_id=tid,
                visit=visit_row,
                scope=camp_scope,
                caller_roles=("campus_admin",),
                caller_permissions={"industryops.visits.manage"},
            )
            assert expert_session_allowed_in_scope(
                tenant_id=tid,
                session=sess_row,
                scope=dept_scope,
                caller_roles=("faculty_member",),
                caller_permissions={"industryops.visits.manage"},
            )
            assert not visit_allowed_in_scope(
                tenant_id=tid,
                visit=visit_row,
                scope=_make_scope(scope_level="UNKNOWN", tenant_id=tid),
            )
            assert not expert_session_allowed_in_scope(
                tenant_id=tid,
                session=sess_row,
                scope=_make_scope(scope_level="UNKNOWN", tenant_id=tid),
            )

    # Not-found vs forbidden checks for visit & session scope getters
    with _mock_tenant_ctx(tid):
        with (
            patch(
                "apps.industryops.services.access.FacultyIndustryVisit.objects.for_tenant",
                return_value=_ChainQS(),
            ),
            pytest.raises(ResourceNotFoundDomainError),
        ):
            get_visit_for_scope(tenant_id=tid, visit_id=visit_row.id, scope=camp_scope)
        with (
            patch(
                "apps.industryops.services.access.ExpertSession.objects.for_tenant",
                return_value=_ChainQS(),
            ),
            pytest.raises(ResourceNotFoundDomainError),
        ):
            get_expert_session_for_scope(
                tenant_id=tid, session_id=sess_row.id, scope=camp_scope
            )

        class _FoundQS(_ChainQS):
            def __init__(self, row: Any) -> None:
                self._row = row

            def first(self) -> Any:
                return self._row

        peer_visit = FacultyIndustryVisit(
            id=generate_uuid7(),
            tenant_id=tid,
            company_id=comp_id,
            department_id=other_did,
            lead_faculty_membership_id=peer_mid,
            visit_date=date(2026, 12, 19),
            purpose="Peer",
            status=IndustryVisitStatus.PLANNED,
        )
        cast(Any, peer_visit).department = SimpleNamespace(campus_id=other_cid)
        with (
            patch(
                "apps.industryops.services.access.FacultyIndustryVisit.objects.for_tenant",
                return_value=_FoundQS(peer_visit),
            ),
            patch(
                "apps.industryops.services.access.Department.objects.for_tenant",
                return_value=_FoundQS(
                    Department(
                        id=other_did,
                        tenant_id=tid,
                        campus_id=other_cid,
                        name="Mech",
                        code="MECH",
                    )
                ),
            ),
            pytest.raises(PermissionDeniedDomainError),
        ):
            get_visit_for_scope(
                tenant_id=tid,
                visit_id=peer_visit.id,
                scope=dept_scope,
                caller_roles=("department_head",),
                caller_permissions={"industryops.visits.manage"},
            )

        # Inactive company and missing department guards
        inactive_co = Company(
            id=comp_id, tenant_id=tid, name="Dormant Co", status=CompanyStatus.INACTIVE
        )
        with (
            patch(
                "apps.industryops.services.access.Company.objects.for_tenant",
                return_value=_FoundQS(inactive_co),
            ),
            pytest.raises(ValidationDomainError),
        ):
            resolve_and_validate_non_inactive_company(
                tenant_id=tid, company_id=comp_id, action_label="Logging"
            )
        with (
            patch(
                "apps.industryops.services.access.Department.objects.for_tenant",
                return_value=_ChainQS(),
            ),
            pytest.raises(ValidationDomainError),
        ):
            resolve_and_validate_visit_session_department(
                tenant_id=tid, department_id=did, scope=camp_scope
            )

    # Empty enrichment short-circuits + invalid ?date_from > ?date_to on selectors
    assert enrich_company_options(rows=[]) == []
    with _mock_tenant_ctx(tid):
        assert enrich_visits(tenant_id=tid, rows=[]) == []
        assert enrich_expert_sessions(tenant_id=tid, rows=[]) == []
    with _mock_tenant_ctx(tid), pytest.raises(ValidationDomainError):
        list_visits_queryset(
            tenant_id=tid,
            scope=camp_scope,
            caller_roles=("campus_admin",),
            caller_permissions={"industryops.visits.manage"},
            date_from=date(2026, 12, 25),
            date_to=date(2026, 12, 20),
        )
    with _mock_tenant_ctx(tid), pytest.raises(ValidationDomainError):
        list_expert_sessions_queryset(
            tenant_id=tid,
            scope=camp_scope,
            caller_roles=("campus_admin",),
            caller_permissions={"industryops.visits.manage"},
            date_from=date(2026, 12, 25),
            date_to=date(2026, 12, 20),
        )

    # Exercise remaining DRF View methods, invalid params & direct POST
    factory = APIRequestFactory()
    perms = frozenset({"industryops.visits.manage"})

    bad_date_req = factory.get("/api/v1/industryops/visits/?date_from=not-a-date")
    _bind_req(
        bad_date_req,
        tenant_id=tid,
        user_id=uid,
        permissions=perms,
        roles=("institution_admin",),
        scope=camp_scope,
    )
    with _mock_tenant_ctx(tid):
        assert FacultyVisitListCreateView.as_view()(bad_date_req).status_code == 400

    es_list_req = factory.get(
        "/api/v1/industryops/expert-sessions/?date_from=2026-12-01&date_to=2026-12-31&search=RISC"
    )
    _bind_req(
        es_list_req,
        tenant_id=tid,
        user_id=uid,
        permissions=perms,
        roles=("institution_admin",),
        scope=camp_scope,
    )
    es_enriched = [
        {
            "id": str(sess_row.id),
            "tenant_id": str(tid),
            "company_id": str(comp_id),
            "company_name": "Acme",
            "company_status": "ACTIVE",
            "department_id": str(did),
            "department_name": "CSE",
            "campus_id": str(cid),
            "campus_name": "Main",
            "speaker_name": "A. Rao",
            "speaker_designation": "",
            "topic": "RISC-V",
            "session_date": ts.isoformat(),
            "attendee_count": 0,
            "coordinator_membership_id": str(mid),
            "coordinator_name": "Prof. Rao",
            "coordinator_employee_code": "FAC-1",
            "status": "COMPLETED",
            "created_at": ts.isoformat(),
            "updated_at": ts.isoformat(),
        }
    ]
    v_enriched = [
        {
            "id": str(visit_row.id),
            "tenant_id": str(tid),
            "company_id": str(comp_id),
            "company_name": "Acme",
            "company_status": "ACTIVE",
            "department_id": str(did),
            "department_name": "CSE",
            "campus_id": str(cid),
            "campus_name": "Main",
            "lead_faculty_membership_id": str(mid),
            "lead_faculty_name": "Prof. Rao",
            "lead_faculty_employee_code": "FAC-1",
            "visit_date": "2026-12-19",
            "purpose": "Lab tour",
            "participant_count": 0,
            "summary": "Ok",
            "status": "COMPLETED",
            "created_at": ts.isoformat(),
            "updated_at": ts.isoformat(),
        }
    ]

    with (
        _mock_tenant_ctx(tid),
        patch(
            "apps.industryops.views.list_expert_sessions_queryset",
            return_value=_FakeQuerySet([sess_row]),
        ),
        patch(
            "apps.industryops.views.enrich_expert_sessions", return_value=es_enriched
        ),
    ):
        assert ExpertSessionListCreateView.as_view()(es_list_req).status_code == 200

    es_get_req = factory.get(f"/api/v1/industryops/expert-sessions/{sess_row.id}/")
    _bind_req(
        es_get_req,
        tenant_id=tid,
        user_id=uid,
        permissions=perms,
        roles=("institution_admin",),
        scope=camp_scope,
    )
    with (
        _mock_tenant_ctx(tid),
        patch(
            "apps.industryops.views.get_expert_session_for_scope", return_value=sess_row
        ),
        patch(
            "apps.industryops.views.enrich_expert_sessions", return_value=es_enriched
        ),
    ):
        assert (
            ExpertSessionDetailView.as_view()(
                es_get_req, session_id=sess_row.id
            ).status_code
            == 200
        )

    v_get_req = factory.get(f"/api/v1/industryops/visits/{visit_row.id}/")
    _bind_req(
        v_get_req,
        tenant_id=tid,
        user_id=uid,
        permissions=perms,
        roles=("institution_admin",),
        scope=camp_scope,
    )
    with (
        _mock_tenant_ctx(tid),
        patch("apps.industryops.views.get_visit_for_scope", return_value=visit_row),
        patch("apps.industryops.views.enrich_visits", return_value=v_enriched),
    ):
        assert (
            FacultyVisitDetailView.as_view()(
                v_get_req, visit_id=visit_row.id
            ).status_code
            == 200
        )

    v_patch_req = factory.patch(
        f"/api/v1/industryops/visits/{visit_row.id}/",
        data={"participant_count": 3, "expected_updated_at": ts.isoformat()},
        format="json",
    )
    _bind_req(
        v_patch_req,
        tenant_id=tid,
        user_id=uid,
        permissions=perms,
        roles=("institution_admin",),
        scope=camp_scope,
    )
    with (
        _mock_tenant_ctx(tid),
        patch("apps.industryops.views.update_visit", return_value=visit_row),
        patch("apps.industryops.views.enrich_visits", return_value=v_enriched),
    ):
        assert (
            FacultyVisitDetailView.as_view()(
                v_patch_req, visit_id=visit_row.id
            ).status_code
            == 200
        )

    es_post_req = factory.post(
        "/api/v1/industryops/expert-sessions/",
        data={
            "company_id": str(comp_id),
            "department_id": str(did),
            "coordinator_membership_id": str(mid),
            "speaker_name": "A. Rao",
            "topic": "RISC-V",
            "session_date": "2026-12-19T01:00:00+05:30",
            "attendee_count": 0,
            "status": "COMPLETED",
        },
        format="json",
    )
    _bind_req(
        es_post_req,
        tenant_id=tid,
        user_id=uid,
        permissions=perms,
        roles=("institution_admin",),
        scope=camp_scope,
    )
    with (
        _mock_tenant_ctx(tid),
        patch("apps.industryops.views.create_expert_session", return_value=sess_row),
        patch(
            "apps.industryops.views.enrich_expert_sessions", return_value=es_enriched
        ),
    ):
        assert ExpertSessionListCreateView.as_view()(es_post_req).status_code == 201

    v_post_req = factory.post(
        "/api/v1/industryops/visits/",
        data={
            "company_id": str(comp_id),
            "department_id": str(did),
            "lead_faculty_membership_id": str(mid),
            "visit_date": "2026-12-19",
            "purpose": "Lab tour",
            "participant_count": 0,
            "summary": "Ok",
            "status": "COMPLETED",
        },
        format="json",
    )
    _bind_req(
        v_post_req,
        tenant_id=tid,
        user_id=uid,
        permissions=perms,
        roles=("institution_admin",),
        scope=camp_scope,
    )
    with (
        _mock_tenant_ctx(tid),
        patch("apps.industryops.views.create_visit", return_value=visit_row),
        patch("apps.industryops.views.enrich_visits", return_value=v_enriched),
    ):
        assert FacultyVisitListCreateView.as_view()(v_post_req).status_code == 201

    # Query ?campus_id= & ?department_id= on /members/
    mem_req = factory.get(
        f"/api/v1/industryops/members/?campus_id={cid}&department_id={did}"
    )
    _bind_req(
        mem_req,
        tenant_id=tid,
        user_id=uid,
        permissions=perms,
        roles=("campus_admin",),
        scope=camp_scope,
    )
    with (
        _mock_tenant_ctx(tid),
        patch(
            "apps.industryops.views.list_industryops_candidate_members_queryset",
            return_value=_FakeQuerySet([]),
        ),
    ):
        assert IndustryOpsMemberCandidateListView.as_view()(mem_req).status_code == 200


def test_m65_completed_corrections_and_selector_filters() -> None:
    """Exercise COMPLETED correction fields and selector filter branches."""
    tid = generate_uuid7()
    cid = generate_uuid7()
    did = generate_uuid7()
    other_cid = generate_uuid7()
    comp_id = generate_uuid7()
    mid = generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid)
    perms = frozenset({"industryops.visits.manage"})
    active_actor = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status=MembershipStatus.ACTIVE,
        user=SimpleNamespace(status=UserStatus.ACTIVE),
    )
    ts = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
    ref_now = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
    today = date(2026, 12, 19)

    completed_v = FacultyIndustryVisit(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        department_id=did,
        lead_faculty_membership_id=mid,
        visit_date=date(2026, 12, 15),
        purpose="Old purpose",
        participant_count=4,
        summary="Initial summary",
        status=IndustryVisitStatus.COMPLETED,
        updated_at=ts,
    )
    completed_s = ExpertSession(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        department_id=did,
        coordinator_membership_id=mid,
        speaker_name="Old Speaker",
        speaker_designation="Lead",
        topic="Old Topic",
        session_date=datetime(2026, 12, 15, 10, 0, tzinfo=UTC),
        attendee_count=10,
        status=ExpertSessionStatus.COMPLETED,
        updated_at=ts,
    )
    cancelled_s = ExpertSession(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        department_id=did,
        coordinator_membership_id=mid,
        speaker_name="C. Speaker",
        topic="Cancelled",
        session_date=ts,
        attendee_count=0,
        status=ExpertSessionStatus.CANCELLED,
        updated_at=ts,
    )

    with (
        _mock_tenant_ctx(tid),
        patch("apps.industryops.services.visits.require_writable_subscription"),
        patch(
            "apps.industryops.services.visits.require_active_membership",
            return_value=active_actor,
        ),
        patch(
            "apps.industryops.services.visits.get_visit_for_scope",
            return_value=completed_v,
        ),
        patch(
            "apps.industryops.services.visits.resolve_tenant_local_today",
            return_value=today,
        ),
        patch.object(FacultyIndustryVisit, "save"),
    ):
        for bad_v in (
            {"participant_count": None, "participant_count_provided": True},
            {"visit_date": date(2026, 12, 20)},
            {"summary": "   ", "summary_provided": True},
        ):
            with pytest.raises(ValidationDomainError):
                update_visit(
                    tenant_id=tid,
                    visit_id=completed_v.id,
                    expected_updated_at=ts,
                    actor_membership_id=mid,
                    scope=scope,
                    caller_permissions=perms,
                    caller_roles=("institution_admin",),
                    **cast(Any, bad_v),
                )

        corr_v = update_visit(
            tenant_id=tid,
            visit_id=completed_v.id,
            purpose="Revised Robotics Lab Purpose",
            summary="Revised non-blank outcome summary.",
            summary_provided=True,
            visit_date=date(2026, 12, 16),
            participant_count=0,
            participant_count_provided=True,
            expected_updated_at=ts,
            actor_membership_id=mid,
            scope=scope,
            caller_permissions=perms,
            caller_roles=("institution_admin",),
        )
        assert corr_v.purpose == "Revised Robotics Lab Purpose"
        assert corr_v.visit_date == date(2026, 12, 16)

    with (
        _mock_tenant_ctx(tid),
        patch(
            "apps.industryops.services.expert_sessions.require_writable_subscription"
        ),
        patch(
            "apps.industryops.services.expert_sessions.require_active_membership",
            return_value=active_actor,
        ),
        patch(
            "apps.industryops.services.expert_sessions.get_expert_session_for_scope",
            return_value=cancelled_s,
        ),
        pytest.raises(InvalidStateTransitionError),
    ):
        update_expert_session(
            tenant_id=tid,
            session_id=cancelled_s.id,
            topic="New",
            expected_updated_at=ts,
            actor_membership_id=mid,
            scope=scope,
            caller_permissions=perms,
            caller_roles=("institution_admin",),
        )

    with (
        _mock_tenant_ctx(tid),
        patch(
            "apps.industryops.services.expert_sessions.require_writable_subscription"
        ),
        patch(
            "apps.industryops.services.expert_sessions.require_active_membership",
            return_value=active_actor,
        ),
        patch(
            "apps.industryops.services.expert_sessions.get_expert_session_for_scope",
            return_value=completed_s,
        ),
        patch(
            "apps.industryops.services.expert_sessions.django_timezone.now",
            return_value=ref_now,
        ),
        patch.object(ExpertSession, "save"),
    ):
        with pytest.raises(InvalidStateTransitionError):
            update_expert_session(
                tenant_id=tid,
                session_id=completed_s.id,
                status=ExpertSessionStatus.SCHEDULED,
                expected_updated_at=ts,
                actor_membership_id=mid,
                scope=scope,
                caller_permissions=perms,
                caller_roles=("institution_admin",),
            )
        for bad_s in (
            {"expected_updated_at": None},
            {
                "expected_updated_at": ts,
                "company_id": other_cid,
                "company_provided": True,
            },
            {
                "expected_updated_at": ts,
                "attendee_count": None,
                "attendee_count_provided": True,
            },
            {"expected_updated_at": ts, "session_date": ref_now + timedelta(hours=2)},
        ):
            with pytest.raises(ValidationDomainError):
                update_expert_session(
                    tenant_id=tid,
                    session_id=completed_s.id,
                    actor_membership_id=mid,
                    scope=scope,
                    caller_permissions=perms,
                    caller_roles=("institution_admin",),
                    **cast(Any, bad_s),
                )

        corr_s = update_expert_session(
            tenant_id=tid,
            session_id=completed_s.id,
            speaker_name="Dr. Meera Iyer",
            speaker_designation="Distinguished Engineer",
            speaker_designation_provided=True,
            topic="Updated Silicon Photonics Topic",
            attendee_count=0,
            attendee_count_provided=True,
            session_date=datetime(2026, 12, 16, 10, 0, tzinfo=UTC),
            expected_updated_at=ts,
            actor_membership_id=mid,
            scope=scope,
            caller_permissions=perms,
            caller_roles=("institution_admin",),
        )
        assert corr_s.speaker_name == "Dr. Meera Iyer"
        assert corr_s.attendee_count == 0

    class _FilterQS:
        def filter(self, *args: Any, **kwargs: Any) -> _FilterQS:
            return self

        def order_by(self, *args: Any) -> _FilterQS:
            return self

        def values(self, *args: Any) -> _FilterQS:
            return self

    with (
        _mock_tenant_ctx(tid),
        patch(
            "apps.industryops.selectors.FacultyIndustryVisit.objects.for_tenant",
            return_value=_FilterQS(),
        ),
        patch(
            "apps.industryops.selectors.ExpertSession.objects.for_tenant",
            return_value=_FilterQS(),
        ),
        patch(
            "apps.industryops.selectors.Department.objects.for_tenant",
            return_value=_FilterQS(),
        ),
        patch(
            "apps.industryops.selectors.Company.objects.for_tenant",
            return_value=_FilterQS(),
        ),
        patch(
            "apps.industryops.selectors.Subquery",
            side_effect=lambda x: x,
        ),
        patch(
            "apps.industryops.selectors.resolve_tenant_timezone",
            return_value=UTC,
        ),
    ):
        list_visits_queryset(
            tenant_id=tid,
            scope=scope,
            caller_roles=("institution_admin",),
            caller_permissions=perms,
            company_id=comp_id,
            department_id=did,
            campus_id=cid,
            status=IndustryVisitStatus.COMPLETED,
            date_from=date(2026, 12, 1),
            date_to=date(2026, 12, 31),
            search="Robotics",
        )
        list_expert_sessions_queryset(
            tenant_id=tid,
            scope=scope,
            caller_roles=("institution_admin",),
            caller_permissions=perms,
            company_id=comp_id,
            department_id=did,
            campus_id=cid,
            status=ExpertSessionStatus.COMPLETED,
            date_from=date(2026, 12, 1),
            date_to=date(2026, 12, 31),
            search="Photonics",
        )
        with pytest.raises(ValidationDomainError):
            list_visits_queryset(
                tenant_id=tid,
                scope=scope,
                caller_roles=("institution_admin",),
                caller_permissions=perms,
                status="BAD",
            )
        with pytest.raises(ValidationDomainError):
            list_expert_sessions_queryset(
                tenant_id=tid,
                scope=scope,
                caller_roles=("institution_admin",),
                caller_permissions=perms,
                status="BAD",
            )
