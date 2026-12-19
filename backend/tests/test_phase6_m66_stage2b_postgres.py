"""Real PostgreSQL 16 integration, RLS, constraints, RBAC & race tests for Stage 2B."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any, cast

import pytest
from django.core import mail
from django.db import IntegrityError, connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.audit.models import AuditLog
from apps.billing.models import IdempotencyRecord
from apps.core.tenancy import TenantContextMissingError, tenant_context
from apps.industryops.enums import (
    CollaborationOutcomeType,
    CompanyStatus,
    MouStatus,
    SponsoredProjectStatus,
)
from apps.industryops.models import (
    CollaborationOutcome,
    Company,
    MouAgreement,
    SponsoredProject,
    StudentInternship,
)
from apps.notifications.models import Notification
from apps.notifications.services import handle_outbox_event_for_notifications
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
from apps.outbox.models import OutboxEvent
from apps.permissions.auth_services import _create_session_for_user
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
    PatentStatus,
    PublicationType,
    ResearchProjectStatus,
    ResearchProjectType,
    VerificationStatus,
)
from apps.researchops.models import Patent, Publication, ResearchProject
from apps.subscriptions.models import EntitlementKey, SubscriptionStatus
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
            user_agent="pytest-m66-stage2b-pg16",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


@pytest.mark.postgres_rls
class TestPhase6M66Stage2BPostgresIntegration(TransactionTestCase):
    """Real PG16 integration for M6.6 Stage 2B CollaborationOutcome APIs & isolation."""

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

    def _seed_tenant(self, *, suffix: str) -> dict[str, Any]:
        with platform_admin_db_context():
            tenant = Tenant.objects.create(
                name=f"M66 S2B Inst {suffix}",
                slug=f"m66s2b-{suffix}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name=f"M66 S2B Trust {suffix}",
                billing_email=f"billing-s2b-{suffix}@labops.internal",
                timezone="Asia/Kolkata",
                status=TenantStatus.ACTIVE,
            )
            users: dict[str, User] = {}
            for tag in (
                "iro",
                "placement",
                "dept_head",
                "res_coord",
                "res_dir",
                "auditor",
                "faculty",
                "camp_mgr",
                "own_mgr",
                "deny_mgr",
            ):
                u = User.objects.create_user(
                    email=f"{tag}-{suffix}@labops.internal",
                    password="StrongPassword!123",
                    full_name=f"{tag.upper()} {suffix}",
                    status=UserStatus.ACTIVE,
                )
                users[tag] = u
                self._cleanup_users.append(u.id)
        self._cleanup_tenants.append(tenant.id)

        provision_subscription_for_tenant(
            tenant_id=tenant.id,
            initial_status=SubscriptionStatus.ACTIVE,
            limits_override={
                EntitlementKey.MAX_COMPANIES: 50,
                EntitlementKey.MAX_RESEARCH_PROJECTS: 20,
                EntitlementKey.MAX_STUDENT_PROJECTS: 20,
            },
        )

        with tenant_context(tenant.id):
            roles = seed_tenant_default_roles(tenant_id=tenant.id).roles_by_slug
            c_a = Campus.objects.create(
                tenant_id=tenant.id, name="Campus A", code=f"CA{suffix[:4].upper()}"
            )
            c_b = Campus.objects.create(
                tenant_id=tenant.id, name="Campus B", code=f"CB{suffix[:4].upper()}"
            )
            d_a = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=c_a.id,
                name="Computer Science",
                code=f"CS{suffix[:3].upper()}",
            )
            d_a2 = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=c_a.id,
                name="Mechanical",
                code=f"ME{suffix[:3].upper()}",
            )
            d_b = Department.objects.create(
                tenant_id=tenant.id,
                campus_id=c_b.id,
                name="Electronics",
                code=f"EC{suffix[:3].upper()}",
            )

            out_role = Role.objects.create(
                tenant_id=tenant.id,
                name=f"Outcome Custom {suffix[:5]}",
                slug=f"out_custom_{suffix[:5]}",
                default_scope=ScopeLevel.CAMPUS,
            )
            RolePermission.objects.create(
                tenant_id=tenant.id,
                role_id=out_role.id,
                permission=Permission.objects.get(code="industryops.outcomes.manage"),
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
                    tenant_id=tenant.id,
                    user=users[tag],
                    employee_code=f"{tag.upper()}-{suffix[:6]}",
                    primary_campus_id=cid,
                    primary_department_id=did,
                    scope_level=scope_level,
                    scoped_campus_ids=[str(cid)] if cid else [],
                    scoped_department_ids=[str(did)] if did else [],
                )
                MembershipRole.objects.create(
                    tenant_id=tenant.id,
                    membership_id=m.id,
                    role_id=role_obj.id,
                )
                return cast(Membership, m)

            m_iro = _mk_mem(
                "iro",
                scope_level=ScopeLevel.TENANT,
                role_obj=roles["industry_relations_officer"],
            )
            m_placement = _mk_mem(
                "placement",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=roles["placement_officer"],
                cid=c_a.id,
                did=d_a.id,
            )
            m_dept_head = _mk_mem(
                "dept_head",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=roles["department_head"],
                cid=c_a.id,
                did=d_a.id,
            )
            m_res_coord = _mk_mem(
                "res_coord",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=roles["research_coordinator"],
                cid=c_a.id,
                did=d_a.id,
            )
            m_res_dir = _mk_mem(
                "res_dir",
                scope_level=ScopeLevel.TENANT,
                role_obj=roles["research_director"],
            )
            m_auditor = _mk_mem(
                "auditor",
                scope_level=ScopeLevel.TENANT,
                role_obj=roles["auditor"],
            )
            m_faculty = _mk_mem(
                "faculty",
                scope_level=ScopeLevel.DEPARTMENT,
                role_obj=roles["faculty_member"],
                cid=c_a.id,
                did=d_a.id,
            )
            m_camp_mgr = _mk_mem(
                "camp_mgr",
                scope_level=ScopeLevel.CAMPUS,
                role_obj=out_role,
                cid=c_a.id,
            )
            m_own_mgr = _mk_mem(
                "own_mgr",
                scope_level=ScopeLevel.OWNED_ONLY,
                role_obj=out_role,
                cid=c_a.id,
                did=d_a.id,
            )
            m_deny_mgr = _mk_mem(
                "deny_mgr",
                scope_level=ScopeLevel.TENANT,
                role_obj=roles["industry_relations_officer"],
            )
            MembershipPermission.objects.create(
                tenant_id=tenant.id,
                membership_id=m_deny_mgr.id,
                permission=Permission.objects.get(code="industryops.outcomes.manage"),
                effect=PermissionOverrideEffect.DENY,
            )

            comp_active = Company.objects.create(
                tenant_id=tenant.id,
                name=f"VoltEdge Mobility {suffix}",
                status=CompanyStatus.ACTIVE,
                city="Bengaluru",
                owner_membership_id=m_iro.id,
            )
            comp_other = Company.objects.create(
                tenant_id=tenant.id,
                name=f"Astra Optics {suffix}",
                status=CompanyStatus.ACTIVE,
                city="Hyderabad",
                owner_membership_id=m_iro.id,
            )
            comp_inactive = Company.objects.create(
                tenant_id=tenant.id,
                name=f"Dormant Corp {suffix}",
                status=CompanyStatus.INACTIVE,
                owner_membership_id=m_iro.id,
            )

            mou_ca = MouAgreement.objects.create(
                tenant_id=tenant.id,
                company_id=comp_active.id,
                campus_id=c_a.id,
                department_id=None,
                reference_number=f"MOU-S2B-CA-{suffix}",
                title="Campus A Master Collaboration",
                start_date=date(2025, 1, 1),
                end_date=date(2028, 12, 31),
                status=MouStatus.ACTIVE,
                created_by_membership_id=m_iro.id,
            )
            mou_cb = MouAgreement.objects.create(
                tenant_id=tenant.id,
                company_id=comp_active.id,
                campus_id=c_b.id,
                department_id=None,
                reference_number=f"MOU-S2B-CB-{suffix}",
                title="Campus B Collaboration",
                start_date=date(2025, 1, 1),
                end_date=date(2028, 12, 31),
                status=MouStatus.ACTIVE,
                created_by_membership_id=m_iro.id,
            )
            mou_exp = MouAgreement.objects.create(
                tenant_id=tenant.id,
                company_id=comp_active.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                reference_number=f"MOU-S2B-EXP-{suffix}",
                title="2024 Ended MoU",
                start_date=date(2024, 1, 1),
                end_date=date(2024, 12, 31),
                status=MouStatus.EXPIRED,
                created_by_membership_id=m_iro.id,
            )
            mou_draft = MouAgreement.objects.create(
                tenant_id=tenant.id,
                company_id=comp_active.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                reference_number=f"MOU-S2B-DRF-{suffix}",
                title="Unsigned Draft MoU",
                start_date=date(2026, 1, 1),
                status=MouStatus.DRAFT,
                created_by_membership_id=m_iro.id,
            )

            rp_da = ResearchProject.objects.create(
                tenant_id=tenant.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                project_code=f"RP-DA-{suffix[:4]}",
                title="Edge AI Accelerators",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                status=ResearchProjectStatus.APPROVED,
                created_by_membership_id=m_iro.id,
            )
            rp_da2 = ResearchProject.objects.create(
                tenant_id=tenant.id,
                campus_id=c_a.id,
                department_id=d_a2.id,
                project_code=f"RP-ME-{suffix[:4]}",
                title="Thermal Cooling Project",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                status=ResearchProjectStatus.APPROVED,
                created_by_membership_id=m_iro.id,
            )
            rp_cancel = ResearchProject.objects.create(
                tenant_id=tenant.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                project_code=f"RP-CX-{suffix[:4]}",
                title="Cancelled Study",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                status=ResearchProjectStatus.CANCELLED,
                created_by_membership_id=m_iro.id,
            )

            pub_ver = Publication.objects.create(
                tenant_id=tenant.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                research_project_id=rp_da.id,
                title=f"Joint Tensor Paper {suffix}",
                publication_type=PublicationType.JOURNAL,
                venue_name="IEEE TCAD",
                doi=f"10.1109/TCAD.{suffix[:6]}",
                publication_year=2026,
                verification_status=VerificationStatus.VERIFIED,
                created_by_membership_id=m_iro.id,
            )
            pub_sub = Publication.objects.create(
                tenant_id=tenant.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                research_project_id=rp_da.id,
                title=f"Pending Review Paper {suffix}",
                publication_type=PublicationType.CONFERENCE,
                venue_name="DAC",
                doi=f"10.1145/DAC.{suffix[:6]}",
                publication_year=2026,
                verification_status=VerificationStatus.SUBMITTED,
                created_by_membership_id=m_iro.id,
            )
            pat_ver = Patent.objects.create(
                tenant_id=tenant.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                research_project_id=rp_da.id,
                title=f"Resonant Clamp Patent {suffix}",
                application_number=f"IN2026-{suffix[:6]}",
                jurisdiction="IN",
                filing_date=date(2026, 3, 1),
                status=PatentStatus.FILED,
                verification_status=VerificationStatus.VERIFIED,
                lead_inventor_membership_id=m_iro.id,
                created_by_membership_id=m_iro.id,
            )
            pat_sub = Patent.objects.create(
                tenant_id=tenant.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                research_project_id=rp_da.id,
                title=f"Draft Patent {suffix}",
                application_number=f"IN2026-UNV-{suffix[:6]}",
                jurisdiction="IN",
                filing_date=date(2026, 3, 2),
                status=PatentStatus.FILED,
                verification_status=VerificationStatus.SUBMITTED,
                lead_inventor_membership_id=m_iro.id,
                created_by_membership_id=m_iro.id,
            )

            sp_da = SponsoredProject.objects.create(
                tenant_id=tenant.id,
                company_id=comp_active.id,
                mou_id=mou_ca.id,
                research_project_id=rp_da.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                title=f"VoltEdge Silicon Lab {suffix}",
                sponsorship_amount_paise=1_250_000,
                status=SponsoredProjectStatus.ACTIVE,
                managed_by_membership_id=m_iro.id,
            )
            sp_can = SponsoredProject.objects.create(
                tenant_id=tenant.id,
                company_id=comp_active.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                title=f"Cancelled Sponsor Grant {suffix}",
                sponsorship_amount_paise=500_000,
                status=SponsoredProjectStatus.CANCELLED,
                managed_by_membership_id=m_iro.id,
            )

        return {
            "tenant": tenant,
            "users": users,
            "campuses": (c_a, c_b),
            "depts": (d_a, d_a2, d_b),
            "memberships": {
                "iro": m_iro,
                "placement": m_placement,
                "dept_head": m_dept_head,
                "res_coord": m_res_coord,
                "res_dir": m_res_dir,
                "auditor": m_auditor,
                "faculty": m_faculty,
                "camp_mgr": m_camp_mgr,
                "own_mgr": m_own_mgr,
                "deny_mgr": m_deny_mgr,
            },
            "companies": {
                "active": comp_active,
                "other": comp_other,
                "inactive": comp_inactive,
            },
            "mous": {
                "ca": mou_ca,
                "cb": mou_cb,
                "exp": mou_exp,
                "draft": mou_draft,
            },
            "rps": {"da": rp_da, "da2": rp_da2, "cancel": rp_cancel},
            "pubs": {"ver": pub_ver, "sub": pub_sub},
            "pats": {"ver": pat_ver, "sub": pat_sub},
            "sps": {"da": sp_da, "cancel": sp_can},
        }

    def test_m66_stage2b_schema_constraints_rls_and_composite_fk_restrict_on_pg16(
        self,
    ) -> None:
        """Verify 0006 check constraint, FORCE RLS, and composite RESTRICT FKs."""
        s1 = self._seed_tenant(suffix=uuid.uuid4().hex[:8])
        s2 = self._seed_tenant(suffix=uuid.uuid4().hex[:8])
        t1, t2 = s1["tenant"], s2["tenant"]
        c_a, c_b = s1["campuses"]
        d_a, _d_a2, _d_b = s1["depts"]
        c_t2 = s2["campuses"][0]
        comp1 = s1["companies"]["active"]
        iro1 = s1["memberships"]["iro"]

        with connections["default"].cursor() as cur:
            cur.execute(
                "SELECT 1 FROM django_migrations "
                "WHERE app = 'industryops' "
                "AND name = '0006_collaboration_outcome_org_scope';"
            )
            assert cur.fetchone() is not None

            cur.execute(
                "SELECT conname, contype, confdeltype "
                "FROM pg_constraint "
                "WHERE conrelid = 'collaboration_outcomes'::regclass;"
            )
            cons = {name: (ct, cdel) for name, ct, cdel in cur.fetchall()}
            assert cons["chk_outcomes_dept_requires_campus"][0] == "c"
            for fk_name in (
                "fk_outcomes_campus",
                "fk_outcomes_department",
                "fk_outcomes_campus_department",
            ):
                assert cons[fk_name] == ("f", "r")  # 'f' FK, 'r' RESTRICT

            cur.execute(
                "SELECT relrowsecurity, relforcerowsecurity "
                "FROM pg_class WHERE relname = 'collaboration_outcomes';"
            )
            rls_enabled, rls_forced = cur.fetchone()
            assert bool(rls_enabled) is True
            assert bool(rls_forced) is True

            cur.execute(
                "SELECT indexname FROM pg_indexes "
                "WHERE tablename = 'collaboration_outcomes' "
                "AND indexname = 'idx_outcomes_org_scope';"
            )
            assert cur.fetchone() is not None

            # Confirm zero leaked _tmp_m66_* backfill policies exist
            cur.execute(
                "SELECT policyname FROM pg_policies "
                "WHERE policyname LIKE '\\_tmp\\_m66\\_%' ESCAPE '\\';"
            )
            assert cur.fetchall() == []

        with tenant_context(t1.id):
            valid_out = CollaborationOutcome.objects.create(
                tenant_id=t1.id,
                company_id=comp1.id,
                campus_id=c_a.id,
                department_id=d_a.id,
                outcome_type=CollaborationOutcomeType.PROTOTYPE_DELIVERED,
                title="PG16 Hardware Bench",
                achieved_date=date(2026, 12, 10),
                recorded_by_membership_id=iro1.id,
            )

            # chk_outcomes_dept_requires_campus
            with pytest.raises(IntegrityError), transaction.atomic():
                CollaborationOutcome.objects.create(
                    tenant_id=t1.id,
                    company_id=comp1.id,
                    campus_id=None,
                    department_id=d_a.id,
                    outcome_type=CollaborationOutcomeType.OTHER,
                    title="Orphan dept",
                    achieved_date=date(2026, 12, 10),
                    recorded_by_membership_id=iro1.id,
                )

            # fk_outcomes_campus_department (campus_b + dept_a under campus_a)
            with pytest.raises(IntegrityError), transaction.atomic():
                CollaborationOutcome.objects.create(
                    tenant_id=t1.id,
                    company_id=comp1.id,
                    campus_id=c_b.id,
                    department_id=d_a.id,
                    outcome_type=CollaborationOutcomeType.OTHER,
                    title="Cross campus dept",
                    achieved_date=date(2026, 12, 10),
                    recorded_by_membership_id=iro1.id,
                )

            # Cross-tenant campus reference rejected by composite fk_outcomes_campus
            with pytest.raises(IntegrityError), transaction.atomic():
                CollaborationOutcome.objects.create(
                    tenant_id=t1.id,
                    company_id=comp1.id,
                    campus_id=c_t2.id,
                    department_id=None,
                    outcome_type=CollaborationOutcomeType.OTHER,
                    title="Cross tenant campus",
                    achieved_date=date(2026, 12, 10),
                    recorded_by_membership_id=iro1.id,
                )

            # ON DELETE RESTRICT blocks deleting referenced Department or Campus
            with pytest.raises(IntegrityError), transaction.atomic():
                Department.objects.filter(id=d_a.id).delete()
            with pytest.raises(IntegrityError), transaction.atomic():
                Campus.objects.filter(id=c_a.id).delete()

        # TenantContextMissingError without context + PG16 RLS isolation under t2
        with pytest.raises(TenantContextMissingError):
            list(CollaborationOutcome.objects.filter(id=valid_out.id))

        with tenant_context(t2.id):
            assert CollaborationOutcome.objects.filter(id=valid_out.id).count() == 0
            with connections["default"].cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) FROM collaboration_outcomes WHERE id = %s;",
                    [str(valid_out.id)],
                )
                assert cur.fetchone()[0] == 0

    def test_m66_stage2b_api_rbac_scope_b2c1_lifecycle_and_outbox_e2e(self) -> None:
        """Exercise Stage 2B API E2E on PG16: RBAC, scope, B2-C1, audit & outbox."""
        s1 = self._seed_tenant(suffix=uuid.uuid4().hex[:8])
        s2 = self._seed_tenant(suffix=uuid.uuid4().hex[:8])
        t1, t2 = s1["tenant"], s2["tenant"]
        c_a, c_b = s1["campuses"]
        d_a, _d_a2, _d_b = s1["depts"]
        mems = s1["memberships"]
        users = s1["users"]
        comps = s1["companies"]
        mous = s1["mous"]
        rps = s1["rps"]
        pubs = s1["pubs"]
        pats = s1["pats"]
        sps = s1["sps"]

        iro_client = _auth_client_for_member(
            user=users["iro"], tenant_id=t1.id, membership=mems["iro"]
        )
        place_client = _auth_client_for_member(
            user=users["placement"], tenant_id=t1.id, membership=mems["placement"]
        )
        dept_head_client = _auth_client_for_member(
            user=users["dept_head"], tenant_id=t1.id, membership=mems["dept_head"]
        )
        res_coord_client = _auth_client_for_member(
            user=users["res_coord"], tenant_id=t1.id, membership=mems["res_coord"]
        )
        res_dir_client = _auth_client_for_member(
            user=users["res_dir"], tenant_id=t1.id, membership=mems["res_dir"]
        )
        auditor_client = _auth_client_for_member(
            user=users["auditor"], tenant_id=t1.id, membership=mems["auditor"]
        )
        faculty_client = _auth_client_for_member(
            user=users["faculty"], tenant_id=t1.id, membership=mems["faculty"]
        )
        camp_client = _auth_client_for_member(
            user=users["camp_mgr"], tenant_id=t1.id, membership=mems["camp_mgr"]
        )
        own_client = _auth_client_for_member(
            user=users["own_mgr"], tenant_id=t1.id, membership=mems["own_mgr"]
        )
        deny_client = _auth_client_for_member(
            user=users["deny_mgr"], tenant_id=t1.id, membership=mems["deny_mgr"]
        )
        t2_client = _auth_client_for_member(
            user=s2["users"]["iro"],
            tenant_id=t2.id,
            membership=s2["memberships"]["iro"],
        )

        # 1. Create TENANT-wide standalone CONSULTANCY outcome without Idempotency-Key
        r_standalone = iro_client.post(
            "/api/v1/industryops/outcomes/",
            {
                "company_id": str(comps["active"].id),
                "outcome_type": CollaborationOutcomeType.CONSULTANCY,
                "title": "Battery Diagnostics Consultancy",
                "description": "Tenant-wide advisory delivery",
                "achieved_date": "2026-12-01",
            },
            format="json",
        )
        assert r_standalone.status_code == 201
        tenant_out_id = r_standalone.data["id"]
        assert r_standalone.data["campus_id"] is None
        assert r_standalone.data["department_id"] is None

        # Non-TENANT campus caller CANNOT create unscoped outcome -> 403
        assert (
            camp_client.post(
                "/api/v1/industryops/outcomes/",
                {
                    "company_id": str(comps["active"].id),
                    "outcome_type": CollaborationOutcomeType.LAB_SETUP,
                    "title": "Campus Unscoped Attempt",
                    "achieved_date": "2026-12-01",
                },
                format="json",
            ).status_code
            == 403
        )

        # Campus caller CAN create explicit (c_a, None) LAB_SETUP outcome
        r_lab = camp_client.post(
            "/api/v1/industryops/outcomes/",
            {
                "company_id": str(comps["active"].id),
                "campus_id": str(c_a.id),
                "outcome_type": CollaborationOutcomeType.LAB_SETUP,
                "title": "VoltEdge Power Lab",
                "achieved_date": "2026-12-05",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="s2b-lab-setup-1",
        )
        assert r_lab.status_code == 201
        lab_id = r_lab.data["id"]

        # Optional Idempotency-Key replay & 422 payload mismatch
        r_lab_replay = camp_client.post(
            "/api/v1/industryops/outcomes/",
            {
                "company_id": str(comps["active"].id),
                "campus_id": str(c_a.id),
                "outcome_type": CollaborationOutcomeType.LAB_SETUP,
                "title": "VoltEdge Power Lab",
                "achieved_date": "2026-12-05",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="s2b-lab-setup-1",
        )
        assert r_lab_replay.status_code == 201
        assert r_lab_replay["X-Idempotent-Replay"] == "true"
        assert r_lab_replay.data["id"] == lab_id

        assert (
            camp_client.post(
                "/api/v1/industryops/outcomes/",
                {
                    "company_id": str(comps["active"].id),
                    "campus_id": str(c_a.id),
                    "outcome_type": CollaborationOutcomeType.LAB_SETUP,
                    "title": "Mutated Title",
                    "achieved_date": "2026-12-05",
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="s2b-lab-setup-1",
            ).status_code
            == 422
        )

        # 2. placement_officer (no .sponsored_projects.manage) links SP safely
        assert (
            place_client.get("/api/v1/industryops/sponsored-projects/").status_code
            == 403
        )
        r_place = place_client.post(
            "/api/v1/industryops/outcomes/",
            {
                "company_id": str(comps["active"].id),
                "campus_id": str(c_a.id),
                "department_id": str(d_a.id),
                "sponsored_project_id": str(sps["da"].id),
                "outcome_type": CollaborationOutcomeType.PLACEMENT_CONVERSION,
                "title": "6 Summer Interns Converted to FTE",
                "achieved_date": "2026-12-10",
            },
            format="json",
        )
        assert r_place.status_code == 201
        with tenant_context(t1.id):
            assert StudentInternship.objects.for_tenant(t1.id).count() == 0
        # Strictly non-financial SponsoredProject projection (zero amount_paise / SOW)
        assert set(r_place.data["sponsored_project"].keys()) == {
            "id",
            "title",
            "status",
        }
        assert "sponsorship_amount_paise" not in r_place.data
        assert "sow_document" not in r_place.data

        # 3. Full linked JOINT_PUBLICATION outcome auto-deriving (c_a, d_a) from links
        r_linked = iro_client.post(
            "/api/v1/industryops/outcomes/",
            {
                "company_id": str(comps["active"].id),
                "mou_id": str(mous["ca"].id),
                "sponsored_project_id": str(sps["da"].id),
                "research_project_id": str(rps["da"].id),
                "publication_id": str(pubs["ver"].id),
                "patent_id": str(pats["ver"].id),
                "outcome_type": CollaborationOutcomeType.JOINT_PUBLICATION,
                "title": "IEEE TCAD + Patent + Sponsorship Milestone",
                "achieved_date": "2026-12-12",
            },
            format="json",
        )
        assert r_linked.status_code == 201
        linked_id = r_linked.data["id"]
        assert r_linked.data["campus_id"] == str(c_a.id)
        assert r_linked.data["department_id"] == str(d_a.id)

        # 4. Eligibility & B2-C1 rejections (pub/pat/RP/SP/company/MoU/dates/PII)
        for bad_payload in (
            {
                "company_id": str(comps["inactive"].id),
                "outcome_type": CollaborationOutcomeType.OTHER,
                "title": "Inactive company",
                "achieved_date": "2026-12-10",
            },
            {
                "company_id": str(comps["active"].id),
                "publication_id": str(pubs["sub"].id),
                "outcome_type": CollaborationOutcomeType.JOINT_PUBLICATION,
                "title": "Unverified pub",
                "achieved_date": "2026-12-10",
            },
            {
                "company_id": str(comps["active"].id),
                "patent_id": str(pats["sub"].id),
                "outcome_type": CollaborationOutcomeType.JOINT_PATENT,
                "title": "Unverified patent",
                "achieved_date": "2026-12-10",
            },
            {
                "company_id": str(comps["active"].id),
                "research_project_id": str(rps["cancel"].id),
                "outcome_type": CollaborationOutcomeType.PROTOTYPE_DELIVERED,
                "title": "Cancelled RP",
                "achieved_date": "2026-12-10",
            },
            {
                "company_id": str(comps["active"].id),
                "sponsored_project_id": str(sps["cancel"].id),
                "outcome_type": CollaborationOutcomeType.PROTOTYPE_DELIVERED,
                "title": "Cancelled SP",
                "achieved_date": "2026-12-10",
            },
            {
                "company_id": str(comps["active"].id),
                "mou_id": str(mous["draft"].id),
                "outcome_type": CollaborationOutcomeType.OTHER,
                "title": "Draft MoU",
                "achieved_date": "2026-12-10",
            },
            {
                "company_id": str(comps["active"].id),
                "research_project_id": str(rps["da"].id),
                "mou_id": str(mous["cb"].id),  # Campus B MoU cannot enclose Campus A RP
                "outcome_type": CollaborationOutcomeType.OTHER,
                "title": "Non-enclosing MoU",
                "achieved_date": "2026-12-10",
            },
            {
                "company_id": str(comps["active"].id),
                "sponsored_project_id": str(sps["da"].id),
                "research_project_id": str(rps["da2"].id),  # d_a vs d_a2 B2-C1 conflict
                "outcome_type": CollaborationOutcomeType.OTHER,
                "title": "B2-C1 dept conflict",
                "achieved_date": "2026-12-10",
            },
            {
                "company_id": str(comps["active"].id),
                "outcome_type": CollaborationOutcomeType.OTHER,
                "title": "Future date",
                "achieved_date": "2099-01-01",
            },
            {
                "company_id": str(comps["active"].id),
                "outcome_type": CollaborationOutcomeType.OTHER,
                "title": "Prohibited financial leak",
                "achieved_date": "2026-12-10",
                "sponsorship_amount_paise": 500,
            },
        ):
            assert (
                iro_client.post(
                    "/api/v1/industryops/outcomes/", bad_payload, format="json"
                ).status_code
                == 400
            )

        # Historical EXPIRED MoU allowed iff achieved_date <= mou.end_date
        assert (
            iro_client.post(
                "/api/v1/industryops/outcomes/",
                {
                    "company_id": str(comps["active"].id),
                    "mou_id": str(mous["exp"].id),
                    "outcome_type": CollaborationOutcomeType.PROTOTYPE_DELIVERED,
                    "title": "2024 Delivery Under Historical MoU",
                    "achieved_date": "2024-11-15",
                },
                format="json",
            ).status_code
            == 201
        )
        assert (
            iro_client.post(
                "/api/v1/industryops/outcomes/",
                {
                    "company_id": str(comps["active"].id),
                    "mou_id": str(mous["exp"].id),
                    "outcome_type": CollaborationOutcomeType.PROTOTYPE_DELIVERED,
                    "title": "After MoU Expiry",
                    "achieved_date": "2025-02-01",
                },
                format="json",
            ).status_code
            == 400
        )

        # 5. Composite Read-Only RBAC & Scope Separation
        # TENANT sees all 5; CAMPUS/DEPT filtered; FACULTY/OWNED_ONLY/DENY blocked
        assert (
            len(res_dir_client.get("/api/v1/industryops/outcomes/").data["results"])
            == 5
        )
        assert (
            len(auditor_client.get("/api/v1/industryops/outcomes/").data["results"])
            == 5
        )
        # camp_mgr sees (c_a, None) & (c_a, d_a) = 4 rows (NOT tenant_out_id)
        camp_ids = {
            r["id"]
            for r in camp_client.get("/api/v1/industryops/outcomes/").data["results"]
        }
        assert tenant_out_id not in camp_ids
        assert lab_id in camp_ids
        assert linked_id in camp_ids
        assert (
            camp_client.get(
                f"/api/v1/industryops/outcomes/{tenant_out_id}/"
            ).status_code
            == 403
        )

        # dept_head & res_coord (d_a) see d_a rows, excluding campus/tenant rows
        for reader_client in (dept_head_client, res_coord_client):
            r_list = reader_client.get("/api/v1/industryops/outcomes/")
            assert r_list.status_code == 200
            ids = {r["id"] for r in r_list.data["results"]}
            assert linked_id in ids
            assert lab_id not in ids
            assert tenant_out_id not in ids
            assert (
                reader_client.post(
                    "/api/v1/industryops/outcomes/",
                    {
                        "company_id": str(comps["active"].id),
                        "campus_id": str(c_a.id),
                        "department_id": str(d_a.id),
                        "outcome_type": CollaborationOutcomeType.OTHER,
                        "title": "Read-only write attempt",
                        "achieved_date": "2026-12-10",
                    },
                    format="json",
                ).status_code
                == 403
            )
            assert (
                reader_client.patch(
                    f"/api/v1/industryops/outcomes/{linked_id}/",
                    {
                        "title": "Illegal edit",
                        "expected_updated_at": r_linked.data["updated_at"],
                    },
                    format="json",
                ).status_code
                == 403
            )

        assert faculty_client.get("/api/v1/industryops/outcomes/").status_code == 403
        assert own_client.get("/api/v1/industryops/outcomes/").status_code == 403
        assert (
            deny_client.post(
                "/api/v1/industryops/outcomes/", {}, format="json"
            ).status_code
            == 403
        )
        assert (
            t2_client.get(f"/api/v1/industryops/outcomes/{linked_id}/").status_code
            == 404
        )

        # 6. Search (DOI & Patent number), filter checks & bogus query param 400
        assert (
            iro_client.get("/api/v1/industryops/outcomes/?bogus=1").status_code == 400
        )
        assert (
            iro_client.get(
                f"/api/v1/industryops/outcomes/{linked_id}/?bogus=1"
            ).status_code
            == 400
        )
        r_doi = iro_client.get(
            f"/api/v1/industryops/outcomes/?search=TCAD&outcome_type={CollaborationOutcomeType.JOINT_PUBLICATION}"
        )
        assert r_doi.status_code == 200
        assert [r["id"] for r in r_doi.data["results"]] == [linked_id]
        r_pat_filter = iro_client.get(
            f"/api/v1/industryops/outcomes/?patent_id={pats['ver'].id}"
        )
        assert [r["id"] for r in r_pat_filter.data["results"]] == [linked_id]

        # DELETE -> 405 Method Not Allowed
        assert (
            iro_client.delete(f"/api/v1/industryops/outcomes/{linked_id}/").status_code
            == 405
        )

        # 7. Historical links preserved across INACTIVE Co / CANCELLED SP / EXPIRED MoU
        with tenant_context(t1.id):
            Company.objects.filter(id=comps["active"].id).update(
                status=CompanyStatus.INACTIVE
            )
            SponsoredProject.objects.filter(id=sps["da"].id).update(
                status=SponsoredProjectStatus.CANCELLED
            )
            MouAgreement.objects.filter(id=mous["ca"].id).update(
                status=MouStatus.EXPIRED
            )

        # Missing/stale expected_updated_at -> 400/409; valid -> preserves links
        assert (
            iro_client.patch(
                f"/api/v1/industryops/outcomes/{linked_id}/",
                {"title": "Missing lock"},
                format="json",
            ).status_code
            == 400
        )
        assert (
            iro_client.patch(
                f"/api/v1/industryops/outcomes/{linked_id}/",
                {
                    "title": "Stale lock",
                    "expected_updated_at": "2020-01-01T00:00:00Z",
                },
                format="json",
            ).status_code
            == 409
        )
        r_upd = iro_client.patch(
            f"/api/v1/industryops/outcomes/{linked_id}/",
            {
                "title": "IEEE TCAD + Patent + Sponsorship Milestone (Amended)",
                "expected_updated_at": r_linked.data["updated_at"],
            },
            format="json",
        )
        assert r_upd.status_code == 200
        assert r_upd.data["company_status"] == CompanyStatus.INACTIVE
        assert r_upd.data["mou_status"] == MouStatus.EXPIRED
        assert (
            r_upd.data["sponsored_project"]["status"]
            == SponsoredProjectStatus.CANCELLED
        )

        # 8. AuditLog + Transactional Outbox + 0 notifications / 0 emails
        mail.outbox.clear()
        with tenant_context(t1.id):
            assert (
                AuditLog.objects.for_tenant(t1.id)
                .filter(resource_id=linked_id, action="industryops.outcome.recorded")
                .exists()
            )
            assert (
                AuditLog.objects.for_tenant(t1.id)
                .filter(resource_id=linked_id, action="industryops.outcome.updated")
                .exists()
            )
            ev = OutboxEvent.objects.for_tenant(t1.id).get(
                idempotency_key=f"out_rec:{linked_id}"
            )
            assert ev.event_type == "industryops.outcome.recorded"
            out_data = ev.payload["data"]
            assert out_data["recipient_membership_ids"] == []
            assert out_data["outcome_id"] == linked_id
            assert "sponsorship_amount_paise" not in out_data
            assert "sponsorship_amount_paise" not in ev.payload
            notif_count_before = Notification.objects.for_tenant(t1.id).count()
            created_notifs = handle_outbox_event_for_notifications(ev)
            assert created_notifs is None
            assert Notification.objects.for_tenant(t1.id).count() == notif_count_before
            assert mail.outbox == []

            # Single IdempotencyRecord created for s2b-lab-setup-1 (no duplicate)
            assert (
                IdempotencyRecord.objects.for_tenant(t1.id)
                .filter(idempotency_key="s2b-lab-setup-1")
                .count()
                == 1
            )

    def test_m66_stage2b_patch_concurrency_conflict_on_pg16(self) -> None:
        """Prove concurrent PATCH with same expected_updated_at gives 200 + 409."""
        s1 = self._seed_tenant(suffix=uuid.uuid4().hex[:8])
        t1 = s1["tenant"]
        iro = s1["memberships"]["iro"]
        user = s1["users"]["iro"]
        comp = s1["companies"]["active"]

        client_create = _auth_client_for_member(
            user=user, tenant_id=t1.id, membership=iro
        )
        r_create = client_create.post(
            "/api/v1/industryops/outcomes/",
            {
                "company_id": str(comp.id),
                "outcome_type": CollaborationOutcomeType.PROTOTYPE_DELIVERED,
                "title": "Concurrent Race Target",
                "achieved_date": "2026-12-10",
            },
            format="json",
        )
        assert r_create.status_code == 201
        oid = r_create.data["id"]
        ts = r_create.data["updated_at"]

        barrier = threading.Barrier(2)

        def _worker(idx: int) -> int:
            cli = _auth_client_for_member(user=user, tenant_id=t1.id, membership=iro)
            try:
                barrier.wait(timeout=10)
                resp = cli.patch(
                    f"/api/v1/industryops/outcomes/{oid}/",
                    {"title": f"Winner-{idx}", "expected_updated_at": ts},
                    format="json",
                )
                return int(resp.status_code)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(_worker, (1, 2)))

        assert sorted(statuses) == [200, 409]
