"""Real PostgreSQL 16 schema, constraint, composite FK & FORCE RLS tests (M6.1)."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from datetime import date, timedelta
from typing import Any, cast

import pytest
from django.db import (
    DatabaseError,
    IntegrityError,
    connection,
    connections,
    transaction,
)
from django.db.migrations.recorder import MigrationRecorder
from django.test import TransactionTestCase
from django.utils import timezone
from psycopg import sql

from apps.accounts.models import User, UserSession
from apps.core.models import generate_uuid7
from apps.core.quotas import resolve_entitlement_usage
from apps.core.tenancy import tenant_context
from apps.documents.models import (
    DocumentModule,
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.industryops.enums import (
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
from apps.industryops.quota_guards import count_billable_companies
from apps.organizations.models import (
    Campus,
    Department,
    InstitutionType,
    Membership,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.permissions.models import MembershipRole
from apps.permissions.role_services import seed_tenant_default_roles
from apps.researchops.enums import (
    PatentStatus,
    PublicationType,
    ResearchProjectStatus,
    ResearchProjectType,
    StudentProfileStatus,
    VerificationStatus,
)
from apps.researchops.models import (
    Patent,
    Publication,
    ResearchProject,
    StudentProfile,
)
from apps.subscriptions.models import EntitlementKey, SubscriptionStatus
from apps.subscriptions.services import provision_subscription_for_tenant
from config.db_routers import platform_admin_db_context
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)

INDUSTRYOPS_TABLES: tuple[str, ...] = (
    "companies",
    "company_contacts",
    "company_interactions",
    "mou_agreements",
    "mou_status_history",
    "internship_opportunities",
    "internship_applications",
    "student_internships",
    "faculty_industry_visits",
    "sponsored_projects",
    "expert_sessions",
    "collaboration_outcomes",
    "industry_documents",
)


@pytest.mark.postgres_rls
class TestPhase6M61PostgresIntegration(TransactionTestCase):
    """Verify M6.1 IndustryOps PostgreSQL 16 schema, composite FKs, RLS & quota."""

    databases = {"default", "platform_admin"}

    def setUp(self) -> None:
        super().setUp()
        self._cleanup_tenants: list[uuid.UUID] = []
        self._cleanup_users: list[uuid.UUID] = []
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            cast(Mapping[str, Any], connections),
            expected_test_db_name=expected_db,
        )

    def _fixture_teardown(self) -> None:
        assert_disposable_postgres_test_environment(check_live_db_name=True)
        user_ids = getattr(self, "_cleanup_users", [])
        tenant_ids = getattr(self, "_cleanup_tenants", [])
        if user_ids:
            with platform_admin_db_context():
                UserSession.objects.filter(user_id__in=user_ids).delete()
        if tenant_ids:
            with platform_admin_db_context():
                Tenant.objects.filter(id__in=tenant_ids).update(
                    status=TenantStatus.TERMINATED
                )
        for conn in connections.all():
            conn.close()

    def _mk_user(self, tag: str, prefix: str, full_name: str) -> User:
        user = User.objects.create_user(
            email=f"m61-{prefix}-{tag}@labops.internal",
            password="UserM61Pass!2026",
            full_name=full_name,
        )
        self._cleanup_users.append(user.id)
        return user

    def _mk_file_record(
        self,
        *,
        tenant_id: uuid.UUID,
        filename: str,
        uploaded_by_membership_id: uuid.UUID | None = None,
    ) -> FileRecord:
        return cast(
            FileRecord,
            FileRecord.objects.create(
                id=generate_uuid7(),
                tenant_id=tenant_id,
                module=DocumentModule.INDUSTRYOPS,
                original_filename=filename,
                s3_key=(
                    f"tenants/{tenant_id}/industryops/{generate_uuid7()}-{filename}"
                ),
                mime_type="application/pdf",
                size_bytes=512,
                upload_status=FileUploadStatus.AVAILABLE,
                scan_status=FileScanStatus.CLEAN,
                uploaded_by_membership_id=uploaded_by_membership_id,
            ),
        )

    def test_m61_pg16_schema_rls_composite_fks_immutability_and_quota(self) -> None:
        """Exercise all M6.1 PG16 security, FK, constraint & quota invariants."""
        tag = generate_uuid7().hex[-10:]
        today = date(2026, 12, 15)
        now = timezone.now()

        # 1 & 2 & 17(catalog): Migrations, non-bypassrls runtime role & FORCE RLS
        applied = set(
            MigrationRecorder.Migration.objects.filter(app="industryops").values_list(
                "name", flat=True
            )
        )
        assert {
            "0001_initial",
            "0002_industryops_constraints_rls_and_triggers",
        } <= applied

        with connection.cursor() as cur:
            cur.execute("SELECT current_user;")
            assert cur.fetchone()[0] == "labops_app"

            cur.execute(
                "SELECT rolsuper, rolbypassrls FROM pg_roles "
                "WHERE rolname = 'labops_app';"
            )
            assert cur.fetchone() == (False, False)

            for tbl in INDUSTRYOPS_TABLES:
                cur.execute(
                    "SELECT c.relrowsecurity, c.relforcerowsecurity "
                    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'public' AND c.relname = %s;",
                    [tbl],
                )
                assert cur.fetchone() == (True, True), f"FORCE RLS missing on {tbl}"

            cur.execute(
                "SELECT policyname, cmd, permissive "
                "FROM pg_policies "
                "WHERE schemaname = 'public' AND tablename = 'mou_status_history';"
            )
            hist_policies = {(r[0], r[1], r[2]) for r in cur.fetchall()}
            assert hist_policies == {
                ("app_role_base_select", "SELECT", "PERMISSIVE"),
                ("app_role_base_insert", "INSERT", "PERMISSIVE"),
                ("tenant_isolation_policy", "ALL", "RESTRICTIVE"),
            }

            cur.execute(
                "SELECT "
                "  has_table_privilege('labops_app', 'mou_status_history', 'SELECT'), "
                "  has_table_privilege('labops_app', 'mou_status_history', 'INSERT'), "
                "  has_table_privilege('labops_app', 'mou_status_history', 'UPDATE'), "
                "  has_table_privilege('labops_app', 'mou_status_history', 'DELETE'), "
                "  has_table_privilege('labops_app', 'mou_status_history', 'TRUNCATE');"
            )
            assert cur.fetchone() == (True, True, False, False, False)

            cur.execute(
                "SELECT t.tgenabled, p.proname "
                "FROM pg_trigger t "
                "JOIN pg_class c ON c.oid = t.tgrelid "
                "JOIN pg_proc p ON p.oid = t.tgfoid "
                "WHERE c.relname = 'mou_status_history' "
                "  AND t.tgname = 'trg_mou_status_history_immutable' "
                "  AND NOT t.tgisinternal;"
            )
            trg_row = cur.fetchone()
            assert trg_row is not None
            assert trg_row[0] in ("O", "A")
            assert trg_row[1] == "prevent_immutable_mutation"

        # Seed isolated Tenant A and Tenant B hierarchies + ResearchOps parents
        with platform_admin_db_context():
            tenant_a = Tenant.objects.create(
                name=f"M61 Alpha {tag}",
                slug=f"m61-alpha-{tag}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name="Alpha Tech Univ",
                billing_email=f"m61-a-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M61 Beta {tag}",
                slug=f"m61-beta-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Beta Institute",
                billing_email=f"m61-b-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])
        provision_subscription_for_tenant(
            tenant_id=tenant_a.id, initial_status=SubscriptionStatus.ACTIVE
        )
        provision_subscription_for_tenant(
            tenant_id=tenant_b.id, initial_status=SubscriptionStatus.ACTIVE
        )

        u_a = self._mk_user(tag, "a", "Officer Alpha")
        u_a_owner = self._mk_user(tag, "aown", "Owner Temp")
        u_a_mentor = self._mk_user(tag, "amen", "Mentor Temp")
        u_a_hist = self._mk_user(tag, "ahist", "History Actor")
        u_b = self._mk_user(tag, "b", "Officer Beta")

        with tenant_context(tenant_a.id):
            roles_a = seed_tenant_default_roles(tenant_id=tenant_a.id).roles_by_slug
            c_north = Campus.objects.create(
                tenant_id=tenant_a.id,
                name="North Campus",
                code="NORTH",
                is_default=True,
            )
            c_south = Campus.objects.create(
                tenant_id=tenant_a.id,
                name="South Campus",
                code="SOUTH",
                is_default=False,
            )
            d_ece = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c_north.id, name="ECE", code="ECE"
            )
            d_south = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c_south.id, name="PHY", code="PHY"
            )
            m_a = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_a,
                primary_campus_id=c_north.id,
                primary_department_id=d_ece.id,
                scope_level=ScopeLevel.TENANT,
                employee_code=f"A-{tag}",
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_a.id,
                role_id=roles_a["industry_relations_officer"].id,
            )
            # Disposable memberships to isolate RESTRICT vs SET NULL deletion checks
            m_temp_owner = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_a_owner,
                primary_campus_id=c_north.id,
                primary_department_id=d_ece.id,
                scope_level=ScopeLevel.DEPARTMENT,
                employee_code=f"AO-{tag}",
            )
            m_temp_mentor = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_a_mentor,
                primary_campus_id=c_north.id,
                primary_department_id=d_ece.id,
                scope_level=ScopeLevel.DEPARTMENT,
                employee_code=f"AM-{tag}",
            )
            m_hist_actor = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_a_hist,
                primary_campus_id=c_north.id,
                primary_department_id=d_ece.id,
                scope_level=ScopeLevel.DEPARTMENT,
                employee_code=f"AH-{tag}",
            )

            fr_signed_temp = self._mk_file_record(
                tenant_id=tenant_a.id, filename="mou-signed.pdf"
            )
            fr_cert_temp = self._mk_file_record(
                tenant_id=tenant_a.id, filename="intern-cert.pdf"
            )
            fr_ind_doc = self._mk_file_record(
                tenant_id=tenant_a.id, filename="company-deck.pdf"
            )

            student_a = StudentProfile.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c_north.id,
                department_id=d_ece.id,
                roll_number=f"26EC{tag[:4]}",
                full_name="Meera Nair",
                program="B.Tech ECE",
                status=StudentProfileStatus.ACTIVE,
            )
            res_proj_a = ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c_north.id,
                department_id=d_ece.id,
                project_code=f"RES-{tag[:6]}",
                title="Photonics Core",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_a.id,
                created_by_membership_id=m_a.id,
                start_date=today,
                status=ResearchProjectStatus.APPROVED,
            )
            pub_a = Publication.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c_north.id,
                department_id=d_ece.id,
                title="Joint Silicon Photonics Paper",
                publication_type=PublicationType.JOURNAL,
                venue_name="IEEE",
                doi=f"10.1109/m61.{tag}",
                publication_year=2026,
                verification_status=VerificationStatus.VERIFIED,
                verified_by_membership_id=m_a.id,
                verified_at=now,
                created_by_membership_id=m_a.id,
            )
            patent_a = Patent.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c_north.id,
                department_id=d_ece.id,
                title="Joint Array Patent",
                application_number=f"APP-{tag}",
                jurisdiction="IN",
                filing_date=today,
                status=PatentStatus.FILED,
                verification_status=VerificationStatus.VERIFIED,
                lead_inventor_membership_id=m_a.id,
                created_by_membership_id=m_a.id,
                verified_by_membership_id=m_a.id,
                verified_at=now,
            )

            # Seed ALL 13 IndustryOps tables in Tenant A
            comp_a = Company.objects.create(
                tenant_id=tenant_a.id,
                name="Acme Robotics Pvt Ltd",
                industry_sector="Robotics",
                city="Bengaluru",
                status=CompanyStatus.ACTIVE,
                owner_membership_id=m_temp_owner.id,
            )
            comp_a_prospect = Company.objects.create(
                tenant_id=tenant_a.id,
                name="Beta Sensors Prospect",
                status=CompanyStatus.PROSPECT,
            )
            Company.objects.create(
                tenant_id=tenant_a.id,
                name="Dormant Partner Co",
                status=CompanyStatus.INACTIVE,
            )
            contact_a = CompanyContact.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_a.id,
                full_name="Rohan Kapoor",
                email="rohan@acme.example.com",
                is_primary=True,
                is_active=True,
            )
            inter_a = CompanyInteraction.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_a.id,
                contact_id=contact_a.id,
                interaction_type=InteractionType.MEETING,
                subject="Initial MoU Discussion",
                occurred_at=now,
                logged_by_membership_id=m_a.id,
            )
            mou_a = MouAgreement.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_a.id,
                campus_id=c_north.id,
                department_id=d_ece.id,
                reference_number="MOU-2026-001",
                title="Robotics Excellence Center",
                start_date=today,
                end_date=today + timedelta(days=365),
                renewal_status=MouRenewalStatus.NOT_STARTED,
                status=MouStatus.ACTIVE,
                signed_document_id=fr_signed_temp.id,
                created_by_membership_id=m_a.id,
            )
            # Isolate fk_mou_hist_mou and fk_mou_hist_changed_by on dedicated MoU
            mou_hist_only = MouAgreement.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_a_prospect.id,
                campus_id=c_north.id,
                department_id=d_ece.id,
                reference_number="MOU-2026-HIST",
                title="History Lock Verification",
                start_date=today,
                status=MouStatus.DRAFT,
                created_by_membership_id=m_a.id,
            )
            # Third MoU verifying campus set & department null is valid
            MouAgreement.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_a_prospect.id,
                campus_id=c_north.id,
                department_id=None,
                reference_number="MOU-2026-CAMP",
                title="Campus Wide MoU",
                start_date=today,
                status=MouStatus.DRAFT,
                created_by_membership_id=m_a.id,
            )
            hist_a = MouStatusHistory.objects.create(
                tenant_id=tenant_a.id,
                mou_id=mou_hist_only.id,
                from_status=MouStatus.DRAFT,
                to_status=MouStatus.ACTIVE,
                changed_by_membership_id=m_hist_actor.id,
                remarks="Approved by dean",
            )
            opp_a = InternshipOpportunity.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_a.id,
                mou_id=mou_a.id,
                department_id=d_ece.id,
                title="ROS2 Robotics Intern",
                openings_count=2,
                stipend_paise=2_500_000,
                application_deadline=today + timedelta(days=20),
                source_channel=InternshipSourceChannel.INTERNAL_OFFICER,
                status=InternshipOpportunityStatus.OPEN,
                created_by_membership_id=m_a.id,
            )
            app_a = InternshipApplication.objects.create(
                tenant_id=tenant_a.id,
                opportunity_id=opp_a.id,
                student_profile_id=student_a.id,
                status=InternshipApplicationStatus.SELECTED,
                recorded_by_membership_id=m_a.id,
            )
            si_a = StudentInternship.objects.create(
                tenant_id=tenant_a.id,
                student_profile_id=student_a.id,
                company_id=comp_a.id,
                opportunity_id=opp_a.id,
                application_id=app_a.id,
                faculty_mentor_membership_id=m_temp_mentor.id,
                role_title="Robotics Intern",
                start_date=today,
                status=StudentInternshipStatus.OFFERED,
                certificate_file_id=fr_cert_temp.id,
            )
            visit_a = FacultyIndustryVisit.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_a.id,
                department_id=d_ece.id,
                lead_faculty_membership_id=m_a.id,
                visit_date=today,
                purpose="Inspect test track",
                participant_count=4,
                status=IndustryVisitStatus.PLANNED,
            )
            spon_a = SponsoredProject.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_a.id,
                mou_id=mou_a.id,
                research_project_id=res_proj_a.id,
                title="Autonomous SLAM Grant",
                sponsorship_amount_paise=500_000_00,
                start_date=today,
                status=SponsoredProjectStatus.ACTIVE,
                managed_by_membership_id=m_a.id,
            )
            sess_a = ExpertSession.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_a.id,
                department_id=d_ece.id,
                speaker_name="Dr. Meera Iyer",
                speaker_designation="Principal Architect",
                topic="Edge Sensor Fusion",
                session_date=today + timedelta(days=5),
                attendee_count=85,
                status=ExpertSessionStatus.SCHEDULED,
                coordinator_membership_id=m_a.id,
            )
            out_a = CollaborationOutcome.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_a.id,
                sponsored_project_id=spon_a.id,
                mou_id=mou_a.id,
                research_project_id=res_proj_a.id,
                publication_id=pub_a.id,
                patent_id=patent_a.id,
                outcome_type=CollaborationOutcomeType.JOINT_PATENT,
                title="Filed LiDAR Calibration Patent",
                achieved_date=today,
                recorded_by_membership_id=m_a.id,
            )
            ind_doc_a = IndustryDocument.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_a.id,
                mou_id=mou_a.id,
                sponsored_project_id=spon_a.id,
                file_record_id=fr_ind_doc.id,
                title="Joint Execution Playbook",
            )

        # Seed isolated Tenant B records
        with tenant_context(tenant_b.id):
            roles_b = seed_tenant_default_roles(tenant_id=tenant_b.id).roles_by_slug
            cb = Campus.objects.create(
                tenant_id=tenant_b.id, name="Beta Main", code="BETA", is_default=True
            )
            db_ = Department.objects.create(
                tenant_id=tenant_b.id, campus_id=cb.id, name="MECH", code="MECH"
            )
            m_b = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=u_b,
                primary_campus_id=cb.id,
                primary_department_id=db_.id,
                scope_level=ScopeLevel.TENANT,
                employee_code=f"B-{tag}",
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership_id=m_b.id,
                role_id=roles_b["institution_owner"].id,
            )
            fr_b = self._mk_file_record(tenant_id=tenant_b.id, filename="beta-doc.pdf")
            student_b = StudentProfile.objects.create(
                tenant_id=tenant_b.id,
                campus_id=cb.id,
                department_id=db_.id,
                roll_number=f"26ME{tag[:4]}",
                full_name="Beta Student",
                status=StudentProfileStatus.ACTIVE,
            )
            res_proj_b = ResearchProject.objects.create(
                tenant_id=tenant_b.id,
                campus_id=cb.id,
                department_id=db_.id,
                project_code=f"RESB-{tag[:5]}",
                title="Beta Project",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_b.id,
                created_by_membership_id=m_b.id,
            )
            pub_b = Publication.objects.create(
                tenant_id=tenant_b.id,
                campus_id=cb.id,
                department_id=db_.id,
                title="Beta Pub",
                publication_type=PublicationType.JOURNAL,
                venue_name="ASME",
                doi="",
                publication_year=2026,
                created_by_membership_id=m_b.id,
            )
            patent_b = Patent.objects.create(
                tenant_id=tenant_b.id,
                campus_id=cb.id,
                department_id=db_.id,
                title="Beta Patent",
                application_number=f"APPB-{tag}",
                jurisdiction="IN",
                filing_date=today,
                created_by_membership_id=m_b.id,
            )
            # Same normalized company name & MoU reference MUST be allowed in Tenant B
            comp_b = Company.objects.create(
                tenant_id=tenant_b.id,
                name="  aCmE roBoTiCs PvT lTd ",
                status=CompanyStatus.PROSPECT,
                owner_membership_id=m_b.id,
            )
            Company.objects.create(
                tenant_id=tenant_b.id,
                name="Beta Inactive Co",
                status=CompanyStatus.INACTIVE,
            )
            mou_b = MouAgreement.objects.create(
                tenant_id=tenant_b.id,
                company_id=comp_b.id,
                campus_id=cb.id,
                department_id=db_.id,
                reference_number="  mou-2026-001 ",
                title="Beta MoU",
                start_date=today,
                status=MouStatus.ACTIVE,
                created_by_membership_id=m_b.id,
            )
            CompanyInteraction.objects.create(
                tenant_id=tenant_b.id,
                company_id=comp_b.id,
                interaction_type=InteractionType.CALL,
                subject="Beta Intro",
                occurred_at=now,
                logged_by_membership_id=m_b.id,
            )

        # 3. Missing tenant context fails closed: 0 rows returned, INSERT rejected
        with connection.cursor() as cur:
            cur.execute("RESET app.current_tenant_id;")
            for tbl in INDUSTRYOPS_TABLES:
                count_query = sql.SQL("SELECT COUNT(*) FROM {};").format(
                    sql.Identifier(tbl)
                )
                cur.execute(count_query)
                assert cur.fetchone()[0] == 0, f"Leak without context on {tbl}"

            with pytest.raises(DatabaseError), transaction.atomic():
                cur.execute(
                    "INSERT INTO companies "
                    "(id, tenant_id, created_at, updated_at, name, status) "
                    "VALUES (%s, %s, NOW(), NOW(), 'NoCtx Co', 'PROSPECT');",
                    [generate_uuid7(), tenant_a.id],
                )

            with pytest.raises(DatabaseError), transaction.atomic():
                cur.execute("SET LOCAL app.current_tenant_id = '';")
                cur.execute(
                    "INSERT INTO companies "
                    "(id, tenant_id, created_at, updated_at, name, status) "
                    "VALUES (%s, %s, NOW(), NOW(), 'EmptyCtx Co', 'PROSPECT');",
                    [generate_uuid7(), tenant_a.id],
                )

        # 4 & 5. Tenant A vs B isolation & cross-tenant raw SQL write blocks
        with tenant_context(tenant_a.id):
            assert Company.objects.for_tenant(tenant_a.id).count() == 3
            assert MouAgreement.objects.for_tenant(tenant_a.id).count() == 3
            assert CompanyContact.objects.for_tenant(tenant_a.id).count() == 1
            assert CompanyInteraction.objects.for_tenant(tenant_a.id).count() == 1
            assert MouStatusHistory.objects.for_tenant(tenant_a.id).count() == 1
            assert InternshipOpportunity.objects.for_tenant(tenant_a.id).count() == 1
            assert InternshipApplication.objects.for_tenant(tenant_a.id).count() == 1
            assert StudentInternship.objects.for_tenant(tenant_a.id).count() == 1
            assert FacultyIndustryVisit.objects.for_tenant(tenant_a.id).count() == 1
            assert SponsoredProject.objects.for_tenant(tenant_a.id).count() == 1
            assert ExpertSession.objects.for_tenant(tenant_a.id).count() == 1
            assert CollaborationOutcome.objects.for_tenant(tenant_a.id).count() == 1
            assert IndustryDocument.objects.for_tenant(tenant_a.id).count() == 1
            assert (
                not Company.objects.for_tenant(tenant_a.id)
                .filter(id=comp_b.id)
                .exists()
            )
            assert (
                not MouAgreement.objects.for_tenant(tenant_a.id)
                .filter(id=mou_b.id)
                .exists()
            )

            with connection.cursor() as cur:
                # Cross-tenant raw INSERT fails WITH CHECK
                with pytest.raises(DatabaseError), transaction.atomic():
                    cur.execute(
                        "INSERT INTO companies "
                        "(id, tenant_id, created_at, updated_at, name, status) "
                        "VALUES (%s, %s, NOW(), NOW(), 'CrossCo', 'PROSPECT');",
                        [generate_uuid7(), tenant_b.id],
                    )
                # Cross-tenant raw UPDATE/DELETE hits 0 rows under RLS
                cur.execute(
                    "UPDATE companies SET city = 'Hacked' WHERE id = %s;", [comp_b.id]
                )
                assert cur.rowcount == 0
                cur.execute("DELETE FROM companies WHERE id = %s;", [comp_b.id])
                assert cur.rowcount == 0
                cur.execute("DELETE FROM mou_agreements WHERE id = %s;", [mou_b.id])
                assert cur.rowcount == 0

        with tenant_context(tenant_b.id):
            assert Company.objects.for_tenant(tenant_b.id).count() == 2
            assert MouAgreement.objects.for_tenant(tenant_b.id).count() == 1
            assert (
                not Company.objects.for_tenant(tenant_b.id)
                .filter(id=comp_a.id)
                .exists()
            )
            assert SponsoredProject.objects.for_tenant(tenant_b.id).count() == 0

            # 18. M6-PO-04 quota under Tenant B (1 PROSPECT, 1 INACTIVE -> 1)
            assert count_billable_companies(tenant_id=tenant_b.id) == 1
            assert (
                resolve_entitlement_usage(
                    tenant_id=tenant_b.id,
                    entitlement_key=EntitlementKey.MAX_COMPANIES,
                )
                == 1
            )

        # 6 - 18 under Tenant A context
        with tenant_context(tenant_a.id):
            # 18. M6-PO-04 quota under Tenant A (1 ACTIVE, 1 PROSPECT, 1 INACTIVE)
            assert count_billable_companies(tenant_id=tenant_a.id) == 2
            assert (
                resolve_entitlement_usage(
                    tenant_id=tenant_a.id,
                    entitlement_key=EntitlementKey.MAX_COMPANIES,
                )
                == 2
            )
            comp_a_prospect.status = CompanyStatus.INACTIVE
            comp_a_prospect.save(update_fields=["status", "updated_at"])
            assert count_billable_companies(tenant_id=tenant_a.id) == 1
            comp_a_prospect.status = CompanyStatus.PROSPECT
            comp_a_prospect.save(update_fields=["status", "updated_at"])

            # 6. Cross-tenant composite FKs rejected by PG
            cross_fk_attempts: tuple[Callable[[], Any], ...] = (
                lambda: CompanyContact.objects.create(
                    tenant_id=tenant_a.id,
                    company_id=comp_b.id,
                    full_name="Cross Contact",
                ),
                lambda: MouAgreement.objects.create(
                    tenant_id=tenant_a.id,
                    company_id=comp_a.id,
                    campus_id=cb.id,
                    reference_number="MOU-X-CAMP",
                    title="Cross Campus",
                    start_date=today,
                    created_by_membership_id=m_a.id,
                ),
                lambda: CompanyInteraction.objects.create(
                    tenant_id=tenant_a.id,
                    company_id=comp_a.id,
                    interaction_type=InteractionType.CALL,
                    subject="Cross Member",
                    occurred_at=now,
                    logged_by_membership_id=m_b.id,
                ),
                lambda: IndustryDocument.objects.create(
                    tenant_id=tenant_a.id,
                    company_id=comp_a.id,
                    file_record_id=fr_b.id,
                    title="Cross Doc",
                ),
                lambda: InternshipApplication.objects.create(
                    tenant_id=tenant_a.id,
                    opportunity_id=opp_a.id,
                    student_profile_id=student_b.id,
                    recorded_by_membership_id=m_a.id,
                ),
                lambda: SponsoredProject.objects.create(
                    tenant_id=tenant_a.id,
                    company_id=comp_a.id,
                    research_project_id=res_proj_b.id,
                    title="Cross ResProj",
                    sponsorship_amount_paise=100,
                    managed_by_membership_id=m_a.id,
                ),
                lambda: CollaborationOutcome.objects.create(
                    tenant_id=tenant_a.id,
                    company_id=comp_a.id,
                    publication_id=pub_b.id,
                    outcome_type=CollaborationOutcomeType.JOINT_PUBLICATION,
                    title="Cross Pub",
                    achieved_date=today,
                    recorded_by_membership_id=m_a.id,
                ),
                lambda: CollaborationOutcome.objects.create(
                    tenant_id=tenant_a.id,
                    company_id=comp_a.id,
                    patent_id=patent_b.id,
                    outcome_type=CollaborationOutcomeType.JOINT_PATENT,
                    title="Cross Pat",
                    achieved_date=today,
                    recorded_by_membership_id=m_a.id,
                ),
            )
            for attempt in cross_fk_attempts:
                with pytest.raises(IntegrityError), transaction.atomic():
                    attempt()

            # 7. Cross-campus MouAgreement (c_north + d_south) rejected
            with pytest.raises(IntegrityError), transaction.atomic():
                MouAgreement.objects.create(
                    tenant_id=tenant_a.id,
                    company_id=comp_a.id,
                    campus_id=c_north.id,
                    department_id=d_south.id,
                    reference_number="MOU-BAD-CAMPUS-DEPT",
                    title="Mismatched Campus Dept",
                    start_date=today,
                    created_by_membership_id=m_a.id,
                )

            # 9. Company normalized name uniqueness within same tenant
            with pytest.raises(IntegrityError), transaction.atomic():
                Company.objects.create(
                    tenant_id=tenant_a.id,
                    name="  aCmE roBoTiCs PvT lTd ",
                    status=CompanyStatus.PROSPECT,
                )

            # 10. CompanyContact partial primary uniqueness (1 active primary/company)
            with pytest.raises(IntegrityError), transaction.atomic():
                CompanyContact.objects.create(
                    tenant_id=tenant_a.id,
                    company_id=comp_a.id,
                    full_name="Second Active Primary",
                    is_primary=True,
                    is_active=True,
                )
            # Inactive primary & non-primary contacts allowed alongside active primary
            CompanyContact.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_a.id,
                full_name="Inactive Primary",
                is_primary=True,
                is_active=False,
            )
            CompanyContact.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_a.id,
                full_name="Secondary Active",
                is_primary=False,
                is_active=True,
            )

            # 11. MoU normalized reference uniqueness, non-blank check & date check
            with pytest.raises(IntegrityError), transaction.atomic():
                MouAgreement.objects.create(
                    tenant_id=tenant_a.id,
                    company_id=comp_a.id,
                    reference_number="  mou-2026-001 ",
                    title="Dup Case/Space Ref",
                    start_date=today,
                    created_by_membership_id=m_a.id,
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                MouAgreement.objects.create(
                    tenant_id=tenant_a.id,
                    company_id=comp_a.id,
                    reference_number="   ",
                    title="Blank Ref",
                    start_date=today,
                    created_by_membership_id=m_a.id,
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                MouAgreement.objects.create(
                    tenant_id=tenant_a.id,
                    company_id=comp_a.id,
                    reference_number="MOU-BAD-DATES",
                    title="Backwards Dates",
                    start_date=today,
                    end_date=today - timedelta(days=1),
                    created_by_membership_id=m_a.id,
                )

            # 12. InternshipOpportunity DB check constraints
            with pytest.raises(IntegrityError), transaction.atomic():
                InternshipOpportunity.objects.create(
                    tenant_id=tenant_a.id,
                    company_id=comp_a.id,
                    title="Zero Openings",
                    openings_count=0,
                    created_by_membership_id=m_a.id,
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                InternshipOpportunity.objects.create(
                    tenant_id=tenant_a.id,
                    company_id=comp_a.id,
                    title="Negative Stipend",
                    openings_count=1,
                    stipend_paise=-1,
                    created_by_membership_id=m_a.id,
                )

            # 13. InternshipApplication (tenant_id, opportunity_id, student_profile_id)
            with pytest.raises(IntegrityError), transaction.atomic():
                InternshipApplication.objects.create(
                    tenant_id=tenant_a.id,
                    opportunity_id=opp_a.id,
                    student_profile_id=student_a.id,
                    recorded_by_membership_id=m_a.id,
                )

            # 14. StudentInternship partial unique on non-NULL application_id
            StudentInternship.objects.create(
                tenant_id=tenant_a.id,
                student_profile_id=student_a.id,
                company_id=comp_a.id,
                role_title="Direct Placement 1",
                start_date=today,
            )
            StudentInternship.objects.create(
                tenant_id=tenant_a.id,
                student_profile_id=student_a.id,
                company_id=comp_a_prospect.id,
                role_title="Direct Placement 2",
                start_date=today,
            )
            with pytest.raises(IntegrityError), transaction.atomic():
                StudentInternship.objects.create(
                    tenant_id=tenant_a.id,
                    student_profile_id=student_a.id,
                    company_id=comp_a.id,
                    opportunity_id=opp_a.id,
                    application_id=app_a.id,
                    role_title="Dup App Conversion",
                    start_date=today,
                )

            # 15. SponsoredProject positive >0 amount & research link uniqueness
            for invalid_amt in (0, -500):
                with pytest.raises(IntegrityError), transaction.atomic():
                    SponsoredProject.objects.create(
                        tenant_id=tenant_a.id,
                        company_id=comp_a.id,
                        title=f"Bad Amt {invalid_amt}",
                        sponsorship_amount_paise=invalid_amt,
                        managed_by_membership_id=m_a.id,
                    )
            # Standalone sponsored projects (research_project_id=None) allow multiples
            SponsoredProject.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_a.id,
                title="Standalone Grant 1",
                sponsorship_amount_paise=100_000,
                managed_by_membership_id=m_a.id,
            )
            SponsoredProject.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_a.id,
                title="Standalone Grant 2",
                sponsorship_amount_paise=200_000,
                managed_by_membership_id=m_a.id,
            )
            with pytest.raises(IntegrityError), transaction.atomic():
                SponsoredProject.objects.create(
                    tenant_id=tenant_a.id,
                    company_id=comp_a.id,
                    research_project_id=res_proj_a.id,
                    title="Dup Research Link",
                    sponsorship_amount_paise=300_000,
                    managed_by_membership_id=m_a.id,
                )

            # 16. IndustryDocument target check constraint
            with pytest.raises(IntegrityError), transaction.atomic():
                IndustryDocument.objects.create(
                    tenant_id=tenant_a.id,
                    file_record_id=fr_ind_doc.id,
                    title="Unattached Doc",
                )

            # 17(runtime). mou_status_history UPDATE/DELETE/TRUNCATE rejected
            with connection.cursor() as cur:
                for sql_stmt, params in (
                    (
                        "UPDATE mou_status_history SET remarks = 'Tamper' "
                        "WHERE id = %s;",
                        [hist_a.id],
                    ),
                    ("DELETE FROM mou_status_history WHERE id = %s;", [hist_a.id]),
                    ("TRUNCATE TABLE mou_status_history;", []),
                ):
                    with pytest.raises(DatabaseError), transaction.atomic():
                        cur.execute(sql_stmt, params)

            # 8. FK deletion semantics: RESTRICT blocks vs SET NULL keeps tenant_id
            with connection.cursor() as cur:
                # RESTRICT assertions
                for restrict_sql, param in (
                    ("DELETE FROM companies WHERE id = %s;", comp_a.id),
                    ("DELETE FROM file_records WHERE id = %s;", fr_ind_doc.id),
                    ("DELETE FROM mou_agreements WHERE id = %s;", mou_hist_only.id),
                    ("DELETE FROM memberships WHERE id = %s;", m_hist_actor.id),
                    ("DELETE FROM student_profiles WHERE id = %s;", student_a.id),
                    ("DELETE FROM research_projects WHERE id = %s;", res_proj_a.id),
                    ("DELETE FROM publications WHERE id = %s;", pub_a.id),
                    ("DELETE FROM patents WHERE id = %s;", patent_a.id),
                ):
                    with pytest.raises(IntegrityError), transaction.atomic():
                        cur.execute(restrict_sql, [param])

                # SET NULL (<col>) assertions preserving row & tenant_id
                cur.execute("DELETE FROM memberships WHERE id = %s;", [m_temp_owner.id])
                cur.execute(
                    "DELETE FROM file_records WHERE id = %s;", [fr_signed_temp.id]
                )
                cur.execute(
                    "DELETE FROM memberships WHERE id = %s;", [m_temp_mentor.id]
                )
                cur.execute(
                    "DELETE FROM file_records WHERE id = %s;", [fr_cert_temp.id]
                )

            comp_a.refresh_from_db()
            mou_a.refresh_from_db()
            si_a.refresh_from_db()
            assert comp_a.tenant_id == tenant_a.id
            assert comp_a.owner_membership_id is None
            assert mou_a.tenant_id == tenant_a.id
            assert mou_a.signed_document_id is None
            assert si_a.tenant_id == tenant_a.id
            assert si_a.faculty_mentor_membership_id is None
            assert si_a.certificate_file_id is None

            # Verify seeded leaf records remain intact under tenant A
            assert inter_a.id is not None
            assert visit_a.id is not None
            assert sess_a.id is not None
            assert out_a.id is not None
            assert ind_doc_a.id is not None
