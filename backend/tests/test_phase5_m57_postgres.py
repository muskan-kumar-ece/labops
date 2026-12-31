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
from apps.core.exceptions import (
    PermissionDeniedDomainError,
    QuotaExceededError,
    ValidationDomainError,
)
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
from apps.outbox.models import OutboxEvent
from apps.permissions.auth_services import _create_session_for_user
from apps.permissions.catalog import ALL_TENANT_CANONICAL_CODES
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
    InnovationProject,
    Patent,
    ProjectStatusHistory,
    PrototypeRecord,
    Publication,
    ResearchMilestone,
    ResearchProject,
    ResearchProjectMember,
    StudentProfile,
)
from apps.researchops.services import (
    add_project_member,
    assign_project_guide,
    create_faculty_profile,
    create_project_milestone,
    create_research_funding,
    create_research_project,
    create_student_profile,
    get_faculty_profile,
    get_researchops_dashboard_summary,
    get_student_profile_detail,
    list_faculty_profiles,
    list_research_projects,
    list_student_profiles,
    preflight_research_project_create,
    record_funding_transaction,
    update_faculty_profile,
    update_student_profile,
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
            SubscriptionEntitlement.objects.update_or_create(
                tenant_id=tenant_a.id,
                subscription=sub_a,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
                defaults={"limit_value": 2, "is_unlimited": False},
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
        # GOV-004 P7.2 Stage 2: INNOVATION DRAFT & PROPOSED succeed (201)
        # against max_innovation_projects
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

        inn_proposed = cl_owner.post(
            "/api/v1/researchops/projects/",
            {
                "project_type": ResearchProjectType.INNOVATION,
                "department_id": str(d1.id),
                "project_code": "INN-57-02",
                "title": "Proposed Innovation",
                "status": ResearchProjectStatus.PROPOSED,
                "innovation": {
                    "problem_statement": "Grid edge relay",
                    "trl_level": 4,
                    "incubation_stage": IncubationStage.PROTOTYPING,
                    "target_sector": "Energy",
                },
            },
            format="json",
        )
        assert inn_proposed.status_code == 201, inn_proposed.content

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
            owner_perms = frozenset(ALL_TENANT_CANONICAL_CODES)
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
            assert dash_svc.metrics.total_non_draft_projects == 3

        with CaptureQueriesContext(connection) as qctx:
            dash_owner = cl_owner.get("/api/v1/researchops/dashboard/")
        assert dash_owner.status_code == 200, dash_owner.content
        assert len(qctx) <= 32, f"HTTP dashboard exceeded query ceiling: {len(qctx)}"

        m = dash_owner.data["metrics"]
        assert m["total_non_draft_projects"] == 3
        assert m["active_projects_count"] == 1
        assert m["completed_projects_count"] == 1
        assert m["project_completion_rate_percent"] == "50.00"
        assert m["projects_by_type"] == {
            "faculty_research": 1,
            "student_project": 1,
            "innovation": 1,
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
            "/api/v1/researchops/dashboard/?date_from=2025-01-01&date_to=2027-12-31"
            f"&campus_id={c1.id}&department_id={d1.id}&currency=INR"
        )
        assert dash_win.status_code == 200, dash_win.content
        assert dash_win.data["metrics"]["total_non_draft_projects"] == 3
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

    def test_m57_pg16_owned_only_placement_and_student_pii_service_boundaries(
        self,
    ) -> None:
        """Verify PG16 OWNED_ONLY placement locks and service-level student PII ban."""
        expected_db = assert_disposable_postgres_test_environment(
            check_live_db_name=True
        )
        assert_live_connections_are_disposable_test_db(
            {alias: connections[alias] for alias in ("default", "platform_admin")},
            expected_test_db_name=expected_db,
        )

        tag = generate_uuid7().hex[-10:]
        with platform_admin_db_context():
            tenant_a = Tenant.objects.create(
                name=f"M57 Remediate {tag}",
                slug=f"m57-rem-{tag}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name="Remediate Research Inst",
                billing_email=f"m57-rem-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M57 Remediate B {tag}",
                slug=f"m57-remb-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Remediate Beta College",
                billing_email=f"m57-remb-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])

        sub_a, _ = provision_subscription_for_tenant(
            tenant_id=tenant_a.id, initial_status=SubscriptionStatus.ACTIVE
        )
        provision_subscription_for_tenant(
            tenant_id=tenant_b.id, initial_status=SubscriptionStatus.ACTIVE
        )
        with (
            platform_admin_db_context(),
            transaction.atomic(using="platform_admin"),
        ):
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

        def _mk_user(prefix: str, full_name: str, *, mfa: bool = False) -> User:
            u = User.objects.create_user(
                email=f"m57-r-{prefix}-{tag}@labops.internal",
                password="UserPass!2026",
                full_name=full_name,
            )
            if mfa:
                u.mfa_enabled = True
                u.save(update_fields=["mfa_enabled"])
            self._cleanup_users.append(u.id)
            return u

        u_owner = _mk_user("owner", "Inst Owner", mfa=True)
        u_own_in = _mk_user("ownin", "Dr. Owned In")
        u_own_oos = _mk_user("ownoos", "Dr. Owned OOS")
        u_fac_d2 = _mk_user("facd2", "Dr. Colleague D2")
        u_b = _mk_user("tb", "Tenant B Owner", mfa=True)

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
            own_role = Role.objects.create(
                tenant_id=tenant_a.id,
                slug=f"owned_prof_{tag[:6]}",
                name="Owned Profile Researcher",
                default_scope=ScopeLevel.OWNED_ONLY,
            )
            for code in (
                "researchops.profiles.manage",
                "researchops.students.manage",
                "researchops.projects.view",
                "researchops.projects.create",
                "researchops.projects.update",
            ):
                RolePermission.objects.create(
                    tenant_id=tenant_a.id,
                    role_id=own_role.id,
                    permission=Permission.objects.get(code=code),
                )
            m_owner = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_owner,
                employee_code="OWN-01",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.TENANT,
            )
            m_own_in = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_own_in,
                employee_code="OWN-IN",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.OWNED_ONLY,
            )
            m_own_oos = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_own_oos,
                employee_code="OWN-OOS",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.OWNED_ONLY,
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
            for m_obj, r_id in (
                (m_owner, roles_a["institution_owner"].id),
                (m_own_in, own_role.id),
                (m_own_oos, own_role.id),
                (m_fac_d2, roles_a["faculty_member"].id),
            ):
                MembershipRole.objects.create(
                    tenant_id=tenant_a.id, membership_id=m_obj.id, role_id=r_id
                )

        with tenant_context(tenant_b.id):
            roles_b = seed_tenant_default_roles(tenant_id=tenant_b.id).roles_by_slug
            cb = Campus.objects.create(
                tenant_id=tenant_b.id, name="B Campus", code="BCAMP", is_default=True
            )
            db = Department.objects.create(
                tenant_id=tenant_b.id, campus_id=cb.id, name="B Dept", code="BDEPT"
            )
            m_b = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=u_b,
                employee_code="TB-01",
                primary_campus_id=cb.id,
                primary_department_id=db.id,
                scope_level=ScopeLevel.TENANT,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership_id=m_b.id,
                role_id=roles_b["institution_owner"].id,
            )

        cl_own_in = _auth_client_for_member(
            user=u_own_in, tenant_id=tenant_a.id, membership=m_own_in
        )
        cl_own_oos = _auth_client_for_member(
            user=u_own_oos, tenant_id=tenant_a.id, membership=m_own_oos
        )

        with tenant_context(tenant_a.id):
            owner_scope = ScopeResolver(m_owner)
            owner_perms = frozenset(ALL_TENANT_CANONICAL_CODES)

            # Create:
            # 1) m_own_in's faculty profile in-scope (c1, d1)
            # 2) m_own_oos's faculty profile placed outside caller placement (c2, d2)
            # 3) m_fac_d2's faculty profile placed outside placement (c2, d2)
            fp_in = create_faculty_profile(
                tenant_id=tenant_a.id,
                membership_id=m_own_in.id,
                department_id=d1.id,
                designation="Assistant Professor",
                scope=owner_scope,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )
            fp_oos = create_faculty_profile(
                tenant_id=tenant_a.id,
                membership_id=m_own_oos.id,
                department_id=d2.id,
                designation="Professor Out-of-Scope",
                scope=owner_scope,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )
            fp_d2 = create_faculty_profile(
                tenant_id=tenant_a.id,
                membership_id=m_fac_d2.id,
                department_id=d2.id,
                designation="Partner Faculty D2",
                scope=owner_scope,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )

            # Create projects owned by m_own_in and m_own_oos in d1, and attach
            # m_fac_d2 (placed in d2) + students in d1 & d2 to m_own_in's project.
            p_in = create_research_project(
                tenant_id=tenant_a.id,
                department_id=d1.id,
                project_code=f"OWN-IN-{tag[:4]}",
                title="In-Scope Owned Research",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_own_in.id,
                status=ResearchProjectStatus.PROPOSED,
                scope=ScopeResolver(m_own_in),
                caller_permissions={"researchops.projects.create"},
                actor_user_id=u_own_in.id,
                actor_membership_id=m_own_in.id,
            ).project
            create_research_project(
                tenant_id=tenant_a.id,
                department_id=d1.id,
                project_code=f"OWN-OOS-{tag[:4]}",
                title="Out-of-Scope Owned Faculty Project",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_own_oos.id,
                status=ResearchProjectStatus.PROPOSED,
                scope=ScopeResolver(m_own_oos),
                caller_permissions={"researchops.projects.create"},
                actor_user_id=u_own_oos.id,
                actor_membership_id=m_own_oos.id,
            )

            add_project_member(
                tenant_id=tenant_a.id,
                project_id=p_in.id,
                membership_id=m_fac_d2.id,
                member_role=ProjectMemberRole.CO_PI,
                scope=owner_scope,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )
            assign_project_guide(
                tenant_id=tenant_a.id,
                project_id=p_in.id,
                guide_membership_id=m_fac_d2.id,
                guide_role=GuideRole.PRIMARY_GUIDE,
                scope=owner_scope,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )

            stu_d1_in = create_student_profile(
                tenant_id=tenant_a.id,
                department_id=d1.id,
                roll_number=f"24IN-{tag[:4]}",
                full_name="In Placement Student",
                scope=owner_scope,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )
            stu_d2_oos = create_student_profile(
                tenant_id=tenant_a.id,
                department_id=d2.id,
                roll_number=f"24OOS-{tag[:4]}",
                full_name="Out Placement Linked Student",
                scope=owner_scope,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )
            stu_d1_unlinked = create_student_profile(
                tenant_id=tenant_a.id,
                department_id=d1.id,
                roll_number=f"24UNL-{tag[:4]}",
                full_name="Unlinked Same Dept Student",
                scope=owner_scope,
                caller_permissions=owner_perms,
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )
            # Legacy row holding existing DB contact PII must remain immutable via API
            stu_legacy = StudentProfile.objects.create(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                membership_id=None,
                roll_number=f"24LEG-{tag[:4]}",
                full_name="Legacy Contact Row",
                email=f"legacy-{tag}@univ.edu",
                phone="+91-9876543210",
                status=StudentProfileStatus.ACTIVE,
            )
            for s_obj in (stu_d1_in, stu_d2_oos):
                add_project_member(
                    tenant_id=tenant_a.id,
                    project_id=p_in.id,
                    student_profile_id=s_obj.id,
                    member_role=ProjectMemberRole.TEAM_MEMBER,
                    scope=owner_scope,
                    caller_permissions=owner_perms,
                    actor_user_id=u_owner.id,
                    actor_membership_id=m_owner.id,
                )

            # Service-level GOV-024 PII rejection + legacy row preservation on PG16
            stu_count_before = StudentProfile.objects.for_tenant(tenant_a.id).count()
            audit_count_before = AuditLog.objects.for_tenant(tenant_a.id).count()
            for blocked_pii in (
                {"email": "blocked@univ.edu"},
                {"email": ""},
                {"email": None},
                {"phone": "+919988776655"},
                {"phone": ""},
                {"phone": None},
                {"email": "both@univ.edu", "phone": "+919988776655"},
            ):
                with pytest.raises(ValidationDomainError, match="GOV-024"):
                    create_student_profile(
                        tenant_id=tenant_a.id,
                        department_id=d1.id,
                        roll_number=f"24NO-{tag[:4]}",
                        full_name="Should Fail Service",
                        scope=owner_scope,
                        caller_permissions=owner_perms,
                        actor_user_id=u_owner.id,
                        actor_membership_id=m_owner.id,
                        **blocked_pii,
                    )
                with pytest.raises(ValidationDomainError, match="GOV-024"):
                    update_student_profile(
                        tenant_id=tenant_a.id,
                        student_profile_id=stu_legacy.id,
                        full_name="Attempt Mutate Legacy",
                        scope=owner_scope,
                        caller_permissions=owner_perms,
                        actor_user_id=u_owner.id,
                        actor_membership_id=m_owner.id,
                        **blocked_pii,
                    )
            assert (
                StudentProfile.objects.for_tenant(tenant_a.id).count()
                == stu_count_before
            )
            assert (
                AuditLog.objects.for_tenant(tenant_a.id).count() == audit_count_before
            )
            stu_legacy.refresh_from_db()
            assert stu_legacy.email == f"legacy-{tag}@univ.edu"
            assert stu_legacy.phone == "+91-9876543210"
            assert stu_legacy.full_name == "Legacy Contact Row"

            # Service-level OWNED_ONLY placement checks
            scope_own_in = ScopeResolver(m_own_in)
            scope_own_oos = ScopeResolver(m_own_oos)
            own_in_perms = frozenset(
                {
                    "researchops.profiles.manage",
                    "researchops.students.manage",
                    "researchops.projects.view",
                }
            )
            assert [
                p.id
                for p in list_faculty_profiles(
                    tenant_id=tenant_a.id,
                    scope=scope_own_in,
                    caller_permissions=own_in_perms,
                )
            ] == [fp_in.id]
            assert (
                list_faculty_profiles(
                    tenant_id=tenant_a.id,
                    scope=scope_own_oos,
                    caller_permissions=own_in_perms,
                )
                == []
            )
            assert (
                list_faculty_profiles(
                    tenant_id=tenant_a.id,
                    scope=scope_own_oos,
                    caller_permissions=own_in_perms,
                    campus_id=c2.id,
                    department_id=d2.id,
                )
                == []
            )
            with pytest.raises(PermissionDeniedDomainError):
                get_faculty_profile(
                    tenant_id=tenant_a.id,
                    profile_id=fp_oos.id,
                    scope=scope_own_oos,
                    caller_permissions=own_in_perms,
                )
            with pytest.raises(PermissionDeniedDomainError):
                update_faculty_profile(
                    tenant_id=tenant_a.id,
                    profile_id=fp_oos.id,
                    designation="Service Bypass",
                    scope=scope_own_oos,
                    caller_permissions=own_in_perms,
                    actor_user_id=u_own_oos.id,
                    actor_membership_id=m_own_oos.id,
                )
            with pytest.raises(PermissionDeniedDomainError):
                get_faculty_profile(
                    tenant_id=tenant_a.id,
                    profile_id=fp_d2.id,
                    scope=scope_own_in,
                    caller_permissions=own_in_perms,
                )
            assert [
                s.id
                for s in list_student_profiles(
                    tenant_id=tenant_a.id,
                    scope=scope_own_in,
                    caller_permissions=own_in_perms,
                )
            ] == [stu_d1_in.id]
            with pytest.raises(PermissionDeniedDomainError):
                get_student_profile_detail(
                    tenant_id=tenant_a.id,
                    student_profile_id=stu_d2_oos.id,
                    scope=scope_own_in,
                    caller_permissions=own_in_perms,
                )

        # HTTP endpoint verification on PG16: list, detail, query param tampering, PATCH
        # 1. Faculty in-scope vs out-of-scope placement & project collaborator
        fac_in_list = cl_own_in.get("/api/v1/researchops/faculty-profiles/")
        assert fac_in_list.status_code == 200
        assert [r["id"] for r in fac_in_list.data["results"]] == [str(fp_in.id)]
        fac_in_det = cl_own_in.get(f"/api/v1/researchops/faculty-profiles/{fp_in.id}/")
        assert fac_in_det.status_code == 200
        # Query parameter manipulation cannot bypass placement
        fac_tamper = cl_own_in.get(
            f"/api/v1/researchops/faculty-profiles/?campus_id={c2.id}&department_id={d2.id}"
        )
        assert fac_tamper.status_code == 200 and fac_tamper.data["results"] == []

        # Out-of-scope own faculty profile (c2, d2) invisible to list/query & 403 detail
        fac_oos_list = cl_own_oos.get("/api/v1/researchops/faculty-profiles/")
        assert fac_oos_list.status_code == 200 and fac_oos_list.data["results"] == []
        fac_oos_tamper = cl_own_oos.get(
            f"/api/v1/researchops/faculty-profiles/?campus_id={c2.id}&department_id={d2.id}"
        )
        assert (
            fac_oos_tamper.status_code == 200 and fac_oos_tamper.data["results"] == []
        )
        assert (
            cl_own_oos.get(
                f"/api/v1/researchops/faculty-profiles/{fp_oos.id}/"
            ).status_code
            == 403
        )
        assert (
            cl_own_oos.patch(
                f"/api/v1/researchops/faculty-profiles/{fp_oos.id}/",
                {"designation": "Bypass"},
                format="json",
            ).status_code
            == 403
        )
        # Out-of-placement faculty collaborator (d2) on authorized project -> 403
        assert (
            cl_own_in.get(
                f"/api/v1/researchops/faculty-profiles/{fp_d2.id}/"
            ).status_code
            == 403
        )

        # 2. Student in-scope vs out-of-scope placement (both on m_own_in's project)
        stu_list = cl_own_in.get("/api/v1/researchops/student-profiles/")
        assert stu_list.status_code == 200
        assert [r["id"] for r in stu_list.data["results"]] == [str(stu_d1_in.id)]
        assert (
            cl_own_in.get(
                f"/api/v1/researchops/student-profiles/{stu_d1_in.id}/"
            ).status_code
            == 200
        )
        # Query parameter manipulation cannot retrieve out-of-placement linked student
        stu_tamper = cl_own_in.get(
            f"/api/v1/researchops/student-profiles/?campus_id={c2.id}&department_id={d2.id}"
        )
        assert stu_tamper.status_code == 200 and stu_tamper.data["results"] == []
        # Linked out-of-placement & unlinked same-dept student return 403 on detail
        assert (
            cl_own_in.get(
                f"/api/v1/researchops/student-profiles/{stu_d2_oos.id}/"
            ).status_code
            == 403
        )
        assert (
            cl_own_in.patch(
                f"/api/v1/researchops/student-profiles/{stu_d2_oos.id}/",
                {"program": "Bypass Placement"},
                format="json",
            ).status_code
            == 403
        )
        assert (
            cl_own_in.get(
                f"/api/v1/researchops/student-profiles/{stu_d1_unlinked.id}/"
            ).status_code
            == 403
        )

        # 3. Tenant B FORCE RLS isolation holds across all related models
        with tenant_context(tenant_b.id):
            assert FacultyProfile.objects.count() == 0
            assert StudentProfile.objects.count() == 0
            assert ResearchProject.objects.count() == 0

    def test_m57_pg16_owned_only_project_create_placement_and_idempotency(
        self,
    ) -> None:
        """Verify PG16 FORCE RLS OWNED_ONLY project creation placement & replay lock."""
        tag = uuid.uuid4().hex[:8]
        with platform_admin_db_context():
            tenant_a = Tenant.objects.create(
                name=f"M57 ProjRem Alpha {tag}",
                slug=f"m57-projrem-a-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="ProjRem Alpha Univ",
                billing_email=f"m57-pa-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M57 ProjRem Beta {tag}",
                slug=f"m57-projrem-b-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="ProjRem Beta College",
                billing_email=f"m57-pb-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])

        sub_a, _ = provision_subscription_for_tenant(
            tenant_id=tenant_a.id, initial_status=SubscriptionStatus.ACTIVE
        )
        provision_subscription_for_tenant(
            tenant_id=tenant_b.id, initial_status=SubscriptionStatus.ACTIVE
        )
        with (
            platform_admin_db_context(),
            transaction.atomic(using="platform_admin"),
        ):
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
            SubscriptionEntitlement.objects.update_or_create(
                tenant_id=tenant_a.id,
                subscription=sub_a,
                entitlement_key=EntitlementKey.MAX_INNOVATION_PROJECTS,
                defaults={"limit_value": 1, "is_unlimited": False},
            )

        def _mk_user(prefix: str, full_name: str, *, mfa: bool = False) -> User:
            u = User.objects.create_user(
                email=f"m57-pr-{prefix}-{tag}@labops.internal",
                password="ProjRemPass!2026",
                full_name=full_name,
            )
            if mfa:
                u.mfa_enabled = True
                u.save(update_fields=["mfa_enabled"])
            self._cleanup_users.append(u.id)
            return u

        u_owner = _mk_user("owner", "Inst Owner", mfa=True)
        u_own = _mk_user("own", "Dr. Owned Creator")
        u_own_empty = _mk_user("ownempty", "Dr. Empty Placement")
        u_campus = _mk_user("campus", "Campus Dean")
        u_dept = _mk_user("dept", "Dept Lead")
        u_b = _mk_user("tb", "Tenant B Owner", mfa=True)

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
            d1_other = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="EEE", code="EEE"
            )
            d2 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c2.id, name="CSE", code="CSE"
            )
            own_role = Role.objects.create(
                tenant_id=tenant_a.id,
                slug=f"owned_proj_{tag[:6]}",
                name="Owned Project Creator",
                default_scope=ScopeLevel.OWNED_ONLY,
            )
            campus_role = Role.objects.create(
                tenant_id=tenant_a.id,
                slug=f"campus_proj_{tag[:6]}",
                name="Campus Project Creator",
                default_scope=ScopeLevel.CAMPUS,
            )
            dept_role = Role.objects.create(
                tenant_id=tenant_a.id,
                slug=f"dept_proj_{tag[:6]}",
                name="Dept Project Creator",
                default_scope=ScopeLevel.DEPARTMENT,
            )
            for role_obj in (own_role, campus_role, dept_role):
                for code in (
                    "researchops.projects.view",
                    "researchops.projects.create",
                    "researchops.projects.update",
                ):
                    RolePermission.objects.create(
                        tenant_id=tenant_a.id,
                        role_id=role_obj.id,
                        permission=Permission.objects.get(code=code),
                    )
            m_owner = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_owner,
                employee_code="OWNR-01",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.TENANT,
            )
            m_own = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_own,
                employee_code="OWN-C1D1",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.OWNED_ONLY,
            )
            m_own_empty = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_own_empty,
                employee_code="OWN-EMPTY",
                primary_campus_id=None,
                primary_department_id=None,
                scope_level=ScopeLevel.OWNED_ONLY,
            )
            m_campus = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_campus,
                employee_code="CAMP-C1",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.CAMPUS,
                scoped_campus_ids=[str(c1.id)],
                scoped_department_ids=[str(d1.id)],
            )
            m_dept = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_dept,
                employee_code="DEPT-D1",
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scope_level=ScopeLevel.DEPARTMENT,
                scoped_campus_ids=[str(c1.id)],
                scoped_department_ids=[str(d1.id)],
            )
            for m_obj, r_id in (
                (m_owner, roles_a["institution_owner"].id),
                (m_own, own_role.id),
                (m_own_empty, own_role.id),
                (m_campus, campus_role.id),
                (m_dept, dept_role.id),
            ):
                MembershipRole.objects.create(
                    tenant_id=tenant_a.id, membership_id=m_obj.id, role_id=r_id
                )

        with tenant_context(tenant_b.id):
            roles_b = seed_tenant_default_roles(tenant_id=tenant_b.id).roles_by_slug
            cb = Campus.objects.create(
                tenant_id=tenant_b.id, name="B Campus", code="BCAMP", is_default=True
            )
            db = Department.objects.create(
                tenant_id=tenant_b.id, campus_id=cb.id, name="B Dept", code="BDEPT"
            )
            m_b = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=u_b,
                employee_code="TB-01",
                primary_campus_id=cb.id,
                primary_department_id=db.id,
                scope_level=ScopeLevel.TENANT,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership_id=m_b.id,
                role_id=roles_b["institution_owner"].id,
            )

        cl_own = _auth_client_for_member(
            user=u_own, tenant_id=tenant_a.id, membership=m_own
        )
        cl_own_empty = _auth_client_for_member(
            user=u_own_empty, tenant_id=tenant_a.id, membership=m_own_empty
        )
        cl_campus = _auth_client_for_member(
            user=u_campus, tenant_id=tenant_a.id, membership=m_campus
        )
        cl_dept = _auth_client_for_member(
            user=u_dept, tenant_id=tenant_a.id, membership=m_dept
        )
        cl_owner = _auth_client_for_member(
            user=u_owner, tenant_id=tenant_a.id, membership=m_owner
        )

        # 1. OWNED_ONLY creates project inside authorized placement (c1, d1)
        idem_key = f"pg16-own-key-{tag}"
        r_ok = cl_own.post(
            "/api/v1/researchops/projects/",
            {
                "project_type": ResearchProjectType.FACULTY_RESEARCH,
                "campus_id": str(c1.id),
                "department_id": str(d1.id),
                "project_code": f"OWN-PG-OK-{tag[:4]}",
                "title": "Authorized Campus1 Dept1 Project",
                "principal_investigator_id": str(m_own.id),
                "status": ResearchProjectStatus.DRAFT,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=idem_key,
        )
        assert r_ok.status_code == 201, r_ok.content
        ok_proj_id = uuid.UUID(r_ok.data["id"])

        # Same user, same placement, same Idempotency-Key replays cleanly (201)
        r_ok_replay = cl_own.post(
            "/api/v1/researchops/projects/",
            {
                "project_type": ResearchProjectType.FACULTY_RESEARCH,
                "campus_id": str(c1.id),
                "department_id": str(d1.id),
                "project_code": f"OWN-PG-OK-{tag[:4]}",
                "title": "Authorized Campus1 Dept1 Project",
                "principal_investigator_id": str(m_own.id),
                "status": ResearchProjectStatus.DRAFT,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=idem_key,
        )
        assert r_ok_replay.status_code == 201
        assert r_ok_replay.headers.get("X-Idempotent-Replay") == "true"

        with tenant_context(tenant_a.id):
            proj_count_baseline = ResearchProject.objects.for_tenant(
                tenant_a.id
            ).count()
            aud_count_baseline = AuditLog.objects.for_tenant(tenant_a.id).count()

        # 2. Cross-campus & same-campus foreign-department creation blocked via API
        # (including nonexistent foreign UUID -> identical 403, no 404 enum leak)
        for bad_payload in (
            {
                "project_type": ResearchProjectType.STUDENT_PROJECT,
                "campus_id": str(c2.id),
                "department_id": str(d2.id),
                "project_code": f"OWN-X-CAMP-{tag[:4]}",
                "title": "Cross Campus Blocked",
            },
            {
                "project_type": ResearchProjectType.STUDENT_PROJECT,
                "department_id": str(d2.id),
                "project_code": f"OWN-X-IMPLICIT-{tag[:4]}",
                "title": "Cross Campus Implicit Blocked",
            },
            {
                "project_type": ResearchProjectType.STUDENT_PROJECT,
                "campus_id": str(c1.id),
                "department_id": str(d1_other.id),
                "project_code": f"OWN-SAME-C-D2-{tag[:4]}",
                "title": "Same Campus Foreign Dept Blocked",
            },
            {
                "project_type": ResearchProjectType.STUDENT_PROJECT,
                "campus_id": str(c2.id),
                "department_id": str(d1.id),
                "project_code": f"OWN-BAD-CAMPUS-{tag[:4]}",
                "title": "Authorized Dept Foreign Campus Blocked",
            },
            {
                "project_type": ResearchProjectType.STUDENT_PROJECT,
                "department_id": str(generate_uuid7()),
                "project_code": f"OWN-GHOST-UUID-{tag[:4]}",
                "title": "Foreign Nonexistent UUID Blocked",
            },
        ):
            r_blk = cl_own.post(
                "/api/v1/researchops/projects/",
                bad_payload,
                format="json",
            )
            assert r_blk.status_code == 403

        # 3. Empty campus/department authorization fails closed on both API & service
        r_empty = cl_own_empty.post(
            "/api/v1/researchops/projects/",
            {
                "project_type": ResearchProjectType.STUDENT_PROJECT,
                "campus_id": str(c1.id),
                "department_id": str(d1.id),
                "project_code": f"OWN-EMP-{tag[:4]}",
                "title": "Empty Placement Blocked",
            },
            format="json",
        )
        assert r_empty.status_code == 403

        # 4. Direct service invocation (bypassing API serializer & preflight) blocked
        with tenant_context(tenant_a.id):
            scope_own = ScopeResolver(m_own)
            scope_own_empty = ScopeResolver(m_own_empty)
            own_perms = frozenset({"researchops.projects.create"})

            for srv_kwargs in (
                {"campus_id": c2.id, "department_id": d2.id},
                {"campus_id": None, "department_id": d2.id},
                {"campus_id": c1.id, "department_id": d1_other.id},
                {"campus_id": c2.id, "department_id": d1.id},
            ):
                with pytest.raises(PermissionDeniedDomainError):
                    preflight_research_project_create(
                        tenant_id=tenant_a.id,
                        project_type=ResearchProjectType.STUDENT_PROJECT,
                        scope=scope_own,
                        caller_permissions=own_perms,
                        actor_membership_id=m_own.id,
                        **srv_kwargs,
                    )
                with pytest.raises(PermissionDeniedDomainError):
                    create_research_project(
                        tenant_id=tenant_a.id,
                        project_code=f"SRV-BLK-{uuid.uuid4().hex[:6]}",
                        title="Direct Service Bypass Blocked",
                        project_type=ResearchProjectType.STUDENT_PROJECT,
                        scope=scope_own,
                        caller_permissions=own_perms,
                        actor_user_id=u_own.id,
                        actor_membership_id=m_own.id,
                        **srv_kwargs,
                    )

            with pytest.raises(PermissionDeniedDomainError):
                create_research_project(
                    tenant_id=tenant_a.id,
                    campus_id=c1.id,
                    department_id=d1.id,
                    project_code=f"SRV-EMP-{tag[:4]}",
                    title="Empty Scope Service Blocked",
                    project_type=ResearchProjectType.STUDENT_PROJECT,
                    scope=scope_own_empty,
                    caller_permissions=own_perms,
                    actor_user_id=u_own_empty.id,
                    actor_membership_id=m_own_empty.id,
                )

            # Inconsistent campus/dept pair even when caller holds multi-location set
            m_own.scoped_campus_ids = [str(c1.id), str(c2.id)]
            m_own.scoped_department_ids = [str(d1.id), str(d2.id)]
            scope_own_multi = ScopeResolver(m_own)
            with pytest.raises(PermissionDeniedDomainError):
                preflight_research_project_create(
                    tenant_id=tenant_a.id,
                    campus_id=c2.id,
                    department_id=d1.id,
                    project_type=ResearchProjectType.STUDENT_PROJECT,
                    scope=scope_own_multi,
                    caller_permissions=own_perms,
                    actor_membership_id=m_own.id,
                )
            with pytest.raises(PermissionDeniedDomainError):
                create_research_project(
                    tenant_id=tenant_a.id,
                    campus_id=c2.id,
                    department_id=d1.id,
                    project_code=f"SRV-MIS-{tag[:4]}",
                    title="Inconsistent Campus Dept Service Blocked",
                    project_type=ResearchProjectType.STUDENT_PROJECT,
                    scope=scope_own_multi,
                    caller_permissions=own_perms,
                    actor_user_id=u_own.id,
                    actor_membership_id=m_own.id,
                )
            m_own.refresh_from_db()

            assert ResearchProject.objects.for_tenant(tenant_a.id).count() == (
                proj_count_baseline
            )
            assert (
                AuditLog.objects.for_tenant(tenant_a.id).count() == aud_count_baseline
            )

        # 5. Reassign m_own placement from (c1, d1) -> (c2, d2); replaying the exact
        # same Idempotency-Key for (c1, d1) MUST return 403 WITHOUT replaying 201 data!
        with tenant_context(tenant_a.id):
            Membership.objects.filter(tenant_id=tenant_a.id, id=m_own.id).update(
                primary_campus_id=c2.id,
                primary_department_id=d2.id,
                scoped_campus_ids=[],
                scoped_department_ids=[],
            )
            m_own.refresh_from_db()

        r_stale_replay = cl_own.post(
            "/api/v1/researchops/projects/",
            {
                "project_type": ResearchProjectType.FACULTY_RESEARCH,
                "campus_id": str(c1.id),
                "department_id": str(d1.id),
                "project_code": f"OWN-PG-OK-{tag[:4]}",
                "title": "Authorized Campus1 Dept1 Project",
                "principal_investigator_id": str(m_own.id),
                "status": ResearchProjectStatus.DRAFT,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=idem_key,
        )
        assert r_stale_replay.status_code == 403
        assert "X-Idempotent-Replay" not in r_stale_replay
        assert str(ok_proj_id) not in str(r_stale_replay.content)

        # Same key + tampered payload -> STILL 403 before 422 mismatch oracle!
        r_stale_tamper = cl_own.post(
            "/api/v1/researchops/projects/",
            {
                "project_type": ResearchProjectType.STUDENT_PROJECT,
                "campus_id": str(c1.id),
                "department_id": str(d1.id),
                "project_code": f"OWN-DIFF-{tag[:4]}",
                "title": "Tampered Replay Oracle",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=idem_key,
        )
        assert r_stale_tamper.status_code == 403

        # 6. Scope compatibility + ownership-based project read visibility preserved
        r_camp_ok = cl_campus.post(
            "/api/v1/researchops/projects/",
            {
                "project_type": ResearchProjectType.STUDENT_PROJECT,
                "campus_id": str(c1.id),
                "department_id": str(d1_other.id),
                "project_code": f"CAMP-OK-{tag[:4]}",
                "title": "Campus Scope Other Dept Allowed",
            },
            format="json",
        )
        assert r_camp_ok.status_code == 201, r_camp_ok.content

        r_dept_ok = cl_dept.post(
            "/api/v1/researchops/projects/",
            {
                "project_type": ResearchProjectType.STUDENT_PROJECT,
                "campus_id": str(c1.id),
                "department_id": str(d1.id),
                "project_code": f"DEPT-OK-{tag[:4]}",
                "title": "Dept Scope Allowed",
            },
            format="json",
        )
        assert r_dept_ok.status_code == 201, r_dept_ok.content

        # Attach m_own (now placed at c2, d2) as participant on c1/d1 project ->
        # OWNED_ONLY project read visibility remains ownership/participation-based!
        with tenant_context(tenant_a.id):
            owner_scope = ScopeResolver(m_owner)
            peer_d1_proj = create_research_project(
                tenant_id=tenant_a.id,
                campus_id=c1.id,
                department_id=d1.id,
                project_code=f"PEER-C1D1-{tag[:4]}",
                title="Peer C1 D1 Project",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                scope=owner_scope,
                caller_permissions=frozenset(ALL_TENANT_CANONICAL_CODES),
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            ).project
            add_project_member(
                tenant_id=tenant_a.id,
                project_id=peer_d1_proj.id,
                membership_id=m_own.id,
                member_role=ProjectMemberRole.CO_PI,
                scope=owner_scope,
                caller_permissions=frozenset(ALL_TENANT_CANONICAL_CODES),
                actor_user_id=u_owner.id,
                actor_membership_id=m_owner.id,
            )
            visible_ids = {
                p.id
                for p in list_research_projects(
                    tenant_id=tenant_a.id,
                    scope=ScopeResolver(m_own),
                    caller_permissions=frozenset({"researchops.projects.view"}),
                )
            }
            assert {ok_proj_id, peer_d1_proj.id}.issubset(visible_ids)

        # 7. GOV-004 P7.2 Stage 2 Innovation regression on PG16: DRAFT & PROPOSED
        # in (c2, d2) succeed up to max_innovation_projects=1 (DRAFT exempt, 1st
        # PROPOSED allowed, 2nd PROPOSED hits quota)
        r_inn_draft = cl_own.post(
            "/api/v1/researchops/projects/",
            {
                "project_type": ResearchProjectType.INNOVATION,
                "campus_id": str(c2.id),
                "department_id": str(d2.id),
                "project_code": f"INN-OWN-DRF-{tag[:4]}",
                "title": "Owned In-Scope Innovation Draft",
                "status": ResearchProjectStatus.DRAFT,
                "innovation": {
                    "problem_statement": "Grid telemetry",
                    "trl_level": 2,
                    "incubation_stage": IncubationStage.IDEATION,
                    "target_sector": "Energy",
                },
            },
            format="json",
        )
        assert r_inn_draft.status_code == 201, r_inn_draft.content

        r_inn_prop = cl_own.post(
            "/api/v1/researchops/projects/",
            {
                "project_type": ResearchProjectType.INNOVATION,
                "campus_id": str(c2.id),
                "department_id": str(d2.id),
                "project_code": f"INN-OWN-PRP-{tag[:4]}",
                "title": "Owned In-Scope Non-Draft Innovation Allowed",
                "status": ResearchProjectStatus.PROPOSED,
                "innovation": {
                    "problem_statement": "Grid telemetry phase 2",
                    "trl_level": 3,
                    "incubation_stage": IncubationStage.PROTOTYPING,
                    "target_sector": "Energy",
                },
            },
            format="json",
        )
        assert r_inn_prop.status_code == 201, r_inn_prop.content

        with tenant_context(tenant_a.id), pytest.raises(QuotaExceededError):
            create_research_project(
                tenant_id=tenant_a.id,
                campus_id=c2.id,
                department_id=d2.id,
                project_code=f"INN-SRV-PRP-{tag[:4]}",
                title="Service Over-Quota Innovation Blocked",
                project_type=ResearchProjectType.INNOVATION,
                status=ResearchProjectStatus.PROPOSED,
                scope=ScopeResolver(m_own),
                caller_permissions=frozenset({"researchops.projects.create"}),
                actor_user_id=u_own.id,
                actor_membership_id=m_own.id,
            )

        # 8. FORCE RLS cross-tenant isolation holds (Tenant B sees 0 records)
        r_tb_create = cl_owner.get("/api/v1/researchops/projects/")
        assert r_tb_create.status_code == 200 and len(r_tb_create.data["results"]) >= 4
        with tenant_context(tenant_b.id):
            assert ResearchProject.objects.count() == 0
            assert InnovationProject.objects.count() == 0
            assert ProjectStatusHistory.objects.count() == 0
            assert ResearchProjectMember.objects.count() == 0
            assert (
                OutboxEvent.objects.filter(
                    event_type__startswith="researchops."
                ).count()
                == 0
            )
