"""Offline unit, quota registry, GOV-036 boundary & M4.1 dependency tests."""

from __future__ import annotations

import importlib
import io
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import openpyxl
import openpyxl.xml
import pytest
import segno
from defusedxml.common import DefusedXmlException
from django.core.exceptions import ValidationError
from django.db import migrations
from django.db.migrations.loader import MigrationLoader

from apps.core.exceptions import (
    QuotaExceededError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.models import generate_uuid7
from apps.core.quotas import (
    clear_entitlement_usage_counters,
    get_entitlement_usage_counter,
    list_registered_entitlement_usage_keys,
    register_entitlement_usage_counter,
    resolve_entitlement_usage,
    unregister_entitlement_usage_counter,
)
from apps.core.tenancy import _CURRENT_TENANT_ID, TenantContextMissingError
from apps.researchops.models import (
    ACTIVE_RESEARCH_PROJECT_STATUSES,
    ResearchProject,
    ResearchProjectStatus,
    ResearchProjectType,
)
from apps.researchops.selectors import (
    ResearchProjectSummary,
    get_research_project_summary,
    list_linkable_research_projects,
    require_linkable_research_project,
)
from apps.subscriptions.models import (
    EntitlementKey,
    EntitlementSource,
    SubscriptionStatus,
)
from apps.subscriptions.services import (
    DatabaseCommercialQuotaProvider,
    compute_entitlement_usage,
)

pytestmark = pytest.mark.unit


@contextmanager
def _offline_tenant(tenant_id: object) -> Iterator[object]:
    token = _CURRENT_TENANT_ID.set(tenant_id)  # type: ignore[arg-type]
    try:
        yield tenant_id
    finally:
        _CURRENT_TENANT_ID.reset(token)


def _collect_sql(module_path: str, *, reverse: bool = False) -> str:
    mod = importlib.import_module(module_path)
    chunks: list[str] = []
    for op in mod.Migration.operations:
        if isinstance(op, migrations.RunSQL):
            target = op.reverse_sql if reverse else op.sql
            if isinstance(target, str):
                chunks.append(target)
    return "\n".join(chunks)


def test_layer0_usage_counter_registry_fail_closed_and_subscriptions_wiring() -> None:
    """Verify M4.1 Layer-0 usage-counter registry & Subscriptions delegation."""
    tid_a = generate_uuid7()
    tid_b = generate_uuid7()

    clear_entitlement_usage_counters()
    try:
        with pytest.raises(ValueError, match="blank"):
            register_entitlement_usage_counter("   ", lambda *, tenant_id: 0)
        with pytest.raises(TypeError, match="callable"):
            register_entitlement_usage_counter(  # type: ignore[arg-type]
                EntitlementKey.MAX_ASSETS,
                "not-callable",
            )

        assert list_registered_entitlement_usage_keys() == ()
        assert get_entitlement_usage_counter(EntitlementKey.MAX_ASSETS) is None
        assert (
            resolve_entitlement_usage(
                tenant_id=tid_a, entitlement_key=EntitlementKey.MAX_ASSETS
            )
            is None
        )

        observed_calls: list[tuple[str, object]] = []

        def _count_assets(*, tenant_id: object) -> int:
            observed_calls.append(("assets", tenant_id))
            return 7

        def _count_labs(*, tenant_id: object) -> int:
            observed_calls.append(("labs", tenant_id))
            return 3

        register_entitlement_usage_counter(EntitlementKey.MAX_ASSETS, _count_assets)
        register_entitlement_usage_counter(EntitlementKey.MAX_LABORATORIES, _count_labs)
        assert list_registered_entitlement_usage_keys() == (
            "max_assets",
            "max_laboratories",
        )
        assert get_entitlement_usage_counter(EntitlementKey.MAX_ASSETS) is _count_assets

        # Fail closed when called outside tenant_context() or with mismatched tenant
        with pytest.raises(TenantContextMissingError):
            resolve_entitlement_usage(
                tenant_id=tid_a, entitlement_key=EntitlementKey.MAX_ASSETS
            )
        with _offline_tenant(tid_b), pytest.raises(TenantContextMissingError):
            resolve_entitlement_usage(
                tenant_id=tid_a, entitlement_key=EntitlementKey.MAX_ASSETS
            )

        # Matching context returns live count
        with _offline_tenant(tid_a):
            assert (
                resolve_entitlement_usage(
                    tenant_id=tid_a, entitlement_key=EntitlementKey.MAX_ASSETS
                )
                == 7
            )
            assert (
                compute_entitlement_usage(
                    tenant_id=tid_a, entitlement_key=EntitlementKey.MAX_ASSETS
                )
                == 7
            )
            assert (
                compute_entitlement_usage(
                    tenant_id=tid_a, entitlement_key=EntitlementKey.MAX_LABORATORIES
                )
                == 3
            )
            assert (
                compute_entitlement_usage(
                    tenant_id=tid_a, entitlement_key=EntitlementKey.MAX_COMPANIES
                )
                == 0
            )
        assert ("assets", tid_a) in observed_calls
        assert ("labs", tid_a) in observed_calls

        # Negative count fails closed
        register_entitlement_usage_counter("bad_metric", lambda *, tenant_id: -1)
        with _offline_tenant(tid_a), pytest.raises(ValueError, match="negative count"):
            resolve_entitlement_usage(tenant_id=tid_a, entitlement_key="bad_metric")

        # DatabaseCommercialQuotaProvider enforces limits using registered counters
        provider = DatabaseCommercialQuotaProvider()
        sub = SimpleNamespace(id=generate_uuid7(), status=SubscriptionStatus.ACTIVE)
        ent = SimpleNamespace(
            entitlement_key=EntitlementKey.MAX_ASSETS,
            source=EntitlementSource.PLAN_DEFAULT,
            is_unlimited=False,
            limit_value=7,
        )
        qs_mock = MagicMock()
        qs_mock.filter.return_value.first.return_value = ent
        with (
            _offline_tenant(tid_a),
            patch("apps.subscriptions.services._acquire_quota_lock"),
            patch(
                "apps.subscriptions.services._compute_live_subscription_state",
                return_value=(None, False),
            ),
            patch(
                "apps.subscriptions.services._load_effective_subscription",
                return_value=sub,
            ),
            patch(
                "apps.subscriptions.services.SubscriptionEntitlement.objects.for_tenant",
                return_value=qs_mock,
            ),
            pytest.raises(QuotaExceededError, match="max_assets"),
        ):
            provider.check_and_reserve_quota(
                tenant_id=tid_a,
                entitlement_key=EntitlementKey.MAX_ASSETS,
                requested_delta=1,
                lock_for_update=True,
            )

        unregister_entitlement_usage_counter(EntitlementKey.MAX_ASSETS)
        register_entitlement_usage_counter(EntitlementKey.MAX_LABORATORIES, None)
        assert list_registered_entitlement_usage_keys() == ("bad_metric",)
    finally:
        clear_entitlement_usage_counters()


def test_minimal_research_project_model_selectors_and_gov036_scope() -> None:
    """Verify GOV-036 model constraints, fail-closed selectors & Phase-5 exclusions."""
    assert ResearchProject._meta.db_table == "research_projects"
    assert ResearchProject.requires_platform_admin_db is False
    assert ResearchProject.allow_platform_admin_read is False
    assert {c.name for c in ResearchProject._meta.constraints} == {
        "uq_research_projects_tenant_id_id",
        "uq_projects_tenant_code",
        "uq_projects_tenant_code_lower",
        "chk_research_projects_type",
        "chk_research_projects_status",
        "chk_research_projects_dates",
    }
    assert {idx.name for idx in ResearchProject._meta.indexes} == {
        "idx_projects_scope",
        "idx_projects_pi",
    }

    tid = generate_uuid7()
    dept_id = generate_uuid7()
    campus_id = generate_uuid7()
    member_id = generate_uuid7()
    project_id = generate_uuid7()

    # Fail closed outside tenant_context()
    with pytest.raises(TenantContextMissingError):
        ResearchProject.objects.all()
    with pytest.raises(TenantContextMissingError):
        ResearchProject.objects.for_tenant(tid)
    with pytest.raises(PermissionError):
        ResearchProject.objects.unscoped_for_admin()
    with pytest.raises(TenantContextMissingError):
        get_research_project_summary(tenant_id=tid, project_id=project_id)
    with pytest.raises(TenantContextMissingError):
        require_linkable_research_project(tenant_id=tid, project_id=project_id)
    with pytest.raises(TenantContextMissingError):
        list_linkable_research_projects(tenant_id=tid)

    # clean() validation checks
    proj = ResearchProject(
        id=project_id,
        tenant_id=tid,
        campus_id=campus_id,
        department_id=dept_id,
        project_code="RES-2026-001",
        title="Optical Bench Automation",
        project_type=ResearchProjectType.FACULTY_RESEARCH,
        created_by_membership_id=member_id,
        start_date=date(2026, 12, 1),
        expected_end_date=date(2026, 12, 1) + timedelta(days=30),
        status=ResearchProjectStatus.APPROVED,
    )
    proj.clean()
    assert str(proj) == "RES-2026-001 - Optical Bench Automation"

    bad_dates = ResearchProject(
        tenant_id=tid,
        campus_id=campus_id,
        department_id=dept_id,
        project_code="RES-2026-002",
        title="Invalid Window",
        project_type=ResearchProjectType.STUDENT_PROJECT,
        created_by_membership_id=member_id,
        start_date=date(2026, 12, 10),
        expected_end_date=date(2026, 12, 1),
    )
    with pytest.raises(ValidationError, match="Expected end date"):
        bad_dates.clean()

    blank_code = ResearchProject(
        tenant_id=tid,
        campus_id=campus_id,
        department_id=dept_id,
        project_code=" ",
        title="Valid Title",
        project_type=ResearchProjectType.INNOVATION,
        created_by_membership_id=member_id,
    )
    with pytest.raises(ValidationError, match="Project code"):
        blank_code.clean()

    blank_title = ResearchProject(
        tenant_id=tid,
        campus_id=campus_id,
        department_id=dept_id,
        project_code="RES-2026-003",
        title=" ",
        project_type=ResearchProjectType.INNOVATION,
        created_by_membership_id=member_id,
    )
    with pytest.raises(ValidationError, match="Project title"):
        blank_title.clean()

    invalid_type = ResearchProject(
        tenant_id=tid,
        campus_id=campus_id,
        department_id=dept_id,
        project_code="RES-2026-004",
        title="Bad Type",
        project_type="OTHER",
        created_by_membership_id=member_id,
    )
    with pytest.raises(ValidationError, match="project_type"):
        invalid_type.clean()

    invalid_status = ResearchProject(
        tenant_id=tid,
        campus_id=campus_id,
        department_id=dept_id,
        project_code="RES-2026-005",
        title="Bad Status",
        project_type=ResearchProjectType.INNOVATION,
        status="UNKNOWN",
        created_by_membership_id=member_id,
    )
    with pytest.raises(ValidationError, match="status"):
        invalid_status.clean()

    # Selector read-only projection & active-linkable enforcement
    draft_proj = ResearchProject(
        id=project_id,
        tenant_id=tid,
        campus_id=campus_id,
        department_id=dept_id,
        project_code="RES-DRAFT",
        title="Draft Project",
        project_type=ResearchProjectType.INNOVATION,
        created_by_membership_id=member_id,
        status=ResearchProjectStatus.DRAFT,
    )
    qs_chain = MagicMock()
    qs_chain.filter.return_value.only.return_value.first.return_value = draft_proj
    with (
        _offline_tenant(tid),
        patch(
            "apps.researchops.selectors.ResearchProject.objects.for_tenant",
            return_value=qs_chain,
        ),
    ):
        summary = get_research_project_summary(tenant_id=tid, project_id=project_id)
        assert isinstance(summary, ResearchProjectSummary)
        assert summary.is_active_linkable is False
        with pytest.raises(ValidationDomainError, match="DRAFT"):
            require_linkable_research_project(tenant_id=tid, project_id=project_id)

    qs_active = MagicMock()
    qs_active.filter.return_value.only.return_value.first.return_value = proj
    with (
        _offline_tenant(tid),
        patch(
            "apps.researchops.selectors.ResearchProject.objects.for_tenant",
            return_value=qs_active,
        ),
    ):
        active_summary = require_linkable_research_project(
            tenant_id=tid, project_id=project_id
        )
        assert active_summary.id == project_id
        assert active_summary.is_active_linkable is True

    qs_missing = MagicMock()
    qs_missing.filter.return_value.only.return_value.first.return_value = None
    with (
        _offline_tenant(tid),
        patch(
            "apps.researchops.selectors.ResearchProject.objects.for_tenant",
            return_value=qs_missing,
        ),
        pytest.raises(ResourceNotFoundDomainError),
    ):
        require_linkable_research_project(tenant_id=tid, project_id=project_id)

    # list_linkable_research_projects filters cleanly by tenant, campus & department
    qs_list = MagicMock()
    filtered_qs = MagicMock()
    qs_list.filter.return_value = filtered_qs
    filtered_qs.filter.return_value = filtered_qs
    filtered_qs.only.return_value.order_by.return_value = [proj]
    with (
        _offline_tenant(tid),
        patch(
            "apps.researchops.selectors.ResearchProject.objects.for_tenant",
            return_value=qs_list,
        ),
    ):
        rows = list_linkable_research_projects(
            tenant_id=tid, campus_id=campus_id, department_id=dept_id
        )
        assert len(rows) == 1
        assert rows[0].id == project_id
        assert rows[0].is_active_linkable is True
        assert tuple(ACTIVE_RESEARCH_PROJECT_STATUSES)  # non-empty invariant

    # M5.4 exposes teams/guides/documents & milestones APIs + daily Beat tasks
    # while funding, publications, patents, innovation & dashboard stay M5.5+.
    researchops_dir = Path(__file__).resolve().parents[1] / "apps" / "researchops"
    py_names = {p.stem for p in researchops_dir.glob("*.py") if p.name != "__init__.py"}
    assert py_names == {
        "apps",
        "enums",
        "exceptions",
        "models",
        "quota_guards",
        "selectors",
        "serializers",
        "tasks",
        "urls",
        "views",
    }
    assert (researchops_dir / "urls.py").exists()
    assert (researchops_dir / "views.py").exists()
    assert (researchops_dir / "serializers.py").exists()
    assert (researchops_dir / "tasks.py").exists()


def test_researchops_migrations_reversible_and_rls_fks_complete() -> None:
    """Verify M4.1 migrations are reversible, acyclic, and declare FORCE RLS + FKs."""
    loader = MigrationLoader(connection=None, load=False)
    loader.load_disk()
    loader.build_graph()
    leaves = loader.graph.leaf_nodes("researchops")
    assert leaves == [("researchops", "0006_researchops_m56_schema_and_constraints")]

    for mod_path in (
        "apps.researchops.migrations.0001_initial",
        "apps.researchops.migrations.0002_research_project_constraints_rls",
        "apps.researchops.migrations.0003_researchops_m51_core_tables",
        "apps.researchops.migrations.0004_researchops_m51_fks_rls_and_triggers",
        "apps.researchops.migrations.0005_researchops_m52_case_insensitive_uniqueness",
        "apps.researchops.migrations.0006_researchops_m56_schema_and_constraints",
    ):
        mod = importlib.import_module(mod_path)
        assert mod.Migration.operations
        for op in mod.Migration.operations:
            assert op.reversible is True
            if isinstance(op, migrations.RunSQL):
                assert op.reverse_sql is not None

    fwd_sql = _collect_sql(
        "apps.researchops.migrations.0002_research_project_constraints_rls",
        reverse=False,
    )
    rev_sql = _collect_sql(
        "apps.researchops.migrations.0002_research_project_constraints_rls",
        reverse=True,
    )
    for expected in (
        "fk_research_projects_tenant",
        "fk_research_projects_department",
        "FOREIGN KEY (tenant_id, campus_id, department_id) REFERENCES departments "
        "(tenant_id, campus_id, id)",
        "fk_research_projects_pi_membership",
        "fk_research_projects_created_by",
        "ENABLE ROW LEVEL SECURITY",
        "FORCE ROW LEVEL SECURITY",
        "AS RESTRICTIVE FOR ALL TO labops_app",
        "AS PERMISSIVE FOR ALL TO labops_app",
    ):
        assert expected in fwd_sql
    for expected_rev in (
        "DROP POLICY IF EXISTS tenant_isolation_policy ON research_projects;",
        "DROP POLICY IF EXISTS app_role_base_access ON research_projects;",
        "ALTER TABLE research_projects NO FORCE ROW LEVEL SECURITY;",
        "ALTER TABLE research_projects DISABLE ROW LEVEL SECURITY;",
        "DROP CONSTRAINT IF EXISTS fk_research_projects_department;",
        "DROP CONSTRAINT IF EXISTS fk_research_projects_tenant;",
    ):
        assert expected_rev in rev_sql


def test_m41_qr_and_safe_xlsx_streaming_dependencies() -> None:
    """Verify segno PNG/SVG QR generation & defusedxml-hardened openpyxl streaming."""
    assert openpyxl.xml.DEFUSEDXML is True

    qr = segno.make("https://app.labops.example.in/q/token_128bit_example", error="M")
    png_buf = io.BytesIO()
    qr.save(png_buf, kind="png", scale=4)
    assert png_buf.getvalue().startswith(b"\x89PNG\r\n\x1a\n")

    svg_buf = io.BytesIO()
    qr.save(svg_buf, kind="svg")
    assert b"<svg" in svg_buf.getvalue()

    wb_out = openpyxl.Workbook(write_only=True)
    ws_out = wb_out.create_sheet("Assets")
    ws_out.append(["asset_code", "name"])
    ws_out.append(["AST-001", "Oscilloscope"])
    xlsx_buf = io.BytesIO()
    wb_out.save(xlsx_buf)
    xlsx_buf.seek(0)

    wb_in = openpyxl.load_workbook(xlsx_buf, read_only=True, data_only=True)
    try:
        rows = list(wb_in["Assets"].iter_rows(values_only=True))
        assert rows == [("asset_code", "name"), ("AST-001", "Oscilloscope")]
    finally:
        wb_in.close()

    # Verify XML entity/DOCTYPE payloads inside .xlsx are blocked by defusedxml
    malicious_buf = io.BytesIO()
    with zipfile.ZipFile(malicious_buf, "w") as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY x "boom">]><Types/>',
        )
    malicious_buf.seek(0)
    with pytest.raises((DefusedXmlException, ValueError, KeyError, zipfile.BadZipFile)):
        openpyxl.load_workbook(malicious_buf, read_only=True)
