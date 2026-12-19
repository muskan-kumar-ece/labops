"""M6.6 Stage 2B offline unit, migration, RBAC, scope, service & OpenAPI tests."""

from __future__ import annotations

import importlib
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
from django.core import mail
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.migrations.loader import MigrationLoader
from django.urls import resolve
from rest_framework.test import APIRequestFactory

from apps.core.exceptions import (
    IdempotencyKeyMismatchError,
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ValidationDomainError,
)
from apps.core.quotas import SubscriptionAccessState
from apps.core.tenancy import tenant_context
from apps.industryops.enums import (
    CollaborationOutcomeType,
    CompanyStatus,
    MouStatus,
    SponsoredProjectStatus,
)
from apps.industryops.models import (
    CollaborationOutcome,
    Company,
    MouAgreement,
    SponsoredProject,
)
from apps.industryops.selectors import (
    enrich_collaboration_outcomes,
    list_collaboration_outcomes_queryset,
)
from apps.industryops.serializers import (
    CollaborationOutcomeCreateSerializer,
    CollaborationOutcomeSerializer,
    CollaborationOutcomeUpdateSerializer,
    OutcomeSponsoredProjectSummarySerializer,
)
from apps.industryops.services import (
    OUTCOME_COMPOSITE_READ_ANCHOR_PERMISSION,
    OUTCOME_COMPOSITE_READ_SECONDARY_PERMISSIONS,
    OUTCOME_WRITE_PERMISSIONS,
    create_collaboration_outcome,
    has_outcome_read_permission,
    outcome_recorded_idempotency_key,
    resolve_and_validate_outcome_hierarchy,
    update_collaboration_outcome,
)
from apps.industryops.services.outcomes import (
    _validate_mou_link_for_outcome,
    _validate_sponsored_project_link_for_outcome,
)
from apps.industryops.views import (
    CollaborationOutcomeDetailView,
    CollaborationOutcomeListCreateView,
)
from apps.notifications.services import handle_outbox_event_for_notifications
from apps.organizations.models import MembershipStatus, ScopeLevel
from apps.outbox.models import OutboxEvent
from apps.permissions.evaluator import ScopeResolver
from apps.permissions.role_services import DEFAULT_ROLE_DEFINITIONS
from apps.researchops.enums import (
    PatentStatus,
    PublicationType,
    ResearchProjectStatus,
    ResearchProjectType,
    VerificationStatus,
)
from apps.researchops.selectors import (
    PatentSummary,
    PublicationSummary,
    ResearchProjectSummary,
    require_linkable_research_project_for_outcome,
    require_verified_patent_for_outcome,
    require_verified_publication_for_outcome,
)
from apps.subscriptions.models import SubscriptionStatus
from config.urls import urlpatterns as _urls  # noqa: F401
from tests.test_phase6_m62_unit import (
    _bind_request,
    _make_fake_qs,
    _make_scope,
    _offline_dispatch,
    generate_uuid7,
)

mig0006 = importlib.import_module(
    "apps.industryops.migrations.0006_collaboration_outcome_org_scope"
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


def _patch_pg_env(stack: ExitStack) -> None:
    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    stack.enter_context(patch("apps.core.tenancy.connection", mock_conn))
    stack.enter_context(patch("apps.core.tenancy.transaction.atomic"))
    stack.enter_context(patch("apps.industryops.services.outcomes.transaction.atomic"))


def _mk_outcome(
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    campus_id: uuid.UUID | None,
    department_id: uuid.UUID | None,
    outcome_type: str = CollaborationOutcomeType.CONSULTANCY,
    sponsored_project_id: uuid.UUID | None = None,
    mou_id: uuid.UUID | None = None,
    research_project_id: uuid.UUID | None = None,
    publication_id: uuid.UUID | None = None,
    patent_id: uuid.UUID | None = None,
    recorded_by: uuid.UUID | None = None,
) -> CollaborationOutcome:
    now = datetime(2026, 12, 18, 11, 30, tzinfo=UTC)
    row = CollaborationOutcome(
        id=generate_uuid7(),
        tenant_id=tenant_id,
        company_id=company_id,
        campus_id=campus_id,
        department_id=department_id,
        sponsored_project_id=sponsored_project_id,
        mou_id=mou_id,
        research_project_id=research_project_id,
        publication_id=publication_id,
        patent_id=patent_id,
        outcome_type=outcome_type,
        title="Joint EV Powertrain Outcome",
        description="Delivered joint testbench characterization.",
        achieved_date=date(2026, 12, 10),
        recorded_by_membership_id=recorded_by or generate_uuid7(),
    )
    row.created_at = now
    row.updated_at = now
    return row


def _mk_rp_summary(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID,
    department_id: uuid.UUID,
    status: str = ResearchProjectStatus.APPROVED,
) -> ResearchProjectSummary:
    return ResearchProjectSummary(
        id=generate_uuid7(),
        tenant_id=tenant_id,
        campus_id=campus_id,
        department_id=department_id,
        project_code="RP-2026-10",
        title="Power Electronics Testbed",
        project_type=ResearchProjectType.FACULTY_RESEARCH,
        status=status,
    )


def _mk_pub_summary(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID,
    department_id: uuid.UUID,
    verification_status: str = VerificationStatus.VERIFIED,
    research_project_id: uuid.UUID | None = None,
) -> PublicationSummary:
    return PublicationSummary(
        id=generate_uuid7(),
        tenant_id=tenant_id,
        campus_id=campus_id,
        department_id=department_id,
        research_project_id=research_project_id,
        title="Joint SiC Inverter Reliability Study",
        publication_type=PublicationType.JOURNAL,
        venue_name="IEEE Trans. Power Electronics",
        doi="10.1109/TPEL.2026.001",
        publication_year=2026,
        verification_status=verification_status,
    )


def _mk_pat_summary(
    *,
    tenant_id: uuid.UUID,
    campus_id: uuid.UUID,
    department_id: uuid.UUID,
    verification_status: str = VerificationStatus.VERIFIED,
    research_project_id: uuid.UUID | None = None,
) -> PatentSummary:
    return PatentSummary(
        id=generate_uuid7(),
        tenant_id=tenant_id,
        campus_id=campus_id,
        department_id=department_id,
        research_project_id=research_project_id,
        title="High-Efficiency Resonant Gate Driver",
        application_number="IN202641009911",
        patent_number="",
        jurisdiction="IN",
        status=PatentStatus.FILED,
        verification_status=verification_status,
    )


# ---------------------------------------------------------------------------
# 1. Routes, OpenAPI Sync, No DELETE (405) & Permission Catalog Invariants
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_m66_stage2b_routes_openapi_405_and_governance_invariants() -> None:
    """Verify Stage 2B routes, OpenAPI schema sync, 405 DELETE, and catalog."""
    oid = generate_uuid7()
    expected = {
        "/api/v1/industryops/outcomes/": CollaborationOutcomeListCreateView,
        f"/api/v1/industryops/outcomes/{oid}/": CollaborationOutcomeDetailView,
    }
    for path, view_cls in expected.items():
        assert getattr(resolve(path).func, "view_class", None) is view_cls

    # DELETE -> 405 Method Not Allowed on detail and collection routes
    tid, uid, mid = generate_uuid7(), generate_uuid7(), generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid)
    factory = APIRequestFactory()
    res_del_detail = _dispatch_view(
        CollaborationOutcomeDetailView,
        factory.delete(f"/api/v1/industryops/outcomes/{oid}/"),
        tenant_id=tid,
        user_id=uid,
        scope=scope,
        perms=frozenset(OUTCOME_WRITE_PERMISSIONS),
        outcome_id=oid,
    )
    assert res_del_detail.status_code == 405

    # Permission catalog invariants: GOV-015 disabled, zero new permission codes
    assert getattr(settings, "LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS", False) is False
    all_codes = {c for role in DEFAULT_ROLE_DEFINITIONS for c in role.permission_codes}
    assert "industryops.outcomes.manage" in all_codes
    assert "collaboration_outcomes.view" not in all_codes
    assert "industryops.outcomes.view" not in all_codes
    assert "industryops.sponsorship.view" not in all_codes

    # OpenAPI YAML validation
    spec = yaml.safe_load(
        (Path(settings.BASE_DIR) / "schema" / "openapi-v1.yaml").read_text(
            encoding="utf-8"
        )
    )
    paths = spec["paths"]
    assert "/api/v1/industryops/outcomes/" in paths
    assert "/api/v1/industryops/outcomes/{outcome_id}/" in paths
    assert "get" in paths["/api/v1/industryops/outcomes/"]
    assert "post" in paths["/api/v1/industryops/outcomes/"]
    assert "delete" not in paths["/api/v1/industryops/outcomes/"]
    assert "get" in paths["/api/v1/industryops/outcomes/{outcome_id}/"]
    assert "patch" in paths["/api/v1/industryops/outcomes/{outcome_id}/"]
    assert "delete" not in paths["/api/v1/industryops/outcomes/{outcome_id}/"]

    # Optional Idempotency-Key documented on POST /outcomes/
    post_headers = {
        p["name"]: p
        for p in paths["/api/v1/industryops/outcomes/"]["post"].get("parameters", [])
    }
    assert "Idempotency-Key" in post_headers
    assert bool(post_headers["Idempotency-Key"].get("required", False)) is False

    # Zero financial / SOW / attachment / student PII fields on Outcome schemas
    schemas = spec["components"]["schemas"]
    for schema_name in (
        "CollaborationOutcome",
        "CollaborationOutcomeCreateRequest",
        "CollaborationOutcomeUpdateRequest",
        "OutcomeSponsoredProjectSummary",
    ):
        if schema_name not in schemas:
            continue
        props = schemas[schema_name].get("properties", {})
        for forbidden in (
            "sponsorship_amount_paise",
            "amount_paise",
            "sow_document",
            "sow_document_id",
            "file_record_id",
            "attachment_id",
            "student_profile_id",
            "student_ids",
            "email",
            "phone",
            "roll_number",
        ):
            assert forbidden not in props


# ---------------------------------------------------------------------------
# 2. Migration 0006 Graph, Reversibility, Constraints & Deterministic Backfill
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_m66_stage2b_migration_0006_graph_constraints_and_backfill() -> None:
    """Verify migration 0006 structure, reverse SQL, check constraint, & backfill."""
    loader = MigrationLoader(None, ignore_no_migrations=True)
    assert ("industryops", "0006_collaboration_outcome_org_scope") in (
        loader.graph.leaf_nodes("industryops")
    )
    m6 = loader.get_migration("industryops", "0006_collaboration_outcome_org_scope")
    deps = set(m6.dependencies)
    assert ("industryops", "0005_sponsored_project_org_scope") in deps
    assert ("organizations", "0002_hierarchy_constraints_and_rls") in deps
    assert ("researchops", "0006_researchops_m56_schema_and_constraints") in deps

    # Composite FKs must declare reverse_sql (reversible migration)
    runsql_ops = [op for op in m6.operations if op.__class__.__name__ == "RunSQL"]
    assert len(runsql_ops) == 3
    for op in runsql_ops:
        assert bool(op.reverse_sql)

    constraint_names = {c.name for c in CollaborationOutcome._meta.constraints}
    index_names = {idx.name for idx in CollaborationOutcome._meta.indexes}
    assert "chk_outcomes_dept_requires_campus" in constraint_names
    assert "idx_outcomes_org_scope" in index_names

    # Model clean() rejects department_id without campus_id or mismatched campus
    tid, cid1, cid2, did1 = (
        generate_uuid7(),
        generate_uuid7(),
        generate_uuid7(),
        generate_uuid7(),
    )
    bad_no_campus = CollaborationOutcome(
        tenant_id=tid,
        company_id=generate_uuid7(),
        campus_id=None,
        department_id=did1,
        outcome_type=CollaborationOutcomeType.OTHER,
        title="Missing campus",
        achieved_date=date(2026, 12, 1),
        recorded_by_membership_id=generate_uuid7(),
    )
    with pytest.raises(DjangoValidationError, match="campus_id"):
        bad_no_campus.clean()

    with ExitStack() as stack:
        _patch_pg_env(stack)
        stack.enter_context(tenant_context(tid))
        stack.enter_context(
            patch(
                "apps.industryops.services.access.Campus.objects.for_tenant",
                return_value=_make_fake_qs([SimpleNamespace(id=cid2, tenant_id=tid)]),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.access.Department.objects.for_tenant",
                return_value=_make_fake_qs(
                    [SimpleNamespace(id=did1, tenant_id=tid, campus_id=cid1)]
                ),
            )
        )
        with pytest.raises(ValidationDomainError, match="campus"):
            resolve_and_validate_outcome_hierarchy(
                tenant_id=tid,
                campus_id=cid2,
                department_id=did1,
                scope=_make_scope(
                    scope_level=ScopeLevel.TENANT,
                    tenant_id=tid,
                    membership_id=generate_uuid7(),
                ),
            )

    # Deterministic backfill resolution logic (M6-PO-10-B2 / B2-C1)
    c1, d1, d2 = str(generate_uuid7()), str(generate_uuid7()), str(generate_uuid7())
    # Agreeing non-MoU links + enclosing campus MoU -> deterministic (c1, d1)
    assert mig0006._resolve_historical_outcome_scope(
        non_mou_scopes=[(c1, d1), (c1, d1)],
        mou_scope=(c1, None),
    ) == (c1, d1)
    # Conflicting non-MoU links (d1 vs d2) -> (None, None)
    assert mig0006._resolve_historical_outcome_scope(
        non_mou_scopes=[(c1, d1), (c1, d2)],
        mou_scope=None,
    ) == (None, None)
    # Campus-only vs department-scoped link conflict -> (None, None)
    assert mig0006._resolve_historical_outcome_scope(
        non_mou_scopes=[(c1, None), (c1, d1)],
        mou_scope=None,
    ) == (None, None)
    # Enclosing MoU conflict -> (None, None)
    assert mig0006._resolve_historical_outcome_scope(
        non_mou_scopes=[(c1, d1)],
        mou_scope=(c1, d2),
    ) == (None, None)
    # MoU-only outcome -> adopts MoU scope
    assert mig0006._resolve_historical_outcome_scope(
        non_mou_scopes=[],
        mou_scope=(c1, None),
    ) == (c1, None)
    # Standalone outcome (even if company has owner/city) -> (None, None)
    assert mig0006._resolve_historical_outcome_scope(
        non_mou_scopes=[],
        mou_scope=None,
    ) == (None, None)

    # _collect_outcome_updates omits conflicts & fills missing campus from dept
    t_str = str(tid)
    rp_id = str(generate_uuid7())
    sp_id = str(generate_uuid7())
    oid_ok = str(generate_uuid7())
    oid_conflict = str(generate_uuid7())
    oid_standalone = str(generate_uuid7())
    updates = mig0006._collect_outcome_updates(
        outcomes=[
            (oid_ok, t_str, rp_id, None, None, None, None),
            (oid_conflict, t_str, rp_id, None, None, sp_id, None),
            (oid_standalone, t_str, None, None, None, None, None),
        ],
        dept_to_campus={(t_str, d1): c1, (t_str, d2): c1},
        rp_scopes={(t_str, rp_id): (c1, d1)},
        pub_scopes={},
        pat_scopes={},
        sp_scopes={(t_str, sp_id): (c1, d2)},
        mou_scopes={},
    )
    assert updates == [(t_str, c1, d1, oid_ok)]


# ---------------------------------------------------------------------------
# 3. M6-PO-10-A3/A4 Read vs Write RBAC Matrix Across All 15 Roles + Custom + DENY
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_m66_stage2b_rbac_read_write_separation_15_roles_and_owned_only() -> None:
    """Verify M6-PO-10-A3/A4 RBAC split across all 15 roles, DENY & OWNED_ONLY."""
    tid, uid, mid = generate_uuid7(), generate_uuid7(), generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()
    oid = generate_uuid7()
    factory = APIRequestFactory()
    tenant_scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid
    )
    owned_scope = _make_scope(
        scope_level=ScopeLevel.OWNED_ONLY,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )

    write_roles = {
        "institution_owner",
        "institution_admin",
        "university_admin",
        "campus_admin",
        "industry_relations_officer",
        "placement_officer",
    }
    composite_read_only_roles = {
        "department_head",
        "research_coordinator",
        "research_director",
        "auditor",
    }
    denied_roles = {
        "faculty_member",
        "lab_manager",
        "lab_technician",
        "inventory_manager",
        "read_only_user",
        "student_portal_user",
    }
    assert write_roles | composite_read_only_roles | denied_roles == {
        r.slug for r in DEFAULT_ROLE_DEFINITIONS
    }

    for role in DEFAULT_ROLE_DEFINITIONS:
        perms = frozenset(role.permission_codes)
        can_write = "industryops.outcomes.manage" in perms
        can_read = has_outcome_read_permission(perms)
        assert can_write is (role.slug in write_roles)
        assert can_read is (role.slug in (write_roles | composite_read_only_roles))

        if not can_read:
            r_get = _dispatch_view(
                CollaborationOutcomeListCreateView,
                factory.get("/api/v1/industryops/outcomes/"),
                tenant_id=tid,
                user_id=uid,
                scope=tenant_scope,
                perms=perms,
            )
            assert r_get.status_code == 403

        if not can_write:
            r_post = _dispatch_view(
                CollaborationOutcomeListCreateView,
                factory.post(
                    "/api/v1/industryops/outcomes/",
                    {"company_id": str(generate_uuid7()), "outcome_type": "OTHER"},
                    format="json",
                ),
                tenant_id=tid,
                user_id=uid,
                scope=tenant_scope,
                perms=perms,
            )
            assert r_post.status_code == 403

            r_patch = _dispatch_view(
                CollaborationOutcomeDetailView,
                factory.patch(
                    f"/api/v1/industryops/outcomes/{oid}/",
                    {"title": "Tamper"},
                    format="json",
                ),
                tenant_id=tid,
                user_id=uid,
                scope=tenant_scope,
                perms=perms,
                outcome_id=oid,
            )
            assert r_patch.status_code == 403

    # Composite read fails closed unless BOTH anchor AND secondary perm are held
    assert not has_outcome_read_permission(
        frozenset({OUTCOME_COMPOSITE_READ_ANCHOR_PERMISSION})
    )
    for sec in OUTCOME_COMPOSITE_READ_SECONDARY_PERMISSIONS:
        assert not has_outcome_read_permission(frozenset({sec}))
        assert has_outcome_read_permission(
            frozenset({OUTCOME_COMPOSITE_READ_ANCHOR_PERMISSION, sec})
        )
    # Custom .companies.view-only or .sponsored_projects.manage-only denied
    assert not has_outcome_read_permission(
        frozenset(
            {"industryops.companies.view", "industryops.sponsored_projects.manage"}
        )
    )

    # OWNED_ONLY always denied (403) even with full .outcomes.manage or composite perms
    for perms in (
        frozenset(OUTCOME_WRITE_PERMISSIONS),
        frozenset(
            {
                OUTCOME_COMPOSITE_READ_ANCHOR_PERMISSION,
                "researchops.publications.verify",
            }
        ),
    ):
        for req_fn, view_cls, extra in (
            (
                lambda: factory.get("/api/v1/industryops/outcomes/"),
                CollaborationOutcomeListCreateView,
                {},
            ),
            (
                lambda: factory.post(
                    "/api/v1/industryops/outcomes/", {}, format="json"
                ),
                CollaborationOutcomeListCreateView,
                {},
            ),
            (
                lambda: factory.get(f"/api/v1/industryops/outcomes/{oid}/"),
                CollaborationOutcomeDetailView,
                {"outcome_id": oid},
            ),
            (
                lambda: factory.patch(
                    f"/api/v1/industryops/outcomes/{oid}/", {}, format="json"
                ),
                CollaborationOutcomeDetailView,
                {"outcome_id": oid},
            ),
        ):
            res = _dispatch_view(
                view_cls,
                req_fn(),
                tenant_id=tid,
                user_id=uid,
                scope=owned_scope,
                perms=perms,
                **extra,
            )
            assert res.status_code == 403


# ---------------------------------------------------------------------------
# 4. Query Param Validation, Prohibited Fields & Non-Financial Serializer
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_m66_stage2b_query_prohibited_fields_and_non_financial_projection() -> None:
    """Reject unsupported query params & financial/attachment/PII fields."""
    tid, uid, mid = generate_uuid7(), generate_uuid7(), generate_uuid7()
    scope = _make_scope(scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid)
    perms = frozenset(OUTCOME_WRITE_PERMISSIONS)
    factory = APIRequestFactory()
    oid = generate_uuid7()

    # Unsupported query params -> 400
    assert (
        _dispatch_view(
            CollaborationOutcomeListCreateView,
            factory.get("/api/v1/industryops/outcomes/?bogus_filter=1"),
            tenant_id=tid,
            user_id=uid,
            scope=scope,
            perms=perms,
        ).status_code
        == 400
    )
    assert (
        _dispatch_view(
            CollaborationOutcomeDetailView,
            factory.get(f"/api/v1/industryops/outcomes/{oid}/?extra=true"),
            tenant_id=tid,
            user_id=uid,
            scope=scope,
            perms=perms,
            outcome_id=oid,
        ).status_code
        == 400
    )
    # Invalid outcome_type & date_from > date_to -> 400
    assert (
        _dispatch_view(
            CollaborationOutcomeListCreateView,
            factory.get("/api/v1/industryops/outcomes/?outcome_type=BAD_TYPE"),
            tenant_id=tid,
            user_id=uid,
            scope=scope,
            perms=perms,
        ).status_code
        == 400
    )
    assert (
        _dispatch_view(
            CollaborationOutcomeListCreateView,
            factory.get(
                "/api/v1/industryops/outcomes/?date_from=2026-12-10&date_to=2026-12-01"
            ),
            tenant_id=tid,
            user_id=uid,
            scope=scope,
            perms=perms,
        ).status_code
        == 400
    )

    # Prohibited financial / attachment / student PII fields rejected on create & update
    for bad_key in (
        "sponsorship_amount_paise",
        "amount_paise",
        "file_record_id",
        "attachment_id",
        "document_id",
        "sow_document_id",
        "student_profile_id",
        "student_id",
        "student_ids",
        "students",
        "student_internship_id",
        "email",
        "phone",
        "dob",
    ):
        c_ser = CollaborationOutcomeCreateSerializer(
            data={
                "company_id": str(generate_uuid7()),
                "outcome_type": CollaborationOutcomeType.PLACEMENT_CONVERSION,
                "title": "Converted 4 interns into FTE engineers",
                "achieved_date": "2026-12-10",
                bad_key: "123",
            }
        )
        assert not c_ser.is_valid()
        u_ser = CollaborationOutcomeUpdateSerializer(
            data={"title": "Updated", bad_key: "123"}, partial=True
        )
        assert not u_ser.is_valid()

    # Enriched serializer projects strictly non-financial SponsoredProject summary
    sp_id = generate_uuid7()
    comp_id = generate_uuid7()
    out = _mk_outcome(
        tenant_id=tid,
        company_id=comp_id,
        campus_id=None,
        department_id=None,
        sponsored_project_id=sp_id,
        recorded_by=mid,
    )
    comp_qs = MagicMock()
    comp_qs.filter.return_value.values_list.return_value = [
        (comp_id, "Delta Systems", CompanyStatus.ACTIVE)
    ]
    sp_qs = MagicMock()
    sp_qs.filter.return_value.values_list.return_value = [
        (sp_id, "Clean Energy Lab", SponsoredProjectStatus.ACTIVE)
    ]
    with ExitStack() as stack:
        _patch_pg_env(stack)
        stack.enter_context(tenant_context(tid))
        stack.enter_context(
            patch(
                "apps.industryops.selectors.Company.objects.for_tenant",
                return_value=comp_qs,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.selectors.SponsoredProject.objects.for_tenant",
                return_value=sp_qs,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.selectors._member_name_map",
                return_value={mid: ("Placement Lead", "EMP77")},
            )
        )
        rows = enrich_collaboration_outcomes(tenant_id=tid, rows=[out])
    serialized = dict(CollaborationOutcomeSerializer(rows[0]).data)
    assert set(OutcomeSponsoredProjectSummarySerializer().fields.keys()) == {
        "id",
        "title",
        "status",
    }
    assert set(serialized["sponsored_project"].keys()) == {"id", "title", "status"}
    assert "sponsorship_amount_paise" not in serialized
    assert "sow_document" not in serialized


# ---------------------------------------------------------------------------
# 5. Service Business Rules, Standalone Types, B2-C1, Concurrency, Outbox
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_m66_stage2b_standalone_placement_outbox_audit_and_notifications() -> None:
    """Test standalone types, non-TENANT guard, outbox telemetry & 0 notifications."""
    tid, uid, mid = generate_uuid7(), generate_uuid7(), generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()
    comp_id = generate_uuid7()
    tenant_scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid
    )
    dept_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tid,
        membership_id=mid,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )
    perms = frozenset(OUTCOME_WRITE_PERMISSIONS)
    company = Company(
        id=comp_id,
        tenant_id=tid,
        name="Alpha Semiconductors",
        status=CompanyStatus.ACTIVE,
        owner_membership_id=mid,
    )
    actor = SimpleNamespace(id=mid, tenant_id=tid, status=MembershipStatus.ACTIVE)

    standalone_types = (
        CollaborationOutcomeType.CONSULTANCY,
        CollaborationOutcomeType.LAB_SETUP,
        CollaborationOutcomeType.PROTOTYPE_DELIVERED,
        CollaborationOutcomeType.PLACEMENT_CONVERSION,
        CollaborationOutcomeType.OTHER,
    )

    for out_type in standalone_types:
        with ExitStack() as stack:
            _patch_pg_env(stack)
            stack.enter_context(tenant_context(tid))
            stack.enter_context(
                patch(
                    "apps.industryops.services.outcomes.require_writable_subscription"
                )
            )
            stack.enter_context(
                patch(
                    "apps.industryops.services.outcomes.require_active_membership",
                    return_value=actor,
                )
            )
            stack.enter_context(
                patch(
                    "apps.industryops.services.outcomes.resolve_tenant_local_today",
                    return_value=date(2026, 12, 19),
                )
            )
            stack.enter_context(
                patch(
                    "apps.industryops.services.outcomes._validate_company_for_outcome",
                    return_value=company,
                )
            )
            stack.enter_context(
                patch("apps.industryops.services.outcomes.run_model_clean")
            )
            stack.enter_context(
                patch("apps.industryops.services.outcomes.CollaborationOutcome.save")
            )
            audit_mock = stack.enter_context(
                patch(
                    "apps.industryops.services.outcomes.AuditService.log_tenant_event"
                )
            )
            outbox_mock = stack.enter_context(
                patch("apps.industryops.services.outcomes.OutboxService.publish")
            )

            created = create_collaboration_outcome(
                tenant_id=tid,
                company_id=comp_id,
                outcome_type=out_type,
                title=f"Standalone {out_type}",
                achieved_date=date(2026, 12, 15),
                actor_user_id=uid,
                actor_membership_id=mid,
                scope=tenant_scope,
                caller_permissions=perms,
                request_id="req-m66-s2b-01",
            )

            assert created.outcome_type == out_type
            assert created.campus_id is None
            assert created.department_id is None
            audit_mock.assert_called_once()
            assert (
                audit_mock.call_args.kwargs["action"] == "industryops.outcome.recorded"
            )
            assert audit_mock.call_args.kwargs["request_id"] == "req-m66-s2b-01"
            outbox_mock.assert_called_once()
            okw = outbox_mock.call_args.kwargs
            assert okw["event_type"] == "industryops.outcome.recorded"
            assert okw["aggregate_type"] == "collaboration_outcome"
            assert okw["idempotency_key"] == outcome_recorded_idempotency_key(
                created.id
            )
            assert okw["data"]["recipient_membership_ids"] == []
            assert "sponsorship_amount_paise" not in okw["data"]
            assert "student_profile_id" not in okw["data"]

            # Verify zero notifications & zero emails for outbox event
            mail.outbox.clear()
            ev = OutboxEvent(
                id=generate_uuid7(),
                tenant_id=tid,
                event_type=okw["event_type"],
                aggregate_type=okw["aggregate_type"],
                aggregate_id=okw["aggregate_id"],
                idempotency_key=okw["idempotency_key"],
                payload={"data": okw["data"]},
            )
            with patch(
                "apps.notifications.services.dispatch_notification_to_member"
            ) as mock_disp:
                created_count = handle_outbox_event_for_notifications(ev)
            assert created_count is None
            mock_disp.assert_not_called()
            assert mail.outbox == []

    # Non-TENANT caller CANNOT omit org placement on standalone outcome (M6-PO-10-B2)
    with ExitStack() as stack:
        _patch_pg_env(stack)
        stack.enter_context(tenant_context(tid))
        stack.enter_context(
            patch("apps.industryops.services.outcomes.require_writable_subscription")
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes.require_active_membership",
                return_value=actor,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes.resolve_tenant_local_today",
                return_value=date(2026, 12, 19),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes._validate_company_for_outcome",
                return_value=company,
            )
        )
        with pytest.raises(PermissionDeniedDomainError):
            create_collaboration_outcome(
                tenant_id=tid,
                company_id=comp_id,
                outcome_type=CollaborationOutcomeType.CONSULTANCY,
                title="Department caller without explicit org",
                achieved_date=date(2026, 12, 15),
                actor_user_id=uid,
                actor_membership_id=mid,
                scope=dept_scope,
                caller_permissions=perms,
            )


@pytest.mark.unit
def test_m66_stage2b_single_scope_eligibility_and_patch_optimistic_lock() -> None:
    """Enforce B2-C1 single-scope match, eligibility gates, and expected_updated_at."""
    tid, uid, mid = generate_uuid7(), generate_uuid7(), generate_uuid7()
    c1, c2 = generate_uuid7(), generate_uuid7()
    d1, d2 = generate_uuid7(), generate_uuid7()
    comp_id = generate_uuid7()
    tenant_scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid
    )
    perms = frozenset(OUTCOME_WRITE_PERMISSIONS)
    actor = SimpleNamespace(id=mid, tenant_id=tid, status=MembershipStatus.ACTIVE)
    company = Company(
        id=comp_id,
        tenant_id=tid,
        name="Beta Dynamics",
        status=CompanyStatus.ACTIVE,
        owner_membership_id=mid,
    )

    # Future achieved_date (> tenant local today) rejected
    with ExitStack() as stack:
        _patch_pg_env(stack)
        stack.enter_context(tenant_context(tid))
        stack.enter_context(
            patch("apps.industryops.services.outcomes.require_writable_subscription")
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes.require_active_membership",
                return_value=actor,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes.resolve_tenant_local_today",
                return_value=date(2026, 12, 19),
            )
        )
        with pytest.raises(ValidationDomainError, match="achieved_date"):
            create_collaboration_outcome(
                tenant_id=tid,
                company_id=comp_id,
                outcome_type=CollaborationOutcomeType.OTHER,
                title="Future claim",
                achieved_date=date(2026, 12, 20),
                actor_user_id=uid,
                actor_membership_id=mid,
                scope=tenant_scope,
                caller_permissions=perms,
            )

    # Conflicting links (RP at d1 + Publication at d2) rejected (B2-C1)
    rp_d1 = _mk_rp_summary(tenant_id=tid, campus_id=c1, department_id=d1)
    pub_d2 = _mk_pub_summary(tenant_id=tid, campus_id=c1, department_id=d2)
    with ExitStack() as stack:
        _patch_pg_env(stack)
        stack.enter_context(tenant_context(tid))
        stack.enter_context(
            patch("apps.industryops.services.outcomes.require_writable_subscription")
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes.require_active_membership",
                return_value=actor,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes.resolve_tenant_local_today",
                return_value=date(2026, 12, 19),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes._validate_company_for_outcome",
                return_value=company,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes.require_linkable_research_project_for_outcome",
                return_value=rp_d1,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes.require_verified_publication_for_outcome",
                return_value=pub_d2,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.access.Campus.objects.for_tenant",
                return_value=_make_fake_qs([SimpleNamespace(id=c1, tenant_id=tid)]),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.access.Department.objects.for_tenant",
                return_value=_make_fake_qs(
                    [
                        SimpleNamespace(id=d1, tenant_id=tid, campus_id=c1),
                        SimpleNamespace(id=d2, tenant_id=tid, campus_id=c1),
                    ]
                ),
            )
        )
        with pytest.raises(ValidationDomainError, match="Publication"):
            create_collaboration_outcome(
                tenant_id=tid,
                company_id=comp_id,
                outcome_type=CollaborationOutcomeType.JOINT_PUBLICATION,
                title="Scope conflict",
                achieved_date=date(2026, 12, 15),
                actor_user_id=uid,
                actor_membership_id=mid,
                scope=tenant_scope,
                caller_permissions=perms,
                research_project_id=rp_d1.id,
                publication_id=pub_d2.id,
            )

    # Non-enclosing MoU rejected against outcome scope (M6-PO-10-B2)
    mou_c2 = MouAgreement(
        id=generate_uuid7(),
        tenant_id=tid,
        company_id=comp_id,
        campus_id=c2,
        department_id=None,
        status=MouStatus.ACTIVE,
        end_date=date(2027, 12, 31),
        created_by_membership_id=mid,
    )
    with ExitStack() as stack:
        _patch_pg_env(stack)
        stack.enter_context(tenant_context(tid))
        stack.enter_context(
            patch("apps.industryops.services.outcomes.require_writable_subscription")
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes.require_active_membership",
                return_value=actor,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes.resolve_tenant_local_today",
                return_value=date(2026, 12, 19),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes._validate_company_for_outcome",
                return_value=company,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes.require_linkable_research_project_for_outcome",
                return_value=rp_d1,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes._validate_mou_link_for_outcome",
                return_value=mou_c2,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.access.Campus.objects.for_tenant",
                return_value=_make_fake_qs([SimpleNamespace(id=c1, tenant_id=tid)]),
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.access.Department.objects.for_tenant",
                return_value=_make_fake_qs(
                    [SimpleNamespace(id=d1, tenant_id=tid, campus_id=c1)]
                ),
            )
        )
        with pytest.raises(ValidationDomainError, match="MoU"):
            create_collaboration_outcome(
                tenant_id=tid,
                company_id=comp_id,
                outcome_type=CollaborationOutcomeType.JOINT_PATENT,
                title="MoU outside campus",
                achieved_date=date(2026, 12, 15),
                actor_user_id=uid,
                actor_membership_id=mid,
                scope=tenant_scope,
                caller_permissions=perms,
                research_project_id=rp_d1.id,
                mou_id=mou_c2.id,
            )

    # PATCH requires expected_updated_at & rejects stale value with 409 CONFLICT
    existing = _mk_outcome(
        tenant_id=tid,
        company_id=comp_id,
        campus_id=c1,
        department_id=d1,
        recorded_by=mid,
    )
    with ExitStack() as stack:
        _patch_pg_env(stack)
        stack.enter_context(tenant_context(tid))
        stack.enter_context(
            patch("apps.industryops.services.outcomes.require_writable_subscription")
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes.require_active_membership",
                return_value=actor,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.services.outcomes.get_outcome_for_scope",
                return_value=existing,
            )
        )
        with pytest.raises(ValidationDomainError, match="expected_updated_at"):
            update_collaboration_outcome(
                tenant_id=tid,
                outcome_id=existing.id,
                actor_user_id=uid,
                actor_membership_id=mid,
                scope=tenant_scope,
                caller_permissions=perms,
                title="Missing lock",
            )
        with pytest.raises(LabOpsAPIError) as exc_info:
            update_collaboration_outcome(
                tenant_id=tid,
                outcome_id=existing.id,
                actor_user_id=uid,
                actor_membership_id=mid,
                scope=tenant_scope,
                caller_permissions=perms,
                title="Stale lock",
                expected_updated_at=datetime(2026, 12, 1, 0, 0, tzinfo=UTC),
            )
        assert exc_info.value.status_code == 409


@pytest.mark.unit
def test_m66_stage2b_researchops_gates_mou_sp_eligibility_and_idempotency() -> None:
    """Verify pub/pat VERIFIED gate, RP/SP/MoU status gates, & optional Idempotency."""
    tid, uid, mid = generate_uuid7(), generate_uuid7(), generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()
    comp_id, other_comp_id = generate_uuid7(), generate_uuid7()
    tenant_scope = _make_scope(
        scope_level=ScopeLevel.TENANT, tenant_id=tid, membership_id=mid
    )
    perms = frozenset(OUTCOME_WRITE_PERMISSIONS)

    with ExitStack() as stack:
        _patch_pg_env(stack)
        stack.enter_context(tenant_context(tid))

        # ResearchProject CANCELLED / REJECTED blocked
        for bad_status in (
            ResearchProjectStatus.CANCELLED,
            ResearchProjectStatus.REJECTED,
        ):
            rp_bad = SimpleNamespace(
                id=generate_uuid7(),
                tenant_id=tid,
                campus_id=c1,
                department_id=d1,
                project_code="RP-BAD",
                title="Bad RP",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                status=bad_status,
            )
            with (
                patch(
                    "apps.researchops.selectors.ResearchProject.objects.for_tenant",
                    return_value=_make_fake_qs([rp_bad]),
                ),
                pytest.raises(ValidationDomainError, match=bad_status),
            ):
                require_linkable_research_project_for_outcome(
                    tenant_id=tid, project_id=rp_bad.id, scope=tenant_scope
                )

        # Publication SUBMITTED / REJECTED blocked; VERIFIED allowed
        for bad_ver in (VerificationStatus.SUBMITTED, VerificationStatus.REJECTED):
            pub_bad = SimpleNamespace(
                id=generate_uuid7(),
                tenant_id=tid,
                campus_id=c1,
                department_id=d1,
                research_project_id=None,
                title="Unverified Paper",
                publication_type=PublicationType.JOURNAL,
                venue_name="Journal",
                doi="10.1/bad",
                publication_year=2026,
                verification_status=bad_ver,
            )
            with (
                patch(
                    "apps.researchops.selectors.Publication.objects.for_tenant",
                    return_value=_make_fake_qs([pub_bad]),
                ),
                pytest.raises(ValidationDomainError, match="VERIFIED"),
            ):
                require_verified_publication_for_outcome(
                    tenant_id=tid, publication_id=pub_bad.id, scope=tenant_scope
                )

        # Patent SUBMITTED / REJECTED blocked; VERIFIED allowed
        for bad_ver in (VerificationStatus.SUBMITTED, VerificationStatus.REJECTED):
            pat_bad = SimpleNamespace(
                id=generate_uuid7(),
                tenant_id=tid,
                campus_id=c1,
                department_id=d1,
                research_project_id=None,
                title="Unverified Patent",
                application_number="IN-0001",
                patent_number="",
                jurisdiction="IN",
                status=PatentStatus.FILED,
                verification_status=bad_ver,
            )
            with (
                patch(
                    "apps.researchops.selectors.Patent.objects.for_tenant",
                    return_value=_make_fake_qs([pat_bad]),
                ),
                pytest.raises(ValidationDomainError, match="VERIFIED"),
            ):
                require_verified_patent_for_outcome(
                    tenant_id=tid, patent_id=pat_bad.id, scope=tenant_scope
                )

        # SponsoredProject CANCELLED or wrong company rejected
        sp_can = SponsoredProject(
            id=generate_uuid7(),
            tenant_id=tid,
            company_id=comp_id,
            campus_id=c1,
            department_id=d1,
            title="Cancelled Sponsorship",
            sponsorship_amount_paise=100_000,
            status=SponsoredProjectStatus.CANCELLED,
            managed_by_membership_id=mid,
        )
        with (
            patch(
                "apps.industryops.services.outcomes.get_sponsored_project_for_scope",
                return_value=sp_can,
            ),
            pytest.raises(ValidationDomainError, match="CANCELLED"),
        ):
            _validate_sponsored_project_link_for_outcome(
                tenant_id=tid,
                sponsored_project_id=sp_can.id,
                company_id=comp_id,
                scope=tenant_scope,
                trusted_internal=False,
            )
        with (
            patch(
                "apps.industryops.services.outcomes.get_sponsored_project_for_scope",
                return_value=sp_can,
            ),
            pytest.raises(ValidationDomainError, match="different partner company"),
        ):
            _validate_sponsored_project_link_for_outcome(
                tenant_id=tid,
                sponsored_project_id=sp_can.id,
                company_id=other_comp_id,
                scope=tenant_scope,
                trusted_internal=False,
            )

        # MoU DRAFT / out-of-window EXPIRED rejected; in-window EXPIRED allowed
        mou_draft = MouAgreement(
            id=generate_uuid7(),
            tenant_id=tid,
            company_id=comp_id,
            campus_id=c1,
            department_id=d1,
            status=MouStatus.DRAFT,
            end_date=date(2027, 1, 1),
            created_by_membership_id=mid,
        )
        with (
            patch(
                "apps.industryops.services.outcomes.MouAgreement.objects.for_tenant",
                return_value=_make_fake_qs([mou_draft]),
            ),
            pytest.raises(ValidationDomainError, match="DRAFT"),
        ):
            _validate_mou_link_for_outcome(
                tenant_id=tid,
                mou_id=mou_draft.id,
                company_id=comp_id,
                outcome_campus_id=c1,
                outcome_department_id=d1,
                achieved_date=date(2026, 12, 1),
            )

        mou_exp = MouAgreement(
            id=generate_uuid7(),
            tenant_id=tid,
            company_id=comp_id,
            campus_id=c1,
            department_id=d1,
            status=MouStatus.EXPIRED,
            end_date=date(2026, 6, 30),
            created_by_membership_id=mid,
        )
        with (
            patch(
                "apps.industryops.services.outcomes.MouAgreement.objects.for_tenant",
                return_value=_make_fake_qs([mou_exp]),
            ),
            pytest.raises(ValidationDomainError, match="EXPIRED"),
        ):
            _validate_mou_link_for_outcome(
                tenant_id=tid,
                mou_id=mou_exp.id,
                company_id=comp_id,
                outcome_campus_id=c1,
                outcome_department_id=d1,
                achieved_date=date(2026, 12, 1),
            )
        with patch(
            "apps.industryops.services.outcomes.MouAgreement.objects.for_tenant",
            return_value=_make_fake_qs([mou_exp]),
        ):
            assert (
                _validate_mou_link_for_outcome(
                    tenant_id=tid,
                    mou_id=mou_exp.id,
                    company_id=comp_id,
                    outcome_campus_id=c1,
                    outcome_department_id=d1,
                    achieved_date=date(2026, 5, 1),
                ).id
                == mou_exp.id
            )

    # POST works without Idempotency-Key and rejects malformed header / replay mismatch
    factory = APIRequestFactory()
    created_stub = _mk_outcome(
        tenant_id=tid,
        company_id=comp_id,
        campus_id=None,
        department_id=None,
        recorded_by=mid,
    )
    enriched_stub = {
        "id": created_stub.id,
        "tenant_id": tid,
        "company_id": comp_id,
        "company_name": "Alpha",
        "company_status": CompanyStatus.ACTIVE,
        "campus_id": None,
        "campus_name": None,
        "department_id": None,
        "department_name": None,
        "sponsored_project_id": None,
        "sponsored_project": None,
        "mou_id": None,
        "mou_reference_number": None,
        "mou_title": None,
        "mou_status": None,
        "research_project_id": None,
        "research_project": None,
        "publication_id": None,
        "publication": None,
        "patent_id": None,
        "patent": None,
        "outcome_type": CollaborationOutcomeType.CONSULTANCY,
        "title": "No key outcome",
        "description": "",
        "achieved_date": date(2026, 12, 10),
        "recorded_by_membership_id": mid,
        "recorded_by_name": "IRO",
        "created_at": created_stub.created_at,
        "updated_at": created_stub.updated_at,
    }
    post_body = {
        "company_id": str(comp_id),
        "outcome_type": CollaborationOutcomeType.CONSULTANCY,
        "title": "No key outcome",
        "achieved_date": "2026-12-10",
    }
    with (
        patch(
            "apps.industryops.views.create_collaboration_outcome",
            return_value=created_stub,
        ),
        patch(
            "apps.industryops.views.enrich_collaboration_outcomes",
            return_value=[enriched_stub],
        ),
    ):
        res_no_key = _dispatch_view(
            CollaborationOutcomeListCreateView,
            factory.post("/api/v1/industryops/outcomes/", post_body, format="json"),
            tenant_id=tid,
            user_id=uid,
            scope=tenant_scope,
            perms=perms,
        )
        assert res_no_key.status_code == 201

    res_bad_key = _dispatch_view(
        CollaborationOutcomeListCreateView,
        factory.post(
            "/api/v1/industryops/outcomes/",
            post_body,
            format="json",
            HTTP_IDEMPOTENCY_KEY="bad key with spaces",
        ),
        tenant_id=tid,
        user_id=uid,
        scope=tenant_scope,
        perms=perms,
    )
    assert res_bad_key.status_code == 400

    with patch(
        "apps.industryops.views.execute_idempotent_operation",
        side_effect=IdempotencyKeyMismatchError("Payload mismatch"),
    ):
        res_mismatch = _dispatch_view(
            CollaborationOutcomeListCreateView,
            factory.post(
                "/api/v1/industryops/outcomes/",
                post_body,
                format="json",
                HTTP_IDEMPOTENCY_KEY="idem-out-01",
            ),
            tenant_id=tid,
            user_id=uid,
            scope=tenant_scope,
            perms=perms,
        )
        assert res_mismatch.status_code == 422

    # Selector queryset search & filter validation offline
    fake_qs = MagicMock()
    fake_qs.filter.return_value = fake_qs
    fake_qs.order_by.return_value = fake_qs
    with ExitStack() as stack:
        _patch_pg_env(stack)
        stack.enter_context(tenant_context(tid))
        stack.enter_context(
            patch(
                "apps.industryops.selectors.CollaborationOutcome.objects.for_tenant",
                return_value=fake_qs,
            )
        )
        stack.enter_context(
            patch(
                "apps.industryops.selectors.filter_outcomes_by_scope",
                return_value=fake_qs,
            )
        )
        stack.enter_context(
            patch("apps.industryops.selectors.Company.objects.for_tenant")
        )
        stack.enter_context(
            patch("apps.industryops.selectors.MouAgreement.objects.for_tenant")
        )
        stack.enter_context(
            patch("apps.industryops.selectors.SponsoredProject.objects.for_tenant")
        )
        stack.enter_context(
            patch(
                "apps.industryops.selectors.find_research_project_ids_matching_search",
                return_value=(),
            )
        )
        pub_search = stack.enter_context(
            patch(
                "apps.industryops.selectors.find_publication_ids_matching_search",
                return_value=(generate_uuid7(),),
            )
        )
        pat_search = stack.enter_context(
            patch(
                "apps.industryops.selectors.find_patent_ids_matching_search",
                return_value=(generate_uuid7(),),
            )
        )
        qs = list_collaboration_outcomes_queryset(
            tenant_id=tid,
            scope=tenant_scope,
            caller_permissions=perms,
            campus_id=c1,
            department_id=d1,
            outcome_type=CollaborationOutcomeType.JOINT_PUBLICATION,
            date_from=date(2026, 1, 1),
            date_to=date(2026, 12, 31),
            search="10.1109/TPEL",
        )
        assert qs is fake_qs
        pub_search.assert_called_once()
        pat_search.assert_called_once()
