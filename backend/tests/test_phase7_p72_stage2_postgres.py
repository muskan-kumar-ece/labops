"""Real PG16 integration, quota isolation & concurrency tests for P7.2 Stage 2."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any, cast

import pytest
from django.core.cache import cache
from django.db import connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.billing.models import IdempotencyRecord
from apps.core.models import generate_uuid7
from apps.core.tenancy import tenant_context
from apps.industryops.enums import CompanyStatus, SponsoredProjectStatus
from apps.industryops.models import Company, SponsoredProject
from apps.labops.enums import AssetOperationalStatus, BookingResourceType
from apps.labops.models import Asset, AssetCategory, Laboratory, LaboratoryType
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
from apps.permissions.models import MembershipRole, Permission, RolePermission
from apps.permissions.role_services import seed_tenant_default_roles
from apps.researchops.enums import (
    IncubationStage,
    ResearchProjectStatus,
    ResearchProjectType,
)
from apps.researchops.models import ResearchProject
from apps.subscriptions.models import (
    BillingInterval,
    EntitlementKey,
    Subscription,
    SubscriptionEntitlement,
    SubscriptionPlan,
    SubscriptionStatus,
)
from apps.subscriptions.services import (
    invalidate_subscription_cache,
    provision_subscription_for_tenant,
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
            user_agent="pytest-p72-stage2-pg16",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


def _innovation_block(*, stage: str = IncubationStage.IDEATION) -> dict[str, Any]:
    return {
        "problem_statement": "Real-time telemetry fault detection",
        "trl_level": 4,
        "incubation_stage": stage,
        "target_sector": "CleanTech & IoT",
    }


@pytest.mark.postgres_rls
class TestPhase7P72Stage2PostgresIntegration(TransactionTestCase):
    """Real PostgreSQL 16 + FORCE RLS tests for P7.2 Stage 2 Innovation quota."""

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
        now = timezone.now()
        with platform_admin_db_context():
            if user_ids:
                UserSession.objects.filter(user_id__in=user_ids).delete()
            if tenant_ids:
                Subscription.objects.filter(tenant_id__in=tenant_ids).exclude(
                    status=SubscriptionStatus.CANCELLED
                ).update(
                    status=SubscriptionStatus.CANCELLED,
                    updated_at=now,
                )
                Tenant.objects.filter(id__in=tenant_ids).exclude(
                    status=TenantStatus.TERMINATED
                ).update(
                    status=TenantStatus.TERMINATED,
                    updated_at=now,
                )
        for conn in connections.all():
            conn.close()

    def _seed_tenant(
        self,
        *,
        suffix: str,
        max_research_projects: int = 5,
        max_student_projects: int = 5,
        max_innovation_projects: int = 1,
    ) -> dict[str, Any]:
        with platform_admin_db_context():
            tenant = Tenant.objects.create(
                name=f"P72 Stage2 Inst {suffix}",
                slug=f"p72s2-{suffix}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name=f"P72 S2 Trust {suffix}",
                billing_email=f"billing-p72s2-{suffix}@labops.internal",
                timezone="Asia/Kolkata",
                status=TenantStatus.ACTIVE,
            )
            users: dict[str, User] = {}
            for tag in ("iro", "hod", "fac"):
                u = User.objects.create_user(
                    email=f"p72-{tag}-{suffix}@labops.internal",
                    password="StrongPassword!123",
                    full_name=f"P72 {tag.upper()} {suffix}",
                    status=UserStatus.ACTIVE,
                )
                users[tag] = u
                self._cleanup_users.append(u.id)
        self._cleanup_tenants.append(tenant.id)

        provision_subscription_for_tenant(
            tenant_id=tenant.id,
            initial_status=SubscriptionStatus.ACTIVE,
            limits_override={
                EntitlementKey.MAX_STAFF_USERS: 25,
                EntitlementKey.MAX_LABORATORIES: 20,
                EntitlementKey.MAX_ASSETS: 50,
                EntitlementKey.MAX_COMPANIES: 50,
                EntitlementKey.MAX_RESEARCH_PROJECTS: max_research_projects,
                EntitlementKey.MAX_STUDENT_PROJECTS: max_student_projects,
                EntitlementKey.MAX_INNOVATION_PROJECTS: max_innovation_projects,
            },
        )

        with tenant_context(tenant.id):
            roles = seed_tenant_default_roles(tenant_id=tenant.id).roles_by_slug
            campus = Campus.objects.create(
                tenant_id=tenant.id,
                name="Main Campus",
                code=f"MC{suffix[:4].upper()}",
                is_default=True,
            )
            dept = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=campus.id,
                name="Innovation & Robotics",
                code=f"IN{suffix[:4].upper()}",
            )

            def _mk_member(tag: str, *, role_slug: str, scope_level: str) -> Membership:
                m = Membership.objects.create(
                    tenant_id=tenant.id,
                    user=users[tag],
                    employee_code=f"{tag.upper()}-{suffix[:6]}",
                    primary_campus_id=campus.id,
                    primary_department_id=dept.id,
                    scope_level=scope_level,
                    scoped_campus_ids=(
                        [] if scope_level == ScopeLevel.TENANT else [str(campus.id)]
                    ),
                    scoped_department_ids=(
                        [str(dept.id)] if scope_level == ScopeLevel.DEPARTMENT else []
                    ),
                )
                MembershipRole.objects.create(
                    tenant_id=tenant.id,
                    membership_id=m.id,
                    role_id=roles[role_slug].id,
                )
                return cast(Membership, m)

            m_iro = _mk_member(
                "iro",
                role_slug="industry_relations_officer",
                scope_level=ScopeLevel.TENANT,
            )
            m_hod = _mk_member(
                "hod",
                role_slug="department_head",
                scope_level=ScopeLevel.DEPARTMENT,
            )
            m_fac = _mk_member(
                "fac",
                role_slug="faculty_member",
                scope_level=ScopeLevel.DEPARTMENT,
            )

            company = Company.objects.create(
                tenant_id=tenant.id,
                name=f"Robotics Sponsor {suffix}",
                status=CompanyStatus.ACTIVE,
                owner_membership_id=m_iro.id,
            )
            lab_type = LaboratoryType.objects.create(
                tenant_id=tenant.id,
                code=f"LT{suffix[:4]}",
                name="Robotics Lab",
            )
            asset_cat = AssetCategory.objects.create(
                tenant_id=tenant.id,
                code=f"AC{suffix[:4]}",
                name="Analyzers",
            )
            lab = Laboratory.objects.create(
                tenant_id=tenant.id,
                campus_id=campus.id,
                department_id=dept.id,
                laboratory_type_id=lab_type.id,
                name="Autonomous Bench",
                code=f"AB{suffix[:4]}",
                incharge_membership_id=m_hod.id,
            )
            asset = Asset.objects.create(
                tenant_id=tenant.id,
                campus_id=campus.id,
                department_id=dept.id,
                laboratory_id=lab.id,
                category_id=asset_cat.id,
                asset_code=f"SA-{suffix[:4]}",
                name="Spectrum Analyzer",
                operational_status=AssetOperationalStatus.ACTIVE,
                qr_identifier=f"QR-P72-{suffix}",
                created_by_membership_id=m_hod.id,
            )

        return {
            "tenant": tenant,
            "roles": roles,
            "campus": campus,
            "dept": dept,
            "company": company,
            "asset": asset,
            "users": users,
            "memberships": {"iro": m_iro, "hod": m_hod, "fac": m_fac},
        }

    def test_p72_stage2_innovation_quota_lifecycle_and_booking_link_pg16(self) -> None:
        """Verify split Innovation quota, exemptions, COMPLETED retention & Booking."""
        tag = generate_uuid7().hex[-8:]
        s1 = self._seed_tenant(
            suffix=f"lc1-{tag}",
            max_research_projects=0,
            max_student_projects=0,
            max_innovation_projects=1,
        )
        s2 = self._seed_tenant(
            suffix=f"lc2-{tag}",
            max_research_projects=1,
            max_student_projects=1,
            max_innovation_projects=1,
        )
        t1: Tenant = s1["tenant"]
        t2: Tenant = s2["tenant"]
        dept = s1["dept"]
        c_iro_t1 = _auth_client_for_member(
            user=s1["users"]["iro"],
            tenant_id=t1.id,
            membership=s1["memberships"]["iro"],
        )
        c_hod = _auth_client_for_member(
            user=s1["users"]["hod"],
            tenant_id=t1.id,
            membership=s1["memberships"]["hod"],
        )
        c_fac = _auth_client_for_member(
            user=s1["users"]["fac"],
            tenant_id=t1.id,
            membership=s1["memberships"]["fac"],
        )
        c_t2_hod = _auth_client_for_member(
            user=s2["users"]["hod"],
            tenant_id=t2.id,
            membership=s2["memberships"]["hod"],
        )

        # 1. Cross-type isolation: 0 research/student caps block those types
        # while max_innovation_projects=1 still succeeds
        for pt, code, extra in (
            (
                ResearchProjectType.FACULTY_RESEARCH,
                f"FAC0-{tag[:4]}",
                {"principal_investigator_id": str(s1["memberships"]["fac"].id)},
            ),
            (ResearchProjectType.STUDENT_PROJECT, f"STU0-{tag[:4]}", {}),
        ):
            r_zero = c_fac.post(
                "/api/v1/researchops/projects/",
                {
                    "project_type": pt,
                    "department_id": str(dept.id),
                    "project_code": code,
                    "title": f"Zero Cap {pt}",
                    "status": ResearchProjectStatus.PROPOSED,
                    **extra,
                },
                format="json",
            )
            assert r_zero.status_code == 403, r_zero.json()
            assert r_zero.json()["error"]["code"] == "QUOTA_EXCEEDED"

        # 2. DRAFT consumes 0 Innovation quota; PROPOSED consumes 1/1; 2nd -> 403
        r_draft = c_fac.post(
            "/api/v1/researchops/projects/",
            {
                "project_type": ResearchProjectType.INNOVATION,
                "department_id": str(dept.id),
                "project_code": f"IN-DRF-{tag[:4]}",
                "title": "Draft Zero Quota",
                "status": ResearchProjectStatus.DRAFT,
                "innovation": _innovation_block(),
            },
            format="json",
        )
        assert r_draft.status_code == 201, r_draft.json()
        rp_draft_id = r_draft.json()["id"]

        r_prop1 = c_fac.post(
            "/api/v1/researchops/projects/",
            {
                "project_type": ResearchProjectType.INNOVATION,
                "department_id": str(dept.id),
                "project_code": f"IN-PRP1-{tag[:4]}",
                "title": "Active Quota Slot",
                "status": ResearchProjectStatus.PROPOSED,
                "innovation": _innovation_block(),
            },
            format="json",
        )
        assert r_prop1.status_code == 201, r_prop1.json()
        rp1_id = r_prop1.json()["id"]

        r_over = c_fac.post(
            "/api/v1/researchops/projects/",
            {
                "project_type": ResearchProjectType.INNOVATION,
                "department_id": str(dept.id),
                "project_code": f"IN-OVR-{tag[:4]}",
                "title": "Second Non-Draft Over Cap",
                "status": ResearchProjectStatus.PROPOSED,
                "innovation": _innovation_block(),
            },
            format="json",
        )
        assert r_over.status_code == 403
        assert r_over.json()["error"]["code"] == "QUOTA_EXCEEDED"

        # 3. UNDER_REVIEW -> DRAFT frees slot so rp_draft can promote to PROPOSED
        r_rev1 = c_hod.patch(
            f"/api/v1/researchops/projects/{rp1_id}/",
            {
                "status": ResearchProjectStatus.UNDER_REVIEW,
                "expected_updated_at": r_prop1.json()["updated_at"],
            },
            format="json",
        )
        assert r_rev1.status_code == 200, r_rev1.json()
        r_rel_draft = c_hod.patch(
            f"/api/v1/researchops/projects/{rp1_id}/",
            {
                "status": ResearchProjectStatus.DRAFT,
                "remarks": "Return to draft releases quota",
                "expected_updated_at": r_rev1.json()["updated_at"],
            },
            format="json",
        )
        assert r_rel_draft.status_code == 200, r_rel_draft.json()

        # Re-promote freed rp1 through full lifecycle + LabOps Booking boundary
        # First confirm DRAFT & PROPOSED Innovation cannot bind LabOps Booking
        now = timezone.now()
        for bad_rp_id in (rp1_id, rp_draft_id):
            r_bk_bad = c_fac.post(
                "/api/v1/labops/bookings/",
                {
                    "resource_type": BookingResourceType.ASSET,
                    "asset_id": str(s1["asset"].id),
                    "research_project_id": bad_rp_id,
                    "starts_at": (now + timedelta(hours=2)).isoformat(),
                    "ends_at": (now + timedelta(hours=4)).isoformat(),
                    "purpose": "Blocked on DRAFT Innovation",
                },
                format="json",
            )
            assert r_bk_bad.status_code == 400

        cur = r_rel_draft.json()
        booking_hours = {
            ResearchProjectStatus.APPROVED: 5,
            ResearchProjectStatus.IN_PROGRESS: 7,
            ResearchProjectStatus.ON_HOLD: 9,
        }
        for next_st in (
            ResearchProjectStatus.PROPOSED,
            ResearchProjectStatus.UNDER_REVIEW,
            ResearchProjectStatus.APPROVED,
            ResearchProjectStatus.IN_PROGRESS,
            ResearchProjectStatus.ON_HOLD,
            ResearchProjectStatus.COMPLETED,
        ):
            r_step = c_hod.patch(
                f"/api/v1/researchops/projects/{rp1_id}/",
                {
                    "status": next_st,
                    "expected_updated_at": cur["updated_at"],
                    **(
                        {
                            "outcome_summary": "Prototype validated and closed.",
                            "actual_end_date": timezone.localdate().isoformat(),
                        }
                        if next_st == ResearchProjectStatus.COMPLETED
                        else {}
                    ),
                },
                format="json",
            )
            assert r_step.status_code == 200, r_step.json()
            cur = r_step.json()
            if next_st in (
                ResearchProjectStatus.PROPOSED,
                ResearchProjectStatus.UNDER_REVIEW,
                ResearchProjectStatus.COMPLETED,
            ):
                r_bk_bad_st = c_fac.post(
                    "/api/v1/labops/bookings/",
                    {
                        "resource_type": BookingResourceType.ASSET,
                        "asset_id": str(s1["asset"].id),
                        "research_project_id": rp1_id,
                        "starts_at": (now + timedelta(hours=2)).isoformat(),
                        "ends_at": (now + timedelta(hours=4)).isoformat(),
                        "purpose": f"Blocked on {next_st} Innovation",
                    },
                    format="json",
                )
                assert r_bk_bad_st.status_code == 400
            elif next_st in booking_hours:
                h = booking_hours[next_st]
                r_bk_ok = c_fac.post(
                    "/api/v1/labops/bookings/",
                    {
                        "resource_type": BookingResourceType.ASSET,
                        "asset_id": str(s1["asset"].id),
                        "research_project_id": rp1_id,
                        "starts_at": (now + timedelta(hours=h)).isoformat(),
                        "ends_at": (now + timedelta(hours=h + 1)).isoformat(),
                        "purpose": f"Innovation bench {next_st}",
                    },
                    format="json",
                )
                assert r_bk_ok.status_code == 201, r_bk_ok.json()

        # 4. COMPLETED retains Innovation quota (G4-Q2) -> rp_draft promotion blocked
        r_comp_block = c_hod.patch(
            f"/api/v1/researchops/projects/{rp_draft_id}/",
            {
                "status": ResearchProjectStatus.PROPOSED,
                "expected_updated_at": r_draft.json()["updated_at"],
            },
            format="json",
        )
        assert r_comp_block.status_code == 403
        assert r_comp_block.json()["error"]["code"] == "QUOTA_EXCEEDED"

        # Verify REJECTED & CANCELLED release Innovation slots on PG16:
        # bump limit=2 (1 used by COMPLETED rp1), then REJECT & CANCEL a reused slot
        with (
            platform_admin_db_context(),
            transaction.atomic(using="platform_admin"),
        ):
            SubscriptionEntitlement.objects.for_tenant(t1.id).filter(
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS
            ).update(limit_value=2)
        cache.clear()
        cur_drf = r_draft.json()
        for st in (
            ResearchProjectStatus.PROPOSED,
            ResearchProjectStatus.UNDER_REVIEW,
            ResearchProjectStatus.REJECTED,
        ):
            r_rel_rej = c_hod.patch(
                f"/api/v1/researchops/projects/{rp_draft_id}/",
                {
                    "status": st,
                    "remarks": f"Transition {st}",
                    "expected_updated_at": cur_drf["updated_at"],
                },
                format="json",
            )
            assert r_rel_rej.status_code == 200, r_rel_rej.json()
            cur_drf = r_rel_rej.json()

        r_reused = c_fac.post(
            "/api/v1/researchops/projects/",
            {
                "project_type": ResearchProjectType.INNOVATION,
                "department_id": str(dept.id),
                "project_code": f"IN-REJ-REL-{tag[:3]}",
                "title": "Reuses Released Rejected Slot",
                "status": ResearchProjectStatus.PROPOSED,
                "innovation": _innovation_block(),
            },
            format="json",
        )
        assert r_reused.status_code == 201, r_reused.json()
        cur_reused = r_reused.json()
        for st in (
            ResearchProjectStatus.APPROVED,
            ResearchProjectStatus.IN_PROGRESS,
            ResearchProjectStatus.CANCELLED,
        ):
            r_rel_can = c_hod.patch(
                f"/api/v1/researchops/projects/{cur_reused['id']}/",
                {
                    "status": st,
                    "remarks": f"Transition {st}",
                    "expected_updated_at": cur_reused["updated_at"],
                },
                format="json",
            )
            assert r_rel_can.status_code == 200, r_rel_can.json()
            cur_reused = r_rel_can.json()

        r_after_cancel = c_fac.post(
            "/api/v1/researchops/projects/",
            {
                "project_type": ResearchProjectType.INNOVATION,
                "department_id": str(dept.id),
                "project_code": f"IN-CAN-REL-{tag[:3]}",
                "title": "Reuses Released Cancelled Slot",
                "status": ResearchProjectStatus.PROPOSED,
                "innovation": _innovation_block(),
            },
            format="json",
        )
        assert r_after_cancel.status_code == 201, r_after_cancel.json()

        # 5. FORCE RLS isolation: Tenant B sees 0 Tenant A projects & 404 by ID
        r_t2_list = c_t2_hod.get("/api/v1/researchops/projects/")
        assert r_t2_list.status_code == 200
        assert r_t2_list.json()["count"] == 0
        assert (
            c_t2_hod.get(f"/api/v1/researchops/projects/{rp1_id}/").status_code == 404
        )

        # 6. Missing MAX_INNOVATION_PROJECTS row -> 403 QUOTA_EXCEEDED
        # (Use non-active explicit provisioning + status promotion instead of DELETE
        # because subscription_entitlements intentionally revokes DELETE privileges.)
        with platform_admin_db_context():
            t_missing = Tenant.objects.create(
                name=f"P72 Missing Ent Inst {tag}",
                slug=f"p72s2-miss-{tag}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name=f"P72 Missing Ent Trust {tag}",
                billing_email=f"billing-miss-{tag}@labops.internal",
                timezone="Asia/Kolkata",
                status=TenantStatus.ACTIVE,
            )
            u_missing = User.objects.create_user(
                email=f"hod-miss-{tag}@labops.internal",
                password="StrongPassword!123",
                full_name=f"P72 HOD Missing {tag}",
                status=UserStatus.ACTIVE,
            )
            self._cleanup_tenants.append(t_missing.id)
            self._cleanup_users.append(u_missing.id)
            incomplete_plan = SubscriptionPlan.objects.create(
                code=f"INCOMP_S2_{tag.upper()}",
                name="Incomplete Explicit Commercial Plan",
                billing_interval=BillingInterval.ANNUAL,
                base_price_paise=75_000,
                default_limits={
                    EntitlementKey.MAX_CAMPUSES: 3,
                    EntitlementKey.MAX_STAFF_USERS: 25,
                    EntitlementKey.MAX_RESEARCH_PROJECTS: 5,
                    EntitlementKey.MAX_STUDENT_PROJECTS: 5,
                },
                includes_all_modules=True,
                is_active=True,
            )
        sub_missing, ents_missing = provision_subscription_for_tenant(
            tenant_id=t_missing.id,
            initial_status=SubscriptionStatus.EXPIRED_RESTRICTED,
            plan_id=incomplete_plan.id,
            allow_plan_bootstrap=False,
        )
        assert not any(
            e.entitlement_key == EntitlementKey.MAX_INNOVATION_PROJECTS
            for e in ents_missing
        )
        with (
            platform_admin_db_context(),
            transaction.atomic(using="platform_admin"),
        ):
            Subscription.objects.filter(id=sub_missing.id).update(
                status=SubscriptionStatus.ACTIVE,
                starts_at=timezone.now() - timedelta(days=1),
                expires_at=timezone.now() + timedelta(days=364),
            )
        invalidate_subscription_cache(t_missing.id)
        cache.clear()
        with tenant_context(t_missing.id):
            roles_miss = seed_tenant_default_roles(tenant_id=t_missing.id).roles_by_slug
            c_miss = Campus.objects.create(
                tenant_id=t_missing.id,
                name="Miss Campus",
                code=f"CM{tag[:4].upper()}",
                is_default=True,
            )
            d_miss = Department.objects.create(
                tenant_id=t_missing.id,
                campus_id=c_miss.id,
                name="Miss Dept",
                code=f"DM{tag[:4].upper()}",
            )
            m_miss_hod = Membership.objects.create(
                tenant_id=t_missing.id,
                user=u_missing,
                employee_code=f"HODMS-{tag[:4]}",
                primary_campus_id=c_miss.id,
                primary_department_id=d_miss.id,
                scope_level=ScopeLevel.DEPARTMENT,
                scoped_campus_ids=[str(c_miss.id)],
                scoped_department_ids=[str(d_miss.id)],
            )
            MembershipRole.objects.create(
                tenant_id=t_missing.id,
                membership_id=m_miss_hod.id,
                role_id=roles_miss["department_head"].id,
            )
        c_miss_hod = _auth_client_for_member(
            user=u_missing, tenant_id=t_missing.id, membership=m_miss_hod
        )
        r_missing_ent = c_miss_hod.post(
            "/api/v1/researchops/projects/",
            {
                "project_type": ResearchProjectType.INNOVATION,
                "department_id": str(d_miss.id),
                "project_code": f"IN-MISS-{tag[:4]}",
                "title": "Missing Innovation Entitlement",
                "status": ResearchProjectStatus.PROPOSED,
                "innovation": _innovation_block(),
            },
            format="json",
        )
        assert r_missing_ent.status_code == 403
        assert r_missing_ent.json()["error"]["code"] == "QUOTA_EXCEEDED"

        # 7. GOV-024 remains fail-closed (403 GOVERNANCE_POLICY_PENDING)
        r_gov24 = c_iro_t1.post(
            "/api/v1/industryops/internship-applications/",
            {
                "opportunity_id": str(generate_uuid7()),
                "student_profile_id": str(generate_uuid7()),
            },
            format="json",
        )
        assert r_gov24.status_code == 403
        assert r_gov24.json()["error"]["code"] == "GOVERNANCE_POLICY_PENDING"

    def test_p72_stage2_sponsored_inline_and_concurrent_quota_races_pg16(self) -> None:
        """Verify sponsored inline boundaries + PG16Barrier(2) quota races."""
        tag = generate_uuid7().hex[-8:]
        seed = self._seed_tenant(
            suffix=f"rc-{tag}",
            max_research_projects=5,
            max_student_projects=5,
            max_innovation_projects=1,
        )
        t: Tenant = seed["tenant"]
        dept: Department = seed["dept"]
        comp: Company = seed["company"]
        m_iro: Membership = seed["memberships"]["iro"]
        c_iro = _auth_client_for_member(
            user=seed["users"]["iro"], tenant_id=t.id, membership=m_iro
        )

        # 1. Sponsored inline INNOVATION DRAFT succeeds (201) without taking quota
        r_sp_drf = c_iro.post(
            "/api/v1/industryops/sponsored-projects/",
            {
                "company_id": str(comp.id),
                "campus_id": str(dept.campus_id),
                "department_id": str(dept.id),
                "title": f"Inline Draft Grant {tag}",
                "sponsorship_amount_paise": 400_000,
                "create_research_project": {
                    "department_id": str(dept.id),
                    "project_code": f"SP-DRF-{tag[:4]}",
                    "title": "Sponsored Innovation Draft",
                    "project_type": ResearchProjectType.INNOVATION,
                    "initial_status": ResearchProjectStatus.DRAFT,
                    "innovation": _innovation_block(),
                },
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"sp-inn-drf-{tag}",
        )
        assert r_sp_drf.status_code == 201, r_sp_drf.json()
        drf_rp_id = r_sp_drf.json()["research_project_id"]

        # IRO without researchops.projects.approve cannot approve via ResearchOps
        r_iro_rp = c_iro.patch(
            f"/api/v1/researchops/projects/{drf_rp_id}/",
            {"status": ResearchProjectStatus.APPROVED},
            format="json",
        )
        assert r_iro_rp.status_code == 403

        # Grant IRO approve temporarily to prove ALL 7 disallowed inline statuses still
        # return 400 ValidationDomainError (no bypass via Sponsorship)
        with tenant_context(t.id):
            perm_approve = Permission.objects.filter(
                code="researchops.projects.approve"
            ).first()
            assert perm_approve is not None
            RolePermission.objects.get_or_create(
                tenant_id=t.id,
                role_id=seed["roles"]["industry_relations_officer"].id,
                permission_id=perm_approve.id,
            )
        cache.clear()
        for bad_st in (
            ResearchProjectStatus.UNDER_REVIEW,
            ResearchProjectStatus.APPROVED,
            ResearchProjectStatus.IN_PROGRESS,
            ResearchProjectStatus.ON_HOLD,
            ResearchProjectStatus.COMPLETED,
            ResearchProjectStatus.CANCELLED,
            ResearchProjectStatus.REJECTED,
        ):
            r_bad_st = c_iro.post(
                "/api/v1/industryops/sponsored-projects/",
                {
                    "company_id": str(comp.id),
                    "campus_id": str(dept.campus_id),
                    "department_id": str(dept.id),
                    "title": f"Bypass Check {bad_st}",
                    "sponsorship_amount_paise": 300_000,
                    "create_research_project": {
                        "department_id": str(dept.id),
                        "project_code": f"SP-BAD-{bad_st[:3]}-{tag[:3]}",
                        "title": f"Bad {bad_st}",
                        "project_type": ResearchProjectType.INNOVATION,
                        "initial_status": bad_st,
                        "innovation": _innovation_block(),
                    },
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY=f"sp-bad-{bad_st}-{tag}",
            )
            assert r_bad_st.status_code == 400

        # 2. Race A: Concurrent ResearchOps direct PROPOSED INNOVATION for limit=1
        connections.close_all()
        barrier_a = threading.Barrier(2, timeout=15)

        def _race_direct(idx: int) -> tuple[int, str | None]:
            cli = _auth_client_for_member(
                user=seed["users"]["fac"],
                tenant_id=t.id,
                membership=seed["memberships"]["fac"],
            )
            try:
                barrier_a.wait()
                resp = cli.post(
                    "/api/v1/researchops/projects/",
                    {
                        "project_type": ResearchProjectType.INNOVATION,
                        "department_id": str(dept.id),
                        "project_code": f"RACE-DIR-{idx}-{tag[:3]}",
                        "title": f"Concurrent Direct Innovation {idx}",
                        "status": ResearchProjectStatus.PROPOSED,
                        "innovation": _innovation_block(),
                    },
                    format="json",
                )
                err_code = (
                    resp.json().get("error", {}).get("code")
                    if resp.status_code != 201
                    else None
                )
                return int(resp.status_code), err_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            res_a = sorted(pool.map(_race_direct, [1, 2]), key=lambda x: x[0])
        assert [st for st, _ in res_a] == [201, 403]
        assert res_a[1][1] == "QUOTA_EXCEEDED"
        with tenant_context(t.id):
            assert (
                ResearchProject.objects.for_tenant(t.id)
                .filter(
                    project_type=ResearchProjectType.INNOVATION,
                    status=ResearchProjectStatus.PROPOSED,
                )
                .count()
                == 1
            )

        # 3. Race B: Bump limit=2 (1 slot left) -> concurrent Sponsored inline PROPOSED
        with (
            platform_admin_db_context(),
            transaction.atomic(using="platform_admin"),
        ):
            SubscriptionEntitlement.objects.for_tenant(t.id).filter(
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS
            ).update(limit_value=2)
        cache.clear()
        connections.close_all()
        barrier_b = threading.Barrier(2, timeout=15)

        def _sp_payload(idx: int) -> dict[str, Any]:
            return {
                "company_id": str(comp.id),
                "campus_id": str(dept.campus_id),
                "department_id": str(dept.id),
                "title": f"Concurrent Sponsored Innovation {idx} {tag}",
                "sponsorship_amount_paise": 650_000,
                "status": SponsoredProjectStatus.PROPOSED,
                "create_research_project": {
                    "department_id": str(dept.id),
                    "project_code": f"RACE-SP-{idx}-{tag[:3]}",
                    "title": f"Sponsored Concurrent Inn {idx}",
                    "project_type": ResearchProjectType.INNOVATION,
                    "initial_status": ResearchProjectStatus.PROPOSED,
                    "innovation": _innovation_block(),
                },
            }

        def _race_sponsored(idx: int) -> tuple[int, str | None, str]:
            cli = _auth_client_for_member(
                user=seed["users"]["iro"], tenant_id=t.id, membership=m_iro
            )
            ikey = f"race-sp-inn-{idx}-{tag}"
            try:
                barrier_b.wait()
                resp = cli.post(
                    "/api/v1/industryops/sponsored-projects/",
                    _sp_payload(idx),
                    format="json",
                    HTTP_IDEMPOTENCY_KEY=ikey,
                )
                err_code = (
                    resp.json().get("error", {}).get("code")
                    if resp.status_code != 201
                    else None
                )
                return int(resp.status_code), err_code, ikey
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            res_b = sorted(pool.map(_race_sponsored, [1, 2]), key=lambda x: x[0])
        assert [st for st, _, _ in res_b] == [201, 403]
        loser_idx = 1 if res_b[1][2].startswith("race-sp-inn-1-") else 2
        loser_key = res_b[1][2]
        assert res_b[1][1] == "QUOTA_EXCEEDED"
        with tenant_context(t.id):
            assert SponsoredProject.objects.for_tenant(t.id).count() == 2
            assert (
                IdempotencyRecord.objects.for_tenant(t.id)
                .filter(idempotency_key=loser_key)
                .count()
                == 0
            )

        # Bump limit=3 -> loser can safely retry with the exact same Idempotency-Key
        with (
            platform_admin_db_context(),
            transaction.atomic(using="platform_admin"),
        ):
            SubscriptionEntitlement.objects.for_tenant(t.id).filter(
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS
            ).update(limit_value=3)
        cache.clear()
        r_retry = c_iro.post(
            "/api/v1/industryops/sponsored-projects/",
            _sp_payload(loser_idx),
            format="json",
            HTTP_IDEMPOTENCY_KEY=loser_key,
        )
        assert r_retry.status_code == 201, r_retry.json()
        with tenant_context(t.id):
            assert SponsoredProject.objects.for_tenant(t.id).count() == 3
