"""Real PostgreSQL 16 integration, FORCE RLS & immutability tests for M5.1."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, cast

import pytest
from django.db import (
    DatabaseError,
    IntegrityError,
    connection,
    connections,
    transaction,
)
from django.test import TransactionTestCase
from django.utils import timezone
from psycopg import sql

from apps.accounts.models import User
from apps.audit.models import AppendOnlyViolationError, AuditLog
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    QuotaExceededError,
    ValidationDomainError,
)
from apps.core.models import generate_uuid7
from apps.core.tenancy import tenant_context
from apps.documents.models import DocumentModule, FileRecord, FileUploadStatus
from apps.documents.services import (
    DocumentAuthorizationContext,
    get_module_document_authorizer,
)
from apps.organizations.models import (
    Campus,
    Department,
    InstitutionType,
    Membership,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.outbox.models import OutboxEvent
from apps.permissions.evaluator import ScopeResolver
from apps.permissions.models import MembershipRole, Role
from apps.researchops.enums import (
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
from apps.researchops.exceptions import DuplicateResourceError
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
from apps.researchops.quota_guards import assert_research_project_quota
from apps.researchops.services import (
    add_project_member,
    assign_project_guide,
    create_research_funding,
    get_funding_balance_summary,
    record_funding_transaction,
    transition_research_project_status,
)
from apps.subscriptions.models import (
    EntitlementKey,
    SubscriptionEntitlement,
    SubscriptionStatus,
)
from apps.subscriptions.services import provision_subscription_for_tenant
from config.db_routers import platform_admin_db_context
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)

ALL_RESEARCHOPS_TABLES: tuple[str, ...] = (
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
)


def _assert_table_count(table_name: str, expected: int) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            sql.SQL("SELECT COUNT(*) FROM {};").format(sql.Identifier(table_name))
        )
        row = cursor.fetchone()
        assert row is not None
        assert row[0] == expected, (
            f"Expected {expected} rows on {table_name}, got {row[0]}"
        )


@pytest.mark.postgres_rls
class TestPhase5M51PostgresIntegration(TransactionTestCase):
    """Verify M5.1 15-table FORCE RLS, composite FKs, immutability & services."""

    databases = {"default", "platform_admin"}

    def _fixture_teardown(self) -> None:
        assert_disposable_postgres_test_environment(check_live_db_name=True)
        tenant_ids = getattr(self, "_cleanup_tenants", [])
        if tenant_ids:
            with platform_admin_db_context():
                Tenant.objects.filter(id__in=tenant_ids).update(
                    status=TenantStatus.TERMINATED
                )
        for conn in connections.all():
            conn.close()

    def test_m51_rls_composite_fks_checks_and_immutability(self) -> None:
        """Verify all 15 FORCE RLS rules, cross-tenant FKs, SET NULL & immutability."""
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            {alias: connections[alias] for alias in ("default", "platform_admin")},
            expected_test_db_name=expected_db,
        )
        self._cleanup_tenants: list[uuid.UUID] = []

        # 1. Verify PG16 catalog: FORCE RLS on 15 tables, append-only & triggers
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relname = ANY(%s);
                """,
                [list(ALL_RESEARCHOPS_TABLES)],
            )
            rls_map = {
                row[0]: (bool(row[1]), bool(row[2])) for row in cursor.fetchall()
            }
            assert rls_map == dict.fromkeys(ALL_RESEARCHOPS_TABLES, (True, True))

            cursor.execute(
                """
                SELECT tgname
                FROM pg_trigger
                WHERE tgname IN (
                    'trg_project_status_history_immutable',
                    'trg_funding_transactions_immutable'
                )
                  AND NOT tgisinternal;
                """
            )
            assert len(cursor.fetchall()) == 2

            for imm_tbl in ("project_status_history", "funding_transactions"):
                cursor.execute(
                    """
                    SELECT has_table_privilege('labops_app', %s, 'SELECT'),
                           has_table_privilege('labops_app', %s, 'INSERT'),
                           has_table_privilege('labops_app', %s, 'UPDATE'),
                           has_table_privilege('labops_app', %s, 'DELETE');
                    """,
                    [imm_tbl, imm_tbl, imm_tbl, imm_tbl],
                )
                priv_row = cursor.fetchone()
                assert priv_row == (True, True, False, False)

        # Outside tenant_context: INSERT blocked by FORCE RLS
        with (
            pytest.raises(DatabaseError),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute(
                """
                INSERT INTO research_milestones
                    (id, tenant_id, created_at, updated_at, research_project_id,
                     title, description, due_date, status, sort_order)
                VALUES (
                    %s, %s, now(), now(), %s, 'Blocked', '', '2026-12-31', 'PENDING', 0
                );
                """,
                [str(generate_uuid7()), str(generate_uuid7()), str(generate_uuid7())],
            )

        tag = generate_uuid7().hex[-10:]
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            tenant_a = Tenant.objects.create(
                name=f"M51 Alpha {tag}",
                slug=f"m51-alpha-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Alpha Trust",
                billing_email=f"m51-a-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M51 Beta {tag}",
                slug=f"m51-beta-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Beta Trust",
                billing_email=f"m51-b-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])

        user_a1 = User.objects.create_user(
            email=f"m51-a1-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="Alpha PI",
        )
        user_a2 = User.objects.create_user(
            email=f"m51-a2-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="Alpha Guide",
        )
        user_b1 = User.objects.create_user(
            email=f"m51-b1-{tag}@labops.internal",
            password="UserBPass!2026",
            full_name="Beta PI",
        )

        # 2. Populate Tenant A cleanly & exercise all constraints
        with tenant_context(tenant_a.id):
            c_a1 = Campus.objects.create(
                tenant_id=tenant_a.id, name="Main", code="MAIN", is_default=True
            )
            c_a2 = Campus.objects.create(
                tenant_id=tenant_a.id, name="South", code="SOUTH", is_default=False
            )
            d_a1 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c_a1.id, name="ECE", code="ECE"
            )
            d_a2 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c_a2.id, name="CSE", code="CSE"
            )
            m_a1 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=user_a1,
                primary_campus_id=c_a1.id,
                primary_department_id=d_a1.id,
            )
            m_a2 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=user_a2,
                primary_campus_id=c_a1.id,
                primary_department_id=d_a1.id,
            )
            file_a = FileRecord.objects.create(
                tenant_id=tenant_a.id,
                module=DocumentModule.RESEARCHOPS,
                original_filename="m51-proposal.pdf",
                s3_key=f"tenants/{tenant_a.id}/researchops/project/m51-{tag}.pdf",
                mime_type="application/pdf",
                size_bytes=2048,
                upload_status=FileUploadStatus.AVAILABLE,
                uploaded_by_membership_id=m_a1.id,
            )
            fac_a = FacultyProfile.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_a1.id,
                campus_id=c_a1.id,
                department_id=d_a1.id,
                designation="Professor",
                research_areas=["VLSI"],
            )
            stu_a = StudentProfile.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c_a1.id,
                department_id=d_a1.id,
                roll_number=f"24EC-{tag[:4]}",
                full_name="Ananya Sharma",
                status=StudentProfileStatus.ACTIVE,
                current_semester=5,
            )
            proj_a1 = ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c_a1.id,
                department_id=d_a1.id,
                project_code=f"RP-A1-{tag[:4]}",
                title="Edge Sensor Network",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_a1.id,
                created_by_membership_id=m_a1.id,
                status=ResearchProjectStatus.APPROVED,
            )
            proj_a2 = ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c_a1.id,
                department_id=d_a1.id,
                project_code=f"IN-A2-{tag[:4]}",
                title="Autonomous Drone",
                project_type=ResearchProjectType.INNOVATION,
                principal_investigator_id=m_a1.id,
                created_by_membership_id=m_a1.id,
                status=ResearchProjectStatus.IN_PROGRESS,
            )

            # Cross-campus department FK rejection
            with pytest.raises(IntegrityError), transaction.atomic():
                StudentProfile.objects.create(
                    tenant_id=tenant_a.id,
                    campus_id=c_a1.id,
                    department_id=d_a2.id,
                    roll_number="CROSS-CAMPUS",
                    full_name="Invalid Dept",
                )

            rpm_a = ResearchProjectMember.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=proj_a1.id,
                student_profile_id=stu_a.id,
                member_role=ProjectMemberRole.STUDENT_LEAD,
            )
            # XOR constraint: both set or both null rejected
            with pytest.raises(IntegrityError), transaction.atomic():
                ResearchProjectMember.objects.create(
                    tenant_id=tenant_a.id,
                    research_project_id=proj_a1.id,
                    membership_id=m_a2.id,
                    student_profile_id=stu_a.id,
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                ResearchProjectMember.objects.create(
                    tenant_id=tenant_a.id,
                    research_project_id=proj_a1.id,
                )

            guide_a = ProjectGuide.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=proj_a1.id,
                guide_membership_id=m_a1.id,
                assigned_by_membership_id=m_a2.id,
                guide_role=GuideRole.PRIMARY_GUIDE,
                is_active=True,
            )
            # Duplicate active PRIMARY_GUIDE blocked by partial unique index
            with pytest.raises(IntegrityError), transaction.atomic():
                ProjectGuide.objects.create(
                    tenant_id=tenant_a.id,
                    research_project_id=proj_a1.id,
                    guide_membership_id=m_a2.id,
                    assigned_by_membership_id=m_a2.id,
                    guide_role=GuideRole.PRIMARY_GUIDE,
                    is_active=True,
                )
            # CO_GUIDE allowed concurrently
            ProjectGuide.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=proj_a1.id,
                guide_membership_id=m_a2.id,
                assigned_by_membership_id=m_a2.id,
                guide_role=GuideRole.CO_GUIDE,
                is_active=True,
            )

            ms_a1 = ResearchMilestone.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=proj_a1.id,
                title="Hardware Bringup",
                due_date=date.today() + timedelta(days=30),
                status=ResearchMilestoneStatus.IN_PROGRESS,
            )
            ms_a2_other_proj = ResearchMilestone.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=proj_a2.id,
                title="Drone Flight",
                due_date=date.today() + timedelta(days=45),
            )
            ms_a1_temp = ResearchMilestone.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=proj_a1.id,
                title="Disposable Check",
                due_date=date.today() + timedelta(days=60),
            )

            # Cross-project milestone composite FK blocked!
            with pytest.raises(IntegrityError), transaction.atomic():
                ProjectDocument.objects.create(
                    tenant_id=tenant_a.id,
                    research_project_id=proj_a1.id,
                    milestone_id=ms_a2_other_proj.id,
                    file_record_id=file_a.id,
                    title="Cross Project Milestone",
                )

            pdoc_a = ProjectDocument.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=proj_a1.id,
                milestone_id=ms_a1_temp.id,
                file_record_id=file_a.id,
                document_type=ProjectDocumentType.PROPOSAL,
                title="Approved Proposal",
            )
            # Deleting milestone sets only milestone_id=NULL while keeping row intact
            ms_a1_temp.delete()
            pdoc_a.refresh_from_db()
            assert pdoc_a.milestone_id is None
            assert pdoc_a.research_project_id == proj_a1.id

            hist_a = ProjectStatusHistory.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=proj_a1.id,
                from_status=ResearchProjectStatus.DRAFT,
                to_status=ResearchProjectStatus.APPROVED,
                changed_by_membership_id=m_a2.id,
            )
            grant_a = ResearchFunding.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=proj_a1.id,
                funding_agency="DST",
                source_type=FundingSourceType.GOVERNMENT_GRANT,
                allocated_amount_paise=500_000,
                status=ResearchFundingStatus.ACTIVE,
            )
            ftx_a = FundingTransaction.objects.create(
                tenant_id=tenant_a.id,
                research_funding_id=grant_a.id,
                transaction_type=FundingTransactionType.DISBURSEMENT,
                amount_paise=250_000,
                transaction_date=timezone.localdate(),
                recorded_by_membership_id=m_a1.id,
            )
            pub_a = Publication.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c_a1.id,
                department_id=d_a1.id,
                research_project_id=proj_a1.id,
                title="Low-Power Mesh Nodes",
                publication_type=PublicationType.JOURNAL,
                venue_name="IEEE IoT",
                publication_year=2026,
                verification_status=VerificationStatus.VERIFIED,
                verified_by_membership_id=m_a2.id,
                created_by_membership_id=m_a1.id,
            )
            pub_auth_a = PublicationAuthor.objects.create(
                tenant_id=tenant_a.id,
                publication_id=pub_a.id,
                membership_id=m_a1.id,
                author_order=1,
                is_corresponding=True,
            )
            pat_a = Patent.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c_a1.id,
                department_id=d_a1.id,
                research_project_id=proj_a1.id,
                title="Zero-Drift Sensor",
                application_number=f"IN2026-{tag[:4]}",
                filing_date=timezone.localdate(),
                status=PatentStatus.FILED,
                lead_inventor_membership_id=m_a1.id,
                document_file_id=file_a.id,
            )
            innov_a = InnovationProject.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=proj_a2.id,
                trl_level=4,
                incubation_stage=IncubationStage.PROTOTYPING,
            )
            proto_a = PrototypeRecord.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=proj_a2.id,
                name="Hexacopter Frame",
                status=PrototypeStatus.TESTED,
                photo_file_id=file_a.id,
            )

            # Check constraints rejected by PG16
            with pytest.raises(IntegrityError), transaction.atomic():
                InnovationProject.objects.create(
                    tenant_id=tenant_a.id,
                    research_project_id=proj_a1.id,
                    trl_level=10,
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                FundingTransaction.objects.create(
                    tenant_id=tenant_a.id,
                    research_funding_id=grant_a.id,
                    transaction_type=FundingTransactionType.EXPENDITURE,
                    amount_paise=0,
                    transaction_date=timezone.localdate(),
                    recorded_by_membership_id=m_a1.id,
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                Patent.objects.create(
                    tenant_id=tenant_a.id,
                    campus_id=c_a1.id,
                    department_id=d_a1.id,
                    title="Invalid Date Patent",
                    application_number="IN-BAD",
                    filing_date=date(2026, 6, 10),
                    grant_date=date(2026, 6, 9),
                )

            # Immutability enforced in BOTH ORM and SQL (labops_app REVOKE)
            with pytest.raises(AppendOnlyViolationError):
                hist_a.delete()
            with pytest.raises(AppendOnlyViolationError):
                ftx_a.delete()
            with pytest.raises(AppendOnlyViolationError):
                ProjectStatusHistory.objects.for_tenant(tenant_a.id).update(remarks="x")
            with (
                pytest.raises(DatabaseError),
                transaction.atomic(),
                connection.cursor() as cursor,
            ):
                cursor.execute(
                    "UPDATE project_status_history SET remarks = 'x' WHERE id = %s;",
                    [str(hist_a.id)],
                )
            with (
                pytest.raises(DatabaseError),
                transaction.atomic(),
                connection.cursor() as cursor,
            ):
                cursor.execute(
                    "DELETE FROM funding_transactions WHERE id = %s;",
                    [str(ftx_a.id)],
                )

        # Outside tenant_context after Tenant A populated: FORCE RLS returns 0 rows
        for tbl in ALL_RESEARCHOPS_TABLES:
            _assert_table_count(tbl, 0)

        # 3. Tenant B isolation & cross-tenant UPDATE/DELETE rejection
        with tenant_context(tenant_b.id):
            c_b = Campus.objects.create(
                tenant_id=tenant_b.id, name="Beta", code="BETA", is_default=True
            )
            d_b = Department.objects.create(
                tenant_id=tenant_b.id, campus_id=c_b.id, name="ME", code="ME"
            )
            m_b = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=user_b1,
                primary_campus_id=c_b.id,
                primary_department_id=d_b.id,
            )
            proj_b = ResearchProject.objects.create(
                tenant_id=tenant_b.id,
                campus_id=c_b.id,
                department_id=d_b.id,
                project_code=f"RP-B1-{tag[:4]}",
                title="Beta Project",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                created_by_membership_id=m_b.id,
            )

            # Tenant B cannot read or mutate Tenant A rows
            assert (
                ResearchProject.objects.for_tenant(tenant_b.id)
                .filter(id=proj_a1.id)
                .count()
                == 0
            )
            assert (
                FacultyProfile.objects.for_tenant(tenant_b.id)
                .filter(id=fac_a.id)
                .count()
                == 0
            )
            assert (
                StudentProfile.objects.for_tenant(tenant_b.id)
                .filter(id=stu_a.id)
                .count()
                == 0
            )
            assert (
                ProjectDocument.objects.for_tenant(tenant_b.id)
                .filter(id=pdoc_a.id)
                .count()
                == 0
            )

            # Cross-tenant composite FKs rejected by PG16
            with pytest.raises((IntegrityError, DatabaseError)), transaction.atomic():
                FacultyProfile.objects.create(
                    tenant_id=tenant_b.id,
                    membership_id=m_a1.id,
                    campus_id=c_b.id,
                    department_id=d_b.id,
                )
            with pytest.raises((IntegrityError, DatabaseError)), transaction.atomic():
                ResearchProjectMember.objects.create(
                    tenant_id=tenant_b.id,
                    research_project_id=proj_b.id,
                    student_profile_id=stu_a.id,
                )
            with pytest.raises((IntegrityError, DatabaseError)), transaction.atomic():
                ProjectDocument.objects.create(
                    tenant_id=tenant_b.id,
                    research_project_id=proj_b.id,
                    file_record_id=file_a.id,
                    title="Cross Tenant File",
                )

            with connection.cursor() as cursor:
                for tbl, row_id, col, val in (
                    ("faculty_profiles", fac_a.id, "designation", "Hacked"),
                    ("student_profiles", stu_a.id, "full_name", "Hacked"),
                    ("research_project_members", rpm_a.id, "member_role", "PI"),
                    ("project_guides", guide_a.id, "guide_role", "CO_GUIDE"),
                    ("research_milestones", ms_a1.id, "title", "Hacked"),
                    ("research_funding", grant_a.id, "funding_agency", "Hacked"),
                    ("publications", pub_a.id, "title", "Hacked"),
                    (
                        "publication_authors",
                        pub_auth_a.id,
                        "external_author_name",
                        "Hack",
                    ),
                    ("patents", pat_a.id, "title", "Hacked"),
                    ("innovation_projects", innov_a.id, "target_sector", "Hacked"),
                    ("prototype_records", proto_a.id, "name", "Hacked"),
                    ("project_documents", pdoc_a.id, "title", "Hacked"),
                ):
                    cursor.execute(
                        sql.SQL("UPDATE {} SET {} = %s WHERE id = %s;").format(
                            sql.Identifier(tbl), sql.Identifier(col)
                        ),
                        [val, str(row_id)],
                    )
                    assert cursor.rowcount == 0
                    cursor.execute(
                        sql.SQL("DELETE FROM {} WHERE id = %s;").format(
                            sql.Identifier(tbl)
                        ),
                        [str(row_id)],
                    )
                    assert cursor.rowcount == 0

    def test_m51_pg16_quota_and_service_contracts(self) -> None:
        """Verify GOV-004 quotas, status history, guides, ledger & doc auth."""
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            {alias: connections[alias] for alias in ("default", "platform_admin")},
            expected_test_db_name=expected_db,
        )
        if not hasattr(self, "_cleanup_tenants"):
            self._cleanup_tenants = []

        tag = generate_uuid7().hex[-10:]
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            tenant = Tenant.objects.create(
                name=f"M51 Svc {tag}",
                slug=f"m51-svc-{tag}",
                institution_type=InstitutionType.PRIVATE_UNIVERSITY,
                legal_name="Service Trust",
                billing_email=f"m51-svc-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.append(tenant.id)

        sub, _ = provision_subscription_for_tenant(
            tenant_id=tenant.id,
            initial_status=SubscriptionStatus.ACTIVE,
        )
        # Override quotas to exact 1 Faculty, 1 Student & 1 Innovation project limit
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            for ent_key in (
                EntitlementKey.MAX_RESEARCH_PROJECTS,
                EntitlementKey.MAX_STUDENT_PROJECTS,
                EntitlementKey.MAX_INNOVATION_PROJECTS,
            ):
                SubscriptionEntitlement.objects.update_or_create(
                    tenant_id=tenant.id,
                    subscription=sub,
                    entitlement_key=ent_key,
                    defaults={"limit_value": 1, "is_unlimited": False},
                )

        u_pi = User.objects.create_user(
            email=f"m51-pi-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="PI User",
        )
        u_hod = User.objects.create_user(
            email=f"m51-hod-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="HOD User",
        )
        u_g2 = User.objects.create_user(
            email=f"m51-g2-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="Guide Two",
        )

        with tenant_context(tenant.id):
            campus = Campus.objects.create(
                tenant_id=tenant.id, name="Main", code="MAIN", is_default=True
            )
            dept = Department.objects.create(
                tenant_id=tenant.id, campus_id=campus.id, name="ECE", code="ECE"
            )
            m_pi = Membership.objects.create(
                tenant_id=tenant.id,
                user=u_pi,
                primary_campus_id=campus.id,
                primary_department_id=dept.id,
                scope_level=ScopeLevel.OWNED_ONLY,
            )
            m_hod = Membership.objects.create(
                tenant_id=tenant.id,
                user=u_hod,
                primary_campus_id=campus.id,
                primary_department_id=dept.id,
                scope_level=ScopeLevel.DEPARTMENT,
            )
            m_g2 = Membership.objects.create(
                tenant_id=tenant.id,
                user=u_g2,
                primary_campus_id=campus.id,
                primary_department_id=dept.id,
                scope_level=ScopeLevel.OWNED_ONLY,
            )
            faculty_role = Role.objects.create(
                tenant_id=tenant.id,
                slug="faculty_member",
                name="Faculty Member",
                default_scope=ScopeLevel.DEPARTMENT,
                is_system_role=True,
                is_active=True,
            )
            for fac_member, fac_desig in (
                (m_pi, "Associate Professor"),
                (m_g2, "Assistant Professor"),
            ):
                MembershipRole.objects.create(
                    tenant_id=tenant.id,
                    membership_id=fac_member.id,
                    role_id=faculty_role.id,
                )
                FacultyProfile.objects.create(
                    tenant_id=tenant.id,
                    membership_id=fac_member.id,
                    campus_id=campus.id,
                    department_id=dept.id,
                    designation=fac_desig,
                )
            stu = StudentProfile.objects.create(
                tenant_id=tenant.id,
                campus_id=campus.id,
                department_id=dept.id,
                roll_number=f"STU-{tag[:6]}",
                full_name="Student Member",
            )
            scope_hod = ScopeResolver(m_hod)
            scope_pi = ScopeResolver(m_pi)
            hod_perms = frozenset(
                {
                    "researchops.projects.create",
                    "researchops.projects.update",
                    "researchops.projects.approve",
                    "researchops.funding.manage",
                    "researchops.projects.view",
                }
            )

            fac_p1 = ResearchProject.objects.create(
                tenant_id=tenant.id,
                campus_id=campus.id,
                department_id=dept.id,
                project_code="FAC-01",
                title="Faculty Grant 1",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_pi.id,
                created_by_membership_id=m_pi.id,
                status=ResearchProjectStatus.DRAFT,
            )
            fac_p2 = ResearchProject.objects.create(
                tenant_id=tenant.id,
                campus_id=campus.id,
                department_id=dept.id,
                project_code="FAC-02",
                title="Faculty Grant 2",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_pi.id,
                created_by_membership_id=m_pi.id,
                status=ResearchProjectStatus.DRAFT,
            )
            stu_p1 = ResearchProject.objects.create(
                tenant_id=tenant.id,
                campus_id=campus.id,
                department_id=dept.id,
                project_code="STU-01",
                title="Student Capstone",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                created_by_membership_id=m_pi.id,
                status=ResearchProjectStatus.DRAFT,
            )
            inn_p1 = ResearchProject.objects.create(
                tenant_id=tenant.id,
                campus_id=campus.id,
                department_id=dept.id,
                project_code="INN-01",
                title="Incubation Concept",
                project_type=ResearchProjectType.INNOVATION,
                created_by_membership_id=m_pi.id,
                status=ResearchProjectStatus.DRAFT,
            )

            # 1. Submit fac_p1 (DRAFT -> PROPOSED -> UNDER_REVIEW -> APPROVED)
            res_sub = transition_research_project_status(
                tenant_id=tenant.id,
                project_id=fac_p1.id,
                to_status=ResearchProjectStatus.PROPOSED,
                remarks="Submitting proposal",
                scope=scope_pi,
                caller_permissions={"researchops.projects.update"},
                actor_user_id=u_pi.id,
                actor_membership_id=m_pi.id,
            )
            assert res_sub.project.status == ResearchProjectStatus.PROPOSED
            assert res_sub.history_entry.from_status == ResearchProjectStatus.DRAFT

            # Second faculty project blocked by MAX_RESEARCH_PROJECTS=1
            with pytest.raises(QuotaExceededError):
                transition_research_project_status(
                    tenant_id=tenant.id,
                    project_id=fac_p2.id,
                    to_status=ResearchProjectStatus.PROPOSED,
                    scope=scope_pi,
                    caller_permissions={"researchops.projects.update"},
                    actor_user_id=u_pi.id,
                    actor_membership_id=m_pi.id,
                )

            # Student project succeeds independently under MAX_STUDENT_PROJECTS=1
            res_stu = transition_research_project_status(
                tenant_id=tenant.id,
                project_id=stu_p1.id,
                to_status=ResearchProjectStatus.PROPOSED,
                scope=scope_pi,
                caller_permissions={"researchops.projects.update"},
                actor_user_id=u_pi.id,
                actor_membership_id=m_pi.id,
            )
            assert res_stu.project.status == ResearchProjectStatus.PROPOSED

            # INNOVATION unlocks non-DRAFT transitions against max_innovation_projects=1
            res_inn_sub = transition_research_project_status(
                tenant_id=tenant.id,
                project_id=inn_p1.id,
                to_status=ResearchProjectStatus.PROPOSED,
                remarks="Submitting innovation proposal",
                scope=scope_pi,
                caller_permissions={"researchops.projects.update"},
                actor_user_id=u_pi.id,
                actor_membership_id=m_pi.id,
            )
            assert res_inn_sub.project.status == ResearchProjectStatus.PROPOSED
            with pytest.raises(QuotaExceededError):
                assert_research_project_quota(
                    tenant_id=tenant.id,
                    project_type=ResearchProjectType.INNOVATION,
                    target_status=ResearchProjectStatus.PROPOSED,
                )

            # Approval uses existing slot (no double-count)
            res_app = transition_research_project_status(
                tenant_id=tenant.id,
                project_id=fac_p1.id,
                to_status=ResearchProjectStatus.APPROVED,
                remarks="Approved by HOD",
                scope=scope_hod,
                caller_permissions=hod_perms,
                actor_user_id=u_hod.id,
                actor_membership_id=m_hod.id,
            )
            assert res_app.project.status == ResearchProjectStatus.APPROVED
            assert (
                ProjectStatusHistory.objects.for_tenant(tenant.id)
                .filter(research_project_id=fac_p1.id)
                .count()
                == 2
            )
            assert (
                OutboxEvent.objects.for_tenant(tenant.id)
                .filter(
                    aggregate_id=fac_p1.id,
                    event_type="researchops.project.status_changed",
                )
                .count()
                == 2
            )

            # 2. Membership + atomic PRIMARY_GUIDE swap on PG16
            add_project_member(
                tenant_id=tenant.id,
                project_id=fac_p1.id,
                student_profile_id=stu.id,
                member_role=ProjectMemberRole.STUDENT_LEAD,
                scope=scope_hod,
                caller_permissions=hod_perms,
                actor_user_id=u_hod.id,
                actor_membership_id=m_hod.id,
            )
            g1 = assign_project_guide(
                tenant_id=tenant.id,
                project_id=fac_p1.id,
                guide_membership_id=m_pi.id,
                guide_role=GuideRole.PRIMARY_GUIDE,
                scope=scope_hod,
                caller_permissions=hod_perms,
                actor_user_id=u_hod.id,
                actor_membership_id=m_hod.id,
            )
            g2 = assign_project_guide(
                tenant_id=tenant.id,
                project_id=fac_p1.id,
                guide_membership_id=m_g2.id,
                guide_role=GuideRole.PRIMARY_GUIDE,
                scope=scope_hod,
                caller_permissions=hod_perms,
                actor_user_id=u_hod.id,
                actor_membership_id=m_hod.id,
            )
            g1.refresh_from_db()
            assert g1.is_active is False
            assert g2.is_active is True
            with pytest.raises(DuplicateResourceError):
                assign_project_guide(
                    tenant_id=tenant.id,
                    project_id=fac_p1.id,
                    guide_membership_id=m_g2.id,
                    guide_role=GuideRole.PRIMARY_GUIDE,
                    scope=scope_hod,
                    caller_permissions=hod_perms,
                    actor_user_id=u_hod.id,
                    actor_membership_id=m_hod.id,
                )

            # 3. Funding ledger & balance summary on PG16
            grant = create_research_funding(
                tenant_id=tenant.id,
                project_id=fac_p1.id,
                funding_agency="ANRF",
                source_type=FundingSourceType.GOVERNMENT_GRANT,
                allocated_amount_paise=100_000,
                scope=scope_hod,
                caller_permissions=hod_perms,
                actor_user_id=u_hod.id,
                actor_membership_id=m_hod.id,
            )
            record_funding_transaction(
                tenant_id=tenant.id,
                funding_id=grant.id,
                transaction_type=FundingTransactionType.DISBURSEMENT,
                amount_paise=60_000,
                transaction_date=timezone.localdate(),
                scope=scope_hod,
                caller_permissions=hod_perms,
                actor_user_id=u_hod.id,
                actor_membership_id=m_hod.id,
            )
            record_funding_transaction(
                tenant_id=tenant.id,
                funding_id=grant.id,
                transaction_type=FundingTransactionType.EXPENDITURE,
                budget_head="EQUIPMENT",
                amount_paise=25_000,
                transaction_date=timezone.localdate(),
                scope=scope_hod,
                caller_permissions=hod_perms,
                actor_user_id=u_hod.id,
                actor_membership_id=m_hod.id,
            )
            record_funding_transaction(
                tenant_id=tenant.id,
                funding_id=grant.id,
                transaction_type=FundingTransactionType.REFUND,
                amount_paise=5_000,
                transaction_date=timezone.localdate(),
                scope=scope_hod,
                caller_permissions=hod_perms,
                actor_user_id=u_hod.id,
                actor_membership_id=m_hod.id,
            )
            summary = get_funding_balance_summary(
                tenant_id=tenant.id,
                funding_id=grant.id,
                scope=scope_hod,
                caller_permissions=hod_perms,
            )
            assert summary.disbursed_paise == 55_000
            assert summary.spent_paise == 25_000
            assert summary.remaining_allocated_paise == 75_000
            assert summary.cash_in_hand_paise == 30_000

            with pytest.raises(ValidationDomainError):
                record_funding_transaction(
                    tenant_id=tenant.id,
                    funding_id=grant.id,
                    transaction_type=FundingTransactionType.REFUND,
                    amount_paise=35_000,
                    transaction_date=timezone.localdate(),
                    scope=scope_hod,
                    caller_permissions=hod_perms,
                    actor_user_id=u_hod.id,
                    actor_membership_id=m_hod.id,
                )

            assert (
                AuditLog.objects.for_tenant(tenant.id)
                .filter(resource_id=grant.id)
                .count()
                == 4
            )

            # Strict integer paise validation: zero DB changes on rejected inputs
            pre_grant_count = (
                ResearchFunding.objects.for_tenant(tenant.id)
                .filter(research_project_id=fac_p1.id)
                .count()
            )
            pre_tx_count = (
                FundingTransaction.objects.for_tenant(tenant.id)
                .filter(research_funding_id=grant.id)
                .count()
            )
            pre_audit_count = AuditLog.objects.for_tenant(tenant.id).count()
            grant.refresh_from_db()
            pre_grant_status = grant.status

            for bad_alloc in (
                -100,
                1000.0,
                1000.75,
                True,
                False,
                "1000",
                Decimal("1000.50"),
            ):
                with pytest.raises(ValidationDomainError):
                    create_research_funding(
                        tenant_id=tenant.id,
                        project_id=fac_p1.id,
                        funding_agency="Rejected Grant",
                        source_type=FundingSourceType.GOVERNMENT_GRANT,
                        allocated_amount_paise=cast(Any, bad_alloc),
                        scope=scope_hod,
                        caller_permissions=hod_perms,
                        actor_user_id=u_hod.id,
                        actor_membership_id=m_hod.id,
                    )

            for bad_tx_amt in (
                0,
                -100,
                1000.0,
                1000.75,
                True,
                False,
                "1000",
                Decimal("1000.50"),
            ):
                with pytest.raises(ValidationDomainError):
                    record_funding_transaction(
                        tenant_id=tenant.id,
                        funding_id=grant.id,
                        transaction_type=FundingTransactionType.DISBURSEMENT,
                        amount_paise=cast(Any, bad_tx_amt),
                        transaction_date=timezone.localdate(),
                        scope=scope_hod,
                        caller_permissions=hod_perms,
                        actor_user_id=u_hod.id,
                        actor_membership_id=m_hod.id,
                    )

            grant.refresh_from_db()
            assert (
                ResearchFunding.objects.for_tenant(tenant.id)
                .filter(research_project_id=fac_p1.id)
                .count()
                == pre_grant_count
            )
            assert (
                FundingTransaction.objects.for_tenant(tenant.id)
                .filter(research_funding_id=grant.id)
                .count()
                == pre_tx_count
            )
            assert AuditLog.objects.for_tenant(tenant.id).count() == pre_audit_count
            assert grant.status == pre_grant_status

            zero_grant = create_research_funding(
                tenant_id=tenant.id,
                project_id=fac_p1.id,
                funding_agency="In-Kind Seed",
                source_type=FundingSourceType.INTERNAL_INSTITUTION,
                allocated_amount_paise=0,
                scope=scope_hod,
                caller_permissions=hod_perms,
                actor_user_id=u_hod.id,
                actor_membership_id=m_hod.id,
            )
            assert zero_grant.allocated_amount_paise == 0
            valid_tx = record_funding_transaction(
                tenant_id=tenant.id,
                funding_id=grant.id,
                transaction_type=FundingTransactionType.DISBURSEMENT,
                amount_paise=1000,
                transaction_date=timezone.localdate(),
                scope=scope_hod,
                caller_permissions=hod_perms,
                actor_user_id=u_hod.id,
                actor_membership_id=m_hod.id,
            )
            assert valid_tx.transaction.amount_paise == 1000

            # 4. Document authorizer integration via registered RESEARCHOPS hook
            file_rec = FileRecord.objects.create(
                tenant_id=tenant.id,
                module=DocumentModule.RESEARCHOPS,
                original_filename="deliverable.pdf",
                s3_key=f"tenants/{tenant.id}/researchops/project/deliv-{tag}.pdf",
                mime_type="application/pdf",
                size_bytes=512,
                upload_status=FileUploadStatus.AVAILABLE,
                uploaded_by_membership_id=m_hod.id,
            )
            ProjectDocument.objects.create(
                tenant_id=tenant.id,
                research_project_id=fac_p1.id,
                file_record_id=file_rec.id,
                title="Signed Deliverable",
            )
            # Guide m_g2 joined project as active PRIMARY_GUIDE, so OWNED_ONLY works!
            authorizer = get_module_document_authorizer(DocumentModule.RESEARCHOPS)
            assert authorizer is not None
            authorizer(
                DocumentAuthorizationContext(
                    tenant_id=tenant.id,
                    module=DocumentModule.RESEARCHOPS,
                    caller_membership_id=m_g2.id,
                    caller_scope=ScopeResolver(m_g2),
                    write=False,
                    file_record=file_rec,
                    caller_permissions=frozenset({"researchops.projects.view"}),
                )
            )
            # An unrelated OWNED_ONLY member is blocked by ResearchOps authorizer
            unrelated = Membership(
                id=generate_uuid7(),
                tenant_id=tenant.id,
                scope_level=ScopeLevel.OWNED_ONLY,
            )
            with pytest.raises(PermissionDeniedDomainError):
                authorizer(
                    DocumentAuthorizationContext(
                        tenant_id=tenant.id,
                        module=DocumentModule.RESEARCHOPS,
                        caller_membership_id=unrelated.id,
                        caller_scope=ScopeResolver(unrelated),
                        write=False,
                        file_record=file_rec,
                        caller_permissions=frozenset({"researchops.projects.view"}),
                    )
                )
