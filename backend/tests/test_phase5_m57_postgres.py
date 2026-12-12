"""Real PostgreSQL 16 API, FORCE RLS, RBAC, scope, dashboard & race tests (M5.7)."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Any, cast

import pytest
from django.db import connection, connections, transaction
from django.test import TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession
from apps.audit.models import AuditLog
from apps.core.models import generate_uuid7
from apps.core.tenancy import tenant_context
from apps.organizations.auth import ACCESS_COOKIE_NAME
from apps.organizations.models import (
    Campus,
    Department,
    InstitutionType,
    Membership,
    MembershipStatus,
    ScopeLevel,
    Tenant,
    TenantStatus,
)
from apps.permissions.auth_services import _create_session_for_user
from apps.permissions.evaluator import ScopeResolver
from apps.permissions.models import (
    MembershipRole,
    Permission,
    Role,
    RolePermission,
)
from apps.permissions.role_services import seed_tenant_default_roles
from apps.researchops.enums import (
    FundingSourceType,
    FundingTransactionType,
    GuideRole,
    IncubationStage,
    PatentStatus,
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
from apps.researchops.models import (
    FacultyProfile,
    Patent,
    PrototypeRecord,
    Publication,
    ResearchMilestone,
    ResearchProject,
    StudentProfile,
)
from apps.researchops.services import (
    add_project_member,
    assign_project_guide,
    create_project_milestone,
    create_research_funding,
    get_researchops_dashboard_summary,
    record_funding_transaction,
)
from apps.subscriptions.models import (
    EntitlementKey,
    Subscription,
    SubscriptionEntitlement,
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
            user_agent="pytest-m57",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


@pytest.mark.postgres_rls
class TestPhase5M57PostgresIntegration(TransactionTestCase):
    """End-to-end PG16 verification across M5.7 APIs, Gates #1-#4 & FORCE RLS."""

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

    def test_m57_pg16_profiles_members_projects_gate1_to_gate4_and_dashboard(
        self,
    ) -> None:
        """Exercise full HTTP -> PG16 FORCE RLS journeys across Gates #1-#4."""
        tag = generate_uuid7().hex[-10:]
        with platform_admin_db_context():
            tenant_a = Tenant.objects.create(
                name=f"M57 Alpha {tag}",
                slug=f"m57-a-{tag}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name="Alpha Research Inst",
                billing_email=f"m57-a-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M57 Beta {tag}",
                slug=f"m57-b-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Beta College",
                billing_email=f"m57-b-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])

        sub_a, _ = provision_subscription_for_tenant(
            tenant_id=tenant_a.id, initial_status=SubscriptionStatus.ACTIVE
        )
        provision_subscription_for_tenant(
            tenant_id=tenant_b.id, initial_status=SubscriptionStatus.ACTIVE
        )
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            SubscriptionEntitlement.objects.update_or_create(
                tenant_id=tenant_a.id,
                subscription=sub_a,
                entitlement_key=EntitlementKey.MAX_RESEARCH_PROJECTS,
                defaults={"limit_value": 5, "is_unlimited": False},
            )
            SubscriptionEntitlement.objects.update_or_create(
                tenant_id=tenant_a.id,
                subscription=sub_a,
                entitlement_key=EntitlementKey.MAX_STUDENT_PROJECTS,
                defaults={"limit_value": 5, "is_unlimited": False},
            )

        def _mk_user(prefix: str, full_name: str, *, mfa: bool = False) -> User:
            u = User.objects.create_user(
                email=f"m57-{prefix}-{tag}@labops.internal",
                password="M57PgPass!2026",
                full_name=full_name,
                mfa_enabled=mfa,
            )
            self._cleanup_users.append(u.id)
            return u

        u_owner = _mk_user("owner", "Institution Owner", mfa=True)
        u_hod1 = _mk_user("hod1", "Dr. HOD ECE")
        u_fac1 = _mk_user("fac1", "Dr. Faculty Alpha")
        u_fac2 = _mk_user("fac2", "Dr. Faculty Peer")
        u_fac_d2 = _mk_user("facd2", "Dr. Faculty CSE")
        u_own = _mk_user("own", "Dr. Owned Researcher")
        u_tech = _mk_user("tech", "Lab Technician")
        u_place = _mk_user("place", "Placement Officer")
        u_b = _mk_user("b", "Tenant B Owner", mfa=True)

        with tenant_context(tenant_a.id):
            roles_a = seed_tenant_default_roles(tenant_id=tenant_a.id).roles_by_slug
            c1 = Campus.objects.create(
                tenant_id=tenant_a.id, name="North", code="NORTH", is_default=True
            )
            c2 = Campus.objects.create(
                tenant_id=tenant_a.id, name="South", code="SOUTH", is_default=False
            )
            d1 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="ECE", code="ECE"
            )
            d2 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c2.id, name="CSE", code="CSE"
            )

            m_owner = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_owner,
                employee_code="OWN-01",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.TENANT,
            )
            m_hod1 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_hod1,
                employee_code="HOD-01",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.DEPARTMENT,
                scoped_campus_ids=[str(c1.id)],
                scoped_department_ids=[str(d1.id)],
            )
            m_fac1 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_fac1,
                employee_code="FAC-01",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.DEPARTMENT,
                scoped_campus_ids=[str(c1.id)],
                scoped_department_ids=[str(d1.id)],
            )
            m_fac2 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_fac2,
                employee_code="FAC-02",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.DEPARTMENT,
                scoped_campus_ids=[str(c1.id)],
                scoped_department_ids=[str(d1.id)],
            )
            m_fac_d2 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_fac_d2,
                employee_code="FAC-D2",
                primary_campus_id=c2.id,
                primary_department_id=d2.id,
                scope_level=ScopeLevel.DEPARTMENT,
                scoped_campus_ids=[str(c2.id)],
                scoped_department_ids=[str(d2.id)],
            )
            # OWNED_ONLY role with full ResearchOps write + analytics dashboard perms
            own_role = Role.objects.create(
                tenant_id=tenant_a.id,
                slug=f"owned_researcher_{tag[:6]}",
                name="Owned Researcher",
                default_scope=ScopeLevel.OWNED_ONLY,
            )
            for code in (
                "researchops.profiles.manage",
                "researchops.students.manage",
                "researchops.projects.view",
                "researchops.projects.create",
                "researchops.projects.update",
                "analytics.dashboard.view",
            ):
                RolePermission.objects.create(
                    tenant_id=tenant_a.id,
                    role_id=own_role.id,
                    permission=Permission.objects.get(code=code),
                )
            m_own = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_own,
                employee_code="OWN-D1",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.OWNED_ONLY,
            )
            m_tech = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_tech,
                employee_code="TECH-01",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.DEPARTMENT,
                scoped_campus_ids=[str(c1.id)],
                scoped_department_ids=[str(d1.id)],
            )
            m_place = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_place,
                employee_code="PLC-01",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.TENANT,
            )
            # Suspended member MUST NOT appear in /members/ picker
            u_susp = _mk_user("susp", "Suspended Staff")
            Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_susp,
                employee_code="SUSP-1",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                status=MembershipStatus.SUSPENDED,
            )

            for m_obj, r_id in (
                (m_owner, roles_a["institution_owner"].id),
                (m_hod1, roles_a["department_head"].id),
                (m_fac1, roles_a["faculty_member"].id),
                (m_fac2, roles_a["faculty_member"].id),
                (m_fac_d2, roles_a["faculty_member"].id),
                (m_own, own_role.id),
                (m_tech, roles_a["lab_technician"].id),
                (m_place, roles_a["placement_officer"].id),
            ):
                MembershipRole.objects.create(
                    tenant_id=tenant_a.id, membership_id=m_obj.id, role_id=r_id
                )

        with tenant_context(tenant_b.id):
            roles_b = seed_tenant_default_roles(tenant_id=tenant_b.id).roles_by_slug
            cb = Campus.objects.create(
                tenant_id=tenant_b.id, name="Main B", code="MAINB", is_default=True
            )
            db = Department.objects.create(
                tenant_id=tenant_b.id, campus_id=cb.id, name="ME", code="ME"
            )
            m_b = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=u_b,
                employee_code="B-OWN",
                primary_campus_id=cb.id,
                primary_department_id=db.id,
                scope_level=ScopeLevel.TENANT,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership_id=m_b.id,
                role_id=roles_b["institution_owner"].id,
            )

        cl_owner = _auth_client_for_member(
            user=u_owner, tenant_id=tenant_a.id, membership=m_owner
        )
        cl_hod1 = _auth_client_for_member(
            user=u_hod1, tenant_id=tenant_a.id, membership=m_hod1
        )
        cl_fac1 = _auth_client_for_member(
            user=u_fac1, tenant_id=tenant_a.id, membership=m_fac1
        )
        cl_fac2 = _auth_client_for_member(
            user=u_fac2, tenant_id=tenant_a.id, membership=m_fac2
        )
        cl_fac_d2 = _auth_client_for_member(
            user=u_fac_d2, tenant_id=tenant_a.id, membership=m_fac_d2
        )
        cl_own = _auth_client_for_member(
            user=u_own, tenant_id=tenant_a.id, membership=m_own
        )
        cl_tech = _auth_client_for_member(
            user=u_tech, tenant_id=tenant_a.id, membership=m_tech
        )
        cl_place = _auth_client_for_member(
            user=u_place, tenant_id=tenant_a.id, membership=m_place
        )
        cl_b = _auth_client_for_member(user=u_b, tenant_id=tenant_b.id, membership=m_b)

        # ------------------------------------------------------------------
        # Journey 1: Scoped Member Picker (Gate #2)
        # ------------------------------------------------------------------
        assert cl_tech.get("/api/v1/researchops/members/").status_code == 403
        assert cl_place.get("/api/v1/researchops/members/").status_code == 403

        mem_d1 = cl_fac1.get("/api/v1/researchops/members/")
        assert mem_d1.status_code == 200
        d1_ids = {row["id"] for row in mem_d1.data["results"]}
        assert str(m_fac1.id) in d1_ids
        assert str(m_fac2.id) in d1_ids
        assert str(m_fac_d2.id) not in d1_ids
        assert str(m_b.id) not in d1_ids
        # Strictly minimum allowlisted keys
        for item in mem_d1.data["results"]:
            assert set(item.keys()) == {
                "id",
                "full_name",
                "employee_code",
                "primary_campus_id",
                "primary_department_id",
                "has_faculty_profile",
            }

        # Out-of-scope ?campus_id=<c2> intersects -> empty 200 (no enum leak)
        mem_oos = cl_fac1.get(f"/api/v1/researchops/members/?campus_id={c2.id}")
        assert mem_oos.status_code == 200 and mem_oos.data["results"] == []

        # OWNED_ONLY sees self only
        mem_own = cl_own.get("/api/v1/researchops/members/")
        assert [row["id"] for row in mem_own.data["results"]] == [str(m_own.id)]

        # ------------------------------------------------------------------
        # Journey 2: Faculty Profiles + Gate #4 self-only & OWNED_ONLY fixes
        # ------------------------------------------------------------------
        # Fac1 creates OWN profile via POST (201), retry w/ key -> replay (201)
        fp1_payload = {
            "membership_id": str(m_fac1.id),
            "department_id": str(d1.id),
            "designation": "Professor",
            "orcid_id": "https://orcid.org/0000-0001-2345-678x",
            "research_areas": ["Photonics", "photonics", "ML"],
        }
        fp1_resp = cl_fac1.post(
            "/api/v1/researchops/faculty-profiles/",
            fp1_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"fp1-{tag}",
        )
        assert fp1_resp.status_code == 201, fp1_resp.content
        fp1_id = fp1_resp.data["id"]
        assert fp1_resp.data["orcid_id"] == "0000-0001-2345-678X"

        fp1_replay = cl_fac1.post(
            "/api/v1/researchops/faculty-profiles/",
            fp1_payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"fp1-{tag}",
        )
        assert fp1_replay.status_code == 201
        assert fp1_replay.headers.get("X-Idempotent-Replay") == "true"

        # Gate #4: Peer Fac2 (in d1, NO .approve) gets 403 creating/editing Fac1
        fp2_hijack_post = cl_fac2.post(
            "/api/v1/researchops/faculty-profiles/",
            {"membership_id": str(m_fac1.id), "department_id": str(d1.id)},
            format="json",
            HTTP_IDEMPOTENCY_KEY=f"fp1-{tag}",
        )
        assert fp2_hijack_post.status_code == 403  # Before 422 idempotency oracle!
        fp2_hijack_patch = cl_fac2.patch(
            f"/api/v1/researchops/faculty-profiles/{fp1_id}/",
            {"designation": "Hijacked"},
            format="json",
        )
        assert fp2_hijack_patch.status_code == 403

        # Gate #4: OWNED_ONLY m_own blocked creating faculty profile in foreign d2 (403)
        assert (
            cl_own.post(
                "/api/v1/researchops/faculty-profiles/",
                {"membership_id": str(m_own.id), "department_id": str(d2.id)},
                format="json",
            ).status_code
            == 403
        )

        # HOD (with .approve in d1) CAN create m_fac2 profile in d1 (201)
        fp2_hod = cl_hod1.post(
            "/api/v1/researchops/faculty-profiles/",
            {
                "membership_id": str(m_fac2.id),
                "department_id": str(d1.id),
                "designation": "Associate Professor",
            },
            format="json",
        )
        assert fp2_hod.status_code == 201

        # Create profile for m_fac_d2 in d2 via owner for /members/?eligible_guide_only
        assert (
            cl_owner.post(
                "/api/v1/researchops/faculty-profiles/",
                {"membership_id": str(m_fac_d2.id), "department_id": str(d2.id)},
                format="json",
            ).status_code
            == 201
        )
        # /members/?eligible_guide_only=true excludes HOD (no FacultyProfile)
        # and includes Fac1/Fac2
        elig = cl_hod1.get("/api/v1/researchops/members/?eligible_guide_only=true")
        assert {r["id"] for r in elig.data["results"]} == {
            str(m_fac1.id),
            str(m_fac2.id),
        }
        assert (
            cl_b.get(f"/api/v1/researchops/faculty-profiles/{fp1_id}/").status_code
            == 404
        )

        # ------------------------------------------------------------------
        # Journey 3: Student Profiles (PO-M57-03, PO-M57-04, Gate #1, Races)
        # ------------------------------------------------------------------
        users_before = User.objects.count()
        with tenant_context(tenant_a.id):
            members_before = Membership.objects.count()

        # Gate #1: email and phone rejected (400) with zero DB writes
        assert (
            cl_place.post(
                "/api/v1/researchops/student-profiles/",
                {
                    "department_id": str(d1.id),
                    "roll_number": "24CS001",
                    "full_name": "PII Rejected",
                    "email": "leak@univ.edu",
                    "phone": "+919876543210",
                },
                format="json",
            ).status_code
            == 400
        )
        assert (
            cl_own.post(
                "/api/v1/researchops/student-profiles/",
                {
                    "department_id": str(d2.id),
                    "roll_number": "24CS-OOS",
                    "full_name": "Own Foreign Dept",
                },
                format="json",
            ).status_code
            == 403
        )

        stu_create = cl_place.post(
            "/api/v1/researchops/student-profiles/",
            {
                "department_id": str(d1.id),
                "roll_number": "24EC001",
                "full_name": "Asha Rao",
                "program": "B.Tech ECE",
                "current_semester": 5,
                "graduation_year": 2027,
            },
            format="json",
        )
        assert stu_create.status_code == 201, stu_create.content
        stu_id = stu_create.data["id"]
        assert "email" not in stu_create.data and "phone" not in stu_create.data
        assert User.objects.count() == users_before
        with tenant_context(tenant_a.id):
            assert Membership.objects.count() == members_before

        # Placement Officer can GET/PATCH students (200) but denied projects & dashboard
        assert cl_place.get("/api/v1/researchops/projects/").status_code == 403
        assert cl_place.get("/api/v1/researchops/dashboard/").status_code == 403
        assert (
            cl_place.delete(
                f"/api/v1/researchops/student-profiles/{stu_id}/"
            ).status_code
            == 405
        )
        assert (
            cl_place.put(
                f"/api/v1/researchops/student-profiles/{stu_id}/", {}, format="json"
            ).status_code
            == 405
        )

        stu_patch_bad = cl_place.patch(
            f"/api/v1/researchops/student-profiles/{stu_id}/",
            {"phone": "+919988776655"},
            format="json",
        )
        assert stu_patch_bad.status_code == 400
        stu_patch_ok = cl_place.patch(
            f"/api/v1/researchops/student-profiles/{stu_id}/",
            {"status": StudentProfileStatus.GRADUATED},
            format="json",
        )
        assert stu_patch_ok.status_code == 200
        assert (
            cl_fac_d2.get(f"/api/v1/researchops/student-profiles/{stu_id}/").status_code
            == 403
        )
        assert (
            cl_b.get(f"/api/v1/researchops/student-profiles/{stu_id}/").status_code
            == 404
        )

        stu_active = cl_place.post(
            "/api/v1/researchops/student-profiles/",
            {
                "department_id": str(d1.id),
                "roll_number": "24EC002",
                "full_name": "Kiran Patel",
                "program": "B.Tech ECE",
                "current_semester": 6,
                "graduation_year": 2027,
            },
            format="json",
        )
        assert stu_active.status_code == 201
        stu_active_id = stu_active.data["id"]

        # Concurrent duplicate roll_number create race -> strictly 1x 201 + 1x 409
        cl_stu_r1 = _auth_client_for_member(
            user=u_place, tenant_id=tenant_a.id, membership=m_place
        )
        cl_stu_r2 = _auth_client_for_member(
            user=u_place, tenant_id=tenant_a.id, membership=m_place
        )
        stu_barrier = threading.Barrier(2)

        def _race_student_post(c_thread: APIClient) -> int:
            try:
                stu_barrier.wait(timeout=5)
                resp = c_thread.post(
                    "/api/v1/researchops/student-profiles/",
                    {
                        "department_id": str(d1.id),
                        "roll_number": "24EC900",
                        "full_name": "Race Student",
                    },
                    format="json",
                )
                return resp.status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(_race_student_post, c) for c in (cl_stu_r1, cl_stu_r2)
            ]
            s_codes = sorted(f.result() for f in futures)
        assert s_codes == [201, 409]

        # ------------------------------------------------------------------
        # Journey 4: Projects, Innovation Blocker, Gate #4 & Atomic PATCH
        # ------------------------------------------------------------------
        # GOV-004: INNOVATION DRAFT succeeds (201) with 1:1 InnovationProject;
        # non-DRAFT returns 403
        inn_draft = cl_fac1.post(
            "/api/v1/researchops/projects/",
            {
                "project_type": ResearchProjectType.INNOVATION,
                "department_id": str(d1.id),
                "project_code": "INN-57-01",
                "title": "Smart Grid Relay",
                "status": ResearchProjectStatus.DRAFT,
                "innovation": {
                    "problem_statement": "Fault localization",
                    "trl_level": 4,
                    "incubation_stage": IncubationStage.PROTOTYPING,
                    "target_sector": "Energy",
                },
            },
            format="json",
        )
        assert inn_draft.status_code == 201, inn_draft.content
        inn_id = inn_draft.data["id"]

        inn_blocked = cl_owner.post(
            "/api/v1/researchops/projects/",
            {
                "project_type": ResearchProjectType.INNOVATION,
                "department_id": str(d1.id),
                "project_code": "INN-57-BLK",
                "title": "Blocked Innovation",
                "status": ResearchProjectStatus.PROPOSED,
            },
            format="json",
        )
        assert inn_blocked.status_code == 403

        # FACULTY_RESEARCH project created in DRAFT by Fac1
        fac_proj = cl_fac1.post(
            "/api/v1/researchops/projects/",
            {
                "project_type": ResearchProjectType.FACULTY_RESEARCH,
                "department_id": str(d1.id),
                "project_code": "FAC-57-01",
                "title": "Quantum Waveguide",
                "principal_investigator_id": str(m_fac1.id),
                "start_date": "2026-01-10",
                "expected_end_date": "2026-12-31",
                "status": ResearchProjectStatus.DRAFT,
            },
            format="json",
        )
        assert fac_proj.status_code == 201, fac_proj.content
        fac_proj_id = uuid.UUID(fac_proj.data["id"])

        # Gate #4: Peer Fac2 in d1 (no .approve) blocked hijacking PI or metadata (403)
        assert (
            cl_fac2.patch(
                f"/api/v1/researchops/projects/{fac_proj_id}/",
                {
                    "principal_investigator_id": str(m_fac2.id),
                    "status": ResearchProjectStatus.IN_PROGRESS,
                },
                format="json",
            ).status_code
            == 403
        )

        # Gate #4: Non-PI Creator (m_own) on STUDENT_PROJECT DRAFT blocked from
        # single-PATCH self-PI + IN_PROGRESS (403)
        stu_own_proj = cl_own.post(
            "/api/v1/researchops/projects/",
            {
                "project_type": ResearchProjectType.STUDENT_PROJECT,
                "department_id": str(d1.id),
                "project_code": "STU-57-OWN",
                "title": "Student Embedded Rover",
                "status": ResearchProjectStatus.DRAFT,
            },
            format="json",
        )
        assert stu_own_proj.status_code == 201
        stu_own_id = uuid.UUID(stu_own_proj.data["id"])
        assert (
            cl_own.patch(
                f"/api/v1/researchops/projects/{stu_own_id}/",
                {
                    "principal_investigator_id": str(m_own.id),
                    "status": ResearchProjectStatus.IN_PROGRESS,
                },
                format="json",
            ).status_code
            == 403
        )

        # Gate #4: Peer Fac2 (no .approve) blocked from peer DRAFT status transitions
        assert (
            cl_fac2.patch(
                f"/api/v1/researchops/projects/{fac_proj_id}/",
                {"status": ResearchProjectStatus.PROPOSED},
                format="json",
            ).status_code
            == 403
        )
        assert (
            cl_fac2.patch(
                f"/api/v1/researchops/projects/{fac_proj_id}/",
                {"status": ResearchProjectStatus.CANCELLED},
                format="json",
            ).status_code
            == 403
        )

        # Atomic combined metadata + direct start by actual PI Fac1 (200)
        fac_start = cl_fac1.patch(
            f"/api/v1/researchops/projects/{fac_proj_id}/",
            {
                "title": "Quantum Waveguide v2",
                "status": ResearchProjectStatus.IN_PROGRESS,
                "remarks": "Kicked off by PI",
                "expected_updated_at": fac_proj.data["updated_at"],
            },
            format="json",
        )
        assert fac_start.status_code == 200, fac_start.content
        assert fac_start.data["status"] == ResearchProjectStatus.IN_PROGRESS
        assert fac_start.data["title"] == "Quantum Waveguide v2"

        # Gate #4: Peer Fac2 (no .approve) blocked from IN_PROGRESS status transitions
        assert (
            cl_fac2.patch(
                f"/api/v1/researchops/projects/{fac_proj_id}/",
                {"status": ResearchProjectStatus.CANCELLED},
                format="json",
            ).status_code
            == 403
        )
        assert (
            cl_fac2.patch(
                f"/api/v1/researchops/projects/{fac_proj_id}/",
                {
                    "status": ResearchProjectStatus.COMPLETED,
                    "outcome_summary": "Unauthorized peer completion",
                },
                format="json",
            ).status_code
            == 403
        )

        # Assign student + Fac2 guide + milestone + grant + tx
        # plus publication + patent + prototype
        with tenant_context(tenant_a.id):
            scope_owner = ScopeResolver(m_owner)
            owner_perms = frozenset(
                {
                    "researchops.projects.view",
                    "researchops.projects.update",
                    "researchops.projects.approve",
                    "researchops.milestones.manage",
                    "researchops.funding.manage",
                    "researchops.publications.manage",
                    "researchops.publications.verify",
                    "researchops.patents.manage",
                    "researchops.patents.verify",
                    "researchops.innovation.manage",
                }
            )
            add_project_member(
                tenant_id=tenant_a.id,
                project_id=fac_proj_id,
                membership_id=m_fac1.id,
                member_role=ProjectMemberRole.CO_PI,
                scope=scope_owner,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )
            add_project_member(
                tenant_id=tenant_a.id,
                project_id=fac_proj_id,
                student_profile_id=uuid.UUID(stu_active_id),
                member_role=ProjectMemberRole.STUDENT_LEAD,
                scope=scope_owner,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )
            assign_project_guide(
                tenant_id=tenant_a.id,
                project_id=fac_proj_id,
                guide_membership_id=m_fac2.id,
                guide_role=GuideRole.PRIMARY_GUIDE,
                scope=scope_owner,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )
            ms1 = create_project_milestone(
                tenant_id=tenant_a.id,
                project_id=fac_proj_id,
                title="Design Freeze",
                due_date=timezone.now().date() - timedelta(days=2),
                scope=scope_owner,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )
            ResearchMilestone.objects.for_tenant(tenant_a.id).filter(id=ms1.id).update(
                status=ResearchMilestoneStatus.OVERDUE
            )
            create_project_milestone(
                tenant_id=tenant_a.id,
                project_id=fac_proj_id,
                title="Final Demo",
                due_date=timezone.now().date() + timedelta(days=20),
                scope=scope_owner,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )
            grant = create_research_funding(
                tenant_id=tenant_a.id,
                project_id=fac_proj_id,
                funding_agency="DST India",
                source_type=FundingSourceType.GOVERNMENT_GRANT,
                allocated_amount_paise=100000,
                sanctioned_date=date(2026, 2, 1),
                currency="INR",
                status=ResearchFundingStatus.SANCTIONED,
                scope=scope_owner,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )
            # Also add PROPOSED grant (must be excluded from dashboard) & USD grant
            create_research_funding(
                tenant_id=tenant_a.id,
                project_id=fac_proj_id,
                funding_agency="Proposed Draft Grant",
                source_type=FundingSourceType.OTHER_EXTERNAL,
                allocated_amount_paise=999999,
                currency="INR",
                status=ResearchFundingStatus.PROPOSED,
                scope=scope_owner,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )
            record_funding_transaction(
                tenant_id=tenant_a.id,
                funding_id=grant.id,
                transaction_type=FundingTransactionType.DISBURSEMENT,
                budget_head="EQUIPMENT",
                amount_paise=60000,
                transaction_date=date(2026, 2, 10),
                scope=scope_owner,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )
            record_funding_transaction(
                tenant_id=tenant_a.id,
                funding_id=grant.id,
                transaction_type=FundingTransactionType.EXPENDITURE,
                budget_head="EQUIPMENT",
                amount_paise=25000,
                transaction_date=date(2026, 2, 20),
                scope=scope_owner,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )
            record_funding_transaction(
                tenant_id=tenant_a.id,
                funding_id=grant.id,
                transaction_type=FundingTransactionType.REFUND,
                budget_head="EQUIPMENT",
                amount_paise=5000,
                transaction_date=date(2026, 2, 25),
                scope=scope_owner,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )
            # Verified standalone publication + verified granted patent + prototype
            Publication.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                title="Verified Optics Paper",
                publication_type=PublicationType.JOURNAL,
                venue_name="IEEE JLT",
                publication_year=2026,
                published_date=date(2026, 3, 15),
                verification_status=VerificationStatus.VERIFIED,
                created_by_membership_id=m_fac1.id,
                verified_by_membership_id=m_hod1.id,
                verified_at=timezone.now(),
            )
            Patent.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                research_project_id=fac_proj_id,
                title="Waveguide Coupler",
                application_number=f"IN2026{tag[:6]}",
                jurisdiction="IN",
                filing_date=date(2026, 3, 20),
                grant_date=date(2026, 9, 1),
                status=PatentStatus.GRANTED,
                verification_status=VerificationStatus.VERIFIED,
                lead_inventor_membership_id=m_fac1.id,
                created_by_membership_id=m_fac1.id,
                verified_by_membership_id=m_hod1.id,
                verified_at=timezone.now(),
            )
            PrototypeRecord.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=uuid.UUID(inn_id),
                name="Relay v1",
                version_label="v1.0",
                status=PrototypeStatus.DEMONSTRATED,
                demonstration_date=date(2026, 4, 1),
            )

        # Move STU-57-OWN DRAFT -> IN_PROGRESS -> COMPLETED, then verify Gate #4 locks
        stu_inprog = cl_hod1.patch(
            f"/api/v1/researchops/projects/{stu_own_id}/",
            {
                "status": ResearchProjectStatus.IN_PROGRESS,
                "expected_updated_at": stu_own_proj.data["updated_at"],
            },
            format="json",
        )
        assert stu_inprog.status_code == 200
        stu_complete = cl_hod1.patch(
            f"/api/v1/researchops/projects/{stu_own_id}/",
            {
                "status": ResearchProjectStatus.COMPLETED,
                "actual_end_date": "2026-06-15",
                "outcome_summary": "Rover navigated autonomously.",
                "expected_updated_at": stu_inprog.data["updated_at"],
            },
            format="json",
        )
        assert stu_complete.status_code == 200
        assert (
            cl_own.patch(
                f"/api/v1/researchops/projects/{stu_own_id}/",
                {"title": "Structural Lock 409"},
                format="json",
            ).status_code
            == 409
        )
        assert (
            cl_fac2.patch(
                f"/api/v1/researchops/projects/{stu_own_id}/",
                {"outcome_summary": "Peer unauthorized"},
                format="json",
            ).status_code
            == 403
        )
        outcome_upd = cl_own.patch(
            f"/api/v1/researchops/projects/{stu_own_id}/",
            {
                "outcome_summary": "Rover navigated autonomously with LiDAR.",
                "expected_updated_at": stu_complete.data["updated_at"],
            },
            format="json",
        )
        assert outcome_upd.status_code == 200
        with tenant_context(tenant_a.id):
            latest_upd_log = (
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(
                    action="researchops.project_updated",
                    resource_id=stu_own_id,
                )
                .order_by("-created_at")
                .first()
            )
            assert latest_upd_log is not None
            assert (
                latest_upd_log.changes["outcome_summary"]["to"]
                == "Rover navigated autonomously with LiDAR."
            )

        # Project list filter ?guide_id= and ?principal_investigator_id=
        # plus detail endpoint
        guided_list = cl_hod1.get(f"/api/v1/researchops/projects/?guide_id={m_fac2.id}")
        assert [row["id"] for row in guided_list.data["results"]] == [str(fac_proj_id)]
        fac_detail = cl_fac1.get(f"/api/v1/researchops/projects/{fac_proj_id}/")
        assert fac_detail.status_code == 200
        assert fac_detail.data["primary_guide_name"] == "Dr. Faculty Peer"
        assert fac_detail.data["active_members_count"] == 2
        assert fac_detail.data["milestones_count"] == 2
        assert fac_detail.data["funding_grants_count"] == 2
        assert [h["to_status"] for h in fac_detail.data["status_history"]] == [
            "DRAFT",
            "IN_PROGRESS",
        ]
        assert (
            fac_detail.data["status_history"][0]["changed_by_name"]
            == "Dr. Faculty Alpha"
        )

        # Student detail project_participations scoped cleanly
        stu_det = cl_place.get(f"/api/v1/researchops/student-profiles/{stu_active_id}/")
        assert stu_det.status_code == 200
        assert (
            stu_det.data["project_participations"][0]["primary_guide_name"]
            == "Dr. Faculty Peer"
        )
        assert "email" not in stu_det.data and "phone" not in stu_det.data

        # ------------------------------------------------------------------
        # Journey 5: ResearchOps Dashboard + Query Budget + RLS + Grace Period
        # ------------------------------------------------------------------
        # Gate #3 composite permission check across roles
        assert cl_tech.get("/api/v1/researchops/dashboard/").status_code == 403
        assert cl_place.get("/api/v1/researchops/dashboard/").status_code == 403

        # PG16 query budget verification: service <= 15 queries (actual 10),
        # full HTTP dispatch <= 32 entries incl. middleware/tenant_context/RBAC
        with tenant_context(tenant_a.id), self.assertNumQueries(10, using="default"):
            dash_svc = get_researchops_dashboard_summary(
                tenant_id=tenant_a.id,
                scope=ScopeResolver(m_owner),
                caller_permissions=frozenset(
                    {"analytics.dashboard.view", "researchops.projects.view"}
                ),
            )
            assert dash_svc.metrics.total_non_draft_projects == 2

        with CaptureQueriesContext(connection) as qctx:
            dash_owner = cl_owner.get("/api/v1/researchops/dashboard/")
        assert dash_owner.status_code == 200, dash_owner.content
        assert len(qctx) <= 32, f"HTTP dashboard exceeded query ceiling: {len(qctx)}"

        m = dash_owner.data["metrics"]
        assert m["total_non_draft_projects"] == 2
        assert m["active_projects_count"] == 1
        assert m["completed_projects_count"] == 1
        assert m["project_completion_rate_percent"] == "50.00"
        assert m["projects_by_type"] == {
            "faculty_research": 1,
            "student_project": 1,
            "innovation": 0,
        }
        assert m["overdue_milestones_count"] == 1
        assert m["open_pending_milestones_count"] == 1
        assert m["delayed_projects_count"] == 1
        assert m["faculty_participation_count"] == 2  # PI + guide
        assert m["student_participation_count"] == 1
        assert m["funding"] == {
            "currency": "INR",
            "allocated_amount_paise": 100000,
            "disbursed_paise": 55000,  # 60000 - 5000 refund
            "spent_paise": 25000,
            "remaining_allocated_paise": 75000,
            "cash_in_hand_paise": 30000,  # 55000 - 25000
            "utilization_percent": "25.00",
        }
        assert m["publications"] == {"verified_count": 1, "submitted_pending_count": 0}
        assert m["patents"]["verified_total_count"] == 1
        assert m["patents"]["verified_by_status"]["GRANTED"] == 1
        assert m["prototypes"] == {
            "total": 1,
            "in_build": 0,
            "tested": 0,
            "demonstrated": 1,
        }
        assert m["completed_project_outcomes_count"] == 1

        # PG16 date-windowed & filtered SQL execution verification
        dash_win = cl_owner.get(
            f"/api/v1/researchops/dashboard/?date_from=2025-01-01&date_to=2027-12-31"
            f"&campus_id={c1.id}&department_id={d1.id}&currency=INR"
        )
        assert dash_win.status_code == 200, dash_win.content
        assert dash_win.data["metrics"]["total_non_draft_projects"] == 2
        assert dash_win.data["metrics"]["funding"]["disbursed_paise"] == 55000
        assert dash_win.data["metrics"]["prototypes"]["demonstrated"] == 1

        dash_ptype = cl_owner.get(
            "/api/v1/researchops/dashboard/?date_from=2026-01-01"
            f"&project_type={ResearchProjectType.FACULTY_RESEARCH}"
        )
        assert dash_ptype.status_code == 200, dash_ptype.content
        assert dash_ptype.data["metrics"]["total_non_draft_projects"] == 1

        # Foreign / out-of-scope campus_id returns 200 zeros (never 403/404)
        dash_foreign = cl_hod1.get(f"/api/v1/researchops/dashboard/?campus_id={cb.id}")
        assert dash_foreign.status_code == 200
        assert dash_foreign.data["metrics"]["total_non_draft_projects"] == 0
        assert dash_foreign.data["metrics"]["funding"]["allocated_amount_paise"] == 0

        # FORCE RLS isolates Tenant B completely (unscoped ORM + relforcerowsecurity)
        with tenant_context(tenant_b.id):
            assert ResearchProject.objects.count() == 0
            assert StudentProfile.objects.count() == 0
            assert FacultyProfile.objects.count() == 0
            with connection.cursor() as cur:
                cur.execute(
                    """
                    SELECT relname, relrowsecurity, relforcerowsecurity
                    FROM pg_class
                    WHERE relname IN (
                        'research_projects',
                        'student_profiles',
                        'faculty_profiles'
                    )
                    """
                )
                rls_rows = {
                    row[0]: (bool(row[1]), bool(row[2])) for row in cur.fetchall()
                }
                assert rls_rows == {
                    "research_projects": (True, True),
                    "student_profiles": (True, True),
                    "faculty_profiles": (True, True),
                }

        # GRACE_PERIOD permits GET reads (200) while blocking writes (403)
        now_ts = timezone.now()
        with (
            platform_admin_db_context(),
            transaction.atomic(using="platform_admin"),
        ):
            Subscription.objects.filter(id=sub_a.id).update(
                status=SubscriptionStatus.GRACE_PERIOD,
                starts_at=now_ts - timedelta(days=366),
                expires_at=now_ts - timedelta(days=1),
            )
        invalidate_subscription_cache(tenant_a.id)

        assert cl_owner.get("/api/v1/researchops/dashboard/").status_code == 200
        assert cl_owner.get("/api/v1/researchops/projects/").status_code == 200
        assert cl_owner.get("/api/v1/researchops/members/").status_code == 200
        assert (
            cl_owner.post(
                "/api/v1/researchops/student-profiles/",
                {
                    "department_id": str(d1.id),
                    "roll_number": "GRACE-1",
                    "full_name": "Grace Blocked",
                },
                format="json",
            ).status_code
            == 403
        )
