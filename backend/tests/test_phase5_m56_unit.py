"""Offline unit, schema, migration, scoping & service contract tests for M5.6."""

from __future__ import annotations

import importlib
import uuid
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import yaml
from django.conf import settings
from django.db import migrations
from django.urls import resolve
from django.utils import timezone
from rest_framework.test import APIRequestFactory

from apps.accounts.models import UserStatus
from apps.core.exceptions import (
    IdempotencyKeyMismatchError,
    LabOpsAPIError,
    PermissionDeniedDomainError,
    ResourceNotFoundDomainError,
    SubscriptionExpiredError,
    UnsupportedFileTypeError,
    ValidationDomainError,
)
from apps.core.middleware import bind_verified_request_context
from apps.core.models import TenantScopedModel, generate_uuid7
from apps.core.quotas import SubscriptionAccessState
from apps.documents.models import DocumentModule, FileScanStatus, FileUploadStatus
from apps.documents.services import (
    MODULE_UPLOAD_PERMISSIONS,
    MODULE_VIEW_PERMISSIONS,
    DocumentAuthorizationContext,
)
from apps.organizations.models import MembershipStatus, ScopeLevel
from apps.permissions.catalog import PROPOSED_PERMISSIONS_GOV_015
from apps.permissions.evaluator import EvaluatedRBAC, ScopeResolver
from apps.researchops.enums import (
    ELIGIBLE_PUBLICATION_STUDENT_STATUSES,
    VERIFICATION_DECISION_TARGET_STATUSES,
    IncubationStage,
    PatentStatus,
    PublicationType,
    ResearchProjectStatus,
    ResearchProjectType,
    StudentProfileStatus,
    VerificationStatus,
)
from apps.researchops.exceptions import (
    GovernanceBlockerError,
    InvalidStateTransitionError,
)
from apps.researchops.models import (
    InnovationProject,
    Patent,
    PrototypeRecord,
    Publication,
    PublicationAuthor,
)
from apps.researchops.serializers import (
    InnovationProjectUpdateSerializer,
    PatentCreateSerializer,
    PatentResubmitSerializer,
    PatentUpdateSerializer,
    PatentVerifySerializer,
    PrototypeRecordCreateSerializer,
    PrototypeRecordUpdateSerializer,
    PublicationAuthorInputSerializer,
    PublicationAuthorSerializer,
    PublicationCreateSerializer,
    PublicationResubmitSerializer,
    PublicationUpdateSerializer,
    PublicationVerifySerializer,
)
from apps.researchops.services import (
    INNOVATION_AUDIT_ACTION_UPDATED,
    PATENT_AUDIT_ACTION_CREATED,
    PATENT_AUDIT_ACTION_PROSECUTION_UPDATED,
    PATENT_AUDIT_ACTION_REJECTED,
    PATENT_AUDIT_ACTION_RESUBMITTED,
    PATENT_AUDIT_ACTION_UPDATED,
    PATENT_AUDIT_ACTION_VERIFIED,
    PATENT_DOCUMENT_ALLOWED_EXTENSIONS,
    PATENT_DOCUMENT_RESOURCE_TYPES,
    PROTOTYPE_AUDIT_ACTION_CREATED,
    PROTOTYPE_AUDIT_ACTION_UPDATED,
    PROTOTYPE_PHOTO_ALLOWED_EXTENSIONS,
    PROTOTYPE_PHOTO_RESOURCE_TYPES,
    PUBLICATION_AUDIT_ACTION_CREATED,
    PUBLICATION_AUDIT_ACTION_REJECTED,
    PUBLICATION_AUDIT_ACTION_RESUBMITTED,
    PUBLICATION_AUDIT_ACTION_UPDATED,
    PUBLICATION_AUDIT_ACTION_VERIFIED,
    PublicationAuthorInput,
    authorize_researchops_document_access,
    create_patent,
    create_prototype_record,
    create_publication,
    enrich_patents,
    enrich_publications,
    filter_patents_by_scope,
    filter_publications_by_scope,
    get_faculty_profile,
    get_innovation_project,
    get_patent_for_scope,
    get_prototype_record,
    get_publication_for_scope,
    list_patents_queryset,
    list_prototype_records,
    list_publications_queryset,
    patent_allowed_in_scope,
    publication_allowed_in_scope,
    require_student_profile,
    resubmit_patent,
    resubmit_publication,
    update_innovation_project,
    update_patent,
    update_prototype_record,
    update_publication,
    validate_researchops_file_for_linking,
    verify_patent,
    verify_publication,
)
from apps.researchops.views import (
    PatentDetailView,
    PatentListCreateView,
    PatentResubmitView,
    PatentVerifyView,
    ProjectInnovationView,
    ProjectPrototypeDetailView,
    ProjectPrototypeListCreateView,
    PublicationDetailView,
    PublicationListCreateView,
    PublicationResubmitView,
    PublicationVerifyView,
)
from apps.subscriptions.models import SubscriptionStatus

pytestmark = pytest.mark.unit


def _make_scope(
    *,
    scope_level: str,
    tenant_id: uuid.UUID | None = None,
    membership_id: uuid.UUID | None = None,
    campus_ids: list[str] | None = None,
    department_ids: list[str] | None = None,
) -> ScopeResolver:
    mid = membership_id or generate_uuid7()
    tid = tenant_id or generate_uuid7()
    cids = campus_ids if campus_ids is not None else [str(generate_uuid7())]
    dids = department_ids if department_ids is not None else [str(generate_uuid7())]
    membership = SimpleNamespace(
        id=mid,
        tenant_id=tid,
        status=MembershipStatus.ACTIVE,
        scope_level=scope_level,
        scoped_campus_ids=cids,
        scoped_department_ids=dids,
        primary_campus_id=uuid.UUID(cids[0]) if cids else None,
        primary_department_id=uuid.UUID(dids[0]) if dids else None,
        user=SimpleNamespace(id=generate_uuid7(), status=UserStatus.ACTIVE),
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


# ---------------------------------------------------------------------------
# M5.6.2 — Publication serializers, views, lifecycle, verify & resubmit
# ---------------------------------------------------------------------------


def test_publication_serializers_urls_and_strict_validation() -> None:
    """Verify publication URL routing, strict serializers & GOV-024 PII rules."""
    assert "labops.bookings.view" in {p.code for p in PROPOSED_PERMISSIONS_GOV_015}
    m1, s1 = generate_uuid7(), generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()

    assert (
        resolve("/api/v1/researchops/publications/").func.view_class
        is PublicationListCreateView
    )
    pub_id = generate_uuid7()
    assert (
        resolve(f"/api/v1/researchops/publications/{pub_id}/").func.view_class
        is PublicationDetailView
    )
    assert (
        resolve(f"/api/v1/researchops/publications/{pub_id}/verify/").func.view_class
        is PublicationVerifyView
    )
    assert (
        resolve(f"/api/v1/researchops/publications/{pub_id}/resubmit/").func.view_class
        is PublicationResubmitView
    )

    # 3-way XOR & strict integer checks on author input
    for bad_author in (
        {"author_order": 1},
        {"membership_id": str(m1), "student_profile_id": str(s1), "author_order": 1},
        {"membership_id": str(m1), "external_author_name": "Ext", "author_order": 1},
        {"membership_id": str(m1), "author_order": True},
        {"membership_id": str(m1), "author_order": 1.0},
        {"membership_id": str(m1), "author_order": 0},
        {"membership_id": str(m1), "author_order": 1, "extra_field": "x"},
    ):
        ser = PublicationAuthorInputSerializer(data=bad_author)
        assert not ser.is_valid(), f"Expected failure for {bad_author}"

    # Unexpected provenance / tenant fields rejected on create & update
    base_payload: dict[str, Any] = {
        "campus_id": str(c1),
        "department_id": str(d1),
        "title": "Photonic Biosensor",
        "publication_type": PublicationType.JOURNAL,
        "venue_name": "IEEE Sensors",
        "publication_year": 2026,
        "authors": [
            {"membership_id": str(m1), "author_order": 1, "is_corresponding": True}
        ],
    }
    assert PublicationCreateSerializer(data=base_payload).is_valid()
    for bad_key, bad_val in (
        ("verification_status", VerificationStatus.VERIFIED),
        ("verified_by_membership_id", str(m1)),
        ("verified_at", datetime.now(UTC).isoformat()),
        ("created_by_membership_id", str(m1)),
        ("tenant_id", str(c1)),
    ):
        bad_payload = {**base_payload, bad_key: bad_val}
        assert not PublicationCreateSerializer(data=bad_payload).is_valid()
        assert not PublicationUpdateSerializer(
            data={"title": "Edited", bad_key: bad_val}
        ).is_valid()

    # Boolean / float / out-of-range publication_year rejected cleanly
    for bad_year in (True, False, 2026.0, "2026", 1899, 2101):
        assert not PublicationCreateSerializer(
            data={**base_payload, "publication_year": bad_year}
        ).is_valid()

    # Corresponding author limit <= 1, duplicate internal authors, duplicate orders
    assert not PublicationCreateSerializer(
        data={
            **base_payload,
            "authors": [
                {
                    "membership_id": str(m1),
                    "author_order": 1,
                    "is_corresponding": True,
                },
                {
                    "student_profile_id": str(s1),
                    "author_order": 2,
                    "is_corresponding": True,
                },
            ],
        }
    ).is_valid()
    assert not PublicationCreateSerializer(
        data={
            **base_payload,
            "authors": [
                {"membership_id": str(m1), "author_order": 1},
                {"membership_id": str(m1), "author_order": 2},
            ],
        }
    ).is_valid()
    assert not PublicationCreateSerializer(
        data={
            **base_payload,
            "authors": [
                {"membership_id": str(m1), "author_order": 1},
                {"external_author_name": "Ext", "author_order": 1},
            ],
        }
    ).is_valid()
    assert not PublicationUpdateSerializer(data={}).is_valid()

    # Verify requires non-blank remarks on REJECTED
    assert not PublicationVerifySerializer(
        data={"decision": VerificationStatus.REJECTED, "remarks": "   "}
    ).is_valid()
    assert PublicationVerifySerializer(
        data={"decision": VerificationStatus.REJECTED, "remarks": "Fix DOI"}
    ).is_valid()
    assert PublicationVerifySerializer(
        data={"decision": VerificationStatus.VERIFIED}
    ).is_valid()
    assert PublicationResubmitSerializer(data={"remarks": "Updated DOI"}).is_valid()

    # Minimized student fields in PublicationAuthorSerializer (GOV-024)
    author_fields = set(PublicationAuthorSerializer().fields.keys())
    assert {"display_name", "roll_number", "program"}.issubset(author_fields)
    assert author_fields.isdisjoint({"email", "phone", "user_id", "date_of_birth"})


def test_publication_verify_resubmit_and_service_guards() -> None:
    """Verify creator/author self-verify block, VERIFIED lock & REJECTED resubmit."""
    tenant_id = generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()
    creator_id = generate_uuid7()
    coauthor_id = generate_uuid7()
    verifier_id = generate_uuid7()
    user_id = generate_uuid7()
    now_ts = datetime.now(UTC)

    def _mock_pub(
        *,
        status_val: str = VerificationStatus.SUBMITTED,
        created_by: uuid.UUID = creator_id,
        verified_by: uuid.UUID | None = None,
        verified_at: datetime | None = None,
    ) -> SimpleNamespace:
        return SimpleNamespace(
            id=generate_uuid7(),
            tenant_id=tenant_id,
            campus_id=c1,
            department_id=d1,
            research_project_id=None,
            title="AI Hardware Accelerator",
            publication_type=PublicationType.JOURNAL,
            venue_name="IEEE TCAS",
            indexing="SCOPUS",
            doi="10.1000/test-1",
            publication_year=2026,
            published_date=None,
            verification_status=status_val,
            verified_by_membership_id=verified_by,
            verified_at=verified_at,
            created_by_membership_id=created_by,
            updated_at=now_ts,
            save=MagicMock(),
            clean_fields=MagicMock(),
            clean=MagicMock(),
        )

    dept_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        membership_id=verifier_id,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )

    # 1. Self-verification blocked for BOTH creator AND internal staff coauthor
    pub_sub = _mock_pub()
    for self_id, author_match in ((creator_id, False), (coauthor_id, True)):
        author_mgr = MagicMock()
        author_mgr.filter.return_value.exists.return_value = author_match
        with ExitStack() as stack:
            stack.enter_context(
                patch("apps.researchops.services._outputs_common.transaction.atomic")
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services._outputs_common.require_matching_tenant",
                    return_value=tenant_id,
                )
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services._outputs_common.require_writable_subscription"
                )
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services._outputs_common.require_active_membership",
                    return_value=SimpleNamespace(id=self_id),
                )
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services.publications._peek_publication_project_id",
                    return_value=None,
                )
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services.publications._fetch_locked_publication",
                    return_value=pub_sub,
                )
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services.publications.PublicationAuthor.objects.for_tenant",
                    return_value=author_mgr,
                )
            )
            with pytest.raises(PermissionDeniedDomainError, match="self-verify"):
                verify_publication(
                    tenant_id=tenant_id,
                    publication_id=pub_sub.id,
                    decision=VerificationStatus.VERIFIED,
                    scope=dept_scope,
                    caller_permissions=frozenset({"researchops.publications.verify"}),
                    actor_user_id=user_id,
                    actor_membership_id=self_id,
                )

    # 2. Non-author coordinator rejects with remarks -> audit logged
    author_mgr_clean = MagicMock()
    author_mgr_clean.filter.return_value.exists.return_value = False
    with ExitStack() as stack:
        stack.enter_context(
            patch("apps.researchops.services._outputs_common.transaction.atomic")
        )
        stack.enter_context(
            patch(
                "apps.researchops.services._outputs_common.require_matching_tenant",
                return_value=tenant_id,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services._outputs_common.require_writable_subscription"
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services._outputs_common.require_active_membership",
                return_value=SimpleNamespace(id=verifier_id),
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.publications._peek_publication_project_id",
                return_value=None,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.publications._fetch_locked_publication",
                return_value=pub_sub,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.publications.PublicationAuthor.objects.for_tenant",
                return_value=author_mgr_clean,
            )
        )
        mock_audit = stack.enter_context(
            patch(
                "apps.researchops.services._outputs_common.AuditService.log_tenant_event"
            )
        )
        res_rej = verify_publication(
            tenant_id=tenant_id,
            publication_id=pub_sub.id,
            decision=VerificationStatus.REJECTED,
            remarks="Incorrect indexing metadata",
            scope=dept_scope,
            caller_permissions=frozenset({"researchops.publications.verify"}),
            actor_user_id=user_id,
            actor_membership_id=verifier_id,
        )
        assert res_rej.verification_status == VerificationStatus.REJECTED
        assert res_rej.verified_by_membership_id == verifier_id
        assert (
            mock_audit.call_args.kwargs["action"] == PUBLICATION_AUDIT_ACTION_REJECTED
        )

    # 3. Controlled resubmit REJECTED -> SUBMITTED preserves provenance
    rej_time = datetime.now(UTC)
    pub_rej = _mock_pub(
        status_val=VerificationStatus.REJECTED,
        verified_by=verifier_id,
        verified_at=rej_time,
    )
    with ExitStack() as stack:
        stack.enter_context(
            patch("apps.researchops.services._outputs_common.transaction.atomic")
        )
        stack.enter_context(
            patch(
                "apps.researchops.services._outputs_common.require_matching_tenant",
                return_value=tenant_id,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services._outputs_common.require_writable_subscription"
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services._outputs_common.require_active_membership",
                return_value=SimpleNamespace(id=creator_id),
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.publications._peek_publication_project_id",
                return_value=None,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.publications._fetch_locked_publication",
                return_value=pub_rej,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.publications._revalidate_publication_for_resubmit"
            )
        )
        mock_audit = stack.enter_context(
            patch(
                "apps.researchops.services._outputs_common.AuditService.log_tenant_event"
            )
        )
        res_resub = resubmit_publication(
            tenant_id=tenant_id,
            publication_id=pub_rej.id,
            remarks="Corrected indexing to SCI",
            scope=dept_scope,
            caller_permissions=frozenset({"researchops.publications.manage"}),
            actor_user_id=user_id,
            actor_membership_id=creator_id,
        )
        assert res_resub.verification_status == VerificationStatus.SUBMITTED
        assert res_resub.verified_by_membership_id is None
        assert res_resub.verified_at is None
        assert (
            mock_audit.call_args.kwargs["action"]
            == PUBLICATION_AUDIT_ACTION_RESUBMITTED
        )
        assert mock_audit.call_args.kwargs["changes"][
            "previous_verified_by_membership_id"
        ] == str(verifier_id)

    # 4. VERIFIED publication locks PATCH edits & /resubmit/ (409)
    pub_ver = _mock_pub(status_val=VerificationStatus.VERIFIED, verified_by=verifier_id)
    with ExitStack() as stack:
        stack.enter_context(
            patch("apps.researchops.services.publications.transaction.atomic")
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.publications.require_matching_tenant",
                return_value=tenant_id,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.publications.require_writable_subscription"
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.publications.require_active_membership",
                return_value=SimpleNamespace(id=creator_id),
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.publications._peek_publication_project_id",
                return_value=None,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.publications._fetch_locked_publication",
                return_value=pub_ver,
            )
        )
        with pytest.raises(InvalidStateTransitionError, match="locked"):
            update_publication(
                tenant_id=tenant_id,
                publication_id=pub_ver.id,
                title="Forbidden Edit",
                scope=dept_scope,
                caller_permissions=frozenset({"researchops.publications.manage"}),
                actor_user_id=user_id,
                actor_membership_id=creator_id,
            )

    with ExitStack() as stack:
        stack.enter_context(
            patch("apps.researchops.services._outputs_common.transaction.atomic")
        )
        stack.enter_context(
            patch(
                "apps.researchops.services._outputs_common.require_matching_tenant",
                return_value=tenant_id,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services._outputs_common.require_writable_subscription"
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services._outputs_common.require_active_membership",
                return_value=SimpleNamespace(id=creator_id),
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.publications._peek_publication_project_id",
                return_value=None,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.publications._fetch_locked_publication",
                return_value=pub_ver,
            )
        )
        with pytest.raises(InvalidStateTransitionError, match="Only REJECTED"):
            resubmit_publication(
                tenant_id=tenant_id,
                publication_id=pub_ver.id,
                scope=dept_scope,
                caller_permissions=frozenset({"researchops.publications.manage"}),
                actor_user_id=user_id,
                actor_membership_id=creator_id,
            )

    # 5. Subscription expiry blocks create_publication
    with (
        patch(
            "apps.researchops.services.publications.require_matching_tenant",
            return_value=tenant_id,
        ),
        patch(
            "apps.researchops.services.publications.require_writable_subscription",
            side_effect=SubscriptionExpiredError("Subscription inactive."),
        ),
        pytest.raises(SubscriptionExpiredError),
    ):
        create_publication(
            tenant_id=tenant_id,
            campus_id=c1,
            department_id=d1,
            title="Blocked",
            publication_type=PublicationType.JOURNAL,
            venue_name="IEEE",
            publication_year=2026,
            authors=[PublicationAuthorInput(membership_id=creator_id, author_order=1)],
            scope=dept_scope,
            caller_permissions=frozenset({"researchops.publications.manage"}),
            actor_user_id=user_id,
            actor_membership_id=creator_id,
        )

    assert PUBLICATION_AUDIT_ACTION_CREATED == "researchops.publication.created"
    assert PUBLICATION_AUDIT_ACTION_UPDATED == "researchops.publication.updated"
    assert PUBLICATION_AUDIT_ACTION_VERIFIED == "researchops.publication.verified"


def test_publication_views_query_validation_pagination_idempotency_and_405() -> None:
    """Verify GET query allowlist, pagination, Idempotency-Key & HTTP 405."""
    tenant_id = generate_uuid7()
    user_id = generate_uuid7()
    member_id = generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()
    scope = _make_scope(
        scope_level=ScopeLevel.TENANT,
        tenant_id=tenant_id,
        membership_id=member_id,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )

    factory = APIRequestFactory()

    def _bind(req: Any) -> Any:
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
            session=SimpleNamespace(
                id=generate_uuid7(), mfa_verified_at=timezone.now()
            ),
            membership=scope.membership,
            mfa_verified=True,
        )
        return req

    def _rbac(perms: frozenset[str]) -> EvaluatedRBAC:
        return EvaluatedRBAC(
            roles=("research_coordinator",), permissions=perms, requires_mfa=False
        )

    sub_ok = SubscriptionAccessState(
        status=SubscriptionStatus.ACTIVE, is_write_restricted=False
    )
    sub_exp = SubscriptionAccessState(
        status=SubscriptionStatus.EXPIRED_RESTRICTED, is_write_restricted=True
    )

    def _offline_dispatch(
        *, perms: frozenset[str], sub_state: SubscriptionAccessState
    ) -> ExitStack:
        mock_conn = MagicMock()
        mock_conn.in_atomic_block = False
        mock_conn.needs_rollback = False
        mock_conn.cursor.return_value.__enter__.return_value = MagicMock()
        stack = ExitStack()
        stack.enter_context(patch("apps.core.tenancy.connection", mock_conn))
        stack.enter_context(patch("apps.core.tenancy.transaction.atomic"))
        stack.enter_context(
            patch(
                "apps.permissions.evaluator.evaluate_membership_rbac",
                return_value=_rbac(perms),
            )
        )
        stack.enter_context(
            patch(
                "apps.subscriptions.guards.resolve_subscription_state",
                return_value=sub_state,
            )
        )
        stack.enter_context(
            patch(
                "apps.permissions.org_views.resolve_subscription_state",
                return_value=sub_state,
            )
        )
        return stack

    with _offline_dispatch(
        perms=frozenset({"researchops.projects.view"}), sub_state=sub_ok
    ):
        # Unsupported query parameter -> 400
        resp = PublicationListCreateView.as_view()(
            _bind(factory.get("/api/v1/researchops/publications/?unknown_param=1"))
        )
        assert resp.status_code == 400

        # Invalid publication_year filter -> 400
        resp_yr = PublicationListCreateView.as_view()(
            _bind(
                factory.get(
                    "/api/v1/researchops/publications/?publication_year=notanint"
                )
            )
        )
        assert resp_yr.status_code == 400

        # Paginated list response with valid filters
        fake_pub = SimpleNamespace(
            id=generate_uuid7(),
            campus_id=c1,
            department_id=d1,
            research_project_id=None,
            title="Paginated Paper",
            publication_type=PublicationType.CONFERENCE,
            venue_name="ICML",
            indexing="SCOPUS",
            doi="",
            publication_year=2026,
            published_date=None,
            verification_status=VerificationStatus.SUBMITTED,
            verified_by_membership_id=None,
            verified_at=None,
            created_by_membership_id=member_id,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        list_req = _bind(
            factory.get(
                f"/api/v1/researchops/publications/?campus_id={c1}&publication_year=2026"
            )
        )
        with (
            patch(
                "apps.researchops.views.list_publications_queryset",
                return_value=[fake_pub],
            ),
            patch(
                "apps.researchops.views.enrich_publications",
                return_value=[
                    SimpleNamespace(
                        **{
                            k: getattr(fake_pub, k)
                            for k in (
                                "id",
                                "campus_id",
                                "department_id",
                                "research_project_id",
                                "title",
                                "publication_type",
                                "venue_name",
                                "indexing",
                                "doi",
                                "publication_year",
                                "published_date",
                                "verification_status",
                                "verified_by_membership_id",
                                "verified_at",
                                "created_by_membership_id",
                                "created_at",
                                "updated_at",
                            )
                        },
                        verified_by_name="",
                        created_by_name="Dr Faculty",
                        authors=(),
                    )
                ],
            ),
        ):
            resp_list = PublicationListCreateView.as_view()(list_req)
        assert resp_list.status_code == 200
        assert resp_list.data["count"] == 1
        assert len(resp_list.data["results"]) == 1

    # PUT and DELETE rejected with 405 Method Not Allowed on PublicationDetailView
    with _offline_dispatch(
        perms=frozenset({"researchops.publications.manage"}), sub_state=sub_ok
    ):
        for method in ("put", "delete"):
            m_req = _bind(
                getattr(factory, method)(
                    f"/api/v1/researchops/publications/{fake_pub.id}/"
                )
            )
            m_resp = PublicationDetailView.as_view()(m_req, publication_id=fake_pub.id)
            assert m_resp.status_code == 405

        # Optional Idempotency-Key forwards cleanly & surfaces 422 mismatch
        resub_req = _bind(
            factory.post(
                f"/api/v1/researchops/publications/{fake_pub.id}/resubmit/",
                {"remarks": "Retry"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="resub-key-1",
            )
        )
        with (
            patch("apps.researchops.views.get_publication_for_scope"),
            patch(
                "apps.researchops.views._run_optional_idempotent_post",
                side_effect=IdempotencyKeyMismatchError("Payload mismatch."),
            ),
        ):
            resub_resp = PublicationResubmitView.as_view()(
                resub_req, publication_id=fake_pub.id
            )
        assert resub_resp.status_code == 422

        # Cross-tenant (404) & out-of-scope (403) pre-checks reject before 400/422
        with (
            patch(
                "apps.researchops.views.get_publication_for_scope",
                side_effect=ResourceNotFoundDomainError("Not found"),
            ),
            patch("apps.researchops.views._run_optional_idempotent_post") as m_idem,
        ):
            r_pre404 = PublicationResubmitView.as_view()(
                _bind(
                    factory.post(
                        f"/api/v1/researchops/publications/{fake_pub.id}/resubmit/",
                        {"unexpected_key": 1},
                        format="json",
                        HTTP_IDEMPOTENCY_KEY="resub-key-1",
                    )
                ),
                publication_id=fake_pub.id,
            )
            assert r_pre404.status_code == 404
            m_idem.assert_not_called()

    # POST write blocked under EXPIRED_RESTRICTED (403)
    with _offline_dispatch(
        perms=frozenset({"researchops.publications.manage"}), sub_state=sub_exp
    ):
        exp_resp = PublicationListCreateView.as_view()(
            _bind(factory.post("/api/v1/researchops/publications/", {}, format="json"))
        )
        assert exp_resp.status_code in {402, 403}

    # Ensure list_publications_queryset rejects invalid filter strings & int
    with (
        patch(
            "apps.researchops.services.publications.require_matching_tenant",
            return_value=tenant_id,
        ),
        patch(
            "apps.researchops.services.publications.Publication.objects.for_tenant",
            return_value=MagicMock(),
        ),
        patch(
            "apps.researchops.services.publications.filter_publications_by_scope",
            return_value=MagicMock(),
        ),
        pytest.raises(ValidationDomainError),
    ):
        list_publications_queryset(
            tenant_id=tenant_id,
            scope=scope,
            caller_permissions=frozenset({"researchops.projects.view"}),
            publication_type="INVALID_TYPE",
        )

    with patch(
        "apps.researchops.services.publications.require_matching_tenant",
        return_value=tenant_id,
    ):
        assert enrich_publications(tenant_id=tenant_id, rows=[]) == []
    assert enrich_publications.__name__ == "enrich_publications"
    assert fake_pub.title == "Paginated Paper"


# ---------------------------------------------------------------------------
# M5.6.3 — Patent serializers, prosecution updates, self-verify & views
# ---------------------------------------------------------------------------


def test_patent_serializers_urls_and_prosecution_lifecycle_guards() -> None:
    """Verify patent URL routing, serializers, self-verify block & PO-M56-03 rules."""
    tenant_id = generate_uuid7()
    user_id = generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()
    creator_id = generate_uuid7()
    lead_id = generate_uuid7()
    verifier_id = generate_uuid7()
    pat_id = generate_uuid7()

    assert (
        resolve("/api/v1/researchops/patents/").func.view_class is PatentListCreateView
    )
    assert (
        resolve(f"/api/v1/researchops/patents/{pat_id}/").func.view_class
        is PatentDetailView
    )
    assert (
        resolve(f"/api/v1/researchops/patents/{pat_id}/verify/").func.view_class
        is PatentVerifyView
    )
    assert (
        resolve(f"/api/v1/researchops/patents/{pat_id}/resubmit/").func.view_class
        is PatentResubmitView
    )

    base_patent: dict[str, Any] = {
        "campus_id": str(c1),
        "department_id": str(d1),
        "title": "Solid-State Electrolyte Architecture",
        "application_number": "202641008888",
        "jurisdiction": "IN",
        "filing_date": "2026-01-15",
        "status": PatentStatus.FILED,
        "lead_inventor_membership_id": str(lead_id),
    }
    assert PatentCreateSerializer(data=base_patent).is_valid()
    assert not PatentCreateSerializer(
        data={**base_patent, "grant_date": "2026-01-01"}
    ).is_valid()
    for bad_key in (
        "verification_status",
        "verified_by_membership_id",
        "verified_at",
        "created_by_membership_id",
        "tenant_id",
    ):
        assert not PatentCreateSerializer(
            data={**base_patent, bad_key: str(creator_id)}
        ).is_valid()
        assert not PatentUpdateSerializer(
            data={"patent_number": "IN555", bad_key: str(creator_id)}
        ).is_valid()
    assert not PatentUpdateSerializer(data={}).is_valid()
    assert not PatentVerifySerializer(
        data={"decision": VerificationStatus.REJECTED, "remarks": " "}
    ).is_valid()
    assert PatentResubmitSerializer(data={"remarks": "Attached clean PDF"}).is_valid()

    dept_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tenant_id,
        membership_id=verifier_id,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )
    now_ts = datetime.now(UTC)

    def _mock_patent(
        *,
        ver_status: str = VerificationStatus.SUBMITTED,
        verified_by: uuid.UUID | None = None,
        verified_at: datetime | None = None,
    ) -> SimpleNamespace:
        return SimpleNamespace(
            id=pat_id,
            tenant_id=tenant_id,
            campus_id=c1,
            department_id=d1,
            research_project_id=None,
            title="Solid-State Electrolyte Architecture",
            application_number="202641008888",
            patent_number="",
            jurisdiction="IN",
            filing_date=datetime(2026, 1, 15, tzinfo=UTC).date(),
            grant_date=None,
            status=PatentStatus.FILED,
            verification_status=ver_status,
            lead_inventor_membership_id=lead_id,
            verified_by_membership_id=verified_by,
            verified_at=verified_at,
            created_by_membership_id=creator_id,
            document_file_id=None,
            created_at=now_ts,
            updated_at=now_ts,
            save=MagicMock(),
            clean_fields=MagicMock(),
            clean=MagicMock(),
        )

    # 1. Self-verification blocked for BOTH creator AND lead inventor (403)
    pat_sub = _mock_patent()
    for self_member_id in (creator_id, lead_id):
        with ExitStack() as stack:
            stack.enter_context(
                patch("apps.researchops.services._outputs_common.transaction.atomic")
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services._outputs_common.require_matching_tenant",
                    return_value=tenant_id,
                )
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services._outputs_common.require_writable_subscription"
                )
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services._outputs_common.require_active_membership",
                    return_value=SimpleNamespace(id=self_member_id),
                )
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services.patents._peek_patent_project_id",
                    return_value=None,
                )
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services.patents._fetch_locked_patent",
                    return_value=pat_sub,
                )
            )
            with pytest.raises(PermissionDeniedDomainError, match="self-verify"):
                verify_patent(
                    tenant_id=tenant_id,
                    patent_id=pat_id,
                    decision=VerificationStatus.VERIFIED,
                    scope=dept_scope,
                    caller_permissions=frozenset({"researchops.patents.verify"}),
                    actor_user_id=user_id,
                    actor_membership_id=self_member_id,
                )

    # 2. PO-M56-03: VERIFIED patent locks bibliographic + doc fields (409),
    # allows audited prosecution updates keeping VERIFIED intact
    ver_time = datetime.now(UTC)
    pat_ver = _mock_patent(
        ver_status=VerificationStatus.VERIFIED,
        verified_by=verifier_id,
        verified_at=ver_time,
    )
    for locked_kwargs in (
        {"title": "Mutated Title"},
        {"application_number": "202699999999"},
        {"jurisdiction": "US"},
        {"document_file_id": generate_uuid7()},
        {"lead_inventor_membership_id": creator_id},
    ):
        with ExitStack() as stack:
            stack.enter_context(
                patch("apps.researchops.services.patents.transaction.atomic")
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services.patents.require_matching_tenant",
                    return_value=tenant_id,
                )
            )
            stack.enter_context(
                patch("apps.researchops.services.patents.require_writable_subscription")
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services.patents.require_active_membership",
                    return_value=SimpleNamespace(id=creator_id),
                )
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services.patents._peek_patent_project_id",
                    return_value=None,
                )
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services.patents._fetch_locked_patent",
                    return_value=pat_ver,
                )
            )
            with pytest.raises(InvalidStateTransitionError, match="prosecution fields"):
                update_patent(
                    tenant_id=tenant_id,
                    patent_id=pat_id,
                    scope=dept_scope,
                    caller_permissions=frozenset({"researchops.patents.manage"}),
                    actor_user_id=user_id,
                    actor_membership_id=creator_id,
                    **locked_kwargs,
                )

    with ExitStack() as stack:
        stack.enter_context(
            patch("apps.researchops.services.patents.transaction.atomic")
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.patents.require_matching_tenant",
                return_value=tenant_id,
            )
        )
        stack.enter_context(
            patch("apps.researchops.services.patents.require_writable_subscription")
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.patents.require_active_membership",
                return_value=SimpleNamespace(id=creator_id),
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.patents._peek_patent_project_id",
                return_value=None,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.patents._fetch_locked_patent",
                return_value=pat_ver,
            )
        )
        mock_audit = stack.enter_context(
            patch("apps.researchops.services.patents.AuditService.log_tenant_event")
        )
        updated_ver = update_patent(
            tenant_id=tenant_id,
            patent_id=pat_id,
            status=PatentStatus.GRANTED,
            patent_number="IN550999",
            grant_date=datetime(2026, 6, 1, tzinfo=UTC).date(),
            scope=dept_scope,
            caller_permissions=frozenset({"researchops.patents.manage"}),
            actor_user_id=user_id,
            actor_membership_id=creator_id,
        )
        assert updated_ver.verification_status == VerificationStatus.VERIFIED
        assert updated_ver.verified_by_membership_id == verifier_id
        assert updated_ver.verified_at == ver_time
        assert updated_ver.status == PatentStatus.GRANTED
        assert (
            mock_audit.call_args.kwargs["action"]
            == PATENT_AUDIT_ACTION_PROSECUTION_UPDATED
        )

    # 3. PO-M56-03b: REJECTED patent resubmits cleanly & audit preserves provenance
    pat_rej = _mock_patent(
        ver_status=VerificationStatus.REJECTED,
        verified_by=verifier_id,
        verified_at=ver_time,
    )
    with ExitStack() as stack:
        stack.enter_context(
            patch("apps.researchops.services._outputs_common.transaction.atomic")
        )
        stack.enter_context(
            patch(
                "apps.researchops.services._outputs_common.require_matching_tenant",
                return_value=tenant_id,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services._outputs_common.require_writable_subscription"
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services._outputs_common.require_active_membership",
                return_value=SimpleNamespace(id=creator_id),
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.patents._peek_patent_project_id",
                return_value=None,
            )
        )
        stack.enter_context(
            patch(
                "apps.researchops.services.patents._fetch_locked_patent",
                return_value=pat_rej,
            )
        )
        stack.enter_context(
            patch("apps.researchops.services.patents._revalidate_patent_for_resubmit")
        )
        mock_audit = stack.enter_context(
            patch(
                "apps.researchops.services._outputs_common.AuditService.log_tenant_event"
            )
        )
        resub = resubmit_patent(
            tenant_id=tenant_id,
            patent_id=pat_id,
            remarks="Corrected filing number",
            scope=dept_scope,
            caller_permissions=frozenset({"researchops.patents.manage"}),
            actor_user_id=user_id,
            actor_membership_id=creator_id,
        )
        assert resub.verification_status == VerificationStatus.SUBMITTED
        assert resub.verified_by_membership_id is None
        assert resub.verified_at is None
        assert mock_audit.call_args.kwargs["action"] == PATENT_AUDIT_ACTION_RESUBMITTED

    # 4. Views query allowlist, HTTP 405 & Idempotency-Key 422 check
    factory = APIRequestFactory()
    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()
    rbac_pat = EvaluatedRBAC(
        roles=("research_coordinator",),
        permissions=frozenset(
            {
                "researchops.projects.view",
                "researchops.patents.manage",
                "researchops.patents.verify",
            }
        ),
        requires_mfa=False,
    )
    sub_ok = SubscriptionAccessState(
        status=SubscriptionStatus.ACTIVE, is_write_restricted=False
    )

    def _bind_req(req: Any) -> Any:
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
            session=SimpleNamespace(
                id=generate_uuid7(), mfa_verified_at=timezone.now()
            ),
            membership=dept_scope.membership,
            mfa_verified=True,
        )
        return req

    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=rbac_pat,
        ),
        patch(
            "apps.subscriptions.guards.resolve_subscription_state",
            return_value=sub_ok,
        ),
        patch(
            "apps.permissions.org_views.resolve_subscription_state",
            return_value=sub_ok,
        ),
    ):
        assert (
            PatentListCreateView.as_view()(
                _bind_req(factory.get("/api/v1/researchops/patents/?bad=1"))
            ).status_code
            == 400
        )
        for method in ("put", "delete"):
            assert (
                PatentDetailView.as_view()(
                    _bind_req(
                        getattr(factory, method)(
                            f"/api/v1/researchops/patents/{pat_id}/"
                        )
                    ),
                    patent_id=pat_id,
                ).status_code
                == 405
            )
        with (
            patch("apps.researchops.views.get_patent_for_scope"),
            patch(
                "apps.researchops.views._run_optional_idempotent_post",
                side_effect=IdempotencyKeyMismatchError("Mismatch"),
            ),
        ):
            r_v422 = PatentVerifyView.as_view()(
                _bind_req(
                    factory.post(
                        f"/api/v1/researchops/patents/{pat_id}/verify/",
                        {"decision": VerificationStatus.VERIFIED},
                        format="json",
                        HTTP_IDEMPOTENCY_KEY="pat-v-1",
                    )
                ),
                patent_id=pat_id,
            )
            assert r_v422.status_code == 422

        with (
            patch(
                "apps.researchops.views.get_patent_for_scope",
                side_effect=PermissionDeniedDomainError("Out of scope"),
            ),
            patch("apps.researchops.views._run_optional_idempotent_post") as m_pat_idem,
        ):
            r_v403 = PatentVerifyView.as_view()(
                _bind_req(
                    factory.post(
                        f"/api/v1/researchops/patents/{pat_id}/verify/",
                        {"decision": "INVALID"},
                        format="json",
                        HTTP_IDEMPOTENCY_KEY="pat-v-1",
                    )
                ),
                patent_id=pat_id,
            )
            assert r_v403.status_code == 403
            m_pat_idem.assert_not_called()

    with (
        patch(
            "apps.researchops.services.patents.require_matching_tenant",
            return_value=tenant_id,
        ),
        patch(
            "apps.researchops.services.patents.Patent.objects.for_tenant",
            return_value=MagicMock(),
        ),
        patch(
            "apps.researchops.services.patents.filter_patents_by_scope",
            return_value=MagicMock(),
        ),
        pytest.raises(ValidationDomainError),
    ):
        list_patents_queryset(
            tenant_id=tenant_id,
            scope=dept_scope,
            caller_permissions=frozenset({"researchops.projects.view"}),
            status="BAD_STATUS",
        )

    with patch(
        "apps.researchops.services.patents.require_matching_tenant",
        return_value=tenant_id,
    ):
        assert enrich_patents(tenant_id=tenant_id, rows=[]) == []
    assert create_patent.__name__ == "create_patent"
    assert PATENT_AUDIT_ACTION_CREATED == "researchops.patent.created"
    assert PATENT_AUDIT_ACTION_UPDATED == "researchops.patent.updated"
    assert PATENT_AUDIT_ACTION_VERIFIED == "researchops.patent.verified"
    assert PATENT_AUDIT_ACTION_REJECTED == "researchops.patent.rejected"


# ---------------------------------------------------------------------------
# M5.6.4 — Innovation TRL & Prototypes (PO-M56-01, PO-M56-02, GOV-004)
# ---------------------------------------------------------------------------


def test_innovation_and_prototype_serializers_routes_and_domain_guards() -> None:
    """Verify TRL bounds, PO-M56-01 INNOVATION-only prototypes & fail-closed 404."""
    tenant_id = generate_uuid7()
    user_id = generate_uuid7()
    member_id = generate_uuid7()
    proj_id = generate_uuid7()
    proto_id = generate_uuid7()
    c1, d1 = generate_uuid7(), generate_uuid7()

    assert (
        resolve(f"/api/v1/researchops/projects/{proj_id}/innovation/").func.view_class
        is ProjectInnovationView
    )
    assert (
        resolve(f"/api/v1/researchops/projects/{proj_id}/prototypes/").func.view_class
        is ProjectPrototypeListCreateView
    )
    assert (
        resolve(
            f"/api/v1/researchops/projects/{proj_id}/prototypes/{proto_id}/"
        ).func.view_class
        is ProjectPrototypeDetailView
    )

    # Strict TRL integer validation (1..9; reject bool/float/str/0/10)
    assert InnovationProjectUpdateSerializer(
        data={
            "trl_level": 4,
            "incubation_stage": IncubationStage.PROTOTYPING,
            "target_sector": "CleanTech",
        }
    ).is_valid()
    for bad_trl in (0, 10, True, False, 4.0, "4"):
        assert not InnovationProjectUpdateSerializer(
            data={"trl_level": bad_trl}
        ).is_valid()
    assert not InnovationProjectUpdateSerializer(data={}).is_valid()
    assert not InnovationProjectUpdateSerializer(
        data={"trl_level": 2, "tenant_id": str(tenant_id)}
    ).is_valid()

    assert PrototypeRecordCreateSerializer(
        data={"name": "Benchtop V2", "version_label": "v2.0"}
    ).is_valid()
    assert not PrototypeRecordCreateSerializer(
        data={"name": "   ", "version_label": "v1.0"}
    ).is_valid()
    assert not PrototypeRecordCreateSerializer(
        data={"name": "Proto", "research_project_id": str(proj_id)}
    ).is_valid()
    assert not PrototypeRecordUpdateSerializer(data={}).is_valid()

    dept_scope = _make_scope(
        scope_level=ScopeLevel.DEPARTMENT,
        tenant_id=tenant_id,
        membership_id=member_id,
        campus_ids=[str(c1)],
        department_ids=[str(d1)],
    )

    # PO-M56-01: FACULTY_RESEARCH & STUDENT_PROJECT rejected for innovation & prototypes
    for non_innov_type in (
        ResearchProjectType.FACULTY_RESEARCH,
        ResearchProjectType.STUDENT_PROJECT,
    ):
        non_innov_proj = SimpleNamespace(
            id=proj_id,
            tenant_id=tenant_id,
            project_type=non_innov_type,
            status=ResearchProjectStatus.IN_PROGRESS,
        )
        with (
            patch(
                "apps.researchops.services.innovation.require_matching_tenant",
                return_value=tenant_id,
            ),
            patch(
                "apps.researchops.services.innovation.get_project_for_scope",
                return_value=non_innov_proj,
            ),
        ):
            with pytest.raises(ValidationDomainError, match="INNOVATION"):
                get_innovation_project(
                    tenant_id=tenant_id,
                    project_id=proj_id,
                    scope=dept_scope,
                    caller_permissions=frozenset({"researchops.projects.view"}),
                )
            with pytest.raises(ValidationDomainError, match="INNOVATION"):
                list_prototype_records(
                    tenant_id=tenant_id,
                    project_id=proj_id,
                    scope=dept_scope,
                    caller_permissions=frozenset({"researchops.projects.view"}),
                )

        with ExitStack() as stack:
            stack.enter_context(
                patch("apps.researchops.services.innovation.transaction.atomic")
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services.innovation.require_matching_tenant",
                    return_value=tenant_id,
                )
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services.innovation.require_writable_subscription"
                )
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services.innovation.require_active_membership",
                    return_value=SimpleNamespace(id=member_id),
                )
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services.innovation.get_project_for_scope",
                    return_value=non_innov_proj,
                )
            )
            with pytest.raises(ValidationDomainError, match="INNOVATION"):
                create_prototype_record(
                    tenant_id=tenant_id,
                    project_id=proj_id,
                    name="Disallowed Prototype",
                    scope=dept_scope,
                    caller_permissions=frozenset({"researchops.innovation.manage"}),
                    actor_user_id=user_id,
                    actor_membership_id=member_id,
                )

    # Missing 1:1 InnovationProject fails closed (404 ResourceNotFoundDomainError)
    innov_draft_proj = SimpleNamespace(
        id=proj_id,
        tenant_id=tenant_id,
        project_type=ResearchProjectType.INNOVATION,
        status=ResearchProjectStatus.DRAFT,
    )
    missing_qs = MagicMock()
    missing_qs.filter.return_value.first.return_value = None
    with (
        patch(
            "apps.researchops.services.innovation.require_matching_tenant",
            return_value=tenant_id,
        ),
        patch(
            "apps.researchops.services.innovation.get_project_for_scope",
            return_value=innov_draft_proj,
        ),
        patch(
            "apps.researchops.services.innovation.InnovationProject.objects.for_tenant",
            return_value=missing_qs,
        ),
        pytest.raises(ResourceNotFoundDomainError),
    ):
        get_innovation_project(
            tenant_id=tenant_id,
            project_id=proj_id,
            scope=dept_scope,
            caller_permissions=frozenset({"researchops.projects.view"}),
        )

    # Terminal CANCELLED / REJECTED parent project rejects prototype & TRL writes
    for term_status in (
        ResearchProjectStatus.CANCELLED,
        ResearchProjectStatus.REJECTED,
    ):
        term_proj = SimpleNamespace(
            id=proj_id,
            tenant_id=tenant_id,
            project_type=ResearchProjectType.INNOVATION,
            status=term_status,
        )
        with ExitStack() as stack:
            stack.enter_context(
                patch("apps.researchops.services.innovation.transaction.atomic")
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services.innovation.require_matching_tenant",
                    return_value=tenant_id,
                )
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services.innovation.require_writable_subscription"
                )
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services.innovation.require_active_membership",
                    return_value=SimpleNamespace(id=member_id),
                )
            )
            stack.enter_context(
                patch(
                    "apps.researchops.services.innovation.get_project_for_scope",
                    return_value=term_proj,
                )
            )
            with pytest.raises(InvalidStateTransitionError):
                update_innovation_project(
                    tenant_id=tenant_id,
                    project_id=proj_id,
                    trl_level=5,
                    scope=dept_scope,
                    caller_permissions=frozenset({"researchops.innovation.manage"}),
                    actor_user_id=user_id,
                    actor_membership_id=member_id,
                )
            with pytest.raises(InvalidStateTransitionError):
                create_prototype_record(
                    tenant_id=tenant_id,
                    project_id=proj_id,
                    name="Terminal Blocked",
                    scope=dept_scope,
                    caller_permissions=frozenset({"researchops.innovation.manage"}),
                    actor_user_id=user_id,
                    actor_membership_id=member_id,
                )

    # Views HTTP 405, query allowlist, Idempotency-Key 422 & GOV-004 marker check
    factory = APIRequestFactory()
    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_conn.cursor.return_value.__enter__.return_value = MagicMock()
    rbac_innov = EvaluatedRBAC(
        roles=("research_coordinator",),
        permissions=frozenset(
            {"researchops.projects.view", "researchops.innovation.manage"}
        ),
        requires_mfa=False,
    )
    sub_ok = SubscriptionAccessState(
        status=SubscriptionStatus.ACTIVE, is_write_restricted=False
    )

    def _bind_req(req: Any) -> Any:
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
            session=SimpleNamespace(
                id=generate_uuid7(), mfa_verified_at=timezone.now()
            ),
            membership=dept_scope.membership,
            mfa_verified=True,
        )
        return req

    with (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        patch(
            "apps.permissions.evaluator.evaluate_membership_rbac",
            return_value=rbac_innov,
        ),
        patch(
            "apps.subscriptions.guards.resolve_subscription_state",
            return_value=sub_ok,
        ),
        patch(
            "apps.permissions.org_views.resolve_subscription_state",
            return_value=sub_ok,
        ),
    ):
        assert (
            ProjectPrototypeListCreateView.as_view()(
                _bind_req(
                    factory.get(
                        f"/api/v1/researchops/projects/{proj_id}/prototypes/?bad=1"
                    )
                ),
                project_id=proj_id,
            ).status_code
            == 400
        )
        for method in ("put", "delete"):
            assert (
                ProjectInnovationView.as_view()(
                    _bind_req(
                        getattr(factory, method)(
                            f"/api/v1/researchops/projects/{proj_id}/innovation/"
                        )
                    ),
                    project_id=proj_id,
                ).status_code
                == 405
            )
            assert (
                ProjectPrototypeDetailView.as_view()(
                    _bind_req(
                        getattr(factory, method)(
                            f"/api/v1/researchops/projects/{proj_id}/prototypes/{proto_id}/"
                        )
                    ),
                    project_id=proj_id,
                    prototype_id=proto_id,
                ).status_code
                == 405
            )
        with (
            patch("apps.researchops.views.get_project_for_scope"),
            patch(
                "apps.researchops.views._run_optional_idempotent_post",
                side_effect=IdempotencyKeyMismatchError("Mismatch"),
            ),
        ):
            r_p422 = ProjectPrototypeListCreateView.as_view()(
                _bind_req(
                    factory.post(
                        f"/api/v1/researchops/projects/{proj_id}/prototypes/",
                        {"name": "Proto V1", "version_label": "v1.0"},
                        format="json",
                        HTTP_IDEMPOTENCY_KEY="proto-1",
                    )
                ),
                project_id=proj_id,
            )
            assert r_p422.status_code == 422

        with (
            patch(
                "apps.researchops.views.get_project_for_scope",
                side_effect=ResourceNotFoundDomainError("Not found"),
            ),
            patch(
                "apps.researchops.views._run_optional_idempotent_post"
            ) as m_proto_idem,
        ):
            r_p404 = ProjectPrototypeListCreateView.as_view()(
                _bind_req(
                    factory.post(
                        f"/api/v1/researchops/projects/{proj_id}/prototypes/",
                        {},
                        format="json",
                        HTTP_IDEMPOTENCY_KEY="proto-1",
                    )
                ),
                project_id=proj_id,
            )
            assert r_p404.status_code == 404
            m_proto_idem.assert_not_called()

    assert get_prototype_record.__name__ == "get_prototype_record"
    assert update_prototype_record.__name__ == "update_prototype_record"
    assert GovernanceBlockerError.default_code == "GOVERNANCE_POLICY_PENDING"
    assert INNOVATION_AUDIT_ACTION_UPDATED == "researchops.innovation.updated"
    assert PROTOTYPE_AUDIT_ACTION_CREATED == "researchops.prototype.created"
    assert PROTOTYPE_AUDIT_ACTION_UPDATED == "researchops.prototype.updated"


# ---------------------------------------------------------------------------
# M5.6.5 — OpenAPI schema, registered enums & TypeScript synchronization
# ---------------------------------------------------------------------------


def test_m56_openapi_contract_enums_routes_and_gov015_isolation() -> None:
    """Verify M5.6 enums, OpenAPI routes, zero PUT/DELETE & zero GOV-015 leaks."""
    enum_overrides = settings.SPECTACULAR_SETTINGS["ENUM_NAME_OVERRIDES"]
    for enum_name in (
        "PublicationTypeEnum",
        "VerificationStatusEnum",
        "VerificationDecisionEnum",
        "PatentStatusEnum",
        "IncubationStageEnum",
        "PrototypeStatusEnum",
    ):
        assert enum_name in enum_overrides

    schema_path = Path(__file__).resolve().parents[1] / "schema" / "openapi-v1.yaml"
    raw_yaml = schema_path.read_text(encoding="utf-8")
    for prop in PROPOSED_PERMISSIONS_GOV_015:
        assert prop.code not in raw_yaml

    spec = yaml.safe_load(raw_yaml)
    schemas = spec["components"]["schemas"]
    for enum_name in (
        "PublicationTypeEnum",
        "VerificationStatusEnum",
        "VerificationDecisionEnum",
        "PatentStatusEnum",
        "IncubationStageEnum",
        "PrototypeStatusEnum",
    ):
        assert enum_name in schemas

    paths = spec["paths"]
    expected_methods: dict[str, set[str]] = {
        "/api/v1/researchops/publications/": {"get", "post"},
        "/api/v1/researchops/publications/{publication_id}/": {"get", "patch"},
        "/api/v1/researchops/publications/{publication_id}/verify/": {"post"},
        "/api/v1/researchops/publications/{publication_id}/resubmit/": {"post"},
        "/api/v1/researchops/patents/": {"get", "post"},
        "/api/v1/researchops/patents/{patent_id}/": {"get", "patch"},
        "/api/v1/researchops/patents/{patent_id}/verify/": {"post"},
        "/api/v1/researchops/patents/{patent_id}/resubmit/": {"post"},
        "/api/v1/researchops/projects/{project_id}/innovation/": {"get", "patch"},
        "/api/v1/researchops/projects/{project_id}/prototypes/": {"get", "post"},
        "/api/v1/researchops/projects/{project_id}/prototypes/{prototype_id}/": {
            "get",
            "patch",
        },
    }
    for route, methods in expected_methods.items():
        assert route in paths, f"Missing M5.6 route from OpenAPI: {route}"
        assert set(paths[route].keys()) == methods

    # M5.7 deferred endpoints must not be exposed prematurely
    for deferred in (
        "/api/v1/researchops/projects/",
        "/api/v1/researchops/faculty-profiles/",
        "/api/v1/researchops/student-profiles/",
        "/api/v1/researchops/dashboard/",
    ):
        assert deferred not in paths

    ts_path = (
        Path(__file__).resolve().parents[2]
        / "frontend"
        / "lib"
        / "api"
        / "generated"
        / "v1.ts"
    )
    ts_text = ts_path.read_text(encoding="utf-8")
    assert '"/api/v1/researchops/publications/"' in ts_text
    assert '"/api/v1/researchops/patents/"' in ts_text
    assert '"/api/v1/researchops/projects/{project_id}/innovation/"' in ts_text
    assert '"/api/v1/researchops/projects/{project_id}/prototypes/"' in ts_text
