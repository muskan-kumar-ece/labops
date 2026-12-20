"""Real PostgreSQL 16 integration, RLS, scope, RBAC & query-budget tests for M6.7."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any, cast
from zoneinfo import ZoneInfo

import pytest
from django.db import connection, connections
from django.test import TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.core.tenancy import tenant_context
from apps.industryops.enums import (
    CollaborationOutcomeType,
    CompanyStatus,
    ExpertSessionStatus,
    IndustryVisitStatus,
    InternshipApplicationStatus,
    InternshipOpportunityStatus,
    InternshipSourceChannel,
    MouStatus,
    SponsoredProjectStatus,
    StudentInternshipStatus,
)
from apps.industryops.models import (
    CollaborationOutcome,
    Company,
    CompanyContact,
    ExpertSession,
    FacultyIndustryVisit,
    InternshipApplication,
    InternshipOpportunity,
    MouAgreement,
    SponsoredProject,
    StudentInternship,
)
from apps.industryops.services import get_industryops_dashboard_summary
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
from apps.permissions.models import (
    MembershipPermission,
    MembershipRole,
    Permission,
    PermissionOverrideEffect,
    Role,
    RolePermission,
)
from apps.permissions.role_services import seed_tenant_default_roles
from apps.researchops.enums import (
    ResearchProjectStatus,
    ResearchProjectType,
    StudentProfileStatus,
)
from apps.researchops.models import ResearchProject, StudentProfile
from apps.subscriptions.models import (
    EntitlementKey,
    Subscription,
    SubscriptionStatus,
)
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
) -> APIClient:
    with tenant_context(tenant_id):
        tokens = _create_session_for_user(
            user=user,
            tenant_id=tenant_id,
            membership=membership,
            mfa_verified_at=timezone.now(),
            ip_address="127.0.0.1",
            user_agent="pytest-m67-pg16",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


@pytest.mark.postgres_rls
class TestPhase6M67DashboardPostgresIntegration(TransactionTestCase):
    """Real PG16 integration for M6.7 /api/v1/industryops/dashboard/ & FORCE RLS."""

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

    def test_m67_pg16_metrics_scope_rbac_a4_tz_query_budget_and_rls(self) -> None:
        """Verify all 9 metrics, 15 roles, A4 masking, TZ bounds, <=15 SQL & RLS."""
        suffix = uuid.uuid4().hex[:8]
        with platform_admin_db_context():
            tenant_a = Tenant.objects.create(
                name=f"M67 Inst A {suffix}",
                slug=f"m67a-{suffix}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name=f"M67 Trust A {suffix}",
                billing_email=f"billing-m67a-{suffix}@labops.internal",
                timezone="Asia/Kolkata",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M67 Inst B {suffix}",
                slug=f"m67b-{suffix}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name=f"M67 Trust B {suffix}",
                billing_email=f"billing-m67b-{suffix}@labops.internal",
                timezone="UTC",
                status=TenantStatus.ACTIVE,
            )
            role_tags = (
                "owner",
                "iro",
                "placement",
                "campus_adm",
                "hod",
                "fac1",
                "fac2",
                "res_coord",
                "res_dir",
                "auditor",
                "readonly",
                "lab_mgr",
                "lab_tech",
                "inv_mgr",
                "custom_own",
                "deny_user",
                "b_owner",
            )
            users: dict[str, User] = {}
            for tag in role_tags:
                u = User.objects.create_user(
                    email=f"{tag}-{suffix}@labops.internal",
                    password="StrongPassword!123",
                    full_name=f"{tag.upper()} {suffix}",
                    status=UserStatus.ACTIVE,
                )
                users[tag] = u
                self._cleanup_users.append(u.id)
        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])

        provision_subscription_for_tenant(
            tenant_id=tenant_a.id,
            initial_status=SubscriptionStatus.ACTIVE,
            limits_override={
                EntitlementKey.MAX_COMPANIES: 50,
                EntitlementKey.MAX_RESEARCH_PROJECTS: 25,
                EntitlementKey.MAX_STUDENT_PROJECTS: 25,
            },
        )
        provision_subscription_for_tenant(
            tenant_id=tenant_b.id,
            initial_status=SubscriptionStatus.ACTIVE,
            limits_override={EntitlementKey.MAX_COMPANIES: 20},
        )

        # Anchor IST today dynamically via live clock in Asia/Kolkata
        ist_tz = ZoneInfo("Asia/Kolkata")
        ist_today = timezone.now().astimezone(ist_tz).date()

        with tenant_context(tenant_a.id):
            roles_a = seed_tenant_default_roles(tenant_id=tenant_a.id).roles_by_slug
            c1 = Campus.objects.create(
                tenant_id=tenant_a.id,
                name="North Campus",
                code=f"NC{suffix[:4].upper()}",
            )
            c2 = Campus.objects.create(
                tenant_id=tenant_a.id,
                name="South Campus",
                code=f"SC{suffix[:4].upper()}",
            )
            d1_1 = Department.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                name="Computer Science",
                code=f"CS{suffix[:3].upper()}",
            )
            d1_2 = Department.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                name="Mechanical",
                code=f"ME{suffix[:3].upper()}",
            )
            d2_1 = Department.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c2.id,
                name="Biotech",
                code=f"BT{suffix[:3].upper()}",
            )

            own_role = Role.objects.create(
                tenant_id=tenant_a.id,
                name=f"M67 Own {suffix[:4]}",
                slug=f"m67_own_{suffix[:4]}",
                default_scope=ScopeLevel.OWNED_ONLY,
            )
            for code in (
                "analytics.dashboard.view",
                "industryops.companies.view",
                "industryops.mous.manage",
                "industryops.visits.manage",
            ):
                RolePermission.objects.create(
                    tenant_id=tenant_a.id,
                    role_id=own_role.id,
                    permission=Permission.objects.get(code=code),
                )

            def _mk_mem(
                tag: str,
                *,
                scope_level: str,
                role_obj: Role,
                cid: uuid.UUID | None = None,
                did: uuid.UUID | None = None,
            ) -> Membership:
                m = Membership.objects.create(
                    tenant_id=tenant_a.id,
                    user=users[tag],
                    employee_code=f"M67-{tag[:6].upper()}-{suffix[:4]}",
                    primary_campus_id=cid,
                    primary_department_id=did,
                    scope_level=scope_level,
                    scoped_campus_ids=[str(cid)] if cid else [],
                    scoped_department_ids=[str(did)] if did else [],
                )
                MembershipRole.objects.create(
                    tenant_id=tenant_a.id, membership_id=m.id, role_id=role_obj.id
                )
                return cast(Membership, m)

            m_owner = _mk_mem(
                "owner",
                scope_level=ScopeLevel.TENANT,
                role_obj=roles_a["institution_owner"],
            )
            m_iro = _mk_mem(
                "iro",
                scope_level=ScopeLevel.TENANT,
                role_obj=roles_a["industry_relations_officer"],
            )
            m_place = _mk_mem(
                "placement",
                scope_level=ScopeLevel.TENANT,
                role_obj=roles_a["placement_officer"],
            )
            m_campus = _mk_mem(
                "campus_adm",
                scope_level=ScopeLevel.CAMPUS,
                role_obj=roles_a["campus_admin"],
                cid=c1.id,
            )
            m_hod = _mk_mem(
                "hod",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=roles_a["department_head"],
                cid=c1.id,
                did=d1_1.id,
            )
            m_fac1 = _mk_mem(
                "fac1",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=roles_a["faculty_member"],
                cid=c1.id,
                did=d1_1.id,
            )
            m_fac2 = _mk_mem(
                "fac2",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=roles_a["faculty_member"],
                cid=c1.id,
                did=d1_1.id,
            )
            m_res_coord = _mk_mem(
                "res_coord",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=roles_a["research_coordinator"],
                cid=c1.id,
                did=d1_1.id,
            )
            m_res_dir = _mk_mem(
                "res_dir",
                scope_level=ScopeLevel.TENANT,
                role_obj=roles_a["research_director"],
            )
            m_auditor = _mk_mem(
                "auditor", scope_level=ScopeLevel.TENANT, role_obj=roles_a["auditor"]
            )
            m_ro = _mk_mem(
                "readonly",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=roles_a["read_only_user"],
                cid=c1.id,
                did=d1_1.id,
            )
            m_lab_mgr = _mk_mem(
                "lab_mgr",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=roles_a["lab_manager"],
                cid=c1.id,
                did=d1_1.id,
            )
            m_lab_tech = _mk_mem(
                "lab_tech",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=roles_a["lab_technician"],
                cid=c1.id,
                did=d1_1.id,
            )
            m_inv_mgr = _mk_mem(
                "inv_mgr",
                scope_level=ScopeLevel.TENANT,
                role_obj=roles_a["inventory_manager"],
            )
            m_own = _mk_mem(
                "custom_own",
                scope_level=ScopeLevel.OWNED_ONLY,
                role_obj=own_role,
                cid=c1.id,
                did=d1_1.id,
            )
            m_deny = _mk_mem(
                "deny_user",
                scope_level=ScopeLevel.TENANT,
                role_obj=roles_a["department_head"],
            )
            MembershipPermission.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_deny.id,
                permission=Permission.objects.get(code="analytics.dashboard.view"),
                effect=PermissionOverrideEffect.DENY,
            )

            # Seed Companies across statuses, sectors, owners & NULL owner
            comp_semi_act = Company.objects.create(
                tenant_id=tenant_a.id,
                name=f"SiliconCore {suffix}",
                industry_sector="Semiconductors",
                status=CompanyStatus.ACTIVE,
                owner_membership_id=m_fac1.id,  # c1 / d1_1
            )
            comp_fin_pro = Company.objects.create(
                tenant_id=tenant_a.id,
                name=f"PayGrid {suffix}",
                industry_sector="FinTech",
                status=CompanyStatus.PROSPECT,
                owner_membership_id=m_iro.id,  # TENANT owner (no campus/dept)
            )
            comp_bio_act = Company.objects.create(
                tenant_id=tenant_a.id,
                name=f"HelixBio {suffix}",
                industry_sector="BioTech",
                status=CompanyStatus.ACTIVE,
                owner_membership_id=None,  # NULL owner -> excluded in CAMPUS/DEPT/OWNED
            )
            Company.objects.create(
                tenant_id=tenant_a.id,
                name=f"LegacyFab {suffix}",
                industry_sector="Semiconductors",
                status=CompanyStatus.INACTIVE,
                owner_membership_id=m_own.id,  # OWNED_ONLY sees own inactive company
            )
            # Contact PII seeded intentionally to verify zero leak into dashboard JSON
            CompanyContact.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_semi_act.id,
                full_name="Vikram ContactSecret",
                email="secret-contact@siliconcore.test",
                phone="+919876543210",
                is_primary=True,
            )

            # Seed MoUs: D-07 scopes + 60-day boundary (+60 vs +61 vs overdue/DRAFT)
            MouAgreement.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_semi_act.id,
                campus_id=c1.id,
                department_id=d1_1.id,
                reference_number=f"MOU-D1-EX10-{suffix}",
                title="Active Expiring In 10d",
                start_date=ist_today - timedelta(days=200),
                end_date=ist_today + timedelta(days=10),
                status=MouStatus.EXPIRING_SOON,
                created_by_membership_id=m_own.id,
            )
            MouAgreement.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_semi_act.id,
                campus_id=c1.id,
                department_id=None,  # c1 campus-level (not d1_1!)
                reference_number=f"MOU-C1-EX60-{suffix}",
                title="Boundary Day 60",
                start_date=ist_today - timedelta(days=100),
                end_date=ist_today + timedelta(days=60),
                status=MouStatus.ACTIVE,
                created_by_membership_id=m_iro.id,
            )
            MouAgreement.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_fin_pro.id,
                campus_id=None,
                department_id=None,  # Institution-wide (TENANT only)
                reference_number=f"MOU-TNT-61-{suffix}",
                title="Beyond 60d Window",
                start_date=ist_today - timedelta(days=30),
                end_date=ist_today + timedelta(days=61),
                status=MouStatus.ACTIVE,
                created_by_membership_id=m_iro.id,
            )
            MouAgreement.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_bio_act.id,
                campus_id=c2.id,
                department_id=d2_1.id,
                reference_number=f"MOU-C2-OVER-{suffix}",
                title="Campus2 Overdue Active MoU",
                start_date=ist_today - timedelta(days=90),
                end_date=ist_today - timedelta(days=1),
                status=MouStatus.ACTIVE,
                created_by_membership_id=m_iro.id,
            )
            MouAgreement.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_semi_act.id,
                campus_id=c1.id,
                department_id=d1_1.id,
                reference_number=f"MOU-DRF-{suffix}",
                title="Draft Excluded",
                start_date=ist_today,
                end_date=ist_today + timedelta(days=15),
                status=MouStatus.DRAFT,
                created_by_membership_id=m_iro.id,
            )

            # Seed Internship Opportunities (OPEN + FILLED + NULL dept)
            opp_d1 = InternshipOpportunity.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_semi_act.id,
                department_id=d1_1.id,
                title="VLSI Intern",
                description="Silicon validation",
                openings_count=3,
                source_channel=InternshipSourceChannel.INTERNAL_OFFICER,
                status=InternshipOpportunityStatus.OPEN,
                created_by_membership_id=m_place.id,
            )
            opp_null = InternshipOpportunity.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_fin_pro.id,
                department_id=None,  # TENANT only
                title="Global FinTech Intern",
                description="Payments",
                openings_count=4,
                source_channel=InternshipSourceChannel.INTERNAL_OFFICER,
                status=InternshipOpportunityStatus.OPEN,
                created_by_membership_id=m_place.id,
            )
            opp_d2 = InternshipOpportunity.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_bio_act.id,
                department_id=d2_1.id,
                title="Biotech Closed",
                description="Bio",
                openings_count=5,
                source_channel=InternshipSourceChannel.INTERNAL_OFFICER,
                status=InternshipOpportunityStatus.FILLED,
                created_by_membership_id=m_place.id,
            )

            # Seed Students (with PII stored on StudentProfile to verify zero leak)
            stu_d1 = StudentProfile.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1_1.id,
                roll_number=f"22CS{suffix[:4]}01",
                full_name="Aarav SecretStudent",
                program="BTech CSE",
                current_semester=6,
                graduation_year=2027,
                status=StudentProfileStatus.ACTIVE,
            )
            stu_d1_2 = StudentProfile.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1_2.id,
                roll_number=f"22ME{suffix[:4]}02",
                full_name="Meera SecretStudent",
                program="BTech ME",
                current_semester=6,
                graduation_year=2027,
                status=StudentProfileStatus.ACTIVE,
            )
            stu_d2 = StudentProfile.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c2.id,
                department_id=d2_1.id,
                roll_number=f"22BT{suffix[:4]}03",
                full_name="Rohan SecretStudent",
                program="BTech BT",
                current_semester=6,
                graduation_year=2027,
                status=StudentProfileStatus.ACTIVE,
            )

            # Seed Internship Applications:
            # stu_d1 on opp_d1 (SELECTED), stu_d1_2 on opp_d1 (SHORTLISTED),
            # stu_d2 on opp_d2 (WITHDRAWN -> excluded from selection denominator!),
            # stu_d1 on opp_null (APPLIED -> visible to TENANT, c1 CAMPUS & d1_1 DEPT)
            app_sel = InternshipApplication.objects.create(
                tenant_id=tenant_a.id,
                opportunity_id=opp_d1.id,
                student_profile_id=stu_d1.id,
                status=InternshipApplicationStatus.SELECTED,
                applied_at=datetime(2026, 3, 10, 10, 0, tzinfo=UTC),
                recorded_by_membership_id=m_place.id,
            )
            InternshipApplication.objects.create(
                tenant_id=tenant_a.id,
                opportunity_id=opp_d1.id,
                student_profile_id=stu_d1_2.id,
                status=InternshipApplicationStatus.SHORTLISTED,
                applied_at=datetime(2026, 3, 15, 10, 0, tzinfo=UTC),
                recorded_by_membership_id=m_place.id,
            )
            InternshipApplication.objects.create(
                tenant_id=tenant_a.id,
                opportunity_id=opp_d2.id,
                student_profile_id=stu_d2.id,
                status=InternshipApplicationStatus.WITHDRAWN,
                applied_at=datetime(2026, 3, 20, 10, 0, tzinfo=UTC),
                recorded_by_membership_id=m_place.id,
            )
            InternshipApplication.objects.create(
                tenant_id=tenant_a.id,
                opportunity_id=opp_null.id,
                student_profile_id=stu_d1.id,
                status=InternshipApplicationStatus.APPLIED,
                applied_at=datetime(2026, 5, 1, 10, 0, tzinfo=UTC),
                recorded_by_membership_id=m_place.id,
            )

            # Seed Student Internships (IN_PROGRESS + COMPLETED w/ PPO + DROPPED)
            StudentInternship.objects.create(
                tenant_id=tenant_a.id,
                student_profile_id=stu_d1.id,
                company_id=comp_semi_act.id,
                opportunity_id=opp_d1.id,
                application_id=app_sel.id,
                faculty_mentor_membership_id=m_fac1.id,
                role_title="SoC Engineer",
                start_date=date(2026, 3, 1),
                end_date=date(2026, 5, 31),
                status=StudentInternshipStatus.COMPLETED,
                converted_to_full_time=True,
            )
            StudentInternship.objects.create(
                tenant_id=tenant_a.id,
                student_profile_id=stu_d1_2.id,
                company_id=comp_semi_act.id,
                opportunity_id=None,  # direct placement -> visible in c1 CAMPUS scope!
                role_title="Robotics Intern",
                start_date=date(2026, 3, 15),
                end_date=None,
                status=StudentInternshipStatus.IN_PROGRESS,
                converted_to_full_time=False,
            )
            StudentInternship.objects.create(
                tenant_id=tenant_a.id,
                student_profile_id=stu_d2.id,
                company_id=comp_bio_act.id,
                opportunity_id=opp_d2.id,
                role_title="Bio Intern",
                start_date=date(2026, 1, 1),
                end_date=date(2026, 2, 1),
                status=StudentInternshipStatus.DROPPED,
                converted_to_full_time=False,
            )

            # Seed SponsoredProjects + ResearchProjects across scopes and paise sums
            rp_d1 = ResearchProject.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1_1.id,
                project_code=f"RP-M67-1-{suffix[:4]}",
                title="AI Chip Design",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                status=ResearchProjectStatus.APPROVED,
                created_by_membership_id=m_iro.id,
            )
            SponsoredProject.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_semi_act.id,
                campus_id=c1.id,
                department_id=d1_1.id,
                research_project_id=rp_d1.id,
                title="Semiconductor Lab Grant",
                sponsorship_amount_paise=250_000,
                start_date=date(2026, 3, 1),
                end_date=date(2026, 12, 31),
                status=SponsoredProjectStatus.ACTIVE,
                managed_by_membership_id=m_iro.id,
            )
            SponsoredProject.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_fin_pro.id,
                campus_id=None,
                department_id=None,  # TENANT-only
                title="Institution FinTech Chair",
                sponsorship_amount_paise=150_000,
                start_date=date(2026, 3, 5),
                end_date=date(2026, 4, 30),
                status=SponsoredProjectStatus.PROPOSED,
                managed_by_membership_id=m_iro.id,
            )
            SponsoredProject.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_bio_act.id,
                campus_id=c2.id,
                department_id=d2_1.id,
                title="Cancelled Grant Excluded",
                sponsorship_amount_paise=999_000,
                start_date=date(2026, 3, 1),
                end_date=date(2026, 3, 30),
                status=SponsoredProjectStatus.CANCELLED,
                managed_by_membership_id=m_iro.id,
            )

            # Seed Industry Visits (including participant_count=0 & fac1 vs fac2)
            FacultyIndustryVisit.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_semi_act.id,
                department_id=d1_1.id,
                lead_faculty_membership_id=m_fac1.id,
                visit_date=date(2026, 3, 10),
                purpose="Fab Floor Tour",
                participant_count=0,  # Valid zero participants per M6-PO-09-E
                status=IndustryVisitStatus.PLANNED,
            )
            FacultyIndustryVisit.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_semi_act.id,
                department_id=d1_1.id,
                lead_faculty_membership_id=m_fac2.id,  # Different faculty in same dept
                visit_date=date(2026, 3, 12),
                purpose="Cleanroom Audit",
                participant_count=12,
                summary="Completed walkthrough",
                status=IndustryVisitStatus.COMPLETED,
            )
            FacultyIndustryVisit.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_bio_act.id,
                department_id=d2_1.id,
                lead_faculty_membership_id=m_own.id,  # Wrong dept vs d1_1
                visit_date=date(2026, 3, 25),
                purpose="Cancelled Campus2 Visit",
                participant_count=20,
                status=IndustryVisitStatus.CANCELLED,
            )

            # Seed Expert Sessions (UTC 20:00 on Mar 1 == IST 01:30 on Mar 2!)
            ExpertSession.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_semi_act.id,
                department_id=d1_1.id,
                coordinator_membership_id=m_fac1.id,
                speaker_name="Dr. Speaker A",
                topic="RISC-V Architecture",
                session_date=datetime(2026, 3, 1, 20, 0, tzinfo=UTC),  # IST Mar 2
                attendee_count=45,
                status=ExpertSessionStatus.COMPLETED,
            )
            ExpertSession.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_semi_act.id,
                department_id=d1_1.id,
                coordinator_membership_id=m_fac2.id,
                speaker_name="Dr. Speaker B",
                topic="Upcoming Talk",
                session_date=datetime(2026, 4, 15, 10, 0, tzinfo=UTC),
                attendee_count=0,
                status=ExpertSessionStatus.SCHEDULED,
            )

            # Seed Collaboration Outcomes (d1_1 + TENANT NULL + d2_1)
            CollaborationOutcome.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_semi_act.id,
                campus_id=c1.id,
                department_id=d1_1.id,
                outcome_type=CollaborationOutcomeType.PROTOTYPE_DELIVERED,
                title="Edge Accelerator Board",
                achieved_date=date(2026, 3, 18),
                recorded_by_membership_id=m_iro.id,
            )
            CollaborationOutcome.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_fin_pro.id,
                campus_id=None,
                department_id=None,
                outcome_type=CollaborationOutcomeType.PLACEMENT_CONVERSION,
                title="Aggregate Campus Conversion Batch",
                achieved_date=date(2026, 4, 2),
                recorded_by_membership_id=m_iro.id,
            )
            CollaborationOutcome.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_bio_act.id,
                campus_id=c2.id,
                department_id=d2_1.id,
                outcome_type=CollaborationOutcomeType.LAB_SETUP,
                title="Bio Lab Setup",
                achieved_date=date(2026, 5, 10),
                recorded_by_membership_id=m_iro.id,
            )

        # Seed isolated Tenant B partner to confirm cross-tenant zero isolation
        with tenant_context(tenant_b.id):
            roles_b = seed_tenant_default_roles(tenant_id=tenant_b.id).roles_by_slug
            m_b_owner = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=users["b_owner"],
                employee_code=f"M67-B-{suffix[:4]}",
                scope_level=ScopeLevel.TENANT,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership_id=m_b_owner.id,
                role_id=roles_b["institution_owner"].id,
            )
            Company.objects.create(
                tenant_id=tenant_b.id,
                name=f"TenantB Exclusive {suffix}",
                industry_sector="Aerospace",
                status=CompanyStatus.ACTIVE,
                owner_membership_id=m_b_owner.id,
            )

        # Authenticate API clients
        cl_owner = _auth_client_for_member(
            user=users["owner"], tenant_id=tenant_a.id, membership=m_owner
        )
        cl_iro = _auth_client_for_member(
            user=users["iro"], tenant_id=tenant_a.id, membership=m_iro
        )
        cl_place = _auth_client_for_member(
            user=users["placement"], tenant_id=tenant_a.id, membership=m_place
        )
        cl_campus = _auth_client_for_member(
            user=users["campus_adm"], tenant_id=tenant_a.id, membership=m_campus
        )
        cl_hod = _auth_client_for_member(
            user=users["hod"], tenant_id=tenant_a.id, membership=m_hod
        )
        cl_fac1 = _auth_client_for_member(
            user=users["fac1"], tenant_id=tenant_a.id, membership=m_fac1
        )
        cl_res_coord = _auth_client_for_member(
            user=users["res_coord"], tenant_id=tenant_a.id, membership=m_res_coord
        )
        cl_res_dir = _auth_client_for_member(
            user=users["res_dir"], tenant_id=tenant_a.id, membership=m_res_dir
        )
        cl_auditor = _auth_client_for_member(
            user=users["auditor"], tenant_id=tenant_a.id, membership=m_auditor
        )
        cl_ro = _auth_client_for_member(
            user=users["readonly"], tenant_id=tenant_a.id, membership=m_ro
        )
        cl_lab_mgr = _auth_client_for_member(
            user=users["lab_mgr"], tenant_id=tenant_a.id, membership=m_lab_mgr
        )
        cl_lab_tech = _auth_client_for_member(
            user=users["lab_tech"], tenant_id=tenant_a.id, membership=m_lab_tech
        )
        cl_inv_mgr = _auth_client_for_member(
            user=users["inv_mgr"], tenant_id=tenant_a.id, membership=m_inv_mgr
        )
        cl_own = _auth_client_for_member(
            user=users["custom_own"], tenant_id=tenant_a.id, membership=m_own
        )
        cl_deny = _auth_client_for_member(
            user=users["deny_user"], tenant_id=tenant_a.id, membership=m_deny
        )
        cl_b_owner = _auth_client_for_member(
            user=users["b_owner"], tenant_id=tenant_b.id, membership=m_b_owner
        )

        # 1. Verify LabOps-only roles & DENY override are blocked with 403
        for blocked_cl in (cl_lab_mgr, cl_lab_tech, cl_inv_mgr, cl_deny):
            assert blocked_cl.get("/api/v1/industryops/dashboard/").status_code == 403

        # 2. Verify SQL query budget <= 15 on direct service calls (TENANT & CAMPUS)
        with tenant_context(tenant_a.id):
            with CaptureQueriesContext(connection) as q_tenant:
                get_industryops_dashboard_summary(
                    tenant_id=tenant_a.id,
                    scope=ScopeResolver(m_iro),
                    caller_permissions=frozenset(
                        {
                            "analytics.dashboard.view",
                            "industryops.sponsored_projects.manage",
                        }
                    ),
                )
            assert len(q_tenant) <= 15, (
                f"TENANT service exceeded 15 queries: {len(q_tenant)}"
            )

            with CaptureQueriesContext(connection) as q_campus:
                get_industryops_dashboard_summary(
                    tenant_id=tenant_a.id,
                    scope=ScopeResolver(m_campus),
                    caller_permissions=frozenset(
                        {
                            "analytics.dashboard.view",
                            "industryops.sponsored_projects.manage",
                        }
                    ),
                )
            assert len(q_campus) <= 15, (
                f"CAMPUS service exceeded 15 queries: {len(q_campus)}"
            )

        # 3. Verify complete TENANT response for IRO + Owner (9 metrics / 11 cards)
        resp_iro = cl_iro.get("/api/v1/industryops/dashboard/")
        assert resp_iro.status_code == 200, resp_iro.content
        assert resp_iro.data["tenant_timezone"] == "Asia/Kolkata"
        assert resp_iro.data["filters"]["scope_level"] == ScopeLevel.TENANT
        m = resp_iro.data["metrics"]
        assert m["companies"] == {
            "total": 4,
            "active_partners": 2,
            "prospect": 1,
            "inactive": 1,
        }
        assert m["mous"] == {
            "active_count": 4,  # EXPIRING_SOON(1) + 3 ACTIVE (excl. DRAFT)
            "expiring_soon_status_count": 1,
            "expiring_next_60d_count": 2,  # +10d and exact +60d (excl. +61d & overdue)
        }
        assert m["internship_opportunities"] == {"open_count": 2, "total_openings": 7}
        # Apps: 1 SELECTED + 1 SHORTLISTED + 1 APPLIED + 1 WITHDRAWN -> 33.33%
        assert m["internship_applications"] == {
            "total": 4,
            "applied": 1,
            "shortlisted": 1,
            "selected": 1,
            "rejected": 0,
            "withdrawn": 1,
            "selection_rate_percent": "33.33",
        }
        assert m["student_internships"] == {
            "offered_count": 0,
            "active_count": 1,
            "completed_count": 1,
            "dropped_count": 1,
            "ppo_count": 1,
        }
        assert m["sponsored_projects"] == {
            "total_count": 2,  # excludes CANCELLED
            "proposed_count": 1,
            "active_count": 1,
            "completed_count": 0,
            "sponsorship_amounts_visible": True,
            "total_amount_paise": 400_000,  # 250k + 150k (excludes 999k cancelled)
        }
        assert m["visits"] == {
            "total_count": 2,
            "planned_count": 1,
            "completed_count": 1,
            "cancelled_count": 1,
            "total_participants": 12,  # excludes cancelled 20
        }
        assert m["expert_sessions"] == {
            "total_count": 2,
            "scheduled_count": 1,
            "completed_count": 1,
            "cancelled_count": 0,
            "total_attendees": 45,
        }
        assert m["collaboration_outcomes"]["total_count"] == 3
        assert m["collaboration_outcomes"]["by_type"]["PROTOTYPE_DELIVERED"] == 1
        assert m["collaboration_outcomes"]["by_type"]["PLACEMENT_CONVERSION"] == 1
        assert m["collaboration_outcomes"]["by_type"]["LAB_SETUP"] == 1

        # Zero student or contact PII anywhere in JSON payload
        serialized_text = json.dumps(resp_iro.data)
        for pii in (
            "SecretStudent",
            "ContactSecret",
            "secret-contact@siliconcore.test",
            "+919876543210",
            "22CS",
        ):
            assert pii not in serialized_text

        assert cl_owner.get("/api/v1/industryops/dashboard/").status_code == 200

        # 4. Verify M6-PO-10-A4 confidentiality for non-.sponsored_projects.manage
        for non_fin_cl in (
            cl_place,
            cl_hod,
            cl_fac1,
            cl_res_coord,
            cl_res_dir,
            cl_auditor,
            cl_ro,
        ):
            r = non_fin_cl.get("/api/v1/industryops/dashboard/")
            assert r.status_code == 200, r.content
            sp = r.data["metrics"]["sponsored_projects"]
            assert sp["sponsorship_amounts_visible"] is False
            assert sp["total_amount_paise"] is None
            assert "400000" not in json.dumps(r.data)

        # Campus admin holds .sponsored_projects.manage scoped to c1 ONLY (250k paise)
        resp_campus = cl_campus.get("/api/v1/industryops/dashboard/")
        assert resp_campus.status_code == 200
        cm = resp_campus.data["metrics"]
        assert cm["companies"] == {
            "total": 2,
            "active_partners": 1,
            "prospect": 0,
            "inactive": 1,
        }  # comp_semi_act + comp_own_inact (excl NULL & TENANT owner)
        assert cm["mous"]["active_count"] == 2  # c1/d1_1 & c1/None (excl TENANT & c2)
        assert cm["internship_opportunities"] == {"open_count": 1, "total_openings": 3}
        assert cm["internship_applications"] == {
            "total": 3,
            "applied": 1,
            "shortlisted": 1,
            "selected": 1,
            "rejected": 0,
            "withdrawn": 0,
            "selection_rate_percent": "33.33",
        }  # c1 students incl stu_d1 on opp_null (excl c2 stu_d2)
        assert cm["student_internships"]["completed_count"] == 1
        assert cm["student_internships"]["active_count"] == 1
        assert cm["sponsored_projects"] == {
            "total_count": 1,
            "proposed_count": 0,
            "active_count": 1,
            "completed_count": 0,
            "sponsorship_amounts_visible": True,
            "total_amount_paise": 250_000,
        }
        assert cm["collaboration_outcomes"]["total_count"] == 1

        # HOD (d1_1) vs Faculty Member (d1_1 self-led visits/sessions only)
        resp_hod = cl_hod.get("/api/v1/industryops/dashboard/")
        assert resp_hod.status_code == 200
        assert resp_hod.data["metrics"]["mous"]["active_count"] == 1  # MOU-D1 only
        assert resp_hod.data["metrics"]["internship_applications"] == {
            "total": 2,
            "applied": 1,
            "shortlisted": 0,
            "selected": 1,
            "rejected": 0,
            "withdrawn": 0,
            "selection_rate_percent": "50.00",
        }  # d1_1 student stu_d1 on opp_d1 + opp_null (excl d1_2 & c2 students)
        assert resp_hod.data["metrics"]["student_internships"] == {
            "offered_count": 0,
            "active_count": 0,
            "completed_count": 1,
            "dropped_count": 0,
            "ppo_count": 1,
        }  # d1_1 student stu_d1 only (excl d1_2 & c2 students)
        assert resp_hod.data["metrics"]["visits"] == {
            "total_count": 2,
            "planned_count": 1,
            "completed_count": 1,
            "cancelled_count": 0,
            "total_participants": 12,
        }
        resp_fac1 = cl_fac1.get("/api/v1/industryops/dashboard/")
        assert resp_fac1.status_code == 200
        assert resp_fac1.data["metrics"]["visits"] == {
            "total_count": 1,  # Only own visit (participant_count=0, not fac2's 12)
            "planned_count": 1,
            "completed_count": 0,
            "cancelled_count": 0,
            "total_participants": 0,
        }
        assert resp_fac1.data["metrics"]["expert_sessions"] == {
            "total_count": 1,  # Only own coordinated session (45, not fac2's scheduled)
            "scheduled_count": 0,
            "completed_count": 1,
            "cancelled_count": 0,
            "total_attendees": 45,
        }

        # OWNED_ONLY sees self-owned company/MoU, 0 on restricted entities without 403
        resp_own = cl_own.get("/api/v1/industryops/dashboard/")
        assert resp_own.status_code == 200
        assert resp_own.data["metrics"]["companies"]["total"] == 1  # comp_own_inact
        assert (
            resp_own.data["metrics"]["mous"]["active_count"] == 1
        )  # MOU-D1 created by m_own
        assert resp_own.data["metrics"]["visits"]["total_count"] == 0
        assert resp_own.data["metrics"]["sponsored_projects"]["total_count"] == 0
        assert resp_own.data["metrics"]["internship_opportunities"]["open_count"] == 0

        # 5. Global filter tests: sector, IST date bounds, & foreign UUID -> zero 200
        resp_sector = cl_iro.get(
            "/api/v1/industryops/dashboard/?industry_sector=Semiconductors"
        )
        assert resp_sector.status_code == 200
        assert resp_sector.data["metrics"]["companies"]["total"] == 2
        assert resp_sector.data["metrics"]["companies"]["active_partners"] == 1
        # Non-company metrics remain unaffected by industry_sector filter
        assert resp_sector.data["metrics"]["mous"]["active_count"] == 4
        assert resp_sector.data["metrics"]["visits"]["total_count"] == 2

        # UTC 2026-03-01T20:00Z == IST 2026-03-02 01:30 -> matches Mar 2 window only
        resp_mar1 = cl_iro.get(
            "/api/v1/industryops/dashboard/?date_from=2026-03-01&date_to=2026-03-01"
        )
        assert resp_mar1.status_code == 200
        assert resp_mar1.data["metrics"]["expert_sessions"]["total_count"] == 0
        assert (
            resp_mar1.data["metrics"]["internship_applications"][
                "selection_rate_percent"
            ]
            == "0.00"
        )
        # Snapshots (Companies, MoUs, Open Opportunities) unaffected by period dates!
        assert resp_mar1.data["metrics"]["companies"]["total"] == 4
        assert resp_mar1.data["metrics"]["mous"]["active_count"] == 4
        assert resp_mar1.data["metrics"]["internship_opportunities"]["open_count"] == 2

        resp_mar2 = cl_iro.get(
            "/api/v1/industryops/dashboard/?date_from=2026-03-02&date_to=2026-03-02"
        )
        assert resp_mar2.status_code == 200
        assert resp_mar2.data["metrics"]["expert_sessions"]["total_count"] == 1
        assert resp_mar2.data["metrics"]["expert_sessions"]["total_attendees"] == 45

        # Foreign / out-of-scope campus UUID -> 200 zeroed metrics (never 403/404)
        foreign_uuid = uuid.uuid4()
        resp_foreign = cl_campus.get(
            f"/api/v1/industryops/dashboard/?campus_id={c2.id}"
        )
        assert resp_foreign.status_code == 200
        assert resp_foreign.data["metrics"]["companies"]["total"] == 0
        assert resp_foreign.data["metrics"]["mous"]["active_count"] == 0
        assert resp_foreign.data["metrics"]["visits"]["total_count"] == 0

        resp_unknown = cl_iro.get(
            f"/api/v1/industryops/dashboard/?campus_id={foreign_uuid}"
        )
        assert resp_unknown.status_code == 200
        assert resp_unknown.data["metrics"]["companies"]["total"] == 0

        # Invalid range / query params -> 400; write verbs -> 405
        assert (
            cl_iro.get(
                "/api/v1/industryops/dashboard/?date_from=2026-04-10&date_to=2026-04-01"
            ).status_code
            == 400
        )
        assert cl_iro.get("/api/v1/industryops/dashboard/?extra=1").status_code == 400
        assert cl_iro.delete("/api/v1/industryops/dashboard/").status_code == 405

        # 6. Tenant B FORCE RLS isolation (only sees its own 1 company, 0 of Tenant A)
        resp_b = cl_b_owner.get("/api/v1/industryops/dashboard/")
        assert resp_b.status_code == 200
        assert resp_b.data["metrics"]["companies"]["total"] == 1
        assert resp_b.data["metrics"]["mous"]["active_count"] == 0
        assert resp_b.data["metrics"]["sponsored_projects"]["total_count"] == 0

        with tenant_context(tenant_b.id), connection.cursor() as cur:
            cur.execute(
                """
                SELECT relname, relrowsecurity, relforcerowsecurity
                FROM pg_class
                WHERE relname IN (
                    'companies', 'mou_agreements', 'internship_opportunities',
                    'internship_applications', 'student_internships',
                    'faculty_industry_visits', 'sponsored_projects',
                    'expert_sessions', 'collaboration_outcomes'
                )
                """
            )
            rls_rows = {name: (rls, force) for name, rls, force in cur.fetchall()}
        assert len(rls_rows) == 9
        assert all(rls and force for rls, force in rls_rows.values())

        # 7. Subscription grace/expired still permits read-only dashboard (200)
        with platform_admin_db_context():
            Subscription.objects.filter(tenant_id=tenant_a.id).update(
                status=SubscriptionStatus.GRACE_PERIOD
            )
        assert cl_iro.get("/api/v1/industryops/dashboard/").status_code == 200
        with platform_admin_db_context():
            Subscription.objects.filter(tenant_id=tenant_a.id).update(
                status=SubscriptionStatus.EXPIRED_RESTRICTED
            )
        assert cl_iro.get("/api/v1/industryops/dashboard/").status_code == 200

    def test_m67_pg16_student_profile_scope_and_owned_only_metrics(self) -> None:
        """Verify student_profile scoping & OWNED_ONLY actor/fail-closed rules."""
        suffix = uuid.uuid4().hex[:8]
        with platform_admin_db_context():
            tenant_a = Tenant.objects.create(
                name=f"M67 Scope A {suffix}",
                slug=f"m67s-a-{suffix}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name=f"M67 Scope Trust A {suffix}",
                billing_email=f"billing-m67sa-{suffix}@labops.internal",
                timezone="Asia/Kolkata",
                status=TenantStatus.ACTIVE,
            )
            tags = ("iro", "campus", "hod", "other", "own", "own_fin")
            users: dict[str, User] = {}
            for tag in tags:
                u = User.objects.create_user(
                    email=f"{tag}-scope-{suffix}@labops.internal",
                    password="StrongPassword!123",
                    full_name=f"{tag.upper()} Scope {suffix}",
                    status=UserStatus.ACTIVE,
                )
                users[tag] = u
                self._cleanup_users.append(u.id)
        self._cleanup_tenants.append(tenant_a.id)

        provision_subscription_for_tenant(
            tenant_id=tenant_a.id,
            initial_status=SubscriptionStatus.ACTIVE,
            limits_override={
                EntitlementKey.MAX_COMPANIES: 30,
                EntitlementKey.MAX_RESEARCH_PROJECTS: 20,
                EntitlementKey.MAX_STUDENT_PROJECTS: 20,
            },
        )

        with tenant_context(tenant_a.id):
            roles_a = seed_tenant_default_roles(tenant_id=tenant_a.id).roles_by_slug
            c1 = Campus.objects.create(
                tenant_id=tenant_a.id, name="Campus 1", code=f"C1{suffix[:3].upper()}"
            )
            c2 = Campus.objects.create(
                tenant_id=tenant_a.id, name="Campus 2", code=f"C2{suffix[:3].upper()}"
            )
            d1_1 = Department.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                name="Dept 1-1",
                code=f"D11{suffix[:2].upper()}",
            )
            d1_2 = Department.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                name="Dept 1-2",
                code=f"D12{suffix[:2].upper()}",
            )
            d2_1 = Department.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c2.id,
                name="Dept 2-1",
                code=f"D21{suffix[:2].upper()}",
            )

            own_nonfin_role = Role.objects.create(
                tenant_id=tenant_a.id,
                name=f"M67 Own NonFin {suffix[:4]}",
                slug=f"m67_own_nf_{suffix[:4]}",
                default_scope=ScopeLevel.OWNED_ONLY,
            )
            for code in (
                "analytics.dashboard.view",
                "industryops.companies.view",
                "industryops.internships.manage",
            ):
                RolePermission.objects.create(
                    tenant_id=tenant_a.id,
                    role_id=own_nonfin_role.id,
                    permission=Permission.objects.get(code=code),
                )

            own_fin_role = Role.objects.create(
                tenant_id=tenant_a.id,
                name=f"M67 Own Fin {suffix[:4]}",
                slug=f"m67_own_f_{suffix[:4]}",
                default_scope=ScopeLevel.OWNED_ONLY,
            )
            for code in (
                "analytics.dashboard.view",
                "industryops.sponsored_projects.manage",
                "industryops.outcomes.manage",
            ):
                RolePermission.objects.create(
                    tenant_id=tenant_a.id,
                    role_id=own_fin_role.id,
                    permission=Permission.objects.get(code=code),
                )

            def _mk(
                tag: str,
                *,
                scope_level: str,
                role_obj: Role,
                cid: uuid.UUID | None = None,
                did: uuid.UUID | None = None,
            ) -> Membership:
                m = Membership.objects.create(
                    tenant_id=tenant_a.id,
                    user=users[tag],
                    employee_code=f"SC-{tag[:5].upper()}-{suffix[:4]}",
                    primary_campus_id=cid,
                    primary_department_id=did,
                    scope_level=scope_level,
                    scoped_campus_ids=[str(cid)] if cid else [],
                    scoped_department_ids=[str(did)] if did else [],
                )
                MembershipRole.objects.create(
                    tenant_id=tenant_a.id, membership_id=m.id, role_id=role_obj.id
                )
                return cast(Membership, m)

            m_iro = _mk(
                "iro",
                scope_level=ScopeLevel.TENANT,
                role_obj=roles_a["industry_relations_officer"],
            )
            m_campus = _mk(
                "campus",
                scope_level=ScopeLevel.CAMPUS,
                role_obj=roles_a["campus_admin"],
                cid=c1.id,
            )
            m_hod = _mk(
                "hod",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=roles_a["department_head"],
                cid=c1.id,
                did=d1_1.id,
            )
            m_other = _mk(
                "other",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=roles_a["placement_officer"],
                cid=c1.id,
                did=d1_1.id,
            )
            m_own = _mk(
                "own",
                scope_level=ScopeLevel.OWNED_ONLY,
                role_obj=own_nonfin_role,
                cid=c1.id,
                did=d1_1.id,
            )
            m_own_fin = _mk(
                "own_fin",
                scope_level=ScopeLevel.OWNED_ONLY,
                role_obj=own_fin_role,
                cid=c1.id,
                did=d1_1.id,
            )

            comp_act = Company.objects.create(
                tenant_id=tenant_a.id,
                name=f"CorePartner {suffix}",
                industry_sector="Embedded",
                status=CompanyStatus.ACTIVE,
                owner_membership_id=m_own.id,
            )
            Company.objects.create(
                tenant_id=tenant_a.id,
                name=f"PeerPartner {suffix}",
                industry_sector="Embedded",
                status=CompanyStatus.PROSPECT,
                owner_membership_id=m_other.id,
            )

            # Preserved OWNED_ONLY datasets: MoUs, Visits & Expert Sessions
            MouAgreement.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                campus_id=c1.id,
                department_id=d1_1.id,
                reference_number=f"MOU-OWN-{suffix}",
                title="Own D1 MoU",
                start_date=date(2026, 1, 1),
                end_date=date(2026, 12, 31),
                status=MouStatus.ACTIVE,
                created_by_membership_id=m_own.id,
            )
            MouAgreement.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                campus_id=c1.id,
                department_id=d1_1.id,
                reference_number=f"MOU-OTH-{suffix}",
                title="Other D1 MoU",
                start_date=date(2026, 1, 1),
                end_date=date(2026, 12, 31),
                status=MouStatus.ACTIVE,
                created_by_membership_id=m_other.id,
            )
            FacultyIndustryVisit.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                department_id=d1_1.id,
                lead_faculty_membership_id=m_own.id,
                visit_date=date(2026, 4, 3),
                purpose="Own Visit",
                participant_count=7,
                status=IndustryVisitStatus.PLANNED,
            )
            FacultyIndustryVisit.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                department_id=d1_1.id,
                lead_faculty_membership_id=m_other.id,
                visit_date=date(2026, 4, 4),
                purpose="Other Visit",
                participant_count=15,
                status=IndustryVisitStatus.PLANNED,
            )
            ExpertSession.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                department_id=d1_1.id,
                coordinator_membership_id=m_own.id,
                speaker_name="Dr. Own",
                topic="Own Session",
                session_date=datetime(2026, 4, 10, 10, 0, tzinfo=UTC),
                attendee_count=22,
                status=ExpertSessionStatus.COMPLETED,
            )
            ExpertSession.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                department_id=d1_1.id,
                coordinator_membership_id=m_other.id,
                speaker_name="Dr. Peer",
                topic="Peer Session",
                session_date=datetime(2026, 4, 11, 10, 0, tzinfo=UTC),
                attendee_count=40,
                status=ExpertSessionStatus.COMPLETED,
            )

            # Students across c1/d1_1, c1/d1_2, c2/d2_1
            stu_d1 = StudentProfile.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1_1.id,
                roll_number=f"22D1{suffix[:3]}01",
                full_name="Student One Secret",
                program="BTech CSE",
                current_semester=6,
                graduation_year=2027,
                status=StudentProfileStatus.ACTIVE,
            )
            stu_d1_2 = StudentProfile.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1_2.id,
                roll_number=f"22D1{suffix[:3]}02",
                full_name="Student Two Secret",
                program="BTech ME",
                current_semester=6,
                graduation_year=2027,
                status=StudentProfileStatus.ACTIVE,
            )
            stu_d2 = StudentProfile.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c2.id,
                department_id=d2_1.id,
                roll_number=f"22D2{suffix[:3]}03",
                full_name="Student Three Secret",
                program="BTech BT",
                current_semester=6,
                graduation_year=2027,
                status=StudentProfileStatus.ACTIVE,
            )

            # Opportunities testing created_by_membership_id + org bounds + NULL dept
            opp_d1_own = InternshipOpportunity.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                department_id=d1_1.id,
                title="Own D1 Open",
                openings_count=2,
                status=InternshipOpportunityStatus.OPEN,
                created_by_membership_id=m_own.id,
            )
            opp_d1_other = InternshipOpportunity.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                department_id=d1_1.id,
                title="Other D1 Open",
                openings_count=3,
                status=InternshipOpportunityStatus.OPEN,
                created_by_membership_id=m_other.id,
            )
            opp_null_own = InternshipOpportunity.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                department_id=None,
                title="Own Institution-Wide Open",
                openings_count=4,
                status=InternshipOpportunityStatus.OPEN,
                created_by_membership_id=m_own.id,
            )
            opp_d2_own = InternshipOpportunity.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                department_id=d2_1.id,
                title="Own Wrong-Dept Open",
                openings_count=5,
                status=InternshipOpportunityStatus.OPEN,
                created_by_membership_id=m_own.id,
            )
            InternshipOpportunity.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                department_id=d1_1.id,
                title="Own D1 Filled",
                openings_count=6,
                status=InternshipOpportunityStatus.FILLED,
                created_by_membership_id=m_own.id,
            )

            # Applications testing student_profile scope (opp_null / out-of-dept opps)
            # AND recorded_by_membership_id + student-profile bounds under OWNED_ONLY
            app_stu_d1_null = InternshipApplication.objects.create(
                tenant_id=tenant_a.id,
                opportunity_id=opp_null_own.id,
                student_profile_id=stu_d1.id,
                status=InternshipApplicationStatus.SELECTED,
                applied_at=datetime(2026, 4, 5, 9, 0, tzinfo=UTC),
                recorded_by_membership_id=m_own.id,
            )
            InternshipApplication.objects.create(
                tenant_id=tenant_a.id,
                opportunity_id=opp_d2_own.id,
                student_profile_id=stu_d1.id,
                status=InternshipApplicationStatus.SHORTLISTED,
                applied_at=datetime(2026, 4, 6, 9, 0, tzinfo=UTC),
                recorded_by_membership_id=m_other.id,
            )
            InternshipApplication.objects.create(
                tenant_id=tenant_a.id,
                opportunity_id=opp_d1_other.id,
                student_profile_id=stu_d1_2.id,
                status=InternshipApplicationStatus.APPLIED,
                applied_at=datetime(2026, 4, 7, 9, 0, tzinfo=UTC),
                recorded_by_membership_id=m_own.id,  # out of d1_1 student bounds!
            )
            InternshipApplication.objects.create(
                tenant_id=tenant_a.id,
                opportunity_id=opp_d1_other.id,
                student_profile_id=stu_d2.id,
                status=InternshipApplicationStatus.REJECTED,
                applied_at=datetime(2026, 4, 8, 9, 0, tzinfo=UTC),
                recorded_by_membership_id=m_own.id,  # out-of-scope student stu_d2!
            )

            # StudentInternships: in-scope stu_d1 on out-of-dept opp_d2 & opp_null,
            # with faculty_mentor_membership_id set (must remain 0 for OWNED_ONLY!)
            StudentInternship.objects.create(
                tenant_id=tenant_a.id,
                student_profile_id=stu_d1.id,
                company_id=comp_act.id,
                opportunity_id=opp_d2_own.id,
                faculty_mentor_membership_id=m_own.id,
                role_title="Cross-Dept Intern",
                start_date=date(2026, 4, 1),
                status=StudentInternshipStatus.IN_PROGRESS,
                converted_to_full_time=False,
            )
            StudentInternship.objects.create(
                tenant_id=tenant_a.id,
                student_profile_id=stu_d1.id,
                company_id=comp_act.id,
                opportunity_id=opp_null_own.id,
                application_id=app_stu_d1_null.id,
                faculty_mentor_membership_id=m_own_fin.id,
                role_title="Global Opp Intern",
                start_date=date(2026, 3, 1),
                end_date=date(2026, 4, 15),
                status=StudentInternshipStatus.COMPLETED,
                converted_to_full_time=True,
            )
            StudentInternship.objects.create(
                tenant_id=tenant_a.id,
                student_profile_id=stu_d2.id,
                company_id=comp_act.id,
                opportunity_id=opp_d1_own.id,  # in d1_1 opp, but out-of-scope stu_d2
                role_title="Out-of-Scope Student Intern",
                start_date=date(2026, 4, 2),
                status=StudentInternshipStatus.OFFERED,
                converted_to_full_time=False,
            )

            # SponsoredProjects testing managed_by_membership_id + org bounds + A4
            SponsoredProject.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                campus_id=c1.id,
                department_id=d1_1.id,
                title="Own NonFin Project",
                sponsorship_amount_paise=300_000,
                start_date=date(2026, 4, 1),
                status=SponsoredProjectStatus.ACTIVE,
                managed_by_membership_id=m_own.id,
            )
            SponsoredProject.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                campus_id=c1.id,
                department_id=d1_1.id,
                title="Own Fin Project",
                sponsorship_amount_paise=450_000,
                start_date=date(2026, 4, 1),
                status=SponsoredProjectStatus.PROPOSED,
                managed_by_membership_id=m_own_fin.id,
            )
            SponsoredProject.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                campus_id=c1.id,
                department_id=d1_1.id,
                title="Other Manager Project",
                sponsorship_amount_paise=500_000,
                start_date=date(2026, 4, 1),
                status=SponsoredProjectStatus.ACTIVE,
                managed_by_membership_id=m_other.id,
            )
            SponsoredProject.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                campus_id=None,
                department_id=None,
                title="Own Null-Scope Project",
                sponsorship_amount_paise=700_000,
                start_date=date(2026, 4, 1),
                status=SponsoredProjectStatus.PROPOSED,
                managed_by_membership_id=m_own.id,
            )
            SponsoredProject.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                campus_id=c2.id,
                department_id=d2_1.id,
                title="Own Wrong-Campus Project",
                sponsorship_amount_paise=900_000,
                start_date=date(2026, 4, 1),
                status=SponsoredProjectStatus.COMPLETED,
                managed_by_membership_id=m_own.id,
            )

            # CollaborationOutcomes testing M6-PO-10-B2 org scope & OWNED_ONLY block
            CollaborationOutcome.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                campus_id=c1.id,
                department_id=d1_1.id,
                outcome_type=CollaborationOutcomeType.CONSULTANCY,
                title="Own D1 Consultancy",
                achieved_date=date(2026, 4, 10),
                recorded_by_membership_id=m_own.id,
            )
            CollaborationOutcome.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                campus_id=c1.id,
                department_id=d1_1.id,
                outcome_type=CollaborationOutcomeType.PROTOTYPE_DELIVERED,
                title="OwnFin D1 Prototype",
                achieved_date=date(2026, 4, 10),
                recorded_by_membership_id=m_own_fin.id,
            )
            CollaborationOutcome.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                campus_id=c1.id,
                department_id=d1_1.id,
                outcome_type=CollaborationOutcomeType.LAB_SETUP,
                title="Other D1 Lab",
                achieved_date=date(2026, 4, 11),
                recorded_by_membership_id=m_other.id,
            )
            CollaborationOutcome.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                campus_id=None,
                department_id=None,
                outcome_type=CollaborationOutcomeType.OTHER,
                title="Own Null Outcome",
                achieved_date=date(2026, 4, 12),
                recorded_by_membership_id=m_own.id,
            )
            CollaborationOutcome.objects.create(
                tenant_id=tenant_a.id,
                company_id=comp_act.id,
                campus_id=c2.id,
                department_id=d2_1.id,
                outcome_type=CollaborationOutcomeType.JOINT_PATENT,
                title="Own Wrong-Campus Outcome",
                achieved_date=date(2026, 4, 13),
                recorded_by_membership_id=m_own.id,
            )

        cl_iro = _auth_client_for_member(
            user=users["iro"], tenant_id=tenant_a.id, membership=m_iro
        )
        cl_campus = _auth_client_for_member(
            user=users["campus"], tenant_id=tenant_a.id, membership=m_campus
        )
        cl_hod = _auth_client_for_member(
            user=users["hod"], tenant_id=tenant_a.id, membership=m_hod
        )
        cl_own = _auth_client_for_member(
            user=users["own"], tenant_id=tenant_a.id, membership=m_own
        )
        cl_own_fin = _auth_client_for_member(
            user=users["own_fin"], tenant_id=tenant_a.id, membership=m_own_fin
        )

        # Finding 1: CAMPUS user sees all c1 students (incl opp_null & opp_d2),
        # excludes out-of-campus stu_d2 even on in-campus opp_d1_other
        r_campus = cl_campus.get("/api/v1/industryops/dashboard/")
        assert r_campus.status_code == 200
        assert r_campus.data["metrics"]["internship_applications"] == {
            "total": 3,  # stu_d1 (SELECTED, SHORTLISTED) + stu_d1_2 (APPLIED)
            "applied": 1,
            "shortlisted": 1,
            "selected": 1,
            "rejected": 0,
            "withdrawn": 0,
            "selection_rate_percent": "33.33",
        }
        assert r_campus.data["metrics"]["student_internships"] == {
            "offered_count": 0,  # stu_d2 OFFERED on opp_d1_own excluded
            "active_count": 1,  # stu_d1 on opp_d2_own included
            "completed_count": 1,  # stu_d1 on opp_null_own included
            "dropped_count": 0,
            "ppo_count": 1,
        }
        assert r_campus.data["metrics"]["sponsored_projects"] == {
            "total_count": 3,  # c1/d1_1 sp_own_d1 + sp_own_fin_d1 + sp_other_d1
            "proposed_count": 1,
            "active_count": 2,
            "completed_count": 0,
            "sponsorship_amounts_visible": True,
            "total_amount_paise": 1_250_000,
        }
        assert r_campus.data["metrics"]["collaboration_outcomes"]["total_count"] == 3

        # Finding 1: DEPARTMENT d1_1 user sees d1_1 student on opp_null & opp_d2,
        # excludes d1_2 student stu_d1_2 & c2 student stu_d2 despite opp_d1_other
        r_hod = cl_hod.get("/api/v1/industryops/dashboard/")
        assert r_hod.status_code == 200
        assert r_hod.data["metrics"]["internship_applications"] == {
            "total": 2,  # stu_d1 on opp_null (SELECTED) + opp_d2 (SHORTLISTED)
            "applied": 0,
            "shortlisted": 1,
            "selected": 1,
            "rejected": 0,
            "withdrawn": 0,
            "selection_rate_percent": "50.00",
        }
        assert r_hod.data["metrics"]["student_internships"] == {
            "offered_count": 0,
            "active_count": 1,  # stu_d1 on out-of-dept opp_d2_own
            "completed_count": 1,  # stu_d1 on NULL-dept opp_null_own
            "dropped_count": 0,
            "ppo_count": 1,
        }
        assert r_hod.data["metrics"]["sponsored_projects"] == {
            "total_count": 3,
            "proposed_count": 1,
            "active_count": 2,
            "completed_count": 0,
            "sponsorship_amounts_visible": False,
            "total_amount_paise": None,  # M6-PO-10-A4 hidden for HOD
        }
        assert r_hod.data["metrics"]["collaboration_outcomes"]["total_count"] == 3

        # TENANT sees all 5 sponsored projects (incl NULL + c2) & all 5 outcomes
        r_iro = cl_iro.get("/api/v1/industryops/dashboard/")
        assert r_iro.status_code == 200
        assert r_iro.data["metrics"]["sponsored_projects"]["total_count"] == 5
        assert (
            r_iro.data["metrics"]["sponsored_projects"]["total_amount_paise"]
            == 2_850_000
        )
        assert r_iro.data["metrics"]["collaboration_outcomes"]["total_count"] == 5

        # Finding 1: Explicit campus_id / department_id filters apply to student_profile
        r_t_dept = cl_iro.get(f"/api/v1/industryops/dashboard/?department_id={d1_1.id}")
        assert r_t_dept.status_code == 200
        assert r_t_dept.data["metrics"]["internship_applications"]["total"] == 2
        assert r_t_dept.data["metrics"]["student_internships"]["active_count"] == 1
        assert r_t_dept.data["metrics"]["student_internships"]["completed_count"] == 1

        r_t_camp = cl_iro.get(f"/api/v1/industryops/dashboard/?campus_id={c1.id}")
        assert r_t_camp.status_code == 200
        assert r_t_camp.data["metrics"]["internship_applications"]["total"] == 3
        assert r_t_camp.data["metrics"]["student_internships"]["offered_count"] == 0

        # Finding 2: OWNED_ONLY counts actor/owner metrics in org bounds + masks A4
        r_own = cl_own.get("/api/v1/industryops/dashboard/")
        assert r_own.status_code == 200
        om = r_own.data["metrics"]
        assert om["companies"] == {
            "total": 1,  # CorePartner owned by m_own (excl PeerPartner)
            "active_partners": 1,
            "prospect": 0,
            "inactive": 0,
        }
        assert om["mous"]["active_count"] == 1  # MOU-OWN ONLY
        assert om["visits"] == {
            "total_count": 1,  # Own Visit ONLY (excl Other Visit)
            "planned_count": 1,
            "completed_count": 0,
            "cancelled_count": 0,
            "total_participants": 7,
        }
        assert om["expert_sessions"] == {
            "total_count": 1,  # Own Session ONLY (excl Peer Session)
            "scheduled_count": 0,
            "completed_count": 1,
            "cancelled_count": 0,
            "total_attendees": 22,
        }
        assert om["internship_opportunities"] == {
            "open_count": 1,  # opp_d1_own ONLY (excl other, NULL dept, d2_1, FILLED)
            "total_openings": 2,
        }
        assert om["internship_applications"] == {
            "total": 1,  # stu_d1 recorded by m_own ONLY (excl other, stu_d1_2, stu_d2)
            "applied": 0,
            "shortlisted": 0,
            "selected": 1,
            "rejected": 0,
            "withdrawn": 0,
            "selection_rate_percent": "100.00",
        }
        assert om["student_internships"] == {
            "offered_count": 0,
            "active_count": 0,  # faculty_mentor_membership_id=m_own fails closed
            "completed_count": 0,
            "dropped_count": 0,
            "ppo_count": 0,
        }
        assert om["sponsored_projects"] == {
            "total_count": 0,  # M6-PO-10-B1 fails closed for OWNED_ONLY
            "proposed_count": 0,
            "active_count": 0,
            "completed_count": 0,
            "sponsorship_amounts_visible": False,
            "total_amount_paise": None,
        }
        assert "300000" not in json.dumps(r_own.data)
        assert "450000" not in json.dumps(r_own.data)
        assert om["collaboration_outcomes"]["total_count"] == 0
        assert all(v == 0 for v in om["collaboration_outcomes"]["by_type"].values())

        # OWNED_ONLY even holding .sponsored_projects.manage & .outcomes.manage
        # fails closed for SponsoredProject & CollaborationOutcome per M6-PO-10-B1/B2
        r_own_fin = cl_own_fin.get("/api/v1/industryops/dashboard/")
        assert r_own_fin.status_code == 200
        assert r_own_fin.data["metrics"]["sponsored_projects"] == {
            "total_count": 0,
            "proposed_count": 0,
            "active_count": 0,
            "completed_count": 0,
            "sponsorship_amounts_visible": False,
            "total_amount_paise": None,
        }
        assert "450000" not in json.dumps(r_own_fin.data)
        assert r_own_fin.data["metrics"]["collaboration_outcomes"]["total_count"] == 0
        assert all(
            v == 0
            for v in r_own_fin.data["metrics"]["collaboration_outcomes"][
                "by_type"
            ].values()
        )
        assert r_own_fin.data["metrics"]["student_internships"]["completed_count"] == 0
        assert r_own_fin.data["metrics"]["internship_opportunities"]["open_count"] == 0
        assert r_own_fin.data["metrics"]["internship_applications"]["total"] == 0

        # Explicit out-of-bounds filter under OWNED_ONLY returns zeroed 200
        r_own_d2 = cl_own.get(f"/api/v1/industryops/dashboard/?department_id={d2_1.id}")
        assert r_own_d2.status_code == 200
        assert r_own_d2.data["metrics"]["internship_opportunities"]["open_count"] == 0
        assert r_own_d2.data["metrics"]["internship_applications"]["total"] == 0
        assert r_own_d2.data["metrics"]["sponsored_projects"]["total_count"] == 0
        assert r_own_d2.data["metrics"]["collaboration_outcomes"]["total_count"] == 0

        # Verify query budget <= 15 for OWNED_ONLY & DEPARTMENT
        with tenant_context(tenant_a.id):
            with CaptureQueriesContext(connection) as q_own:
                get_industryops_dashboard_summary(
                    tenant_id=tenant_a.id,
                    scope=ScopeResolver(m_own),
                    caller_permissions=frozenset(
                        {"analytics.dashboard.view", "industryops.companies.view"}
                    ),
                )
            assert len(q_own) <= 15, f"OWNED_ONLY exceeded 15 queries: {len(q_own)}"
            with CaptureQueriesContext(connection) as q_hod:
                get_industryops_dashboard_summary(
                    tenant_id=tenant_a.id,
                    scope=ScopeResolver(m_hod),
                    caller_permissions=frozenset(
                        {"analytics.dashboard.view", "industryops.companies.view"}
                    ),
                )
            assert len(q_hod) <= 15, f"DEPARTMENT exceeded 15 queries: {len(q_hod)}"

        # Zero student PII leaked in any response
        combined_json = json.dumps(
            [r_campus.data, r_hod.data, r_own.data, r_own_fin.data]
        )
        assert "Secret" not in combined_json
        assert "22D1" not in combined_json
        assert "22D2" not in combined_json
