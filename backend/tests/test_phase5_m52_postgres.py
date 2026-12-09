"""Real PostgreSQL 16 integration, isolation, quota & concurrency tests for M5.2."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pytest
from django.db import connection, connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.core.exceptions import (
    LabOpsAPIError,
    PermissionDeniedDomainError,
    QuotaExceededError,
    ResourceNotFoundDomainError,
    SubscriptionExpiredError,
    ValidationDomainError,
)
from apps.core.models import generate_uuid7
from apps.core.tenancy import tenant_context
from apps.organizations.models import (
    Campus,
    Department,
    InstitutionType,
    Membership,
    MembershipStatus,
    OrgUnitStatus,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.outbox.models import OutboxEvent
from apps.permissions.evaluator import ScopeResolver
from apps.researchops.enums import (
    IncubationStage,
    PatentStatus,
    ProjectMemberRole,
    PublicationType,
    ResearchProjectStatus,
    ResearchProjectType,
    StudentProfileStatus,
    VerificationStatus,
)
from apps.researchops.exceptions import (
    DuplicateResourceError,
    GovernanceBlockerError,
    InvalidStateTransitionError,
)
from apps.researchops.models import (
    InnovationProject,
    Patent,
    ProjectStatusHistory,
    Publication,
    PublicationAuthor,
    ResearchProject,
    ResearchProjectMember,
)
from apps.researchops.services import (
    InnovationProjectInput,
    create_faculty_profile,
    create_research_project,
    create_student_profile,
    get_faculty_profile,
    get_research_project,
    get_student_profile,
    list_faculty_profiles,
    list_project_status_history,
    list_research_projects,
    list_student_profiles,
    transition_research_project_status,
    update_faculty_profile,
    update_research_project,
    update_student_profile,
)
from apps.subscriptions.models import (
    EntitlementKey,
    Subscription,
    SubscriptionEntitlement,
    SubscriptionStatus,
)
from apps.subscriptions.services import (
    compute_entitlement_usage,
    invalidate_subscription_cache,
    provision_subscription_for_tenant,
)
from config.db_routers import platform_admin_db_context
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)


@pytest.mark.postgres_rls
class TestPhase5M52PostgresIntegration(TransactionTestCase):
    """Verify M5.2 profiles, unified project creation, lifecycle & concurrency."""

    databases = {"default", "platform_admin"}

    def setUp(self) -> None:
        super().setUp()
        self._cleanup_tenants: list[uuid.UUID] = []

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

    def test_m52_pg16_faculty_and_student_profiles_contracts(self) -> None:
        """Verify PG16 faculty/student profiles, RLS, scope, zero seats & races."""
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            {alias: connections[alias] for alias in ("default", "platform_admin")},
            expected_test_db_name=expected_db,
        )

        tag = generate_uuid7().hex[-10:]
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            tenant_a = Tenant.objects.create(
                name=f"M52 Prof Alpha {tag}",
                slug=f"m52-prof-a-{tag}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name="Alpha Univ",
                billing_email=f"m52-pa-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M52 Prof Beta {tag}",
                slug=f"m52-prof-b-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Beta College",
                billing_email=f"m52-pb-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])

        provision_subscription_for_tenant(
            tenant_id=tenant_a.id,
            initial_status=SubscriptionStatus.ACTIVE,
        )
        provision_subscription_for_tenant(
            tenant_id=tenant_b.id,
            initial_status=SubscriptionStatus.ACTIVE,
        )

        u_hod1 = User.objects.create_user(
            email=f"m52-hod1-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="HOD Dept 1",
        )
        u_fac1 = User.objects.create_user(
            email=f"m52-fac1-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="Prof Vikram Sen",
        )
        u_fac2 = User.objects.create_user(
            email=f"m52-fac2-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="Prof Meera Nair",
        )
        u_inv = User.objects.create_user(
            email=f"m52-inv-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="Invited Member",
        )
        u_b = User.objects.create_user(
            email=f"m52-b-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="Tenant B Faculty",
        )

        with tenant_context(tenant_a.id):
            c1 = Campus.objects.create(
                tenant_id=tenant_a.id,
                name="North Campus",
                code="NORTH",
                is_default=True,
            )
            c2 = Campus.objects.create(
                tenant_id=tenant_a.id, name="South Campus", code="SOUTH"
            )
            d1 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="CSE", code="CSE"
            )
            d2 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c2.id, name="ECE", code="ECE"
            )
            m_hod1 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_hod1,
                employee_code="HOD-01",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.DEPARTMENT,
            )
            m_fac1 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_fac1,
                employee_code="FAC-11",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.OWNED_ONLY,
            )
            m_fac2 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_fac2,
                employee_code="FAC-22",
                primary_campus_id=c2.id,
                primary_department_id=d2.id,
                scope_level=ScopeLevel.DEPARTMENT,
            )
            m_inv = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_inv,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                status=MembershipStatus.INVITED,
                scope_level=ScopeLevel.OWNED_ONLY,
            )

        with tenant_context(tenant_b.id):
            cb = Campus.objects.create(
                tenant_id=tenant_b.id, name="Main B", code="MAIN", is_default=True
            )
            db = Department.objects.create(
                tenant_id=tenant_b.id, campus_id=cb.id, name="BIO", code="BIO"
            )
            m_b = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=u_b,
                primary_campus_id=cb.id,
                primary_department_id=db.id,
                scope_level=ScopeLevel.TENANT,
            )

        with tenant_context(tenant_a.id):
            scope_hod1 = ScopeResolver(m_hod1)
            scope_fac1 = ScopeResolver(m_fac1)
            hod_perms = frozenset(
                {
                    "researchops.profiles.manage",
                    "researchops.students.manage",
                    "researchops.projects.view",
                    "researchops.projects.create",
                }
            )
            fac_perms = frozenset(
                {
                    "researchops.profiles.manage",
                    "researchops.students.manage",
                    "researchops.projects.view",
                }
            )

            # Inactive membership and cross-tenant membership rejected
            with pytest.raises(ValidationDomainError):
                create_faculty_profile(
                    tenant_id=tenant_a.id,
                    membership_id=m_inv.id,
                    department_id=d1.id,
                    scope=scope_hod1,
                    caller_permissions=hod_perms,
                    actor_user_id=u_hod1.id,
                    actor_membership_id=m_hod1.id,
                )
            with pytest.raises(ResourceNotFoundDomainError):
                create_faculty_profile(
                    tenant_id=tenant_a.id,
                    membership_id=m_b.id,
                    department_id=d1.id,
                    scope=scope_hod1,
                    caller_permissions=hod_perms,
                    actor_user_id=u_hod1.id,
                    actor_membership_id=m_hod1.id,
                )

            # Campus/dept mismatch blocked before composite FK error
            with pytest.raises(ValidationDomainError):
                create_faculty_profile(
                    tenant_id=tenant_a.id,
                    membership_id=m_fac1.id,
                    campus_id=c2.id,
                    department_id=d1.id,
                    scope=scope_hod1,
                    caller_permissions=hod_perms,
                    actor_user_id=u_hod1.id,
                    actor_membership_id=m_hod1.id,
                )

            # Create faculty profile for m_fac1
            fp1 = create_faculty_profile(
                tenant_id=tenant_a.id,
                membership_id=m_fac1.id,
                department_id=d1.id,
                designation="Associate Professor",
                highest_qualification="Ph.D.",
                research_areas=["AI", "Edge Systems"],
                orcid_id="0000-0002-1825-0097",
                scopus_id="57201234567",
                google_scholar_url="https://scholar.google.com/citations?user=sen",
                scope=scope_fac1,
                caller_permissions=fac_perms,
                actor_user_id=u_fac1.id,
                actor_membership_id=m_fac1.id,
            )
            assert fp1.campus_id == c1.id

            # Duplicate 1:1 profile prevented
            with pytest.raises(DuplicateResourceError):
                create_faculty_profile(
                    tenant_id=tenant_a.id,
                    membership_id=m_fac1.id,
                    department_id=d1.id,
                    scope=scope_hod1,
                    caller_permissions=hod_perms,
                    actor_user_id=u_hod1.id,
                    actor_membership_id=m_hod1.id,
                )

            # Populate linked projects, publication & patent for aggregated summary
            proj_active = ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                project_code=f"AGG-A-{tag[:4]}",
                title="Edge Accelerator",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_fac1.id,
                created_by_membership_id=m_fac1.id,
                status=ResearchProjectStatus.IN_PROGRESS,
            )
            ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                project_code=f"AGG-D-{tag[:4]}",
                title="Excluded Draft",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_fac1.id,
                created_by_membership_id=m_fac1.id,
                status=ResearchProjectStatus.DRAFT,
            )
            pub_ver = Publication.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                research_project_id=proj_active.id,
                title="Verified Paper",
                publication_type=PublicationType.JOURNAL,
                venue_name="IEEE TCAD",
                publication_year=2026,
                verification_status=VerificationStatus.VERIFIED,
                created_by_membership_id=m_fac1.id,
            )
            PublicationAuthor.objects.create(
                tenant_id=tenant_a.id,
                publication_id=pub_ver.id,
                membership_id=m_fac1.id,
                author_order=1,
            )
            Patent.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                research_project_id=proj_active.id,
                title="Edge Patent",
                application_number=f"IN-PAT-{tag[:6]}",
                filing_date=date(2025, 1, 1),
                grant_date=date(2026, 1, 1),
                status=PatentStatus.GRANTED,
                verification_status=VerificationStatus.VERIFIED,
                lead_inventor_membership_id=m_fac1.id,
            )

            fp1 = update_faculty_profile(
                tenant_id=tenant_a.id,
                profile_id=fp1.id,
                designation="Professor",
                expected_updated_at=fp1.updated_at,
                scope=scope_fac1,
                caller_permissions=fac_perms,
                actor_user_id=u_fac1.id,
                actor_membership_id=m_fac1.id,
            )
            summary = get_faculty_profile(
                tenant_id=tenant_a.id,
                profile_id=fp1.id,
                scope=scope_hod1,
                caller_permissions=hod_perms,
            )
            assert summary.full_name == "Prof Vikram Sen"
            assert summary.active_projects_count == 1
            assert summary.verified_publications_count == 1
            assert summary.verified_patents_count == 1
            assert summary.granted_patents_count == 1
            assert len(summary.projects) == 1

        # Concurrent faculty_profile creation race -> strictly 1 OK + 1 Duplicate
        # (Executed outside main tenant_context so setup writes are committed first.)
        barrier = threading.Barrier(2)

        def _race_faculty() -> str:
            try:
                barrier.wait(timeout=5)
                with tenant_context(tenant_a.id):
                    create_faculty_profile(
                        tenant_id=tenant_a.id,
                        membership_id=m_fac2.id,
                        department_id=d2.id,
                        designation="Assistant Professor",
                        scope=ScopeResolver(m_fac2),
                        caller_permissions=fac_perms,
                        actor_user_id=u_fac2.id,
                        actor_membership_id=m_fac2.id,
                    )
                return "OK"
            except DuplicateResourceError:
                return "DUP"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = [pool.submit(_race_faculty) for _ in range(2)]
            assert sorted(f.result() for f in outcomes) == ["DUP", "OK"]

        with tenant_context(tenant_a.id):
            # Department HOD 1 only sees Dept 1 faculty profiles in list
            assert [
                p.membership_id
                for p in list_faculty_profiles(
                    tenant_id=tenant_a.id,
                    scope=scope_hod1,
                    caller_permissions=hod_perms,
                )
            ] == [m_fac1.id]

            # Student profile creation: zero User/Membership or seat consumption
            users_before = User.objects.count()
            members_before = Membership.objects.count()
            seat_usage_before = compute_entitlement_usage(
                tenant_id=tenant_a.id, entitlement_key=EntitlementKey.MAX_STAFF_USERS
            )

            stu1 = create_student_profile(
                tenant_id=tenant_a.id,
                department_id=d1.id,
                roll_number=f"24CS-{tag[:4]}",
                full_name="Asha Rao",
                email="ASHA@ALPHAU.EDU",
                phone="+91 98765 43210",
                program="B.Tech CSE",
                current_semester=4,
                graduation_year=2028,
                scope=scope_hod1,
                caller_permissions=hod_perms,
                actor_user_id=u_hod1.id,
                actor_membership_id=m_hod1.id,
            )
            assert stu1.membership_id is None
            assert User.objects.count() == users_before
            assert Membership.objects.count() == members_before
            assert (
                compute_entitlement_usage(
                    tenant_id=tenant_a.id,
                    entitlement_key=EntitlementKey.MAX_STAFF_USERS,
                )
                == seat_usage_before
            )

            # Case-insensitive duplicate roll number blocked in Tenant A
            with pytest.raises(DuplicateResourceError):
                create_student_profile(
                    tenant_id=tenant_a.id,
                    department_id=d1.id,
                    roll_number=stu1.roll_number.lower(),
                    full_name="Collision Student",
                    scope=scope_hod1,
                    caller_permissions=hod_perms,
                    actor_user_id=u_hod1.id,
                    actor_membership_id=m_hod1.id,
                )

            # Role without students.manage denied (403); OWNED_ONLY isolated to team
            with pytest.raises(PermissionDeniedDomainError):
                get_student_profile(
                    tenant_id=tenant_a.id,
                    student_profile_id=stu1.id,
                    scope=scope_hod1,
                    caller_permissions={"researchops.projects.view"},
                )
            with pytest.raises(PermissionDeniedDomainError):
                get_student_profile(
                    tenant_id=tenant_a.id,
                    student_profile_id=stu1.id,
                    scope=scope_fac1,
                    caller_permissions=fac_perms,
                )
            assert (
                list_student_profiles(
                    tenant_id=tenant_a.id,
                    scope=scope_fac1,
                    caller_permissions=fac_perms,
                )
                == []
            )
            # Attach stu1 to proj_active -> OWNED_ONLY faculty now sees stu1 cleanly
            ResearchProjectMember.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=proj_active.id,
                student_profile_id=stu1.id,
                member_role=ProjectMemberRole.STUDENT_LEAD,
            )
            assert [
                s.id
                for s in list_student_profiles(
                    tenant_id=tenant_a.id,
                    scope=scope_fac1,
                    caller_permissions=fac_perms,
                )
            ] == [stu1.id]

            stu1 = update_student_profile(
                tenant_id=tenant_a.id,
                student_profile_id=stu1.id,
                current_semester=5,
                status=StudentProfileStatus.ACTIVE,
                expected_updated_at=stu1.updated_at,
                scope=scope_hod1,
                caller_permissions=hod_perms,
                actor_user_id=u_hod1.id,
                actor_membership_id=m_hod1.id,
            )
            assert stu1.current_semester == 5
            assert (
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(
                    action="researchops.student_profile_updated",
                    resource_id=stu1.id,
                )
                .count()
                == 1
            )

        # Concurrent duplicate student roll race (outside main tenant_context)
        roll_barrier = threading.Barrier(2)

        def _race_student_roll() -> str:
            try:
                roll_barrier.wait(timeout=5)
                with tenant_context(tenant_a.id):
                    create_student_profile(
                        tenant_id=tenant_a.id,
                        department_id=d1.id,
                        roll_number=f"RACE-{tag[:5]}",
                        full_name="Race Student",
                        scope=scope_hod1,
                        caller_permissions=hod_perms,
                        actor_user_id=u_hod1.id,
                        actor_membership_id=m_hod1.id,
                    )
                return "OK"
            except DuplicateResourceError:
                return "DUP"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = [pool.submit(_race_student_roll) for _ in range(2)]
            assert sorted(f.result() for f in outcomes) == ["DUP", "OK"]

        # Same roll number succeeds in Tenant B + FORCE RLS blocks Tenant A view
        with tenant_context(tenant_b.id):
            stu_b = create_student_profile(
                tenant_id=tenant_b.id,
                department_id=db.id,
                roll_number=stu1.roll_number,
                full_name="Tenant B Same Roll",
                scope=ScopeResolver(m_b),
                caller_permissions={"researchops.students.manage"},
                actor_user_id=u_b.id,
                actor_membership_id=m_b.id,
            )
            assert stu_b.roll_number == stu1.roll_number
            with pytest.raises(ResourceNotFoundDomainError):
                get_faculty_profile(
                    tenant_id=tenant_b.id,
                    profile_id=fp1.id,
                    scope=ScopeResolver(m_b),
                    caller_permissions={"researchops.projects.view"},
                )

        # Outside tenant_context, RLS denies access cleanly
        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM faculty_profiles;")
            assert cursor.fetchone()[0] == 0
            cursor.execute("SELECT COUNT(*) FROM student_profiles;")
            assert cursor.fetchone()[0] == 0

    def test_m52_pg16_project_creation_lifecycle_quotas_and_concurrency(self) -> None:
        """Verify PG16 project creation, all lifecycle paths, quotas & races."""
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            {alias: connections[alias] for alias in ("default", "platform_admin")},
            expected_test_db_name=expected_db,
        )

        tag = generate_uuid7().hex[-10:]
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            tenant = Tenant.objects.create(
                name=f"M52 Lifecycle {tag}",
                slug=f"m52-life-{tag}",
                institution_type=InstitutionType.PRIVATE_UNIVERSITY,
                legal_name="Lifecycle Univ",
                billing_email=f"m52-life-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_other = Tenant.objects.create(
                name=f"M52 Other {tag}",
                slug=f"m52-oth-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Other Univ",
                billing_email=f"m52-oth-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.extend([tenant.id, tenant_other.id])

        sub, _ = provision_subscription_for_tenant(
            tenant_id=tenant.id,
            initial_status=SubscriptionStatus.ACTIVE,
        )
        provision_subscription_for_tenant(
            tenant_id=tenant_other.id,
            initial_status=SubscriptionStatus.ACTIVE,
        )
        # Strict GOV-004 quotas: 1 faculty project, 1 student project
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            for key in (
                EntitlementKey.MAX_RESEARCH_PROJECTS,
                EntitlementKey.MAX_STUDENT_PROJECTS,
            ):
                SubscriptionEntitlement.objects.update_or_create(
                    tenant_id=tenant.id,
                    subscription=sub,
                    entitlement_key=key,
                    defaults={"limit_value": 1, "is_unlimited": False},
                )

        u_pi = User.objects.create_user(
            email=f"m52-pi-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="PI User",
        )
        u_coord = User.objects.create_user(
            email=f"m52-coord-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="Research Coordinator",
        )
        u_other = User.objects.create_user(
            email=f"m52-o-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="Other Tenant Member",
        )

        with tenant_context(tenant.id):
            c = Campus.objects.create(
                tenant_id=tenant.id, name="Main", code="MAIN", is_default=True
            )
            d = Department.objects.create(
                tenant_id=tenant.id, campus_id=c.id, name="ECE", code="ECE"
            )
            d_inactive = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=c.id,
                name="Old",
                code="OLD",
                status=OrgUnitStatus.INACTIVE,
            )
            m_pi = Membership.objects.create(
                tenant_id=tenant.id,
                user=u_pi,
                primary_campus_id=c.id,
                primary_department_id=d.id,
                scope_level=ScopeLevel.OWNED_ONLY,
            )
            m_coord = Membership.objects.create(
                tenant_id=tenant.id,
                user=u_coord,
                primary_campus_id=c.id,
                primary_department_id=d.id,
                scope_level=ScopeLevel.TENANT,
            )

        with tenant_context(tenant_other.id):
            co = Campus.objects.create(
                tenant_id=tenant_other.id, name="O Main", code="MAIN", is_default=True
            )
            do = Department.objects.create(
                tenant_id=tenant_other.id, campus_id=co.id, name="ME", code="ME"
            )
            m_other = Membership.objects.create(
                tenant_id=tenant_other.id,
                user=u_other,
                primary_campus_id=co.id,
                primary_department_id=do.id,
                scope_level=ScopeLevel.TENANT,
            )

        with tenant_context(tenant.id):
            scope_pi = ScopeResolver(m_pi)
            scope_coord = ScopeResolver(m_coord)
            pi_perms = frozenset(
                {
                    "researchops.projects.view",
                    "researchops.projects.create",
                    "researchops.projects.update",
                }
            )
            coord_perms = frozenset(
                {
                    "researchops.projects.view",
                    "researchops.projects.create",
                    "researchops.projects.update",
                    "researchops.projects.approve",
                }
            )

            # Inactive department, missing PI, bad dates rejected cleanly
            with pytest.raises(ValidationDomainError):
                create_research_project(
                    tenant_id=tenant.id,
                    department_id=d_inactive.id,
                    project_code="FAC-BAD-DEPT",
                    title="Inactive Dept",
                    project_type=ResearchProjectType.STUDENT_PROJECT,
                    scope=scope_coord,
                    caller_permissions=coord_perms,
                    actor_user_id=u_coord.id,
                    actor_membership_id=m_coord.id,
                )
            with pytest.raises(ValidationDomainError, match="principal_investigator"):
                create_research_project(
                    tenant_id=tenant.id,
                    department_id=d.id,
                    project_code="FAC-NO-PI",
                    title="Missing PI",
                    project_type=ResearchProjectType.FACULTY_RESEARCH,
                    principal_investigator_id=None,
                    scope=scope_coord,
                    caller_permissions=coord_perms,
                    actor_user_id=u_coord.id,
                    actor_membership_id=m_coord.id,
                )
            with pytest.raises(ValidationDomainError, match="expected_end_date"):
                create_research_project(
                    tenant_id=tenant.id,
                    department_id=d.id,
                    project_code="STU-BAD-DATES",
                    title="Bad Dates",
                    project_type=ResearchProjectType.STUDENT_PROJECT,
                    start_date=date(2026, 8, 10),
                    expected_end_date=date(2026, 8, 1),
                    scope=scope_coord,
                    caller_permissions=coord_perms,
                    actor_user_id=u_coord.id,
                    actor_membership_id=m_coord.id,
                )

            # Create INNOVATION DRAFT (1:1 InnovationProject, history, audit, outbox)
            inn_res = create_research_project(
                tenant_id=tenant.id,
                department_id=d.id,
                project_code="INN-M52-01",
                title="Autonomous Drone Node",
                project_type=ResearchProjectType.INNOVATION,
                status=ResearchProjectStatus.DRAFT,
                innovation=InnovationProjectInput(
                    problem_statement="Indoor campus inspection",
                    trl_level=3,
                    incubation_stage=IncubationStage.PROTOTYPING,
                    target_sector="Robotics",
                ),
                scope=scope_pi,
                caller_permissions=pi_perms,
                actor_user_id=u_pi.id,
                actor_membership_id=m_pi.id,
            )
            assert inn_res.innovation_profile is not None
            assert inn_res.innovation_profile.trl_level == 3
            assert inn_res.history_entry.from_status is None
            assert inn_res.history_entry.to_status == ResearchProjectStatus.DRAFT

            # Non-DRAFT INNOVATION creation & transition fail closed w/ ZERO leakage
            pre_rp_cnt = ResearchProject.objects.for_tenant(tenant.id).count()
            pre_inn_cnt = InnovationProject.objects.for_tenant(tenant.id).count()
            pre_hist_cnt = ProjectStatusHistory.objects.for_tenant(tenant.id).count()
            pre_aud_cnt = AuditLog.objects.for_tenant(tenant.id).count()
            pre_obx_cnt = OutboxEvent.objects.for_tenant(tenant.id).count()

            with pytest.raises(GovernanceBlockerError):
                create_research_project(
                    tenant_id=tenant.id,
                    department_id=d.id,
                    project_code="INN-M52-BLOCK",
                    title="Blocked Non-Draft Innovation",
                    project_type=ResearchProjectType.INNOVATION,
                    status=ResearchProjectStatus.PROPOSED,
                    scope=scope_pi,
                    caller_permissions=pi_perms,
                    actor_user_id=u_pi.id,
                    actor_membership_id=m_pi.id,
                )
            with pytest.raises(GovernanceBlockerError):
                transition_research_project_status(
                    tenant_id=tenant.id,
                    project_id=inn_res.project.id,
                    to_status=ResearchProjectStatus.IN_PROGRESS,
                    scope=scope_pi,
                    caller_permissions=pi_perms,
                    actor_user_id=u_pi.id,
                    actor_membership_id=m_pi.id,
                )
            assert ResearchProject.objects.for_tenant(tenant.id).count() == pre_rp_cnt
            assert (
                InnovationProject.objects.for_tenant(tenant.id).count() == pre_inn_cnt
            )
            assert (
                ProjectStatusHistory.objects.for_tenant(tenant.id).count()
                == pre_hist_cnt
            )
            assert AuditLog.objects.for_tenant(tenant.id).count() == pre_aud_cnt
            assert OutboxEvent.objects.for_tenant(tenant.id).count() == pre_obx_cnt

            # Create FACULTY_RESEARCH in PROPOSED (uses max_research_projects=1)
            fac1 = create_research_project(
                tenant_id=tenant.id,
                department_id=d.id,
                project_code="FAC-M52-01",
                title="Quantum RF Transceiver",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_pi.id,
                start_date=date(2026, 1, 15),
                expected_end_date=date(2026, 12, 31),
                status=ResearchProjectStatus.PROPOSED,
                scope=scope_pi,
                caller_permissions=pi_perms,
                actor_user_id=u_pi.id,
                actor_membership_id=m_pi.id,
            )
            assert fac1.project.status == ResearchProjectStatus.PROPOSED
            # Duplicate case-insensitive project code prevented
            with pytest.raises(DuplicateResourceError):
                create_research_project(
                    tenant_id=tenant.id,
                    department_id=d.id,
                    project_code="fac-m52-01",
                    title="Duplicate Code",
                    project_type=ResearchProjectType.STUDENT_PROJECT,
                    scope=scope_coord,
                    caller_permissions=coord_perms,
                    actor_user_id=u_coord.id,
                    actor_membership_id=m_coord.id,
                )

            # Second non-draft FACULTY_RESEARCH blocked (max_research_projects=1)
            with pytest.raises(QuotaExceededError):
                create_research_project(
                    tenant_id=tenant.id,
                    department_id=d.id,
                    project_code="FAC-M52-02",
                    title="Over Quota Faculty",
                    project_type=ResearchProjectType.FACULTY_RESEARCH,
                    principal_investigator_id=m_pi.id,
                    status=ResearchProjectStatus.PROPOSED,
                    scope=scope_pi,
                    caller_permissions=pi_perms,
                    actor_user_id=u_pi.id,
                    actor_membership_id=m_pi.id,
                )

            # STUDENT_PROJECT succeeds independently under max_student_projects=1
            stu1 = create_research_project(
                tenant_id=tenant.id,
                department_id=d.id,
                project_code="STU-M52-01",
                title="Robotics Capstone",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                status=ResearchProjectStatus.IN_PROGRESS,
                start_date=date(2026, 2, 1),
                scope=scope_coord,
                caller_permissions=coord_perms,
                actor_user_id=u_coord.id,
                actor_membership_id=m_coord.id,
            )
            assert stu1.project.status == ResearchProjectStatus.IN_PROGRESS

            # Full student direct-start lifecycle: IN_PROGRESS <-> ON_HOLD -> COMPLETED
            t_hold = transition_research_project_status(
                tenant_id=tenant.id,
                project_id=stu1.project.id,
                to_status=ResearchProjectStatus.ON_HOLD,
                remarks="Waiting on PCB fabrication",
                scope=scope_coord,
                caller_permissions=coord_perms,
                actor_user_id=u_coord.id,
                actor_membership_id=m_coord.id,
            )
            t_resume = transition_research_project_status(
                tenant_id=tenant.id,
                project_id=stu1.project.id,
                to_status=ResearchProjectStatus.IN_PROGRESS,
                scope=scope_coord,
                caller_permissions=coord_perms,
                actor_user_id=u_coord.id,
                actor_membership_id=m_coord.id,
                expected_updated_at=t_hold.project.updated_at,
            )
            t_done = transition_research_project_status(
                tenant_id=tenant.id,
                project_id=stu1.project.id,
                to_status=ResearchProjectStatus.COMPLETED,
                remarks="All deliverables passed",
                outcome_summary="Demonstrated closed-loop drone PID controller.",
                scope=scope_coord,
                caller_permissions=coord_perms,
                actor_user_id=u_coord.id,
                actor_membership_id=m_coord.id,
                expected_updated_at=t_resume.project.updated_at,
            )
            assert (
                t_done.project.outcome_summary
                == "Demonstrated closed-loop drone PID controller."
            )
            assert t_done.project.actual_end_date is not None
            # Terminal state exit raises 409 Conflict without mutating history
            with pytest.raises(InvalidStateTransitionError):
                transition_research_project_status(
                    tenant_id=tenant.id,
                    project_id=stu1.project.id,
                    to_status=ResearchProjectStatus.IN_PROGRESS,
                    scope=scope_coord,
                    caller_permissions=coord_perms,
                    actor_user_id=u_coord.id,
                    actor_membership_id=m_coord.id,
                )
            stu_hist = list_project_status_history(
                tenant_id=tenant.id,
                project_id=stu1.project.id,
                scope=scope_coord,
                caller_permissions=coord_perms,
            )
            assert [(h.from_status, h.to_status) for h in stu_hist] == [
                (None, ResearchProjectStatus.IN_PROGRESS),
                (
                    ResearchProjectStatus.IN_PROGRESS,
                    ResearchProjectStatus.ON_HOLD,
                ),
                (
                    ResearchProjectStatus.ON_HOLD,
                    ResearchProjectStatus.IN_PROGRESS,
                ),
                (
                    ResearchProjectStatus.IN_PROGRESS,
                    ResearchProjectStatus.COMPLETED,
                ),
            ]

            # Faculty workflow: PROPOSED -> UNDER_REVIEW -> DRAFT (frees slot!)
            f_rev = transition_research_project_status(
                tenant_id=tenant.id,
                project_id=fac1.project.id,
                to_status=ResearchProjectStatus.UNDER_REVIEW,
                scope=scope_coord,
                caller_permissions=coord_perms,
                actor_user_id=u_coord.id,
                actor_membership_id=m_coord.id,
            )
            f_ret = transition_research_project_status(
                tenant_id=tenant.id,
                project_id=fac1.project.id,
                to_status=ResearchProjectStatus.DRAFT,
                remarks="Add budget breakdown",
                scope=scope_coord,
                caller_permissions=coord_perms,
                actor_user_id=u_coord.id,
                actor_membership_id=m_coord.id,
                expected_updated_at=f_rev.project.updated_at,
            )
            assert f_ret.project.status == ResearchProjectStatus.DRAFT

        # Concurrent non-draft faculty creation race hits quota advisory lock!
        # Main tenant_context committed above so setup locks are released cleanly.
        race_barrier = threading.Barrier(2)

        def _race_faculty_quota(idx: int) -> str:
            try:
                race_barrier.wait(timeout=5)
                with tenant_context(tenant.id):
                    create_research_project(
                        tenant_id=tenant.id,
                        department_id=d.id,
                        project_code=f"FAC-RACE-{idx}",
                        title=f"Race Project {idx}",
                        project_type=ResearchProjectType.FACULTY_RESEARCH,
                        principal_investigator_id=m_pi.id,
                        status=ResearchProjectStatus.PROPOSED,
                        scope=scope_coord,
                        caller_permissions=coord_perms,
                        actor_user_id=u_coord.id,
                        actor_membership_id=m_coord.id,
                    )
                return "OK"
            except QuotaExceededError:
                return "QUOTA"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            r_outcomes = [pool.submit(_race_faculty_quota, i) for i in (1, 2)]
            assert sorted(f.result() for f in r_outcomes) == ["OK", "QUOTA"]

        with tenant_context(tenant.id):
            refreshed = get_research_project(
                tenant_id=tenant.id,
                project_id=fac1.project.id,
                scope=scope_coord,
                caller_permissions=coord_perms,
            )
            stale_ts = refreshed.updated_at

        # Concurrent optimistic update race on fac1: 1 succeeds, 1 hits 409
        upd_barrier = threading.Barrier(2)

        def _race_update(idx: int) -> str:
            try:
                upd_barrier.wait(timeout=5)
                with tenant_context(tenant.id):
                    update_research_project(
                        tenant_id=tenant.id,
                        project_id=fac1.project.id,
                        title=f"Concurrent Title {idx}",
                        expected_updated_at=stale_ts,
                        scope=scope_coord,
                        caller_permissions=coord_perms,
                        actor_user_id=u_coord.id,
                        actor_membership_id=m_coord.id,
                    )
                return "OK"
            except LabOpsAPIError as exc:
                if exc.status_code == 409:
                    return "CONFLICT"
                raise
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            u_outcomes = [pool.submit(_race_update, i) for i in (1, 2)]
            assert sorted(f.result() for f in u_outcomes) == ["CONFLICT", "OK"]

        # Check GRACE_PERIOD subscription write restriction on PG16
        # Must execute outside tenant_context() so Tier2SubscriptionManager routes
        # to platform_admin rather than active tenant default connection.
        now_ts = timezone.now()
        with (
            platform_admin_db_context(),
            transaction.atomic(using="platform_admin"),
        ):
            Subscription.objects.filter(id=sub.id).update(
                status=SubscriptionStatus.GRACE_PERIOD,
                starts_at=now_ts - timedelta(days=366),
                expires_at=now_ts - timedelta(days=1),
            )
        invalidate_subscription_cache(tenant.id)

        with tenant_context(tenant.id):
            with pytest.raises(SubscriptionExpiredError):
                transition_research_project_status(
                    tenant_id=tenant.id,
                    project_id=fac1.project.id,
                    to_status=ResearchProjectStatus.PROPOSED,
                    scope=scope_coord,
                    caller_permissions=coord_perms,
                    actor_user_id=u_coord.id,
                    actor_membership_id=m_coord.id,
                )
            with pytest.raises(SubscriptionExpiredError):
                create_research_project(
                    tenant_id=tenant.id,
                    department_id=d.id,
                    project_code="FAC-GRACE-DRAFT",
                    title="Blocked in Grace Period",
                    project_type=ResearchProjectType.STUDENT_PROJECT,
                    status=ResearchProjectStatus.DRAFT,
                    scope=scope_coord,
                    caller_permissions=coord_perms,
                    actor_user_id=u_coord.id,
                    actor_membership_id=m_coord.id,
                )

            # Scoped list filter check (OWNED_ONLY PI does not see coord-only stu1)
            pi_projects = list_research_projects(
                tenant_id=tenant.id,
                scope=scope_pi,
                caller_permissions=pi_perms,
            )
            pi_ids = {p.id for p in pi_projects}
            assert fac1.project.id in pi_ids
            assert stu1.project.id not in pi_ids

        # Cross-tenant isolation check
        with tenant_context(tenant_other.id):
            with pytest.raises(ResourceNotFoundDomainError):
                get_research_project(
                    tenant_id=tenant_other.id,
                    project_id=fac1.project.id,
                    scope=ScopeResolver(m_other),
                    caller_permissions={"researchops.projects.view"},
                )
            same_code_other = create_research_project(
                tenant_id=tenant_other.id,
                department_id=do.id,
                project_code="FAC-M52-01",
                title="Same Code in Tenant Other",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                scope=ScopeResolver(m_other),
                caller_permissions={"researchops.projects.create"},
                actor_user_id=u_other.id,
                actor_membership_id=m_other.id,
            )
            assert same_code_other.project.project_code == "FAC-M52-01"
