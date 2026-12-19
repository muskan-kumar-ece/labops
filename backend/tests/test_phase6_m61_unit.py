"""Phase 6 M6.1 IndustryOps schema, constraints, RLS migration & quota unit tests."""

from __future__ import annotations

import ast
import datetime
import importlib
import re
import textwrap
import uuid
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml
from django.apps import apps
from django.core.exceptions import ValidationError
from django.db import migrations, models
from django.db.migrations.loader import MigrationLoader
from django.db.models import CheckConstraint, Index, UniqueConstraint

from apps.audit.models import AppendOnlyTenantManager, AppendOnlyViolationError
from apps.core.models import TenantBaseModel, TenantCreatedModel, TenantScopedModel
from apps.core.quotas import (
    entitlement_usage_counters_scope,
    get_entitlement_usage_counter,
    list_registered_entitlement_usage_keys,
    resolve_entitlement_usage,
)
from apps.core.tenancy import (
    _CURRENT_TENANT_ID,
    TenantContextMissingError,
    active_tenant_id,
)
from apps.industryops.apps import IndustryOpsConfig
from apps.industryops.enums import (
    BILLABLE_COMPANY_STATUSES,
    CollaborationOutcomeType,
    CompanyStatus,
    ExpertSessionStatus,
    IndustryVisitStatus,
    InteractionType,
    InternshipApplicationStatus,
    InternshipOpportunityStatus,
    InternshipSourceChannel,
    MouRenewalStatus,
    MouStatus,
    SponsoredProjectStatus,
    StudentInternshipStatus,
)
from apps.industryops.models import (
    CollaborationOutcome,
    Company,
    CompanyContact,
    CompanyInteraction,
    ExpertSession,
    FacultyIndustryVisit,
    IndustryDocument,
    InternshipApplication,
    InternshipOpportunity,
    MouAgreement,
    MouStatusHistory,
    SponsoredProject,
    StudentInternship,
)
from apps.industryops.quota_guards import (
    COMPANY_QUOTA_KEY,
    count_billable_companies,
)
from apps.subscriptions.models import EntitlementKey

pytestmark = pytest.mark.unit

EXPECTED_INDUSTRYOPS_TABLES: dict[str, type[TenantBaseModel]] = {
    "companies": Company,
    "company_contacts": CompanyContact,
    "company_interactions": CompanyInteraction,
    "mou_agreements": MouAgreement,
    "mou_status_history": MouStatusHistory,
    "internship_opportunities": InternshipOpportunity,
    "internship_applications": InternshipApplication,
    "student_internships": StudentInternship,
    "faculty_industry_visits": FacultyIndustryVisit,
    "sponsored_projects": SponsoredProject,
    "expert_sessions": ExpertSession,
    "collaboration_outcomes": CollaborationOutcome,
    "industry_documents": IndustryDocument,
}


def _collect_runsql(module_path: str) -> tuple[str, str, list[migrations.RunSQL]]:
    mod = importlib.import_module(module_path)
    runsql_ops: list[migrations.RunSQL] = []
    fwd_chunks: list[str] = []
    rev_chunks: list[str] = []
    for op in mod.Migration.operations:
        if isinstance(op, migrations.RunSQL):
            runsql_ops.append(op)
            if isinstance(op.sql, str):
                fwd_chunks.append(op.sql)
            if isinstance(op.reverse_sql, str):
                rev_chunks.append(op.reverse_sql)
    return "\n".join(fwd_chunks), "\n".join(rev_chunks), runsql_ops


def test_industryops_tables_base_classes_and_pii_compliance() -> None:
    """Verify all 13 canonical P0 tables, base classes & zero student contact PII."""
    loaded_models = list(apps.get_app_config("industryops").get_models())
    assert len(loaded_models) == 13
    assert {m._meta.db_table: m for m in loaded_models} == EXPECTED_INDUSTRYOPS_TABLES

    scoped_models = (
        Company,
        CompanyContact,
        MouAgreement,
        InternshipOpportunity,
        InternshipApplication,
        StudentInternship,
        FacultyIndustryVisit,
        SponsoredProject,
        ExpertSession,
        CollaborationOutcome,
    )
    created_only_models = (CompanyInteraction, IndustryDocument)

    for cls in scoped_models:
        assert issubclass(cls, TenantScopedModel), cls.__name__
        field_names = {f.name for f in cls._meta.fields}
        assert {"id", "tenant_id", "created_at", "updated_at"} <= field_names

    for created_cls in created_only_models:
        assert issubclass(created_cls, TenantCreatedModel), created_cls.__name__
        assert not issubclass(created_cls, TenantScopedModel), created_cls.__name__
        field_names = {f.name for f in created_cls._meta.fields}
        assert {"id", "tenant_id", "created_at"} <= field_names
        assert "updated_at" not in field_names

    # MouStatusHistory is changed_at-only & append-only (M6.1 schema micro-decision #3)
    assert issubclass(MouStatusHistory, TenantBaseModel)
    assert not issubclass(MouStatusHistory, TenantCreatedModel)
    assert not issubclass(MouStatusHistory, TenantScopedModel)
    assert isinstance(MouStatusHistory.objects, AppendOnlyTenantManager)
    hist_fields = {f.name for f in MouStatusHistory._meta.fields}
    assert hist_fields == {
        "id",
        "tenant_id",
        "mou_id",
        "from_status",
        "to_status",
        "changed_by_membership_id",
        "remarks",
        "changed_at",
    }

    # GOV-024 / M6-PO-06: zero student contact/identity PII columns anywhere in models
    prohibited_student_fields = {
        "email",
        "phone",
        "student_email",
        "student_phone",
        "aadhaar",
        "dob",
        "date_of_birth",
        "home_address",
        "address",
        "roll_number",
        "full_name",
    }
    for cls in (InternshipApplication, StudentInternship):
        field_names = {f.name for f in cls._meta.fields}
        assert field_names.isdisjoint(prohibited_student_fields), (
            cls.__name__,
            field_names & prohibited_student_fields,
        )

    # SponsoredProject monetary amount must NOT carry a silent default
    amount_field = SponsoredProject._meta.get_field("sponsorship_amount_paise")
    assert isinstance(amount_field, models.Field)
    assert not amount_field.has_default()

    # Every model owns (tenant_id, id) unique constraint for composite tenant FKs
    for tbl, model_cls in EXPECTED_INDUSTRYOPS_TABLES.items():
        uq_names = {
            tuple(c.fields): c.name
            for c in model_cls._meta.constraints
            if isinstance(c, UniqueConstraint) and c.fields
        }
        assert ("tenant_id", "id") in uq_names, tbl


def test_mou_status_history_append_only_orm_guards() -> None:
    """Verify MouStatusHistory AppendOnlyTenantManager rejects update/delete."""
    assert isinstance(MouStatusHistory.objects, AppendOnlyTenantManager)
    with pytest.raises(AppendOnlyViolationError):
        MouStatusHistory.objects.update(remarks="tampered")
    with pytest.raises(AppendOnlyViolationError):
        MouStatusHistory.objects.delete()

    row = MouStatusHistory(
        tenant_id=uuid.uuid4(),
        mou_id=uuid.uuid4(),
        to_status=MouStatus.DRAFT,
        changed_by_membership_id=uuid.uuid4(),
    )
    with pytest.raises(AppendOnlyViolationError):
        row.delete()
    # Clean update on new unsaved instance vs existing DB instance guard
    row._state.adding = False
    with pytest.raises(AppendOnlyViolationError):
        row.save()


def test_industryops_model_constraints_indexes_and_enums() -> None:
    """Verify canonical Data Dictionary constraints, indexes, and enum values."""
    assert (
        frozenset({CompanyStatus.PROSPECT, CompanyStatus.ACTIVE})
        == BILLABLE_COMPANY_STATUSES
    )
    assert set(CompanyStatus.values) == {"PROSPECT", "ACTIVE", "INACTIVE"}
    assert set(InteractionType.values) == {
        "CALL",
        "EMAIL",
        "MEETING",
        "CAMPUS_VISIT",
        "FOLLOW_UP",
    }
    assert set(MouRenewalStatus.values) == {
        "NOT_STARTED",
        "IN_RENEWAL",
        "RENEWED",
        "DECLINED",
    }
    assert set(MouStatus.values) == {
        "DRAFT",
        "ACTIVE",
        "EXPIRING_SOON",
        "EXPIRED",
        "RENEWED",
        "TERMINATED",
    }
    assert set(InternshipSourceChannel.values) == {
        "INTERNAL_OFFICER",
        "PARTNER_PORTAL",
    }
    assert set(InternshipOpportunityStatus.values) == {
        "OPEN",
        "CLOSED",
        "FILLED",
        "CANCELLED",
    }
    assert set(InternshipApplicationStatus.values) == {
        "APPLIED",
        "SHORTLISTED",
        "SELECTED",
        "REJECTED",
        "WITHDRAWN",
    }
    assert set(StudentInternshipStatus.values) == {
        "OFFERED",
        "IN_PROGRESS",
        "COMPLETED",
        "DROPPED",
    }
    assert set(IndustryVisitStatus.values) == {"PLANNED", "COMPLETED", "CANCELLED"}
    assert set(SponsoredProjectStatus.values) == {
        "PROPOSED",
        "ACTIVE",
        "COMPLETED",
        "CANCELLED",
    }
    assert set(ExpertSessionStatus.values) == {"SCHEDULED", "COMPLETED", "CANCELLED"}
    assert set(CollaborationOutcomeType.values) == {
        "PROTOTYPE_DELIVERED",
        "JOINT_PATENT",
        "JOINT_PUBLICATION",
        "CONSULTANCY",
        "LAB_SETUP",
        "PLACEMENT_CONVERSION",
        "OTHER",
    }

    constraint_names: dict[str, set[str]] = {}
    index_names: dict[str, set[str]] = {}
    all_constraint_names: list[str] = []
    all_index_names: list[str] = []
    for tbl, cls in EXPECTED_INDUSTRYOPS_TABLES.items():
        cnames = {c.name for c in cls._meta.constraints}
        inames = {i.name for i in cls._meta.indexes}
        constraint_names[tbl] = cnames
        index_names[tbl] = inames
        all_constraint_names.extend(cnames)
        all_index_names.extend(inames)
        for name in (*cnames, *inames):
            assert len(name) <= 63, f"Identifier >63 bytes on {tbl}: {name}"

    assert len(all_constraint_names) == len(set(all_constraint_names))
    assert len(all_index_names) == len(set(all_index_names))

    assert "uq_companies_tenant_name_lower" in constraint_names["companies"]
    assert "chk_companies_status" in constraint_names["companies"]
    assert "idx_companies_tenant_status" in index_names["companies"]

    assert "uq_company_contacts_primary" in constraint_names["company_contacts"]
    assert "idx_comp_contacts_primary" in index_names["company_contacts"]

    assert "uq_mou_tenant_ref_lower" in constraint_names["mou_agreements"]
    assert "chk_mou_ref_nonblank" in constraint_names["mou_agreements"]
    assert "chk_mou_dates" in constraint_names["mou_agreements"]
    assert "idx_mous_active_end_date" in index_names["mou_agreements"]

    assert "uq_intern_app_opp_student" in constraint_names["internship_applications"]
    assert (
        "uq_student_internships_application" in constraint_names["student_internships"]
    )
    assert "uq_sponsored_research_project" in constraint_names["sponsored_projects"]
    assert "chk_sponsored_projects_amount_pos" in constraint_names["sponsored_projects"]
    assert "chk_industry_documents_target" in constraint_names["industry_documents"]

    # Partial index on MouAgreement specifically targets active/expiring_soon statuses
    active_end_idx = next(
        i
        for i in MouAgreement._meta.indexes
        if isinstance(i, Index) and i.name == "idx_mous_active_end_date"
    )
    assert active_end_idx.condition is not None
    assert active_end_idx.fields == ["tenant_id", "end_date"]

    # Verify check constraints use condition attribute (Django 5.2)
    for cls in EXPECTED_INDUSTRYOPS_TABLES.values():
        for c in cls._meta.constraints:
            if isinstance(c, CheckConstraint):
                assert c.condition is not None


def test_industryops_model_clean_validations_and_reprs() -> None:
    """Exercise clean() rules and __str__ across all 13 IndustryOps models."""
    tid = uuid.uuid4()
    mid = uuid.uuid4()
    cid = uuid.uuid4()
    did = uuid.uuid4()
    comp_id = uuid.uuid4()
    mou_id = uuid.uuid4()
    opp_id = uuid.uuid4()
    app_id = uuid.uuid4()
    sp_id = uuid.uuid4()
    file_id = uuid.uuid4()
    today = datetime.date(2026, 12, 15)
    now = datetime.datetime(2026, 12, 15, 10, 0, tzinfo=datetime.UTC)

    # 1. Company
    company = Company(
        tenant_id=tid,
        name="  Apex Semiconductors ",
        industry_sector=" Semiconductor ",
        website="https://apex.example.com",
        city=" Bengaluru ",
        address=" 42 Tech Park ",
        status=CompanyStatus.ACTIVE,
        owner_membership_id=mid,
    )
    company.clean()
    assert company.name == "Apex Semiconductors"
    assert company.industry_sector == "Semiconductor"
    assert str(company) == "Apex Semiconductors"

    for bad_comp in (
        Company(tenant_id=tid, name="   "),
        Company(tenant_id=tid, name="A" * 201),
        Company(tenant_id=tid, name="Ok", website="ftp://invalid.example.com"),
        Company(tenant_id=tid, name="Ok", website="https://" + "a" * 300 + ".com"),
        Company(tenant_id=tid, name="Ok", status="UNKNOWN"),
        Company(tenant_id=tid, name="Ok", industry_sector="S" * 121),
    ):
        with pytest.raises(ValidationError):
            bad_comp.clean()

    # 2. CompanyContact
    contact = CompanyContact(
        tenant_id=tid,
        company_id=comp_id,
        full_name=" Priya Nair ",
        designation=" VP Engineering ",
        department=" R&D ",
        email="priya@apex.example.com",
        phone=" +91-9876543210 ",
        is_primary=True,
    )
    contact.clean()
    assert contact.full_name == "Priya Nair"
    assert "Priya Nair" in str(contact)

    contact_no_email = CompanyContact(
        tenant_id=tid, company_id=comp_id, full_name="Ravi"
    )
    contact_no_email.clean()
    assert str(contact_no_email) == "Ravi"

    for bad_contact in (
        CompanyContact(tenant_id=tid, company_id=comp_id, full_name="  "),
        CompanyContact(
            tenant_id=tid, company_id=comp_id, full_name="A", email="not-an-email"
        ),
        CompanyContact(
            tenant_id=tid, company_id=comp_id, full_name="A", phone="P" * 41
        ),
    ):
        with pytest.raises(ValidationError):
            bad_contact.clean()

    # 3. CompanyInteraction
    interaction = CompanyInteraction(
        tenant_id=tid,
        company_id=comp_id,
        contact_id=contact.id,
        interaction_type=InteractionType.MEETING,
        subject="  Quarterly Sync ",
        notes=" Discussed internships ",
        occurred_at=now,
        logged_by_membership_id=mid,
    )
    interaction.clean()
    assert interaction.subject == "Quarterly Sync"
    assert "Quarterly Sync" in str(interaction)

    for bad_inter in (
        CompanyInteraction(
            tenant_id=tid,
            company_id=comp_id,
            interaction_type="BAD",
            subject="Sync",
            occurred_at=now,
            logged_by_membership_id=mid,
        ),
        CompanyInteraction(
            tenant_id=tid,
            company_id=comp_id,
            interaction_type=InteractionType.CALL,
            subject="   ",
            occurred_at=now,
            logged_by_membership_id=mid,
        ),
    ):
        with pytest.raises(ValidationError):
            bad_inter.clean()

    with pytest.raises(ValidationError):
        CompanyInteraction(
            tenant_id=tid,
            company_id=comp_id,
            interaction_type=InteractionType.CALL,
            subject="Sync",
            occurred_at=None,
            logged_by_membership_id=mid,
        ).clean_fields()

    # 4. MouAgreement
    mou = MouAgreement(
        tenant_id=tid,
        company_id=comp_id,
        campus_id=cid,
        department_id=did,
        reference_number=" MOU-2026-01 ",
        title=" Research Collaboration ",
        start_date=today,
        end_date=today + datetime.timedelta(days=365),
        created_by_membership_id=mid,
    )
    mou.clean()
    assert mou.reference_number == "MOU-2026-01"
    assert "MOU-2026-01" in str(mou)

    mou_open_end = MouAgreement(
        tenant_id=tid,
        company_id=comp_id,
        reference_number="MOU-OPEN",
        title="Open Ended",
        start_date=today,
        end_date=None,
        created_by_membership_id=mid,
    )
    mou_open_end.clean()

    for bad_mou in (
        MouAgreement(
            tenant_id=tid,
            company_id=comp_id,
            reference_number="   ",
            title="Valid",
            start_date=today,
            created_by_membership_id=mid,
        ),
        MouAgreement(
            tenant_id=tid,
            company_id=comp_id,
            reference_number="R" * 81,
            title="Valid",
            start_date=today,
            created_by_membership_id=mid,
        ),
        MouAgreement(
            tenant_id=tid,
            company_id=comp_id,
            reference_number="MOU-1",
            title="  ",
            start_date=today,
            created_by_membership_id=mid,
        ),
        MouAgreement(
            tenant_id=tid,
            company_id=comp_id,
            reference_number="MOU-1",
            title="Title",
            start_date=today,
            end_date=today - datetime.timedelta(days=1),
            created_by_membership_id=mid,
        ),
        MouAgreement(
            tenant_id=tid,
            company_id=comp_id,
            reference_number="MOU-1",
            title="Title",
            start_date=today,
            renewal_status="BAD",
            created_by_membership_id=mid,
        ),
        MouAgreement(
            tenant_id=tid,
            company_id=comp_id,
            reference_number="MOU-1",
            title="Title",
            start_date=today,
            status="BAD",
            created_by_membership_id=mid,
        ),
    ):
        with pytest.raises(ValidationError):
            bad_mou.clean()

    # 5. MouStatusHistory
    hist = MouStatusHistory(
        tenant_id=tid,
        mou_id=mou_id,
        from_status=None,
        to_status=MouStatus.DRAFT,
        changed_by_membership_id=mid,
        remarks=" Initial creation ",
        changed_at=now,
    )
    hist.clean()
    assert "DRAFT" in str(hist)

    hist_transition = MouStatusHistory(
        tenant_id=tid,
        mou_id=mou_id,
        from_status=MouStatus.ACTIVE,
        to_status=MouStatus.EXPIRING_SOON,
        changed_by_membership_id=mid,
        changed_at=now,
    )
    hist_transition.clean()

    for bad_hist in (
        MouStatusHistory(
            tenant_id=tid,
            mou_id=mou_id,
            from_status="INVALID",
            to_status=MouStatus.ACTIVE,
            changed_by_membership_id=mid,
        ),
        MouStatusHistory(
            tenant_id=tid,
            mou_id=mou_id,
            from_status=MouStatus.DRAFT,
            to_status="INVALID",
            changed_by_membership_id=mid,
        ),
    ):
        with pytest.raises(ValidationError):
            bad_hist.clean()

    with pytest.raises(ValidationError):
        MouStatusHistory(
            tenant_id=tid,
            mou_id=mou_id,
            to_status=MouStatus.DRAFT,
            changed_by_membership_id=mid,
            changed_at=None,
        ).clean_fields()

    # 6. InternshipOpportunity
    opp = InternshipOpportunity(
        tenant_id=tid,
        company_id=comp_id,
        title=" Embedded Systems Intern ",
        openings_count=3,
        stipend_paise=0,
        source_channel=InternshipSourceChannel.INTERNAL_OFFICER,
        status=InternshipOpportunityStatus.OPEN,
        created_by_membership_id=mid,
    )
    opp.clean()
    assert str(opp) == "Embedded Systems Intern"

    for bad_opp in (
        InternshipOpportunity(
            tenant_id=tid,
            company_id=comp_id,
            title="  ",
            openings_count=1,
            created_by_membership_id=mid,
        ),
        InternshipOpportunity(
            tenant_id=tid,
            company_id=comp_id,
            title="Intern",
            openings_count=0,
            created_by_membership_id=mid,
        ),
        InternshipOpportunity(
            tenant_id=tid,
            company_id=comp_id,
            title="Intern",
            openings_count=True,
            created_by_membership_id=mid,
        ),
        InternshipOpportunity(
            tenant_id=tid,
            company_id=comp_id,
            title="Intern",
            openings_count=1,
            stipend_paise=-1,
            created_by_membership_id=mid,
        ),
        InternshipOpportunity(
            tenant_id=tid,
            company_id=comp_id,
            title="Intern",
            openings_count=1,
            stipend_paise=False,
            created_by_membership_id=mid,
        ),
        InternshipOpportunity(
            tenant_id=tid,
            company_id=comp_id,
            title="Intern",
            openings_count=1,
            source_channel="BAD",
            created_by_membership_id=mid,
        ),
        InternshipOpportunity(
            tenant_id=tid,
            company_id=comp_id,
            title="Intern",
            openings_count=1,
            status="BAD",
            created_by_membership_id=mid,
        ),
    ):
        with pytest.raises(ValidationError):
            bad_opp.clean()

    # 7. InternshipApplication
    app = InternshipApplication(
        tenant_id=tid,
        opportunity_id=opp_id,
        student_profile_id=sp_id,
        status=InternshipApplicationStatus.APPLIED,
        applied_at=now,
        recorded_by_membership_id=mid,
        notes="  Strong GPA ",
    )
    app.clean()
    assert str(app_id) in str(app) or str(sp_id) in str(app)

    for bad_app in (
        InternshipApplication(
            tenant_id=tid,
            opportunity_id=opp_id,
            student_profile_id=sp_id,
            status="BAD",
            applied_at=now,
            recorded_by_membership_id=mid,
        ),
    ):
        with pytest.raises(ValidationError):
            bad_app.clean()

    with pytest.raises(ValidationError):
        InternshipApplication(
            tenant_id=tid,
            opportunity_id=opp_id,
            student_profile_id=sp_id,
            status=InternshipApplicationStatus.APPLIED,
            applied_at=None,
            recorded_by_membership_id=mid,
        ).clean_fields()

    # 8. StudentInternship
    internship = StudentInternship(
        tenant_id=tid,
        student_profile_id=sp_id,
        company_id=comp_id,
        opportunity_id=opp_id,
        application_id=app_id,
        role_title=" Firmware Trainee ",
        start_date=today,
        end_date=today,
        status=StudentInternshipStatus.IN_PROGRESS,
    )
    internship.clean()
    assert str(internship) == f"Firmware Trainee ({sp_id})"

    for bad_si in (
        StudentInternship(
            tenant_id=tid,
            student_profile_id=sp_id,
            company_id=comp_id,
            role_title="  ",
            start_date=today,
        ),
        StudentInternship(
            tenant_id=tid,
            student_profile_id=sp_id,
            company_id=comp_id,
            role_title="Trainee",
            start_date=today,
            end_date=today - datetime.timedelta(days=1),
        ),
        StudentInternship(
            tenant_id=tid,
            student_profile_id=sp_id,
            company_id=comp_id,
            role_title="Trainee",
            start_date=today,
            status="BAD",
        ),
    ):
        with pytest.raises(ValidationError):
            bad_si.clean()

    # 9. FacultyIndustryVisit
    visit = FacultyIndustryVisit(
        tenant_id=tid,
        company_id=comp_id,
        lead_faculty_membership_id=mid,
        visit_date=today,
        purpose=" Lab Calibration Tour ",
        participant_count=0,
        status=IndustryVisitStatus.PLANNED,
    )
    visit.clean()
    assert str(visit) == f"Visit ({today}): Lab Calibration Tour"

    for bad_visit in (
        FacultyIndustryVisit(
            tenant_id=tid,
            company_id=comp_id,
            lead_faculty_membership_id=mid,
            visit_date=today,
            purpose="  ",
        ),
        FacultyIndustryVisit(
            tenant_id=tid,
            company_id=comp_id,
            lead_faculty_membership_id=mid,
            visit_date=today,
            purpose="Tour",
            participant_count=-1,
        ),
        FacultyIndustryVisit(
            tenant_id=tid,
            company_id=comp_id,
            lead_faculty_membership_id=mid,
            visit_date=today,
            purpose="Tour",
            status="BAD",
        ),
    ):
        with pytest.raises(ValidationError):
            bad_visit.clean()

    # 10. SponsoredProject (M6.1 schema micro-decision #1: > 0 integer paise)
    spon = SponsoredProject(
        tenant_id=tid,
        company_id=comp_id,
        title=" Edge AI Accelerator ",
        sponsorship_amount_paise=250_000,
        start_date=today,
        end_date=today,
        status=SponsoredProjectStatus.PROPOSED,
        managed_by_membership_id=mid,
    )
    spon.clean()
    assert str(spon) == "Edge AI Accelerator"

    # Nullable start_date with set end_date is valid per chk_sponsored_projects_dates
    SponsoredProject(
        tenant_id=tid,
        company_id=comp_id,
        title="No Start",
        sponsorship_amount_paise=1,
        start_date=None,
        end_date=today,
        managed_by_membership_id=mid,
    ).clean()

    for bad_amount in (None, 0, -500, True, False, 12.5, Decimal("100.00"), "100"):
        bad_sp = SponsoredProject(
            tenant_id=tid,
            company_id=comp_id,
            title="Valid Title",
            sponsorship_amount_paise=bad_amount,
            managed_by_membership_id=mid,
        )
        with pytest.raises(ValidationError):
            bad_sp.clean()

    for bad_sp_other in (
        SponsoredProject(
            tenant_id=tid,
            company_id=comp_id,
            title="   ",
            sponsorship_amount_paise=100,
            managed_by_membership_id=mid,
        ),
        SponsoredProject(
            tenant_id=tid,
            company_id=comp_id,
            title="Dates",
            sponsorship_amount_paise=100,
            start_date=today,
            end_date=today - datetime.timedelta(days=1),
            managed_by_membership_id=mid,
        ),
        SponsoredProject(
            tenant_id=tid,
            company_id=comp_id,
            title="Status",
            sponsorship_amount_paise=100,
            status="BAD",
            managed_by_membership_id=mid,
        ),
    ):
        with pytest.raises(ValidationError):
            bad_sp_other.clean()

    # 11. ExpertSession
    session = ExpertSession(
        tenant_id=tid,
        company_id=comp_id,
        speaker_name=" Dr. Menon ",
        topic=" RISC-V Verification ",
        session_date=today,
        attendee_count=120,
        status=ExpertSessionStatus.SCHEDULED,
        coordinator_membership_id=mid,
    )
    session.clean()
    assert str(session) == "RISC-V Verification (Dr. Menon)"

    for bad_sess in (
        ExpertSession(
            tenant_id=tid,
            company_id=comp_id,
            speaker_name="  ",
            topic="Topic",
            session_date=today,
            coordinator_membership_id=mid,
        ),
        ExpertSession(
            tenant_id=tid,
            company_id=comp_id,
            speaker_name="Speaker",
            topic="  ",
            session_date=today,
            coordinator_membership_id=mid,
        ),
        ExpertSession(
            tenant_id=tid,
            company_id=comp_id,
            speaker_name="Speaker",
            topic="Topic",
            session_date=today,
            attendee_count=-5,
            coordinator_membership_id=mid,
        ),
        ExpertSession(
            tenant_id=tid,
            company_id=comp_id,
            speaker_name="Speaker",
            topic="Topic",
            session_date=today,
            status="BAD",
            coordinator_membership_id=mid,
        ),
    ):
        with pytest.raises(ValidationError):
            bad_sess.clean()

    # 12. CollaborationOutcome
    outcome = CollaborationOutcome(
        tenant_id=tid,
        company_id=comp_id,
        outcome_type=CollaborationOutcomeType.CONSULTANCY,
        title=" Antenna Array Tuning ",
        achieved_date=today,
        recorded_by_membership_id=mid,
    )
    outcome.clean()
    assert (
        str(outcome) == f"{CollaborationOutcomeType.CONSULTANCY}: Antenna Array Tuning"
    )

    for bad_out in (
        CollaborationOutcome(
            tenant_id=tid,
            company_id=comp_id,
            outcome_type="BAD",
            title="Title",
            achieved_date=today,
            recorded_by_membership_id=mid,
        ),
        CollaborationOutcome(
            tenant_id=tid,
            company_id=comp_id,
            outcome_type=CollaborationOutcomeType.OTHER,
            title="  ",
            achieved_date=today,
            recorded_by_membership_id=mid,
        ),
    ):
        with pytest.raises(ValidationError):
            bad_out.clean()

    # 13. IndustryDocument
    for target_kwargs in (
        {"company_id": comp_id},
        {"mou_id": mou_id},
        {"sponsored_project_id": uuid.uuid4()},
    ):
        doc = IndustryDocument(
            tenant_id=tid,
            file_record_id=file_id,
            title=" Signed Deck ",
            **target_kwargs,
        )
        doc.clean()
        assert str(doc) == "Signed Deck"

    for bad_doc in (
        IndustryDocument(tenant_id=tid, file_record_id=file_id, title="No Target"),
        IndustryDocument(
            tenant_id=tid, company_id=comp_id, file_record_id=file_id, title="   "
        ),
    ):
        with pytest.raises(ValidationError):
            bad_doc.clean()


def test_max_companies_quota_registration_and_counting() -> None:
    """Verify M6-PO-04 startup hook, billable filter & tenant fail-closed."""
    assert EntitlementKey.MAX_COMPANIES.value == COMPANY_QUOTA_KEY
    assert EntitlementKey.MAX_COMPANIES.value == "max_companies"
    assert IndustryOpsConfig.name == "apps.industryops"
    assert (
        get_entitlement_usage_counter(EntitlementKey.MAX_COMPANIES)
        is count_billable_companies
    )
    assert EntitlementKey.MAX_COMPANIES in list_registered_entitlement_usage_keys()

    tid_a = uuid.uuid4()
    tid_b = uuid.uuid4()

    # Missing or mismatched tenant_context must fail closed
    assert active_tenant_id() is None
    with pytest.raises(TenantContextMissingError, match="tenant_context"):
        count_billable_companies(tenant_id=tid_a)

    token_b = _CURRENT_TENANT_ID.set(tid_b)
    try:
        with pytest.raises(TenantContextMissingError, match="tenant_context"):
            count_billable_companies(tenant_id=tid_a)
    finally:
        _CURRENT_TENANT_ID.reset(token_b)

    # Matching tenant_context queries PROSPECT + ACTIVE only (excludes INACTIVE)
    mock_tenant_qs = MagicMock()
    mock_filtered_qs = MagicMock()
    mock_filtered_qs.count.return_value = 7
    mock_tenant_qs.filter.return_value = mock_filtered_qs
    token_a = _CURRENT_TENANT_ID.set(tid_a)
    try:
        with patch.object(Company, "objects") as mock_mgr:
            mock_mgr.for_tenant.return_value = mock_tenant_qs
            assert count_billable_companies(tenant_id=tid_a) == 7
        mock_mgr.for_tenant.assert_called_once_with(tid_a)
        mock_tenant_qs.filter.assert_called_once()
        _, kwargs = mock_tenant_qs.filter.call_args
        assert set(kwargs["status__in"]) == {
            CompanyStatus.PROSPECT,
            CompanyStatus.ACTIVE,
        }
        assert CompanyStatus.INACTIVE not in kwargs["status__in"]
    finally:
        _CURRENT_TENANT_ID.reset(token_a)

    # Re-registration inside clean scope delegates cleanly through core Layer 0
    with entitlement_usage_counters_scope(clear=True):
        assert get_entitlement_usage_counter(EntitlementKey.MAX_COMPANIES) is None
        cfg = apps.get_app_config("industryops")
        assert isinstance(cfg, IndustryOpsConfig)
        cfg.ready()
        assert (
            get_entitlement_usage_counter(EntitlementKey.MAX_COMPANIES)
            is count_billable_companies
        )
        token_a2 = _CURRENT_TENANT_ID.set(tid_a)
        try:
            with patch.object(Company, "objects") as mock_mgr2:
                mock_mgr2.for_tenant.return_value = mock_tenant_qs
                assert (
                    resolve_entitlement_usage(
                        tenant_id=tid_a, entitlement_key=EntitlementKey.MAX_COMPANIES
                    )
                    == 7
                )
        finally:
            _CURRENT_TENANT_ID.reset(token_a2)


def test_industryops_migration_graph_rls_fks_and_reversibility() -> None:
    """Verify 0001 + 0002 migration graph, SQL triggers, FKs & FORCE RLS."""
    loader = MigrationLoader(None, ignore_no_migrations=True)
    loader.build_graph()
    assert not loader.detect_conflicts()

    m1 = loader.get_migration("industryops", "0001_initial")
    m2 = loader.get_migration(
        "industryops", "0002_industryops_constraints_rls_and_triggers"
    )
    m3 = loader.get_migration("industryops", "0003_mou_predecessor_and_org_scope")
    m4 = loader.get_migration("industryops", "0004_student_internship_offered_default")
    m5 = loader.get_migration("industryops", "0005_sponsored_project_org_scope")
    m6 = loader.get_migration("industryops", "0006_collaboration_outcome_org_scope")
    assert ("industryops", "0006_collaboration_outcome_org_scope") in (
        loader.graph.leaf_nodes("industryops")
    )
    assert ("industryops", "0004_student_internship_offered_default") in list(
        m5.dependencies
    )
    assert ("industryops", "0005_sponsored_project_org_scope") in list(m6.dependencies)
    assert ("industryops", "0003_mou_predecessor_and_org_scope") in list(
        m4.dependencies
    )
    assert ("industryops", "0002_industryops_constraints_rls_and_triggers") in list(
        m3.dependencies
    )
    assert m1.dependencies == []
    assert set(m2.dependencies) == {
        ("industryops", "0001_initial"),
        ("organizations", "0002_hierarchy_constraints_and_rls"),
        ("documents", "0002_file_records_constraints_and_rls"),
        ("researchops", "0004_researchops_m51_fks_rls_and_triggers"),
        ("audit", "0002_audit_constraints_rls_and_triggers"),
    }

    fwd_sql, rev_sql, runsql_ops = _collect_runsql(
        "apps.industryops.migrations.0002_industryops_constraints_rls_and_triggers"
    )
    assert runsql_ops
    for op in runsql_ops:
        assert op.reverse_sql is not None, f"Missing reverse_sql on op: {op.sql}"

    # All 13 tables enforce tenant FK, FORCE RLS, and restrictive tenant policy
    for tbl in EXPECTED_INDUSTRYOPS_TABLES:
        assert f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;" in fwd_sql
        assert f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY;" in fwd_sql
        assert f"ALTER TABLE {tbl} NO FORCE ROW LEVEL SECURITY;" in rev_sql
        assert f"ALTER TABLE {tbl} DISABLE ROW LEVEL SECURITY;" in rev_sql
        assert (
            f"CREATE POLICY tenant_isolation_policy ON {tbl} AS RESTRICTIVE" in fwd_sql
        )
        assert (
            "NULLIF(current_setting('app.current_tenant_id', true), '')::uuid"
            in fwd_sql
        )
        assert "REFERENCES tenants(id) ON DELETE RESTRICT" in fwd_sql

    # 12 mutable tables use FOR ALL; mou_status_history uses SELECT + INSERT only
    mutable_tables = set(EXPECTED_INDUSTRYOPS_TABLES) - {"mou_status_history"}
    for tbl in mutable_tables:
        assert (
            f"CREATE POLICY app_role_base_access ON {tbl} AS PERMISSIVE FOR ALL"
            in fwd_sql
        )

    assert "CREATE POLICY app_role_base_select ON mou_status_history" in fwd_sql
    assert "CREATE POLICY app_role_base_insert ON mou_status_history" in fwd_sql
    assert "CREATE POLICY app_role_base_access ON mou_status_history" not in fwd_sql
    assert (
        "REVOKE UPDATE, DELETE, TRUNCATE ON mou_status_history FROM labops_app;"
        in fwd_sql
    )
    assert "GRANT UPDATE, DELETE ON mou_status_history TO labops_app;" in rev_sql
    assert "trg_mou_status_history_immutable" in fwd_sql
    assert "prevent_immutable_mutation()" in fwd_sql
    assert (
        "DROP TRIGGER IF EXISTS trg_mou_status_history_immutable ON mou_status_history;"
        in rev_sql
    )

    # Deletion semantics: SET NULL (col) on optional refs; RESTRICT on hist/core refs
    expected_snippets = (
        "fk_companies_owner_membership FOREIGN KEY "
        "(tenant_id, owner_membership_id) REFERENCES memberships (tenant_id, id) "
        "ON DELETE SET NULL (owner_membership_id)",
        "fk_mous_signed_document FOREIGN KEY (tenant_id, signed_document_id) "
        "REFERENCES file_records (tenant_id, id) "
        "ON DELETE SET NULL (signed_document_id)",
        "fk_mous_campus_department FOREIGN KEY "
        "(tenant_id, campus_id, department_id) REFERENCES departments "
        "(tenant_id, campus_id, id) ON DELETE RESTRICT",
        "fk_mou_hist_mou FOREIGN KEY (tenant_id, mou_id) "
        "REFERENCES mou_agreements (tenant_id, id) ON DELETE RESTRICT",
        "fk_mou_hist_changed_by FOREIGN KEY (tenant_id, changed_by_membership_id) "
        "REFERENCES memberships (tenant_id, id) ON DELETE RESTRICT",
        "fk_std_intern_mentor FOREIGN KEY "
        "(tenant_id, faculty_mentor_membership_id) "
        "REFERENCES memberships (tenant_id, id) "
        "ON DELETE SET NULL (faculty_mentor_membership_id)",
        "fk_std_intern_certificate FOREIGN KEY (tenant_id, certificate_file_id) "
        "REFERENCES file_records (tenant_id, id) "
        "ON DELETE SET NULL (certificate_file_id)",
        "fk_ind_docs_file_record FOREIGN KEY (tenant_id, file_record_id) "
        "REFERENCES file_records (tenant_id, id) ON DELETE RESTRICT",
        "fk_sponsored_research_project FOREIGN KEY "
        "(tenant_id, research_project_id) "
        "REFERENCES research_projects (tenant_id, id) ON DELETE RESTRICT",
        "fk_outcome_research_project FOREIGN KEY (tenant_id, research_project_id) "
        "REFERENCES research_projects (tenant_id, id) ON DELETE RESTRICT",
        "fk_outcome_publication FOREIGN KEY (tenant_id, publication_id) "
        "REFERENCES publications (tenant_id, id) ON DELETE RESTRICT",
        "fk_outcome_patent FOREIGN KEY (tenant_id, patent_id) "
        "REFERENCES patents (tenant_id, id) ON DELETE RESTRICT",
    )
    for expected_snippet in expected_snippets:
        assert expected_snippet in fwd_sql, expected_snippet


def test_industryops_composite_fk_targets_match_installed_models() -> None:
    """Every SQL composite FK in industryops 0002 targets a real UniqueConstraint."""
    m2_mod = importlib.import_module(
        "apps.industryops.migrations.0002_industryops_constraints_rls_and_triggers"
    )
    models_by_table = {m._meta.db_table: m for m in apps.get_models()}
    assert set(EXPECTED_INDUSTRYOPS_TABLES).issubset(models_by_table)

    seen_constraints: set[tuple[str, str]] = set()
    for (
        table_name,
        constraint_name,
        columns,
        ref_table,
        ref_columns,
        _on_delete,
    ) in m2_mod.COMPOSITE_FKS:
        assert (table_name, constraint_name) not in seen_constraints
        seen_constraints.add((table_name, constraint_name))
        assert len(constraint_name) <= 63
        assert table_name in EXPECTED_INDUSTRYOPS_TABLES
        src_cols = {f.column for f in models_by_table[table_name]._meta.fields}
        assert set(columns) <= src_cols, (table_name, columns)

        ref_cls = models_by_table[ref_table]
        uq_tuples = {
            tuple(c.fields)
            for c in ref_cls._meta.constraints
            if isinstance(c, UniqueConstraint) and c.condition is None and c.fields
        }
        # Map field names to DB columns cleanly
        field_to_col = {f.name: f.column for f in ref_cls._meta.fields}
        uq_col_tuples = {
            tuple(field_to_col.get(f, f) for f in tup) for tup in uq_tuples
        }
        assert tuple(ref_columns) in uq_col_tuples, (
            constraint_name,
            ref_table,
            ref_columns,
            uq_col_tuples,
        )


def test_ci_workflow_synced_for_m61_industryops_rls_and_coverage() -> None:
    """Verify .github/workflows/ci.yml Stage 7a/8 matches M6.1 targets & GOV-014."""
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
    assert "IF v_ind_cnt <> 0" in stage7a
    assert "IF v_ind_cnt <> 13" in stage7a
    assert "has_table_privilege('labops_app', 'mou_status_history', 'TRUNCATE')" in (
        stage7a
    )
    for tbl, model_cls in EXPECTED_INDUSTRYOPS_TABLES.items():
        assert f"'{tbl}'" in stage7a
        assert model_cls.__name__ in stage7a

    match = re.search(r"python - <<'PY'\r?\n(.*?)\r?\n\s*PY", stage7a, re.DOTALL)
    assert match is not None
    ast.parse(textwrap.dedent(match.group(1)))

    assert stage7a.index("migrate industryops zero") < stage7a.index(
        "migrate labops zero"
    )
    assert stage7a.index("migrate industryops zero") < stage7a.index(
        "migrate researchops zero"
    )
    assert "tests/test_phase6_*.py" in stage8
    assert "--cov=apps/industryops --cov-branch --cov-fail-under=85" in stage8
