"""Real PostgreSQL 16 HTTP API, RLS & concurrency tests for ResearchOps M5.3."""

from __future__ import annotations

import io
import threading
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
from django.db import (
    IntegrityError,
    connection,
    connections,
    transaction,
)
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserSession, UserStatus
from apps.audit.models import AuditLog
from apps.core.exceptions import (
    ResourceNotFoundDomainError,
    ValidationDomainError,
)
from apps.core.models import generate_uuid7
from apps.core.storage import ObjectStorageConfig
from apps.core.tenancy import tenant_context
from apps.documents.models import DocumentModule, FileRecord, FileUploadStatus
from apps.notifications.models import Notification, NotificationCategory
from apps.notifications.services import categorize_event_type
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
from apps.outbox.models import OutboxEvent, OutboxProcessingStatus
from apps.outbox.services import dispatch_outbox_batch
from apps.permissions.auth_services import _create_session_for_user
from apps.permissions.evaluator import ScopeResolver
from apps.permissions.models import MembershipRole, Permission, Role, RolePermission
from apps.permissions.role_services import seed_tenant_default_roles
from apps.researchops.enums import (
    GuideRole,
    ProjectDocumentType,
    ProjectMemberRole,
    ResearchMilestoneStatus,
    ResearchProjectStatus,
    ResearchProjectType,
)
from apps.researchops.exceptions import DuplicateResourceError
from apps.researchops.models import (
    FacultyProfile,
    ProjectDocument,
    ProjectGuide,
    ResearchMilestone,
    ResearchProjectMember,
)
from apps.researchops.services import (
    add_project_member,
    assign_project_guide,
    attach_project_document,
    create_faculty_profile,
    create_research_project,
    create_student_profile,
    require_eligible_faculty_guide,
)
from apps.subscriptions.models import Subscription, SubscriptionStatus
from apps.subscriptions.services import (
    invalidate_subscription_cache,
    provision_subscription_for_tenant,
)
from config.db_routers import platform_admin_db_context
from tests.db_safety import (
    assert_disposable_postgres_test_environment,
    assert_live_connections_are_disposable_test_db,
)


def _s3_test_cfg() -> ObjectStorageConfig:
    return ObjectStorageConfig(
        bucket_name="labops-m53-pg-test",
        region="ap-south-1",
        endpoint_url="",
        access_key_id="AKIA_M53_TEST",
        secret_access_key="SECRET_M53_TEST",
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
            user_agent="pytest-m53",
        )
    client = APIClient()
    client.cookies[ACCESS_COOKIE_NAME] = tokens.access_jwt
    return client


@pytest.mark.postgres_rls
class TestPhase5M53PostgresIntegration(TransactionTestCase):
    """Verify M5.3 API routes, DB constraints, FORCE RLS & concurrency under PG16."""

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
        tenant_ids = getattr(self, "_cleanup_tenants", [])
        user_ids = getattr(self, "_cleanup_users", [])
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

    def test_m53_pg16_api_teams_guides_documents_and_isolation(self) -> None:
        """Exercise full M5.3 HTTP API, FORCE RLS, DB XOR, shared docs & GOV-005."""
        tag = generate_uuid7().hex[-10:]
        today = timezone.localdate()

        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            OutboxEvent.objects.using("platform_admin").filter(
                processing_status__in=(
                    OutboxProcessingStatus.PENDING,
                    OutboxProcessingStatus.FAILED,
                )
            ).update(
                processing_status=OutboxProcessingStatus.PROCESSED,
                processed_at=timezone.now(),
            )
            tenant_a = Tenant.objects.create(
                name=f"M53 Univ Alpha {tag}",
                slug=f"m53-alpha-{tag}",
                institution_type=InstitutionType.MULTI_CAMPUS_UNIVERSITY,
                legal_name="Alpha Univ",
                billing_email=f"m53-a-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M53 Univ Beta {tag}",
                slug=f"m53-beta-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Beta College",
                billing_email=f"m53-b-{tag}@labops.internal",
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
                email=f"m53-{prefix}-{tag}@labops.internal",
                password="UserAPass!2026",
                full_name=full_name,
                mfa_enabled=mfa,
            )
            self._cleanup_users.append(u.id)
            return u

        u_adm = _mk_user("adm", "Tenant Admin", mfa=True)
        u_hod1 = _mk_user("hod1", "HOD Dept 1")
        u_coord_c1 = _mk_user("coord1", "Coordinator C1")
        u_fac1 = _mk_user("fac1", "Dr. Faculty One")
        u_fac2 = _mk_user("fac2", "Dr. Faculty Two")
        u_fac3 = _mk_user("fac3", "Dr. Faculty Three")
        u_fac4 = _mk_user("fac4", "Dr. Faculty Four")
        u_fac_no_prof = _mk_user("facnoprof", "Faculty No Profile")
        u_tech = _mk_user("tech", "Lab Tech User")
        u_own = _mk_user("own", "Dr. Owned Scope")
        u_view = _mk_user("view", "ReadOnly Viewer")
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
                tenant_id=tenant_a.id, name="South Campus", code="SOUTH"
            )
            d1 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="ECE", code="ECE"
            )
            d2 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c1.id, name="CSE", code="CSE"
            )
            d3 = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=c2.id, name="BIO", code="BIO"
            )

            m_adm = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_adm,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.TENANT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                designation="Dean Research",
            )
            m_hod1 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_hod1,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_department_ids=[str(d1.id)],
                designation="HOD ECE",
            )
            m_coord_c1 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_coord_c1,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.CAMPUS,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_campus_ids=[str(c1.id)],
                designation="Campus Coordinator",
            )
            m_fac1 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_fac1,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_department_ids=[str(d1.id)],
                designation="Associate Professor",
            )
            m_fac2 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_fac2,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d2.id,
                scoped_department_ids=[str(d2.id)],
                designation="Assistant Professor",
            )
            m_fac3 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_fac3,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_department_ids=[str(d1.id)],
                designation="Assistant Professor",
            )
            m_fac4 = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_fac4,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_department_ids=[str(d1.id)],
                designation="Professor",
            )
            m_fac_no_prof = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_fac_no_prof,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_department_ids=[str(d1.id)],
                designation="Faculty Without Profile",
            )
            m_tech = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_tech,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_department_ids=[str(d1.id)],
                designation="Senior Lab Technician",
            )
            m_own = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_own,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.OWNED_ONLY,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                designation="Project Collaborator",
            )
            m_view = Membership.objects.create(
                tenant_id=tenant_a.id,
                user=u_view,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=c1.id,
                primary_department_id=d1.id,
                scoped_department_ids=[str(d1.id)],
                designation="Research Auditor",
            )

            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_adm.id,
                role_id=roles_a["institution_admin"].id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_hod1.id,
                role_id=roles_a["department_head"].id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_coord_c1.id,
                role_id=roles_a["research_coordinator"].id,
            )
            for fac_m in (m_fac1, m_fac2, m_fac3, m_fac4, m_fac_no_prof, m_own):
                MembershipRole.objects.create(
                    tenant_id=tenant_a.id,
                    membership_id=fac_m.id,
                    role_id=roles_a["faculty_member"].id,
                )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_tech.id,
                role_id=roles_a["lab_technician"].id,
            )
            hod_profile_perms = frozenset(
                {"researchops.profiles.manage", "researchops.projects.approve"}
            )
            for fac_m, fac_dept_id in (
                (m_fac1, d1.id),
                (m_fac2, d2.id),
                (m_fac3, d1.id),
                (m_fac4, d1.id),
                (m_own, d1.id),
            ):
                create_faculty_profile(
                    tenant_id=tenant_a.id,
                    membership_id=fac_m.id,
                    department_id=fac_dept_id,
                    designation=fac_m.designation,
                    scope=ScopeResolver(m_adm),
                    caller_permissions=hod_profile_perms,
                    actor_user_id=u_adm.id,
                    actor_membership_id=m_adm.id,
                )

            # Custom read-only ResearchOps viewer role for permission boundary checks
            ro_view_role = Role.objects.create(
                tenant_id=tenant_a.id,
                slug=f"ro_viewer_{tag[:6]}",
                name="RO Project Viewer",
                default_scope=ScopeLevel.DEPARTMENT,
            )
            perm_view = Permission.objects.get(code="researchops.projects.view")
            RolePermission.objects.create(
                tenant_id=tenant_a.id, role_id=ro_view_role.id, permission=perm_view
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_view.id,
                role_id=ro_view_role.id,
            )

            stu_d1 = create_student_profile(
                tenant_id=tenant_a.id,
                department_id=d1.id,
                roll_number="23ECE101",
                full_name="Kavya Iyer",
                program="B.Tech ECE",
                scope=ScopeResolver(m_hod1),
                caller_permissions={"researchops.students.manage"},
                actor_user_id=u_hod1.id,
                actor_membership_id=m_hod1.id,
            )
            assert stu_d1.membership_id is None

            p1 = create_research_project(
                tenant_id=tenant_a.id,
                department_id=d1.id,
                project_code="M53-PRJ-01",
                title="6G RIS Channel Sounder",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                principal_investigator_id=m_hod1.id,
                status=ResearchProjectStatus.DRAFT,
                scope=ScopeResolver(m_hod1),
                caller_permissions={"researchops.projects.create"},
                actor_user_id=u_hod1.id,
                actor_membership_id=m_hod1.id,
            ).project
            p2 = create_research_project(
                tenant_id=tenant_a.id,
                department_id=d3.id,
                project_code="M53-PRJ-C2",
                title="South Campus Bio Sensor",
                project_type=ResearchProjectType.FACULTY_RESEARCH,
                principal_investigator_id=m_adm.id,
                status=ResearchProjectStatus.DRAFT,
                scope=ScopeResolver(m_adm),
                caller_permissions={"researchops.projects.create"},
                actor_user_id=u_adm.id,
                actor_membership_id=m_adm.id,
            ).project

            ms_p1 = ResearchMilestone.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=p1.id,
                title="SDR Bench Calibration",
                due_date=today + timedelta(days=20),
                status=ResearchMilestoneStatus.IN_PROGRESS,
            )
            ms_p2 = ResearchMilestone.objects.create(
                tenant_id=tenant_a.id,
                research_project_id=p2.id,
                title="Wet Lab Assay",
                due_date=today + timedelta(days=30),
            )

            # LabOps module FileRecord (invalid module for ResearchOps linking)
            lab_file = FileRecord.objects.create(
                tenant_id=tenant_a.id,
                module=DocumentModule.LABOPS,
                original_filename="oscilloscope.pdf",
                s3_key=f"tenants/{tenant_a.id}/LABOPS/asset/lab_1.pdf",
                mime_type="application/pdf",
                size_bytes=512,
                upload_status=FileUploadStatus.AVAILABLE,
                uploaded_by_membership_id=m_hod1.id,
            )

        with tenant_context(tenant_b.id):
            roles_b = seed_tenant_default_roles(tenant_id=tenant_b.id).roles_by_slug
            cb = Campus.objects.create(
                tenant_id=tenant_b.id, name="Beta Campus", code="BETA", is_default=True
            )
            db = Department.objects.create(
                tenant_id=tenant_b.id, campus_id=cb.id, name="MECH", code="MECH"
            )
            m_b = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=u_b,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.TENANT,
                primary_campus_id=cb.id,
                primary_department_id=db.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership_id=m_b.id,
                role_id=roles_b["institution_owner"].id,
            )
            stu_b = create_student_profile(
                tenant_id=tenant_b.id,
                department_id=db.id,
                roll_number="23ME01",
                full_name="Tenant B Student",
                scope=ScopeResolver(m_b),
                caller_permissions={"researchops.students.manage"},
                actor_user_id=u_b.id,
                actor_membership_id=m_b.id,
            )

        client_anon = APIClient()
        client_adm_no_mfa = _auth_client_for_member(
            user=u_adm, tenant_id=tenant_a.id, membership=m_adm, mfa_verified=False
        )
        client_adm = _auth_client_for_member(
            user=u_adm, tenant_id=tenant_a.id, membership=m_adm, mfa_verified=True
        )
        client_hod1 = _auth_client_for_member(
            user=u_hod1, tenant_id=tenant_a.id, membership=m_hod1
        )
        client_coord = _auth_client_for_member(
            user=u_coord_c1, tenant_id=tenant_a.id, membership=m_coord_c1
        )
        client_fac1 = _auth_client_for_member(
            user=u_fac1, tenant_id=tenant_a.id, membership=m_fac1
        )
        client_fac2 = _auth_client_for_member(
            user=u_fac2, tenant_id=tenant_a.id, membership=m_fac2
        )
        client_own = _auth_client_for_member(
            user=u_own, tenant_id=tenant_a.id, membership=m_own
        )
        client_view = _auth_client_for_member(
            user=u_view, tenant_id=tenant_a.id, membership=m_view
        )
        client_b = _auth_client_for_member(
            user=u_b, tenant_id=tenant_b.id, membership=m_b, mfa_verified=True
        )

        # ------------------------------------------------------------------
        # 1. Authentication, MFA, RBAC & Cross-Tenant 404 boundaries
        # ------------------------------------------------------------------
        assert (
            client_anon.get(
                f"/api/v1/researchops/projects/{p1.id}/members/"
            ).status_code
            == 401
        )
        assert (
            client_adm_no_mfa.get(
                f"/api/v1/researchops/projects/{p1.id}/members/"
            ).status_code
            == 403
        )
        assert (
            client_adm.get(f"/api/v1/researchops/projects/{p2.id}/members/").status_code
            == 200
        )
        assert (
            client_b.get(f"/api/v1/researchops/projects/{p1.id}/members/").status_code
            == 404
        )
        assert (
            client_b.get(f"/api/v1/researchops/projects/{p1.id}/guides/").status_code
            == 404
        )
        assert (
            client_b.get(f"/api/v1/researchops/projects/{p1.id}/documents/").status_code
            == 404
        )
        # Department / Campus / OWNED_ONLY scope denials
        assert (
            client_fac2.get(
                f"/api/v1/researchops/projects/{p1.id}/members/"
            ).status_code
            == 403
        )
        assert (
            client_coord.get(
                f"/api/v1/researchops/projects/{p2.id}/guides/"
            ).status_code
            == 403
        )
        assert (
            client_own.get(f"/api/v1/researchops/projects/{p1.id}/members/").status_code
            == 403
        )
        assert (
            client_view.post(
                f"/api/v1/researchops/projects/{p1.id}/members/",
                {"membership_id": str(m_fac1.id), "member_role": "CO_PI"},
                format="json",
            ).status_code
            == 403
        )

        # ------------------------------------------------------------------
        # 2. Team Membership API, DB XOR check & Reactivation History
        # ------------------------------------------------------------------
        # XOR failure via API (both & neither -> 400)
        assert (
            client_fac1.post(
                f"/api/v1/researchops/projects/{p1.id}/members/",
                {
                    "membership_id": str(m_fac1.id),
                    "student_profile_id": str(stu_d1.id),
                    "member_role": ProjectMemberRole.TEAM_MEMBER,
                },
                format="json",
            ).status_code
            == 400
        )
        assert (
            client_fac1.post(
                f"/api/v1/researchops/projects/{p1.id}/members/",
                {"member_role": ProjectMemberRole.TEAM_MEMBER},
                format="json",
            ).status_code
            == 400
        )
        # DB-level XOR constraint check bypassing serializer
        with tenant_context(tenant_a.id):
            with pytest.raises(IntegrityError), transaction.atomic():
                ResearchProjectMember.objects.create(
                    tenant_id=tenant_a.id,
                    research_project_id=p1.id,
                    membership_id=m_fac1.id,
                    student_profile_id=stu_d1.id,
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                ResearchProjectMember.objects.create(
                    tenant_id=tenant_a.id,
                    research_project_id=p1.id,
                )

        # Cross-tenant participant IDs rejected (404)
        assert (
            client_hod1.post(
                f"/api/v1/researchops/projects/{p1.id}/members/",
                {
                    "membership_id": str(m_b.id),
                    "member_role": ProjectMemberRole.CO_PI,
                },
                format="json",
            ).status_code
            == 404
        )
        assert (
            client_hod1.post(
                f"/api/v1/researchops/projects/{p1.id}/members/",
                {
                    "student_profile_id": str(stu_b.id),
                    "member_role": ProjectMemberRole.TEAM_MEMBER,
                },
                format="json",
            ).status_code
            == 404
        )

        # Add staff (m_own) with Idempotency-Key + replay + mismatch check
        user_count_before = User.objects.count()
        r_add_staff = client_fac1.post(
            f"/api/v1/researchops/projects/{p1.id}/members/",
            {
                "membership_id": str(m_own.id),
                "member_role": ProjectMemberRole.CO_PI,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m53-mem-staff-1",
        )
        assert r_add_staff.status_code == 201, r_add_staff.json()
        staff_row_id = r_add_staff.json()["id"]
        assert r_add_staff.json()["participant_type"] == "STAFF"
        assert r_add_staff.json()["display_name"] == "Dr. Owned Scope"

        r_add_staff_replay = client_fac1.post(
            f"/api/v1/researchops/projects/{p1.id}/members/",
            {
                "membership_id": str(m_own.id),
                "member_role": ProjectMemberRole.CO_PI,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m53-mem-staff-1",
        )
        assert r_add_staff_replay.status_code == 201
        assert r_add_staff_replay["X-Idempotent-Replay"] == "true"
        assert r_add_staff_replay.json()["id"] == staff_row_id

        r_add_staff_mismatch = client_fac1.post(
            f"/api/v1/researchops/projects/{p1.id}/members/",
            {
                "membership_id": str(m_own.id),
                "member_role": ProjectMemberRole.TEAM_MEMBER,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m53-mem-staff-1",
        )
        assert r_add_staff_mismatch.status_code == 422

        # Duplicate active member without Idempotency-Key -> 409
        assert (
            client_fac1.post(
                f"/api/v1/researchops/projects/{p1.id}/members/",
                {
                    "membership_id": str(m_own.id),
                    "member_role": ProjectMemberRole.CO_PI,
                },
                format="json",
            ).status_code
            == 409
        )

        # Now m_own (OWNED_ONLY!) IS an active participant, so GET succeeds!
        r_own_roster = client_own.get(f"/api/v1/researchops/projects/{p1.id}/members/")
        assert r_own_roster.status_code == 200
        assert r_own_roster.json()["count"] == 1

        # Add student participant without creating User or seat
        r_add_stu = client_fac1.post(
            f"/api/v1/researchops/projects/{p1.id}/members/",
            {
                "student_profile_id": str(stu_d1.id),
                "member_role": ProjectMemberRole.STUDENT_LEAD,
            },
            format="json",
        )
        assert r_add_stu.status_code == 201
        stu_row_id = r_add_stu.json()["id"]
        assert r_add_stu.json()["participant_type"] == "STUDENT"
        assert r_add_stu.json()["roll_number"] == "23ECE101"
        assert User.objects.count() == user_count_before

        # Deactivate & preserve inactive history + reactivate same day
        assert (
            client_fac1.delete(
                f"/api/v1/researchops/projects/{p1.id}/members/{stu_row_id}/"
            ).status_code
            == 204
        )
        assert (
            client_fac1.delete(
                f"/api/v1/researchops/projects/{p1.id}/members/{stu_row_id}/"
            ).status_code
            == 409
        )
        r_active_only = client_view.get(
            f"/api/v1/researchops/projects/{p1.id}/members/"
        )
        assert r_active_only.status_code == 200
        assert r_active_only.json()["count"] == 1
        r_with_hist = client_view.get(
            f"/api/v1/researchops/projects/{p1.id}/members/?include_inactive=true"
        )
        assert r_with_hist.status_code == 200
        assert r_with_hist.json()["count"] == 2

        # Deactivate + reactivate staff on same day -> unique outbox event
        assert (
            client_fac1.delete(
                f"/api/v1/researchops/projects/{p1.id}/members/{staff_row_id}/"
            ).status_code
            == 204
        )
        r_react_staff = client_fac1.post(
            f"/api/v1/researchops/projects/{p1.id}/members/",
            {
                "membership_id": str(m_own.id),
                "member_role": ProjectMemberRole.MENTOR,
            },
            format="json",
        )
        assert r_react_staff.status_code == 201
        assert r_react_staff.json()["id"] == staff_row_id
        assert r_react_staff.json()["member_role"] == ProjectMemberRole.MENTOR

        # ------------------------------------------------------------------
        # 3. Faculty Guide Allocation API, Authorization, Swap & Outbox
        # ------------------------------------------------------------------
        # faculty_member has .update, lacks .approve -> 403 on POST & DELETE
        assert (
            client_fac1.post(
                f"/api/v1/researchops/projects/{p1.id}/guides/",
                {
                    "guide_membership_id": str(m_fac1.id),
                    "guide_role": GuideRole.PRIMARY_GUIDE,
                },
                format="json",
            ).status_code
            == 403
        )

        # HOD assigns m_fac1 as PRIMARY_GUIDE (supports Idempotency-Key)
        r_g1 = client_hod1.post(
            f"/api/v1/researchops/projects/{p1.id}/guides/",
            {
                "guide_membership_id": str(m_fac1.id),
                "guide_role": GuideRole.PRIMARY_GUIDE,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m53-guide-1",
        )
        assert r_g1.status_code == 201, r_g1.json()
        g1_id = r_g1.json()["id"]
        assert r_g1.json()["assigned_by_membership_id"] == str(m_hod1.id)
        assert r_g1.json()["guide_name"] == "Dr. Faculty One"

        # Idempotent replay on guide POST succeeds without 409 conflict
        r_g1_replay = client_hod1.post(
            f"/api/v1/researchops/projects/{p1.id}/guides/",
            {
                "guide_membership_id": str(m_fac1.id),
                "guide_role": GuideRole.PRIMARY_GUIDE,
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY="m53-guide-1",
        )
        assert r_g1_replay.status_code == 201
        assert r_g1_replay["X-Idempotent-Replay"] == "true"

        # Ineligible guide candidates must fail (400) without mutating guides,
        # audit logs, or outbox events (preserving m_fac1 as active PRIMARY_GUIDE).
        for bad_guide_id, bad_role in (
            (m_hod1.id, GuideRole.CO_GUIDE),
            (m_coord_c1.id, GuideRole.PRIMARY_GUIDE),
            (m_fac_no_prof.id, GuideRole.CO_GUIDE),
            (m_tech.id, GuideRole.CO_GUIDE),
            (m_adm.id, GuideRole.PRIMARY_GUIDE),
        ):
            r_bad_guide = client_hod1.post(
                f"/api/v1/researchops/projects/{p1.id}/guides/",
                {
                    "guide_membership_id": str(bad_guide_id),
                    "guide_role": bad_role,
                },
                format="json",
            )
            assert r_bad_guide.status_code == 400, (
                bad_guide_id,
                r_bad_guide.status_code,
            )

        with tenant_context(tenant_a.id):
            assert (
                ProjectGuide.objects.for_tenant(tenant_a.id)
                .filter(research_project_id=p1.id)
                .count()
                == 1
            )
            still_primary = ProjectGuide.objects.for_tenant(tenant_a.id).get(id=g1_id)
            assert still_primary.is_active is True
            assert (
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(
                    resource_id=p1.id,
                    action="researchops.project_guide_assigned",
                )
                .count()
                == 1
            )
        with platform_admin_db_context():
            assert (
                OutboxEvent.objects.using("platform_admin")
                .filter(
                    tenant_id=tenant_a.id,
                    aggregate_id=p1.id,
                    event_type="researchops.project.guide_assigned",
                )
                .count()
                == 1
            )

        # Assign CO_GUIDE (eligible m_fac3 w/ FacultyProfile) alongside PRIMARY_GUIDE
        r_g_co = client_coord.post(
            f"/api/v1/researchops/projects/{p1.id}/guides/",
            {
                "guide_membership_id": str(m_fac3.id),
                "guide_role": GuideRole.CO_GUIDE,
            },
            format="json",
        )
        assert r_g_co.status_code == 201, r_g_co.json()
        g_co_id = r_g_co.json()["id"]

        # Reassign PRIMARY_GUIDE to eligible m_fac4 -> deactivates m_fac1 cleanly
        r_g2 = client_hod1.post(
            f"/api/v1/researchops/projects/{p1.id}/guides/",
            {
                "guide_membership_id": str(m_fac4.id),
                "guide_role": GuideRole.PRIMARY_GUIDE,
            },
            format="json",
        )
        assert r_g2.status_code == 201, r_g2.json()

        r_guides_active = client_view.get(
            f"/api/v1/researchops/projects/{p1.id}/guides/"
        )
        assert r_guides_active.json()["count"] == 2
        r_guides_all = client_view.get(
            f"/api/v1/researchops/projects/{p1.id}/guides/?include_inactive=true"
        )
        assert r_guides_all.json()["count"] == 3

        # Unauthorized CO_GUIDE deactivation blocked (403); HOD succeeds (204)
        assert (
            client_fac1.delete(
                f"/api/v1/researchops/projects/{p1.id}/guides/{g_co_id}/"
            ).status_code
            == 403
        )
        assert (
            client_hod1.delete(
                f"/api/v1/researchops/projects/{p1.id}/guides/{g_co_id}/"
            ).status_code
            == 204
        )
        assert (
            client_hod1.delete(
                f"/api/v1/researchops/projects/{p1.id}/guides/{g_co_id}/"
            ).status_code
            == 409
        )

        # Outbox dispatch delivers guide_assigned notifications cleanly
        with platform_admin_db_context():
            assert (
                OutboxEvent.objects.using("platform_admin")
                .filter(
                    tenant_id=tenant_a.id,
                    aggregate_id=p1.id,
                    event_type="researchops.project.guide_assigned",
                )
                .count()
                == 3
            )
        with tenant_context(tenant_a.id):
            assert (
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(
                    resource_id=p1.id,
                    action="researchops.project_guide_assigned",
                )
                .count()
                == 3
            )
        for _ in range(5):
            batch_res = dispatch_outbox_batch(limit=50)
            if batch_res.claimed == 0:
                break
        assert (
            categorize_event_type("researchops.project.guide_assigned")
            == NotificationCategory.RESEARCH_PROJECTS
        )
        with tenant_context(tenant_a.id):
            assert (
                Notification.objects.for_tenant(tenant_a.id)
                .filter(
                    recipient_membership_id=m_fac1.id,
                    event_type="researchops.project.guide_assigned",
                )
                .count()
                >= 1
            )
        _ = g1_id

        # ------------------------------------------------------------------
        # 4. Project Documents + Shared /api/v1/documents/ End-to-End Flow
        # ------------------------------------------------------------------
        s3_mock = MagicMock()
        s3_mock.generate_presigned_url.return_value = "https://s3.example/presigned"
        s3_mock.head_object.return_value = {"ContentLength": 24}
        s3_mock.get_object.return_value = {
            "Body": io.BytesIO(b"%PDF-1.7 Research Report")
        }

        with (
            override_settings(MALWARE_SCAN_ENABLED=False),
            patch(
                "apps.documents.services.get_object_storage_config",
                return_value=_s3_test_cfg(),
            ),
            patch("apps.documents.services.create_s3_client", return_value=s3_mock),
        ):
            r_up = client_hod1.post(
                f"/api/v1/researchops/projects/{p1.id}/documents/upload-url/",
                {
                    "original_filename": "ris-proposal.pdf",
                    "mime_type": "application/pdf",
                    "size_bytes": 24,
                    "milestone_id": str(ms_p1.id),
                },
                format="json",
            )
            assert r_up.status_code == 201, r_up.json()
            fid = r_up.json()["file_record_id"]

            # Before confirming -> linking returns 400
            assert (
                client_hod1.post(
                    f"/api/v1/researchops/projects/{p1.id}/documents/",
                    {
                        "file_record_id": fid,
                        "document_type": ProjectDocumentType.PROPOSAL,
                        "title": "Unconfirmed",
                    },
                    format="json",
                ).status_code
                == 400
            )

            # Confirm upload
            assert (
                client_hod1.post(
                    f"/api/v1/documents/{fid}/confirm/", {}, format="json"
                ).status_code
                == 200
            )

            # Unlinked file isolation: other dept & non-uploader same-dept blocked
            assert (
                client_fac2.get(f"/api/v1/documents/{fid}/download-url/").status_code
                == 403
            )
            assert (
                client_fac1.get(f"/api/v1/documents/{fid}/download-url/").status_code
                == 403
            )
            assert (
                client_fac1.post(
                    f"/api/v1/researchops/projects/{p1.id}/documents/",
                    {
                        "file_record_id": fid,
                        "document_type": ProjectDocumentType.PROPOSAL,
                        "title": "Colleague Hijack Unlinked",
                    },
                    format="json",
                ).status_code
                == 403
            )

            # LABOPS module file rejected cleanly (400)
            assert (
                client_hod1.post(
                    f"/api/v1/researchops/projects/{p1.id}/documents/",
                    {
                        "file_record_id": str(lab_file.id),
                        "document_type": ProjectDocumentType.OTHER,
                        "title": "Wrong Module",
                    },
                    format="json",
                ).status_code
                == 400
            )

            # Cross-project milestone rejected (400)
            assert (
                client_hod1.post(
                    f"/api/v1/researchops/projects/{p1.id}/documents/",
                    {
                        "file_record_id": fid,
                        "milestone_id": str(ms_p2.id),
                        "document_type": ProjectDocumentType.PROPOSAL,
                        "title": "Cross Project Milestone",
                    },
                    format="json",
                ).status_code
                == 400
            )

            # Title boundary rejection (>160 or blank): zero ProjectDocument,
            # zero FileRecord mutations, and zero AuditLog events
            for bad_title in ("T" * 161, "", "   "):
                r_bad_title = client_hod1.post(
                    f"/api/v1/researchops/projects/{p1.id}/documents/",
                    {
                        "file_record_id": fid,
                        "milestone_id": str(ms_p1.id),
                        "document_type": ProjectDocumentType.PROPOSAL,
                        "title": bad_title,
                    },
                    format="json",
                )
                assert r_bad_title.status_code == 400
            with tenant_context(tenant_a.id):
                assert (
                    ProjectDocument.objects.for_tenant(tenant_a.id)
                    .filter(file_record_id=fid)
                    .count()
                    == 0
                )
                assert (
                    FileRecord.objects.for_tenant(tenant_a.id).get(id=fid).upload_status
                    == FileUploadStatus.AVAILABLE
                )
                assert (
                    AuditLog.objects.for_tenant(tenant_a.id)
                    .filter(
                        resource_id=p1.id,
                        action="researchops.project_document_attached",
                    )
                    .count()
                    == 0
                )

            # Uploader attaches file to p1 + ms_p1 cleanly (159-char boundary)
            title_159 = "P" * 159
            r_att = client_hod1.post(
                f"/api/v1/researchops/projects/{p1.id}/documents/",
                {
                    "file_record_id": fid,
                    "milestone_id": str(ms_p1.id),
                    "document_type": ProjectDocumentType.PROPOSAL,
                    "title": title_159,
                },
                format="json",
                HTTP_IDEMPOTENCY_KEY="m53-doc-att-1",
            )
            assert r_att.status_code == 201, r_att.json()
            assert r_att.json()["title"] == title_159
            doc_id = r_att.json()["id"]
            assert r_att.json()["milestone_title"] == "SDR Bench Calibration"

            # Duplicate link blocked (409)
            assert (
                client_hod1.post(
                    f"/api/v1/researchops/projects/{p1.id}/documents/",
                    {
                        "file_record_id": fid,
                        "document_type": ProjectDocumentType.PROPOSAL,
                        "title": "Duplicate",
                    },
                    format="json",
                ).status_code
                == 409
            )

            # Filtered listing works cleanly
            r_docs = client_fac1.get(
                f"/api/v1/researchops/projects/{p1.id}/documents/"
                f"?milestone_id={ms_p1.id}&document_type=PROPOSAL"
            )
            assert r_docs.status_code == 200
            assert r_docs.json()["count"] == 1

            # Scoped downloads work for same-dept (fac1) & active participant (m_own)
            assert (
                client_fac1.get(
                    f"/api/v1/researchops/projects/{p1.id}/documents/{doc_id}/"
                    "download-url/?expires_in=120"
                ).status_code
                == 200
            )
            assert (
                client_own.get(
                    f"/api/v1/researchops/projects/{p1.id}/documents/{doc_id}/"
                    "download-url/"
                ).status_code
                == 200
            )
            assert (
                client_fac1.get(f"/api/v1/documents/{fid}/download-url/").status_code
                == 200
            )
            # Cross-dept & cross-tenant remain blocked even when linked
            assert (
                client_fac2.get(
                    f"/api/v1/researchops/projects/{p1.id}/documents/{doc_id}/"
                    "download-url/"
                ).status_code
                == 403
            )
            assert (
                client_fac2.get(f"/api/v1/documents/{fid}/download-url/").status_code
                == 403
            )
            assert (
                client_b.get(f"/api/v1/documents/{fid}/download-url/").status_code
                == 404
            )

            # Unlink deletes ProjectDocument ONLY; FileRecord & S3 object survive!
            s3_mock.delete_object.reset_mock()
            assert (
                client_fac1.delete(
                    f"/api/v1/researchops/projects/{p1.id}/documents/{doc_id}/"
                ).status_code
                == 204
            )
            s3_mock.delete_object.assert_not_called()
            with tenant_context(tenant_a.id):
                assert (
                    ProjectDocument.objects.for_tenant(tenant_a.id)
                    .filter(id=doc_id)
                    .count()
                    == 0
                )
                persisted_fr = FileRecord.objects.for_tenant(tenant_a.id).get(id=fid)
                assert persisted_fr.upload_status == FileUploadStatus.AVAILABLE

            # Unlinked file is once again inaccessible to non-uploader fac1
            assert (
                client_fac1.get(f"/api/v1/documents/{fid}/download-url/").status_code
                == 403
            )

        # ------------------------------------------------------------------
        # 5. GOV-005 GRACE_PERIOD write block vs GET read allowance
        # ------------------------------------------------------------------
        now_ts = timezone.now()
        with (
            platform_admin_db_context(),
            transaction.atomic(using="platform_admin"),
        ):
            Subscription.objects.filter(tenant_id=tenant_a.id).update(
                status=SubscriptionStatus.GRACE_PERIOD,
                starts_at=now_ts - timedelta(days=366),
                expires_at=now_ts - timedelta(days=1),
            )
        invalidate_subscription_cache(tenant_id=tenant_a.id)
        try:
            assert (
                client_hod1.get(
                    f"/api/v1/researchops/projects/{p1.id}/members/"
                ).status_code
                == 200
            )
            assert (
                client_hod1.post(
                    f"/api/v1/researchops/projects/{p1.id}/members/",
                    {
                        "student_profile_id": str(stu_d1.id),
                        "member_role": ProjectMemberRole.TEAM_MEMBER,
                    },
                    format="json",
                ).status_code
                == 403
            )
            assert (
                client_hod1.delete(
                    f"/api/v1/researchops/projects/{p1.id}/members/{staff_row_id}/"
                ).status_code
                == 403
            )
            assert (
                client_hod1.post(
                    f"/api/v1/researchops/projects/{p1.id}/guides/",
                    {
                        "guide_membership_id": str(m_hod1.id),
                        "guide_role": GuideRole.CO_GUIDE,
                    },
                    format="json",
                ).status_code
                == 403
            )
            assert (
                client_hod1.post(
                    f"/api/v1/researchops/projects/{p1.id}/documents/",
                    {
                        "file_record_id": fid,
                        "document_type": ProjectDocumentType.OTHER,
                        "title": "Blocked in Grace",
                    },
                    format="json",
                ).status_code
                == 403
            )
        finally:
            with (
                platform_admin_db_context(),
                transaction.atomic(using="platform_admin"),
            ):
                Subscription.objects.filter(tenant_id=tenant_a.id).update(
                    status=SubscriptionStatus.ACTIVE,
                    starts_at=now_ts - timedelta(days=1),
                    expires_at=now_ts + timedelta(days=364),
                )
            invalidate_subscription_cache(tenant_id=tenant_a.id)

        # Re-link surviving FileRecord cleanly at 160-char boundary so all
        # 3 M5.3 tables remain populated and exact VARCHAR(160) limit fits
        title_160 = "R" * 160
        r_relink = client_hod1.post(
            f"/api/v1/researchops/projects/{p1.id}/documents/",
            {
                "file_record_id": fid,
                "document_type": ProjectDocumentType.REPORT,
                "title": title_160,
            },
            format="json",
        )
        assert r_relink.status_code == 201, r_relink.json()
        assert r_relink.json()["title"] == title_160

        # ------------------------------------------------------------------
        # 6. Raw SQL FORCE RLS fail-closed check as labops_app
        # ------------------------------------------------------------------
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute("RESET app.current_tenant_id")
            for tbl in (
                "research_project_members",
                "project_guides",
                "project_documents",
            ):
                cur.execute(f"SELECT COUNT(*) FROM {tbl}")  # noqa: S608
                row = cur.fetchone()
                assert row is not None and row[0] == 0

    def test_m53_pg16_concurrent_members_guides_and_documents(self) -> None:
        """Verify PG16 row locks & partial unique constraints under concurrent races."""
        tag = generate_uuid7().hex[-10:]
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            tenant = Tenant.objects.create(
                name=f"M53 Race {tag}",
                slug=f"m53-race-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Race Univ",
                billing_email=f"m53-race-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.append(tenant.id)
        provision_subscription_for_tenant(
            tenant_id=tenant.id, initial_status=SubscriptionStatus.ACTIVE
        )

        u_hod = User.objects.create_user(
            email=f"m53-rhod-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="Race HOD",
        )
        u_g1 = User.objects.create_user(
            email=f"m53-rg1-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="Race Guide 1",
        )
        u_g2 = User.objects.create_user(
            email=f"m53-rg2-{tag}@labops.internal",
            password="UserAPass!2026",
            full_name="Race Guide 2",
        )
        self._cleanup_users.extend([u_hod.id, u_g1.id, u_g2.id])

        with tenant_context(tenant.id):
            campus = Campus.objects.create(
                tenant_id=tenant.id, name="Main", code="MAIN", is_default=True
            )
            roles_race = seed_tenant_default_roles(tenant_id=tenant.id).roles_by_slug
            dept = Department.objects.create(
                tenant_id=tenant.id, campus_id=campus.id, name="ECE", code="ECE"
            )
            m_hod = Membership.objects.create(
                tenant_id=tenant.id,
                user=u_hod,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.TENANT,
                primary_campus_id=campus.id,
                primary_department_id=dept.id,
            )
            m_g1 = Membership.objects.create(
                tenant_id=tenant.id,
                user=u_g1,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=campus.id,
                primary_department_id=dept.id,
            )
            m_g2 = Membership.objects.create(
                tenant_id=tenant.id,
                user=u_g2,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=campus.id,
                primary_department_id=dept.id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant.id,
                membership_id=m_hod.id,
                role_id=roles_race["department_head"].id,
            )
            for fac_m in (m_g1, m_g2):
                MembershipRole.objects.create(
                    tenant_id=tenant.id,
                    membership_id=fac_m.id,
                    role_id=roles_race["faculty_member"].id,
                )
                FacultyProfile.objects.create(
                    tenant_id=tenant.id,
                    membership_id=fac_m.id,
                    campus_id=campus.id,
                    department_id=dept.id,
                    designation="Faculty Guide",
                )
            scope_hod = ScopeResolver(m_hod)
            perms_all = frozenset(
                {
                    "researchops.projects.create",
                    "researchops.projects.update",
                    "researchops.projects.approve",
                    "researchops.students.manage",
                }
            )
            stu = create_student_profile(
                tenant_id=tenant.id,
                department_id=dept.id,
                roll_number="RACE-STU-1",
                full_name="Race Student",
                scope=scope_hod,
                caller_permissions=perms_all,
                actor_user_id=u_hod.id,
                actor_membership_id=m_hod.id,
            )
            project = create_research_project(
                tenant_id=tenant.id,
                department_id=dept.id,
                project_code="RACE-PRJ-01",
                title="Concurrency Verification Project",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                principal_investigator_id=m_hod.id,
                status=ResearchProjectStatus.DRAFT,
                scope=scope_hod,
                caller_permissions=perms_all,
                actor_user_id=u_hod.id,
                actor_membership_id=m_hod.id,
            ).project
            frec = FileRecord.objects.create(
                tenant_id=tenant.id,
                module=DocumentModule.RESEARCHOPS,
                original_filename="race.pdf",
                s3_key=f"tenants/{tenant.id}/RESEARCHOPS/project/race.pdf",
                mime_type="application/pdf",
                size_bytes=100,
                upload_status=FileUploadStatus.AVAILABLE,
                uploaded_by_membership_id=m_hod.id,
            )

        # 1. Concurrent duplicate staff membership attempts
        mem_barrier = threading.Barrier(2)

        def _race_staff_member() -> str:
            try:
                mem_barrier.wait(timeout=5)
                with tenant_context(tenant.id):
                    add_project_member(
                        tenant_id=tenant.id,
                        project_id=project.id,
                        membership_id=m_g1.id,
                        member_role=ProjectMemberRole.CO_PI,
                        scope=ScopeResolver(m_hod),
                        caller_permissions=perms_all,
                        actor_user_id=u_hod.id,
                        actor_membership_id=m_hod.id,
                    )
                return "OK"
            except DuplicateResourceError:
                return "DUP"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            res_mem = sorted(
                f.result() for f in [pool.submit(_race_staff_member) for _ in range(2)]
            )
            assert res_mem == ["DUP", "OK"]

        # 2. Concurrent duplicate student membership attempts
        stu_barrier = threading.Barrier(2)

        def _race_student_member() -> str:
            try:
                stu_barrier.wait(timeout=5)
                with tenant_context(tenant.id):
                    add_project_member(
                        tenant_id=tenant.id,
                        project_id=project.id,
                        student_profile_id=stu.id,
                        member_role=ProjectMemberRole.STUDENT_LEAD,
                        scope=ScopeResolver(m_hod),
                        caller_permissions=perms_all,
                        actor_user_id=u_hod.id,
                        actor_membership_id=m_hod.id,
                    )
                return "OK"
            except DuplicateResourceError:
                return "DUP"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            res_stu = sorted(
                f.result()
                for f in [pool.submit(_race_student_member) for _ in range(2)]
            )
            assert res_stu == ["DUP", "OK"]

        # 3. Concurrent PRIMARY_GUIDE reassignment preserves strictly 1 active PRIMARY
        guide_barrier = threading.Barrier(2)

        def _race_primary_guide(target_mid: uuid.UUID) -> str:
            try:
                guide_barrier.wait(timeout=5)
                with tenant_context(tenant.id):
                    assign_project_guide(
                        tenant_id=tenant.id,
                        project_id=project.id,
                        guide_membership_id=target_mid,
                        guide_role=GuideRole.PRIMARY_GUIDE,
                        scope=ScopeResolver(m_hod),
                        caller_permissions=perms_all,
                        actor_user_id=u_hod.id,
                        actor_membership_id=m_hod.id,
                    )
                return "OK"
            except DuplicateResourceError:
                return "DUP"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            res_guides = [
                f.result()
                for f in [
                    pool.submit(_race_primary_guide, m_g1.id),
                    pool.submit(_race_primary_guide, m_g2.id),
                ]
            ]
            assert res_guides == ["OK", "OK"]

        with tenant_context(tenant.id):
            active_primaries = ProjectGuide.objects.for_tenant(tenant.id).filter(
                research_project_id=project.id,
                guide_role=GuideRole.PRIMARY_GUIDE,
                is_active=True,
            )
            assert active_primaries.count() == 1
            all_primaries = ProjectGuide.objects.for_tenant(tenant.id).filter(
                research_project_id=project.id,
                guide_role=GuideRole.PRIMARY_GUIDE,
            )
            assert all_primaries.count() == 2

        # 4. Concurrent duplicate document link race
        doc_barrier = threading.Barrier(2)

        def _race_attach_doc() -> str:
            try:
                doc_barrier.wait(timeout=5)
                with tenant_context(tenant.id):
                    attach_project_document(
                        tenant_id=tenant.id,
                        project_id=project.id,
                        file_record_id=frec.id,
                        document_type=ProjectDocumentType.PROPOSAL,
                        title="Race Attached Doc",
                        scope=ScopeResolver(m_hod),
                        caller_permissions=perms_all,
                        actor_user_id=u_hod.id,
                        actor_membership_id=m_hod.id,
                    )
                return "OK"
            except DuplicateResourceError:
                return "DUP"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            res_docs = sorted(
                f.result() for f in [pool.submit(_race_attach_doc) for _ in range(2)]
            )
            assert res_docs == ["DUP", "OK"]

        with tenant_context(tenant.id):
            assert (
                ProjectDocument.objects.for_tenant(tenant.id)
                .filter(research_project_id=project.id, file_record_id=frec.id)
                .count()
                == 1
            )

    def test_m53_pg16_guide_eligibility_and_rollback_safety(self) -> None:
        """Verify PG16 faculty guide eligibility and zero-side-effect failure."""
        tag = generate_uuid7().hex[-10:]
        with platform_admin_db_context(), transaction.atomic(using="platform_admin"):
            tenant_a = Tenant.objects.create(
                name=f"M53 Elig A {tag}",
                slug=f"m53-elig-a-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Elig A Trust",
                billing_email=f"m53-ea-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
            tenant_b = Tenant.objects.create(
                name=f"M53 Elig B {tag}",
                slug=f"m53-elig-b-{tag}",
                institution_type=InstitutionType.ENGINEERING_COLLEGE,
                legal_name="Elig B Trust",
                billing_email=f"m53-eb-{tag}@labops.internal",
                status=TenantStatus.ACTIVE,
            )
        self._cleanup_tenants.extend([tenant_a.id, tenant_b.id])
        provision_subscription_for_tenant(
            tenant_id=tenant_a.id, initial_status=SubscriptionStatus.ACTIVE
        )
        provision_subscription_for_tenant(
            tenant_id=tenant_b.id, initial_status=SubscriptionStatus.ACTIVE
        )

        def _u(slug: str, name: str, *, status: str = UserStatus.ACTIVE) -> User:
            u = User.objects.create_user(
                email=f"m53-{slug}-{tag}@labops.internal",
                password="UserAPass!2026",
                full_name=name,
            )
            if status != UserStatus.ACTIVE:
                User.objects.filter(id=u.id).update(status=status)
                u.refresh_from_db()
            self._cleanup_users.append(u.id)
            return u

        u_hod = _u("el-hod", "HOD Only")
        u_coord_prof = _u("el-cp", "Coordinator With Profile")
        u_dual = _u("el-dual", "Dual HOD Faculty")
        u_fac_a = _u("el-fa", "Dr. Faculty Alpha")
        u_fac_b = _u("el-fb", "Dr. Faculty Beta")
        u_noprof = _u("el-np", "Dr. Faculty No Profile")
        u_custom = _u("el-cust", "Custom Name Spoof")
        u_inv = _u("el-inv", "Invited Faculty")
        u_dis = _u("el-dis", "Disabled Faculty", status=UserStatus.DISABLED)
        u_cross = _u("el-cross", "Dual Tenant Faculty")

        with tenant_context(tenant_b.id):
            roles_b = seed_tenant_default_roles(tenant_id=tenant_b.id).roles_by_slug
            cb = Campus.objects.create(
                tenant_id=tenant_b.id, name="Beta", code="BETA", is_default=True
            )
            db = Department.objects.create(
                tenant_id=tenant_b.id, campus_id=cb.id, name="CS", code="CS"
            )
            m_b = Membership.objects.create(
                tenant_id=tenant_b.id,
                user=u_cross,
                status=MembershipStatus.ACTIVE,
                scope_level=ScopeLevel.DEPARTMENT,
                primary_campus_id=cb.id,
                primary_department_id=db.id,
                designation="Professor",
            )
            MembershipRole.objects.create(
                tenant_id=tenant_b.id,
                membership_id=m_b.id,
                role_id=roles_b["faculty_member"].id,
            )
            FacultyProfile.objects.create(
                tenant_id=tenant_b.id,
                membership_id=m_b.id,
                campus_id=cb.id,
                department_id=db.id,
                designation="Professor",
            )

        with tenant_context(tenant_a.id):
            roles_a = seed_tenant_default_roles(tenant_id=tenant_a.id).roles_by_slug
            ca = Campus.objects.create(
                tenant_id=tenant_a.id, name="Main", code="MAIN", is_default=True
            )
            da = Department.objects.create(
                tenant_id=tenant_a.id, campus_id=ca.id, name="ECE", code="ECE"
            )

            def _mk_mem(
                u: User, *, status: str = MembershipStatus.ACTIVE, desig: str = ""
            ) -> Membership:
                return cast(
                    Membership,
                    Membership.objects.create(
                        tenant_id=tenant_a.id,
                        user=u,
                        status=status,
                        scope_level=ScopeLevel.DEPARTMENT,
                        primary_campus_id=ca.id,
                        primary_department_id=da.id,
                        scoped_department_ids=[str(da.id)],
                        designation=desig,
                    ),
                )

            m_hod = _mk_mem(u_hod, desig="Faculty Member")
            m_coord_prof = _mk_mem(u_coord_prof, desig="Professor")
            m_dual = _mk_mem(u_dual, desig="HOD & Professor")
            m_fac_a = _mk_mem(u_fac_a, desig="Professor")
            m_fac_b = _mk_mem(u_fac_b, desig="Associate Professor")
            m_noprof = _mk_mem(u_noprof, desig="Assistant Professor")
            m_custom = _mk_mem(u_custom, desig="Faculty Member")
            m_inv = _mk_mem(u_inv, status=MembershipStatus.INVITED, desig="Professor")
            m_dis = _mk_mem(u_dis, desig="Professor")
            m_cross_a = _mk_mem(u_cross, desig="Professor")

            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_hod.id,
                role_id=roles_a["department_head"].id,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_coord_prof.id,
                role_id=roles_a["research_coordinator"].id,
            )
            for rid in (
                roles_a["department_head"].id,
                roles_a["faculty_member"].id,
            ):
                MembershipRole.objects.create(
                    tenant_id=tenant_a.id,
                    membership_id=m_dual.id,
                    role_id=rid,
                )
            for fac_m in (m_fac_a, m_fac_b, m_noprof, m_inv, m_dis, m_cross_a):
                MembershipRole.objects.create(
                    tenant_id=tenant_a.id,
                    membership_id=fac_m.id,
                    role_id=roles_a["faculty_member"].id,
                )
            custom_role = Role.objects.create(
                tenant_id=tenant_a.id,
                slug=f"fac_helper_{tag[:6]}",
                name="Faculty Member",
                default_scope=ScopeLevel.DEPARTMENT,
            )
            MembershipRole.objects.create(
                tenant_id=tenant_a.id,
                membership_id=m_custom.id,
                role_id=custom_role.id,
            )

            # Profiles: NO profile for m_hod, m_noprof, or m_cross_a;
            # m_coord_prof has profile without faculty_member role (must still fail).
            for fac_m in (
                m_fac_a,
                m_fac_b,
                m_dual,
                m_coord_prof,
                m_custom,
                m_inv,
                m_dis,
            ):
                FacultyProfile.objects.create(
                    tenant_id=tenant_a.id,
                    membership_id=fac_m.id,
                    campus_id=ca.id,
                    department_id=da.id,
                    designation=fac_m.designation,
                )

            scope_hod = ScopeResolver(m_hod)
            perms_all = frozenset(
                {
                    "researchops.projects.create",
                    "researchops.projects.update",
                    "researchops.projects.approve",
                }
            )
            project = create_research_project(
                tenant_id=tenant_a.id,
                department_id=da.id,
                project_code="M53-ELIG-01",
                title="Faculty Guide Eligibility Verification",
                project_type=ResearchProjectType.STUDENT_PROJECT,
                principal_investigator_id=m_fac_a.id,
                status=ResearchProjectStatus.DRAFT,
                scope=scope_hod,
                caller_permissions=perms_all,
                actor_user_id=u_hod.id,
                actor_membership_id=m_hod.id,
            ).project

            # Baseline: m_fac_a historical inactive guide, m_fac_b active PRIMARY,
            # dual-role m_dual (department_head + faculty_member + profile) CO_GUIDE.
            g_hist = assign_project_guide(
                tenant_id=tenant_a.id,
                project_id=project.id,
                guide_membership_id=m_fac_a.id,
                guide_role=GuideRole.PRIMARY_GUIDE,
                scope=scope_hod,
                caller_permissions=perms_all,
                actor_user_id=u_hod.id,
                actor_membership_id=m_hod.id,
            )
            g_primary = assign_project_guide(
                tenant_id=tenant_a.id,
                project_id=project.id,
                guide_membership_id=m_fac_b.id,
                guide_role=GuideRole.PRIMARY_GUIDE,
                scope=scope_hod,
                caller_permissions=perms_all,
                actor_user_id=u_hod.id,
                actor_membership_id=m_hod.id,
            )
            g_co = assign_project_guide(
                tenant_id=tenant_a.id,
                project_id=project.id,
                guide_membership_id=m_dual.id,
                guide_role=GuideRole.CO_GUIDE,
                scope=scope_hod,
                caller_permissions=perms_all,
                actor_user_id=u_hod.id,
                actor_membership_id=m_hod.id,
            )
            g_hist.refresh_from_db()
            assert g_hist.is_active is False
            assert g_primary.is_active is True
            assert g_co.is_active is True
            baseline_primary_assigned_at = g_primary.assigned_at

            # HTTP client for HOD (can approve/assign guides, NOT eligible as guide)
            client_hod = _auth_client_for_member(
                user=u_hod, tenant_id=tenant_a.id, membership=m_hod
            )
            baseline_guides = (
                ProjectGuide.objects.for_tenant(tenant_a.id)
                .filter(research_project_id=project.id)
                .count()
            )
            baseline_audits = (
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(
                    resource_id=project.id,
                    action="researchops.project_guide_assigned",
                )
                .count()
            )
            assert baseline_guides == 3
            assert baseline_audits == 3

        with platform_admin_db_context():
            baseline_outbox = (
                OutboxEvent.objects.using("platform_admin")
                .filter(
                    tenant_id=tenant_a.id,
                    aggregate_id=project.id,
                    event_type="researchops.project.guide_assigned",
                )
                .count()
            )
            assert baseline_outbox == 3

        # Every ineligible candidate must fail (service AND HTTP) w/ zero side effects
        for bad_mid, expected_status, exc_cls in (
            (m_hod.id, 400, ValidationDomainError),
            (m_coord_prof.id, 400, ValidationDomainError),
            (m_noprof.id, 400, ValidationDomainError),
            (m_custom.id, 400, ValidationDomainError),
            (m_inv.id, 400, ValidationDomainError),
            (m_dis.id, 400, ValidationDomainError),
            (m_cross_a.id, 400, ValidationDomainError),
            (m_b.id, 404, ResourceNotFoundDomainError),
        ):
            with tenant_context(tenant_a.id):
                with pytest.raises(exc_cls):
                    require_eligible_faculty_guide(
                        tenant_id=tenant_a.id, guide_membership_id=bad_mid
                    )
                with pytest.raises(exc_cls):
                    assign_project_guide(
                        tenant_id=tenant_a.id,
                        project_id=project.id,
                        guide_membership_id=bad_mid,
                        guide_role=GuideRole.PRIMARY_GUIDE,
                        scope=scope_hod,
                        caller_permissions=perms_all,
                        actor_user_id=u_hod.id,
                        actor_membership_id=m_hod.id,
                    )

            r_http_bad = client_hod.post(
                f"/api/v1/researchops/projects/{project.id}/guides/",
                {
                    "guide_membership_id": str(bad_mid),
                    "guide_role": GuideRole.PRIMARY_GUIDE,
                },
                format="json",
            )
            assert r_http_bad.status_code == expected_status, (
                bad_mid,
                r_http_bad.status_code,
            )

        with tenant_context(tenant_a.id):
            g_primary.refresh_from_db()
            g_hist.refresh_from_db()
            g_co.refresh_from_db()
            assert g_primary.is_active is True
            assert g_primary.assigned_at == baseline_primary_assigned_at
            assert g_hist.is_active is False
            assert g_co.is_active is True
            assert (
                ProjectGuide.objects.for_tenant(tenant_a.id)
                .filter(research_project_id=project.id)
                .count()
                == baseline_guides
            )
            assert (
                AuditLog.objects.for_tenant(tenant_a.id)
                .filter(
                    resource_id=project.id,
                    action="researchops.project_guide_assigned",
                )
                .count()
                == baseline_audits
            )
        with platform_admin_db_context():
            assert (
                OutboxEvent.objects.using("platform_admin")
                .filter(
                    tenant_id=tenant_a.id,
                    aggregate_id=project.id,
                    event_type="researchops.project.guide_assigned",
                )
                .count()
                == baseline_outbox
            )
