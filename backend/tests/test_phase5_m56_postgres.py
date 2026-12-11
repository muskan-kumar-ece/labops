"""Real PostgreSQL 16 schema, constraint, RLS, scoping & concurrency tests for M5.6."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import date
from typing import Any, cast

import pytest
from django.db import IntegrityError, connection, connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone

from apps.accounts.models import User, UserSession
from apps.core.models import generate_uuid7
from apps.core.tenancy import tenant_context
from apps.organizations.models import (
    Campus,
    Department,
    InstitutionType,
    Membership,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.permissions.evaluator import ScopeResolver
from apps.permissions.models import MembershipRole
from apps.permissions.role_services import seed_tenant_default_roles
from apps.researchops.enums import (
    PatentStatus,
    PublicationType,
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
                tenant_id=tenant_a.id, campus=c1, name="ECE", code="ECE"
            )
            d_cse = Department.objects.create(
                tenant_id=tenant_a.id, campus=c1, name="CSE", code="CSE"
            )
            d_south = Department.objects.create(
                tenant_id=tenant_a.id, campus=c2, name="PHY", code="PHY"
            )
            m_dir = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_dir,
                primary_campus=c1,
                primary_department=d_ece,
                scope_level=ScopeLevel.TENANT,
                employee_code="DIR-56",
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership=m_dir,
                role=roles_a["research_director"],
            )
            m_hod_ece = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_hod_ece,
                primary_campus=c1,
                primary_department=d_ece,
                scope_level=ScopeLevel.DEPARTMENT,
                scoped_campus_ids=[str(c1.id)],
                scoped_department_ids=[str(d_ece.id)],
                employee_code="HOD-ECE-56",
            )
            m_fac = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_fac,
                primary_campus=c1,
                primary_department=d_ece,
                scope_level=ScopeLevel.OWNED_ONLY,
                employee_code="FAC-1-56",
            )
            m_fac2 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_fac2,
                primary_campus=c2,
                primary_department=d_south,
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
                trusted_internal=True,
            )

        with tenant_context(tenant_b.id):
            roles_b = seed_tenant_default_roles(tenant_id=tenant_b.id).roles_by_slug
            cb = Campus.objects.create(
                tenant_id=tenant_b.id, name="Beta Main", code="BETA", is_default=True
            )
            db_ = Department.objects.create(
                tenant_id=tenant_b.id, campus=cb, name="MECH", code="MECH"
            )
            m_b = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=u_b,
                primary_campus=cb,
                primary_department=db_,
                scope_level=ScopeLevel.TENANT,
                employee_code="BETA-1",
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership=m_b,
                role=roles_b["tenant_owner"],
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
            )
            assert summary_dir.verified_publications_count == 3
            assert summary_dir.verified_patents_count == 2
            assert summary_dir.granted_patents_count == 1

            summary_campus_c1 = get_faculty_profile(
                tenant_id=tenant_a.id,
                profile_id=profile_fac.id,
                scope=ScopeResolver(m_fac2),  # CAMPUS scope = c1 only
            )
            assert summary_campus_c1.verified_publications_count == 2
            assert summary_campus_c1.verified_patents_count == 1

            summary_dept_ece = get_faculty_profile(
                tenant_id=tenant_a.id,
                profile_id=profile_fac.id,
                scope=ScopeResolver(m_hod_ece),  # DEPARTMENT scope = d_ece only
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
