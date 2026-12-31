"""Offline unit tests for Phase-5 M5.1 ResearchOps schema, RLS SQL & core contracts."""

from __future__ import annotations

import ast
import importlib
import re
import textwrap
import uuid
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
import yaml
from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, migrations
from django.db.migrations.loader import MigrationLoader
from django.utils import timezone

from apps.audit.models import AppendOnlyViolationError
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    QuotaExceededError,
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.models import TenantBaseModel, TenantCreatedModel, TenantScopedModel
from apps.core.quotas import (
    CommercialQuotaProvider,
    SubscriptionAccessState,
    get_entitlement_usage_counter,
    register_commercial_quota_provider,
)
from apps.core.tenancy import TenantContextMissingError, tenant_context
from apps.documents.models import DocumentModule, FileUploadStatus
from apps.documents.services import (
    DocumentAuthorizationContext,
    get_module_document_authorizer,
)
from apps.organizations.models import MembershipStatus, ScopeLevel
from apps.researchops.apps import ResearchOpsConfig
from apps.researchops.enums import (
    ALLOWED_PROJECT_STATUS_TRANSITIONS,
    FundingSourceType,
    FundingTransactionType,
    GuideRole,
    IncubationStage,
    PatentStatus,
    ProjectDocumentType,
    ProjectMemberRole,
    PrototypeStatus,
    PublicationType,
    ResearchFundingStatus,
    ResearchMilestoneStatus,
    ResearchProjectStatus,
    ResearchProjectType,
    StudentProfileStatus,
    VerificationStatus,
)
from apps.researchops.exceptions import (
    DuplicateResourceError,
    InvalidStateTransitionError,
)
from apps.researchops.models import (
    FacultyProfile,
    FundingTransaction,
    InnovationProject,
    Patent,
    ProjectDocument,
    ProjectGuide,
    ProjectStatusHistory,
    PrototypeRecord,
    Publication,
    PublicationAuthor,
    ResearchFunding,
    ResearchMilestone,
    ResearchProject,
    ResearchProjectMember,
    StudentProfile,
)
from apps.researchops.quota_guards import (
    FACULTY_RESEARCH_QUOTA_KEY,
    INNOVATION_PROJECT_QUOTA_KEY,
    STUDENT_PROJECT_QUOTA_KEY,
    assert_research_project_quota,
    consumes_project_quota,
    count_faculty_research_projects,
    count_innovation_projects,
    count_student_projects,
    resolve_project_entitlement_key,
)
from apps.researchops.services import (
    add_project_member,
    append_initial_project_history,
    assert_expected_updated_at,
    assign_project_guide,
    authorize_researchops_document_access,
    compute_funding_balance_summary,
    create_research_funding,
    deactivate_project_guide,
    deactivate_project_member,
    get_funding_balance_summary,
    get_project_for_scope,
    is_active_project_participant,
    project_allowed_in_scope,
    record_funding_transaction,
    require_active_membership,
    require_matching_tenant,
    require_student_profile,
    resolve_project_notification_recipients,
    transition_research_project_status,
    validate_researchops_file_for_linking,
)
from config import urls as root_urls

pytestmark = pytest.mark.unit

EXPECTED_RESEARCHOPS_TABLES: frozenset[str] = frozenset(
    {
        "faculty_profiles",
        "student_profiles",
        "research_projects",
        "research_project_members",
        "project_guides",
        "research_milestones",
        "project_status_history",
        "research_funding",
        "funding_transactions",
        "publications",
        "publication_authors",
        "patents",
        "innovation_projects",
        "prototype_records",
        "project_documents",
    }
)


def _offline_tenant(tid: uuid.UUID) -> tuple[Any, Any, Any]:
    mock_conn = MagicMock()
    mock_conn.in_atomic_block = False
    mock_conn.needs_rollback = False
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cursor
    return (
        patch("apps.core.tenancy.connection", mock_conn),
        patch("apps.core.tenancy.transaction.atomic"),
        tenant_context(tid),
    )


def _collect_sql(module_path: str, *, reverse: bool = False) -> str:
    mod = importlib.import_module(module_path)
    chunks: list[str] = []
    for op in mod.Migration.operations:
        if isinstance(op, migrations.RunSQL):
            target = op.reverse_sql if reverse else op.sql
            if isinstance(target, str):
                chunks.append(target)
    return "\n".join(chunks)


def _fake_scope(
    *,
    membership_id: uuid.UUID,
    scope_level: str = ScopeLevel.TENANT,
    campus_ids: tuple[str, ...] = (),
    department_ids: tuple[str, ...] = (),
) -> MagicMock:
    membership = MagicMock()
    membership.id = membership_id
    scope = MagicMock()
    scope.membership = membership
    scope.scope_level = scope_level

    def _allows_object(
        obj: Any,
        *,
        campus_attr: str | None = "campus_id",
        department_attr: str | None = "department_id",
        owner_attrs: tuple[str, ...] = ("created_by_membership_id",),
    ) -> bool:
        if scope_level == ScopeLevel.TENANT:
            return True
        if scope_level == ScopeLevel.CAMPUS:
            cid = getattr(obj, campus_attr, None) if campus_attr else None
            return cid is not None and str(cid) in campus_ids
        if scope_level == ScopeLevel.DEPARTMENT:
            did = getattr(obj, department_attr, None) if department_attr else None
            return did is not None and str(did) in department_ids
        return any(getattr(obj, attr, None) == membership_id for attr in owner_attrs)

    scope.allows_object.side_effect = _allows_object
    return scope


def _fake_active_membership(
    *, tenant_id: uuid.UUID, membership_id: uuid.UUID | None = None
) -> MagicMock:
    m = MagicMock()
    m.id = membership_id or uuid.uuid4()
    m.tenant_id = tenant_id
    m.status = MembershipStatus.ACTIVE
    m.user = MagicMock(status="ACTIVE")
    return m


class _FakeQuotaProvider(CommercialQuotaProvider):
    def __init__(self, limit: int | None = 5) -> None:
        self.limit = limit
        self.calls: list[tuple[uuid.UUID, str]] = []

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
        del lock_for_update, verify_within_limit, allow_write_restricted
        self.calls.append((tenant_id, entitlement_key))
        counter = get_entitlement_usage_counter(entitlement_key)
        current_usage = counter(tenant_id=tenant_id) if counter is not None else 0
        if self.limit is not None and current_usage + requested_delta > self.limit:
            raise QuotaExceededError(
                f"Quota exceeded for {entitlement_key}: "
                f"{current_usage}+{requested_delta}>{self.limit}"
            )

    def get_subscription_state(
        self, *, tenant_id: uuid.UUID
    ) -> SubscriptionAccessState | None:
        del tenant_id
        return None


def test_researchops_migration_graph_15_tables_and_reversibility() -> None:
    """Verify M5.1 creates 14 new tables atop M4.1 safely without labops coupling."""
    loader = MigrationLoader(connection=None, load=False)
    loader.load_disk()
    loader.build_graph()
    assert loader.graph.leaf_nodes("researchops") == [
        ("researchops", "0006_researchops_m56_schema_and_constraints")
    ]

    m4_deps = set(
        loader.disk_migrations[
            ("researchops", "0004_researchops_m51_fks_rls_and_triggers")
        ].dependencies
    )
    assert m4_deps == {
        ("researchops", "0003_researchops_m51_core_tables"),
        ("organizations", "0002_hierarchy_constraints_and_rls"),
        ("documents", "0002_file_records_constraints_and_rls"),
        ("audit", "0002_audit_constraints_rls_and_triggers"),
    }

    created_tables: set[str] = set()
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
            assert op.reversible is True, f"Irreversible op in {mod_path}: {op}"
            if isinstance(op, migrations.RunSQL):
                assert op.reverse_sql is not None
            if isinstance(op, migrations.CreateModel):
                created_tables.add(str(op.options["db_table"]))

    assert created_tables == EXPECTED_RESEARCHOPS_TABLES
    assert len(created_tables) == 15


def test_researchops_0004_rls_fks_and_immutability_sql() -> None:
    """Verify M5.1 migration 0004 SQL enforces RLS, composite FKs & append-only."""
    fwd = _collect_sql(
        "apps.researchops.migrations.0004_researchops_m51_fks_rls_and_triggers",
        reverse=False,
    )
    rev = _collect_sql(
        "apps.researchops.migrations.0004_researchops_m51_fks_rls_and_triggers",
        reverse=True,
    )

    m51_new_tables = EXPECTED_RESEARCHOPS_TABLES - {"research_projects"}
    for tbl in m51_new_tables:
        assert f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;" in fwd
        assert f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY;" in fwd
        assert f"ALTER TABLE {tbl} NO FORCE ROW LEVEL SECURITY;" in rev
        assert f"ALTER TABLE {tbl} DISABLE ROW LEVEL SECURITY;" in rev

    for tbl in ("project_status_history", "funding_transactions"):
        assert f"REVOKE UPDATE, DELETE ON {tbl} FROM labops_app;" in fwd
        assert f"GRANT UPDATE, DELETE ON {tbl} TO labops_app;" in rev
        assert f"trg_{tbl}_immutable" in fwd
        assert f"DROP TRIGGER IF EXISTS trg_{tbl}_immutable ON {tbl};" in rev

    assert "ON DELETE SET NULL (milestone_id)" in fwd
    assert "ON DELETE SET NULL (membership_id)" in fwd
    assert "ON DELETE SET NULL (document_file_id)" in fwd
    assert "fk_project_documents_milestone" in fwd


def test_models_base_classes_constraints_and_clean_validation() -> None:
    """Verify DATA_DICTIONARY §5 base classes, string reprs, and model clean() rules."""
    assert issubclass(FacultyProfile, TenantScopedModel)
    assert issubclass(StudentProfile, TenantScopedModel)
    assert issubclass(ResearchProject, TenantScopedModel)
    assert issubclass(ResearchMilestone, TenantScopedModel)
    assert issubclass(ResearchFunding, TenantCreatedModel)
    assert issubclass(FundingTransaction, TenantCreatedModel)
    assert issubclass(Publication, TenantCreatedModel)
    assert issubclass(Patent, TenantCreatedModel)
    assert issubclass(InnovationProject, TenantCreatedModel)
    assert issubclass(PrototypeRecord, TenantCreatedModel)
    assert issubclass(ProjectDocument, TenantCreatedModel)
    for link_cls in (
        ResearchProjectMember,
        ProjectGuide,
        ProjectStatusHistory,
        PublicationAuthor,
    ):
        assert issubclass(link_cls, TenantBaseModel)
        assert not issubclass(link_cls, TenantCreatedModel)

    tid = uuid.uuid4()
    cid = uuid.uuid4()
    did = uuid.uuid4()
    mid = uuid.uuid4()
    pid = uuid.uuid4()

    fp = FacultyProfile(
        tenant_id=tid,
        membership_id=mid,
        campus_id=cid,
        department_id=did,
        research_areas=["AI", "VLSI"],
    )
    fp.clean()
    assert str(mid) in str(fp)
    fp.research_areas = "invalid"  # type: ignore[assignment]
    with pytest.raises(ValidationError):
        fp.clean()

    sp = StudentProfile(
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        roll_number="24CS001",
        full_name="Asha Rao",
        status=StudentProfileStatus.ACTIVE,
        current_semester=3,
    )
    sp.clean()
    assert "24CS001" in str(sp)
    for bad_sp in (
        StudentProfile(
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            roll_number=" ",
            full_name="X",
        ),
        StudentProfile(
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            roll_number="R1",
            full_name=" ",
        ),
        StudentProfile(
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            roll_number="R1",
            full_name="X",
            status="BAD",
        ),
        StudentProfile(
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            roll_number="R1",
            full_name="X",
            current_semester=0,
        ),
    ):
        with pytest.raises(ValidationError):
            bad_sp.clean()

    # Governance M5.1 non-leakage on StudentProfile (ADR-003 / GOV-024)
    student_fields = {f.name for f in StudentProfile._meta.fields}
    for forbidden in ("date_of_birth", "dob", "guardian_name", "password", "aadhaar"):
        assert forbidden not in student_fields

    # PSC-03..PSC-05 P1 exclusions absent from enums
    assert "BLOCKED" not in ResearchMilestoneStatus.values
    assert "DEPLOYED" not in PrototypeStatus.values

    rpm = ResearchProjectMember(
        tenant_id=tid,
        research_project_id=pid,
        membership_id=mid,
        member_role=ProjectMemberRole.PI,
    )
    rpm.clean()
    assert str(pid) in str(rpm)
    with pytest.raises(ValidationError):
        ResearchProjectMember(
            tenant_id=tid,
            research_project_id=pid,
            membership_id=mid,
            student_profile_id=uuid.uuid4(),
        ).clean()
    with pytest.raises(ValidationError):
        ResearchProjectMember(
            tenant_id=tid, research_project_id=pid, member_role="BAD"
        ).clean()

    pg = ProjectGuide(
        tenant_id=tid,
        research_project_id=pid,
        guide_membership_id=mid,
        assigned_by_membership_id=mid,
        guide_role=GuideRole.PRIMARY_GUIDE,
    )
    pg.clean()
    assert "PRIMARY_GUIDE" in str(pg)
    with pytest.raises(ValidationError):
        ProjectGuide(
            tenant_id=tid,
            research_project_id=pid,
            guide_membership_id=mid,
            assigned_by_membership_id=mid,
            guide_role="INVALID",
        ).clean()

    ms = ResearchMilestone(
        tenant_id=tid,
        research_project_id=pid,
        title="Literature Review",
        due_date=date(2027, 1, 15),
        status=ResearchMilestoneStatus.PENDING,
    )
    ms.clean()
    assert "Literature Review" in str(ms)
    with pytest.raises(ValidationError):
        ResearchMilestone(
            tenant_id=tid, research_project_id=pid, title=" ", due_date=date(2027, 1, 1)
        ).clean()
    with pytest.raises(ValidationError):
        ResearchMilestone(
            tenant_id=tid,
            research_project_id=pid,
            title="M",
            due_date=date(2027, 1, 1),
            status="BAD",
        ).clean()

    rf = ResearchFunding(
        tenant_id=tid,
        research_project_id=pid,
        funding_agency="DST India",
        source_type=FundingSourceType.GOVERNMENT_GRANT,
        allocated_amount_paise=100_000,
        currency="INR",
        status=ResearchFundingStatus.SANCTIONED,
    )
    rf.clean()
    assert "DST India" in str(rf)
    for bad_rf in (
        ResearchFunding(
            tenant_id=tid,
            research_project_id=pid,
            funding_agency=" ",
            source_type=FundingSourceType.GOVERNMENT_GRANT,
            allocated_amount_paise=10,
        ),
        ResearchFunding(
            tenant_id=tid,
            research_project_id=pid,
            funding_agency="A",
            source_type="BAD",
            allocated_amount_paise=10,
        ),
        ResearchFunding(
            tenant_id=tid,
            research_project_id=pid,
            funding_agency="A",
            source_type=FundingSourceType.GOVERNMENT_GRANT,
            allocated_amount_paise=10,
            status="BAD",
        ),
        ResearchFunding(
            tenant_id=tid,
            research_project_id=pid,
            funding_agency="A",
            source_type=FundingSourceType.GOVERNMENT_GRANT,
            allocated_amount_paise=-1,
        ),
        *(
            ResearchFunding(
                tenant_id=tid,
                research_project_id=pid,
                funding_agency="A",
                source_type=FundingSourceType.GOVERNMENT_GRANT,
                allocated_amount_paise=cast(Any, bad_amt),
            )
            for bad_amt in (
                True,
                False,
                1000.0,
                1000.75,
                "1000",
                Decimal("1000.50"),
            )
        ),
        ResearchFunding(
            tenant_id=tid,
            research_project_id=pid,
            funding_agency="A",
            source_type=FundingSourceType.GOVERNMENT_GRANT,
            allocated_amount_paise=10,
            currency="US",
        ),
    ):
        with pytest.raises(ValidationError):
            bad_rf.clean()

    pub = Publication(
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        title="Edge TinyML",
        publication_type=PublicationType.JOURNAL,
        venue_name="IEEE Access",
        publication_year=2026,
        verification_status=VerificationStatus.SUBMITTED,
        created_by_membership_id=mid,
    )
    pub.clean()
    assert "2026" in str(pub)
    for kwargs in (
        {"title": " "},
        {"venue_name": " "},
        {"publication_type": "BAD"},
        {"verification_status": "BAD"},
    ):
        bad_pub = Publication(
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            title="T",
            publication_type=PublicationType.JOURNAL,
            venue_name="V",
            publication_year=2026,
            created_by_membership_id=mid,
        )
        for k, v in kwargs.items():
            setattr(bad_pub, k, v)
        with pytest.raises(ValidationError):
            bad_pub.clean()

    pa = PublicationAuthor(
        tenant_id=tid, publication_id=uuid.uuid4(), membership_id=mid, author_order=1
    )
    pa.clean()
    assert "#1" in str(pa)
    for bad_pa in (
        PublicationAuthor(
            tenant_id=tid,
            publication_id=pid,
            membership_id=mid,
            student_profile_id=uuid.uuid4(),
            author_order=1,
        ),
        PublicationAuthor(tenant_id=tid, publication_id=pid, author_order=1),
        PublicationAuthor(
            tenant_id=tid, publication_id=pid, membership_id=mid, author_order=0
        ),
    ):
        with pytest.raises(ValidationError):
            bad_pa.clean()

    pat = Patent(
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        title="Quantum Sensor",
        application_number="IN20260001",
        jurisdiction="IN",
        filing_date=date(2026, 2, 1),
        grant_date=date(2026, 5, 1),
        status=PatentStatus.GRANTED,
        verification_status=VerificationStatus.VERIFIED,
    )
    pat.clean()
    assert "IN20260001" in str(pat)
    for bad_pat in (
        Patent(
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            title=" ",
            application_number="A1",
            filing_date=date(2026, 1, 1),
        ),
        Patent(
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            title="T",
            application_number=" ",
            filing_date=date(2026, 1, 1),
        ),
        Patent(
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            title="T",
            application_number="A1",
            jurisdiction=" ",
            filing_date=date(2026, 1, 1),
        ),
        Patent(
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            title="T",
            application_number="A1",
            status="BAD",
            filing_date=date(2026, 1, 1),
        ),
        Patent(
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            title="T",
            application_number="A1",
            verification_status="BAD",
            filing_date=date(2026, 1, 1),
        ),
        Patent(
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            title="T",
            application_number="A1",
            filing_date=date(2026, 5, 2),
            grant_date=date(2026, 5, 1),
        ),
    ):
        with pytest.raises(ValidationError):
            bad_pat.clean()

    inn = InnovationProject(
        tenant_id=tid,
        research_project_id=pid,
        trl_level=4,
        incubation_stage=IncubationStage.PROTOTYPING,
    )
    inn.clean()
    assert "TRL-4" in str(inn)
    with pytest.raises(ValidationError):
        InnovationProject(tenant_id=tid, research_project_id=pid, trl_level=10).clean()
    with pytest.raises(ValidationError):
        InnovationProject(
            tenant_id=tid, research_project_id=pid, incubation_stage="BAD"
        ).clean()

    proto = PrototypeRecord(
        tenant_id=tid,
        research_project_id=pid,
        name="Rover MK1",
        version_label="v1.0",
        status=PrototypeStatus.TESTED,
    )
    proto.clean()
    assert "Rover MK1" in str(proto)
    for bad_proto in (
        PrototypeRecord(tenant_id=tid, research_project_id=pid, name=" "),
        PrototypeRecord(
            tenant_id=tid, research_project_id=pid, name="R", version_label=" "
        ),
        PrototypeRecord(tenant_id=tid, research_project_id=pid, name="R", status="BAD"),
    ):
        with pytest.raises(ValidationError):
            bad_proto.clean()

    pdoc = ProjectDocument(
        tenant_id=tid,
        research_project_id=pid,
        file_record_id=uuid.uuid4(),
        document_type=ProjectDocumentType.ETHICS,
        title="IEC Approval",
    )
    pdoc.clean()
    assert "IEC Approval" in str(pdoc)
    with pytest.raises(ValidationError):
        ProjectDocument(
            tenant_id=tid,
            research_project_id=pid,
            file_record_id=uuid.uuid4(),
            title=" ",
        ).clean()
    with pytest.raises(ValidationError):
        ProjectDocument(
            tenant_id=tid,
            research_project_id=pid,
            file_record_id=uuid.uuid4(),
            title="Doc",
            document_type="BAD",
        ).clean()


def test_append_only_models_block_orm_updates_and_deletes() -> None:
    """Verify ProjectStatusHistory & FundingTransaction enforce append-only in ORM."""
    tid = uuid.uuid4()
    hist = ProjectStatusHistory(
        tenant_id=tid,
        research_project_id=uuid.uuid4(),
        from_status=ResearchProjectStatus.DRAFT,
        to_status=ResearchProjectStatus.PROPOSED,
        changed_by_membership_id=uuid.uuid4(),
    )
    hist.clean()
    assert "DRAFT -> PROPOSED" in str(hist)
    with pytest.raises(ValidationError):
        ProjectStatusHistory(
            tenant_id=tid,
            research_project_id=uuid.uuid4(),
            from_status="BAD",
            to_status=ResearchProjectStatus.PROPOSED,
            changed_by_membership_id=uuid.uuid4(),
        ).clean()
    with pytest.raises(ValidationError):
        ProjectStatusHistory(
            tenant_id=tid,
            research_project_id=uuid.uuid4(),
            to_status="BAD",
            changed_by_membership_id=uuid.uuid4(),
        ).clean()

    hist._state.adding = False
    with pytest.raises(AppendOnlyViolationError):
        hist.save()
    hist._state.adding = True
    with pytest.raises(AppendOnlyViolationError):
        hist.save(force_update=True)
    with pytest.raises(AppendOnlyViolationError):
        hist.delete()

    ftx = FundingTransaction(
        tenant_id=tid,
        research_funding_id=uuid.uuid4(),
        transaction_type=FundingTransactionType.DISBURSEMENT,
        budget_head="EQUIPMENT",
        amount_paise=50_000,
        transaction_date=date(2026, 12, 7),
        recorded_by_membership_id=uuid.uuid4(),
    )
    ftx.clean()
    assert "DISBURSEMENT" in str(ftx)
    for bad_ftx in (
        FundingTransaction(
            tenant_id=tid,
            research_funding_id=uuid.uuid4(),
            transaction_type="BAD",
            amount_paise=10,
            transaction_date=date(2026, 12, 7),
            recorded_by_membership_id=uuid.uuid4(),
        ),
        FundingTransaction(
            tenant_id=tid,
            research_funding_id=uuid.uuid4(),
            transaction_type=FundingTransactionType.DISBURSEMENT,
            budget_head=" ",
            amount_paise=10,
            transaction_date=date(2026, 12, 7),
            recorded_by_membership_id=uuid.uuid4(),
        ),
        FundingTransaction(
            tenant_id=tid,
            research_funding_id=uuid.uuid4(),
            transaction_type=FundingTransactionType.DISBURSEMENT,
            amount_paise=0,
            transaction_date=date(2026, 12, 7),
            recorded_by_membership_id=uuid.uuid4(),
        ),
        *(
            FundingTransaction(
                tenant_id=tid,
                research_funding_id=uuid.uuid4(),
                transaction_type=FundingTransactionType.DISBURSEMENT,
                amount_paise=cast(Any, bad_amt),
                transaction_date=date(2026, 12, 7),
                recorded_by_membership_id=uuid.uuid4(),
            )
            for bad_amt in (
                True,
                False,
                1000.0,
                1000.75,
                "1000",
                Decimal("1000.50"),
            )
        ),
    ):
        with pytest.raises(ValidationError):
            bad_ftx.clean()

    ftx._state.adding = False
    with pytest.raises(AppendOnlyViolationError):
        ftx.save()
    ftx._state.adding = True
    with pytest.raises(AppendOnlyViolationError):
        ftx.delete()


def test_app_config_startup_registrations_and_governance_boundaries() -> None:
    """Verify ResearchOpsConfig.ready() binds GOV-004 counters & doc authorizer."""
    app_cfg = apps.get_app_config("researchops")
    assert isinstance(app_cfg, ResearchOpsConfig)
    app_cfg.ready()
    # Calling ready() again stays idempotent without errors or lost bindings.
    app_cfg.ready()

    assert (
        get_entitlement_usage_counter(FACULTY_RESEARCH_QUOTA_KEY)
        is count_faculty_research_projects
    )
    assert (
        get_entitlement_usage_counter(STUDENT_PROJECT_QUOTA_KEY)
        is count_student_projects
    )
    assert (
        get_entitlement_usage_counter(INNOVATION_PROJECT_QUOTA_KEY)
        is count_innovation_projects
    )
    assert (
        get_module_document_authorizer(DocumentModule.RESEARCHOPS)
        is authorize_researchops_document_access
    )

    # GOV-015 & ResearchOps M5.1-M5.7 URL registrations
    assert settings.LABOPS_ENABLE_PROPOSED_RBAC_VIEW_PERMS is False
    url_patterns = [str(getattr(p, "pattern", p)) for p in root_urls.urlpatterns]
    assert "api/v1/researchops/" in url_patterns
    from apps.researchops import urls as researchops_urls

    ro_patterns = [str(p.pattern) for p in researchops_urls.urlpatterns]
    assert any("milestones" in pat for pat in ro_patterns)
    assert any("funding" in pat for pat in ro_patterns)
    assert any("publications" in pat for pat in ro_patterns)
    assert any("patents" in pat for pat in ro_patterns)
    assert any("innovation" in pat for pat in ro_patterns)
    assert any("prototypes" in pat for pat in ro_patterns)
    assert any("faculty-profiles" in pat for pat in ro_patterns)
    assert any("student-profiles" in pat for pat in ro_patterns)
    assert any("members" in pat for pat in ro_patterns)
    assert any("projects" in pat for pat in ro_patterns)
    assert any("dashboard" in pat for pat in ro_patterns)


def test_gov004_quota_guards_split_and_innovation_counter() -> None:
    """Verify GOV-004 FACULTY/STUDENT/INNOVATION split & status exemptions."""
    tid = uuid.uuid4()
    provider = _FakeQuotaProvider(limit=2)
    register_commercial_quota_provider(provider)

    for non_quota_st in (
        ResearchProjectStatus.DRAFT,
        ResearchProjectStatus.CANCELLED,
        ResearchProjectStatus.REJECTED,
    ):
        assert consumes_project_quota(non_quota_st) is False
    for quota_st in (
        ResearchProjectStatus.PROPOSED,
        ResearchProjectStatus.UNDER_REVIEW,
        ResearchProjectStatus.APPROVED,
        ResearchProjectStatus.IN_PROGRESS,
        ResearchProjectStatus.ON_HOLD,
        ResearchProjectStatus.COMPLETED,
    ):
        assert consumes_project_quota(quota_st) is True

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

    with pytest.raises(ValidationDomainError):
        resolve_project_entitlement_key("UNKNOWN")

    with pytest.raises(ValidationDomainError):
        count_faculty_research_projects(tid)
    with pytest.raises(ValidationDomainError):
        count_innovation_projects(tid)

    c1, c2, ctx = _offline_tenant(tid)
    with c1, c2, ctx:
        with patch("apps.researchops.quota_guards.ResearchProject") as mock_rp:
            rp_flt = mock_rp.objects.for_tenant.return_value.filter.return_value
            rp_cnt = rp_flt.exclude.return_value.count
            rp_cnt.return_value = 2
            assert count_faculty_research_projects(tid) == 2
            assert count_student_projects(tid) == 2
            assert count_innovation_projects(tid) == 2

        # DRAFT/CANCELLED/REJECTED or 0 delta bypass quota across all 3 types
        for pt in (
            ResearchProjectType.FACULTY_RESEARCH,
            ResearchProjectType.STUDENT_PROJECT,
            ResearchProjectType.INNOVATION,
        ):
            for non_quota_st in (
                ResearchProjectStatus.DRAFT,
                ResearchProjectStatus.CANCELLED,
                ResearchProjectStatus.REJECTED,
            ):
                assert (
                    assert_research_project_quota(
                        tenant_id=tid,
                        project_type=pt,
                        target_status=non_quota_st,
                    )
                    is None
                )
        assert (
            assert_research_project_quota(
                tenant_id=tid,
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                target_status=ResearchProjectStatus.PROPOSED,
                requested_delta=0,
            )
            is None
        )

        # Validation failures
        for pt, st, d in (
            ("BAD", ResearchProjectStatus.PROPOSED, 1),
            (ResearchProjectType.FACULTY_RESEARCH, "BAD", 1),
            (ResearchProjectType.FACULTY_RESEARCH, ResearchProjectStatus.PROPOSED, -1),
        ):
            with pytest.raises(ValidationDomainError):
                assert_research_project_quota(
                    tenant_id=tid,
                    project_type=pt,
                    target_status=st,
                    requested_delta=d,
                )

        # Registered counters used in assertions + quota enforcement over limit
        app_cfg = apps.get_app_config("researchops")
        assert isinstance(app_cfg, ResearchOpsConfig)
        app_cfg.ready()
        with patch("apps.researchops.quota_guards.ResearchProject") as mock_rp:
            rp_flt = mock_rp.objects.for_tenant.return_value.filter.return_value
            rp_count = rp_flt.exclude.return_value.count
            rp_count.return_value = 1
            used_faculty = assert_research_project_quota(
                tenant_id=tid,
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                target_status=ResearchProjectStatus.PROPOSED,
            )
            used_student = assert_research_project_quota(
                tenant_id=tid,
                project_type=ResearchProjectType.STUDENT_PROJECT,
                target_status=ResearchProjectStatus.APPROVED,
            )
            used_innovation = assert_research_project_quota(
                tenant_id=tid,
                project_type=ResearchProjectType.INNOVATION,
                target_status=ResearchProjectStatus.PROPOSED,
            )
            # COMPLETED consumes quota under G4-Q2 across all 3 types
            assert (
                assert_research_project_quota(
                    tenant_id=tid,
                    project_type=ResearchProjectType.INNOVATION,
                    target_status=ResearchProjectStatus.COMPLETED,
                )
                == INNOVATION_PROJECT_QUOTA_KEY
            )
            rp_count.return_value = 2
            with pytest.raises(QuotaExceededError):
                assert_research_project_quota(
                    tenant_id=tid,
                    project_type=ResearchProjectType.FACULTY_RESEARCH,
                    target_status=ResearchProjectStatus.PROPOSED,
                )
            with pytest.raises(QuotaExceededError):
                assert_research_project_quota(
                    tenant_id=tid,
                    project_type=ResearchProjectType.INNOVATION,
                    target_status=ResearchProjectStatus.PROPOSED,
                )
        assert used_faculty == FACULTY_RESEARCH_QUOTA_KEY
        assert used_student == STUDENT_PROJECT_QUOTA_KEY
        assert used_innovation == INNOVATION_PROJECT_QUOTA_KEY
        assert (tid, FACULTY_RESEARCH_QUOTA_KEY) in provider.calls
        assert (tid, STUDENT_PROJECT_QUOTA_KEY) in provider.calls
        assert (tid, INNOVATION_PROJECT_QUOTA_KEY) in provider.calls


def test_access_and_scope_contracts_unit() -> None:
    """Verify tenant matching, scope resolution, participant checks & recipients."""
    tid = uuid.uuid4()
    other_tid = uuid.uuid4()
    cid = uuid.uuid4()
    did = uuid.uuid4()
    mid = uuid.uuid4()
    other_mid = uuid.uuid4()

    with pytest.raises(TenantContextMissingError):
        require_matching_tenant(tid)

    c1, c2, ctx = _offline_tenant(tid)
    with c1, c2, ctx:
        assert require_matching_tenant(tid) == tid
        with pytest.raises(TenantContextMissingError):
            require_matching_tenant(other_tid)

        now = timezone.now()
        assert_expected_updated_at(actual=now, expected=now)
        with pytest.raises(LabOpsAPIError) as conflict:
            assert_expected_updated_at(
                actual=now,
                expected=datetime(2025, 1, 1, tzinfo=now.tzinfo),
            )
        assert conflict.value.status_code == 409

        project = ResearchProject(
            id=uuid.uuid4(),
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            project_code="RP-01",
            title="AI Security",
            project_type=ResearchProjectType.FACULTY_RESEARCH,
            principal_investigator_id=other_mid,
            created_by_membership_id=other_mid,
        )

        # Department scope & OWNED_ONLY participant fallback
        dept_scope = _fake_scope(
            membership_id=mid,
            scope_level=ScopeLevel.DEPARTMENT,
            department_ids=(str(did),),
        )
        assert (
            project_allowed_in_scope(tenant_id=tid, project=project, scope=dept_scope)
            is True
        )

        owned_scope = _fake_scope(membership_id=mid, scope_level=ScopeLevel.OWNED_ONLY)
        with (
            patch("apps.researchops.services.access.ResearchProjectMember") as mock_rpm,
            patch("apps.researchops.services.access.ProjectGuide") as mock_pg,
        ):
            rpm_exists = mock_rpm.objects.for_tenant.return_value.filter.return_value
            pg_exists = mock_pg.objects.for_tenant.return_value.filter.return_value
            rpm_exists.exists.return_value = False
            pg_exists.exists.return_value = True
            assert is_active_project_participant(
                tenant_id=tid, project_id=project.id, membership_id=mid
            )
            assert project_allowed_in_scope(
                tenant_id=tid, project=project, scope=owned_scope
            )
            pg_exists.exists.return_value = False
            assert (
                project_allowed_in_scope(
                    tenant_id=tid, project=project, scope=owned_scope
                )
                is False
            )
            assert (
                project_allowed_in_scope(
                    tenant_id=tid,
                    project=project,
                    scope=owned_scope,
                    allow_team_member=False,
                )
                is False
            )

        with pytest.raises(PermissionDeniedDomainError):
            get_project_for_scope(tenant_id=tid, project_id=project.id, scope=None)
        with patch("apps.researchops.services.access.ResearchProject") as mock_rp:
            rp_q = (
                mock_rp.objects.for_tenant.return_value.select_for_update.return_value
            )
            rp_q.filter.return_value.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                get_project_for_scope(
                    tenant_id=tid,
                    project_id=project.id,
                    scope=dept_scope,
                    lock_for_update=True,
                )

        with patch("apps.researchops.services.access.Membership") as mock_mem:
            mem_flt = mock_mem.objects.select_related.return_value.filter.return_value
            mem_flt.select_for_update.return_value.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                require_active_membership(
                    tenant_id=tid, membership_id=mid, lock_for_update=True
                )
            suspended = _fake_active_membership(tenant_id=tid, membership_id=mid)
            suspended.status = MembershipStatus.SUSPENDED
            mem_flt.first.return_value = suspended
            with pytest.raises(ValidationDomainError):
                require_active_membership(tenant_id=tid, membership_id=mid)
            inactive_user = _fake_active_membership(tenant_id=tid, membership_id=mid)
            inactive_user.user.status = "LOCKED"
            mem_flt.first.return_value = inactive_user
            with pytest.raises(ValidationDomainError):
                require_active_membership(tenant_id=tid, membership_id=mid)

        with patch("apps.researchops.services.access.StudentProfile") as mock_sp:
            sp_q = mock_sp.objects.for_tenant.return_value
            sp_f = sp_q.select_for_update.return_value.filter.return_value
            sp_f.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                require_student_profile(
                    tenant_id=tid, student_profile_id=uuid.uuid4(), lock_for_update=True
                )
            grad = StudentProfile(
                tenant_id=tid,
                campus_id=cid,
                department_id=did,
                roll_number="21EC01",
                full_name="Grad",
                status=StudentProfileStatus.GRADUATED,
            )
            sp_q.filter.return_value.first.return_value = grad
            with pytest.raises(ValidationDomainError):
                require_student_profile(tenant_id=tid, student_profile_id=grad.id)

        with (
            patch("apps.researchops.services.access.ResearchProjectMember") as mock_rpm,
            patch("apps.researchops.services.access.ProjectGuide") as mock_pg,
            patch("apps.researchops.services.access.Membership") as mock_mem,
        ):
            rpm_f = mock_rpm.objects.for_tenant.return_value.filter.return_value
            rpm_f.values_list.return_value = [mid]
            pg_f = mock_pg.objects.for_tenant.return_value.filter.return_value
            pg_f.values_list.return_value = [other_mid]
            mock_mem.objects.filter.return_value.values_list.return_value = [
                other_mid,
                mid,
            ]
            recips = resolve_project_notification_recipients(
                tenant_id=tid,
                project=project,
                extra_membership_ids=(mid,),
            )
            assert set(recips) == {mid, other_mid}
            project_no_pi = ResearchProject(
                id=uuid.uuid4(),
                tenant_id=tid,
                campus_id=cid,
                department_id=did,
                project_code="RP-02",
                title="Empty",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                created_by_membership_id=mid,
            )
            assert (
                resolve_project_notification_recipients(
                    tenant_id=tid,
                    project=project_no_pi,
                    include_active_team=False,
                    include_active_guides=False,
                )
                == []
            )


def test_project_status_transition_contract_unit() -> None:
    """Verify state DAG, approve RBAC split, quota on Draft->Proposed & history."""
    assert (
        ResearchProjectStatus.APPROVED
        in ALLOWED_PROJECT_STATUS_TRANSITIONS[ResearchProjectStatus.PROPOSED]
    )
    assert (
        ALLOWED_PROJECT_STATUS_TRANSITIONS[ResearchProjectStatus.COMPLETED]
        == frozenset()
    )

    tid = uuid.uuid4()
    uid = uuid.uuid4()
    mid = uuid.uuid4()
    cid = uuid.uuid4()
    did = uuid.uuid4()
    scope = _fake_scope(membership_id=mid)
    provider = _FakeQuotaProvider(limit=3)
    register_commercial_quota_provider(provider)

    c1, c2, ctx = _offline_tenant(tid)
    with c1, c2, ctx:
        with patch(
            "apps.researchops.services.projects.ProjectStatusHistory"
        ) as mock_psh:
            proj = ResearchProject(
                id=uuid.uuid4(),
                tenant_id=tid,
                campus_id=cid,
                department_id=did,
                project_code="RP-101",
                title="Robotics",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=mid,
                created_by_membership_id=mid,
                status=ResearchProjectStatus.DRAFT,
            )
            append_initial_project_history(
                tenant_id=tid, project=proj, actor_membership_id=mid
            )
            mock_psh.objects.create.assert_called_once()

        # Invalid status string & RBAC gates
        with pytest.raises(ValidationDomainError):
            transition_research_project_status(
                tenant_id=tid,
                project_id=proj.id,
                to_status="BAD",
                scope=scope,
                caller_permissions={"researchops.projects.approve"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(PermissionDeniedDomainError):
            transition_research_project_status(
                tenant_id=tid,
                project_id=proj.id,
                to_status=ResearchProjectStatus.APPROVED,
                scope=scope,
                caller_permissions={"researchops.projects.update"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(PermissionDeniedDomainError):
            transition_research_project_status(
                tenant_id=tid,
                project_id=proj.id,
                to_status=ResearchProjectStatus.PROPOSED,
                scope=scope,
                caller_permissions={"researchops.projects.view"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        proj.status = ResearchProjectStatus.DRAFT
        proj.updated_at = timezone.now()
        proj.save = MagicMock()  # type: ignore[method-assign]
        actor = _fake_active_membership(tenant_id=tid, membership_id=mid)

        with (
            patch(
                "apps.researchops.services.projects.transaction.atomic",
            ),
            patch(
                "apps.researchops.services.projects.require_active_membership",
                return_value=actor,
            ),
            patch(
                "apps.researchops.services.projects.get_project_for_scope",
                return_value=proj,
            ),
            patch(
                "apps.researchops.services.projects.assert_research_project_quota",
                return_value=FACULTY_RESEARCH_QUOTA_KEY,
            ) as mock_quota,
            patch(
                "apps.researchops.services.projects.ProjectStatusHistory"
            ) as mock_psh,
            patch("apps.researchops.services.projects.AuditService") as mock_audit,
            patch("apps.researchops.services.projects.OutboxService") as mock_outbox,
            patch(
                "apps.researchops.services.projects.resolve_project_notification_recipients",
                return_value=[mid],
            ),
        ):
            mock_psh.objects.create.return_value = MagicMock(id=uuid.uuid4())
            res = transition_research_project_status(
                tenant_id=tid,
                project_id=proj.id,
                to_status=ResearchProjectStatus.PROPOSED,
                remarks="Ready for review",
                scope=scope,
                caller_permissions={"researchops.projects.update"},
                actor_user_id=uid,
                actor_membership_id=mid,
                expected_updated_at=proj.updated_at,
            )
            assert res.project.status == ResearchProjectStatus.PROPOSED
            mock_quota.assert_called_once()
            mock_audit.log_tenant_event.assert_called_once()
            mock_outbox.publish.assert_called_once()
            assert (
                mock_outbox.publish.call_args.kwargs["event_type"]
                == "researchops.project.status_changed"
            )

            # Invalid transition check
            with pytest.raises(InvalidStateTransitionError):
                transition_research_project_status(
                    tenant_id=tid,
                    project_id=proj.id,
                    to_status=ResearchProjectStatus.COMPLETED,
                    scope=scope,
                    caller_permissions={"researchops.projects.approve"},
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            # COMPLETED sets actual_end_date and does not re-consume quota
            mock_quota.reset_mock()
            proj.status = ResearchProjectStatus.IN_PROGRESS
            res2 = transition_research_project_status(
                tenant_id=tid,
                project_id=proj.id,
                to_status=ResearchProjectStatus.COMPLETED,
                scope=scope,
                caller_permissions={"researchops.projects.update"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert res2.project.status == ResearchProjectStatus.COMPLETED
            assert res2.project.actual_end_date is not None
            mock_quota.assert_not_called()


def test_teams_and_guide_contracts_unit() -> None:
    """Verify XOR team membership, reactivation, and atomic PRIMARY_GUIDE swap."""
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    actor_mid = uuid.uuid4()
    staff_mid = uuid.uuid4()
    guide_new_mid = uuid.uuid4()
    student_id = uuid.uuid4()
    cid = uuid.uuid4()
    did = uuid.uuid4()
    scope = _fake_scope(membership_id=actor_mid)
    register_commercial_quota_provider(_FakeQuotaProvider(limit=5))

    c1, c2, ctx = _offline_tenant(tid)
    with c1, c2, ctx:
        proj = ResearchProject(
            id=uuid.uuid4(),
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            project_code="RP-202",
            title="Smart Grid",
            project_type=ResearchProjectType.STUDENT_PROJECT,
            principal_investigator_id=actor_mid,
            created_by_membership_id=actor_mid,
        )
        # XOR validation
        for m_id, s_id in (
            (None, None),
            (staff_mid, student_id),
        ):
            with pytest.raises(ValidationDomainError):
                add_project_member(
                    tenant_id=tid,
                    project_id=proj.id,
                    membership_id=m_id,
                    student_profile_id=s_id,
                    scope=scope,
                    caller_permissions={"researchops.projects.update"},
                    actor_user_id=uid,
                    actor_membership_id=actor_mid,
                )
        with pytest.raises(ValidationDomainError):
            add_project_member(
                tenant_id=tid,
                project_id=proj.id,
                membership_id=staff_mid,
                member_role="BAD",
                scope=scope,
                caller_permissions={"researchops.projects.update"},
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )

        with (
            patch("apps.researchops.services.teams.transaction.atomic"),
            patch(
                "apps.researchops.services.teams.require_active_membership",
                return_value=_fake_active_membership(tenant_id=tid),
            ),
            patch(
                "apps.researchops.services.teams.require_student_profile",
                return_value=MagicMock(id=student_id),
            ),
            patch(
                "apps.researchops.services.teams.get_project_for_scope",
                return_value=proj,
            ),
            patch("apps.researchops.services.teams.ResearchProjectMember") as mock_rpm,
            patch("apps.researchops.services.teams.AuditService") as mock_audit,
            patch("apps.researchops.services.teams.OutboxService") as mock_outbox,
        ):
            # Reactivate previously deactivated student
            inactive_row = ResearchProjectMember(
                id=uuid.uuid4(),
                tenant_id=tid,
                research_project_id=proj.id,
                student_profile_id=student_id,
                member_role=ProjectMemberRole.TEAM_MEMBER,
                is_active=False,
            )
            inactive_row.save = MagicMock()  # type: ignore[method-assign]
            rpm_locked = (
                mock_rpm.objects.for_tenant.return_value.select_for_update.return_value
            )
            rpm_locked.filter.return_value.first.return_value = inactive_row
            reactivated = add_project_member(
                tenant_id=tid,
                project_id=proj.id,
                student_profile_id=student_id,
                member_role=ProjectMemberRole.STUDENT_LEAD,
                scope=scope,
                caller_permissions={"researchops.projects.update"},
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )
            assert reactivated.is_active is True
            assert reactivated.member_role == ProjectMemberRole.STUDENT_LEAD
            mock_outbox.publish.assert_not_called()

            # Duplicate active blocked
            with pytest.raises(DuplicateResourceError):
                add_project_member(
                    tenant_id=tid,
                    project_id=proj.id,
                    student_profile_id=student_id,
                    member_role=ProjectMemberRole.STUDENT_LEAD,
                    scope=scope,
                    caller_permissions={"researchops.projects.update"},
                    actor_user_id=uid,
                    actor_membership_id=actor_mid,
                )

            # Deactivate checks
            deactivate_project_member(
                tenant_id=tid,
                project_id=proj.id,
                member_row_id=inactive_row.id,
                scope=scope,
                caller_permissions={"researchops.projects.update"},
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )
            assert inactive_row.is_active is False
            with pytest.raises(InvalidStateTransitionError):
                deactivate_project_member(
                    tenant_id=tid,
                    project_id=proj.id,
                    member_row_id=inactive_row.id,
                    scope=scope,
                    caller_permissions={"researchops.projects.update"},
                    actor_user_id=uid,
                    actor_membership_id=actor_mid,
                )

            # Add new staff member publishes outbox notice & catches IntegrityError
            rpm_locked.filter.return_value.first.return_value = None
            created_staff = MagicMock(
                id=uuid.uuid4(),
                membership_id=staff_mid,
                joined_at=date(2026, 12, 7),
            )
            mock_rpm.objects.create.return_value = created_staff
            add_project_member(
                tenant_id=tid,
                project_id=proj.id,
                membership_id=staff_mid,
                member_role=ProjectMemberRole.CO_PI,
                scope=scope,
                caller_permissions={"researchops.projects.create"},
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )
            mock_outbox.publish.assert_called_once()
            assert (
                mock_outbox.publish.call_args.kwargs["event_type"]
                == "researchops.project.assigned"
            )
            mock_rpm.objects.create.side_effect = IntegrityError("dup")
            with pytest.raises(DuplicateResourceError):
                add_project_member(
                    tenant_id=tid,
                    project_id=proj.id,
                    membership_id=staff_mid,
                    member_role=ProjectMemberRole.CO_PI,
                    scope=scope,
                    caller_permissions={"researchops.projects.create"},
                    actor_user_id=uid,
                    actor_membership_id=actor_mid,
                )

        # Guide assignment requires approve permission & swaps PRIMARY_GUIDE
        with pytest.raises(PermissionDeniedDomainError):
            assign_project_guide(
                tenant_id=tid,
                project_id=proj.id,
                guide_membership_id=guide_new_mid,
                scope=scope,
                caller_permissions={"researchops.projects.update"},
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )
        with pytest.raises(ValidationDomainError):
            assign_project_guide(
                tenant_id=tid,
                project_id=proj.id,
                guide_membership_id=guide_new_mid,
                guide_role="BAD",
                scope=scope,
                caller_permissions={"researchops.projects.approve"},
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )

        old_primary = ProjectGuide(
            id=uuid.uuid4(),
            tenant_id=tid,
            research_project_id=proj.id,
            guide_membership_id=staff_mid,
            guide_role=GuideRole.PRIMARY_GUIDE,
            assigned_by_membership_id=actor_mid,
            is_active=True,
        )
        old_primary.save = MagicMock()  # type: ignore[method-assign]
        existing_co = ProjectGuide(
            id=uuid.uuid4(),
            tenant_id=tid,
            research_project_id=proj.id,
            guide_membership_id=guide_new_mid,
            guide_role=GuideRole.CO_GUIDE,
            assigned_by_membership_id=actor_mid,
            is_active=True,
        )
        existing_co.save = MagicMock()  # type: ignore[method-assign]

        valid_profile = FacultyProfile(
            id=uuid.uuid4(),
            tenant_id=tid,
            membership_id=guide_new_mid,
            campus_id=cid,
            department_id=did,
        )
        with (
            patch("apps.researchops.services.teams.transaction.atomic"),
            patch(
                "apps.researchops.services.teams.require_active_membership",
                side_effect=[
                    _fake_active_membership(tenant_id=tid, membership_id=actor_mid),
                    _fake_active_membership(tenant_id=tid, membership_id=guide_new_mid),
                    _fake_active_membership(tenant_id=tid, membership_id=actor_mid),
                    _fake_active_membership(tenant_id=tid, membership_id=actor_mid),
                ],
            ),
            patch("apps.researchops.services.teams.MembershipRole") as mock_mr,
            patch("apps.researchops.services.teams.Role") as mock_role,
            patch("apps.researchops.services.teams.FacultyProfile") as mock_fp,
            patch(
                "apps.researchops.services.teams.get_project_for_scope",
                return_value=proj,
            ),
            patch("apps.researchops.services.teams.ProjectGuide") as mock_pg,
            patch("apps.researchops.services.teams.AuditService") as mock_audit,
            patch("apps.researchops.services.teams.OutboxService") as mock_outbox,
        ):
            mock_mr.objects.filter.return_value.values_list.return_value = [
                uuid.uuid4()
            ]
            mock_role.objects.filter.return_value.exists.return_value = True
            mock_fp.objects.for_tenant.return_value.filter.return_value.select_for_update.return_value.only.return_value.first.return_value = valid_profile  # noqa: E501
            pg_qs = MagicMock()
            pg_qs.__iter__.return_value = iter([old_primary, existing_co])
            pg_qs.first.return_value = existing_co
            pg_locked = (
                mock_pg.objects.for_tenant.return_value.select_for_update.return_value
            )
            pg_locked.filter.return_value = pg_qs
            promoted = assign_project_guide(
                tenant_id=tid,
                project_id=proj.id,
                guide_membership_id=guide_new_mid,
                guide_role=GuideRole.PRIMARY_GUIDE,
                scope=scope,
                caller_permissions={"researchops.projects.approve"},
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )
            assert old_primary.is_active is False
            assert promoted.guide_role == GuideRole.PRIMARY_GUIDE
            assert promoted.is_active is True
            mock_audit.log_tenant_event.assert_called_once()
            assert (
                mock_outbox.publish.call_args.kwargs["event_type"]
                == "researchops.project.guide_assigned"
            )

            deactivated_guide = deactivate_project_guide(
                tenant_id=tid,
                project_id=proj.id,
                guide_row_id=existing_co.id,
                scope=scope,
                caller_permissions={"researchops.projects.approve"},
                actor_user_id=uid,
                actor_membership_id=actor_mid,
            )
            assert deactivated_guide.is_active is False
            with pytest.raises(InvalidStateTransitionError):
                deactivate_project_guide(
                    tenant_id=tid,
                    project_id=proj.id,
                    guide_row_id=existing_co.id,
                    scope=scope,
                    caller_permissions={"researchops.projects.approve"},
                    actor_user_id=uid,
                    actor_membership_id=actor_mid,
                )


def test_funding_ledger_and_balance_summary_unit() -> None:
    """Verify integer-paise grant math, locks, overdraft blocks & state updates."""
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    mid = uuid.uuid4()
    cid = uuid.uuid4()
    did = uuid.uuid4()
    scope = _fake_scope(membership_id=mid)
    register_commercial_quota_provider(_FakeQuotaProvider(limit=5))

    c1, c2, ctx = _offline_tenant(tid)
    with c1, c2, ctx:
        proj = ResearchProject(
            id=uuid.uuid4(),
            tenant_id=tid,
            campus_id=cid,
            department_id=did,
            project_code="RP-303",
            title="Solar Cell",
            project_type=ResearchProjectType.FACULTY_RESEARCH,
            principal_investigator_id=mid,
            created_by_membership_id=mid,
        )
        grant = ResearchFunding(
            id=uuid.uuid4(),
            tenant_id=tid,
            research_project_id=proj.id,
            funding_agency="SERB",
            source_type=FundingSourceType.GOVERNMENT_GRANT,
            allocated_amount_paise=100_000,
            status=ResearchFundingStatus.SANCTIONED,
        )
        grant.save = MagicMock()  # type: ignore[method-assign]

        # Grant creation validation
        for bad_kwargs in (
            {"funding_agency": " "},
            {"source_type": "BAD"},
            {"status": "BAD"},
            {"allocated_amount_paise": -5},
            {"currency": "IN1"},
        ):
            params: dict[str, Any] = {
                "funding_agency": "SERB",
                "source_type": FundingSourceType.GOVERNMENT_GRANT,
                "allocated_amount_paise": 100_000,
                "currency": "INR",
                "status": ResearchFundingStatus.SANCTIONED,
            }
            params.update(bad_kwargs)
            with pytest.raises(ValidationDomainError):
                create_research_funding(
                    tenant_id=tid,
                    project_id=proj.id,
                    scope=scope,
                    caller_permissions={"researchops.funding.manage"},
                    actor_user_id=uid,
                    actor_membership_id=mid,
                    **params,
                )

        with (
            patch("apps.researchops.services.funding.transaction.atomic"),
            patch(
                "apps.researchops.services.funding.require_active_membership",
                return_value=_fake_active_membership(tenant_id=tid, membership_id=mid),
            ),
            patch(
                "apps.researchops.services.funding.get_project_for_scope",
                return_value=proj,
            ),
            patch("apps.researchops.services.funding.ResearchFunding") as mock_rf,
            patch("apps.researchops.services.funding.AuditService") as mock_audit,
        ):
            mock_rf.objects.create.return_value = grant
            created = create_research_funding(
                tenant_id=tid,
                project_id=proj.id,
                funding_agency="SERB",
                source_type=FundingSourceType.GOVERNMENT_GRANT,
                allocated_amount_paise=100_000,
                scope=scope,
                caller_permissions={"researchops.funding.manage"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert created.allocated_amount_paise == 100_000
            mock_audit.log_tenant_event.assert_called_once()

        # Arithmetic verification: 60k disbursed, 10k refunded -> 50k net; 20k spent
        with patch("apps.researchops.services.funding.FundingTransaction") as mock_ft:
            ft_agg = mock_ft.objects.for_tenant.return_value.filter.return_value
            ft_agg.aggregate.return_value = {
                "disbursements": 60_000,
                "refunds": 10_000,
                "expenditures": 20_000,
            }
            bal = compute_funding_balance_summary(tenant_id=tid, funding=grant)
            assert bal.disbursed_paise == 50_000
            assert bal.spent_paise == 20_000
            assert bal.remaining_allocated_paise == 80_000
            assert bal.cash_in_hand_paise == 30_000

        # Transaction validations & status transitions
        with pytest.raises(ValidationDomainError):
            record_funding_transaction(
                tenant_id=tid,
                funding_id=grant.id,
                transaction_type=FundingTransactionType.EXPENDITURE,
                amount_paise=0,
                transaction_date=date(2026, 12, 7),
                scope=scope,
                caller_permissions={"researchops.funding.manage"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        with (
            patch("apps.researchops.services.funding.transaction.atomic"),
            patch(
                "apps.researchops.services.funding.require_active_membership",
                return_value=_fake_active_membership(tenant_id=tid, membership_id=mid),
            ),
            patch(
                "apps.researchops.services.funding.get_project_for_scope",
                return_value=proj,
            ),
            patch("apps.researchops.services.funding.ResearchFunding") as mock_rf,
            patch("apps.researchops.services.funding.FundingTransaction") as mock_ft,
            patch("apps.researchops.services.funding.AuditService") as mock_audit,
        ):
            rf_q = mock_rf.objects.for_tenant.return_value
            rf_lock = rf_q.select_for_update.return_value.filter.return_value
            rf_lock.first.return_value = grant
            rf_q.filter.return_value.first.return_value = grant
            ft_agg = mock_ft.objects.for_tenant.return_value.filter.return_value
            ft_agg.aggregate.side_effect = [
                {"disbursements": 40_000, "refunds": 0, "expenditures": 20_000},
                {"disbursements": 40_000, "refunds": 0, "expenditures": 20_000},
                {"disbursements": 40_000, "refunds": 0, "expenditures": 100_000},
            ]
            # Read balance summary check
            read_bal = get_funding_balance_summary(
                tenant_id=tid,
                funding_id=grant.id,
                scope=scope,
                caller_permissions={"researchops.projects.view"},
            )
            assert read_bal.cash_in_hand_paise == 20_000

            # Refund exceeding cash_in_hand rejected
            with pytest.raises(ValidationDomainError):
                record_funding_transaction(
                    tenant_id=tid,
                    funding_id=grant.id,
                    transaction_type=FundingTransactionType.REFUND,
                    amount_paise=25_000,
                    transaction_date=date(2026, 12, 7),
                    scope=scope,
                    caller_permissions={"researchops.funding.manage"},
                    actor_user_id=uid,
                    actor_membership_id=mid,
                )

            # Reset aggregate side_effect for successful EXPENDITURE -> EXHAUSTED
            ft_agg.aggregate.side_effect = [
                {"disbursements": 100_000, "refunds": 0, "expenditures": 20_000},
                {"disbursements": 100_000, "refunds": 0, "expenditures": 100_000},
            ]
            mock_ft.objects.create.return_value = MagicMock(
                id=uuid.uuid4(),
                transaction_type=FundingTransactionType.EXPENDITURE,
                budget_head="CONSUMABLES",
                amount_paise=80_000,
            )
            tx_res = record_funding_transaction(
                tenant_id=tid,
                funding_id=grant.id,
                transaction_type=FundingTransactionType.EXPENDITURE,
                budget_head="CONSUMABLES",
                amount_paise=80_000,
                transaction_date=date(2026, 12, 7),
                scope=scope,
                caller_permissions={"researchops.funding.manage"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )
            assert tx_res.funding.status == ResearchFundingStatus.EXHAUSTED
            assert tx_res.balance.remaining_allocated_paise == 0
            mock_audit.log_tenant_event.assert_called_once()


def test_documents_authorizer_and_file_linking_unit() -> None:
    """Verify RESEARCHOPS FileRecord authorizer & linking status/module checks."""
    tid = uuid.uuid4()
    mid = uuid.uuid4()
    other_mid = uuid.uuid4()
    fid = uuid.uuid4()
    scope_dept = _fake_scope(membership_id=mid, scope_level=ScopeLevel.DEPARTMENT)
    scope_tenant = _fake_scope(membership_id=mid, scope_level=ScopeLevel.TENANT)

    c1, c2, ctx = _offline_tenant(tid)
    with c1, c2, ctx:
        with patch("apps.researchops.services.documents.FileRecord") as mock_fr:
            fr_first = mock_fr.objects.for_tenant.return_value.filter.return_value
            fr_first.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                validate_researchops_file_for_linking(tenant_id=tid, file_record_id=fid)

            wrong_mod = MagicMock(
                id=fid,
                module=DocumentModule.LABOPS,
                upload_status=FileUploadStatus.AVAILABLE,
            )
            fr_first.first.return_value = wrong_mod
            with pytest.raises(ValidationDomainError):
                validate_researchops_file_for_linking(tenant_id=tid, file_record_id=fid)

            pending = MagicMock(
                id=fid,
                module=DocumentModule.RESEARCHOPS,
                upload_status=FileUploadStatus.PENDING_UPLOAD,
            )
            fr_first.first.return_value = pending
            with pytest.raises(ValidationDomainError):
                validate_researchops_file_for_linking(tenant_id=tid, file_record_id=fid)

            valid = MagicMock(
                id=fid,
                module=DocumentModule.RESEARCHOPS,
                upload_status=FileUploadStatus.AVAILABLE,
            )
            fr_first.first.return_value = valid
            assert (
                validate_researchops_file_for_linking(tenant_id=tid, file_record_id=fid)
                is valid
            )

        # Authorizer write RBAC checks
        with pytest.raises(PermissionDeniedDomainError):
            authorize_researchops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.RESEARCHOPS,
                    caller_membership_id=mid,
                    caller_scope=None,
                    write=True,
                    resource_type="patent",
                    caller_permissions=frozenset({"researchops.patents.manage"}),
                )
            )
        with pytest.raises(PermissionDeniedDomainError):
            authorize_researchops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.RESEARCHOPS,
                    caller_membership_id=mid,
                    caller_scope=scope_tenant,
                    write=True,
                    resource_type="patent",
                    caller_permissions=frozenset({"researchops.projects.update"}),
                )
            )

        # Unlinked download denied for non-uploader outside TENANT scope
        unlinked_rec = MagicMock(
            id=fid,
            uploaded_by_membership_id=other_mid,
            s3_key=f"tenants/{tid}/researchops/patent/{fid}_doc.pdf",
        )
        with (
            patch("apps.researchops.services.documents.ProjectDocument") as m_pd,
            patch("apps.researchops.services.documents.PrototypeRecord") as m_pr,
            patch("apps.researchops.services.documents.Patent") as m_pat,
        ):
            pd_flt = m_pd.objects.for_tenant.return_value.filter.return_value
            pr_flt = m_pr.objects.for_tenant.return_value.filter.return_value
            pd_flt.values_list.return_value = []
            pr_flt.values_list.return_value = []
            m_pat.objects.for_tenant.return_value.filter.return_value = []
            with pytest.raises(PermissionDeniedDomainError):
                authorize_researchops_document_access(
                    DocumentAuthorizationContext(
                        tenant_id=tid,
                        module=DocumentModule.RESEARCHOPS,
                        caller_membership_id=mid,
                        caller_scope=scope_dept,
                        write=False,
                        file_record=unlinked_rec,
                        caller_permissions=frozenset({"researchops.projects.view"}),
                    )
                )

            # Unlinked upload owner download succeeds when caller holds view perm
            own_unlinked = MagicMock(
                id=fid,
                uploaded_by_membership_id=mid,
                s3_key=f"tenants/{tid}/researchops/project/{fid}_doc.pdf",
            )
            authorize_researchops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.RESEARCHOPS,
                    caller_membership_id=mid,
                    caller_scope=scope_dept,
                    write=False,
                    file_record=own_unlinked,
                    caller_permissions=frozenset({"researchops.projects.view"}),
                )
            )


def test_documents_authorizer_write_and_linked_read_branches() -> None:
    """Cover write resource types & linked ProjectDocument/Patent/Prototype reads."""
    tid = uuid.uuid4()
    mid = uuid.uuid4()
    pid = uuid.uuid4()
    fid = uuid.uuid4()
    ms_id = uuid.uuid4()
    pat_id = uuid.uuid4()
    cid = uuid.uuid4()
    did = uuid.uuid4()
    scope_dept = _fake_scope(
        membership_id=mid,
        scope_level=ScopeLevel.DEPARTMENT,
        department_ids=(str(did),),
    )

    c1, c2, ctx = _offline_tenant(tid)
    with c1, c2, ctx:
        # Missing permissions rejected; trusted_internal allowed
        with pytest.raises(PermissionDeniedDomainError):
            authorize_researchops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.RESEARCHOPS,
                    caller_membership_id=mid,
                    caller_scope=scope_dept,
                    write=True,
                    resource_type="project",
                    caller_permissions=None,
                )
            )
        authorize_researchops_document_access(
            DocumentAuthorizationContext(
                tenant_id=tid,
                module=DocumentModule.RESEARCHOPS,
                caller_membership_id=mid,
                caller_scope=None,
                write=True,
                resource_type="project",
                trusted_internal=True,
            )
        )

        # Prototype media permission check & milestone write lookup
        with pytest.raises(PermissionDeniedDomainError):
            authorize_researchops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.RESEARCHOPS,
                    caller_membership_id=mid,
                    caller_scope=scope_dept,
                    write=True,
                    resource_type="prototype",
                    caller_permissions=frozenset({"researchops.projects.view"}),
                )
            )

        with (
            patch("apps.researchops.services.documents.ResearchMilestone") as m_ms,
            patch("apps.researchops.services.documents.get_project_for_scope") as m_gps,
            patch("apps.researchops.services.documents.Patent") as m_pat,
        ):
            ms_flt = m_ms.objects.for_tenant.return_value.filter.return_value
            ms_flt.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                authorize_researchops_document_access(
                    DocumentAuthorizationContext(
                        tenant_id=tid,
                        module=DocumentModule.RESEARCHOPS,
                        caller_membership_id=mid,
                        caller_scope=scope_dept,
                        write=True,
                        resource_type="milestone",
                        resource_id=ms_id,
                        caller_permissions=frozenset({"researchops.projects.update"}),
                    )
                )

            ms_flt.first.return_value = MagicMock(research_project_id=pid)
            authorize_researchops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.RESEARCHOPS,
                    caller_membership_id=mid,
                    caller_scope=scope_dept,
                    write=True,
                    resource_type="milestone",
                    resource_id=ms_id,
                    caller_permissions=frozenset({"researchops.projects.update"}),
                )
            )
            m_gps.assert_called_once()

            # Write for patent (standalone & missing)
            pat_flt = m_pat.objects.for_tenant.return_value.filter.return_value
            pat_flt.first.return_value = None
            with pytest.raises(ResourceNotFoundDomainError):
                authorize_researchops_document_access(
                    DocumentAuthorizationContext(
                        tenant_id=tid,
                        module=DocumentModule.RESEARCHOPS,
                        caller_membership_id=mid,
                        caller_scope=scope_dept,
                        write=True,
                        resource_type="patent",
                        resource_id=pat_id,
                        caller_permissions=frozenset({"researchops.patents.manage"}),
                    )
                )
            standalone_pat = Patent(
                id=pat_id,
                tenant_id=tid,
                campus_id=cid,
                department_id=did,
                title="Sensor",
                application_number="IN-1",
                filing_date=date(2026, 1, 1),
            )
            pat_flt.first.return_value = standalone_pat
            authorize_researchops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.RESEARCHOPS,
                    caller_membership_id=mid,
                    caller_scope=scope_dept,
                    write=True,
                    resource_type="patent",
                    resource_id=pat_id,
                    caller_permissions=frozenset({"researchops.patents.manage"}),
                )
            )

        # Read with file_record=None short-circuits & linked files check scope
        authorize_researchops_document_access(
            DocumentAuthorizationContext(
                tenant_id=tid,
                module=DocumentModule.RESEARCHOPS,
                caller_membership_id=mid,
                caller_scope=scope_dept,
                write=False,
                file_record=None,
                caller_permissions=frozenset({"researchops.projects.view"}),
            )
        )
        linked_rec = MagicMock(id=fid, s3_key="tenants/x/bad/path")
        with (
            patch("apps.researchops.services.documents.ProjectDocument") as m_pd,
            patch("apps.researchops.services.documents.PrototypeRecord") as m_pr,
            patch("apps.researchops.services.documents.Patent") as m_pat,
            patch("apps.researchops.services.documents.get_project_for_scope") as m_gps,
        ):
            pd_v = m_pd.objects.for_tenant.return_value.filter.return_value
            pr_v = m_pr.objects.for_tenant.return_value.filter.return_value
            pd_v.values_list.return_value = [pid]
            pr_v.values_list.return_value = [pid]
            pat_proj = Patent(
                id=pat_id,
                tenant_id=tid,
                campus_id=cid,
                department_id=did,
                research_project_id=pid,
                title="Linked Patent",
                application_number="IN-2",
                filing_date=date(2026, 1, 1),
            )
            m_pat.objects.for_tenant.return_value.filter.return_value = [pat_proj]
            authorize_researchops_document_access(
                DocumentAuthorizationContext(
                    tenant_id=tid,
                    module=DocumentModule.RESEARCHOPS,
                    caller_membership_id=mid,
                    caller_scope=scope_dept,
                    write=False,
                    file_record=linked_rec,
                    caller_permissions=frozenset({"researchops.projects.view"}),
                )
            )
            assert m_gps.call_count == 3


def test_funding_edge_cases_and_ci_m51_sync() -> None:
    """Cover funding PROPOSED/CLOSED/EXHAUSTED edges and CI M5.1 sync checks."""
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    mid = uuid.uuid4()
    cid = uuid.uuid4()
    did = uuid.uuid4()
    scope = _fake_scope(membership_id=mid)
    register_commercial_quota_provider(_FakeQuotaProvider(limit=5))
    proj = ResearchProject(
        id=uuid.uuid4(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        project_code="RP-EDGE",
        title="Edge Grant",
        project_type=ResearchProjectType.FACULTY_RESEARCH,
        created_by_membership_id=mid,
    )

    c1, c2, ctx = _offline_tenant(tid)
    with (
        c1,
        c2,
        ctx,
        patch("apps.researchops.services.funding.transaction.atomic"),
        patch(
            "apps.researchops.services.funding.require_active_membership",
            return_value=_fake_active_membership(tenant_id=tid, membership_id=mid),
        ),
        patch(
            "apps.researchops.services.funding.get_project_for_scope",
            return_value=proj,
        ),
        patch("apps.researchops.services.funding.ResearchFunding") as mock_rf,
        patch("apps.researchops.services.funding.FundingTransaction") as mock_ft,
    ):
        rf_flt = mock_rf.objects.for_tenant.return_value
        rf_flt.filter.return_value.first.return_value = None
        rf_lock = rf_flt.select_for_update.return_value.filter.return_value
        rf_lock.first.return_value = None
        with pytest.raises(ResourceNotFoundDomainError):
            record_funding_transaction(
                tenant_id=tid,
                funding_id=uuid.uuid4(),
                transaction_type=FundingTransactionType.DISBURSEMENT,
                amount_paise=100,
                transaction_date=date(2026, 12, 7),
                scope=scope,
                caller_permissions={"researchops.funding.manage"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        closed_grant = ResearchFunding(
            id=uuid.uuid4(),
            tenant_id=tid,
            research_project_id=proj.id,
            funding_agency="DST",
            source_type=FundingSourceType.GOVERNMENT_GRANT,
            allocated_amount_paise=10_000,
            status=ResearchFundingStatus.CLOSED,
        )
        rf_flt.filter.return_value.first.return_value = closed_grant
        rf_lock.first.return_value = None
        with pytest.raises(ResourceNotFoundDomainError):
            record_funding_transaction(
                tenant_id=tid,
                funding_id=closed_grant.id,
                transaction_type=FundingTransactionType.DISBURSEMENT,
                amount_paise=100,
                transaction_date=date(2026, 12, 7),
                scope=scope,
                caller_permissions={"researchops.funding.manage"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        rf_lock.first.return_value = closed_grant
        with pytest.raises(InvalidStateTransitionError):
            record_funding_transaction(
                tenant_id=tid,
                funding_id=closed_grant.id,
                transaction_type=FundingTransactionType.DISBURSEMENT,
                amount_paise=100,
                transaction_date=date(2026, 12, 7),
                scope=scope,
                caller_permissions={"researchops.funding.manage"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        exhausted = ResearchFunding(
            id=uuid.uuid4(),
            tenant_id=tid,
            research_project_id=proj.id,
            funding_agency="DST",
            source_type=FundingSourceType.GOVERNMENT_GRANT,
            allocated_amount_paise=10_000,
            status=ResearchFundingStatus.EXHAUSTED,
        )
        rf_flt.filter.return_value.first.return_value = exhausted
        rf_lock.first.return_value = exhausted
        ft_agg = mock_ft.objects.for_tenant.return_value.filter.return_value
        ft_agg.aggregate.return_value = {
            "disbursements": 10_000,
            "refunds": 0,
            "expenditures": 10_000,
        }
        with pytest.raises(InvalidStateTransitionError):
            record_funding_transaction(
                tenant_id=tid,
                funding_id=exhausted.id,
                transaction_type=FundingTransactionType.EXPENDITURE,
                amount_paise=100,
                transaction_date=date(2026, 12, 7),
                scope=scope,
                caller_permissions={"researchops.funding.manage"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )

        active_grant = ResearchFunding(
            id=uuid.uuid4(),
            tenant_id=tid,
            research_project_id=proj.id,
            funding_agency="DST",
            source_type=FundingSourceType.GOVERNMENT_GRANT,
            allocated_amount_paise=10_000,
            status=ResearchFundingStatus.ACTIVE,
        )
        rf_flt.filter.return_value.first.return_value = active_grant
        rf_lock.first.return_value = active_grant
        ft_agg.aggregate.return_value = {
            "disbursements": 5_000,
            "refunds": 0,
            "expenditures": 4_000,
        }
        with pytest.raises(ValidationDomainError):
            record_funding_transaction(
                tenant_id=tid,
                funding_id=active_grant.id,
                transaction_type=FundingTransactionType.EXPENDITURE,
                amount_paise=7_000,
                transaction_date=date(2026, 12, 7),
                scope=scope,
                caller_permissions={"researchops.funding.manage"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        with pytest.raises(ValidationDomainError):
            record_funding_transaction(
                tenant_id=tid,
                funding_id=active_grant.id,
                transaction_type=FundingTransactionType.EXPENDITURE,
                amount_paise=2_000,
                transaction_date=date(2026, 12, 7),
                scope=scope,
                caller_permissions={"researchops.funding.manage"},
                actor_user_id=uid,
                actor_membership_id=mid,
                enforce_cash_in_hand=True,
            )

    ci_path = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"
    ci_data = yaml.safe_load(ci_path.read_text(encoding="utf-8"))
    steps = ci_data["jobs"]["backend-checks"]["steps"]
    stage7a = next(
        s["run"] for s in steps if str(s.get("name", "")).startswith("Stage 7a")
    )
    stage8 = next(
        s["run"] for s in steps if str(s.get("name", "")).startswith("Stage 8")
    )
    assert "v_rls_count <> 76" in stage7a
    assert "v_dom_count <> 83" in stage7a
    assert "IF v_res_cnt <> 0" in stage7a
    assert "IF v_res_cnt <> 15" in stage7a
    for tbl in EXPECTED_RESEARCHOPS_TABLES:
        assert f"'{tbl}'" in stage7a
    match = re.search(r"python - <<'PY'\r?\n(.*?)\r?\n\s*PY", stage7a, re.DOTALL)
    assert match is not None
    ast.parse(textwrap.dedent(match.group(1)))
    assert "tests/test_phase5_*.py" in stage8
    assert "--cov=apps/researchops --cov-branch --cov-fail-under=85" in stage8


@pytest.mark.parametrize(
    "valid_paise",
    [1000, 0],
)
def test_create_research_funding_accepts_valid_integer_paise(
    valid_paise: int,
) -> None:
    """Accept non-negative Python ints (including 0) without alteration."""
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    mid = uuid.uuid4()
    cid = uuid.uuid4()
    did = uuid.uuid4()
    scope = _fake_scope(membership_id=mid)
    register_commercial_quota_provider(_FakeQuotaProvider(limit=5))
    proj = ResearchProject(
        id=uuid.uuid4(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        project_code="RP-ALLOC-OK",
        title="Valid Allocation",
        project_type=ResearchProjectType.FACULTY_RESEARCH,
        created_by_membership_id=mid,
    )
    persisted = ResearchFunding(
        id=uuid.uuid4(),
        tenant_id=tid,
        research_project_id=proj.id,
        funding_agency="DST",
        source_type=FundingSourceType.GOVERNMENT_GRANT,
        allocated_amount_paise=valid_paise,
        status=ResearchFundingStatus.SANCTIONED,
    )

    c1, c2, ctx = _offline_tenant(tid)
    with (
        c1,
        c2,
        ctx,
        patch("apps.researchops.services.funding.transaction.atomic"),
        patch(
            "apps.researchops.services.funding.require_active_membership",
            return_value=_fake_active_membership(tenant_id=tid, membership_id=mid),
        ),
        patch(
            "apps.researchops.services.funding.get_project_for_scope",
            return_value=proj,
        ),
        patch("apps.researchops.services.funding.ResearchFunding") as mock_rf,
        patch("apps.researchops.services.funding.AuditService") as mock_audit,
    ):
        mock_rf.objects.create.return_value = persisted
        res = create_research_funding(
            tenant_id=tid,
            project_id=proj.id,
            funding_agency="DST",
            source_type=FundingSourceType.GOVERNMENT_GRANT,
            allocated_amount_paise=valid_paise,
            scope=scope,
            caller_permissions={"researchops.funding.manage"},
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        assert res.allocated_amount_paise == valid_paise
        passed_amt = mock_rf.objects.create.call_args.kwargs["allocated_amount_paise"]
        assert type(passed_amt) is int
        assert passed_amt == valid_paise
        mock_audit.log_tenant_event.assert_called_once()


@pytest.mark.parametrize(
    "bad_paise",
    [
        -100,
        1000.0,
        1000.75,
        1250.75,
        True,
        False,
        "1000",
        Decimal("1000.50"),
    ],
)
def test_create_research_funding_rejects_invalid_paise_inputs(
    bad_paise: Any,
) -> None:
    """Reject negative, bool, float, decimal, and string allocation amounts."""
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    mid = uuid.uuid4()
    scope = _fake_scope(membership_id=mid)

    c1, c2, ctx = _offline_tenant(tid)
    with (
        c1,
        c2,
        ctx,
        patch("apps.researchops.services.funding.transaction.atomic") as mock_tx,
        patch(
            "apps.researchops.services.funding.require_active_membership"
        ) as mock_mem,
        patch("apps.researchops.services.funding.ResearchFunding") as mock_rf,
        patch("apps.researchops.services.funding.AuditService") as mock_audit,
    ):
        with pytest.raises(ValidationDomainError):
            create_research_funding(
                tenant_id=tid,
                project_id=uuid.uuid4(),
                funding_agency="DST",
                source_type=FundingSourceType.GOVERNMENT_GRANT,
                allocated_amount_paise=bad_paise,
                scope=scope,
                caller_permissions={"researchops.funding.manage"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        mock_tx.assert_not_called()
        mock_mem.assert_not_called()
        mock_rf.objects.create.assert_not_called()
        mock_audit.log_tenant_event.assert_not_called()


def test_record_funding_transaction_accepts_positive_integer_paise() -> None:
    """Accept valid Python integer transaction amount (1000 paise)."""
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    mid = uuid.uuid4()
    cid = uuid.uuid4()
    did = uuid.uuid4()
    scope = _fake_scope(membership_id=mid)
    register_commercial_quota_provider(_FakeQuotaProvider(limit=5))
    proj = ResearchProject(
        id=uuid.uuid4(),
        tenant_id=tid,
        campus_id=cid,
        department_id=did,
        project_code="RP-TX-OK",
        title="Valid Transaction",
        project_type=ResearchProjectType.FACULTY_RESEARCH,
        created_by_membership_id=mid,
    )
    grant = ResearchFunding(
        id=uuid.uuid4(),
        tenant_id=tid,
        research_project_id=proj.id,
        funding_agency="SERB",
        source_type=FundingSourceType.GOVERNMENT_GRANT,
        allocated_amount_paise=10_000,
        status=ResearchFundingStatus.SANCTIONED,
    )
    grant.save = MagicMock()  # type: ignore[method-assign]

    c1, c2, ctx = _offline_tenant(tid)
    with (
        c1,
        c2,
        ctx,
        patch("apps.researchops.services.funding.transaction.atomic"),
        patch(
            "apps.researchops.services.funding.require_active_membership",
            return_value=_fake_active_membership(tenant_id=tid, membership_id=mid),
        ),
        patch(
            "apps.researchops.services.funding.get_project_for_scope",
            return_value=proj,
        ),
        patch("apps.researchops.services.funding.ResearchFunding") as mock_rf,
        patch("apps.researchops.services.funding.FundingTransaction") as mock_ft,
        patch("apps.researchops.services.funding.AuditService") as mock_audit,
    ):
        rf_q = mock_rf.objects.for_tenant.return_value
        rf_q.filter.return_value.first.return_value = grant
        rf_lock = rf_q.select_for_update.return_value.filter.return_value
        rf_lock.first.return_value = grant
        ft_agg = mock_ft.objects.for_tenant.return_value.filter.return_value
        ft_agg.aggregate.side_effect = [
            {"disbursements": 0, "refunds": 0, "expenditures": 0},
            {"disbursements": 1000, "refunds": 0, "expenditures": 0},
        ]
        mock_ft.objects.create.return_value = MagicMock(
            id=uuid.uuid4(),
            transaction_type=FundingTransactionType.DISBURSEMENT,
            budget_head="GENERAL",
            amount_paise=1000,
        )
        res = record_funding_transaction(
            tenant_id=tid,
            funding_id=grant.id,
            transaction_type=FundingTransactionType.DISBURSEMENT,
            amount_paise=1000,
            transaction_date=date(2026, 12, 8),
            scope=scope,
            caller_permissions={"researchops.funding.manage"},
            actor_user_id=uid,
            actor_membership_id=mid,
        )
        passed_amt = mock_ft.objects.create.call_args.kwargs["amount_paise"]
        assert type(passed_amt) is int
        assert passed_amt == 1000
        assert res.balance.disbursed_paise == 1000
        mock_audit.log_tenant_event.assert_called_once()


@pytest.mark.parametrize(
    "bad_paise",
    [
        0,
        -100,
        1000.0,
        1000.75,
        999.90,
        True,
        False,
        "1000",
        Decimal("1000.50"),
    ],
)
def test_record_funding_transaction_rejects_invalid_paise_inputs(
    bad_paise: Any,
) -> None:
    """Reject zero, negative, bool, float, decimal, and string transaction amounts."""
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    mid = uuid.uuid4()
    scope = _fake_scope(membership_id=mid)

    c1, c2, ctx = _offline_tenant(tid)
    with (
        c1,
        c2,
        ctx,
        patch("apps.researchops.services.funding.transaction.atomic") as mock_tx,
        patch(
            "apps.researchops.services.funding.require_active_membership"
        ) as mock_mem,
        patch("apps.researchops.services.funding.FundingTransaction") as mock_ft,
        patch("apps.researchops.services.funding.AuditService") as mock_audit,
    ):
        with pytest.raises(ValidationDomainError):
            record_funding_transaction(
                tenant_id=tid,
                funding_id=uuid.uuid4(),
                transaction_type=FundingTransactionType.DISBURSEMENT,
                amount_paise=bad_paise,
                transaction_date=date(2026, 12, 8),
                scope=scope,
                caller_permissions={"researchops.funding.manage"},
                actor_user_id=uid,
                actor_membership_id=mid,
            )
        mock_tx.assert_not_called()
        mock_mem.assert_not_called()
        mock_ft.objects.create.assert_not_called()
        mock_audit.log_tenant_event.assert_not_called()
