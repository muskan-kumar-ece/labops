"""Offline unit, schema, migration, scoping & service contract tests for M5.6."""

from __future__ import annotations

import importlib
import uuid
from contextlib import ExitStack
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.db import migrations

from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    UnsupportedFileTypeError,
    ValidationDomainError,
)
from apps.core.models import TenantScopedModel, generate_uuid7
from apps.documents.models import DocumentModule, FileScanStatus, FileUploadStatus
from apps.documents.services import (
    MODULE_UPLOAD_PERMISSIONS,
    MODULE_VIEW_PERMISSIONS,
    DocumentAuthorizationContext,
)
from apps.organizations.models import ScopeLevel
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.enums import (
    ELIGIBLE_PUBLICATION_STUDENT_STATUSES,
    VERIFICATION_DECISION_TARGET_STATUSES,
    StudentProfileStatus,
    VerificationStatus,
)
from apps.researchops.models import (
    InnovationProject,
    Patent,
    PrototypeRecord,
    Publication,
    PublicationAuthor,
)
from apps.researchops.services import (
    PATENT_DOCUMENT_ALLOWED_EXTENSIONS,
    PATENT_DOCUMENT_RESOURCE_TYPES,
    PROTOTYPE_PHOTO_ALLOWED_EXTENSIONS,
    PROTOTYPE_PHOTO_RESOURCE_TYPES,
    authorize_researchops_document_access,
    filter_patents_by_scope,
    filter_publications_by_scope,
    get_faculty_profile,
    get_patent_for_scope,
    get_publication_for_scope,
    patent_allowed_in_scope,
    publication_allowed_in_scope,
    require_student_profile,
    validate_researchops_file_for_linking,
)

pytestmark = pytest.mark.unit


def _make_scope(
    *,
    scope_level: str,
    membership_id: uuid.UUID | None = None,
    campus_ids: list[str] | None = None,
    department_ids: list[str] | None = None,
) -> ScopeResolver:
    mid = membership_id or generate_uuid7()
    cids = campus_ids if campus_ids is not None else [str(generate_uuid7())]
    dids = department_ids if department_ids is not None else [str(generate_uuid7())]
    membership = SimpleNamespace(
        id=mid,
        scope_level=scope_level,
        scoped_campus_ids=cids,
        scoped_department_ids=dids,
        primary_campus_id=uuid.UUID(cids[0]) if cids else None,
        primary_department_id=uuid.UUID(dids[0]) if dids else None,
    )
    return ScopeResolver(membership)  # type: ignore[arg-type]


class _FakePreflightQS:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def only(self, *fields: str) -> list[Any]:
        return self._rows


def _build_preflight_apps(
    *,
    publications: list[Any] | None = None,
    patents: list[Any] | None = None,
    authors: list[Any] | None = None,
) -> Any:
    models_map = {
        "Publication": SimpleNamespace(
            objects=SimpleNamespace(all=lambda: _FakePreflightQS(publications or []))
        ),
        "Patent": SimpleNamespace(
            objects=SimpleNamespace(all=lambda: _FakePreflightQS(patents or []))
        ),
        "PublicationAuthor": SimpleNamespace(
            objects=SimpleNamespace(all=lambda: _FakePreflightQS(authors or []))
        ),
    }
    return SimpleNamespace(get_model=lambda app, name: models_map[name])


# ---------------------------------------------------------------------------
# M5.6.1 — Schema, enums, constraints & migration 0006 preflight/reversibility
# ---------------------------------------------------------------------------


def test_m56_models_inherit_tenant_scoped_and_expose_provenance_fields() -> None:
    """Publication, Patent, InnovationProject & PrototypeRecord expose updated_at."""
    for model_cls in (Publication, Patent, InnovationProject, PrototypeRecord):
        assert issubclass(model_cls, TenantScopedModel)
        field_names = {f.name for f in model_cls._meta.get_fields()}
        assert "updated_at" in field_names

    pub_fields = {f.name: f for f in Publication._meta.get_fields()}
    assert pub_fields["verified_at"].null is True

    patent_fields = {f.name: f for f in Patent._meta.get_fields()}
    assert patent_fields["verified_at"].null is True
    assert patent_fields["verified_by_membership_id"].null is True
    assert patent_fields["created_by_membership_id"].null is True

    pub_constraints = {c.name for c in Publication._meta.constraints}
    assert {
        "uq_publications_tenant_id_id",
        "uq_publications_tenant_doi_lower",
        "chk_publications_year_bounds",
    }.issubset(pub_constraints)

    author_constraints = {c.name for c in PublicationAuthor._meta.constraints}
    assert {
        "uq_pub_authors_order",
        "uq_pub_authors_member",
        "uq_pub_authors_student",
        "uq_pub_authors_corresponding",
        "chk_pub_authors_exact_one_identity",
    }.issubset(author_constraints)

    patent_constraints = {c.name for c in Patent._meta.constraints}
    assert {
        "uq_patents_tenant_id_id",
        "uq_patents_tenant_jur_app_num",
    }.issubset(patent_constraints)

    assert (
        frozenset(
            {
                StudentProfileStatus.ACTIVE,
                StudentProfileStatus.GRADUATED,
                StudentProfileStatus.ALUMNI,
            }
        )
        == ELIGIBLE_PUBLICATION_STUDENT_STATUSES
    )
    assert (
        frozenset(
            {
                VerificationStatus.VERIFIED,
                VerificationStatus.REJECTED,
            }
        )
        == VERIFICATION_DECISION_TARGET_STATUSES
    )


def test_m56_migration_0006_is_reversible_with_composite_fks() -> None:
    """Migration 0006 operations are reversible and declare Patent composite FKs."""
    mod = importlib.import_module(
        "apps.researchops.migrations.0006_researchops_m56_schema_and_constraints"
    )
    assert mod.Migration.dependencies == [
        ("researchops", "0005_researchops_m52_case_insensitive_uniqueness")
    ]
    sql_chunks: list[str] = []
    reverse_chunks: list[str] = []
    for op in mod.Migration.operations:
        assert op.reversible is True, f"Irreversible op: {op}"
        if isinstance(op, migrations.RunSQL):
            sql_chunks.append(str(op.sql))
            reverse_chunks.append(str(op.reverse_sql))

    joined_fwd = "\n".join(sql_chunks)
    joined_rev = "\n".join(reverse_chunks)
    assert "fk_patents_created_by" in joined_fwd
    assert "ON DELETE RESTRICT" in joined_fwd
    assert "fk_patents_verified_by" in joined_fwd
    assert "ON DELETE SET NULL" in joined_fwd
    assert "DROP CONSTRAINT IF EXISTS fk_patents_created_by" in joined_rev
    assert "DROP CONSTRAINT IF EXISTS fk_patents_verified_by" in joined_rev


def test_m56_migration_0006_preflight_orm_accepts_clean_and_blocks_dirty_rows() -> None:
    """ORM preflight accepts valid data and fails closed on every dirty case."""
    mod = importlib.import_module(
        "apps.researchops.migrations.0006_researchops_m56_schema_and_constraints"
    )
    t1, t2 = generate_uuid7(), generate_uuid7()
    p1, p2 = generate_uuid7(), generate_uuid7()
    m1, s1 = generate_uuid7(), generate_uuid7()
    schema_editor = SimpleNamespace(connection=SimpleNamespace(vendor="sqlite"))

    clean_apps = _build_preflight_apps(
        publications=[
            SimpleNamespace(id=p1, tenant_id=t1, doi="", publication_year=1900),
            SimpleNamespace(id=p2, tenant_id=t1, doi="   ", publication_year=2100),
            SimpleNamespace(
                id=generate_uuid7(),
                tenant_id=t1,
                doi="10.1000/abc",
                publication_year=2025,
            ),
            SimpleNamespace(
                id=generate_uuid7(),
                tenant_id=t2,
                doi="10.1000/ABC",
                publication_year=2025,
            ),
        ],
        patents=[
            SimpleNamespace(
                id=generate_uuid7(),
                tenant_id=t1,
                jurisdiction="in",
                application_number="app-01",
            ),
            SimpleNamespace(
                id=generate_uuid7(),
                tenant_id=t2,
                jurisdiction="IN",
                application_number="APP-01",
            ),
        ],
        authors=[
            SimpleNamespace(
                id=generate_uuid7(),
                tenant_id=t1,
                publication_id=p1,
                membership_id=m1,
                student_profile_id=None,
                external_author_name="",
                is_corresponding=True,
            ),
            SimpleNamespace(
                id=generate_uuid7(),
                tenant_id=t1,
                publication_id=p1,
                membership_id=None,
                student_profile_id=s1,
                external_author_name="",
                is_corresponding=False,
            ),
            SimpleNamespace(
                id=generate_uuid7(),
                tenant_id=t1,
                publication_id=p1,
                membership_id=None,
                student_profile_id=None,
                external_author_name="Dr. External",
                is_corresponding=False,
            ),
        ],
    )
    mod._verify_m56_migration_preflight(clean_apps, schema_editor)

    dirty_cases: list[tuple[dict[str, list[Any]], str]] = [
        (
            {
                "publications": [
                    SimpleNamespace(
                        id=p1, tenant_id=t1, doi="10.1/X", publication_year=2024
                    ),
                    SimpleNamespace(
                        id=p2, tenant_id=t1, doi=" 10.1/x ", publication_year=2024
                    ),
                ]
            },
            "duplicate normalized DOI",
        ),
        (
            {
                "publications": [
                    SimpleNamespace(id=p1, tenant_id=t1, doi="", publication_year=1899),
                ]
            },
            "out-of-range publication_year",
        ),
        (
            {
                "patents": [
                    SimpleNamespace(
                        id=p1,
                        tenant_id=t1,
                        jurisdiction=" in ",
                        application_number="app-9",
                    ),
                    SimpleNamespace(
                        id=p2,
                        tenant_id=t1,
                        jurisdiction="IN",
                        application_number="APP-9 ",
                    ),
                ]
            },
            "duplicate normalized patent",
        ),
        (
            {
                "authors": [
                    SimpleNamespace(
                        id=generate_uuid7(),
                        tenant_id=t1,
                        publication_id=p1,
                        membership_id=m1,
                        student_profile_id=None,
                        external_author_name="",
                        is_corresponding=True,
                    ),
                    SimpleNamespace(
                        id=generate_uuid7(),
                        tenant_id=t1,
                        publication_id=p1,
                        membership_id=None,
                        student_profile_id=s1,
                        external_author_name="",
                        is_corresponding=True,
                    ),
                ]
            },
            "multiple corresponding authors",
        ),
        (
            {
                "authors": [
                    SimpleNamespace(
                        id=generate_uuid7(),
                        tenant_id=t1,
                        publication_id=p1,
                        membership_id=m1,
                        student_profile_id=None,
                        external_author_name="",
                        is_corresponding=False,
                    ),
                    SimpleNamespace(
                        id=generate_uuid7(),
                        tenant_id=t1,
                        publication_id=p1,
                        membership_id=m1,
                        student_profile_id=None,
                        external_author_name="",
                        is_corresponding=False,
                    ),
                ]
            },
            "duplicate membership author",
        ),
        (
            {
                "authors": [
                    SimpleNamespace(
                        id=generate_uuid7(),
                        tenant_id=t1,
                        publication_id=p1,
                        membership_id=None,
                        student_profile_id=s1,
                        external_author_name="",
                        is_corresponding=False,
                    ),
                    SimpleNamespace(
                        id=generate_uuid7(),
                        tenant_id=t1,
                        publication_id=p1,
                        membership_id=None,
                        student_profile_id=s1,
                        external_author_name="",
                        is_corresponding=False,
                    ),
                ]
            },
            "duplicate student author",
        ),
        (
            {
                "authors": [
                    SimpleNamespace(
                        id=generate_uuid7(),
                        tenant_id=t1,
                        publication_id=p1,
                        membership_id=m1,
                        student_profile_id=None,
                        external_author_name="Coexists",
                        is_corresponding=False,
                    ),
                ]
            },
            "strict 3-way identity XOR",
        ),
    ]
    for kwargs, expected_msg in dirty_cases:
        with pytest.raises(ValueError, match=expected_msg):
            mod._verify_m56_migration_preflight(
                _build_preflight_apps(**kwargs), schema_editor
            )


def test_m56_migration_0006_preflight_pg_cleans_temp_policies_on_failure() -> None:
    """PG preflight opens/drops temp RLS policies reliably even on violation."""
    mod = importlib.import_module(
        "apps.researchops.migrations.0006_researchops_m56_schema_and_constraints"
    )
    executed: list[str] = []

    class _Cursor:
        def __init__(self) -> None:
            self._last_sql = ""

        def execute(self, sql: str, params: list[Any] | None = None) -> None:
            executed.append(sql)
            self._last_sql = sql

        def fetchone(self) -> Any:
            if "FROM pg_tables" in self._last_sql:
                return (1,)
            if "FROM patents" in self._last_sql:
                return (generate_uuid7(), "IN", "APP-1", 2)
            return None

        def __enter__(self) -> _Cursor:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    conn = SimpleNamespace(vendor="postgresql", cursor=lambda: _Cursor())
    with pytest.raises(ValueError, match="duplicate normalized patent"):
        mod._verify_m56_migration_preflight(
            SimpleNamespace(), SimpleNamespace(connection=conn)
        )

    assert any("CREATE POLICY _tmp_m56_preflight_publications" in s for s in executed)
    assert any(
        "DROP POLICY IF EXISTS _tmp_m56_preflight_patents" in s for s in executed
    )


# ---------------------------------------------------------------------------
# M5.6.1 — Student status allowlist, Output ScopeResolver & Profiles scoping
# ---------------------------------------------------------------------------


def test_require_student_profile_supports_po_m56_05_status_matrix() -> None:
    """ACTIVE/GRADUATED/ALUMNI allowed when configured; WITHDRAWN blocked."""
    tenant_id = generate_uuid7()
    for status_val in (
        StudentProfileStatus.ACTIVE,
        StudentProfileStatus.GRADUATED,
        StudentProfileStatus.ALUMNI,
    ):
        student = SimpleNamespace(
            id=generate_uuid7(), tenant_id=tenant_id, status=status_val
        )
        qs = MagicMock()
        qs.filter.return_value.first.return_value = student
        with (
            patch(
                "apps.researchops.services.access.require_matching_tenant",
                return_value=tenant_id,
            ),
            patch(
                "apps.researchops.services.access.StudentProfile.objects.for_tenant",
                return_value=qs,
            ),
        ):
            res = require_student_profile(
                tenant_id=tenant_id,
                student_profile_id=student.id,
                allowed_statuses=ELIGIBLE_PUBLICATION_STUDENT_STATUSES,
            )
            assert res is student

    withdrawn = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tenant_id,
        status=StudentProfileStatus.WITHDRAWN,
    )
    qs_w = MagicMock()
    qs_w.filter.return_value.first.return_value = withdrawn
    with (
        patch(
            "apps.researchops.services.access.require_matching_tenant",
            return_value=tenant_id,
        ),
        patch(
            "apps.researchops.services.access.StudentProfile.objects.for_tenant",
            return_value=qs_w,
        ),
        pytest.raises(ValidationDomainError, match="WITHDRAWN"),
    ):
        require_student_profile(
            tenant_id=tenant_id,
            student_profile_id=withdrawn.id,
            allowed_statuses=ELIGIBLE_PUBLICATION_STUDENT_STATUSES,
        )


def test_output_scope_filters_and_object_checks_across_levels() -> None:
    """Publication/Patent scope helpers enforce TENANT, CAMPUS, DEPT, OWNED_ONLY."""
    tenant_id = generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()
    c2, d2 = generate_uuid7(), generate_uuid7()
    m_caller, m_other = generate_uuid7(), generate_uuid7()

    qs_pub = MagicMock()
    qs_pat = MagicMock()
    tenant_scope = _make_scope(scope_level=ScopeLevel.TENANT, membership_id=m_caller)
    dept_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        membership_id=m_caller,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )
    owned_scope = _make_scope(
        scope_level=ScopeLevel.OWNED_ONLY,
        membership_id=m_caller,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )

    with patch(
        "apps.researchops.services.access.require_matching_tenant",
        return_value=tenant_id,
    ):
        # TENANT returns queryset untouched without extra .filter calls
        assert (
            filter_publications_by_scope(
                tenant_id=tenant_id, queryset=qs_pub, scope=tenant_scope
            )
            is qs_pub
        )
        assert (
            filter_patents_by_scope(
                tenant_id=tenant_id, queryset=qs_pat, scope=tenant_scope
            )
            is qs_pat
        )

        # Missing scope fails closed
        with pytest.raises(PermissionDeniedDomainError):
            filter_publications_by_scope(
                tenant_id=tenant_id, queryset=qs_pub, scope=None
            )
        with pytest.raises(PermissionDeniedDomainError):
            filter_patents_by_scope(tenant_id=tenant_id, queryset=qs_pat, scope=None)

        # DEPARTMENT delegates to department_id__in filter
        filter_publications_by_scope(
            tenant_id=tenant_id, queryset=qs_pub, scope=dept_scope
        )
        qs_pub.filter.assert_called_once_with(department_id__in=(str(d1),))

        # Object checks for Publication & Patent
        pub_other_dept = SimpleNamespace(
            id=generate_uuid7(),
            campus_id=c2,
            department_id=d2,
            created_by_membership_id=m_other,
            research_project_id=None,
        )
        assert (
            publication_allowed_in_scope(
                tenant_id=tenant_id, publication=pub_other_dept, scope=dept_scope
            )
            is False
        )
        pub_same_dept = SimpleNamespace(
            id=generate_uuid7(),
            campus_id=c1,
            department_id=d1,
            created_by_membership_id=m_other,
            research_project_id=None,
        )
        assert (
            publication_allowed_in_scope(
                tenant_id=tenant_id, publication=pub_same_dept, scope=dept_scope
            )
            is True
        )

        # OWNED_ONLY checks PublicationAuthor & Patent lead/creator
        author_qs = MagicMock()
        author_qs.filter.return_value.exists.return_value = True
        with patch(
            "apps.researchops.services.access.PublicationAuthor.objects.for_tenant",
            return_value=author_qs,
        ):
            assert (
                publication_allowed_in_scope(
                    tenant_id=tenant_id, publication=pub_same_dept, scope=owned_scope
                )
                is True
            )

        pat_lead = SimpleNamespace(
            id=generate_uuid7(),
            campus_id=c1,
            department_id=d1,
            created_by_membership_id=m_other,
            lead_inventor_membership_id=m_caller,
            research_project_id=None,
        )
        assert (
            patent_allowed_in_scope(
                tenant_id=tenant_id, patent=pat_lead, scope=owned_scope
            )
            is True
        )
        pat_creator = SimpleNamespace(
            id=generate_uuid7(),
            campus_id=c1,
            department_id=d1,
            created_by_membership_id=m_caller,
            lead_inventor_membership_id=m_other,
            research_project_id=None,
        )
        assert (
            patent_allowed_in_scope(
                tenant_id=tenant_id, patent=pat_creator, scope=owned_scope
            )
            is True
        )

        # Cross-tenant -> 404 vs same-tenant out-of-scope -> 403
        pub_missing_qs = MagicMock()
        pub_missing_qs.filter.return_value.first.return_value = None
        with (
            patch(
                "apps.researchops.services.access.Publication.objects.for_tenant",
                return_value=pub_missing_qs,
            ),
            pytest.raises(ResourceNotFoundDomainError),
        ):
            get_publication_for_scope(
                tenant_id=tenant_id,
                publication_id=generate_uuid7(),
                scope=dept_scope,
            )

        pat_oob_qs = MagicMock()
        pat_oob_qs.filter.return_value.first.return_value = pub_other_dept
        with (
            patch(
                "apps.researchops.services.access.Patent.objects.for_tenant",
                return_value=pat_oob_qs,
            ),
            pytest.raises(PermissionDeniedDomainError),
        ):
            get_patent_for_scope(
                tenant_id=tenant_id,
                patent_id=pub_other_dept.id,
                scope=dept_scope,
            )


def test_get_faculty_profile_applies_scope_resolver_to_aggs() -> None:
    """get_faculty_profile scopes publication and patent aggregations."""
    tenant_id = generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()
    m_target = generate_uuid7()
    profile_id = generate_uuid7()
    dept_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )
    profile = SimpleNamespace(
        id=profile_id,
        tenant_id=tenant_id,
        campus_id=c1,
        department_id=d1,
        membership_id=m_target,
        designation="Professor",
    )

    profile_qs = MagicMock()
    profile_qs.filter.return_value.first.return_value = profile
    membership_qs = MagicMock()
    membership_qs.filter.return_value.only.return_value.first.return_value = (
        SimpleNamespace(employee_code="FAC-101", user=SimpleNamespace(full_name="Dr A"))
    )
    empty_qs = MagicMock()
    empty_qs.filter.return_value.values_list.return_value = []
    empty_qs.filter.return_value.values.return_value = []
    empty_qs.only.return_value.order_by.return_value = []
    empty_proj_qs = MagicMock()
    empty_proj_qs.filter.return_value.exclude.return_value = []
    author_qs = MagicMock()

    scoped_pub_qs = MagicMock()
    scoped_pub_qs.filter.return_value.aggregate.return_value = {
        "verified": 1,
        "submitted": 0,
    }
    scoped_pat_qs = MagicMock()
    scoped_pat_qs.filter.return_value.aggregate.return_value = {
        "verified": 1,
        "granted": 1,
    }

    with (
        patch(
            "apps.researchops.services.profiles.require_matching_tenant",
            return_value=tenant_id,
        ),
        patch(
            "apps.researchops.services.profiles.FacultyProfile.objects.for_tenant",
            return_value=profile_qs,
        ),
        patch(
            "apps.researchops.services.profiles.Membership.objects.select_related",
            return_value=membership_qs,
        ),
        patch(
            "apps.researchops.services.profiles.ResearchProject.objects.for_tenant",
            return_value=empty_proj_qs,
        ),
        patch(
            "apps.researchops.services.profiles.filter_projects_by_scope",
            return_value=empty_qs,
        ),
        patch(
            "apps.researchops.services.profiles.ResearchProjectMember.objects.for_tenant",
            return_value=empty_qs,
        ),
        patch(
            "apps.researchops.services.profiles.ProjectGuide.objects.for_tenant",
            return_value=empty_qs,
        ),
        patch(
            "apps.researchops.services.profiles.PublicationAuthor.objects.for_tenant",
            return_value=author_qs,
        ),
        patch(
            "apps.researchops.services.profiles.Subquery",
            side_effect=lambda q: q,
        ),
        patch(
            "apps.researchops.services.profiles.Publication.objects.for_tenant",
            return_value=MagicMock(),
        ) as mock_pub_mgr,
        patch(
            "apps.researchops.services.profiles.Patent.objects.for_tenant",
            return_value=MagicMock(),
        ) as mock_pat_mgr,
        patch(
            "apps.researchops.services.profiles.filter_publications_by_scope",
            return_value=scoped_pub_qs,
        ) as mock_filter_pubs,
        patch(
            "apps.researchops.services.profiles.filter_patents_by_scope",
            return_value=scoped_pat_qs,
        ) as mock_filter_pats,
    ):
        summary = get_faculty_profile(
            tenant_id=tenant_id,
            profile_id=profile_id,
            scope=dept_scope,
            caller_permissions=frozenset({"researchops.projects.view"}),
        )

    assert summary.verified_publications_count == 1
    assert summary.granted_patents_count == 1
    mock_filter_pubs.assert_called_once_with(
        tenant_id=tenant_id,
        queryset=mock_pub_mgr.return_value,
        scope=dept_scope,
        trusted_internal=False,
    )
    mock_filter_pats.assert_called_once_with(
        tenant_id=tenant_id,
        queryset=mock_pat_mgr.return_value,
        scope=dept_scope,
        trusted_internal=False,
    )


# ---------------------------------------------------------------------------
# M5.6.1 — Shared documents authorization & linking validation fixes
# ---------------------------------------------------------------------------


def test_documents_authorization_and_linking_validation_fixes() -> None:
    """Verify M5.6.1 document fixes: verify split, innovation reads, paths & exts."""
    tenant_id = generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()
    uploader_id = generate_uuid7()
    dept_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        membership_id=uploader_id,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )

    assert (
        "researchops.patents.verify"
        in MODULE_VIEW_PERMISSIONS[DocumentModule.RESEARCHOPS]
    )
    assert (
        "researchops.patents.verify"
        not in MODULE_UPLOAD_PERMISSIONS[DocumentModule.RESEARCHOPS]
    )

    # researchops.patents.verify alone cannot upload a patent document (write=True)
    with pytest.raises(PermissionDeniedDomainError, match="researchops.patents.manage"):
        authorize_researchops_document_access(
            DocumentAuthorizationContext(
                tenant_id=tenant_id,
                module=DocumentModule.RESEARCHOPS,
                file_record=None,
                resource_type="patent",
                resource_id=generate_uuid7(),
                write=True,
                caller_membership_id=uploader_id,
                caller_permissions=frozenset({"researchops.patents.verify"}),
                caller_scope=dept_scope,
            )
        )

    # Unlinked prototype read requires researchops.projects.view / innovation perms
    proto_file = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tenant_id,
        s3_key=f"tenants/{tenant_id}/researchops/prototype/rec/file.png",
        uploaded_by_membership_id=uploader_id,
    )
    proj_doc_mgr = MagicMock()
    proj_doc_mgr.filter.return_value.values_list.return_value = []
    pat_empty_mgr = MagicMock()
    pat_empty_mgr.filter.return_value = []
    proto_empty_mgr = MagicMock()
    proto_empty_mgr.filter.return_value.values_list.return_value = []
    with ExitStack() as stack:
        stack.enter_context(
            patch(
                "apps.researchops.services.documents.ProjectDocument.objects.for_tenant",
                return_value=proj_doc_mgr,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.documents.Patent.objects.for_tenant",
                return_value=pat_empty_mgr,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.documents.PrototypeRecord.objects.for_tenant",
                return_value=proto_empty_mgr,
            )
        )
        with pytest.raises(PermissionDeniedDomainError):
            authorize_researchops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tenant_id,
                    module=DocumentModule.RESEARCHOPS,
                    file_record=proto_file,
                    resource_type="",
                    resource_id=None,
                    write=False,
                    caller_membership_id=uploader_id,
                    caller_permissions=frozenset({"labops.assets.view"}),
                    caller_scope=dept_scope,
                )
            )
        # Uploader with researchops.innovation.manage succeeds unlinked
        authorize_researchops_document_access(
            DocumentAuthorizationContext(
                tenant_id=tenant_id,
                module=DocumentModule.RESEARCHOPS,
                file_record=proto_file,
                resource_type="",
                resource_id=None,
                write=False,
                caller_membership_id=uploader_id,
                caller_permissions=frozenset({"researchops.innovation.manage"}),
                caller_scope=dept_scope,
            )
        )

    # Unlinked patent read permits researchops.patents.verify
    patent_file = SimpleNamespace(
        id=generate_uuid7(),
        tenant_id=tenant_id,
        s3_key=f"tenants/{tenant_id}/researchops/patent/doc/spec.pdf",
        uploaded_by_membership_id=uploader_id,
    )
    with ExitStack() as stack:
        stack.enter_context(
            patch(
                "apps.researchops.services.documents.ProjectDocument.objects.for_tenant",
                return_value=proj_doc_mgr,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.documents.Patent.objects.for_tenant",
                return_value=pat_empty_mgr,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.documents.PrototypeRecord.objects.for_tenant",
                return_value=proto_empty_mgr,
            )
        )
        authorize_researchops_document_access(
            DocumentAuthorizationContext(
                tenant_id=tenant_id,
                module=DocumentModule.RESEARCHOPS,
                file_record=patent_file,
                resource_type="",
                resource_id=None,
                write=False,
                caller_membership_id=uploader_id,
                caller_permissions=frozenset({"researchops.patents.verify"}),
                caller_scope=dept_scope,
            )
        )

    # validate_researchops_file_for_linking resource_type & extension enforcement
    def _mock_record(
        *, s3_key: str, filename: str, mime: str, scan: str = FileScanStatus.SKIPPED
    ) -> Any:
        return SimpleNamespace(
            id=generate_uuid7(),
            tenant_id=tenant_id,
            module=DocumentModule.RESEARCHOPS,
            upload_status=FileUploadStatus.AVAILABLE,
            scan_status=scan,
            s3_key=s3_key,
            original_filename=filename,
            mime_type=mime,
            uploaded_by_membership_id=uploader_id,
        )

    wrong_path = _mock_record(
        s3_key=f"tenants/{tenant_id}/researchops/project/x/spec.pdf",
        filename="spec.pdf",
        mime="application/pdf",
    )
    wrong_ext = _mock_record(
        s3_key=f"tenants/{tenant_id}/researchops/patent/x/image.png",
        filename="image.png",
        mime="image/png",
    )
    valid_pdf = _mock_record(
        s3_key=f"tenants/{tenant_id}/researchops/patent/x/spec.pdf",
        filename="spec.pdf",
        mime="application/pdf",
    )
    valid_png = _mock_record(
        s3_key=f"tenants/{tenant_id}/researchops/prototype/x/demo.png",
        filename="demo.png",
        mime="image/png",
    )

    for rec, exc_cls, kwargs in (
        (
            wrong_path,
            ValidationDomainError,
            {
                "allowed_resource_types": PATENT_DOCUMENT_RESOURCE_TYPES,
                "allowed_extensions": PATENT_DOCUMENT_ALLOWED_EXTENSIONS,
            },
        ),
        (
            wrong_ext,
            UnsupportedFileTypeError,
            {
                "allowed_resource_types": PATENT_DOCUMENT_RESOURCE_TYPES,
                "allowed_extensions": PATENT_DOCUMENT_ALLOWED_EXTENSIONS,
            },
        ),
        (
            wrong_ext,
            ValidationDomainError,
            {
                "allowed_resource_types": PROTOTYPE_PHOTO_RESOURCE_TYPES,
                "allowed_extensions": PROTOTYPE_PHOTO_ALLOWED_EXTENSIONS,
            },
        ),
    ):
        rec_qs = MagicMock()
        rec_qs.filter.return_value.first.return_value = rec
        with (
            patch(
                "apps.researchops.services.documents.require_matching_tenant",
                return_value=tenant_id,
            ),
            patch(
                "apps.researchops.services.documents.FileRecord.objects.for_tenant",
                return_value=rec_qs,
            ),
            pytest.raises(exc_cls),
        ):
            validate_researchops_file_for_linking(
                tenant_id=tenant_id,
                file_record_id=rec.id,
                trusted_internal=True,
                **kwargs,
            )

    # Positive PDF (SKIPPED scan allowed) & PNG (prototype photo)
    for rec, kwargs in (
        (
            valid_pdf,
            {
                "allowed_resource_types": PATENT_DOCUMENT_RESOURCE_TYPES,
                "allowed_extensions": PATENT_DOCUMENT_ALLOWED_EXTENSIONS,
            },
        ),
        (
            valid_png,
            {
                "allowed_resource_types": PROTOTYPE_PHOTO_RESOURCE_TYPES,
                "allowed_extensions": PROTOTYPE_PHOTO_ALLOWED_EXTENSIONS,
            },
        ),
    ):
        rec_qs = MagicMock()
        rec_qs.filter.return_value.first.return_value = rec
        with (
            patch(
                "apps.researchops.services.documents.require_matching_tenant",
                return_value=tenant_id,
            ),
            patch(
                "apps.researchops.services.documents.FileRecord.objects.for_tenant",
                return_value=rec_qs,
            ),
        ):
            assert (
                validate_researchops_file_for_linking(
                    tenant_id=tenant_id,
                    file_record_id=rec.id,
                    trusted_internal=True,
                    **kwargs,
                )
                is rec
            )

    # exclude_patent_id permits retaining same file on PATCH cleanly
    patent_id = generate_uuid7()
    rec_qs = MagicMock()
    rec_qs.select_for_update.return_value = rec_qs
    rec_qs.filter.return_value.first.return_value = valid_pdf
    proj_doc_qs = MagicMock()
    proj_doc_qs.filter.return_value.values_list.return_value = []
    pat_mgr = MagicMock()
    pat_mgr.filter.return_value.exclude.return_value.exists.return_value = False
    proto_mgr = MagicMock()
    proto_mgr.filter.return_value.exists.return_value = False
    with ExitStack() as stack:
        stack.enter_context(
            patch(
                "apps.researchops.services.documents.require_matching_tenant",
                return_value=tenant_id,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.documents.FileRecord.objects.for_tenant",
                return_value=rec_qs,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.documents.ProjectDocument.objects.for_tenant",
                return_value=proj_doc_qs,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.documents.Patent.objects.for_tenant",
                return_value=pat_mgr,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.documents.PrototypeRecord.objects.for_tenant",
                return_value=proto_mgr,
            )
        )
        res = validate_researchops_file_for_linking(
            tenant_id=tenant_id,
            file_record_id=valid_pdf.id,
            lock_for_update=True,
            exclude_patent_id=patent_id,
            ensure_unattached=True,
            trusted_internal=True,
            allowed_resource_types=PATENT_DOCUMENT_RESOURCE_TYPES,
            allowed_extensions=PATENT_DOCUMENT_ALLOWED_EXTENSIONS,
        )
        assert res is valid_pdf
        pat_mgr.filter.return_value.exclude.assert_called_once_with(id=patent_id)

    # Quarantined file still fails closed with 403 DOCUMENT_QUARANTINED
    bad_scan = _mock_record(
        s3_key=f"tenants/{tenant_id}/researchops/patent/x/bad.pdf",
        filename="bad.pdf",
        mime="application/pdf",
        scan=FileScanStatus.INFECTED,
    )
    bad_qs = MagicMock()
    bad_qs.filter.return_value.first.return_value = bad_scan
    with (
        patch(
            "apps.researchops.services.documents.require_matching_tenant",
            return_value=tenant_id,
        ),
        patch(
            "apps.researchops.services.documents.FileRecord.objects.for_tenant",
            return_value=bad_qs,
        ),
        pytest.raises(LabOpsAPIError) as exc_info,
    ):
        validate_researchops_file_for_linking(
            tenant_id=tenant_id, file_record_id=bad_scan.id, trusted_internal=True
        )
    assert exc_info.value.status_code == 403
    assert exc_info.value.get_codes() == "DOCUMENT_QUARANTINED"
