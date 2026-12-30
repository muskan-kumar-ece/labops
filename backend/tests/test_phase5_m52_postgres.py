"""Real PostgreSQL 16 integration, isolation, quota & concurrency tests for M5.2."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pytest
from django.db import IntegrityError, connection, connections, transaction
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
    GuideRole,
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
    InvalidStateTransitionError,
)
from apps.researchops.models import (
    InnovationProject,
    Patent,
    ProjectGuide,
    ProjectStatusHistory,
    Publication,
    PublicationAuthor,
    ResearchProject,
    ResearchProjectMember,
    StudentProfile,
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
                    "researchops.projects.approve",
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
                program="B.Tech CSE",
                current_semester=4,
                graduation_year=2028,
                scope=scope_hod1,
                caller_permissions=hod_perms,
                actor_user_id=u_hod1.id,
                actor_membership_id=m_hod1.id,
            )
            assert stu1.email == ""
            assert stu1.phone == ""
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

            # GOV-024 service-boundary rejection on PG16 (create + update, zero writes)
            for pii_kw in (
                {"email": "asha@alphau.edu"},
                {"email": ""},
                {"email": None},
                {"phone": "+91 98765 43210"},
                {"phone": ""},
                {"phone": None},
            ):
                with pytest.raises(ValidationDomainError, match="GOV-024"):
                    create_student_profile(
                        tenant_id=tenant_a.id,
                        department_id=d1.id,
                        roll_number=f"24CS-REJ-{tag[:4]}",
                        full_name="Rejected PII",
                        scope=scope_hod1,
                        caller_permissions=hod_perms,
                        actor_user_id=u_hod1.id,
                        actor_membership_id=m_hod1.id,
                        **pii_kw,
                    )
                with pytest.raises(ValidationDomainError, match="GOV-024"):
                    update_student_profile(
                        tenant_id=tenant_a.id,
                        student_profile_id=stu1.id,
                        scope=scope_hod1,
                        caller_permissions=hod_perms,
                        actor_user_id=u_hod1.id,
                        actor_membership_id=m_hod1.id,
                        **pii_kw,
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
        # Strict GOV-004 quotas: 1 faculty, 1 student, 1 innovation project
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            for key in (
                EntitlementKey.MAX_RESEARCH_PROJECTS,
                EntitlementKey.MAX_STUDENT_PROJECTS,
                EntitlementKey.MAX_INNOVATION_PROJECTS,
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

            # Non-PI / non-approver direct start hits 403 before quota checks;
            # Approver direct start unlocks IN_PROGRESS using max_innovation_projects=1,
            # after which additional non-draft INNOVATION fails closed w/ ZERO writes.
            with pytest.raises(PermissionDeniedDomainError):
                transition_research_project_status(
                    tenant_id=tenant.id,
                    project_id=inn_res.project.id,
                    to_status=ResearchProjectStatus.IN_PROGRESS,
                    scope=scope_pi,
                    caller_permissions=pi_perms,
                    actor_user_id=u_pi.id,
                    actor_membership_id=m_pi.id,
                )
            inn_started = transition_research_project_status(
                tenant_id=tenant.id,
                project_id=inn_res.project.id,
                to_status=ResearchProjectStatus.IN_PROGRESS,
                remarks="Approved direct start",
                scope=scope_coord,
                caller_permissions=coord_perms,
                actor_user_id=u_coord.id,
                actor_membership_id=m_coord.id,
            )
            assert inn_started.project.status == ResearchProjectStatus.IN_PROGRESS

            pre_rp_cnt = ResearchProject.objects.for_tenant(tenant.id).count()
            pre_inn_cnt = InnovationProject.objects.for_tenant(tenant.id).count()
            pre_hist_cnt = ProjectStatusHistory.objects.for_tenant(tenant.id).count()
            pre_aud_cnt = AuditLog.objects.for_tenant(tenant.id).count()
            pre_obx_cnt = OutboxEvent.objects.for_tenant(tenant.id).count()

            with pytest.raises(QuotaExceededError):
                create_research_project(
                    tenant_id=tenant.id,
                    department_id=d.id,
                    project_code="INN-M52-BLOCK",
                    title="Over Quota Innovation",
                    project_type=ResearchProjectType.INNOVATION,
                    status=ResearchProjectStatus.PROPOSED,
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

    def test_m52_pg16_review_remediation_auth_scope_and_case_concurrency(
        self,
    ) -> None:
        """Verify PG16 direct start auth, scoped aggregation & case-variant races."""
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            {alias: connections[alias] for alias in ("default", "platform_admin")},
            expected_test_db_name=expected_db,
        )

        # Verify PostgreSQL functional unique indexes from M5.2 migration 0005
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT tablename, indexname
                FROM pg_indexes
                WHERE schemaname = 'public'
                  AND indexname IN (
                    'uq_students_tenant_roll_lower',
                    'uq_projects_tenant_code_lower'
                  )
                ORDER BY indexname;
                """
            )
            pg_idx = dict(cursor.fetchall())
        assert pg_idx == {
            "research_projects": "uq_projects_tenant_code_lower",
            "student_profiles": "uq_students_tenant_roll_lower",
        }

        tag = generate_uuid7().hex[-10:]
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            tenant_a = Tenant.objects.create(
                name=f"M52 Rev A {tag}",
                slug=f"m52-rev-a-{tag}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name="Rev Univ A",
                billing_email=f"m52-rev-a-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M52 Rev B {tag}",
                slug=f"m52-rev-b-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Rev Univ B",
                billing_email=f"m52-rev-b-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])

        sub_a, _ = provision_subscription_for_tenant(
            tenant_id=tenant_a.id,
            initial_status=SubscriptionStatus.ACTIVE,
        )
        provision_subscription_for_tenant(
            tenant_id=tenant_b.id,
            initial_status=SubscriptionStatus.ACTIVE,
        )
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            for key in (
                EntitlementKey.MAX_RESEARCH_PROJECTS,
                EntitlementKey.MAX_STUDENT_PROJECTS,
            ):
                SubscriptionEntitlement.objects.update_or_create(
                    tenant_id=tenant_a.id,
                    subscription=sub_a,
                    entitlement_key=key,
                    defaults={"limit_value": 10, "is_unlimited": False},
                )

        u_fac = User.objects.create_user(
            email=f"m52-rfac-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="Faculty PI",
        )
        u_col = User.objects.create_user(
            email=f"m52-rcol-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="Colleague Non-PI",
        )
        u_hod = User.objects.create_user(
            email=f"m52-rhod-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="Dept D1 HOD",
        )
        u_ca = User.objects.create_user(
            email=f"m52-rca-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="Campus C1 Admin",
        )
        u_adm = User.objects.create_user(
            email=f"m52-radm-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="Tenant Admin",
        )
        u_b = User.objects.create_user(
            email=f"m52-rb-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="Tenant B Admin",
        )

        with tenant_context(tenant_a.id):
            c1 = Campus.objects.create(
                tenant_id=tenant_a.id, name="Campus 1", code="C1", is_default=True
            )
            c2 = Campus.objects.create(
                tenant_id=tenant_a.id, name="Campus 2", code="C2"
            )
            d1 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="CSE", code="CSE"
            )
            d2 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="ECE", code="ECE"
            )
            d3 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c2.id, name="ME", code="ME"
            )
            m_fac = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_fac,
                employee_code="R-FAC",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.OWNED_ONLY,
            )
            m_col = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_col,
                employee_code="R-COL",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.DEPARTMENT,
            )
            m_hod = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_hod,
                employee_code="R-HOD",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.DEPARTMENT,
            )
            m_ca = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_ca,
                employee_code="R-CA",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.CAMPUS,
            )
            m_adm = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_adm,
                employee_code="R-ADM",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.TENANT,
            )

        with tenant_context(tenant_b.id):
            cb = Campus.objects.create(
                tenant_id=tenant_b.id, name="B Main", code="MAIN", is_default=True
            )
            db = Department.objects.create(
                tenant_id=tenant_b.id, campus_id=cb.id, name="B ECE", code="ECE"
            )
            m_b = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=u_b,
                primary_campus_id=cb.id,
                primary_department_id=db.id,
                scope_level=ScopeLevel.TENANT,
            )

        with tenant_context(tenant_a.id):
            scope_fac = ScopeResolver(m_fac)
            scope_col = ScopeResolver(m_col)
            scope_hod = ScopeResolver(m_hod)
            scope_ca = ScopeResolver(m_ca)
            scope_adm = ScopeResolver(m_adm)

            fac_write_perms = frozenset(
                {
                    "researchops.profiles.manage",
                    "researchops.students.manage",
                    "researchops.projects.view",
                    "researchops.projects.create",
                    "researchops.projects.update",
                }
            )
            admin_perms = frozenset(
                {
                    "researchops.profiles.manage",
                    "researchops.students.manage",
                    "researchops.projects.view",
                    "researchops.projects.create",
                    "researchops.projects.update",
                    "researchops.projects.approve",
                }
            )

            # ------------------------------------------------------------------
            # 1) Direct start (IN_PROGRESS create + DRAFT -> IN_PROGRESS) auth
            # ------------------------------------------------------------------
            # Negative: colleague without .approve cannot create STUDENT (pi=None)
            with pytest.raises(PermissionDeniedDomainError):
                create_research_project(
                    tenant_id=tenant_a.id,
                    department_id=d1.id,
                    project_code="AUTH-NEG-STU",
                    title="Forbidden Direct Student",
                    project_type=ResearchProjectType.STUDENT_PROJECT,
                    status=ResearchProjectStatus.IN_PROGRESS,
                    scope=scope_col,
                    caller_permissions=fac_write_perms,
                    actor_user_id=u_col.id,
                    actor_membership_id=m_col.id,
                )
            # Negative: colleague without .approve cannot create FACULTY_RESEARCH
            with pytest.raises(PermissionDeniedDomainError):
                create_research_project(
                    tenant_id=tenant_a.id,
                    department_id=d1.id,
                    project_code="AUTH-NEG-FAC",
                    title="Forbidden Direct Faculty",
                    project_type=ResearchProjectType.FACULTY_RESEARCH,
                    principal_investigator_id=m_fac.id,
                    status=ResearchProjectStatus.IN_PROGRESS,
                    scope=scope_col,
                    caller_permissions=fac_write_perms,
                    actor_user_id=u_col.id,
                    actor_membership_id=m_col.id,
                )
            # Negative: colleague cannot spoof actor_membership_id=m_fac
            with pytest.raises(PermissionDeniedDomainError):
                create_research_project(
                    tenant_id=tenant_a.id,
                    department_id=d1.id,
                    project_code="AUTH-NEG-SPOOF",
                    title="Spoofed PI Direct Start",
                    project_type=ResearchProjectType.FACULTY_RESEARCH,
                    principal_investigator_id=m_fac.id,
                    status=ResearchProjectStatus.IN_PROGRESS,
                    scope=scope_col,
                    caller_permissions=fac_write_perms,
                    actor_user_id=u_col.id,
                    actor_membership_id=m_fac.id,
                )

            # Negative: colleague creates DRAFT with PI=m_fac, cannot direct-start
            draft_for_pi = create_research_project(
                tenant_id=tenant_a.id,
                department_id=d1.id,
                project_code="AUTH-DRAFT-PI",
                title="Draft For PI",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_fac.id,
                status=ResearchProjectStatus.DRAFT,
                scope=scope_col,
                caller_permissions=fac_write_perms,
                actor_user_id=u_col.id,
                actor_membership_id=m_col.id,
            )
            with pytest.raises(PermissionDeniedDomainError):
                transition_research_project_status(
                    tenant_id=tenant_a.id,
                    project_id=draft_for_pi.project.id,
                    to_status=ResearchProjectStatus.IN_PROGRESS,
                    scope=scope_col,
                    caller_permissions=fac_write_perms,
                    actor_user_id=u_col.id,
                    actor_membership_id=m_col.id,
                )
            draft_for_pi.project.refresh_from_db()
            assert draft_for_pi.project.status == ResearchProjectStatus.DRAFT

            # Positive: PI (no .approve) can transition own DRAFT -> IN_PROGRESS
            pi_started = transition_research_project_status(
                tenant_id=tenant_a.id,
                project_id=draft_for_pi.project.id,
                to_status=ResearchProjectStatus.IN_PROGRESS,
                scope=scope_fac,
                caller_permissions=fac_write_perms,
                actor_user_id=u_fac.id,
                actor_membership_id=m_fac.id,
            )
            assert pi_started.project.status == ResearchProjectStatus.IN_PROGRESS

            # Positive: PI (no .approve) can create own project directly in IN_PROGRESS
            pi_created_active = create_research_project(
                tenant_id=tenant_a.id,
                department_id=d1.id,
                project_code="AUTH-PI-DIRECT",
                title="PI Direct Creation",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_fac.id,
                status=ResearchProjectStatus.IN_PROGRESS,
                scope=scope_fac,
                caller_permissions=fac_write_perms,
                actor_user_id=u_fac.id,
                actor_membership_id=m_fac.id,
            )
            assert pi_created_active.project.status == ResearchProjectStatus.IN_PROGRESS

            # Positive: Admin (with .approve) can direct-start STUDENT (pi=None)
            adm_stu = create_research_project(
                tenant_id=tenant_a.id,
                department_id=d1.id,
                project_code="AUTH-ADM-STU",
                title="Admin Direct Student",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                status=ResearchProjectStatus.IN_PROGRESS,
                scope=scope_adm,
                caller_permissions=admin_perms,
                actor_user_id=u_adm.id,
                actor_membership_id=m_adm.id,
            )
            assert adm_stu.project.status == ResearchProjectStatus.IN_PROGRESS

            # Positive: Admin transitions DRAFT STUDENT (pi=None) -> IN_PROGRESS
            stu_draft = create_research_project(
                tenant_id=tenant_a.id,
                department_id=d1.id,
                project_code="AUTH-STU-DRAFT",
                title="Draft Student",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                status=ResearchProjectStatus.DRAFT,
                scope=scope_col,
                caller_permissions=fac_write_perms,
                actor_user_id=u_col.id,
                actor_membership_id=m_col.id,
            )
            with pytest.raises(PermissionDeniedDomainError):
                transition_research_project_status(
                    tenant_id=tenant_a.id,
                    project_id=stu_draft.project.id,
                    to_status=ResearchProjectStatus.IN_PROGRESS,
                    scope=scope_col,
                    caller_permissions=fac_write_perms,
                    actor_user_id=u_col.id,
                    actor_membership_id=m_col.id,
                )
            adm_started = transition_research_project_status(
                tenant_id=tenant_a.id,
                project_id=stu_draft.project.id,
                to_status=ResearchProjectStatus.IN_PROGRESS,
                scope=scope_adm,
                caller_permissions=admin_perms,
                actor_user_id=u_adm.id,
                actor_membership_id=m_adm.id,
            )
            assert adm_started.project.status == ResearchProjectStatus.IN_PROGRESS

            # Positive control: non-PI colleague CAN move APPROVED -> IN_PROGRESS
            prop_proj = create_research_project(
                tenant_id=tenant_a.id,
                department_id=d1.id,
                project_code="AUTH-APPROVED-FLOW",
                title="Approved Flow Project",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_fac.id,
                status=ResearchProjectStatus.PROPOSED,
                scope=scope_col,
                caller_permissions=fac_write_perms,
                actor_user_id=u_col.id,
                actor_membership_id=m_col.id,
            )
            transition_research_project_status(
                tenant_id=tenant_a.id,
                project_id=prop_proj.project.id,
                to_status=ResearchProjectStatus.APPROVED,
                scope=scope_adm,
                caller_permissions=admin_perms,
                actor_user_id=u_adm.id,
                actor_membership_id=m_adm.id,
            )
            col_started = transition_research_project_status(
                tenant_id=tenant_a.id,
                project_id=prop_proj.project.id,
                to_status=ResearchProjectStatus.IN_PROGRESS,
                scope=scope_col,
                caller_permissions=fac_write_perms,
                actor_user_id=u_col.id,
                actor_membership_id=m_col.id,
            )
            assert col_started.project.status == ResearchProjectStatus.IN_PROGRESS

            # ------------------------------------------------------------------
            # 2) Faculty profile aggregation strictly respects caller ScopeResolver
            # ------------------------------------------------------------------
            fp_target = create_faculty_profile(
                tenant_id=tenant_a.id,
                membership_id=m_fac.id,
                department_id=d1.id,
                designation="Professor",
                scope=scope_fac,
                caller_permissions=fac_write_perms,
                actor_user_id=u_fac.id,
                actor_membership_id=m_fac.id,
            )
            # P_D2 in C1/D2 (Guide), P_C2 in C2/D3 (Co-PI Member)
            p_d2 = ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d2.id,
                project_code="AGG-C1-D2",
                title="Campus 1 Dept 2 Guided",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                created_by_membership_id=m_adm.id,
                status=ResearchProjectStatus.COMPLETED,
            )
            ProjectGuide.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=p_d2.id,
                guide_membership_id=m_fac.id,
                assigned_by_membership_id=m_adm.id,
                guide_role=GuideRole.PRIMARY_GUIDE,
            )
            p_c2 = ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c2.id,
                department_id=d3.id,
                project_code="AGG-C2-D3",
                title="Campus 2 Dept 3 Co-PI",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_adm.id,
                created_by_membership_id=m_adm.id,
                status=ResearchProjectStatus.IN_PROGRESS,
            )
            ResearchProjectMember.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=p_c2.id,
                membership_id=m_fac.id,
                member_role=ProjectMemberRole.CO_PI,
            )

            # DEPARTMENT (d1): sees ONLY D1 projects for m_fac (3 active, 0 completed)
            sum_hod = get_faculty_profile(
                tenant_id=tenant_a.id,
                profile_id=fp_target.id,
                scope=scope_hod,
                caller_permissions=admin_perms,
            )
            hod_codes = {p.project_code for p in sum_hod.projects}
            assert hod_codes == {
                "AUTH-APPROVED-FLOW",
                "AUTH-DRAFT-PI",
                "AUTH-PI-DIRECT",
            }
            assert "AGG-C1-D2" not in hod_codes
            assert "AGG-C2-D3" not in hod_codes
            assert sum_hod.active_projects_count == 3
            assert sum_hod.completed_projects_count == 0

            # CAMPUS (c1): sees C1/D1 and C1/D2 projects, zero C2 leakage
            sum_ca = get_faculty_profile(
                tenant_id=tenant_a.id,
                profile_id=fp_target.id,
                scope=scope_ca,
                caller_permissions=admin_perms,
            )
            ca_codes = {p.project_code for p in sum_ca.projects}
            assert ca_codes == {
                "AGG-C1-D2",
                "AUTH-APPROVED-FLOW",
                "AUTH-DRAFT-PI",
                "AUTH-PI-DIRECT",
            }
            assert "AGG-C2-D3" not in ca_codes
            assert sum_ca.active_projects_count == 3
            assert sum_ca.completed_projects_count == 1

            # OWNED_ONLY (self m_fac): sees owned & active team/guide projects only
            sum_own = get_faculty_profile(
                tenant_id=tenant_a.id,
                profile_id=fp_target.id,
                scope=scope_fac,
                caller_permissions=fac_write_perms,
            )
            own_codes = {p.project_code for p in sum_own.projects}
            assert own_codes == {
                "AGG-C1-D2",
                "AGG-C2-D3",
                "AUTH-APPROVED-FLOW",
                "AUTH-DRAFT-PI",
                "AUTH-PI-DIRECT",
            }
            assert "AUTH-ADM-STU" not in own_codes
            assert "AUTH-STU-DRAFT" not in own_codes
            assert sum_own.active_projects_count == 4
            assert sum_own.completed_projects_count == 1

            # TENANT (m_adm): sees all 5 associated projects across D1, D2, C2
            sum_ten = get_faculty_profile(
                tenant_id=tenant_a.id,
                profile_id=fp_target.id,
                scope=scope_adm,
                caller_permissions=admin_perms,
            )
            assert len(sum_ten.projects) == 5

            # ------------------------------------------------------------------
            # 3) PostgreSQL-level case-insensitive uniqueness + pre-created rows
            # ------------------------------------------------------------------
            create_student_profile(
                tenant_id=tenant_a.id,
                department_id=d1.id,
                roll_number="DB-STU-01",
                full_name="Direct Check Student",
                scope=scope_adm,
                caller_permissions=admin_perms,
                actor_user_id=u_adm.id,
                actor_membership_id=m_adm.id,
            )
            with pytest.raises(IntegrityError), transaction.atomic():
                StudentProfile.objects.create(
                    tenant_id=tenant_a.id,
                    campus_id=c1.id,
                    department_id=d1.id,
                    membership_id=None,
                    roll_number=" db-stu-01 ",
                    full_name="Raw Bypass Duplicate",
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                ResearchProject.objects.create(
                    tenant_id=tenant_a.id,
                    campus_id=c1.id,
                    department_id=d1.id,
                    project_code=" auth-pi-direct ",
                    title="Raw Bypass Project Duplicate",
                    project_type=ResearchProjectType.STUDENT_PROJECT,
                    created_by_membership_id=m_adm.id,
                    status=ResearchProjectStatus.DRAFT,
                )

            # Seed two distinct students for concurrent rename-collision test
            stu_r1 = create_student_profile(
                tenant_id=tenant_a.id,
                department_id=d1.id,
                roll_number="REN-SRC-1",
                full_name="Rename Src 1",
                scope=scope_adm,
                caller_permissions=admin_perms,
                actor_user_id=u_adm.id,
                actor_membership_id=m_adm.id,
            )
            stu_r2 = create_student_profile(
                tenant_id=tenant_a.id,
                department_id=d1.id,
                roll_number="REN-SRC-2",
                full_name="Rename Src 2",
                scope=scope_adm,
                caller_permissions=admin_perms,
                actor_user_id=u_adm.id,
                actor_membership_id=m_adm.id,
            )

        # Cross-tenant case-variant natural keys remain cleanly isolated
        with tenant_context(tenant_b.id):
            stu_b = create_student_profile(
                tenant_id=tenant_b.id,
                department_id=db.id,
                roll_number="db-stu-01",
                full_name="Tenant B Lower Roll",
                scope=ScopeResolver(m_b),
                caller_permissions={"researchops.students.manage"},
                actor_user_id=u_b.id,
                actor_membership_id=m_b.id,
            )
            prj_b = create_research_project(
                tenant_id=tenant_b.id,
                department_id=db.id,
                project_code="auth-pi-direct",
                title="Tenant B Lower Project",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                scope=ScopeResolver(m_b),
                caller_permissions={"researchops.projects.create"},
                actor_user_id=u_b.id,
                actor_membership_id=m_b.id,
            )
            assert stu_b.roll_number == "db-stu-01"
            assert prj_b.project.project_code == "auth-pi-direct"

        # Concurrent case-variant create_student_profile race
        stu_case_barrier = threading.Barrier(2)

        def _race_stu_case(variant: str) -> str:
            try:
                stu_case_barrier.wait(timeout=5)
                with tenant_context(tenant_a.id):
                    create_student_profile(
                        tenant_id=tenant_a.id,
                        department_id=d1.id,
                        roll_number=variant,
                        full_name=f"Student {variant}",
                        scope=scope_adm,
                        caller_permissions=admin_perms,
                        actor_user_id=u_adm.id,
                        actor_membership_id=m_adm.id,
                    )
                return "OK"
            except DuplicateResourceError:
                return "DUP"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_s = [
                pool.submit(_race_stu_case, var) for var in ("23ECE-CASE", "23ece-case")
            ]
            assert sorted(f.result() for f in f_s) == ["DUP", "OK"]

        # Concurrent case-variant update_student_profile rename race
        ren_barrier = threading.Barrier(2)

        def _race_stu_rename(sp_id: uuid.UUID, variant: str) -> str:
            try:
                ren_barrier.wait(timeout=5)
                with tenant_context(tenant_a.id):
                    update_student_profile(
                        tenant_id=tenant_a.id,
                        student_profile_id=sp_id,
                        roll_number=variant,
                        scope=scope_adm,
                        caller_permissions=admin_perms,
                        actor_user_id=u_adm.id,
                        actor_membership_id=m_adm.id,
                    )
                return "OK"
            except DuplicateResourceError:
                return "DUP"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_r = [
                pool.submit(_race_stu_rename, stu_r1.id, "REN-TARGET"),
                pool.submit(_race_stu_rename, stu_r2.id, "ren-target"),
            ]
            assert sorted(f.result() for f in f_r) == ["DUP", "OK"]

        # Concurrent case-variant DRAFT project creation race
        prj_case_barrier = threading.Barrier(2)

        def _race_prj_case(variant: str) -> str:
            try:
                prj_case_barrier.wait(timeout=5)
                with tenant_context(tenant_a.id):
                    create_research_project(
                        tenant_id=tenant_a.id,
                        department_id=d1.id,
                        project_code=variant,
                        title=f"Race {variant}",
                        project_type=ResearchProjectType.STUDENT_PROJECT,
                        status=ResearchProjectStatus.DRAFT,
                        scope=scope_adm,
                        caller_permissions=admin_perms,
                        actor_user_id=u_adm.id,
                        actor_membership_id=m_adm.id,
                    )
                return "OK"
            except DuplicateResourceError:
                return "DUP"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_p = [
                pool.submit(_race_prj_case, var)
                for var in ("PRJ-CI-RACE", "prj-ci-race")
            ]
            assert sorted(f.result() for f in f_p) == ["DUP", "OK"]

        with tenant_context(tenant_a.id):
            assert (
                StudentProfile.objects.for_tenant(tenant_a.id)
                .filter(roll_number__iexact="23ECE-CASE")
                .count()
                == 1
            )
            assert (
                StudentProfile.objects.for_tenant(tenant_a.id)
                .filter(roll_number__iexact="REN-TARGET")
                .count()
                == 1
            )
            assert (
                ResearchProject.objects.for_tenant(tenant_a.id)
                .filter(project_code__iexact="PRJ-CI-RACE")
                .count()
                == 1
            )
