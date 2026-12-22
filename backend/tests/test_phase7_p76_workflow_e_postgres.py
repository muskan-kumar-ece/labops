"""PG16 integration, FORCE RLS, concurrency & Workflow E tests for P7.6."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier
from typing import Any, cast

import pytest
from django.core.cache import cache
from django.db import IntegrityError, connection, connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.audit.models import AppendOnlyViolationError, AuditLog
from apps.core.models import generate_uuid7
from apps.core.tenancy import active_tenant_id, tenant_context
from apps.industryops.enums import (
    MouStatus,
    SponsoredProjectStatus,
)
from apps.industryops.models import (
    Company,
    MouAgreement,
    SponsoredProject,
)
from apps.labops.enums import (
    AssetBookingMode,
    AssetOperationalStatus,
    LaboratoryStatus,
)
from apps.labops.models import (
    Asset,
    AssetCategory,
    Laboratory,
    LaboratoryType,
)
from apps.organizations.auth import ACCESS_COOKIE_NAME
from apps.organizations.models import (
    Campus,
    Department,
    InstitutionRelationship,
    InstitutionRelationshipStatus,
    InstitutionRelationshipType,
    InstitutionType,
    Membership,
    MembershipStatus,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.permissions.auth_services import (
    _create_session_for_user,
    build_auth_context_payload,
)
from apps.permissions.evaluator import (
    _cache_key,
    evaluate_membership_rbac,
    invalidate_membership_permission_cache,
)
from apps.permissions.models import MembershipRole
from apps.permissions.role_services import seed_tenant_default_roles
from apps.researchops.enums import ResearchProjectStatus, ResearchProjectType
from apps.researchops.models import ResearchProject
from apps.subscriptions.models import EntitlementKey, SubscriptionStatus
from apps.subscriptions.services import (
    provision_subscription_for_tenant,
    sub_state_cache_key,
)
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
            user_agent="pytest-p76-pg16",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


@pytest.mark.postgres_rls
class TestPhase7P76WorkflowEPostgres(TransactionTestCase):
    """End-to-end PG16 Workflow E (AC-XMOD-E / ADR-007) verification suite."""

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

    def _create_user(self, email: str, full_name: str) -> User:
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            u = User.objects.create_user(
                email=email,
                password="StrongPassword!7600",
                full_name=full_name,
                status=UserStatus.ACTIVE,
                mfa_enabled=True,
            )
        self._cleanup_users.append(u.id)
        return u

    def _seed_tenant(
        self,
        *,
        name: str,
        slug: str,
        inst_type: str,
        status: str = TenantStatus.ACTIVE,
        max_campuses: int = 5,
    ) -> Tenant:
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            t = Tenant.objects.create(
                name=name,
                slug=slug,
                institution_type=inst_type,
                legal_name=f"{name} Trust",
                billing_email=f"billing@{slug}.edu.in",
                timezone="Asia/Kolkata",
                status=status,
            )
        self._cleanup_tenants.append(t.id)
        provision_subscription_for_tenant(
            tenant_id=t.id,
            initial_status=SubscriptionStatus.ACTIVE,
            limits_override={
                EntitlementKey.MAX_CAMPUSES: max_campuses,
                EntitlementKey.MAX_LABORATORIES: 20,
                EntitlementKey.MAX_ASSETS: 50,
                EntitlementKey.MAX_RESEARCH_PROJECTS: 20,
                EntitlementKey.MAX_INDUSTRY_MOUS: 20,
            },
        )
        return t

    def test_workflow_e_multi_campus_and_affiliated_college_isolation(self) -> None:
        """Scenarios A-F: University A vs Affiliated College B under PG16 FORCE RLS."""
        tag = generate_uuid7().hex[:8]
        univ_a = self._seed_tenant(
            name=f"Multi-Campus Univ {tag}",
            slug=f"univ-a-{tag}",
            inst_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
            max_campuses=5,
        )
        college_b = self._seed_tenant(
            name=f"Affiliated College {tag}",
            slug=f"col-b-{tag}",
            inst_type=InstitutionType.ENGINEERING_COLLEGE,
            max_campuses=2,
        )
        suspended_c = self._seed_tenant(
            name=f"Suspended Partner {tag}",
            slug=f"susp-c-{tag}",
            inst_type=InstitutionType.ENGINEERING_COLLEGE,
            status=TenantStatus.SUSPENDED,
            max_campuses=1,
        )
        active_d = self._seed_tenant(
            name=f"Partner Consortium {tag}",
            slug=f"part-d-{tag}",
            inst_type=InstitutionType.AUTONOMOUS_COLLEGE,
            max_campuses=1,
        )

        u_univ_admin = self._create_user(f"uadmin-{tag}@univ-a.edu.in", "Univ Admin A")
        u_cadmin_1 = self._create_user(f"cadmin1-{tag}@univ-a.edu.in", "Campus 1 Admin")
        u_cadmin_2 = self._create_user(f"cadmin2-{tag}@univ-a.edu.in", "Campus 2 Admin")
        u_dept_1a = self._create_user(f"hod1a-{tag}@univ-a.edu.in", "HOD Dept 1A")
        u_col_b_admin = self._create_user(
            f"adminb-{tag}@col-b.edu.in", "College B Admin"
        )

        # Seed University A: Campus 1 (Dept 1A, Dept 1B) & Campus 2 (Dept 2A)
        with tenant_context(univ_a.id):
            roles_a = seed_tenant_default_roles(tenant_id=univ_a.id).roles_by_slug
            campus_1 = Campus.objects.create(
                tenant_id=univ_a.id,
                name="North Engineering Campus",
                code=f"NC{tag[:4]}",
                is_default=True,
            )
            campus_2 = Campus.objects.create(
                tenant_id=univ_a.id,
                name="South Science Campus",
                code=f"SC{tag[:4]}",
                is_default=False,
            )
            dept_1a = Department.objects.create(
                tenant_id=univ_a.id,
                campus_id=campus_1.id,
                name="Computer Engineering",
                code=f"CE{tag[:3]}",
            )
            dept_1b = Department.objects.create(
                tenant_id=univ_a.id,
                campus_id=campus_1.id,
                name="Robotics Engineering",
                code=f"RB{tag[:3]}",
            )
            dept_2a = Department.objects.create(
                tenant_id=univ_a.id,
                campus_id=campus_2.id,
                name="Applied Physics",
                code=f"AP{tag[:3]}",
            )

            def _mk_a(
                user: User,
                *,
                role_slug: str,
                scope_level: str,
                campus: Campus | None,
                dept: Department | None = None,
            ) -> Membership:
                m = Membership.objects.create(
                    tenant_id=univ_a.id,
                    user=user,
                    primary_campus_id=campus.id if campus else None,
                    primary_department_id=dept.id if dept else None,
                    scope_level=scope_level,
                    scoped_campus_ids=[str(campus.id)] if campus else [],
                    scoped_department_ids=[str(dept.id)] if dept else [],
                    status=MembershipStatus.ACTIVE,
                )
                MembershipRole.objects.create(
                    tenant_id=univ_a.id,
                    membership_id=m.id,
                    role_id=roles_a[role_slug].id,
                )
                return m

            m_univ_admin = _mk_a(
                u_univ_admin,
                role_slug="university_admin",
                scope_level=ScopeLevel.TENANT,
                campus=campus_1,
            )
            m_cadmin_1 = _mk_a(
                u_cadmin_1,
                role_slug="campus_admin",
                scope_level=ScopeLevel.CAMPUS,
                campus=campus_1,
            )
            m_cadmin_2 = _mk_a(
                u_cadmin_2,
                role_slug="campus_admin",
                scope_level=ScopeLevel.CAMPUS,
                campus=campus_2,
            )
            m_dept_1a = _mk_a(
                u_dept_1a,
                role_slug="department_head",
                scope_level=ScopeLevel.DEPARTMENT,
                campus=campus_1,
                dept=dept_1a,
            )

            lt = LaboratoryType.objects.create(
                tenant_id=univ_a.id, code=f"LT{tag[:4]}", name="Research Lab"
            )
            cat = AssetCategory.objects.create(
                tenant_id=univ_a.id, code=f"CT{tag[:4]}", name="Instruments"
            )
            lab_1a = Laboratory.objects.create(
                tenant_id=univ_a.id,
                campus_id=campus_1.id,
                department_id=dept_1a.id,
                laboratory_type_id=lt.id,
                code=f"L1A-{tag[:4]}",
                name="AI Cluster Room",
                status=LaboratoryStatus.ACTIVE,
                is_bookable=True,
                incharge_membership_id=m_cadmin_1.id,
            )
            lab_1b = Laboratory.objects.create(
                tenant_id=univ_a.id,
                campus_id=campus_1.id,
                department_id=dept_1b.id,
                laboratory_type_id=lt.id,
                code=f"L1B-{tag[:4]}",
                name="Robotics Arena",
                status=LaboratoryStatus.ACTIVE,
                is_bookable=True,
                incharge_membership_id=m_cadmin_1.id,
            )
            lab_2a = Laboratory.objects.create(
                tenant_id=univ_a.id,
                campus_id=campus_2.id,
                department_id=dept_2a.id,
                laboratory_type_id=lt.id,
                code=f"L2A-{tag[:4]}",
                name="Laser Interferometry Lab",
                status=LaboratoryStatus.ACTIVE,
                is_bookable=True,
                incharge_membership_id=m_cadmin_2.id,
            )
            asset_1a = Asset.objects.create(
                tenant_id=univ_a.id,
                campus_id=campus_1.id,
                department_id=dept_1a.id,
                laboratory_id=lab_1a.id,
                category_id=cat.id,
                asset_code=f"AS1A-{tag[:4]}",
                name="GPU Compute Node",
                operational_status=AssetOperationalStatus.ACTIVE,
                qr_identifier=f"QR1A-{tag}",
                booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
                created_by_membership_id=m_cadmin_1.id,
            )
            asset_2a = Asset.objects.create(
                tenant_id=univ_a.id,
                campus_id=campus_2.id,
                department_id=dept_2a.id,
                laboratory_id=lab_2a.id,
                category_id=cat.id,
                asset_code=f"AS2A-{tag[:4]}",
                name="Cryo Spectrometer",
                operational_status=AssetOperationalStatus.ACTIVE,
                qr_identifier=f"QR2A-{tag}",
                booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
                created_by_membership_id=m_cadmin_2.id,
            )
            proj_1a = ResearchProject.objects.create(
                tenant_id=univ_a.id,
                campus_id=campus_1.id,
                department_id=dept_1a.id,
                project_code=f"RP1A-{tag[:4]}",
                title="Edge Vision Campus 1 Project",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_dept_1a.id,
                created_by_membership_id=m_univ_admin.id,
                status=ResearchProjectStatus.IN_PROGRESS,
            )
            proj_2a = ResearchProject.objects.create(
                tenant_id=univ_a.id,
                campus_id=campus_2.id,
                department_id=dept_2a.id,
                project_code=f"RP2A-{tag[:4]}",
                title="Photonics Campus 2 Project",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_cadmin_2.id,
                created_by_membership_id=m_univ_admin.id,
                status=ResearchProjectStatus.IN_PROGRESS,
            )
            comp_1 = Company.objects.create(
                tenant_id=univ_a.id,
                name=f"Ind Partner 1 {tag}",
                industry_sector="Semiconductors",
                owner_membership_id=m_cadmin_1.id,
            )
            comp_2 = Company.objects.create(
                tenant_id=univ_a.id,
                name=f"Ind Partner 2 {tag}",
                industry_sector="Optics",
                owner_membership_id=m_cadmin_2.id,
            )
            mou_1 = MouAgreement.objects.create(
                tenant_id=univ_a.id,
                company_id=comp_1.id,
                campus_id=campus_1.id,
                department_id=dept_1a.id,
                reference_number=f"MOU-C1-{tag[:4]}",
                title="Campus 1 Collaboration MoU",
                start_date=date(2026, 1, 1),
                status=MouStatus.DRAFT,
                created_by_membership_id=m_cadmin_1.id,
            )
            mou_2 = MouAgreement.objects.create(
                tenant_id=univ_a.id,
                company_id=comp_2.id,
                campus_id=campus_2.id,
                department_id=dept_2a.id,
                reference_number=f"MOU-C2-{tag[:4]}",
                title="Campus 2 Collaboration MoU",
                start_date=date(2026, 1, 1),
                status=MouStatus.DRAFT,
                created_by_membership_id=m_cadmin_2.id,
            )
            spon_1 = SponsoredProject.objects.create(
                tenant_id=univ_a.id,
                company_id=comp_1.id,
                mou_id=mou_1.id,
                research_project_id=proj_1a.id,
                campus_id=campus_1.id,
                department_id=dept_1a.id,
                title="Campus 1 Sponsored AI Chair",
                sponsorship_amount_paise=500_000,
                status=SponsoredProjectStatus.ACTIVE,
                managed_by_membership_id=m_cadmin_1.id,
            )
            spon_2 = SponsoredProject.objects.create(
                tenant_id=univ_a.id,
                company_id=comp_2.id,
                mou_id=mou_2.id,
                research_project_id=proj_2a.id,
                campus_id=campus_2.id,
                department_id=dept_2a.id,
                title="Campus 2 Sponsored Optics Grant",
                sponsorship_amount_paise=750_000,
                status=SponsoredProjectStatus.ACTIVE,
                managed_by_membership_id=m_cadmin_2.id,
            )
            # Pre-seed an ADR-007 relationship pointing to college_b (related_tenant)
            # to prove that an active relationship row grants ZERO cross-tenant data!
            seeded_link_to_b = InstitutionRelationship.objects.create(
                tenant_id=univ_a.id,
                related_tenant=college_b,
                related_institution_name=college_b.name,
                relationship_type=InstitutionRelationshipType.AFFILIATED_COLLEGE,
                notes="Pre-linked partner metadata",
            )

        # Seed Suspended C & Active D memberships for u_univ_admin so we can test
        # non-enumerable tenant linking (suspended C ineligible; active D eligible;
        # college B unauthorized) plus cross-tenant switch-tenant recalculation!
        with tenant_context(suspended_c.id):
            seed_tenant_default_roles(tenant_id=suspended_c.id)
            Membership.objects.create(
                tenant_id=suspended_c.id,
                user=u_univ_admin,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
            )
        with tenant_context(active_d.id):
            roles_d = seed_tenant_default_roles(tenant_id=active_d.id).roles_by_slug
            Campus.objects.create(
                tenant_id=active_d.id,
                name="Partner D Main",
                code=f"PD{tag[:3]}",
                is_default=True,
            )
            Membership.objects.create(
                tenant_id=active_d.id,
                user=u_univ_admin,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
            )
        # Keep u_univ_admin OUT of college_b for unauthorized probe test;
        # u_cadmin_1 holds DEPARTMENT_HEAD in college_b for switch-tenant test.
        with tenant_context(college_b.id):
            roles_b = seed_tenant_default_roles(tenant_id=college_b.id).roles_by_slug
            campus_b1 = Campus.objects.create(
                tenant_id=college_b.id,
                name="Affiliated College B Main Campus",
                code=f"CB{tag[:3]}",
                is_default=True,
            )
            dept_b1 = Department.objects.create(
                tenant_id=college_b.id,
                campus_id=campus_b1.id,
                name="Mechanical Engineering B",
                code=f"MB{tag[:3]}",
            )
            m_col_b_admin = Membership.objects.create(
                tenant_id=college_b.id,
                user=u_col_b_admin,
                primary_campus_id=campus_b1.id,
                scope_level=ScopeLevel.TENANT,
                scoped_campus_ids=[str(campus_b1.id)],
                status=MembershipStatus.ACTIVE,
            )
            MembershipRole.objects.create(
                tenant_id=college_b.id,
                membership_id=m_col_b_admin.id,
                role_id=roles_b["institution_admin"].id,
            )
            # Dual-tenant: u_cadmin_1 is CAMPUS admin in Univ A, DEPT head in College B
            m_cadmin1_in_b = Membership.objects.create(
                tenant_id=college_b.id,
                user=u_cadmin_1,
                primary_campus_id=campus_b1.id,
                primary_department_id=dept_b1.id,
                scope_level=ScopeLevel.DEPARTMENT,
                scoped_campus_ids=[str(campus_b1.id)],
                scoped_department_ids=[str(dept_b1.id)],
                status=MembershipStatus.ACTIVE,
            )
            MembershipRole.objects.create(
                tenant_id=college_b.id,
                membership_id=m_cadmin1_in_b.id,
                role_id=roles_b["department_head"].id,
            )
            rel_b = InstitutionRelationship.objects.create(
                tenant_id=college_b.id,
                related_institution_name="University A Affiliating Body",
                relationship_type=InstitutionRelationshipType.AFFILIATING_UNIVERSITY,
            )
            lt_b = LaboratoryType.objects.create(
                tenant_id=college_b.id, code=f"LB{tag[:4]}", name="College Lab Type"
            )
            cat_b = AssetCategory.objects.create(
                tenant_id=college_b.id, code=f"AB{tag[:4]}", name="College Assets"
            )
            lab_b1 = Laboratory.objects.create(
                tenant_id=college_b.id,
                campus_id=campus_b1.id,
                department_id=dept_b1.id,
                laboratory_type_id=lt_b.id,
                code=f"LBB-{tag[:4]}",
                name="Secret College B Foundry",
                status=LaboratoryStatus.ACTIVE,
                is_bookable=True,
                incharge_membership_id=m_col_b_admin.id,
            )
            asset_b1 = Asset.objects.create(
                tenant_id=college_b.id,
                campus_id=campus_b1.id,
                department_id=dept_b1.id,
                laboratory_id=lab_b1.id,
                category_id=cat_b.id,
                asset_code=f"ASB-{tag[:4]}",
                name="Secret College B Lathe",
                operational_status=AssetOperationalStatus.ACTIVE,
                qr_identifier=f"QRB-{tag}",
                booking_mode=AssetBookingMode.FOLLOW_LAB_LOCK,
                created_by_membership_id=m_col_b_admin.id,
            )
            proj_b1 = ResearchProject.objects.create(
                tenant_id=college_b.id,
                campus_id=campus_b1.id,
                department_id=dept_b1.id,
                project_code=f"RPB-{tag[:4]}",
                title="Secret College B Grant",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_col_b_admin.id,
                created_by_membership_id=m_col_b_admin.id,
                status=ResearchProjectStatus.IN_PROGRESS,
            )
            comp_b1 = Company.objects.create(
                tenant_id=college_b.id,
                name=f"Secret College B Sponsor {tag}",
                owner_membership_id=m_col_b_admin.id,
            )

        assert roles_d is not None  # silence unused binding

        c_univ = _auth_client_for_member(
            user=u_univ_admin, tenant_id=univ_a.id, membership=m_univ_admin
        )
        c_camp1 = _auth_client_for_member(
            user=u_cadmin_1, tenant_id=univ_a.id, membership=m_cadmin_1
        )
        c_dept1a = _auth_client_for_member(
            user=u_dept_1a, tenant_id=univ_a.id, membership=m_dept_1a
        )
        c_col_b = _auth_client_for_member(
            user=u_col_b_admin, tenant_id=college_b.id, membership=m_col_b_admin
        )

        # ---- Scenario A: university_admin sees Campus 1 + Campus 2 (0 College B)
        univ_campuses = {
            r["id"]
            for r in c_univ.get("/api/v1/organization/campuses/").json()["results"]
        }
        assert {str(campus_1.id), str(campus_2.id)} == univ_campuses
        assert str(campus_b1.id) not in univ_campuses

        univ_labs = {
            r["id"]
            for r in c_univ.get("/api/v1/labops/laboratories/").json()["results"]
        }
        assert {str(lab_1a.id), str(lab_1b.id), str(lab_2a.id)} == univ_labs
        assert str(lab_b1.id) not in univ_labs

        univ_assets = {
            r["id"] for r in c_univ.get("/api/v1/labops/assets/").json()["results"]
        }
        assert {str(asset_1a.id), str(asset_2a.id)} == univ_assets
        assert str(asset_b1.id) not in univ_assets

        univ_projs = {
            r["id"]
            for r in c_univ.get("/api/v1/researchops/projects/").json()["results"]
        }
        assert {str(proj_1a.id), str(proj_2a.id)} == univ_projs
        assert str(proj_b1.id) not in univ_projs

        univ_spons = {
            r["id"]
            for r in c_univ.get("/api/v1/industryops/sponsored-projects/").json()[
                "results"
            ]
        }
        assert {str(spon_1.id), str(spon_2.id)} == univ_spons

        # Multi-campus dashboard filtering on university_admin
        lab_dash_all = c_univ.get("/api/v1/labops/dashboard/")
        assert lab_dash_all.status_code == 200
        assert lab_dash_all.json()["metrics"]["total_assets"] == 2
        lab_dash_c1 = c_univ.get(f"/api/v1/labops/dashboard/?campus_id={campus_1.id}")
        assert lab_dash_c1.status_code == 200
        assert lab_dash_c1.json()["metrics"]["total_assets"] == 1
        res_dash_all = c_univ.get("/api/v1/researchops/dashboard/")
        assert res_dash_all.status_code == 200
        assert res_dash_all.json()["metrics"]["total_non_draft_projects"] == 2
        res_dash_c1 = c_univ.get(
            f"/api/v1/researchops/dashboard/?campus_id={campus_1.id}"
        )
        assert res_dash_c1.status_code == 200
        assert res_dash_c1.json()["metrics"]["total_non_draft_projects"] == 1
        ind_dash_all = c_univ.get("/api/v1/industryops/dashboard/")
        assert ind_dash_all.status_code == 200
        ind_m = ind_dash_all.json()["metrics"]
        assert ind_m["companies"]["total"] == 2
        assert ind_m["sponsored_projects"]["total_count"] == 2
        assert ind_m["sponsored_projects"]["total_amount_paise"] == 1250000

        # ---- Scenario B: campus_admin 1 isolated from Campus 2 & relationships;
        # department_head 1A isolated from Dept 1B and Campus 2!
        c1_campuses = {
            r["id"]
            for r in c_camp1.get("/api/v1/organization/campuses/").json()["results"]
        }
        assert c1_campuses == {str(campus_1.id)}
        c1_depts = {
            r["id"]
            for r in c_camp1.get("/api/v1/organization/departments/").json()["results"]
        }
        assert c1_depts == {str(dept_1a.id), str(dept_1b.id)}
        # Tampered ?campus_id=Campus2 never widens scope!
        assert (
            c_camp1.get(
                f"/api/v1/organization/departments/?campus_id={campus_2.id}"
            ).json()["results"]
            == []
        )
        assert (
            c_camp1.get(f"/api/v1/organization/campuses/{campus_2.id}/").status_code
            == 403
        )
        assert c_camp1.get(f"/api/v1/labops/assets/{asset_2a.id}/").status_code == 403
        assert (
            c_camp1.get(f"/api/v1/researchops/projects/{proj_2a.id}/").status_code
            == 403
        )
        assert (
            c_camp1.get(
                f"/api/v1/industryops/sponsored-projects/{spon_2.id}/"
            ).status_code
            == 403
        )
        c1_ind_dash = c_camp1.get("/api/v1/industryops/dashboard/")
        assert c1_ind_dash.status_code == 200
        c1_ind_m = c1_ind_dash.json()["metrics"]
        assert c1_ind_m["sponsored_projects"]["total_count"] == 1
        assert c1_ind_m["sponsored_projects"]["total_amount_paise"] == 500000
        c1_lab_dash = c_camp1.get("/api/v1/labops/dashboard/")
        assert c1_lab_dash.status_code == 200
        assert c1_lab_dash.json()["metrics"]["total_assets"] == 1
        c1_res_dash = c_camp1.get("/api/v1/researchops/dashboard/")
        assert c1_res_dash.status_code == 200
        assert c1_res_dash.json()["metrics"]["total_non_draft_projects"] == 1

        # campus_admin blocked from relationship GET/PATCH (even w/ profile.manage)
        assert c_camp1.get("/api/v1/organization/relationships/").status_code == 403
        assert (
            c_camp1.get(
                f"/api/v1/organization/relationships/{seeded_link_to_b.id}/"
            ).status_code
            == 403
        )
        assert (
            c_camp1.patch(
                f"/api/v1/organization/relationships/{seeded_link_to_b.id}/",
                {"notes": "Tamper"},
                format="json",
            ).status_code
            == 403
        )

        # Department Head 1A isolated from Dept 1B (same Campus 1) & Campus 2
        d1a_labs = {
            r["id"]
            for r in c_dept1a.get("/api/v1/labops/laboratories/").json()["results"]
        }
        assert d1a_labs == {str(lab_1a.id)}
        assert (
            c_dept1a.get(f"/api/v1/labops/laboratories/{lab_1b.id}/").status_code == 403
        )
        assert (
            c_dept1a.get(f"/api/v1/organization/departments/{dept_1b.id}/").status_code
            == 403
        )
        assert c_dept1a.get("/api/v1/organization/relationships/").status_code == 403

        # ---- Scenario C/E/F: Relationships FND-P7-09 / FND-P7-10 & ADR-007
        # Identical non-enumerable 400 error across missing/unauthorized/suspended
        probe_errors: set[str] = set()
        for probe_tid in (generate_uuid7(), college_b.id, suspended_c.id):
            resp = c_univ.post(
                "/api/v1/organization/relationships/",
                {
                    "related_institution_name": "Probe College",
                    "relationship_type": InstitutionRelationshipType.AFFILIATED_COLLEGE,
                    "related_tenant_id": str(probe_tid),
                },
                format="json",
            )
            assert resp.status_code == 400, resp.content
            probe_errors.add(resp.content.decode("utf-8").split('"request_id"')[0])
        assert len(probe_errors) == 1

        # Nullable relationship create succeeds (and active D where actor is member)
        rel_create = c_univ.post(
            "/api/v1/organization/relationships/",
            {
                "related_institution_name": "State Engineering College",
                "relationship_type": InstitutionRelationshipType.AFFILIATED_COLLEGE,
                "effective_from": "2026-06-01",
                "effective_to": "2029-05-31",
                "notes": "Autonomous affiliation charter",
            },
            format="json",
        )
        assert rel_create.status_code == 201, rel_create.content
        rel_id = uuid.UUID(rel_create.json()["id"])

        rel_linked_d = c_univ.post(
            "/api/v1/organization/relationships/",
            {
                "related_institution_name": active_d.name,
                "relationship_type": InstitutionRelationshipType.RESEARCH_CONSORTIUM,
                "related_tenant_id": str(active_d.id),
            },
            format="json",
        )
        assert rel_linked_d.status_code == 201, rel_linked_d.content

        # Detail GET & PATCH lifecycle + date range check + terminal ENDED + DELETE 405
        assert (
            c_univ.get(f"/api/v1/organization/relationships/{rel_id}/").status_code
            == 200
        )
        bad_dates = c_univ.patch(
            f"/api/v1/organization/relationships/{rel_id}/",
            {"effective_to": "2025-01-01"},
            format="json",
        )
        assert bad_dates.status_code == 400

        rel_inactive = c_univ.patch(
            f"/api/v1/organization/relationships/{rel_id}/",
            {
                "status": InstitutionRelationshipStatus.INACTIVE,
                "notes": "Under senate review",
                "effective_to": None,
            },
            format="json",
        )
        assert rel_inactive.status_code == 200, rel_inactive.content
        assert rel_inactive.json()["status"] == InstitutionRelationshipStatus.INACTIVE
        assert rel_inactive.json()["effective_to"] is None
        assert rel_inactive.json()["notes"] == "Under senate review"

        rel_reactivated = c_univ.patch(
            f"/api/v1/organization/relationships/{rel_id}/",
            {"status": InstitutionRelationshipStatus.ACTIVE},
            format="json",
        )
        assert rel_reactivated.status_code == 200
        rel_ended = c_univ.patch(
            f"/api/v1/organization/relationships/{rel_id}/",
            {"status": InstitutionRelationshipStatus.ENDED},
            format="json",
        )
        assert rel_ended.status_code == 200
        assert rel_ended.json()["status"] == InstitutionRelationshipStatus.ENDED

        # ENDED is immutable & DELETE disabled (405)
        ended_mut = c_univ.patch(
            f"/api/v1/organization/relationships/{rel_id}/",
            {"status": InstitutionRelationshipStatus.ACTIVE},
            format="json",
        )
        assert ended_mut.status_code == 409
        assert ended_mut.json()["error"]["code"] == "INVALID_STATE_TRANSITION"
        assert (
            c_univ.delete(f"/api/v1/organization/relationships/{rel_id}/").status_code
            == 405
        )

        # Cross-tenant 404 non-disclosure across College B <-> Univ A despite FK link
        assert (
            c_univ.get(f"/api/v1/organization/relationships/{rel_b.id}/").status_code
            == 404
        )
        assert (
            c_univ.patch(
                f"/api/v1/organization/relationships/{rel_b.id}/",
                {"notes": "Cross-tenant hijack"},
                format="json",
            ).status_code
            == 404
        )
        assert c_univ.get(f"/api/v1/labops/assets/{asset_b1.id}/").status_code == 404
        assert (
            c_univ.get(f"/api/v1/researchops/projects/{proj_b1.id}/").status_code == 404
        )
        assert (
            c_univ.get(f"/api/v1/industryops/companies/{comp_b1.id}/").status_code
            == 404
        )

        assert (
            c_col_b.get(
                f"/api/v1/organization/relationships/{seeded_link_to_b.id}/"
            ).status_code
            == 404
        )
        assert c_col_b.get(f"/api/v1/labops/assets/{asset_1a.id}/").status_code == 404
        col_b_rels = {
            r["id"]
            for r in c_col_b.get("/api/v1/organization/relationships/").json()[
                "results"
            ]
        }
        assert col_b_rels == {str(rel_b.id)}

        # Audit log recorded & immutable under PG append-only trigger
        with tenant_context(univ_a.id):
            rel_audits = AuditLog.objects.filter(
                tenant_id=univ_a.id,
                resource_type="institution_relationship",
                resource_id=rel_id,
            ).order_by("created_at")
            actions = [a.action for a in rel_audits]
            assert "organization.relationship_created" in actions
            assert "organization.relationship_updated" in actions
            sample_audit = rel_audits.first()
            assert sample_audit is not None
            with pytest.raises((AppendOnlyViolationError, IntegrityError)):
                AuditLog.objects.filter(id=sample_audit.id).update(action="tampered")

        # Cross-campus / cross-tenant composite FK rejection under PG16
        with (
            tenant_context(univ_a.id),
            pytest.raises(IntegrityError),
            transaction.atomic(),
        ):
            # Campus 1 Lab cannot link Dept 2A (which belongs to Campus 2!)
            Laboratory.objects.create(
                tenant_id=univ_a.id,
                campus_id=campus_1.id,
                department_id=dept_2a.id,
                laboratory_type_id=lt.id,
                code=f"BAD-{tag[:4]}",
                name="Cross-Campus Corrupted Lab",
                status=LaboratoryStatus.ACTIVE,
                is_bookable=True,
                incharge_membership_id=m_cadmin_1.id,
            )

        # ---- Scenario D: Tenant switching scope, Redis keys & session bleed
        # Unauthorized switch target vs missing tenant return same non-oracle 403
        sw_missing = c_col_b.post(
            "/api/v1/auth/switch-tenant/",
            {"tenant_id": str(generate_uuid7())},
            format="json",
        )
        sw_unauth = c_col_b.post(
            "/api/v1/auth/switch-tenant/",
            {"tenant_id": str(univ_a.id)},
            format="json",
        )
        assert sw_missing.status_code == 403
        assert sw_unauth.status_code == 403
        assert (
            sw_missing.json()["error"]["message"]
            == sw_unauth.json()["error"]["message"]
        )

        # u_cadmin_1 switches from Univ A (CAMPUS admin) -> College B (DEPT head)
        sw_ok = c_camp1.post(
            "/api/v1/auth/switch-tenant/",
            {"tenant_id": str(college_b.id)},
            format="json",
        )
        assert sw_ok.status_code == 200, sw_ok.content
        sw_payload = sw_ok.json()
        assert sw_payload["active_tenant"]["id"] == str(college_b.id)
        assert sw_payload["membership"]["scope_level"] == ScopeLevel.DEPARTMENT
        assert sw_payload["roles"] == ["department_head"]
        # After switching cookies, c_camp1 now sees ONLY College B (zero Univ A rows)
        assert c_camp1.get(f"/api/v1/labops/assets/{asset_1a.id}/").status_code == 404
        assert c_camp1.get(f"/api/v1/labops/assets/{asset_b1.id}/").status_code == 200

        # Redis/Django cache key isolation + version invalidation isolation
        with tenant_context(univ_a.id):
            evaluate_membership_rbac(m_cadmin_1)
        with tenant_context(college_b.id):
            evaluate_membership_rbac(m_cadmin1_in_b)

        k_a = _cache_key(univ_a.id, m_cadmin_1.id, int(m_cadmin_1.permission_version))
        k_b = _cache_key(
            college_b.id, m_cadmin1_in_b.id, int(m_cadmin1_in_b.permission_version)
        )
        assert k_a.startswith(f"labops:v1:t:{univ_a.id}:perm:m:")
        assert k_b.startswith(f"labops:v1:t:{college_b.id}:perm:m:")
        assert sub_state_cache_key(univ_a.id) != sub_state_cache_key(college_b.id)
        assert cache.get(k_a) is not None
        assert cache.get(k_b) is not None

        with tenant_context(univ_a.id):
            invalidate_membership_permission_cache(m_cadmin_1.id)
            m_cadmin_1.refresh_from_db()
        k_a_new = _cache_key(
            univ_a.id, m_cadmin_1.id, int(m_cadmin_1.permission_version)
        )
        assert k_a_new != k_a
        assert cache.get(k_b) is not None

        # Verify build_auth_context_payload reflects freshly scoped roles cleanly
        with tenant_context(college_b.id):
            fresh_ctx = build_auth_context_payload(
                user=u_cadmin_1,
                session=cast(Any, SimpleNamespaceLike()),
                membership=m_cadmin1_in_b,
                tenant_id=college_b.id,
            )
            assert fresh_ctx["membership"]["scope_level"] == ScopeLevel.DEPARTMENT

        # Sequential DB context leak test (FORCE RLS fail-closed when context unset)
        with tenant_context(univ_a.id):
            assert (
                InstitutionRelationship.objects.filter(id=seeded_link_to_b.id).count()
                == 1
            )
        assert active_tenant_id() is None
        with connection.cursor() as cur:
            cur.execute("SELECT current_setting('app.current_tenant_id', true);")
            row = cur.fetchone()
            assert row is None or not str(row[0] or "").strip()
            cur.execute("SELECT count(*) FROM institution_relationships;")
            assert int(cur.fetchone()[0]) == 0

    def test_workflow_e_concurrent_relationship_termination_enforces_immutability(
        self,
    ) -> None:
        """Scenario G: Concurrent PATCH against same relationship cleanly serializes."""
        tag = generate_uuid7().hex[:8]
        univ = self._seed_tenant(
            name=f"Conc Univ {tag}",
            slug=f"conc-u-{tag}",
            inst_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
        )
        admin_u = self._create_user(f"conc-{tag}@univ.edu.in", "Conc Univ Admin")
        with tenant_context(univ.id):
            roles = seed_tenant_default_roles(tenant_id=univ.id).roles_by_slug
            campus = Campus.objects.create(
                tenant_id=univ.id, name="Main", code=f"MC{tag[:3]}", is_default=True
            )
            admin_m = Membership.objects.create(
                tenant_id=univ.id,
                user=admin_u,
                primary_campus_id=campus.id,
                scope_level=ScopeLevel.TENANT,
                status=MembershipStatus.ACTIVE,
            )
            MembershipRole.objects.create(
                tenant_id=univ.id,
                membership_id=admin_m.id,
                role_id=roles["university_admin"].id,
            )
            rel = InstitutionRelationship.objects.create(
                tenant_id=univ.id,
                related_institution_name="Concurrent Partner College",
                relationship_type=InstitutionRelationshipType.AFFILIATED_COLLEGE,
                status=InstitutionRelationshipStatus.ACTIVE,
            )

        barrier = Barrier(2)

        def _worker(target_status: str) -> int:
            try:
                client = _auth_client_for_member(
                    user=admin_u, tenant_id=univ.id, membership=admin_m
                )
                barrier.wait(timeout=15)
                resp = client.patch(
                    f"/api/v1/organization/relationships/{rel.id}/",
                    {"status": target_status},
                    format="json",
                )
                return resp.status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_worker, InstitutionRelationshipStatus.ENDED)
            f2 = pool.submit(_worker, InstitutionRelationshipStatus.ENDED)
            statuses = sorted([f1.result(), f2.result()])

        assert statuses == [200, 409]


class SimpleNamespaceLike:
    """Minimal session stub for offline payload assertion."""

    id = generate_uuid7()
    mfa_verified_at = timezone.now()
