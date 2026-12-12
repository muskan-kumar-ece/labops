"""Real PostgreSQL 16 schema, constraint, RLS, scoping & concurrency tests for M5.6."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any, cast

import pytest
from django.db import IntegrityError, connection, connections, transaction
from django.test import TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession
from apps.audit.models import AuditLog
from apps.core.models import generate_uuid7
from apps.core.tenancy import tenant_context
from apps.documents.models import (
    DocumentModule,
    FileRecord,
    FileScanStatus,
    FileUploadStatus,
)
from apps.organizations.auth import ACCESS_COOKIE_NAME
from apps.organizations.models import (
    Campus,
    Department,
    InstitutionType,
    Membership,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.permissions.auth_services import _create_session_for_user
from apps.permissions.evaluator import ScopeResolver
from apps.permissions.models import MembershipRole
from apps.permissions.role_services import seed_tenant_default_roles
from apps.researchops.enums import (
    IncubationStage,
    PatentStatus,
    PrototypeStatus,
    PublicationType,
    ResearchProjectStatus,
    ResearchProjectType,
    StudentProfileStatus,
    VerificationStatus,
)
from apps.researchops.models import (
    Patent,
    Publication,
    PublicationAuthor,
)
from apps.researchops.services import (
    create_faculty_profile,
    create_research_project,
    create_student_profile,
    get_faculty_profile,
)
from apps.subscriptions.models import SubscriptionStatus
from apps.subscriptions.services import provision_subscription_for_tenant
from config.db_routers import platform_admin_db_context
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)


def _auth_client_for_member(
    *,
    user: User,
    tenant_id: uuid.UUID,
    membership: Membership,
    mfa_verified: bool = True,
) -> APIClient:
    with tenant_context(tenant_id):
        tokens = _create_session_for_user(
            user=user,
            tenant_id=tenant_id,
            membership=membership,
            mfa_verified_at=timezone.now() if mfa_verified else None,
            ip_address="127.0.0.1",
            user_agent="pytest-m56",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


@pytest.mark.postgres_rls
class TestPhase5M56PostgresIntegration(TransactionTestCase):
    """Verify M5.6 PostgreSQL 16 schema, constraints, RLS, scoping & APIs."""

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

    def test_m56_pg16_schema_constraints_rls_and_scoped_profile_aggregates(
        self,
    ) -> None:
        """Verify PG16 constraints, composite FKs, FORCE RLS & scoped profile aggs."""
        # 1. Verify catalog FORCE RLS, indexes, composite FKs & constraints from 0006
        with connection.cursor() as cur:
            for tbl in (
                "publications",
                "publication_authors",
                "patents",
                "innovation_projects",
                "prototype_records",
            ):
                cur.execute(
                    "SELECT relrowsecurity, relforcerowsecurity "
                    "FROM pg_class WHERE relname = %s",
                    [tbl],
                )
                row = cur.fetchone()
                assert row == (True, True), f"FORCE RLS missing on {tbl}: {row}"

            cur.execute("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")
            pg_index_names = {r[0] for r in cur.fetchall()}
            assert {
                "uq_publications_tenant_doi_lower",
                "uq_patents_tenant_jur_app_num",
                "uq_pub_authors_member",
                "uq_pub_authors_student",
                "uq_pub_authors_corresponding",
            }.issubset(pg_index_names)

            cur.execute(
                "SELECT conname FROM pg_constraint "
                "WHERE connamespace = 'public'::regnamespace"
            )
            pg_constraints = {r[0] for r in cur.fetchall()}
            assert {
                "fk_patents_created_by",
                "fk_patents_verified_by",
                "chk_publications_year_bounds",
                "chk_pub_authors_exact_one_identity",
            }.issubset(pg_constraints)

        # 2. Seed two isolated tenants with multi-campus/multi-dept structure
        tag = generate_uuid7().hex[-10:]
        with platform_admin_db_context():
            tenant_a = Tenant.objects.create(
                name=f"M56 Alpha Univ {tag}",
                slug=f"m56-alpha-{tag}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name="Alpha Univ M56",
                billing_email=f"m56-a-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M56 Beta College {tag}",
                slug=f"m56-beta-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Beta College M56",
                billing_email=f"m56-b-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])
        provision_subscription_for_tenant(
            tenant_id=tenant_a.id, initial_status=SubscriptionStatus.ACTIVE
        )
        provision_subscription_for_tenant(
            tenant_id=tenant_b.id, initial_status=SubscriptionStatus.ACTIVE
        )

        def _mk_user(prefix: str, full_name: str, *, mfa: bool = False) -> User:
            u = User.objects.create_user(
                email=f"m56-{prefix}-{tag}@labops.internal",
                password="UserM56Pass!2026",
                full_name=full_name,
                mfa_enabled=mfa,
            )
            self._cleanup_users.append(u.id)
            return u

        u_dir = _mk_user("dir", "Dr. Director", mfa=True)
        u_hod_ece = _mk_user("hodece", "Dr. HOD ECE")
        u_fac = _mk_user("fac", "Dr. Faculty Alpha")
        u_fac2 = _mk_user("fac2", "Dr. Faculty Two")
        u_b = _mk_user("b", "Tenant B Owner", mfa=True)

        with tenant_context(tenant_a.id):
            roles_a = seed_tenant_default_roles(tenant_id=tenant_a.id).roles_by_slug
            c1 = Campus.objects.create(
                tenant_id=tenant_a.id,
                name="North Campus",
                code="NORTH",
                is_default=True,
            )
            c2 = Campus.objects.create(
                tenant_id=tenant_a.id,
                name="South Campus",
                code="SOUTH",
                is_default=False,
            )
            d_ece = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="ECE", code="ECE"
            )
            d_cse = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="CSE", code="CSE"
            )
            d_south = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c2.id, name="PHY", code="PHY"
            )
            m_dir = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_dir,
                primary_campus_id=c1.id,
                primary_department_id=d_ece.id,
                scope_level=ScopeLevel.TENANT,
                employee_code="DIR-56",
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_dir.id,
                role_id=roles_a["research_director"].id,
            )
            m_hod_ece = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_hod_ece,
                primary_campus_id=c1.id,
                primary_department_id=d_ece.id,
                scope_level=ScopeLevel.DEPARTMENT,
                scoped_campus_ids=[str(c1.id)],
                scoped_department_ids=[str(d_ece.id)],
                employee_code="HOD-ECE-56",
            )
            m_fac = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_fac,
                primary_campus_id=c1.id,
                primary_department_id=d_ece.id,
                scope_level=ScopeLevel.OWNED_ONLY,
                employee_code="FAC-1-56",
            )
            m_fac2 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_fac2,
                primary_campus_id=c2.id,
                primary_department_id=d_south.id,
                scope_level=ScopeLevel.CAMPUS,
                scoped_campus_ids=[str(c1.id)],
                employee_code="FAC-2-56",
            )
            profile_fac = create_faculty_profile(
                tenant_id=tenant_a.id,
                membership_id=m_fac.id,
                campus_id=c1.id,
                department_id=d_ece.id,
                designation="Associate Professor",
                scope=None,
                caller_permissions=None,
                actor_user_id=u_dir.id,
                actor_membership_id=m_dir.id,
                trusted_internal=True,
            )
            student = create_student_profile(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d_ece.id,
                roll_number="ECE26001",
                full_name="Student One",
                program="B.Tech ECE",
                status=StudentProfileStatus.ACTIVE,
                scope=None,
                caller_permissions=None,
                actor_user_id=u_dir.id,
                actor_membership_id=m_dir.id,
                trusted_internal=True,
            )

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
                employee_code="BETA-1",
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership_id=m_b.id,
                role_id=roles_b["institution_owner"].id,
            )

        # 3. Verify PG16 DB constraints inside tenant_context(tenant_a)
        with tenant_context(tenant_a.id):
            pub_ece = Publication.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d_ece.id,
                title="Low-Power Photonic Sensor",
                publication_type=PublicationType.JOURNAL,
                venue_name="IEEE Photonics",
                doi="10.1109/M56.2026.001",
                publication_year=2026,
                verification_status=VerificationStatus.VERIFIED,
                verified_by_membership_id=m_dir.id,
                verified_at=timezone.now(),
                created_by_membership_id=m_fac.id,
            )
            PublicationAuthor.objects.create(
                tenant_id=tenant_a.id,
                publication_id=pub_ece.id,
                membership_id=m_fac.id,
                author_order=1,
                is_corresponding=True,
            )
            # Pub in CSE (same campus c1, different dept) authored by m_fac
            pub_cse = Publication.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d_cse.id,
                title="Cross-Dept ML Paper",
                publication_type=PublicationType.CONFERENCE,
                venue_name="NeurIPS",
                doi="",
                publication_year=2025,
                verification_status=VerificationStatus.VERIFIED,
                verified_by_membership_id=m_dir.id,
                verified_at=timezone.now(),
                created_by_membership_id=m_fac2.id,
            )
            PublicationAuthor.objects.create(
                tenant_id=tenant_a.id,
                publication_id=pub_cse.id,
                membership_id=m_fac.id,
                author_order=1,
                is_corresponding=False,
            )
            # Pub in South Campus (c2)
            pub_south = Publication.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c2.id,
                department_id=d_south.id,
                title="South Campus Paper",
                publication_type=PublicationType.CONFERENCE,
                venue_name="ICML",
                doi="",
                publication_year=2024,
                verification_status=VerificationStatus.VERIFIED,
                verified_by_membership_id=m_dir.id,
                verified_at=timezone.now(),
                created_by_membership_id=m_fac.id,
            )
            PublicationAuthor.objects.create(
                tenant_id=tenant_a.id,
                publication_id=pub_south.id,
                membership_id=m_fac.id,
                author_order=1,
                is_corresponding=False,
            )

            # Empty DOIs allowed repeatedly
            pub_empty = Publication.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d_ece.id,
                title="Blank DOI Allowed",
                publication_type=PublicationType.BOOK_CHAPTER,
                venue_name="Springer",
                doi="",
                publication_year=1900,
                created_by_membership_id=m_fac.id,
            )
            assert pub_empty.updated_at is not None

            # Duplicate case/whitespace DOI fails at DB level
            with pytest.raises(IntegrityError), transaction.atomic():
                Publication.objects.create(
                    tenant_id=tenant_a.id,
                    campus_id=c1.id,
                    department_id=d_ece.id,
                    title="Duplicate DOI",
                    publication_type=PublicationType.JOURNAL,
                    venue_name="IEEE",
                    doi="  10.1109/m56.2026.001 ",
                    publication_year=2026,
                    created_by_membership_id=m_fac.id,
                )

            # Out-of-bounds year fails DB chk_publications_year_bounds
            with pytest.raises(IntegrityError), transaction.atomic():
                Publication.objects.create(
                    tenant_id=tenant_a.id,
                    campus_id=c1.id,
                    department_id=d_ece.id,
                    title="Too Old",
                    publication_type=PublicationType.JOURNAL,
                    venue_name="IEEE",
                    doi="",
                    publication_year=1899,
                    created_by_membership_id=m_fac.id,
                )

            # Duplicate corresponding author, duplicate member/student & non-XOR blocked
            with pytest.raises(IntegrityError), transaction.atomic():
                PublicationAuthor.objects.create(
                    tenant_id=tenant_a.id,
                    publication_id=pub_ece.id,
                    student_profile_id=student.id,
                    author_order=2,
                    is_corresponding=True,
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                PublicationAuthor.objects.create(
                    tenant_id=tenant_a.id,
                    publication_id=pub_ece.id,
                    membership_id=m_fac.id,
                    author_order=2,
                    is_corresponding=False,
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                PublicationAuthor.objects.create(
                    tenant_id=tenant_a.id,
                    publication_id=pub_ece.id,
                    membership_id=m_dir.id,
                    external_author_name="Coexists",
                    author_order=2,
                    is_corresponding=False,
                )

            # Patent constraints & composite FK
            Patent.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d_ece.id,
                title="ECE Sensor Patent",
                application_number="202641000111",
                patent_number="IN550001",
                jurisdiction="in",
                filing_date=date(2025, 1, 10),
                grant_date=date(2026, 2, 10),
                status=PatentStatus.GRANTED,
                verification_status=VerificationStatus.VERIFIED,
                lead_inventor_membership_id=m_fac.id,
                created_by_membership_id=m_fac.id,
                verified_by_membership_id=m_dir.id,
                verified_at=timezone.now(),
            )
            Patent.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c2.id,
                department_id=d_south.id,
                title="South Patent",
                application_number="202641000222",
                jurisdiction="US",
                filing_date=date(2025, 3, 1),
                status=PatentStatus.FILED,
                verification_status=VerificationStatus.VERIFIED,
                lead_inventor_membership_id=m_fac.id,
                created_by_membership_id=m_fac.id,
                verified_by_membership_id=m_dir.id,
                verified_at=timezone.now(),
            )
            with pytest.raises(IntegrityError), transaction.atomic():
                Patent.objects.create(
                    tenant_id=tenant_a.id,
                    campus_id=c1.id,
                    department_id=d_ece.id,
                    title="Dup Jur App",
                    application_number=" 202641000111 ",
                    jurisdiction=" IN ",
                    filing_date=date(2025, 2, 1),
                    created_by_membership_id=m_fac.id,
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                Patent.objects.create(
                    tenant_id=tenant_a.id,
                    campus_id=c1.id,
                    department_id=d_ece.id,
                    title="Cross-tenant creator FK",
                    application_number="202641000999",
                    jurisdiction="IN",
                    filing_date=date(2025, 2, 1),
                    created_by_membership_id=m_b.id,
                )

            # 4. Scoped get_faculty_profile aggregation under PG16
            summary_dir = get_faculty_profile(
                tenant_id=tenant_a.id,
                profile_id=profile_fac.id,
                scope=ScopeResolver(m_dir),
                caller_permissions=frozenset({"researchops.projects.view"}),
            )
            assert summary_dir.verified_publications_count == 3
            assert summary_dir.verified_patents_count == 2
            assert summary_dir.granted_patents_count == 1

            summary_campus_c1 = get_faculty_profile(
                tenant_id=tenant_a.id,
                profile_id=profile_fac.id,
                scope=ScopeResolver(m_fac2),  # CAMPUS scope = c1 only
                caller_permissions=frozenset({"researchops.projects.view"}),
            )
            assert summary_campus_c1.verified_publications_count == 2
            assert summary_campus_c1.verified_patents_count == 1

            summary_dept_ece = get_faculty_profile(
                tenant_id=tenant_a.id,
                profile_id=profile_fac.id,
                scope=ScopeResolver(m_hod_ece),  # DEPARTMENT scope = d_ece only
                caller_permissions=frozenset({"researchops.projects.view"}),
            )
            assert summary_dept_ece.verified_publications_count == 1
            assert summary_dept_ece.verified_patents_count == 1

        # Same DOI & Patent (jur, app_num) allowed in Tenant B
        with tenant_context(tenant_b.id):
            Publication.objects.create(
                tenant_id=tenant_b.id,
                campus_id=cb.id,
                department_id=db_.id,
                title="Beta Same DOI",
                publication_type=PublicationType.JOURNAL,
                venue_name="IEEE",
                doi="10.1109/M56.2026.001",
                publication_year=2026,
                created_by_membership_id=m_b.id,
            )
            Patent.objects.create(
                tenant_id=tenant_b.id,
                campus_id=cb.id,
                department_id=db_.id,
                title="Beta Same App",
                application_number="202641000111",
                jurisdiction="IN",
                filing_date=date(2025, 1, 10),
                created_by_membership_id=m_b.id,
            )

    def test_m56_pg16_publications_authors_lifecycle_concurrency_and_rls(
        self,
    ) -> None:
        """Exercise M5.6-A Publication APIs, author swap & PG16 concurrency."""
        tag = generate_uuid7().hex[-10:]
        with platform_admin_db_context():
            tenant_a = Tenant.objects.create(
                name=f"M56 Pub Univ {tag}",
                slug=f"m56-pub-{tag}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name="Pub Univ M56",
                billing_email=f"m56-pub-a-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M56 Pub Beta {tag}",
                slug=f"m56-pub-b-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Pub Beta M56",
                billing_email=f"m56-pub-b-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])
        provision_subscription_for_tenant(
            tenant_id=tenant_a.id, initial_status=SubscriptionStatus.ACTIVE
        )
        provision_subscription_for_tenant(
            tenant_id=tenant_b.id, initial_status=SubscriptionStatus.ACTIVE
        )

        def _mk_user(prefix: str, full_name: str, *, mfa: bool = False) -> User:
            u = User.objects.create_user(
                email=f"m56pub-{prefix}-{tag}@labops.internal",
                password="UserM56Pub!2026",
                full_name=full_name,
                mfa_enabled=mfa,
            )
            self._cleanup_users.append(u.id)
            return u

        u_fac = _mk_user("fac", "Dr. Author One")
        u_coauthor = _mk_user("coauth", "Dr. Coauthor Coordinator")
        u_coord = _mk_user("coord", "Dr. Independent Coordinator")
        u_cse = _mk_user("cse", "Dr. CSE Head")
        u_b = _mk_user("b", "Tenant B Admin", mfa=True)

        with tenant_context(tenant_a.id):
            roles_a = seed_tenant_default_roles(tenant_id=tenant_a.id).roles_by_slug
            c1 = Campus.objects.create(
                tenant_id=tenant_a.id, name="North", code="NORTH", is_default=True
            )
            d_ece = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="ECE", code="ECE"
            )
            d_cse = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="CSE", code="CSE"
            )

            m_fac = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_fac,
                primary_campus_id=c1.id,
                primary_department_id=d_ece.id,
                scope_level=ScopeLevel.DEPARTMENT,
                scoped_campus_ids=[str(c1.id)],
                scoped_department_ids=[str(d_ece.id)],
                employee_code="PUB-FAC-1",
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_fac.id,
                role_id=roles_a["faculty_member"].id,
            )
            m_coauthor = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_coauthor,
                primary_campus_id=c1.id,
                primary_department_id=d_ece.id,
                scope_level=ScopeLevel.DEPARTMENT,
                scoped_campus_ids=[str(c1.id)],
                scoped_department_ids=[str(d_ece.id)],
                employee_code="PUB-CO-1",
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_coauthor.id,
                role_id=roles_a["research_coordinator"].id,
            )
            m_coord = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_coord,
                primary_campus_id=c1.id,
                primary_department_id=d_ece.id,
                scope_level=ScopeLevel.DEPARTMENT,
                scoped_campus_ids=[str(c1.id)],
                scoped_department_ids=[str(d_ece.id)],
                employee_code="PUB-COORD-1",
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_coord.id,
                role_id=roles_a["research_coordinator"].id,
            )
            m_cse = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_cse,
                primary_campus_id=c1.id,
                primary_department_id=d_cse.id,
                scope_level=ScopeLevel.DEPARTMENT,
                scoped_campus_ids=[str(c1.id)],
                scoped_department_ids=[str(d_cse.id)],
                employee_code="PUB-CSE-1",
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_cse.id,
                role_id=roles_a["research_coordinator"].id,
            )

            create_faculty_profile(
                tenant_id=tenant_a.id,
                membership_id=m_fac.id,
                campus_id=c1.id,
                department_id=d_ece.id,
                designation="Professor",
                scope=None,
                caller_permissions=None,
                actor_user_id=u_coord.id,
                actor_membership_id=m_coord.id,
                trusted_internal=True,
            )
            stu_grad = create_student_profile(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d_ece.id,
                roll_number="GRAD2401",
                full_name="Graduated Author",
                program="M.Tech ECE",
                status=StudentProfileStatus.GRADUATED,
                scope=None,
                caller_permissions=None,
                actor_user_id=u_coord.id,
                actor_membership_id=m_coord.id,
                trusted_internal=True,
            )
            stu_withdrawn = create_student_profile(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d_ece.id,
                roll_number="WDR2401",
                full_name="Withdrawn Student",
                program="B.Tech ECE",
                status=StudentProfileStatus.WITHDRAWN,
                scope=None,
                caller_permissions=None,
                actor_user_id=u_coord.id,
                actor_membership_id=m_coord.id,
                trusted_internal=True,
            )
            proj_res = create_research_project(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d_ece.id,
                project_code="RP-M56-001",
                title="Edge Photonics",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_fac.id,
                status=ResearchProjectStatus.DRAFT,
                scope=ScopeResolver(m_coord),
                caller_permissions=frozenset({"researchops.projects.create"}),
                actor_user_id=u_coord.id,
                actor_membership_id=m_coord.id,
                trusted_internal=True,
            )
            project_ece = proj_res.project

        with tenant_context(tenant_b.id):
            roles_b = seed_tenant_default_roles(tenant_id=tenant_b.id).roles_by_slug
            cb = Campus.objects.create(
                tenant_id=tenant_b.id, name="Beta", code="BETA", is_default=True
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
                employee_code="PUB-B-1",
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership_id=m_b.id,
                role_id=roles_b["institution_owner"].id,
            )

        client_fac = _auth_client_for_member(
            user=u_fac, tenant_id=tenant_a.id, membership=m_fac
        )
        client_coauthor = _auth_client_for_member(
            user=u_coauthor, tenant_id=tenant_a.id, membership=m_coauthor
        )
        client_coord = _auth_client_for_member(
            user=u_coord, tenant_id=tenant_a.id, membership=m_coord
        )
        client_cse = _auth_client_for_member(
            user=u_cse, tenant_id=tenant_a.id, membership=m_cse
        )
        client_b = _auth_client_for_member(
            user=u_b, tenant_id=tenant_b.id, membership=m_b, mfa_verified=True
        )

        create_payload = {
            "campus_id": str(c1.id),
            "department_id": str(d_ece.id),
            "research_project_id": str(project_ece.id),
            "title": "Neuromorphic Optical Switching",
            "publication_type": PublicationType.JOURNAL,
            "venue_name": "IEEE Photonics Journal",
            "indexing": "SCOPUS",
            "doi": "10.1109/M56.OPT.01",
            "publication_year": 2026,
            "authors": [
                {
                    "membership_id": str(m_fac.id),
                    "author_order": 1,
                    "is_corresponding": True,
                },
                {
                    "membership_id": str(m_coauthor.id),
                    "author_order": 2,
                    "is_corresponding": False,
                },
                {
                    "student_profile_id": str(stu_grad.id),
                    "author_order": 3,
                    "is_corresponding": False,
                },
                {
                    "external_author_name": "Dr. External Collaborator",
                    "author_order": 4,
                    "is_corresponding": False,
                },
            ],
        }

        # Idempotent create (201) + replay (201) + payload mismatch (422)
        res_create = client_fac.post(
            "/api/v1/researchops/publications/",
            create_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"pub-create-{tag}",
        )
        assert res_create.status_code == 201, res_create.content
        pub_id = uuid.UUID(res_create.data["id"])
        assert res_create.data["verification_status"] == VerificationStatus.SUBMITTED
        assert len(res_create.data["authors"]) == 4
        assert res_create.data["authors"][2]["roll_number"] == "GRAD2401"
        assert "email" not in res_create.data["authors"][2]

        res_replay = client_fac.post(
            "/api/v1/researchops/publications/",
            create_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"pub-create-{tag}",
        )
        assert res_replay.status_code == 201
        assert res_replay.data["id"] == str(pub_id)

        res_mismatch = client_fac.post(
            "/api/v1/researchops/publications/",
            {**create_payload, "title": "Different Title"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"pub-create-{tag}",
        )
        assert res_mismatch.status_code == 422

        # WITHDRAWN student blocked (400) & duplicate DOI blocked (409)
        res_withdrawn = client_fac.post(
            "/api/v1/researchops/publications/",
            {
                **create_payload,
                "doi": "10.1109/M56.OPT.02",
                "authors": [
                    {"student_profile_id": str(stu_withdrawn.id), "author_order": 1}
                ],
            },
            format="json",
        )
        assert res_withdrawn.status_code == 400

        res_dup_doi = client_fac.post(
            "/api/v1/researchops/publications/",
            {**create_payload, "doi": " 10.1109/m56.opt.01 "},
            format="json",
        )
        assert res_dup_doi.status_code == 409

        # Cross-tenant -> 404 vs same-tenant out-of-scope CSE -> 403
        assert (
            client_b.get(f"/api/v1/researchops/publications/{pub_id}/").status_code
            == 404
        )
        assert (
            client_cse.get(f"/api/v1/researchops/publications/{pub_id}/").status_code
            == 403
        )
        assert client_cse.get("/api/v1/researchops/publications/").data["count"] == 0

        # Query count check on list endpoint (no N+1)
        with CaptureQueriesContext(connection) as qctx:
            res_list = client_coord.get("/api/v1/researchops/publications/")
            assert res_list.status_code == 200
            assert res_list.data["count"] == 1
        assert len(qctx) <= 22

        assert (
            client_fac.post(
                "/api/v1/researchops/publications/",
                {
                    **create_payload,
                    "doi": "10.1109/M56.OPT.02",
                    "title": "Second Photonics Paper",
                    "authors": [
                        {
                            "membership_id": str(m_fac.id),
                            "author_order": 1,
                            "is_corresponding": True,
                        },
                    ],
                },
                format="json",
            ).status_code
            == 201
        )
        with CaptureQueriesContext(connection) as qctx2:
            res_list2 = client_coord.get("/api/v1/researchops/publications/")
            assert res_list2.status_code == 200
            assert res_list2.data["count"] == 2
        assert len(qctx2) == len(qctx)

        # Creator & internal coauthor self-verification denied (403)
        for bad_verifier in (client_fac, client_coauthor):
            r_self = bad_verifier.post(
                f"/api/v1/researchops/publications/{pub_id}/verify/",
                {"decision": VerificationStatus.VERIFIED},
                format="json",
            )
            assert r_self.status_code == 403

        # Atomic author swap + stale expected_updated_at -> 409 CONFLICT
        res_swap = client_fac.patch(
            f"/api/v1/researchops/publications/{pub_id}/",
            {
                "expected_updated_at": res_create.data["updated_at"],
                "authors": [
                    {
                        "membership_id": str(m_coauthor.id),
                        "author_order": 1,
                        "is_corresponding": False,
                    },
                    {
                        "membership_id": str(m_fac.id),
                        "author_order": 2,
                        "is_corresponding": True,
                    },
                ],
            },
            format="json",
        )
        assert res_swap.status_code == 200, res_swap.content
        assert [a["author_order"] for a in res_swap.data["authors"]] == [1, 2]

        res_stale = client_fac.patch(
            f"/api/v1/researchops/publications/{pub_id}/",
            {
                "expected_updated_at": res_create.data["updated_at"],
                "title": "Stale Update",
            },
            format="json",
        )
        assert res_stale.status_code == 409

        # Coordinator rejects -> REJECTED -> PATCH -> RESUBMIT -> VERIFY -> locked
        res_rej = client_coord.post(
            f"/api/v1/researchops/publications/{pub_id}/verify/",
            {
                "decision": VerificationStatus.REJECTED,
                "remarks": "Please confirm venue indexing.",
            },
            format="json",
        )
        assert res_rej.status_code == 200
        assert res_rej.data["verification_status"] == VerificationStatus.REJECTED

        res_edit_rej = client_fac.patch(
            f"/api/v1/researchops/publications/{pub_id}/",
            {"indexing": "SCOPUS,SCI"},
            format="json",
        )
        assert res_edit_rej.status_code == 200
        assert res_edit_rej.data["verification_status"] == VerificationStatus.REJECTED

        res_resub = client_fac.post(
            f"/api/v1/researchops/publications/{pub_id}/resubmit/",
            {"remarks": "Updated indexing field"},
            format="json",
        )
        assert res_resub.status_code == 200
        assert res_resub.data["verification_status"] == VerificationStatus.SUBMITTED
        assert res_resub.data["verified_by_membership_id"] is None
        assert res_resub.data["verified_at"] is None

        # Concurrent verify serialization on PG16: 1 wins 200 VERIFIED, 1 loses 409
        def _concurrent_verify(_: int) -> int:
            try:
                c = _auth_client_for_member(
                    user=u_coord, tenant_id=tenant_a.id, membership=m_coord
                )
                resp = c.post(
                    f"/api/v1/researchops/publications/{pub_id}/verify/",
                    {"decision": VerificationStatus.VERIFIED},
                    format="json",
                )
                return resp.status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(_concurrent_verify, [1, 2]))
        assert sorted(statuses) == [200, 409]

        # VERIFIED locks PATCH & /resubmit/
        assert (
            client_fac.patch(
                f"/api/v1/researchops/publications/{pub_id}/",
                {"title": "Blocked After Verify"},
                format="json",
            ).status_code
            == 409
        )
        assert (
            client_fac.post(
                f"/api/v1/researchops/publications/{pub_id}/resubmit/",
                {"remarks": "Blocked"},
                format="json",
            ).status_code
            == 409
        )

        # Verify dot-delimited AuditLog trail preserved rejection & resubmission history
        with tenant_context(tenant_a.id):
            actions = list(
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(resource_type="publication", resource_id=pub_id)
                .order_by("created_at", "id")
                .values_list("action", flat=True)
            )
            assert actions == [
                "researchops.publication.created",
                "researchops.publication.updated",
                "researchops.publication.rejected",
                "researchops.publication.updated",
                "researchops.publication.resubmitted",
                "researchops.publication.verified",
            ]

    def test_m56_pg16_patents_lifecycle_prosecution_concurrency_and_rls(
        self,
    ) -> None:
        """Exercise full M5.6-B Patent APIs, PO-M56-03/03b, files & PG16 locks."""
        tag = generate_uuid7().hex[-10:]
        with platform_admin_db_context():
            tenant_a = Tenant.objects.create(
                name=f"M56 Pat Univ {tag}",
                slug=f"m56-pat-{tag}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name="Pat Univ M56",
                billing_email=f"m56-pat-a-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M56 Pat Beta {tag}",
                slug=f"m56-pat-b-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Pat Beta M56",
                billing_email=f"m56-pat-b-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])
        provision_subscription_for_tenant(
            tenant_id=tenant_a.id, initial_status=SubscriptionStatus.ACTIVE
        )
        provision_subscription_for_tenant(
            tenant_id=tenant_b.id, initial_status=SubscriptionStatus.ACTIVE
        )

        def _mk_user(prefix: str, full_name: str, *, mfa: bool = False) -> User:
            u = User.objects.create_user(
                email=f"m56pat-{prefix}-{tag}@labops.internal",
                password="UserM56Pat!2026",
                full_name=full_name,
                mfa_enabled=mfa,
            )
            self._cleanup_users.append(u.id)
            return u

        u_creator = _mk_user("creator", "Dr. Patent Submitter")
        u_inventor = _mk_user("inv", "Dr. Lead Inventor Coord")
        u_verifier = _mk_user("ver", "Dr. Independent Patent Coord")
        u_cse = _mk_user("cse", "Dr. CSE Head")
        u_b = _mk_user("b", "Tenant B Owner", mfa=True)

        with tenant_context(tenant_a.id):
            roles_a = seed_tenant_default_roles(tenant_id=tenant_a.id).roles_by_slug
            c1 = Campus.objects.create(
                tenant_id=tenant_a.id, name="North", code="NORTH", is_default=True
            )
            d_ece = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="ECE", code="ECE"
            )
            d_cse = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="CSE", code="CSE"
            )

            def _mk_member(
                user: User, role_slug: str, dept: Department, code: str
            ) -> Membership:
                m = Membership.objects.create(
                    tenant_id=tenant_a.id,
                    user=user,
                    primary_campus_id=c1.id,
                    primary_department_id=dept.id,
                    scope_level=ScopeLevel.DEPARTMENT,
                    scoped_campus_ids=[str(c1.id)],
                    scoped_department_ids=[str(dept.id)],
                    employee_code=code,
                )
                MembershipRole.objects.create(
                    tenant_id=tenant_a.id,
                    membership_id=m.id,
                    role_id=roles_a[role_slug].id,
                )
                return cast(Membership, m)

            m_creator = _mk_member(u_creator, "faculty_member", d_ece, "PAT-CRE-1")
            m_inventor = _mk_member(
                u_inventor, "research_coordinator", d_ece, "PAT-INV-1"
            )
            m_verifier = _mk_member(
                u_verifier, "research_coordinator", d_ece, "PAT-VER-1"
            )
            m_cse = _mk_member(u_cse, "research_coordinator", d_cse, "PAT-CSE-1")

            pdf_valid = FileRecord.objects.create(
                tenant_id=tenant_a.id,
                module=DocumentModule.RESEARCHOPS,
                original_filename="complete_spec.pdf",
                s3_key=f"tenants/{tenant_a.id}/researchops/patent/{tag}/spec.pdf",
                mime_type="application/pdf",
                size_bytes=4096,
                upload_status=FileUploadStatus.AVAILABLE,
                scan_status=FileScanStatus.SKIPPED,
                uploaded_by_membership_id=m_creator.id,
            )
            img_wrong_ext = FileRecord.objects.create(
                tenant_id=tenant_a.id,
                module=DocumentModule.RESEARCHOPS,
                original_filename="figure.png",
                s3_key=f"tenants/{tenant_a.id}/researchops/patent/{tag}/fig.png",
                mime_type="image/png",
                size_bytes=2048,
                upload_status=FileUploadStatus.AVAILABLE,
                scan_status=FileScanStatus.CLEAN,
                uploaded_by_membership_id=m_creator.id,
            )
            pdf_wrong_path = FileRecord.objects.create(
                tenant_id=tenant_a.id,
                module=DocumentModule.RESEARCHOPS,
                original_filename="wrong_path.pdf",
                s3_key=f"tenants/{tenant_a.id}/researchops/project/{tag}/w.pdf",
                mime_type="application/pdf",
                size_bytes=2048,
                upload_status=FileUploadStatus.AVAILABLE,
                scan_status=FileScanStatus.CLEAN,
                uploaded_by_membership_id=m_creator.id,
            )
            pdf_quarantined = FileRecord.objects.create(
                tenant_id=tenant_a.id,
                module=DocumentModule.RESEARCHOPS,
                original_filename="malware.pdf",
                s3_key=f"tenants/{tenant_a.id}/researchops/patent/{tag}/bad.pdf",
                mime_type="application/pdf",
                size_bytes=1024,
                upload_status=FileUploadStatus.QUARANTINED,
                scan_status=FileScanStatus.INFECTED,
                uploaded_by_membership_id=m_creator.id,
            )

        with tenant_context(tenant_b.id):
            roles_b = seed_tenant_default_roles(tenant_id=tenant_b.id).roles_by_slug
            cb = Campus.objects.create(
                tenant_id=tenant_b.id, name="Beta", code="BETA", is_default=True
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
                employee_code="PAT-B-1",
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership_id=m_b.id,
                role_id=roles_b["institution_owner"].id,
            )

        c_creator = _auth_client_for_member(
            user=u_creator, tenant_id=tenant_a.id, membership=m_creator
        )
        c_inventor = _auth_client_for_member(
            user=u_inventor, tenant_id=tenant_a.id, membership=m_inventor
        )
        c_verifier = _auth_client_for_member(
            user=u_verifier, tenant_id=tenant_a.id, membership=m_verifier
        )
        c_cse = _auth_client_for_member(
            user=u_cse, tenant_id=tenant_a.id, membership=m_cse
        )
        c_b = _auth_client_for_member(
            user=u_b, tenant_id=tenant_b.id, membership=m_b, mfa_verified=True
        )

        # File validation blocks bad ext (415), bad path (400), quarantined (403)
        base_pat_body = {
            "campus_id": str(c1.id),
            "department_id": str(d_ece.id),
            "title": "CMOS Terahertz Transceiver",
            "application_number": "202641099001",
            "jurisdiction": "in",
            "filing_date": "2026-02-01",
            "status": PatentStatus.FILED,
            "lead_inventor_membership_id": str(m_inventor.id),
        }
        assert (
            c_creator.post(
                "/api/v1/researchops/patents/",
                {**base_pat_body, "document_file_id": str(img_wrong_ext.id)},
                format="json",
            ).status_code
            == 415
        )
        assert (
            c_creator.post(
                "/api/v1/researchops/patents/",
                {**base_pat_body, "document_file_id": str(pdf_wrong_path.id)},
                format="json",
            ).status_code
            == 400
        )
        assert (
            c_creator.post(
                "/api/v1/researchops/patents/",
                {**base_pat_body, "document_file_id": str(pdf_quarantined.id)},
                format="json",
            ).status_code
            == 403
        )

        # Create + Idempotent replay (201) + 422 mismatch + duplicate natural key (409)
        r_pat = c_creator.post(
            "/api/v1/researchops/patents/",
            {**base_pat_body, "document_file_id": str(pdf_valid.id)},
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"pat-create-{tag}",
        )
        assert r_pat.status_code == 201, r_pat.content
        pat_id = uuid.UUID(r_pat.data["id"])
        assert r_pat.data["created_by_membership_id"] == str(m_creator.id)
        assert r_pat.data["verification_status"] == VerificationStatus.SUBMITTED

        r_pat_replay = c_creator.post(
            "/api/v1/researchops/patents/",
            {**base_pat_body, "document_file_id": str(pdf_valid.id)},
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"pat-create-{tag}",
        )
        assert r_pat_replay.status_code == 201
        assert r_pat_replay.data["id"] == str(pat_id)

        assert (
            c_creator.post(
                "/api/v1/researchops/patents/",
                {
                    **base_pat_body,
                    "title": "Changed",
                    "document_file_id": str(pdf_valid.id),
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY=f"pat-create-{tag}",
            ).status_code
            == 422
        )

        assert (
            c_creator.post(
                "/api/v1/researchops/patents/",
                {
                    **base_pat_body,
                    "jurisdiction": "IN",
                    "application_number": " 202641099001 ",
                },
                format="json",
            ).status_code
            == 409
        )

        # Cross-tenant 404 vs CSE out-of-scope 403 & query budget
        assert c_b.get(f"/api/v1/researchops/patents/{pat_id}/").status_code == 404
        assert c_cse.get(f"/api/v1/researchops/patents/{pat_id}/").status_code == 403
        with CaptureQueriesContext(connection) as qctx:
            r_list = c_verifier.get("/api/v1/researchops/patents/")
            assert r_list.status_code == 200
            assert r_list.data["count"] == 1
        assert len(qctx) <= 22

        assert (
            c_creator.post(
                "/api/v1/researchops/patents/",
                {
                    **base_pat_body,
                    "application_number": "202641099002",
                    "title": "Second CMOS Antenna",
                },
                format="json",
            ).status_code
            == 201
        )
        with CaptureQueriesContext(connection) as qctx2:
            r_list2 = c_verifier.get("/api/v1/researchops/patents/")
            assert r_list2.status_code == 200
            assert r_list2.data["count"] == 2
        assert len(qctx2) == len(qctx)

        # Self-verification blocked for BOTH creator AND non-creator lead inventor (403)
        for bad_c in (c_creator, c_inventor):
            assert (
                bad_c.post(
                    f"/api/v1/researchops/patents/{pat_id}/verify/",
                    {"decision": VerificationStatus.VERIFIED},
                    format="json",
                ).status_code
                == 403
            )

        # Reject -> PATCH keeping PDF -> Resubmit -> Concurrent verify [200, 409]
        assert (
            c_verifier.post(
                f"/api/v1/researchops/patents/{pat_id}/verify/",
                {"decision": VerificationStatus.REJECTED, "remarks": "Normalize title"},
                format="json",
            ).status_code
            == 200
        )
        r_edit_rej = c_creator.patch(
            f"/api/v1/researchops/patents/{pat_id}/",
            {
                "title": "CMOS Terahertz Transceiver v2",
                "document_file_id": str(pdf_valid.id),
            },
            format="json",
        )
        assert r_edit_rej.status_code == 200
        assert r_edit_rej.data["verification_status"] == VerificationStatus.REJECTED

        r_resub = c_creator.post(
            f"/api/v1/researchops/patents/{pat_id}/resubmit/",
            {"remarks": "Title cleaned"},
            format="json",
        )
        assert r_resub.status_code == 200
        assert r_resub.data["verification_status"] == VerificationStatus.SUBMITTED
        assert r_resub.data["verified_by_membership_id"] is None

        def _concurrent_verify(_: int) -> int:
            try:
                c = _auth_client_for_member(
                    user=u_verifier, tenant_id=tenant_a.id, membership=m_verifier
                )
                return c.post(
                    f"/api/v1/researchops/patents/{pat_id}/verify/",
                    {"decision": VerificationStatus.VERIFIED},
                    format="json",
                ).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            v_codes = list(pool.map(_concurrent_verify, [1, 2]))
        assert sorted(v_codes) == [200, 409]

        # PO-M56-03: VERIFIED bibliographic/doc locked; prosecution updates ok
        assert (
            c_creator.patch(
                f"/api/v1/researchops/patents/{pat_id}/",
                {"title": "Locked Biblio Change"},
                format="json",
            ).status_code
            == 409
        )
        assert (
            c_creator.patch(
                f"/api/v1/researchops/patents/{pat_id}/",
                {"document_file_id": None},
                format="json",
            ).status_code
            == 409
        )

        verified_snapshot = c_verifier.get(
            f"/api/v1/researchops/patents/{pat_id}/"
        ).data
        r_pros = c_creator.patch(
            f"/api/v1/researchops/patents/{pat_id}/",
            {
                "expected_updated_at": verified_snapshot["updated_at"],
                "status": PatentStatus.GRANTED,
                "patent_number": "IN590001",
                "grant_date": "2026-08-10",
            },
            format="json",
        )
        assert r_pros.status_code == 200, r_pros.content
        assert r_pros.data["verification_status"] == VerificationStatus.VERIFIED
        assert r_pros.data["verified_by_membership_id"] == str(m_verifier.id)
        assert r_pros.data["verified_at"] is not None
        assert r_pros.data["status"] == PatentStatus.GRANTED
        assert r_pros.data["patent_number"] == "IN590001"

        # Stale expected_updated_at after prosecution update -> 409
        assert (
            c_creator.patch(
                f"/api/v1/researchops/patents/{pat_id}/",
                {
                    "expected_updated_at": verified_snapshot["updated_at"],
                    "patent_number": "STALE-UPDATE",
                },
                format="json",
            ).status_code
            == 409
        )

        # Verify complete ordered AuditLog history
        with tenant_context(tenant_a.id):
            actions = list(
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(resource_type="patent", resource_id=pat_id)
                .order_by("created_at", "id")
                .values_list("action", flat=True)
            )
            assert actions == [
                "researchops.patent.created",
                "researchops.patent.rejected",
                "researchops.patent.updated",
                "researchops.patent.resubmitted",
                "researchops.patent.verified",
                "researchops.patent.prosecution_updated",
            ]

    def test_m56_pg16_innovation_trl_and_prototypes_lifecycle_and_concurrency(
        self,
    ) -> None:
        """Exercise M5.6-C/D TRL & Prototype APIs, PO-M56-01, GOV-004 & PG16 locks."""
        tag = generate_uuid7().hex[-10:]
        with platform_admin_db_context():
            tenant_a = Tenant.objects.create(
                name=f"M56 Innov Univ {tag}",
                slug=f"m56-inn-{tag}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name="Innov Univ M56",
                billing_email=f"m56-inn-a-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M56 Innov Beta {tag}",
                slug=f"m56-inn-b-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Innov Beta M56",
                billing_email=f"m56-inn-b-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])
        provision_subscription_for_tenant(
            tenant_id=tenant_a.id, initial_status=SubscriptionStatus.ACTIVE
        )
        provision_subscription_for_tenant(
            tenant_id=tenant_b.id, initial_status=SubscriptionStatus.ACTIVE
        )

        def _mk_user(prefix: str, full_name: str, *, mfa: bool = False) -> User:
            u = User.objects.create_user(
                email=f"m56inn-{prefix}-{tag}@labops.internal",
                password="UserM56Inn!2026",
                full_name=full_name,
                mfa_enabled=mfa,
            )
            self._cleanup_users.append(u.id)
            return u

        u_fac = _mk_user("fac", "Dr. Innovator Lead")
        u_coord = _mk_user("coord", "Dr. ECE Coordinator")
        u_cse = _mk_user("cse", "Dr. CSE Head")
        u_b = _mk_user("b", "Tenant B Owner", mfa=True)

        with tenant_context(tenant_a.id):
            roles_a = seed_tenant_default_roles(tenant_id=tenant_a.id).roles_by_slug
            c1 = Campus.objects.create(
                tenant_id=tenant_a.id, name="North", code="NORTH", is_default=True
            )
            d_ece = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="ECE", code="ECE"
            )
            d_cse = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="CSE", code="CSE"
            )

            def _mk_member(
                user: User, role_slug: str, dept: Department, code: str
            ) -> Membership:
                m = Membership.objects.create(
                    tenant_id=tenant_a.id,
                    user=user,
                    primary_campus_id=c1.id,
                    primary_department_id=dept.id,
                    scope_level=ScopeLevel.DEPARTMENT,
                    scoped_campus_ids=[str(c1.id)],
                    scoped_department_ids=[str(dept.id)],
                    employee_code=code,
                )
                MembershipRole.objects.create(
                    tenant_id=tenant_a.id,
                    membership_id=m.id,
                    role_id=roles_a[role_slug].id,
                )
                return cast(Membership, m)

            m_fac = _mk_member(u_fac, "faculty_member", d_ece, "INN-FAC-1")
            m_coord = _mk_member(u_coord, "research_coordinator", d_ece, "INN-CRD-1")
            m_cse = _mk_member(u_cse, "research_coordinator", d_cse, "INN-CSE-1")

            innov_proj = create_research_project(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d_ece.id,
                project_code="INNOV-2026-01",
                title="Autonomous Drone Harvester",
                project_type=ResearchProjectType.INNOVATION,
                principal_investigator_id=m_fac.id,
                status=ResearchProjectStatus.DRAFT,
                scope=ScopeResolver(m_coord),
                caller_permissions=frozenset({"researchops.projects.create"}),
                actor_user_id=u_coord.id,
                actor_membership_id=m_coord.id,
                trusted_internal=True,
            ).project

            fac_proj = create_research_project(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d_ece.id,
                project_code="FAC-2026-01",
                title="Basic Physics Grant",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_fac.id,
                status=ResearchProjectStatus.DRAFT,
                scope=ScopeResolver(m_coord),
                caller_permissions=frozenset({"researchops.projects.create"}),
                actor_user_id=u_coord.id,
                actor_membership_id=m_coord.id,
                trusted_internal=True,
            ).project

            photo_png = FileRecord.objects.create(
                tenant_id=tenant_a.id,
                module=DocumentModule.RESEARCHOPS,
                original_filename="drone_bench.png",
                s3_key=f"tenants/{tenant_a.id}/researchops/prototype/{tag}/drone.png",
                mime_type="image/png",
                size_bytes=8192,
                upload_status=FileUploadStatus.AVAILABLE,
                scan_status=FileScanStatus.SKIPPED,
                uploaded_by_membership_id=m_fac.id,
            )
            bad_pdf = FileRecord.objects.create(
                tenant_id=tenant_a.id,
                module=DocumentModule.RESEARCHOPS,
                original_filename="datasheet.pdf",
                s3_key=f"tenants/{tenant_a.id}/researchops/prototype/{tag}/ds.pdf",
                mime_type="application/pdf",
                size_bytes=1024,
                upload_status=FileUploadStatus.AVAILABLE,
                scan_status=FileScanStatus.CLEAN,
                uploaded_by_membership_id=m_fac.id,
            )

        with tenant_context(tenant_b.id):
            roles_b = seed_tenant_default_roles(tenant_id=tenant_b.id).roles_by_slug
            cb = Campus.objects.create(
                tenant_id=tenant_b.id, name="Beta", code="BETA", is_default=True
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
                employee_code="INN-B-1",
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership_id=m_b.id,
                role_id=roles_b["institution_owner"].id,
            )

        c_fac = _auth_client_for_member(
            user=u_fac, tenant_id=tenant_a.id, membership=m_fac
        )
        c_cse = _auth_client_for_member(
            user=u_cse, tenant_id=tenant_a.id, membership=m_cse
        )
        c_b = _auth_client_for_member(
            user=u_b, tenant_id=tenant_b.id, membership=m_b, mfa_verified=True
        )

        # PO-M56-01: FACULTY_RESEARCH project rejected (400) for innovation & prototypes
        assert (
            c_fac.get(
                f"/api/v1/researchops/projects/{fac_proj.id}/innovation/"
            ).status_code
            == 400
        )
        assert (
            c_fac.post(
                f"/api/v1/researchops/projects/{fac_proj.id}/prototypes/",
                {"name": "Disallowed"},
                format="json",
            ).status_code
            == 400
        )

        # Cross-tenant 404 vs same-tenant out-of-scope CSE 403
        assert (
            c_b.get(
                f"/api/v1/researchops/projects/{innov_proj.id}/innovation/"
            ).status_code
            == 404
        )
        assert (
            c_cse.get(
                f"/api/v1/researchops/projects/{innov_proj.id}/innovation/"
            ).status_code
            == 403
        )

        # Innovation GET & PATCH TRL / stage updates + concurrent optimistic lock
        r_inn_get = c_fac.get(
            f"/api/v1/researchops/projects/{innov_proj.id}/innovation/"
        )
        assert r_inn_get.status_code == 200
        assert r_inn_get.data["trl_level"] == 1

        def _concurrent_trl(target_trl: int) -> int:
            try:
                c = _auth_client_for_member(
                    user=u_fac, tenant_id=tenant_a.id, membership=m_fac
                )
                return c.patch(
                    f"/api/v1/researchops/projects/{innov_proj.id}/innovation/",
                    {
                        "expected_updated_at": r_inn_get.data["updated_at"],
                        "trl_level": target_trl,
                        "incubation_stage": IncubationStage.PROTOTYPING,
                    },
                    format="json",
                ).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            inn_codes = list(pool.map(_concurrent_trl, [4, 5]))
        assert sorted(inn_codes) == [200, 409]

        # Prototype photo rejects .pdf (415) & accepts .png (201) + replay (201) + 422
        assert (
            c_fac.post(
                f"/api/v1/researchops/projects/{innov_proj.id}/prototypes/",
                {"name": "Bad Photo", "photo_file_id": str(bad_pdf.id)},
                format="json",
            ).status_code
            == 415
        )
        proto_body = {
            "name": "Alpha Bench Prototype",
            "version_label": "v1.0",
            "description": "First bench test build",
            "demonstration_date": "2026-09-01",
            "status": PrototypeStatus.TESTED,
            "photo_file_id": str(photo_png.id),
        }
        r_proto = c_fac.post(
            f"/api/v1/researchops/projects/{innov_proj.id}/prototypes/",
            proto_body,
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"proto-create-{tag}",
        )
        assert r_proto.status_code == 201, r_proto.content
        proto_id = uuid.UUID(r_proto.data["id"])
        assert c_fac.post(
            f"/api/v1/researchops/projects/{innov_proj.id}/prototypes/",
            proto_body,
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"proto-create-{tag}",
        ).data["id"] == str(proto_id)
        assert (
            c_fac.post(
                f"/api/v1/researchops/projects/{innov_proj.id}/prototypes/",
                {**proto_body, "name": "Conflict"},
                format="json",
                HTTP_IDEMPOTENCY_KEY=f"proto-create-{tag}",
            ).status_code
            == 422
        )

        # Prototype list query budget + detail + PATCH keeping photo_file_id
        with CaptureQueriesContext(connection) as qctx:
            r_plist = c_fac.get(
                f"/api/v1/researchops/projects/{innov_proj.id}/prototypes/"
            )
            assert r_plist.status_code == 200
            assert r_plist.data["count"] == 1
        assert len(qctx) <= 22

        assert (
            c_fac.post(
                f"/api/v1/researchops/projects/{innov_proj.id}/prototypes/",
                {"name": "Beta Field Prototype", "version_label": "v2.0"},
                format="json",
            ).status_code
            == 201
        )
        with CaptureQueriesContext(connection) as qctx2:
            r_plist2 = c_fac.get(
                f"/api/v1/researchops/projects/{innov_proj.id}/prototypes/"
            )
            assert r_plist2.status_code == 200
            assert r_plist2.data["count"] == 2
        assert len(qctx2) == len(qctx)

        r_p_patch = c_fac.patch(
            f"/api/v1/researchops/projects/{innov_proj.id}/prototypes/{proto_id}/",
            {
                "expected_updated_at": r_proto.data["updated_at"],
                "status": PrototypeStatus.DEMONSTRATED,
                "photo_file_id": str(photo_png.id),
            },
            format="json",
        )
        assert r_p_patch.status_code == 200
        assert r_p_patch.data["status"] == PrototypeStatus.DEMONSTRATED

        # AuditLog dot-delimited events recorded
        with tenant_context(tenant_a.id):
            inn_actions = list(
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(resource_type="innovation_project")
                .values_list("action", flat=True)
            )
            assert "researchops.innovation.updated" in inn_actions
            proto_actions = list(
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(resource_type="prototype_record", resource_id=proto_id)
                .order_by("created_at", "id")
                .values_list("action", flat=True)
            )
            assert proto_actions == [
                "researchops.prototype.created",
                "researchops.prototype.updated",
            ]
